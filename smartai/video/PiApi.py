from pydantic import BaseModel

class PiApi(BaseModel):
    from picamera2 import Picamera2
    from picamera2.encoders import H264Encoder, MJPEGEncoder
    from picamera2.outputs import FfmpegOutput, FileOutput
    def generate_frames(self):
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
        
    def generate_frames_feed(self):
        picam2 = Picamera2()
        video_config = picam2.create_video_configuration()
        picam2.configure(video_config)
        output = StreamingOutput()
        picam2.start_recording(MJPEGEncoder(), FileOutput(output))
        output=None
        try:
            while True:
                with output.condition:
                    output.condition.wait()
                    frame = output.frame
                    binary_image = frame.getbuffer().tobytes()
                    input_image = Image.open(io.BytesIO(binary_image)).convert("RGB")
                    ## Model and predict here per frame
                    trackedFrame = trackedFrame(frame)
                    ret, buffer = cv2.imencode('.jpeg', trackedFrame)
                    if not ret:
                        break
                    frame = buffer.tobytes()
                    yield (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
        except Exception as e:
            logging.warning('Removed streaming client: %s',str(e))
        
    def startStreaming(self):
        size: any = (640, 480)
        bitrate: int = 1000000
        picam2 = Picamera2()
        video_config = picam2.video_configuration({"size": size })
        picam2.configure(video_config)
        encoder = H264Encoder(bitrate=bitrate, repeat=True, iperiod=15)
        output = FfmpegOutput("-f hls -hls_time 4 -hls_list_size 5 -hls_flags delete_segments -hls_allow_cache 0 stream.m3u8")
        picam2.start_recording(encoder, output)