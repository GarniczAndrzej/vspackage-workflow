"""vsp graphics | zooms | sound | ai | assemble | reformat: the layers of a job after readback (increment 5).

Every layer has a plan in <job>/<layer>/plan.json: items on the timeline after readback (times in timeline seconds,
snapped to frames), proposed by the agent and taken as they are, then rendered or fetched, placed in Resolve (workflow
resolve) or composed by `vsp render` (no Resolve), and checked frame by frame against the plan.

  vsp graphics JOB propose --add FILE.json      the agent's graphics: [{kind, from, to?, dur?, title, sub, text,
                                                items, at_words, value, why}] (from/to/at_words = word ids)
  vsp zooms JOB propose --auto [--add FILE]      punch on every cut in speech (ZB3) and every `every_s`,
                                                push in the hook; eyes from the design system (ZB1)
  vsp sound JOB propose --auto [--music FILE]    SFX from the local index for every graphic and stock event
                                                (DZ2, DZ4), music candidates from FILE (3 + 1 recommended, DZ3)
  vsp ai JOB propose --add FILE.json             stock moments with variants from the Magnific catalog
  vsp LAYER JOB import FILE.json                 the agent's edits from the user's markers ({base: plan "updated",
                                                items: [...], music_pick?}), same rules as the plan
  vsp graphics JOB build|render [--format F]     HyperFrames pieces (graphics-kit) -> ProRes 4444 with alpha (cache)
  vsp zooms JOB drt [--format F]                 <job>/zooms/base.drt (resolve/layers.py export_base) -> a DRT with
                                                adjustment clips on V2 (punch + dynamic zoom around the eyes)
  vsp sound JOB beats                            beats and peaks of the picked track; the track starts under each part
                                                so that its drop lands on a cut; plan['beats'] = the grid in timeline s
  vsp sound JOB attach ID FILE|URL | vsp ai JOB attach ID FILE|URL
                                                the licensed file of the music pick (Artlist download_track,
                                                format wav) / the stock pick, kept as sent: original name, no
                                                conversion, no level change; Resolve imports exactly this file
  vsp ai|sound JOB previews                      free previews (stock thumbnails and watermarked
                                                clips, music previews), after the user agrees to the download
  vsp ai JOB costs                               picked stocks and their cost (the user agrees before download)
  vsp LAYER JOB check [--format F]               resolve/<layer>_result.json against the plan, frame by frame
  vsp assemble JOB [--format F]                  every layer checked -> stage assemble done
  vsp reformat JOB plan                          Ads 1:1: tilt of the camera so the eyes sit where the design
                                                system wants them in 1:1 (resolve/layers.py make_square)
"""
import argparse
import html
import json
import math
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

GK_RUNTIME = os.path.join(vsplib.ROOT, "graphics-kit", "runtime.js")
GSAP = os.path.join(vsplib.ROOT, "node_modules", "gsap", "dist", "gsap.min.js")
PREFIX = {"graphics": "g", "zooms": "z", "sound": "s", "ai": "a"}
STAGE = {"graphics": "graphics", "zooms": "assemble", "sound": "sound", "ai": "ai"}
TRACK = {"graphics": "ANIMACJE", "zooms": "ZBLIŻENIA", "ai": "STOCKI"}
DEFAULT_DUR = {"lower_third": 3.5, "title": 3.0, "list": 4.0, "logo_pop": 2.0, "number": 2.5}   # graphics-kit/runtime.js KINDS
PIECE_GAP_S = 0.5


# ---------- common ----------

def ldir(job, layer):
    d = os.path.join(job["_dir"], vsplib.LAYER_DIRS[layer])
    os.makedirs(d, exist_ok=True)
    return d


def plan_path(job, layer):
    return os.path.join(ldir(job, layer), "plan.json")


def load_plan(job, layer):
    p = plan_path(job, layer)
    if not os.path.exists(p):
        raise SystemExit("Brak %s: najpierw vsp %s JOB propose" % (p, layer))
    return vsplib.load_json(p)


def snap(t, fps):
    return round(round(t * fps) / fps, 3)


def new_plan(job, layer, rb, fmt=None):
    fmt = fmt or vsplib.fmt_of_rb(job, rb)
    W, H = vsplib.fmt_size(fmt)
    return {"job": job["name"], "layer": layer, "updated": vsplib.now(), "timeline": rb["timeline"],
            "readback_at": rb["read_at"], "fps": rb["fps"], "frames": rb["frames"], "format": fmt, "width": W,
            "height": H, "items": [], "confirmed": False, "notes": ""}


def ds_of(job):
    return vsplib.job_ds(job)


def renumber(layer, items):
    items.sort(key=lambda it: (it["start"], str(it.get("track", ""))))   # track: a name (LOGO, PODPISY) or an index
    for n, it in enumerate(items, 1):
        it["id"] = "%s%02d" % (PREFIX[layer], n)
    return items


def save_plan(job, layer, plan, note):
    plan["updated"] = vsplib.now()
    plan["confirmed"] = True   # the agent's plan goes straight to render
    vsplib.save_json(plan_path(job, layer), plan)
    # What the system proposed, before the user's corrections: vsp learn compares the final plan with it.
    vsplib.save_json(os.path.join(ldir(job, layer), "proposal.json"), plan)
    vsplib.set_stage(job, layer if layer in vsplib.STAGE_NAMES else "assemble", "running", note)
    vsplib.save_job(job)


def word_map(rb):
    return {w["w"]: w for w in vsplib.timeline_words(rb)}


def check_bounds(plan, it):
    total = plan["frames"] / plan["fps"]
    if it["start"] < 0 or it["end"] > total + 0.5 / plan["fps"] or it["end"] - it["start"] < 1.0 / plan["fps"]:
        raise SystemExit("%s: czas %.3f-%.3f poza timelinem 0-%.3f" % (it.get("id", "?"), it["start"], it["end"], total))


def no_overlap(items, what):
    on = sorted((it for it in items if not it.get("off")), key=lambda it: it["start"])
    for a, b in zip(on, on[1:]):
        if b["start"] < a["end"] - 1e-6:
            raise SystemExit("%s: %s i %s nachodzą na siebie na jednym traku" % (what, a["id"], b["id"]))


# ---------- propose ----------

def propose_graphics(job, a):
    rb = vsplib.load_readback(job)
    ds = ds_of(job)
    p = plan_path(job, "graphics")
    plan = vsplib.load_json(p) if os.path.exists(p) and not a.clear else new_plan(job, "graphics", rb, a.format)
    fps, words = rb["fps"], word_map(rb)
    kinds = {c["kind"] for c in ds.get("graphics", {}).get("components", [])}
    for g in vsplib.load_json(a.add):
        if g["kind"] not in DEFAULT_DUR:
            raise SystemExit("Nieznany rodzaj grafiki %r" % g["kind"])
        if kinds and g["kind"] not in kinds:
            raise SystemExit("Design system %s nie ma grafiki %r (graphics.components)" % (ds["_name"], g["kind"]))
        w0 = words.get(g["from"])
        if not w0:
            raise SystemExit("Słowo %s nie jest na timeline po readbacku" % g["from"])
        start = max(0.0, w0["s"] - 0.1) if g.get("start_s") is None else float(g["start_s"])   # start_s: a cut (flash)
        at = [words[x]["s"] for x in g.get("at_words") or [] if x in words]
        if g.get("start_s") is not None and g.get("dur"):
            end = start + float(g["dur"])
        elif g.get("to") and g["to"] in words:
            end = words[g["to"]]["e"] + 0.8
        else:
            end = start + float(g.get("dur") or DEFAULT_DUR[g["kind"]])
        if at and not (g.get("start_s") is not None and g.get("dur")):   # an explicit span (cut to cut) stays as it is
            end = max(end, at[-1] + 1.5)
        it = {"kind": g["kind"], "start": snap(start, fps), "end": snap(end, fps), "src": "agent",
              **{k: g[k] for k in ("title", "sub", "text", "value", "values", "y", "blend", "frames", "cut", "style", "scene", "why", "card", "sky", "shape", "logo", "colors", "pos", "anim", "track", "w",
                           "x", "h", "size")
                 if g.get(k) is not None}}
        if isinstance(it.get("scene"), (dict, list)):   # kept as JSON text
            it["scene"] = json.dumps(it["scene"], ensure_ascii=False)
        if g["kind"] == "list":
            it["items"] = "\n".join(g.get("items") or [])
        if g["kind"] == "list" and at:
            it["at"] = ",".join(vsplib.num(snap(x, fps)) for x in at)
        check_bounds(plan, it)
        plan["items"].append(it)
    renumber("graphics", plan["items"])
    save_plan(job, "graphics", plan, "grafiki: %d propozycji; dalej build + render" % len(plan["items"]))
    print("%s: %d grafik" % (p, len(plan["items"])))


def cuts_in_parts(rb):
    """Cuts in speech: boundaries between runs that touch on the timeline, per program part."""
    runs = sorted(rb["runs"], key=lambda r: r["rec_in"])
    parts = vsplib.program_parts(rb)
    out = []
    for a, b in parts:
        cuts = [r["rec_in"] for r in runs if a < r["rec_in"] < b]
        out.append((a, b, cuts))
    return out


def beat_zooms(job, rb, Z, eyes):
    """zooms.mode "beat": the user's presets (resolve/presets/przejscia.drt) on the cuts between people - the role
    cut_peak (Powerslide) when the cut is on a peak of the music, cut (Smoothslide) otherwise, both ending on the
    cut; open (Powerslide REVERSE + SHAKE) at the start of every part; cut_same: a punch from a cut inside one
    person's words (ZB3); beat: punches on the downbeats in the free stretches, bars long, gap_bars apart.
    The grid comes from `vsp sound JOB beats`; without it the punches stay on the cuts only."""
    fps = rb["fps"]
    roles = {t.get("role"): t for t in Z.get("types") or [] if t.get("role")}
    grid = {g["part"]: g for g in ((load_beats(job) or {}).get("parts") or [])}
    period = float((load_beats(job) or {}).get("period") or 0.5)
    runs = sorted(rb["runs"], key=lambda r: r["rec_in"])
    items = []

    def free(s, e, pad=0.0):
        return all(e + pad <= it["start"] or s - pad >= it["end"] for it in items)

    def add(kind, s, e, why, **kw):
        it = dict({"kind": kind, "start": snap(s, fps), "end": snap(e, fps), "eyes": eyes, "src": "auto", "why": why}, **kw)
        items.append(it)
        return it
    for n, (p0, p1, cuts) in enumerate(cuts_in_parts(rb), 1):
        t0, t1 = p0 / fps, p1 / fps
        g = grid.get(n) or {}
        peaks = [x["t"] for x in g.get("peaks") or []] + ([g["drop_at"]] if g.get("drop_at") else [])
        bounds = [p0] + cuts + [p1]
        segs = []
        for s_, e_ in zip(bounds, bounds[1:]):
            r = next(r for r in runs if r["rec_in"] <= s_ < r["rec_out"])
            segs.append((s_ / fps, e_ / fps, r["clip"]))
        o = roles.get("open")
        if o:
            add("preset", t0, t0 + o["frames"] / fps, "otwarcie części", preset=o["preset"])
        for i in range(1, len(segs)):
            c, (ps, _, who0), (_, _, who1) = segs[i][0], segs[i - 1], segs[i]
            if who0 != who1:
                on_peak = any(abs(c - pk) <= 0.25 for pk in peaks)
                for role in (("cut_peak", "cut") if on_peak else ("cut",)):
                    t = roles.get(role)
                    if not t:
                        continue
                    s = c - t["frames"] / fps
                    if s >= ps + 0.4 and free(s, c, 0.2):
                        add("preset", s, c, "cięcie między osobami" + (" na piku muzyki" if role == "cut_peak" else ""), preset=t["preset"])
                        break
            elif roles.get("cut_same"):
                e = min(segs[i][1], c + 4 * period * 2)
                punched = any(it["kind"] == "punch" and abs(it["end"] - c) < 1 / fps for it in items)   # 1.0, punch, 1.0 (ZB3)
                if e - c >= 0.6 and not punched and free(c, e, 0.0):
                    add("punch", c, e, "cięcie w mowie (ZB3)", scale=roles["cut_same"].get("scale", 1.15))
        b = roles.get("beat")
        if b and g.get("downbeats"):
            ln = float(b.get("bars", 1)) * 4 * period
            last = -1e9
            for d in g["downbeats"]:
                if d - last < (float(b.get("gap_bars", 1)) * 4 * period) or not (t0 + 0.5 <= d and d + ln <= t1 - 0.3):
                    continue
                e = min(d + ln, next((x for x in (c / fps for c in cuts) if x > d), t1))
                if e - d < 1.0 or not free(d, e, 1.0):
                    continue
                add("punch", d, e, "na bit (takt %d)" % (g["downbeats"].index(d) + 1), scale=b.get("scale", 1.2))
                last = e
    return items


def propose_zooms(job, a):
    rb = vsplib.load_readback(job)
    ds = ds_of(job)
    fmt = a.format or vsplib.fmt_of_rb(job, rb)
    plan = new_plan(job, "zooms", rb, fmt)
    Z = ds.get("zooms") or {}
    eyes = (Z.get("eyes") or {}).get(fmt) or [0.5, 0.36]
    types = {t["kind"]: t for t in Z.get("types") or []}
    fps, items = rb["fps"], []
    words = vsplib.timeline_words(rb)
    every = float(Z.get("every_s") or 0)
    hook_kinds = ("webinar", "ads")
    if a.auto and Z.get("mode") == "beat":
        items = beat_zooms(job, rb, Z, eyes)
    elif a.auto:
        for p0, p1, cuts in cuts_in_parts(rb):
            t0, t1 = p0 / fps, p1 / fps
            busy_until = t0
            push = types.get("push")
            if push and job.get("kind") in hook_kinds:
                dur = min(float(push.get("dur", 3)), (t1 - t0) * 0.5)
                items.append({"kind": "push", "start": snap(t0, fps), "end": snap(t0 + dur, fps), "from": push.get("from", 1.0),
                              "to": push.get("to", 1.1), "ease": push.get("ease", "in-out"), "eyes": eyes, "src": "auto",
                              "why": "hook (push, ZB2)"})
                busy_until = t0 + dur
            punch = types.get("punch")
            if not punch:
                continue
            bounds = [t0] + [c / fps for c in cuts] + [t1]
            segs = list(zip(bounds, bounds[1:]))
            for i, (s, e) in enumerate(segs):   # ZB3: every cut in speech jumps the frame: 1.0, punch, 1.0, ...
                if i % 2 == 1 and e - max(s, busy_until) >= 0.5:
                    items.append({"kind": "punch", "start": snap(max(s, busy_until), fps), "end": snap(e, fps),
                                  "scale": punch.get("scale", 1.2), "eyes": eyes, "src": "auto", "why": "cięcie w mowie (ZB3)"})
            if every:   # long stretches without cuts: one sentence in punch every `every` seconds
                last = busy_until
                for k, w in enumerate(words):
                    if not (t0 <= w["s"] < t1) or w["s"] - last < every:
                        continue
                    if k and not vsplib.ends_hard(words[k - 1]["t"]):
                        continue
                    end = next((x["e"] for x in words[k:] if vsplib.ends_hard(x["t"]) and x["e"] <= t1), None)
                    if end is None or end - w["s"] < 1.0:
                        continue
                    end = min(end, w["s"] + every * 0.6)
                    s0 = w["s"] - 0.1
                    # at least 1 s of the plain frame around it, else two zooms touch and a cut loses its jump (ZB3)
                    if any(not (end <= it["start"] - 1.0 or s0 >= it["end"] + 1.0) for it in items):
                        continue
                    if any(abs(end - c / fps) < 1.0 or abs(s0 - c / fps) < 1.0 for c in cuts):
                        continue
                    items.append({"kind": "punch", "start": snap(s0, fps), "end": snap(end, fps), "scale": punch.get("scale", 1.2),
                                  "eyes": eyes, "src": "auto", "why": "co %d s (design system)" % every})
                    last = end
    if a.add:
        for z in vsplib.load_json(a.add):
            z = dict(z, eyes=z.get("eyes") or eyes, src="agent")
            items.append(z)
    for it in items:
        check_bounds(plan, it)
    plan["items"] = renumber("zooms", items)
    no_overlap(plan["items"], "zbliżenia")
    plan["eyes"] = eyes
    save_plan(job, "zooms", plan, "zbliżenia: %d; dalej drt (Resolve) albo vsp render" % len(items))
    print("%s: %d zbliżeń (%d punch, %d push, %d presetów użytkownika), oczy %s" % (plan_path(job, "zooms"), len(items),
          sum(1 for i in items if i["kind"] == "punch"), sum(1 for i in items if i["kind"] == "push"),
          sum(1 for i in items if i["kind"] == "preset"), eyes))


def sfx_index():
    idx = vsplib.load_json(vsplib.config()["sfx_index"], {"files": []})
    by = {}
    for f in idx.get("files", []):
        if os.path.exists(f["path"]):
            by.setdefault(f["category"], []).append(f)
    for v in by.values():
        v.sort(key=lambda f: (f.get("source") != "library", f["name"]))
    return by


def sound_events(job):
    """(time, category, event) from the graphics and the stocks, DZ2: one event = one sound."""
    ds = ds_of(job)
    smap = (ds.get("sound") or {}).get("sfx_map") or {}
    ev = []
    gp = plan_path(job, "graphics")
    if os.path.exists(gp):
        for g in vsplib.load_json(gp)["items"]:
            if g.get("off"):
                continue
            if g["kind"] == "list":
                at = [float(x) for x in str(g.get("at") or "").split(",") if x.strip()]
                n = len([x for x in str(g.get("items", "")).split("\n") if x.strip()])
                at = at or [g["start"] + 0.1 + i * 0.7 for i in range(n)]
                for i, t in enumerate(at):
                    if smap.get("list_item"):
                        ev.append((t, smap["list_item"], "%s punkt %d" % (g["id"], i + 1)))
            elif smap.get(g["kind"]):
                ev.append((g["start"], smap[g["kind"]], "%s %s" % (g["id"], g["kind"])))
    ap = plan_path(job, "ai")
    if os.path.exists(ap) and smap.get("stock_in"):
        for s in vsplib.load_json(ap)["items"]:
            if not s.get("off"):
                ev.append((s["start"], smap["stock_in"], "%s stock" % s["id"]))
    return sorted(ev)


def propose_sound(job, a):
    rb = vsplib.load_readback(job)
    plan = new_plan(job, "sound", rb, a.format)
    fps, items = rb["fps"], []
    old = vsplib.load_json(plan_path(job, "sound"), {}) if os.path.exists(plan_path(job, "sound")) else {}
    if a.auto:
        lib = sfx_index()
        missing = set()
        for t, cat, event in sound_events(job):
            files = lib.get(cat) or []
            if not files:
                missing.add(cat)
                continue
            f = files[0]
            start = max(0.0, t - float(f.get("sync_t") or 0))   # the peak of the sound on the event
            items.append({"kind": "sfx", "start": snap(start, fps), "end": snap(start + float(f["duration"]), fps),
                          "file": f["path"], "name": f["name"], "category": cat, "event": event, "sync_t": f.get("sync_t", 0),
                          "alt": [{"file": x["path"], "name": x["name"], "sync_t": x.get("sync_t", 0), "duration": x["duration"]}
                                  for x in files[:5]], "src": "auto"})
        if missing:
            print("brak w paczce SFX (DZ4: Artlist search_sfx): %s" % ", ".join(sorted(missing)))
    music = old.get("music") or {}
    if a.music:
        music = {"candidates": vsplib.load_json(a.music), "pick": None}
        rec = [c for c in music["candidates"] if c.get("recommended")]
        music["pick"] = (rec or music["candidates"] or [{}])[0].get("id")
    plan["music"] = music
    if a.music_track or old.get("music_track"):
        plan["music_track"] = a.music_track or old["music_track"]
    parts = vsplib.program_parts(rb)
    if music.get("candidates"):
        for n, (p0, p1) in enumerate(parts, 1):   # one track per part of the program (a reel, the Ads, the episode)
            items.append({"kind": "music", "start": snap(p0 / fps, fps), "end": snap(p1 / fps, fps), "part": n, "src": "auto"})
    for it in items:
        check_bounds(plan, it)
    plan["items"] = renumber("sound", items)
    assign_tracks(plan)
    save_plan(job, "sound", plan, "dźwięk: %d SFX, muzyka: %d kandydatów; dalej attach + render" % (
        sum(1 for i in items if i["kind"] == "sfx"), len(music.get("candidates") or [])))
    print("%s: %d SFX, %d odcinków muzyki, kandydaci muzyki: %d" % (plan_path(job, "sound"),
          sum(1 for i in items if i["kind"] == "sfx"), sum(1 for i in items if i["kind"] == "music"), len(music.get("candidates") or [])))


def cmd_beats(job, a):
    """Beats and peaks of the picked track (scripts/vsp_beats.py), the track's start under each part so that its
    strongest drop lands on a cut, and the beat grid of every part in timeline seconds (plan["beats"]): zooms,
    transitions and graphics snap to it."""
    import vsp_beats
    plan = load_plan(job, "sound")
    rb = vsplib.load_readback(job)
    fps = rb["fps"]
    music = plan.get("music") or {}
    pick = next((c for c in music.get("candidates") or [] if c["id"] == music.get("pick")), None)
    if not (pick and pick.get("file")):
        raise SystemExit("Najpierw utwór: vsp sound JOB attach ID URL")
    cache = os.path.join(ldir(job, "sound"), "beats.json")
    an = vsplib.load_json(cache, {})
    if an.get("file") != pick["file"]:
        an = dict(vsp_beats.analyze(pick["file"], pick.get("bpm")), file=pick["file"])
        vsplib.save_json(cache, an)
    parts = [(p0 / fps, p1 / fps) for p0, p1 in vsplib.program_parts(rb)]
    cuts = sorted({r["rec_in"] / fps for r in rb["runs"]})
    al = vsp_beats.align(an, parts, cuts, fps)
    grid = []
    mus = sorted((i for i in plan["items"] if i["kind"] == "music"), key=lambda i: i["start"])
    for n, (part, x) in enumerate(zip(parts, al), 1):
        it = next((i for i in mus if abs(i["start"] - part[0]) < 1 / fps), None)
        if it:
            it["offset"] = x["offset"]
            if x["offset"] + (it["end"] - it["start"]) > an["duration"]:
                it["end"] = snap(it["start"] + math.floor((an["duration"] - x["offset"]) * fps) / fps, fps)
        g = vsp_beats.timeline_beats(an, part, x["offset"])
        grid.append(dict(g, part=n, start=part[0], end=part[1], offset=x["offset"], drop_at=x["drop_at"]))
        print("część %d: utwór od %s, drop %s na cięciu %s; bitów %d, pików %d" % (
            n, vsplib.tc(x["offset"], fps), x["drop"], x["drop_at"], len(g["beats"]), len(g["peaks"])))
    plan["beats"] = {"bpm": an["bpm"], "period": an["period"], "parts": grid}
    vsplib.save_json(plan_path(job, "sound"), plan)
    print("%s: %.2f BPM, siatka bitów w plan['beats']" % (plan_path(job, "sound"), an["bpm"]))


def load_beats(job):
    """The beat grid of the job's music in timeline seconds (vsp sound JOB beats), or None."""
    p = plan_path(job, "sound")
    return (vsplib.load_json(p, {}) or {}).get("beats") if os.path.exists(p) else None


def snap_beat(t, beats, tol=0.2):
    """t moved to the nearest beat when one is within tol seconds."""
    best = min(beats or [], key=lambda b: abs(b - t), default=None)
    return best if best is not None and abs(best - t) <= tol else t


def audio_tracks():
    tr = vsplib.config()["resolve_tracks"]["audio"]
    sfx_t = sorted(int(k) for k, v in tr.items() if v.startswith("SFX"))
    mus = next(int(k) for k, v in tr.items() if v == "MUZYKA")
    return sfx_t, mus


def assign_tracks(plan):
    """SFX on A2-A4 (the first free one), music on A5 (plan music_track: the timeline's own music track, e.g. The user's
    A2 MUZYKA): clips on one track never overlap."""
    sfx_t, mus = audio_tracks()
    mus = int(plan.get("music_track") or mus)
    sfx_t = [t for t in sfx_t if t != mus]
    ends = {t: -1.0 for t in sfx_t}
    for it in sorted(plan["items"], key=lambda i: i["start"]):
        if it.get("off"):
            continue
        if it["kind"] == "music":
            it["track"] = mus
            continue
        t = next((t for t in sfx_t if ends[t] <= it["start"] + 1e-6), None)
        if t is None:
            raise SystemExit("Za dużo SFX naraz przy %s (traki %s zajęte)" % (it["id"], sfx_t))
        it["track"] = t
        ends[t] = it["end"]


def propose_ai(job, a):
    rb = vsplib.load_readback(job)
    p = plan_path(job, "ai")
    plan = vsplib.load_json(p) if os.path.exists(p) and not a.clear else new_plan(job, "ai", rb, a.format)
    fps, words = rb["fps"], word_map(rb)
    for s in vsplib.load_json(a.add):
        w0, w1 = words.get(s["from"]), words.get(s.get("to") or s["from"])
        if not w0 or not w1:
            raise SystemExit("Słowa %s-%s nie ma na timeline po readbacku" % (s["from"], s.get("to")))
        end = max(w1["e"], w0["s"] + float(s.get("min_dur", 2.0)))
        it = {"kind": "stock", "start": snap(w0["s"], fps), "end": snap(end, fps), "query": s.get("query", ""),
              "why": s.get("why", ""), "variants": s["variants"], "pick": s.get("pick") or s["variants"][0]["id"], "src": "agent"}
        check_bounds(plan, it)
        plan["items"].append(it)
    renumber("ai", plan["items"])
    no_overlap(plan["items"], "stocki")
    save_plan(job, "ai", plan, "AI: %d momentów ze stockami; dalej costs + attach" % len(plan["items"]))
    print("%s: %d momentów, %d wariantów" % (p, len(plan["items"]), sum(len(i["variants"]) for i in plan["items"])))


# ---------- the agent's edits (from the user's markers on the review page) ----------

EDITABLE = {"graphics": ("kind", "title", "sub", "text", "items", "at", "value", "style", "scene", "y", "anim", "track", "size", "x", "h", "pos", "shape", "rows", "card"),
            "zooms": ("kind", "scale", "from", "to", "ease", "eyes", "preset"),
            "sound": ("kind", "file", "name", "category", "sync_t", "event"),   # kind + event: SFX added by hand or by the agent
            "ai": ("pick",)}


def cmd_import(job, layer, a):
    raw = vsplib.load_json(a.file)
    raw = raw["data"] if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
    plan = load_plan(job, layer)
    if raw.get("base") != plan["updated"]:
        raise SystemExit("Edycje zrobione na innej wersji planu (%s, teraz %s): weź base z plan.json \"updated\""
                         % (raw.get("base"), plan["updated"]))
    fps = plan["fps"]
    by = {it["id"]: it for it in plan["items"]}
    out, changed = [], 0
    for e in raw.get("items") or []:
        # a new element keeps the id and source it came with (agent's additions), otherwise it is the user's
        it = dict(by.get(e.get("id")) or dict({"src": e.get("src") or "user"}, **({"id": e["id"]} if e.get("id") else {})))
        norm = lambda x: json.dumps(dict(x, off=bool(x.get("off")), eyes=",".join(str(float(v)) for v in x["eyes"]) if isinstance(x.get("eyes"), list)
                                         else ",".join(str(float(v)) for v in str(x["eyes"]).split(",")) if x.get("eyes") else None), sort_keys=True)
        before = norm(it)
        for k in ("start", "end"):
            if k in e:
                it[k] = snap(float(e[k]), fps)
        for k in EDITABLE[layer]:
            if k in e:
                it[k] = e[k]
        if layer == "zooms" and isinstance(it.get("eyes"), str):
            it["eyes"] = [float(x) for x in it["eyes"].split(",")]
        it["off"] = bool(e.get("off"))
        if e.get("note"):
            it["note"] = e["note"]
        else:
            it.pop("note", None)
        if "kind" not in it:
            raise SystemExit("Nowy element bez rodzaju: %s" % e)
        if layer == "sound" and it["kind"] == "sfx":
            alt = next((x for x in it.get("alt") or [] if x["file"] == it.get("file")), None)
            if not alt and it.get("file") not in [x["file"] for x in it.get("alt") or []] and not os.path.exists(it.get("file", "")):
                raise SystemExit("%s: plik SFX spoza propozycji: %s" % (it.get("id"), it.get("file")))
            if alt:
                it.update({"name": alt["name"], "sync_t": alt.get("sync_t", 0), "end": snap(it["start"] + float(alt["duration"]), fps)})
        if layer == "ai" and it.get("pick") not in [v["id"] for v in it.get("variants") or []]:
            raise SystemExit("%s: wybrany wariant %s spoza listy" % (it.get("id"), it.get("pick")))
        check_bounds(plan, it)
        changed += before != norm(it)
        out.append(it)
    gone = [i for i in by if i not in {e.get("id") for e in raw.get("items") or []}]
    plan["items"] = renumber(layer, out) if any(not e.get("id") for e in raw.get("items") or []) else out
    if layer in ("zooms", "ai"):
        no_overlap(plan["items"], layer)
    if layer == "sound":
        if raw.get("music_pick"):
            if raw["music_pick"] not in [c["id"] for c in plan.get("music", {}).get("candidates") or []]:
                raise SystemExit("Nieznany utwór %s" % raw["music_pick"])
            plan["music"]["pick"] = raw["music_pick"]
        assign_tracks(plan)
    plan.update({"confirmed": True, "imported": vsplib.now(), "saved": raw.get("saved"),
                 "notes": raw.get("notes") or ""})
    vsplib.save_json(plan_path(job, layer), plan)
    notes = [(it["id"], it["note"]) for it in plan["items"] if it.get("note")]
    print("%s %s: %d elementów (wyłączonych %d), zmienionych %d, usuniętych %d" % (
        job["name"], layer, len(out), sum(1 for i in out if i.get("off")), changed, len(gone)))
    for i, n in notes:
        print("  uwaga %s: %s" % (i, n))
    if plan["notes"]:
        print("  uwaga do strony: %s" % plan["notes"])
    vsplib.set_stage(job, layer if layer in vsplib.STAGE_NAMES else "assemble", "running", "%s poprawione: %d elementów" % (layer, len(out)))
    vsplib.save_job(job)


def need_confirmed(plan, layer, a):
    """No accept gate (the user watches finished renders on the review page); kept for the callers."""
    return True


# ---------- graphics: pieces + render ----------

PAGE = """<!doctype html>
<html lang="pl">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={W}, height={H}" />
    <title>Grafiki {job} {piece}</title>
    <script src="assets/gsap.min.js"></script>
    <script src="assets/runtime.js"></script>
    <style>
      @font-face {{ font-family: "{family}"; src: url("assets/{font_file}"); font-weight: {weight}; font-display: block; }}
      html, body {{ margin: 0; padding: 0; background: transparent; }}
      #root {{ position: relative; width: 100%; height: 100%; overflow: hidden; background: transparent; }}
      .g {{ position: absolute; inset: 0; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="graphics" data-start="0" data-width="{W}" data-height="{H}" data-duration="{dur}">
{clips}
    </div>
    <script>
      var DATA = {data};
      document.fonts.ready.then(function () {{
        var tl = GraphicsKit.mount(document.getElementById("root"), DATA.items, DATA.tokens, {{ W: {W}, H: {H}, dom: false }});
        // fonts, sky plates and SVG files of the graphics load first; the timeline is registered after them
        return (GraphicsKit.ready ? GraphicsKit.ready() : Promise.resolve()).then(function () {{ tl.seek(0, false); window.__timelines["graphics"] = tl; }});
      }});
    </script>
  </body>
</html>
"""


def groups_of(items, fps, gap=PIECE_GAP_S):
    """Items on one track in pieces: items closer than `gap` share a piece; pieces never overlap."""
    on = sorted((i for i in items if not i.get("off")), key=lambda i: i["start"])
    groups, cur, cur_end = [], [], -1.0
    for it in on:
        if cur and it["start"] - cur_end > gap:
            groups.append(cur)
            cur, cur_end = [], -1.0
        cur.append(it)
        cur_end = max(cur_end, it["end"])
    if cur:
        groups.append(cur)
    out, prev_out = [], 0
    for n, g in enumerate(groups, 1):
        rec_in = max(prev_out, int(math.floor(g[0]["start"] * fps)))
        rec_out = int(math.ceil(max(i["end"] for i in g) * fps))
        if n < len(groups):
            rec_out = max(rec_in + 1, min(rec_out, int(math.floor(groups[n][0]["start"] * fps))))
        prev_out = rec_out
        out.append({"piece": "p%02d" % n, "rec_in": rec_in, "frames": rec_out - rec_in, "items": g})
    return out


def font_path(ds, p):
    """A font file of graphics.tokens: "~" and absolute paths as they are, relative ones from the design system's folder."""
    q = os.path.expanduser(p or "")
    if q and not os.path.isabs(q) and ds.get("_dir") and os.path.exists(os.path.join(ds["_dir"], q)):
        q = os.path.join(ds["_dir"], q)
    return q


def fmt_arg(plan, a):
    return getattr(a, "format", None) or plan["format"]


WHAT = {"lower_third": "podpis", "title": "tytuł", "list": "wyliczenie", "logo_pop": "logo", "number": "liczba"}


def piece_what(items, plan_items=()):
    """What a graphics piece shows, for its file name (OG15): "tytuł Trzy kroki", "liczba 3"..."""
    out = []
    for i in items:
        k = i.get("kind") or ""
        txt = " ".join(str(i[f]) for f in ("title", "text", "sub") if i.get(f)) or (str(i["value"]) if i.get("value") is not None else "")
        d = ((WHAT.get(k) or k.replace("_", " ")) + " " + txt.replace("|", " ")).strip()
        if d not in out:
            out.append(d)
    return ", ".join(out[:2]) + (" i %d więcej" % (len(out) - 2) if len(out) > 2 else "")


def fsuf(plan, fmt):
    """File suffix of a format: none for the job's own format, "-1x1" for the Ads 1:1 copy."""
    return "" if not fmt or fmt == plan["format"] else "-" + fmt


def cmd_build_graphics(job, a):
    plan = load_plan(job, "graphics")
    need_confirmed(plan, "grafiki", a)
    ds = ds_of(job)
    tokens = dict((ds.get("graphics") or {}).get("tokens") or {})
    fmt = fmt_arg(plan, a)
    W, H = vsplib.fmt_size(fmt)
    fps = plan["fps"]
    ffile = font_path(ds, tokens.get("font_file"))
    if not os.path.exists(ffile):
        raise SystemExit("Design system %s: brak pliku fontu grafik %r (graphics.tokens.font_file)" % (ds["_name"], ffile))
    runtime, gsap = open(GK_RUNTIME, "rb").read(), open(GSAP, "rb").read()
    assets = vsplib.ds_assets(ds)   # textures and fonts of graphic kinds
    # the italic and body fonts the engine declares from files (tokens *_font_file)
    assets += [q for q in (font_path(ds, tokens.get(k)) for k in ("emph_font_file", "body_font_file") if tokens.get(k)) if os.path.exists(q)]
    font_key = vsplib.sha(open(ffile, "rb").read(), *[open(x, "rb").read() for x in assets])
    d0 = ldir(job, "graphics")
    root = os.path.join(d0, "pieces" + fsuf(plan, fmt))
    if os.path.isdir(root):
        shutil.rmtree(root)
    out = []
    # Graphics with a blend mode (e.g. screen) go in their own pieces on PRZEJŚCIA, where place_layer sets the
    # clip's Composite Mode; graphics with a track of their own (e.g. LOGO) on that track; the rest on ANIMACJE.
    # blend, track and anim: from the item, else from its kind in graphics.components. Pieces of one track never overlap.
    comps = {}
    for c in (ds.get("graphics") or {}).get("components") or []:
        comps.setdefault(c.get("kind"), {}).update({k: c[k] for k in ("blend", "track", "anim", "y", "ground", "soft_in", "sky_punch") if c.get(k) is not None})
    def dflt(i, k):
        return i.get(k) or (comps.get(i.get("kind")) or {}).get(k)
    blend_of = lambda i: dflt(i, "blend")
    owntr = sorted({dflt(i, "track") for i in plan["items"] if dflt(i, "track") and not blend_of(i)})
    tracks = [("ANIMACJE", None, "p", [i for i in plan["items"] if not blend_of(i) and not dflt(i, "track")])]
    for mode in sorted({blend_of(i) for i in plan["items"] if blend_of(i)}):
        tracks.append(("PRZEJŚCIA", mode, "t" if len(tracks) == 1 else "t" + mode[:2], [i for i in plan["items"] if blend_of(i) == mode]))
    for tn in owntr:   # piece prefix from the track's name, never one already taken (PODPISY next to ANIMACJE "p")
        pre = next(x for x in (tn[0].lower(), tn[:2].lower(), tn.lower()) if x not in {tr[2] for tr in tracks})
        tracks.append((tn, None, pre, [i for i in plan["items"] if dflt(i, "track") == tn and not blend_of(i)]))
    grouped = []
    for track, mode, pre, its in tracks:
        for p in groups_of(its, fps):
            grouped.append(dict(p, piece=pre + p["piece"][1:], track=track, blend=mode))
    for p in grouped:
        t0 = p["rec_in"] / fps
        items = [dict(i, start=round(i["start"] - t0, 3), end=round(i["end"] - t0, 3),
                      at=[round(float(x) - t0, 3) for x in str(i.get("at") or "").split(",") if x.strip()],
                      items=[x for x in str(i.get("items") or "").split("\n") if x.strip()],
                      **{k: dflt(i, k) for k in ("anim", "y", "ground", "soft_in", "sky_punch") if dflt(i, k) is not None},
                      **({"blend": p["blend"], "fps": fps} if p["blend"] else {"fps": fps})) for i in p["items"]]
        d = os.path.join(root, p["piece"])
        os.makedirs(os.path.join(d, "assets"))
        own = []   # files of the job a graphic uses (face_grid: faces, crowd; paths from the job folder)
        for i in items:
            for key in ("faces", "crowd"):
                if isinstance(i.get(key), list):
                    own += [os.path.join(job["_dir"], f) for f in i[key]]
                    i[key] = [os.path.basename(f) for f in i[key]]
        for src in [GK_RUNTIME, GSAP, ffile] + assets + own:
            shutil.copy(src, os.path.join(d, "assets", "runtime.js" if src == GK_RUNTIME else os.path.basename(src)))
        clips = "\n".join('      <div class="g clip" data-gid="%s" data-start="%s" data-duration="%s" data-track-index="%d"></div>' % (
            html.escape(i["id"]), vsplib.num(max(0, i["start"])), vsplib.num(max(0.04, i["end"] - max(0, i["start"]))), n + 1)
            for n, i in enumerate(items))
        payload = json.dumps({"items": items, "tokens": tokens}, ensure_ascii=False).replace("<", "\\u003c")
        page = PAGE.format(W=W, H=H, job=html.escape(job["name"]), piece=p["piece"], clips=clips, data=payload,
                           dur=vsplib.num(math.floor(p["frames"] / fps * 1000) / 1000),   # never round up (HF adds a frame)
                           family=html.escape(tokens.get("font", "sans-serif")), font_file=html.escape(os.path.basename(ffile)),
                           weight=tokens.get("weight", 800))
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
            f.write(page)
        vsplib.save_json(os.path.join(d, "hyperframes.json"), {"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
                                                               "paths": {"assets": "assets"}})
        key = vsplib.sha(page, runtime, gsap, font_key, fps, W, H)
        out.append({"piece": p["piece"], "track": p["track"], "blend": p["blend"], "rec_in": p["rec_in"], "frames": p["frames"], "key": key,
                    "items": [i["id"] for i in p["items"]], "dir": os.path.relpath(d, job["_dir"]),
                    "file": vsplib.render_file(vsplib.media_dir(job, "graphics"), "%s - %s%s" % (
                        vsplib.material_label(job, p["rec_in"]), piece_what(p["items"], plan["items"]), (" " + fmt) if fsuf(plan, fmt) else ""),
                        key, legacy=os.path.join(vsplib.media_dir(job, "graphics"), key + ".mov"))})
    r = {"job": job["name"], "built": vsplib.now(), "timeline": plan["timeline"], "fps": fps, "width": W, "height": H,
         "format": fmt, "plan_updated": plan["updated"], "pieces": out}
    vsplib.save_json(os.path.join(d0, "render%s.json" % fsuf(plan, fmt)), r)
    cached = sum(1 for i in out if os.path.exists(os.path.join(job["_dir"], i["file"])))
    print("%d kawałków (%s), w cache: %d, do renderu: %d" % (len(out), ", ".join(
        "%s %s+%d kl." % (i["piece"], vsplib.tc(i["rec_in"] / fps, fps), i["frames"]) for i in out), cached, len(out) - cached))


def cmd_render_graphics(job, a):
    plan = load_plan(job, "graphics")
    fmt = fmt_arg(plan, a)
    rpath = os.path.join(ldir(job, "graphics"), "render%s.json" % fsuf(plan, fmt))
    r = vsplib.load_json(rpath)
    import vsp_review   # reels rejected on the draft are not rendered
    pieces = vsp_review.wanted_pieces(job, r["pieces"], r["fps"])
    for p in pieces:   # files next to the material (vsplib.media_dir); old jobs: graphics/cache in the job
        os.makedirs(os.path.dirname(os.path.join(job["_dir"], p["file"])), exist_ok=True)
    done, bad, todo = 0, [], []
    for p in pieces:
        out = os.path.join(job["_dir"], p["file"])
        if os.path.exists(out) and not a.force:
            continue
        todo.append((p["piece"], os.path.join(job["_dir"], p["dir"]), out))
    if todo:
        vsplib.hf_render_many(todo, r["fps"])   # OG9: równolegle, wszystkie rdzenie
    done = len(todo)
    for p in pieces:
        n, pix, codec = vsplib.frames_of(os.path.join(job["_dir"], p["file"]))
        p.update({"rendered_frames": n, "pix_fmt": pix, "codec": codec})
        if n != p["frames"]:
            bad.append("%s: %d kl. zamiast %d" % (p["piece"], n, p["frames"]))
        if not (pix or "").startswith(("yuva", "rgba", "argb", "bgra", "abgr", "gbrap")):
            bad.append("%s: %s bez alfy" % (p["piece"], pix))
    r["rendered"] = vsplib.now()
    vsplib.save_json(rpath, r)
    print("wyrenderowane: %d, z cache: %d%s" % (done, len(pieces) - done, ("\nBŁĘDY: " + "; ".join(bad)) if bad else ""))
    if bad:
        sys.exit(1)
    vsplib.set_stage(job, "graphics", "running", "warstwa gotowa (%d kawałków%s); wstaw: resolve/layers.py place_layer" % (
        len(pieces), ", " + fmt if fmt != plan["format"] else ""))
    vsplib.save_job(job)


# ---------- zooms: DRT with adjustment clips ----------

def dz_params(it):
    """(s0, s1, p0, p1, ease) of a zoom around the eyes: the rectangle of size s keeps the eyes where they are."""
    ex, ey = it.get("eyes") or [0.5, 0.5]
    if it["kind"] == "push":
        s0, s1 = 1.0 / float(it.get("from", 1.0)), 1.0 / float(it.get("to", 1.1))
        ease = it.get("ease", "in-out")
    else:
        s0 = s1 = 1.0 / float(it.get("scale", 1.2))
        ease = "linear"
    pos = lambda s: (round((ex - 0.5) * (1 - s), 6), round((ey - 0.5) * (1 - s), 6))
    return s0, s1, pos(s0), pos(s1), ease


def zoom_frames(plan):
    """[(rec_in, rec_out, item)] in frames, as they go on V2."""
    fps = plan["fps"]
    return [(int(round(i["start"] * fps)), int(round(i["end"] * fps)), i) for i in plan["items"] if not i.get("off")]


PRESETS_DRT = os.path.join(vsplib.ROOT, "resolve", "presets", "przejscia.drt")


def preset_blocks():
    """{name: Sm2TiVideoClip block} of the user's adjustment-clip presets: a timeline with one adjustment clip per preset,
    named after it, exported from Resolve to resolve/presets/przejscia.drt (not in the repository, zooms.mode "beat" needs it)."""
    import re
    import zipfile
    if not os.path.exists(PRESETS_DRT):
        raise SystemExit("Brak %s: wyeksportuj z Resolve timeline ze swoimi adjustment clipami (nazwa klipu = nazwa presetu)" % PRESETS_DRT)
    z = zipfile.ZipFile(PRESETS_DRT)
    raw = z.read(next(n for n in z.namelist() if n.startswith("SeqContainer/") and n.endswith(".xml"))).decode("utf-8")
    return {re.search(r"<Name>([^<]*)</Name>", b).group(1): b for _, _, b in vsplib.drt_blocks(raw, "VideoTrackVec", 1)}


def fx_hash(block):
    import hashlib
    import re
    m = re.search(r"<EffectFiltersBA>([0-9a-f]*)</EffectFiltersBA>", block)
    return hashlib.md5((m.group(1) if m else "").encode()).hexdigest()[:12]


def track_index(name):
    tr = vsplib.config()["resolve_tracks"]["video"]
    return int(next(k for k, v in tr.items() if v == name))


def cmd_drt(job, a):
    import re
    import zipfile
    plan = load_plan(job, "zooms")
    need_confirmed(plan, "zbliżenia", a)
    fmt = fmt_arg(plan, a)
    d = ldir(job, "zooms")
    base = os.path.join(d, "base%s.drt" % fsuf(plan, fmt))
    if not os.path.exists(base):
        raise SystemExit("Brak %s: w Resolve export_base (resolve/layers.py)" % base)
    meta = vsplib.load_json(os.path.join(d, "base%s.json" % fsuf(plan, fmt)))
    if fmt != plan["format"]:   # the same zooms on the 1:1 copy: eyes of that format
        eyes = ((ds_of(job).get("zooms") or {}).get("eyes") or {}).get(fmt) or plan.get("eyes")
        plan = dict(plan, items=[dict(i, eyes=eyes) for i in plan["items"]])
    tmpl = open(os.path.join(vsplib.ROOT, "resolve", "adj_template.xml"), encoding="utf-8").read()
    work = os.path.join(d, "work")
    shutil.rmtree(work, ignore_errors=True)
    zipfile.ZipFile(base).extractall(work)
    seq = [f for f in os.listdir(os.path.join(work, "SeqContainer")) if f.endswith(".xml") and not f.startswith("._")]
    if len(seq) != 1:
        raise SystemExit("DRT z %d sekwencjami" % len(seq))
    p = os.path.join(work, "SeqContainer", seq[0])
    raw = open(p, encoding="utf-8").read()
    ti = track_index("ZBLIŻENIA")
    if len(vsplib.drt_track_spans(raw, "VideoTrackVec")) < ti:
        raise SystemExit("Timeline ma mniej niż %d traków wideo (export_base dodaje traki)" % ti)
    old = vsplib.drt_blocks(raw, "VideoTrackVec", ti)
    foreign = [b for b in old if "<PrettyType>Adjustment Clip</PrettyType>" not in b[2]]
    if foreign:
        raise SystemExit("Na V%d są klipy, które nie są zbliżeniami (%d): przenieś je" % (ti, len(foreign)))
    for s, e, _ in reversed(old):
        raw = raw[:s] + raw[e:]
    start = int(meta.get("start_frame", 0))
    blocks = []
    presets = preset_blocks() if any(i["kind"] == "preset" for i in plan["items"]) else {}
    for f0, f1, it in zoom_frames(plan):
        if it["kind"] == "preset":   # the user's adjustment clip as it is, only moved and (shorter) trimmed
            if it["preset"] not in presets:
                raise SystemExit("%s: nie ma presetu %r w %s" % (it["id"], it["preset"], PRESETS_DRT))
            b = vsplib.drt_setv(vsplib.drt_setv(vsplib.drt_newids(presets[it["preset"]]), "Start", start + f0), "Duration", f1 - f0)
            blocks.append(b)
            continue
        s0, s1, p0, p1, ease = dz_params(it)
        b = vsplib.drt_setv(vsplib.drt_setv(vsplib.drt_newids(tmpl), "Start", start + f0), "Duration", f1 - f0)
        b = re.sub(r"<FieldsBlob>[0-9a-f]+</FieldsBlob>", "<FieldsBlob>%s</FieldsBlob>" % vsplib.adj_fields(), b, count=1)
        b = b.replace("<EffectFiltersBA/>", "<EffectFiltersBA>%s</EffectFiltersBA>" % vsplib.dz_blob(vsplib.dz_filter(s0, s1, p0, p1, ease)))
        b = b.replace("<Name>Adjustment Clip</Name>", "<Name>%s</Name>" % html.escape("VSP " + it["id"]))
        blocks.append(b)
    if blocks:
        raw = vsplib.drt_insert(raw, "VideoTrackVec", ti, blocks)
    open(p, "w", encoding="utf-8").write(raw)
    prev = vsplib.load_json(os.path.join(d, "drt%s.json" % fsuf(plan, fmt)), {})
    n = int(prev.get("n", 0)) + 1
    root = meta["timeline"][:-len(" " + fmt)] if meta["timeline"].endswith(" " + fmt) else meta["timeline"]
    name = "%s%s zb%d" % (root.split(" zb")[0], (" " + fmt) if fmt != plan["format"] else "", n)   # "... cut v1 1x1 zb1"
    out = os.path.join(d, name.replace("/", "-") + ".drt")   # Resolve names the imported timeline after the file
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for r_, _, fs in os.walk(work):
            for f in fs:
                full = os.path.join(r_, f)
                zf.write(full, os.path.relpath(full, work))
    shutil.rmtree(work)
    vsplib.save_json(os.path.join(d, "drt%s.json" % fsuf(plan, fmt)), {"file": out, "timeline": name, "base": meta["timeline"], "n": n,
                                                                 "format": fmt, "plan_updated": plan["updated"],
                                                                 "items": len(blocks), "built": vsplib.now()})
    print("%s: %d zbliżeń na V%d (timeline po imporcie: %r); w Resolve import_zooms" % (out, len(blocks), ti, name))


# ---------- attach downloaded files ----------

def download_original(url, folder):
    """A licensed file (Artlist WAV, Magnific stock) as the server sends it: its own name (Content-Disposition),
    no conversion, no level change."""
    import re
    import urllib.parse
    import urllib.request
    os.makedirs(folder, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "vsp"})
    with urllib.request.urlopen(req, timeout=300) as r:
        cd = r.headers.get("Content-Disposition") or ""
        m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="?([^";]+)"?', cd)
        name = urllib.parse.unquote(m.group(1)) if m else os.path.basename(urllib.parse.urlparse(url).path)
        name = os.path.basename(name).strip() or "plik"
        dst = os.path.join(folder, name)
        with open(dst + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
    os.replace(dst + ".part", dst)
    return dst


def cmd_attach(job, layer, a):
    plan = load_plan(job, layer)
    dst_dir = vsplib.media_dir(job, "music" if layer == "sound" else "ai")   # next to the material: Resolve links here
    if a.file.startswith(("http://", "https://")):
        a.file = download_original(a.file, dst_dir)
        print("pobrane: %s (%.1f MB)" % (a.file, os.path.getsize(a.file) / 1e6))
    if not os.path.exists(a.file):
        raise SystemExit("Nie ma pliku %s" % a.file)
    if os.path.realpath(a.file).startswith(os.path.realpath(job["_dir"]) + os.sep):
        # e.g. a watermarked preview from <job>/ai/previews: Resolve must not link into the job folder (copy, same bytes)
        dst = os.path.join(dst_dir, os.path.basename(a.file))
        shutil.copy2(a.file, dst)
        print("skopiowane obok materiału: %s" % dst)
        a.file = dst
    if layer == "sound":
        c = next((c for c in plan.get("music", {}).get("candidates") or [] if c["id"] == a.id), None)
        if not c:
            raise SystemExit("Nie ma kandydata muzyki %s" % a.id)
        c["file"] = os.path.abspath(a.file)
        c["duration"] = (vsplib.ffprobe(a.file) or {}).get("duration")
        if c["id"] == plan["music"].get("pick") and c["duration"]:   # a part longer than the track: music ends with the track
            for it in plan["items"]:
                if it["kind"] == "music" and it["end"] - it["start"] > c["duration"]:
                    it["end"] = snap(it["start"] + math.floor(c["duration"] * plan["fps"]) / plan["fps"], plan["fps"])
                    print("%s: muzyka krótsza niż część programu, kończy się na %s" % (it["id"], vsplib.tc(it["end"], plan["fps"])))
    else:
        it = next((i for i in plan["items"] if i["id"] == a.id), None)
        if not it:
            raise SystemExit("Nie ma elementu %s" % a.id)
        it["file"] = os.path.abspath(a.file)
        info = vsplib.ffprobe(a.file)
        v = info.get("video") or {}
        it["media"] = {"width": v.get("width"), "height": v.get("height"), "fps": v.get("fps"), "duration": info.get("duration")}
    vsplib.save_json(plan_path(job, layer), plan)
    print("%s %s <- %s" % (layer, a.id, a.file))


def fetch(url, dst, limit=20_000_000):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "vsp"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dst + ".part", "wb") as f:
        f.write(r.read(limit))
    os.replace(dst + ".part", dst)


def cmd_previews(job, layer, a):
    """Free previews (the user agrees to the download first): stock thumbnails and watermarked
    preview clips, music previews (cut to the hook, mp3). Full files come only after the pick (attach)."""
    plan = load_plan(job, layer)
    d = os.path.join(ldir(job, layer), "previews")
    os.makedirs(d, exist_ok=True)
    n = 0
    if layer == "ai":
        for it in plan["items"]:
            for v in it["variants"]:
                for key, ext in (("thumb_url", "jpg"), ("preview_url", "mp4")):
                    dst = os.path.join(d, "%s-%s.%s" % (it["id"], v["id"], ext))
                    if v.get(key) and not os.path.exists(dst):
                        fetch(v[key], dst)
                        n += 1
                    if os.path.exists(dst):
                        v["thumb" if ext == "jpg" else "preview"] = dst
                # the large view on the AI page: the catalog's large preview, scaled to 960 px (the 13 MB original goes)
                big = os.path.join(d, "%s-%s-big.mp4" % (it["id"], v["id"]))
                if v.get("preview_url") and "/small.mp4" in v["preview_url"] and not os.path.exists(big):
                    raw = big + ".src.mp4"
                    fetch(v["preview_url"].replace("/small.mp4", "/large.mp4"), raw, 40_000_000)
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-an", "-vf", "scale='min(960,iw)':-2",
                                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p",
                                    "-movflags", "+faststart", big], check=True)
                    os.remove(raw)
                    n += 1
                if os.path.exists(big):
                    v["preview_big"] = big
    elif layer == "sound":
        for c in plan.get("music", {}).get("candidates") or []:
            dst = os.path.join(d, "%s.mp3" % c["id"])
            if c.get("preview_url") and not os.path.exists(dst):
                raw = dst + ".src"
                fetch(c["preview_url"], raw)
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-ac", "2", "-b:a", "128k", dst], check=True)
                os.remove(raw)
                n += 1
            if os.path.exists(dst):
                c["preview"] = dst
    vsplib.save_json(plan_path(job, layer), plan)
    print("pobrane podglądy: %d (%s)" % (n, d))


def cmd_costs(job, a):
    plan = load_plan(job, "ai")
    need_confirmed(plan, "AI", a)
    rows, total = [], 0
    for it in plan["items"]:
        if it.get("off"):
            continue
        v = next(v for v in it["variants"] if v["id"] == it["pick"])
        rows.append({"id": it["id"], "stock_id": v.get("stock_id"), "title": v.get("title"), "type": v.get("type"),
                     "cost": v.get("cost"), "has_file": bool(it.get("file"))})
        total += v.get("cost") or 0
    print(json.dumps({"items": rows, "total": total}, ensure_ascii=False, indent=1))


# ---------- check (Resolve result against the plan) ----------

def result_of(job, layer, fmt, plan):
    p = os.path.join(job["_dir"], "resolve", "%s_result%s.json" % (layer, fsuf(plan, fmt)))
    if not os.path.exists(p):
        raise SystemExit("Brak %s: najpierw w Resolve (resolve/layers.py)" % p)
    return vsplib.load_json(p)


def cmd_check(job, layer, a):
    plan = load_plan(job, layer)
    fmt = fmt_arg(plan, a)
    res = result_of(job, layer, fmt, plan)
    fps, bad = plan["fps"], []
    if layer == "graphics":
        r = vsplib.load_json(os.path.join(ldir(job, "graphics"), "render%s.json" % fsuf(plan, fmt)))
        if r.get("plan_updated") != plan["updated"]:
            bad.append("render z innej wersji planu: vsp graphics JOB build")
        placed = {i["clip"]: i for i in res["items"]}
        for p in r["pieces"]:
            it = placed.get(os.path.basename(p["file"]))
            if not it:
                bad.append("%s: nie ma na traku" % p["piece"])
            elif p.get("track") and (it.get("track_name") != p["track"] if it.get("track_name") else it.get("track") != track_index(p["track"])):
                bad.append("%s: na V%s, plan %s" % (p["piece"], it.get("track"), p["track"]))
            elif it["rec_in"] != p["rec_in"] or it["rec_out"] - it["rec_in"] != p["frames"]:
                bad.append("%s: na timeline %d-%d, plan %d-%d" % (p["piece"], it["rec_in"], it["rec_out"], p["rec_in"], p["rec_in"] + p["frames"]))
        extra = set(placed) - {os.path.basename(p["file"]) for p in r["pieces"]}
        if extra:
            bad.append("na traku są inne klipy: %s" % ", ".join(sorted(extra)))
        n = len(r["pieces"])
    elif layer == "zooms":
        want = zoom_frames(plan)
        got = sorted(res["items"], key=lambda i: i["rec_in"])
        if len(got) != len(want):
            bad.append("na V2 %d adjustmentów, w planie %d" % (len(got), len(want)))
        if fmt != plan["format"]:
            eyes = ((ds_of(job).get("zooms") or {}).get("eyes") or {}).get(fmt) or plan.get("eyes")
            want = [(f0, f1, dict(it, eyes=eyes)) for f0, f1, it in want]
        for (f0, f1, it), g in zip(want, got):
            if (g["rec_in"], g["rec_out"]) != (f0, f1):
                bad.append("%s: na timeline %d-%d, plan %d-%d" % (it["id"], g["rec_in"], g["rec_out"], f0, f1))
            if it["kind"] == "preset":
                # Resolve writes the effect again on import (other bytes, same settings): the name and an effect on it
                if g.get("name") != it["preset"] or g.get("fx") == fx_hash(""):
                    bad.append("%s: na V2 %r, plan preset %r" % (it["id"], g.get("name"), it["preset"]))
                continue
            dz = g.get("dz")
            s0, s1, p0, p1, ease = dz_params(it)
            if not dz:
                bad.append("%s: brak dynamic zoom w adjustmencie" % it["id"])
            elif (abs(dz["start"][0] - s0) > 1e-6 or abs(dz["end"][0] - s1) > 1e-6
                  or any(abs(x - y) > 1e-6 for x, y in zip(dz["start"][1:] + dz["end"][1:], p0 + p1))):
                bad.append("%s: zoom w Resolve %s -> %s, plan %s -> %s" % (it["id"], dz["start"], dz["end"], (s0,) + p0, (s1,) + p1))
        if res.get("v1_items") is not None and res.get("v1_base") is not None and res["v1_items"] != res["v1_base"]:
            bad.append("V1 po imporcie DRT ma %d klipów, przed %d" % (res["v1_items"], res["v1_base"]))
        n = len(want)
    elif layer == "sound":
        want = sorted(((it["track"], int(round(it["start"] * fps)), it) for it in plan["items"] if not it.get("off")), key=lambda x: (x[0], x[1]))
        got = sorted(((g["track"], g["rec_in"], g) for g in res["items"]), key=lambda x: (x[0], x[1]))
        if len(got) != len(want):
            bad.append("w Resolve %d klipów audio, w planie %d" % (len(got), len(want)))
        for (t, f0, it), (gt, g0, g) in zip(want, got):
            if (t, f0) != (gt, g0):
                bad.append("%s: A%d %d, plan A%d %d" % (it["id"], gt, g0, t, f0))
            want_end = int(round(it["end"] * fps))
            if it["kind"] == "music" and g["rec_out"] != want_end:
                bad.append("%s: muzyka kończy się na %d, plan %d" % (it["id"], g["rec_out"], want_end))
            if it["kind"] == "sfx" and abs(g["rec_out"] - want_end) > 2:   # Resolve trims to the length it sees in the file
                bad.append("%s: SFX kończy się na %d, plan %d" % (it["id"], g["rec_out"], want_end))
        n = len(want)
    else:   # ai
        def stock_len(it):   # = stock_source_frames in resolve/layers.py: a stock at another fps is floor(n * tl/src)
            f0, f1 = int(round(it["start"] * fps)), int(round(it["end"] * fps))
            sf = float((it.get("media") or {}).get("fps") or fps)
            r = fps / sf
            n = max(1, int((f1 - f0) / r))
            while math.floor((n + 1) * r + 1e-9) <= f1 - f0:
                n += 1
            while n > 1 and math.floor(n * r + 1e-9) > f1 - f0:
                n -= 1
            ln = math.floor(n * r + 1e-9)
            if ln != f1 - f0:
                print("%s: stock %g kl./s, na timeline %g kl./s: klip %d kl. zamiast %d (długość nieosiągalna przy konwersji)" % (it["id"], sf, fps, ln, f1 - f0))
            return f0, f0 + ln
        want = sorted(stock_len(it) + (it,) for it in plan["items"] if not it.get("off"))
        got = sorted((g["rec_in"], g["rec_out"], g) for g in res["items"])
        if len(got) != len(want):
            bad.append("na V3 %d stocków, w planie %d" % (len(got), len(want)))
        for (f0, f1, it), (g0, g1, g) in zip(want, got):
            if (f0, f1) != (g0, g1) or g["clip"] != os.path.basename(it.get("file") or ""):
                bad.append("%s: %s %d-%d, plan %s %d-%d" % (it["id"], g["clip"], g0, g1, os.path.basename(it.get("file") or "?"), f0, f1))
        n = len(want)
    if bad:
        print("NIEZGODNE z planem:\n  " + "\n  ".join(bad))
        sys.exit(1)
    print("OK: %s, %d elementów na %s, klatka w klatkę z planem" % (layer, n, res["timeline"]))
    if fmt == plan["format"]:
        if layer != "zooms":
            vsplib.set_stage(job, STAGE[layer], "done", "%d elementów na %s" % (n, res["timeline"]))
        if layer == "zooms":
            job["resolve"]["layers_timeline"] = res["timeline"]
    elif layer == "zooms":
        job["resolve"]["square_timeline"] = res["timeline"]
    vsplib.save_job(job)


# ---------- assemble + reformat ----------

def cmd_assemble(job, a):
    """Every layer that has a plan, and the captions, checked again against Resolve (frame by frame); the stage
    assemble is done only when all of them pass. --format 1x1: the same for the Ads 1:1 copy."""
    import contextlib
    import io
    rows, bad = [], []
    for layer in ("zooms", "graphics", "ai", "sound"):
        if not os.path.exists(plan_path(job, layer)):
            rows.append((layer, "brak planu (pominięte)"))
            continue
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                cmd_check(vsplib.load_job(job["_path"]), layer, argparse.Namespace(format=a.format))
            rows.append((layer, out.getvalue().strip().splitlines()[-1]))
        except SystemExit as e:
            bad.append(layer)
            rows.append((layer, (out.getvalue().strip() + " " + str(e.code or "")).strip()))
    cap = subprocess.run([sys.executable, os.path.join(vsplib.ROOT, "scripts", "vsp_captions.py"), job["_path"], "check"]
                         + (["--format", a.format] if a.format else []), capture_output=True, text=True)
    rows.append(("captions", (cap.stdout or cap.stderr).strip().splitlines()[-1] if (cap.stdout or cap.stderr).strip() else "?"))
    if cap.returncode:
        bad.append("captions")
    for r in rows:
        print("%-9s %s" % r)
    if bad:
        raise SystemExit("Niezgodne albo nie ma w Resolve: %s" % ", ".join(bad))
    job = vsplib.load_job(job["_path"])
    if not a.format:
        vsplib.set_stage(job, "assemble", "done", "warstwy na %s" % job["resolve"].get("layers_timeline", "?"))
    else:
        job.setdefault("resolve", {})["square_checked"] = vsplib.now()
    vsplib.save_job(job)


def cmd_reformat(job, a):
    """1:1 copy of the Ads: the camera keeps its scale (scaleToCrop fills the square by width) and is tilted so the
    eyes sit at the design system's eyes for 1:1."""
    rb = vsplib.load_readback(job)
    ds = ds_of(job)
    eyes = (ds.get("zooms") or {}).get("eyes") or {}
    src_fmt = vsplib.fmt_of_rb(job, rb)
    if "1x1" not in (ds.get("formats") or []) or "1x1" not in eyes:
        raise SystemExit("Design system %s nie ma formatu 1x1 albo oczu dla 1x1 (zooms.eyes.1x1)" % ds["_name"])
    W, H = vsplib.fmt_size(src_fmt)
    S = vsplib.fmt_size("1x1")[0]
    scale = S / float(W)                              # the 9:16 frame scaled to the square's width
    hh = H * scale                                    # its height in the square
    eye_y = eyes[src_fmt][1] * hh - (hh - S) / 2      # where the eyes land when centred
    tilt = eyes["1x1"][1] * S - eye_y                 # px down to move them to the 1:1 eyes
    lim = (hh - S) / 2
    tilt = max(-lim, min(lim, tilt))
    out = {"format": "1x1", "size": [S, S], "from": src_fmt, "scale": scale, "tilt_px": round(tilt, 1),
           "eyes_src": eyes[src_fmt], "eyes_1x1": eyes["1x1"],
           "note": "tilt_px: przesunięcie w dół w pikselach kwadratu; make_square przelicza je na piksele źródła każdego klipu"}
    vsplib.save_json(os.path.join(job["_dir"], "resolve", "reformat.json"), out)
    print(json.dumps(out))


def main():
    layer = sys.argv[1]
    ap = argparse.ArgumentParser(prog="vsp " + layer, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    if layer in ("assemble", "reformat"):
        if layer == "assemble":
            ap.add_argument("--format")
            a = ap.parse_args(sys.argv[2:])
            cmd_assemble(vsplib.load_job(a.job), a)
        else:
            ap.add_argument("cmd", choices=["plan"])
            a = ap.parse_args(sys.argv[2:])
            cmd_reformat(vsplib.load_job(a.job), a)
        return
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("propose")
    s.add_argument("--add")
    s.add_argument("--auto", action="store_true")
    s.add_argument("--music")
    s.add_argument("--music-track", type=int, help="audio track of the music when the timeline has its own (default: config MUZYKA)")
    s.add_argument("--clear", action="store_true")
    s.add_argument("--format", choices=["9x16", "16x9", "1x1", "4x3"])
    s = sub.add_parser("import")
    s.add_argument("file")
    for c in ("build", "render", "drt", "check", "costs", "beats"):
        s = sub.add_parser(c)
        s.add_argument("--format", choices=["9x16", "16x9", "1x1", "4x3"])
        s.add_argument("--force", action="store_true")
        s.add_argument("--unconfirmed", action="store_true", help="tylko do testów silnika, nie dla joba")
    s = sub.add_parser("attach")
    s.add_argument("id")
    s.add_argument("file")
    sub.add_parser("previews")
    a = ap.parse_args(sys.argv[2:])
    job = vsplib.load_job(a.job)
    if a.cmd == "propose":
        f = {"graphics": propose_graphics, "zooms": propose_zooms, "sound": propose_sound, "ai": propose_ai}[layer]
        if layer in ("graphics", "ai") and not a.add:
            raise SystemExit("vsp %s JOB propose --add PLIK.json" % layer)
        return f(job, a)
    if a.cmd == "import":
        return cmd_import(job, layer, a)
    if a.cmd == "check":
        return cmd_check(job, layer, a)
    if a.cmd == "attach":
        return cmd_attach(job, layer, a)
    if a.cmd == "previews":
        return cmd_previews(job, layer, a)
    table = {("graphics", "build"): cmd_build_graphics, ("graphics", "render"): cmd_render_graphics,
             ("zooms", "drt"): cmd_drt, ("ai", "costs"): cmd_costs, ("sound", "beats"): cmd_beats}
    f = table.get((layer, a.cmd))
    if not f:
        raise SystemExit("vsp %s nie ma polecenia %s" % (layer, a.cmd))
    f(job, a)


if __name__ == "__main__":
    main()
