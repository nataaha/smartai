import os
from typing import Optional

from fastapi.security import OAuth2AuthorizationCodeBearer
from casdoor import AsyncCasdoorSDK
from pydantic import BaseModel

from smartai.utils.config import init_config

class Config(BaseModel):
    server: str = "localhost"
    client_id: str = ""
    client_secret: str = ""
    org_name: str = "demo"
    app_name: str = "demo"
    api_server: str = "localhost"
    certificate: str = ""
    redirect_uri: Optional[str] = "http://localhost/callback"
    
    async def get_auth_config(self):
        configuration = await init_config()
        auth_config = configuration.get('auth')
        api_config = configuration.get('api')

        self.api_server = api_config.get('server')

        self.server = auth_config.get('server')
        self.client_id = auth_config.get('client_id')
        self.client_secret = auth_config.get('client_secret')
        self.app_name = auth_config.get('application_name')
        self.org_name = auth_config.get('org_name')
        self.certificate = await self.get_certificate(auth_config.get('certificate'))
        self.redirect_uri = auth_config.get('redirect_uri')
        
        CASDOOR_SDK = AsyncCasdoorSDK(
            endpoint=self.server,
            client_id=self.client_id,
            client_secret=self.client_secret,
            certificate=self.certificate,
            org_name=self.org_name,
            application_name=self.app_name,
        )
        SECRET_TYPE = 'filesystem'
        SECRET_KEY = os.urandom(24)
        
        oauth2_scheme = OAuth2AuthorizationCodeBearer(
            authorizationUrl=f'{self.server}/login/oauth/authorize',
            tokenUrl=f'{self.server}/login/oauth/access_token'
        )
        return {
            'config': configuration,
            'sdk': CASDOOR_SDK,
            'redirect_uri': self.redirect_uri,
            'secret_key': SECRET_KEY,
            'secret_type': SECRET_TYPE,
            'oauth2_scheme': oauth2_scheme
        }
    async def get_certificate(self,path: str = None):
        import pem
        certificate = pem.parse_file(path)
        return certificate[0].as_text()