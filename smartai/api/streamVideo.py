from docarray import BaseDoc

class StreamVideo(BaseDoc):
    size: any = (640, 480)
    bitrate: int = 1000000
    
    def getStream(self):
        from picamera2.encoders import H264Encoder
        from picamera2.outputs import FfmpegOutput
        from picamera2 import Picamera2
        
        picam2 = Picamera2()
        video_config = picam2.video_configuration({"size": self.size })
        picam2.configure(video_config)
        encoder = H264Encoder(bitrate=self.bitrate, repeat=True, iperiod=15)
        output = FfmpegOutput("-f hls -hls_time 4 -hls_list_size 5 -hls_flags delete_segments -hls_allow_cache 0 stream.m3u8")
        picam2.start_recording(encoder, output)