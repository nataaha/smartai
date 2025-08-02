import logging
from typing import Annotated
from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse, PlainTextResponse
from smartai.connection.ussd_manager import ussd_manager
from smartai.server.gateways.schemas import UssdModel
# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/gateways",
    tags =["gateways"],
)

@router.get("/")
async def get_index():
    return JSONResponse(content={"message": "List of gateways"})


@router.post("/ussd", response_model=None, response_class=PlainTextResponse)
async def post_ussd(
    request: Annotated[UssdModel, Body()]
):

    response = ussd_manager(request=request)
    return PlainTextResponse(
        content=response,
        media_type="text/plain",
        status_code=200
    )
