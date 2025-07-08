from typing import Annotated, Any, AsyncGenerator
from fastapi.responses import StreamingResponse, HTMLResponse
from fastapi import Depends, APIRouter, Request

from smartai.connection.dhis2_clickhouse_manager import DHIS2ClickHouseSyncManager
from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager
from smartai.core.dependencies import get_dhis2_clickhouse_sync_manager, get_dhis2_client_manager
from smartai.api.detect import detect_feed
from smartai.database.config import create_vector_db
from smartai.video.KafkaProducer import streamVideoConsumer
from smartai.video.KafkaConfig import consumerConfig

dhis2ClickhouseManager = Annotated[DHIS2ClickHouseSyncManager, Depends(get_dhis2_clickhouse_sync_manager)]
dhis2ClientManager = Annotated[DHIS2ClientManager, Depends(get_dhis2_client_manager)]


router = APIRouter(
    prefix="/inference",
    tags =["inference"],
)


@router.get("/stream",response_class=StreamingResponse)
async def get_stream(req: Request)-> StreamingResponse:
    collection: None | Any =  await create_vector_db(vector_client=req.app.vectordb)
    return StreamingResponse(detect_feed(client=collection), media_type='multipart/x-mixed-replace; boundary=frame')

@router.get("/video",response_class=StreamingResponse)
async def stream_video() -> StreamingResponse:
    async def videoFeed() -> AsyncGenerator[Any, Any, None]:
        stream_consumer = streamVideoConsumer(consumerConfig)
        for message in stream_consumer.consumeStream():
            yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + message + b'\r\n')
            
    return StreamingResponse(videoFeed(), media_type='multipart/x-mixed-replace; boundary=frame')

@router.get("/detect", response_class=HTMLResponse)
async def get_detect_video() -> HTMLResponse:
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