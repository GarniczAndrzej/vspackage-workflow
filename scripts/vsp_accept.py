"""Accept button of the review page: one finished material -> full quality -> Google Drive -> a link on the page.

The button saves accepts/<material> in the
page's db and sends one comment to Claude. The answer goes back as new documents finals/<material>-v<N>-<time> (a new one
each time, so db_write needs no version); the page shows the newest one of the accepted version.

  vsp review JOB accepts [FILE] [--chat m01,m02|all]
                                 -> review/accepts.json: accepts given with the title on the draft (review/choices.json), the
                                 button (db_list of the collection "accepts" saved to FILE) and the chat (--chat). A render that is
                                 already in full quality (the timeline's size, .mov, PCM: reels from `vsp render`; any file
                                 of the workflow editor) goes to Drive as it is; for the rest prints `plan --master --only`.
  vsp review JOB final [--fail TEXT]
                                 uploads the accepted files to <remote>/<job>/final/ (never pruned, one file per material),
                                 review/final.json, prints the db_write operation with the download link after every file:
                                 the page shows the button of that reel at once, without waiting for the others.
                                 --fail: tells the page why the accepted materials could not be made.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsp_drive  # noqa: E402
import vsp_hooks  # noqa: E402
import vsp_review  # noqa: E402
import vsplib  # noqa: E402


def _path(job, name):
    return os.path.join(job["_dir"], "review", name)


def accepts(job):
    return vsplib.load_json(_path(job, "accepts.json"), {"items": {}})["items"]


def finals(job):
    return vsplib.load_json(_path(job, "final.json"), {"items": {}})["items"]


def pending(job):
    """Accepted materials without their file on Drive: {mat: accept}. An accept given again (its time) is new work."""
    done = finals(job)
    return {k: x for k, x in accepts(job).items()
            if not (done.get(k) and done[k]["v"] == x["v"] and done[k].get("accepted") == x.get("at")) or new_b(job, k, x, done)}


def file_b(job, mat, v):
    """{"text", "file"} of the version with hook B, or None: rendered from file A's plans, so in the same quality."""
    b = (reviewed(job, mat, v)[1] or {}).get("hook_b")
    return b if b and os.path.exists(b["file"]) else None


def new_b(job, mat, x, done):
    """Is there a hook B rendered after the accepted file went to Drive?"""
    b = file_b(job, mat, x["v"])
    return bool(b) and ((done.get(mat) or {}).get("b") or {}).get("made") != b["at"]


def is_accepted(job, mats, v):
    acc = accepts(job)
    return bool(mats) and all((acc.get(m) or {}).get("v") == v for m in mats)


def full_quality(job, r, it):
    """Is the reviewed file itself the full-quality one (OG20)? Then it is not rendered again."""
    if r.get("draft") or not os.path.exists(it["file"]):
        return False
    if (job.get("workflow") or "resolve") == "editor" and r.get("source") == "editor":
        return True   # the user's own render
    rb = vsplib.load_readback(job)
    fmt = vsplib.fmt_size(vsplib.fmt_of_rb(job, rb))
    W, H = rb.get("width") or fmt[0], rb.get("height") or fmt[1]
    video = vsplib.ffprobe(it["file"])["video"]
    codec = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name",
                            "-of", "default=nw=1:nk=1", it["file"]], capture_output=True, text=True).stdout.strip()
    return video["width"] >= W and video["height"] >= H and codec.startswith("pcm")


def reviewed(job, mat, v):
    r = next((r for r in vsp_review.versions(job) if r["v"] == v), None)
    return r, next((i for i in (r or {}).get("items", []) if i["mat"] == mat), None)


def final_file(job, mat, v):
    """The full-quality file of version v of a material, or None when it has to be rendered."""
    r, it = reviewed(job, mat, v)
    if it and full_quality(job, r, it):
        return it["file"]
    m = vsplib.load_json(_path(job, os.path.join("renders", "master", "result.json")), {"items": []})
    it = next((i for i in m["items"] if i["mat"] == mat and i.get("v") == v), None)
    return it["file"] if it and os.path.exists(it["file"]) else None


def op(mat, v, state, **more):
    at = vsp_review.utcnow()
    return {"op": "set", "path": "finals/%s-v%d-%s" % (mat, v, re.sub(r"\D", "", at)),
            "data": dict({"mat": mat, "v": v, "state": state, "at": at}, **more)}


def print_ops(ops):
    if ops:
        print("db_write na slugu przeglądu:\n" + json.dumps(ops, ensure_ascii=False), flush=True)


def cmd_accepts(job, a):
    items = dict(accepts(job), **{m: x for m, x in vsp_review.picked_accepts(job).items() if x["v"] > (accepts(job).get(m) or {"v": 0})["v"]})
    if a.chat:
        now, new = vsp_review.utcnow(), vsp_review.newest_items(job)
        want = sorted(new) if a.chat == "all" else a.chat.split(",")
        lost = [m for m in want if m not in new]
        if lost:
            raise SystemExit("accepts --chat: nie ma gotowej wersji: %s" % ", ".join(lost))
        for m in want:
            r, it = new[m]
            if (items.get(m) or {}).get("v") != r["v"]:
                items[m] = {"mat": m, "name": it["name"], "v": r["v"], "at": now, "by": None, "who": "na czacie"}
    docs = vsp_review.read_docs(a.file) if a.file else []
    if a.file:   # the button is taken back on the page: its accept goes, unless the file is on Drive already
        on = {d.get("mat") for d in docs}
        items = {m: x for m, x in items.items() if m in on or not x.get("button") or m in finals(job)}
    for d in docs:
        if not d.get("mat") or d.get("v") is None:
            continue
        r, it = reviewed(job, d["mat"], d["v"])
        if not it or it["name"] != d.get("name") or r.get("draft"):
            print("UWAGA: akcept %s v%s \"%s\" nie pasuje do żadnego renderu, pomijam" % (d["mat"], d["v"], d.get("name")), file=sys.stderr)
            continue
        if d["v"] >= (items.get(d["mat"]) or {"v": 0})["v"]:
            items[d["mat"]] = dict({k: d.get(k) for k in ("mat", "name", "v", "at", "by", "who")}, button=True)
    vsplib.save_json(_path(job, "accepts.json"), {"job": job["name"], "imported": vsplib.now(), "items": items})
    todo = pending(job)
    if not todo:
        print("akcepty: %d, wszystkie pliki są już na Dysku" % len(items))
        return
    newest = max(r["v"] for r in vsp_review.versions(job))
    ops, render = [], {}
    for mat in sorted(todo):
        x = todo[mat]
        ready = final_file(job, mat, x["v"])
        print("%s %s v%d%s: %s" % (mat, x["name"], x["v"], " (akcept: %s)" % x["who"] if x.get("who") else "", "plik w pełnej jakości jest gotowy: %s" % ready if ready else "do renderu"))
        ops.append(op(mat, x["v"], "upload" if ready else "render"))
        if not ready:
            render.setdefault(x["v"], []).append(mat)
    print_ops(ops)
    for v, mats in sorted(render.items()):
        print("dalej: vsp review %s plan --master --version %d --only %s, potem render" % (job["name"], v, ",".join(mats)))
        if v < newest:
            print("  UWAGA: jest już v%d. Zanim wyrenderujesz, sprawdź, że plany tych materiałów nie zmieniły się od v%d" % (newest, v))
    late = [it["mat"] for _, it, _ in vsp_hooks.missing(job) if it["mat"] in todo]
    if late:
        print("hook B czeka na render: %s; przed final: vsp render %s --hook-b, build i publikacja" % (", ".join(late), job["name"]))
    print("na koniec: vsp review %s final" % job["name"])


def cmd_final(job, a):
    todo = pending(job)
    if not todo:
        print("nic do wgrania: vsp review %s accepts PLIK" % job["name"])
        return
    if a.fail:
        print_ops([op(m, x["v"], "fail", note=a.fail[:200]) for m, x in sorted(todo.items())])
        return
    if not vsp_drive.ready():
        print_ops([op(m, x["v"], "fail", note="Dysk Google nie jest podłączony na tym komputerze") for m, x in sorted(todo.items())])
        raise SystemExit("duck nie jest gotowy: vsp drive check")
    done, bad = finals(job), 0
    for mat, x in sorted(todo.items()):
        src = final_file(job, mat, x["v"])
        if not src:
            print("%s v%d: jeszcze bez pliku w pełnej jakości, pomijam" % (mat, x["v"]))
            bad += 1
            continue
        was = done.get(mat) or {}
        keep = was if was.get("v") == x["v"] and was.get("accepted") == x.get("at") else None   # A is there, only hook B is new
        if not keep:
            print("%s -> Dysk (%.0f MB)..." % (os.path.basename(src), os.path.getsize(src) / 1e6), flush=True)
        up, why = (keep, None) if keep else vsp_drive.push_final(job, src, was.get("remote"))
        if not up:
            print("  nie wgrane: %s" % why, file=sys.stderr)
            print_ops([op(mat, x["v"], "fail", note="wgranie na Dysk nie powiodło się")])
            bad += 1
            continue
        done[mat] = dict(up, v=x["v"], name=x["name"], accepted=x.get("at"), at=vsplib.now())
        done[mat].pop("b", None)
        b, more = file_b(job, mat, x["v"]), {}
        if b:
            print("%s -> Dysk (%.0f MB)..." % (os.path.basename(b["file"]), os.path.getsize(b["file"]) / 1e6), flush=True)
            up_b, why = vsp_drive.push_final(job, b["file"], (was.get("b") or {}).get("remote"))
            if up_b:
                done[mat]["b"] = dict(up_b, text=b["text"], made=b["at"])
                more = {"url_b": up_b["url"], "size_b": up_b["size"], "text_b": b["text"]}
            else:
                print("  hook B nie wgrany: %s" % why, file=sys.stderr)
                more = {"note": "wersja z hookiem B nie wgrała się na Dysk"}
                bad += 1
        vsplib.save_json(_path(job, "final.json"), {"job": job["name"], "items": done})   # after each file: a stopped run goes on
        print_ops([op(mat, x["v"], "ready", url=up["url"], size=up["size"], file=os.path.basename(src), folder=not up["id"], **more)])
    last = {i["mat"]: r["v"] for r in vsp_review.full_versions(job) for i in r["items"]}
    if not bad and all((done.get(m) or {}).get("v") == v for m, v in last.items()):
        vsplib.set_stage(job, "review", "done", "wszystkie materiały zaakceptowane i na Dysku")
        vsplib.save_job(job)
        print("wszystkie materiały zaakceptowane i na Dysku: etap review zamknięty")
    if bad:
        sys.exit(1)
