"""The pure parts of the form engine: rules, validation and authorization.

Nothing here touches the database, so the same functions serve a request, a
background worker or a test. The rule pass mirrors `ui/src/forms/rules.ts`; the
server's result is the authoritative one.
"""

from __future__ import annotations

import copy
from io import BytesIO
from typing import Any, Iterable, Mapping, Optional

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as SchemaValidationError

from smartai.auth.permissions import application_name, granted
from smartai.auth.userModel import User
from smartai.server.forms.constants import (
    DESIGN_PERMISSION,
    DESIGNER_ROLES,
    DOCUMENT_SIGNATURES,
    GLOBAL_ORGANIZATIONS,
    IMAGE_CONTENT_TYPES,
    REFERENCE_COMPONENTS,
)
from smartai.server.forms.exceptions import InvalidUploadError
from smartai.server.forms.expressions import EvalContext, evaluate, get_path, is_empty, truthy
from smartai.server.forms.schemas import (
    Authorization,
    DataSource,
    FormDefinitionSpec,
    Transition,
    UserContext,
)

#: Hiding a field can change a calculation, which can change what is hidden.
MAX_RULE_PASSES = 5
FORM_ERROR_KEY = "_form"
REQUIRED_MESSAGE = "This field is required."


# ── users ─────────────────────────────────────────────────────────────────────


def _names(values: Any) -> list[str]:
    """Role/group names from a claim holding strings or `{"name": ...}` objects."""
    names: list[str] = []
    for value in values or []:
        name = value.get("name") if isinstance(value, Mapping) else value
        if name:
            names.append(str(name))
    return names


def _group_names(values: Any) -> list[str]:
    """Casdoor writes groups as `org/group`: match either spelling in authorizations."""
    names: list[str] = []
    for name in _names(values):
        for candidate in (name, name.rpartition("/")[2]):
            if candidate and candidate not in names:
                names.append(candidate)
    return names


def user_context(user: User) -> UserContext:
    """The caller as the form engine sees them, from Casdoor or mobile token claims."""
    claims = user.model_dump()
    roles = _names(claims.get("roles"))
    permissions = _names(claims.get("permissions"))
    sub = claims.get("sub") or claims.get("id") or claims.get("name") or claims.get("username")
    lowered = {role.lower() for role in roles}
    is_admin = bool(claims.get("isAdmin")) or "admin" in lowered
    return UserContext(
        id=str(sub or ""),
        name=claims.get("displayName") or claims.get("name") or claims.get("username"),
        username=claims.get("preferred_username") or claims.get("name") or claims.get("username"),
        # Casdoor tokens carry `owner`; this API's mobile tokens `organization`.
        organization=claims.get("owner") or claims.get("organization") or None,
        roles=roles,
        groups=_group_names(claims.get("groups")),
        permissions=permissions,
        is_admin=is_admin,
        is_designer=is_admin or bool(lowered & DESIGNER_ROLES) or DESIGN_PERMISSION in permissions,
    )


# ── organisations ─────────────────────────────────────────────────────────────


def manages_all_organizations(user: UserContext) -> bool:
    """An administrator of a global organisation (or of a deployment without organisations)."""
    return user.is_admin and (user.organization is None or user.organization in GLOBAL_ORGANIZATIONS)


def in_organization(organization: Optional[str], user: UserContext) -> bool:
    """Whether something owned by `organization` (`None`: shared) is visible to `user`."""
    return organization is None or organization == user.organization or manages_all_organizations(user)


def can_design(user: UserContext) -> bool:
    return user.is_admin or user.is_designer or has_grant(user, "forms", "design")


def has_grant(user: UserContext, resource: str, action: str, sub: Optional[str] = None) -> bool:
    """A Casdoor permission `<org>:<app>:<resource>[:<sub>]:<action>` the user holds."""
    return bool(user.grants) and granted(user.grants, user.organization, application_name(), resource, action, sub)


# ── data helpers ──────────────────────────────────────────────────────────────


def clean(value: Any) -> Any:
    """Drop `None` and `""` from objects: an untouched input is an absent value."""
    if isinstance(value, Mapping):
        return {k: clean(v) for k, v in value.items() if v is not None and v != ""}
    if isinstance(value, list):
        return [clean(item) for item in value]
    return value


def set_path(data: dict[str, Any], path: str, value: Any) -> None:
    """Set `a.b` in nested dicts; a `None` value removes the key."""
    *parents, leaf = path.split(".")
    target: Any = data
    for part in parents:
        if not isinstance(target.get(part), dict):
            if value is None:
                return
            target[part] = {}
        target = target[part]
    if value is None:
        target.pop(leaf, None)
    else:
        target[leaf] = value


def references(spec: FormDefinitionSpec, data: Mapping[str, Any]) -> list[tuple[str, str, Any]]:
    """Every linked-record value in `data`: `(path, referenced form key, value)`.

    Covers `reference` fields and `reference` columns of tables; empty values are skipped.
    """
    found: list[tuple[str, str, Any]] = []
    for field in spec.ui.fields:
        if field.component in REFERENCE_COMPONENTS:
            value = get_path(data, field.name)
            if not is_empty(value):
                found.append((field.name, str(field.props.get("form")), value))
        columns = [column for column in field.columns or [] if column.component in REFERENCE_COMPONENTS]
        rows = get_path(data, field.name) if columns else None
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                continue
            for column in columns:
                value = row.get(column.name)
                if not is_empty(value):
                    found.append((f"{field.name}.{index}.{column.name}", str(column.props.get("form")), value))
    return found


def _connection_source(source: Optional[DataSource]) -> Optional[DataSource]:
    return source if source is not None and source.type == "connection" and source.verify else None


def lookups(spec: FormDefinitionSpec, data: Mapping[str, Any]) -> list[tuple[str, DataSource, list[str]]]:
    """Every value in `data` a connection has to vouch for: `(path, source, values)`.

    Covers fields (and table columns) whose options come from a connection, and
    fields with a `lookup` validator; empty values are skipped.
    """

    def values(value: Any) -> list[str]:
        items = value if isinstance(value, list) else [value]
        return [str(item) for item in items if not is_empty(item) and not isinstance(item, (dict, list))]

    found: list[tuple[str, DataSource, list[str]]] = []
    for field in spec.ui.fields:
        for source in (_connection_source(field.data_source), _connection_source(field.lookup)):
            if source is not None and (wanted := values(get_path(data, field.name))):
                found.append((field.name, source, wanted))
        columns = [c for c in field.columns or [] if _connection_source(c.data_source) is not None]
        rows = get_path(data, field.name) if columns else None
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                continue
            for column in columns:
                if wanted := values(row.get(column.name)):
                    found.append((f"{field.name}.{index}.{column.name}", column.data_source, wanted))
    return found


def _context(data: dict[str, Any], previous: Mapping[str, Any], user: UserContext) -> EvalContext:
    context = EvalContext.model_construct(
        current=data, previous=dict(previous), initial=dict(previous), user=user.model_dump()
    )
    return context


# ── rules ─────────────────────────────────────────────────────────────────────


def apply_rules(
    spec: FormDefinitionSpec,
    data: Mapping[str, Any],
    *,
    previous: Optional[Mapping[str, Any]] = None,
    user: UserContext,
) -> tuple[dict[str, Any], set[str]]:
    """Run the calculation and visibility rules over `data`.

    Returns the resulting data — calculated fields recomputed, whatever the
    client sent for them; hidden fields removed — and the hidden field names.
    """
    previous = previous or {}
    data = clean(copy.deepcopy(dict(data)))
    context = _context(data, previous, user)
    rules = spec.compiled_rules()
    calculations = spec.calculation_order()
    visibility = [rule for rule in rules if rule.type == "visibility"]

    for rule in rules:
        if rule.type == "calculation" and rule.mode == "default":
            untouched = is_empty(get_path(data, rule.target)) and is_empty(get_path(previous, rule.target))
            if untouched and (rule.when is None or truthy(evaluate(rule.when, context))):
                set_path(data, rule.target, evaluate(rule.expression, context))

    hidden: set[str] = set()
    for _ in range(MAX_RULE_PASSES):
        for rule in calculations:
            if rule.target in hidden:
                continue
            if rule.when is None or truthy(evaluate(rule.when, context)):
                set_path(data, rule.target, evaluate(rule.expression, context))
        now_hidden = {rule.target for rule in visibility if not truthy(evaluate(rule.when, context))}
        removed = False
        for target in now_hidden:
            if get_path(data, target) is not None:
                set_path(data, target, None)
                removed = True
        settled = now_hidden == hidden and not removed
        hidden = now_hidden
        if settled:
            break
    return data, hidden


# ── validation ────────────────────────────────────────────────────────────────


def _without_required(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: _without_required(v) for k, v in schema.items() if k != "required"}
    if isinstance(schema, list):
        return [_without_required(item) for item in schema]
    return schema


def _message(error: SchemaValidationError) -> str:
    limit = error.validator_value
    messages = {
        "minLength": f"Must be at least {limit} characters.",
        "maxLength": f"Must be at most {limit} characters.",
        "minimum": f"Must be at least {limit}.",
        "maximum": f"Must be at most {limit}.",
        "exclusiveMinimum": f"Must be more than {limit}.",
        "exclusiveMaximum": f"Must be less than {limit}.",
        "minItems": f"Add at least {limit}.",
        "maxItems": f"No more than {limit} allowed.",
        "enum": "Not one of the allowed values.",
        "pattern": "Not in the expected format.",
        "format": f"Not a valid {limit}.",
        "type": f"Must be of type {limit}.",
    }
    return messages.get(str(error.validator), error.message)


def validate_data(
    spec: FormDefinitionSpec,
    data: Mapping[str, Any],
    hidden: Iterable[str] = (),
    *,
    previous: Optional[Mapping[str, Any]] = None,
    user: UserContext,
    strict: bool = True,
) -> dict[str, list[str]]:
    """Errors by field path (empty when valid).

    `strict=False` is for saving a draft: values must still have the right type
    and format, but nothing is required yet and the validation rules wait.
    """
    hidden = set(hidden)
    schema = copy.deepcopy(spec.data.json_schema)
    if strict:
        schema["required"] = [name for name in schema.get("required", []) if name not in hidden]
    else:
        schema = _without_required(schema)

    errors: dict[str, list[str]] = {}

    def add(path: str, message: str) -> None:
        bucket = errors.setdefault(path or FORM_ERROR_KEY, [])
        if message not in bucket:
            bucket.append(message)

    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    for error in validator.iter_errors(dict(data)):
        path = ".".join(str(part) for part in error.absolute_path)
        if error.validator == "required" and isinstance(error.instance, Mapping):
            for name in error.validator_value:
                if name not in error.instance:
                    add(f"{path}.{name}" if path else name, REQUIRED_MESSAGE)
        else:
            add(path, _message(error))

    if strict:
        context = _context(dict(data), previous or {}, user)
        for rule in spec.compiled_rules():
            if rule.type != "validation" or rule.target in hidden:
                continue
            if rule.when is not None and not truthy(evaluate(rule.when, context)):
                continue
            check = rule.rule if rule.rule is not None else rule.expression
            if isinstance(check, Mapping) and "required" in check:
                failed = bool(check["required"]) and is_empty(get_path(data, rule.target))
                fallback = REQUIRED_MESSAGE
            else:
                failed = not truthy(evaluate(check, context))
                fallback = "This value is not valid."
            if failed:
                add(rule.target, rule.message or fallback)
    return errors


# ── authorization ─────────────────────────────────────────────────────────────


def authorize(
    authorization: Optional[Authorization],
    user: UserContext,
    *,
    owner_id: Optional[str] = None,
    data: Optional[Mapping[str, Any]] = None,
    ignore_data: bool = False,
) -> bool:
    """Whether `user` satisfies `authorization` (`None` allows everyone signed in).

    `ignore_data` treats conditions on the form data as met — for questions asked
    about a form as a whole rather than about one instance.
    """
    if authorization is None:
        return True
    a = authorization

    def nested(node: Authorization) -> bool:
        return authorize(node, user, owner_id=owner_id, data=data, ignore_data=ignore_data)

    checks: list[bool] = []
    if a.role is not None:
        checks.append(a.role in user.roles)
    if a.group is not None:
        checks.append(a.group in user.groups)
    if a.user is not None:
        checks.append(a.user == user.id)
    if a.roles is not None:
        checks.append(bool(set(a.roles) & set(user.roles)))
    if a.groups is not None:
        checks.append(bool(set(a.groups) & set(user.groups)))
    if a.users is not None:
        checks.append(user.id in a.users)
    if a.owner is not None:
        checks.append((owner_id is not None and owner_id == user.id) == a.owner)
    if a.expression is not None and not ignore_data:
        checks.append(truthy(evaluate(a.expression, _context(dict(data or {}), {}, user))))
    if a.any is not None:
        checks.append(any(nested(node) for node in a.any))
    if a.all is not None:
        checks.append(all(nested(node) for node in a.all))
    return all(checks)


def can_create(spec: FormDefinitionSpec, user: UserContext) -> bool:
    return user.is_admin or has_grant(user, spec.id, "write") or authorize(spec.permissions.create, user, owner_id=user.id)


def can_edit(
    spec: FormDefinitionSpec, user: UserContext, *, state: str, owner_id: str, data: Mapping[str, Any]
) -> bool:
    if state not in (spec.workflow.editable_states or []):
        return False
    if user.is_admin or has_grant(user, spec.id, "update"):
        return True
    if spec.permissions.edit is None:
        return owner_id == user.id
    return authorize(spec.permissions.edit, user, owner_id=owner_id, data=data)


def can_transition(
    spec: FormDefinitionSpec,
    transition: Transition,
    user: UserContext,
    *,
    state: str,
    owner_id: str,
    data: Mapping[str, Any],
) -> bool:
    if state not in transition.sources:
        return False
    if transition.when is not None and not truthy(evaluate(transition.when, _context(dict(data), {}, user))):
        return False
    if user.is_admin or has_grant(user, spec.id, transition.action):
        return True
    authorization = spec.transition_authorization(transition)
    if authorization is None:
        # Unspecified: the owner moves their own draft on; later steps are admin-only.
        return state in (spec.workflow.editable_states or []) and owner_id == user.id
    return authorize(authorization, user, owner_id=owner_id, data=data)


def sees_all_instances(spec: FormDefinitionSpec, user: UserContext) -> bool:
    """Reviewers and admins see every instance of a form; everyone else their own."""
    if user.is_admin or any(has_grant(user, spec.id, action) for action in ("read", "review", "approve")):
        return True
    if spec.permissions.view is not None:
        return authorize(spec.permissions.view, user, ignore_data=True)
    named = [spec.transition_authorization(transition) for transition in spec.workflow.transitions]
    return any(
        authorization is not None and authorize(authorization, user, ignore_data=True)
        for authorization in named
    )


# ── uploads ───────────────────────────────────────────────────────────────────


def inspect_image(data: bytes) -> str:
    """The content type of `data` if it is an image we accept, judged by its bytes
    rather than by what the client claimed. Raises `InvalidUploadError` otherwise."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(BytesIO(data)) as image:
            image_format = image.format
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise InvalidUploadError("The file is not a readable image.") from exc
    content_type = IMAGE_CONTENT_TYPES.get(image_format or "")
    if content_type is None:
        allowed = ", ".join(sorted(IMAGE_CONTENT_TYPES))
        raise InvalidUploadError(f"Unsupported image format {image_format}; use one of {allowed}.")
    return content_type


def inspect_upload(data: bytes) -> str:
    """The content type of an uploaded file: a document we accept (PDF), else an
    image as `inspect_image` judges it. Raises `InvalidUploadError` otherwise."""
    for signature, content_type in DOCUMENT_SIGNATURES.items():
        if data.startswith(signature):
            return content_type
    return inspect_image(data)
