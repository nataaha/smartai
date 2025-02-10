import os
from typing import Optional
from pydantic import BaseModel

from smartai.utils.config import init_config

class IntegrationConfig(BaseModel):
    server: str = "localhost"
    client_id: str = ""
    client_secret: str = ""
    org_name: str = "demo"
    app_name: str = "demo"
    api_server: str = "localhost"
    certificate: str = ""
    redirect_uri: Optional[str] = "http://localhost/callback"
    
    