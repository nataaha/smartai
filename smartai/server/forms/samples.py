"""Ready-made sets of linked forms that designers can install into their organisation.

A sample is a folder under `spec/samples/` with a `bundle.json` manifest and one
definition per form. Installing creates and publishes each form in manifest order
(sub-forms before the forms that link to them); forms whose id is taken are skipped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from smartai.server.forms.exceptions import FormNotFoundError, FormPermissionError
from smartai.server.forms.schemas import FormDefinitionSpec, UserContext
from smartai.server.forms.utils import can_design

SAMPLES_DIR = Path(__file__).parent / "spec" / "samples"


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class SampleBundle(_CamelModel):
    id: str = ""
    name: str
    description: Optional[str] = None
    #: The form people start from (e.g. the patient profile).
    main: str
    #: Form ids, in the order they are installed.
    forms: list[str]


class SampleInstallResult(_CamelModel):
    sample: str
    installed: list[str] = Field(default_factory=list)
    #: Forms that already existed and were left as they are.
    skipped: list[str] = Field(default_factory=list)
    main: str


def list_samples() -> list[SampleBundle]:
    bundles: list[SampleBundle] = []
    for manifest in sorted(SAMPLES_DIR.glob("*/bundle.json")):
        bundle = SampleBundle.model_validate_json(manifest.read_text())
        bundles.append(bundle.model_copy(update={"id": manifest.parent.name}))
    return bundles


def load_sample(name: str) -> tuple[SampleBundle, list[FormDefinitionSpec]]:
    bundle = next((item for item in list_samples() if item.id == name), None)
    if bundle is None:
        raise FormNotFoundError(f"There is no sample {name}.")
    folder = SAMPLES_DIR / name
    specs = [
        FormDefinitionSpec.model_validate(json.loads((folder / f"{form}.json").read_text()))
        for form in bundle.forms
    ]
    return bundle, specs


async def install_sample(service, name: str, user: UserContext) -> SampleInstallResult:
    """Create and publish the sample's forms for the caller's organisation.

    `service` is a `FormService` (not imported here to keep the import graph acyclic).
    """
    if not can_design(user):
        raise FormPermissionError("Only form designers can install samples.")
    bundle, specs = load_sample(name)
    result = SampleInstallResult(sample=name, main=bundle.main)
    for spec in specs:
        if await service._versions(spec.id):
            result.skipped.append(spec.id)
            continue
        created = await service.create_definition(spec, user)
        await service.publish(created.id, created.version, user)
        result.installed.append(spec.id)
    return result
