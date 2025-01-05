from pymilvus import connections, FieldSchema, DataType, MilvusClient
from typing import Dict, List, Optional, Union, Any


class VectorStoreDB(MilvusClient):
    # Define Milvus collection schema
    vector_db: str = "default"
    drop_vector_db: Optional[bool] = False
    search_params: Dict[str,Any] = {"metric_type": "L2", "params": {"nprobe": 10}}
    db: str = None
    dimension: int = 4096
    index_params = [{
        "index_type": "AUTOINDEX",
        "metric_type": "L2",
        "params": {}
    }]
                    
    def check_vector_db(self):
        return self.has_collection(self.vector_db)
    
    def create_vector_db(self,store="default"):
        self.vector_db=store
        if self.check_vector_db():
            
            if self.drop_vector_db:
                self.drop_collection(collection_name=self.vector_db)
        else:
            schema = self.create_schema(
                fields= [
                    FieldSchema(name="uid", dtype=DataType.INT64, is_primary=True, description="vector identifier"),
                    FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=self.dimension),
                    FieldSchema(name="facial_area", dtype=DataType.JSON),
                    FieldSchema(name="face_confidence", dtype=DataType.FLOAT)
                ],
                segment_row_limit= 4096,
                auto_id= True,
                enable_dynamic_field=True
            )
            index_params = self.prepare_index_params()
            index_params.add_index(
                field_name="embedding", 
                index_type="AUTOINDEX",
                metric_type="L2",
                params={"nlist": 1024}
            )
            self.create_collection(
                collection_name=self.vector_db,
                schema=schema,
                index_params=index_params
            )
        self.db = self.describe_collection(collection_name=self.vector_db)
        return self.db
    
    def create(
        self,
        data: Union[Dict, List[Dict]],
        **kwargs):
        return self.insert(collection_name=self.vector_db,data=data,**kwargs)
          
    def load(self):
        self.refresh_load(collection_name=self.vector_db)
        
    """def addIndex(self):
        index_params = self.client.create_index_params()
    """
    def search_db_index(self,q=""):
        self.query(
            collection_name=self.vector_db,
            filter=q,
            limit=5
        )
                
    def create_db_index(self,fieldName="embedding"):
        self.create_index(collection_name=self.vector_db, index_params=self.index_params)
        self.load()
                  
    def disconnect(self):
        # Disconnect from Milvus server
        connections.disconnect("default")
        





