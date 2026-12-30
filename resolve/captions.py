"""Executed INSIDE DaVinci Resolve through the MCP tool run_script_unsafe:

    exec(open("<repo>/resolve/captions.py").read())
    result = place_captions(resolve, "<job_dir>/job.json"[, "1x1"])

Puts the caption layer (captions/render[-1x1].json, ProRes 4444 with alpha per piece) on the layers timeline
(resolve.layers_timeline, a DRT copy of the cut with the zooms; else resolve.cut_timeline, the one confirmed in
readback; "1x1": the Ads copy): imports the movs into <job bin>/Warstwy/Napisy
(OG6, only what is missing), makes sure the captions track exists (config.json -> resolve_tracks: NAPISY, and the
gradient under them, CIEŃ NAPISÓW, one track lower), removes from those tracks only the clips that came from that
bin (an older version of the layer) and appends every piece at its record frame. Nothing else on the timeline changes. Writes <job_dir>/resolve/captions_result[-1x1].json; then on the
Mac: `vsp captions JOB check`.
"""
import json
import os

def _vsp_root():
    """The repository folder. exec() inside Resolve has no __file__, so `vsp` keeps its path in ~/.vsp/root."""
    p = os.path.expanduser("~/.vsp/root")
    return open(p, encoding="utf-8").read().strip() if os.path.exists(p) else os.path.expanduser("~/VSPackage")


VSP_ROOT = _vsp_root()


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _folder(mp, path):
    f = mp.GetRootFolder()
    for part in [x for x in path.split("/") if x]:   # job bin "" = Master
        f = next((s for s in (f.GetSubFolderList() or []) if s.GetName() == part), None)
        if f is None:
            raise RuntimeError("No bin %s (resolve/bins.py)" % path)
    return f


def place_captions(resolve, job_json, fmt=None):
    job = _load(job_json)
    jdir = os.path.dirname(job_json)
    suf = "-" + fmt if fmt else ""
    r = _load(os.path.join(jdir, "captions", "render%s.json" % suf))
    cfg = _load(os.path.join(VSP_ROOT, "config.json"))
    project = resolve.GetProjectManager().GetCurrentProject()
    want = job["resolve"].get("project")
    if want and project.GetName() != want:
        raise RuntimeError("Open project is %r, the job expects %r" % (project.GetName(), want))
    cut = job["resolve"].get("cut_timeline") or r["timeline"]
    if cut != r["timeline"]:
        raise RuntimeError("Captions were built on %r, the job's timeline is %r: vsp captions JOB cues again" % (r["timeline"], cut))
    # increment 5: the layers go on the timeline with the zooms (a DRT copy of the cut, same frames); Ads 1:1: its copy
    sq = os.path.join(jdir, "resolve", "square_result.json")
    if fmt:
        name = job["resolve"].get("square_timeline") or _load(sq)["timeline"]
    else:
        name = job["resolve"].get("layers_timeline") or cut
    tl = next((project.GetTimelineByIndex(i) for i in range(1, project.GetTimelineCount() + 1)
               if project.GetTimelineByIndex(i).GetName() == name), None)
    if not tl:
        raise RuntimeError("No timeline %r" % name)
    fps = float(tl.GetSetting("timelineFrameRate") or project.GetSetting("timelineFrameRate"))
    if abs(fps - float(r["fps"])) > 0.01:
        raise RuntimeError("Timeline runs at %s fps, the layer at %s" % (fps, r["fps"]))
    project.SetCurrentTimeline(tl)
    mp = project.GetMediaPool()
    bin_path = ("%s/Warstwy/Napisy" % job["resolve"]["bin"]).lstrip("/")
    cap_bin = _folder(mp, bin_path)

    tracks = cfg["resolve_tracks"]["video"]
    idx = int(next(k for k, v in tracks.items() if v == "NAPISY"))
    sidx = int(next(k for k, v in tracks.items() if v.startswith("CIEŃ")))
    shade = any(p.get("shade_file") for p in r["pieces"])

    def track_for(label, default):
        """The track named label; else the config's track when it is free (default name); else a new track on
        top (the user's own tracks there stay untouched)."""
        n = tl.GetTrackCount("video")
        for t in range(1, n + 1):
            if (tl.GetTrackName("video", t) or "") == label:
                return t
        while tl.GetTrackCount("video") < default:
            if not tl.AddTrack("video"):
                raise RuntimeError("AddTrack video failed")
        cur = tl.GetTrackName("video", default) or ""
        if not cur or cur.startswith("Video"):
            tl.SetTrackName("video", default, label)
            return default
        if not tl.AddTrack("video"):
            raise RuntimeError("AddTrack video failed")
        t = tl.GetTrackCount("video")
        tl.SetTrackName("video", t, label)
        return t
    # the shade goes first: a new captions track then lands above it
    sidx = track_for(tracks[str(sidx)], sidx) if shade else None
    idx = track_for("NAPISY", idx)

    # import the pieces (captions and their gradient) that are not in the bin yet (file name = cache key)
    have = {c.GetName(): c for c in (cap_bin.GetClipList() or [])}
    files = [os.path.join(jdir, p["file"]) for p in r["pieces"]] + \
            [os.path.join(jdir, p["shade_file"]) for p in r["pieces"] if p.get("shade_file")]
    todo = [f for f in files if os.path.basename(f) not in have]
    if todo:
        mp.SetCurrentFolder(cap_bin)
        for c in mp.ImportMedia(todo) or []:
            have[c.GetName()] = c
    missing = [os.path.basename(f) for f in files if os.path.basename(f) not in have]
    if missing:
        raise RuntimeError("ImportMedia did not bring: %s" % ", ".join(missing))

    # remove the old layer: only clips on the two tracks whose media sits in Warstwy/Napisy of this job
    ours = {c.GetMediaId() for c in (cap_bin.GetClipList() or [])}
    removed = 0
    # when the user has put their
    # own clips on the captions track (graphics instead of captions) or cut the clips, nothing is deleted or appended;
    # the media of the old caption versions are swapped in place (MediaPoolItem.ReplaceClip) for the new piece files,
    # so every cut and every clip of theirs stays where it is.
    if idx and any(not (it.GetMediaPoolItem() and it.GetMediaPoolItem().GetMediaId() in ours)
                   for it in (tl.GetItemListInTrack("video", idx) or [])):
        start = tl.GetStartFrame()
        plan = {os.path.basename(p["file"]) for p in r["pieces"]}
        swap = {}
        for it in tl.GetItemListInTrack("video", idx) or []:
            m = it.GetMediaPoolItem()
            if not m or m.GetMediaId() not in ours or m.GetName() in plan:
                continue
            pc = [p for p in r["pieces"] if p["rec_in"] <= it.GetStart() - start < p["rec_in"] + p["frames"]]
            if pc:
                swap.setdefault(m.GetMediaId(), (m, pc[0]))
        for m, p in swap.values():
            if not m.ReplaceClip(os.path.join(jdir, p["file"])):
                raise RuntimeError("ReplaceClip failed for %s" % p["piece"])
        out = []
        for it in tl.GetItemListInTrack("video", idx) or []:
            mpi = it.GetMediaPoolItem()
            out.append({"clip": mpi.GetName() if mpi else it.GetName(), "rec_in": it.GetStart() - start,
                        "rec_out": it.GetEnd() - start, "src_in": it.GetSourceStartFrame(), "src_out": it.GetSourceEndFrame()})
        res = {"timeline": name, "project": project.GetName(), "track": idx, "track_name": tl.GetTrackName("video", idx),
               "bin": bin_path, "imported": len(todo), "removed": 0, "appended": 0, "swapped": len(swap), "items": out,
               "shade_track": sidx, "shade_items": []}
        with open(os.path.join(jdir, "resolve", "captions_result%s.json" % suf), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        return {k: res[k] for k in ("timeline", "track", "imported", "removed", "appended", "swapped")}
    for t in [x for x in (idx, sidx) if x]:
        items = tl.GetItemListInTrack("video", t) or []
        old = [it for it in items if it.GetMediaPoolItem() and it.GetMediaPoolItem().GetMediaId() in ours]
        if len(items) - len(old):
            raise RuntimeError("Track V%d has %d clips that are not this job's captions: move them first" % (t, len(items) - len(old)))
        if old:
            tl.DeleteClips(old, False)
            removed += len(old)

    start = tl.GetStartFrame()
    infos = []
    for p in r["pieces"]:
        infos.append({"mediaPoolItem": have[os.path.basename(p["file"])], "startFrame": 0, "endFrame": p["frames"],
                      "recordFrame": start + p["rec_in"], "trackIndex": idx, "mediaType": 1})
        if p.get("shade_file"):
            infos.append({"mediaPoolItem": have[os.path.basename(p["shade_file"])], "startFrame": 0, "endFrame": p["frames"],
                          "recordFrame": start + p["rec_in"], "trackIndex": sidx, "mediaType": 1})
    placed = mp.AppendToTimeline(infos) or []

    def listing(t):
        out = []
        for it in tl.GetItemListInTrack("video", t) or []:
            mpi = it.GetMediaPoolItem()
            out.append({"clip": mpi.GetName() if mpi else it.GetName(), "rec_in": it.GetStart() - start,
                        "rec_out": it.GetEnd() - start, "src_in": it.GetSourceStartFrame(), "src_out": it.GetSourceEndFrame()})
        return out
    items, shade_items, old = listing(idx), (listing(sidx) if sidx else []), [None] * removed
    res = {"timeline": name, "project": project.GetName(), "track": idx, "track_name": tl.GetTrackName("video", idx),
           "bin": bin_path, "imported": len(todo), "removed": len(old), "appended": len(placed), "items": items,
           "shade_track": sidx, "shade_items": shade_items}
    with open(os.path.join(jdir, "resolve", "captions_result%s.json" % suf), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    return {k: res[k] for k in ("timeline", "track", "imported", "removed", "appended")}
