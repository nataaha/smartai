"""Organisations, form designers and the cross-form inbox, over HTTP."""

from __future__ import annotations

import copy

from forms_helpers import SAMPLE, VALID
from test_forms_router import FORM, api  # noqa: F401  (the fixture)


def moh_form() -> dict:
    document = copy.deepcopy(SAMPLE)
    # No required photo: these tests are about who sees what, not uploads.
    document["data"]["schema"]["required"] = ["firstName", "lastName", "dateOfBirth", "age", "country"]
    return document


def publish_moh(api) -> None:
    created = api.post("/forms", "moh-designer", json=moh_form())
    assert created.status_code == 201, created.text
    assert api.post(f"{FORM}/versions/1/publish", "moh-designer").status_code == 200


def submitted(api, user: str) -> str:
    instance = api.post(f"{FORM}/instances", user, json={"data": VALID}).json()
    assert api.post(f"{FORM}/instances/{instance['id']}/submit", user).status_code == 200
    return instance["id"]


def test_designers_author_their_organisations_forms_only(api):
    assert api.post("/forms", "moh-nurse", json=moh_form()).status_code == 403
    assert api.post("/forms", "moh-designer", json=moh_form()).status_code == 201

    # Another organisation does not even see the draft, let alone change it.
    assert api.get(FORM, "ngo-sup").status_code == 404
    assert api.call("PUT", FORM, "ngo-sup", json=moh_form()).status_code == 404
    # Same organisation, not a designer: drafts stay private.
    assert api.get("/forms", "moh-nurse").json() == []

    (draft,) = api.get("/forms", "moh-designer").json()
    assert (draft["status"], draft["organization"], draft["canDesign"], draft["canCreate"]) == ("draft", "moh", True, False)
    assert api.post(f"{FORM}/versions/1/publish", "moh-admin").status_code == 200

    (summary,) = api.get("/forms", "moh-nurse").json()
    assert (summary["canCreate"], summary["canReview"], summary["canDesign"]) == (True, False, False)
    (summary,) = api.get("/forms", "moh-sup").json()
    assert (summary["canCreate"], summary["canReview"]) == (True, True)
    assert api.get("/forms", "ngo-nurse").json() == []
    # Administrators of every organisation see and manage it.
    (summary,) = api.get("/forms", "admin").json()
    assert summary["canDesign"]


def test_shared_forms_are_seen_everywhere_but_submissions_stay_in_their_organisation(api):
    api.publish_sample(moh_form())  # by the global admin: shared
    assert api.get("/forms", "ngo-nurse").json()[0]["organization"] is None
    assert not api.get("/forms", "moh-designer").json()[0]["canDesign"]

    moh = submitted(api, "moh-nurse")
    ngo = submitted(api, "ngo-nurse")
    assert [i["id"] for i in api.get(f"{FORM}/instances", "moh-sup").json()["items"]] == [moh]
    assert [i["id"] for i in api.get(f"{FORM}/instances", "ngo-sup").json()["items"]] == [ngo]
    assert api.get(f"{FORM}/instances/{ngo}", "moh-sup").status_code == 404
    assert api.post(f"{FORM}/instances/{ngo}/transitions/assign-review", "moh-sup").status_code == 404
    assert {i["id"] for i in api.get(f"{FORM}/instances", "admin").json()["items"]} == {moh, ngo}


def test_the_inbox_lists_steps_waiting_for_the_caller(api):
    publish_moh(api)
    draft = api.post(f"{FORM}/instances", "moh-nurse", json={"data": VALID}).json()["id"]
    waiting = submitted(api, "moh-nurse")

    # The nurse's own draft is not a task; the supervisor's review is.
    assert api.get("/forms/inbox", "moh-nurse").json() == {"items": [], "total": 0}
    inbox = api.get("/forms/inbox", "moh-sup").json()
    assert inbox["total"] == 1
    (item,) = inbox["items"]
    assert (item["instance"]["id"], item["formName"]) == (waiting, "Patient Registration")
    assert [t["action"] for t in item["availableTransitions"]] == ["assign-review"]
    assert api.get("/forms/inbox", "ngo-sup").json()["total"] == 0

    api.post(f"{FORM}/instances/{waiting}/transitions/assign-review", "moh-sup")
    api.post(f"{FORM}/instances/{waiting}/transitions/reject", "moh-sup", json={"comment": "Wrong district"})
    assert api.get("/forms/inbox", "moh-sup").json()["total"] == 0
    # Rejected: back to the owner, who can reopen it.
    (item,) = api.get("/forms/inbox", "moh-nurse").json()["items"]
    assert [t["action"] for t in item["availableTransitions"]] == ["reopen"]

    mine = api.get("/forms/mine", "moh-nurse").json()
    assert mine["total"] == 2
    assert {i["instance"]["id"]: i["instance"]["state"] for i in mine["items"]} == {draft: "draft", waiting: "rejected"}
    assert api.get("/forms/mine", "moh-nurse", params={"state": "draft"}).json()["total"] == 1


def test_me_reports_the_casdoor_identity_and_capabilities(api):
    me = api.get("/forms/me", "moh-designer").json()
    assert me["user"]["organization"] == "moh"
    assert me["capabilities"] == {"design": True, "manageAllOrganizations": False}
    assert api.get("/forms/me", "moh-nurse").json()["capabilities"]["design"] is False
    assert api.get("/forms/me", "admin").json()["capabilities"]["manageAllOrganizations"] is True
