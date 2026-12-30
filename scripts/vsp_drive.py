"""vsp drive: full-quality masters of the renders on the team's shared Google Drive, linked from the review page.

The review page is an artifact: one file up to 32 MiB, one version up to 256 MiB. A master (H.264 20 000 kb/s,
PCM 24-bit, .mov) of a 30 s reel is 30-100 MB, so it cannot be downloaded from the page.

How: the Cyberduck CLI `duck` (brew install duck) uploads each master of a version to
<remote>/<job>/vN/. `duck` cannot sign in to Google Drive by itself (docs.cyberduck.io/protocols/googledrive): it
uses the OAuth token the Cyberduck app saved in the Keychain, found by --username (the Google e-mail). Since 9.6 the
Google Drive protocol is not built into `duck`: the profile comes from the app (--profile, PROFILE below). `duck`
prints no file ids: file_id() reads one from the --verbose request line, and the page gets a direct download link
(drive.google.com/uc?export=download&id=...); when that fails, the folder (config "folder_url") and <job>/vN/<file>.

  vsp drive check            does `duck` reach the folder (lists it)
  vsp drive JOB [--v N]      uploads the masters of version N (default: the newest) from
                             review/renders/vN/result.json, writes review/renders/vN/drive.json
                             {"folder", "folder_url", "items": {mat: {remote, size, url}}}. `vsp review JOB build` and
                             `dl` run it too when "username" is set, and put the link in v.dl. Only the KEEP (3)
                             newest versions of a job stay on Drive: older vN folders go to the Drive trash.

The accepted material (vsp review JOB final, vsp_accept.py) goes to <remote>/<job>/final/: one file per material, never
pruned.

config.json "drive": {"username": "<e-mail Google>", "remote": "googledrive:/Shared Drives/<dysk>/<folder>",
                      "folder_url": "https://drive.google.com/drive/folders/..."}
"""
import argparse
import glob
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

DEFAULT = {"remote": ""}
PROFILE = "/Applications/Cyberduck.app/Contents/Resources/Profiles/Google Drive.cyberduckprofile"
TIMEOUT = 600   # one upload; a 100 MB master takes a minute or two
KEEP = 3        # versions of a job kept on Drive


def settings():
    return dict(DEFAULT, **((vsplib.config() or {}).get("drive") or {}))


def ready():
    s = settings()
    return bool(s.get("username")) and bool(s.get("remote")) and os.path.exists(PROFILE) and bool(_which("duck"))


def _which(x):
    return next((os.path.join(p, x) for p in os.environ.get("PATH", "").split(":") + ["/opt/homebrew/bin"]
                 if os.access(os.path.join(p, x), os.X_OK)), None)


def duck(*args, timeout=TIMEOUT):
    """Runs duck non-interactively (no stdin: an OAuth prompt fails instead of waiting). -> (ok, output)."""
    s = settings()
    prof = ["--profile", PROFILE] if s["remote"].startswith("googledrive:") else []
    cmd = [_which("duck") or "duck"] + prof + ["--username", s["username"], "--assumeyes", "--quiet", "--retry", "2"] + list(args)
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "duck: przekroczony czas (%d s)" % timeout
    out = (p.stdout + p.stderr).strip()
    if "uwierzytelni" in out.lower() or "authorization code" in out.lower():
        return False, ("duck nie ma logowania do Google Drive: połącz się raz z Google Drive w aplikacji Cyberduck "
                       "kontem %s" % s["username"])
    return p.returncode == 0, out


def file_id(rem):
    """Drive id of an uploaded file. duck prints no ids, but listing a file as if it were a folder makes it ask Drive
    for the children of that id (q='<id>' in parents), which --verbose shows in the request line."""
    ok, out = duck("--verbose", "--longlist", rem, timeout=120)
    ids = re.findall(r"q='([A-Za-z0-9_-]{20,})'%20in%20parents", out)
    return ids[-1] if ids else None


def file_url(i):
    """Direct download;
    Drive asks once for a file over ~100 MB that it cannot scan for viruses."""
    return "https://drive.google.com/uc?export=download&id=%s" % i


def remote(*parts):
    return "/".join([settings()["remote"].rstrip("/")] + [p.strip("/") for p in parts]) + "/"


def result_of(job, v=None):
    paths = sorted(glob.glob(os.path.join(job["_dir"], "review", "renders", "v*", "result.json")),
                   key=lambda p: int(os.path.basename(os.path.dirname(p))[1:] or 0))
    if v is not None:
        paths = [p for p in paths if os.path.basename(os.path.dirname(p)) == "v%d" % v]
    paths = [p for p in paths if not vsplib.load_json(p).get("draft")]   # drafts stay on the review page
    return (vsplib.load_json(paths[-1]), paths[-1]) if paths else (None, None)


def push(job, r=None, rpath=None, quiet=False):
    """Upload the masters of version r; returns the drive.json dict, or None when duck is not set up."""
    if not ready():
        if not quiet:
            print("duck nie jest gotowy: vsp drive check", file=sys.stderr)
        return None
    if r is None:
        r, rpath = result_of(job)
        if not r:
            raise SystemExit("Brak renderów (review/renders/v*/result.json)")
    for d in (remote(), remote(job["name"]), remote(job["name"], "v%d" % r["v"])):
        duck("--mkdir", d, timeout=120)   # fails harmlessly when the folder is there
    dest = remote(job["name"], "v%d" % r["v"])
    out_path = os.path.join(os.path.dirname(rpath), "drive.json")
    old = (vsplib.load_json(out_path, {}) or {}).get("items") or {}
    items = {}
    for it in r["items"]:
        src = it["file"]
        if not os.path.exists(src):
            print("  %s: brak pliku %s" % (it["mat"], src), file=sys.stderr)
            continue
        size, prev = os.path.getsize(src), old.get(it["mat"]) or {}
        rem = dest + os.path.basename(src)
        if prev.get("remote") == rem and prev.get("size") == size and prev.get("mtime") == os.path.getmtime(src):
            if not prev.get("url"):
                i = file_id(rem)
                prev["url"], prev["id"] = (file_url(i), i) if i else (None, None)
            items[it["mat"]] = prev
            continue
        if not quiet:
            print("  %s -> %s (%.0f MB)..." % (it["mat"], rem, size / 1e6), flush=True)
        ok, out = duck("--existing", "overwrite", "--upload", dest, src)
        if not ok:
            print("  %s: nie wysłane: %s" % (it["mat"], out[-400:]), file=sys.stderr)
            continue
        i = file_id(rem)
        items[it["mat"]] = {"remote": rem, "size": size, "mtime": os.path.getmtime(src), "id": i, "url": file_url(i) if i else None}
    s = settings()
    res = {"v": r["v"], "folder": "%s/v%d" % (job["name"], r["v"]), "folder_url": s.get("folder_url"),
           "items": items, "updated": vsplib.now()}
    vsplib.save_json(out_path, res)
    prune(job, quiet)
    if not quiet:
        print("v%d: %d z %d plików na Google Drive (%s)" % (r["v"], len(items), len(r["items"]), dest))
    return res


def push_final(job, src, old=None):
    """Uploads one accepted file to <job>/final/ -> ({remote, size, id, url}, None) or (None, reason). `old` is the remote
    of the material's earlier accepted file: with another name it goes to the Drive trash after the new one is there."""
    dest, size = remote(job["name"], "final"), os.path.getsize(src)
    for d in (remote(), remote(job["name"]), dest):
        duck("--mkdir", d, timeout=120)   # fails harmlessly when the folder is there
    ok, out = duck("--existing", "overwrite", "--upload", dest, src, timeout=max(TIMEOUT, size // 500000))   # a long master: from 0.5 MB/s
    if not ok:
        return None, out[-400:]
    rem = dest + os.path.basename(src)
    i = file_id(rem)
    url = file_url(i) if i else settings().get("folder_url")
    if not url:
        return None, "plik jest na Dysku (%s), ale nie znam linku: ustaw folder_url w config.json" % rem
    if old and old != rem and old.startswith(dest):
        duck("--delete", old, timeout=300)
    return {"remote": rem, "size": size, "id": i, "url": url}, None


def prune(job, quiet=False):
    """Keeps the KEEP newest vN folders of the job on Drive; older ones go to the Drive trash (duck --delete on Google
    Drive trashes: PATCH trashed, Drive empties the trash after 30 days) and lose their link on the page."""
    ok, out = duck("--list", remote(job["name"]), timeout=120)
    if not ok:
        return
    vs = sorted({int(m) for m in re.findall(r"(?m)(?:^|\s)v(\d+)/?\s*$", out)})
    for v in vs[:-KEEP]:
        ok, msg = duck("--delete", remote(job["name"], "v%d" % v), timeout=300)
        p = os.path.join(job["_dir"], "review", "renders", "v%d" % v, "drive.json")
        if ok and os.path.exists(p):
            os.remove(p)
        if not quiet or not ok:
            print("  Drive: v%d %s" % (v, "do kosza (zostają %d ostatnie wersje)" % KEEP if ok else "nie usunięte: " + msg[-200:]))


def links(job, v):
    """{mat: {url, size, where}} for version v from drive.json: the file's link when known, else the folder's."""
    p = os.path.join(job["_dir"], "review", "renders", "v%d" % v, "drive.json")
    d = vsplib.load_json(p, {}) or {}
    fu = d.get("folder_url") or settings().get("folder_url")
    res = {}
    for m, x in (d.get("items") or {}).items():
        if x.get("url") or fu:
            res[m] = {"url": x.get("url") or fu, "size": x.get("size"), "file": bool(x.get("url")),
                      "where": "%s/%s" % (d.get("folder", ""), os.path.basename(x.get("remote", "")))}
    return res


def main():
    ap = argparse.ArgumentParser(prog="vsp drive", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    ap.add_argument("--v", type=int)
    a = ap.parse_args()
    if a.job == "check":
        s = settings()
        miss = [x for x, ok in (("brew install duck", _which("duck")), ("aplikacja Cyberduck (profil Google Drive)", os.path.exists(PROFILE)),
                                ('config.json "drive"."username" (e-mail Google)', s.get("username")),
                                ('config.json "drive"."remote" (folder na Dysku)', s.get("remote"))) if not ok]
        if miss:
            sys.exit("Brakuje: " + "; ".join(miss))
        ok, out = duck("--mkdir", remote(), timeout=120)
        ok, out = duck("--list", remote(), timeout=120)
        print(("OK: %s\n%s" % (remote(), out)) if ok else "Nie działa: %s" % out)
        if not s.get("folder_url"):
            print('Brak config.json "drive"."folder_url": strona przeglądu nie dostanie linku')
        sys.exit(0 if ok else 1)
    job = vsplib.load_job(a.job)
    r, rpath = result_of(job, a.v)
    if not r:
        raise SystemExit("Brak renderów v%s" % (a.v or "*"))
    if push(job, r, rpath) is None:
        sys.exit(1)


if __name__ == "__main__":
    main()
