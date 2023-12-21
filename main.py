# download dataset
from torchvision.datasets import LFWPeople
import os
import glob
import shutil
import random
import random
from deepface import DeepFace
import numpy as np
import matplotlib.pyplot as plt
from mpl_toolkits.axes_grid1 import ImageGrid
from PIL import Image, ImageDraw, ImageFont

font = ImageFont.truetype('/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf', 24)


def txt_analyze(d): # create an image with the analysis results
    image = Image.new('RGB', (250, 100), 'white')
    draw = ImageDraw.Draw(image)
    draw.text((30, 5), f"{d['dominant_gender'].lower()}, {d['age']}", font=font, fill='blue')
    draw.text((30, 35), d['dominant_emotion'], font=font, fill='blue')
    draw.text((30, 65), d['dominant_race'], font=font, fill='blue')
    return np.array(image)
  
dataset = LFWPeople(root='./', download=True)
# randomly copy about 20% of all pic files to image folder, for use by Deepface

os.makedirs('./images/', exist_ok=True)
for img in glob.glob('./lfw-py/lfw_funneled/*/*jpg', recursive=True):
  if random.uniform(0,1) < 0.2:
    shutil.copy(img, './images/')
print('done copying')

imgfiles = glob.glob('./images/*jpg')
print(f'found {len(imgfiles)} images')


# find most-similar images
while True:
  print('selecting random image and finding 3 most-similar ones')
  img_path = random.choice(imgfiles)
  dfs = DeepFace.find(img_path=img_path,
                      db_path='./images/',
                      model_name='Facenet',
                      distance_metric="cosine",
                      enforce_detection=False,
                      silent=False)
  if len(dfs[0]['identity'].index) >= 3:
    break # once we have enough similar pics we're good to go


panel = [plt.imread(img_path)]

for i in range(3):
  imgfile = dfs[0]['identity'][i]
  objs = DeepFace.analyze(img_path=imgfile, enforce_detection=False, silent=True)
  panel += [np.vstack((plt.imread(imgfile), txt_analyze(objs[0])))]
  verified = DeepFace.verify(img1_path=imgfile,img2_path=imgfile)
  print(f'Verified { verified}')


fig = plt.figure(figsize=(10., 10.))
grid = ImageGrid(fig, 111, nrows_ncols=(1, 4), axes_pad=0.1)
for ax, im in zip(grid, panel):
    ax.set_axis_off()
    ax.imshow(im)
plt.show()




