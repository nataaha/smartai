import requests
from google.oauth2 import service_account
from google.auth.transport.requests import Request as GoogleRequest
from fastapi import HTTPException
import base64
import cbor2
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException


GOOGLE_PROJECT_NUMBER = "123456789"
SERVICE_ACCOUNT_FILE = "/secrets/play-integrity.json"


def verify_play_integrity(jws_token: str) -> str:
    """
    Returns integrity level:
    - STRONG
    - BASIC
    - UNKNOWN
    """

    credentials = service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE,
        scopes=["https://www.googleapis.com/auth/playintegrity"],
    )
    credentials.refresh(GoogleRequest())

    headers = {
        "Authorization": f"Bearer {credentials.token}",
        "Content-Type": "application/json",
    }

    resp = requests.post(
        f"https://playintegrity.googleapis.com/v1/{GOOGLE_PROJECT_NUMBER}:decodeIntegrityToken",
        headers=headers,
        json={"integrityToken": jws_token},
        timeout=5,
    )

    if resp.status_code != 200:
        raise HTTPException(401, "Play Integrity validation failed")

    data = resp.json()

    verdict = data["tokenPayloadExternal"]["deviceIntegrity"]
    app_verdict = data["tokenPayloadExternal"]["appIntegrity"]

    if (
        "MEETS_STRONG_INTEGRITY" in verdict.get("deviceRecognitionVerdict", [])
        and app_verdict.get("appRecognitionVerdict") == "PLAY_RECOGNIZED"
    ):
        return "STRONG"

    if "MEETS_BASIC_INTEGRITY" in verdict.get("deviceRecognitionVerdict", []):
        return "BASIC"

    return "UNKNOWN"



APPLE_ATTEST_ROOT = "/secrets/apple_app_attest_root.pem"


def verify_ios_app_attest(attestation_object_b64: str, challenge: bytes) -> bool:
    """
    Verifies Apple App Attest attestation object.
    """

    attestation_object = cbor2.loads(
        base64.b64decode(attestation_object_b64)
    )

    auth_data = attestation_object["authData"]
    stmt = attestation_object["attStmt"]
    cert_chain = stmt["x5c"]

    leaf_cert = x509.load_der_x509_certificate(cert_chain[0])

    with open(APPLE_ATTEST_ROOT, "rb") as f:
        root_cert = x509.load_pem_x509_certificate(f.read())

    root_cert.public_key().verify(
        leaf_cert.signature,
        leaf_cert.tbs_certificate_bytes,
        ec.ECDSA(hashes.SHA256()),
    )

    expected = hashes.Hash(hashes.SHA256())
    expected.update(challenge)
    challenge_hash = expected.finalize()

    if challenge_hash not in auth_data:
        raise HTTPException(401, "App Attest challenge mismatch")

    if attestation_object.get("fmt") != "apple-appattest":
        raise HTTPException(401, "Invalid App Attest format")

    return True


async def validate_attestation(device, platform, payload) -> dict:
    result = {
        "ios_attested": False,
        "android_attested": False,
        "integrity_level": "UNKNOWN",
    }

    if platform == "ios":
        result["ios_attested"] = verify_ios_app_attest(payload)

    if platform == "android":
        level = verify_play_integrity(payload)
        result["android_attested"] = level == "STRONG"
        result["integrity_level"] = level

    return result
