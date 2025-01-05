from fastapi import APIRouter, Depends
from smartai.auth.utils import get_current_user

router = APIRouter(
    prefix="/users",
    tags =["users"],
    dependencies=[Depends(get_current_user)]
)