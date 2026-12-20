# -*- coding: utf-8 -*-
import os
import re
from PIL import Image, ImageDraw, ImageFont

# 相对本脚本定位仓库根：既能从任意 cwd 运行，也不依赖某台机器的绝对路径
OUT = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(OUT)
ICON = os.path.join(ROOT, "icon.ico")
FONT = r"C:\Windows\Fonts\msyh.ttc"
FONTB = r"C:\Windows\Fonts\msyhbd.ttc"

def _app_version():
    """从 backend/about.py 读 APP_VERSION，安装器位图上的版本号不再写死。"""
    try:
        with open(os.path.join(ROOT, "backend", "about.py"), encoding="utf-8") as f:
            m = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', f.read(), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""

GOLD = (232, 190, 106)
BG = (20, 17, 12)
BG2 = (32, 27, 19)

def round_rect(draw, box, r, fill):
    draw.rounded_rectangle(box, radius=r, fill=fill)

def make_welcome():
    W, H = 164, 314
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        c = tuple(int(BG[i] + (BG2[i] - BG[i]) * t) for i in range(3))
        d.line([(0, y), (W, y)], fill=c)
    # gold frame
    d.rectangle([0, 0, W - 1, H - 1], outline=(70, 56, 32))
    d.rectangle([8, 8, W - 9, H - 9], outline=(52, 42, 24))
    # icon plate
    icon = Image.open(ICON)
    icon = icon.convert("RGBA")
    size = 84
    icon = icon.resize((size, size), Image.LANCZOS)
    plate_w = size + 34
    px = (W - plate_w) // 2
    py = 54
    round_rect(d, [px, py, px + plate_w, py + plate_w], 18, (46, 37, 22))
    d.rounded_rectangle([px, py, px + plate_w, py + plate_w], radius=18, outline=(120, 96, 48), width=1)
    img.paste(icon, (px + 17, py + 17), icon)
    # title
    try:
        f1 = ImageFont.truetype(FONTB, 17)
        f2 = ImageFont.truetype(FONT, 11)
    except Exception:
        f1 = ImageFont.load_default()
        f2 = ImageFont.load_default()
    t1 = "星露谷物语"
    t2 = "Mod 管理器"
    for text, f, y, col in ((t1, f1, py + plate_w + 26, GOLD), (t2, f2, py + plate_w + 50, (176, 162, 138))):
        w = d.textlength(text, font=f)
        d.text(((W - w) / 2, y), text, font=f, fill=col)
    # bottom rule
    d.line([(28, H - 48), (W - 28, H - 48)], fill=(74, 60, 34))
    t3 = _app_version()
    f3 = ImageFont.truetype(FONT, 10) if os.path.exists(FONT) else f2
    w = d.textlength(t3, font=f3)
    d.text(((W - w) / 2, H - 36), t3, font=f3, fill=(132, 118, 96))
    img.save(os.path.join(OUT, "welcome.bmp"))
    img.save(os.path.join(OUT, "welcome_preview.png"))
    img.convert("RGB").resize((W * 2, H * 2), Image.NEAREST).save(os.path.join(OUT, "welcome_big.png"))

def make_header():
    W, H = 150, 57
    img = Image.new("RGB", (W, H), (246, 246, 246))
    d = ImageDraw.Draw(img)
    # right aligned icon block on light header background
    icon = Image.open(ICON).convert("RGBA").resize((40, 40), Image.LANCZOS)
    img.paste(icon, (W - 46, 9), icon)
    d.line([(W - 58, 12), (W - 58, H - 12)], fill=(214, 198, 160))
    img.save(os.path.join(OUT, "header.bmp"))
    img.convert("RGB").resize((W * 3, H * 3), Image.NEAREST).save(os.path.join(OUT, "header_big.png"))

make_welcome()
make_header()
print("ok", os.path.getsize(os.path.join(OUT, "welcome.bmp")), os.path.getsize(os.path.join(OUT, "header.bmp")))