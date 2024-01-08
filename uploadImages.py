# Import necessary libraries
from pymilvus import connections, Collection, FieldSchema, DataType, CollectionSchema, utility
import cv2
import numpy as np
#from picamera2 import Picamera2,Preview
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
            FieldSchema(name="uid", dtype=DataType.INT64, is_primary=True, description="vector identifier"),
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=dimension),
            FieldSchema(name="facial_area", dtype=DataType.JSON),
            FieldSchema(name="face_confidence", dtype=DataType.FLOAT)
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
    collection.create_index(field_name="embedding", index_params=indexParams)
collection.load()

def verifyFace(refImage=None,testImage=None):
    try:
        return DeepFace.verify(
            img1_path=refImage,
            img2_path=testImage,
            detector_backend='retinaface'
        )
    except:
        return None
    
def analyzeFace(refImage=None):
    try:
        return DeepFace.analyze(
            img_path=refImage,
            detector_backend='retinaface'
        )
    except:
        return None
    
def extractFace(imagePath=None):
    try:
        return DeepFace.extract_faces(
            img_path = imagePath, 
            target_size = (224, 224), 
            detector_backend = 'retinaface'
        )
    except:
        return None

def getBGRImageVectors():
    #camera = Picamera2()
    #camera.start()
    #time.sleep(2)
    ##output =  camera.capture_array("main")
    #camera.capture_file("face.jpg")
    #camera.stop()
    return None
            
def extractFeatures(imagePath=None):
    # Add your image processing code here to extract features (vectors) from the image
    # For example, you can use a pre-trained deep learning model or a feature extraction method
    # Return a numpy array representing the features
    # Example vectors (replace with your own vectors)
    #vectors = np.random.rand(1, dimension).astype(np.float32)

    #face detection and alignment
    try:
        return DeepFace.represent(
            img_path=imagePath,
            detector_backend = 'retinaface'
        )
    except:
        return None

# Upload images to Milvus
def uploadImages(imagePathList=None):    
    #for imagePath in imagesPathList:
    features = extractFeatures(imagePath=imagePathList)
    if features is not None:
        # draw rectangle to main image
        freezeImage = cv2.imread(imagePathList)
        if 'facial_area' in features[0]:
            facialArea = features[0]['facial_area']
            if 'x' in facialArea and 'y' in facialArea:
                x = facialArea['x']
                y = facialArea['y']
                w = facialArea['w']
                h = facialArea['h']
                
                cv2.rectangle(
                    freezeImage, (x, y), (x + w, y + h), (67, 67, 67), 1
                )
                cv2.imwrite('images/detected_face.jpg',freezeImage) 
                cv2.imshow('Face',freezeImage) 
        collection.insert(data=features)
        collection.flush()
    else:
        print("No face detected")
    return collection

# Example usage
imagePaths = "images/Benazir_Bhutto_0001.jpg"
getBGRImageVectors()
uploadImages(imagePaths)

# Disconnect from Milvus server
connections.disconnect("default")
