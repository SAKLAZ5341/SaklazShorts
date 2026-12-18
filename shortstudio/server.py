"""Yerel web arayüzü. Bilgisayarda çalışır; aynı Wi-Fi'deki telefon tarayıcıdan açar."""
import io
import json
import logging
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid

from flask import Flask, jsonify, request, send_from_directory, abort, send_file

from . import VERSION, pipeline, styles, claude_cli, system
from .ffmpeg import NO_WINDOW

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = None  # video boyutuna sınır yok

LOG_PATH = os.path.join(pipeline.APP_DIR, "log.txt")
os.makedirs(pipeline.APP_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()])
log = logging.getLogger("shortstudio")

BUSY = ("çalışıyor", "sırada")
awake = system.KeepAwake()
_work = queue.Queue()
_upload_locks = {}
_upload_locks_guard = threading.Lock()


# ------------------------------------------------------------------ iş kuyruğu
def _child_cmd(args):
    if getattr(sys, "frozen", False):
        return [sys.executable] + args
    return [sys.executable, "-m", "shortstudio.worker"] + args


def _run_child(job_id, args):
    """İşi ayrı işlemde çalıştırır; çökse bile bu program açık kalır."""
    j = pipeline.Job(job_id)
    plog = os.path.join(j.dir, "islem-log.txt")
    env = dict(os.environ, KMP_DUPLICATE_LIB_OK="TRUE", PYTHONIOENCODING="utf-8",
               PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    awake.enter()
    t0 = time.time()
    try:
        with open(plog, "a", encoding="utf-8") as out:
            p = subprocess.Popen(_child_cmd(args), stdout=out, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, env=env, cwd=ROOT,
                                 creationflags=NO_WINDOW)
            rc = p.wait()
    finally:
        awake.leave()
    log.info("İş %s bitti (çıkış kodu %s, %.0f sn)", job_id, rc, time.time() - t0)
    if rc != 0:
        tail = ""
        try:
            with open(plog, encoding="utf-8", errors="replace") as f:
                tail = f.read()[-4000:]
        except OSError:
            pass
        log.error("İş %s hata verdi. İşlem kaydının sonu:\n%s", job_id, tail)
        j = pipeline.Job(job_id)
        if j.state.get("status") != "hata":
            j.set(message="Hata: işlem beklenmedik şekilde durdu. Tekrar dene'ye bas; "
                          "yine olursa kayıt dosyasını gönder.", status="hata")
            j.save()


def _worker():
    while True:
        job_id, args = _work.get()
        try:
            _run_child(job_id, args)
        except Exception:
            log.error("İş sırasında hata:\n%s", traceback.format_exc())
            try:
                j = pipeline.Job(job_id)
                j.set(message="Hata: iş başlatılamadı. Kayıt dosyasını gönder.", status="hata")
                j.save()
            except Exception:
                pass
        _work.task_done()


threading.Thread(target=_worker, daemon=True).start()


def _queue_run(job_id):
    _work.put((job_id, ["--run-job", job_id]))


def _recover_jobs():
    """Program kapanınca yarım kalan işleri düzeltir."""
    for st in pipeline.list_jobs():
        try:
            j = pipeline.Job(st["id"])
            if st.get("status") in BUSY + ("bekliyor",):
                j.set(message="Program kapandığı için yarım kaldı. Tekrar dene'ye bas.",
                      status="hata")
                j.save()
            elif st.get("status") == "yükleniyor":
                j.set(message="Yükleme yarım kaldı. Aynı videoyu tekrar seçip başlatırsan "
                              "kaldığı yerden devam eder.")
                j.save()
        except Exception:
            log.warning("İş düzeltilemedi: %s", st.get("id"))


# ------------------------------------------------------------------ sayfalar
@app.get("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(WEB, name)


def _port():
    return request.host.split(":")[-1] if ":" in request.host else "80"


def _is_local():
    return request.remote_addr in ("127.0.0.1", "::1", "localhost")


@app.get("/api/info")
def info():
    urls = [f"http://{ip}:{_port()}" for ip in system.lan_ips()]
    return jsonify({
        "version": VERSION,
        "url": urls[0], "urls": urls,
        "local": _is_local(),
        "firewall_fix": system.can_fix_firewall() and _is_local(),
        "claude": claude_cli.available(),
        "whisper": pipeline.has_whisper(),
        "styles": [{"id": k, "name": v["name"]} for k, v in styles.STYLES.items()],
    })


@app.get("/api/ping")
def ping():
    return jsonify({"ok": True, "t": time.time()})


@app.get("/api/qr.png")
def qr():
    import qrcode
    img = qrcode.make(f"http://{system.lan_ip()}:{_port()}", box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


@app.post("/api/firewall")
def firewall():
    if not _is_local():
        abort(403)
    ok, msg = system.fix_firewall()
    log.info("Güvenlik duvarı izni: %s (%s)", ok, msg)
    return jsonify({"ok": ok, "message": msg})


# ------------------------------------------------------------------ yükleme
def _options(form):
    model = form.get("model", "")
    return {
        "mode": form.get("mode", "auto"),
        "count": max(1, min(5, int(form.get("count", 1) or 1))),
        "length": max(8, min(60, float(form.get("length", 20) or 20))),
        "style": form.get("style", styles.DEFAULT_STYLE),
        "title": (form.get("title") or "").strip()[:80],
        "note": (form.get("note") or "").strip()[:300],
        "claude": str(form.get("claude", "1")) == "1",
        "model": model if model in ("tiny", "base", "small") else "",
    }


def _ext(filename):
    ext = os.path.splitext(filename or "")[1].lower()
    return ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext or "") else ".mp4"


def _new_job():
    job_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    job = pipeline.Job(job_id)
    os.makedirs(job.dir, exist_ok=True)
    return job


def _lock_for(job_id):
    with _upload_locks_guard:
        return _upload_locks.setdefault(job_id, threading.Lock())


@app.post("/api/upload/start")
def upload_start():
    """Parça parça yüklemeyi başlatır. Aynı video (ad + boyut + tarih) daha önce yarım
    kaldıysa aynı işi döndürür, yükleme kaldığı yerden devam eder."""
    d = request.get_json(force=True, silent=True) or {}
    name = str(d.get("name") or "video.mp4")[:200]
    size = int(d.get("size") or 0)
    key = str(d.get("key") or "")[:300]
    if size <= 0:
        return jsonify({"error": "Video boş görünüyor"}), 400
    awake.touch()
    if key:
        for st in pipeline.list_jobs():
            up = st.get("upload") or {}
            if st.get("status") == "yükleniyor" and up.get("key") == key and up.get("size") == size:
                j = pipeline.Job(st["id"])
                j.state["options"] = _options(d)
                j.set(message="Yükleniyor")
                j.save()
                part = os.path.join(j.dir, up["part"])
                got = os.path.getsize(part) if os.path.exists(part) else 0
                log.info("Yükleme devam ediyor: %s (%s / %s bayt)", st["id"], got, size)
                return jsonify({"id": st["id"], "received": got})
    job = _new_job()
    ext = _ext(name)
    job.state.update({
        "source_name": "kaynak" + ext, "original_name": name,
        "upload": {"size": size, "key": key, "part": "kaynak" + ext + ".part"},
        "options": _options(d),
        "status": "yükleniyor", "message": "Yükleniyor",
    })
    job.save()
    open(os.path.join(job.dir, job.state["upload"]["part"]), "wb").close()
    log.info("Yükleme başladı: %s, %s (%.1f MB)", job.id, name, size / 1048576)
    return jsonify({"id": job.id, "received": 0})


def _upload_job(job_id):
    j = pipeline.Job(_safe(job_id))
    if not os.path.exists(j.state_path) or "upload" not in j.state:
        abort(404)
    return j


def _received(j):
    part = os.path.join(j.dir, j.state["upload"]["part"])
    if os.path.exists(part):
        return os.path.getsize(part)
    if os.path.exists(j.source):
        return os.path.getsize(j.source)
    return 0


@app.get("/api/upload/<job_id>")
def upload_status(job_id):
    j = _upload_job(job_id)
    return jsonify({"received": _received(j), "size": j.state["upload"]["size"],
                    "status": j.state["status"]})


@app.put("/api/upload/<job_id>")
def upload_chunk(job_id):
    j = _upload_job(job_id)
    if j.state.get("status") != "yükleniyor":
        return jsonify({"error": "Bu yükleme zaten bitmiş"}), 409
    total = j.state["upload"]["size"]
    part = os.path.join(j.dir, j.state["upload"]["part"])
    try:
        offset = int(request.args.get("offset", -1))
    except ValueError:
        offset = -1
    awake.touch()
    with _lock_for(j.id):
        cur = os.path.getsize(part) if os.path.exists(part) else 0
        if offset != cur:
            return jsonify({"error": "Yanlış yer", "received": cur}), 409
        want = request.content_length
        got = 0
        try:
            with open(part, "ab") as out:
                while True:
                    chunk = request.stream.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    got += len(chunk)
                    if cur + got > total:
                        raise ValueError("Video beklenenden büyük geldi")
            if want is not None and got != want:
                raise IOError(f"parça eksik geldi ({got}/{want})")
        except Exception as e:
            with open(part, "r+b") as f:  # yarım parçayı geri al
                f.truncate(cur)
            log.warning("Parça alınamadı %s @%s: %s", j.id, offset, e)
            if isinstance(e, OSError) and getattr(e, "errno", None) == 28:
                return jsonify({"error": "Bilgisayarda yer kalmadı"}), 507
            return jsonify({"error": f"Parça alınamadı: {e}", "received": cur}), 400
    return jsonify({"received": cur + got})


@app.post("/api/upload/<job_id>/finish")
def upload_finish(job_id):
    j = _upload_job(job_id)
    if j.state.get("status") != "yükleniyor":
        return jsonify({"id": j.id})  # zaten bitmiş (tekrar gönderilen istek)
    total = j.state["upload"]["size"]
    part = os.path.join(j.dir, j.state["upload"]["part"])
    with _lock_for(j.id):
        if not os.path.exists(part):
            return jsonify({"error": "Yüklenen dosya bulunamadı"}), 409
        got = os.path.getsize(part)
        if got != total:
            return jsonify({"error": "Yükleme eksik", "received": got}), 409
        os.replace(part, j.source)
    j.set(0, "Sırada bekliyor", "sırada")
    j.save()
    log.info("Video alındı: %s (%.1f MB)", j.state.get("original_name"), total / 1048576)
    _queue_run(j.id)
    return jsonify({"id": j.id})


@app.post("/api/upload")
def upload():
    """Eski arayüzler için tek parça yükleme (ham gövde ya da çok parçalı form)."""
    raw = not (request.content_type or "").startswith("multipart/")
    form = request.args if raw else request.form
    if raw:
        filename = form.get("name", "video.mp4")
    else:
        f = request.files.get("video")
        if not f or not f.filename:
            return jsonify({"error": "Video seçilmedi"}), 400
        filename = f.filename
    job = _new_job()
    name = "kaynak" + _ext(filename)
    dst = os.path.join(job.dir, name)
    awake.touch()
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
    job.state.update({"source_name": name, "original_name": filename, "options": _options(form),
                      "status": "sırada", "message": "Sırada bekliyor"})
    job.save()
    _queue_run(job.id)
    return jsonify({"id": job.id})


@app.errorhandler(Exception)
def on_error(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    log.error("İstek hatası %s:\n%s", request.path, traceback.format_exc())
    return jsonify({"error": str(e)}), 500


# ------------------------------------------------------------------ işler
@app.get("/api/jobs")
def jobs():
    out = []
    for st in pipeline.list_jobs():
        st = dict(st)
        st["can_retry"] = st.get("status") == "hata" and os.path.exists(
            os.path.join(pipeline.JOBS_DIR, st["id"], st.get("source_name") or "-"))
        out.append(st)
    return jsonify(out)


@app.get("/api/job/<job_id>")
def job(job_id):
    j = pipeline.Job(_safe(job_id))
    if not os.path.exists(j.state_path):
        abort(404)
    return jsonify(j.state)


@app.post("/api/job/<job_id>/clip/<int:k>")
def edit(job_id, k):
    j = pipeline.Job(_safe(job_id))
    if not os.path.exists(j.state_path) or k >= len(j.state.get("clips") or []):
        abort(404)
    if j.state.get("status") in BUSY:
        return jsonify({"error": "Önceki iş bitmeden değiştirilemez"}), 409
    data = request.get_json(force=True) or {}
    with open(os.path.join(j.dir, "edit.json"), "w", encoding="utf-8") as f:
        json.dump({"title": data.get("title"), "labels": data.get("labels"),
                   "style": data.get("style")}, f, ensure_ascii=False)
    j.set(message="Sırada bekliyor", status="sırada")
    j.save()
    _work.put((j.id, ["--edit-job", j.id, str(k)]))
    return jsonify({"ok": True})


@app.post("/api/job/<job_id>/retry")
def retry(job_id):
    j = pipeline.Job(_safe(job_id))
    if not os.path.exists(j.state_path):
        abort(404)
    if j.state.get("status") in BUSY:
        return jsonify({"ok": True})
    if not j.state.get("source_name") or not os.path.exists(j.source):
        return jsonify({"error": "Video dosyası yok, tekrar yükle"}), 409
    j.state.pop("warning", None)
    j.set(0, "Sırada bekliyor", "sırada")
    j.save()
    _queue_run(j.id)
    return jsonify({"ok": True})


@app.post("/api/job/<job_id>/delete")
def delete(job_id):
    j = pipeline.Job(_safe(job_id))
    if j.state.get("status") in BUSY:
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


# ------------------------------------------------------------------ başlatma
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


def _port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _already_running(port):
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=3) as r:
            return b"styles" in r.read()
    except Exception:
        return False


def serve(port=8765, open_browser=True):
    _disable_quickedit()
    local = f"http://localhost:{port}"
    if not _port_free(port):
        if _already_running(port):
            print("\n  Saklaz Short Studio zaten açık, tarayıcıda açıyorum.")
            if open_browser:
                __import__("webbrowser").open(local)
            time.sleep(3)
            return
        raise RuntimeError(f"{port} numaralı kapı başka bir program tarafından kullanılıyor")
    ips = system.lan_ips()
    print(f"\n  Saklaz Short Studio {VERSION} çalışıyor")
    print(f"  Bu bilgisayarda: {local}")
    print(f"  Telefondan (aynı Wi-Fi): http://{ips[0]}:{port}")
    for ip in ips[1:]:
        print(f"      olmazsa: http://{ip}:{port}")
    print("  Bu pencereyi kapatma, kapatınca program durur.")
    print(f"  Kayıt dosyası: {LOG_PATH}\n")
    log.info("Program başladı, sürüm %s, adresler %s", VERSION, ", ".join(ips))
    _recover_jobs()
    if system.can_fix_firewall():
        ok = system.firewall_rule_exists()
        log.info("Güvenlik duvarı kuralı: %s", {True: "var", False: "yok", None: "bilinmiyor"}[ok])
        if ok is False:
            print("  Telefon bağlanamazsa bilgisayardaki sayfada 'Telefon bağlanamıyor mu?'"
                  " kısmından izin ver.\n")
    if open_browser:
        threading.Timer(1.2, lambda: __import__("webbrowser").open(local)).start()
    from waitress import serve as wserve
    # parçalar 8 MB; yavaş telefon bağlantısı için uzun bekleme
    wserve(app, host="0.0.0.0", port=port, threads=8,
           max_request_body_size=64 * 1024 ** 3, channel_timeout=900)
