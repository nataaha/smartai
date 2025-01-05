from docarray import BaseDoc
import numpy as np
import os

from docarray.typing import ImageUrl, ImageTensor, NdArray
from docarray.index import MilvusDocumentIndex
from pydantic import Field

MILVUS_HOST = os.environ.get('MILVUS_HOST','localhost')
MILVUS_PORT = os.environ.get('MILVUS_PORT','19530')
MILVUS_USER = os.environ.get('MILVUS_USER','user')
MILVUS_PASSWORD = os.environ.get('MILVUS_PASSWORD','')
MILVUS_STORE = os.environ.get('MILVUS_STORE','vectorStore')
MILVUS_API_KEY = os.environ.get('MILVUS_API_KEY',None)

class ImageDoc(BaseDoc):
    url: ImageUrl
    tensor: ImageTensor
    embedding: NdArray[128] =Field(is_embedding=True)
    

class SearchVector():
    def search(self,query=np.ones(128)):
        docIndex = MilvusDocumentIndex[ImageDoc]()    
        retrievedDocs = docIndex.find(query, limit=10)
        return retrievedDocs