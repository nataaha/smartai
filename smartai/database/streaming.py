import contextlib

from typing import Any, Optional, Union
import logging

from quixstreams.kafka import ConnectionConfig
from quixstreams import Application





logging.basicConfig(level=logging.WARN)
logger = logging.getLogger(__name__)


# Define the consumer application and settings
class StreamingTaskApp(Application):    
    def __init__(self, *args, kafka_brokers: Optional[Union[str, ConnectionConfig]]= "localhost:9092",**kwargs):
        super().__init__(*args, **kwargs)
        self.kafka_brokers = kafka_brokers 
        if kafka_brokers:
            self.broker_address = kafka_brokers

    def set_topic(self,topic="demo",**kwargs):
        try:
            return self.topic(topic, **kwargs)
        except Exception as e:
            print(f"Failed to set topic: {e}")
    
    def df_run(self):
        """
        Start processing data from Kafka using provided `StreamingDataFrame`

        Once started, it can be safely terminated with a `SIGTERM` signal
        (like Kubernetes does) or a typical `KeyboardInterrupt` (`Ctrl+C`).


        Example Snippet:

        ```python
        from quixstreams import Application

        # Set up an `app = Application` and  `sdf = StreamingDataFrame`;
        # add some operations to `sdf` and then run everything.

        app = Application(broker_address='localhost:9092', consumer_group='group')
        topic = app.topic('test-topic')
        df = app.dataframe(topic)
        df.apply(lambda value, context: print('New message', value)

        app.df_run()
        ```
        """
        self._df_run()
    def _df_run(self):

        self._setup_signal_handlers()

        logger.info(
            f"Starting the Application with the config: "
            f'broker_address="{self._config.broker_address}" '
            f'consumer_group="{self._config.consumer_group}" '
            f'auto_offset_reset="{self._config.auto_offset_reset}" '
            f"commit_interval={self._config.commit_interval}s "
            f"commit_every={self._config.commit_every} "
            f'processing_guarantee="{self._config.processing_guarantee}"'
        )
        if self.is_quix_app:
            self._quix_runtime_init()
        # Fix HERE because validation fails
        #self.setup_topics()

        exit_stack = contextlib.ExitStack()
        exit_stack.enter_context(self._processing_context)
        exit_stack.enter_context(self._state_manager)
        exit_stack.enter_context(self._consumer)
        exit_stack.enter_context(self._source_manager)
        exit_stack.push(self._exception_handler)
        with exit_stack:
            # Subscribe to topics in Kafka and start polling
            if self._dataframe_registry.consumer_topics:
                self._run_dataframe()
            else:
                self._run_sources()

def ingest_vectors(row:Any):   
    print(f"row::::",row) 
    return row


def message(msg):
    return f'{msg.get("key")}_{msg.get("date")}',msg.get("value")

def input_source(msg,client=None,stream=True):
    yield msg      




    