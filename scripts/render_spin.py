"""Bake what the browser needs to make the disk turn: `python3 -I scripts/render_spin.py`.

Writes to frontend/app/sky/: the sky without the disk (with its glow), two maps of where each pixel's
light meets the disk (cos and sin of the swirled angle, radius), the brightness of both meetings,
and the streak texture that the browser slides around. Needs numpy, Pillow and scipy.
"""
import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage
sys.path.append(str(Path(__file__).resolve().parent))
import sky_core as core

OW, OH, SS = 1440, 900, 2
F = np.float32
core.W, core.H = OW * SS, OH * SS
out = Path(__file__).resolve().parent.parent / "frontend" / "app" / "sky"
out.mkdir(exist_ok=True)

sky, hits, glow = [], [], []
for y in range(0, core.H, 100):
    h = min(y + 100, core.H) - y
    n = h * core.W
    rec = {"n": np.zeros(n, int), "d": np.zeros((n, 2, 4), F), "mean": np.zeros((n, 3), F)}
    sky.append(core.trace(y, y + h, rec))
    hits.append(rec["d"].reshape(h, core.W, 2, 4))
    glow.append(rec["mean"].reshape(h, core.W, 3))
sky, hits, glow = (np.concatenate(a) for a in (sky, hits, glow))

def down(a):
    return a.reshape(OH, SS, OW, SS, -1).mean((1, 3))

def save(a, name, **kw):
    Image.fromarray((np.clip(a, 0, 1) * 255 + .5).astype(np.uint8)).save(out / name, method=6, **kw)

def blur(a, r):
    return np.asarray(Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(r)), F) / 255

def tone(a):
    return np.clip(1 - np.exp(-a * 1.45), 0, 1) ** (1 / 1.25)

bright = np.maximum(down(glow) - .55, 0)
halo = blur(bright, OW / 320) * .6 + blur(bright, OW / 70) * .7
save(tone(down(sky) + halo), "base.webp", quality=84)

dop = []
for k in range(2):
    d = hits[:, :, k]
    mask = (d[..., 3:] > 0).astype(F)
    weight = down(mask)[..., 0]
    mean = down(d[..., :3] * mask) / np.maximum(weight, 1e-6)[..., None]
    # pixels with no hit copy their nearest neighbour, so filtering never drags values towards zero
    _, (iy, ix) = ndimage.distance_transform_edt(weight == 0, return_indices=True)
    mean = mean[iy, ix]
    save(np.stack([mean[..., 0] * .5 + .5, mean[..., 1] * .5 + .5, mean[..., 2] / 13], -1), f"hit{k + 1}.webp", lossless=True, quality=100)
    dop.append(np.sqrt(np.clip(down(d[..., 3:] * mask)[..., 0] / 5, 0, 1)))
save(np.stack([dop[0], dop[1], np.zeros_like(dop[0])], -1), "gain.webp", lossless=True, quality=100)

# streaks: across = angle (repeats), down = radius 2.7..13
tw, th = 1024, 256
ang = np.arange(tw, dtype=F) / tw * 2 * np.pi
rr = 2.7 + (np.arange(th, dtype=F) + .5) / th * 10.3
a, r = np.meshgrid(ang, rr)
q = lambda fr, fa: np.stack([r.ravel() * fr, np.cos(a.ravel()) * fa, np.sin(a.ravel()) * fa], 1).astype(F)
tex = np.clip((core.fbm(q(3.2, 2.4)) - .25) * 2.1, 0, 1.4) * (.55 + .9 * core.noise(q(11, 5)))
save(tex.reshape(th, tw) / 2, "streaks.webp", lossless=True, quality=100)
for f in sorted(out.iterdir()):
    print(f.name, f.stat().st_size // 1024, "KB")
