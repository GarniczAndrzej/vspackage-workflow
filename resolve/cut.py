"""Executed INSIDE DaVinci Resolve through the MCP tool run_script_unsafe:

    exec(open("<repo>/resolve/cut.py").read())
    result = build_cut(resolve, "<job_dir>/job.json")          # timeline from cut/cut_plan.json
    result = smart_switch(resolve, "<job_dir>/job.json")       # episode only: SmartSwitch (audio) + marker

build_cut creates the timeline "<job> cut vN" in <job bin>/Timeline (OG6), appends every segment of the plan
from the clip in <job bin>/Źródła with its source frames, at its record frame, and writes what Resolve really
placed to <job_dir>/resolve/cut_result.json (then `vsp cut JOB check`). It never touches another timeline and
refuses to overwrite an existing one.
"""
import json
import os


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _folder(mp, path):
    f = mp.GetRootFolder()
    for part in [x for x in path.split("/") if x]:   # job bin "" = Master
        f = next((s for s in (f.GetSubFolderList() or []) if s.GetName() == part), None)
        if f is None:
            raise RuntimeError("No bin %s" % path)
    return f


def _fill_frame(project, tl):
    """Horizontal webcams on a vertical timeline: zoom every V1 clip until it fills the frame (centre crop)."""
    tw = float(tl.GetSetting("timelineResolutionWidth"))
    th = float(tl.GetSetting("timelineResolutionHeight"))
    for it in tl.GetItemListInTrack("video", 1) or []:
        mpi = it.GetMediaPoolItem()
        res = (mpi.GetClipProperty("Resolution") or "").split("x") if mpi else []
        if len(res) != 2:
            continue
        cw, ch = float(res[0]), float(res[1])
        fit = min(tw / cw, th / ch)            # Resolve's default: scale to fit
        zoom = max(tw / cw, th / ch) / fit     # what it takes to fill
        it.SetProperty("ZoomX", zoom)
        it.SetProperty("ZoomY", zoom)


def _items(tl, start, kind="video"):
    out = []
    for it in tl.GetItemListInTrack(kind, 1) or []:
        mpi = it.GetMediaPoolItem()
        out.append({"rec_in": it.GetStart() - start, "rec_out": it.GetEnd() - start,
                    "src_in": it.GetSourceStartFrame(), "src_out": it.GetSourceEndFrame(),
                    "clip": mpi.GetName() if mpi else it.GetName(), "media_id": mpi.GetMediaId() if mpi else None})
    return out


def _timeline(project, name):
    for i in range(1, project.GetTimelineCount() + 1):
        tl = project.GetTimelineByIndex(i)
        if tl.GetName() == name:
            return tl
    return None


class _NfcDict(dict):
    """Clips by name, looked up in NFC whatever form the key comes in."""
    def __getitem__(self, k):
        import unicodedata
        return dict.__getitem__(self, unicodedata.normalize("NFC", k))

    def __contains__(self, k):
        import unicodedata
        return dict.__contains__(self, unicodedata.normalize("NFC", k))


def build_cut(resolve, job_json):
    job = _load(job_json)
    jdir = os.path.dirname(job_json)
    plan = _load(os.path.join(jdir, "cut", "cut_plan.json"))
    project = resolve.GetProjectManager().GetCurrentProject()
    want = job["resolve"].get("project")
    if want and project.GetName() != want:
        raise RuntimeError("Open project is %r, the job expects %r" % (project.GetName(), want))
    into = _timeline(project, plan["timeline"]) if plan.get("into") else None
    if plan.get("into"):   # an existing empty timeline with its own settings (vsp cut plan --into)
        if not into:
            raise RuntimeError("No timeline %r" % plan["timeline"])
        if any(into.GetItemListInTrack(k, t) for k in ("video", "audio") for t in range(1, into.GetTrackCount(k) + 1)):
            raise RuntimeError("Timeline %r is not empty: the cut goes only into an empty one" % plan["timeline"])
    fps = float((into or project).GetSetting("timelineFrameRate"))
    if abs(fps - float(plan["timeline_fps"])) > 0.01:
        raise RuntimeError("%s runs at %s fps, the plan at %s fps: vsp job set JOB fps %s and plan again"
                           % ("Timeline" if into else "Project", fps, plan["timeline_fps"], fps))
    if not into and _timeline(project, plan["timeline"]):
        raise RuntimeError("Timeline %r already exists: plan a new version (vsp cut JOB plan --version N)"
                           % plan["timeline"])
    mp = project.GetMediaPool()
    src_bin = _folder(mp, plan["media_bin"])
    import unicodedata   # macOS file names come decomposed (NFD), the plan's in either form: compare in NFC
    nfc = lambda x: unicodedata.normalize("NFC", x or "")
    clips = {nfc(c.GetName()): c for c in (src_bin.GetClipList() or [])}
    clips = _NfcDict(clips)
    need = {s["src"] for s in plan["segments"]} | {v["clip"] for s in plan["segments"] for v in s.get("video", [])}
    missing = sorted(x for x in need if x not in clips)
    if missing:
        raise RuntimeError("Not in %s: %s" % (plan["media_bin"], ", ".join(missing)))
    if into:
        tl = into
    else:
        mp.SetCurrentFolder(_folder(mp, plan["timeline_bin"]))
        tl = mp.CreateEmptyTimeline(plan["timeline"])
        if not tl:
            raise RuntimeError("CreateEmptyTimeline failed")
    project.SetCurrentTimeline(tl)
    start = tl.GetStartFrame()
    infos = []
    for s in plan["segments"]:
        if s.get("video"):
            # Picture from the speaking webcam (video only), sound from the source (audio only).
            infos += [{"mediaPoolItem": clips[v["clip"]], "startFrame": v["src_in"], "endFrame": v["src_out"],
                       "recordFrame": start + v["rec_in"], "trackIndex": 1, "mediaType": 1} for v in s["video"]]
            infos.append({"mediaPoolItem": clips[s["src"]], "startFrame": s["src_in"], "endFrame": s["src_out"],
                          "recordFrame": start + s["rec_in"], "trackIndex": 1, "mediaType": 2})
        else:
            infos.append({"mediaPoolItem": clips[s["src"]], "startFrame": s["src_in"], "endFrame": s["src_out"],
                          "recordFrame": start + s["rec_in"], "trackIndex": 1})
    placed = mp.AppendToTimeline(infos) or []
    # Only the first audio stream of a source: Resolve lays every further stream on the next audio track (iPhone
    # spatial audio: AAC stereo on A1, APAC 4 ch on A2 = the same speech twice). The timeline was empty before
    # the append, so everything above A1 came from these extra streams.
    extra = [it for t in range(2, tl.GetTrackCount("audio") + 1) for it in (tl.GetItemListInTrack("audio", t) or [])]
    if extra and not tl.DeleteClips(extra, False):
        raise RuntimeError("DeleteClips of %d extra audio streams failed" % len(extra))
    # Vertical timeline: horizontal sources fill the frame (centre crop). An existing timeline (--into) keeps its own
    # scaling: a project can already scale with crop although GetSetting reports scaleToFit, and an extra zoom
    # cropped 3.16x deeper. The framing (Pan) of such clips is the user's or set by hand.
    if plan.get("layout") == "speakers" or (not into and int(tl.GetSetting("timelineResolutionHeight")) > int(tl.GetSetting("timelineResolutionWidth"))):
        _fill_frame(project, tl)
    # Markers for the user: what each segment is (reel / take / the cut before it).
    for s in plan["segments"]:
        if plan["kind"] == "webinar":
            tl.AddMarker(s["rec_in"], "Blue", "%s %s" % (s["seg"], ",".join(s["cands"])), s.get("title") or "", 1)
        elif plan["kind"] == "ads" and s.get("version_start"):   # OG8: the name at the start of each version
            tl.AddMarker(s["rec_in"], "Green", s["version"], "%s %s" % (s["title"] or s["seg"], ",".join(s["cands"])), 1)
        elif plan["kind"] == "ads":
            tl.AddMarker(s["rec_in"], "Blue", "%s %s" % (s["title"] or s["seg"], ",".join(s["cands"])), "", 1)
        elif s.get("removed_before"):
            tl.AddMarker(s["rec_in"], "Red", "cięcie: %s" % ",".join(s["removed_before"]),
                         "Wycięte kandydaty (vsp)", 1)
    items = _items(tl, start)
    res = {"timeline": plan["timeline"], "project": project.GetName(), "start_frame": start,
           "appended": len(placed), "items": items, "audio_items": _items(tl, start, "audio"),
           "extra_audio_removed": len(extra), "smart_switch": None}
    with open(os.path.join(jdir, "resolve", "cut_result.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    return {k: res[k] for k in ("timeline", "start_frame", "appended", "extra_audio_removed")} | {"items": len(items)}


def smart_switch(resolve, job_json, min_edit=1.0):
    """PerformMulticamSmartSwitch (audio only) on every multicam item of V1 of the cut timeline, then a marker."""
    jdir = os.path.dirname(job_json)
    res = _load(os.path.join(jdir, "resolve", "cut_result.json"))
    project = resolve.GetProjectManager().GetCurrentProject()
    tl = _timeline(project, res["timeline"])
    if not tl:
        raise RuntimeError("No timeline %r" % res["timeline"])
    project.SetCurrentTimeline(tl)
    settings = {"analysisMode": resolve.SMART_SWITCH_ANALYSIS_MODE_AUDIO_ONLY, "minEditDuration": float(min_edit)}
    done, failed = 0, 0
    for it in list(tl.GetItemListInTrack("video", 1) or []):
        mpi = it.GetMediaPoolItem()
        if not mpi or mpi.GetClipProperty("Type") != "Multicam":
            continue
        if it.PerformMulticamSmartSwitch(settings):
            done += 1
        else:
            failed += 1
    start = tl.GetStartFrame()
    after = _items(tl, start)
    tl.AddMarker(0, "Yellow", "SmartSwitch (audio)",
                 "Kąty przełączył Resolve SmartSwitch (tylko audio) na %d segmentach. Popraw kąty i cięcia, "
                 "potem daj znać agentowi: vsp readback." % done, 1)
    res["smart_switch"] = {"ok": done, "failed": failed, "items_after": len(after)}
    with open(os.path.join(jdir, "resolve", "cut_result.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    return res["smart_switch"]
