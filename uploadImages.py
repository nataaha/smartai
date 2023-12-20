# Import necessary libraries
from pymilvus import connections, Collection, FieldSchema, DataType, CollectionSchema
#import cv2
#import numpy as np
import picamera
import picamera.array
import os

dimension = 512
MILVUS_HOST = os.environ.get('MILVUS_HOST','localhost')
MILVUS_PORT = os.environ.get('MILVUS_PORT','19530')
MILVUS_STORE = os.environ.get('MILVUS_STORE','vectorStore')
# Connect to Milvus server
connections.connect(host=MILVUS_HOST, port=MILVUS_PORT)

# Define Milvus collection schema
collection_name = MILVUS_STORE
collection_param = {
    "fields": [
        FieldSchema(name="vector", dtype=DataType.FLOAT_VECTOR, dim=dimension)
    ],
    "segment_row_limit": 4096,
    "auto_id": False
}
collection = Collection(collection_name, collection_param)
  
def getBGRImageVectors():
    with picamera.PiCamera() as camera:
        with picamera.array.PiArrayOutput(camera) as output:
            camera.capture(output, 'bgr')
            print('Captured %dx%d image' % (
                    output.array.shape[1], output.array.shape[0]))
            return output
            
def extract_features(image_path):
    # Add your image processing code here to extract features (vectors) from the image
    # For example, you can use a pre-trained deep learning model or a feature extraction method
    # Return a numpy array representing the features
    # Example vectors (replace with your own vectors)
    # vectors = np.random.rand(10, dimension).astype(np.float32)
    vectors = getBGRImageVectors()
    return vectors.tolist()

# Upload images to Milvus
def upload_images(images_path_list):    
    for image_path in images_path_list:
        features = extract_features(image_path)
        if features is not None:
            collection.insert([features])

# Example usage
image_paths = ['/path/to/image1.jpg', '/path/to/image2.jpg']
upload_images(image_paths)

# Disconnect from Milvus server
connections.disconnect()
