"""Klatki kontrolne bez pełnego renderu: kamera + plansza, podpis, logo + cień i napisy na jednej planszy JPG.
  vsp reels JOB ctrl OUT.jpg r01:0.5 r01:11.8 r01:12.2 s01:24 [--cols 6]      (po plan i vsp captions JOB render)"""
import argparse, glob, json, os, subprocess, tempfile
from concurrent.futures import ThreadPoolExecutor
import ep as E

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("out"); ap.add_argument("at", nargs="+"); ap.add_argument("--cols", type=int, default=6); ap.add_argument("--width", type=int, default=300)
a = ap.parse_args(); ep = E.Ep(a.job, need=False); L = lambda p: json.load(open(os.path.join(ep.dir, p)))
P = {s["title"].split()[0].lower(): s for s in L("cut/cut_plan.json")["segments"]}; X = L("layers/extra.json")["video"]; R = L("captions/render.json")
FPS = {os.path.basename(d["file"]): d["fps"] for p in glob.glob(ep.w("*_src_v*.json")) for d in [json.load(open(p))]}
with tempfile.TemporaryDirectory() as T:
    def one(i):
        k, t = a.at[i].split(":"); s = P[k]; f = s["rec_in"] + round(float(t) * ep.tl)
        inp = [(ep.m("Kamera", s["src"]), s["src_in"] / FPS[s["src"]] + float(t))]
        for p in R["pieces"]:
            if p["rec_in"] <= f < p["rec_in"] + p["frames"]:
                inp += [(p[q], (f - p["rec_in"]) / ep.tl) for q in ("shade_file", "file") if p.get(q) and os.path.exists(p[q])]
        inp += [(x["file"], (f - x["rec_in"]) / ep.tl) for x in X if x["rec_in"] <= f < x["rec_in"] + x["frames"]]
        fc = "[0]format=rgba[v0];" + "".join("[%d]scale=1080:1920[l%d];[v%d][l%d]overlay=eof_action=pass[v%d];" % (n, n, n - 1, n, n) for n in range(1, len(inp)))
        r = subprocess.run(["ffmpeg", "-v", "error", "-y"] + sum((["-ss", "%.3f" % y, "-i", x] for x, y in inp), []) +
                           ["-filter_complex", fc + "[v%d]scale=%d:-1[o]" % (len(inp) - 1, a.width), "-map", "[o]", "-frames:v", "1", "-q:v", "3", "%s/%03d.jpg" % (T, i)], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit("%s: %s" % (a.at[i], r.stderr[-300:]))
    with ThreadPoolExecutor(6) as e:
        list(e.map(one, range(len(a.at))))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", "1", "-i", T + "/%03d.jpg", "-vf", "tile=%dx%d" % (a.cols, -(-len(a.at) // a.cols)), "-frames:v", "1", "-update", "1", "-q:v", "3", a.out], check=True)
print(a.out)
