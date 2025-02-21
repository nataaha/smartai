import yaml

from smartai.utils.services import read_file, sync_read_file
    
async def init_config(path='/opt/smartai/config.ini'):
    contents = await read_file(path)
    data = yaml.safe_load(contents)
    return data


def sync_init_config(path='/opt/smartai/config.ini'):
    contents = sync_read_file(path)
    data = yaml.safe_load(contents)
    return data