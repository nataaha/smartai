import hmac, hashlib, base64, os

STATE_SECRET = os.environ["STATE_HMAC_SECRET"]

def hmac_state(payload: bytes) -> str:
    sig = hmac.new(
        STATE_SECRET.encode(),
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
