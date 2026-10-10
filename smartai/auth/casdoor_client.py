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
from typing import Any, Optional, TypeVar

from pydantic import BaseModel

import httpx
import jwt
from cryptography import x509
from pydantic import ValidationError

from smartai.auth.casdoor_models import (
    CasdoorApplication,
    CasdoorCert,
    CasdoorDirectoryEntry,
    CasdoorEnvelope,
    CasdoorGroup,
    CasdoorPermission,
    CasdoorRole,
    CasdoorToken,
    CasdoorTokenClaims,
    CasdoorTokenError,
    CasdoorUser,
    NewCasdoorUser,
)
from smartai.core.settings import AuthSettings

logger = logging.getLogger(__name__)

_Model = TypeVar("_Model", bound=BaseModel)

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
        self._verify_key: Optional[tuple[str, Any]] = None

    @property
    def org(self) -> str:
        return self._settings.org_name

    def _public_key(self):
        """Key that verifies Casdoor-issued tokens.

        The certificate downloaded with the application's cert wins (it follows
        rotations in Casdoor); `auth.certificate` is the fallback.
        """
        pem = self._certificate_pem
        if pem is None:
            if not self._settings.certificate:
                raise CasdoorUnavailable(
                    "Casdoor's certificate is unknown: set auth.certificate or sign mobile "
                    "tokens with the Casdoor cert (auth.mobile.signing_key_source)"
                )
            with open(self._settings.certificate, "rb") as handle:
                pem = handle.read().decode()
            self._certificate_pem = pem
        if self._verify_key is None or self._verify_key[0] != pem:
            self._verify_key = (pem, x509.load_pem_x509_certificate(pem.encode()).public_key())
        return self._verify_key[1]

    def trust_certificate(self, pem: str) -> None:
        """Verify Casdoor's tokens with this certificate from now on."""
        self._certificate_pem = pem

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
                self._public_key(),
                algorithms=["RS256", "RS512", "ES256", "ES384"],
                audience=self._settings.client_id,
                options={"require": ["exp", "sub"]},
            )
            return CasdoorTokenClaims.model_validate(claims)
        except (jwt.PyJWTError, ValidationError) as exc:
            raise CasdoorRejected(f"invalid Casdoor token: {exc}") from exc
        except (OSError, ValueError) as exc:
            raise CasdoorUnavailable(f"Casdoor certificate unusable: {exc}") from exc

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

    # ── organisation directory ───────────────────────────────────────────────

    async def _directory(self, path: str, owner: str) -> list[CasdoorDirectoryEntry]:
        envelope = await self._api("GET", path, params={"owner": owner})
        try:
            return [CasdoorDirectoryEntry.model_validate(entry) for entry in envelope.data or []]
        except ValidationError as exc:
            raise CasdoorUnavailable(f"unexpected Casdoor {path} record: {exc}") from exc

    async def list_roles(self, owner: Optional[str] = None) -> list[CasdoorDirectoryEntry]:
        """The roles defined in an organisation (default: the app's)."""
        return await self._directory("/api/get-roles", owner or self.org)

    async def list_groups(self, owner: Optional[str] = None) -> list[CasdoorDirectoryEntry]:
        """The user groups of an organisation (default: the app's)."""
        return await self._directory("/api/get-groups", owner or self.org)

    # ── management: users, roles, groups, permissions ────────────────────────
    #
    # The `/auth/admin` routes call these with the application's credentials, so
    # the Casdoor application needs the rights to manage its organisation.

    @staticmethod
    def _parse(model: type[_Model], data: Any, what: str) -> _Model:
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            raise CasdoorUnavailable(f"unexpected Casdoor {what} record: {exc}") from exc

    async def _list(self, path: str, model: type[_Model], owner: str) -> list[_Model]:
        envelope = await self._api("GET", path, params={"owner": owner})
        return [self._parse(model, entry, path) for entry in envelope.data or []]

    async def _get(self, path: str, model: type[_Model], owner: str, name: str) -> Optional[_Model]:
        envelope = await self._api("GET", path, params={"id": f"{owner}/{name}"})
        return self._parse(model, envelope.data, path) if envelope.data else None

    async def _write(self, path: str, body: dict[str, Any], *, key: Optional[str] = None) -> bool:
        """add-/update-/delete-*: True when Casdoor changed something."""
        envelope = await self._api("POST", path, params={"id": key} if key else None, json=body)
        return envelope.data in ("Affected", True)

    async def list_users(self, owner: Optional[str] = None) -> list[CasdoorUser]:
        return await self._list("/api/get-users", CasdoorUser, owner or self.org)

    async def find_user_by_id(self, owner: str, user_id: str) -> Optional[CasdoorUser]:
        """A user by Casdoor's UUID (the token `sub`)."""
        return await self._user({"owner": owner, "userId": user_id})

    async def add_member(self, user: CasdoorUser) -> bool:
        """`add-user` for a user an administrator creates (fields as given)."""
        return await self._write("/api/add-user", user.to_api())

    async def delete_user(self, user: CasdoorUser) -> bool:
        return await self._write("/api/delete-user", user.to_api())

    async def list_role_records(self, owner: Optional[str] = None) -> list[CasdoorRole]:
        return await self._list("/api/get-roles", CasdoorRole, owner or self.org)

    async def get_role(self, owner: str, name: str) -> Optional[CasdoorRole]:
        return await self._get("/api/get-role", CasdoorRole, owner, name)

    async def add_role(self, role: CasdoorRole) -> bool:
        return await self._write("/api/add-role", role.to_api())

    async def update_role(self, role: CasdoorRole, *, name: Optional[str] = None) -> bool:
        """`name`: the role's current name, when the update renames it."""
        return await self._write("/api/update-role", role.to_api(), key=f"{role.owner}/{name or role.name}")

    async def delete_role(self, role: CasdoorRole) -> bool:
        return await self._write("/api/delete-role", role.to_api())

    async def list_group_records(self, owner: Optional[str] = None) -> list[CasdoorGroup]:
        return await self._list("/api/get-groups", CasdoorGroup, owner or self.org)

    async def get_group(self, owner: str, name: str) -> Optional[CasdoorGroup]:
        return await self._get("/api/get-group", CasdoorGroup, owner, name)

    async def add_group(self, group: CasdoorGroup) -> bool:
        return await self._write("/api/add-group", group.to_api())

    async def update_group(self, group: CasdoorGroup, *, name: Optional[str] = None) -> bool:
        return await self._write("/api/update-group", group.to_api(), key=f"{group.owner}/{name or group.name}")

    async def delete_group(self, group: CasdoorGroup) -> bool:
        return await self._write("/api/delete-group", group.to_api())

    async def list_permissions(self, owner: Optional[str] = None) -> list[CasdoorPermission]:
        return await self._list("/api/get-permissions", CasdoorPermission, owner or self.org)

    async def get_permission(self, owner: str, name: str) -> Optional[CasdoorPermission]:
        return await self._get("/api/get-permission", CasdoorPermission, owner, name)

    async def add_permission(self, permission: CasdoorPermission) -> bool:
        return await self._write("/api/add-permission", permission.to_api())

    async def update_permission(self, permission: CasdoorPermission, *, name: Optional[str] = None) -> bool:
        return await self._write(
            "/api/update-permission", permission.to_api(), key=f"{permission.owner}/{name or permission.name}"
        )

    async def delete_permission(self, permission: CasdoorPermission) -> bool:
        return await self._write("/api/delete-permission", permission.to_api())

    # ── application cert (token-signing key) ─────────────────────────────────

    async def get_application(self, name: Optional[str] = None) -> Optional[CasdoorApplication]:
        # Applications belong to the built-in "admin" owner, as in the SDK.
        envelope = await self._api(
            "GET", "/api/get-application",
            params={"id": f"admin/{name or self._settings.application_name}"},
        )
        return CasdoorApplication.model_validate(envelope.data) if envelope.data else None

    async def get_cert(self, owner: str, name: str) -> Optional[CasdoorCert]:
        envelope = await self._api("GET", "/api/get-cert", params={"id": f"{owner}/{name}"})
        if not envelope.data:
            return None
        try:
            return CasdoorCert.model_validate(envelope.data)
        except ValidationError:
            # The message would echo the input, private key included.
            raise CasdoorUnavailable("unexpected Casdoor cert record") from None

    async def signing_cert(
        self, *, name: Optional[str] = None, owner: Optional[str] = None
    ) -> CasdoorCert:
        """The cert (private key included) Casdoor signs this application's tokens with.

        The same workflow as the SDK: read the application's `cert` field, then
        fetch that cert with the application's client credentials. Casdoor keeps
        built-in certs under the "admin" owner and user-created ones under the
        organisation, so both are tried unless `owner` is given.
        """
        if not name:
            application = await self.get_application()
            if application is None or not application.cert:
                raise CasdoorRejected(
                    f"application {self._settings.application_name!r} has no cert configured"
                )
            name = application.cert
        for candidate in [owner] if owner else [self.org, "admin"]:
            cert = await self.get_cert(candidate, name)
            if cert is None:
                continue
            if not cert.has_private_key:
                raise CasdoorRejected(
                    f"Casdoor returned cert {candidate}/{name} without its private key: the "
                    "application's credentials need permission to read it"
                )
            return cert
        raise CasdoorRejected(f"cert {name!r} not found in Casdoor")
