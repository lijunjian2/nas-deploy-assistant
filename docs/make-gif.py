"""把三张界面截图合成 README 顶部的演示 GIF：横向滑动展示三个页面。"""
import os
from PIL import Image
import math

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, 'docs', 'screenshots')
OUT = os.path.join(SHOTS, 'demo.gif')

PAGES = ['deploy-page.png', 'github-store.png', 'dockerhub-store.png']
W, H = 1000, 534          # 视口尺寸（1600x855 等比缩小）
HOLD = 950                # 每页停留 ms
STEP = 110                # 过渡帧间隔 ms
NSTEP = 6                 # 过渡帧数

# 1. 统一缩放并横向拼接成长图
tiles = []
for name in PAGES:
    im = Image.open(os.path.join(SHOTS, name)).convert('RGB')
    tiles.append(im.resize((W, H), Image.LANCZOS))

strip = Image.new('RGB', (W * len(tiles), H))
for i, t in enumerate(tiles):
    strip.paste(t, (i * W, 0))
max_x = W * (len(tiles) - 1)

frames, durations = [], []

# 2. 逐帧取景
def add(x, dur):
    frames.append(strip.crop((int(round(x)), 0, int(round(x)) + W, H)))
    durations.append(dur)

for i in range(len(tiles)):
    add(i * W, HOLD)                      # 停留
    if i == len(tiles) - 1:
        break
    for s in range(1, NSTEP + 1):
        p = s / (NSTEP + 1)               # 0..1
        ease = 0.5 - 0.5 * math.cos(math.pi * p)   # 缓入缓出
        add(i * W + ease * W, STEP)

# 3. 统一调色板，控制体积
sheet = Image.new('RGB', (W, H * len(frames)))
for i, f in enumerate(frames):
    sheet.paste(f, (0, i * H))
pal = sheet.quantize(colors=128, method=Image.MEDIANCUT, dither=Image.FLOYDSTEINBERG)
pframes = [pal.crop((0, i * H, W, (i + 1) * H)) for i in range(len(frames))]

pframes[0].save(
    OUT, save_all=True, append_images=pframes[1:],
    duration=durations, loop=0, optimize=True, disposal=2,
)
print('GIF ->', OUT, os.path.getsize(OUT), 'bytes', len(frames), 'frames',
      'total %.1fs' % (sum(durations) / 1000))
