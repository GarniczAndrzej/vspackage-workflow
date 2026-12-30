"""vsp cut: the agent's picks, the cut plan from them, then the check of what Resolve built.

  vsp cut JOB picks [--only c01,c03] [--drop c05] [--order c03,c01]
                       the agent's choice: every candidate with default=true, or the ones given ->
                       cut/picks.json (webinar: source order, ads: line order, episode: the removals)
  vsp cut JOB plan     cut/picks.json + cut/candidates.json -> cut/cut_plan.json (segments in source frames
                       and timeline frames); then, inside Resolve (MCP run_script_unsafe):
                         exec(open("<VSP>/resolve/cut.py").read()); result = build_cut(resolve, "<job>/job.json")
  vsp cut JOB check    compares resolve/cut_result.json (what Resolve really placed) with the plan, frame by frame

Rules: cuts only on the edges of the picked ranges (words + margin), never inside a pause (with job.json "pauses" = cut, OG1, the agent gives the ranges without them, RL10).
  webinar  every picked reel is one segment; all reels on one timeline, 320 frames apart (RL2)
  ads      the picked take of every line, one after another, in the order of the lines
  episode     the transcribed range of the multicam minus the picked removals; then SmartSwitch (audio only)
           and a marker for the user (PZ1)
Frames: source frames count from the clip's first frame (what AppendToTimeline takes); "rec" frames count
from the timeline's start frame. End frames are exclusive.
"""
import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402


def timeline_name(job, version=1):
    return "%s cut v%d" % (job["name"], version)


def last_frame(job, name, fps):
    """The last frame AppendToTimeline accepts as an end: frames - 1 of the clip (measured: Resolve caps the
    exclusive end there). From the Media Pool (intake: frames / duration_tc), else from the file duration."""
    src = vsplib.source_of(job, name)
    if src.get("frames"):
        return int(src["frames"]) - 1
    tcs = src.get("duration_tc")
    if tcs:
        h, m, sec, f = (int(x) for x in tcs.replace(";", ":").split(":"))
        return ((h * 60 + m) * 60 + sec) * int(round(fps)) + f - 1
    if src.get("duration"):
        return int(src["duration"] * fps) - 1
    return None


def merge(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def make_plan(job, version=1, timeline_fps=None, force=False, gap=None):
    """The cut plan as a dict (not saved); gap: frames between reels. force: kept for older callers, no effect."""
    cdir = os.path.join(job["_dir"], "cut")
    cands = vsplib.load_json(os.path.join(cdir, "candidates.json"))
    picks = vsplib.load_json(os.path.join(cdir, "picks.json"))
    if picks.get("candidates_updated") != cands.get("updated"):
        raise SystemExit("picks.json jest do innej listy kandydatów: vsp cut %s picks" % job["name"])
    by_id = {c["id"]: c for c in cands["items"]}
    words_all = vsplib.load_words(job)
    widx_all = vsplib.word_index(words_all)
    for mid, runs in (picks.get("segments") or {}).items():
        # Fragments added by hand (older jobs: the storyboard's "Zdania i podejścia"): keep elements of their own.
        if mid.startswith("m") and mid != "manual" and runs:
            w0, w1 = words_all[widx_all[runs[0][0]]], words_all[widx_all[runs[-1][1]]]
            src = vsplib.source_of(job, w0["src"])
            by_id[mid] = {"id": mid, "src": w0["src"], "fps": vsplib.source_fps(job, src), "from": runs[0][0],
                          "to": runs[-1][1], "in": w0["start"], "title": "dodane ręcznie", "group": mid}
    kind = cands["kind"]
    tl_fps = float(timeline_fps or job.get("fps") or 25)
    if gap is None:
        gap = vsplib.config()["defaults"].get("reel_gap_frames", 320)
    segs = []
    if kind == "webinar":
        words = vsplib.load_words(job)
        widx = vsplib.word_index(words)
        before, after = vsplib.margins(job)
        # The order in picks.json (default: source order).
        reels = [by_id[i] for i in (picks.get("order") or sorted(picks["picked"], key=lambda i: by_id[i]["in"]))
                 if i in by_id]
        for r, c in enumerate(reels):
            # Segments given in picks.json, else the agent's segments of the candidate, else the whole candidate.
            runs = (picks.get("segments") or {}).get(c["id"]) or c.get("segments") or [[c["from"], c["to"]]]
            for n, (a, b) in enumerate(runs):
                lo, hi = vsplib.keep_bounds(words, widx[a], widx[b], c["fps"], before, after)
                segs.append({"cands": [c["id"]], "reel": c["id"], "part": n + 1, "src": c["src"],
                             "src_in": vsplib.frames(lo, c["fps"]), "src_out": vsplib.frames(hi, c["fps"]),
                             "src_fps": c["fps"], "from": a, "to": b, "title": c.get("title"),
                             "gap_before": gap if (r and n == 0) else 0})
    elif kind == "ads":
        words = vsplib.load_words(job)
        widx = vsplib.word_index(words)
        before, after = vsplib.margins(job)
        # One film, or several versions of it (picks "versions": [{"name", "order"}], OG8): all on one timeline,
        # best first, `gap` frames apart, the version's name on the marker of its first segment.
        versions = picks.get("versions") or [{"name": None, "order": picks.get("order") or picks["picked"]}]
        for v, ver in enumerate(versions):
            chosen = [by_id[i] for i in ver["order"] if i in by_id]
            missing = [i for i in ver["order"] if i not in by_id]
            if missing:
                raise SystemExit("wersja %s: nie ma kandydatów %s" % (ver.get("name"), ", ".join(missing)))
            first = True
            for c in chosen:
                runs = (picks.get("segments") or {}).get(c["id"]) or [[c["from"], c["to"]]]
                for n, (a, b) in enumerate(runs):
                    lo, hi = vsplib.keep_bounds(words, widx[a], widx[b], c["fps"], before, after)
                    segs.append({"cands": [c["id"]], "part": n + 1, "src": c["src"], "src_in": vsplib.frames(lo, c["fps"]),
                                 "src_out": vsplib.frames(hi, c["fps"]), "src_fps": c["fps"], "from": a, "to": b,
                                 "title": c.get("title") or c.get("group"), "version": ver.get("name"),
                                 "version_start": first and bool(ver.get("name")), "gap_before": gap if (v and first) else 0})
                    first = False
    else:
        words = vsplib.load_words(job)
        widx = vsplib.word_index(words)
        before, after = vsplib.margins(job)
        by_src = {}
        for i in picks["picked"]:
            c = by_id[i]
            # Segments given in picks.json may narrow the range: the words that go.
            for a, b in (picks.get("segments") or {}).get(c["id"]) or [[c["from"], c["to"]]]:
                lo, hi = vsplib.remove_bounds(words, widx[a], widx[b], c["fps"], before, after)
                by_src.setdefault(c["src"], []).append([vsplib.frames(lo, c["fps"]), vsplib.frames(hi, c["fps"]), c["id"]])
        for a, b in (picks.get("segments") or {}).get("manual", []):  # cuts the user added by hand
            w = words[widx[a]]
            src = vsplib.source_of(job, w["src"])
            fps = vsplib.source_fps(job, src)
            lo, hi = vsplib.remove_bounds(words, widx[a], widx[b], fps, before, after)
            by_src.setdefault(w["src"], []).append([vsplib.frames(lo, fps), vsplib.frames(hi, fps), "manual"])
        for src in job["sources"]:
            words = [w for w in vsplib.load_words(job) if w["src"] == src["name"]]
            if not words:
                continue
            fps = vsplib.source_fps(job, src)
            rng = src.get("range") or [0, src.get("duration") or words[-1]["end"]]
            lo, hi = vsplib.frames(rng[0], fps), vsplib.frames(rng[1], fps)
            cuts = merge([[x[0], x[1]] for x in by_src.get(src["name"], [])])
            pos, before = lo, []
            for c0, c1 in cuts + [[hi, hi]]:
                if c0 > pos:
                    segs.append({"cands": [], "src": src["name"], "src_in": pos, "src_out": min(c0, hi),
                                 "src_fps": fps, "gap_before": 0, "removed_before": before})
                before = [x[2] for x in by_src.get(src["name"], []) if c0 <= x[0] and x[1] <= c1]
                pos = max(pos, c1)
    for s in segs:
        end = last_frame(job, s["src"], s["src_fps"])
        if end is not None and s["src_out"] > end:
            s["src_out"] = end
    rec = 0
    for n, s in enumerate(segs, 1):
        rec += s.pop("gap_before", 0)
        s["seg"] = "s%02d" % n
        length = int(round((s["src_out"] - s["src_in"]) * tl_fps / s["src_fps"]))
        if abs(s["src_fps"] - tl_fps) > 0.001:
            # Resolve floors a clip's timeline length (30 fps source, 25 fps timeline: 202.5 -> 202 frames), which
            # left a black frame between segments: source frames that floor to exactly `length`.
            s["src_out"] = s["src_in"] + int(math.ceil(length * s["src_fps"] / tl_fps - 1e-9))
        s["rec_in"], s["rec_out"] = rec, rec + length
        rec += length
    # Webinar with webcams (StreamYard): picture from the speaking person's webcam, sound from the source.
    layout = "speakers" if kind == "webinar" and any(vsplib.source_of(job, s["src"]).get("speakers") for s in segs) \
        else "single"
    if layout == "speakers":
        import speakers
        for s in segs:
            cams = vsplib.source_of(job, s["src"])["speakers"]
            fps = s["src_fps"]
            runs = speakers.activity(cams, s["src_in"] / fps, s["src_out"] / fps)
            pieces = []
            for a, b, w in runs:
                fa, fb = max(s["src_in"], vsplib.frames(a, fps)), min(s["src_out"], vsplib.frames(b, fps))
                if fb <= fa:
                    continue
                off = vsplib.frames(cams[w]["offset"], fps)
                pieces.append({"clip": os.path.basename(cams[w]["path"]), "speaker": cams[w]["name"],
                               "src_in": fa - off, "src_out": fb - off,
                               "rec_in": s["rec_in"] + fa - s["src_in"], "rec_out": s["rec_in"] + fb - s["src_in"]})
            if not pieces:  # shorter than one analysis window: the first webcam
                off = vsplib.frames(cams[0]["offset"], fps)
                pieces = [{"clip": os.path.basename(cams[0]["path"]), "speaker": cams[0]["name"],
                           "src_in": s["src_in"] - off, "src_out": s["src_out"] - off,
                           "rec_in": s["rec_in"], "rec_out": s["rec_out"]}]
            pieces[0]["src_in"] -= pieces[0]["rec_in"] - s["rec_in"]
            pieces[0]["rec_in"] = s["rec_in"]
            pieces[-1]["src_out"] += s["rec_out"] - pieces[-1]["rec_out"]
            pieces[-1]["rec_out"] = s["rec_out"]
            s["video"] = pieces
    return {"job": job["name"], "kind": kind, "timeline": timeline_name(job, version), "timeline_fps": tl_fps,
            "media_bin": vsplib.bin_path(job, "Źródła"), "timeline_bin": vsplib.bin_path(job, "Timeline"),
            "smart_switch": kind == "episode", "gap_frames": gap if kind == "webinar" or len(picks.get("versions") or []) > 1 else 0,
            "layout": layout,
            "check_track": "A1" if layout == "speakers" else "V1",
            "segments": segs, "frames": rec, "created": vsplib.now(),
            "picks_saved": picks.get("saved"), "candidates_updated": cands.get("updated")}


def cmd_plan(job, a):
    cdir = os.path.join(job["_dir"], "cut")
    plan = make_plan(job, a.version, a.timeline_fps)
    if a.into:   # an existing, empty timeline with its own settings (e.g. 9:16 in a 16:9 project)
        plan["timeline"], plan["into"] = a.into, True
    if a.media_bin:   # the material stays where użytkownik keeps it (e.g. "Mamy zgodę"), no copy in Źródła
        plan["media_bin"] = a.media_bin
    segs, rec, tl_fps = plan["segments"], plan["frames"], plan["timeline_fps"]
    vsplib.save_json(os.path.join(cdir, "cut_plan.json"), plan)
    vsplib.set_stage(job, "cut", "running", "plan: %d segmentów, %s" % (len(segs), vsplib.tc(rec / tl_fps, tl_fps)))
    vsplib.save_job(job)
    print("%s: %d segmentów, %d klatek (%s) -> %s" % (plan["timeline"], len(segs), rec, vsplib.tc(rec / tl_fps, tl_fps),
                                                   os.path.join(cdir, "cut_plan.json")))


def cmd_picks(job, a):
    cdir = os.path.join(job["_dir"], "cut")
    cands = vsplib.load_json(os.path.join(cdir, "candidates.json"))
    ids = [c["id"] for c in cands["items"]]
    by_id = {c["id"]: c for c in cands["items"]}
    for x in (a.only, a.drop, a.order):
        bad = [i for i in (x or "").split(",") if i and i not in by_id]
        if bad:
            raise SystemExit("Nie ma kandydatów: %s" % ", ".join(bad))
    if a.only:
        picked = a.only.split(",")
    else:
        picked = [i for i in ids if by_id[i].get("default")]
    picked = [i for i in picked if i not in (a.drop or "").split(",")]
    if cands["kind"] == "ads":
        key = lambda i: (by_id[i].get("group") or "", by_id[i]["in"])
    else:
        key = lambda i: (by_id[i]["src"], by_id[i]["in"])
    order = [i for i in a.order.split(",") if i in picked] if a.order else []
    order += sorted((i for i in picked if i not in order), key=key)
    out = {"job": job["name"], "kind": cands["kind"], "action": cands["action"], "picked": order, "order": order,
           "segments": {}, "notes": {}, "confirmed": True, "by": "agent", "saved": vsplib.now(),
           "candidates_updated": cands.get("updated")}
    vsplib.save_json(os.path.join(cdir, "picks.json"), out)
    print("%s: %d z %d kandydatów (%s)" % (job["name"], len(order), len(ids), ", ".join(order) or "nic"))


def cmd_check(job, a):
    cdir = os.path.join(job["_dir"], "cut")
    plan = vsplib.load_json(os.path.join(cdir, "cut_plan.json"))
    res = vsplib.load_json(os.path.join(job["_dir"], "resolve", "cut_result.json"))
    items = res["items"] if plan.get("check_track", "V1") == "V1" else res.get("audio_items", [])
    bad = []
    if len(items) != len(plan["segments"]):
        bad.append("segmentów w planie %d, na timeline %d" % (len(plan["segments"]), len(items)))
    # On an audio track Resolve derives source frames from samples; a file whose streams start late
    # (mp4 start_time, e.g. 0.021 s) then reads +-1 frame. Timeline positions must match exactly.
    tol0 = 1 if plan.get("check_track", "V1") != "V1" else 0
    rounding = 0
    for s, it in zip(plan["segments"], items):
        # another source fps: Resolve reports the source end of the frames it shows (within one timeline frame)
        tol = max(tol0, int(math.ceil(s["src_fps"] / plan["timeline_fps"])) if abs(s["src_fps"] - plan["timeline_fps"]) > 0.001 else 0)
        d = {k: it[k] - s[k] for k in ("rec_in", "rec_out", "src_in", "src_out") if it.get(k) != s[k]}
        if d and all(abs(v) <= tol for k, v in d.items() if k.startswith("src")) and not any(k.startswith("rec") for k in d):
            rounding += 1
            continue
        if d:
            bad.append("%s: różnica %s" % (s["seg"], ", ".join("%s %+d kl." % kv for kv in d.items())))
    for line in bad:
        print("  " + line)
    if rounding:
        print("  %d segmentów z klatką źródła +-1 na ścieżce audio (zaokrąglenie start_time pliku), pozycje zgodne" % rounding)
    job["resolve"]["cut_timeline"] = res["timeline"]
    note = "%s: %d segmentów%s" % (res["timeline"], len(items), ", różnice: %d" % len(bad) if bad else ", zgodne z planem")
    if res.get("smart_switch"):
        note += "; SmartSwitch: %s" % res["smart_switch"]
    vsplib.set_stage(job, "cut", "done" if not bad else "blocked", note)
    vsplib.set_stage(job, "readback", "waiting", "czeka na poprawki użytkownika w Resolve")
    vsplib.save_job(job)
    print(note)
    if bad:
        sys.exit(1)


def main():
    ap = argparse.ArgumentParser(prog="vsp cut", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("picks")
    s.add_argument("--only", help="tylko te kandydaty (po przecinku)")
    s.add_argument("--drop", help="bez tych kandydatów")
    s.add_argument("--order", help="kolejność na timeline'ie (pozostałe po nich)")
    s.set_defaults(f=cmd_picks)
    s = sub.add_parser("plan")
    s.add_argument("--version", type=int, default=1, help="numer wersji timeline'u (cut v1, v2...)")
    s.add_argument("--timeline-fps", type=float)
    s.add_argument("--into", help="istniejący, pusty timeline w Resolve (jego rozdzielczość i fps)")
    s.add_argument("--media-bin", help="bin z materiałem w Media Pool zamiast Źródła (np. \"Mamy zgodę\")")
    s.set_defaults(f=cmd_plan)
    s = sub.add_parser("check")
    s.set_defaults(f=cmd_check)
    a = ap.parse_args()
    a.f(vsplib.load_job(a.job), a)


if __name__ == "__main__":
    main()
