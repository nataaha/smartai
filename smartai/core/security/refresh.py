import secrets, hashlib
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from smartai.core.models.security_models import RefreshToken

def hash_token(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()

async def create_refresh_token(user_id: str, device_id: str) -> str:
    raw = secrets.token_urlsafe(64)
    await RefreshToken(
        user_id=user_id,
        device_id=device_id,
        token_hash=hash_token(raw),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    ).insert()
    return raw

async def rotate_refresh_token(raw: str) -> str:
    h = hash_token(raw)
    rt = await RefreshToken.find_one(RefreshToken.token_hash == h)

    if not rt or rt.revoked or rt.expires_at < datetime.now(timezone.utc):
        raise HTTPException(401, "Invalid refresh token")

    rt.revoked = True
    await rt.save()

    return await create_refresh_token(rt.user_id, rt.device_id)
