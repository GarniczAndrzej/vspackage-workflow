"""Beats and peaks of a music track, and where the track starts under each part of the program (stdlib only).

analyze(path, bpm)  -> {bpm, period, beats, downbeats, peaks, bars}   times in seconds of the track
    The track is decoded by ffmpeg to mono 8 kHz. Onsets come from the rise of the energy envelope (full band
    and a low band for the kick); the tempo is the Artlist BPM refined by autocorrelation, the phase is the
    offset that puts the most onset on the grid, the downbeat the beat of four with the most kick.
    peaks: bar starts where the bar energy jumps (a drop, a new section) plus the strongest single hits.
align(analysis, parts, cuts, fps, dur) -> [offset per part]   seconds of the track under the first frame of the part
    The strongest peak lands on a cut near the start of the part; among those, the offset that puts more cuts on
    beats and keeps the louder part of the track wins.
"""
import array
import math
import subprocess

SR, HOP = 8000, 80          # 10 ms hop


def _decode(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    a = array.array("h")
    a.frombytes(raw[: len(raw) // 2 * 2])
    return a


def _envelopes(x):
    n = len(x) // HOP
    full, low = [], []
    lp, k = 0.0, 1 - math.exp(-2 * math.pi * 150 / SR)   # one-pole low-pass ~150 Hz (kick, bass)
    for i in range(n):
        s = sl = 0.0
        for v in x[i * HOP:(i + 1) * HOP]:
            lp += k * (v - lp)
            s += v * v
            sl += lp * lp
        full.append(math.sqrt(s / HOP))
        low.append(math.sqrt(sl / HOP))
    return full, low


def _onsets(env):
    lg = [math.log(1e-3 + e) for e in env]
    return [0.0] + [max(0.0, lg[i] - lg[i - 1]) for i in range(1, len(lg))]


def analyze(path, bpm=None):
    x = _decode(path)
    full, low = _envelopes(x)
    of, ol = _onsets(full), _onsets(low)
    on = [a + 1.5 * b for a, b in zip(of, ol)]
    n, fr = len(on), SR / HOP                           # frames per second of the envelope (100)
    dur = len(x) / SR

    def ac(lag):
        return sum(on[i] * on[i - lag] for i in range(lag, n))
    lo, hi = (60 / ((bpm or 120) + 4), 60 / ((bpm or 120) - 4)) if bpm else (60 / 180, 60 / 70)
    best = max(range(int(lo * fr), int(hi * fr) + 2), key=ac)
    # sub-frame tempo: the period that keeps the grid on the onsets over the whole track
    cands = [best / fr + d / 1000 for d in range(-12, 13)]

    def grid_score(per, ph):
        t, s = ph, 0.0
        while t < dur:
            i = int(round(t * fr))
            if 0 <= i < n:
                s += max(on[max(0, i - 1):i + 2])
            t += per
        return s
    period, phase, sc = None, 0.0, -1
    for per in cands:
        for k in range(int(per * fr)):
            v = grid_score(per, k / fr)
            if v > sc:
                period, phase, sc = per, k / fr, v
    beats = []
    t = phase
    while t < dur:
        beats.append(round(t, 3))
        t += period
    kick = [sum(ol[max(0, int(round(b * fr)) - 1):int(round(b * fr)) + 2]) for b in beats]
    db = max(range(4), key=lambda r: sum(kick[r::4]))
    downbeats = beats[db::4]
    bars = []
    for i, b in enumerate(downbeats):
        e = downbeats[i + 1] if i + 1 < len(downbeats) else dur
        seg = full[int(b * fr):int(e * fr)] or [0.0]
        bars.append({"t": b, "rms": round(math.sqrt(sum(v * v for v in seg) / len(seg)), 1)})
    top = max(b["rms"] for b in bars) or 1.0
    for b in bars:
        b["level"] = round(b["rms"] / top, 3)
    peaks = []
    for i in range(1, len(bars)):
        prev = max(bars[i - 1]["level"], 1e-3)
        if bars[i]["level"] >= 0.55 and bars[i]["level"] / prev >= 1.35:
            peaks.append({"t": bars[i]["t"], "kind": "drop", "strength": round(bars[i]["level"] / prev, 2)})
    hits = sorted(((on[int(round(b * fr))] if int(round(b * fr)) < n else 0, b) for b in beats), reverse=True)
    for v, b in hits[:max(4, len(beats) // 16)]:
        if all(abs(b - p["t"]) > period * 1.5 for p in peaks):
            peaks.append({"t": b, "kind": "hit", "strength": round(v, 2)})
    peaks.sort(key=lambda p: p["t"])
    return {"bpm": round(60 / period, 2), "period": round(period, 4), "duration": round(dur, 3),
            "beats": beats, "downbeats": downbeats, "bars": bars, "peaks": peaks}


def _near(t, ts, tol):
    lo, hi = 0, len(ts)
    while lo < hi:
        m = (lo + hi) // 2
        if ts[m] < t:
            lo = m + 1
        else:
            hi = m
    return any(abs(ts[j] - t) <= tol for j in (lo - 1, lo) if 0 <= j < len(ts))


def align(an, parts, cuts, fps):
    """parts: [(t0, t1)] timeline seconds; cuts: timeline seconds of the cuts inside the parts."""
    beats, drops = an["beats"], [p["t"] for p in an["peaks"] if p["kind"] == "drop"] or [p["t"] for p in an["peaks"]]
    bars, dur, tol = an["bars"], an["duration"], 1.5 / fps
    out = []
    for t0, t1 in parts:
        ln = t1 - t0
        inner = sorted(c - t0 for c in cuts if t0 + 0.2 < c < t1 - 0.2)
        best = None
        for d in drops:
            for c in [x for x in inner if 1.5 <= x <= 10] or inner[:1] or [0.0]:   # the drop early: the hook ends on it
                off = round(d - c, 3)
                if off < 0 or off + ln > dur:
                    continue
                on_beat = sum(1 for x in inner if _near(off + x, beats, tol))
                lv = [b["level"] for b in bars if off <= b["t"] < off + ln] or [0]
                score = 3 + on_beat + 2 * sum(lv) / len(lv) - 0.15 * c
                if not best or score > best[0]:
                    best = (score, off, d, c)
        if not best:   # no drop fits: the loudest stretch on a downbeat
            cands = [b["t"] for b in bars if b["t"] + ln <= dur] or [0.0]
            off = max(cands, key=lambda o: sum(b["level"] for b in bars if o <= b["t"] < o + ln))
            best = (0, off, None, None)
        out.append({"offset": best[1], "drop": best[2], "drop_at": None if best[3] is None else round(t0 + best[3], 3)})
    return out


def timeline_beats(an, part, offset):
    """Beats, downbeats and peaks of the track under one part, in timeline seconds."""
    t0, t1 = part

    def m(ts):
        return [round(t0 + t - offset, 3) for t in ts if offset <= t < offset + (t1 - t0)]
    return {"beats": m(an["beats"]), "downbeats": m(an["downbeats"]),
            "peaks": [dict(p, t=round(t0 + p["t"] - offset, 3)) for p in an["peaks"] if offset <= p["t"] < offset + (t1 - t0)]}
