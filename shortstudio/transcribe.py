"""Konuşmayı kelime kelime zamanlı yazıya çevirir (faster-whisper, yerel, ücretsiz).

Model ilk kullanımda bir kez indirilir ve bilgisayarda saklanır.
"""
import json
import os
import subprocess
import tempfile

from .ffmpeg import ffmpeg_bin, NO_WINDOW

MODEL_DIR = os.path.join(os.path.expanduser("~"), ".saklaz-short", "models")


def extract_wav(src, dst):
    subprocess.run([ffmpeg_bin(), "-v", "error", "-y", "-i", src, "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", dst], check=True, creationflags=NO_WINDOW)


def transcribe(src, model_size="small", language="tr", progress=None):
    """Dönüş: {"language":..., "words":[{"w","s","e","p"}]}"""
    # Windows'ta iki ayrı OpenMP kütüphanesi yüklenince programı kapatmasın
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
    from faster_whisper import WhisperModel  # ağır içe aktarma, gerektiğinde

    os.makedirs(MODEL_DIR, exist_ok=True)
    # Ekran kartı (CUDA) yolu, eksik NVIDIA dosyaları olan bilgisayarlarda işlemi
    # aniden kapatabiliyor. İşlemci yolu her bilgisayarda çalışır.
    device, ctype = "cpu", "int8"
    if os.environ.get("SAKLAZ_GPU") == "1":
        try:
            import ctranslate2
            if ctranslate2.get_cuda_device_count() > 0:
                device, ctype = "cuda", "float16"
        except Exception:
            pass
    model = WhisperModel(model_size, device=device, compute_type=ctype, download_root=MODEL_DIR)
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "a.wav")
        extract_wav(src, wav)
        segments, info = model.transcribe(
            wav, language=language or None, word_timestamps=True, vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300}, beam_size=5,
            condition_on_previous_text=False)
        words = []
        dur = info.duration or 1
        for seg in segments:
            for w in seg.words or []:
                t = w.word.strip()
                if t:
                    words.append({"w": t, "s": round(w.start, 3), "e": round(w.end, 3),
                                  "p": round(w.probability, 3)})
            if progress:
                progress(min(0.99, seg.end / dur))
    return {"language": info.language, "words": words}


def speech_amount(tr, duration):
    """Videonun ne kadarında konuşma var (0-1)."""
    if not tr or not tr.get("words") or duration <= 0:
        return 0.0
    spoken = sum(max(0.0, w["e"] - w["s"]) for w in tr["words"])
    return spoken / duration


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)
