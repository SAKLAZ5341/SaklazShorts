"""Yerel web arayüzü. Bilgisayarda çalışır; aynı Wi-Fi'deki telefon tarayıcıdan açar."""
import io
import os
import queue
import socket
import threading
import time
import traceback
import uuid

from flask import Flask, jsonify, request, send_from_directory, abort, send_file

from . import pipeline, styles, claude_cli

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 ** 3  # 8 GB

_work = queue.Queue()


def _worker():
    while True:
        fn = _work.get()
        try:
            fn()
        except Exception:
            traceback.print_exc()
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
    f = request.files.get("video")
    if not f or not f.filename:
        return jsonify({"error": "Video seçilmedi"}), 400
    job_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    job = pipeline.Job(job_id)
    os.makedirs(job.dir, exist_ok=True)
    ext = os.path.splitext(f.filename)[1].lower() or ".mp4"
    name = "kaynak" + ext
    f.save(os.path.join(job.dir, name))
    form = request.form
    job.state.update({
        "source_name": name, "original_name": f.filename,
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


def serve(port=8765, open_browser=True):
    url = f"http://{lan_ip()}:{port}"
    print("\n  Saklaz Short Studio çalışıyor")
    print(f"  Bu bilgisayarda: http://localhost:{port}")
    print(f"  Telefondan (aynı Wi-Fi): {url}\n")
    if open_browser:
        threading.Timer(1.2, lambda: __import__("webbrowser").open(f"http://localhost:{port}")).start()
    try:
        from waitress import serve as wserve
        wserve(app, host="0.0.0.0", port=port, threads=8)
    except ImportError:
        app.run(host="0.0.0.0", port=port, threaded=True)
