"""Server-side Casdoor client used by mobile auth.

The bundled `casdoor.AsyncCasdoorSDK` shares one aiohttp session attribute across
concurrent requests (they overwrite each other) and cannot pass a PKCE
`code_verifier`, so mobile auth talks to Casdoor through this small client
instead: one pooled `httpx.AsyncClient`, explicit timeouts, and errors split into
"Casdoor said no" (:class:`CasdoorRejected`) and "Casdoor is unreachable"
(:class:`CasdoorUnavailable`), which the API answers 401/400 and 503 respectively.

Casdoor does every credential check — username/password (Resource Owner Password
grant) and SSO, Google included, via the authorization-code grant. This API never
talks to Google or holds user passwords.
"""

from __future__ import annotations

import logging
from functools import cached_property
from typing import Any, Optional

import httpx
import jwt
from cryptography import x509
from pydantic import ValidationError

from smartai.auth.casdoor_models import (
    CasdoorEnvelope,
    CasdoorToken,
    CasdoorTokenClaims,
    CasdoorTokenError,
    CasdoorUser,
    NewCasdoorUser,
)
from smartai.core.settings import AuthSettings

logger = logging.getLogger(__name__)

__all__ = ("CasdoorClient", "CasdoorRejected", "CasdoorUnavailable")


class CasdoorUnavailable(RuntimeError):
    """Casdoor could not be reached or answered with a server error."""


class CasdoorRejected(ValueError):
    """Casdoor refused the request (bad credentials, bad code, invalid user data)."""

    def __init__(self, message: str, code: Optional[str] = None) -> None:
        super().__init__(message)
        self.code = code


class CasdoorClient:
    def __init__(
        self,
        settings: AuthSettings,
        *,
        timeout: float = 10.0,
        http: Optional[httpx.AsyncClient] = None,
        certificate_pem: Optional[str] = None,
    ) -> None:
        self._settings = settings
        self._http = http or httpx.AsyncClient(
            base_url=settings.server.rstrip("/"),
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
            follow_redirects=False,
        )
        self._certificate_pem = certificate_pem

    @property
    def org(self) -> str:
        return self._settings.org_name

    @cached_property
    def _public_key(self):
        pem = self._certificate_pem
        if pem is None:
            if not self._settings.certificate:
                raise RuntimeError("auth.certificate (Casdoor's signing certificate) is not set")
            with open(self._settings.certificate, "rb") as handle:
                pem = handle.read().decode()
        return x509.load_pem_x509_certificate(pem.encode()).public_key()

    async def close(self) -> None:
        await self._http.aclose()

    # ── transport ────────────────────────────────────────────────────────────

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise CasdoorUnavailable(f"Casdoor unreachable: {type(exc).__name__}") from exc
        if response.status_code >= 500:
            raise CasdoorUnavailable(f"Casdoor answered {response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise CasdoorUnavailable("Casdoor answered with a non-JSON body") from exc

    @property
    def _basic_auth(self) -> httpx.BasicAuth:
        return httpx.BasicAuth(self._settings.client_id, self._settings.client_secret)

    async def _api(self, method: str, path: str, **kwargs: Any) -> CasdoorEnvelope:
        """Casdoor's management API: `{status, msg, data}` envelopes."""
        body = await self._request(method, path, auth=self._basic_auth, **kwargs)
        try:
            envelope = CasdoorEnvelope.model_validate(body)
        except ValidationError as exc:
            raise CasdoorUnavailable("unexpected Casdoor response") from exc
        if not envelope.ok:
            raise CasdoorRejected(envelope.msg or "Casdoor rejected the request")
        return envelope

    async def _user(self, params: dict[str, str]) -> Optional[CasdoorUser]:
        envelope = await self._api("GET", "/api/get-user", params=params)
        if not envelope.data:
            return None
        try:
            return CasdoorUser.model_validate(envelope.data)
        except ValidationError as exc:
            raise CasdoorUnavailable(f"unexpected Casdoor user record: {exc}") from exc

    # ── tokens ───────────────────────────────────────────────────────────────

    async def _token(self, form: dict[str, str]) -> CasdoorToken:
        form = {
            **form,
            "client_id": self._settings.client_id,
            "client_secret": self._settings.client_secret,
        }
        body = await self._request("POST", "/api/login/oauth/access_token", data=form)
        if not isinstance(body, dict):
            raise CasdoorUnavailable("unexpected Casdoor token response")
        if not body.get("error"):
            try:
                return CasdoorToken.model_validate(body)
            except ValidationError:
                pass  # no usable token: treat as a refusal below
        error = CasdoorTokenError.model_validate(body)
        raise CasdoorRejected(error.error_description or error.error, code=error.error)

    async def password_grant(self, username: str, password: str) -> CasdoorToken:
        """Resource Owner Password grant; the application must allow the `password` grant."""
        return await self._token(
            {"grant_type": "password", "username": username, "password": password, "scope": "openid"}
        )

    async def exchange_code(
        self, code: str, *, code_verifier: str, redirect_uri: Optional[str]
    ) -> CasdoorToken:
        """Authorization-code grant with PKCE (Casdoor verifies the verifier)."""
        form = {"grant_type": "authorization_code", "code": code, "code_verifier": code_verifier}
        if redirect_uri:
            form["redirect_uri"] = redirect_uri
        return await self._token(form)

    def verify_token(self, access_token: str) -> CasdoorTokenClaims:
        """Claims of a Casdoor-issued JWT, signature and audience checked."""
        try:
            claims = jwt.decode(
                access_token,
                self._public_key,
                algorithms=["RS256", "RS512", "ES256", "ES384"],
                audience=self._settings.client_id,
                options={"require": ["exp", "sub"]},
            )
            return CasdoorTokenClaims.model_validate(claims)
        except (jwt.PyJWTError, ValidationError) as exc:
            raise CasdoorRejected(f"invalid Casdoor token: {exc}") from exc

    # ── users ────────────────────────────────────────────────────────────────

    async def get_user(self, owner: str, name: str) -> Optional[CasdoorUser]:
        return await self._user({"id": f"{owner}/{name}"})

    async def find_user_by_email(self, email: str) -> Optional[CasdoorUser]:
        return await self._user({"owner": self.org, "email": email})

    async def add_user(self, user: NewCasdoorUser) -> None:
        envelope = await self._api("POST", "/api/add-user", json=user.to_api())
        if envelope.data not in ("Affected", True):
            raise CasdoorRejected(f"user not created ({envelope.data})")

    async def update_user(self, user: CasdoorUser) -> None:
        await self._api("POST", "/api/update-user", params={"id": user.key}, json=user.to_api())
