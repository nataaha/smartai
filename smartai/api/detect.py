import sys
from typing import Any
from fastapi.responses import StreamingResponse
from ultralytics import YOLO
from ultralytics.utils.plotting import Annotator, colors
import cv2
import numpy as np
from smartai.api.analytics import postEmbedding, representFace
from smartai.database.streaming import kafka_stream_bytewax
from smartai.video.KafkaProducer import streamVideoProducer, streamVideoConsumer

from smartai.video.KafkaConfig import config as producerConfig, consumerConfig
import pendulum
from collections import defaultdict
import contextlib
import subprocess
import time

track_history = defaultdict(lambda: [])

#basemodel = YOLO(model='yolov8m-oiv7.pt',task='detect')
basemodel = YOLO(model='yolo11n.pt',task='detect')
#streamProducer = streamVideoProducer(producerConfig)
#streamConsumer = streamVideoConsumer(consumerConfig)


from tritonclient.http import InferenceServerClient

print("Connecting to Triton Inference Server")
# Wait for the Triton server to start
triton_client = InferenceServerClient(url="localhost:8110", verbose=True, ssl=False)

# Export the model
onnx_file = basemodel.export(format="onnx", dynamic=True, simplify=True)

from pathlib import Path

# Define paths
model_name = "yolo"
triton_repo_path = Path("~/tritonserver/model_repository").expanduser()
triton_model_path = triton_repo_path / model_name

# Create directories
(triton_model_path / "1").mkdir(parents=True, exist_ok=True)

# Move ONNX model to Triton Model path

Path(onnx_file).rename(triton_model_path / "1" / "model.onnx")

# Create config file
(triton_model_path / "config.pbtxt").touch()

# Wait until model is ready
for _ in range(10):
    with contextlib.suppress(Exception):
        assert triton_client.is_model_ready(model_name)
        break
    time.sleep(1)
# Load the Triton Server model
model = YOLO("http://localhost:8110/yolo", task="detect")

async def detect_feed(client=None):
    """
        Examples of sources
        source="https://youtu.be/LNwODJXcvt4"
        source = "rtsp://localhost/video.mp4"
        source = "path/to/list.streams"
        source = "http://192.168.1.72:5000/video"
    """
    from vidgear.gears import VideoGear
    
    source = "faces.mp4"
    stream_mode= False
    cap = cv2.VideoCapture(source)
    frame_pos = 0
    
    while True:
        """
        image = stream.read()
        # check for frame if Nonetype
        if image is None:
            break  
        """
        ret, image = cap.read()
        if not ret:
            break
                    
        annotator = Annotator(image, line_width=2)

        results = model.track(image, persist=False,verbose=False,classes=[261,264,268,381],data='data.yaml')

        if results[0].boxes.id is not None and results[0].masks is not None:
            masks = results[0].masks.xy
            track_ids = results[0].boxes.id.int().cpu().tolist()

            for mask, track_id in zip(masks, track_ids):
                color = colors(int(track_id), True)
                txt_color = annotator.get_txt_color(color)
                annotator.seg_bbox(mask=mask, mask_color=color, label=str(track_id), txt_color=txt_color)
        
        ret1, buffer = cv2.imencode('.jpg', image)
        if not ret1:
            break
        # Convert JPEG buffer to bytes
        frame = buffer.tobytes()
        
        yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
        
        detectedFace= representFace(img_path=image)
        if detectedFace is not None:
            embedding = detectedFace['results'] 
            sys.getsizeof(embedding)
            kafka_stream_bytewax({'key': frame_pos, 'date': pendulum.now().format('YYYY_MM_DD_HH_mm_ss') ,'value': embedding})
        #streamProducer.produceStream(frameBytes=frame)
        kafka_stream_bytewax({'key': frame_pos, 'date': pendulum.now().format('YYYY_MM_DD_HH_mm_ss') ,'value': frame})
        frame_pos = frame_pos + 1 
            
          
async def VideoFeed():
    return None
    #return StreamingResponse(streamConsumer.consumeStream(), media_type='multipart/x-mixed-replace; boundary=frame')