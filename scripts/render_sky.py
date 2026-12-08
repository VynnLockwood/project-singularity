"""Render the app's background: a ray-traced black hole with nebulae and stars.

Usage: python3 -I scripts/render_sky.py 2400 1500 frontend/app/singularity-sky.webp 1.5
       (width, height, output, supersampling). Needs numpy and Pillow.
Nebula shapes and star colours are ported from VynnLockwood/cosmic-webs.
"""
import sys, time
from pathlib import Path
import numpy as np
from PIL import Image, ImageFilter
sys.path.append(str(Path(__file__).resolve().parent))  # -I leaves the script folder off the path
import sky_core as core
OW,OH=int(sys.argv[1]),int(sys.argv[2]); SS=float(sys.argv[4]); W,H=int(OW*SS),int(OH*SS); F=np.float32
core.W,core.H=W,H
t=time.time()
img=np.concatenate([core.trace(y,min(y+100,H)) for y in range(0,H,100)])
def blur(a,r):
    small=Image.fromarray((np.clip(a,0,1)*255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(r))
    return np.asarray(small,F)/255
b=np.maximum(img-.55,0)
img=img+blur(b,W/320)*.6+blur(b,W/70)*.7
img=1-np.exp(-img*1.45)          # filmic roll-off
img=np.clip(img,0,1)**(1/1.25)
img+= (np.random.default_rng(1).random(img.shape[:2])[...,None]-.5)/255
Image.fromarray((np.clip(img,0,1)*255).astype(np.uint8)).resize((OW,OH),Image.LANCZOS).save(sys.argv[3],quality=82,method=6)
print(time.time()-t)
