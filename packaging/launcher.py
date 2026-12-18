"""Windows'ta .exe'nin giriş noktası."""
import argparse
import os
import sys
import traceback

for _s in (sys.stdout, sys.stderr):  # Türkçe karakterler yüzünden çökmesin
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

if getattr(sys, "frozen", False):
    os.environ["PATH"] = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")

if __name__ == "__main__":
    # Ana program short hazırlama işini aynı .exe'yi ayrı işlem olarak açıp yaptırır
    if len(sys.argv) > 1 and sys.argv[1] in ("--run-job", "--edit-job", "--self-check"):
        from shortstudio import worker
        sys.exit(worker.main(sys.argv[1:]))

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    try:
        os.system("title Saklaz Short Studio")
    except Exception:
        pass
    try:
        from shortstudio.server import serve
        serve(a.port, open_browser=not a.no_browser)
    except KeyboardInterrupt:
        pass
    except Exception:
        err = traceback.format_exc()
        try:
            logdir = os.path.join(os.path.expanduser("~"), ".saklaz-short")
            os.makedirs(logdir, exist_ok=True)
            with open(os.path.join(logdir, "log.txt"), "a", encoding="utf-8") as f:
                f.write("\nPROGRAM AÇILAMADI:\n" + err)
        except Exception:
            pass
        print("\n  Program açılamadı:\n")
        print(err)
        if not a.no_browser:
            try:
                input("  Kapatmak için Enter'a bas...")
            except Exception:
                pass
        sys.exit(1)
