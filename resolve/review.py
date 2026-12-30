"""Executed INSIDE DaVinci Resolve through the MCP tool run_script_unsafe (workflow resolve):

    exec(open("<repo>/resolve/review.py").read())
    result = start_review_render(resolve, "<job_dir>/job.json")
    result = finish_review_render(resolve, "<job_dir>/job.json")    # again until result["done"]

Renders every material of review/render_request.json (vsp review JOB plan) from the job's layers timeline as its own
H.264 file (In/Out = the material's frames), at render_request.json "size" (long form: 720 px on the short side for
the review, the master after the user's accept at the timeline's size; else the timeline's resolution), into
review/renders/vN/ (master: review/renders/master/). Everything on
the timeline goes in: grade, zooms, captions, graphics, stocks, sound. finish writes review/renders/vN/result.json
for `vsp review JOB build` and puts the project's render format back. Changes nothing on the timeline.
"""
import json
import os
import re
import time


PREVIEW_KBPS = 8000   # long form review: restricted bitrate


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def start_review_render(resolve, job_json):
    jdir = os.path.dirname(job_json)
    job = _load(job_json)
    req = _load(os.path.join(jdir, "review", "render_request.json"))
    project = resolve.GetProjectManager().GetCurrentProject()
    want = job["resolve"].get("project")
    if want and project.GetName() != want:
        raise RuntimeError("Open project is %r, the job expects %r" % (project.GetName(), want))
    tl = next((project.GetTimelineByIndex(i) for i in range(1, project.GetTimelineCount() + 1)
               if project.GetTimelineByIndex(i).GetName() == req["timeline"]), None)
    if not tl:
        raise RuntimeError("No timeline %r" % req["timeline"])
    project.SetCurrentTimeline(tl)
    fps = float(tl.GetSetting("timelineFrameRate") or project.GetSetting("timelineFrameRate"))
    if abs(fps - float(req["fps"])) > 0.01:
        raise RuntimeError("Timeline runs at %s fps, the plan at %s" % (fps, req["fps"]))
    start = tl.GetStartFrame()
    before = project.GetCurrentRenderFormatAndCodec() or {}
    project.SetRenderSettings({"ExportVideo": True, "ExportAudio": True})
    full = bool(req.get("master"))   # the master is the file the user downloads: OG20 (.mov, 20 000 kb/s, PCM 24-bit)
    if not project.SetCurrentRenderFormatAndCodec("mov" if full else "mp4", "H264"):
        raise RuntimeError("Cannot set %s/H264" % ("mov" if full else "mp4"))
    os.makedirs(req["out_dir"], exist_ok=True)
    tw = int(tl.GetSetting("timelineResolutionWidth") or project.GetSetting("timelineResolutionWidth"))
    th = int(tl.GetSetting("timelineResolutionHeight") or project.GetSetting("timelineResolutionHeight"))
    w, h = req.get("size") or (tw, th)
    tag = "master" if req.get("master") else "v%d" % req["v"]
    jobs = []
    for m in req["materials"]:
        name = "%s %s %s" % (m["id"], tag, re.sub(r"[^\w .-]+", "", m["name"], flags=re.UNICODE)[:50].strip())
        project.SetRenderSettings({"SelectAllFrames": False, "MarkIn": start + m["rec_in"], "MarkOut": start + m["rec_out"] - 1,
                                   "TargetDir": req["out_dir"], "CustomName": name, "ExportVideo": True, "ExportAudio": True,
                                   "AudioCodec": "lpcm" if full else "aac", "FormatWidth": int(w), "FormatHeight": int(h),
                                   **({"VideoQuality": 20000, "AudioBitDepth": 24, "AudioSampleRate": 48000} if full
                                      else {"VideoQuality": PREVIEW_KBPS} if req.get("long_form") else {})})
        jid = project.AddRenderJob()
        if not jid:
            raise RuntimeError("AddRenderJob failed for %s" % m["id"])
        out = next((j.get("OutputFilename") for j in project.GetRenderJobList() if j["JobId"] == jid), None)
        tdir = next((j.get("TargetDir") for j in project.GetRenderJobList() if j["JobId"] == jid), req["out_dir"])
        jobs.append({"job_id": jid, "mat": m["id"], "name": m["name"], "rec_in": m["rec_in"], "rec_out": m["rec_out"],
                     "file": os.path.join(tdir, out) if out and not os.path.isabs(out) else out})
    project.SetRenderSettings({"FormatWidth": tw, "FormatHeight": th})   # the jobs keep their size; the project goes back
    if not project.StartRendering([j["job_id"] for j in jobs], False):
        for j in jobs:
            project.DeleteRenderJob(j["job_id"])
        raise RuntimeError("StartRendering failed")
    state = {"v": req["v"], "master": bool(req.get("master")), "size": [int(w), int(h)], "timeline": tl.GetName(), "fps": fps, "jobs": jobs, "before": before,
             "started": time.strftime("%Y-%m-%d %H:%M"), "note": req.get("note") or ""}
    _save(os.path.join(req["out_dir"], "render_state.json"), state)
    return {"v": req["v"], "master": bool(req.get("master")), "size": [int(w), int(h)], "jobs": len(jobs), "done": False}


def finish_review_render(resolve, job_json):
    jdir = os.path.dirname(job_json)
    req = _load(os.path.join(jdir, "review", "render_request.json"))
    sp = os.path.join(req["out_dir"], "render_state.json")
    state = _load(sp)
    project = resolve.GetProjectManager().GetCurrentProject()
    sts = {j["job_id"]: project.GetRenderJobStatus(j["job_id"]) or {} for j in state["jobs"]}
    if project.IsRenderingInProgress() or any(s.get("JobStatus") in ("Rendering", "Ready") for s in sts.values()):
        done = sum(1 for s in sts.values() if s.get("JobStatus") == "Complete")
        return {"done": False, "complete": done, "of": len(sts)}
    bad = ["%s: %s" % (j["mat"], sts[j["job_id"]].get("JobStatus")) for j in state["jobs"] if sts[j["job_id"]].get("JobStatus") != "Complete"]
    for j in state["jobs"]:
        project.DeleteRenderJob(j["job_id"])
    b = state.get("before") or {}
    if b.get("format") not in (None, "unknown"):
        project.SetCurrentRenderFormatAndCodec(b["format"], b["codec"])
    items = []
    for j in state["jobs"]:
        f = j["file"]
        if not f or not os.path.exists(f):   # Resolve may add an extension or a suffix: the newest mp4 with the name
            cands = [os.path.join(req["out_dir"], x) for x in os.listdir(req["out_dir"]) if x.startswith(j["mat"] + " ") and x.endswith((".mp4", ".mov"))]
            f = max(cands, key=os.path.getmtime) if cands else None
        if not f:
            bad.append("%s: brak pliku" % j["mat"])
            continue
        items.append({"mat": j["mat"], "name": j["name"], "file": f, "v": state["v"], "rec_in": j["rec_in"], "rec_out": j["rec_out"],
                      "ms": sts[j["job_id"]].get("TimeTakenToRenderInMs")})
    old = os.path.join(req["out_dir"], "result.json")
    if state.get("master") and os.path.exists(old):   # reels are accepted one by one: earlier masters stay on the list
        items = sorted([i for i in _load(old)["items"] if i["mat"] not in {x["mat"] for x in items}] + items, key=lambda i: i["mat"])
    res = {"v": state["v"], "source": "resolve", "timeline": state["timeline"], "fps": state["fps"], "note": state.get("note", ""),
           "size": state.get("size"), "master": state.get("master", False),
           "created": time.strftime("%Y-%m-%d %H:%M"), "items": items}
    _save(os.path.join(req["out_dir"], "result.json"), res)
    os.remove(sp)
    return {"done": True, "ok": not bad, "errors": bad, "items": len(items), "v": state["v"]}
