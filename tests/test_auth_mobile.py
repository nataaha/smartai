"""Tests for mobile auth: `/auth/login/password`, `/callback`, `/register`, `/refresh`.

Casdoor is faked behind `httpx.MockTransport`, so the real `CasdoorClient` code
runs against it, and Casdoor's tokens are real RS256 JWTs checked against a real
certificate. Sessions use the in-memory state store.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI
from fastapi.testclient import TestClient

from smartai.auth.casdoor_client import CasdoorClient
from smartai.auth.jwt_keys import KeySet
from smartai.auth.mobile import MobileAuthService
from smartai.auth.roles import expand_permissions, role_permissions
from smartai.auth.router import router as auth_router
from smartai.core.settings import AuthSettings, MobileAuthSettings
from smartai.core.state import MemoryStateStore

CLIENT_ID = "mobile-app"


def _casdoor_signing_material() -> tuple[Any, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "casdoor")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(1).not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return key, cert.public_bytes(serialization.Encoding.PEM).decode()


CASDOOR_KEY, CASDOOR_CERT = _casdoor_signing_material()
CASDOOR_ISSUER = "https://casdoor.test"


def _private_pem(key: Any) -> str:
    # Casdoor stores PKCS#1 ("BEGIN RSA PRIVATE KEY").
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ).decode()


def casdoor_user(name: str, **overrides: Any) -> dict[str, Any]:
    user = {
        "owner": "field-org", "name": name, "id": f"id-{name}", "displayName": name.title(),
        "email": f"{name}@example.org", "emailVerified": True, "isForbidden": False,
        "isDeleted": False, "roles": [{"name": "enumerator"}], "permissions": [],
        "properties": {"area": "Kampala North"}, "password": "correct-horse-1",
    }
    user.update(overrides)
    return user


class FakeCasdoor:
    """Just enough of Casdoor's HTTP API."""

    def __init__(self) -> None:
        self.users: dict[str, dict[str, Any]] = {}
        self.codes: dict[str, tuple[str, str]] = {}
        self.down = False
        self.calls: list[str] = []
        # The application's token-signing cert, as on Casdoor's Certs page.
        self.cert_name, self.cert_owner = "cert-built-in", "admin"
        self.signing_key, self.certificate = CASDOOR_KEY, CASDOOR_CERT
        self.mask_private_key = False

    def rotate_cert(self) -> None:
        """Casdoor regenerating the cert's key pair (the cert keeps its name)."""
        self.signing_key, self.certificate = _casdoor_signing_material()

    def add(self, user: dict[str, Any]) -> dict[str, Any]:
        self.users[user["name"]] = user
        return user

    def _token_for(self, user: dict[str, Any]) -> dict[str, Any]:
        claims = {"owner": user["owner"], "name": user["name"], "sub": user["id"],
                  "aud": CLIENT_ID, "exp": int(time.time()) + 3600}
        claims["iss"] = CASDOOR_ISSUER
        token = jwt.encode(claims, self.signing_key, algorithm="RS256", headers={"kid": self.cert_name})
        return {"access_token": token,
                "token_type": "Bearer", "expires_in": 3600}

    def _find(self, login: str) -> Optional[dict[str, Any]]:
        return next((u for u in self.users.values() if login in (u["name"], u["email"])), None)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        if self.down:
            raise httpx.ConnectError("down", request=request)
        path = request.url.path
        if path == "/api/login/oauth/access_token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            assert form["client_id"] == CLIENT_ID and form["client_secret"] == "s3cret"
            if form["grant_type"] == "password":
                user = self._find(form["username"])
                if user is None or user["password"] != form["password"] or user.get("isForbidden"):
                    return httpx.Response(400, json={"error": "invalid_grant",
                                                     "error_description": "bad credentials"})
                return httpx.Response(200, json=self._token_for(user))
            if form["grant_type"] == "authorization_code":
                entry = self.codes.pop(form["code"], None)
                if entry is None:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                name, challenge = entry
                digest = hashlib.sha256(form["code_verifier"].encode()).digest()
                if base64.urlsafe_b64encode(digest).decode().rstrip("=") != challenge:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json=self._token_for(self.users[name]))
        assert request.headers.get("authorization", "").startswith("Basic ")
        if path == "/api/get-application":
            assert request.url.params["id"] == "admin/mobile"
            return httpx.Response(200, json={"status": "ok", "data": {
                "owner": "admin", "name": "mobile", "cert": self.cert_name, "clientId": CLIENT_ID,
            }})
        if path == "/api/get-cert":
            owner, name = request.url.params["id"].split("/", 1)
            if (owner, name) != (self.cert_owner, self.cert_name):
                return httpx.Response(200, json={"status": "ok", "data": None})
            return httpx.Response(200, json={"status": "ok", "data": {
                "owner": owner, "name": name, "type": "x509", "scope": "JWT",
                "cryptoAlgorithm": "RS256", "certificate": self.certificate,
                "privateKey": "***" if self.mask_private_key else _private_pem(self.signing_key),
            }})
        if path == "/api/get-user":
            params = dict(request.url.params)
            if "email" in params:
                user = next((u for u in self.users.values() if u["email"] == params["email"]), None)
            else:
                user = self.users.get(params["id"].split("/", 1)[1])
            return httpx.Response(200, json={"status": "ok", "data": user})
        if path in ("/api/get-roles", "/api/get-groups"):
            assert request.url.params["owner"] == "field-org"
            rows = {
                "/api/get-roles": [{"owner": "field-org", "name": "supervisor", "displayName": "Supervisor"},
                                   {"owner": "field-org", "name": "retired", "isEnabled": False}],
                "/api/get-groups": [{"owner": "field-org", "name": "district-managers", "displayName": ""}],
            }[path]
            return httpx.Response(200, json={"status": "ok", "data": rows})
        if path == "/api/add-user":
            user = json.loads(request.content)
            user.setdefault("id", f"id-{user['name']}")  # Casdoor assigns one
            self.add(user)
            return httpx.Response(200, json={"status": "ok", "data": "Affected"})
        if path == "/api/update-user":
            user = json.loads(request.content)
            self.users[user["name"]] = user
            return httpx.Response(200, json={"status": "ok", "data": "Affected"})
        return httpx.Response(404, json={"status": "error", "msg": "not found"})


class Harness:
    def __init__(self, *, casdoor_keys: bool = False, **mobile: Any) -> None:
        """`casdoor_keys`: sign with the Casdoor application's cert, downloaded at
        runtime, and learn Casdoor's certificate from it (no certificate file)."""
        if casdoor_keys:
            mobile.setdefault("signing_key_source", "casdoor")
        self.casdoor = FakeCasdoor()
        self.settings = AuthSettings(
            server="https://casdoor.test", client_id=CLIENT_ID, client_secret="s3cret",
            org_name="field-org", application_name="mobile",
            mobile=MobileAuthSettings(**mobile),
        )
        http = httpx.AsyncClient(
            base_url="https://casdoor.test", transport=httpx.MockTransport(self.casdoor.handler)
        )
        self.state = MemoryStateStore()
        self.service = MobileAuthService(
            self.settings,
            casdoor=CasdoorClient(
                self.settings, http=http, certificate_pem=None if casdoor_keys else CASDOOR_CERT
            ),
            state=self.state,
            keys=None if casdoor_keys else KeySet(KeySet.generate()),
        )
        app = FastAPI()
        app.include_router(auth_router)
        # The real `get_mobile_auth` dependency picks this up (and runs ensure_keys).
        app.mobile_auth = self.service
        self.app = app
        self.client = TestClient(app)

    def login(self, username: str = "jane", password: str = "correct-horse-1"):
        return self.client.post("/auth/login/password", json={"username": username, "password": password})

    def token(self, **kw: Any) -> str:
        r = self.login(**kw)
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    def refresh(self, token: str):
        return self.client.post("/auth/refresh", json={"token": token})


def claims_of(token: str) -> dict[str, Any]:
    # What the app does: decode without verifying.
    return jwt.decode(token, options={"verify_signature": False})


@pytest.fixture
def h() -> Harness:
    harness = Harness()
    harness.casdoor.add(casdoor_user("jane"))
    return harness


# ── roles ─────────────────────────────────────────────────────────────────────


def test_roles_inherit_like_the_client():
    assert role_permissions("enumerator") == {"records:read:own", "records:capture", "review:read:own"}
    assert role_permissions("supervisor") >= {"records:capture", "records:read:team", "records:review"}
    assert role_permissions("admin") >= role_permissions("supervisor") | {"admin:policies:read"}
    assert expand_permissions(["enumerator"], ["x:y"]) >= {"records:capture", "x:y"}


# ── password login ────────────────────────────────────────────────────────────


def test_password_login_returns_a_token_the_app_can_decode(h):
    r = h.login("  jane@example.org ")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["access_token"] == body["token"] and body["expires_in"] == 900

    claims = claims_of(body["access_token"])
    assert claims["sub"] == "id-jane" and claims["exp"] > time.time()
    assert claims["roles"] == ["enumerator"] and claims["org"] == "Kampala North"
    assert claims["name"] == "Jane" and claims["preferred_username"] == "jane"
    assert {"jti", "sid", "kid"} <= set(claims) | set(jwt.get_unverified_header(body["access_token"]))


@pytest.mark.parametrize("username, password", [("jane", "wrong"), ("nobody", "x"), ("", "x"), ("jane", "")])
def test_bad_credentials_are_401_or_400(h, username, password):
    r = h.login(username, password)
    assert r.status_code in (400, 401) and "detail" in r.json()


@pytest.mark.parametrize("overrides", [
    {"emailVerified": False},
    {"roles": []},
    {"properties": {}},
])
def test_an_account_without_verification_role_or_area_is_pending(overrides):
    h = Harness()
    h.casdoor.add(casdoor_user("jane", **overrides))
    r = h.login()
    assert r.status_code == 403
    assert r.json() == {"code": "account_pending", "detail": "Account awaiting approval"}


def test_an_admin_needs_no_area():
    h = Harness()
    h.casdoor.add(casdoor_user("root", roles=[{"name": "admin"}], properties={}))
    assert claims_of(h.token(username="root"))["roles"] == ["admin"]


def test_casdoor_role_names_can_be_mapped_and_extra_permissions_pass_through():
    h = Harness(role_map={"Field Supervisor": "supervisor"})
    h.casdoor.add(casdoor_user(
        "sam", roles=[{"name": "Field Supervisor"}],
        permissions=[{"name": "admin:sessions:revoke"}, {"name": "records:capture"}, {"name": "Weird Name"}],
    ))
    claims = claims_of(h.token(username="sam"))
    assert claims["roles"] == ["supervisor"]
    # Implied permissions and non-permission names are left out.
    assert claims["permissions"] == ["admin:sessions:revoke"]


def test_repeated_failures_are_throttled(h):
    for _ in range(5):
        assert h.login(password="wrong").status_code == 401
    r = h.login()  # even the right password
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


def test_casdoor_down_is_503_not_invalid_credentials(h):
    h.casdoor.down = True
    assert h.login().status_code == 503


# ── SSO code exchange (PKCE) ──────────────────────────────────────────────────

VERIFIER = "v" * 43 + "-._~abc"
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


def exchange(h: Harness, code: str = "c-1", verifier: str = VERIFIER, redirect: str = "mobile://auth"):
    return h.client.post("/auth/callback", json={
        "code": code, "state": "s", "code_verifier": verifier, "redirect_uri": redirect,
    })


def test_a_pkce_code_is_exchanged_through_casdoor(h):
    h.casdoor.codes["c-1"] = ("jane", CHALLENGE)
    r = exchange(h)
    assert r.status_code == 200, r.text
    assert claims_of(r.json()["access_token"])["sub"] == "id-jane"


def test_a_wrong_verifier_or_reused_code_is_400(h):
    h.casdoor.codes["c-1"] = ("jane", CHALLENGE)
    assert exchange(h, verifier="w" * 50).status_code == 400
    assert exchange(h).status_code == 400  # the code was consumed


def test_a_malformed_verifier_never_reaches_casdoor(h):
    assert exchange(h, verifier="short").status_code == 400
    assert h.casdoor.calls == []


def test_redirect_uris_are_allow_listed_when_configured():
    h = Harness(redirect_uris=["mobile://auth"])
    h.casdoor.add(casdoor_user("jane"))
    h.casdoor.codes["c-1"] = ("jane", CHALLENGE)
    assert exchange(h, redirect="https://evil.example/cb").status_code == 400
    assert exchange(h).status_code == 200


# ── registration ──────────────────────────────────────────────────────────────

REGISTRATION = {"name": "  Jane   Doe ", "email": "New@Example.org", "phone": "+256700000000",
                "password": "fieldwork2026"}


def test_registration_creates_a_pending_account_without_a_session(h):
    r = h.client.post("/auth/register", json=REGISTRATION)
    assert r.status_code == 201 and r.json() == {"status": "pending_verification"}
    assert "access_token" not in r.text

    (user,) = [u for u in h.casdoor.users.values() if u["email"] == "new@example.org"]
    assert user["displayName"] == "Jane Doe" and user["emailVerified"] is False
    assert user["properties"] == {"phone": "+256700000000"}

    # Pending until verified and approved.
    r = h.login("new@example.org", "fieldwork2026")
    assert r.status_code == 403 and r.json()["code"] == "account_pending"


def test_a_registered_email_is_409(h):
    r = h.client.post("/auth/register", json={**REGISTRATION, "email": "jane@example.org"})
    assert r.status_code == 409


@pytest.mark.parametrize("change", [
    {"email": "not-an-email"},
    {"phone": "0700000000"},
    {"password": "short1"},
    {"password": "no-digits-here"},
    {"name": "   "},
])
def test_registration_rules_are_enforced_again(h, change):
    assert h.client.post("/auth/register", json={**REGISTRATION, **change}).status_code == 422


def test_email_verification_marks_the_casdoor_user_verified(h):
    import asyncio
    from smartai.auth.schemas import RegisterRequest

    pending = asyncio.run(h.service.register(RegisterRequest(**REGISTRATION), ip="1.2.3.4"))
    r = h.client.get("/auth/verify-email", params={"token": pending.token})
    assert r.status_code == 200 and "Email confirmed" in r.text
    (user,) = [u for u in h.casdoor.users.values() if u["email"] == "new@example.org"]
    assert user["emailVerified"] is True
    # Single use.
    assert h.client.get("/auth/verify-email", params={"token": pending.token}).status_code == 400


def test_verification_writes_back_fields_the_model_does_not_declare(h):
    """`update-user` replaces the whole Casdoor record; nothing may be dropped."""
    import asyncio
    from smartai.auth.schemas import RegisterRequest

    pending = asyncio.run(h.service.register(RegisterRequest(**REGISTRATION), ip="1.2.3.4"))
    (user,) = [u for u in h.casdoor.users.values() if u["email"] == "new@example.org"]
    user.update(avatar="https://img/a.png", affiliation="Utility Co", tag="field")
    h.client.get("/auth/verify-email", params={"token": pending.token})

    updated = h.casdoor.users[user["name"]]
    assert updated["emailVerified"] is True
    assert (updated["avatar"], updated["affiliation"], updated["tag"]) == (
        "https://img/a.png", "Utility Co", "field",
    )


def test_casdoor_nulls_parse_as_empty():
    from smartai.auth.casdoor_models import CasdoorUser

    user = CasdoorUser.model_validate(
        {"owner": "o", "name": "n", "roles": None, "permissions": None, "properties": None}
    )
    assert (user.role_names, user.permission_names, user.field("properties.area")) == ([], [], None)


def test_registration_is_rate_limited_per_ip():
    h = Harness(register_max_per_ip=2)
    for n in range(2):
        assert h.client.post("/auth/register", json={**REGISTRATION, "email": f"u{n}@x.org"}).status_code == 201
    assert h.client.post("/auth/register", json={**REGISTRATION, "email": "u9@x.org"}).status_code == 429


# ── refresh ───────────────────────────────────────────────────────────────────


def test_refresh_rotates_the_token(h):
    old = h.token()
    r = h.refresh(old)
    assert r.status_code == 200, r.text
    new = r.json()["access_token"]
    assert claims_of(new)["jti"] != claims_of(old)["jti"]
    assert claims_of(new)["sid"] == claims_of(old)["sid"]


def test_an_expired_token_refreshes_within_the_grace_window():
    h = Harness(access_token_ttl_seconds=1)
    h.casdoor.add(casdoor_user("jane"))
    # The same token as issued, but expired an hour ago.
    claims = claims_of(h.token())
    expired = h.service.keys.sign({**claims, "exp": int(time.time()) - 3600, "iat": int(time.time()) - 4000})
    assert h.refresh(expired).status_code == 200


def test_a_token_past_the_grace_window_is_401(h):
    claims = claims_of(h.token())
    stale = h.service.keys.sign({**claims, "exp": int(time.time()) - 8 * 24 * 3600})
    assert h.refresh(stale).status_code == 401


def test_a_token_signed_by_another_key_is_rejected(h):
    claims = claims_of(h.token())
    forged = KeySet(KeySet.generate()).sign(claims)
    assert not h.service.issued_here(forged)
    import asyncio
    from smartai.auth.mobile import AuthError

    with pytest.raises(AuthError) as err:
        asyncio.run(h.service.refresh(forged, ip="1.2.3.4"))
    assert err.value.status_code == 401


def test_a_tampered_token_is_401(h):
    token = h.token()
    header, payload, signature = token.split(".")
    claims = {**claims_of(token), "roles": ["admin"]}
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    assert h.refresh(f"{header}.{body}.{signature}").status_code == 401


def test_a_lost_refresh_response_can_be_retried_briefly(h):
    old = h.token()
    assert h.refresh(old).status_code == 200
    assert h.refresh(old).status_code == 200  # within the reuse window


def test_replaying_a_rotated_token_later_revokes_the_session():
    h = Harness(refresh_reuse_window_seconds=0)
    h.casdoor.add(casdoor_user("jane"))
    first = h.token()
    second = h.refresh(first).json()["access_token"]
    time.sleep(1.1)
    assert h.refresh(first).status_code == 401       # theft signal
    assert h.refresh(second).status_code == 401      # ...and the whole session is gone


def test_refresh_rechecks_the_user_in_casdoor():
    h = Harness(user_recheck_seconds=0)
    h.casdoor.add(casdoor_user("jane"))
    token = h.token()
    h.casdoor.users["jane"]["isForbidden"] = True
    assert h.refresh(token).status_code == 401


def test_refresh_survives_a_short_casdoor_outage():
    h = Harness(user_recheck_seconds=0)
    h.casdoor.add(casdoor_user("jane"))
    token = h.token()
    h.casdoor.down = True
    assert h.refresh(token).status_code == 200


def test_role_changes_reach_the_next_token():
    h = Harness(user_recheck_seconds=0)
    h.casdoor.add(casdoor_user("jane"))
    token = h.token()
    h.casdoor.users["jane"]["roles"] = [{"name": "supervisor"}]
    new = h.refresh(token).json()["access_token"]
    assert claims_of(new)["roles"] == ["supervisor"]


# ── using the token, revocation ───────────────────────────────────────────────


def protected_app(h: Harness) -> TestClient:
    from smartai.auth.utils import get_current_user
    from fastapi import Depends

    @h.app.get("/whoami")
    async def whoami(user=Depends(get_current_user)):
        return {"sub": user.sub, "roles": user.roles, "org": user.org}

    return TestClient(h.app)


def test_the_token_authenticates_api_calls(h):
    client = protected_app(h)
    token = h.token()
    r = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert r.json() == {"sub": "id-jane", "roles": ["enumerator"], "org": "Kampala North"}


def test_an_expired_token_is_401_on_api_calls():
    h = Harness(access_token_ttl_seconds=1)
    h.casdoor.add(casdoor_user("jane"))
    client = protected_app(h)
    claims = claims_of(h.token())
    expired = h.service.keys.sign({**claims, "exp": int(time.time()) - 120})
    assert client.get("/whoami", headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_signing_out_revokes_the_session_everywhere_at_once(h):
    client = protected_app(h)
    token = h.token()
    auth = {"Authorization": f"Bearer {token}"}
    assert client.post("/auth/sessions/revoke", headers=auth).json() == {"revoked": 1}
    assert client.get("/whoami", headers=auth).status_code == 401
    assert h.refresh(token).status_code == 401


def test_remote_wipe_needs_the_permission_and_signs_the_user_out(h):
    h.casdoor.add(casdoor_user("sam", roles=[{"name": "admin"}], properties={},
                               permissions=[{"name": "admin:sessions:revoke"}]))
    client = protected_app(h)
    jane = h.token()
    jane_again = h.token()
    auth_jane = {"Authorization": f"Bearer {jane}"}
    assert client.post("/auth/admin/users/id-jane/sessions/revoke", headers=auth_jane).status_code == 403

    admin = {"Authorization": f"Bearer {h.token(username='sam')}"}
    r = client.post("/auth/admin/users/id-jane/sessions/revoke", headers=admin)
    assert r.json() == {"revoked": 2}
    for token in (jane, jane_again):
        assert client.get("/whoami", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_jwks_publishes_the_verification_key(h):
    token = h.token()
    (key,) = h.client.get("/auth/.well-known/jwks.json").json()["keys"]
    assert key["kid"] == jwt.get_unverified_header(token)["kid"] and key["alg"] == "ES256"
    public = jwt.PyJWK(key).key
    assert jwt.decode(token, public, algorithms=["ES256"], audience="smartai-mobile")["sub"] == "id-jane"


# ── signing with the Casdoor application's cert ───────────────────────────────


def casdoor_harness(**mobile: Any) -> Harness:
    h = Harness(casdoor_keys=True, **mobile)
    h.casdoor.add(casdoor_user("jane"))
    return h


def test_tokens_are_signed_with_the_applications_casdoor_cert():
    h = casdoor_harness()
    token = h.token()

    header = jwt.get_unverified_header(token)
    assert (header["kid"], header["alg"]) == ("cert-built-in", "RS256")
    # Verifiable with the certificate Casdoor shows for the application.
    public = x509.load_pem_x509_certificate(CASDOOR_CERT.encode()).public_key()
    claims = jwt.decode(token, public, algorithms=["RS256"], audience="smartai-mobile")
    assert claims["iss"] == "smartai" and claims["sub"] == "id-jane"
    # Casdoor's certificate was learnt from the download: no certificate file needed.
    assert "/api/get-cert" in h.casdoor.calls


def test_casdoor_issued_tokens_share_the_kid_but_are_not_taken_for_ours():
    h = casdoor_harness()
    h.token()
    casdoor_token = h.casdoor._token_for(h.casdoor.users["jane"])["access_token"]
    assert jwt.get_unverified_header(casdoor_token)["kid"] == "cert-built-in"
    assert not h.service.issued_here(casdoor_token)


def test_the_cert_is_found_under_the_organisation_too():
    h = casdoor_harness()
    h.casdoor.cert_owner = "field-org"
    assert h.login().status_code == 200


def test_an_explicitly_named_cert_skips_the_application_lookup():
    h = casdoor_harness(casdoor_cert="cert-built-in", casdoor_cert_owner="admin")
    h.token()
    assert "/api/get-application" not in h.casdoor.calls


def test_a_masked_private_key_is_a_clear_503_and_never_logged(caplog):
    h = casdoor_harness()
    h.casdoor.mask_private_key = True
    r = h.login()
    assert r.status_code == 503
    assert "without its private key" in caplog.text
    assert "PRIVATE KEY" not in caplog.text


def test_casdoor_down_at_first_use_is_503_then_recovers():
    h = casdoor_harness()
    h.casdoor.down = True
    assert h.login().status_code == 503
    h.casdoor.down = False
    h.service._keys_due = 0  # the 30 s retry delay has passed
    assert h.login().status_code == 200


def test_a_key_rotated_in_casdoor_is_picked_up_and_old_tokens_keep_working():
    h = casdoor_harness()
    old = h.token()
    h.casdoor.rotate_cert()
    h.service._keys_due = 0  # casdoor_key_refresh_seconds elapsed

    new = h.token()
    assert jwt.get_unverified_header(new)["kid"] == jwt.get_unverified_header(old)["kid"]
    rotated_public = x509.load_pem_x509_certificate(h.casdoor.certificate.encode()).public_key()
    jwt.decode(new, rotated_public, algorithms=["RS256"], audience="smartai-mobile")
    # Same kid, previous key: still verifies until it expires.
    assert h.refresh(old).status_code == 200
    # Casdoor's own tokens are now checked against the rotated certificate.
    assert h.login().status_code == 200


def test_a_failed_re_read_keeps_the_current_key():
    h = casdoor_harness()
    token = h.token()
    h.casdoor.down = True
    h.service._keys_due = 0
    h.client.get("/auth/.well-known/jwks.json")  # triggers the re-read
    h.casdoor.down = False
    assert h.refresh(token).status_code == 200


def test_jwks_publishes_the_casdoor_cert_key():
    h = casdoor_harness()
    token = h.token()
    (key,) = h.client.get("/auth/.well-known/jwks.json").json()["keys"]
    assert (key["kid"], key["alg"], key["kty"]) == ("cert-built-in", "RS256", "RSA")
    assert jwt.decode(token, jwt.PyJWK(key).key, algorithms=["RS256"], audience="smartai-mobile")


def test_cert_models_keep_the_private_key_out_of_reprs():
    from smartai.auth.casdoor_models import CasdoorCert

    cert = CasdoorCert.model_validate({"owner": "admin", "name": "c", "privateKey": _private_pem(CASDOOR_KEY)})
    assert cert.has_private_key
    assert "PRIVATE" not in repr(cert) and "PRIVATE" not in str(cert.model_dump())


# ── organisation directory (form permissions) ─────────────────────────────────


def test_tokens_carry_the_casdoor_organisation_and_groups(h):
    h.casdoor.add(casdoor_user("gus", groups=["field-org/district-managers"]))
    claims = claims_of(h.token(username="gus"))
    assert (claims["organization"], claims["groups"]) == ("field-org", ["field-org/district-managers"])


def test_designers_read_their_organisations_roles_and_groups(h):
    h.casdoor.add(casdoor_user("dee", permissions=[{"name": "forms:design"}]))
    designer = {"Authorization": f"Bearer {h.token(username='dee')}"}
    r = h.client.get("/auth/directory", headers=designer)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "organization": "field-org",
        "roles": [{"name": "supervisor", "displayName": "Supervisor"}],
        "groups": [{"name": "district-managers", "displayName": None}],
        "appRoles": ["enumerator", "supervisor", "admin"],
        "available": True,
    }
    enumerator = {"Authorization": f"Bearer {h.token()}"}
    assert h.client.get("/auth/directory", headers=enumerator).status_code == 403

    h.casdoor.down = True
    r = h.client.get("/auth/directory", headers=designer)
    assert (r.status_code, r.json()["available"], r.json()["roles"]) == (200, False, [])
