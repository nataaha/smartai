import hmac, hashlib, base64

from smartai.core.settings import get_base_settings

def hmac_state(payload: bytes) -> str:
    auth_state_secret = get_base_settings().auth_hmac_secret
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
