from pydantic import BaseModel
from pymilvus.model.hybrid import BGEM3EmbeddingFunction


class DocumentEmbedding(BaseModel):
    model_name: str = 'BAAI/bge-m3'
    device: str = 'cpu'
    embed = BGEM3EmbeddingFunction(
        model_name= model_name, # Specify the model name
        device= device, # Specify the device to use, e.g., 'cpu' or 'cuda:0'
        use_fp16=False # Specify whether to use fp16. Set to `False` if `device` is `cpu`.
    )
    def encode_document(self, doc):
        docs_embeddings = self.embed.encode_documents(doc)
        return docs_embeddings
    def encode_query(self,query):
        query_embeddings = self.embed.encode_queries(query)
        return query_embeddings