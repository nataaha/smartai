from quixstreams.sources.base import Source
from typing import Any, Dict, List
from queue import Queue, Empty

class FastAPISource(Source):
    """
    A push-based Source fed externally (e.g. FastAPI route).
    Internally uses a queue as buffer.
    """

    def __init__(self,*args,**kwargs):
        super().__init__(*args, **kwargs)
        self._queue: Queue[Dict[str, Any]] = Queue()
        self._running = True

    def push(self, item: Dict[str, Any] | List[Dict[str,Any]]) -> None:
        """Called by FastAPI to inject data"""
        self._queue.put(item)

    def run(self):
        """Continuously yield records into Quix pipeline"""
        while self._running:
            try:
                item = self._queue.get(timeout=1)
                yield item
            except Empty:
                continue

    def stop(self):
        self._running = False