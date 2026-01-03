from datetime import datetime, timezone

from smartai.core.models.security_models import Device, RevokedToken, RevokedUser



async def revoked(claims: dict) -> bool:
    """
    Returns True if token/device/user is revoked
    """

    did = claims.get("did")
    sub = claims.get("sub")
    jti = claims.get("jti")
    exp = claims.get("exp")

    if not did or not sub:
        return True 

    if await RevokedUser.find_one(RevokedUser.user_id == sub):
        return True

    device = await Device.find_one(Device.id == did)
    if not device or device.revoked:
        return True

    if jti:
        if await RevokedToken.find_one(
            RevokedToken.jti == jti,
            RevokedToken.expires_at > datetime.utcnow(),
        ):
            return True

    if exp and datetime.now(timezone.utc).timestamp() > exp:
        return True

    return False

async def revoke_user(user_id: str):
    await RevokedUser(user_id=user_id).insert()

async def revoke_token(jti: str, exp: int):
    await RevokedToken(
        jti=jti,
        expires_at=datetime.fromtimestamp(exp,timezone.utc),
    ).insert()
