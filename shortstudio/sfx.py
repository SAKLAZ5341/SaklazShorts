"""Kodla üretilen ses efektleri (telif sorunu yok): geçiş 'vuuş'u, yazı 'pop'u."""
import numpy as np

SR = 48000


def _onepole_lp(x, cut):
    """Zamanla değişen kesim frekanslı tek kutuplu alçak geçiren süzgeç."""
    y = np.empty_like(x)
    acc = 0.0
    a = 1 - np.exp(-2 * np.pi * cut / SR)
    for i in range(len(x)):
        acc += a[i] * (x[i] - acc)
        y[i] = acc
    return y


def whoosh(dur=0.42, seed=1):
    rng = np.random.default_rng(seed)
    n = int(dur * SR)
    t = np.linspace(0, 1, n)
    noise = rng.standard_normal(n).astype(np.float64)
    cut = 300 + 5200 * np.sin(np.pi * t) ** 1.5
    lp = _onepole_lp(noise, cut)
    hp = lp - _onepole_lp(lp, np.full(n, 180.0))
    env = np.sin(np.pi * t) ** 2.2
    env *= np.minimum(1, t * 6)
    y = hp * env
    y /= np.abs(y).max() + 1e-9
    left = y * (0.6 + 0.4 * t)
    right = y * (1.0 - 0.4 * t)
    return np.stack([left, right], axis=1) * 0.55


def pop(dur=0.09):
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = 950 * np.exp(-t * 18) + 380
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = np.sin(ph) * np.exp(-t * 45)
    click = np.exp(-t * 900) * 0.4
    y = (y + click)
    y /= np.abs(y).max() + 1e-9
    return np.stack([y, y], axis=1) * 0.45


def soft_hit(dur=0.35):
    n = int(dur * SR)
    t = np.arange(n) / SR
    y = np.sin(2 * np.pi * 62 * t) * np.exp(-t * 11)
    y += np.sin(2 * np.pi * 124 * t) * np.exp(-t * 18) * 0.3
    y /= np.abs(y).max() + 1e-9
    return np.stack([y, y], axis=1) * 0.6


def render_track(total_dur, events):
    """events: [(zaman_sn, ses_dizisi, kazanç)] -> float32 stereo dizi.
    Zaman, sesin TEPE noktasına göre değil başlangıcına göre."""
    n = int(total_dur * SR) + SR
    out = np.zeros((n, 2), dtype=np.float32)
    for t, snd, g in events:
        i = int(max(0, t) * SR)
        j = min(n, i + len(snd))
        if j > i:
            out[i:j] += (snd[: j - i] * g).astype(np.float32)
    return out[: int(total_dur * SR)]


def write_wav(path, data):
    import wave
    d = np.clip(data, -1, 1)
    pcm = (d * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
