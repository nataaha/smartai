from pydantic import BaseModel
from redis.cluster import RedisCluster
from smartai.utils.config import init_config
##redis = aioredis.from_url("redis://localhost", decode_responses=True)

class RedisConnection(BaseModel):
    host: str = 'localhost'
    port: str = '6379'
    password: str = None
    channel_name: str = None
    
    async def get_conn(self):
        config = await init_config()
        redis_conf = config.get('redis')
        if redis_conf is None:
            return None
        self.host = redis_conf.get('host')
        self.port = redis_conf.get('port')
        self.password = redis_conf.get('password')
        rc = RedisCluster(
            host=self.host, 
            port=self.port,
            
        )
        return rc