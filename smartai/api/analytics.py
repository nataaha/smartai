# Import necessary libraries
import cv2
from deepface import DeepFace


def getFacialImage(collection=None,frame=None,searchParams=None):
    features = extractFeatures(imagePath=frame)
    result = collection.search(
        data=features, 
        anns_field="embedding", 
        param=searchParams, 
        limit=5, 
        consistency_level="Strong"
    )
    return True

def representFace(img_path=None, model_name='Facenet512', detector_backend='retinaface', enforce_detection=False ,align=True):
    result = None
    try:
        embedding_objs = DeepFace.represent(
            img_path=img_path,
            model_name=model_name,
            detector_backend=detector_backend,
            enforce_detection=enforce_detection,
            align=align,
            anti_spoofing=True
        )
        result["results"] = embedding_objs
        return result
    except:
        return None

def verifyFace(
    img1_path=None, img2_path=None, model_name="Facenet512", detector_backend='retinaface', distance_metric='cosine', enforce_detection=True, align=True
):
    try:
        obj = DeepFace.verify(
            img1_path=img1_path,
            img2_path=img2_path,
            model_name=model_name,
            detector_backend=detector_backend,
            distance_metric=distance_metric,
            align=align,
            enforce_detection=enforce_detection,
            anti_spoofing=True
        )
        return obj
    except:
        return None


def analyzeFace(img_path=None, actions=("emotion","age","gender","race"), detector_backend='retinaface', enforce_detection=True, align=True):
    result = None
    try:
        demographies = DeepFace.analyze(
            img_path=img_path,
            actions=actions,
            detector_backend=detector_backend,
            enforce_detection=enforce_detection,
            align=align,
            anti_spoofing=True
        )
        result["results"] = demographies
        return result
    except:
        return None

    
def extractFace(imagePath=None):
    try:
        return DeepFace.extract_faces(
            img_path = imagePath, 
            target_size = (224, 224), 
            detector_backend = 'retinaface',
            anti_spoofing=True
        )
    except:
        return None

            
def extractFeatures(imagePath=None):
    #face detection and alignment
    try:
        return DeepFace.represent(
            img_path=imagePath,
            detector_backend = 'retinaface',
            anti_spoofing=True
        )
    except:
        return None
    
def postEmbedding(client=None,embedding=None):
    if embedding is not None and client is not None:
        return client.create(data=embedding)
    else:
        print("No face detected")
        return None   
    
# Upload images to Milvus
def uploadImages(client=None,imagePathList=None):    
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
        return client.insert(data=features)
    else:
        print("No face detected")
        return None
