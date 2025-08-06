from typing import Any
from fastapi import APIRouter,HTTPException, Depends
from fastapi.responses import JSONResponse
from smartai.auth.utils import get_current_user
from smartai.connection.typesense_manager import TypesenseManager
from smartai.core.dependencies import get_milvus_client, get_ts_client
from smartai.database.vector import MilvusVectorHandler


router = APIRouter(
    prefix="/analytics",
    tags =["analytics"],
    dependencies=[Depends(get_current_user)]
)

@router.get("/")
async def get_index():
    return JSONResponse(content={"message": "Data synced successfully"})

@router.get("/search")
async def search_results(q: str | None =None, milvus_client: MilvusVectorHandler = Depends(get_milvus_client)) -> Any:
    #return search.search(query=q)
    return milvus_client.search_by_index(q=q)


@router.post("/vector/insert")
async def insert_data(text: str, embedding: list,milvus_client: MilvusVectorHandler = Depends(get_milvus_client)):
    """Insert a document into the Milvus collection."""
    try:
        milvus_client.insert_data(text, embedding)
        return {"message": "Data inserted successfully!"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/vector/search/embedding")
async def search_by_embedding(query_embedding: list, limit: int = 5,milvus_client: MilvusVectorHandler = Depends(get_milvus_client)):
    """Search for similar documents using a query embedding."""
    try:
        results = milvus_client.search_by_embedding(query_embedding, limit)
        return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/vector/search/text")
async def search_by_text(text: str,milvus_client: MilvusVectorHandler = Depends(get_milvus_client)):
    """Search for documents by text (metadata-based search)."""
    try:
        results = milvus_client.search_by_text(text)
        return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/v1/search")
async def analytics_search(text: str,ts_client: TypesenseManager = Depends(get_ts_client)):
    try:
        return ts_client.search_collection(query=text)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
