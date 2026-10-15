import asyncio
import hashlib
import html
import logging
from typing import Annotated, Any, Dict
from fastapi import APIRouter, BackgroundTasks, Depends, Query, Body, Request,HTTPException, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import ValidationError


from datetime import datetime, timedelta, timezone
import json, base64, secrets
from smartai.auth.userModel import RefreshBody, User, UserResponse
from smartai.auth.utils import get_auth_link, get_current_user
from smartai.core.dependencies import get_auth_config
from smartai.core.models.security_models import OAuthState
from smartai.core.security import audit
from smartai.core.security.auth_crypto import hmac_state, pkce_challenge, verify_state
from smartai.core.security.device import register_device
from smartai.core.security.jwt import decode_jwt
from smartai.core.security.pop import verify_pop
from smartai.core.security.revocation import revoked
from smartai.core.security.tenants import validate_tenant_redirect
from smartai.core.security.tokens import issue_tokens
from smartai.utils.query import AppQueryRequest, AuthApiRequest
from smartai.auth.mobile import AuthError, MobileAuthService, Verification
from smartai.auth.roles import APP_ROLES, expand_permissions
from smartai.auth.casdoor_client import CasdoorRejected, CasdoorUnavailable
from smartai.auth.schemas import (
    CodeExchangeRequest,
    Directory,
    DirectoryEntry,
    PasswordLoginRequest,
    RegisterRequest,
    RegisterResponse,
    SessionRevokeResponse,
    TokenResponse,
)
from smartai.core.dependencies import MobileAuthDepends
from smartai.core.state import StateUnavailable
from fastapi.security.utils import get_authorization_scheme_param

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/auth",
    tags =["auth"],
    #dependencies=[Depends(get_current_user)]
)

@router.get("/state")
async def get_state(tenant: str | None = Query(None)):
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = pkce_challenge(code_verifier)

    nonce = secrets.token_urlsafe(16)

    payload = json.dumps({
        "n": nonce,
        "t": tenant,
    }).encode()

    state_sig = hmac_state(payload)
    state = base64.urlsafe_b64encode(payload).decode() + "." + state_sig

    return {
        "state": state
    }
@router.get("/login")
async def login(
    request: Request,
    redirect_uri: str = Query(...),
    tenant: str | None = Query(None),
    state: str | None = Query(None),
    auth=Depends(get_auth_config),
) -> RedirectResponse:
    if redirect_uri:
        auth.redirect_uri = redirect_uri
    # if not tenant: tenant_id = await auth.app_name
    # tenants = await auth.sdk.get_application(tenant_id)
    app_redirect_uri = validate_tenant_redirect(tenants=[], tenant_id=tenant,redirect_uri= auth.redirect_uri)

    code_verifier = secrets.token_urlsafe(64)
    code_challenge = pkce_challenge(code_verifier)

    nonce = secrets.token_urlsafe(16)

    payload = json.dumps({
        "n": nonce,
        "t": tenant,
    }).encode()

    state_sig = hmac_state(payload)
    req_state = base64.urlsafe_b64encode(payload).decode() + "." + state_sig

    # Kept in MongoDB when it is connected (it is optional); the callback does not read it yet.
    if getattr(request.app, "db_client", None) is not None:
        await OAuthState(
            nonce=nonce,
            redirect_uri=app_redirect_uri,
            tenant_id=tenant,
            code_verifier_hash=hashlib.sha256(code_verifier.encode()).hexdigest(),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        ).insert()
    """
    login_url = await auth.sdk.get_auth_link(
        redirect_uri=auth.redirect_uri
        #state=state,
        #code_challenge=code_challenge,
        #code_challenge_method="S256",
    )
    """
    login_url = await get_auth_link(
        sdk = auth.sdk,
        redirect_uri=auth.redirect_uri,
        state=state,
        #code_challenge=code_challenge,
        #code_challenge_method="S256",
    )
    return RedirectResponse(login_url)


@router.post("/callback", response_class=JSONResponse)
async def callback(
    request: Request,
    body: Annotated[Dict[str, Any], Body()],
    mobile: MobileAuthDepends,
) -> JSONResponse:
    """SSO code exchange.

    The mobile app (PKCE: it sends `code_verifier`) gets a `TokenResponse` issued
    by this API; the web client keeps the original Casdoor-token response.
    """
    if "code_verifier" in body:
        try:
            payload = CodeExchangeRequest.model_validate(body)
        except ValidationError:
            return _auth_error(AuthError(400, "Invalid code exchange request."))
        return await _token_call(
            mobile.exchange_code(
                payload.code,
                code_verifier=payload.code_verifier,
                redirect_uri=payload.redirect_uri,
                ip=_client_ip(request, mobile),
                user_agent=request.headers.get("user-agent", ""),
            )
        )
    auth = request.app.auth_config
    return await _web_callback(request, AuthApiRequest.model_validate(body), auth)


async def _web_callback(request: Request, payload: AuthApiRequest, auth) -> JSONResponse:
    state = payload.state
    code = payload.code
    device_pub = payload.device_public_key
    """
    try:
        #encoded, sig = state.split(".")
        #raw = base64.urlsafe_b64decode(encoded)
        #verify_state(raw, sig) # skip for now
        #verify_request() # skip for now
        #data = json.loads(raw)

        record = await OAuthState.find_one(
            #OAuthState.nonce == data.get("n"),
            OAuthState.nonce == state,
            OAuthState.used == False,
            OAuthState.expires_at > datetime.now(timezone.utc),
        )
        if not record:
            #raise HTTPException(401, "State replay or expired")
            print(f"State replay or expired")
        else:
            record.used = True
            await record.save()
    except Exception as e:
        #raise HTTPException(401, "Invalid OAuth state")
        print(f"Invalid OAuth state: {e}")
        
    """
    #if not verify_state(payload.state):
    #        raise HTTPException(status_code=400, detail="Invalid state")

    token = await auth.sdk.get_oauth_token(
        code=code,
        #code_verifier=record.code_verifier_hash,
    )

    access_token = token.get("access_token")
    if access_token:
        user = auth.sdk.parse_jwt_token(access_token)
        #print(f"user:{user}")
        #print(f"Device Pub:{device_pub}")
        if not user:
            return JSONResponse(status_code=401, content={"status_code": 401, "detail": "Invalid token"})
        """if device_pub:
            device_id = await register_device(user["sub"], device_pub)
        """
        request.session["casdoorUser"] = user
        response = JSONResponse(content={ 
            "status":"ok", 
            "status_code": 200,
            "token": access_token,
            "expires_in": token.get("expires_in"),
            "refresh_token": token.get("refresh_token"),
            "token_type": token.get("token_type"),
            "scope": token.get("scope"),
            "claims": user
        })
        response.set_cookie(key="fastapi-session", value=access_token)
        
        #return issue_tokens(user["sub"], device_id)
        return response
    else:
        return JSONResponse(status_code=401, content={"status_code": 401, "detail": "Authentication failed"})

@router.post("/refresh", response_class=JSONResponse)
async def refresh_token(request: Request, payload: RefreshBody, mobile: MobileAuthDepends) -> JSONResponse:
    """Mobile: exchange the current (possibly just-expired) access token for a new
    one. Web: exchange a Casdoor refresh token, as before."""
    if mobile.issued_here(payload.token):
        return await _token_call(mobile.refresh(payload.token, ip=_client_ip(request, mobile)))
    auth = request.app.auth_config
    token = await auth.sdk.refresh_oauth_token(refresh_token=payload.token)

    return JSONResponse(content ={
        "ok": True,
        "access_token": token,
        "token": token
    })

@router.get("/secure", dependencies=[Depends(verify_pop)])
async def secure():
    return {"ok": True}


@router.post("/introspect")
async def introspect(token: str, request: Request):
    try:
        claims = decode_jwt(token)
    except Exception:
        return {"active": False}

    is_revoked = await revoked(claims)

    if is_revoked:
        await audit(
            request,
            claims,
            event="token_revoked_or_invalid",
            risk_score=80,
        )
        return {"active": False}

    return {
        "active": True,
        **claims,
    }

@router.post("/logout", response_class=JSONResponse)
async def post_sign_out(request: Request, auth = Depends(get_auth_config)) -> dict[str, str]:
    redirect_url = await auth.sdk.get_auth_link(redirect_uri=auth.redirect_uri)
    if request.session.get("casdoorUser") is not None:
        del request.session["casdoorUser"]
    return { 
        'login_url': redirect_url
    }

@router.get("/register", response_class=JSONResponse)
async def register(auth = Depends(get_auth_config)):
    return { 
        'register_url': f"{auth.server}/signup/{auth.app_name}"
    }

@router.get("/forgot", response_class=JSONResponse)
async def forgot(auth = Depends(get_auth_config)):
    return { 
        'forgot_url': f"{auth.server}/forget/{auth.app_name}"
    }
      
      
@router.get("/account", response_model=UserResponse)
async def get_account(params: Annotated[AppQueryRequest, Query()], user: User = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Retrieve account information for the authenticated user.

    Args:
        params (AppQueryRequest): Query parameters for the request.
        user (User): The authenticated user object.

    Returns:
        Dict[str, Any]: A dictionary containing the status and user data.
    """
    return user


@router.get("/directory", response_model=Directory, summary="Roles and groups of the caller's organisation")
async def get_directory(mobile: MobileAuthDepends, user: User = Depends(get_current_user)) -> Directory:
    """What form designers pick from when they say who may fill in, review or
    approve a form. Roles, groups and memberships are managed in Casdoor."""
    # Imported here: the auth package must not depend on the forms package at import time.
    from smartai.server.forms.utils import can_design, user_context

    caller = user_context(user)
    if not can_design(caller):
        raise HTTPException(status_code=403, detail="Only form designers and administrators can read the directory.")
    organization = caller.organization or mobile.casdoor.org

    def entries(rows) -> list[DirectoryEntry]:
        return [DirectoryEntry(name=row.name, display_name=row.display_name or None) for row in rows if row.is_enabled]

    try:
        roles, groups = await asyncio.gather(
            mobile.casdoor.list_roles(organization), mobile.casdoor.list_groups(organization)
        )
    except (CasdoorUnavailable, CasdoorRejected) as exc:
        logger.warning("Casdoor directory of %s unavailable: %s", organization, exc)
        return Directory(organization=organization, app_roles=list(APP_ROLES), available=False)
    return Directory(
        organization=organization, roles=entries(roles), groups=entries(groups), app_roles=list(APP_ROLES)
    )


# ── Mobile auth ───────────────────────────────────────────────────────────────
#
# Casdoor checks every credential; this API issues the app's tokens. See
# `smartai.auth.mobile` for the session/refresh model.

#: RFC 6749 §5.1: token responses must not be cached.
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _client_ip(request: Request, mobile: MobileAuthService) -> str:
    if mobile.config.trust_forwarded_for:
        forwarded = request.headers.get("x-forwarded-for", "")
        # The proxy appends the address it saw, so the last hop is the trustworthy one.
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        if hops:
            return hops[-1]
    return request.client.host if request.client else "unknown"


def _auth_error(exc: AuthError) -> JSONResponse:
    headers = dict(_NO_STORE)
    if exc.retry_after:
        headers["Retry-After"] = str(exc.retry_after)
    if exc.status_code == 401:
        headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
    return JSONResponse(status_code=exc.status_code, content=exc.body(), headers=headers)


async def _token_call(call) -> JSONResponse:
    try:
        token: TokenResponse = await call
    except AuthError as exc:
        return _auth_error(exc)
    except StateUnavailable:
        logger.exception("session store unavailable")
        return _auth_error(AuthError(503, "Authentication service unavailable; try again shortly."))
    return JSONResponse(content=token.model_dump(mode="json", exclude_none=True), headers=_NO_STORE)


@router.post(
    "/login/password",
    response_model=TokenResponse,
    responses={401: {}, 403: {}, 429: {}, 503: {}},
    summary="Mobile sign-in with username (or email) and password, checked by Casdoor",
)
async def login_password(
    request: Request, payload: PasswordLoginRequest, mobile: MobileAuthDepends
) -> JSONResponse:
    """401 for bad credentials, 403 `account_pending` until the email is verified
    and an admin has assigned a role and an area, 429 after repeated failures."""
    return await _token_call(
        mobile.login_password(
            payload.username,
            payload.password,
            ip=_client_ip(request, mobile),
            user_agent=request.headers.get("user-agent", ""),
        )
    )


def _send_verification(verification: Verification, url: str, profile: str) -> None:
    from smartai.connection.email_manager import EmailSender

    link = f"{url}{'&' if '?' in url else '?'}token={verification.token}"
    safe_name, safe_link = html.escape(verification.name), html.escape(link, quote=True)
    try:
        EmailSender(profile=profile).send_email(
            to_emails=verification.email,
            subject="Verify your email address",
            body=(
                f"Hello {verification.name},\n\nConfirm your email address by opening:\n{link}\n\n"
                "An administrator will then activate your account.\n"
            ),
            body_html=(
                f"<p>Hello {safe_name},</p><p><a href=\"{safe_link}\">Confirm your email address</a>.</p>"
                "<p>An administrator will then activate your account.</p>"
            ),
        )
    except Exception:
        logger.exception("could not send the verification email")


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=RegisterResponse,
    responses={409: {}, 429: {}, 503: {}},
    summary="Create a pending Casdoor account and email a verification link",
)
async def register_account(
    request: Request,
    payload: RegisterRequest,
    background: BackgroundTasks,
    mobile: MobileAuthDepends,
):
    """No session is issued: the user verifies their email, then an admin assigns
    a role and an area."""
    try:
        verification = await mobile.register(payload, ip=_client_ip(request, mobile))
    except AuthError as exc:
        return _auth_error(exc)
    except StateUnavailable:
        return _auth_error(AuthError(503, "Registration unavailable; try again shortly."))

    config = mobile.config
    if config.verify_email_url:
        background.add_task(
            _send_verification, verification, config.verify_email_url, config.email_profile
        )
    else:
        logger.warning(
            "auth.mobile.verify_email_url is not set; no verification email sent for a new "
            "registration (verify it in Casdoor instead)"
        )
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=RegisterResponse().model_dump(),
        headers=_NO_STORE,
    )


_VERIFY_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title></head>
<body style="font-family:system-ui,sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem">
<h1 style="font-size:1.4rem">{title}</h1><p>{message}</p></body></html>"""


@router.get("/verify-email", response_class=HTMLResponse, summary="Confirm an email address")
async def verify_email(mobile: MobileAuthDepends, token: str = Query("", max_length=128)):
    headers = {**_NO_STORE, "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}
    try:
        await mobile.verify_email(token)
    except AuthError as exc:
        page = _VERIFY_PAGE.format(title="Link not valid", message=html.escape(exc.detail))
        return HTMLResponse(page, status_code=exc.status_code, headers=headers)
    except StateUnavailable:
        page = _VERIFY_PAGE.format(title="Try again later", message="The service is busy.")
        return HTMLResponse(page, status_code=503, headers=headers)
    page = _VERIFY_PAGE.format(
        title="Email confirmed",
        message="Thank you. An administrator will activate your account; you can then sign in.",
    )
    return HTMLResponse(page, headers=headers)


async def _mobile_claims(request: Request, mobile: MobileAuthDepends) -> dict[str, Any]:
    """Verified claims of the mobile access token on this request."""
    scheme, token = get_authorization_scheme_param(request.headers.get("Authorization"))
    if scheme.lower() != "bearer" or not token or not mobile.issued_here(token):
        raise HTTPException(status_code=401, detail="Not authenticated",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        return await mobile.verify_access(token)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except StateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Session store unavailable.") from exc


MobileClaims = Annotated[dict[str, Any], Depends(_mobile_claims)]


@router.post(
    "/sessions/revoke",
    response_model=SessionRevokeResponse,
    summary="Sign this device out: its session and token stop working",
)
async def revoke_own_session(claims: MobileClaims, mobile: MobileAuthDepends):
    try:
        await mobile.revoke_token(claims)
        revoked = await mobile.revoke_session(claims["sid"])
    except StateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Session store unavailable.") from exc
    return SessionRevokeResponse(revoked=revoked)


#: Revoking other people's sessions is a write; the admin role's grants are
#: read-only, so it takes this explicit Casdoor permission.
REVOKE_SESSIONS = "admin:sessions:revoke"


@router.post(
    "/admin/users/{sub}/sessions/revoke",
    response_model=SessionRevokeResponse,
    summary="Remote wipe: sign a user out on every device",
)
async def revoke_user_sessions(sub: str, claims: MobileClaims, mobile: MobileAuthDepends):
    granted = expand_permissions(claims.get("roles") or [], claims.get("permissions") or [])
    if REVOKE_SESSIONS not in granted:
        raise HTTPException(status_code=403, detail=f"Missing permission {REVOKE_SESSIONS}.")
    try:
        revoked = await mobile.revoke_user(sub)
    except StateUnavailable as exc:
        raise HTTPException(status_code=503, detail="Session store unavailable.") from exc
    logger.warning("sessions of %s revoked by %s (%s)", sub, claims["sub"], revoked)
    return SessionRevokeResponse(revoked=revoked)


@router.get("/.well-known/jwks.json", summary="Public keys that verify mobile access tokens")
async def jwks(mobile: MobileAuthDepends) -> JSONResponse:
    try:
        keys = mobile.keys.jwks()
    except AuthError as exc:
        return _auth_error(exc)
    return JSONResponse(keys, headers={"Cache-Control": "public, max-age=300"})
