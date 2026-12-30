"""Executed INSIDE DaVinci Resolve through the MCP tool run_script_unsafe:

    exec(open("<repo>/resolve/bins.py").read())
    result = ensure_bins(resolve, "<job_dir>/job.json")

Creates the job's bin tree in the current project's Media Pool. Only adds missing bins,
never renames or deletes. Returns {"created": [...], "existing": [...], "clips_in_sources": N}.
"""
import json
import os

def _vsp_root():
    """The repository folder. exec() inside Resolve has no __file__, so `vsp` keeps its path in ~/.vsp/root."""
    p = os.path.expanduser("~/.vsp/root")
    return open(p, encoding="utf-8").read().strip() if os.path.exists(p) else os.path.expanduser("~/VSPackage")


VSP_ROOT = _vsp_root()


def _sub(mp, parent, name, created, existing, path):
    hit = next((f for f in (parent.GetSubFolderList() or []) if f.GetName() == name), None)
    if hit:
        existing.append(path)
        return hit
    folder = mp.AddSubFolder(parent, name)
    if not folder:
        raise RuntimeError("AddSubFolder failed for %s" % path)
    created.append(path)
    return folder


def ensure_bins(resolve, job_json):
    with open(job_json, encoding="utf-8") as f:
        job = json.load(f)
    with open(os.path.join(VSP_ROOT, "config.json"), encoding="utf-8") as f:
        layout = json.load(f)["media_pool"]
    project = resolve.GetProjectManager().GetCurrentProject()
    if not project:
        raise RuntimeError("No project open in Resolve")
    want = job["resolve"].get("project")
    if want and project.GetName() != want:
        raise RuntimeError("Open project is %r, the job expects %r" % (project.GetName(), want))
    mp = project.GetMediaPool()
    created, existing = [], []
    top = job["resolve"]["bin"]   # "" = the job's bins straight in Master
    job_bin = _sub(mp, mp.GetRootFolder(), top, created, existing, top) if top else mp.GetRootFolder()
    sources = None
    for name, children in layout.items():
        b = _sub(mp, job_bin, name, created, existing, "/".join(x for x in (top, name) if x))
        if name == "Źródła":
            sources = b
        for child in children:
            _sub(mp, b, child, created, existing, "/".join(x for x in (top, name, child) if x))
    mp.SetCurrentFolder(sources or job_bin)
    return {"project": project.GetName(), "created": created, "existing": existing,
            "clips_in_sources": len((sources.GetClipList() or []) if sources else [])}
