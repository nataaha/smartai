import time, jwt

from smartai.core.security.core import thumbprint
from smartai.core.security.device import load_device_key
from smartai.core.security.refresh import create_refresh_token

#PRIVATE_KEY = open("jwt.key").read()


def issue_tokens(user_id: str, device_id: str):
    now = int(time.time())
    access = jwt.encode(
        {
            "sub": user_id,
            "did": device_id,
            "aud": "api",
            "exp": now + 300,
            "cnf": {
                "jkt": thumbprint(load_device_key(device_id))
            },
        },
        'private_key',
        #PRIVATE_KEY,
        algorithm="RS256",
    )

    refresh = create_refresh_token(user_id, device_id)

    return {
        "access_token": access,
        "refresh_token": refresh,
        "expires_at": now + 300,
    }
