"""One-time migration of the legacy accreditation applications into the form engine.

    uv run python -m smartai.server.forms.migrate_accreditation --organization <casdoor-org> \\
        [--install] [--dry-run] [--user-map users.json] [--id <legacy id> ...] [--allow-invalid]

The legacy form (routes `/schemas`, `/uischemas`, `/alkuistore`) kept each application
as one MongoDB `alkuistore` document of `type: "accreditation"`, its uploads in GridFS
(`uploads` collection + bucket), and the reviewers' decisions inside the document
(`approval1`, `approval2`, `approval4`). Each document becomes:

* an instance of the `accreditation` sample form (`spec/samples/accreditation/`) in
  the workflow state the approvals reached, with its data flattened and renamed to
  the new definition (see `accreditation_data`);
* its uploads copied to S3 as `form_files` rows, referenced as `FileRef`s;
* an `accreditation-review` sub-form record holding the `approval1` checklist;
* `form_events` replaying what happened — created, submitted, each approval with
  its reviewer, time and comment — so the history and the Kafka/ClickHouse event
  trail match the legacy record. The `created` event keeps the whole legacy
  document under `legacy`, so nothing it held is lost.

Ids are derived from the legacy ids (`uuid5`), so a second run skips what is
already there. Legacy user ids are kept as they are unless `--user-map` maps them
to Casdoor user ids (`{"<legacy id>": "<casdoor sub>"}`); the report lists the
unmapped ones. Dates the legacy UI stored as local midnight in UTC
(`2007-02-07T21:00:00.000Z`) become the local calendar date (`2007-02-08`,
`--timezone`, default Africa/Kampala).

`--install` first installs the `accreditation` sample for `--organization` when the
forms are not there yet. A record that does not validate against the definition
is reported and skipped, unless `--allow-invalid`.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, Mapping, Optional, Protocol, Sequence
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.server.forms.exceptions import InvalidUploadError
from smartai.server.forms.models import FormDefinition, FormEvent, FormFile, FormInstance
from smartai.server.forms.schemas import FileRef, FormDefinitionSpec, FormStatus, UserContext
from smartai.server.forms.service import FileStore, FormService
from smartai.server.forms.utils import apply_rules, inspect_upload, validate_data

logger = logging.getLogger(__name__)

SAMPLE = "accreditation"
FORM = "accreditation"
REVIEW_FORM = "accreditation-review"
LEGACY_TYPE = "accreditation"
LEGACY_COLLECTION = "alkuistore"
DEFAULT_TIMEZONE = "Africa/Kampala"
#: Namespace of the ids derived from legacy ids — fixed, so reruns find their earlier work.
NAMESPACE = uuid.UUID("4f6c2d0e-9a51-4c51-8d0a-6a2f3b1c7e21")

#: New file field -> where the legacy document kept the upload.
FILE_FIELDS: dict[str, tuple[str, ...]] = {
    "registrationCertificate": ("profile", "documentRegistrationFile"),
    "ceoRecommendationLetter": ("profile", "documentCEO"),
    "ceoCv": ("profile", "cvKeyPersonnelCEO"),
    "financeOfficerCv": ("profile", "cvKeyPersonnelCFO"),
    "programmeHeadCv": ("profile", "cvKeyPersonnelHOP"),
    "annualWorkPlan": ("summaryAnnualWorkPlan",),
}

#: New field -> legacy path, for values copied as they are.
PLAIN_FIELDS: dict[str, tuple[str, ...]] = {
    "legalName": ("profile", "legalName"),
    "organizationCategory": ("profile", "category"),
    "organizationTin": ("profile", "organizationTin"),
    "registrationDocumentType": ("profile", "documentType"),
    "registrationNumber": ("profile", "documentNumber"),
    "hasOperationalPermit": ("profile", "hasOperationalPermit"),
    "operationalDuration": ("profile", "operationalDuration"),
    "mission": ("profile", "mission"),
    "physicalAddress": ("profile", "physicalAddress"),
    "femaleEmployees": ("profile", "numberOfEmployees", "female"),
    "maleEmployees": ("profile", "numberOfEmployees", "male"),
    "ceoName": ("profile", "CEOContact", "fullName"),
    "ceoTelephone": ("profile", "CEOContact", "telephone"),
    "ceoEmail": ("profile", "CEOContact", "email"),
    "sbccOtherIssues": ("sbccIssues", "otherIssuesSpecify"),
    "lastDistrictStakeholderMeeting": ("lastDistrictStakeholderMeeting",),
    "districtLinkages": ("linkWithDistrict",),
    "stakeholderLinkages": ("linkWithStakeholders",),
    "hasMePlan": ("hasMePlan",),
    "quarterlyReportsOnHivAids": ("quarterlyReportsOnHIVAIDS",),
    "submitsReportsToLineMinistry": ("submitReportsToLineMinistry",),
    "hasAuditedAccounts": ("hasAuditedAccounts",),
    "externalFunding": ("sourceOfFunds", "external"),
    "domesticFunding": ("sourceOfFunds", "domestic"),
}

#: New field -> legacy path of a date the legacy UI stored as a UTC timestamp.
DATE_FIELDS: dict[str, tuple[str, ...]] = {
    "registrationDate": ("profile", "registrationDate"),
    "operationalPermitExpiryDate": ("profile", "operationalPermitExpiryDate"),
}

#: New field -> legacy path of an organisation unit (`{id, label, path}`), kept as its name.
PLACE_FIELDS: dict[str, tuple[str, ...]] = {
    "region": ("profile", "physicalAddressRegion"),
    "district": ("profile", "physicalAddressDistrict"),
    "subcounty": ("profile", "physicalAddressSubcounty"),
    "areasOfOperation": ("location",),
}

#: New services table -> (legacy array, legacy name of the service, legacy name of its categories).
SERVICE_TABLES: dict[str, tuple[str, str, Optional[str]]] = {
    "preventionServices": ("preventionServices02", "activity", None),
    "careAndTreatmentServices": ("careAndTreatment014", "careAndTreatment", "careAndTreatmentCategories"),
    "socialSupportServices": ("plhivActivities", "activity", "activityCategory"),
    "systemsStrengtheningServices": ("systemStrengthening", "activity", "activityCategory"),
}

#: The technical-review checklist: new criterion -> legacy `approval1` key.
REVIEW_CRITERIA: dict[str, str] = {
    "objectives": "hasAtleastOneObjectives",
    "boardOfDirectors": "hasAtleastThreeBoardOfDirectors",
    "keyStaff": "hasAtleastThreeKeyStaffAtDiplomaLevel",
    "annualWorkPlan": "hasSummaryAnnualWorkPlan",
    "mePlanOrReport": "hasLatestMEPlanOrReport",
    "auditOpinion": "hasOpinionPageNotOlderThanTwoYears",
}

#: Legacy decision words, by what they did to the application.
POSITIVE = {"ACCEPTED", "APPROVED", "ENDORSED", "PASS", "PASSED", "RECOMMENDED"}
NEGATIVE = {"REJECTED", "DECLINED", "FAIL", "FAILED", "NOT_APPROVED"}
RETURNED = {"RETURNED", "DEFERRED", "REVISE", "REVISION", "CHANGES_REQUESTED", "INCOMPLETE"}

#: What a positive decision at each legacy approval level is in the new workflow.
APPROVAL_ACTIONS = {1: ("accept", "reviewed"), 2: ("endorse", "endorsed"), 3: ("approve", "approved"), 4: ("approve", "approved")}

_APPROVAL_KEY = re.compile(r"^approval(\d+)$")


# ── legacy records ────────────────────────────────────────────────────────────


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    """Mongo hands back naive UTC datetimes; the export writes `...Z` strings."""
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class LegacyApproval(BaseModel):
    model_config = ConfigDict(extra="allow")

    level: int
    status: Optional[str] = None
    comments: Optional[str] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None

    @field_validator("approved_at")
    @classmethod
    def _utc(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _naive_utc(value)

    @property
    def decision(self) -> Optional[str]:
        """`positive`, `negative`, `returned`, or None for a status this script does not know."""
        status = (self.status or "").strip().upper().replace(" ", "_")
        if status in POSITIVE:
            return "positive"
        if status in NEGATIVE:
            return "negative"
        if status in RETURNED:
            return "returned"
        return None


class LegacyAccreditation(BaseModel):
    """The parts of an `alkuistore` accreditation document the workflow is rebuilt from;
    the data itself is read from the raw document."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str = Field(alias="_id")
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    completed: bool = False
    deferred: bool = False
    submitted_at: Optional[datetime] = None
    submitted_by: Optional[str] = None

    @field_validator("id", "created_by", "updated_by", "submitted_by", mode="before")
    @classmethod
    def _text(cls, value: Any) -> Any:
        return None if value is None else str(value)

    @field_validator("created_at", "updated_at", "submitted_at")
    @classmethod
    def _utc(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _naive_utc(value)

    def approvals(self) -> list[LegacyApproval]:
        """`approval1`, `approval2`, ... in level order (levels may be missing)."""
        found = []
        for key, value in (self.model_extra or {}).items():
            match = _APPROVAL_KEY.match(key)
            if match and isinstance(value, Mapping):
                found.append(LegacyApproval.model_validate({**value, "level": int(match.group(1))}))
        return sorted(found, key=lambda approval: approval.level)


class MigratedEvent(BaseModel):
    event_type: str
    action: Optional[str] = None
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    actor: str
    comment: Optional[str] = None
    occurred_at: datetime


class LegacyFile(BaseModel):
    filename: str
    content_type: Optional[str] = None
    data: bytes


class MigrationOptions(BaseModel):
    organization: Optional[str] = None
    timezone: str = DEFAULT_TIMEZONE
    #: Legacy user id -> Casdoor user id.
    user_map: dict[str, str] = Field(default_factory=dict)
    allow_invalid: bool = False
    dry_run: bool = False


class MigrationReport(BaseModel):
    migrated: list[str] = Field(default_factory=list)
    #: Already migrated by an earlier run.
    skipped: list[str] = Field(default_factory=list)
    #: Legacy id -> field -> problems; not written (unless `allow_invalid`).
    invalid: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    #: Legacy id -> things that could not be carried over as they were.
    warnings: dict[str, list[str]] = Field(default_factory=dict)
    unmapped_users: list[str] = Field(default_factory=list)
    files_copied: int = 0

    def warn(self, legacy_id: str, message: str) -> None:
        self.warnings.setdefault(legacy_id, []).append(message)


# ── data (pure) ───────────────────────────────────────────────────────────────


def _at(document: Mapping[str, Any], path: Sequence[str]) -> Any:
    value: Any = document
    for key in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _present(value: Any) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def legacy_date(value: Any, tz: str = DEFAULT_TIMEZONE) -> Optional[str]:
    """The calendar date a legacy date picker meant: its UTC timestamp read in `tz`."""
    if isinstance(value, datetime):
        moment = _naive_utc(value)
    elif isinstance(value, date):
        return value.isoformat()
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return text
        try:
            moment = _naive_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
        except ValueError:
            return None
    else:
        return None
    return moment.astimezone(ZoneInfo(tz)).date().isoformat()


def place_names(value: Any) -> Optional[str]:
    """An organisation unit (`{id, label, path}`), or a list of them, as names."""
    items = value if isinstance(value, list) else [value]
    names = []
    for item in items:
        name = item.get("label") or item.get("name") if isinstance(item, Mapping) else item
        if isinstance(name, str) and name.strip() and name.strip() not in names:
            names.append(name.strip())
    return ", ".join(names) or None


def _choices(value: Any) -> Optional[list[str]]:
    """A multi-choice value: a list of strings (a lone string is one choice)."""
    items = value if isinstance(value, list) else [value]
    chosen = []
    for item in items:
        if isinstance(item, str) and item.strip() and item not in chosen:
            chosen.append(item)
    return chosen or None


def _number(value: Any) -> Any:
    """Numbers the legacy form may have saved as text ("1,200")."""
    if isinstance(value, str):
        text = value.replace(",", "").strip()
        try:
            number = float(text)
        except ValueError:
            return value
        return int(number) if number.is_integer() else number
    return value


def _rows(value: Any) -> list[Mapping[str, Any]]:
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, list) else []


def legacy_file_refs(document: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """New file field -> (legacy upload id, filename) for each upload the document references."""
    found: dict[str, tuple[str, str]] = {}
    for name, path in FILE_FIELDS.items():
        ref = _at(document, path)
        if isinstance(ref, Mapping) and ref.get("id"):
            found[name] = (str(ref["id"]), str(ref.get("filename") or ref["id"]))
    return found


def accreditation_data(
    document: Mapping[str, Any],
    *,
    files: Optional[Mapping[str, dict[str, Any]]] = None,
    sbcc_issues: Optional[Sequence[str]] = None,
    tz: str = DEFAULT_TIMEZONE,
    warnings: Optional[list[str]] = None,
) -> dict[str, Any]:
    """A legacy application document as the data of the `accreditation` form.

    `files` holds the `FileRef` (JSON) of each migrated upload by new field name;
    `sbcc_issues` the issue keys the form knows (others are reported in `warnings`).
    Calculated fields are left to the form's rules.
    """
    warnings = warnings if warnings is not None else []
    data: dict[str, Any] = {}
    for name, path in PLAIN_FIELDS.items():
        value = _at(document, path)
        if name in ("femaleEmployees", "maleEmployees", "externalFunding", "domesticFunding"):
            value = _number(value)
        if name in ("districtLinkages", "stakeholderLinkages"):
            value = _choices(value)
        if _present(value):
            data[name] = value.strip() if isinstance(value, str) else value
    for name, path in DATE_FIELDS.items():
        raw = _at(document, path)
        if _present(raw):
            if (value := legacy_date(raw, tz)) is not None:
                data[name] = value
            else:
                warnings.append(f"{'.'.join(path)}: {raw!r} is not a date; left out")
    for name, path in PLACE_FIELDS.items():
        if (value := place_names(_at(document, path))) is not None:
            data[name] = value

    objectives = _at(document, ("profile", "objectives"))
    objectives = objectives if isinstance(objectives, list) else [objectives]
    if rows := [{"objective": item.strip()} for item in objectives if isinstance(item, str) and item.strip()]:
        data["objectives"] = rows

    directors = [
        {key: str(row[key]).strip() for key in ("fullName", "telephone", "email") if _present(row.get(key))}
        for row in _rows(document.get("directors"))
    ]
    if directors := [row for row in directors if row.get("fullName")]:
        data["directors"] = directors
    staff = []
    for row in _rows(document.get("keypersonnel") or document.get("keyPersonnel")):
        item = {
            "fullName": row.get("KeyPersonelfullName") or row.get("fullName"),
            "highestQualification": row.get("highestQualification"),
            "yearsOfExperience": row.get("yearsOfExperience"),
        }
        item = {key: str(value).strip() for key, value in item.items() if _present(value)}
        if item.get("fullName"):
            staff.append(item)
    if staff:
        data["keyPersonnel"] = staff

    for name, (legacy, service_key, category_key) in SERVICE_TABLES.items():
        rows = []
        for row in _rows(document.get(legacy)):
            item: dict[str, Any] = {"service": row.get(service_key), "targetGroups": _choices(row.get("targetGroup"))}
            if category_key:
                item["categories"] = _choices(row.get(category_key))
            item["areas"] = place_names(row.get("location"))
            item = {key: value for key, value in item.items() if _present(value)}
            if item.get("service"):
                rows.append(item)
        if rows:
            data[name] = rows

    issues = _at(document, ("sbccIssues",))
    if isinstance(issues, Mapping):
        known = set(sbcc_issues) if sbcc_issues is not None else None
        chosen = []
        for key, value in issues.items():
            if value is not True:
                continue
            if known is not None and key not in known:
                warnings.append(f"sbccIssues.{key}: not an issue the form lists; left out")
                continue
            chosen.append(key)
        if chosen:
            data["sbccIssues"] = chosen

    for name, ref in (files or {}).items():
        data[name] = ref
    return data


def legacy_workflow(record: LegacyAccreditation, warnings: Optional[list[str]] = None) -> tuple[str, list[MigratedEvent]]:
    """The state the legacy approvals reached, and the events that got it there."""
    warnings = warnings if warnings is not None else []
    owner = record.created_by or record.submitted_by or "legacy"
    started = record.created_at or record.submitted_at or record.updated_at or datetime.now(timezone.utc)
    events = [MigratedEvent(event_type="created", actor=owner, to_state="draft", occurred_at=started)]
    state = "draft"

    def move(action: str, to: str, actor: Optional[str], at: Optional[datetime], comment: Optional[str] = None) -> None:
        nonlocal state
        event_type = "submitted" if action == "submit" else "transitioned"
        when = at or record.updated_at or started
        events.append(
            MigratedEvent(
                event_type=event_type, action=action, from_state=state, to_state=to,
                actor=actor or owner, comment=(comment or "").strip() or None, occurred_at=when,
            )
        )
        state = to

    approvals = record.approvals()
    if record.submitted_at or record.completed or approvals:
        move("submit", "submitted", record.submitted_by or owner, record.submitted_at or record.updated_at)

    for approval in approvals:
        if state in ("approved", "rejected", "returned"):
            warnings.append(f"approval{approval.level}: after the application was {state}; kept in the legacy record only")
            continue
        decision = approval.decision
        if decision is None:
            if approval.status:
                warnings.append(f"approval{approval.level}: unknown status {approval.status!r}; kept in the legacy record only")
            continue
        if decision == "negative":
            move("reject", "rejected", approval.approved_by, approval.approved_at, approval.comments)
        elif decision == "returned":
            move("return", "returned", approval.approved_by, approval.approved_at, approval.comments)
        else:
            action, to = APPROVAL_ACTIONS.get(approval.level, ("approve", "approved"))
            if to == state:
                warnings.append(f"approval{approval.level}: the application was already {state}")
                continue
            move(action, to, approval.approved_by, approval.approved_at, approval.comments)

    if record.deferred and state in ("submitted", "reviewed", "endorsed"):
        move("return", "returned", record.updated_by, record.updated_at, "Deferred in the legacy system.")
    return state, events


def review_data(approval: Optional[LegacyApproval]) -> Optional[dict[str, Any]]:
    """The `approval1` checklist as the data of an `accreditation-review` record (None without one)."""
    if approval is None:
        return None
    extra = approval.model_extra or {}
    data: dict[str, Any] = {}
    for name, legacy in REVIEW_CRITERIA.items():
        result = str(extra.get(legacy) or "").strip().upper()
        if result in ("PASS", "FAIL"):
            data[f"{name}Result"] = result
        comment = str(extra.get(f"{legacy}Comments") or "").strip()
        if comment:
            data[f"{name}Comment"] = comment
    if not data:
        return None
    recommendation = {"positive": "ACCEPTED", "negative": "REJECTED", "returned": "RETURNED"}.get(approval.decision or "")
    if recommendation:
        data["recommendation"] = recommendation
    if comments := (approval.comments or "").strip():
        data["comments"] = comments
    return data


def json_safe(value: Any) -> Any:
    """A Mongo document as plain JSON (ObjectIds and datetimes as strings)."""
    if isinstance(value, Mapping):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bytes):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def migrated_id(kind: str, legacy_id: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{kind}:{legacy_id}")


# ── writing ───────────────────────────────────────────────────────────────────


class LegacyFiles(Protocol):
    async def fetch(self, file_id: str) -> Optional[LegacyFile]: ...


class GridFsFiles:
    """Legacy uploads: metadata in the `uploads` collection, bytes in GridFS."""

    def __init__(self, database: Any) -> None:
        from gridfs import AsyncGridFSBucket

        self.database = database
        self.bucket = AsyncGridFSBucket(database)

    async def fetch(self, file_id: str) -> Optional[LegacyFile]:
        from bson import ObjectId
        from bson.errors import InvalidId
        from gridfs.errors import NoFile

        uploads = self.database["uploads"]
        meta = await uploads.find_one({"file_id": file_id})
        try:
            oid = ObjectId(file_id)
        except (InvalidId, TypeError):
            oid = None
        if meta is None and oid is not None:
            meta = await uploads.find_one({"_id": oid})
        grid_id = (meta or {}).get("upload_id") or oid
        if grid_id is None:
            return None
        try:
            stream = await self.bucket.open_download_stream(grid_id)
            data = await stream.read()
        except NoFile:
            return None
        filename = (meta or {}).get("filename") or getattr(stream, "filename", None) or file_id
        content_type = (meta or {}).get("content_type") or ((getattr(stream, "metadata", None) or {}).get("contentType"))
        return LegacyFile(filename=filename, content_type=content_type, data=data)


class AccreditationMigrator:
    """Writes legacy documents into the form engine tables, one transaction each."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        files: Optional[FileStore],
        legacy_files: LegacyFiles,
        options: MigrationOptions,
        report: Optional[MigrationReport] = None,
    ) -> None:
        self.session = session
        self.files = files
        self.legacy_files = legacy_files
        self.options = options
        self.report = report or MigrationReport()
        self._definitions: dict[str, tuple[FormDefinition, FormDefinitionSpec]] = {}

    def user(self, legacy_id: Optional[str]) -> str:
        if not legacy_id:
            return "legacy"
        mapped = self.options.user_map.get(legacy_id)
        if mapped is None and legacy_id not in self.report.unmapped_users:
            self.report.unmapped_users.append(legacy_id)
        return mapped or legacy_id

    async def definition(self, key: str) -> tuple[FormDefinition, FormDefinitionSpec]:
        """The latest published version of `key` the organisation fills in (its own, or a shared one)."""
        if key not in self._definitions:
            statement = (
                select(FormDefinition)
                .where(
                    FormDefinition.form_key == key,
                    FormDefinition.status == FormStatus.published,
                    or_(FormDefinition.organization == self.options.organization, FormDefinition.organization.is_(None)),
                )
                .order_by(FormDefinition.version.desc())
            )
            row = (await self.session.exec(statement)).first()
            if row is None:
                raise LookupError(f'Form "{key}" is not published; install the "{SAMPLE}" sample first (--install).')
            spec = FormDefinitionSpec.model_validate({**row.definition, "version": row.version, "status": row.status})
            self._definitions[key] = (row, spec)
        return self._definitions[key]

    async def _copy_file(self, legacy_id: str, upload_id: str, filename: str, owner: str) -> Optional[dict[str, Any]]:
        file_id = migrated_id("upload", upload_id)
        row = await self.session.get(FormFile, file_id)
        if row is None:
            legacy = await self.legacy_files.fetch(upload_id)
            if legacy is None or not legacy.data:
                self.report.warn(legacy_id, f"upload {upload_id} ({filename}) was not found; left out")
                return None
            try:
                content_type = inspect_upload(legacy.data)
            except InvalidUploadError:
                content_type = legacy.content_type or "application/octet-stream"
                self.report.warn(legacy_id, f"upload {upload_id} ({filename}) is not a PDF or image; kept as {content_type}")
            sha256 = hashlib.sha256(legacy.data).hexdigest()
            row = FormFile(
                id=file_id, s3_key="", filename=legacy.filename or filename, content_type=content_type,
                size=len(legacy.data), sha256=sha256, created_by=owner,
            )
            if not self.options.dry_run:
                if self.files is None:
                    raise RuntimeError("S3 is not configured: the uploads cannot be copied.")
                row.s3_key = self.files.photo_key(sha256, content_type, folder="forms")
                await self.files.put(row.s3_key, legacy.data, content_type, uploaded_by=owner)
                self.session.add(row)
                self.report.files_copied += 1
        ref = FileRef(id=row.id, filename=row.filename, content_type=row.content_type, size=row.size)
        return ref.model_dump(by_alias=True, mode="json")

    def _instance(
        self,
        instance_id: uuid.UUID,
        definition: FormDefinition,
        state: str,
        data: dict[str, Any],
        events: list[MigratedEvent],
        *,
        legacy: Optional[dict[str, Any]] = None,
        legacy_id: str,
        parent: Optional[FormInstance] = None,
    ) -> FormInstance:
        instance = FormInstance(
            id=instance_id, form_key=definition.form_key, form_version=definition.version, state=state, data=data,
            organization=parent.organization if parent else self.options.organization,
            parent_id=parent.id if parent else None, parent_form_key=parent.form_key if parent else None,
            created_by=events[0].actor, updated_by=events[-1].actor,
            created_at=events[0].occurred_at, updated_at=events[-1].occurred_at,
        )
        origin = {"collection": LEGACY_COLLECTION, "id": legacy_id}
        for index, event in enumerate(events):
            payload: dict[str, Any] = {"data": data, "migratedFrom": origin}
            if parent is not None:
                payload["parentId"] = str(parent.id)
            if index == 0 and legacy is not None:
                payload["legacy"] = legacy
            self.session.add(
                FormEvent(
                    instance_id=instance.id, form_key=instance.form_key, form_version=instance.form_version,
                    payload=payload, **event.model_dump(),
                )
            )
        self.session.add(instance)
        return instance

    def _check(
        self, spec: FormDefinitionSpec, data: dict[str, Any], state: str, owner: str, legacy_id: str, label: str
    ) -> Optional[dict[str, Any]]:
        """`data` after the form's rules, or None when it is invalid and must not be written."""
        user = UserContext(id=owner, organization=self.options.organization)
        data, hidden = apply_rules(spec, data, user=user)
        # A record past its editable states was submitted: it has to be complete.
        strict = state not in (spec.workflow.editable_states or [])
        errors = validate_data(spec, data, hidden, user=user, strict=strict)
        if errors:
            self.report.invalid[f"{legacy_id}{label}"] = errors
            if not self.options.allow_invalid:
                return None
        return data

    async def migrate(self, document: Mapping[str, Any]) -> None:
        record = LegacyAccreditation.model_validate(document)
        legacy_id = record.id
        instance_id = migrated_id("alkuistore", legacy_id)
        if await self.session.get(FormInstance, instance_id) is not None:
            self.report.skipped.append(legacy_id)
            return
        definition, spec = await self.definition(FORM)
        warnings: list[str] = []
        state, events = legacy_workflow(record, warnings)
        for event in events:
            event.actor = self.user(event.actor)
        owner = events[0].actor

        files = {}
        for name, (upload_id, filename) in legacy_file_refs(document).items():
            if (ref := await self._copy_file(legacy_id, upload_id, filename, owner)) is not None:
                files[name] = ref
        issues = (spec.data.properties.get("sbccIssues") or {}).get("items", {}).get("enum")
        data = accreditation_data(document, files=files, sbcc_issues=issues, tz=self.options.timezone, warnings=warnings)
        for message in warnings:
            self.report.warn(legacy_id, message)
        data = self._check(spec, data, state, owner, legacy_id, "")
        if data is None:
            await self.session.rollback()
            return

        approvals = {approval.level: approval for approval in record.approvals()}
        review = review_data(approvals.get(1))
        review_events: list[MigratedEvent] = []
        if review is not None:
            review_row, review_spec = await self.definition(REVIEW_FORM)
            first = approvals[1]
            reviewer = self.user(first.approved_by) if first.approved_by else owner
            at = first.approved_at or events[-1].occurred_at
            review_events = [
                MigratedEvent(event_type="created", actor=reviewer, to_state="draft", occurred_at=at),
                MigratedEvent(event_type="submitted", action="submit", from_state="draft", to_state="completed", actor=reviewer, occurred_at=at),
            ]
            review = self._check(review_spec, review, "completed", reviewer, legacy_id, " (approval1)")

        if self.options.dry_run:
            self.report.migrated.append(legacy_id)
            return
        parent = self._instance(
            instance_id, definition, state, data, events, legacy=json_safe(document), legacy_id=legacy_id
        )
        if review is not None:
            self._instance(
                migrated_id("approval1", legacy_id), review_row, "completed", review, review_events,
                legacy_id=legacy_id, parent=parent,
            )
        await self.session.commit()
        self.report.migrated.append(legacy_id)


async def install(session: AsyncSession, organization: Optional[str]) -> list[str]:
    """Install the accreditation sample for `organization` (forms already there are kept)."""
    from smartai.server.forms.samples import install_sample

    installer = UserContext(id="migration", organization=organization, is_admin=True, is_designer=True)
    result = await install_sample(FormService(session), SAMPLE, installer)
    return result.installed


async def run(
    options: MigrationOptions, *, ids: Sequence[str] = (), legacy_type: str = LEGACY_TYPE, do_install: bool = False
) -> MigrationReport:
    from smartai.connection.mongodb_manager import MongoDBManager
    from smartai.connection.postgres_manager import PostgreSQLManager
    from smartai.connection.storage_manager import AWSS3Manager
    from smartai.core.settings import get_base_settings
    from smartai.server.forms.models import upgrade_form_tables

    settings = get_base_settings()
    pg = PostgreSQLManager(settings.postgres)
    mongo = MongoDBManager()
    report = MigrationReport()
    try:
        await pg.init_db(upgrade_form_tables)
        await mongo.connect()
        s3 = AWSS3Manager(settings)
        if not options.dry_run:
            await s3.ensure_bucket()
        if do_install and not options.dry_run:
            async with pg.session() as session:
                logger.info("installed %s", await install(session, options.organization) or "nothing new")
        query: dict[str, Any] = {"type": legacy_type}
        if ids:
            from bson import ObjectId

            query["_id"] = {"$in": [ObjectId(i) if ObjectId.is_valid(i) else i for i in ids]}
        legacy_files = GridFsFiles(mongo.database)
        async for document in mongo.database[LEGACY_COLLECTION].find(query):
            async with pg.session() as session:
                migrator = AccreditationMigrator(
                    session, files=s3, legacy_files=legacy_files, options=options, report=report
                )
                try:
                    await migrator.migrate(document)
                except LookupError:
                    raise
                except Exception as exc:  # one bad document must not stop the others
                    logger.exception("could not migrate %s", document.get("_id"))
                    report.warn(str(document.get("_id")), f"failed: {exc}")
    finally:
        await mongo.close()
        await pg.close()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--organization", help="Casdoor organisation the applications belong to")
    parser.add_argument("--install", action="store_true", help="install the accreditation sample first if it is missing")
    parser.add_argument("--dry-run", action="store_true", help="read, convert and validate; write nothing")
    parser.add_argument("--user-map", help="JSON file mapping legacy user ids to Casdoor user ids")
    parser.add_argument("--id", action="append", default=[], help="migrate only this legacy document (repeatable)")
    parser.add_argument("--type", default=LEGACY_TYPE, help="legacy document type (default: accreditation)")
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE, help="time zone the legacy dates were picked in")
    parser.add_argument("--allow-invalid", action="store_true", help="write records that do not validate (reported)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    user_map: dict[str, str] = {}
    if args.user_map:
        with open(args.user_map, encoding="utf-8") as handle:
            user_map = {str(key): str(value) for key, value in json.load(handle).items()}
    options = MigrationOptions(
        organization=args.organization, timezone=args.timezone, user_map=user_map,
        allow_invalid=args.allow_invalid, dry_run=args.dry_run,
    )
    report = asyncio.run(run(options, ids=args.id, legacy_type=args.type, do_install=args.install))
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
