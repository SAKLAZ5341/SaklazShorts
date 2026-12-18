# -*- mode: python ; coding: utf-8 -*-
# PyInstaller tarifi: pyinstaller packaging/shortstudio.spec
import os
from PyInstaller.utils.hooks import collect_all

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
datas = [
    (os.path.join(ROOT, "shortstudio", "fonts"), "shortstudio/fonts"),
    (os.path.join(ROOT, "shortstudio", "web"), "shortstudio/web"),
]
binaries = []
hidden = ["waitress", "qrcode", "qrcode.image.pil", "shortstudio.worker", "shortstudio.system"]
for pkg in ("faster_whisper", "ctranslate2", "tokenizers", "av", "onnxruntime", "cv2"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hidden += h
    except Exception:
        pass
vendor = os.path.join(ROOT, "vendor")
for exe in ("ffmpeg.exe", "ffprobe.exe"):
    p = os.path.join(vendor, exe)
    if os.path.exists(p):
        binaries.append((p, "."))

a = Analysis([os.path.join(ROOT, "packaging", "launcher.py")], pathex=[ROOT], binaries=binaries,
             datas=datas, hiddenimports=hidden, noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="SaklazShortStudio", console=True,
          icon=os.path.join(ROOT, "shortstudio", "web", "icon.ico"))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="SaklazShortStudio")
