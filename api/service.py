from deepface import DeepFace
import io
import time

from picamera2 import Picamera2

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
    capture_config = picam2.create_still_configuration()
    picam2.configure(picam2.create_preview_configuration())
    picam2.start()

    time.sleep(1)
    data = io.BytesIO()
    picam2.capture_file(data, format='jpeg')
    print(data.getbuffer().nbytes)

    time.sleep(1)
    data = io.BytesIO()
    picam2.switch_mode_and_capture_file(capture_config, data, format='jpeg')
    frame = data.getbuffer().nbytes
    print(data.getbuffer().nbytes)
    yield (b'--frame\r\n'
            b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')