from smartai.core.security.policy import enforce_policy
from smartai.core.security.pop import verify_signature
from smartai.core.security.risk import calculate_risk


"""
risk = calculate_risk(request, device, claims)
context = {}

enforce_policy(risk, context)

verify_signature(
    device.public_key_pem,
    request,
    claims,
)
"""
