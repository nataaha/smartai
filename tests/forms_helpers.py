"""Shared fixtures for the form engine tests: the sample form and test users."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from smartai.server.forms import expressions
from smartai.server.forms.schemas import FormDefinitionSpec, UserContext

SPEC_DIR = Path(expressions.__file__).parent / "spec"
SAMPLE: dict[str, Any] = json.loads((SPEC_DIR / "sample_form.json").read_text())

USERS = {
    "admin": UserContext(id="admin", roles=["admin"], is_admin=True),
    "ada": UserContext(id="ada", name="Ada"),
    "ben": UserContext(id="ben", name="Ben"),
    "sup": UserContext(id="sup", roles=["supervisor"]),
    "dm": UserContext(id="dm", groups=["district-managers"]),
    # Two Casdoor organisations: a designer, a field user and a supervisor in each.
    "moh-designer": UserContext(id="moh-designer", organization="moh", roles=["form-designer"], is_designer=True),
    "moh-nurse": UserContext(id="moh-nurse", organization="moh"),
    "moh-sup": UserContext(id="moh-sup", organization="moh", roles=["supervisor"]),
    "moh-admin": UserContext(id="moh-admin", organization="moh", roles=["admin"], is_admin=True, is_designer=True),
    "ngo-nurse": UserContext(id="ngo-nurse", organization="ngo"),
    "ngo-sup": UserContext(id="ngo-sup", organization="ngo", roles=["supervisor"]),
    "moh-lab": UserContext(id="moh-lab", organization="moh", roles=["lab-supervisor"]),
    "moh-nurse2": UserContext(id="moh-nurse2", organization="moh"),
}

PHOTO = {"id": "00000000-0000-0000-0000-000000000001", "filename": "p.png", "contentType": "image/png", "size": 1}

#: A complete, valid adult patient (no file fields: those need an upload first).
VALID: dict[str, Any] = {
    "firstName": "Ada",
    "lastName": "Okello",
    "dateOfBirth": "1990-05-17",
    "age": 36,
    "country": "KE",
    "fee": 50000,
    "discount": 5000,
}


def sample(**changes: Any) -> dict[str, Any]:
    document = copy.deepcopy(SAMPLE)
    document.update(changes)
    return document


def sample_spec(**changes: Any) -> FormDefinitionSpec:
    return FormDefinitionSpec.model_validate(sample(**changes))
