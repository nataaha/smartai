from typing import Any
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from smartai.connection import ussd_manager


router = APIRouter(
    prefix="/gateways",
    tags =["gateways"],
)

@router.get("/")
async def get_index():
    return JSONResponse(content={"message": "List of gateways"})


@router.post("/ussd", response_model=None)
async def post_ussd(request: Any):
    print(f"ussd:{ request}")
    return ussd_manager(request=request)
