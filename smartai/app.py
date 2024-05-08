# 3rd parth dependencies
from fastapi.responses import HTMLResponse, StreamingResponse
from flask import Flask
from .routes import blueprint
from .service import streamFeed, VideoFeed
from typing import Union, Annotated

from fastapi import FastAPI, Depends, HTTPException
from fastapi.security import OAuth2AuthorizationCodeBearer

from fastapi_keycloak_middleware import KeycloakConfiguration, setup_keycloak_middleware
import yaml


with open('/opt/smartai/config.ini', 'r') as file:
    configuration = yaml.safe_load(file)

auth = configuration['auth']
excluded_routes = [
    "/stream",
    "/video"
]
# Set up Keycloak
keycloak_config = KeycloakConfiguration(
    url=auth['server'],
    realm=auth['real_name'],
    client_id=auth['client_id'],
    client_secret=auth['client_secret'],
)
app = FastAPI()

# Add middleware with basic config
"""setup_keycloak_middleware(
    app,
    keycloak_configuration=keycloak_config,
    exclude_patterns=excluded_routes
)"""
"""def create_app():
    app = Flask(__name__)
    app.register_blueprint(blueprint)
    return app"""

@app.get("/")
async def index():
    return { 
        "data": []
    }

@app.get("/public")
def get_public():
    return {"message": "Public Endpoint"}

@app.get("/stream")
def getStream():
    return streamFeed()

@app.get("/video",response_class=StreamingResponse)
def streamVideo():
    return VideoFeed()

@app.get("/protected", response_class=HTMLResponse)
async def getAuthPage():
    return """
        <html>
            <head>
                <title>ALKUIP Platform Detection</title>
            </head>
            <body>
                <h1>Streaming Tracker Analysis</h1>
                <img src="stream.mjpg" width="640" height="480" />
            </body>
        </html>
        """
        
