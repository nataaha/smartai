# Import necessary libraries
from pymilvus import connections, Collection, FieldSchema, DataType, CollectionSchema, utility
import cv2
import numpy as np
from picamera2 import Picamera2,Preview
import time
import os
from deepface import DeepFace

dimension = 2622
DROP_COLLECTION = False
MILVUS_HOST = os.environ.get('MILVUS_HOST','localhost')
MILVUS_PORT = os.environ.get('MILVUS_PORT','19530')
MILVUS_USER = os.environ.get('MILVUS_USER','user')
MILVUS_PASSWORD = os.environ.get('MILVUS_PASSWORD','')
MILVUS_STORE = os.environ.get('MILVUS_STORE','vectorStore')
MILVUS_API_KEY = os.environ.get('MILVUS_API_KEY',None)
# Connect to Milvus server
if MILVUS_API_KEY is not None:
    connections.connect("default",uri=MILVUS_HOST,token=MILVUS_API_KEY)
else:
    connections.connect("default",host=MILVUS_HOST, port=MILVUS_PORT,user=MILVUS_USER,password=MILVUS_PASSWORD)

# Define Milvus collection schema
collectionName = MILVUS_STORE
check_collection = utility.has_collection(collectionName)
if check_collection:
    collection = Collection(name=collectionName)
    if DROP_COLLECTION:
        utility.drop_collection(collection_name=collectionName)
else:
    collectionSchema = CollectionSchema(
        fields= [
            FieldSchema(name="uid", dtype=DataType.INT64, is_primary=True, description="customized primary id"),
            FieldSchema(name="vector", dtype=DataType.FLOAT_VECTOR, dim=dimension)
        ],
        segment_row_limit= 4096,
        auto_id= True,
        enable_dynamic_field=True
    )
    collection = Collection(name=collectionName, schema=collectionSchema)
    indexParams = {
        "index_type": "AUTOINDEX",
        "metric_type": "L2",
        "params": {}
    }
    collection.create_index(field_name="vector", index_params=indexParams)
collection.load()

def verifyImage(refImage=None,testImage=None):
  return DeepFace.verify(img1_path=refImage,img2_path=testImage)

def getBGRImageVectors():
    camera = Picamera2()
    #camera_config = camera.create_preview_configuration()
    #camera.configure(camera_config)
    #camera.start_preview(Preview.DRM)
    camera.start()
    time.sleep(2)
    output =  camera.capture_array("main")
   
    print('Captured image',output)
    camera.capture_file("face.jpg")
    return output
            
def extractFeatures(imagePath=None):
    # Add your image processing code here to extract features (vectors) from the image
    # For example, you can use a pre-trained deep learning model or a feature extraction method
    # Return a numpy array representing the features
    # Example vectors (replace with your own vectors)
    #vectors = np.random.rand(1, dimension).astype(np.float32)
    vectors = getBGRImageVectors()
    return DeepFace.represent(img_path="face.jpg",enforce_detection=False)

# Upload images to Milvus
def uploadImages(imagesPathList):    
    for imagePath in imagesPathList:
        features = extractFeatures(imagePath=imagePath)
        for embeddingObj in features:
            embedding = embeddingObj["embedding"]
            print(f"Function returned {len(embedding)} dimensional vector")
            if features is not None:
                collection.insert(data=[{'vector': embedding}])
                collection.flush()
        print('features:', features)

    return collection

# Example usage
imagePaths = ['/path/to/image1.jpg', '/path/to/image2.jpg']
uploadImages(imagePaths)

# Disconnect from Milvus server
connections.disconnect()
