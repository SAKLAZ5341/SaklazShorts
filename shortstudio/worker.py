"""Short hazırlama işini ayrı bir işlemde çalıştırır.

Kurgu, konuşma tanıma ya da FFmpeg sırasında bir şey çökerse sadece bu işlem kapanır;
arayüzü sunan ana program açık kalır ve işi "hata" olarak işaretler.

Kullanım (ana program kendisi çağırır):
    --run-job <iş-no>
    --edit-job <iş-no> <short-sırası>   (değişiklikler iş klasöründeki edit.json'da)
"""
import json
import os
import sys
import time
import traceback


def self_check():
    """Kurulumun parçaları yerinde mi (derleme sırasında denetlenir)."""
    import cv2
    import numpy
    from . import analysis, ffmpeg
    ok = True
    print("opencv", cv2.__version__, "numpy", numpy.__version__)
    face = analysis._face_cascade()
    print("yüz bulucu:", "var" if face else "YOK")
    ok &= bool(face)
    print("ffmpeg:", ffmpeg.ffmpeg_bin())
    try:
        import faster_whisper  # noqa: F401
        import ctranslate2
        print("ctranslate2", ctranslate2.__version__)
    except Exception as e:
        print("konuşma tanıma YOK:", e)
        ok = False
    return 0 if ok else 1


def main(argv):
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
    if argv and argv[0] == "--self-check":
        return self_check()
    from . import pipeline

    if len(argv) < 2:
        print("eksik bağımsız değişken", file=sys.stderr)
        return 2
    action, job_id = argv[0], argv[1]
    print(time.strftime("%Y-%m-%d %H:%M:%S"), action, job_id, flush=True)
    job = pipeline.Job(job_id)
    try:
        if action == "--run-job":
            job.run()
        elif action == "--edit-job":
            k = int(argv[2])
            with open(os.path.join(job.dir, "edit.json"), encoding="utf-8") as f:
                data = json.load(f)
            job.edit_clip(k, title=data.get("title"), labels=data.get("labels"),
                          style=data.get("style"))
        else:
            print("bilinmeyen işlem", action, file=sys.stderr)
            return 2
    except Exception:
        traceback.print_exc()
        return 1
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "bitti", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
