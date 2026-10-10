"""`/forms` — form definitions, the runtime projection, instances, workflow and images.

    GET  /forms                                   forms the caller can use
    POST /forms                                   create a draft definition
    GET  /forms/spec                              JSON Schema of the Form Definition Language
    GET  /forms/me                                the caller and what they may do (navigation)
    GET  /forms/inbox                             instances waiting for the caller, across forms
    GET  /forms/mine                              the caller's own instances, across forms
    GET  /forms/samples                           ready-made sets of linked forms
    POST /forms/samples/{name}                    install one into the caller's organisation
    GET  /forms/{id}                              latest published definition (?version=)
    PUT  /forms/{id}                              change the draft / start the next version
    GET  /forms/{id}/versions/{version}
    POST /forms/{id}/versions/{version}/publish
    GET  /forms/{id}/runtime                      everything a client needs, resolved for the caller
    GET  /forms/{id}/ui                           the UI part only
    GET|POST /forms/{id}/instances                (?parent_id= : the sub-form records of an instance)
    GET|PATCH|DELETE /forms/{id}/instances/{instance}
    POST /forms/{id}/instances/{instance}/submit
    GET  /forms/{id}/instances/{instance}/workflow
    POST /forms/{id}/instances/{instance}/transitions/{action}
    POST /forms/files                             upload images and PDF documents
    GET  /forms/files/{file}  and  /content
"""

import uuid
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, Response, UploadFile, status

from smartai.auth.admin.dependencies import schedule_default_access
from smartai.core.dependencies import SettingsDepends
from smartai.server.forms.constants import SUBMIT_ACTION
from smartai.server.forms.dependencies import FormServiceDep, FormUserDep, get_form_user
from smartai.server.forms.exceptions import (
    FormError,
    FormNotFoundError,
    FormPermissionError,
    FormValidationError,
    InvalidUploadError,
    TransitionNotAllowedError,
    VersionConflictError,
)
from smartai.server.forms.schemas import (
    FileRef,
    FormDefinitionSpec,
    FormSummary,
    FormUI,
    Inbox,
    InstanceCreate,
    InstanceList,
    InstanceOut,
    InstanceUpdate,
    Me,
    RuntimeForm,
    TransitionRequest,
    WorkflowStatus,
    definition_schema,
)
from smartai.server.forms.samples import SampleBundle, SampleInstallResult, install_sample, list_samples

router = APIRouter(
    prefix="/forms",
    tags=["forms"],
    dependencies=[Depends(get_form_user)],
)


def _http_error(exc: FormError) -> HTTPException:
    if isinstance(exc, FormValidationError):
        return HTTPException(
            422, detail={"message": str(exc), "errors": exc.errors}
        )
    codes: dict[type[FormError], int] = {
        FormNotFoundError: status.HTTP_404_NOT_FOUND,
        FormPermissionError: status.HTTP_403_FORBIDDEN,
        VersionConflictError: status.HTTP_409_CONFLICT,
        TransitionNotAllowedError: status.HTTP_409_CONFLICT,
        InvalidUploadError: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    }
    return HTTPException(codes.get(type(exc), status.HTTP_400_BAD_REQUEST), detail=str(exc))


# ── definitions ───────────────────────────────────────────────────────────────


@router.get("", response_model=list[FormSummary])
async def list_forms(service: FormServiceDep, user: FormUserDep):
    """Forms of the caller's organisation (and shared ones), with what the caller may
    do with each; their designers also see drafts."""
    return await service.list_forms(user)


@router.post("", response_model=FormDefinitionSpec, status_code=status.HTTP_201_CREATED)
async def create_form(
    definition: FormDefinitionSpec,
    service: FormServiceDep,
    user: FormUserDep,
    request: Request,
    background: BackgroundTasks,
):
    """Create a form as a draft (version 1). Publish it to make it usable.

    The form also gets its default access in Casdoor: viewer, data entry,
    reviewer, approver and manager roles with their permissions, and a team group
    (`auth.access.auto_provision`)."""
    try:
        created = await service.create_definition(definition, user)
    except FormError as exc:
        raise _http_error(exc)
    schedule_default_access(
        request, background, kind="form", resource=created.id, display_name=created.metadata.name,
        organization=user.organization,
    )
    return created


@router.get("/spec")
async def get_form_spec() -> dict[str, Any]:
    """The Form Definition Language as a JSON Schema — the contract designers and renderers build on."""
    return definition_schema()


# ── the caller ────────────────────────────────────────────────────────────────


@router.get("/me", response_model=Me)
async def get_me(service: FormServiceDep, user: FormUserDep):
    """The caller as the form engine sees them — organisation, roles, groups — and
    whether they may design forms. Roles, groups and permissions come from Casdoor."""
    return service.me(user)


@router.get("/inbox", response_model=Inbox)
async def get_inbox(service: FormServiceDep, user: FormUserDep, limit: int = Query(50, ge=1, le=200)):
    """Instances in the caller's organisation where they can take a workflow step now."""
    return await service.inbox(user, limit=limit)


@router.get("/mine", response_model=Inbox)
async def get_my_instances(
    service: FormServiceDep, user: FormUserDep, state: Optional[str] = None, limit: int = Query(50, ge=1, le=200)
):
    """Everything the caller started, across forms, with the steps open to them."""
    return await service.my_instances(user, state=state, limit=limit)


# ── samples ───────────────────────────────────────────────────────────────────


@router.get("/samples", response_model=list[SampleBundle])
async def get_samples():
    """Ready-made sets of linked forms, e.g. a patient profile with its lab requests."""
    return list_samples()


@router.post("/samples/{name}", response_model=SampleInstallResult, status_code=status.HTTP_201_CREATED)
async def post_sample(name: str, service: FormServiceDep, user: FormUserDep):
    """Create and publish a sample's forms for the caller's organisation (designers).
    Forms whose id already exists are skipped."""
    try:
        return await install_sample(service, name, user)
    except FormError as exc:
        raise _http_error(exc)


# ── files ─────────────────────────────────────────────────────────────────────


@router.post("/files", response_model=list[FileRef], status_code=status.HTTP_201_CREATED)
async def upload_files(
    files: Annotated[list[UploadFile], File(description="One or more images or PDF documents")],
    service: FormServiceDep,
    user: FormUserDep,
    settings: SettingsDepends,
):
    """Store images or PDF documents and return the references to put in the form data."""
    if len(files) > settings.forms.max_files_per_request:
        raise HTTPException(
            413,
            detail=f"At most {settings.forms.max_files_per_request} files per request.",
        )
    stored: list[FileRef] = []
    try:
        for upload in files:
            # One byte more than allowed is enough to know the file is too large.
            data = await upload.read(settings.max_image_bytes + 1)
            stored.append(await service.store_file(upload.filename or "", data, user))
    except FormError as exc:
        raise _http_error(exc)
    return stored


@router.get("/files/{file_id}", response_model=FileRef)
async def get_file(file_id: uuid.UUID, service: FormServiceDep):
    try:
        return await service.get_file(file_id)
    except FormError as exc:
        raise _http_error(exc)


@router.get("/files/{file_id}/content")
async def get_file_content(file_id: uuid.UUID, service: FormServiceDep) -> Response:
    """The file itself. Clients fetch it with their token and show it from a blob URL."""
    try:
        ref, data = await service.read_file(file_id)
    except FormError as exc:
        raise _http_error(exc)
    return Response(
        content=data,
        media_type=ref.content_type,
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )


# ── one form ──────────────────────────────────────────────────────────────────


@router.get("/{form_id}", response_model=FormDefinitionSpec)
async def get_form(form_id: str, service: FormServiceDep, user: FormUserDep, version: Optional[int] = None):
    try:
        return await service.get_definition(form_id, user, version)
    except FormError as exc:
        raise _http_error(exc)


@router.put("/{form_id}", response_model=FormDefinitionSpec)
async def save_form(form_id: str, definition: FormDefinitionSpec, service: FormServiceDep, user: FormUserDep):
    """Update the draft. If the latest version is published, this starts the next
    version as a draft — published versions never change."""
    try:
        return await service.save_definition(form_id, definition, user)
    except FormError as exc:
        raise _http_error(exc)


@router.get("/{form_id}/versions/{version}", response_model=FormDefinitionSpec)
async def get_form_version(form_id: str, version: int, service: FormServiceDep, user: FormUserDep):
    try:
        return await service.get_definition(form_id, user, version)
    except FormError as exc:
        raise _http_error(exc)


@router.post("/{form_id}/versions/{version}/publish", response_model=FormDefinitionSpec)
async def publish_form_version(form_id: str, version: int, service: FormServiceDep, user: FormUserDep):
    try:
        return await service.publish(form_id, version, user)
    except FormError as exc:
        raise _http_error(exc)


@router.get("/{form_id}/runtime", response_model=RuntimeForm)
async def get_form_runtime(
    form_id: str,
    service: FormServiceDep,
    user: FormUserDep,
    mode: Literal["edit", "view"] = "edit",
    instance_id: Optional[uuid.UUID] = None,
    version: Optional[int] = None,
    parent_id: Optional[uuid.UUID] = None,
):
    """The form as this user should see it: schema, UI, rules, their permissions
    and the workflow actions open to them — for a new instance or an existing one.
    `parent_id`: a new sub-form record of that instance."""
    try:
        return await service.runtime(
            form_id, user, mode=mode, instance_id=instance_id, version=version, parent_id=parent_id
        )
    except FormError as exc:
        raise _http_error(exc)


@router.get("/{form_id}/ui", response_model=FormUI)
async def get_form_ui(form_id: str, service: FormServiceDep, user: FormUserDep):
    try:
        return await service.get_ui(form_id, user)
    except FormError as exc:
        raise _http_error(exc)


# ── instances ─────────────────────────────────────────────────────────────────


@router.get("/{form_id}/instances", response_model=InstanceList)
async def list_instances(
    form_id: str,
    service: FormServiceDep,
    user: FormUserDep,
    state: Optional[str] = None,
    mine: bool = False,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    parent_id: Optional[uuid.UUID] = None,
):
    """The caller's instances; reviewers and administrators see everyone's. With
    `parent_id`: the sub-form records of that instance, for everyone who sees it."""
    try:
        return await service.list_instances(
            form_id, user, state=state, mine=mine, limit=limit, offset=offset, parent_id=parent_id
        )
    except FormError as exc:
        raise _http_error(exc)


@router.post("/{form_id}/instances", response_model=InstanceOut, status_code=status.HTTP_201_CREATED)
async def create_instance(form_id: str, payload: InstanceCreate, service: FormServiceDep, user: FormUserDep):
    """Start filling in the latest published version. Saved as a draft: nothing is required yet."""
    try:
        return await service.create_instance(form_id, payload, user)
    except FormError as exc:
        raise _http_error(exc)


@router.get("/{form_id}/instances/{instance_id}", response_model=InstanceOut)
async def get_instance(form_id: str, instance_id: uuid.UUID, service: FormServiceDep, user: FormUserDep):
    try:
        return await service.get_instance(form_id, instance_id, user)
    except FormError as exc:
        raise _http_error(exc)


@router.patch("/{form_id}/instances/{instance_id}", response_model=InstanceOut)
async def update_instance(
    form_id: str, instance_id: uuid.UUID, payload: InstanceUpdate, service: FormServiceDep, user: FormUserDep
):
    try:
        return await service.update_instance(form_id, instance_id, payload, user)
    except FormError as exc:
        raise _http_error(exc)


@router.delete("/{form_id}/instances/{instance_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_instance(form_id: str, instance_id: uuid.UUID, service: FormServiceDep, user: FormUserDep):
    """Delete an instance while it is still editable. Refused (409) while records
    belong to it or a sibling record links to it."""
    try:
        await service.delete_instance(form_id, instance_id, user)
    except FormError as exc:
        raise _http_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{form_id}/instances/{instance_id}/submit", response_model=InstanceOut)
async def submit_instance(
    form_id: str,
    instance_id: uuid.UUID,
    service: FormServiceDep,
    user: FormUserDep,
    payload: Optional[TransitionRequest] = None,
):
    """Validate the data in full and run the workflow's `submit` transition."""
    try:
        return await service.transition(form_id, instance_id, SUBMIT_ACTION, payload or TransitionRequest(), user)
    except FormError as exc:
        raise _http_error(exc)


@router.get("/{form_id}/instances/{instance_id}/workflow", response_model=WorkflowStatus)
async def get_instance_workflow(form_id: str, instance_id: uuid.UUID, service: FormServiceDep, user: FormUserDep):
    """Current state, the transitions open to the caller, and the event history."""
    try:
        return await service.workflow_status(form_id, instance_id, user)
    except FormError as exc:
        raise _http_error(exc)


@router.post("/{form_id}/instances/{instance_id}/transitions/{action}", response_model=InstanceOut)
async def run_transition(
    form_id: str,
    instance_id: uuid.UUID,
    action: str,
    service: FormServiceDep,
    user: FormUserDep,
    payload: Optional[TransitionRequest] = None,
):
    try:
        return await service.transition(form_id, instance_id, action, payload or TransitionRequest(), user)
    except FormError as exc:
        raise _http_error(exc)
