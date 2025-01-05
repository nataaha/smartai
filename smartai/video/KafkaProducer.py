from dataclasses import dataclass
import time
import sys
import socket
import logging
import cv2
import io
from glob import glob
import concurrent.futures
from .KafkaConfig import config as producerConfig, KafkaProducerConfig, KafkaConsumerConfig
from confluent_kafka import Producer, Consumer, KafkaException, KafkaError
from threading import Condition
from pydantic import BaseModel

#from picamera2 import Picamera2
#from picamera2.encoders import H264Encoder,MJPEGEncoder
#from picamera2.outputs import FfmpegOutput, CircularOutput, Output, FileOutput
#from dataclasses import dataclass


# logging.warning('This will get logged to a file')
logging.basicConfig(level=logging.INFO, format='%(name)s - %(levelname)s - %(message)s')
    
def getIpAddress():
    return socket.gethostbyname(socket.gethostname())

def serializeImg(img):
    _, imgBufferArray = cv2.imencode(".jpg", img)
    imgBytes = imgBufferArray.tobytes()
    return imgBytes

def signal_handler(sig, frame, cam):
    print('Received CTRL+C, exiting...')
    cam.stop_encoder()
    cam.stop()
    sys.exit(0)

    
def deliveryReport(err, msg):
    if err:
        logging.error("Failed to deliver message: {0}: {1}"
              .format(msg.value(), err.str()))
    else:
        logging.info(f"msg produced. \n"
                    f"Topic: {msg.topic()} \n" +
                    f"Partition: {msg.partition()} \n" +
                    f"Offset: {msg.offset()} \n" +
                    f"Timestamp: {msg.timestamp()} \n")
"""class StreamSocketOutput(FileOutput):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("0.0.0.0", 10001))
        stream = sock.makefile("wb")
        FileOutput(stream)"""
        
class StreamingOutput(io.BufferedIOBase):
    def __init__(self):
        self.frame = None
        self.condition = Condition()

    def write(self, buf):
        with self.condition:
            self.frame = buf
            self.condition.notify_all()
            
class streamVideoProducer(Producer):
    config: KafkaProducerConfig
    def __post_init__(self):        
        producerConfig = {k: v for k, v in self.config.items() if v is not None}
        super().__init__(producerConfig)
        
    def produceStream(self,frameBytes=None,topic="multi-video-stream"):
        self.produce(
            topic=topic, 
            value=frameBytes,
            on_delivery=deliveryReport,
        )
        self.poll(0)
        self.flush()
class streamVideoConsumer(Consumer):
    config: KafkaConsumerConfig
    def __post_init__(self):    
        consumerConfig =  {k: v for k, v in self.config.items() if v is not None}
        super().__init__(consumerConfig)
        
    def consumeStream(self,topic="multi-video-stream"):
        self.subscribe([topic])
        try:
            while True:
                msg = self.poll(timeout=1.0)
                if msg is None:
                    print("Waiting...")
                elif msg.error():
                    if msg.error().code() == KafkaError._PARTITION_EOF:
                        continue
                    else:
                        raise KafkaException(msg.error())
                else:
                    pass
                yield msg.value()
                #self.commit()
        except:
            pass
        finally:
            self.close()
                                        
#@dataclass
class ProducerThread(Producer):
    def __init__(self, config):
        self.producer = Producer(config)
        self.video = None
        self.buffer = io.BytesIO()
        self.frameBuffer = None
    def createFrame(self, videoSource=0):
        if videoSource == 1:
            from picamera2 import Picamera2
            from picamera2.encoders import H264Encoder,MJPEGEncoder
            from picamera2.outputs import FfmpegOutput, CircularOutput, Output, FileOutput
            """picam2 = Picamera2()
            video_config = picam2.create_video_configuration()
            picam2.configure(video_config)
            encoder = H264Encoder(repeat=True)
            streamOutput = FfmpegOutput("-f mpegts udp://"+ getIpAddress() +":10500")
            out2 = StreamingOutput()
            picam2.start_recording(MJPEGEncoder(), FileOutput(out2))"""
            out2=None
            #encoder.output = [ CircularOutput(out2),output, streamOutput]
            #encoder.output = CircularOutput(out2)
            #picam2.encoders = encoder
            #picam2.start_encoder()
            #picam2.start()
            #picam2.start_recording(encoder, FileOutput(out2))
            #output.fileoutput = "stream.h264"
            #output.start()
            with out2.condition:
                out2.condition.wait()
                frame = out2.frame
                self.frameBuffer = frame
                print("type:",type(frame))
                #frame_no += 1
        """
            signal.signal(signal.SIGINT, signal_handler)
            signal.signal(signal.SIGTERM, signal_handler)
            signal.pause()

        """
        return self.frameBuffer
    
    def publishFrame(self,source=0):
        frame = self.createFrame(source)
        frameBytes = serializeImg(frame)
        self.producer.produce(
            topic="multi-video-stream", 
            value=frameBytes,
            #value = self.frameBuffer,
            on_delivery=deliveryReport,
            #timestamp=frame_no,
            headers={
                #"video_name": str.encode(video_name)
            }
        )
        self.producer.poll(0)
        time.sleep(0.1)
         
    def start(self, vid_paths):
        
        # runs until the processes in all the threads are finished
        with concurrent.futures.ThreadPoolExecutor() as executor:
            executor.map(self.publishFrame, [vid_paths])
            
        self.producer.flush() # push all the remaining messages in the queue
        print("Finished...")

if __name__ == "__main__":
    video_dir = "videos/"
    video_paths = glob(video_dir + "*.webm") # change extension here accordingly

    producer_thread = ProducerThread(producerConfig)
    #producer_thread.start(video_paths)
    producer_thread.start(1)
    


