from typing import List, Optional, Dict, Any
import re

from pydantic import BaseModel, ConfigDict


class AuthApiRequest(BaseModel):
    model_config = ConfigDict(extra='allow')
    
    code: str = None
    state: str = None
    
class AppIntegrationQueryRequest(BaseModel):
    model_config = ConfigDict(extra='allow')
    
    source: Optional[str] = 'dhis2'
    resource: Optional[str] = None
    fields: Optional[str]='id,name,code'
    
    

class AppQueryRequest(BaseModel):
    """ Parse and validate incoming request query parameters types and values (basic). """
    model_config = ConfigDict(extra='allow')
    
    name: Optional[str] = None
    appName: Optional[str] = None
    appId: Optional[str] = None
    action: Optional[str] = None
    limit: Optional[int] = 10
    skip: Optional[int] = 0
    pipeline: Optional[List[Dict[str,Any]] ] = []
    aggregation: Optional[List[Dict[str,Any] ] ] = []
    filterModel: Optional[Dict[str,Any]] = None
    
class ByodAiPromptRequest(BaseModel):
    model_config = ConfigDict(extra='allow')
    prompt: Optional[str] = None
    type: Optional[str] = "text"
    format: Optional[str] = "json"  

def generate_query_params(params: AppQueryRequest)-> Dict[str, Any]:
    exclude_keys = {'None', 'limit', 'skip', 'pipeline','aggregation','filterModel'}
    query_params = [ (key, value) for key, value in params if not any(exclude_key in key for exclude_key in exclude_keys) ]
    query = { key: value for key, value in query_params if value not in [None,[],"[]"] }
    return query

        

def make_pipeline ( pipeline: Any=[], query:Any={})-> List[Dict[str,Any]]:
    for key, value in query:
        if key in ['sort']:
            pipeline.append({'$sort': value })
            
        elif key in ['$match']:
            match_index = next((i for i, d in enumerate(pipeline) if d.keys() in ['$match']), None)
            if match_index:
                pipeline[match_index]=({'$match': {**{key: value},**pipeline[match_index]['$match']}})
            else:
                pass
        else:
            pass
    return pipeline

def parse_nested_query(params: Dict[str, str]) -> Dict[str, Any]:
    def _insert(d, keys, value):
        for key in keys[:-1]:
            d = d.setdefault(key, {})
        d[keys[-1]] = value

    result = {}
    for param, value in params.items():
        pattern = re.compile(r'(\w+)|\[([^\]]+)\]')
        matches = pattern.findall(param)
        keys = [match[0] if match[0] else match[1] for match in matches]
        _insert(result, keys, value)
    return result