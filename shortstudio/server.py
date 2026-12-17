"""Yerel web arayüzü. Bilgisayarda çalışır; aynı Wi-Fi'deki telefon tarayıcıdan açar."""
import io
import logging
import os
import queue
import re
import shutil
import socket
import threading
import time
import traceback
import uuid

from flask import Flask, jsonify, request, send_from_directory, abort, send_file

from . import pipeline, styles, claude_cli

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = None  # video boyutuna sınır yok

LOG_PATH = os.path.join(pipeline.APP_DIR, "log.txt")
os.makedirs(pipeline.APP_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()])
log = logging.getLogger("shortstudio")

_work = queue.Queue()


def _worker():
    while True:
        fn = _work.get()
        try:
            fn()
        except Exception:
            log.error("İş sırasında hata:\n%s", traceback.format_exc())
        _work.task_done()


threading.Thread(target=_worker, daemon=True).start()


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


@app.get("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(WEB, name)


@app.get("/api/info")
def info():
    port = request.host.split(":")[-1] if ":" in request.host else "80"
    return jsonify({
        "url": f"http://{lan_ip()}:{port}",
        "claude": claude_cli.available(),
        "whisper": pipeline.has_whisper(),
        "styles": [{"id": k, "name": v["name"]} for k, v in styles.STYLES.items()],
    })


@app.get("/api/qr.png")
def qr():
    import qrcode
    port = request.host.split(":")[-1] if ":" in request.host else "80"
    img = qrcode.make(f"http://{lan_ip()}:{port}", box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


@app.post("/api/upload")
def upload():
    """Video yükleme. Yeni arayüz dosyayı ham gövde olarak gönderir (ayarlar adres
    satırında); eski arayüz için çok parçalı form da kabul edilir."""
    raw = not (request.content_type or "").startswith("multipart/")
    form = request.args if raw else request.form
    if raw:
        filename = form.get("name", "video.mp4")
    else:
        f = request.files.get("video")
        if not f or not f.filename:
            return jsonify({"error": "Video seçilmedi"}), 400
        filename = f.filename
    job_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    job = pipeline.Job(job_id)
    os.makedirs(job.dir, exist_ok=True)
    ext = os.path.splitext(filename)[1].lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,5}", ext or ""):
        ext = ".mp4"
    name = "kaynak" + ext
    dst = os.path.join(job.dir, name)
    try:
        if raw:
            got = 0
            with open(dst, "wb") as out:
                while True:
                    chunk = request.stream.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    got += len(chunk)
            if got == 0:
                raise ValueError("Video boş geldi")
        else:
            f.save(dst)
    except Exception as e:
        log.exception("Yükleme yarıda kaldı")
        shutil.rmtree(job.dir, ignore_errors=True)
        return jsonify({"error": f"Video kaydedilemedi: {e}"}), 500
    log.info("Video alındı: %s (%.1f MB)", filename, os.path.getsize(dst) / 1048576)
    job.state.update({
        "source_name": name, "original_name": filename,
        "options": {
            "mode": form.get("mode", "auto"),
            "count": max(1, min(5, int(form.get("count", 1) or 1))),
            "length": max(8, min(60, float(form.get("length", 20) or 20))),
            "style": form.get("style", styles.DEFAULT_STYLE),
            "title": form.get("title", "").strip()[:80],
            "note": form.get("note", "").strip()[:300],
            "claude": form.get("claude", "1") == "1",
        },
        "status": "sırada", "message": "Sırada bekliyor",
    })
    job.save()
    _work.put(lambda: pipeline.Job(job_id).run())
    return jsonify({"id": job_id})


@app.errorhandler(Exception)
def on_error(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    log.error("İstek hatası %s:\n%s", request.path, traceback.format_exc())
    return jsonify({"error": str(e)}), 500


@app.get("/api/jobs")
def jobs():
    return jsonify(pipeline.list_jobs())


@app.get("/api/job/<job_id>")
def job(job_id):
    j = pipeline.Job(_safe(job_id))
    if not os.path.exists(j.state_path):
        abort(404)
    return jsonify(j.state)


@app.post("/api/job/<job_id>/clip/<int:k>")
def edit(job_id, k):
    j = pipeline.Job(_safe(job_id))
    if not os.path.exists(j.state_path) or k >= len(j.state["clips"]):
        abort(404)
    data = request.get_json(force=True)
    j.state["status"], j.state["message"] = "sırada", "Sırada bekliyor"
    j.save()
    _work.put(lambda: pipeline.Job(j.id).edit_clip(k, title=data.get("title"),
                                                     labels=data.get("labels"),
                                                     style=data.get("style")))
    return jsonify({"ok": True})


@app.post("/api/job/<job_id>/delete")
def delete(job_id):
    import shutil
    j = pipeline.Job(_safe(job_id))
    if j.state.get("status") in ("çalışıyor", "sırada"):
        return jsonify({"error": "İş devam ederken silinemez"}), 409
    shutil.rmtree(j.dir, ignore_errors=True)
    return jsonify({"ok": True})


@app.get("/media/<job_id>/<name>")
def media(job_id, name):
    j = pipeline.Job(_safe(job_id))
    if "/" in name or "\\" in name or name.startswith("."):
        abort(404)
    dl = request.args.get("dl") == "1"
    return send_from_directory(j.dir, name, as_attachment=dl, conditional=True)


def _safe(job_id):
    if not job_id.replace("-", "").isalnum():
        abort(404)
    return job_id


def _disable_quickedit():
    """Windows konsolunda pencereye tıklanınca programın donmasını önler."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-10)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, (mode.value & ~0x0040) | 0x0080)
    except Exception:
        pass


def serve(port=8765, open_browser=True):
    _disable_quickedit()
    url = f"http://{lan_ip()}:{port}"
    print("\n  Saklaz Short Studio çalışıyor")
    print(f"  Bu bilgisayarda: http://localhost:{port}")
    print(f"  Telefondan (aynı Wi-Fi): {url}")
    print("  Bu pencereyi kapatma, kapatınca program durur.")
    print(f"  Kayıt dosyası: {LOG_PATH}\n")
    log.info("Program başladı, adres %s", url)
    if open_browser:
        threading.Timer(1.2, lambda: __import__("webbrowser").open(f"http://localhost:{port}")).start()
    try:
        from waitress import serve as wserve
    except ImportError:
        wserve = None
    if wserve:
        # büyük videolar: gövde sınırı 64 GB, yavaş telefon yüklemesi için uzun bekleme
        wserve(app, host="0.0.0.0", port=port, threads=8,
               max_request_body_size=64 * 1024 ** 3, channel_timeout=900)
    else:
        app.run(host="0.0.0.0", port=port, threaded=True)
