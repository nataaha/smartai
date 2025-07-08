from queue import Queue
from threading import Timer
from pymilvus import connections, FieldSchema, DataType, MilvusClient
from typing import Dict, List, Optional, Union, Any
from docarray import BaseDoc
from docarray.typing import AnyEmbedding
from pydantic import Field
from smartai.database.index.milvus_document_index import MilvusDocumentIndex
#from docarray.index.backends.milvus import MilvusDocumentIndex

class VectorDocument(BaseDoc):
    text: str 
    embedding: Optional[AnyEmbedding] =  Field(dim=4096, default=None, is_embedding=True)



class MilvusVectorHandler:

    def __init__(self,*args, host:str, port: str, uri: str, token: str, user: str, password: str, collection_name: str, dimension:int = 4096, batch_size: int = 100, flush_interval: int = 10,**kwargs):
        super().__init__(*args, **kwargs)
        """
        Initialize the Milvus handler with batching support.

        :param uri: Milvus cluster URI
        :param token: Milvus authentication token
        :param collection_name: Name of the Milvus collection
        :param batch_size: Maximum number of documents in a batch
        :param flush_interval: Time interval (in seconds) to flush the batch
        """
        self.uri = uri
        self.token = token
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.collection_name = collection_name
        self.dimension = dimension
        self.doc_index = self._connect_to_milvus()
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self.batch = Queue(maxsize=batch_size)
        self._start_flush_timer()

    def _connect_to_milvus(self) -> MilvusDocumentIndex[VectorDocument]:
        """Connect to the Milvus cluster and initialize the DocumentIndex."""
        milvus_config = MilvusDocumentIndex.DBConfig(
            uri = self.uri,
            token=self.token,
            host=self.host.removeprefix("https://"),
            port=self.port,
            user=self.user,
            password=self.password,
            index_name = self.collection_name,
            dimension = self.dimension
        )
        return MilvusDocumentIndex[VectorDocument](db_config=milvus_config)

    def insert_data(self, text: str, embedding: list):
        """Insert a document into the Milvus collection."""
        doc = VectorDocument(text=text, embedding=embedding)
        self.doc_index.index(doc)

    def search_by_embedding(self, query_embedding: list, limit: int = 5):
        """Search for similar documents using a query embedding."""
        query_doc = VectorDocument(embedding=query_embedding)
        results = self.doc_index.find(query_doc, limit=limit)
        return [{"text": result.text, "embedding": result.embedding} for result in results]

    def search_by_text(self, text: str):
        """Search for documents by text (metadata-based search)."""
        results = self.doc_index.filter({"text": text})
        return [{"text": result.text, "embedding": result.embedding} for result in results]
    def search_by_index(self, text: str):
        """Search for documents by text (metadata-based search)."""
        results = self.doc_index.filter({"text": text})
        return [{"text": result.text, "embedding": result.embedding} for result in results]
    def _start_flush_timer(self):
        """Start a timer to flush the batch periodically."""
        self.timer = Timer(self.flush_interval, self._flush_batch)
        self.timer.start()

    def _flush_batch(self):
        """Flush the current batch to Milvus."""
        if not self.batch.empty():
            documents = []
            while not self.batch.empty():
                documents.append(self.batch.get())
            self.doc_index.index(documents)
            print(f"Flushed {len(documents)} documents to Milvus")
        self._start_flush_timer()  # Restart the timer
    def disconnect(self):
        # Disconnect from Milvus server
        self.doc_index.disconnect()
        
    def write(self, data: dict):
        """
        Write data to the batch. Flush the batch if it reaches the batch size.
        """
        try:
            text = data.get("text")
            embedding = data.get("embedding")
            if text is None or embedding is None:
                raise ValueError("Data must contain 'text' and 'embedding' fields")

            doc = VectorDocument(text=text, embedding=embedding)
            self.batch.put(doc)

            # Flush the batch if it reaches the batch size
            if self.batch.qsize() >= self.batch_size:
                self._flush_batch()
        except Exception as e:
            print(f"Error writing to batch: {e}")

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
        
