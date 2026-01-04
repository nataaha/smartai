from fastapi import Request, HTTPException
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
import base64
import hmac, hashlib, json, time

from smartai.core.security import audit
#from smartai.core.security.geoip import lookup_ip
from smartai.core.security.jwt import decode_jwt
from smartai.core.security.risk import geo_risk_score
from smartai.core.security.device import revoke_device, load_device_key

MAX_SKEW = 30

async def verify_pop(request: Request):
    auth = request.headers.get("authorization")
    sig = request.headers.get("x-device-signature")
    ts = request.headers.get("x-timestamp")

    if not auth or not sig or not ts:
        raise HTTPException(401)

    if abs(time.time() - int(ts)) > MAX_SKEW:
        raise HTTPException(401, "Replay")

    claims = await decode_jwt(auth.replace("Bearer ", ""))
    pub_pem = await load_device_key(claims["did"])

    pub = serialization.load_pem_public_key(pub_pem.encode())
    payload = f"{request.method}:{request.url.path}:{ts}".encode()
    
    pub.verify(
        base64.b64decode(sig),
        payload,
        ec.ECDSA(hashes.SHA256())
    )

    ip = request.client.host
    #geo = lookup_ip(ip)

    #geo["ts"] = time.time()
    risk = await geo_risk_score(
        claims["sub"],
        claims["did"],
        #geo,
    )

    await audit(
        request,
        claims,
        event="api_call",
        risk_score=risk,
        #geo=geo,
    )

    if risk >= 30:
        await revoke_device(claims["did"])
        raise HTTPException(401, "High-risk session terminated")

def verify_signature(
    public_key_pem: str,
    *,
    method: str,
    url: str,
    body: str | None,
    timestamp: int,
    session_id: str,
    signature: str,
    max_skew: int = 300,  # 5 minutes
):
    """
    Verifies PoP signature created by Expo WebCrypto (ECDSA P-256).
    """

    now = int(__import__("time").time())
    if abs(now - timestamp) > max_skew:
        raise HTTPException(401, "Signature timestamp expired")
    payload = json.dumps(
        {
            "m": method.upper(),
            "u": url,
            "b": body or "",
            "s": session_id,
            "t": timestamp,
        },
        separators=(",", ":"),  # must match client
    ).encode()

    public_key = serialization.load_pem_public_key(
        public_key_pem.encode()
    )

    try:
        public_key.verify(
            base64.urlsafe_b64decode(signature + "=="),
            payload,
            ec.ECDSA(hashes.SHA256()),
        )
    except Exception:
        raise HTTPException(401, "Invalid PoP signature")




def verify_request(secret, payload, signature, ts, nonce):
    if abs(time.time() - ts) > 300:
        raise Exception("Expired request")

    expected = hmac.new(
        secret,
        payload.encode(),
        hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(expected, signature):
        raise Exception("Invalid signature")
