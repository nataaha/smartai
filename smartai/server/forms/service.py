"""Form engine business logic: definitions, instances, workflow and uploads.

`FormService` works on one database session (one request). Every change to an
instance writes a `form_events` row in the same transaction; the relay in
`events.py` ships those rows to Kafka afterwards.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Any, Callable, Literal, Optional, Protocol, Sequence

from pydantic import ValidationError
from sqlalchemy import and_ as sa_and, func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.server.forms.constants import FILE_COMPONENTS, MAX_PARENT_DEPTH, SUBMIT_ACTION
from smartai.server.forms.exceptions import (
    FormNotFoundError,
    FormPermissionError,
    FormValidationError,
    InvalidUploadError,
    TransitionNotAllowedError,
    VersionConflictError,
)
from smartai.server.forms.expressions import get_path
from smartai.server.forms.models import FormDefinition, FormEvent, FormFile, FormInstance, utcnow
from smartai.server.forms.schemas import (
    AvailableTransition,
    Capabilities,
    DataSource,
    FileRef,
    FormDefinitionSpec,
    FormEventOut,
    FormStatus,
    FormSummary,
    FormUI,
    Inbox,
    InboxItem,
    InstanceCreate,
    InstanceList,
    InstanceOut,
    InstanceUpdate,
    Me,
    RuntimeContext,
    RuntimeForm,
    RuntimeFormInfo,
    RuntimePermissions,
    SubformLink,
    TransitionRequest,
    UserContext,
    WorkflowState,
    WorkflowStatus,
)
from smartai.server.forms.utils import (
    apply_rules,
    can_create,
    can_design,
    can_edit,
    can_transition,
    in_organization,
    inspect_upload,
    lookups,
    manages_all_organizations,
    references,
    sees_all_instances,
    set_path,
    validate_data,
)


#: How many candidate instances the inbox inspects (newest first).
_INBOX_SCAN = 500


class FileStore(Protocol):
    """The part of `AWSS3Manager` the form engine uses."""

    def photo_key(self, sha256: str, content_type: str, folder: str = ...) -> str: ...
    async def put(self, key: str, data: bytes, content_type: str, **metadata: str) -> str: ...
    async def get_bytes(self, key: str) -> bytes: ...


def _instance_out(instance: FormInstance) -> InstanceOut:
    return InstanceOut(
        id=instance.id,
        form_id=instance.form_key,
        form_version=instance.form_version,
        state=instance.state,
        data=instance.data,
        assigned_to=instance.assigned_to,
        created_by=instance.created_by,
        organization=instance.organization,
        parent_id=instance.parent_id,
        parent_form_id=instance.parent_form_key,
        created_at=instance.created_at,
        updated_at=instance.updated_at,
    )


def _spec(row: FormDefinition) -> FormDefinitionSpec:
    return FormDefinitionSpec.model_validate({**row.definition, "version": row.version, "status": row.status})


def _form_info(spec: FormDefinitionSpec) -> RuntimeFormInfo:
    return RuntimeFormInfo(
        id=spec.id,
        version=spec.version,
        status=spec.status,
        form_engine=spec.form_engine,
        name=spec.metadata.name,
        description=spec.metadata.description,
    )


class LookupChecker(Protocol):
    """Answers which values a connection knows (`smartai.server.connections.lookup.LookupService`)."""

    async def existing(
        self, connection_id: str, resource: str, mode: str, values: list[str], user: Optional[UserContext]
    ) -> set[str]: ...


class FormService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        files: Optional[FileStore] = None,
        notify: Optional[Callable[[], None]] = None,
        max_image_bytes: int = 50 * 1024 * 1024,
        lookups: Optional[LookupChecker] = None,
    ) -> None:
        self.session = session
        self.files = files
        self._notify = notify or (lambda: None)
        self.max_image_bytes = max_image_bytes
        self.lookups = lookups

    # ── definitions ───────────────────────────────────────────────────────────

    async def _versions(self, key: str) -> Sequence[FormDefinition]:
        statement = select(FormDefinition).where(FormDefinition.form_key == key).order_by(FormDefinition.version)
        return (await self.session.exec(statement)).all()

    async def _visible_versions(self, key: str, user: UserContext) -> Sequence[FormDefinition]:
        """Every version of a form, or none if it belongs to another organisation."""
        versions = await self._versions(key)
        if versions and not in_organization(versions[0].organization, user):
            return []
        return versions

    async def _definition(
        self, key: str, user: UserContext, version: Optional[int] = None
    ) -> FormDefinition:
        """The requested version, or the latest published one. Only authors see
        drafts; with nothing published yet they get the latest draft."""
        versions = await self._visible_versions(key, user)
        author = bool(versions) and self._may_author(user, versions[0].organization)
        if version is not None:
            row = next((v for v in versions if v.version == version), None)
            if row is not None and (row.status != FormStatus.draft or author):
                return row
            raise FormNotFoundError(f"Form {key} has no version {version}.")
        published = [v for v in versions if v.status == FormStatus.published]
        if published:
            return published[-1]
        if versions and author:
            return versions[-1]
        raise FormNotFoundError(f"Form {key} was not found.")

    @staticmethod
    def _may_author(user: UserContext, organization: Optional[str]) -> bool:
        """Designers author their own organisation's forms; shared forms (no
        organisation) are for administrators of every organisation."""
        if not can_design(user):
            return False
        return manages_all_organizations(user) or (organization is not None and organization == user.organization)

    def _require_author(self, user: UserContext, organization: Optional[str]) -> None:
        if not self._may_author(user, organization):
            raise FormPermissionError("Only form designers and administrators of this organisation can change form definitions.")

    async def _store_definition(self, row: FormDefinition, spec: FormDefinitionSpec) -> FormDefinitionSpec:
        spec = spec.model_copy(update={"version": row.version, "status": FormStatus(row.status)})
        row.name = spec.metadata.name
        row.form_engine = spec.form_engine
        row.definition = spec.model_dump(by_alias=True, mode="json")
        row.updated_at = utcnow()
        self.session.add(row)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise VersionConflictError(f"Form {row.form_key} version {row.version} already exists.") from exc
        return spec

    async def _forms_by_key(self, user: UserContext) -> dict[str, list[FormDefinition]]:
        """Every version of every form the caller's organisation can see, by key."""
        statement = select(FormDefinition).order_by(FormDefinition.form_key, FormDefinition.version)
        if not manages_all_organizations(user):
            statement = statement.where(
                or_(FormDefinition.organization.is_(None), FormDefinition.organization == user.organization)
            )
        by_key: dict[str, list[FormDefinition]] = {}
        for row in (await self.session.exec(statement)).all():
            by_key.setdefault(row.form_key, []).append(row)
        return by_key

    async def list_forms(self, user: UserContext) -> list[FormSummary]:
        summaries: list[FormSummary] = []
        for key, versions in (await self._forms_by_key(user)).items():
            published = [v for v in versions if v.status == FormStatus.published]
            author = self._may_author(user, versions[0].organization)
            shown = versions[-1] if author else (published[-1] if published else None)
            if shown is None:
                continue
            spec = _spec(shown)
            live = _spec(published[-1]) if published else None
            summaries.append(
                FormSummary(
                    id=key,
                    name=spec.metadata.name,
                    description=spec.metadata.description,
                    category=spec.metadata.category,
                    tags=spec.metadata.tags,
                    version=shown.version,
                    status=FormStatus(shown.status),
                    published_version=published[-1].version if published else None,
                    updated_at=shown.updated_at,
                    organization=versions[0].organization,
                    can_create=live is not None and can_create(live, user),
                    can_review=sees_all_instances(live or spec, user),
                    can_design=author,
                    standalone=(live or spec).standalone,
                )
            )
        return summaries

    @staticmethod
    def me(user: UserContext) -> Me:
        return Me(
            user=user,
            capabilities=Capabilities(design=can_design(user), manage_all_organizations=manages_all_organizations(user)),
        )

    async def create_definition(self, spec: FormDefinitionSpec, user: UserContext) -> FormDefinitionSpec:
        # Administrators of every organisation create shared forms; everyone else
        # creates them for their own organisation.
        organization = None if manages_all_organizations(user) else user.organization
        if organization is None and not manages_all_organizations(user):
            raise FormPermissionError("Your account belongs to no organisation, so it cannot own forms.")
        self._require_author(user, organization)
        if await self._versions(spec.id):
            raise VersionConflictError(f"Form {spec.id} already exists; update it with PUT /forms/{spec.id}.")
        row = FormDefinition(
            form_key=spec.id, version=1, name=spec.metadata.name, status=FormStatus.draft.value,
            form_engine=spec.form_engine, definition={}, organization=organization, created_by=user.id,
        )
        return await self._store_definition(row, spec)

    async def save_definition(self, key: str, spec: FormDefinitionSpec, user: UserContext) -> FormDefinitionSpec:
        """Change the draft, or start the next version if the latest one is published.

        A published version never changes: instances captured with it stay valid.
        """
        if spec.id != key:
            raise VersionConflictError(f"The definition's id ({spec.id}) does not match the URL ({key}).")
        versions = await self._visible_versions(key, user)
        if not versions:
            raise FormNotFoundError(f"Form {key} was not found.")
        self._require_author(user, versions[0].organization)
        latest = versions[-1]
        if latest.status == FormStatus.draft:
            return await self._store_definition(latest, spec)
        row = FormDefinition(
            form_key=key, version=latest.version + 1, name=spec.metadata.name, status=FormStatus.draft.value,
            form_engine=spec.form_engine, definition={}, organization=latest.organization, created_by=user.id,
        )
        return await self._store_definition(row, spec)

    async def publish(self, key: str, version: int, user: UserContext) -> FormDefinitionSpec:
        row = await self._definition(key, user, version)
        self._require_author(user, row.organization)
        if row.status == FormStatus.archived:
            raise VersionConflictError(f"Form {key} version {version} is archived.")
        spec = _spec(row)
        for link in spec.subforms:
            if not await self._visible_versions(link.form, user):
                raise VersionConflictError(
                    f'Sub-form "{link.label or link.id}" uses the form "{link.form}", which does not exist.'
                )
        if row.status != FormStatus.published:
            row.status = FormStatus.published.value
            row.published_at = utcnow()
        return await self._store_definition(row, spec)

    async def get_definition(
        self, key: str, user: UserContext, version: Optional[int] = None
    ) -> FormDefinitionSpec:
        return _spec(await self._definition(key, user, version))

    async def get_ui(self, key: str, user: UserContext) -> FormUI:
        spec = await self.get_definition(key, user)
        return FormUI(form=_form_info(spec), ui=spec.ui, lookups=spec.data_sources)

    # ── data ──────────────────────────────────────────────────────────────────

    async def _resolve_files(self, spec: FormDefinitionSpec, data: dict[str, Any]) -> dict[str, list[str]]:
        """Replace each file reference by what the server knows about that file.

        The client sends back the `FileRef` it got from the upload; only its id is
        trusted. Returns errors for references to files that do not exist.
        """
        errors: dict[str, list[str]] = {}
        for field in spec.ui.fields:
            if field.component not in FILE_COMPONENTS:
                continue
            value = get_path(data, field.name)
            if value is None:
                continue
            many = isinstance(value, list)
            try:
                refs = [FileRef.model_validate(item) for item in (value if many else [value])]
            except ValidationError:
                errors[field.name] = ["Not a valid file reference."]
                continue
            limit = field.props.get("maxFiles")
            if isinstance(limit, int) and len(refs) > limit:
                errors[field.name] = [f"No more than {limit} files allowed."]
                continue
            rows = (await self.session.exec(select(FormFile).where(FormFile.id.in_([r.id for r in refs])))).all()
            known = {row.id: row for row in rows}
            if any(ref.id not in known for ref in refs):
                errors[field.name] = ["An uploaded file could not be found; upload it again."]
                continue
            resolved = [_file_ref(known[ref.id]).model_dump(by_alias=True, mode="json") for ref in refs]
            set_path(data, field.name, resolved if many else resolved[0])
        return errors

    async def _resolve_references(
        self, spec: FormDefinitionSpec, data: dict[str, Any], *, parent_id: Optional[uuid.UUID], user: UserContext
    ) -> dict[str, list[str]]:
        """Check each linked record: an instance of the named form that belongs to
        the same parent (a sibling record) — or, outside a parent, one the caller can see.
        Stores the ids in their canonical spelling."""
        errors: dict[str, list[str]] = {}
        wanted: dict[str, tuple[str, uuid.UUID]] = {}
        for path, form, value in references(spec, data):
            try:
                wanted[path] = (form, uuid.UUID(str(value)))
            except ValueError:
                errors[path] = ["Not a valid record reference."]
        if not wanted:
            return errors
        ids = {target for _form, target in wanted.values()}
        rows = (await self.session.exec(select(FormInstance).where(FormInstance.id.in_(ids)))).all()
        known = {row.id: row for row in rows}
        for path, (form, target) in wanted.items():
            row = known.get(target)
            if row is None or row.form_key != form:
                ok = False
            elif parent_id is not None:
                ok = row.parent_id == parent_id
            else:
                ok = await self._sees(row, await self._spec_of(row), user)
            if ok:
                set_path(data, path, str(target))
            else:
                errors[path] = ["The linked record could not be found."]
        return errors

    async def _resolve_lookups(
        self, spec: FormDefinitionSpec, data: dict[str, Any], *, user: UserContext, strict: bool
    ) -> dict[str, list[str]]:
        """Check values backed by a connection are ones it knows. A source that
        cannot be asked only blocks a submission (`strict`), not a draft."""
        found = lookups(spec, data)
        if not found or self.lookups is None:
            return {}
        errors: dict[str, list[str]] = {}
        groups: dict[tuple[str, str, str], list[tuple[str, DataSource, list[str]]]] = {}
        for path, source, values in found:
            groups.setdefault((source.connection or "", source.resource or "", source.mode), []).append(
                (path, source, values)
            )
        for (connection, resource, mode), items in groups.items():
            wanted = sorted({value for _path, _source, values in items for value in values})
            try:
                known = await self.lookups.existing(connection, resource, mode, wanted, user)
            except Exception as exc:
                if strict:
                    for path, _source, _values in items:
                        errors[path] = [f"This value could not be checked right now ({exc})."]
                continue
            for path, source, values in items:
                if any(value not in known for value in values):
                    errors[path] = [source.message or "This value was not found."]
        return errors

    async def _process(
        self,
        spec: FormDefinitionSpec,
        data: dict[str, Any],
        *,
        previous: dict[str, Any],
        user: UserContext,
        strict: bool,
        parent_id: Optional[uuid.UUID] = None,
    ) -> dict[str, Any]:
        """Data as it will be stored: rules applied, files and links resolved, validated."""
        data, hidden = apply_rules(spec, data, previous=previous, user=user)
        errors = await self._resolve_files(spec, data)
        for path, messages in (await self._resolve_references(spec, data, parent_id=parent_id, user=user)).items():
            errors.setdefault(path, []).extend(messages)
        for path, messages in (await self._resolve_lookups(spec, data, user=user, strict=strict)).items():
            errors.setdefault(path, []).extend(messages)
        for path, messages in validate_data(
            spec, data, hidden, previous=previous, user=user, strict=strict
        ).items():
            # A file or link that could not be resolved says so; the schema would only repeat it.
            if path not in errors:
                errors[path] = messages
        if errors:
            raise FormValidationError(errors)
        return data

    # ── instances ─────────────────────────────────────────────────────────────

    def _record(
        self,
        instance: FormInstance,
        event_type: str,
        user: UserContext,
        *,
        action: Optional[str] = None,
        from_state: Optional[str] = None,
        to_state: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> None:
        self.session.add(
            FormEvent(
                instance_id=instance.id,
                form_key=instance.form_key,
                form_version=instance.form_version,
                event_type=event_type,
                action=action,
                from_state=from_state,
                to_state=to_state,
                actor=user.id,
                comment=comment,
                payload={
                    "data": instance.data,
                    **({"parentId": str(instance.parent_id)} if instance.parent_id else {}),
                },
            )
        )

    async def _commit(self, instance: FormInstance) -> InstanceOut:
        self.session.add(instance)
        await self.session.commit()
        self._notify()
        return _instance_out(instance)

    async def _spec_of(self, instance: FormInstance) -> FormDefinitionSpec:
        """The definition version an instance is pinned to."""
        statement = select(FormDefinition).where(
            FormDefinition.form_key == instance.form_key, FormDefinition.version == instance.form_version
        )
        return _spec((await self.session.exec(statement)).one())

    async def _sees(
        self, instance: FormInstance, spec: FormDefinitionSpec, user: UserContext, depth: int = 0
    ) -> bool:
        """Owners and reviewers see an instance; a sub-form record is also seen by
        whoever sees the record it belongs to (the lab results of their patient)."""
        if not in_organization(instance.organization, user):
            return False
        if instance.created_by == user.id or sees_all_instances(spec, user):
            return True
        if instance.parent_id is None or depth >= MAX_PARENT_DEPTH:
            return False
        parent = await self.session.get(FormInstance, instance.parent_id)
        return parent is not None and await self._sees(parent, await self._spec_of(parent), user, depth + 1)

    async def _load(
        self, key: Optional[str], instance_id: uuid.UUID, user: UserContext
    ) -> tuple[FormInstance, FormDefinitionSpec]:
        """An instance the caller can see (of form `key`, unless `None`), and its definition."""
        instance = await self.session.get(FormInstance, instance_id)
        if instance is None or (key is not None and instance.form_key != key):
            raise FormNotFoundError(f"Form {key} has no instance {instance_id}." if key else f"No instance {instance_id}.")
        spec = await self._spec_of(instance)
        if not await self._sees(instance, spec, user):
            # Not "forbidden": the caller should not learn that the instance exists.
            raise FormNotFoundError(f"Form {instance.form_key} has no instance {instance_id}.")
        return instance, spec

    async def _children(self, parent_id: uuid.UUID, form: Optional[str] = None) -> int:
        conditions = [FormInstance.parent_id == parent_id]
        if form is not None:
            conditions.append(FormInstance.form_key == form)
        return (await self.session.exec(select(func.count()).select_from(FormInstance).where(*conditions))).one()

    async def _check_subform_counts(self, spec: FormDefinitionSpec, instance: FormInstance) -> None:
        """Each sub-form's `minItems`, checked when the instance leaves an editable state."""
        problems: list[str] = []
        for link in spec.subforms:
            if link.min_items and await self._children(instance.id, link.form) < link.min_items:
                problems.append(f"Add at least {link.min_items} {(link.label or link.form).lower()}.")
        if problems:
            raise FormValidationError({"_form": problems})

    async def create_instance(self, key: str, payload: InstanceCreate, user: UserContext) -> InstanceOut:
        row = await self._definition(key, user)
        if row.status != FormStatus.published:
            raise VersionConflictError(f"Form {key} has no published version yet.")
        spec = _spec(row)
        if not can_create(spec, user):
            raise FormPermissionError(f"You may not fill in {spec.metadata.name}.")
        organization = user.organization
        if payload.parent_id is not None:
            parent, parent_spec = await self._load(None, payload.parent_id, user)
            link = self._link(parent_spec, key)
            if link is None:
                raise VersionConflictError(f"{parent_spec.metadata.name} has no {spec.metadata.name} records.")
            if link.max_items is not None and await self._children(parent.id, key) >= link.max_items:
                raise FormValidationError({"_form": [f"No more than {link.max_items} allowed."]})
            # A record belongs where its parent does, whoever files it.
            organization = parent.organization
        elif not spec.standalone:
            raise VersionConflictError(f"{spec.metadata.name} is filled in as part of another form; start it from there.")
        data = await self._process(
            spec, payload.data, previous={}, user=user, strict=False, parent_id=payload.parent_id
        )
        instance = FormInstance(
            form_key=key, form_version=row.version, state=spec.workflow.initial, data=data,
            organization=organization, created_by=user.id, updated_by=user.id,
            parent_id=payload.parent_id, parent_form_key=parent.form_key if payload.parent_id else None,
        )
        self._record(instance, "created", user, to_state=instance.state)
        return await self._commit(instance)

    @staticmethod
    def _link(spec: FormDefinitionSpec, form: str) -> Optional[SubformLink]:
        return next((link for link in spec.subforms if link.form == form), None)

    async def get_instance(self, key: str, instance_id: uuid.UUID, user: UserContext) -> InstanceOut:
        instance, _spec_ = await self._load(key, instance_id, user)
        return _instance_out(instance)

    async def list_instances(
        self,
        key: str,
        user: UserContext,
        *,
        state: Optional[str] = None,
        mine: bool = False,
        limit: int = 50,
        offset: int = 0,
        parent_id: Optional[uuid.UUID] = None,
    ) -> InstanceList:
        """Instances of a form; with `parent_id`, the records that belong to that
        instance — everyone who sees the parent sees all of them."""
        versions = await self._visible_versions(key, user)
        if not versions:
            raise FormNotFoundError(f"Form {key} was not found.")
        if parent_id is not None:
            parent, _parent_spec = await self._load(None, parent_id, user)
            conditions = [FormInstance.form_key == key, FormInstance.parent_id == parent.id]
        else:
            conditions = [FormInstance.form_key == key, *self._organization_scope(user)]
        if state:
            conditions.append(FormInstance.state == state)
        if mine or (parent_id is None and not sees_all_instances(_spec(versions[-1]), user)):
            conditions.append(FormInstance.created_by == user.id)
        total = (await self.session.exec(select(func.count()).select_from(FormInstance).where(*conditions))).one()
        statement = (
            select(FormInstance).where(*conditions).order_by(FormInstance.updated_at.desc()).limit(limit).offset(offset)
        )
        rows = (await self.session.exec(statement)).all()
        return InstanceList(items=[_instance_out(row) for row in rows], total=total, limit=limit, offset=offset)

    @staticmethod
    def _organization_scope(user: UserContext) -> list[Any]:
        """Reviewers see the submissions of their own organisation only."""
        if manages_all_organizations(user):
            return []
        return [or_(FormInstance.organization.is_(None), FormInstance.organization == user.organization)]

    async def inbox(self, user: UserContext, *, limit: int = 50) -> Inbox:
        """Instances across every form where the caller can take a workflow step now —
        reviews and approvals; their own unsubmitted drafts are not tasks."""
        specs: dict[tuple[str, int], FormDefinitionSpec] = {}
        conditions = []
        for key, versions in (await self._forms_by_key(user)).items():
            for row in versions:
                if row.status == FormStatus.draft:
                    continue  # nothing is captured against a draft
                spec = _spec(row)
                states = {state for t in spec.workflow.transitions for state in t.sources}
                if not states:
                    continue
                specs[(key, row.version)] = spec
                version_scope = [FormInstance.form_key == key, FormInstance.form_version == row.version,
                                 FormInstance.state.in_(sorted(states))]
                if not sees_all_instances(spec, user):
                    version_scope.append(FormInstance.created_by == user.id)
                conditions.append(sa_and(*version_scope))
        if not conditions:
            return Inbox(items=[], total=0)
        statement = (
            select(FormInstance)
            .where(or_(*conditions), *self._organization_scope(user))
            .order_by(FormInstance.updated_at.desc())
            .limit(_INBOX_SCAN)
        )
        items: list[InboxItem] = []
        for instance in (await self.session.exec(statement)).all():
            spec = specs[(instance.form_key, instance.form_version)]
            own_draft = instance.created_by == user.id and instance.state in (spec.workflow.editable_states or [])
            if own_draft:
                continue
            available = self._available(
                spec, user, state=instance.state, owner_id=instance.created_by, data=instance.data
            )
            if available:
                items.append(self._item(instance, spec, available))
        return Inbox(items=items[:limit], total=len(items))

    async def my_instances(self, user: UserContext, *, state: Optional[str] = None, limit: int = 50) -> Inbox:
        """What the caller started, across every form, newest first."""
        conditions = [FormInstance.created_by == user.id]
        if state:
            conditions.append(FormInstance.state == state)
        total = (await self.session.exec(select(func.count()).select_from(FormInstance).where(*conditions))).one()
        statement = select(FormInstance).where(*conditions).order_by(FormInstance.updated_at.desc()).limit(limit)
        rows = (await self.session.exec(statement)).all()
        definitions: dict[tuple[str, int], FormDefinitionSpec] = {}
        items: list[InboxItem] = []
        for instance in rows:
            ref = (instance.form_key, instance.form_version)
            if ref not in definitions:
                definition = (await self.session.exec(select(FormDefinition).where(
                    FormDefinition.form_key == ref[0], FormDefinition.version == ref[1]))).one()
                definitions[ref] = _spec(definition)
            spec = definitions[ref]
            available = self._available(
                spec, user, state=instance.state, owner_id=instance.created_by, data=instance.data
            )
            items.append(self._item(instance, spec, available))
        return Inbox(items=items, total=total)

    @staticmethod
    def _item(instance: FormInstance, spec: FormDefinitionSpec, available: list[AvailableTransition]) -> InboxItem:
        return InboxItem(
            instance=_instance_out(instance),
            form_name=spec.metadata.name,
            category=spec.metadata.category,
            available_transitions=available,
        )

    async def update_instance(
        self, key: str, instance_id: uuid.UUID, payload: InstanceUpdate, user: UserContext
    ) -> InstanceOut:
        instance, spec = await self._load(key, instance_id, user)
        if not can_edit(spec, user, state=instance.state, owner_id=instance.created_by, data=instance.data):
            raise FormPermissionError(f'This form can no longer be edited (it is "{instance.state}").')
        data = await self._process(
            spec, payload.data, previous=instance.data, user=user, strict=False, parent_id=instance.parent_id
        )
        instance.previous_data, instance.data = instance.data, data
        instance.updated_by, instance.updated_at = user.id, utcnow()
        self._record(instance, "updated", user, from_state=instance.state, to_state=instance.state)
        return await self._commit(instance)

    async def delete_instance(self, key: str, instance_id: uuid.UUID, user: UserContext) -> None:
        """Remove an instance while it can still be edited — never one that has
        records of its own, or that a sibling record links to."""
        instance, spec = await self._load(key, instance_id, user)
        if not can_edit(spec, user, state=instance.state, owner_id=instance.created_by, data=instance.data):
            raise FormPermissionError(f'This record can no longer be deleted (it is "{instance.state}").')
        if await self._children(instance.id):
            raise VersionConflictError("Delete the records that belong to it first.")
        if instance.parent_id is not None:
            statement = select(FormInstance).where(
                FormInstance.parent_id == instance.parent_id, FormInstance.id != instance.id
            )
            specs: dict[tuple[str, int], FormDefinitionSpec] = {}
            linking: set[str] = set()
            for sibling in (await self.session.exec(statement)).all():
                ref = (sibling.form_key, sibling.form_version)
                if ref not in specs:
                    specs[ref] = await self._spec_of(sibling)
                if any(
                    form == key and str(value) == str(instance.id)
                    for _path, form, value in references(specs[ref], sibling.data)
                ):
                    linking.add(specs[ref].metadata.name)
            if linking:
                names = ", ".join(sorted(linking))
                raise VersionConflictError(f"Records of {names} link to it; delete or relink them first.")
        self._record(instance, "deleted", user, from_state=instance.state)
        await self.session.delete(instance)
        await self.session.commit()
        self._notify()

    # ── workflow ──────────────────────────────────────────────────────────────

    @staticmethod
    def _available(
        spec: FormDefinitionSpec, user: UserContext, *, state: str, owner_id: str, data: dict[str, Any]
    ) -> list[AvailableTransition]:
        return [
            AvailableTransition(
                action=t.action,
                label=t.label or t.action.replace("-", " ").replace("_", " ").capitalize(),
                to=t.to,
                require_comment=t.require_comment,
            )
            for t in spec.workflow.transitions
            if can_transition(spec, t, user, state=state, owner_id=owner_id, data=data)
        ]

    async def transition(
        self, key: str, instance_id: uuid.UUID, action: str, request: TransitionRequest, user: UserContext
    ) -> InstanceOut:
        instance, spec = await self._load(key, instance_id, user)
        state = instance.state
        transition = next(
            (t for t in spec.workflow.transitions if t.action == action and state in t.sources), None
        )
        if transition is None:
            raise TransitionNotAllowedError(f'"{action}" is not possible while the form is "{state}".')

        data = instance.data
        editable = can_edit(spec, user, state=state, owner_id=instance.created_by, data=instance.data)
        if request.data is not None and not editable:
            raise FormPermissionError(f'This form can no longer be edited (it is "{state}").')
        if state in (spec.workflow.editable_states or []):
            # Leaving an editable state is the moment the data has to be complete.
            candidate = request.data if request.data is not None else instance.data
            data = await self._process(
                spec, candidate, previous=instance.data, user=user, strict=True, parent_id=instance.parent_id
            )
            await self._check_subform_counts(spec, instance)

        if not can_transition(spec, transition, user, state=state, owner_id=instance.created_by, data=data):
            raise FormPermissionError(f'You may not "{action}" this form.')
        if transition.require_comment and not (request.comment or "").strip():
            raise FormValidationError({"comment": ["A comment is required."]})

        if data is not instance.data:
            instance.previous_data, instance.data = instance.data, data
        instance.state = transition.to
        instance.assigned_to = transition.assign_to
        instance.updated_by, instance.updated_at = user.id, utcnow()
        self._record(
            instance,
            "submitted" if action == SUBMIT_ACTION else "transitioned",
            user,
            action=action,
            from_state=state,
            to_state=transition.to,
            comment=request.comment,
        )
        return await self._commit(instance)

    async def workflow_status(self, key: str, instance_id: uuid.UUID, user: UserContext) -> WorkflowStatus:
        instance, spec = await self._load(key, instance_id, user)
        statement = select(FormEvent).where(FormEvent.instance_id == instance.id).order_by(FormEvent.occurred_at)
        events = (await self.session.exec(statement)).all()
        return WorkflowStatus(
            state=instance.state,
            states=spec.workflow.states,
            available_transitions=self._available(
                spec, user, state=instance.state, owner_id=instance.created_by, data=instance.data
            ),
            events=[FormEventOut.model_validate(event.model_dump()) for event in events],
        )

    # ── runtime projection ────────────────────────────────────────────────────

    async def runtime(
        self,
        key: str,
        user: UserContext,
        *,
        mode: Literal["edit", "view"] = "edit",
        instance_id: Optional[uuid.UUID] = None,
        version: Optional[int] = None,
        parent_id: Optional[uuid.UUID] = None,
    ) -> RuntimeForm:
        """The form resolved for this user: which version, what they may do, which
        workflow actions are open to them — so the client decides none of it.
        `parent_id` is for a new sub-form record of that instance."""
        instance: Optional[FormInstance] = None
        parent: Optional[FormInstance] = None
        parent_spec: Optional[FormDefinitionSpec] = None
        if instance_id is not None:
            instance, spec = await self._load(key, instance_id, user)
            state, owner_id, data = instance.state, instance.created_by, instance.data
            editable = can_edit(spec, user, state=state, owner_id=owner_id, data=data)
            if instance.parent_id is not None:
                parent = await self.session.get(FormInstance, instance.parent_id)
                parent_spec = await self._spec_of(parent) if parent is not None else None
        else:
            spec = await self.get_definition(key, user, version)
            state, owner_id = spec.workflow.initial, user.id
            data, _hidden = apply_rules(spec, {}, user=user)
            if parent_id is not None:
                parent, parent_spec = await self._load(None, parent_id, user)
                if self._link(parent_spec, key) is None:
                    raise VersionConflictError(f"{parent_spec.metadata.name} has no {spec.metadata.name} records.")
            editable = (
                spec.status == FormStatus.published
                and can_create(spec, user)
                and (spec.standalone or parent is not None)
            )

        available = self._available(spec, user, state=state, owner_id=owner_id, data=data)
        open_actions = {transition.action for transition in available}
        return RuntimeForm(
            form=_form_info(spec),
            json_schema=spec.data.json_schema,
            ui=spec.ui,
            rules=spec.compiled_rules(),
            lookups=spec.data_sources,
            workflow=WorkflowState(state=state, states=spec.workflow.states, available_transitions=available),
            permissions=RuntimePermissions(
                can_view=True,
                can_edit=editable and mode == "edit",
                can_submit=SUBMIT_ACTION in open_actions,
                actions={t.action: t.action in open_actions for t in spec.workflow.transitions},
            ),
            context=RuntimeContext(user=user, mode=mode),
            instance=_instance_out(instance) if instance else None,
            data=data,
            subforms=spec.subforms,
            parent=_instance_out(parent) if parent else None,
            parent_form_name=parent_spec.metadata.name if parent_spec else None,
        )

    # ── files ─────────────────────────────────────────────────────────────────

    def _file_store(self) -> FileStore:
        if self.files is None:
            raise InvalidUploadError("File storage is not configured.")
        return self.files

    async def store_file(self, filename: str, data: bytes, user: UserContext) -> FileRef:
        """Store an uploaded image or PDF document (judged by its bytes)."""
        if not data:
            raise InvalidUploadError(f"{filename or 'The file'} is empty.")
        if len(data) > self.max_image_bytes:
            raise InvalidUploadError(f"{filename} is larger than {self.max_image_bytes // (1024 * 1024)} MB.")
        content_type = await asyncio.to_thread(inspect_upload, data)
        sha256 = hashlib.sha256(data).hexdigest()
        store = self._file_store()
        # Content-addressed: the same file uploaded twice is stored once.
        key = store.photo_key(sha256, content_type, folder="forms")
        await store.put(key, data, content_type, uploaded_by=user.id)
        row = FormFile(
            s3_key=key, filename=filename or f"{sha256[:12]}", content_type=content_type,
            size=len(data), sha256=sha256, created_by=user.id,
        )
        self.session.add(row)
        await self.session.commit()
        return _file_ref(row)

    async def _file(self, file_id: uuid.UUID) -> FormFile:
        row = await self.session.get(FormFile, file_id)
        if row is None:
            raise FormNotFoundError(f"File {file_id} was not found.")
        return row

    async def get_file(self, file_id: uuid.UUID) -> FileRef:
        return _file_ref(await self._file(file_id))

    async def read_file(self, file_id: uuid.UUID) -> tuple[FileRef, bytes]:
        row = await self._file(file_id)
        return _file_ref(row), await self._file_store().get_bytes(row.s3_key)


def _file_ref(row: FormFile) -> FileRef:
    return FileRef(id=row.id, filename=row.filename, content_type=row.content_type, size=row.size)
