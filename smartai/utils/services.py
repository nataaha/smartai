import aiofiles

async def read_file(path=None):
    async with aiofiles.open(path, 'r') as f:
        contents = await f.read()
        return contents
    
def sync_read_file(path: str =None):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()
