"""Mobile authentication: Casdoor checks credentials, this API issues the tokens.

Flow
----
* ``POST /auth/login/password`` — the username/password go to Casdoor's Resource
  Owner Password grant; ``POST /auth/callback`` — the SSO code (Google and any
  other provider configured *in Casdoor*) is exchanged with Casdoor using the
  app's PKCE ``code_verifier``. The app never sees a client secret.
* The Casdoor user is then read back (roles, area, email verification, disabled
  flag). Until the email is verified and an admin has assigned a role and an
  area, sign-in answers 403 ``account_pending``.
* This API issues its own short-lived access token (asymmetric JWT, `kid`,
  `jti`, `sid`; signed with the Casdoor application's own cert by default, see
  `smartai.auth.jwt_keys`) carrying the claims the app decodes, and opens a **session** in
  Valkey. The app has no refresh token: ``POST /auth/refresh`` accepts the
  current access token — expired up to `refresh_grace_seconds` — checks the
  signature, the session, the `jti` and the user in Casdoor, and rotates the
  `jti`. Presenting an already-rotated token after `refresh_reuse_window_seconds`
  is treated as token theft and revokes the whole session.
* Every API request verifies the signature and that the session is still open,
  so revoking a session (sign-out, "remote wipe", a disabled user) takes effect
  within `session_cache_seconds`.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Iterable, Optional

import jwt

from smartai.auth.casdoor_client import CasdoorClient, CasdoorRejected, CasdoorUnavailable
from smartai.auth.casdoor_models import CasdoorUser, NewCasdoorUser
from smartai.auth.jwt_keys import KeySet, SigningKey
from smartai.auth.roles import app_roles, expand_permissions
from smartai.auth.schemas import Claims, RegisterRequest, TokenResponse
from smartai.core.settings import AuthSettings
from smartai.core.state import StateStore

logger = logging.getLogger(__name__)

__all__ = ("AuthError", "MobileAuthService", "Verification")

#: Allowed clock skew between this API and token holders.
_LEEWAY = 30
#: Permission names Casdoor may grant on top of the roles (`records:capture`, ...).
_PERMISSION_RE = re.compile(r"^[a-z][a-z_]*(:[a-z_*]+)+$")
_MAX_USERNAME = 254
_MAX_PASSWORD = 1024


class AuthError(Exception):
    """An auth failure with the status and body the app expects."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        code: Optional[str] = None,
        retry_after: Optional[int] = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.retry_after = retry_after

    def body(self) -> dict[str, Any]:
        return {"detail": self.detail, **({"code": self.code} if self.code else {})}


def _invalid_token() -> AuthError:
    return AuthError(401, "Invalid or expired token.")


def _unavailable() -> AuthError:
    return AuthError(503, "Authentication service unavailable; try again shortly.")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class Verification:
    """A pending email verification, to be mailed by the caller."""

    email: str
    name: str
    token: str


class _ValidityCache:
    """Tiny in-process LRU of token ids known to belong to an open session."""

    def __init__(self, ttl: float, size: int) -> None:
        self._ttl, self._size = ttl, size
        self._entries: OrderedDict[str, float] = OrderedDict()

    def fresh(self, key: str) -> bool:
        until = self._entries.get(key)
        if until is None or until < time.monotonic():
            self._entries.pop(key, None)
            return False
        return True

    def add(self, key: str) -> None:
        if self._ttl <= 0:
            return
        self._entries[key] = time.monotonic() + self._ttl
        self._entries.move_to_end(key)
        while len(self._entries) > self._size:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()


class MobileAuthService:
    def __init__(
        self,
        settings: AuthSettings,
        *,
        casdoor: CasdoorClient,
        state: StateStore,
        keys: Optional[KeySet] = None,
    ) -> None:
        """`keys` is required unless the signing key comes from Casdoor, in which
        case it is downloaded by :meth:`ensure_keys`."""
        self.settings = settings
        self.config = settings.mobile
        self.casdoor = casdoor
        self.state = state
        self._keys = keys
        self._from_casdoor = keys is None and KeySet.source(self.config) == "casdoor"
        if keys is None and not self._from_casdoor:
            raise ValueError("a KeySet is required unless the signing key comes from Casdoor")
        self._keys_due = 0.0
        self._keys_lock = asyncio.Lock()
        self._valid = _ValidityCache(self.config.session_cache_seconds, self.config.session_cache_size)

    @classmethod
    def from_settings(cls, settings: AuthSettings, state: StateStore) -> "MobileAuthService":
        from_casdoor = KeySet.source(settings.mobile) == "casdoor"
        return cls(
            settings,
            casdoor=CasdoorClient(settings, timeout=settings.mobile.http_timeout_seconds),
            state=state,
            keys=None if from_casdoor else KeySet.from_settings(settings.mobile),
        )

    @property
    def keys(self) -> KeySet:
        if self._keys is None:
            raise AuthError(503, "Token signing key is not available yet; try again shortly.")
        return self._keys

    async def ensure_keys(self) -> None:
        """Download (or re-read) the Casdoor application's signing cert when due.

        Cheap when nothing is due: one clock comparison. A failed re-read keeps
        the current key and retries a minute later; with no key at all yet, the
        caller gets a 503 and Casdoor is asked again after 30 seconds at most.
        """
        if not self._from_casdoor or time.monotonic() < self._keys_due:
            if self._keys is None and self._from_casdoor:
                raise AuthError(503, "Token signing key is not available yet; try again shortly.")
            return
        async with self._keys_lock:
            now = time.monotonic()
            if now < self._keys_due:
                return
            try:
                cert = await self.casdoor.signing_cert(
                    name=self.config.casdoor_cert, owner=self.config.casdoor_cert_owner
                )
                key = SigningKey.from_casdoor(cert)
            except (CasdoorUnavailable, CasdoorRejected, ValueError, TypeError) as exc:
                if self._keys is None:
                    self._keys_due = now + 30
                    logger.error("cannot load the token signing key from Casdoor: %s", exc)
                    raise AuthError(
                        503, "Token signing key is not available yet; try again shortly."
                    ) from exc
                self._keys_due = now + 60
                logger.warning("re-reading the Casdoor signing cert failed, keeping the current key: %s", exc)
                return
            if self._keys is None:
                self._keys = KeySet(key, KeySet.retired_from_settings(self.config))
                logger.info("signing mobile tokens with Casdoor cert %s (%s)", key.kid, key.algorithm)
            elif not self._keys.signing.same_key(key):
                self._keys.rotate(key)
            # The same cert signs Casdoor's own tokens: verify those with it too.
            self.casdoor.trust_certificate(cert.certificate)
            self._keys_due = now + self.config.casdoor_key_refresh_seconds

    async def close(self) -> None:
        await self.casdoor.close()

    # ── sign-in ──────────────────────────────────────────────────────────────

    async def login_password(
        self, username: str, password: str, *, ip: str, user_agent: str = ""
    ) -> TokenResponse:
        username = (username or "").strip()
        if not username or not password or len(username) > _MAX_USERNAME or len(password) > _MAX_PASSWORD:
            raise AuthError(400, "Invalid credentials.")

        self.keys  # 503 now, before the password goes anywhere, if no token can be issued
        user_key = f"login-fail:user:{_digest(username.lower())}"
        ip_key = f"login-fail:ip:{ip}"
        await self._check_throttle(user_key, self.config.login_max_failures)
        # An IP may front many honest users (NAT), so it gets more headroom.
        await self._check_throttle(ip_key, self.config.login_max_failures * 10)

        try:
            token = await self.casdoor.password_grant(username, password)
        except CasdoorRejected:
            await self.state.hit(user_key, self.config.login_window_seconds)
            await self.state.hit(ip_key, self.config.login_window_seconds)
            logger.info("password sign-in refused (ip=%s)", ip)
            raise AuthError(401, "Invalid credentials.")
        except CasdoorUnavailable as exc:
            logger.warning("password sign-in: %s", exc)
            raise _unavailable() from exc

        user = await self._user_from_casdoor_token(token.access_token)
        await self.state.delete(user_key)
        return await self._open_session(user, ip=ip, user_agent=user_agent)

    async def exchange_code(
        self,
        code: str,
        *,
        code_verifier: str,
        redirect_uri: Optional[str],
        ip: str,
        user_agent: str = "",
    ) -> TokenResponse:
        allowed = self.config.redirect_uris
        if allowed and redirect_uri not in allowed:
            raise AuthError(400, "redirect_uri is not allowed.")
        self.keys  # 503 before the single-use code is spent, if no token can be issued
        try:
            token = await self.casdoor.exchange_code(
                code, code_verifier=code_verifier, redirect_uri=redirect_uri
            )
        except CasdoorRejected as exc:
            logger.info("code exchange refused (ip=%s): %s", ip, exc.code)
            raise AuthError(400, "Invalid or expired authorization code.") from exc
        except CasdoorUnavailable as exc:
            logger.warning("code exchange: %s", exc)
            raise _unavailable() from exc
        user = await self._user_from_casdoor_token(token.access_token)
        return await self._open_session(user, ip=ip, user_agent=user_agent)

    async def _check_throttle(self, key: str, limit: int) -> None:
        raw = await self.state.get(key)
        if raw is not None and int(raw) >= limit:
            retry = max(1, int(await self.state.ttl(key)))
            raise AuthError(429, "Too many attempts; try again later.", retry_after=retry)

    async def _user_from_casdoor_token(self, access_token: str) -> CasdoorUser:
        try:
            claims = self.casdoor.verify_token(access_token)
        except CasdoorUnavailable as exc:
            logger.error("cannot verify Casdoor's token: %s", exc)
            raise _unavailable() from exc
        except CasdoorRejected as exc:
            # Casdoor issued it moments ago, so this is a configuration problem
            # (wrong certificate/client id), not the user's.
            logger.error("Casdoor token failed verification: %s", exc)
            raise _unavailable() from exc
        return await self._load_user(claims.owner or self.casdoor.org, claims.name or "")

    async def _load_user(self, owner: str, name: str) -> CasdoorUser:
        try:
            user = await self.casdoor.get_user(owner, name)
        except CasdoorUnavailable as exc:
            logger.warning("reading Casdoor user: %s", exc)
            raise _unavailable() from exc
        except CasdoorRejected as exc:
            raise AuthError(401, "Invalid credentials.") from exc
        if not user:
            raise AuthError(401, "Invalid credentials.")
        return user

    def profile(self, user: CasdoorUser) -> dict[str, Any]:
        """The token claims for a Casdoor user; raises if they may not sign in."""
        if user.is_forbidden or user.is_deleted:
            logger.info("account disabled for %s", user.key)
            raise AuthError(403, "Account disabled.")
        roles = app_roles(user.role_names, self.config.role_map)
        area = user.field(self.config.area_field)
        area = str(area).strip() if area else None
        verified = user.email_verified or not self.config.require_email_verified
        # Admins manage every area, so only field roles need one assigned.
        needs_area = "admin" not in roles
        if not verified or not roles or (needs_area and not area):
            missing = [
                reason for reason, gap in (
                    ("verified email", not verified),
                    (f"app role (Casdoor roles: {user.role_names})", not roles),
                    (f"area ({self.config.area_field})", needs_area and not area),
                ) if gap
            ]
            logger.info("account pending for %s: missing %s", user.key, ", ".join(missing))
            raise AuthError(403, "Account awaiting approval", code="account_pending")

        implied = expand_permissions(roles)
        extra = sorted(
            {p for p in user.permission_names if _PERMISSION_RE.match(p)} - implied
        )
        return {
            "sub": user.id or user.key,
            "name": user.display_name or user.name,
            "email": user.email or None,
            "preferred_username": user.name,
            "roles": roles,
            "permissions": extra,
            "org": area,
            # The Casdoor organisation and groups, for form permissions.
            "organization": user.owner,
            "groups": user.groups,
        }

    # ── sessions & tokens ────────────────────────────────────────────────────

    async def _open_session(self, user: CasdoorUser, *, ip: str, user_agent: str) -> TokenResponse:
        profile = self.profile(user)
        now = int(time.time())
        sid, jti = secrets.token_urlsafe(24), secrets.token_urlsafe(18)
        session = {
            "sub": profile["sub"],
            "casdoor": user.key,
            "profile": profile,
            "created_at": now,
            "expires_at": now + self.config.session_max_age_seconds,
            "jti": jti,
            "prev_jti": None,
            "rotated_at": None,
            "checked_at": now,
            "ip": ip,
            "user_agent": user_agent[:256],
        }
        await self.state.set_json(f"sess:{sid}", session, ttl=self.config.session_max_age_seconds)
        await self.state.sadd(f"user-sess:{profile['sub']}", sid)
        logger.info("session opened for %s (sid=%s…, ip=%s)", profile["sub"], sid[:6], ip)
        return self._issue(profile, sid=sid, jti=jti, now=now)

    def _issue(self, profile: dict[str, Any], *, sid: str, jti: str, now: int) -> TokenResponse:
        exp = now + self.config.access_token_ttl_seconds
        claims = {
            **{k: v for k, v in profile.items() if v not in (None, [])},
            "roles": profile["roles"],
            "permissions": profile["permissions"],
            "iss": self.config.issuer,
            "aud": self.config.audience,
            "iat": now,
            "nbf": now,
            "exp": exp,
            "jti": jti,
            "sid": sid,
        }
        token = self.keys.sign(claims)
        return TokenResponse(
            access_token=token,
            token=token,
            expires_in=self.config.access_token_ttl_seconds,
            claims=Claims(**{k: claims.get(k) for k in Claims.model_fields if k in claims}),
        )

    def issued_here(self, token: str) -> bool:
        """Whether `token` claims to be one of ours — a routing hint, not a check.

        The issuer decides, not the `kid` alone: with the Casdoor cert as signing
        key, Casdoor's own tokens carry the very same `kid`.
        """
        try:
            header = jwt.get_unverified_header(token)
            payload = jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError:
            return False
        if payload.get("iss") != self.config.issuer:
            return False
        return self._keys is None or self._keys.owns(header.get("kid"))

    def _decode(self, token: str, *, verify_exp: bool) -> dict[str, Any]:
        try:
            candidates = self.keys.keys_for(jwt.get_unverified_header(token).get("kid"))
        except jwt.PyJWTError as exc:
            raise _invalid_token() from exc
        for key in candidates:
            try:
                return jwt.decode(
                    token,
                    key.public_key,
                    algorithms=[key.algorithm],
                    audience=self.config.audience,
                    issuer=self.config.issuer,
                    leeway=_LEEWAY,
                    options={
                        "verify_exp": verify_exp,
                        "require": ["exp", "iat", "sub", "jti", "sid", "iss", "aud"],
                    },
                )
            except jwt.InvalidSignatureError:
                continue  # an older key under the same kid may have signed it
            except jwt.PyJWTError as exc:
                raise _invalid_token() from exc
        raise _invalid_token()

    async def verify_access(self, token: str) -> dict[str, Any]:
        """Claims of a valid access token whose session is still open (per request)."""
        claims = self._decode(token, verify_exp=True)
        jti = claims["jti"]
        if self._valid.fresh(jti):
            return claims
        session = await self.state.get_json(f"sess:{claims['sid']}")
        if (
            session is None
            or session.get("sub") != claims["sub"]
            or await self.state.get(f"revoked-jti:{jti}") is not None
        ):
            raise _invalid_token()
        self._valid.add(jti)
        return claims

    async def refresh(self, token: str, *, ip: str) -> TokenResponse:
        claims = self._decode(token, verify_exp=False)
        now = int(time.time())
        if now > int(claims["exp"]) + self.config.refresh_grace_seconds:
            raise _invalid_token()
        sid, jti = claims["sid"], claims["jti"]

        async with self.state.lock(f"refresh:{sid}", timeout=10):
            session = await self.state.get_json(f"sess:{sid}")
            if session is None or session.get("sub") != claims["sub"] or now >= session["expires_at"]:
                raise _invalid_token()
            if await self.state.get(f"revoked-jti:{jti}") is not None:
                raise _invalid_token()

            reuse_ok = (
                jti == session.get("prev_jti")
                and now - int(session.get("rotated_at") or 0) <= self.config.refresh_reuse_window_seconds
            )
            if jti != session["jti"] and not reuse_ok:
                logger.warning(
                    "rotated token replayed for %s (sid=%s…, ip=%s); revoking the session",
                    session["sub"], sid[:6], ip,
                )
                await self._drop_session(sid, session)
                raise _invalid_token()

            profile = session["profile"]
            if now - int(session["checked_at"]) >= self.config.user_recheck_seconds:
                profile = await self._recheck_user(sid, session, now)

            new_jti = secrets.token_urlsafe(18)
            session.update(
                profile=profile, prev_jti=session["jti"], jti=new_jti, rotated_at=now
            )
            await self.state.set_json(f"sess:{sid}", session, ttl=session["expires_at"] - now)
        return self._issue(profile, sid=sid, jti=new_jti, now=now)

    async def _recheck_user(self, sid: str, session: dict[str, Any], now: int) -> dict[str, Any]:
        owner, _, name = session["casdoor"].partition("/")
        try:
            user = await self.casdoor.get_user(owner, name)
        except (CasdoorUnavailable, CasdoorRejected) as exc:
            if now - int(session["checked_at"]) <= self.config.user_stale_ok_seconds:
                logger.warning("Casdoor unavailable on refresh, using the cached user: %s", exc)
                return session["profile"]
            raise _unavailable() from exc
        try:
            if not user:
                raise AuthError(401, "Account no longer exists.")
            profile = self.profile(user)
        except AuthError:
            # Disabled, deleted, or no longer approved: the session ends here.
            await self._drop_session(sid, session)
            raise _invalid_token()
        session["checked_at"] = now
        return profile

    # ── revocation ───────────────────────────────────────────────────────────

    async def _drop_session(self, sid: str, session: Optional[dict[str, Any]] = None) -> bool:
        session = session or await self.state.get_json(f"sess:{sid}")
        await self.state.delete(f"sess:{sid}")
        if session:
            await self.state.srem(f"user-sess:{session['sub']}", sid)
        self._valid.clear()
        return session is not None

    async def revoke_session(self, sid: str) -> int:
        """Sign one device out (its current token stops working)."""
        async with self.state.lock(f"refresh:{sid}", timeout=10):
            return int(await self._drop_session(sid))

    async def revoke_user(self, sub: str) -> int:
        """Sign a user out everywhere ("remote wipe")."""
        sids = await self.state.smembers(f"user-sess:{sub}")
        count = 0
        for sid in sids:
            count += await self.revoke_session(sid)
        await self.state.delete(f"user-sess:{sub}")
        return count

    async def revoke_token(self, claims: dict[str, Any]) -> None:
        """Block a single access token until it would have expired anyway."""
        ttl = int(claims["exp"]) + self.config.refresh_grace_seconds - int(time.time())
        if ttl > 0:
            await self.state.set(f"revoked-jti:{claims['jti']}", "1", ttl=ttl)
        self._valid.clear()

    # ── registration ─────────────────────────────────────────────────────────

    async def register(self, request: RegisterRequest, *, ip: str) -> Verification:
        count = await self.state.hit(f"register-ip:{ip}", self.config.register_window_seconds)
        if count > self.config.register_max_per_ip:
            retry = max(1, int(await self.state.ttl(f"register-ip:{ip}")))
            raise AuthError(429, "Too many registrations; try again later.", retry_after=retry)

        async with self.state.lock(f"register:{_digest(request.email)}", timeout=15):
            try:
                if await self.casdoor.find_user_by_email(request.email):
                    raise AuthError(409, "Email already registered.")
                user = NewCasdoorUser(
                    owner=self.casdoor.org,
                    name=_username(request.email),
                    display_name=request.name,
                    email=request.email,
                    password=request.password,
                    signup_application=self.settings.application_name,
                    properties={"phone": request.phone} if request.phone else {},
                )
                await self.casdoor.add_user(user)
            except CasdoorUnavailable as exc:
                logger.warning("registration: %s", exc)
                raise _unavailable() from exc
            except CasdoorRejected as exc:
                if "exist" in str(exc).lower():
                    raise AuthError(409, "Email already registered.") from exc
                logger.info("Casdoor refused a registration: %s", exc)
                raise AuthError(400, "Registration details were not accepted.") from exc

        token = secrets.token_urlsafe(32)
        await self.state.set_json(
            f"verify:{_digest(token)}",
            {"owner": user.owner, "name": user.name, "email": request.email},
            ttl=self.config.verify_email_ttl_seconds,
        )
        logger.info("registered %s/%s, pending verification", user.owner, user.name)
        return Verification(email=request.email, name=request.name, token=token)

    async def verify_email(self, token: str) -> None:
        key = f"verify:{_digest(token or '')}"
        pending = await self.state.get_json(key)
        if pending is None:
            raise AuthError(400, "This verification link is invalid or has expired.")
        try:
            user = await self.casdoor.get_user(pending["owner"], pending["name"])
            if user is None or user.email.lower() != pending["email"]:
                raise AuthError(400, "This verification link is invalid or has expired.")
            if not user.email_verified:
                await self.casdoor.update_user(user.model_copy(update={"email_verified": True}))
        except CasdoorUnavailable as exc:
            raise _unavailable() from exc
        except CasdoorRejected as exc:
            logger.error("Casdoor refused the email verification update: %s", exc)
            raise _unavailable() from exc
        await self.state.delete(key)


def _username(email: str) -> str:
    """A Casdoor-safe, unique username; people sign in with their email anyway."""
    local = re.sub(r"[^a-z0-9]+", "-", email.split("@", 1)[0].lower()).strip("-")[:24] or "user"
    return f"{local}-{secrets.token_hex(3)}"
