import logging
from typing import Annotated, Any
from fastapi import APIRouter, Form, HTTPException, Depends, Query
#from typesense.types.document import SearchParameters
from fastapi.responses import JSONResponse, PlainTextResponse
from smartai.connection.typesense_manager import SearchRequest, TypesenseManager
from smartai.connection.ussd_manager import ussd_manager
from smartai.core.dependencies import get_ts_client
from smartai.server.gateways.schemas import UssdModel

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

typesenseManager = Annotated[TypesenseManager,Depends(get_ts_client)]

router = APIRouter(
    prefix="/gateways",
    tags =["gateways"],
)

@router.get("/")
async def get_index():
    return JSONResponse(content={"message": "List of gateways"})


@router.post("/ussd", response_class=PlainTextResponse)
async def post_ussd(
    text: str = Form(""),
    phoneNumber: str = Form(None),
    sessionId: str = Form(None),
    serviceCode: str = Form(None),
    networkCode: str = Form(None)
):
    """
    Handle USSD requests with x-www-form-urlencoded content type
    
    Expected form data:
    - text: USSD input text
    - phoneNumber: Caller's phone number (optional)
    - sessionId: Session identifier (optional)
    - serviceCode: USSD code dialed (optional)
    """
    request_data = UssdModel(
        text=text,
        phoneNumber=phoneNumber,
        sessionId=sessionId,
        serviceCode=serviceCode,
        networkCode=networkCode
    )

    response = ussd_manager(request=request_data)
    return PlainTextResponse(
        content=response,
        media_type="text/plain",
        status_code=200
    )

@router.get("/v1/search")
async def analytics_search(collection: str, ts_client: typesenseManager, q: str | None =None, query_by: str | None = None):
    try:
        await ts_client.create_collection()
        return await ts_client.search_collection(
            name= collection or "analytics",
            query={
                'q': q,
                'query_by': query_by
            }
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
