# 3rd parth dependencies
from flask import Flask
from .routes import blueprint
from .service import streamFeed, VideoFeed
from typing import Union, Annotated

from fastapi import FastAPI, Depends, HTTPException
from fastapi.security import OAuth2AuthorizationCodeBearer

from jwt import PyJWKClient
import jwt

from fastapi_keycloak_middleware import KeycloakConfiguration, setup_keycloak_middleware

# Set up Keycloak
keycloak_config = KeycloakConfiguration(
    url="https://sso.your-keycloak.com/auth/",
    realm="<Realm Name>",
    client_id="<Client ID>",
    client_secret="<Client Secret>",
)
app = FastAPI()

# Add middleware with basic config
setup_keycloak_middleware(
    app,
    keycloak_configuration=keycloak_config,
)
"""def create_app():
    app = Flask(__name__)
    app.register_blueprint(blueprint)
    return app"""

oauth_2_scheme = OAuth2AuthorizationCodeBearer(
    tokenUrl="http://path/to/realm/protocol/openid-connect/token",
    authorizationUrl="http://path/to/realm/protocol/openid-connect/auth",
    refreshUrl="http://path/to/realm/protocol/openid-connect/token",
)

@app.get("/")
async def index():
    return { 
        "data": []
    }


async def valid_access_token(
    access_token: Annotated[str, Depends(oauth_2_scheme)]
):
    url = "http://path/to/realm/protocol/openid-connect/certs"
    optional_custom_headers = {"User-agent": "custom-user-agent"}
    jwks_client = PyJWKClient(url, headers=optional_custom_headers)

    try:
        signing_key = jwks_client.get_signing_key_from_jwt(access_token)
        data = jwt.decode(
            access_token,
            signing_key.key,
            algorithms=["RS256"],
            audience="api",
            options={"verify_exp": True},
        )
        return data
    except jwt.exceptions.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
def has_role(role_name: str):
    async def check_role(
        token_data: Annotated[dict, Depends(valid_access_token)]
    ):
        roles = token_data["resource_access"]["api"]["roles"]
        if role_name not in roles:
            raise HTTPException(status_code=403, detail="Unauthorized access")

    return check_role


@app.get("/public")
def get_public():
    return {"message": "Public Endpoint"}


@app.get("/private", dependencies=[Depends(valid_access_token)])
def get_private():
    return {"message": "Private Endpoint"}

@app.get("/admin", dependencies=[Depends(has_role("admin"))])
def get_private():
    return {"message": "Admin only"}

@app.get("/stream")
def getStream():
    return streamFeed()

@app.get("/video.mjpeg")
def streamVideo():
    return VideoFeed()
        
