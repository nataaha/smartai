import os
from typing import Optional

from fastapi.security import OAuth2AuthorizationCodeBearer
from casdoor import AsyncCasdoorSDK
from pydantic import BaseModel, ConfigDict

from smartai.core.settings import get_base_settings

class Config(BaseModel):
    server: str = "localhost"
    client_id: str = ""
    client_secret: str = ""
    org_name: str = "demo"
    app_name: str = "demo"
    api_server: str = "localhost"
    certificate: str = ""
    redirect_uri: Optional[str] = "http://localhost/callback"
    sdk: Optional[AsyncCasdoorSDK] = None
    oauth2_scheme: Optional[OAuth2AuthorizationCodeBearer] = None
    
    model_config = ConfigDict(
        parse_doc_with_default_factories= True,
        arbitrary_types_allowed=True,
        extra='allow'
    )
    
    async def get_auth_config(self):
        configuration = get_base_settings()
        auth_config = configuration.auth

        self.api_server = configuration.api.server or self.api_server

        self.server = auth_config.server
        self.client_id = auth_config.client_id
        self.client_secret = auth_config.client_secret
        self.app_name = auth_config.application_name
        self.org_name = auth_config.org_name

        self.certificate = await self.get_certificate(auth_config.certificate)
        self.redirect_uri = auth_config.redirect_uri
        
        self.sdk = AsyncCasdoorSDK(
            endpoint=self.server,
            client_id=self.client_id,
            client_secret=self.client_secret,
            certificate=self.certificate,
            org_name=self.org_name,
            application_name=self.app_name,
        )
        self.secret_type = 'filesystem'
        self.secret_key = os.urandom(24)
        
        self.oauth2_scheme = OAuth2AuthorizationCodeBearer(
            authorizationUrl=f'{self.server}/login/oauth/authorize',
            tokenUrl=f'{self.server}/login/oauth/access_token'
        )
        return {
            'config': configuration,
            'sdk': self.sdk,
            'redirect_uri': self.redirect_uri,
            'secret_key': self.secret_key,
            'secret_type': self.secret_type,
            'oauth2_scheme': self.oauth2_scheme
        }
    async def get_certificate(self,path: str = None):
        import pem
        certificate = pem.parse_file(path)
        return certificate[0].as_text()