"""FFmpeg yolunu bulur. Windows paketinde program klasöründeki ffmpeg.exe kullanılır."""
import json
import os
import shutil
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))


def _bundled(name):
    exe = name + (".exe" if os.name == "nt" else "")
    roots = [getattr(sys, "_MEIPASS", None), os.path.dirname(sys.executable), _HERE,
             os.path.join(_HERE, "..")]
    for r in roots:
        if not r:
            continue
        for sub in ("", "bin", "ffmpeg"):
            p = os.path.join(r, sub, exe)
            if os.path.isfile(p):
                return p
    return None


def ffmpeg_bin():
    return _bundled("ffmpeg") or shutil.which("ffmpeg") or "ffmpeg"


def ffprobe_bin():
    return _bundled("ffprobe") or shutil.which("ffprobe") or "ffprobe"


NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def run(cmd, **kw):
    kw.setdefault("creationflags", NO_WINDOW)
    return subprocess.run(cmd, **kw)


def ffprobe_json(path):
    out = subprocess.run([ffprobe_bin(), "-v", "error", "-print_format", "json",
                          "-show_format", "-show_streams", path],
                         stdout=subprocess.PIPE, check=True, creationflags=NO_WINDOW).stdout
    return json.loads(out)
