import time
import sys
import os
import json
import socket
import logging
import cv2
import io
from PIL import Image
from glob import glob
import concurrent.futures
from KafkaConfig import config as producerConfig
from confluent_kafka import Producer
import numpy as np
from threading import Condition

from picamera2 import Picamera2
from picamera2.encoders import H264Encoder,MJPEGEncoder
from picamera2.outputs import FfmpegOutput, CircularOutput, Output, FileOutput
#from dataclasses import dataclass
import signal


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
class StreamSocketOutput(FileOutput):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("0.0.0.0", 10001))
        stream = sock.makefile("wb")
        FileOutput(stream)
        
class StreamingOutput(io.BufferedIOBase):
    def __init__(self):
        self.frame = None
        self.condition = Condition()

    def write(self, buf):
        with self.condition:
            self.frame = buf
            self.condition.notify_all()                                
#@dataclass
class ProducerThread:
    def __init__(self, config):
        self.producer = Producer(config)
        self.video = None
        self.buffer = io.BytesIO()
        self.frameBuffer = None
    def publishFrame(self, videoSource=0):
        if videoSource == 1:
            picam2 = Picamera2()
            video_config = picam2.create_video_configuration()
            picam2.configure(video_config)
            encoder = H264Encoder(repeat=True)
            streamOutput = FfmpegOutput("-f mpegts udp://"+ getIpAddress() +":10500")
            output = FileOutput(self.buffer)
            out2 = StreamingOutput()
            #picam2.start_recording(MJPEGEncoder(), FileOutput(out2))
            #encoder.output = [ CircularOutput(out2),output, streamOutput]
            encoder.output = CircularOutput(out2)
            picam2.encoders = encoder
            picam2.start_encoder()
            picam2.start()
            #picam2.start_recording(encoder, CircularOutput(out2))
            #output.fileoutput = "stream.h264"
            #output.start()
            #self.video = cv2.VideoCapture(output.fileoutput)
            print("1:",picam2.streams)
            for i in picam2.streams:
                print( type(i))
        while True:
            #result, frame = self.video.read()
            #print("result:",result,"frame:",frame)
            #if not result:
            #    break
            with out2.condition:
                out2.condition.wait()
                frame = out2.frame
                self.frameBuffer = frame
            self.buffer.seek(0)
            #array = np.asarray(bytearray(self.frameBuffer), dtype=np.uint8)
            #print("Array:",array)
            #frame = cv2.imdecode(array)
            print("X1",type(self.frameBuffer))
            i = picam2.helpers.make_image(self.frameBuffer)
            print("JJ:")
            picam2.helpers.save('ppp')
            # Load image from BytesIO
            im = Image.open(io.BytesIO(self.frameBuffer))
            im.save('test88')
            #frameBytes = serializeImg(self.frameBuffer)
            #print("Test",frameBytes)
            self.producer.produce(
                topic="multi-video-stream", 
                #value=frameBytes,
                value = self.frameBuffer,
                on_delivery=deliveryReport,
                timestamp=frame_no,
                headers={
                    #"video_name": str.encode(video_name)
                }
            )
            self.producer.poll(0)
            time.sleep(0.1)
            frame_no += 1
        #self.video.release()
        """
            signal.signal(signal.SIGINT, signal_handler)
            signal.signal(signal.SIGTERM, signal_handler)
            signal.pause()

        """
        return
        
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
    


