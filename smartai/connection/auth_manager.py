from typing import Iterable
from fastapi import Request
from httpx import Auth
from pydantic import BaseModel

class BearerAuth(BaseModel, Auth):
    token: str

    def auth_flow(self, request: Request) -> Iterable[Request]:
        """
        Adds the token to the request headers and yields the modified request.

        Args:
            request: The incoming request.

        Yields:
            The request with the Authorization header set.
        """
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request