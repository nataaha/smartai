from typing import Any
from fastapi import APIRouter,HTTPException
from fastapi.responses import JSONResponse, Request


router = APIRouter(
    prefix="/analytics",
    tags =["analytics"],
)

@router.post("/")
async def get_index():
    return JSONResponse(content={"message": "Data synced successfully"})

@router.get("/search")
async def search_results(req:Request, q: str | None =None) -> Any:
    #return search.search(query=q)
    return req.app.vectordb.client.search_db_index(q=q)


@router.post("/vector/insert")
async def insert_data(text: str, embedding: list):
    """Insert a document into the Milvus collection."""
    try:
        app.vectordb.milvus_handler.insert_data(text, embedding)
        return {"message": "Data inserted successfully!"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/vector/search/embedding")
async def search_by_embedding(query_embedding: list, limit: int = 5):
    """Search for similar documents using a query embedding."""
    try:
        results = app.vectordb.milvus_handler.search_by_embedding(query_embedding, limit)
        return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/vector/search/text")
async def search_by_text(text: str):
    """Search for documents by text (metadata-based search)."""
    try:
        results = app.vectordb.milvus_handler.search_by_text(text)
        return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
