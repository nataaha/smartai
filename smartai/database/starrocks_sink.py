import polars as df
from quixstreams.sinks.base import BatchingSink, SinkBatch

class StarRocksSink(BatchingSink):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)  
    
    def write(self, batch: SinkBatch):
        df.write_database(
        table_name="target_table",
        connection="postgresql://user:pass@server:port/database",
        engine="adbc",
        engine_options={"temporary": True},
    )  