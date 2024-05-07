import time
import sys
import os
import logging
import cv2
from glob import glob
import concurrent.futures
from KafkaConfig import config as producerConfig
from confluent_kafka import Producer

from picamera2 import Picamera2
from picamera2.encoders import H264Encoder
from picamera2.outputs import FfmpegOutput, CircularOutput
#from dataclasses import dataclass


# logging.warning('This will get logged to a file')
logging.basicConfig(level=logging.INFO, format='%(name)s - %(levelname)s - %(message)s')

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
    
#@dataclass
class ProducerThread:
    def __init__(self, config):
        self.producer = Producer(config)
        self.video = cv2.VideoCapture(0)
    def publishFrame(self, videoSource=0):
        
        if videoSource == 1:
            size: any = (640, 480)
            bitrate: int = 1000000
            lsize = (320, 240)
            picam2 = Picamera2()
            video_config = picam2.create_video_configuration(main={"size": (1296, 972), "format": "YUV420"})
            picam2.configure(video_config)
            picam2.start_preview()
            encoder = H264Encoder(repeat=True)
            #output = FfmpegOutput("-f hls -hls_time 4 -hls_list_size 5 -hls_flags delete_segments -hls_allow_cache 0 stream.m3u8",audio=True)
            circ = CircularOutput()
            encoder.output = [circ]
            picam2.encoders = encoder
            picam2.start()
            picam2.start_encoder()
            
            print("resultx:")
            #print("resultx:",x.isOpened())
            #picam2.stop()
            #picam2.stop_encoder()
            self.video = cv2.VideoCapture(filename="stream.m3u8")
        while self.video.isOpened():
            result, frame = self.video.read()
            print("result:",result,"frame:",frame)
            if not result:
                break
            frameBytes = serializeImg(frame)
            self.producer.produce(
                topic="multi-video-stream", 
                value=frameBytes, 
                on_delivery=deliveryReport,
                timestamp=frame_no,
                headers={
                    #"video_name": str.encode(video_name)
                }
            )
            self.producer.poll(0)
            time.sleep(0.1)
            frame_no += 1
        self.video.release()
        return
        
    def start(self, vid_paths):
        
        # runs until the processes in all the threads are finished
        """with concurrent.futures.ThreadPoolExecutor() as executor:
            #executor.map(self.publishFrame, [vid_paths])
            executor.submit(self.publishFrame, vid_paths)
        """
        captureVideo()

        #self.producer.flush() # push all the remaining messages in the queue
        print("Finished...")

if __name__ == "__main__":
    video_dir = "videos/"
    video_paths = glob(video_dir + "*.webm") # change extension here accordingly

    producer_thread = ProducerThread(producerConfig)
    #producer_thread.start(video_paths)
    producer_thread.start(1)
    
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
                    

