import time
import sys
import os
import json
import socket
import logging
import cv2
import io
from glob import glob
import concurrent.futures
from KafkaConfig import config as producerConfig
from confluent_kafka import Producer
import numpy as np

from picamera2 import Picamera2
from picamera2.encoders import H264Encoder
from picamera2.outputs import FfmpegOutput, CircularOutput, Output
#from dataclasses import dataclass


# logging.warning('This will get logged to a file')
logging.basicConfig(level=logging.INFO, format='%(name)s - %(levelname)s - %(message)s')

def getIpAddress():
    return socket.gethostbyname(socket.gethostname())

def serializeImg(img):
    _, imgBufferArray = cv2.imencode(".jpg", img)
    imgBytes = imgBufferArray.tobytes()
    return imgBytes

def captureVideo():
    lsize = (320, 240)
    picam2 = Picamera2()
    video_config = picam2.create_video_configuration(main={"size": (1280, 720), "format": "RGB888"},
                                                    lores={"size": lsize, "format": "YUV420"})
    picam2.configure(video_config)
    picam2.start_preview()
    encoder = H264Encoder(1000000, repeat=True)
    circ = CircularOutput()
    encoder.output = [circ]
    picam2.encoders = encoder
    picam2.start()
    picam2.start_encoder()
    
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
class FrameStreamOutput(CircularOutput):
    """
    Usage:
        c = Picamera()
        e = Encoder()
        o = DummyOutput()
        c.start_encoder(
            encoder=e,
            output=o,
            name="lores"
        )
    """
    def outputframe(self, frame, keyframe=True, timestamp=None):
        print(f"Got frame: {frame}")
                                
#@dataclass
class ProducerThread:
    def __init__(self, config):
        self.producer = Producer(config)
        self.video = None
        self.buffer = io.BytesIO()
    def publishFrame(self, videoSource=0):
        if videoSource == 1:
            picam2 = Picamera2()
            video_config = picam2.create_video_configuration()
            picam2.configure(video_config)
            encoder = H264Encoder(repeat=True)
            streamOutput = FfmpegOutput("-f mpegts udp://"+ getIpAddress() +":10500")
            output = CircularOutput(self.buffer)
            encoder.output = [output, streamOutput]
            picam2.encoders = encoder
            picam2.start_encoder()
            picam2.start()
            #output.fileoutput = "stream.h264"
            #output.start()
            time.sleep(10)
            print("frame:",self.buffer.getvalue())
            #self.video = cv2.VideoCapture(output.fileoutput)
        while True:
            #result, frame = self.video.read()
            #print("result:",result,"frame:",frame)
            #if not result:
            #    break
            frame = self.buffer.read()
            frameBytes = serializeImg(frame)
            print("Test")
            self.producer.produce(
                topic="multi-video-stream", 
                value=frameBytes,
                #value="Test", 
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
    


