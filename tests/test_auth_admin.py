"""User management (`/auth/admin`): permission keys, access resolution, the
router and provisioning. Casdoor is an in-memory fake behind `httpx.MockTransport`,
so the real `CasdoorClient` code runs."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from smartai.auth.access import AccessResolver, OrgDirectory, resolve
from smartai.auth.admin.dependencies import get_access_resolver
from smartai.auth.admin.router import router
from smartai.auth.casdoor_client import CasdoorClient
from smartai.auth.casdoor_models import CasdoorGroup, CasdoorPermission, CasdoorRole, CasdoorUser
from smartai.auth.permissions import granted, parse_grant, parse_resource
from smartai.auth.userModel import User
from smartai.auth.utils import get_current_user
from smartai.core.dependencies import get_app_settings
from smartai.core.settings import AccessSettings, AuthSettings, Settings
from smartai.server.forms.schemas import UserContext
from smartai.server.forms.utils import can_create, can_design, can_transition, sees_all_instances
from tests.forms_helpers import sample_spec

ORG = "moh"


# ── permission keys ───────────────────────────────────────────────────────────


def test_parse_and_format_keys():
    key = parse_resource("moh:smartai:lab-request:lab-result")
    assert (key.organization, key.application, key.resource, key.sub) == ("moh", "smartai", "lab-request", "lab-result")
    assert str(key.grant("approve")) == "moh:smartai:lab-request:lab-result:approve"
    assert str(parse_grant("moh:smartai:users:READ")) == "moh:smartai:users:read"
    for bad in ("moh:smartai", "moh:smartai:a:b:c", "moh::x", "moh:smart ai:x"):
        with pytest.raises(ValueError):
            parse_resource(bad)


def test_grant_matching():
    grants = ["moh:smartai:lab-request:approve", "moh:smartai:pharmacy:dispense:*", "moh:*:reports:read"]
    # A grant without a sub-resource covers its sub-resources.
    assert granted(grants, "moh", "smartai", "lab-request", "approve", sub="lab-result")
    assert not granted(grants, "moh", "smartai", "lab-request", "update")
    assert granted(grants, "moh", "smartai", "pharmacy", "update", sub="dispense")
    assert not granted(grants, "moh", "smartai", "pharmacy", "update")
    assert granted(grants, "moh", "other-app", "reports", "read")
    assert not granted(grants, "ngo", "smartai", "lab-request", "approve")
    assert granted(["moh:smartai:*:manage"], "moh", "smartai", "anything", "delete")
    # A deny wins.
    assert not granted([*grants, "!moh:smartai:lab-request:lab-result:approve"], "moh", "smartai", "lab-request", "approve", sub="lab-result")
    assert granted([*grants, "!moh:smartai:lab-request:lab-result:approve"], "moh", "smartai", "lab-request", "approve")


def test_resolve_through_groups_roles_and_sub_roles():
    directory = OrgDirectory(
        organization=ORG,
        groups=[
            CasdoorGroup(owner=ORG, name="hospital", parent_id=ORG),
            CasdoorGroup(owner=ORG, name="ward-a", parent_id="hospital", is_top_group=False),
        ],
        roles=[
            CasdoorRole(owner=ORG, name="nurse", groups=[f"{ORG}/hospital"], roles=[f"{ORG}/viewer"]),
            CasdoorRole(owner=ORG, name="viewer"),
            CasdoorRole(owner=ORG, name="off", users=[f"{ORG}/ann"], is_enabled=False),
        ],
        permissions=[
            CasdoorPermission(owner=ORG, name="view-labs", resources=["moh:smartai:labs"], actions=["read"], roles=[f"{ORG}/viewer"]),
            CasdoorPermission(owner=ORG, name="review-labs", resources=["moh:smartai:labs:results"], actions=["review", "approve"], groups=[f"{ORG}/ward-a"]),
            CasdoorPermission(owner=ORG, name="no-approve", resources=["moh:smartai:labs:results"], actions=["approve"], users=[f"{ORG}/ann"], effect="Deny"),
            CasdoorPermission(owner=ORG, name="off", resources=["moh:smartai:labs"], actions=["delete"], users=[f"{ORG}/ann"], is_enabled=False),
        ],
    )
    ann = CasdoorUser(owner=ORG, name="ann", groups=[f"{ORG}/ward-a"])
    access = resolve(directory, ann)
    assert access.groups == {"ward-a": [], "hospital": ["ward-a"]}
    assert {role.name: role.via for role in access.roles} == {"nurse": ["group:hospital"], "viewer": ["role:nurse"]}
    by_grant = {grant.grant: grant for grant in access.grants}
    assert by_grant["moh:smartai:labs:read"].via == ["role:viewer"]
    assert by_grant["moh:smartai:labs:results:review"].via == ["group:ward-a"]
    assert "moh:smartai:labs:delete" not in by_grant
    strings = access.grant_strings
    assert granted(strings, ORG, "smartai", "labs", "review", sub="results")
    assert not granted(strings, ORG, "smartai", "labs", "approve", sub="results")


def test_form_checks_honour_grants():
    spec = sample_spec()
    nurse = UserContext(id="n", organization=ORG, grants=[f"{ORG}:smartai:{spec.id}:write", f"{ORG}:smartai:{spec.id}:approve"])
    outsider = UserContext(id="o", organization=ORG)
    restricted = sample_spec(permissions={"create": {"role": "registrar"}})
    assert can_create(restricted, nurse.model_copy(update={"grants": [f"{ORG}:smartai:{spec.id}:write"]}))
    assert not can_create(restricted, outsider)
    assert sees_all_instances(spec, nurse)
    assert not sees_all_instances(spec, outsider)
    approve = next(t for t in spec.workflow.transitions if t.action == "approve")
    assert can_transition(spec, approve, nurse, state="review", owner_id="someone", data={})
    assert not can_transition(spec, approve, outsider, state="review", owner_id="someone", data={})
    assert can_design(UserContext(id="d", organization=ORG, grants=[f"{ORG}:smartai:forms:design"]))
    assert not can_design(outsider)


# ── a fake Casdoor ────────────────────────────────────────────────────────────


class FakeCasdoor:
    KINDS = {"user": "users", "role": "roles", "group": "groups", "permission": "permissions"}

    def __init__(self) -> None:
        self.store: dict[str, dict[str, dict[str, Any]]] = {kind: {} for kind in self.KINDS.values()}
        self.writes: list[str] = []

    def add(self, kind: str, record: dict[str, Any]) -> None:
        self.store[kind][f"{record['owner']}/{record['name']}"] = record

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/")
        verb, _, noun = path.partition("-")
        ok = lambda data: httpx.Response(200, json={"status": "ok", "data": data})  # noqa: E731
        plural = noun if noun.endswith("s") and noun[:-1] in self.KINDS else None
        if verb == "get" and plural:
            owner = request.url.params["owner"]
            return ok([r for r in self.store[plural].values() if r["owner"] == owner])
        kind = self.KINDS.get(noun)
        if kind is None:
            return httpx.Response(404, json={"status": "error", "msg": "not found"})
        if verb == "get":
            key = request.url.params.get("id")
            return ok(self.store[kind].get(key) if key else None)
        body = json.loads(request.content)
        key = f"{body['owner']}/{body['name']}"
        self.writes.append(f"{verb}:{kind}:{body['name']}")
        if verb in ("add", "update") and any(char in body["name"] for char in '/?:#&%=+;'):
            # What Casdoor answers for a name it cannot use in an `owner/name` id.
            msg = "Field 'name' contains forbidden characters: \"/?:#&%=+;\""
            return httpx.Response(200, json={"status": "error", "msg": msg})
        if verb == "add":
            if key in self.store[kind]:
                return ok("Unaffected")
            self.store[kind][key] = body
        elif verb == "update":
            self.store[kind].pop(request.url.params["id"], None)
            self.store[kind][key] = body
        elif verb == "delete":
            if kind == "groups" and any(key in (u.get("groups") or []) for u in self.store["users"].values()):
                return httpx.Response(200, json={"status": "error", "msg": "group has users"})
            self.store[kind].pop(key, None)
        return ok("Affected")


class Harness:
    def __init__(self) -> None:
        self.casdoor = FakeCasdoor()
        self.settings = Settings(auth=AuthSettings(server="https://casdoor.test", org_name=ORG, application_name="web"))
        client = CasdoorClient(
            self.settings.auth,
            http=httpx.AsyncClient(base_url="https://casdoor.test", transport=httpx.MockTransport(self.casdoor.handler)),
        )
        self.resolver = AccessResolver(client, AccessSettings(cache_seconds=0))
        self.claims: dict[str, Any] = {}
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_access_resolver] = lambda: self.resolver
        app.dependency_overrides[get_app_settings] = lambda: self.settings
        app.dependency_overrides[get_current_user] = lambda: User(**self.claims)
        self.client = TestClient(app)
        for name, extra in {"root": {"isAdmin": True}, "ann": {}, "bob": {}}.items():
            self.casdoor.add("users", {"owner": ORG, "name": name, "id": f"id-{name}", "displayName": name.title(),
                                       "email": f"{name}@moh.test", "groups": [], **extra})

    def as_user(self, name: str) -> "Harness":
        self.claims = {"owner": ORG, "name": name, "sub": f"id-{name}"}
        self.resolver.invalidate()
        return self


@pytest.fixture
def h() -> Harness:
    return Harness().as_user("root")


def test_me_for_admin_and_member(h: Harness):
    me = h.client.get("/auth/admin/me").json()
    assert me["organization"] == ORG and me["is_admin"] and me["capabilities"]["any"]
    assert me["capabilities"]["users"] == {"read": True, "write": True, "update": True, "delete": True}
    assert {a["name"] for a in me["actions"]} >= {"read", "write", "update", "review", "approve"}
    assert [level["level"] for level in me["levels"]["form"]] == ["viewer", "editor", "reviewer", "approver", "manager"]
    me = h.as_user("ann").client.get("/auth/admin/me").json()
    assert not me["is_admin"] and not me["capabilities"]["any"]
    assert h.client.get("/auth/admin/users").status_code == 403


def test_roles_groups_permissions_and_effective_access(h: Harness):
    c = h.client
    assert c.post("/auth/admin/groups", json={"name": "lab", "display_name": "Laboratory"}).status_code == 201
    group = c.post("/auth/admin/groups", json={"name": "lab-night", "parent": "lab", "members": ["ann"]}).json()
    assert group["parent"] == "lab" and group["members"] == ["ann"]
    role = c.post("/auth/admin/roles", json={"name": "lab-reviewer", "groups": ["lab"]}).json()
    assert role["groups"] == ["lab"]
    permission = c.post(
        "/auth/admin/permissions",
        json={"name": "review-results", "resources": ["moh:smartai:lab-request:lab-result"], "actions": ["Read", "review"], "roles": ["lab-reviewer"]},
    )
    assert permission.status_code == 201, permission.text
    assert permission.json()["grants"] == ["moh:smartai:lab-request:lab-result:read", "moh:smartai:lab-request:lab-result:review"]
    assert c.get("/auth/admin/roles/lab-reviewer").json()["permissions"] == ["review-results"]

    access = c.get("/auth/admin/users/ann/access").json()
    assert access["groups"] == {"lab-night": [], "lab": ["lab-night"]}
    assert access["roles"] == [{"name": "lab-reviewer", "via": ["group:lab"]}]
    assert {g["grant"] for g in access["grants"]} == {"moh:smartai:lab-request:lab-result:read", "moh:smartai:lab-request:lab-result:review"}

    users = c.get("/auth/admin/users", params={"role": "lab-reviewer"}).json()
    assert [u["name"] for u in users["items"]] == ["ann"]
    assert c.get("/auth/admin/users", params={"q": "BOB"}).json()["total"] == 1

    # Another organisation's keys are refused.
    refused = c.post("/auth/admin/permissions", json={"name": "x", "resources": ["ngo:smartai:labs"], "actions": ["read"]})
    assert refused.status_code == 403
    assert c.post("/auth/admin/roles", json={"name": "ghost", "users": ["nobody"]}).status_code == 404
    assert c.post("/auth/admin/roles", json={"name": "lab-reviewer"}).status_code == 409


def test_users_crud_with_default_group(h: Harness):
    c = h.client
    c.post("/auth/admin/roles", json={"name": "nurse"})
    created = c.post("/auth/admin/users", json={"name": "cate", "display_name": "Cate", "email": "c@moh.test", "roles": ["nurse"]})
    assert created.status_code == 201, created.text
    assert created.json()["groups"] == ["default"] and created.json()["roles"] == ["nurse"]
    assert "moh/default" in h.casdoor.store["groups"]
    stored = h.casdoor.store["users"]["moh/cate"]
    assert stored["password"] and stored["signupApplication"] == "web" and stored["id"]

    updated = c.patch("/auth/admin/users/cate", json={"roles": [], "groups": ["default"], "phone": "+256700000000", "is_forbidden": True}).json()
    assert updated["roles"] == [] and updated["is_forbidden"] and updated["phone"] == "+256700000000"
    assert h.casdoor.store["roles"]["moh/nurse"]["users"] == []
    assert c.patch("/auth/admin/users/root", json={"is_forbidden": True}).status_code == 409
    assert c.post("/auth/admin/users", json={"name": "cate"}).status_code == 409
    assert c.post("/auth/admin/users", json={"name": "dan", "password": "short"}).status_code == 422

    c.patch("/auth/admin/roles/nurse", json={"users": ["cate"]})
    assert c.delete("/auth/admin/users/cate").status_code == 204
    assert "moh/cate" not in h.casdoor.store["users"]
    assert h.casdoor.store["roles"]["moh/nurse"]["users"] == []
    assert c.delete("/auth/admin/users/root").status_code == 409


def test_delete_group_and_role_clean_references(h: Harness):
    c = h.client
    c.post("/auth/admin/groups", json={"name": "ward", "members": ["ann", "bob"]})
    c.post("/auth/admin/groups", json={"name": "ward-1", "parent": "ward"})
    c.post("/auth/admin/roles", json={"name": "nurse", "groups": ["ward"]})
    c.post("/auth/admin/roles", json={"name": "senior", "roles": ["nurse"]})
    c.post("/auth/admin/permissions", json={"name": "p", "resources": ["moh:smartai:ward"], "actions": ["read"], "groups": ["ward"], "roles": ["nurse"]})
    assert c.delete("/auth/admin/groups/ward").status_code == 409  # has a sub-group
    c.delete("/auth/admin/groups/ward-1")
    assert c.delete("/auth/admin/groups/ward").status_code == 204
    assert h.casdoor.store["users"]["moh/ann"]["groups"] == []
    assert h.casdoor.store["roles"]["moh/nurse"]["groups"] == []
    assert c.delete("/auth/admin/roles/nurse").status_code == 204
    assert h.casdoor.store["roles"]["moh/senior"]["roles"] == []
    assert h.casdoor.store["permissions"]["moh/p"]["roles"] == [] and h.casdoor.store["permissions"]["moh/p"]["groups"] == []


def test_delegated_user_admin(h: Harness):
    """A user with read on users (and nothing else) lists people but cannot change them."""
    h.client.post("/auth/admin/permissions", json={"name": "helpdesk", "resources": ["moh:smartai:users"], "actions": ["read"], "users": ["bob"]})
    c = h.as_user("bob").client
    caps = c.get("/auth/admin/me").json()["capabilities"]
    assert caps["users"]["read"] and not caps["users"]["write"] and not caps["roles"]["read"] and caps["any"]
    assert c.get("/auth/admin/users").status_code == 200
    assert c.post("/auth/admin/users", json={"name": "eve"}).status_code == 403
    assert c.get("/auth/admin/roles").status_code == 403
    assert c.get("/auth/me/access").json()["grants"][0]["grant"] == "moh:smartai:users:read"


def test_provision_is_idempotent_and_listed(h: Harness):
    c = h.client
    result = c.post("/auth/admin/resources/provision", json={"kind": "form", "resource": "lab-request", "display_name": "Lab request"}).json()
    assert "group:form-lab-request-team" in result["created"]
    assert {f"role:form-lab-request-{level}" for level in ("viewer", "editor", "reviewer", "approver", "manager")} <= set(result["created"])
    approver = h.casdoor.store["permissions"]["moh/form-lab-request-approver"]
    assert approver["resources"] == ["moh:smartai:lab-request"] and approver["actions"] == ["read", "review", "approve"]
    assert approver["roles"] == ["moh/form-lab-request-approver"]
    assert h.casdoor.store["roles"]["moh/form-lab-request-editor"]["groups"] == ["moh/form-lab-request-team"]
    again = c.post("/auth/admin/resources/provision", json={"kind": "form", "resource": "lab-request"}).json()
    assert again["created"] == [] and len(again["existing"]) == 11

    roles = {r["name"]: r for r in c.get("/auth/admin/roles").json()}
    assert roles["form-lab-request-viewer"]["generated"]

    # The team member can now enter data on the form.
    c.patch("/auth/admin/groups/form-lab-request-team", json={"members": ["ann"]})
    grants = {g["grant"] for g in c.get("/auth/admin/users/ann/access").json()["grants"]}
    assert {"moh:smartai:lab-request:write", "moh:smartai:lab-request:update"} <= grants

    entries = c.get("/auth/admin/resources").json()
    assert {e["resource"] for e in entries if e["kind"] == "system"} >= {"users", "roles", "groups", "permissions"}


def test_bootstrap_creates_admin_roles_and_default_group(h: Harness):
    result = h.client.post("/auth/admin/bootstrap").json()
    assert {"group:default", "group:report-recipients", "role:org-admin", "role:user-admin", "permission:report-recipients"} <= set(result["created"])
    assert h.casdoor.store["permissions"]["moh/org-admin"]["resources"] == ["moh:smartai:*"]
    assert {"role:settings-admin", "permission:settings-admin"} <= set(result["created"])
    settings = h.casdoor.store["permissions"]["moh/settings-admin"]
    assert settings["resources"] == ["moh:smartai:settings"] and settings["actions"] == ["update"]
    assert settings["roles"] == ["moh/settings-admin"]
    h.client.patch("/auth/admin/roles/settings-admin", json={"users": ["ann"]})
    grants = {g["grant"] for g in h.client.get("/auth/admin/users/ann/access").json()["grants"]}
    assert "moh:smartai:settings:update" in grants
    h.client.patch("/auth/admin/roles/user-admin", json={"users": ["bob"]})
    caps = h.as_user("bob").client.get("/auth/admin/me").json()
    assert caps["is_admin"] and caps["capabilities"]["permissions"]["delete"]
