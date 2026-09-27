"""Live checks against the Casdoor server named in the runtime config's `auth:` section.

Opt-in, since they need the network and the real config file:

    SMARTAI_LIVE_AUTH=1 uv run pytest tests/test_auth_live.py

`SMARTAI_CONFIG` overrides the config path (default `/opt/smartai/config.ini`).
Set `SMARTAI_LIVE_USERNAME` / `SMARTAI_LIVE_PASSWORD` to also sign in a real user
and verify the token Casdoor issues against the local certificate.

The local certificate (`auth.certificate`) is what `CasdoorClient` falls back to for
verifying Casdoor's tokens, so it must hold the same public key Casdoor signs with.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import secrets
from datetime import datetime, timezone
from typing import Any

import httpx
import jwt
import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from casdoor import AsyncCasdoorSDK
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from smartai.auth.casdoor_client import CasdoorClient, CasdoorRejected
from smartai.auth.config import Config
from smartai.auth.mobile import MobileAuthService
from smartai.auth.router import router as auth_router
from smartai.core.settings import AuthSettings, MobileAuthSettings
from smartai.core.state import MemoryStateStore

CONFIG_PATH = os.environ.get("SMARTAI_CONFIG", "/opt/smartai/config.ini")
USERNAME = os.environ.get("SMARTAI_LIVE_USERNAME")
PASSWORD = os.environ.get("SMARTAI_LIVE_PASSWORD")

pytestmark = [
    pytest.mark.skipif(os.environ.get("SMARTAI_LIVE_AUTH") != "1", reason="set SMARTAI_LIVE_AUTH=1"),
    pytest.mark.skipif(not os.path.exists(CONFIG_PATH), reason=f"{CONFIG_PATH} not found"),
]

needs_user = pytest.mark.skipif(
    not (USERNAME and PASSWORD), reason="set SMARTAI_LIVE_USERNAME and SMARTAI_LIVE_PASSWORD"
)


def _spki(key: Any) -> bytes:
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


@pytest.fixture(scope="module")
def settings() -> AuthSettings:
    with open(CONFIG_PATH) as handle:
        auth = yaml.safe_load(handle)["auth"]
    return AuthSettings(**auth)


@pytest.fixture(scope="module")
def local_cert(settings) -> x509.Certificate:
    assert settings.certificate, "auth.certificate is not set"
    with open(settings.certificate, "rb") as handle:
        return x509.load_pem_x509_certificate(handle.read())


@pytest.fixture(scope="module")
def server(settings) -> str:
    return settings.server.rstrip("/")


def run(coro_fn):
    """Run `coro_fn(client)` with a fresh live client that verifies with the local PEM."""

    async def main(settings: AuthSettings):
        client = CasdoorClient(settings)  # no certificate_pem: reads auth.certificate
        try:
            return await coro_fn(client)
        finally:
            await client.close()

    return lambda settings: asyncio.run(main(settings))


# ── the local certificate ────────────────────────────────────────────────────


def test_local_certificate_is_currently_valid(local_cert):
    now = datetime.now(timezone.utc)
    assert local_cert.not_valid_before_utc <= now <= local_cert.not_valid_after_utc


def test_discovery_names_this_server_as_issuer(server):
    config = httpx.get(f"{server}/.well-known/openid-configuration", timeout=15).json()
    assert config["issuer"].rstrip("/") == server
    assert config["token_endpoint"] == f"{server}/api/login/oauth/access_token"


def test_local_certificate_key_is_published_in_casdoors_jwks(server, local_cert):
    keys = httpx.get(f"{server}/.well-known/jwks", timeout=15).json()["keys"]
    published = {_spki(jwt.PyJWK(key).key): key.get("kid") for key in keys}
    assert _spki(local_cert.public_key()) in published, (
        f"{local_cert.subject.rfc4514_string()} is not among Casdoor's keys {sorted(published.values())}"
    )


def test_local_certificate_is_the_applications_signing_cert(settings, local_cert):
    async def check(client: CasdoorClient):
        application = await client.get_application()
        assert application is not None, f"application {settings.application_name!r} not found"
        cert = await client.signing_cert()
        return application.cert, cert

    cert_name, cert = run(check)(settings)
    assert cert.name == cert_name
    live = x509.load_pem_x509_certificate(cert.certificate.encode())
    assert _spki(live.public_key()) == _spki(local_cert.public_key()), (
        f"{settings.certificate} does not match Casdoor cert {cert.owner}/{cert.name}: "
        "re-download it from Casdoor's Certs page"
    )


def test_a_token_from_another_key_fails_local_verification(settings):
    forged = jwt.encode(
        {"sub": "x", "aud": settings.client_id, "exp": 4102444800},
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
        algorithm="RS256",
    )

    async def check(client: CasdoorClient):
        with pytest.raises(CasdoorRejected):
            client.verify_token(forged)

    run(check)(settings)


# ── Casdoor endpoints through CasdoorClient ──────────────────────────────────


def test_client_credentials_are_accepted_and_bad_passwords_refused(settings):
    async def check(client: CasdoorClient):
        with pytest.raises(CasdoorRejected) as refused:
            await client.password_grant("smartai-live-test-no-such-user", "wrong-password")
        return refused.value

    refused = run(check)(settings)
    # invalid_client would mean client_id/client_secret are wrong.
    assert refused.code == "invalid_grant", f"{refused.code}: {refused}"


@needs_user
def test_casdoor_token_verifies_against_the_local_certificate(settings):
    async def check(client: CasdoorClient):
        token = await client.password_grant(USERNAME, PASSWORD)
        claims = client.verify_token(token.access_token)
        return token.access_token, claims, await client.get_user(claims.owner, claims.name)

    access_token, claims, user = run(check)(settings)
    assert user is not None and user.name == claims.name
    assert jwt.get_unverified_header(access_token)["alg"] in ("RS256", "RS512", "ES256", "ES384")


# ── this API's auth endpoints, backed by the live Casdoor ────────────────────


@pytest.fixture(scope="module")
def api(settings):
    live = settings.model_copy(update={"mobile": MobileAuthSettings(signing_key_source="casdoor")})
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key=secrets.token_urlsafe(32))
    app.include_router(auth_router)
    app.mobile_auth = MobileAuthService(
        live, casdoor=CasdoorClient(live), state=MemoryStateStore(), keys=None
    )
    # The web /callback branch uses the Casdoor SDK, verifying with the local PEM.
    with open(settings.certificate) as handle:
        app.auth_config = Config(sdk=AsyncCasdoorSDK(
            endpoint=settings.server, client_id=settings.client_id,
            client_secret=settings.client_secret, certificate=handle.read(),
            org_name=settings.org_name, application_name=settings.application_name,
        ))
    with TestClient(app) as client:
        yield client


def test_jwks_endpoint_publishes_the_local_certificate_key(api, local_cert):
    response = api.get("/auth/.well-known/jwks.json")
    assert response.status_code == 200, response.text
    keys = [jwt.PyJWK(key).key for key in response.json()["keys"]]
    assert _spki(local_cert.public_key()) in {_spki(key) for key in keys}


def test_password_login_with_bad_credentials_is_401(api):
    response = api.post(
        "/auth/login/password",
        json={"username": "smartai-live-test-no-such-user", "password": "wrong-password"},
    )
    assert response.status_code == 401, response.text


@needs_user
def test_password_login_issues_a_token_signed_by_the_local_certificate_key(api, local_cert):
    response = api.post("/auth/login/password", json={"username": USERNAME, "password": PASSWORD})
    if response.status_code == 403 and response.json().get("code") == "account_pending":
        pytest.skip("the live user has no verified email, role or area yet")
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    claims = jwt.decode(token, local_cert.public_key(), algorithms=["RS256"], audience="smartai-mobile")

    refreshed = api.post("/auth/refresh", json={"token": token})
    assert refreshed.status_code == 200, refreshed.text
    assert jwt.decode(
        refreshed.json()["access_token"], local_cert.public_key(),
        algorithms=["RS256"], audience="smartai-mobile",
    )["sub"] == claims["sub"]


# ── /auth/callback ───────────────────────────────────────────────────────────

VERIFIER = secrets.token_urlsafe(48)
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


def _redirect_uri(settings: AuthSettings) -> str:
    # auth.redirect_uri: one of the application's redirect URIs in Casdoor.
    return getattr(settings, "redirect_uri", None) or ""


def casdoor_code(settings: AuthSettings, *, challenge: str | None = None) -> str:
    """A real authorization code: what Casdoor's login page returns to the app."""
    params = {
        "clientId": settings.client_id, "responseType": "code", "scope": "openid",
        "redirectUri": _redirect_uri(settings), "state": "live-test",
    }
    if challenge:
        params.update(code_challenge=challenge, code_challenge_method="S256")
    body = httpx.post(
        f"{settings.server.rstrip('/')}/api/login", params=params, timeout=15,
        json={"application": settings.application_name, "organization": settings.org_name,
              "username": USERNAME, "password": PASSWORD, "type": "code", "autoSignin": True},
    ).json()
    assert body.get("status") == "ok" and body.get("data"), f"Casdoor login failed: {body.get('msg')}"
    return body["data"]


def mobile_callback(api, settings, code: str, verifier: str = VERIFIER):
    return api.post("/auth/callback", json={
        "code": code, "state": "live-test", "code_verifier": verifier,
        "redirect_uri": _redirect_uri(settings),
    })


def test_callback_with_an_unknown_code_is_400(api, settings):
    response = mobile_callback(api, settings, "smartai-live-test-bogus-code")
    # 400, not 503: Casdoor was reached and refused the code.
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Invalid or expired authorization code."


def test_callback_with_a_malformed_verifier_is_400(api, settings):
    response = mobile_callback(api, settings, "smartai-live-test-bogus-code", verifier="short")
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Invalid code exchange request."


def test_web_callback_with_an_unknown_code_issues_no_token(api):
    response = api.post("/auth/callback", json={"code": "smartai-live-test-bogus-code", "state": "s"})
    assert response.status_code == 401, response.text
    assert "token" not in response.json()


@needs_user
def test_callback_exchanges_a_pkce_code_for_a_token_signed_by_the_local_certificate_key(
    api, settings, local_cert
):
    response = mobile_callback(api, settings, casdoor_code(settings, challenge=CHALLENGE))
    if response.status_code == 403 and response.json().get("code") == "account_pending":
        pytest.skip("the live user has no verified email, role or area yet")
    assert response.status_code == 200, response.text
    claims = jwt.decode(
        response.json()["access_token"], local_cert.public_key(),
        algorithms=["RS256"], audience="smartai-mobile",
    )
    assert claims["preferred_username"] == USERNAME or claims.get("email") == USERNAME


@needs_user
def test_callback_rejects_a_pkce_code_with_the_wrong_verifier(api, settings):
    code = casdoor_code(settings, challenge=CHALLENGE)
    assert mobile_callback(api, settings, code, verifier=secrets.token_urlsafe(48)).status_code == 400


@needs_user
def test_web_callback_returns_a_casdoor_token_verified_by_the_local_certificate(
    api, settings, local_cert
):
    response = api.post("/auth/callback", json={"code": casdoor_code(settings), "state": "live-test"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("status") == "ok", body
    claims = jwt.decode(
        body["token"], local_cert.public_key(),
        algorithms=["RS256"], audience=settings.client_id,
    )
    assert claims["name"] == body["claims"]["name"]
