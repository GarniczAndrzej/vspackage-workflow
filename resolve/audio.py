"""Executed INSIDE DaVinci Resolve through the MCP tool run_script_unsafe.

Audio for transcription of a source that has no file of its own (a multicam clip): Resolve renders the
clip's audio (the mix the multicam plays) for a range of the source into a WAV, so the words come out
in the clip's own time. Two calls, because a render can take longer than one MCP call:

    exec(open("<repo>/resolve/audio.py").read())
    result = start_source_audio(resolve, "<job_dir>/job.json", "WYWIAD_JACA_MULTI", 600, 1200)
    # ... then, until result["done"]:
    result = finish_source_audio(resolve, "<job_dir>/job.json", result["job_id"])

The temporary timeline lives in <job bin>/Timeline (OG6) and is deleted with its render job at the end
(OG5). The project's render format and codec are put back as they were.
"""
import json
import os

TMP_SUFFIX = " audio (tmp)"


def _job(job_json):
    with open(job_json, encoding="utf-8") as f:
        return json.load(f)


def _find(folder, name):
    return next((f for f in (folder.GetSubFolderList() or []) if f.GetName() == name), None)


def _clip(mp, job, name):
    src = _find((_find(mp.GetRootFolder(), job["resolve"]["bin"]) if job["resolve"]["bin"] else None) or mp.GetRootFolder(), "Źródła")
    if not src:
        raise RuntimeError("No bin %s/Źródła" % job["resolve"]["bin"])
    clip = next((c for c in (src.GetClipList() or []) if c.GetName() == name), None)
    if not clip:
        raise RuntimeError("No clip %r in %s/Źródła" % (name, job["resolve"]["bin"]))
    return clip


def _slug(text):
    import re
    import unicodedata
    text = unicodedata.normalize("NFKD", text.replace("ł", "l").replace("Ł", "L"))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def start_source_audio(resolve, job_json, name, start_s=None, end_s=None, video=False):
    """video=False: source_audio.wav for transcription. video=True: source_proxy.mp4 (H.264, 360 px short side,
    with the clip's audio) for stills, proxies and the HyperFrames preview of a multicam."""
    job = _job(job_json)
    project = resolve.GetProjectManager().GetCurrentProject()
    mp = project.GetMediaPool()
    clip = _clip(mp, job, name)
    fps = float(project.GetSetting("timelineFrameRate"))
    total = int(clip.GetClipProperty("Frames") or 0)
    a = int(round((start_s or 0) * fps))
    b = int(round(end_s * fps)) if end_s else total
    tl_bin = _find(_find(mp.GetRootFolder(), job["resolve"]["bin"]) if job["resolve"]["bin"] else mp.GetRootFolder(), "Timeline")
    mp.SetCurrentFolder(tl_bin)
    tl_name = job["name"] + TMP_SUFFIX
    for i in range(project.GetTimelineCount(), 0, -1):
        old = project.GetTimelineByIndex(i)
        if old.GetName() == tl_name:
            mp.DeleteTimelines([old])
    tl = mp.CreateTimelineFromClips(tl_name, [{"mediaPoolItem": clip, "startFrame": a, "endFrame": b}])  # endFrame is exclusive (measured)
    if not tl:
        raise RuntimeError("CreateTimelineFromClips failed")
    project.SetCurrentTimeline(tl)
    out_dir = os.path.join(os.path.dirname(job_json), "transcribe", _slug(name))
    os.makedirs(out_dir, exist_ok=True)
    before = project.GetCurrentRenderFormatAndCodec()
    if video:
        return _start_proxy(project, tl_name, name, a, b, fps, out_dir, before)
    # SetCurrentRenderFormatAndCodec("wav", ...) is refused; audio-only WAV goes through AudioFormat, and only
    # after video export is switched off in a call of its own (in one call the job still renders .mov and fails).
    project.SetRenderSettings({"ExportVideo": False, "ExportAudio": True})
    project.SetRenderSettings({"SelectAllFrames": True, "TargetDir": out_dir, "CustomName": "source_audio",
                               "ExportVideo": False, "ExportAudio": True, "AudioFormat": "wav",
                               "AudioCodec": "lpcm", "AudioBitDepth": 16, "AudioSampleRate": 48000})
    jid = project.AddRenderJob()
    if not jid:
        raise RuntimeError("AddRenderJob failed")
    out = [j.get("OutputFilename") for j in project.GetRenderJobList() if j["JobId"] == jid]
    if not out or not out[0].endswith(".wav"):
        project.DeleteRenderJob(jid)
        raise RuntimeError("Render job would write %s, not a WAV" % out)
    if not project.StartRendering([jid], False):
        project.DeleteRenderJob(jid)
        raise RuntimeError("StartRendering failed")
    state = {"job_id": jid, "timeline": tl_name, "name": name, "start_s": a / fps, "end_s": b / fps,
             "fps": fps, "dir": out_dir, "before": before or {}}
    with open(os.path.join(out_dir, "render_state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f)
    return dict(state, done=False)


def _start_proxy(project, tl_name, name, a, b, fps, out_dir, before):
    w = int(project.GetSetting("timelineResolutionWidth"))
    h = int(project.GetSetting("timelineResolutionHeight"))
    pw, ph = (int(round(360 * w / h / 2)) * 2, 360) if w >= h else (360, int(round(360 * h / w / 2)) * 2)
    project.SetRenderSettings({"ExportVideo": True, "ExportAudio": True})
    if not project.SetCurrentRenderFormatAndCodec("mp4", "H264"):
        raise RuntimeError("Cannot set mp4/H264")
    project.SetRenderSettings({"SelectAllFrames": True, "TargetDir": out_dir, "CustomName": "source_proxy",
                               "ExportVideo": True, "ExportAudio": True, "FormatWidth": pw, "FormatHeight": ph,
                               "VideoQuality": "Low", "AudioCodec": "aac"})
    jid = project.AddRenderJob()
    if not jid or not project.StartRendering([jid], False):
        if jid:
            project.DeleteRenderJob(jid)
        raise RuntimeError("proxy render did not start")
    state = {"job_id": jid, "timeline": tl_name, "name": name, "start_s": a / fps, "end_s": b / fps,
             "fps": fps, "dir": out_dir, "before": before or {}, "video": True}
    with open(os.path.join(out_dir, "render_state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f)
    return dict(state, done=False)


def finish_source_audio(resolve, job_json, job_id):
    project = resolve.GetProjectManager().GetCurrentProject()
    st = project.GetRenderJobStatus(job_id) or {}
    if st.get("JobStatus") in ("Rendering", "Ready") or project.IsRenderingInProgress():
        return {"done": False, "status": st}
    job = _job(job_json)
    mp = project.GetMediaPool()
    out_dir, state = None, {}
    for root, _dirs, files in os.walk(os.path.join(os.path.dirname(job_json), "transcribe")):
        if "render_state.json" in files:
            with open(os.path.join(root, "render_state.json"), encoding="utf-8") as f:
                s = json.load(f)
            if s["job_id"] == job_id:
                out_dir, state = root, s
    project.DeleteRenderJob(job_id)
    if state.get("video"):
        project.SetRenderSettings({"FormatWidth": int(project.GetSetting("timelineResolutionWidth")),
                                   "FormatHeight": int(project.GetSetting("timelineResolutionHeight"))})
    if state.get("before", {}).get("format") not in (None, "unknown"):
        project.SetRenderSettings({"ExportVideo": True})
        project.SetCurrentRenderFormatAndCodec(state["before"]["format"], state["before"]["codec"])
    tl_name = job["name"] + TMP_SUFFIX
    for i in range(project.GetTimelineCount(), 0, -1):
        tl = project.GetTimelineByIndex(i)
        if tl.GetName() == tl_name:
            mp.DeleteTimelines([tl])
    if st.get("JobStatus") != "Complete":
        return {"done": True, "ok": False, "status": st}
    os.remove(os.path.join(out_dir, "render_state.json"))
    if state.get("video"):
        mp4 = next((os.path.join(out_dir, f) for f in sorted(os.listdir(out_dir))
                    if f.startswith("source_proxy") and f.endswith(".mp4")), None)
        state.update({"done": True, "ok": bool(mp4), "file": mp4, "ms": st.get("TimeTakenToRenderInMs")})
        if mp4:
            with open(os.path.join(out_dir, "source_proxy.json"), "w", encoding="utf-8") as f:
                json.dump({"file": mp4, "start_s": state["start_s"], "end_s": state["end_s"], "fps": state["fps"]}, f)
        return state
    wav = next((os.path.join(out_dir, f) for f in sorted(os.listdir(out_dir))
                if f.startswith("source_audio") and f.endswith(".wav")), None)
    state.update({"done": True, "ok": bool(wav), "wav": wav, "ms": st.get("TimeTakenToRenderInMs")})
    if wav:
        # vsp transcribe reads this: the WAV's t=0 is start_s of the source (words land in source time).
        with open(os.path.join(out_dir, "source_audio.json"), "w", encoding="utf-8") as f:
            json.dump({"wav": wav, "start_s": state["start_s"], "end_s": state["end_s"], "fps": state["fps"]}, f)
    return state
