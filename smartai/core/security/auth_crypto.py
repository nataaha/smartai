import hmac, hashlib, base64

from smartai.utils.config import sync_init_config

def hmac_state(payload: bytes) -> str:
    configuration = sync_init_config()
    auth_state_secret = configuration.get('auth_hmac_secret', 'hmacseaseret')
    sig = hmac.new(
        auth_state_secret.encode(),
        payload,
        hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(sig).decode().rstrip("=")


def verify_state(payload: bytes, signature: str):
    expected = hmac_state(payload)
    if not hmac.compare_digest(expected, signature):
        raise ValueError("Invalid state signature")


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")
