"""The `/forms` API over HTTP, on SQLite, with S3 and the Kafka relay replaced by fakes."""

from __future__ import annotations

import asyncio
import copy
import hashlib
from io import BytesIO
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.core.dependencies import get_app_settings
from smartai.core.settings import Settings
from smartai.server.forms.dependencies import (
    get_event_notifier,
    get_form_files,
    get_form_session,
    get_form_user,
)
from smartai.server.forms.events import FormEventRelay
from smartai.server.forms.router import router
from forms_helpers import SAMPLE, USERS, VALID, sample

FORM = "/forms/patient-registration"


class FakeFiles:
    """Stands in for `AWSS3Manager`."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def photo_key(self, sha256: str, content_type: str, folder: str = "photos") -> str:
        return f"{folder}/{sha256}"

    async def put(self, key: str, data: bytes, content_type: str, **metadata: str) -> str:
        self.objects[key] = data
        return f"s3://bucket/{key}"

    async def get_bytes(self, key: str) -> bytes:
        return self.objects[key]


class Api:
    """A test client that says who is calling with each request."""

    def __init__(self, client: TestClient, pg: PostgreSQLManager, files: FakeFiles) -> None:
        self.client, self.pg, self.files = client, pg, files
        self.notified = 0

    def call(self, method: str, url: str, user: str = "ada", **kwargs: Any):
        return self.client.request(method, url, headers={"X-User": user}, **kwargs)

    def get(self, url: str, user: str = "ada", **kwargs: Any):
        return self.call("GET", url, user, **kwargs)

    def post(self, url: str, user: str = "ada", **kwargs: Any):
        return self.call("POST", url, user, **kwargs)

    def publish_sample(self, document: dict[str, Any] | None = None) -> None:
        assert self.post("/forms", "admin", json=document or SAMPLE).status_code == 201
        assert self.post(f"{FORM}/versions/1/publish", "admin").status_code == 200

    def upload(self, *images: bytes, user: str = "ada"):
        parts = [("files", (f"photo-{i}.png", image, "image/png")) for i, image in enumerate(images)]
        return self.post("/forms/files", user, files=parts)

    def draft(self, data: dict[str, Any] | None = None, user: str = "ada") -> dict[str, Any]:
        response = self.post(f"{FORM}/instances", user, json={"data": data or {}})
        assert response.status_code == 201, response.text
        return response.json()


def png(color: str = "red") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
def api(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'forms.db'}", poolclass=NullPool)
    pg = PostgreSQLManager(engine=engine)
    asyncio.run(pg.init_db())
    files = FakeFiles()

    app = FastAPI()
    app.include_router(router)
    api = Api(TestClient(app), pg, files)

    async def session():
        async with pg.session() as db:
            yield db

    def notify() -> None:
        api.notified += 1

    app.dependency_overrides[get_form_session] = session
    app.dependency_overrides[get_form_files] = lambda: files
    app.dependency_overrides[get_event_notifier] = lambda: notify
    def caller(request: Request):
        return USERS[request.headers["X-User"]]

    app.dependency_overrides[get_form_user] = caller
    app.dependency_overrides[get_app_settings] = lambda: Settings(max_image_bytes=4096, forms={"max_files_per_request": 3})
    yield api
    asyncio.run(pg.close())


# ── definitions ───────────────────────────────────────────────────────────────


def test_only_administrators_author_forms_and_drafts_stay_private(api):
    assert api.post("/forms", "ada", json=SAMPLE).status_code == 403
    created = api.post("/forms", "admin", json=SAMPLE)
    assert created.status_code == 201
    assert (created.json()["version"], created.json()["status"]) == (1, "draft")
    assert api.post("/forms", "admin", json=SAMPLE).status_code == 409

    assert api.get("/forms").json() == []
    assert api.get(FORM).status_code == 404
    assert api.get(FORM, "admin").json()["status"] == "draft"
    assert api.post(f"{FORM}/instances", json={"data": {}}).status_code == 404
    assert api.post(f"{FORM}/instances", "admin", json={"data": {}}).status_code == 409

    # A draft is invisible to non-authors, so there is nothing for them to publish.
    assert api.post(f"{FORM}/versions/1/publish", "ada").status_code == 404
    assert api.post(f"{FORM}/versions/1/publish", "admin").json()["status"] == "published"
    (summary,) = api.get("/forms").json()
    assert (summary["id"], summary["name"], summary["version"], summary["publishedVersion"]) == (
        "patient-registration", "Patient Registration", 1, 1)


def test_an_invalid_definition_is_a_422(api):
    broken = sample(workflow={"states": ["draft"], "initial": "nope"})
    response = api.post("/forms", "admin", json=broken)
    assert response.status_code == 422
    assert "initial state" in response.text


def test_published_versions_are_immutable_and_instances_stay_on_theirs(api):
    api.publish_sample()
    first = api.draft(VALID)

    changed = sample()
    changed["metadata"]["name"] = "Patient Registration (new)"
    changed["data"]["schema"]["required"].remove("photo")
    saved = api.call("PUT", FORM, "admin", json=changed).json()
    assert (saved["version"], saved["status"]) == (2, "draft")
    # Saving again edits the same draft rather than piling up versions.
    assert api.call("PUT", FORM, "admin", json=changed).json()["version"] == 2

    assert api.get(FORM).json()["version"] == 1
    assert api.get(f"{FORM}/versions/2").status_code == 404
    assert api.get(f"{FORM}/versions/2", "admin").json()["metadata"]["name"].endswith("(new)")

    api.post(f"{FORM}/versions/2/publish", "admin")
    assert api.get(FORM).json()["version"] == 2
    assert api.get(f"{FORM}/versions/1").json()["metadata"]["name"] == "Patient Registration"
    second = api.draft(VALID)
    assert (first["formVersion"], second["formVersion"]) == (1, 2)

    # v1 still requires the photo, v2 does not.
    assert api.post(f"{FORM}/instances/{first['id']}/submit").status_code == 422
    assert api.post(f"{FORM}/instances/{second['id']}/submit").json()["state"] == "submitted"
    assert api.get(f"{FORM}/runtime", params={"instance_id": first["id"]}).json()["form"]["version"] == 1


def test_the_spec_endpoint_serves_the_definition_language(api):
    spec = api.get("/forms/spec").json()
    assert {"id", "data", "ui", "rules", "workflow", "formEngine"} <= spec["properties"].keys()
    assert "visibleWhen" in spec["$defs"]["UIField"]["properties"]


# ── runtime projection ────────────────────────────────────────────────────────


def test_runtime_for_a_new_instance(api):
    api.publish_sample()
    runtime = api.get(f"{FORM}/runtime").json()

    assert runtime["form"] == {"id": "patient-registration", "version": 1, "status": "published",
                               "formEngine": "1.0", "name": "Patient Registration",
                               "description": "Register a new patient"}
    assert runtime["schema"]["required"] == SAMPLE["data"]["schema"]["required"]
    assert [step["id"] for step in runtime["ui"]["steps"]] == ["identity", "contact", "photos", "billing", "review"]
    assert runtime["ui"]["steps"][0]["fields"][:2] == ["firstName", "lastName"]
    assert {"field:district:visibility", "field:fullName:behavior", "amount-due"} <= {r["id"] for r in runtime["rules"]}
    assert runtime["lookups"]["countries"]["options"][0] == {"value": "UG", "label": "Uganda"}
    assert runtime["context"] == {"user": {"id": "ada", "name": "Ada", "organization": None, "roles": [], "groups": [],
                                           "permissions": [], "isAdmin": False, "isDesigner": False},
                                  "mode": "edit"}
    assert runtime["workflow"]["state"] == "draft"
    assert [t["action"] for t in runtime["workflow"]["availableTransitions"]] == ["submit"]
    assert runtime["permissions"] == {
        "canView": True, "canEdit": True, "canSubmit": True,
        "actions": {"submit": True, "assign-review": False, "approve": False, "reject": False, "reopen": False},
    }
    assert runtime["instance"] is None and runtime["data"] == {}

    assert api.get(f"{FORM}/runtime", params={"mode": "view"}).json()["permissions"]["canEdit"] is False
    ui = api.get(f"{FORM}/ui").json()
    assert set(ui) == {"form", "ui", "lookups"}


# ── instances & workflow ──────────────────────────────────────────────────────


def test_a_form_goes_from_draft_to_approved(api):
    api.publish_sample()
    (photo,) = api.upload(png()).json()

    # A draft can be incomplete; calculated fields are the server's.
    instance = api.draft({"firstName": "Ada", "fee": 50000, "amountDue": 1})
    url = f"{FORM}/instances/{instance['id']}"
    assert (instance["state"], instance["createdBy"]) == ("draft", "ada")
    assert instance["data"] == {"firstName": "Ada", "fee": 50000, "amountDue": 50000}

    incomplete = api.post(f"{url}/submit")
    assert incomplete.status_code == 422
    assert incomplete.json()["detail"]["errors"]["lastName"] == ["This field is required."]
    assert api.get(url).json()["state"] == "draft"

    saved = api.call("PATCH", url, json={"data": {**VALID, "photo": photo}})
    assert saved.json()["data"]["amountDue"] == 45000 and saved.json()["data"]["fullName"] == "Ada Okello"

    # Only the owner submits; the supervisor can see it but not edit or submit it.
    assert api.post(f"{url}/submit", "sup").status_code == 403
    assert api.call("PATCH", url, "sup", json={"data": VALID}).status_code == 403
    assert api.get(url, "ben").status_code == 404
    submitted = api.post(f"{url}/submit", json={"comment": "ready"})
    assert submitted.json()["state"] == "submitted"

    # Submitted: the owner can no longer edit, and cannot approve their own form.
    assert api.call("PATCH", url, json={"data": VALID}).status_code == 403
    assert api.post(f"{url}/transitions/approve").status_code == 409  # not possible from "submitted"
    assert api.post(f"{url}/transitions/assign-review").status_code == 403
    assert api.post(f"{url}/transitions/assign-review", "sup").json()["state"] == "review"

    runtime = api.get(f"{FORM}/runtime", "dm", params={"instance_id": instance["id"], "mode": "view"}).json()
    assert [t["action"] for t in runtime["workflow"]["availableTransitions"]] == ["approve", "reject"]
    assert runtime["permissions"]["actions"]["approve"] and not runtime["permissions"]["canEdit"]
    assert runtime["data"]["photo"]["id"] == photo["id"]
    owner_view = api.get(f"{FORM}/runtime", params={"instance_id": instance["id"]}).json()
    assert owner_view["workflow"]["availableTransitions"] == [] and not owner_view["permissions"]["canEdit"]

    rejected = api.post(f"{url}/transitions/reject", "dm", json={})
    assert rejected.status_code == 422 and rejected.json()["detail"]["errors"] == {"comment": ["A comment is required."]}
    assert api.post(f"{url}/transitions/approve", "dm", json={"comment": "ok"}).json()["state"] == "approved"

    workflow = api.get(f"{url}/workflow").json()
    assert workflow["state"] == "approved" and workflow["availableTransitions"] == []
    assert [(e["eventType"], e["action"], e["fromState"], e["toState"], e["actor"]) for e in workflow["events"]] == [
        ("created", None, None, "draft", "ada"),
        ("updated", None, "draft", "draft", "ada"),
        ("submitted", "submit", "draft", "submitted", "ada"),
        ("transitioned", "assign-review", "submitted", "review", "sup"),
        ("transitioned", "approve", "review", "approved", "dm"),
    ]
    assert workflow["events"][2]["comment"] == "ready"
    assert api.notified == 5


def test_submit_can_save_the_data_in_the_same_request(api):
    api.publish_sample()
    (photo,) = api.upload(png()).json()
    instance = api.draft()
    url = f"{FORM}/instances/{instance['id']}"

    bad = api.post(f"{url}/submit", json={"data": {**VALID, "photo": photo, "discount": 99999}})
    assert bad.json()["detail"]["errors"] == {"discount": ["The discount cannot be more than the fee."]}
    assert api.get(url).json()["data"] == {}  # nothing was saved

    done = api.post(f"{url}/submit", json={"data": {**VALID, "photo": photo}}).json()
    assert (done["state"], done["data"]["amountDue"]) == ("submitted", 45000)


def test_a_rejected_form_can_be_reopened_by_its_owner(api):
    api.publish_sample()
    (photo,) = api.upload(png()).json()
    instance = api.draft({**VALID, "photo": photo})
    url = f"{FORM}/instances/{instance['id']}"
    api.post(f"{url}/submit")
    api.post(f"{url}/transitions/assign-review", "sup")
    api.post(f"{url}/transitions/reject", "sup", json={"comment": "photo is blurred"})

    assert api.post(f"{url}/transitions/reopen", "sup").status_code == 403
    assert api.post(f"{url}/transitions/reopen").json()["state"] == "draft"
    assert api.call("PATCH", url, json={"data": {**VALID, "photo": photo, "age": 37}}).json()["data"]["age"] == 37


def test_people_list_their_own_instances_and_reviewers_list_all(api):
    api.publish_sample()
    api.draft(VALID, "ada")
    api.draft(VALID, "ada")
    api.draft(VALID, "ben")

    assert api.get(f"{FORM}/instances", "ada").json()["total"] == 2
    assert {i["createdBy"] for i in api.get(f"{FORM}/instances", "ben").json()["items"]} == {"ben"}
    everything = api.get(f"{FORM}/instances", "sup").json()
    assert everything["total"] == 3 and len(everything["items"]) == 3
    assert api.get(f"{FORM}/instances", "sup", params={"limit": 2, "offset": 2}).json()["items"].__len__() == 1
    assert api.get(f"{FORM}/instances", "sup", params={"state": "approved"}).json()["total"] == 0
    assert api.get(f"{FORM}/instances", "admin", params={"mine": True}).json()["total"] == 0
    assert api.get("/forms/unknown/instances").status_code == 404


# ── images ────────────────────────────────────────────────────────────────────


def test_images_are_uploaded_stored_once_and_served_back(api):
    red, blue = png("red"), png("blue")
    response = api.upload(red, blue, red)
    assert response.status_code == 201
    first, second, again = response.json()
    assert first == {"id": first["id"], "filename": "photo-0.png", "contentType": "image/png", "size": len(red)}
    assert first["id"] != again["id"]
    assert list(api.files.objects) == [f"forms/{hashlib.sha256(image).hexdigest()}" for image in (red, blue)]

    assert api.get(f"/forms/files/{second['id']}").json() == second
    content = api.get(f"/forms/files/{second['id']}/content", "ben")
    assert content.content == blue and content.headers["content-type"] == "image/png"
    assert api.get("/forms/files/00000000-0000-0000-0000-000000000000/content").status_code == 404


def test_uploads_that_are_not_acceptable_images_are_refused(api):
    not_an_image = api.post("/forms/files", files=[("files", ("notes.png", b"just text", "image/png"))])
    assert not_an_image.status_code == 415 and "not a readable image" in not_an_image.text

    gif = BytesIO()
    Image.new("RGB", (2, 2)).save(gif, format="GIF")
    assert api.post("/forms/files", files=[("files", ("a.gif", gif.getvalue(), "image/gif"))]).status_code == 415

    big = BytesIO()
    Image.effect_noise((200, 200), 80).save(big, format="PNG")
    assert len(big.getvalue()) > 4096
    assert "larger than" in api.upload(big.getvalue()).text

    assert api.upload(*[png()] * 4).status_code == 413
    assert api.files.objects == {}


def test_single_and_multiple_image_fields_keep_server_side_references(api):
    api.publish_sample()
    photo, doc1, doc2 = api.upload(png("red"), png("green"), png("blue")).json()

    forged = {**photo, "filename": "evil.exe", "contentType": "text/html", "size": 1}
    instance = api.draft({"photo": forged, "documents": [doc1, doc2]})
    assert instance["data"]["photo"] == photo  # only the id is taken from the client
    assert instance["data"]["documents"] == [doc1, doc2]

    unknown = {**photo, "id": "00000000-0000-0000-0000-00000000dead"}
    missing = api.post(f"{FORM}/instances", json={"data": {"photo": unknown}})
    assert missing.status_code == 422 and "upload it again" in missing.text
    garbage = api.post(f"{FORM}/instances", json={"data": {"documents": ["nope"]}})
    assert garbage.json()["detail"]["errors"]["documents"] == ["Not a valid file reference."]
    too_many = api.post(f"{FORM}/instances", json={"data": {"documents": [doc1] * 6}})
    assert "No more than 5 files allowed." in too_many.json()["detail"]["errors"]["documents"]


# ── events ────────────────────────────────────────────────────────────────────


class FakePublisher:
    def __init__(self) -> None:
        self.sent: list = []
        self.down = False

    def publish(self, messages) -> None:
        if self.down:
            raise RuntimeError("kafka is down")
        self.sent.extend(messages)


def test_the_relay_publishes_each_event_once_and_retries_after_an_outage(api):
    api.publish_sample()
    (photo,) = api.upload(png()).json()
    instance = api.draft({**VALID, "photo": photo})
    api.post(f"{FORM}/instances/{instance['id']}/submit")

    publisher = FakePublisher()
    relay = FormEventRelay(api.pg, publisher, batch_size=1)
    publisher.down = True
    with pytest.raises(RuntimeError):
        asyncio.run(relay.flush_once())
    publisher.down = False

    assert [asyncio.run(relay.flush_once()) for _ in range(3)] == [1, 1, 0]
    created, submitted = publisher.sent
    assert (created.event_type, created.to_state, created.actor) == ("created", "draft", "ada")
    assert (submitted.event_type, submitted.action, submitted.from_state, submitted.to_state) == (
        "submitted", "submit", "draft", "submitted")
    assert str(submitted.instance_id) == instance["id"]
    assert submitted.data["amountDue"] == 45000 and submitted.data["photo"]["id"] == photo["id"]
    assert copy.deepcopy(submitted.model_dump(mode="json"))["form_key"] == "patient-registration"
