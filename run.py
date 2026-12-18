"""Saklaz Short Studio'yu başlatır: python run.py"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("--run-job", "--edit-job", "--self-check"):
        from shortstudio import worker
        sys.exit(worker.main(sys.argv[1:]))
    from shortstudio.server import serve
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    serve(a.port, open_browser=not a.no_browser)
