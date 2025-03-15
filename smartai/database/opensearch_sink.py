import logging
import sys
import time
from typing import Any, AsyncIterable, Iterable,Optional, Union
from opensearchpy import OpenSearch, helpers
from quixstreams.sinks.base import BatchingSink, SinkBatch
from smartai.database.config import sync_init_opensearch
import pendulum

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class OpenSearchClient:
    def __init__(self,*args,host: str = "localhost", port: int= 9200, auth: str = None,verify_certs:bool = True, **kwargs):
        super().__init__(*args,**kwargs)
        self.host = host
        self.port = port
        self.auth = auth
        self.client: Any = None
        self.verify_certs: bool = verify_certs

    def connect(self):
        try:
            conn = sync_init_opensearch()
            if conn is None:
                print("Configuration not ready.")
                return None
            if not self.client:
                self.host = conn.get('host', 'localhost')
                self.port = conn.get('port', 9200)
                username = conn.get('username', 'admin')
                password = conn.get('password', '')
                self.auth = (username, password)
                try:
                    print(f"Setup connection to OpenSearch")
                    self.client = OpenSearch(
                        hosts=[{'host': self.host, 'port': self.port}],
                        http_auth=self.auth,
                        use_ssl=True,
                        verify_certs=self.verify_certs,
                    )
                except Exception as e:
                    print(f"Setup error to OpenSearch: {e}")
            return self.client
        except Exception as e:
            print(f"Connection error to OpenSearch: {e}")
            return None

    def get_client(self) -> Optional[OpenSearch]:
        """
        Get the OpenSearch client connection

        Returns:
            OpenSearch: The OpenSearch client connection
        """
        print("Start connection")
        if not self.client:
            self.connect()
        return self.client

    def close(self):
        if self.client:
            self.client.close()

class OpenSearchSink(BatchingSink):
    def __init__(self, *args,index_name: str="demo_index", verify_certs: bool = True, buffer:list=[],batch_size:int=1000, **kwargs):
        super().__init__(*args,**kwargs)
        self.batch_size: int = batch_size
        self.buffer: Optional[list] = buffer
        self.index_name: str = index_name
        self.client: Any = None
        self.verify_certs = verify_certs
        self.setup()
    
    def get_index_name(self):
        return self.index_name
    
    def set_index_name(self, index_name: str):
        self.index_name = index_name
        return self.index_name

    def get_info(self):
        return self.client.info()
    
    def check_index_exists(self, index_name: str):
        return self.client.indices.exists(index=index_name)
    def refresh_index(self, index_name: str):
        if self.check_index_exists(index_name=index_name):
            return self.client.indices.refresh(index=index_name)
        return None
    
    def create_index(self, index_name: str, index_body: Any):
        if not self.check_index_exists(index_name=index_name):
            return self.client.indices.create(
                index_name, 
                body=index_body
            )
        return None
    def delete_index(self, index_name: str):
        if self.check_index_exists(index_name=index_name):
            return self.client.indices.delete(index=index_name)
        return None
    def delete_docs(self, index_name: str, data: Any):
        if self.check_index_exists(index_name=index_name):
            return [self.client.delete(
                        index = index_name,
                        id = i
                    ) for i in data]
        return None 
    def search_index(self, index_name: str, query: Any):
        if self.check_index_exists(index_name=index_name):
            return self.client.search(
                body = query,
                index = index_name
            )
        return []
    def post_bulk(self, data: Union[Iterable[Any], AsyncIterable[Any]], chunk_size: int =500, key: str ="id"):
        if isinstance(data, Iterable):
            data = self.generate_index_data(index_name=self.index_name, data=data, key=key)
        succeeded = []
        failed = []
        try:
            for success,item in helpers.parallel_bulk(
                client= self.client, 
                actions=data, 
                chunk_size=chunk_size,
                raise_on_exception=False,
                raise_on_error=False
            ):
                if success:
                    succeeded.append(item)
                else:
                    failed.append(item)
        except Exception as e:
            print(f"An error occurred while writing to OpenSearch: {e}")
        return {
            "succeeded": succeeded,
            "failed": failed
        }

    def generate_index_data(self,index_name: str, data: Union[Iterable[Any], AsyncIterable[Any]], key: str = "id"):
        for item in data:
            yield {"_index": index_name, "_id": item[key], **item}

    def setup(self):
        if not self.client:
            logger.info(f"X1")
            try:
                conn = OpenSearchClient(
                    verify_certs= self.verify_certs
                )
                self.client = conn.connect()
            except Exception as e :
                print(f"Error:{e}")
            print(f"X2")
            if not self.client:
                raise ValueError("OpenSearch client connection is null")
        
        print(f"Connected to Opensearch")
        return
         
    def write(self, batch: SinkBatch):
        """
        Write a batch of messages to the database

        :param batch: The batch of messages
        :type batch: SinkBatch
        """
        try:
            
            for write_batch in batch.iter_chunks(n=self.batch_size):
                values = []
                min_timestamp = sys.maxsize
                max_timestamp = -1
                for item in write_batch:
                    print(f"VVV:::{item.value}")
                    value = item.value
                    if 'timestamp' not in value:
                        value['timestamp'] = pendulum.now('UTC').to_iso8601_string()
                    else:
                        pass
                    ts = item.timestamp
                    values.append(value)
                    min_timestamp = min(ts, min_timestamp)
                    max_timestamp = max(ts, max_timestamp)

                _start = time.monotonic()
                self.post_bulk(data=values)
                elapsed = round(time.monotonic() - _start, 2)
            
        finally:
            print(f"Closing connection after streaming to database")