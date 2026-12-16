"""Hareket eğrileri: yay (spring) ve yumuşak geçişler.

Profesyonel görünümün sırrı doğrusal olmayan hareket: her şey hafif bir
yay etkisiyle oturur, ani duruşlar yok.
"""
import math


def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def spring(t, freq=2.6, damping=0.55):
    """0'dan 1'e oturan sönümlü yay. t saniye."""
    if t <= 0:
        return 0.0
    w = 2 * math.pi * freq
    z = damping
    if z >= 1:
        return 1 - math.exp(-w * t) * (1 + w * t)
    wd = w * math.sqrt(1 - z * z)
    return 1 - math.exp(-z * w * t) * (math.cos(wd * t) + (z * w / wd) * math.sin(wd * t))


def ease_out_cubic(x):
    x = clamp(x)
    return 1 - (1 - x) ** 3


def ease_in_out_cubic(x):
    x = clamp(x)
    return 4 * x * x * x if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2


def ease_out_expo(x):
    x = clamp(x)
    return 1.0 if x >= 1 else 1 - 2 ** (-10 * x)


def ease_in_cubic(x):
    x = clamp(x)
    return x * x * x


def lerp(a, b, t):
    return a + (b - a) * t
