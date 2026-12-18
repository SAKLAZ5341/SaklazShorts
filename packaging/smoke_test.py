"""Derlenmiş programı gerçek Windows'ta baştan sona dener (GitHub Actions'ta çalışır).

    python packaging/smoke_test.py <SaklazShortStudio.exe> <ffmpeg.exe>

1. Programı açar, sayfa ve bilgi adresi cevap veriyor mu bakar.
2. Test videosunu parça parça yükler; yanlış yerden gelen parça ve kopup yeniden
   başlayan yükleme (aynı video tekrar başlatılınca kaldığı yerden devam) denenir.
3. Short hazırlanmasını bekler (ayrı işlemde, konuşma tanıma modeli dahil), sonucu indirir.
4. Bozuk bir video yükler: iş "hata" olmalı, program açık kalmalı.
5. Düzenleme (başlık değiştirip yeniden hazırlama) çalışıyor mu bakar.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"


def call(method, path, body=None, ctype=None, timeout=60):
    req = urllib.request.Request(BASE + path, data=body, method=method)
    if ctype:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            return r.status, (json.loads(data) if data[:1] in (b"{", b"[") else data)
    except urllib.error.HTTPError as e:
        data = e.read()
        try:
            return e.code, json.loads(data)
        except Exception:
            return e.code, data


def jcall(method, path, obj):
    return call(method, path, json.dumps(obj).encode(), "application/json")


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ok:", msg, flush=True)


def wait_job(job_id, want=("hazır", "hata"), limit=1500):
    t0 = time.time()
    last = None
    while time.time() - t0 < limit:
        st, d = call("GET", f"/api/job/{job_id}")
        if st == 200:
            if d.get("message") != last:
                last = d.get("message")
                print(f"    [{time.time() - t0:5.0f} sn] {d.get('status')}: {last}", flush=True)
            if d.get("status") in want:
                return d
        time.sleep(2)
    raise AssertionError(f"iş {job_id} zamanında bitmedi")


def upload(path, name, opts, interrupt=False, chunk=1024 * 1024):
    size = os.path.getsize(path)
    key = f"{name}|{size}|12345"
    st, r = jcall("POST", "/api/upload/start", dict(opts, name=name, size=size, key=key))
    check(st == 200 and r["received"] == 0, f"yükleme başladı ({name})")
    jid = r["id"]
    with open(path, "rb") as f:
        data = f.read()
    off = 0
    sent = 0
    while off < size:
        if interrupt and sent == 2:
            # yanlış yerden parça: reddedilmeli, doğru yeri söylemeli
            st, r = call("PUT", f"/api/upload/{jid}?offset={off + 5}", data[off:off + 10],
                         "application/octet-stream")
            check(st == 409 and r["received"] == off, "yanlış yerden gelen parça reddedildi")
            # tekrar gönderilen eski parça da reddedilmeli
            st, r = call("PUT", f"/api/upload/{jid}?offset=0", data[:chunk], "application/octet-stream")
            check(st == 409 and r["received"] == off, "tekrar gelen eski parça reddedildi")
            # yükleme kopmuş gibi baştan başlat: aynı iş, kaldığı yer dönmeli
            st, r = jcall("POST", "/api/upload/start", dict(opts, name=name, size=size, key=key))
            check(st == 200 and r["id"] == jid and r["received"] == off,
                  "aynı video tekrar başlatılınca kaldığı yerden devam ediyor")
            # bitmeden "bitir" denirse reddedilmeli
            st, r = call("POST", f"/api/upload/{jid}/finish", b"")
            check(st == 409, "eksik yükleme bitirilemiyor")
            interrupt = False
        st, r = call("PUT", f"/api/upload/{jid}?offset={off}", data[off:off + chunk],
                     "application/octet-stream")
        if st != 200:
            raise AssertionError(f"parça gönderilemedi: {st} {r}")
        off = r["received"]
        sent += 1
    st, r = call("POST", f"/api/upload/{jid}/finish", b"")
    check(st == 200, f"yükleme bitti ({sent} parça)")
    st, r = call("POST", f"/api/upload/{jid}/finish", b"")
    check(st == 200, "bitir isteği iki kez gelse de sorun yok")
    return jid


def main(exe, ffmpeg):
    home = os.path.join(os.path.expanduser("~"), ".saklaz-short")
    td = tempfile.mkdtemp()
    video = os.path.join(td, "deneme.mp4")
    subprocess.run([ffmpeg, "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=14",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=14",
                    "-c:v", "libx264", "-b:v", "6M", "-c:a", "aac", "-shortest", video], check=True)
    print("test videosu:", os.path.getsize(video) // 1024, "KB")
    bad = os.path.join(td, "bozuk.mp4")
    with open(bad, "wb") as f:
        f.write(os.urandom(3 * 1024 * 1024))

    r = subprocess.run([exe, "--self-check"], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    print(r.stdout, r.stderr)
    check(r.returncode == 0, "kurulumun parçaları yerinde (görüntü, yüz bulucu, konuşma tanıma)")

    proc = subprocess.Popen([exe, "--no-browser", "--port", str(PORT)])
    ok = False
    try:
        for _ in range(90):
            try:
                st, d = call("GET", "/api/info", timeout=5)
                if st == 200:
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            raise AssertionError("program açılmadı")
        print(json.dumps(d, ensure_ascii=False))
        check(d.get("version"), "sürüm " + str(d.get("version")))
        st, page = call("GET", "/")
        check(st == 200 and b"sendVideo" in page, "sayfa açılıyor")
        st, _ = call("GET", "/static/uyanik.mp4")
        check(st == 200, "ekranı açık tutma videosu var")

        # konuşma tanıma modeli küçük olanla denenir (ayrı işlemde yükleniyor mu)
        jid = upload(video, "deneme.mp4", {"count": 1, "length": 15, "mode": "auto", "claude": "0",
                                           "model": "tiny"}, interrupt=True)
        d = wait_job(jid)
        check(d["status"] == "hazır", f"short hazırlandı ({d.get('message')}) {d.get('warning', '')}")
        clip = d["clips"][0]
        st, data = call("GET", f"/media/{jid}/{clip['file']}?dl=1", timeout=120)
        check(st == 200 and len(data) > 100_000, f"short indirildi ({len(data) // 1024} KB)")

        st, _ = jcall("POST", f"/api/job/{jid}/clip/0", {"title": "Yeni başlık denemesi"})
        check(st == 200, "düzenleme sıraya alındı")
        d = wait_job(jid)
        check(d["status"] == "hazır" and d["clips"][0]["plan"]["title"] == "Yeni başlık denemesi",
              "düzenlenmiş short hazırlandı")

        bid = upload(bad, "bozuk.mp4", {"count": 1, "mode": "montage", "claude": "0"})
        d = wait_job(bid, limit=300)
        check(d["status"] == "hata", f"bozuk video hata verdi: {d.get('message')}")
        st, _ = call("GET", "/api/info")
        check(st == 200, "bozuk videodan sonra program hâlâ açık")
        st, js = call("GET", "/api/jobs")
        check(st == 200 and any(j["id"] == bid and j.get("can_retry") for j in js),
              "hatalı işte 'Tekrar dene' görünüyor")
        ok = True
    finally:
        if not ok:
            print("\n----- log.txt -----")
            try:
                print(open(os.path.join(home, "log.txt"), encoding="utf-8", errors="replace").read()[-8000:])
            except Exception as e:
                print(e)
            jobs = os.path.join(home, "jobs")
            for j in (os.listdir(jobs) if os.path.isdir(jobs) else []):
                p = os.path.join(jobs, j, "islem-log.txt")
                if os.path.exists(p):
                    print(f"\n----- {j} islem-log.txt -----")
                    print(open(p, encoding="utf-8", errors="replace").read()[-6000:])
        proc.kill()
    print("\nTÜM DENEMELER GEÇTİ")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
