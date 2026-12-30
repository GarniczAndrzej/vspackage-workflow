"""vsp readback: the timeline as the user left it, mapped back to the words; from here on times count from it.

  (inside Resolve) exec(open("<VSP>/resolve/readback.py").read()); result = dump_timeline(resolve, "<job>/job.json")
  vsp readback JOB            resolve/timeline_dump.json + cut/cut_plan.json -> cut/readback.json
  vsp readback JOB --accept   the agent accepts it (the user corrects the finished material on the review page)
  vsp readback JOB --from-plan   workflow hyperframes / editor (no Resolve): the cut plan is the timeline; readback
                              is written from it and accepted at once

The comparison goes through SOURCE frames, not timeline positions: a segment is "same" when the same frames of
the same clip are on the timeline, whatever moved around it. Clips cut into angle pieces by SmartSwitch (or by
The user's blade) count as one run while the source and the record run on without a gap.

cut/readback.json:
  runs      continuous pieces of a source on V1 (rec frames from the timeline start, src frames of the clip)
  words     every word that is on the timeline: id, rec_in/rec_out (timeline frames), sec (timeline seconds)
  segments  per plan segment: same | trimmed (frame deltas) | moved | split | removed; plus added runs
  changed   the plan segments and words that changed: what later stages (captions, graphics) must redo
"""
import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402


def runs_of(items, disabled=None):
    """disabled: (from, to) timeline frames where switched-off clips count too (captions under a muted voice)."""
    def on(i):
        return i.get("enabled", True) or (disabled and disabled[0] <= i["rec_in"] < disabled[1])
    runs = []
    for it in sorted((i for i in items if on(i)), key=lambda i: i["rec_in"]):
        r = runs[-1] if runs else None
        if r and r["clip"] == it["clip"] and r["src_out"] == it["src_in"] and r["rec_out"] == it["rec_in"]:
            r["src_out"], r["rec_out"] = it["src_out"], it["rec_out"]
            r["pieces"] += 1
        else:
            runs.append({"clip": it["clip"], "src_in": it["src_in"], "src_out": it["src_out"],
                         "rec_in": it["rec_in"], "rec_out": it["rec_out"], "pieces": 1})
    for n, r in enumerate(runs, 1):
        r["run"] = "r%02d" % n
    return runs


def dump_of_plan(job, plan):
    """What dump_timeline would give for a timeline built exactly from the plan (workflow without Resolve)."""
    fps = float(plan["timeline_fps"])
    items = [{"rec_in": s["rec_in"], "rec_out": s["rec_out"], "src_in": s["src_in"], "src_out": s["src_out"],
              "clip": s["src"], "enabled": True} for s in plan["segments"]]
    marks, prev = [], None
    for s in plan["segments"]:
        name = s.get("version") if s.get("version_start") else (s.get("title") if s.get("reel") != prev and s.get("reel") else None)
        prev = s.get("reel")
        if name:
            marks.append({"frame": s["rec_in"], "name": "%s %s" % (s["seg"], ",".join(s.get("cands") or [])), "color": "Green", "note": name})
    fmt = "16x9" if job.get("kind") == "episode" else "9x16"
    ds = vsplib.job_ds(job) if vsplib.is_no_ds(job) else vsplib.load_ds(job["design_system"])
    have = (ds or {}).get("formats") or [fmt]
    if fmt not in have and len(have) == 1:   # the design system has one format only: that one
        fmt = have[0]
    w, h = vsplib.fmt_size(fmt)
    return {"timeline": plan["timeline"], "project": None, "start_frame": 0, "fps": fps, "end_frame": plan["frames"],
            "tracks": {"V1": {"name": "KAMERA", "enabled": True, "items": items},
                       "A1": {"name": "DIALOG", "enabled": True, "items": items}},
            "markers": marks, "width": w, "height": h}


def main():
    ap = argparse.ArgumentParser(prog="vsp readback", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    ap.add_argument("--track", help="ścieżka z materiałem źródłowym (domyślnie z planu: V1, a przy kamerkach A1)")
    ap.add_argument("--accept", action="store_true")
    ap.add_argument("--from-plan", action="store_true", help="bez Resolve: timeline = cut/cut_plan.json")
    ap.add_argument("--disabled", metavar="OD-DO", help="klatki timeline'u, w których wyłączone klipy też się liczą "
                    "(np. 0-291: In/Out użytkownika, napisy pod wyciszonym głosem)")
    a = ap.parse_args()
    job = vsplib.load_job(a.job)
    if a.accept:
        rb = vsplib.load_json(os.path.join(job["_dir"], "cut", "readback.json"))
        vsplib.set_stage(job, "readback", "done", "%s, %s zaakceptowany" % (rb["timeline"], rb["read_at"]))
        job["resolve"]["cut_timeline"] = rb["timeline"]
        if job["resolve"].get("layers_timeline"):   # layers of the old cut: they are built again from this one
            print("timeline warstw %s był z poprzedniego cięcia: warstwy od nowa (export_base z %s)" % (job["resolve"]["layers_timeline"], rb["timeline"]))
            job["resolve"]["layers_timeline"] = None
        vsplib.save_job(job)
        print("readback zaakceptowany: od teraz czasy liczymy od %s" % rb["timeline"])
        return
    plan = vsplib.load_json(os.path.join(job["_dir"], "cut", "cut_plan.json"))
    dump = dump_of_plan(job, plan) if a.from_plan else vsplib.load_json(os.path.join(job["_dir"], "resolve", "timeline_dump.json"))
    fps = dump["fps"]
    a.track = a.track or plan.get("check_track", "V1")
    import unicodedata   # clip names from Resolve may come decomposed (macOS file names): compare in NFC
    nfc = lambda x: unicodedata.normalize("NFC", x or "")
    dis = tuple(int(x) for x in a.disabled.split("-")) if a.disabled else None
    runs = runs_of([dict(it, clip=nfc(it["clip"])) for it in dump["tracks"][a.track]["items"]], dis)
    words = [dict(w, src=nfc(w["src"])) for w in vsplib.load_words(job)]
    plan["segments"] = [dict(x, src=nfc(x["src"])) for x in plan["segments"]]

    # Words on the timeline: a word counts when its first frame is inside a run of its source.
    # The same source piece may stand on the timeline more than once (versions of one film, OG8): the first
    # occurrence keeps the word's id, later ones are "w123~2", "w123~3" (src_id: the word in words.json).
    placed = []
    for w in words:
        src = vsplib.source_of(job, w["src"])
        sf = vsplib.source_fps(job, src)
        f0, f1 = vsplib.frames(w["start"], sf), vsplib.frames(w["end"], sf)
        k = 0
        for r in sorted(runs, key=lambda r: r["rec_in"]):
            if r["clip"] == w["src"] and r["src_in"] <= f0 < r["src_out"]:
                k += 1
                ratio = fps / sf
                rin = r["rec_in"] + int(round((f0 - r["src_in"]) * ratio))
                rout = r["rec_in"] + int(round((min(f1, r["src_out"]) - r["src_in"]) * ratio))
                placed.append({"id": w["id"] if k == 1 else "%s~%d" % (w["id"], k), "run": r["run"], "rec_in": rin,
                               "rec_out": rout, "sec": round(rin / fps, 3), "text": w["text"],
                               **({"src_id": w["id"]} if k > 1 else {}),
                               **({"clipped": True} if f1 > r["src_out"] else {})})
    on_tl = {p.get("src_id", p["id"]) for p in placed}

    # Each run belongs to the plan segment of its source that it overlaps and that stood nearest on the timeline.
    owner = {}
    for r in runs:
        cand = [s for s in plan["segments"] if r["clip"] == s["src"] and r["src_in"] < s["src_out"] and s["src_in"] < r["src_out"]]
        if cand:
            def dist(s):
                return abs(r["rec_in"] + int(round((max(r["src_in"], s["src_in"]) - r["src_in"]) * fps / s["src_fps"]))
                           - (s["rec_in"] + int(round((max(r["src_in"], s["src_in"]) - s["src_in"]) * fps / s["src_fps"]))))
            owner[r["run"]] = min(cand, key=dist)["seg"]

    # Plan segments against runs, through source frames: what part of each planned piece is still on the
    # timeline (several plan pieces can sit in one run when they touch in the source and on the timeline).
    segs, used = [], set()
    tol = 1 if a.track.startswith("A") else 0
    for s in plan["segments"]:
        hit = [r for r in runs if owner.get(r["run"]) == s["seg"]]
        used.update(r["run"] for r in hit)
        out = {"seg": s["seg"], "cands": s.get("cands", []), "runs": [r["run"] for r in hit]}
        if not hit:
            out["status"] = "removed"
            segs.append(out)
            continue
        parts = sorted(((max(r["src_in"], s["src_in"]), min(r["src_out"], s["src_out"]), r) for r in hit), key=lambda p: p[:2])
        first, last = parts[0][0], max(p[1] for p in parts)
        covered = sum(p[1] - p[0] for p in parts)
        r0 = parts[0][2]
        rec = r0["rec_in"] + int(round((first - r0["src_in"]) * fps / s["src_fps"]))
        d_in, d_out = first - s["src_in"], last - s["src_out"]
        if abs(s["src_fps"] - fps) > 0.001:   # another source fps: Resolve reports the end of the frames it shows
            t2 = int(math.ceil(s["src_fps"] / fps))
            d_out = 0 if -t2 <= d_out <= 0 else d_out
        if tol:  # audio track: +-1 frame is Resolve's sample rounding (file start_time), not an edit
            d_in = 0 if abs(d_in) <= tol else d_in
            d_out = 0 if abs(d_out) <= tol else d_out
            rec = s["rec_in"] if abs(rec - s["rec_in"]) <= tol else rec
        holes = (last - first) - covered
        out["rec_in"] = rec
        if holes > 0:
            out.update({"status": "split", "frames_out": holes, "in_delta": d_in, "out_delta": d_out})
        elif d_in or d_out:
            out.update({"status": "trimmed", "in_delta": d_in, "out_delta": d_out})
        elif rec != s["rec_in"]:
            out.update({"status": "moved", "rec_delta": rec - s["rec_in"]})
        else:
            out["status"] = "same"
        segs.append(out)
    added = [r["run"] for r in runs if r["run"] not in used]

    planned = set()
    idx = vsplib.word_index(words)
    for s in plan["segments"]:
        sf = s["src_fps"]
        for w in words:
            if w["src"] == s["src"] and s["src_in"] <= vsplib.frames(w["start"], sf) < s["src_out"]:
                planned.add(w["id"])
    gone = sorted(planned - on_tl, key=lambda i: idx[i])
    new = sorted(on_tl - planned, key=lambda i: idx[i])
    changed = [s for s in segs if s["status"] != "same"]
    rb = {"job": job["name"], "timeline": dump["timeline"], "project": dump["project"], "read_at": vsplib.now(),
          "fps": fps, "start_frame": dump["start_frame"], "frames": dump["end_frame"], "track": a.track,
          "runs": runs, "words": placed, "segments": segs, "added_runs": added,
          "changed": {"segments": [s["seg"] for s in changed], "words_removed": gone, "words_added": new},
          "markers": dump.get("markers", []), "width": dump.get("width"), "height": dump.get("height"),
          **({"disabled_counted": list(dis)} if dis else {})}
    vsplib.save_json(os.path.join(job["_dir"], "cut", "readback.json"), rb)
    counts = {}
    for s in segs:
        counts[s["status"]] = counts.get(s["status"], 0) + 1
    summary = "%s: %d kl. (%s), słów na timeline: %d; segmenty: %s; nowe kawałki: %d; słowa usunięte %d, dodane %d" % (
        dump["timeline"], dump["end_frame"], vsplib.tc(dump["end_frame"] / fps, fps), len(placed),
        ", ".join("%s %d" % kv for kv in sorted(counts.items())), len(added), len(gone), len(new))
    print(summary)
    for s in changed:
        extra = ", ".join("%s %+d" % (k, s[k]) for k in ("in_delta", "out_delta", "rec_delta") if k in s)
        print("  %s %s %s%s" % (s["seg"], ",".join(s["cands"]) or "", s["status"], (" (" + extra + ")") if extra else ""))
    if gone:
        print("  usunięte słowa: %s" % " ".join(words[idx[i]]["text"] for i in gone[:40]))
    if new:
        print("  dodane słowa: %s" % " ".join(words[idx[i]]["text"] for i in new[:40]))
    if a.from_plan:
        vsplib.set_stage(job, "cut", "done", "plan bez Resolve: %d segmentów" % len(plan["segments"]))
        vsplib.set_stage(job, "readback", "done", "z planu (workflow %s, bez Resolve)" % (job.get("workflow") or "-"))
        job["resolve"]["cut_timeline"] = rb["timeline"]
    else:
        vsplib.set_stage(job, "readback", "waiting", "%d zmian w segmentach; vsp readback JOB --accept" % len(changed))
    vsplib.save_job(job)


if __name__ == "__main__":
    main()
