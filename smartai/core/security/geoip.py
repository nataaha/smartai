import geoip2.database
from typing import Optional

"""
CITY_DB = geoip2.database.Reader("GeoLite2-City.mmdb")
ASN_DB = geoip2.database.Reader("GeoLite2-ASN.mmdb")

def lookup_ip(ip: str) -> dict:
    city = CITY_DB.city(ip)
    asn = ASN_DB.asn(ip)

    return {
        "country": city.country.iso_code,
        "city": city.city.name,
        "lat": city.location.latitude,
        "lon": city.location.longitude,
        "asn": asn.autonomous_system_number,
        "org": asn.autonomous_system_organization,
    }

"""
