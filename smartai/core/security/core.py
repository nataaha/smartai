from cryptography.hazmat.primitives import hashes
import base64

def thumbprint(pem: str) -> str:
    h = hashes.Hash(hashes.SHA256())
    h.update(pem.encode())
    return base64.urlsafe_b64encode(h.finalize()).decode().rstrip("=")