from jina import Client
from docarray import DocList, BaseDoc
from docarray.documents import ImageDoc
"""

Use text to generate an image, convert the image to vectors and search for the same vectors in a known database 
to retrieve an image based on the description e.g if someone describes a person and you need to identify their closest
match
"""

class Prompt(BaseDoc):
    text: str


prompt = Prompt(
    text='suggest an interesting image generation prompt for a mona lisa variant'
)

client = Client(port=12345)  # use port from output above
response = client.post(on='/', inputs=[prompt], return_type=DocList[ImageDoc])

response[0].display()