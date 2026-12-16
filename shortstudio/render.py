"""Short videoyu kare kare oluşturur: dikey kadraj, kamera hareketi, yakınlaştırma,
geçişler, renk, başlık, etiket, altyazı, ilerleme çubuğu ve ses."""
import math
import os
import shutil
import subprocess
import tempfile

import cv2
import numpy as np

from . import gfx, sfx, styles
from .analysis import probe
from .ffmpeg import ffmpeg_bin, NO_WINDOW
from .motion import clamp, ease_in_cubic, ease_in_out_cubic, ease_out_cubic, lerp, spring

W, H, FPS = 1080, 1920, 30
TR_OUT = 0.16   # geçiş: çıkış süresi (sn)
TR_IN = 0.22    # geçiş: giriş süresi (sn)


# ------------------------------------------------------------------ zaman eşleme
class Timeline:
    def __init__(self, segments):
        self.segs = []
        off = 0.0
        for s in segments:
            d = (s["b"] - s["a"]) / s["speed"]
            self.segs.append({**s, "o0": off, "o1": off + d})
            off += d
        self.duration = off

    def seg_at(self, t):
        for i, s in enumerate(self.segs):
            if t < s["o1"] or i == len(self.segs) - 1:
                return i, s
        return len(self.segs) - 1, self.segs[-1]

    def src_to_out(self, ts):
        for s in self.segs:
            if ts < s["a"]:
                return s["o0"]
            if ts <= s["b"]:
                return s["o0"] + (ts - s["a"]) / s["speed"]
        return self.duration


# ------------------------------------------------------------------ kamera yolu
def camera_path(feats, layout, src_ar):
    """Kaynak zamanına göre yatay merkez (0-1). Yüz varsa yüzü, yoksa hareketin
    merkezini izler; ölü bölge ile kamera gereksiz yere oynamaz."""
    if not feats:
        return lambda t: 0.5
    ts = np.array([f["t"] for f in feats])
    raw = []
    # tutarlı yüz: art arda en az 3 örnekte benzer konum
    fx = [f["face"][0] if f.get("face") else None for f in feats]
    stable = [False] * len(fx)
    for i in range(len(fx)):
        win = [fx[j] for j in range(max(0, i - 1), min(len(fx), i + 2)) if fx[j] is not None]
        if len(win) >= 3 and max(win) - min(win) < 0.12:
            stable[i] = True
    face_ratio = sum(stable) / len(stable)
    for i, f in enumerate(feats):
        if face_ratio > 0.3:
            raw.append(fx[i] if stable[i] else (raw[-1] if raw else 0.5))
        else:
            # hareket merkezi, merkeze doğru çekilmiş
            raw.append(0.5 + (f["mcx"] - 0.5) * 0.6 if f["motion"] > 6 else (raw[-1] if raw else 0.5))
    raw = np.array(raw)
    # medyan + ölü bölge + yumuşatma
    k = 5
    med = np.array([np.median(raw[max(0, i - k):i + k + 1]) for i in range(len(raw))])
    cam = np.empty_like(med)
    pos = med[0]
    dead = 0.06
    for i, m in enumerate(med):
        if abs(m - pos) > dead:
            pos += (m - pos - math.copysign(dead, m - pos)) * 0.35
        cam[i] = pos
    # ikinci yumuşatma
    sm = np.convolve(np.pad(cam, 4, mode="edge"), np.ones(9) / 9, mode="valid")

    def f(t):
        return float(np.interp(t, ts, sm))
    return f


# ------------------------------------------------------------------ renk
class Grader:
    def __init__(self, g, upscale):
        c, s = g.get("contrast", 1.0), g.get("saturation", 1.0)
        x = np.arange(256) / 255.0
        # yumuşak S eğrisi
        k = (c - 1) * 2.2
        y = x + k * (x - 0.5) * x * (1 - x) * 2
        y = np.clip(y, 0, 1)
        warm = g.get("warm", 0)
        self.lut = np.stack([
            np.clip(y * (1 - warm), 0, 1),   # B
            y,                                 # G
            np.clip(y * (1 + warm), 0, 1),   # R
        ], axis=1)
        self.lut = (self.lut * 255).astype(np.uint8).reshape(256, 1, 3)
        self.sat = s
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / math.sqrt(2)
        v = g.get("vignette", 0)
        self.vig = (1 - v * np.clip(d - 0.35, 0, 1) ** 1.6 * 1.9).astype(np.float32)[..., None]
        self.sharpen = 0.55 if upscale > 1.6 else (0.3 if upscale > 1.05 else 0.15)

    def __call__(self, fr):
        fr = cv2.LUT(fr, self.lut)
        if abs(self.sat - 1) > 0.01:
            hsv = cv2.cvtColor(fr, cv2.COLOR_BGR2HSV)
            hsv[:, :, 1] = cv2.convertScaleAbs(hsv[:, :, 1], alpha=self.sat)
            fr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        if self.sharpen > 0:
            bl = cv2.GaussianBlur(fr, (0, 0), 2.2)
            fr = cv2.addWeighted(fr, 1 + self.sharpen, bl, -self.sharpen, 0)
        fr = (fr.astype(np.float32) * self.vig).astype(np.uint8)
        return fr


# ------------------------------------------------------------------ yazı katmanları
def _wrap(text, fnt, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if fnt.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


class TitleCard:
    """Üstte beyaz kart + altında renkli çizgi. Yaylı giriş, yumuşak çıkış."""

    def __init__(self, text, st, t0=0.12, t1=3.2, y=360):
        self.t0, self.t1, self.y = t0, t1, y
        fnt = gfx.font(st["title_font"], st["title_size"])
        lines = _wrap(gfx.tr_upper(text), fnt, 900)[:3]
        lh = int(st["title_size"] * 1.12)
        self.lines = [gfx.text_sprite(l, fnt, fill=st["title_fg"], shadow=False) for l in lines]
        tw = max(fnt.getlength(l) for l in lines)
        self.cw, self.ch = tw + 80, lh * len(lines) + 46
        self.lh = lh
        self.card = gfx.rounded_rect_sprite(self.cw, self.ch, 28, fill=st["title_bg"])
        self.bar = gfx.rounded_rect_sprite(self.cw * 0.42, 14, 7, fill=st["accent"], shadow=False)
        self.accent = gfx.hex_bgr(st["accent"])

    def draw(self, fr, t):
        if t < self.t0 or t > self.t1 + 0.4:
            return
        a = t - self.t0
        sc = 0.7 + 0.3 * spring(a, 2.4, 0.5)
        op = clamp(a / 0.12)
        dy = (1 - ease_out_cubic(a / 0.4)) * -40
        if t > self.t1:
            b = (t - self.t1) / 0.3
            sc *= 1 - 0.15 * ease_in_cubic(b)
            op *= 1 - ease_in_cubic(b)
            dy -= 30 * ease_in_cubic(b)
        y = self.y + dy
        gfx.blit(fr, self.card, W / 2, y, sc, op)
        y0 = y - (self.lh * (len(self.lines) - 1)) / 2 * sc
        for i, l in enumerate(self.lines):
            # satırlar sırayla gelir
            la = clamp((a - 0.06 * i) / 0.25)
            gfx.blit(fr, l, W / 2, y0 + i * self.lh * sc + (1 - ease_out_cubic(la)) * 18,
                     sc, op * ease_out_cubic(la))
        bw = ease_out_cubic((a - 0.18) / 0.45)
        if bw > 0:
            gfx.blit(fr, self.bar, W / 2, y + self.ch / 2 * sc + 26, sc * max(0.05, bw), op)


class LabelChip:
    """Renkli etiket: soldan kayarak gelir, sağa kayarak gider."""

    def __init__(self, text, st, t0, t1, y=1420):
        self.t0, self.t1, self.y = t0, t1, y
        fnt = gfx.font(st["label_font"], st["label_size"])
        txt = gfx.tr_upper(text)
        self.txt = gfx.text_sprite(txt, fnt, fill=st["accent_text"], shadow=False)
        w = fnt.getlength(txt) + 64
        self.chip = gfx.rounded_rect_sprite(w, st["label_size"] * 1.55, st["label_size"] * 0.4,
                                            fill=st["accent"])

    def draw(self, fr, t):
        if t < self.t0 or t > self.t1 + 0.35:
            return
        a = t - self.t0
        x = W / 2 + (1 - spring(a, 2.2, 0.62)) * -700
        op = clamp(a / 0.1)
        if t > self.t1:
            b = (t - self.t1) / 0.3
            x += 700 * ease_in_cubic(b)
            op *= 1 - b
        gfx.blit(fr, self.chip, x, self.y, 1, op)
        gfx.blit(fr, self.txt, x, self.y, 1, op)


class Captions:
    """Kelime kelime altyazı. 'pop': kelimeler söylendikçe yaylanarak çıkar.
    'box': sayfa görünür, renkli kutu konuşulan kelimenin arkasına kayar."""

    def __init__(self, words, st, tl: Timeline, y=1250, max_words=3, max_chars=18):
        self.st, self.y = st, y
        self.mode = st["caption_mode"]
        fnt = gfx.font(st["caption_font"], st["caption_size"])
        self.fnt = fnt
        sw = st["caption_stroke"]
        ws = []
        for w in words:
            s, e = tl.src_to_out(w["s"]), tl.src_to_out(w["e"])
            if e - s < 0.04:
                e = s + 0.08
            ws.append({"w": gfx.tr_upper(w["w"]), "s": s, "e": e, "emph": w.get("emph", False)})
        # sayfalar
        pages, cur = [], []
        for i, w in enumerate(ws):
            brk = False
            if cur:
                chars = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
                if len(cur) >= max_words or chars > max_chars or w["s"] - cur[-1]["e"] > 0.35:
                    brk = True
                if cur[-1]["w"][-1:] in ".?!,":
                    brk = True
            if brk:
                pages.append(cur)
                cur = []
            cur.append(w)
        if cur:
            pages.append(cur)
        self.pages = []
        space = fnt.getlength(" ") * 1.5
        light = sw == 0
        for pi, pg in enumerate(pages):
            t0 = pg[0]["s"] - 0.04
            nxt = pages[pi + 1][0]["s"] - 0.04 if pi + 1 < len(pages) else pg[-1]["e"] + 0.5
            t1 = min(nxt, pg[-1]["e"] + 0.6)
            items = []
            for w in pg:
                txt = w["w"].strip(",.;:")
                base_fill = st["emph"] if w["emph"] else "#FFFFFF"
                normal = gfx.text_sprite(txt, fnt, fill=base_fill, stroke="#000000", stroke_w=sw,
                                         shadow=True, shadow_blur=12 if light else 8,
                                         shadow_alpha=200 if light else 150)
                if self.mode == "box":
                    active = gfx.text_sprite(txt, fnt, fill=st["accent_text"], stroke="#000000",
                                             stroke_w=0, shadow=False)
                else:
                    active = gfx.text_sprite(txt, fnt, fill=st["accent"] if not w["emph"] else st["emph"],
                                             stroke="#000000", stroke_w=sw, shadow=True)
                items.append({**w, "txt": txt, "n": normal, "a": active,
                              "wid": fnt.getlength(txt) * (1.2 if w["emph"] else 1.08)})
            # satır düzeni (en fazla 2 satır)
            lines, cur, cw = [], [], 0
            for it in items:
                add = it["wid"] + (space if cur else 0)
                if cur and cw + add > 940:
                    lines.append((cur, cw))
                    cur, cw = [], 0
                    add = it["wid"]
                cur.append(it)
                cw += add
            lines.append((cur, cw))
            lh = st["caption_size"] * 1.18
            for li, (ln, lw) in enumerate(lines):
                x = W / 2 - lw / 2
                for it in ln:
                    it["x"] = x + it["wid"] / 2
                    it["y"] = y + (li - (len(lines) - 1) / 2) * lh
                    x += it["wid"] + space
            self.pages.append({"t0": t0, "t1": t1, "nxt": nxt, "items": items})
        self.box = {}

    def draw(self, fr, t):
        for pg in self.pages:
            end = pg["t1"] + 0.12 if pg["t1"] < pg["nxt"] - 0.01 else pg["nxt"]
            if pg["t0"] <= t < end:
                if self.mode == "box":
                    self._draw_box(fr, t, pg)
                else:
                    self._draw_pop(fr, t, pg)

    def _page_out(self, t, pg):
        if t > pg["t1"]:
            return 1 - clamp((t - pg["t1"]) / 0.12)
        return 1.0

    def _draw_pop(self, fr, t, pg):
        out = self._page_out(t, pg)
        for it in pg["items"]:
            a = t - it["s"] + 0.04
            if a < 0:
                continue
            sc = 0.55 + 0.45 * spring(a, 3.2, 0.48)
            active = it["s"] - 0.02 <= t <= it["e"] + 0.05
            if it["emph"]:
                sc *= 1.12
            if active:
                sc *= 1.06
            op = clamp(a / 0.06) * out
            yy = it["y"] + (1 - ease_out_cubic(a / 0.18)) * 22
            gfx.blit(fr, it["a"] if active else it["n"], it["x"], yy, sc, op)

    def _draw_box(self, fr, t, pg):
        out = self._page_out(t, pg)
        a = t - pg["t0"]
        rise = (1 - ease_out_cubic(a / 0.25)) * 30
        op = clamp(a / 0.1) * out
        act = None
        for it in pg["items"]:
            if it["s"] - 0.03 <= t <= it["e"] + 0.08:
                act = it
        key = id(pg)
        if act is not None:
            st = self.box.get(key)
            tx, ty, tw = act["x"], act["y"], act["wid"]
            if st is None:
                st = {"x": tx, "y": ty, "w": tw, "t": t}
            # yaylı takip (kare hızına bağlı basit kritik sönüm)
            k = 0.38
            st["x"] += (tx - st["x"]) * k
            st["y"] += (ty - st["y"]) * k
            st["w"] += (tw - st["w"]) * k
            self.box[key] = st
            bx = gfx.rounded_rect_sprite(st["w"] + 34, self.st["caption_size"] * 1.18, 18,
                                         fill=self.st["accent"], shadow=False)
            gfx.blit(fr, bx, st["x"], st["y"] + rise, 1, op)
        for it in pg["items"]:
            is_act = act is it
            gfx.blit(fr, it["a"] if is_act else it["n"], it["x"], it["y"] + rise,
                     1.0, op)


class ProgressBar:
    def __init__(self, st, dur, y=0, h=12):
        self.c = gfx.hex_bgr(st["accent"])
        self.d, self.y, self.h = dur, y, h

    def draw(self, fr, t):
        p = clamp(t / max(0.1, self.d))
        gfx.fill_rect(fr, 0, self.y, W, self.y + self.h, (20, 20, 20), 0.35)
        gfx.fill_rect(fr, 0, self.y, W * p, self.y + self.h, self.c, 1.0)


# ------------------------------------------------------------------ kare kaynağı
class SegmentReader:
    """Bir parçanın karelerini istenen hızda (çıkış 30 fps) okur."""

    def __init__(self, path, a, b, speed, sw, sh):
        self.n = max(1, int(round((b - a) / speed * FPS)))
        rate = FPS * speed
        self.sw, self.sh = sw, sh
        cmd = [ffmpeg_bin(), "-v", "fatal", "-ss", f"{max(0, a):.3f}", "-i", path,
               "-t", f"{b - a + 0.5:.3f}", "-vf", f"fps={rate:.5f}", "-f", "rawvideo",
               "-pix_fmt", "bgr24", "-"]
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=NO_WINDOW)
        self.last = None

    def frames(self):
        sz = self.sw * self.sh * 3
        for i in range(self.n):
            buf = self.p.stdout.read(sz)
            if len(buf) == sz:
                self.last = np.frombuffer(buf, np.uint8).reshape(self.sh, self.sw, 3)
            if self.last is None:
                self.last = np.zeros((self.sh, self.sw, 3), np.uint8)
            yield i, self.last
        self.p.stdout.close()
        self.p.kill()
        self.p.wait()


def stabilize(src, a, b, workdir, idx):
    """vid.stab ile titremeyi alır. Dönüş: (yol, yeni_a, yeni_b)."""
    pre = min(a, 0.6)
    s = a - pre
    d = (b - a) + pre + 0.6
    trf = os.path.join(workdir, f"s{idx}.trf")
    out = os.path.join(workdir, f"s{idx}.mp4")
    trf_arg = trf.replace("\\", "/").replace(":", "\\:")
    subprocess.run([ffmpeg_bin(), "-v", "error", "-y", "-ss", f"{s:.3f}", "-i", src, "-t", f"{d:.3f}",
                    "-vf", f"vidstabdetect=shakiness=7:accuracy=12:result='{trf_arg}'", "-f", "null", "-"],
                   stderr=subprocess.DEVNULL,
                   check=True, creationflags=NO_WINDOW)
    subprocess.run([ffmpeg_bin(), "-v", "error", "-y", "-ss", f"{s:.3f}", "-i", src, "-t", f"{d:.3f}",
                    "-vf", f"vidstabtransform=input='{trf_arg}':smoothing=18:optzoom=1:zoomspeed=0.2:interpol=bicubic",
                    "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", out],
                   check=True, creationflags=NO_WINDOW)
    return out, pre, pre + (b - a)


# ------------------------------------------------------------------ geometri
def cover_matrix(sw, sh, cx, cy, zoom):
    tgt = W / H
    if sw / sh > tgt:
        ch0, cw0 = sh, sh * tgt
    else:
        cw0, ch0 = sw, sw / tgt
    cw, ch = cw0 / zoom, ch0 / zoom
    x0 = clamp(cx * sw - cw / 2, 0, sw - cw)
    y0 = clamp(cy * sh - ch / 2, 0, sh - ch)
    s = W / cw
    return np.float32([[s, 0, -x0 * s], [0, s, -y0 * s]]), s


def zoom_blur(img, strength):
    if strength < 0.02:
        return img
    acc = img.astype(np.float32)
    n = 4
    for i in range(1, n):
        z = 1 + strength * 0.06 * i
        M = cv2.getRotationMatrix2D((W / 2, H / 2), 0, z)
        acc += cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return (acc / n).astype(np.uint8)


# ------------------------------------------------------------------ ana işlem
def render(clip, out_path, analysis=None, progress=None, workdir=None, preview=False):
    st = styles.get(clip.get("style"))
    src = clip["source"]
    meta = probe(src)
    tl = Timeline(clip["segments"])
    dur = tl.duration
    own_tmp = workdir is None
    workdir = workdir or tempfile.mkdtemp(prefix="saklaz_")
    os.makedirs(workdir, exist_ok=True)

    def prog(p, msg):
        if progress:
            progress(p, msg)

    # kaynak boyutu (döndürme sonrası)
    sw, sh = meta["w"], meta["h"]
    sw -= sw % 2
    sh -= sh % 2
    layout = clip.get("layout", "auto")
    src_ar = sw / sh
    if layout == "auto":
        layout = "cover" if src_ar < 0.7 else "cover"
    feats = (analysis or {}).get("feats", [])
    cam = camera_path(feats, layout, src_ar) if src_ar > 0.7 else (lambda t: 0.5)

    # titreme giderme
    seg_src = []
    for i, s in enumerate(tl.segs):
        if clip.get("stabilize") and not preview:
            prog(0.02 + 0.18 * i / len(tl.segs), "Görüntü sabitleniyor")
            try:
                p, na, nb = stabilize(src, s["a"], s["b"], workdir, i)
                seg_src.append((p, na, nb, s["a"]))
                continue
            except Exception:
                pass
        seg_src.append((src, s["a"], s["b"], s["a"]))

    upscale = (W / (sh * W / H)) if src_ar > W / H else W / sw
    grade = Grader(st.get("grade", {}), upscale)

    layers = []
    if clip.get("title"):
        layers.append(TitleCard(clip["title"], st, t1=min(3.4, max(2.0, dur * 0.3))))
    for lb in clip.get("labels") or []:
        if lb.get("text"):
            layers.append(LabelChip(lb["text"], st, lb["t0"], lb["t1"]))
    if clip.get("captions") and clip.get("words"):
        layers.append(Captions(clip["words"], st, tl))
    if st.get("bar", True):
        layers.append(ProgressBar(st, dur))

    # ses efektleri
    events = []
    montage = clip.get("mode") == "montage"
    wh, pp, hit = sfx.whoosh(), sfx.pop(), sfx.soft_hit()
    for i, s in enumerate(tl.segs[1:], 1):
        if montage:
            events.append((s["o0"] - 0.24, wh, 0.55))
    if clip.get("title"):
        events.append((0.1, hit, 0.5))
        events.append((0.12, pp, 0.35))
    for lb in clip.get("labels") or []:
        events.append((lb["t0"], pp, 0.3))
    emph_out = []
    if clip.get("captions"):
        for w in clip.get("words", []):
            if w.get("emph"):
                t = tl.src_to_out(w["s"])
                emph_out.append(t)
    sfx_path = os.path.join(workdir, "sfx.wav")
    sfx.write_wav(sfx_path, sfx.render_track(dur + 0.5, events))

    # ses grafiği
    af = []
    n = len(tl.segs)
    if meta["has_audio"]:
        for i, s in enumerate(tl.segs):
            d = (s["b"] - s["a"]) / s["speed"]
            chain = f"[1:a]atrim=start={s['a']:.3f}:end={s['b']:.3f},asetpts=PTS-STARTPTS"
            sp = s["speed"]
            while sp > 2.0:
                chain += ",atempo=2.0"
                sp /= 2.0
            if abs(sp - 1) > 1e-3:
                chain += f",atempo={sp:.4f}"
            chain += f",aresample=48000,aformat=channel_layouts=stereo,afade=t=in:d=0.015,afade=t=out:st={max(0, d - 0.02):.3f}:d=0.02[a{i}]"
            af.append(chain)
        af.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[voice]")
        speech = clip.get("mode") == "speech"
        vchain = "[voice]highpass=f=70"
        if speech:
            vchain += ",acompressor=threshold=-20dB:ratio=3:attack=5:release=120:makeup=2"
        af.append(vchain + "[v2]")
        af.append("[v2][2:a]amix=inputs=2:duration=first:normalize=0,"
                  "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
    else:
        af.append("[2:a]atrim=0:%.3f,loudnorm=I=-16:TP=-1.5,aresample=48000[aout]" % dur)

    enc = [ffmpeg_bin(), "-v", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", src, "-i", sfx_path,
           "-filter_complex", ";".join(af), "-map", "0:v", "-map", "[aout]",
           "-c:v", "libx264", "-preset", "veryfast" if preview else "medium",
           "-crf", "23" if preview else "18", "-profile:v", "high", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-t", f"{dur:.3f}", out_path]
    encp = subprocess.Popen(enc, stdin=subprocess.PIPE, creationflags=NO_WINDOW)

    total = max(1, int(round(dur * FPS)))
    k = 0
    try:
        for si, (s, (path, a, b, orig_a)) in enumerate(zip(tl.segs, seg_src)):
            rd = SegmentReader(path, a, b, s["speed"], sw, sh)
            nseg = rd.n
            seg_len = nseg / FPS
            # parça başına temel yakınlık
            if montage:
                z0, z1 = (1.0, 1.09) if si % 2 == 0 else (1.09, 1.02)
            else:
                base = 1.0 if si % 2 == 0 else 1.13
                z0, z1 = base, base + 0.035
            for j, fr in rd.frames():
                t = k / FPS
                lt = j / FPS
                src_t = orig_a + lt * s["speed"]
                u = j / max(1, nseg - 1)
                zoom = lerp(z0, z1, ease_in_out_cubic(u))
                # vurgu kelimesinde hızlı yakınlaşma
                for te in emph_out:
                    d = t - te
                    if -0.05 < d < 1.2:
                        zoom *= 1 + 0.085 * (spring(d + 0.05, 3.0, 0.7) if d < 0.45
                                             else 1 - ease_in_out_cubic((d - 0.45) / 0.75))
                blur = 0.0
                flash = 0.0
                if k < 15:  # açılışta hafif vuruş
                    zoom *= 1 + 0.12 * (1 - spring(k / FPS, 2.8, 0.7))
                if montage:
                    if si < len(tl.segs) - 1 and seg_len - lt < TR_OUT:
                        q = 1 - (seg_len - lt) / TR_OUT
                        zoom *= 1 + 0.22 * ease_in_cubic(q)
                        blur = ease_in_cubic(q)
                        flash = 0.35 * q ** 2
                    if si > 0 and lt < TR_IN:
                        q = 1 - lt / TR_IN
                        zoom *= 1 + 0.18 * ease_out_cubic(q) ** 1.5
                        blur = max(blur, q ** 1.5)
                        flash = max(flash, 0.35 * q ** 3)
                cx = cam(src_t)
                M, s_ = cover_matrix(fr.shape[1], fr.shape[0], cx, 0.5, zoom)
                img = cv2.warpAffine(fr, M, (W, H), flags=cv2.INTER_CUBIC,
                                     borderMode=cv2.BORDER_REFLECT)
                img = grade(img)
                if blur > 0:
                    img = zoom_blur(img, blur * 2.2)
                if flash > 0.01:
                    img = cv2.addWeighted(img, 1 - flash, np.full_like(img, 255), flash, 0)
                for L in layers:
                    L.draw(img, t)
                encp.stdin.write(img.tobytes())
                k += 1
                if k % 15 == 0:
                    prog(0.2 + 0.78 * k / total, "Video oluşturuluyor")
        encp.stdin.close()
        rc = encp.wait()
        if rc != 0:
            raise RuntimeError("Kodlayıcı hata verdi")
    finally:
        if encp.poll() is None:
            encp.kill()
        if own_tmp:
            shutil.rmtree(workdir, ignore_errors=True)
    prog(1.0, "Hazır")
    return out_path


def thumbnail(video, out_jpg, t=0.8):
    subprocess.run([ffmpeg_bin(), "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
                    "-q:v", "3", "-vf", "scale=540:-2", out_jpg], check=True, creationflags=NO_WINDOW)
