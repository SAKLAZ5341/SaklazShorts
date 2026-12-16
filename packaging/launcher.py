"""Windows'ta .exe'nin giriş noktası."""
import argparse
import os
import sys

if getattr(sys, "frozen", False):
    os.environ["PATH"] = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")

from shortstudio.server import serve  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    try:
        os.system("title Saklaz Short Studio")
    except Exception:
        pass
    serve(a.port, open_browser=not a.no_browser)
