"""Dopasowanie chainu do głosu. Pomiar barwy i zmiana stanów wtyczek; używa go scripts/mix_worker.py.

Zmieniają się tylko: wolne pasma Pro-Q 4 na VOC 1, próg i zakres Pro-DS oraz siła RX. Pasma z presetu zostają nietknięte.
Stany FabFilter zmieniamy w bajtach: parametry wtyczki po wczytaniu presetu pokazują wartości domyślne, nie te z presetu.
"""
import struct

import numpy as np

SR = 48000
CENTERS = 1000 * 2.0 ** (np.arange(-10, 12) / 3)   # tercje 100 Hz - 12,7 kHz
SIBILANT = (5000, 9000)   # Hz, pasmo Pro-DS z presetu
STRENGTH = 0.7            # część różnicy, którą wyrównujemy: głos ma zostać sobą
BOOST, CUT = 4.0, -6.0    # dB, granice jednego pasma
SNR_NONE, SNR_FULL = 12.0, 22.0   # dB w tercji: poniżej pierwszej nie podbijamy (szum), od drugiej bez ograniczeń
MISSING = 14.0            # dB poniżej wzorca: mikrofon tego pasma nie nagrał, nie ma czego podbijać
NODES = [(125, 1), (250, 0), (500, 0), (1000, 0), (2000, 0), (4000, 0), (8000, 3)]   # Hz, kształt Pro-Q 4: 1 low shelf, 0 bell, 3 high shelf
BAND, BANDS = 23, 24      # układ stanu Pro-Q 4: 24 pasma po 23 liczby
DS_LIMIT = 6.0            # dB, najwyżej tyle przesuwamy próg Pro-DS


def frames(x):
    """(moc widma ramek 2048 próbek, poziom ramek dB)"""
    n = 1 + (len(x) - 2048) // 1024
    if n < 20:
        return None, None
    f = np.lib.stride_tricks.sliding_window_view(x, 2048)[::1024][:n]
    p = np.abs(np.fft.rfft(f * np.hanning(2048), axis=1)) ** 2
    return p, 10 * np.log10((f.astype(float) ** 2).mean(1) + 1e-14)


def bands(p):
    hz = np.fft.rfftfreq(2048, 1 / SR)
    return np.stack([p[..., (hz >= c / 2 ** (1 / 6)) & (hz < c * 2 ** (1 / 6))].sum(-1) for c in CENTERS], -1)


def measure(x):
    """Barwa mowy: poziomy tercji względem średniej 200 Hz - 4 kHz, siła "s" i odstęp od tła w tercjach (None bez pauz)."""
    p, level = frames(x)
    if p is None or not (level > -100).any():
        return None
    top = np.percentile(level[level > -100], 95)
    talk, quiet = level > top - 15, (level < top - 20) & (level > -100)
    b = bands(p)
    speech = b[talk].mean(0)
    snr = None
    if quiet.sum() >= 10:
        noise = b[quiet & (level <= np.percentile(level[quiet], 50))].mean(0)
        snr = 10 * np.log10(speech / (noise + 1e-20) + 1e-9)
        speech = np.maximum(speech - noise, speech * 0.1)
    db = 10 * np.log10(speech + 1e-20)
    hz = np.fft.rfftfreq(2048, 1 / SR)
    s = 10 * np.log10(p[talk][:, (hz >= SIBILANT[0]) & (hz < SIBILANT[1])].sum(1) + 1e-20)
    mid = (CENTERS >= 200) & (CENTERS <= 4000)
    return {"bands": (db - db[mid].mean()).tolist(), "sib": float(np.percentile(s, 95) - 10 * np.log10(p[talk].sum(1).mean())),
            "snr": None if snr is None else snr.tolist()}


def shape_db(f0, shape, gain):
    """Charakterystyka jednego pasma (Q 1 według FabFilter, czyli 0,707) w środkach tercji."""
    s, a = 1j * CENTERS / f0, 10 ** (gain / 40)
    if shape == 0:
        h = (s * s + s * a / 0.707 + 1) / (s * s + s / a / 0.707 + 1)
    elif shape == 1:
        h = a * (s * s + s * a ** 0.5 / 0.707 + a) / (a * s * s + s * a ** 0.5 / 0.707 + 1)
    else:
        h = a * (a * s * s + s * a ** 0.5 / 0.707 + 1) / (s * s + s * a ** 0.5 / 0.707 + a)
    return 20 * np.log10(np.abs(h))


def wanted(measured, target, snr):
    """(ile dB zmienić w każdej tercji, granica podbicia w tercji)"""
    diff = np.array(target["bands"]) - np.array(measured["bands"])
    want = STRENGTH * diff
    limit = np.full(len(want), BOOST)
    if snr is not None:
        limit *= np.clip((np.array(snr) - SNR_NONE) / (SNR_FULL - SNR_NONE), 0, 1)
    limit[diff > MISSING] = 0
    return np.clip(want, CUT, limit), limit


def fit(want, limit, gains=None):
    """Wzmocnienia NODES w dB dla zmian want; gains: poprzednie przybliżenie, want to wtedy reszta do zmiany."""
    A = np.stack([shape_db(f, s, 3.0) / 3.0 for f, s in NODES], 1)
    g = np.linalg.solve(A.T @ A + 0.3 * np.eye(len(NODES)), A.T @ want) + (0 if gains is None else np.array(gains))
    top = [min(BOOST, limit[np.abs(np.log2(CENTERS / f)) < 0.5].min()) for f, _ in NODES]
    return [0.0 if abs(v) < 0.4 else round(float(v), 1) for v in np.clip(g, CUT, top)]


def proq_state(state, gains):
    """Stan Pro-Q 4 z dodatkowymi pasmami w wolnych miejscach."""
    i = state.index(b"FFBS")
    if struct.unpack_from("<I", state, i + 8)[0] != 600:
        raise ValueError("nieznany układ stanu Pro-Q 4")
    v = list(struct.unpack_from("<600f", state, i + 12))
    free = [b for b in range(BANDS) if v[b * BAND] == 0]
    for (hz, shape), g in zip(NODES, gains):
        if g:
            b = free.pop(0) * BAND
            v[b:b + BAND] = [1, 1, np.log2(hz), g, 0.5, shape, 2, 2, 1, 0, 1, 1, 1, 50, 50, 0, 0, 6.644, 11.551, 0, 0, 50, 0]
    return state[:i + 12] + struct.pack("<600f", *v) + state[i + 12 + 2400:]


def prods_state(state, excess):
    """Stan Pro-DS: excess dB "s" ponad wzorzec obniża próg o tyle samo i dokłada do 3 dB zakresu; ujemny podnosi próg."""
    i = state.index(b"FabF")
    o = i + 12 + struct.unpack_from("<I", state, i + 8)[0] + 8   # nazwa presetu, potem 0 i liczba parametrów
    mode, threshold, depth = struct.unpack_from("<fff", state, o)
    if struct.unpack_from("<I", state, o - 4)[0] != 20 or not 0 <= threshold <= 1:
        raise ValueError("nieznany układ stanu Pro-DS")
    shift = float(np.clip(excess, -DS_LIMIT, DS_LIMIT))
    new = struct.pack("<fff", mode, float(np.clip(threshold - shift / 60, 0, 1)), depth + float(np.clip(excess, 0, 3)))
    return state[:o] + new + state[o + 12:], shift


def clean_db(gap):
    """Siła RX: -18 dB, a gdy tło jest bliżej mowy niż 29 dB, płynnie do -30 dB przy 22 dB."""
    return -18.0 if gap is None else round(float(np.interp(gap, [22, 29], [-30, -18])), 0)
