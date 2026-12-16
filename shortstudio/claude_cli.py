"""İsteğe bağlı Claude desteği: bilgisayarda Claude Code kuruluysa onun komut satırını
(`claude -p`) kullanıcının kendi aboneliğiyle çağırır. API anahtarı gerekmez.
Kurulu değilse ya da hata verirse None döner ve program kendi yöntemiyle devam eder.
"""
import json
import os
import re
import shutil
import subprocess

from .ffmpeg import ffmpeg_bin, NO_WINDOW


def claude_bin():
    return shutil.which("claude")


def available():
    return claude_bin() is not None


def _extract_json(text):
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
        if m:
            text = m.group(1)
    try:
        return json.loads(text)
    except Exception:
        return None


def ask(prompt, cwd, allow_read=False, timeout=240):
    exe = claude_bin()
    if not exe:
        return None
    cmd = [exe, "-p", prompt, "--output-format", "json"]
    if allow_read:
        cmd += ["--allowedTools", "Read"]
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           timeout=timeout, creationflags=NO_WINDOW)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    try:
        out = json.loads(r.stdout)
        text = out.get("result", "")
    except Exception:
        text = r.stdout
    return _extract_json(text)


def keyframes(src, times, outdir):
    os.makedirs(outdir, exist_ok=True)
    names = []
    for i, t in enumerate(times):
        name = f"kare{i + 1}.jpg"
        subprocess.run([ffmpeg_bin(), "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", src,
                        "-frames:v", "1", "-vf", "scale=480:-2", os.path.join(outdir, name)],
                       creationflags=NO_WINDOW)
        names.append(name)
    return names


def montage_texts(src, segments, workdir, hint=""):
    """Sahne karelerine bakıp başlık ve sahne etiketleri ister.
    Dönüş: {"title": str, "labels": [str|None, ...]} ya da None"""
    if not available():
        return None
    times = [(s["a"] + s["b"]) / 2 for s in segments]
    names = keyframes(src, times, workdir)
    prompt = (
        "Bir dikey kısa video (YouTube Shorts / Reels) hazırlıyorum. Bu klasördeki "
        + ", ".join(names)
        + " dosyaları videodaki sahnelerin sırayla birer karesi. Hepsini Read aracıyla aç ve bak.\n"
        + (f"Videoyu çeken kişinin notu: {hint}\n" if hint else "")
        + "1) Videonun en başında görünecek, en fazla 6 kelimelik, merak uyandıran Türkçe bir başlık yaz.\n"
        "2) Her sahne için ekranda gösterilecek en fazla 3 kelimelik Türkçe etiket yaz. "
        "Söylenecek önemli bir şey yoksa o sahne için null yaz. Etiketlerin en az yarısı null olsun.\n"
        "Gördüğün şeyden emin değilsen genel ve doğru kal, uydurma.\n"
        f'Sadece JSON dön: {{"title": "...", "labels": [{len(names)} eleman]}}'
    )
    res = ask(prompt, workdir, allow_read=True)
    if not isinstance(res, dict):
        return None
    labels = res.get("labels") or []
    labels = (list(labels) + [None] * len(names))[:len(names)]
    return {"title": str(res.get("title") or "").strip(), "labels": labels}


def speech_picks(tr, n, min_len, max_len, workdir):
    """Konuşma metninden en iyi n bölümü seçtirir.
    Dönüş: [{"a","b","title","emph":[...]}] ya da None"""
    if not available() or not tr.get("words"):
        return None
    lines, cur, t0 = [], [], None
    for w in tr["words"]:
        if t0 is None:
            t0 = w["s"]
        cur.append(w["w"])
        if w["w"][-1:] in ".?!" or len(cur) >= 18:
            lines.append(f"[{t0:.1f}-{w['e']:.1f}] {' '.join(cur)}")
            cur, t0 = [], None
    if cur:
        lines.append(f"[{t0:.1f}-{tr['words'][-1]['e']:.1f}] {' '.join(cur)}")
    with open(os.path.join(workdir, "konusma.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    prompt = (
        "konusma.txt dosyasında bir videonun zaman damgalı konuşma metni var (saniye). Read ile oku.\n"
        f"Bu videodan {n} adet dikey kısa video çıkaracağım. Her biri {min_len}-{max_len} saniye olsun, "
        "tek başına anlaşılır olsun, güçlü bir cümleyle başlasın ve cümle bitiminde bitsin. "
        "En ilgi çekici, en değerli bölümleri seç; birbiriyle çakışmasın.\n"
        "Her biri için en fazla 6 kelimelik Türkçe başlık ve altyazıda vurgulanacak 2-4 anahtar kelime "
        "(metinde geçtiği gibi) ver.\n"
        'Sadece JSON dön: [{"a": başlangıç, "b": bitiş, "title": "...", "emph": ["..."]}]'
    )
    res = ask(prompt, workdir, allow_read=True)
    if not isinstance(res, list):
        return None
    out = []
    for p in res[:n]:
        try:
            a, b = float(p["a"]), float(p["b"])
        except Exception:
            continue
        if b - a >= 8:
            out.append({"a": a, "b": b, "title": str(p.get("title") or ""),
                        "emph": [str(x) for x in (p.get("emph") or [])]})
    return out or None
