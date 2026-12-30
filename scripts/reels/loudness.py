"""Dorównanie głośności gotowych rolek do -14 LUFS (OG2), po "vsp render --no-check", przed "vsp check": mastering z limiterem zostawia
gęstą mowę o 0,2-0,5 dB za cicho. Wzmocnienie i ten sam limiter co w vsp render, obraz kopiowany bez zmian. Rolki w normie 0,2 dB zostają.
  vsp reels JOB loudness --version N [--only m01,m02]"""
import argparse, concurrent.futures as cf, glob, os, re, subprocess
import ep as E

TARGET, OK = -14.0, 0.2
LIMIT = "alimiter=limit=0.87:level=false:attack=1:release=50,aresample=48000"   # jak master() w vsp_render.py


def measure(p, af=""):
    e = subprocess.run(["ffmpeg", "-nostdin", "-nostats", "-i", p, "-vn", "-af", af + "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True).stderr
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", e)[-1]), float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", e)[-1])


def level(p):
    n, (i, pk) = os.path.basename(p)[:3], measure(p)
    if abs(i - TARGET) <= OK:
        return "%s %.1f LUFS, szczyt %.1f: bez zmian" % (n, i, pk)
    g = TARGET - i; af = lambda: "aresample=192000,volume=%.2fdB,%s" % (g, LIMIT)
    for _ in range(3):   # limiter zjada część wzmocnienia: do trzech prób
        j = measure(p, af() + ",")[0]
        if abs(j - TARGET) <= 0.15:
            break
        g += TARGET - j
    tmp = p + ".lufs.mov"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", p, "-map", "0:v", "-map", "0:a", "-c:v", "copy", "-af", af(), "-c:a", "pcm_s24le", "-movflags", "+faststart", tmp], check=True)
    os.replace(tmp, p)
    return "%s %.1f LUFS, wzmocnienie %+.2f dB -> %.1f LUFS, szczyt %.1f" % ((n, i, g) + measure(p))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job"); ap.add_argument("--version", type=int, required=True); ap.add_argument("--only"); a = ap.parse_args()
    ep = E.Ep(a.job, need=False)
    L = [p for p in sorted(glob.glob(glob.escape(ep.m("Render", "m")) + "?? v%d *.mov" % a.version)) if not a.only or os.path.basename(p)[:3] in E.ids(a.only)]
    with cf.ThreadPoolExecutor(4) as ex:
        print(*ex.map(level, L), sep="\n")
