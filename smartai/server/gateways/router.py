from typing import Any
from fastapi import APIRouter, Form, 
from fastapi.responses import JSONResponse, PlainTextResponse
from smartai.connection import ussd_manager


router = APIRouter(
    prefix="/gateways",
    tags =["gateways"],
)

@router.get("/")
async def get_index():
    return JSONResponse(content={"message": "List of gateways"})


@router.post("/ussd", response_model=None)
async def post_ussd(
    session_id: str = Form(None, alias="sessionId"),
    service_code: str = Form(None, alias="serviceCode"),
    network_code: str = Form(None, alias="networkCode"),
    phone_number: str = Form(None, alias="phoneNumber"),
    text: str = Form("default")
):
    print(f"ussd:{ phone_number}")
    response = ussd_manager(request={
        'sessionId': session_id,
        'serviceCode': service_code,
        'phoneNumber': phone_number,
        'network_code': network_code,
        'text': text
    })
    return PlainTextResponse(response)
