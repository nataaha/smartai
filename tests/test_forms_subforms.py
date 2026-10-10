"""Sub-forms: records of one form that belong to an instance of another (a patient
profile and its lab requests, results, diagnoses and medications)."""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlmodel import select

from smartai.server.forms.events import event_message
from smartai.server.forms.models import FormEvent, upgrade_form_tables
from smartai.server.forms.samples import SAMPLES_DIR, list_samples, load_sample
from smartai.server.forms.schemas import FormDefinitionSpec
from forms_helpers import sample
from test_forms_router import api  # noqa: F401 — the fixture

PROFILE = "/forms/patient-profile"
PATIENT = {"firstName": "Ada", "lastName": "Okello", "sex": "female", "age": 36}
REQUEST = {"test": "cbc", "specimen": "blood", "priority": "routine", "requestedDate": "2026-10-01"}


def install(api) -> None:
    response = api.post("/forms/samples/patient-care", "moh-designer")
    assert response.status_code == 201, response.text
    assert response.json()["main"] == "patient-profile"


def create(api, form: str, data: dict, user: str = "moh-nurse", parent: str | None = None):
    body = {"data": data, **({"parentId": parent} if parent else {})}
    return api.post(f"/forms/{form}/instances", user, json=body)


def child(api, form: str, data: dict, parent: str, user: str = "moh-nurse") -> dict:
    response = create(api, form, data, user, parent)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def profile(api) -> dict:
    install(api)
    response = create(api, "patient-profile", PATIENT)
    assert response.status_code == 201, response.text
    return response.json()


# ── the sample ────────────────────────────────────────────────────────────────


def test_every_sample_definition_is_valid():
    (bundle,) = [item for item in list_samples() if item.id == "patient-care"]
    _bundle, specs = load_sample("patient-care")
    assert [spec.id for spec in specs] == bundle.forms
    profile = specs[-1]
    assert [link.form for link in profile.subforms] == ["lab-request", "lab-result", "diagnosis", "medication"]
    assert all(not spec.standalone for spec in specs[:-1])
    assert (SAMPLES_DIR / "patient-care" / "bundle.json").exists()


def test_installing_a_sample_publishes_its_forms_once(api):
    assert api.post("/forms/samples/patient-care", "moh-nurse").status_code == 403
    assert api.post("/forms/samples/nothing", "moh-designer").status_code == 404
    install(api)
    again = api.post("/forms/samples/patient-care", "moh-designer").json()
    assert again["installed"] == [] and len(again["skipped"]) == 5
    forms = {form["id"]: form for form in api.get("/forms", "moh-nurse").json()}
    assert forms["patient-profile"]["standalone"] is True
    assert forms["lab-request"]["standalone"] is False
    assert all(form["publishedVersion"] == 1 for form in forms.values())


# ── creating records ──────────────────────────────────────────────────────────


def test_sub_form_records_need_a_parent_that_lists_them(api, profile):
    assert create(api, "lab-request", REQUEST).status_code == 409  # not standalone
    request = child(api, "lab-request", REQUEST, profile["id"])
    assert (request["parentId"], request["parentFormId"]) == (profile["id"], "patient-profile")
    # A lab request lists no lab requests of its own.
    assert create(api, "lab-request", REQUEST, parent=request["id"]).status_code == 409
    # Another organisation cannot see the profile, so cannot attach to it.
    assert create(api, "lab-request", REQUEST, "ngo-nurse", profile["id"]).status_code == 404


def test_the_runtime_of_a_new_record_carries_its_parent(api, profile):
    runtime = api.get(f"/forms/lab-request/runtime?parent_id={profile['id']}", "moh-nurse").json()
    assert runtime["parent"]["id"] == profile["id"]
    assert runtime["parentFormName"] == "Patient profile"
    assert runtime["permissions"]["canEdit"] is True
    # Without a parent a sub-form cannot be filled in.
    assert api.get("/forms/lab-request/runtime", "moh-nurse").json()["permissions"]["canEdit"] is False
    main = api.get(f"{PROFILE}/runtime?instance_id={profile['id']}", "moh-nurse").json()
    assert [link["id"] for link in main["subforms"]] == ["labRequests", "labResults", "diagnoses", "medications"]


def test_max_items_limits_the_records_of_a_link(api):
    document = load_sample("patient-care")[1][-1].model_dump(by_alias=True, mode="json")
    document["subforms"][0]["maxItems"] = 1
    install_with(api, document)
    parent = create(api, "patient-profile", PATIENT).json()
    child(api, "lab-request", REQUEST, parent["id"])
    refused = create(api, "lab-request", REQUEST, parent=parent["id"])
    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"]["_form"] == ["No more than 1 allowed."]


def install_with(api, profile_document: dict) -> None:
    """Install the sample's sub-forms, then the given profile definition."""
    _bundle, specs = load_sample("patient-care")
    for spec in specs[:-1]:
        assert api.post("/forms", "moh-designer", json=spec.model_dump(by_alias=True, mode="json")).status_code == 201
        assert api.post(f"/forms/{spec.id}/versions/1/publish", "moh-designer").status_code == 200
    assert api.post("/forms", "moh-designer", json=profile_document).status_code == 201
    assert api.post(f"{PROFILE}/versions/1/publish", "moh-designer").status_code == 200


def test_min_items_blocks_leaving_the_editable_state(api):
    document = load_sample("patient-care")[1][-1].model_dump(by_alias=True, mode="json")
    document["subforms"][0]["minItems"] = 1
    install_with(api, document)
    parent = create(api, "patient-profile", PATIENT).json()
    refused = api.post(f"{PROFILE}/instances/{parent['id']}/submit", "moh-nurse")
    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"]["_form"] == ["Add at least 1 lab requests."]
    child(api, "lab-request", REQUEST, parent["id"])
    assert api.post(f"{PROFILE}/instances/{parent['id']}/submit", "moh-nurse").json()["state"] == "registered"


def test_publishing_checks_that_sub_forms_exist(api):
    profile = load_sample("patient-care")[1][-1].model_dump(by_alias=True, mode="json")
    assert api.post("/forms", "moh-designer", json=profile).status_code == 201
    refused = api.post(f"{PROFILE}/versions/1/publish", "moh-designer")
    assert refused.status_code == 409
    assert "lab-request" in refused.json()["detail"]


# ── linked records ────────────────────────────────────────────────────────────


RESULT = {"resultDate": "2026-10-02", "interpretation": "normal", "results": [{"analyte": "Hb", "value": "13"}]}


def test_a_link_must_point_at_a_sibling_record(api, profile):
    request = child(api, "lab-request", REQUEST, profile["id"])
    result = child(api, "lab-result", {**RESULT, "labRequest": request["id"].upper()}, profile["id"])
    assert result["data"]["labRequest"] == request["id"]

    other = create(api, "patient-profile", {**PATIENT, "firstName": "Ben"}).json()
    elsewhere = child(api, "lab-request", REQUEST, other["id"])
    wrong = create(api, "lab-result", {**RESULT, "labRequest": elsewhere["id"]}, parent=profile["id"])
    assert wrong.status_code == 422
    assert wrong.json()["detail"]["errors"] == {"labRequest": ["The linked record could not be found."]}
    garbage = create(api, "lab-result", {**RESULT, "labRequest": "nope"}, parent=profile["id"])
    assert garbage.json()["detail"]["errors"]["labRequest"] == ["Not a valid record reference."]
    # A link to a record of the wrong form is just as unknown.
    wrong_form = create(api, "medication", {"labResult": request["id"]}, parent=profile["id"])
    assert wrong_form.json()["detail"]["errors"]["labResult"] == ["The linked record could not be found."]


def test_a_medication_links_to_a_result_or_to_the_profile_alone(api, profile):
    request = child(api, "lab-request", REQUEST, profile["id"])
    result = child(api, "lab-result", {**RESULT, "labRequest": request["id"]}, profile["id"])
    dose = {"drug": "Amoxicillin", "route": "oral", "unitsPerDose": 1, "timesPerDay": 3, "durationDays": 5,
            "startDate": "2026-10-03"}
    general = child(api, "medication", dose, profile["id"])
    linked = child(api, "medication", {**dose, "labResult": result["id"]}, profile["id"])
    assert "labResult" not in general["data"] and linked["data"]["labResult"] == result["id"]
    assert linked["data"]["totalUnits"] == 15


# ── visibility ────────────────────────────────────────────────────────────────


def test_whoever_sees_the_parent_sees_its_records(api, profile):
    request = child(api, "lab-request", REQUEST, profile["id"])
    child(api, "lab-result", {**RESULT, "labRequest": request["id"]}, profile["id"], user="moh-lab")

    listed = api.get(f"/forms/lab-result/instances?parent_id={profile['id']}", "moh-nurse").json()
    assert listed["total"] == 1
    result_id = listed["items"][0]["id"]
    # The nurse did not file the result, but it belongs to her patient.
    assert api.get(f"/forms/lab-result/instances/{result_id}", "moh-nurse").status_code == 200
    # Another nurse who cannot see the profile cannot see its records either.
    assert api.get(f"{PROFILE}/instances/{profile['id']}", "moh-nurse2").status_code == 404
    assert api.get(f"/forms/lab-result/instances/{result_id}", "moh-nurse2").status_code == 404
    assert api.get(f"/forms/lab-result/instances?parent_id={profile['id']}", "moh-nurse2").status_code == 404
    assert api.get(f"/forms/lab-request/instances?parent_id={profile['id']}", "ngo-sup").status_code == 404


# ── deleting ──────────────────────────────────────────────────────────────────


def test_deleting_respects_links_and_children(api, profile):
    request = child(api, "lab-request", REQUEST, profile["id"])
    result = child(api, "lab-result", {**RESULT, "labRequest": request["id"]}, profile["id"])

    linked = api.call("DELETE", f"/forms/lab-request/instances/{request['id']}", "moh-nurse")
    assert linked.status_code == 409 and "Lab result" in linked.json()["detail"]
    parent = api.call("DELETE", f"{PROFILE}/instances/{profile['id']}", "moh-nurse")
    assert parent.status_code == 409
    assert api.call("DELETE", f"/forms/lab-result/instances/{result['id']}", "moh-nurse2").status_code == 404

    assert api.call("DELETE", f"/forms/lab-result/instances/{result['id']}", "moh-nurse").status_code == 204
    assert api.call("DELETE", f"/forms/lab-request/instances/{request['id']}", "moh-nurse").status_code == 204
    assert api.get(f"/forms/lab-request/instances?parent_id={profile['id']}", "moh-nurse").json()["total"] == 0


def test_a_submitted_record_cannot_be_deleted(api, profile):
    request = child(api, "lab-request", REQUEST, profile["id"])
    assert api.post(f"/forms/lab-request/instances/{request['id']}/submit", "moh-nurse").status_code == 200
    assert api.call("DELETE", f"/forms/lab-request/instances/{request['id']}", "moh-nurse").status_code == 403


# ── events and storage ────────────────────────────────────────────────────────


def test_events_carry_the_parent(api, profile):
    request = child(api, "lab-request", REQUEST, profile["id"])
    api.call("DELETE", f"/forms/lab-request/instances/{request['id']}", "moh-nurse")

    async def events():
        async with api.pg.session() as db:
            return (await db.exec(select(FormEvent).order_by(FormEvent.occurred_at))).all()

    messages = [event_message(event) for event in asyncio.run(events())]
    mine = [m for m in messages if str(m.instance_id) == request["id"]]
    assert [m.event_type for m in mine] == ["created", "deleted"]
    assert all(str(m.parent_id) == profile["id"] for m in mine)
    assert next(m for m in messages if str(m.instance_id) == profile["id"]).parent_id is None


def test_older_databases_get_the_parent_columns(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE form_instances (id CHAR(32) PRIMARY KEY, form_key VARCHAR, organization VARCHAR)"
        ))
        upgrade_form_tables(connection)
        upgrade_form_tables(connection)  # idempotent
        columns = {column["name"] for column in inspect(connection).get_columns("form_instances")}
    assert {"parent_id", "parent_form_key"} <= columns


# ── definition checks ─────────────────────────────────────────────────────────


def test_definition_checks_sub_form_links():
    document = sample(subforms=[{"id": "a", "form": "x"}, {"id": "a", "form": "y"}])
    with pytest.raises(ValueError, match='sub-form id "a" is used more than once'):
        FormDefinitionSpec.model_validate(document)
    document = sample()
    document["ui"]["steps"].append({"id": "more", "component": "subform", "subform": "missing", "fields": []})
    with pytest.raises(ValueError, match='shows unknown sub-form "missing"'):
        FormDefinitionSpec.model_validate(document)
    with pytest.raises(ValueError, match="cannot be the form itself"):
        FormDefinitionSpec.model_validate(sample(subforms=[{"id": "me", "form": "patient-registration"}]))


def test_a_reference_names_its_form():
    document = json.loads((SAMPLES_DIR / "patient-care" / "medication.json").read_text())
    document["ui"]["fields"][0]["props"] = {}
    with pytest.raises(ValueError, match="names no form"):
        FormDefinitionSpec.model_validate(document)
