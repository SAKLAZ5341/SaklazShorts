"""Videoyu hızlıca tarar: hareket, netlik, sahne değişimi, ses seviyesi,
hareketin merkezi (konuşmasız videolarda kadrajı aksiyona çevirmek için)
ve yüz konumu."""
import json
import subprocess

import cv2
import numpy as np

from .ffmpeg import ffmpeg_bin, ffprobe_json, NO_WINDOW

SAMPLE_FPS = 4.0
SAMPLE_W = 320


def probe(path):
    info = ffprobe_json(path)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if v is None:
        raise ValueError("Dosyada görüntü yok")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if "tags" in v and "rotate" in v["tags"]:
        rot = int(v["tags"]["rotate"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    num, den = v.get("avg_frame_rate", "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    if not (1 < fps < 241):
        num, den = v.get("r_frame_rate", "30/1").split("/")
        fps = float(num) / float(den)
    dur = float(info["format"].get("duration") or v.get("duration") or 0)
    return {"w": w, "h": h, "fps": fps, "duration": dur, "has_audio": a is not None}


def _iter_small_frames(path, w, h, fps=SAMPLE_FPS, width=SAMPLE_W):
    sh = int(round(h * width / w / 2)) * 2
    cmd = [ffmpeg_bin(), "-v", "error", "-i", path, "-vf",
           f"fps={fps},scale={width}:{sh}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=NO_WINDOW)
    n = width * sh * 3
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            yield np.frombuffer(buf, np.uint8).reshape(sh, width, 3)
    finally:
        p.stdout.close()
        p.wait()


def audio_rms(path, rate=SAMPLE_FPS):
    """Saniyede `rate` örnekli RMS (dB)."""
    sr = 16000
    cmd = [ffmpeg_bin(), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr),
           "-f", "s16le", "-"]
    try:
        raw = subprocess.run(cmd, stdout=subprocess.PIPE, check=True, creationflags=NO_WINDOW).stdout
    except subprocess.CalledProcessError:
        return np.zeros(0)
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    hop = int(sr / rate)
    n = len(x) // hop
    if n == 0:
        return np.zeros(0)
    x = x[: n * hop].reshape(n, hop)
    rms = np.sqrt((x ** 2).mean(axis=1) + 1e-10)
    return 20 * np.log10(rms + 1e-10)


_face = None


def _face_cascade():
    """Yüz bulucu. Bulunamazsa (farklı OpenCV sürümü, eksik dosya) yüz takibi olmadan
    devam edilir; iş durmaz."""
    global _face
    if _face is None:
        try:
            c = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            _face = c if not c.empty() else False
        except Exception:
            _face = False
    return _face


def analyze(path, progress=None):
    meta = probe(path)
    w, h = meta["w"], meta["h"]
    feats = []
    prev = None
    prev_hist = None
    total = max(1, int(meta["duration"] * SAMPLE_FPS))
    for i, fr in enumerate(_iter_small_frames(path, w, h)):
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        sharp = float(cv2.Laplacian(g, cv2.CV_32F).var())
        bright = float(g.mean())
        hist = cv2.calcHist([fr], [0, 1, 2], None, [8, 8, 8], [0, 256] * 3)
        hist = cv2.normalize(hist, hist).flatten()
        cut = 0.0
        if prev_hist is not None:
            cut = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA))
        motion, mcx, mcy = 0.0, 0.5, 0.5
        if prev is not None:
            d = cv2.absdiff(g, prev)
            d = cv2.GaussianBlur(d, (9, 9), 0)
            motion = float(d.mean())
            m = d.astype(np.float32)
            m[m < 12] = 0
            s = m.sum()
            if s > 1e3:
                ys, xs = np.indices(m.shape)
                mcx = float((m * xs).sum() / s / m.shape[1])
                mcy = float((m * ys).sum() / s / m.shape[0])
        fc = _face_cascade()
        faces = fc.detectMultiScale(g, 1.15, 5, minSize=(int(g.shape[1] * 0.07),) * 2) if fc else ()
        face = None
        if len(faces):
            x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
            face = [(x + fw / 2) / g.shape[1], (y + fh / 2) / g.shape[0], fw / g.shape[1]]
        feats.append({"t": i / SAMPLE_FPS, "sharp": sharp, "bright": bright, "cut": cut,
                      "motion": motion, "mcx": mcx, "mcy": mcy, "face": face})
        prev, prev_hist = g, hist
        if progress and i % 8 == 0:
            progress(min(0.99, i / total))
    rms = audio_rms(path) if meta["has_audio"] else np.zeros(0)
    for i, f in enumerate(feats):
        f["db"] = float(rms[i]) if i < len(rms) else -90.0
    return {"meta": meta, "feats": feats}


def save(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
