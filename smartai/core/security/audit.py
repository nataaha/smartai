
from fastapi import Request
from smartai.core.models.security_models import AuditLog

import asyncio
from datetime import datetime
from collections import deque

async def audit(request: Request, claims: dict, event: str, risk_score: int):
    await AuditLog(
        user_id=claims.get("sub"),
        device_id=claims.get("did"),
        event=event,
        ip=request.client.host,
        user_agent=request.headers.get("user-agent", ""),
        risk_score=risk_score,
    ).insert()



class AuditBuffer:
    def __init__(self, max_size=1000, flush_interval=2):
        self.queue = deque(maxlen=max_size)
        self.flush_interval = flush_interval
        self._lock = asyncio.Lock()

    async def add(self, record: dict):
        async with self._lock:
            self.queue.append(record)

    async def flush(self, mongo):
        async with self._lock:
            if not self.queue:
                return
            batch = list(self.queue)
            self.queue.clear()

        await mongo.database["api_audit_logs"].insert_many(batch)
