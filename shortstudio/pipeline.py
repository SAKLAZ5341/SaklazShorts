"""Bir videodan short'lara giden tüm akış: incele, (konuşma varsa) yazıya dök,
en iyi bölümleri seç, başlık ve etiketleri hazırla, kurgula."""
import json
import os
import threading
import time

from . import analysis, planner, render, claude_cli
from .render import Timeline

APP_DIR = os.path.join(os.path.expanduser("~"), ".saklaz-short")
JOBS_DIR = os.path.join(APP_DIR, "jobs")


def has_whisper():
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def labels_for(clip, texts):
    """Etiket metinlerini sahnelerin çıkış zamanına yerleştirir."""
    tl = Timeline(clip["segments"])
    out = []
    for s, txt in zip(tl.segs, texts):
        if not txt:
            continue
        L = s["o1"] - s["o0"]
        if L < 1.2:
            continue
        out.append({"text": str(txt)[:28], "t0": round(s["o0"] + 0.15, 2),
                    "t1": round(s["o1"] - min(0.35, L * 0.2), 2)})
    return out


def _read_json(path, tries=20):
    """Windows'ta dosya o anda başka bir işlem tarafından değiştiriliyorsa kısa
    bekleyip tekrar dener."""
    for i in range(tries):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (PermissionError, json.JSONDecodeError):
            if i == tries - 1:
                raise
            time.sleep(0.05)


class Job:
    def __init__(self, job_id):
        self.id = job_id
        self.dir = os.path.join(JOBS_DIR, job_id)
        self.state_path = os.path.join(self.dir, "job.json")
        self._last_save = 0.0
        if os.path.exists(self.state_path):
            self.state = _read_json(self.state_path)
        else:
            self.state = {"id": job_id, "status": "bekliyor", "progress": 0, "message": "",
                          "clips": [], "created": time.time()}

    # --------------------------------------------------------------- kayıt
    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        tmp = f"{self.state_path}.{os.getpid()}-{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)
        # Windows: arayüz dosyayı okurken yerine yazmak "erişim engellendi" verir,
        # kısa aralıklarla tekrar dene
        for i in range(60):
            try:
                os.replace(tmp, self.state_path)
                break
            except PermissionError:
                if i == 59:
                    raise
                time.sleep(0.05)
        self._last_save = time.time()

    def set(self, progress=None, message=None, status=None):
        changed = False
        if progress is not None:
            self.state["progress"] = round(float(progress), 3)
        if message is not None and message != self.state.get("message"):
            self.state["message"] = message
            changed = True
        if status is not None and status != self.state.get("status"):
            self.state["status"] = status
            changed = True
        # sadece ilerleme değiştiyse diske en fazla saniyede iki kez yaz
        if changed or time.time() - self._last_save > 0.5:
            self.save()

    @property
    def source(self):
        return os.path.join(self.dir, self.state["source_name"])

    def _analysis(self):
        p = os.path.join(self.dir, "analysis.json")
        if os.path.exists(p):
            return _read_json(p)
        return None

    # --------------------------------------------------------------- ana akış
    def run(self):
        o = self.state["options"]
        try:
            self.set(0.01, "Video inceleniyor", "çalışıyor")
            an = analysis.analyze(self.source, progress=lambda p: self.set(0.01 + 0.14 * p))
            analysis.save(an, os.path.join(self.dir, "analysis.json"))
            dur = an["meta"]["duration"]

            tr, speech = None, 0.0
            if o.get("mode") in ("auto", "speech") and an["meta"].get("has_audio") and has_whisper():
                self.set(0.15, "Konuşma yazıya dökülüyor")
                from . import transcribe
                try:
                    tr = transcribe.transcribe(self.source, model_size=o.get("model") or "small",
                                               progress=lambda p: self.set(0.15 + 0.2 * p))
                    with open(os.path.join(self.dir, "transcript.json"), "w", encoding="utf-8") as f:
                        json.dump(tr, f, ensure_ascii=False)
                    speech = transcribe.speech_amount(tr, dur)
                except Exception as e:  # model inemedi vb.: konuşmasız kurguya geç
                    self.state["warning"] = f"Konuşma yazıya dökülemedi: {e}"
                    tr = None
            mode = o.get("mode", "auto")
            if mode == "auto":
                mode = "speech" if speech > 0.25 else "montage"
            self.state["detected_mode"] = mode
            n = int(o.get("count", 1))
            style = o.get("style", "sanayi")
            use_claude = o.get("claude", True) and claude_cli.available()

            self.set(0.36, "En iyi anlar seçiliyor")
            if mode == "speech" and tr and tr.get("words"):
                picks = None
                if use_claude:
                    self.set(0.37, "Claude en iyi anları seçiyor")
                    picks = claude_cli.speech_picks(tr, n, int(o.get("min_len", 20)),
                                                    int(o.get("max_len", 55)), self.dir)
                clips = planner.plan_speech(self.source, an, tr, n=n,
                                            min_len=int(o.get("min_len", 20)),
                                            max_len=int(o.get("max_len", 55)),
                                            style=style, claude=picks)
            else:
                target = float(o.get("length", 20))
                clips = planner.plan_montage(self.source, an, n=n, target=target, style=style,
                                             title=o.get("title", ""))
                for c in clips:
                    texts = None
                    if use_claude:
                        self.set(0.38, "Claude sahnelere bakıp yazıları hazırlıyor")
                        texts = claude_cli.montage_texts(self.source, c["segments"],
                                                         os.path.join(self.dir, "kareler-" + c["name"]),
                                                         hint=o.get("note", ""))
                    if texts:
                        if not c["title"]:
                            c["title"] = texts["title"]
                        c["labels"] = labels_for(c, texts["labels"])
            if o.get("title") and mode == "speech":
                clips[0]["title"] = o["title"]
            if not clips:
                raise RuntimeError("Videoda kullanılabilir bir bölüm bulunamadı")

            self.state["clips"] = [{"plan": c, "file": None, "thumb": None, "duration":
                                    round(planner.out_duration(c), 1)} for c in clips]
            self.save()
            self.render_all(an)
            self.set(1.0, "Hazır", "hazır")
        except Exception as e:  # kullanıcıya anlaşılır hata
            import subprocess
            if isinstance(e, subprocess.CalledProcessError) and self.state["progress"] < 0.05:
                msg = "Hata: video dosyası okunamadı. Dosya bozuk ya da tam yüklenmemiş olabilir."
            else:
                msg = f"Hata: {str(e)[:200]}"
            self.set(message=msg, status="hata")
            self.save()
            raise

    def render_all(self, an=None, only=None):
        an = an or self._analysis()
        clips = self.state["clips"]
        idx = [only] if only is not None else range(len(clips))
        for k in idx:
            c = clips[k]
            base, span = 0.4 + 0.6 * (k / len(clips)), 0.6 / len(clips)
            if only is not None:
                base, span = 0.0, 1.0
            out = os.path.join(self.dir, f"{c['plan']['name']}-{int(time.time())}.mp4")

            def prog(p, msg, k=k):
                self.set(base + span * p, f"Short {k + 1}/{len(clips)}: {msg}")
            render.render(c["plan"], out, analysis=an, progress=prog,
                          workdir=os.path.join(self.dir, "tmp"))
            thumb = out[:-4] + ".jpg"
            render.thumbnail(out, thumb)
            for old in (c.get("file"), c.get("thumb")):
                if old and os.path.exists(os.path.join(self.dir, old)):
                    try:
                        os.remove(os.path.join(self.dir, old))
                    except OSError:
                        pass
            c["file"], c["thumb"] = os.path.basename(out), os.path.basename(thumb)
            c["duration"] = round(planner.out_duration(c["plan"]), 1)
            self.save()

    def edit_clip(self, k, title=None, labels=None, style=None):
        c = self.state["clips"][k]["plan"]
        if title is not None:
            c["title"] = title.strip()
        if style:
            c["style"] = style
        if labels is not None:
            c["labels"] = [lb for lb in labels if lb.get("text", "").strip()]
        self.set(0.0, "Yeniden hazırlanıyor", "çalışıyor")
        try:
            self.render_all(only=k)
            self.set(1.0, "Hazır", "hazır")
        except Exception as e:
            self.set(message=f"Hata: {str(e)[:200]}", status="hata")
            self.save()
            raise


def list_jobs():
    if not os.path.isdir(JOBS_DIR):
        return []
    out = []
    for d in os.listdir(JOBS_DIR):
        if os.path.exists(os.path.join(JOBS_DIR, d, "job.json")):
            try:
                out.append(Job(d).state)
            except Exception:  # bozuk ya da o an okunamayan iş listeyi bozmasın
                continue
    return sorted(out, key=lambda s: s.get("created", 0), reverse=True)
