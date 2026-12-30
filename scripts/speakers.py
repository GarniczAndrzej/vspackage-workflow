"""Speakers of a webinar recorded in StreamYard: each participant's own webcam file next to the mixed recording.

Used for vertical reels: the picture of a reel comes from the webcam of whoever speaks (centre crop 9:16),
the sound stays the mixed recording. Python stdlib + ffmpeg only.

  find(src_path)            webcam files next to the source (StreamYard names: <show>-<Name>-webcam-...mp4)
  sync(src_path, cam, at)   offset in seconds: source time = webcam time + offset (audio envelope correlation)
  activity(...)             who speaks when, as runs [(start, end, speaker_index)] in source seconds
"""
import array
import glob
import os
import re
import subprocess

RATE = 8000


def find(src_path):
    d = os.path.dirname(src_path)
    out = []
    for p in sorted(glob.glob(os.path.join(d, "*-webcam-*.mp4"))):
        m = re.search(r"-([^-]+)-webcam-", os.path.basename(p))
        out.append({"name": (m.group(1) if m else os.path.basename(p)).replace("_", " "), "path": p})
    return out


def pcm(path, start, dur):
    """Mono 8 kHz samples of `dur` seconds from `start` (seconds in the file)."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "%.3f" % max(0.0, start), "-t", "%.3f" % dur, "-i", path,
                          "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    a = array.array("h")
    a.frombytes(raw[: len(raw) // 2 * 2])
    return a


def envelope(samples, hz):
    step = RATE // hz
    return [sum(abs(x) for x in samples[i:i + step]) / step for i in range(0, len(samples) - step + 1, step)]


def _corr(a, b, lag):
    """Mean-free correlation of a[i] with b[i - lag] over their overlap."""
    lo, hi = max(0, lag), min(len(a), len(b) + lag)
    if hi - lo < 50:
        return -1.0
    xa = a[lo:hi]
    xb = b[lo - lag:hi - lag]
    ma, mb = sum(xa) / len(xa), sum(xb) / len(xb)
    num = sum((x - ma) * (y - mb) for x, y in zip(xa, xb))
    da = sum((x - ma) ** 2 for x in xa) ** 0.5
    db = sum((y - mb) ** 2 for y in xb) ** 0.5
    return num / (da * db) if da and db else -1.0


def sync(src_path, cam_path, at, search=180.0, window=240.0):
    """Offset (source time - webcam time). `at`: a source time with speech; the webcam is searched +-search s."""
    a = envelope(pcm(src_path, at, window), 10)
    cam_start = max(0.0, at - search)
    b = envelope(pcm(cam_path, cam_start, window + 2 * search), 10)
    # coarse 10 Hz: source sample i matches webcam sample i + k
    best = max(range(0, len(b) - len(a) + 1), key=lambda k: _corr(b[k:k + len(a)], a, 0))
    coarse = cam_start + best / 10.0
    # fine 100 Hz around it
    a2 = envelope(pcm(src_path, at, 60), 100)
    b2 = envelope(pcm(cam_path, coarse - 1.0, 62), 100)
    k2 = max(range(0, 201), key=lambda k: _corr(b2[k:k + len(a2)], a2, 0))
    cam_t = coarse - 1.0 + k2 / 100.0
    score = _corr(b2[k2:k2 + len(a2)], a2, 0)
    return round(at - cam_t, 3), round(score, 3)


def activity(cams, start, end, hz=4, min_run=1.5):
    """Runs of the loudest webcam microphone between source seconds start..end. cams: [{path, offset}]."""
    levels = []
    for c in cams:
        env = envelope(pcm(c["path"], start - c["offset"], end - start), hz)
        levels.append(env)
    n = min(len(x) for x in levels)
    who = [max(range(len(cams)), key=lambda i: levels[i][t]) for t in range(n)]
    # runs, then absorb runs shorter than min_run into the previous one
    runs = []
    for t, w in enumerate(who):
        if runs and runs[-1][2] == w:
            runs[-1][1] = t + 1
        else:
            runs.append([t, t + 1, w])
    merged = []
    for r in runs:
        if merged and (r[1] - r[0]) / hz < min_run:
            merged[-1][1] = r[1]
        elif merged and merged[-1][2] == r[2]:
            merged[-1][1] = r[1]
        else:
            merged.append(list(r))
    if len(merged) > 1 and (merged[0][1] - merged[0][0]) / hz < min_run:
        merged[1][0] = merged[0][0]
        merged.pop(0)
    return [(start + a / hz, min(end, start + b / hz), w) for a, b, w in merged]


def vertical_proxy(src_path, cams, runs, out, height=480, mark=None):
    """9:16 proxy: picture from the speaking webcam (centre crop), sound from the mixed source.
    runs: [(src_start, src_end, cam_index)] covering the proxy, in order. mark=(t0, t1) red frame (output s)."""
    w = int(round(height * 9 / 16 / 2)) * 2
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for a, b, i in runs:
        c = cams[i]
        cmd += ["-ss", "%.3f" % max(0.0, a - c["offset"]), "-t", "%.3f" % (b - a), "-i", c["path"]]
    lo, hi = runs[0][0], runs[-1][1]
    cmd += ["-ss", "%.3f" % lo, "-t", "%.3f" % (hi - lo), "-i", src_path]
    n = len(runs)
    parts = "".join("[%d:v]crop=ih*9/16:ih,scale=%d:%d,setsar=1,fps=30[v%d];" % (k, w, height, k) for k in range(n))
    chain = "".join("[v%d]" % k for k in range(n)) + "concat=n=%d:v=1:a=0[vc]" % n
    if mark:
        chain += ";[vc]drawbox=x=0:y=0:w=iw:h=ih:color=red@0.9:t=10:enable='between(t,%.3f,%.3f)'[vo]" % mark
    else:
        chain += ";[vc]null[vo]"
    cmd += ["-filter_complex", parts + chain, "-map", "[vo]", "-map", "%d:a" % n, "-shortest",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-movflags", "+faststart", out]
    subprocess.run(cmd, check=True)
