import logging
from deepface import DeepFace
import io
import time

from fastapi import Response
from fastapi.responses import StreamingResponse
from picamera2 import Picamera2
from picamera2.encoders import H264Encoder, MJPEGEncoder
from picamera2.outputs import FfmpegOutput, FileOutput
from ultralytics import YOLO
import torch

from smartai.video.KafkaProducer import StreamingOutput

def streamFeed():
    model = YOLO('yolov8n.pt')
    source ="https://www.youtube.com/watch?v=J-LX5ArMP74&t=27s&pp=ygUFZGhpczI%3D"
    # source = "rtsp://localhost/video.mp4"
    #source = "path/to/list.streams"
    detection = model(source,stream=True)
    #trackers = model.track(source,show=True)
    for i in detection:
        print("Det:",i)
    #print("track:",trackers)
    return {
      #  "detection": detection.tojson(),
      #  "trackers": trackers.tojson()
    }
def represent(img_path, model_name, detector_backend, enforce_detection, align):
    result = {}
    embedding_objs = DeepFace.represent(
        img_path=img_path,
        model_name=model_name,
        detector_backend=detector_backend,
        enforce_detection=enforce_detection,
        align=align,
    )
    result["results"] = embedding_objs
    return result


def verify(
    img1_path, img2_path, model_name, detector_backend, distance_metric, enforce_detection, align
):
    obj = DeepFace.verify(
        img1_path=img1_path,
        img2_path=img2_path,
        model_name=model_name,
        detector_backend=detector_backend,
        distance_metric=distance_metric,
        align=align,
        enforce_detection=enforce_detection,
    )
    return obj


def analyze(img_path, actions, detector_backend, enforce_detection, align):
    result = {}
    demographies = DeepFace.analyze(
        img_path=img_path,
        actions=actions,
        detector_backend=detector_backend,
        enforce_detection=enforce_detection,
        align=align,
    )
    result["results"] = demographies
    return result

def generate_frames():
    picam2 = Picamera2()
    #picam2.configure(picam2.create_preview_configuration())
    picam2.start()

    time.sleep(1)
    data = io.BytesIO()
    picam2.capture_file(data, format='jpeg')
    frame = data.getbuffer().tobytes()
    print(data.getbuffer().nbytes)
    picam2.stop()
    yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
    
def generate_frames_feed():
    picam2 = Picamera2()
    video_config = picam2.create_video_configuration()
    picam2.configure(video_config)
    output = StreamingOutput()
    picam2.start_recording(MJPEGEncoder(), FileOutput(output))
    try:
        while True:
            with output.condition:
                output.condition.wait()
                frame = output.frame
                model = YOLO('yolov8n.pt')
                detection = model(frame,stream=True)
                trackers = model.track(frame,show=True)
                yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
    except Exception as e:
        logging.warning('Removed streaming client: %s',str(e))
      
def startStreaming():
    size: any = (640, 480)
    bitrate: int = 1000000
    picam2 = Picamera2()
    video_config = picam2.video_configuration({"size": size })
    picam2.configure(video_config)
    encoder = H264Encoder(bitrate=bitrate, repeat=True, iperiod=15)
    output = FfmpegOutput("-f hls -hls_time 4 -hls_list_size 5 -hls_flags delete_segments -hls_allow_cache 0 stream.m3u8")
    picam2.start_recording(encoder, output)  

def VideoFeed():
    return StreamingResponse(generate_frames_feed(), media_type='multipart/x-mixed-replace; boundary=frame')