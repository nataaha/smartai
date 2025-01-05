import logging
import queue
import threading
import sys
from typing import Any
from fastapi.responses import StreamingResponse
#from picamera2 import Picamera2
#from picamera2.encoders import H264Encoder, MJPEGEncoder
#from picamera2.outputs import FfmpegOutput, FileOutput
from ultralytics import YOLO
import cv2, asyncio
import supervision as sv
import numpy as np
from smartai.api.analytics import postEmbedding, representFace
from smartai.database.streaming import kafka_stream_bytewax
from smartai.video.KafkaProducer import streamVideoProducer, streamVideoConsumer

from smartai.video.KafkaConfig import config as producerConfig, consumerConfig
from fastapi.concurrency import run_in_threadpool
import pendulum

"""
Check for expensive tasks
import concurrent.futures

loop = asyncio.get_running_loop()
with concurrent.futures.ProcessPoolExecutor() as pool:
    res = await loop.run_in_executor(pool, cpu_bound_task, contents)

"""
frameQueue = queue.Queue(maxsize=50)  # Queue to hold frames
exitFlag = threading.Event() 

ZONE_POLYGON = np.array([
    [0.1, 0.1],
    [0.9, 0.1],
    [0.9, 0.9],
    [0.1, 0.9],
    [0.1, 0.1]
])


#model = YOLO('yolov8n.pt')
#basemodel = YOLO('yolov11n.pt')
basemodel = YOLO(model='yolov8m-oiv7.pt',task='detect')
#basemodel.export(format="ncnn",half=False,simplify=True,nms=False)
#model = YOLO(model="yolov8m-oiv7_ncnn_model",task='detect',verbose=False)
"""basemodel.export(format="openvino",half=False, dynamic=True,batch=16,int8=True)
model = YOLO(model="yolov8m-oiv7_int8_openvino_model",task='detect',verbose=False)
"""

import contextlib
import subprocess
import time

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

"""
model = YOLO("yolov8m-oiv7.onnx")
print("model:",model)
"""
print("model:",model)

"""
# Load the YOLOv8 model
basemodel = YOLO("yolov8n.pt")
# Export the model to TensorRT format

basemodel.export(format="engine",device=0)  # creates 'yolov8n.engine'
# Convert onnx to tensorRT (.engine)
# trtexec --onnx=best.onnx --saveEngine=best.engine --workspace=3000
# Load the exported TensorRT model
model = YOLO("yolov8m-oiv7.engine")
"""

#model.to('cuda')
tracker = sv.ByteTrack()
box_annotator = sv.BoundingBoxAnnotator(thickness=2)
label_annotator = sv.LabelAnnotator(
    text_position=sv.Position.TOP_CENTER,
    text_thickness=2,
    text_scale=1
)

zone_polygon = (ZONE_POLYGON * np.array([1280, 720])).astype(int)

zone = sv.PolygonZone(polygon=zone_polygon)
zone_annotator = sv.PolygonZoneAnnotator(
    zone=zone,
    color=sv.Color.RED,
    text_color=sv.Color.WHITE,
    thickness=1,
    text_thickness=1,
    text_scale=1
)
streamProducer = streamVideoProducer(producerConfig)
streamConsumer = streamVideoConsumer(consumerConfig)

# Producer: Reads frames from the video and puts them into the queue
def frameProducer(stream):
    while exitFlag.is_set():
        frame = stream.read()
        if frame is None or frameQueue.full():
            continue
        frameQueue.put(frame)
    
async def frameConsumer():
    while not exitFlag.is_set():
        try:
            image = await asyncio.to_thread(frameQueue.get,timeout=1)  # Timeout to exit cleanly
            results = await trackFrame(image)
            objFrame= objTrack(results)
            ret, buffer = cv2.imencode('.jpg', objFrame)
            if not ret:
                continue
            # Convert JPEG buffer to bytes
            frame = buffer.tobytes()
            frameQueue.task_done()
            yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
        except queue.Empty:
            continue
        
async def trackFrame(frame,stream=True,persist=False):
    #results = model.track(frame,stream=stream, persist=persist,verbose=False,classes=[261,264,268,381])
    results = await run_in_threadpool(model,frame,{'stream':stream,'classes':[261,264,268]})
    return results

def processFrame(image=None,type='.jpg'):
    ret, buffer = cv2.imencode(type,image)
    if not ret:
        return
    frame = buffer.tobytes()
    return frame

def callback(frame: np.ndarray) -> Any:
    # result = model(frame,verbose=True,classes=[0,261,264,268,381])[0]
    results = model.track(frame,stream=True,verbose=False,classes=[0,261,264,268,381],data='data.yaml')
    for result in results:
        yield sv.Detections.from_ultralytics(result)
    
def objTrack(results,frame=None):
    try:
        #frame = result.orig_img
        #detections = sv.Detections.from_ultralytics(result)
        """slicer = sv.InferenceSlicer(
            slice_wh = (960, 960),
            callback=callback,
            overlap_filter_strategy=sv.OverlapFilter.NON_MAX_SUPPRESSION,
            thread_workers=2 # from 1 to 2
        )

        detections = slicer(frame)"""
        detections = callback(frame)
        selected_classes = [0,261,264,268]
        #detections = detections[np.isin(detections.class_id, selected_classes)]
        detections = detections[np.isin([class_id for class_id in detections], selected_classes)]
        detections = tracker.update_with_detections(detections)
       
        labels = [
            f"#{tracker_id} {model.names.get(class_id)} {confidence:0.2f}"
            for class_id, confidence, tracker_id
            in zip([class_id for class_id in detections], [confidence for confidence in detections], [tracker_id for tracker_id in detections])
        ]

        frame = box_annotator.annotate(
            scene=frame.copy(),
            detections=detections
            )
        frame = label_annotator.annotate(
            scene=frame.copy(),
            detections=detections,
            labels=labels
            )
    except TypeError as e:
        print(f"Error: {e}")
        #continue
             
    #mask = zone.trigger(detections=detections)
    #frame = zone_annotator.annotate(scene=frame)
    return frame

def on_predict_batch_end(predictor):
    """Callback function that handles operations at the end of a prediction batch."""
   # path, im0s, _ = predictor.batch
   # im0s = im0s if isinstance(im0s, list) else [im0s]
   # bs = [predictor.dataset.bs for _ in range(len(path))]
    predictor.results= objTrack(predictor.results)
    #predictor.results = zip(predictor.results[0].orig_img,predictor.results[0].names)  # results is List[batch_size]

async def streamFeed(client=None):
    """
        Examples of sources
        source="https://youtu.be/LNwODJXcvt4"
        source = "rtsp://localhost/video.mp4"
        source = "path/to/list.streams"
        source = "http://192.168.1.72:5000/video"
    """
    from vidgear.gears import VideoGear
    
    source = "faces.mp4"
    streamMode= False
    if 'https://' in source or 'http://' in source:
        streamMode = True
    stream = VideoGear(source=source, enablePiCamera=False, stream_mode = streamMode, logging=False,stabilize=True).start()
    stream_params = {
        "-input_framerate": stream.framerate, 
        "-livestream": True,
        "-audio": True
    }
    #streamer = StreamGear(output="hls_out.m3u8", format = "hls", **stream_params)
    # stream = cv2.VideoCapture(source)       


    
    #model.add_callback("on_predict_batch_end", on_predict_batch_end)
    frame_pos = 0
    try:
        while True:
            image = await asyncio.to_thread(stream.read)
            # check for frame if Nonetype
            if image is None:
                break 
            objFrame= await asyncio.to_thread(objTrack,None,image)
            ret, buffer = cv2.imencode('.jpg', objFrame)
            if not ret:
                break
            # Convert JPEG buffer to bytes
            frame = buffer.tobytes()
            
            yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
            
            detectedFace= await run_in_threadpool(representFace,{'img_path':objFrame})
            if detectedFace is not None:
                embedding = detectedFace['results'] 
                sys.getsizeof(embedding)
                await run_in_threadpool(postEmbedding,{'client':client,'embedding':embedding})
            await run_in_threadpool(streamProducer.produceStream,frame)
            kafka_stream_bytewax({'key': frame_pos, 'date': pendulum.now().format('YYYY_MM_DD_HH_mm_ss') ,'value': frame})
            frame_pos = frame_pos + 1 
            
            
    finally:
        stream.stop()
        #streamer.terminate()
          

def generate_frames():
    """picam2 = Picamera2()
    #picam2.configure(picam2.create_preview_configuration())
    picam2.start()

    time.sleep(1)
    data = io.BytesIO()
    picam2.capture_file(data, format='jpeg')
    frame = data.getbuffer().tobytes()
    print(data.getbuffer().nbytes)
    picam2.stop()
    yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')"""
    
def generate_frames_feed():
    """"picam2 = Picamera2()
    video_config = picam2.create_video_configuration()
    picam2.configure(video_config)
    output = StreamingOutput()
    picam2.start_recording(MJPEGEncoder(), FileOutput(output))"""
    output=None
    try:
        while True:
            with output.condition:
                output.condition.wait()
                frame = output.frame
                """binary_image = frame.getbuffer().tobytes()
                input_image = Image.open(io.BytesIO(binary_image)).convert("RGB")"""
                ## Model and predict here per frame
                trackedFrame = trackedFrame(frame)
                ret, buffer = cv2.imencode('.jpeg', trackedFrame)
                if not ret:
                    break
                frame = buffer.tobytes()
                yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
    except Exception as e:
        logging.warning('Removed streaming client: %s',str(e))
      
def startStreaming():
    size: any = (640, 480)
    bitrate: int = 1000000
    """picam2 = Picamera2()
    video_config = picam2.video_configuration({"size": size })
    picam2.configure(video_config)
    encoder = H264Encoder(bitrate=bitrate, repeat=True, iperiod=15)
    output = FfmpegOutput("-f hls -hls_time 4 -hls_list_size 5 -hls_flags delete_segments -hls_allow_cache 0 stream.m3u8")
    picam2.start_recording(encoder, output) """ 

async def VideoFeed():
    return StreamingResponse(streamConsumer.consumeStream(), media_type='multipart/x-mixed-replace; boundary=frame')