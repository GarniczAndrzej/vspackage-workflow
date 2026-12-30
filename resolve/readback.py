"""Executed INSIDE DaVinci Resolve through the MCP tool run_script_unsafe:

    exec(open("<repo>/resolve/readback.py").read())
    result = dump_timeline(resolve, "<job_dir>/job.json")            # the job's cut timeline
    result = dump_timeline(resolve, "<job_dir>/job.json", "NAZWA")   # or a timeline użytkownik named

Reads the timeline after the user's corrections and writes <job_dir>/resolve/timeline_dump.json: every clip on
every video track (record frames from the timeline start, source frames, clip, multicam angle cuts as they
are) and the markers. Changes nothing. Then on the Mac: `vsp readback JOB`.
"""
import json
import os


def dump_timeline(resolve, job_json, name=None):
    with open(job_json, encoding="utf-8") as f:
        job = json.load(f)
    project = resolve.GetProjectManager().GetCurrentProject()
    name = name or job["resolve"].get("cut_timeline")
    tl = None
    for i in range(1, project.GetTimelineCount() + 1):
        t = project.GetTimelineByIndex(i)
        if t.GetName() == name:
            tl = t
    if not tl:
        raise RuntimeError("No timeline %r in %s" % (name, project.GetName()))
    start = tl.GetStartFrame()
    tracks = {}
    for kind in ("video", "audio"):
        for t in range(1, tl.GetTrackCount(kind) + 1):
            items = []
            for it in tl.GetItemListInTrack(kind, t) or []:
                mpi = it.GetMediaPoolItem()
                items.append({"rec_in": it.GetStart() - start, "rec_out": it.GetEnd() - start,
                              "src_in": it.GetSourceStartFrame(), "src_out": it.GetSourceEndFrame(),
                              "clip": mpi.GetName() if mpi else it.GetName(),
                              "type": mpi.GetClipProperty("Type") if mpi else None,
                              "enabled": it.GetClipEnabled()})
            tracks["%s%d" % (kind[0].upper(), t)] = {"name": tl.GetTrackName(kind, t),
                                                     "enabled": tl.GetIsTrackEnabled(kind, t), "items": items}
    markers = [{"frame": int(fr), "name": m.get("name"), "color": m.get("color"), "note": m.get("note")}
               for fr, m in sorted((tl.GetMarkers() or {}).items())]
    dump = {"timeline": tl.GetName(), "project": project.GetName(), "start_frame": start,
            "fps": float(tl.GetSetting("timelineFrameRate") or project.GetSetting("timelineFrameRate")),
            "end_frame": tl.GetEndFrame() - start, "tracks": tracks, "markers": markers,
            "width": int(tl.GetSetting("timelineResolutionWidth") or project.GetSetting("timelineResolutionWidth") or 0),
            "height": int(tl.GetSetting("timelineResolutionHeight") or project.GetSetting("timelineResolutionHeight") or 0)}
    out = os.path.join(os.path.dirname(job_json), "resolve", "timeline_dump.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(dump, f, ensure_ascii=False, indent=2)
    return {"timeline": dump["timeline"], "file": out, "frames": dump["end_frame"],
            "items_v1": len(tracks.get("V1", {}).get("items", []))}
