from typing import Any

from fastapi import Response

class CustomXMLResponse(Response):
    """Custom XML response
    @app.get("/", response_class=CustomXMLResponse)
        async def main():
            data = "<?xml version="1.0"?>
                <shampoo>
                <Header>
                    Apply shampoo here.
                </Header>
                <Body>
                    You'll have to use soap here.
                </Body>
                </shampoo>
                "
            return data
    
    """
    media_type = "application/xml"

    def render(self, content: Any) -> bytes:
        return content