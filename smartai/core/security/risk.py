from math import radians, sin, cos, sqrt, atan2

from smartai.core.models.security_models import AuditLog

def haversine(lat1, lon1, lat2, lon2):
    R = 6371  # km
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat/2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon/2)**2
    return R * 2 * atan2(sqrt(a), sqrt(1-a))


async def geo_risk_score(
    user_id: str,
    device_id: str,
    geo: dict,
) -> int:
    last = await (
        AuditLog.find(AuditLog.user_id == user_id)
        .sort("-created_at")
        .first_or_none()
    )

    score = 0
    if not last:
        return score

    # Country change
    if last.country and last.country != geo["country"]:
        score += 15

    # ASN change
    if last.asn and last.asn != geo["asn"]:
        score += 10

    # Impossible travel
    if last.lat and geo["lat"]:
        distance = haversine(
            last.lat, last.lon,
            geo["lat"], geo["lon"]
        )
        hours = (geo["ts"] - last.created_at.timestamp()) / 3600
        if hours > 0 and distance / hours > 900:  # km/h
            score += 25

    return score
