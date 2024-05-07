import yaml
with open('/opt/smartai/config.ini', 'r') as file:
    configuration = yaml.safe_load(file)
    
bootstrapServers="localhost:9092"
if configuration["servers"] is not None:
    bootstrapServers = configuration["servers"]  
     
config = {
    'bootstrap.servers': bootstrapServers,
    'enable.idempotence': True,
    'acks': 'all',
    'retries': 100,
    'max.in.flight.requests.per.connection': 5,
    'compression.type': 'snappy',
    'linger.ms': 5,
    'batch.num.messages': 32
}