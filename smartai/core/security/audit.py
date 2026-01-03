
from fastapi import Request
from smartai.core.models.security_models import AuditLog

async def audit(request: Request, claims: dict, event: str, risk_score: int):
    await AuditLog(
        user_id=claims.get("sub"),
        device_id=claims.get("did"),
        event=event,
        ip=request.client.host,
        user_agent=request.headers.get("user-agent", ""),
        risk_score=risk_score,
    ).insert()