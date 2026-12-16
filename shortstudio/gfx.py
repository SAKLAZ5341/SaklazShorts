"""Yazı ve şekil çizimi, kare üstüne bindirme (compositing)."""
import os
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = os.path.join(os.path.dirname(__file__), "fonts")

FONTS = {
    "montserrat_black": "Montserrat_900Black.ttf",
    "montserrat_xbold": "Montserrat_800ExtraBold.ttf",
    "anton": "Anton_400Regular.ttf",
    "poppins_xbold": "Poppins_800ExtraBold.ttf",
    "poppins_bold": "Poppins_700Bold.ttf",
}


def tr_upper(s: str) -> str:
    return s.replace("i", "İ").replace("ı", "I").upper()


def tr_lower(s: str) -> str:
    return s.replace("İ", "i").replace("I", "ı").lower()


@lru_cache(maxsize=64)
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(os.path.join(FONT_DIR, FONTS[name]), size)


def hex_bgr(h: str):
    h = h.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b, g, r)


def hex_rgb(h: str):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


class Sprite:
    """BGRA görüntü + çapa noktası (görüntü içinde, piksel)."""

    __slots__ = ("img", "ax", "ay")

    def __init__(self, img, ax, ay):
        self.img = img  # uint8 HxWx4 BGRA, premultiplied değil
        self.ax = ax
        self.ay = ay

    @property
    def w(self):
        return self.img.shape[1]

    @property
    def h(self):
        return self.img.shape[0]


def _pil_to_sprite(im: Image.Image, ax, ay) -> Sprite:
    arr = np.array(im)  # RGBA
    bgra = arr[:, :, [2, 1, 0, 3]].copy()
    return Sprite(bgra, ax, ay)


def text_metrics(text, fnt):
    l, t, r, b = fnt.getbbox(text)
    return l, t, r, b


def text_sprite(text, fnt, fill="#FFFFFF", stroke="#000000", stroke_w=0,
                shadow=True, shadow_blur=10, shadow_offset=(0, 7), shadow_alpha=170,
                glow=None, glow_blur=18):
    """Kelime/cümle görüntüsü. Çapa: yazının yatay ortası, taban çizgisi
    yerine görsel orta (ascender-descender ortası)."""
    pad = stroke_w + shadow_blur * 2 + max(abs(shadow_offset[0]), abs(shadow_offset[1])) + 4
    if glow:
        pad += glow_blur * 2
    asc, desc = fnt.getmetrics()
    l, t, r, b = fnt.getbbox(text, stroke_width=stroke_w)
    w = (r - l) + pad * 2
    h = (asc + desc) + pad * 2 + stroke_w * 2
    ox, oy = pad - l, pad + stroke_w
    base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if glow:
        g = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(g).text((ox, oy), text, font=fnt, fill=hex_rgb(glow) + (200,),
                               stroke_width=stroke_w + 4, stroke_fill=hex_rgb(glow) + (200,))
        g = g.filter(ImageFilter.GaussianBlur(glow_blur))
        base = Image.alpha_composite(base, g)
    if shadow:
        s = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(s).text((ox + shadow_offset[0], oy + shadow_offset[1]), text, font=fnt,
                               fill=(0, 0, 0, shadow_alpha), stroke_width=stroke_w,
                               stroke_fill=(0, 0, 0, shadow_alpha))
        s = s.filter(ImageFilter.GaussianBlur(shadow_blur))
        base = Image.alpha_composite(base, s)
    d = ImageDraw.Draw(base)
    d.text((ox, oy), text, font=fnt, fill=hex_rgb(fill) + (255,),
           stroke_width=stroke_w, stroke_fill=(hex_rgb(stroke) + (255,)) if stroke_w else None)
    ax = ox + (r + l) / 2 - l + l  # yatay orta
    ax = ox + (l + r) / 2
    ay = oy + (asc + desc) / 2 - desc * 0.15
    return _pil_to_sprite(base, ax, ay)


def rounded_rect_sprite(w, h, radius, fill="#FFFFFF", alpha=255, shadow=True,
                        shadow_blur=18, shadow_offset=(0, 10), shadow_alpha=120, ss=3):
    """Kenarları yuvarlak dikdörtgen (anti-aliased). Çapa: merkez."""
    w, h = max(2, int(round(w))), max(2, int(round(h)))
    pad = (shadow_blur * 2 + abs(shadow_offset[1]) + 4) if shadow else 2
    W, H = w + pad * 2, h + pad * 2
    base = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if shadow:
        s = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
        ImageDraw.Draw(s).rounded_rectangle(
            [(pad + shadow_offset[0]) * ss, (pad + shadow_offset[1]) * ss,
             (pad + shadow_offset[0] + w) * ss, (pad + shadow_offset[1] + h) * ss],
            radius=radius * ss, fill=(0, 0, 0, shadow_alpha))
        s = s.resize((W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(shadow_blur))
        base = Image.alpha_composite(base, s)
    r = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
    ImageDraw.Draw(r).rounded_rectangle([pad * ss, pad * ss, (pad + w) * ss, (pad + h) * ss],
                                        radius=radius * ss, fill=hex_rgb(fill) + (alpha,))
    r = r.resize((W, H), Image.LANCZOS)
    base = Image.alpha_composite(base, r)
    return _pil_to_sprite(base, W / 2, H / 2)


def blit(frame, sp: Sprite, x, y, scale=1.0, opacity=1.0, rot=0.0):
    """Sprite'ı çapası (x,y)'ye gelecek şekilde kareye bindir."""
    if opacity <= 0.003 or scale <= 0.01:
        return
    img = sp.img
    ax, ay = sp.ax, sp.ay
    if abs(scale - 1.0) > 1e-3 or abs(rot) > 1e-3:
        M = cv2.getRotationMatrix2D((ax, ay), rot, scale)
        # çıktıyı sığdırmak için yeni boyut
        h, w = img.shape[:2]
        corners = np.array([[0, 0, 1], [w, 0, 1], [0, h, 1], [w, h, 1]], dtype=np.float32)
        pts = corners @ M.T
        minx, miny = pts.min(axis=0)
        maxx, maxy = pts.max(axis=0)
        M[0, 2] -= minx
        M[1, 2] -= miny
        nw, nh = int(np.ceil(maxx - minx)) + 1, int(np.ceil(maxy - miny)) + 1
        img = cv2.warpAffine(img, M, (nw, nh), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
        nax = M[0, 0] * ax + M[0, 1] * ay + M[0, 2]
        nay = M[1, 0] * ax + M[1, 1] * ay + M[1, 2]
        ax, ay = nax, nay
    x0 = int(round(x - ax))
    y0 = int(round(y - ay))
    H, W = frame.shape[:2]
    h, w = img.shape[:2]
    fx0, fy0 = max(0, x0), max(0, y0)
    fx1, fy1 = min(W, x0 + w), min(H, y0 + h)
    if fx0 >= fx1 or fy0 >= fy1:
        return
    sx0, sy0 = fx0 - x0, fy0 - y0
    sub = img[sy0:sy0 + (fy1 - fy0), sx0:sx0 + (fx1 - fx0)]
    a = sub[:, :, 3:4].astype(np.float32) * (opacity / 255.0)
    roi = frame[fy0:fy1, fx0:fx1].astype(np.float32)
    out = roi * (1 - a) + sub[:, :, :3].astype(np.float32) * a
    frame[fy0:fy1, fx0:fx1] = out.astype(np.uint8)


def fill_rect(frame, x0, y0, x1, y1, color_bgr, opacity=1.0):
    H, W = frame.shape[:2]
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(W, int(x1)), min(H, int(y1))
    if x0 >= x1 or y0 >= y1:
        return
    roi = frame[y0:y1, x0:x1].astype(np.float32)
    c = np.array(color_bgr, dtype=np.float32)
    frame[y0:y1, x0:x1] = (roi * (1 - opacity) + c * opacity).astype(np.uint8)
