from contextlib import contextmanager
import os
from queue import Queue
from threading import Timer
from pymilvus import connections, FieldSchema, DataType, MilvusClient
from typing import Dict, List, Optional, Union, Any, Generator
from docarray import BaseDoc
from docarray.typing import AnyEmbedding
from pydantic import Field, ConfigDict, PrivateAttr
from smartai.database.index.milvus_document_index import MilvusDocumentIndex
from smartai.utils.config import sync_init_config
from quixstreams.sinks.base import BatchingSink
from fastapi import HTTPException
import abc

os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

MILVUS_HOST = os.environ.get('MILVUS_HOST', 'localhost')
MILVUS_PORT = os.environ.get('MILVUS_PORT', '19530')
MILVUS_USER = os.environ.get('MILVUS_USER', 'user')
MILVUS_PASSWORD = os.environ.get('MILVUS_PASSWORD', '')
MILVUS_STORE = os.environ.get('MILVUS_STORE', 'vectorStore')
MILVUS_API_KEY = os.environ.get('MILVUS_API_KEY', None)

class VectorDocument(BaseDoc):
    text: str 
    embedding: Optional[AnyEmbedding] = Field(dim=4096, default=None, is_embedding=True)

class MilvusVectorHandler(BatchingSink):
    # Pydantic fields
    host: Optional[str] = 'localhost'
    port: Optional[int] = 19530  
    uri: Optional[str] = None 
    token: Optional[str] = None  
    user: Optional[str] = None
    password: Optional[str] = None 
    collection_name: Optional[str] = "default" 
    dimension: Optional[int] = 4096 
    batch_size: Optional[int] = 100 
    flush_interval: Optional[int] = 10
    api_key: Optional[str] = None
    drop_collection_name: Optional[bool] = False
    search_params: Dict[str, Any] = {"metric_type": "L2", "params": {"nprobe": 10}}
    
    # Private attributes (not part of Pydantic model)
    _vs_config: Optional[Dict[str, Any]] = None
    _timer: Optional[Timer] = None
    _batch: Optional[Queue] = None 
    _doc_index: Optional[MilvusClient] = None

    model_config = ConfigDict(
        extra='forbid',
        arbitrary_types_allowed=True
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._vs_config = self._load_config()
        self._batch = Queue(maxsize=self.batch_size)
        self._start_flush_timer()

    def _load_config(self) -> dict:
        """Load Search configuration from YAML file."""
        try:
            config = sync_init_config()
            
            if config.get('vector') is None:
                raise Exception("Vector profile not found in config file")
            
            vector_conf = config.get('vector')
            if vector_conf.get('enabled'):
                if vector_conf.get('uri') or MILVUS_HOST:
                    self.uri = vector_conf.get('uri') or MILVUS_HOST
                if vector_conf.get('token') or MILVUS_API_KEY:
                    self.token = vector_conf.get('token') or MILVUS_API_KEY
                if vector_conf.get('database'):
                    self.collection_name = vector_conf.get('database') or "default"
                if vector_conf.get('host') or MILVUS_HOST:
                    self.host = vector_conf.get('host') or MILVUS_HOST
                if vector_conf.get('port') or MILVUS_PORT:
                    self.port = int(vector_conf.get('port') or MILVUS_PORT or 19530)
                if vector_conf.get('user') or MILVUS_USER:
                    self.user = vector_conf.get('user') or MILVUS_USER
                if vector_conf.get('password') or MILVUS_PASSWORD:
                    self.password = vector_conf.get('password') or MILVUS_PASSWORD
                self.dimension =  vector_conf.get('dimension') or 4096
                self.drop_collection_name = vector_conf.get('drop_collection') or False
                self.vector_store = vector_conf.get('store') or MILVUS_STORE
            return vector_conf
        except KeyError:
            raise Exception("Search profile not found in config file")

    @contextmanager
    def _connect_to_milvus(self) -> Generator[MilvusClient, None, None]:
        """Connect to the Milvus cluster and initialize the DocumentIndex."""
        try:
            milvus_client = MilvusClient(
                uri=self.uri,
                token=self.token,
                host=self.host.removeprefix("https://") if self.host else None,
                port=self.port,
                user=self.user,
                password=self.password,
                db_name=self.collection_name
            )
            yield milvus_client
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Milvus connection error: {str(e)}"
            )
        finally:
            if 'milvus_client' in locals():
                milvus_client.close()

    def _get_doc_index(self) -> MilvusDocumentIndex:
        """Get or create the document index with proper connection."""
        if self._doc_index is None:
            with self._connect_to_milvus() as client:
                # You'll need to implement proper MilvusDocumentIndex initialization
                # This is a placeholder - adjust based on your actual MilvusDocumentIndex implementation
                self._doc_index = MilvusDocumentIndex(
                    collection_name=self.collection_name,
                    client=client
                )
        return self._doc_index

    def insert_data(self, text: str, embedding: List[float]):
        """Insert a document into the Milvus collection."""
        doc = VectorDocument(text=text, embedding=embedding)
        self._get_doc_index().index(doc)

    def search_by_embedding(self, query_embedding: List[float], limit: int = 5) -> List[Dict[str, Any]]:
        """Search for similar documents using a query embedding."""
        query_doc = VectorDocument(embedding=query_embedding)
        results = self._get_doc_index().find(query_doc, limit=limit)
        return [{"text": result.text, "embedding": result.embedding} for result in results]

    def search_by_text(self, text: str) -> List[Dict[str, Any]]:
        """Search for documents by text (metadata-based search)."""
        results = self._get_doc_index().filter({"text": text})
        return [{"text": result.text, "embedding": result.embedding} for result in results]

    def _start_flush_timer(self):
        """Start a timer to flush the batch periodically."""
        if self._timer:
            self._timer.cancel()
        self._timer = Timer(self.flush_interval, self._flush_batch)
        self._timer.daemon = True  # Make timer a daemon thread
        self._timer.start()

    def _flush_batch(self):
        """Flush the current batch to Milvus."""
        if not self._batch.empty():
            documents = []
            while not self._batch.empty():
                documents.append(self._batch.get())
            try:
                self._get_doc_index().index(documents)
                print(f"Flushed {len(documents)} documents to Milvus")
            except Exception as e:
                print(f"Error flushing batch: {e}")
                # Re-add documents to batch on error
                for doc in documents:
                    self._batch.put(doc)
        self._start_flush_timer()  # Restart the timer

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
            self._batch.put(doc)

            # Flush the batch if it reaches the batch size
            if self._batch.qsize() >= self.batch_size:
                self._flush_batch()
        except Exception as e:
            print(f"Error writing to batch: {e}")

    def check_vector_db(self) -> bool:
        """Check if the collection exists."""
        with self._connect_to_milvus() as client:
            return client.has_collection(self.collection_name)

    def create_vector_db(self, store: str = "default"):
        """Create a vector database collection."""
        self.collection_name = store
        
        with self._connect_to_milvus() as client:
            if self.check_vector_db():
                if self.drop_collection_name:
                    client.drop_collection(collection_name=self.collection_name)
            else:
                # Create collection schema
                fields = [
                    FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=True),
                    FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=self.dimension),
                    FieldSchema(name="text", dtype=DataType.VARCHAR, max_length=65535)
                ]
                
                client.create_collection(
                    collection_name=self.collection_name,
                    fields=fields
                )
                
                # Create index
                index_params = {
                    "index_type": "AUTOINDEX",
                    "metric_type": "L2",
                    "params": {}
                }
                
                client.create_index(
                    collection_name=self.collection_name,
                    field_name="embedding",
                    index_params=index_params
                )

    def put(self, item: Any) -> None:
        """Put an item into the sink."""
        self.write(item)

    def flush(self) -> None:
        """Flush any buffered items."""
        self._flush_batch()
