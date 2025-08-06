import logging
from typing import Annotated, Any
from fastapi import APIRouter, Form, HTTPException, Depends, Query
#from typesense.types.document import SearchParameters
from fastapi.responses import JSONResponse, PlainTextResponse
from smartai.connection.typesense_manager import SearchRequest, TypesenseManager
from smartai.connection.ussd_manager import ussd_manager
from smartai.core.dependencies import get_nlp_query_agent_manager, get_nlp_query_manager, get_ts_client
from smartai.core.nlp.models import TaskRequest
from smartai.core.nlp.nlp_query_agent import LocalLLMDatabaseAgent
from smartai.core.nlp.nlp_query_manager import NLPQueryManager
from smartai.core.nlp.ollama_agent import ollama_json_agent
from smartai.server.gateways.schemas import UssdModel


# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

nlpQueryManager = Annotated[NLPQueryManager, Depends(get_nlp_query_manager)] 
nlpQueryAgentManager = Annotated[LocalLLMDatabaseAgent, Depends(get_nlp_query_agent_manager)]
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
async def analytics_search(collection: str, ts_client: typesenseManager, q: str | None =None, fields: str | None = None):
    try:
        await ts_client.create_collection()
        return await ts_client.search_collection(
            name= collection or "analytics",
            query={
                'q': q,
                'query_by': fields
            }
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/ask", response_class=JSONResponse)
async def talk_to_me(task: TaskRequest,  nlp_query_manager: nlpQueryManager, nlp_query_agent_manager: nlpQueryAgentManager):
    question = task.job
    if task.data_source == "database":
        # Initialize with preferred model type
        #processor = NLPQueryManager(model_type='ollama')  # or 'openai', 'local'
        
        # Process the prompt
        sql = await nlp_query_agent_manager.process_query(prompt=question)
        #result =  await nlp_query_manager.process_prompt(prompt=question)
        query_result =  await nlp_query_manager.execute_query(sql)
        #return json.dumps(result, indent=2)
        return ollama_json_agent(query_results=query_result)
    