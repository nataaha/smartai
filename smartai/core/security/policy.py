from fastapi import HTTPException

def enforce_policy(risk: int, context: dict):
    if risk >= 80:
        raise HTTPException(401, "Access denied")

    if risk >= 40:
        context["require_fresh_signature"] = True
        context["shorten_ttl"] = True

    if risk >= 20:
        context["log_level"] = "warning"
