from datetime import datetime, timezone
from fastapi import HTTPException
from smartai.core.models.security_models import Device
import uuid

from smartai.core.security import audit
from smartai.core.security.tokens import thumbprint

async def load_device_key(device_id: str) -> str:
    device = await Device.get(device_id)
    if not device or device.revoked:
        raise HTTPException(401, "Device revoked")
    return device.public_key_pem

async def revoke_device(device_id: str):
    device = await Device.get(device_id)
    if device:
        device.revoked = True
        device.revoked_at = datetime.now(timezone.utc)
        await device.save()


async  def is_device_revoked(device_id: str) -> bool:
    device = await Device.get(device_id)
    return not device or device.revoked

async def rotate_device_key(device_id: str, new_pubkey: str):
    device = await Device.get(device_id)
    device.public_key_pem = new_pubkey
    device.rotated_at = datetime.now(timezone.utc)
    await device.save()



async def register_device(
    user_id: str,
    device_public_key_pem: str,
    *,
    request=None,   # optional FastAPI Request for auditing
) -> dict:
    """
    Registers (or reuses) a device for a user.

    Returns:
      {
        "device_id": str,
        "jkt": str   # public-key thumbprint
      }
    """

    if not device_public_key_pem.startswith("-----BEGIN"):
        raise HTTPException(400, "Invalid public key format")

    jkt = thumbprint(device_public_key_pem)

    # 1️⃣ Check if this exact key already exists for this user
    existing = await Device.find_one(
        Device.user_id == user_id,
        Device.public_key_pem == device_public_key_pem,
    )

    if existing:
        if existing.revoked:
            raise HTTPException(401, "Device revoked")

        # Audit: re-used device
        if request:
            await audit(
                request,
                {"sub": user_id, "did": str(existing.id)},
                event="device_reused",
                risk_score=0,
            )

        return {
            "device_id": str(existing.id),
            "jkt": jkt,
        }

    device_count = await Device.find(Device.user_id == user_id).count()
    if device_count >= 10:
        raise HTTPException(403, "Too many devices registered")

    device = Device(
        id=str(uuid.uuid4()),
        user_id=user_id,
        public_key_pem=device_public_key_pem,
        revoked=False,
    )

    await device.insert()

    if request:
        await audit(
            request,
            {"sub": user_id, "did": device.id},
            event="device_registered",
            risk_score=0,
        )

    return {
        "device_id": device.id,
        "jkt": jkt,
    }
