"""Kurgu planı: hangi parçalar alınacak, hız, başlık, etiketler, vurgu kelimeleri.

İki mod:
- konuşma: en iyi konuşma anları seçilir, sessiz boşluklar kesilir, altyazı eklenir.
- montaj (konuşmasız videolar): titreyen/bulanık kamera hareketleri atılır,
  net ve sabit çekimler seçilir, uzun çekimler hızlandırılır, geçiş efektleri eklenir.
"""
import re
import statistics

from .analysis import SAMPLE_FPS
from .gfx import tr_upper, tr_lower

HOOK_WORDS = {
    "neden", "nasıl", "asla", "sakın", "sır", "sırrı", "hiç", "dikkat", "kimse", "gerçek",
    "gerçekten", "hata", "para", "inanamayacaksınız", "bilmiyordu", "önemli", "en", "ilk",
    "son", "yanlış", "doğru", "kolay", "hızlı", "ucuz", "pahalı", "bedava", "tehlike",
    "tehlikeli", "inanılmaz", "çok", "işte", "bakın", "bakın", "şimdi", "mutlaka",
}
FILLERS = {"ııı", "ıı", "ı", "eee", "ee", "ehh", "hmm", "ımm", "aaa", "eh", "ah"}


def _clean(w):
    return re.sub(r"[^\wçğıöşüÇĞİÖŞÜ%'-]", "", w)


# ---------------------------------------------------------------- konuşma modu
def sentences(words, gap=0.7):
    out, cur = [], []
    for i, w in enumerate(words):
        if cur and (w["s"] - words[i - 1]["e"] > gap):
            out.append(cur)
            cur = []
        cur.append(i)
        if re.search(r"[.!?…]$", w["w"]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _window_score(words, sent, feats, i0, i1):
    idx = [k for s in sent[i0:i1 + 1] for k in s]
    a, b = words[idx[0]]["s"], words[idx[-1]]["e"]
    dur = max(0.1, b - a)
    n = len(idx)
    spoken = sum(words[k]["e"] - words[k]["s"] for k in idx)
    density = n / dur
    first = [_clean(tr_lower(words[k]["w"])) for k in sent[i0]]
    hook = 0.0
    if any(w in HOOK_WORDS for w in first):
        hook += 1.0
    if words[sent[i0][-1]]["w"].endswith("?"):
        hook += 1.0
    if any(re.search(r"\d", words[k]["w"]) for k in sent[i0]):
        hook += 0.6
    if len(sent[i0]) <= 12:
        hook += 0.4
    ends = 1.0 if re.search(r"[.!?…]$", words[idx[-1]]["w"]) else 0.0
    dbs = [f["db"] for f in feats if a <= f["t"] <= b]
    energy = statistics.pstdev(dbs) if len(dbs) > 2 else 0
    conf = statistics.mean(words[k].get("p", 0.8) for k in idx)
    return (min(density, 3.5) * 1.2 + spoken / dur * 2 + hook * 1.5 + ends + energy * 0.15
            + conf), a, b


def pick_speech_clips(tr, an, n=3, min_len=20, max_len=55, target=38):
    words = tr["words"]
    sent = sentences(words)
    cands = []
    for i0 in range(len(sent)):
        for i1 in range(i0, len(sent)):
            a = words[sent[i0][0]]["s"]
            b = words[sent[i1][-1]]["e"]
            d = b - a
            if d > max_len:
                break
            if d < min_len:
                continue
            sc, a, b = _window_score(words, sent, an["feats"], i0, i1)
            sc -= abs(d - target) / 25
            cands.append((sc, a, b, i0, i1))
    cands.sort(reverse=True)
    chosen = []
    for c in cands:
        if all(c[2] <= o[1] or c[1] >= o[2] for o in chosen):
            chosen.append(c)
        if len(chosen) >= n:
            break
    if not chosen and words:  # video kısa: hepsini al
        chosen = [(0, words[0]["s"], words[-1]["e"], 0, len(sent) - 1)]
    chosen.sort(key=lambda c: c[1])
    return [(c[1], c[2], c[3], c[4]) for c in chosen]


def speech_segments(words, a, b, max_gap=0.30, pad=0.08, drop_fillers=True):
    """Boşlukları keserek tutulacak parçalar."""
    ws = [w for w in words if w["s"] >= a - 0.01 and w["e"] <= b + 0.01]
    if drop_fillers:
        ws = [w for w in ws if _clean(tr_lower(w["w"])) not in FILLERS]
    segs = []
    for w in ws:
        s, e = max(a - pad, w["s"] - pad), w["e"] + pad
        if segs and s - segs[-1][1] <= max_gap:
            segs[-1][1] = max(segs[-1][1], e)
        else:
            segs.append([s, e])
    return [{"a": round(s, 3), "b": round(e, 3), "speed": 1.0} for s, e in segs], ws


def pick_emphasis(ws, feats, per_sentence=1):
    """Her cümleden en güçlü kelime (sayı, kanca kelimesi, uzun ve vurgulu)."""
    out = set()
    sent = sentences(ws)
    for s in sent:
        best, bs = None, 0
        for k in s:
            w = _clean(tr_lower(ws[k]["w"]))
            if len(w) < 3:
                continue
            sc = 0
            if re.search(r"\d", w):
                sc += 3
            if w in HOOK_WORDS:
                sc += 2
            sc += min(len(w), 10) / 5
            db = [f["db"] for f in feats if ws[k]["s"] <= f["t"] <= ws[k]["e"] + 0.25]
            if db:
                sc += (max(db) + 30) / 10
            if sc > bs:
                best, bs = k, sc
        if best is not None and bs > 2.2:
            out.add(best)
    return out


def default_title(ws, max_words=7):
    if not ws:
        return ""
    sent = sentences(ws)
    first = [ws[k]["w"] for k in sent[0]]
    t = " ".join(first[:max_words])
    return re.sub(r"[,;:]$", "", t)


def plan_speech(src, an, tr, n=3, min_len=20, max_len=55, style="sanayi", claude=None):
    clips = []
    picks = None
    if claude:
        picks = claude  # [{"a","b","title","emph":[words]}] dışarıdan
    if picks is None:
        picks = [{"a": a, "b": b} for a, b, _, _ in pick_speech_clips(tr, an, n, min_len, max_len)]
    for k, p in enumerate(picks):
        segs, ws = speech_segments(tr["words"], p["a"], p["b"])
        emph_idx = pick_emphasis(ws, an["feats"])
        if p.get("emph"):
            wanted = {tr_lower(_clean(x)) for x in p["emph"]}
            emph_idx = {i for i, w in enumerate(ws) if tr_lower(_clean(w["w"])) in wanted}
        words = [dict(w, emph=(i in emph_idx)) for i, w in enumerate(ws)]
        clips.append({
            "source": src, "mode": "speech", "segments": segs, "words": words,
            "captions": True, "title": p.get("title") or default_title(ws),
            "labels": [], "style": style, "stabilize": False, "layout": "auto",
            "name": f"short-{k + 1}",
        })
    return clips


# ---------------------------------------------------------------- montaj modu
def shots(an, min_len=0.75, thr=0.42):
    f = an["feats"]
    if not f:
        return []
    sharp = [x["sharp"] for x in f]
    med = statistics.median(sharp) or 1
    bad = [(x["sharp"] < thr * med) or (x["cut"] > 0.33 + (0.42 - thr)) for x in f]
    out, start = [], None
    for i, b in enumerate(bad + [True]):
        if not b and start is None:
            start = i
        elif b and start is not None:
            a, e = f[start]["t"], f[i - 1]["t"] + 1 / SAMPLE_FPS
            if e - a >= min_len:
                q = statistics.mean(sharp[start:i]) / med
                mot = statistics.mean(x["motion"] for x in f[start:i])
                out.append({"a": a, "b": e, "q": q, "motion": mot})
            start = None
    return out


def _montage_segments(g, max_shot, min_shot):
    segs = []
    for s in g:
        a, b = s["a"] + 0.1, s["b"] - 0.1
        L = b - a
        if L < min_shot * 0.8:
            continue
        if L <= max_shot:
            segs.append({"a": a, "b": b, "speed": 1.0, "q": s["q"]})
            continue
        speed = max(1.0, min(1.7, L / (max_shot * 1.5)))
        out_len = L / speed
        k = max(1, int(round(out_len / max_shot)))
        piece = L / k
        for j in range(k):
            segs.append({"a": a + j * piece, "b": a + (j + 1) * piece, "speed": speed,
                         "q": s["q"] - j * 0.01})
    return segs


def plan_montage(src, an, n=1, target=20, max_shot=3.0, min_shot=1.0, style="sanayi",
                 title="", labels=None):
    dur = an["meta"]["duration"]
    want = min(target, dur * 0.7)
    sh = []
    for thr in (0.42, 0.3, 0.2, 0.0):
        sh = shots(an, thr=thr)
        tot = sum(s["b"] - s["a"] for s in sh)
        if tot >= want * n * 1.1:
            break
    if not sh:
        sh = [{"a": 0, "b": dur, "q": 1, "motion": 0}]
    groups = [[] for _ in range(n)]
    for s in sh:
        g = min(n - 1, int((s["a"] + s["b"]) / 2 / dur * n))
        groups[g].append(s)
    clips = []
    for gi, g in enumerate(groups):
        segs = _montage_segments(g, max_shot, min_shot)
        if not segs:
            continue

        def total(ss):
            return sum((x["b"] - x["a"]) / x["speed"] for x in ss)
        while len(segs) > 2 and total(segs) > target * 1.1:
            segs.remove(min(segs, key=lambda x: x["q"]))
        segs = [{"a": round(x["a"], 3), "b": round(x["b"], 3), "speed": round(x["speed"], 2)}
                for x in segs]
        clips.append({
            "source": src, "mode": "montage", "segments": segs, "words": [],
            "captions": False, "title": title, "labels": labels or [], "style": style,
            "stabilize": True, "layout": "auto", "name": f"short-{gi + 1}",
        })
    return clips


def _best_window(an, a, b, L):
    best, bt = -1, a
    f = an["feats"]
    t = a
    while t + L <= b:
        q = [x["sharp"] for x in f if t <= x["t"] <= t + L]
        sc = statistics.mean(q) if q else 0
        if sc > best:
            best, bt = sc, t
        t += 0.25
    return bt


def out_duration(clip):
    return sum((s["b"] - s["a"]) / s["speed"] for s in clip["segments"])


def title_upper(t):
    return tr_upper(t)
