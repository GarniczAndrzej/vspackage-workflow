"""Podgląd kadrów przed renderem: środek każdego ujęcia z planu (kadr, zbliżenie, kolor) i żółta oś kadru, na jednej planszy JPG.
  vsp reels JOB look REC OUT.jpg --version N [--only r01,r02]     (po frame --plan-only albo pełnym frame)"""
import argparse, concurrent.futures as cf, os, subprocess, tempfile
import ep as E, frame

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("rec"); ap.add_argument("out"); ap.add_argument("--version", type=int, required=True); ap.add_argument("--only")
a = ap.parse_args(); ep = E.Ep(a.job); b = frame.Build(ep, a.rec)
P = ep.load("%s_%s_v%d.json" % (a.rec, "plan" if os.path.exists(ep.w("%s_plan_v%d.json" % (a.rec, a.version))) else "src", a.version))
S = [(r["id"], s) for r in P["reels"] if not a.only or r["id"] in E.ids(a.only) for s in r["shots"]]
with tempfile.TemporaryDirectory() as T:
    def one(x):
        k, (rid, s) = x; cam = b.cams[s["who"]]; p = "%s/%04d.jpg" % (T, k)
        if s.get("split"):
            inp, fc = b.split_cmd(s["split"], (s["_a"] + s["_b"]) / 2)
            subprocess.run(["ffmpeg", "-v", "error", "-y", *inp, "-filter_complex", fc + ";[v]scale=216:384[o]", "-map", "[o]", "-frames:v", "1", p], check=True); return
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.2f" % (s.get("pic", s["_a"]) + (s["_b"] - s["_a"]) / 2 + cam["off"]), "-i", b.path(cam), "-frames:v", "1",
                        "-vf", "crop=%d:%d:%d:%d,%sscale=216:384,drawbox=x=107:w=1:h=ih:color=yellow" % (*s["crop"], b.lut(s["who"])), p], check=True)
    with cf.ThreadPoolExecutor(6) as ex:
        list(ex.map(one, enumerate(S)))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", T + "/%04d.jpg", "-vf", "tile=12x%d" % -(-len(S) // 12), "-frames:v", "1", "-update", "1", a.out], check=True)
print(a.out, len(S), "ujęć, od lewej:", " ".join("%s:%s%s" % (r, s["who"], "+" if s["z"] > 1 else "") for r, s in S))
