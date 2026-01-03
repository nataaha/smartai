from jose import jwt
from httpx import AsyncClient

CASDOOR_JWKS_URL = "https://example.com/.well-known/jwks.json"
AUD = "api"
ISS = "https://example.com"

_jwks = None

async def decode_jwt(token: str) -> dict:
    global _jwks
    if not _jwks:
        async with AsyncClient() as c:
            _jwks = (await c.get(CASDOOR_JWKS_URL)).json()

    return jwt.decode(
        token,
        _jwks,
        algorithms=["RS256"],
        audience=AUD,
        issuer=ISS,
    )
