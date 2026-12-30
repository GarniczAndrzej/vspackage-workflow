"""Stały kadr (RL16): osoba ma w rolce jeden X kadru, a jej twarz stoi średnio na osi. Pomiar z klatek co 0,1 s, ujęcia ważone czasem.
  vsp reels JOB framecheck REC --version N [--only r01,r02] [--tol 2]
Po pełnym frame mierzy gotowy plik kamery (<REC>_src_vN.json), po samym --plan-only surowe klatki w kadrze z planu.
"KADR SKACZE": środek wycinka różni się między ujęciami osoby o więcej niż 2 px źródła (także gdy kadr oparł się o brzeg obrazu).
"Twarz z boku": ujęcia z medianą ponad 10% od osi. To skutek stałego kadru, a nie błąd: obejrzyj, czy twarz się mieści.
Osoba z "point" jest tylko wypisana: na profilu pomiar zawodzi, oceniasz ją okiem.
Wynik: work/face_<REC>_vN.json. Kod wyjścia 1, gdy kadr skacze, średnia jest poza normą albo osoba nie ma pomiaru."""
import argparse, concurrent.futures as cf, os, statistics, sys
import ep as E, frame

SIDE, STILL = 0.10, 2   # ujęcie z twarzą z boku (ułamek szerokości); dopuszczalna różnica środka wycinka (px źródła)

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("rec"); ap.add_argument("--version", type=int, required=True)
ap.add_argument("--only"); ap.add_argument("--tol", type=float, default=2, help="odejście średniej od osi, % szerokości kadru"); a = ap.parse_args()
ep = E.Ep(a.job); b = frame.Build(ep, a.rec); frame.vsp_faces.eyes_bin()
done = os.path.exists(ep.w("%s_src_v%d.json" % (a.rec, a.version)))
P = ep.src(a.rec, a.version) if done else ep.load("%s_plan_v%d.json" % (a.rec, a.version))
S = [(r["id"], k, s) for r in P["reels"] if not a.only or r["id"] in E.ids(a.only) for k, s in enumerate(r["shots"]) if not s.get("split")]   # split screen oceniasz okiem


def one(x):
    """odejścia twarzy od osi kadru (ułamek szerokości, + w prawo), klatka po klatce"""
    _, _, s = x; cam = b.cams[s["who"]]; n = max(3, round((s["src_out"] - s["src_in"]) / b.fps / 0.1))
    t0, t1 = (s["src_in"] / b.fps, s["src_out"] / b.fps) if done else (s.get("pic", s["_a"]) + cam["off"], s.get("pic", s["_a"]) + s["_b"] - s["_a"] + cam["off"])
    pts = b.points(P["file"] if done else b.path(cam), [t0 + (t1 - t0) * (k + 0.5) / n for k in range(n)], None if done else cam.get("pick"))
    if done:
        return [p[1] - 0.5 for p in pts]
    cw, _, cx, _ = s["crop"]
    return [(p[1] * cam["size"][0] - cx) / cw - 0.5 for p in pts]


with cf.ThreadPoolExecutor(6) as ex:
    D = list(ex.map(one, S))
rows, G = [], {}
for (rid, k, s), d in zip(S, D):
    m = statistics.median(d) if d else None
    rows.append({"reel": rid, "shot": k, "who": s["who"], "z": s["z"], "median": m, "far": max(d, key=abs) if d else None, "frames": len(d)})
    G.setdefault((rid, s["who"]), []).append((k, s, d, m))
ep.save("face_%s_v%d.json" % (a.rec, a.version), rows)
jump, off, none, side, fixed = [], [], [], [], []
for (rid, who), L in sorted(G.items()):
    name = "%s %s" % (rid, who)
    c = [s["crop"][2] + s["crop"][0] / 2 for _, s, _, _ in L]
    if max(c) - min(c) > STILL:
        jump.append("%s: %.0f px" % (name, max(c) - min(c)))
    if b.cams[who].get("point"):
        fixed.append(name); continue
    P_ = [(statistics.mean(d), s["src_out"] - s["src_in"]) for _, s, d, _ in L if d]
    if not P_:
        none.append(name); continue
    mean = sum(x * n for x, n in P_) / sum(n for _, n in P_)
    if abs(mean) * 100 > a.tol:
        off.append("%s: średnio %+.1f%%" % (name, mean * 100))
    side += [(-abs(m), "%s ujęcie %d, %.1f s w pliku: %+.1f%%" % (name, k, s["src_in"] / b.fps, m * 100)) for k, s, d, m in L if d and abs(m) > SIDE]
print("%s v%d, %s: %d ujęć, %d par rolka-osoba" % (a.rec, a.version, "plik kamery" if done else "plan", len(S), len(G)))
for t, L in (("KADR SKACZE", jump), ("ŚREDNIA POZA OSIĄ", off), ("BEZ POMIARU (oceń okiem)", none), ("twarz z boku", [t for _, t in sorted(side)]), ("stały punkt (oceń okiem)", fixed)):
    if L:
        print("%s: %d" % (t, len(L)), *L, sep="\n  ")
sys.exit(1 if jump or off or none else 0)
