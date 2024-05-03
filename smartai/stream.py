# run this program on each RPi to send a labelled image stream
import socket
import time
from video.VideoStream import VideoStream
from video.ImageZmq import ImageSender

sender = ImageSender(connect_to='tcp://192.168.223.128:5555')

rpi_name = socket.gethostname() # send RPi hostname with each image
picam = VideoStream(usePiCamera=False).start()
time.sleep(2.0)  # allow camera sensor to warm up
while True:  # send images as stream until Ctrl-C
    image = picam.read()
    print("I:",image)
    sender.send_image(rpi_name, image)