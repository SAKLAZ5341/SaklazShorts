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


def main(argv):
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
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
