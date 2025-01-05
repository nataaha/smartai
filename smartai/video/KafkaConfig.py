from typing import Optional
from pydantic import BaseModel, ConfigDict, Field
import yaml

with open('/opt/smartai/config.ini', 'r') as file:
    configuration = yaml.safe_load(file)

broker = configuration.get('broker')    
bootstrapServers= broker.get('servers') or "localhost:9092"
username = broker.get('username') or 'admin'
password = broker.get('password') or ''
     
config = {
    'bootstrap.servers': bootstrapServers,
    'enable.idempotence': True,
    'acks': 'all',
    'retries': 100,
    'max.in.flight.requests.per.connection': 5,
    'compression.type': 'snappy',
    'batch.num.messages': 32,
    #'security.protocol': 'SASL_PLAINTEXT',
    #'sasl.mechanism': 'SCRAM-SHA-256',
    #'sasl.jaas.config': f'org.apache.kafka.common.security.scram.ScramLoginModule required username={username} password={password}'
}
consumerConfig = {
    'bootstrap.servers': bootstrapServers,
    'group.id':'videostream',
    'enable.auto.commit': True,
    'auto.offset.reset': 'earliest'
}
class KafkaProducerConfig(BaseModel):
    model_config = ConfigDict(extra='allow')
    
    bootstrap_servers: str = Field(default="localhost:9092")
    security_protocol: Optional[str] = Field(default="PLAINTEXT")
    sasl_mechanism: Optional[str] = Field(default="PLAIN")
    sasl_username: Optional[str] = Field(default=None)
    sasl_password: Optional[str] = Field(default=None)
    
    
    
class KafkaConsumerConfig(BaseModel):
    model_config = ConfigDict(extra='allow')
    
    bootstrap_servers: str = Field(default="localhost:9092")
    group_id: str = Field(default="videostream")
    topic: str =Field(default='multi-video-stream')