from fastapi import Request, HTTPException
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
import base64, time

from smartai.core.security import audit
from smartai.core.security.geoip import lookup_ip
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
    geo = lookup_ip(ip)

    geo["ts"] = time.time()
    risk = await geo_risk_score(
        claims["sub"],
        claims["did"],
        geo,
    )

    await audit(
        request,
        claims,
        event="api_call",
        risk_score=risk,
        geo=geo,
    )

    if risk >= 30:
        await revoke_device(claims["did"])
        raise HTTPException(401, "High-risk session terminated")
