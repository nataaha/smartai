import hashlib
from typing import Annotated, Any, Dict
from fastapi import APIRouter, Depends, Query, Body, Request,HTTPException
from fastapi.responses import JSONResponse, RedirectResponse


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
async def callback(request: Request, payload: AuthApiRequest,auth = Depends(get_auth_config)) -> JSONResponse:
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
            return { "status_code": 401, "detail": "Invalid token"}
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
        return { "status_code": 401, "detail": "Authentication failed"}

@router.post("/refresh", response_class=JSONResponse)
async def refresh_token( payload: RefreshBody, auth = Depends(get_auth_config)) -> JSONResponse:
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