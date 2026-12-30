"""Executed INSIDE DaVinci Resolve through the MCP tool run_script_unsafe:

    exec(open("<repo>/resolve/intake.py").read())
    result = read_sources(resolve, "<job_dir>/job.json")

Reads the clips użytkownik put into <job bin>/Źródła and writes <job_dir>/resolve/sources.json.
Then on the Mac: `vsp job source JOB --import` copies them into job.json. Changes nothing in Resolve.
"""
import json
import os


def _find(folder, name):
    return next((f for f in (folder.GetSubFolderList() or []) if f.GetName() == name), None)


def _fps(value):
    try:
        return float(str(value).split()[0])
    except (TypeError, ValueError):
        return None


def read_sources(resolve, job_json):
    with open(job_json, encoding="utf-8") as f:
        job = json.load(f)
    project = resolve.GetProjectManager().GetCurrentProject()
    if not project:
        raise RuntimeError("No project open in Resolve")
    mp = project.GetMediaPool()
    job_bin = _find(mp.GetRootFolder(), job["resolve"]["bin"]) if job["resolve"]["bin"] else mp.GetRootFolder()
    if not job_bin:
        raise RuntimeError("No bin %r in the Media Pool: run resolve/bins.py first" % job["resolve"]["bin"])
    src_bin = _find(job_bin, "Źródła")
    if not src_bin:
        raise RuntimeError("No bin Źródła inside %r" % job["resolve"]["bin"])
    sources = []
    for clip in src_bin.GetClipList() or []:
        p = clip.GetClipProperty() or {}
        sources.append({
            "name": p.get("Clip Name") or clip.GetName(),
            "path": p.get("File Path") or None,
            "type": p.get("Type"),
            "fps": _fps(p.get("FPS")),
            "duration_tc": p.get("Duration"),
            "frames": int(p.get("Frames") or 0) or None,
            "start_tc": p.get("Start TC"),
            "resolution": p.get("Resolution"),
            "audio_ch": p.get("Audio Ch"),
            "media_id": clip.GetMediaId(),
        })
    out = os.path.join(os.path.dirname(job_json), "resolve", "sources.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"project": project.GetName(), "sources": sources}, f, ensure_ascii=False, indent=2)
    return {"project": project.GetName(), "count": len(sources), "file": out,
            "without_file": [s["name"] for s in sources if not s["path"]]}
