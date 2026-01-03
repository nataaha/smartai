
from typing import Dict, List


def validate_tenant_redirect(tenants: Dict[str,List[str]],tenant_id: str, redirect_uri: str):
    from urllib.parse import urlparse
    parsed = urlparse(redirect_uri)
    if tenant_id:
        allowed = tenants.get(tenant_id, [])
        if parsed.scheme in allowed or parsed.hostname in allowed:
            return redirect_uri

        raise ValueError("Invalid tenant redirect_uri")
    return redirect_uri
