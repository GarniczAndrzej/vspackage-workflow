"""Executed INSIDE DaVinci Resolve through the MCP tool run_script_unsafe (increment 5: the layers):

    exec(open("<repo>/resolve/layers.py").read())
    result = export_base(resolve, "<job_dir>/job.json"[, "1x1"])     the layers timeline -> zooms/base.drt
    result = import_zooms(resolve, "<job_dir>/job.json"[, "1x1"])    zooms DRT -> new timeline in <job>/Timeline
    result = place_layer(resolve, "<job_dir>/job.json", "graphics"|"ai"|"sound"[, "1x1"])
    result = make_square(resolve, "<job_dir>/job.json")              Ads: 1:1 copy of the layers timeline
    result = dump_layers(resolve, "<job_dir>/job.json"[, "1x1"])     learn: the layers timeline as the user left it

The timeline of the layers is job.json -> resolve.layers_timeline (set by `vsp zooms JOB check` after the zooms
DRT is imported), else resolve.cut_timeline. Format "1x1": resolve.square_timeline (or resolve/square_result.json).
Every function writes <job_dir>/resolve/<what>_result[-1x1].json; then on the Mac `vsp LAYER JOB check`.
Only clips from the job's own bins are ever removed from the layer tracks; nothing else on the timeline changes.
Volume is never touched (OG2).
"""
import json
import os
import sys

def _vsp_root():
    """The repository folder. exec() inside Resolve has no __file__, so `vsp` keeps its path in ~/.vsp/root."""
    p = os.path.expanduser("~/.vsp/root")
    return open(p, encoding="utf-8").read().strip() if os.path.exists(p) else os.path.expanduser("~/VSPackage")


VSP_ROOT = _vsp_root()
if os.path.join(VSP_ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(VSP_ROOT, "scripts"))


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _sfx(fmt):
    return "-" + fmt if fmt else ""


def _folder(mp, path):
    f = mp.GetRootFolder()
    for part in [x for x in path.split("/") if x]:   # job bin "" = Master
        f = next((s for s in (f.GetSubFolderList() or []) if s.GetName() == part), None)
        if f is None:
            raise RuntimeError("No bin %s (resolve/bins.py)" % path)
    return f


def _timeline(project, name):
    for i in range(1, project.GetTimelineCount() + 1):
        t = project.GetTimelineByIndex(i)
        if t.GetName() == name:
            return t
    raise RuntimeError("No timeline %r" % name)


def _ctx(resolve, job_json, fmt=None):
    job = _load(job_json)
    jdir = os.path.dirname(job_json)
    cfg = _load(os.path.join(VSP_ROOT, "config.json"))
    project = resolve.GetProjectManager().GetCurrentProject()
    want = job["resolve"].get("project")
    if want and project.GetName() != want:
        raise RuntimeError("Open project is %r, the job expects %r" % (project.GetName(), want))
    if fmt:
        sq = os.path.join(jdir, "resolve", "square_result.json")
        name = job["resolve"].get("square_timeline") or (_load(sq)["timeline"] if os.path.exists(sq) else None)
        if not name:
            raise RuntimeError("No 1:1 timeline yet: make_square first")
    else:
        name = job["resolve"].get("layers_timeline") or job["resolve"].get("cut_timeline")
    tl = _timeline(project, name)
    project.SetCurrentTimeline(tl)
    return job, jdir, cfg, project, tl


def _ensure_tracks(tl, cfg):
    """Video tracks up to the highest in config.json resolve_tracks, audio likewise (stereo); names only on
    tracks that still have Resolve's default name."""
    for kind, sub in (("video", None), ("audio", "stereo")):
        names = cfg["resolve_tracks"][kind]
        top = max(int(k) for k in names)
        while tl.GetTrackCount(kind) < top:
            ok = tl.AddTrack(kind, sub) if sub else tl.AddTrack(kind)
            if not ok:
                raise RuntimeError("AddTrack %s failed" % kind)
        for k, label in names.items():
            cur = tl.GetTrackName(kind, int(k)) or ""
            if not cur or cur.startswith(("Video", "Audio")):
                tl.SetTrackName(kind, int(k), label)


def _track(cfg, kind, label):
    return int(next(k for k, v in cfg["resolve_tracks"][kind].items() if v == label))


def _track_in(tl, cfg, kind, label):
    """The track named label on this timeline, else its index from config.json. The user's own footage can stand on
    V2-V4: the layers then sit on tracks named for them above it."""
    for t in range(1, tl.GetTrackCount(kind) + 1):
        if (tl.GetTrackName(kind, t) or "") == label:
            return t
    return _track(cfg, kind, label)


def _listing(tl, kind, t, start):
    out = []
    for it in tl.GetItemListInTrack(kind, t) or []:
        mpi = it.GetMediaPoolItem()
        out.append({"clip": mpi.GetName() if mpi else it.GetName(), "rec_in": it.GetStart() - start,
                    "rec_out": it.GetEnd() - start, "src_in": it.GetSourceStartFrame(), "src_out": it.GetSourceEndFrame(),
                    "track": t, "track_name": tl.GetTrackName(kind, t)})
    return out


def _import(mp, bin_, files):
    have = {c.GetName(): c for c in (bin_.GetClipList() or [])}
    todo = [f for f in files if os.path.basename(f) not in have]
    if todo:
        mp.SetCurrentFolder(bin_)
        for c in mp.ImportMedia(todo) or []:
            have[c.GetName()] = c
    missing = [os.path.basename(f) for f in files if os.path.basename(f) not in have]
    if missing:
        raise RuntimeError("ImportMedia did not bring: %s" % ", ".join(missing))
    return have, len(todo)


def _clear_ours(tl, kind, tracks, bins):
    """Remove from `tracks` only the clips whose media sits in one of `bins` (an older version of the layer)."""
    ours = set()
    for b in bins:
        ours |= {c.GetMediaId() for c in (b.GetClipList() or [])}
    removed = 0
    for t in tracks:
        items = tl.GetItemListInTrack(kind, t) or []
        old = [it for it in items if it.GetMediaPoolItem() and it.GetMediaPoolItem().GetMediaId() in ours]
        if len(items) - len(old):
            raise RuntimeError("Track %s%d has %d clips that are not this job's layer: move them first" % (kind[0].upper(), t, len(items) - len(old)))
        if old:
            tl.DeleteClips(old, False)
            removed += len(old)
    return removed


# ---------- zooms ----------

def export_base(resolve, job_json, fmt=None):
    job, jdir, cfg, project, tl = _ctx(resolve, job_json, fmt)
    _ensure_tracks(tl, cfg)
    d = os.path.join(jdir, "zooms")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "base%s.drt" % _sfx(fmt))
    if os.path.exists(path):
        os.remove(path)
    if not tl.Export(path, resolve.EXPORT_DRT):
        raise RuntimeError("Export DRT failed")
    meta = {"timeline": tl.GetName(), "start_frame": tl.GetStartFrame(), "frames": tl.GetEndFrame() - tl.GetStartFrame(),
            "v1_items": len(tl.GetItemListInTrack("video", 1) or []), "format": fmt or "main"}
    _save(os.path.join(d, "base%s.json" % _sfx(fmt)), meta)
    return meta


def _read_zooms(resolve, tl, ti, chk):
    """The adjustment clips on video track ti with their dynamic zoom, decoded from a DRT export of tl (the API
    does not expose adjustment clips' settings). The export is removed afterwards (OG5)."""
    import vsplib
    import zipfile
    import re
    start = tl.GetStartFrame()
    tl.Export(chk, resolve.EXPORT_DRT)
    z = zipfile.ZipFile(chk)
    seq = [n for n in z.namelist() if n.startswith("SeqContainer/") and n.endswith(".xml")][0]
    raw = z.read(seq).decode("utf-8")
    z.close()
    os.remove(chk)
    items = []
    for _, _, b in vsplib.drt_blocks(raw, "VideoTrackVec", ti):
        s = int(re.search(r"<Start>(-?\d+)", b).group(1))
        du = int(re.search(r"<Duration>(-?\d+)", b).group(1))
        m = re.search(r"<EffectFiltersBA>([0-9a-f]+)</EffectFiltersBA>", b)
        try:
            dz = vsplib.dz_decode(m.group(1)) if m else None
        except Exception:   # the user's presets (Transform, CameraShake): no dynamic zoom to read
            dz = None
        import hashlib
        items.append({"rec_in": s - start, "rec_out": s - start + du, "dz": dz,
                      "fx": hashlib.md5((m.group(1) if m else "").encode()).hexdigest()[:12],
                      "name": (re.search(r"<Name>([^<]*)</Name>", b) or [None, ""])[1]})
    return items


def import_zooms(resolve, job_json, fmt=None):
    import vsplib
    job, jdir, cfg, project, base_tl = _ctx(resolve, job_json, fmt)
    d = os.path.join(jdir, "zooms")
    info = _load(os.path.join(d, "drt%s.json" % _sfx(fmt)))
    base = _load(os.path.join(d, "base%s.json" % _sfx(fmt)))
    mp = project.GetMediaPool()
    mp.SetCurrentFolder(_folder(mp, "%s/Timeline" % job["resolve"]["bin"]))
    tl, dropped, _ = vsplib.import_timeline(mp, info["file"])  # no "OSOBA N import K" leftovers
    if not tl:
        raise RuntimeError("ImportTimelineFromFile failed: %s" % info["file"])
    if tl.GetName() != info["timeline"]:
        tl.SetName(info["timeline"])
    project.SetCurrentTimeline(tl)
    ti = _track(cfg, "video", "ZBLIŻENIA")
    start = tl.GetStartFrame()
    # read the zooms back from Resolve itself: export the new timeline and decode every adjustment clip
    items = _read_zooms(resolve, tl, ti, os.path.join(d, "check%s.drt" % _sfx(fmt)))
    api = [(it.GetStart() - start, it.GetEnd() - start) for it in tl.GetItemListInTrack("video", ti) or []]
    res = {"timeline": tl.GetName(), "base": base["timeline"], "track": ti, "items": items, "api_items": api,
           "v1_items": len(tl.GetItemListInTrack("video", 1) or []), "v1_base": base.get("v1_items"),
           "frames": tl.GetEndFrame() - start, "base_frames": base.get("frames"), "multicam_copies_removed": dropped}
    _save(os.path.join(jdir, "resolve", "zooms_result%s.json" % _sfx(fmt)), res)
    return {k: res[k] for k in ("timeline", "track", "v1_items", "frames")} | {"zooms": len(items)}


# ---------- graphics, stocks, sound ----------

def _fill_zoom(tl_w, tl_h, w, h):
    """Zoom that turns Resolve's default fit into a fill of the frame (no black bars)."""
    if not w or not h:
        return 1.0
    fit = min(tl_w / float(w), tl_h / float(h))
    fill = max(tl_w / float(w), tl_h / float(h))
    return round(fill / fit, 4)


def stock_source_frames(want, src_fps, tl_fps):
    """Source frames of a stock at another frame rate: Resolve makes the clip floor(n * tl/src) frames long
    (measured: 25 -> 30 fps, 100 -> 120, 104 -> 124, 106 -> 127), so some lengths cannot be reached.
    The longest n whose clip is not longer than `want`; vsp_layers.stock_len gives the same length for `check`."""
    import math
    r = float(tl_fps) / float(src_fps)
    n = max(1, int(want / r))
    while math.floor((n + 1) * r + 1e-9) <= want:
        n += 1
    while n > 1 and math.floor(n * r + 1e-9) > want:
        n -= 1
    return n


def place_layer(resolve, job_json, layer, fmt=None):
    job, jdir, cfg, project, tl = _ctx(resolve, job_json, fmt)
    _ensure_tracks(tl, cfg)
    mp = project.GetMediaPool()
    jbin = job["resolve"]["bin"]
    start = tl.GetStartFrame()
    fps = float(tl.GetSetting("timelineFrameRate") or project.GetSetting("timelineFrameRate"))
    infos, kinds = [], {}
    if layer == "graphics":
        r = _load(os.path.join(jdir, "graphics", "render%s.json" % _sfx(fmt)))
        if abs(fps - float(r["fps"])) > 0.01:
            raise RuntimeError("Timeline runs at %s fps, the layer at %s" % (fps, r["fps"]))
        b = _folder(mp, jbin + "/Warstwy/Animacje")
        have, imported = _import(mp, b, [os.path.join(jdir, p["file"]) for p in r["pieces"]])
        # pieces with a blend mode (e.g. a flash, screen) sit on PRZEJŚCIA with that Composite Mode; older renders: all on ANIMACJE
        ts = sorted({_track_in(tl, cfg, "video", p.get("track") or "ANIMACJE") for p in r["pieces"]} | {_track_in(tl, cfg, "video", "ANIMACJE")})
        removed = _clear_ours(tl, "video", ts, [b])
        for p in r["pieces"]:
            infos.append({"mediaPoolItem": have[os.path.basename(p["file"])], "startFrame": 0, "endFrame": p["frames"],
                          "recordFrame": start + p["rec_in"], "trackIndex": _track_in(tl, cfg, "video", p.get("track") or "ANIMACJE"),
                          "mediaType": 1, "_blend": p.get("blend")})
        tracks = [("video", t) for t in ts]
    elif layer == "ai":
        plan = _load(os.path.join(jdir, "ai", "plan.json"))
        items = [i for i in plan["items"] if not i.get("off")]
        nofile = [i["id"] for i in items if not i.get("file")]
        if nofile:
            raise RuntimeError("Stocks without a downloaded file: %s (vsp ai JOB attach)" % ", ".join(nofile))
        b = _folder(mp, jbin + "/Warstwy/Stocki")
        have, imported = _import(mp, b, [i["file"] for i in items])
        t = _track_in(tl, cfg, "video", "STOCKI")
        removed = _clear_ours(tl, "video", [t], [b])
        W = int(tl.GetSetting("timelineResolutionWidth") or project.GetSetting("timelineResolutionWidth"))
        H = int(tl.GetSetting("timelineResolutionHeight") or project.GetSetting("timelineResolutionHeight"))
        for i in items:
            m = i.get("media") or {}
            sfps = float(m.get("fps") or fps)
            f0, f1 = int(round(i["start"] * fps)), int(round(i["end"] * fps))
            n = stock_source_frames(f1 - f0, sfps, fps)
            infos.append({"mediaPoolItem": have[os.path.basename(i["file"])], "startFrame": 0, "endFrame": n,
                          "recordFrame": start + f0, "trackIndex": t, "mediaType": 1, "_zoom": _fill_zoom(W, H, m.get("width"), m.get("height"))})
        tracks = [("video", t)]
    elif layer == "sound":
        plan = _load(os.path.join(jdir, "sound", "plan.json"))
        bs, bm = _folder(mp, jbin + "/Audio/SFX"), _folder(mp, jbin + "/Audio/Muzyka")
        items = [i for i in plan["items"] if not i.get("off")]
        music = plan.get("music") or {}
        pick = next((c for c in music.get("candidates") or [] if c["id"] == music.get("pick")), None)
        if any(i["kind"] == "music" for i in items) and not (pick and pick.get("file")):
            raise RuntimeError("Music pick %s has no downloaded file (vsp sound JOB attach)" % music.get("pick"))
        hs, n1 = _import(mp, bs, sorted({i["file"] for i in items if i["kind"] == "sfx"}))
        hm, n2 = _import(mp, bm, [pick["file"]] if pick and any(i["kind"] == "music" for i in items) else [])
        imported = n1 + n2
        sfx_t = sorted(int(k) for k, v in cfg["resolve_tracks"]["audio"].items() if v.startswith("SFX"))
        mus_t = _track_in(tl, cfg, "audio", "MUZYKA")
        used = sorted({i["track"] for i in items} | ({mus_t} if not any(i["kind"] == "music" for i in items) else set()))
        removed = _clear_ours(tl, "audio", used, [bs, bm])   # only the tracks of this plan (the user's own layout may differ)
        for i in items:
            f0, f1 = int(round(i["start"] * fps)), int(round(i["end"] * fps))
            src = hm[os.path.basename(pick["file"])] if i["kind"] == "music" else hs[os.path.basename(i["file"])]
            # source frames count at the audio clip's own frame rate (a WAV can report 30 fps: 140 frames played 4.6 s of 5.6)
            try:
                sfps = float(src.GetClipProperty("FPS") or fps) or fps
            except (TypeError, ValueError):
                sfps = fps
            o = int(round(float(i.get("offset") or 0) * sfps)) if i["kind"] == "music" else 0   # vsp sound beats: the track from its drop
            n = f1 - f0 if abs(sfps - fps) < 0.01 else stock_source_frames(f1 - f0, sfps, fps)
            infos.append({"mediaPoolItem": src, "startFrame": o, "endFrame": o + n, "recordFrame": start + f0,
                          "trackIndex": i["track"], "mediaType": 2})
        tracks = [("audio", t) for t in used]
    else:
        raise RuntimeError("Unknown layer %r" % layer)
    clean = [{k: v for k, v in x.items() if not k.startswith("_")} for x in infos]
    placed = mp.AppendToTimeline(clean) or []
    for x, it in zip(infos, placed):
        if "_zoom" in x and it:
            it.SetProperty("ZoomX", x["_zoom"])
            it.SetProperty("ZoomY", x["_zoom"])
        if x.get("_blend") and it:
            mode = getattr(resolve, "COMPOSITE_" + x["_blend"].upper(), None)
            if mode is None or not it.SetProperty("CompositeMode", mode):
                raise RuntimeError("Composite Mode %r not set on %s" % (x["_blend"], it.GetName()))
    out = []
    for kind, t in tracks:
        out += _listing(tl, kind, t, start)
    res = {"timeline": tl.GetName(), "project": project.GetName(), "layer": layer, "format": fmt or "main",
           "imported": imported, "removed": removed, "appended": len(placed), "items": out}
    _save(os.path.join(jdir, "resolve", "%s_result%s.json" % (layer, _sfx(fmt))), res)
    return {k: res[k] for k in ("timeline", "layer", "imported", "removed", "appended")}


# ---------- learn: the layers timeline as the user left it ----------

def dump_layers(resolve, job_json, fmt=None):
    """Every track of the layers timeline (resolve.layers_timeline, or the 1:1 copy) with its clips, and the zoom
    adjustments decoded from a DRT export -> resolve/layers_dump[_1x1].json. vsp learn compares it with what the
    system placed (resolve/<layer>_result.json) to find the user's manual changes in Resolve."""
    job, jdir, cfg, project, tl = _ctx(resolve, job_json, fmt)
    start = tl.GetStartFrame()
    tracks = {}
    for kind in ("video", "audio"):
        for t in range(1, tl.GetTrackCount(kind) + 1):
            items = _listing(tl, kind, t, start)
            for x, it in zip(items, tl.GetItemListInTrack(kind, t) or []):
                x["enabled"] = it.GetClipEnabled()
                if kind == "video":
                    x["zoom"] = it.GetProperty("ZoomX")
                    x["pan"], x["tilt"] = it.GetProperty("Pan"), it.GetProperty("Tilt")
            tracks["%s%d" % (kind[0].upper(), t)] = {"name": tl.GetTrackName(kind, t), "items": items}
    ti = _track(cfg, "video", "ZBLIŻENIA")
    zooms = _read_zooms(resolve, tl, ti, os.path.join(jdir, "zooms", "learn%s.drt" % _sfx(fmt))) if tl.GetTrackCount("video") >= ti else []
    res = {"timeline": tl.GetName(), "project": project.GetName(), "read_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
           "fps": float(tl.GetSetting("timelineFrameRate") or project.GetSetting("timelineFrameRate")),
           "frames": tl.GetEndFrame() - start, "tracks": tracks, "zooms": zooms}
    _save(os.path.join(jdir, "resolve", "layers_dump%s.json" % _sfx(fmt)), res)
    return {"timeline": res["timeline"], "tracks": {k: len(v["items"]) for k, v in tracks.items() if v["items"]}, "zooms": len(zooms)}


# ---------- Ads 1:1 ----------

def make_square(resolve, job_json):
    """A copy of the layers timeline in 1080x1080: the camera fills the square by width (scaleToCrop) and is
    tilted so the eyes sit where the design system wants them (resolve/reformat.json from `vsp reformat JOB plan`).
    The layer tracks of the copy are emptied (zooms, stocks, graphics, captions come again for 1:1); audio stays."""
    job, jdir, cfg, project, tl = _ctx(resolve, job_json)
    rf = _load(os.path.join(jdir, "resolve", "reformat.json"))
    name = tl.GetName() + " 1x1"
    mp = project.GetMediaPool()
    mp.SetCurrentFolder(_folder(mp, "%s/Timeline" % job["resolve"]["bin"]))
    for i in range(1, project.GetTimelineCount() + 1):
        if project.GetTimelineByIndex(i).GetName() == name:
            raise RuntimeError("Timeline %r exists: the user decides what happens to it" % name)
    sq = tl.DuplicateTimeline(name)
    if not sq:
        raise RuntimeError("DuplicateTimeline failed")
    S = rf["size"]
    ok = sq.SetSetting("useCustomSettings", "1")
    ok = sq.SetSetting("timelineResolutionWidth", str(S[0])) and ok
    ok = sq.SetSetting("timelineResolutionHeight", str(S[1])) and ok
    ok = sq.SetSetting("timelineInputResMismatchBehavior", "scaleToCrop") and ok
    project.SetCurrentTimeline(sq)
    start = sq.GetStartFrame()
    emptied = 0
    for t in range(2, sq.GetTrackCount("video") + 1):
        items = sq.GetItemListInTrack("video", t) or []
        if items:
            sq.DeleteClips(items, False)
            emptied += len(items)
    tilted, tilts = 0, []
    for it in sq.GetItemListInTrack("video", 1) or []:
        # Tilt is in pixels of the source (measured: 720x1280 clip in 1080x1080 moved 1.5x too far with
        # timeline pixels), so the move in the square is divided by the clip's scale (scaleToCrop: fill)
        mpi = it.GetMediaPoolItem()
        res = (mpi.GetClipProperty("Resolution") if mpi else "") or ""
        try:
            sw, sh = [int(x) for x in res.lower().split("x")]
        except ValueError:
            sw, sh = S[0], S[1]
        scale = max(S[0] / float(sw), S[1] / float(sh))
        t = round(-float(rf["tilt_px"]) / scale, 2)
        if it.SetProperty("Tilt", t):
            tilted += 1
            tilts.append(t)
    res = {"timeline": sq.GetName(), "from": tl.GetName(), "settings_ok": bool(ok),
           "width": sq.GetSetting("timelineResolutionWidth"), "height": sq.GetSetting("timelineResolutionHeight"),
           "mismatch": sq.GetSetting("timelineInputResMismatchBehavior"), "emptied": emptied, "tilted": tilted,
           "tilt": sorted(set(tilts)), "v1": _listing(sq, "video", 1, start), "frames": sq.GetEndFrame() - start}
    _save(os.path.join(jdir, "resolve", "square_result.json"), res)
    return {k: res[k] for k in ("timeline", "settings_ok", "width", "height", "mismatch", "emptied", "tilted", "frames")}
