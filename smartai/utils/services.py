import aiofiles

async def read_file(path=None):
    async with aiofiles.open(path, 'r') as f:
        contents = await f.read()
        return contents
    
