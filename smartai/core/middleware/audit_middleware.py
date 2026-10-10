import time
from fastapi import Request
from smartai.connection.mongodb_manager import MongoDBManager
#from smartai.core.schemas import ApiAuditLog
from starlette.middleware.base import BaseHTTPMiddleware

class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        duration = (time.perf_counter() - start) * 1000

        # Not connected (startup failed, or an app run without its lifespan): nothing to audit to.
        mongo: MongoDBManager | None = getattr(request.app, "db_client", None)
        if mongo is None:
            return response
        user = getattr(request.state, "user", None)
        await mongo.audit_add({
            "path": request.url.path,
            "method": request.method,
            "user_id": str(user.id) if user else None,
            "status_code": response.status_code,
            "duration_ms": duration,
            "timestamp": time.time(),
        })


        return response
    
