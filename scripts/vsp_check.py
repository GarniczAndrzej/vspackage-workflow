"""vsp check: a quick check of every rendered reel.

  vsp check JOB [--v N] [--only m01,m02] [--force] [--full]   checks the newest version (or vN), prints what is wrong
  vsp check JOB ok MAT GRUPA "powód" [--v N]           the agent looked (or listened) and it is fine: GRUPA is kadr,
                                                       warstwy, slowa, dzwiek or plik; the note leaves the page

`vsp render` runs it after rendering and `vsp review JOB build` runs it for what is not checked yet. The usual run is the
quick one (a few seconds a reel): no "slowa", because it needs a transcription and a person hears it faster; the page then shows errors only. --full, or config.json "check" "full": true, adds the words and the page
shows the warnings too. Nothing is kept off the page, unless config.json "check" has "block": true: then a material with
an error ("blad") waits for a fix. A warning ("uwaga") and "brak" (could not be checked) never stop it.
Results: review/renders/vN/check.json. A new render of a material is checked again, an "ok" does not carry over.

What is checked:
  kadr     (portrait) RL16: one X of the frame per person in the whole reel, and the face on the axis on average.
           The frame's X comes from the plan (work/<REC>_src_vN.json of vsp reels, extra.json "frames"), the face from
           the clean picture (vsp render: covers/<mNN>-clean.mp4). A person who leans out for a moment is not an error;
           far from the axis most of the time, or no face for a while, is a warning. A version is measured with the plan it
           was rendered from (plan.json next to result.json); when that one is not known, the group says so.
  warstwy  captions, boards and other layers: not on a face, not on each other, not under the captions' shade (OG18,
           RL15). Read from the layers' mattes (vsp render: covers/<mNN>-L<k>.mp4). A layer that fills the frame is
           meant to cover it and is left out. In reels also the bottom edge (RL1, RL5; a layer with "logo" in its name
           is left out) and one height of the captions (NP16; "caption_moves" in the design system allows another).
  slowa    what is really heard (WhisperX with a verbatim prompt), in reels and in any job with pauses cut: "eee" and
           "yyy" are an error when the user chose to cut them (job.json "pauses" = cut, OG1), nothing with "keep", a
           warning when the user was not asked. Long silences only with cut, as a warning (RP4); silence after the last word
           of a reel is always an error (RL7). The words at every cut: a clipped word is an error when the sound runs
           through the cut AND the word is not heard; one of the two is a warning to listen to. "Not heard" and "said
           twice" count only when a second reading, letter by letter (hear_worker.py "ctc"), says the same.
  dzwiek   without Resolve: -14 LUFS and the true peak (OG2); always: the voice must survive mono (left and right in phase).
  plik     length, black frames (also under the captions: from the clean picture), a thin line at the edge of the picture
           (green, or there for one frame), picture and sound equally long (OG3).
A draft (result.json "draft") gets only "kadr" and is never stopped.
Limits: config.json "check", a design system overrides them in system.json "check".
Faces: Apple Vision (scripts/vsp_faces.py, shared with the framing in vsp reels).
"""
import argparse
import array
import difflib
import glob
import json
import math
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsp_faces  # noqa: E402
import vsplib  # noqa: E402

CODE = 3   # raise it when a check changes its meaning: everything is checked again
HERE = os.path.dirname(os.path.abspath(__file__))
GROUPS = {"kadr": "Kadr", "warstwy": "Napisy i plansze", "slowa": "Słowa", "dzwiek": "Głośność", "plik": "Plik"}
RANK = {"ok": 0, "brak": 1, "uwaga": 2, "blad": 3}
SIGN = {"ok": "ok", "brak": "nie sprawdzono", "uwaga": "uwaga", "blad": "BŁĄD"}
CELLS = 90             # the mattes are compared on a grid this wide (short side), about 12 px of a 1080 px frame
PER_S = 5              # frames looked at per second
SHADE = "Cień pod napisami"   # vsp_render.SHADE_LABEL
FILLERS = vsplib.FILLERS - {"mhm", "hmm"}   # those two are a listener's reaction


def reels_spec(job):
    """work/reels.json of vsp reels (a dict); a list there is not a spec."""
    d = vsplib.load_json(os.path.join(job["_dir"], "work", "reels.json"), {})
    return d if isinstance(d, dict) else {}


def limits(job):
    ds = vsplib.job_ds(job) if vsplib.is_no_ds(job) else vsplib.load_ds(job["design_system"]) if job.get("design_system") else {}
    out = dict(vsplib.config()["check"], **((ds or {}).get("check") or {}))
    style = reels_spec(job).get("style")   # the look of vsp reels
    if isinstance(style, str) and vsplib.ds_exists(style):
        out.update(vsplib.load_ds(style).get("check") or {})
    return out


def ff(args):
    return subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats"] + args, capture_output=True)


def pl(x, digits=1):
    return ("%.*f" % (digits, x)).replace(".", ",")


def at(t):
    return "%d:%02d" % (int(t) // 60, int(t) % 60)


def group(k, bad=(), warn=(), ok="", none=None):
    """One group of the result. bad, warn: [(seconds or None, text)]; none: why it could not be checked."""
    s = "blad" if bad else "uwaga" if warn else "brak" if none else "ok"
    hits = [{"s": q, "at": None if t is None else round(t, 2), "x": x} for q, L in (("blad", bad), ("uwaga", warn)) for t, x in L]
    if none and hits:
        hits.append({"s": "brak", "at": None, "x": none})
    return {"id": k, "k": GROUPS[k], "s": s, "t": none if s == "brak" else ok if s == "ok" else "", "hits": hits}


# ---------- shots: who is in the frame and where the frame stands ----------

STALE = "kadr niesprawdzony, plan nowszy niż render"


def save_plan(out_dir, items, plan, extra):
    """vsp render: the cut and the framing every material of this version was made from, in plan.json next to result.json.
    The job's plan moves on with the next version (a longer reel shifts the ones after it), the check of this one must not."""
    path = os.path.join(out_dir, "plan.json")
    data = vsplib.load_json(path, {"items": {}})
    cut = lambda L, it: [x for x in L or [] if x["rec_in"] < it["rec_out"] and x["rec_out"] > it["rec_in"]]
    speed = float(extra.get("speed") or 1.0)
    for it in items:   # the plan is in the time before "speed"
        far = {"rec_in": it["rec_in"], "rec_out": it["rec_in"] + int(math.ceil((it["rec_out"] - it["rec_in"]) * speed))}
        data["items"][it["mat"]] = {"rec_in": it["rec_in"], "rec_out": it["rec_out"], "segments": cut(plan.get("segments"), far),
                                    "extra": {k: v for k, v in (("speed", extra.get("speed")), ("outro", extra.get("outro")), ("frames", cut(extra.get("frames"), far))) if v}}
    vsplib.save_json(path, data)


def plan_out(it, extra):
    """Where the material ends in the plan: without the end board, before "speed"."""
    tail = int((extra.get("outro") or {}).get("tail") or 0)
    return it["rec_in"] + int(round((it["rec_out"] - it["rec_in"] - tail) * float(extra.get("speed") or 1.0)))


def plan_of(job, r, it):
    """(cut plan, extra.json) that material `it` of version r was rendered from, None when it is not certain: saved with the
    version (save_plan); for older versions the plan that was in force when the file was made, from the job or from the
    copies vsp reels plan leaves in work/**/przed_vN (they keep the time the plan was written)."""
    own = vsplib.load_json(os.path.join(r["_dir"], "plan.json"), {"items": {}})["items"].get(it["mat"])
    if own and (own["rec_in"], own["rec_out"]) == (it["rec_in"], it["rec_out"]):
        return own, own["extra"]
    now, lay = os.path.join(job["_dir"], "cut", "cut_plan.json"), os.path.join(job["_dir"], "layers", "extra.json")
    video = it.get("sound_before") or it["file"]   # --sound-only makes a new file with the old picture
    if not os.path.exists(video) or not os.path.exists(now):
        return {}, {}
    made = os.path.getmtime(video)
    old = glob.glob(os.path.join(job["_dir"], "work", "przed_v*", "cut_plan.json")) + glob.glob(os.path.join(job["_dir"], "work", "*", "przed_v*", "cut_plan.json"))
    path = max((p for p in old + [now] if os.path.getmtime(p) <= made), key=lambda p: (os.path.getmtime(p), p == now), default=None)
    if not path:
        return None
    ex_p = lay if path == now else os.path.join(os.path.dirname(path), "extra.json")
    plan, extra = vsplib.load_json(path), vsplib.load_json(ex_p, {})
    P = [s for s in plan.get("segments") or [] if s["rec_in"] < plan_out(it, extra) and s["rec_out"] > it["rec_in"]]
    fits = bool(P) and min(s["rec_in"] for s in P) == it["rec_in"] and max(s["rec_out"] for s in P) == plan_out(it, extra)
    fresh = path == now and (not os.path.exists(lay) or os.path.getmtime(lay) <= made)
    return (plan, extra) if fresh or fits and (path != now or not extra.get("frames")) else None


def shots(job, m, plan, extra):
    """[{who, a, b, cx, vw, moving, manual}] of material m, seconds from its start. cx and vw: the frame's centre and
    width in the source (one unit), None when the plan does not say."""
    fps, S, out = float(m["fps"]), float(extra.get("speed") or 1.0), []
    for s in sorted(plan.get("segments") or [], key=lambda s: s["rec_in"]):
        if s["rec_out"] <= m["rec_in"] or s["rec_in"] >= m["plan_out"]:
            continue
        man = manifest(job, s)
        if man:
            rel = (s["rec_in"] - m["rec_in"]) / fps - s["src_in"] / float(s["src_fps"])
            for r in man["reels"]:
                for x in r["shots"]:
                    a, b = x["src_in"] / man["fps"] + rel, x["src_out"] / man["fps"] + rel
                    if b > 0 and a < (m["plan_out"] - m["rec_in"]) / fps and "crop" in x and not x.get("split"):   # the split screen shows two frames at once
                        out.append({"who": x["who"], "named": True, "a": a / S, "b": b / S, "cx": x["crop"][2] + x["crop"][0] / 2.0,
                                    "vw": float(x["crop"][0]), "moving": False, "manual": (r["id"], x["who"]) in man["manual"]})
            continue
        for p in s.get("video") or [{"rec_in": s["rec_in"], "rec_out": s["rec_out"]}]:
            fr = [f for f in extra.get("frames") or [] if f["rec_in"] < p["rec_out"] and f["rec_out"] > p["rec_in"]]
            cuts = sorted({p["rec_in"], p["rec_out"]} | {x for f in fr for x in (f["rec_in"], f["rec_out"]) if p["rec_in"] < x < p["rec_out"]})
            for a, b in zip(cuts, cuts[1:]):
                f = next((f for f in fr if f["rec_in"] <= a < f["rec_out"]), None)
                z = float((f or {}).get("zoom") or 1.0)
                out.append({"who": (f or {}).get("who") or p.get("clip") or s["src"], "named": bool((f or {}).get("who")),
                            "a": (a - m["rec_in"]) / fps / S, "b": (b - m["rec_in"]) / fps / S,
                            "cx": 0.5 - float(f.get("pan") or 0) / (m["tw"] * z) if f else None, "vw": 1.0 / z,
                            "moving": bool(f and f.get("track")), "manual": False})
    return people(out)


_MAN, _MAN_LOCK = {}, threading.Lock()   # the reels are checked in parallel


def manifest(job, seg):
    with _MAN_LOCK:
        return _manifest(job, seg)


def _manifest(job, seg):
    """work/<REC>_src_vN.json of the camera file this segment comes from (vsp reels), with "manual": the
    (reel, person) pairs whose X was set by hand; None for any other source."""
    path = (vsplib.source_of(job, seg["src"]) or {}).get("path") or seg["src"]
    key = (job["_dir"], os.path.basename(path))
    if key not in _MAN:
        _MAN[key] = None
        found = glob.glob(os.path.join(job["_dir"], "work", "**", "*_src_v*.json"), recursive=True)   # also work/<reel>/
        for p in sorted(found, key=lambda p: -p.count(os.sep)):   # the one straight in work/ wins
            d = vsplib.load_json(p)
            if os.path.basename(d.get("file") or "") != key[1]:
                continue
            rec = os.path.basename(p).split("_src_v")[0]
            cfg = vsplib.load_json(os.path.join(job["_dir"], "work", "recordings.json"), {}).get("recordings", {}).get(rec, {})
            specs = {r["id"]: r for r in reels_spec(job).get("reels", [])}
            fixed = {w for w, c in cfg.get("cams", {}).items() if c.get("point")}
            d["manual"] = {(r["id"], x["who"]) for r in d["reels"] for x in r["shots"]
                           if x["who"] in fixed or (specs.get(r["id"], {}).get("face", {}).get(x["who"]) or [None])[0] is not None}
            d["mix"] = os.path.join(job.get("media_dir") or "", "Audio", cfg["mix"]) if cfg.get("mix") else None
            _MAN[key] = d
    return _MAN[key]


def people(S):
    """A source with several people in it and no "who": frames that stand far apart (over a third of their width) show
    different people."""
    for who in {s["who"] for s in S if not s["named"]}:
        L = sorted((s for s in S if s["who"] == who and not s["named"] and s["cx"] is not None), key=lambda s: s["cx"])
        n = 1
        for p, s in zip([None] + L, L):
            if p and s["cx"] - p["cx"] > 0.35 * max(p["vw"], s["vw"]):
                n += 1
            s["_n"] = n
        for s in L:
            k = s.pop("_n")
            if n > 1:
                s["who"] = "%s, osoba %d" % (who, k)
    return S


# ---------- faces ----------

def faces(path, ts):
    """{index of ts: [(x0, y0, x1, y1, x of the head)]}, fractions of the frame; None without a detector."""
    R = vsp_faces.measure(path, ts)
    if R is None:
        return None
    return {k: [(q[0], q[1], q[2], q[3], (q[4] + q[6]) / 2) for q in F] for k, F in enumerate(R) if F}


def speaker(F):
    """The face the frame is about: of the big ones, the closest to the axis."""
    big = max(q[2] - q[0] for q in F)
    return min((q for q in F if q[2] - q[0] >= 0.5 * big), key=lambda q: abs(q[4] - 0.5))


def check_frame(S, F, ts, lim):
    bad, warn, by = [], [], {}
    for s in S:
        by.setdefault(s["who"], []).append(s)
    if not by:
        return group("kadr", none="brak planu cięcia, nie wiadomo, kto jest w kadrze")
    good, blind = [], False
    need = max(1, int(round(lim["min_s"] * PER_S)))
    for who, L in sorted(by.items()):
        X = [s for s in L if s["cx"] is not None]
        if any(s["moving"] for s in L):
            bad.append((next(s["a"] for s in L if s["moving"]), "%s: kadr jedzie za twarzą" % who))
        if X:
            jump = (max(s["cx"] for s in X) - min(s["cx"] for s in X)) / max(s["vw"] for s in X)
            if jump > lim["frame_jump"]:
                base = X[0]["cx"]
                t = next((s["a"] for s in X if abs(s["cx"] - base) / s["vw"] > lim["frame_jump"] / 2), X[0]["a"])
                bad.append((t, "%s: kadr stoi w różnych miejscach, różnica %s%% szerokości" % (who, pl(100 * jump))))
        if F is None:
            blind = True
            continue
        on = [any(s["a"] + 0.04 <= t < s["b"] - 0.04 for s in L) for t in ts]
        P = [speaker(F[k])[4] - 0.5 for k in range(len(ts)) if on[k] and k in F]
        if len(P) >= 3:
            away = sum(abs(x) > lim["lean"] for x in P) / float(len(P))
            if away > lim["lean_share"]:
                warn.append((L[0]["a"], "%s: twarz przez %d%% czasu dalej niż %d%% szerokości od środka" % (who, round(100 * away), round(100 * lim["lean"]))))
            gone = spans([1 if on[k] and k not in F else 0 for k in range(len(ts))], ts, need)
            if gone:
                t0, t1, _ = max(gone, key=lambda x: x[1] - x[0])
                warn.append((t0, "%s: nie widać twarzy, najdłużej %s s%s" % (who, pl(t1 - t0 + 1.0 / PER_S), " (takich miejsc: %d)" % len(gone) if len(gone) > 1 else "")))
        if any(s["manual"] for s in L):
            warn.append((L[0]["a"], "%s: miejsce kadru ustawione ręcznie, bez pomiaru twarzy" % who))
        elif len(P) < 3:
            if sum(s["b"] - s["a"] for s in L) >= 1:
                warn.append((L[0]["a"], "%s: nie udało się znaleźć twarzy" % who))
        else:
            off = sum(P) / len(P)
            if abs(off) > lim["face_off"]:
                bad.append((L[0]["a"], "%s: twarz średnio %s%% szerokości %s od środka" % (who, pl(100 * abs(off)), "na prawo" if off > 0 else "na lewo")))
            else:
                good.append("%s%%" % pl(100 * abs(off)))
    return group("kadr", bad, warn, "Kadr stoi w miejscu, twarz średnio na środku (odchylenie do %s)." % max(good, key=lambda x: float(x[:-1].replace(",", "."))) if good else "",
                 none="nie zmierzono twarzy (brak detektora)" if blind else
                 "nie sprawdzono, czy kadr stoi w miejscu (plan nie podaje jego położenia)" if all(s["cx"] is None for s in S) else None)


# ---------- layers ----------

class Grid:
    """A layer's matte in one moment as one big integer, a bit per cell."""

    def __init__(self, w, h):
        self.w, self.h = w, h

    def read(self, path, stack, step, level):
        """The matte half of a covers file (vsp_render.render_covers), every step-th frame."""
        crop = "crop=iw/2:ih:iw/2:0" if stack == "h" else "crop=iw:ih/2:0:ih/2"
        r = ff(["-v", "error", "-i", path, "-an", "-vf", "%s,select='not(mod(n,%d))',scale=%d:%d:flags=area,format=yuv420p,extractplanes=y" % (crop, step, self.w, self.h),
                "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
        if r.returncode:
            raise RuntimeError(r.stderr.decode()[-300:])
        cut = 16 + level * 219   # tv range
        table, n = bytes(49 if v >= cut else 48 for v in range(256)), self.w * self.h
        return [self.close(int(r.stdout[k:k + n].translate(table), 2)) for k in range(0, len(r.stdout) - n + 1, n)]

    @staticmethod
    def close(m):
        """Fills the gaps between letters (up to four cells), so a line of text is one shape."""
        if m:
            m = m | m << 1 | m << 2 | m >> 1 | m >> 2
            m = m & m << 1 & m << 2 & m >> 1 & m >> 2
        return m

    def box(self, x0, y0, x1, y1):
        a, b = max(0, int(round(x0 * self.w))), min(self.w, int(round(x1 * self.w)))
        row = ((1 << max(0, b - a)) - 1) << (self.w - b) if b > a else 0
        m = 0
        for y in range(max(0, int(round(y0 * self.h))), min(self.h, int(round(y1 * self.h)))):
            m |= row << (self.w * (self.h - 1 - y))
        return m


def bits(m):
    return bin(m).count("1")


def spans(V, ts, need):
    """Values per moment (0 = fine) -> [(from, to, the largest)] of runs at least `need` moments long."""
    out, k = [], 0
    while k < len(V):
        j = k
        while j < len(V) and V[j]:
            j += 1
        if j - k >= need:
            out.append((ts[k], ts[j - 1], max(V[k:j])))
        k = j + 1
    return out


def check_layers(info, folder, F, ts, step, lim, portrait, heights):
    """info: covers/<mNN>.json (layers from the bottom to the top)."""
    if info is None:
        return group("warstwy", none="render nie ma osobnych warstw")
    if not info["layers"]:
        return group("warstwy", ok="Rolka nie ma napisów ani plansz.")
    k = CELLS / float(min(info["w"], info["h"]))
    g = Grid(int(round(info["w"] * k)), int(round(info["h"] * k)))
    total, names, M = g.w * g.h, [x["label"] for x in info["layers"]], []
    for x in info["layers"]:
        try:
            M.append(g.read(os.path.join(folder, x["file"]), info["stack"], step, 0.2 if x["label"] == SHADE else 0.4))
        except RuntimeError as e:
            print("  warstwa %s nie do odczytania: %s" % (x["file"], e), file=sys.stderr)
            return group("warstwy", none="nie udało się odczytać warstw")
    n = min([len(ts)] + [len(x) for x in M])
    size = [[bits(m) for m in x[:n]] for x in M]
    full = [[c > 0.85 * total for c in x] for x in size]
    need, bad, warn = max(1, int(round(lim["min_s"] * PER_S))), [], []
    if portrait and len(heights) > 1 and not lim["caption_moves"]:
        warn.append((None, "napisy stoją na różnych wysokościach: %s H" % ", ".join(pl(y, 2) for y in sorted(heights))))
    for i, a in enumerate(names):
        if a == "Przejścia":   # a flash covers the whole picture for a few frames on purpose
            continue
        if a == SHADE:
            for j in range(i):   # below the shade: greyed out by it
                if names[j] in (SHADE, "Stocki", "Przejścia") or names[j] == "Napisy":
                    continue
                V = [bits(M[i][q] & M[j][q]) / float(size[j][q]) if size[j][q] and not full[j][q] else 0 for q in range(n)]
                bad += [(t0, "%s pod cieniem napisów (%s-%s)" % (names[j], at(t0), at(t1))) for t0, t1, _ in spans([v if v > 0.1 else 0 for v in V], ts, need)]
            continue
        if portrait and "logo" not in a.lower():
            low = [1 - ((m & -m).bit_length() - 1) // g.w / float(g.h) if m and not full[i][q] else 0 for q, m in enumerate(M[i][:n])]
            over = spans([v if v > lim["bottom_max"] + 1.01 / g.h else 0 for v in low], ts, need)
            for L, S, edge in ((bad, over, "bottom_max"), (warn, [] if over else spans([v if v > lim["bottom_warn"] + 1.01 / g.h else 0 for v in low], ts, need)[:1], "bottom_warn")):
                L += [(t0, "%s sięga do %s wysokości kadru, granica %s" % (a, pl(v, 2), pl(lim[edge], 2))) for t0, _, v in S]
        for j in range(i + 1, len(names)):
            if names[j] in (SHADE, "Przejścia", a):
                continue
            V = []
            for q in range(n):
                c = 0 if full[i][q] or full[j][q] else bits(M[i][q] & M[j][q])
                V.append(c if c >= max(3, 0.01 * min(size[i][q], size[j][q])) else 0)
            bad += [(t0, "%s i %s zachodzą na siebie (%s-%s)" % (a, names[j], at(t0), at(t1))) for t0, t1, _ in spans(V, ts, need)]
        if F is None:
            continue
        V = []
        for q in range(n):
            v = 0
            if size[i][q] and not full[i][q] and q in F and not any(full[p][q] for p in range(len(names))):   # under a full layer the face is not on screen
                big = max(f[2] - f[0] for f in F[q])
                for f in F[q]:
                    if f[2] - f[0] >= 0.4 * big:
                        b = g.box(*f[:4])
                        v = max(v, bits(b & M[i][q]) / float(bits(b) or 1))
            V.append(v if v > lim["face_touch"] else 0)
        for t0, t1, v in spans(V, ts, need):
            hard = v >= lim["face_cover"]
            (bad if hard else warn).append((t0, "%s %s, zasłania do %d%% (%s-%s)" % (a, "na twarzy" if hard else "dotyka twarzy", round(100 * v), at(t0), at(t1))))
    return group("warstwy", sorted(bad), sorted(warn, key=lambda x: x[0] or 0), ok="Nic nie zasłania twarzy, warstwy na siebie nie zachodzą.",
                 none="nie sprawdzono, czy warstwy zasłaniają twarz (brak pomiaru twarzy)" if F is None else None)


# ---------- words ----------

def cuts(job, m):
    """The joints of material m: [{"t", "out": (file, s) or None, "in": (file, s) or None}] with the places in the sound
    where the piece before the joint ends and the one after it begins (the start and the end of the reel too)."""
    plan = vsplib.load_json(os.path.join(job["_dir"], "cut", "cut_plan.json"), {})
    extra = vsplib.load_json(os.path.join(job["_dir"], "layers", "extra.json"), {})
    fps, S, P = float(m["fps"]), float(extra.get("speed") or 1.0), []
    for s in sorted(plan.get("segments") or [], key=lambda s: s["rec_in"]):
        if s["rec_out"] <= m["rec_in"] or s["rec_in"] >= m["plan_out"]:
            continue
        a, man = (s["rec_in"] - m["rec_in"]) / fps, manifest(job, s)
        if man and man["mix"]:
            for r in man["reels"]:
                for x in r["shots"]:
                    t = x["src_in"] / man["fps"] - s["src_in"] / float(s["src_fps"]) + a
                    if -0.05 <= t < (s["rec_out"] - m["rec_in"]) / fps:
                        d = (x["src_out"] - x["src_in"]) / man["fps"]
                        if x.get("joined") and P:
                            P[-1][1], P[-1][4] = t + d, x["mix_b"]
                        else:
                            P.append([t, t + d, man["mix"], x["mix_a"], x["mix_b"]])
        else:
            src = vsplib.source_of(job, s["src"])
            p = src.get("path") or vsplib.media_file(job, src)[0]
            P.append([a, a + (s["rec_out"] - s["rec_in"]) / fps, p, s["src_in"] / float(s["src_fps"]), s["src_out"] / float(s["src_fps"])])
    if not P:
        return []
    out = [{"t": 0.0, "out": None, "in": (P[0][2], P[0][3])}]
    for p, q in zip(P, P[1:]):
        if p[2] != q[2] or abs(p[4] - q[3]) > 0.02:   # the sound really jumps here
            out.append({"t": q[0] / S, "out": (p[2], p[4]), "in": (q[2], q[3])})
    return out + [{"t": P[-1][1] / S, "out": (P[-1][2], P[-1][4]), "in": None}]


def dip(path, t):
    """How far (dB) the sound falls within 40 ms of the moment t of the file, under the loud speech around: a small number
    means that it runs on through t. None when the file is not there or nobody speaks."""
    if not path or not os.path.exists(path):
        return None
    t0 = max(0.0, t - 1.5)
    r = ff(["-v", "error", "-ss", "%.3f" % t0, "-t", "3", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"])
    x = array.array("h", r.stdout[:len(r.stdout) // 2 * 2])
    n = 320   # 20 ms
    L = [10 * math.log10(sum(v * v for v in x[i:i + n]) / float(n) + 1e-3) for i in range(0, len(x) - n + 1, n // 2)]
    if not L:
        return None
    k = int((t - t0) * 16000 / (n // 2))
    near = L[max(0, k - 4):k + 4]
    loud = sorted(L)[int(0.95 * (len(L) - 1))]
    return loud - min(near) if near and loud > 40 else None


def norm(s):
    return re.sub(r"[^\w]", "", s.lower())


def heard_flags(want, heard):
    """For every wanted word: is it in what was heard (same place in the text, the same or nearly the same word)?"""
    ok = [False] * len(want)
    for tag, a, b, c, d in difflib.SequenceMatcher(None, want, heard, autojunk=False).get_opcodes():
        for i in range(a, b):
            ok[i] = tag == "equal" or any(difflib.SequenceMatcher(None, want[i], h).ratio() >= 0.75 for h in heard[c:d]) \
                or bool(re.search(r"\d", want[i])) or want[i] in "".join(heard[c:d])
    return ok


def spelled(word, a, b, ctc):
    """How many times the letter-by-letter reading has the word between a and b seconds. It has no language model, so
    longer words need not be the same, only close; it may also write two words as one."""
    w, near = norm(word), [norm(c["text"]) for c in ctc if c["end"] > a and c["start"] < b]
    n = sum(q == w or len(w) > 3 and difflib.SequenceMatcher(None, w, q).ratio() >= 0.7 for q in near)
    return n or (1 if len(w) > 3 and w in "".join(near) else 0)


def check_words(job, m, want, heard, lim):
    """want: words of the reel after readback; heard: hear_worker's result (None: no transcription)."""
    bad, warn = [], []
    ctc, heard = (heard or {}).get("ctc"), heard["words"] if heard else None
    H = [w for w in heard or [] if norm(w["text"])]
    if want and not H:   # speech in the plan and nothing heard: the transcription failed, not the reel
        heard = None
    clean = [w for w in H if norm(w["text"]) not in FILLERS]
    ok = heard_flags([norm(w["t"]) for w in want], [norm(w["text"]) for w in clean]) if heard is not None else None
    J = cuts(job, m)
    for c in J:
        for side, w in (("out", next((i for i in reversed(range(len(want))) if want[i]["s"] < c["t"] - 0.02), None)),
                        ("in", next((i for i in range(len(want)) if want[i]["s"] >= c["t"] - 0.1), None))):
            if not c[side]:
                continue
            d, lost = dip(*c[side]), ok is not None and w is not None and not ok[w]
            if lost and ctc is not None:
                lost = not spelled(want[w]["t"], c["t"] - (0.8 if side == "out" else 0.2), c["t"] + (0.2 if side == "out" else 0.8), ctc)
            runs = d is not None and d < lim["cut_db"]
            word = want[w]["t"] if w is not None else ""
            where = "początek" if side == "in" else "koniec"
            if runs and lost:
                bad.append((c["t"], "ucięty %s słowa \"%s\"" % (where, word)))
            elif lost:
                warn.append((c["t"], "przy cięciu nie słychać wyraźnie słowa \"%s\"" % word))
            elif runs and d < lim["cut_warn_db"]:
                warn.append((c["t"], ("cięcie w dźwięku przy słowie \"%s\", do odsłuchu" % word) if word else "cięcie w dźwięku, do odsłuchu"))
    fills = [(w.get("start"), "słychać \"%s\"" % w["text"].strip(" ,.")) for w in H if norm(w["text"]) in FILLERS]
    pauses = job.get("pauses")
    if pauses != "keep":
        (bad if pauses == "cut" else warn).extend(fills)
    for p, q in zip(clean, clean[1:]):
        if pauses != "keep" and norm(p["text"]) == norm(q["text"]):
            t, u = p.get("start"), q.get("end")
            if any(norm(x["t"]) == norm(y["t"]) == norm(q["text"]) and (t is None or abs(x["s"] - t) < 1.5) for x, y in zip(want, want[1:])):
                continue   # said twice in the plan: meant
            if ctc is not None and t is not None and u is not None and spelled(q["text"], t - 0.2, u + 0.2, ctc) < 2:
                continue
            warn.append((q.get("start"), "powtórzone słowo \"%s\"" % q["text"].strip(" ,.")))
    key = lambda x: x[0] or 0
    return group("slowa", sorted(bad, key=key), sorted(warn, key=key),
                 "Słowa przy cięciach są całe%s." % ("" if pauses == "keep" else ", nie słychać \"yyy\""),
                 none="nie sprawdzono słów i \"yyy\" (brak WhisperX)" if heard is None else None)


def listen(job, files):
    """{file: hear_worker's result or None}; transcripts are kept by the sound itself, so a new version with the same sound is
    not transcribed again."""
    out, todo, keep = {}, [], os.path.join(job["_dir"], "review", "heard")
    os.makedirs(keep, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        md5 = list(ex.map(lambda f: ff(["-v", "error", "-i", f, "-vn", "-f", "md5", "-"]).stdout.decode().strip().split("=")[-1], files))
    where = {f: os.path.join(keep, h + ".json") for f, h in zip(files, md5) if h}
    todo = [[f, p] for f, p in where.items() if not os.path.exists(p) or "ctc" not in vsplib.load_json(p)]
    if todo and os.path.exists(vsplib.WHISPERX_PY):
        print("odsłuch %d plików (WhisperX)..." % len(todo), flush=True)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(todo, f)
        r = subprocess.run([vsplib.WHISPERX_PY, os.path.join(HERE, "hear_worker.py"), f.name, "--language", job.get("language") or "pl",
                            "--model", vsplib.config()["transcribe"]["model"]], stderr=subprocess.PIPE, text=True)
        os.unlink(f.name)
        if r.returncode:
            print("  odsłuch nie zadziałał: %s" % r.stderr[-400:], file=sys.stderr)
    for f in files:
        p = where.get(f)
        out[f] = vsplib.load_json(p) if p and os.path.exists(p) else None
    return out


# ---------- sound and file ----------

def black(path, t0, dur, amount):
    """[(start, length)] of the runs of black frames: at least `amount` % of the frame's points are black. Unlike
    blackdetect it also sees a single last frame."""
    r = ff((["-ss", "%.3f" % t0] if t0 else []) + ["-t", "%.3f" % dur, "-i", path, "-an", "-vf",
           "scale=180:-2,blackframe=amount=%d:threshold=24" % amount, "-fps_mode", "passthrough", "-f", "null", "-"])
    out = []
    for n, t in re.findall(r"frame:(\d+) pblack:\d+ pts:\S+ t:([\d.]+)", r.stderr.decode(errors="replace")):
        if out and int(n) == out[-1][2] + 1:
            out[-1][1:] = [float(t), int(n)]
        else:
            out.append([float(t), float(t), int(n)])
    return [(a, b - a) for a, b, _ in out]


EDGE = 7.0   # levels: a clean reel stays under about 4, a thin line at a cut was 10 to 54


def edges(path, t0, dur):
    """[(time, what)] of the thin lines at the edge of the picture: a green one (empty YUV) on any side, and a line at the
    top or the bottom that is there for one frame only. A zoom that starts a hair below 100% leaves the picture 2 px
    short for a frame."""
    W, H = 24, 8
    side = ["crop=iw:%d:0:0" % H, "crop=iw:%d:0:ih-%d,vflip" % (H, H), "crop=%d:ih:0:0,transpose=0" % H, "crop=%d:ih:iw-%d:0,transpose=1" % (H, H)]
    g = "[0:v]split=4[a0][a1][a2][a3];" + "".join("[a%d]%s,scale=%d:%d:flags=area,format=rgb24[b%d];" % (k, c, W, H, k)
                                                  for k, c in enumerate(side)) + "[b0][b1][b2][b3]vstack=4[o]"
    r = ff((["-ss", "%.3f" % t0] if t0 else []) + ["-t", "%.3f" % dur, "-i", path, "-an", "-filter_complex", g, "-map", "[o]",
           "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
    raw, size, out, med = r.stdout, W * H * 3 * 4, [], statistics.median
    n = len(raw) // size
    if not n:
        return []
    line = []   # per frame: top and bottom, two outer rows, how far each point is from the picture just inside
    for f in range(n):
        F, rows = raw[f * size:(f + 1) * size], []
        for e in range(4):
            E = F[e * W * H * 3:(e + 1) * W * H * 3]
            row = [E[y * W * 3:(y + 1) * W * 3] for y in range(H)]
            for y in (0, 1):
                green = [row[y][x + 1] - max(row[y][x], row[y][x + 2]) for x in range(0, W * 3, 3)]
                if med(green) > 3 and med(v - med(row[j][x * 3 + 1] - max(row[j][x * 3], row[j][x * 3 + 2]) for j in range(3, H))
                                          for x, v in enumerate(green)) > 5:
                    out.append((f, "zielona linia przy krawędzi obrazu"))
                    break
            if e < 2:
                inner = [sorted(c)[2] for c in zip(*row[3:])]
                rows += [[a - b for a, b in zip(row[y], inner)] for y in (0, 1)]
        line.append(rows)
    for f in range(1, n - 1):
        for k in range(4):
            d = [min(abs(a - b), abs(a - c)) for a, b, c in zip(line[f][k], line[f - 1][k], line[f + 1][k])]
            if med(max(d[x:x + 3]) for x in range(0, W * 3, 3)) > EDGE:
                out.append((f, "cienka linia przy krawędzi obrazu przez jedną klatkę"))
                break
    seen = {}
    for f, what in sorted(out, key=lambda x: (x[0], x[1][0] != "z")):
        seen.setdefault(f, what)
    return [(f * dur / n, w) for f, w in sorted(seen.items())]


MONO_DROP = -1.5   # dB: a voice in the middle loses nothing in mono, two unrelated channels lose 3
PHASE = ("w mono głos cichszy o %s dB: lewy i prawy kanał nie są zgodne w fazie albo głos jest tylko w jednym. "
         "Porównaj kanały z osobnymi mikrofonami i ustaw czysty: vsp job set JOB voice_channel left|right")


def mono_drop(path, spans):
    """How much quieter (dB) the loud parts are in mono (one speaker, many phones) than in stereo: median of the seconds
    within 10 dB of the loudest ones; None when mono or silent."""
    if vsplib.audio_channels(path) != 2:
        return None
    rows, sr = [], 8000
    for t, d in spans:
        raw = ff(["-ss", "%.3f" % t, "-t", "%.3f" % d, "-i", path, "-vn", "-ar", str(sr), "-f", "s16le", "-"]).stdout
        x = array.array("h", raw[:len(raw) // 4 * 4])
        for i in range(0, len(x) - 2 * sr + 1, 2 * sr):
            l, r = x[i:i + 2 * sr:2], x[i + 1:i + 2 * sr:2]
            e = sum(q * q for q in l) + sum(q * q for q in r)
            if e > 2 * sr * 30 ** 2:   # about -60 dBFS
                rows.append((e, sum((p + q) ** 2 for p, q in zip(l, r)) / 2.0))
    if not rows:
        return None
    top = sorted(e for e, _ in rows)[int(0.9 * (len(rows) - 1))]
    return statistics.median(10 * math.log10(max(m, 1.0) / e) for e, m in rows if e > top / 10)


def stop_phase(job, paths):
    """Stops the job before a render from a sound whose voice falls apart in mono, until "voice_channel" is decided."""
    if job.get("voice_channel"):
        return
    for p in sorted(paths):
        d = float(vsplib.ffprobe(p).get("duration") or 0)
        drop = mono_drop(p, [(d * k / 10.0, 8.0) for k in range(1, 10)] if d > 90 else [(0.0, d or 90.0)])
        if drop is not None and drop < MONO_DROP:
            raise SystemExit("STOP, %s: %s" % (os.path.basename(p), (PHASE % pl(-drop)).replace("JOB", job["name"])))


def check_media(it, r, lim, clean=None, voice=None):
    """(group plik, group dzwiek or None, silences [(start, length, at the end)])"""
    f, dur = it["file"], (it["rec_out"] - it["rec_in"]) / float(r["fps"])
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", f], capture_output=True, text=True)
    D = {s["codec_type"]: float(s.get("duration") or 0) for s in json.loads(p.stdout or "{}").get("streams", [])}
    bad, t0 = [], it.get("file_t0", 0.0)
    if "video" not in D or "audio" not in D:
        return group("plik", [(None, "plik bez %s" % ("obrazu" if "video" not in D else "dźwięku"))]), None, []
    if not t0 and D["video"] and abs(D["video"] - dur) > 1.5 / r["fps"]:
        bad.append((None, "długość %s s zamiast %s s" % (pl(D["video"], 2), pl(dur, 2))))
    if D["video"] and D["audio"] and abs(D["video"] - D["audio"]) > 0.1:
        bad.append((None, "obraz i dźwięk różnią się długością o %s s" % pl(abs(D["video"] - D["audio"]), 2)))
    e = ff((["-ss", "%.3f" % t0, "-t", "%.3f" % dur] if t0 else []) + ["-i", f, "-vf", "null",
           "-af", "silencedetect=noise=-42dB:d=%.2f,ebur128=peak=true" % lim["pause_s"], "-f", "null", "-"])
    log = e.stderr.decode(errors="replace")
    if e.returncode:
        return group("plik", [(None, "pliku nie da się odczytać do końca")]), None, []
    dark, fps = black(f, t0, dur, 98), float(r["fps"])
    if clean:   # captions over a black picture; a full board over it is fine, so the finished file must be mostly black too
        own = black(f, t0, dur, 50)
        dark += [x for x in black(clean, 0.0, dur, 98) if any(a - 0.02 <= x[0] <= a + d + 0.02 for a, d in own)
                 and not any(a - 0.02 <= x[0] <= a + d + 0.02 for a, d in dark)]
    bad += [(a, "czarny obraz (%s s)" % pl(d + 1 / fps, 2)) for a, d in sorted(dark)]
    bad += edges(f, t0, dur)
    file_g = group("plik", bad, ok="Bez czarnych klatek i linii przy krawędzi, długość zgodna z planem.")
    quiet = [(max(0.0, float(a)), float(d), float(a) + float(d) > dur - 0.1)
             for a, d in zip(re.findall(r"silence_start: (-?[\d.]+)", log), re.findall(r"silence_duration: ([\d.]+)", log))]
    I, pk = re.findall(r"I:\s+(-?[\d.]+|nan) LUFS", log), re.findall(r"Peak:\s+(-?[\d.]+|-?inf) dBFS", log)
    drop = mono_drop(f, [(t0, dur)])
    phase = [(None, PHASE % pl(-drop))] if drop is not None and drop < MONO_DROP else []
    bad, warn = ([], phase) if voice == "stereo" else (phase, [])
    if (r.get("source") or "resolve") == "resolve":   # OG2: with Resolve the sound is the user's
        return file_g, group("dzwiek", bad, warn) if phase else None, quiet
    if not I or not pk or I[-1] == "nan":
        return file_g, group("dzwiek", none="nie udało się zmierzyć głośności"), quiet
    i, k = float(I[-1]), float(pk[-1])
    if abs(i - lim["lufs"]) > lim["lufs_tol"]:
        bad.append((None, "%s LUFS zamiast %s" % (pl(i), pl(lim["lufs"], 0))))
    if k > lim["peak_max"]:
        bad.append((None, "szczyt %s dB, za wysoko" % pl(k)))
    return file_g, group("dzwiek", bad, warn, ok="%s LUFS, szczyt %s dB." % (pl(i), pl(k))), quiet


# ---------- one version ----------

def key_of(it, lim, covers, pauses):
    parts = [CODE, sorted((k, v) for k, v in lim.items() if k not in ("full", "block")), pauses]
    for p in (it["file"], covers):
        s = os.stat(p) if os.path.exists(p) else None
        parts.append([s.st_size, int(s.st_mtime)] if s else None)
    return vsplib.sha(json.dumps(parts + [it["rec_in"], it["rec_out"]]))


def status(item):
    """The worst group, the ones the agent accepted ("ok") left out."""
    s = [g["s"] for g in item["groups"] if g["id"] not in item.get("accepted", {})]
    return max(s, key=RANK.get) if s else "ok"


def load(r):
    return vsplib.load_json(os.path.join(r["_dir"], "check.json"), {"items": {}})


def failed(r):
    """Materials of version r with an error."""
    return set() if r.get("draft") else {m for m, x in load(r)["items"].items() if status(x) == "blad"}


def held(r):
    """Materials of version r that must not be on the page."""
    return failed(r) if vsplib.config()["check"]["block"] else set()


def run(job, r, only=None, force=False, quiet=False, full=False):
    """Checks what is not checked yet in version r (result.json with "_dir"), saves and returns {mat: item}."""
    lim, data, fps = limits(job), load(r), float(r["fps"])
    covers = os.path.join(r["_dir"], "covers")
    req = vsplib.load_json(os.path.join(job["_dir"], "review", "render_request.json"), {})
    ex = vsplib.load_json(os.path.join(job["_dir"], "layers", "extra.json"), {})
    speed, tail = float(ex.get("speed") or 1.0), int((ex.get("outro") or {}).get("tail") or 0)   # tail: the end board after the speech
    full = (full or lim["full"]) and not r.get("draft")
    todo = []
    for it in r["items"]:
        k = key_of(it, lim, os.path.join(covers, it["mat"] + ".json"), job.get("pauses"))
        old = data["items"].get(it["mat"], {})
        if (not only or it["mat"] in only) and (force or old.get("key") != k or full and not old.get("full")):
            todo.append((it, k))
    if not todo:
        return data["items"]
    print("kontrola v%d: %d materiałów" % (r["v"], len(todo)), flush=True)
    dims = {it["mat"]: vsplib.ffprobe(it["file"])["video"] or {"width": 0, "height": 0} for it, _ in todo}
    tall = {mat for mat, d in dims.items() if d["height"] > d["width"]}
    draft = bool(r.get("draft"))
    spoken = set() if not full else {it["mat"] for it, _ in todo if it["mat"] in tall or job.get("pauses") == "cut"}
    heard = listen(job, [it["file"] for it, _ in todo if it["mat"] in spoken])
    rb_p = os.path.join(job["_dir"], "cut", "readback.json")
    words = vsplib.timeline_words(vsplib.load_json(rb_p)) if os.path.exists(rb_p) and full else []
    cues = [] if draft else vsplib.load_json(os.path.join(job["_dir"], "captions", "cues.json"), {}).get("cues") or []

    def one(x):
        it, k = x
        mat, portrait = it["mat"], it["mat"] in tall
        m = {"rec_in": it["rec_in"], "plan_out": it["rec_in"] + int(round((it["rec_out"] - it["rec_in"] - tail) * speed)), "fps": fps,
             "tw": (req.get("timeline_size") or [dims[mat]["width"]])[0]}
        step = max(1, int(round(fps / PER_S)))
        n = [q for q in range(0, it["rec_out"] - it["rec_in"], step)]
        ts = [(q + 0.5) / fps for q in n]
        cj = os.path.join(covers, mat + ".json")
        info = vsplib.load_json(cj) if os.path.exists(cj) else None
        clean = os.path.join(covers, mat + "-clean.mp4")
        if info is not None and info["layers"] and not os.path.exists(clean):   # layers rendered before the check was there
            info = None
        base, t0 = (clean, 0.0) if os.path.exists(clean) else (it["file"], it.get("file_t0", 0.0))
        F = faces(base, [t + t0 for t in ts]) if portrait or (info and info["layers"]) else None
        G = []
        if portrait:
            known = plan_of(job, r, it)
            G = [check_frame(shots(job, dict(m, plan_out=plan_out(it, known[1])), *known), F, ts, lim) if known else group("kadr", none=STALE)]
        if not draft:
            a, b = it["rec_in"] / fps, it["rec_out"] / fps
            C = [c for c in cues if a - 0.01 <= c.get("start", -1) < b and not c.get("off")]
            G.append(check_layers(info, covers, F, ts, step, lim, portrait, caption_heights(job, C)))
            file_g, sound_g, quiet = check_media(it, r, lim, clean if base == clean else None, job.get("voice_channel"))
            if mat in spoken:
                w = [dict(q, s=q["s"] - a, e=q["e"] - a) for q in words if a <= (q["s"] + q["e"]) / 2 < b]
                g = check_words(job, m, w, heard.get(it["file"]), lim)
                for t, d, last in quiet:
                    s = "blad" if last and portrait else "uwaga" if job.get("pauses") == "cut" and not last else None
                    if s:
                        g["hits"].append({"s": s, "at": round(t, 2), "x": "cisza %s s %s" % (pl(d), "na końcu" if last else "w środku")})
                        g["s"], g["t"] = max(g["s"], s, key=RANK.get), ""
                G.append(g)
            elif portrait:   # RL7 needs no transcription
                for t, d, last in quiet:
                    if last:
                        file_g["hits"].append({"s": "blad", "at": round(t, 2), "x": "cisza %s s na końcu" % pl(d)})
                        file_g["s"], file_g["t"] = "blad", ""
            G += [g for g in (sound_g, file_g) if g]
        return mat, {"key": k, "name": it["name"], "at": vsplib.now(), "full": full, "groups": G}

    with ThreadPoolExecutor(3) as ex:
        for mat, item in ex.map(one, todo):
            data["items"][mat] = item
            if not quiet:
                show(mat, item)
    vsplib.save_json(os.path.join(r["_dir"], "check.json"), data)
    return data["items"]


def caption_heights(job, cues):
    """Heights (fraction of the frame) the captions of one reel stand at. A planned glide (extra.json
    "captions_glide", an exception of the design system) counts as one."""
    ys = {c.get("y") for c in cues}
    extra = vsplib.load_json(os.path.join(job["_dir"], "layers", "extra.json"), {})
    if len(ys) < 2 or extra.get("captions_glide"):
        return set()
    p = vsplib.load_json(os.path.join(job["_dir"], "captions", "cues.json"), {}).get("preset") or {}
    own = (p.get("area") or {}).get("y")
    return {round(float(own if y is None else y), 3) for y in ys if y is not None or own}


def show(mat, item):
    print("  %s %s: %s" % (mat, item["name"], SIGN[status(item)]), flush=True)
    for g in item["groups"]:
        if g["id"] in item.get("accepted", {}):
            print("      %s: ręcznie ok, %s" % (g["k"], item["accepted"][g["id"]]))
        elif g["s"] == "brak":
            print("      %s: %s" % (g["k"], g["t"]))
        else:
            for h in g["hits"]:
                print("      %s, %s: %s%s" % (g["k"], SIGN[h["s"]], h["x"], "" if h["at"] is None else "  [%s s]" % pl(h["at"], 2)))


def for_page(r, mat):
    """The small note at the reel's comments on the review page: [{at, x}] of the errors (after --full also of the
    warnings), without the groups the agent accepted; None when there is nothing to say."""
    x = load(r)["items"].get(mat) or {"groups": []}
    show = ("blad", "uwaga") if x.get("full") else ("blad",)
    return [{"at": h["at"], "x": h["x"]} for g in x["groups"] if g["id"] not in x.get("accepted", {})
            for h in g["hits"] if h["s"] in show] or None


def after_render(job, v, mats):
    """vsp render: the check of what was just rendered. It must not lose the render."""
    try:
        r = version(job, v)
        run(job, r, set(mats))
        summary(job, r)
    except (Exception, SystemExit) as e:
        print("UWAGA: kontrola przerwana: %s (vsp check %s)" % (e, job["name"]), file=sys.stderr)


def summary(job, r):
    bad = sorted(failed(r))
    if bad:
        print(("nie wejdą na stronę: %s." if held(r) else "z błędem (na stronie widać go przy rolce): %s.") % ", ".join(bad))
        print("Popraw i wyrenderuj w tej samej wersji: vsp review %s plan --version %d --only %s, potem vsp render %s\n"
              "Fałszywy alarm (obejrzany albo odsłuchany): vsp check %s ok MAT GRUPA \"powód\"" % (
                  job["name"], r["v"], ",".join(bad), job["name"], job["name"]))
    return bad


def version(job, v=None):
    import vsp_review
    vs = vsp_review.versions(job)
    r = next((x for x in vs if x["v"] == v), None) if v else (vs[-1] if vs else None)
    return r or sys.exit("Brak renderów%s" % (" v%d" % v if v else ""))


def main():
    ap = argparse.ArgumentParser(prog="vsp check", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    ap.add_argument("ok", nargs="*", metavar="ok MAT GRUPA POWÓD")
    ap.add_argument("--v", type=int)
    ap.add_argument("--only")
    ap.add_argument("--force", action="store_true", help="od nowa, także to, co już sprawdzone")
    ap.add_argument("--full", action="store_true", help="także słowa przy cięciach i \"yyy\" (transkrypcja)")
    a = ap.parse_args()
    job = vsplib.load_job(a.job)
    r = version(job, a.v)
    if a.ok:
        if len(a.ok) != 4 or a.ok[0] != "ok" or a.ok[2] not in GROUPS or not a.ok[3].strip():
            ap.error('użycie: vsp check JOB ok MAT GRUPA "powód" (GRUPA: %s)' % ", ".join(GROUPS))
        data = load(r)
        x = data["items"].get(a.ok[1]) or sys.exit("%s nie był sprawdzany w v%d" % (a.ok[1], r["v"]))
        x.setdefault("accepted", {})[a.ok[2]] = a.ok[3].strip()
        vsplib.save_json(os.path.join(r["_dir"], "check.json"), data)
        show(a.ok[1], x)
        return
    only = set(a.only.split(",")) if a.only else None
    gone = sorted((only or set()) - {it["mat"] for it in r["items"]})
    if gone:
        sys.exit("W v%d nie ma: %s (jest: %s). Inna wersja: vsp check %s --v N" % (
            r["v"], ", ".join(gone), ", ".join(it["mat"] for it in r["items"]) or "nic", job["name"]))
    items = run(job, r, only, a.force, quiet=True, full=a.full)
    print("wynik kontroli v%d" % r["v"])
    for mat in sorted(items):
        if not only or mat in only:
            show(mat, items[mat])
    sys.exit(1 if summary(job, r) else 0)


if __name__ == "__main__":
    main()
