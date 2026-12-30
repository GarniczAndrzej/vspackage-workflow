"""Second hook of a reel: the same reel twice, only the text on the hook board differs.

Hook A is the hook of the reel as before (reels.json "hook", chosen on the draft). Hook B is written or picked on the review
page (tab "Hook", on a draft "Tytuły") and saved in the page's db: hooks/<material> {mat, name, b: "line|second line", own}.

  vsp review JOB hooks [FILE] [--style DS]   db_list of the collection "hooks" saved to FILE -> review/hooks.json; without
                                 FILE shows what is waiting. --style: the design system of the board when the job's own one has no
                                 "title" (the same family only, as in titles).
  vsp render JOB --hook-b [--only m01] [--board m01=FILE]
                                 renders only the B files, each to the newest version of its reel: the picture with the other board, the sound copied
                                 from file A. A normal `vsp render` of a new version makes B by itself.
                                 --board: a finished board (ProRes 4444 with alpha, as long as the old layer) for reels whose hook
                                 is not a plain board of `vsp reels` (e.g. the card with the logo).
  vsp review JOB add FILE --mat m01 --hook-b   the B file made in Resolve or another editor.

In result.json the item of the material gets "hook_b": {"text", "file", "at"}; `build` puts it on the page, `final` on Drive.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

BOARD = re.compile(r"plansza hook", re.I)          # a layer that is only the hook board: redrawn here
GRAPHIC = "Karta z hookiem"                       # name on the page of a hook drawn by the graphics engine
CARD = re.compile(r"hook|\bkarta\b", re.I)         # a layer with the hook and something else: needs --board


def path(job):
    return os.path.join(job["_dir"], "review", "hooks.json")


def wanted(job, mat, name):
    """Text of hook B of a material (known by its id and name, like the choice on a draft), or None."""
    h = vsplib.load_json(path(job), {"items": {}})["items"].get(mat)
    return (h.get("b") or None) if h and h.get("name") == name else None


def missing(job):
    """[(version, item, text)]: the newest file of each material whose hook B is not rendered with the present text."""
    import vsp_review
    out = []
    for _, (r, it) in sorted(vsp_review.newest_items(job).items()):
        t = wanted(job, it["mat"], it["name"])
        if t and ((it.get("hook_b") or {}).get("text") != t or not os.path.exists(it["hook_b"]["file"])):
            out.append((r, it, t))
    return out


def layer(videos, a, b, label):
    """The hook layer between timeline frames a and b (extra.json "video"): (item, is it a plain board)."""
    here = [x for x in videos if a <= x["rec_in"] < b]
    for rx in (BOARD, CARD):
        x = next((x for x in here if rx.search(label(x))), None)
        if x:
            return x, rx is BOARD
    return None, False


def graphic(job, render, a, b):
    """The hook of a reel drawn by the graphics engine instead of a board in extra.json -> (piece of graphics/render.json, text) or (None, None)."""
    from vsp_layers import WHAT
    plan = vsplib.load_json(os.path.join(job["_dir"], "graphics", "plan.json"), {})
    items = {i["id"]: i for i in plan.get("items") or []}
    for p in (render or {}).get("pieces") or []:
        i = items.get(p["items"][0]) if a <= p["rec_in"] < b and len(p.get("items") or []) == 1 else None
        if i and WHAT.get(i.get("kind")) == "hook" and i.get("text"):
            return p, "|".join(str(i[k]) for k in ("text", "sub") if i.get(k))
    return None, None


def redraw(job, piece, text, fps):
    """The same graphic with the text of hook B: the page of the piece as it was built, only the two lines differ -> file."""
    src = os.path.join(job["_dir"], piece["dir"])
    page = open(os.path.join(src, "index.html"), encoding="utf-8").read()
    at = page.find('{"items": ')
    if at < 0:
        raise SystemExit("nie umiem zmienić tekstu w grafice %s" % piece["dir"])
    data, n = json.JSONDecoder().raw_decode(page[at:])
    one, _, two = text.partition("|")
    data["items"][0].update(text=one.strip(), sub=two.replace("|", " ").strip())
    i = data["items"][0]   # a longer line gets smaller pills: a plate is at most 1026 px wide (runtime.js), a capital about 0.58 em
    long = max(len(x) for y in (i["text"], i["sub"]) for x in y.split("|"))
    i["size"] = round(min(float(i.get("size") or 1), 1026 / (long * 0.58 * 60 + 98)), 3)
    page = page[:at] + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c") + page[at + n:]
    out = vsplib.render_file(vsplib.media_dir(job, "graphics"), "%s - karta z hookiem B" % vsplib.material_label(job, piece["rec_in"]),
                             vsplib.sha(piece["key"], page))
    if not os.path.exists(out):
        with tempfile.TemporaryDirectory(prefix="hook-b-", dir=os.path.join(job["_dir"], "graphics")) as tmp:
            d = os.path.join(tmp, piece["piece"])
            shutil.copytree(src, d)
            with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
                f.write(page)
            vsplib.hf_render_many([(piece["piece"] + "-b", d, out)], fps)
    if vsplib.frames_of(out)[0] != piece["frames"]:
        raise SystemExit("%s: inna liczba klatek niż w A" % os.path.basename(out))
    return out


def no_board(job, r, it):
    """True when the reel surely has no hook board (a reel may go without one): its text is nowhere and the layers of its
    version (when not known: of the job now) have none. A job without layers here (Resolve, another editor): False."""
    import vsp_check
    import vsp_render
    if it.get("hook") or it.get("hook_b") or text_a(job, it["mat"], it["name"], it):
        return False
    known = vsp_check.plan_of(job, r, it)
    extra = (known and known[1]) or vsplib.load_json(os.path.join(job["_dir"], "layers", "extra.json"), {})
    video = extra.get("video") or []
    return bool(video) and not layer(video, it["rec_in"], it["rec_out"], vsp_render.layer_label)[0]


def reel_of(job, name):
    data = vsplib.load_json(os.path.join(job["_dir"], "work", "reels.json"), {})
    reels = data.get("reels", []) if isinstance(data, dict) else []
    return next((r for r in reels if r.get("id") == (name.split() or [""])[0].lower()), {})


def text_a(job, mat, name, it=None):
    """Text of hook A, when it is known: written with the render, else from reels.json, else the choice on the draft."""
    if (it or {}).get("hook"):
        return it["hook"]
    r = reel_of(job, name)
    if r.get("hook"):
        return r["hook"]
    if it and it.get("rec_out"):
        g = graphic(job, vsplib.load_json(os.path.join(job["_dir"], "graphics", "render.json"), {}), it["rec_in"], it["rec_out"])[1]
        if g:
            return g
    c = vsplib.load_json(os.path.join(job["_dir"], "review", "choices.json"), {"items": {}})["items"].get(mat) or {}
    return c.get("text") if c.get("keep") and c.get("name") == name else None


def board(job, name, text, like):
    """The board of hook B at the place and with the length of board A (extra.json item `like`) -> file."""
    import vsp_reels
    py = vsp_reels.python("data")
    r = subprocess.run([py, os.path.join(vsp_reels.HERE, "hookb.py"), job["name"], "--name", name, "--text", text, "--like", like["file"],
                        "--frames", str(like["frames"]), "--split", str(like.get("split") or 0)], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("plansza B: %s" % ((r.stderr.strip() or r.stdout.strip()).splitlines() or ["?"])[-1])
    lines = r.stdout.strip().splitlines()
    for ln in lines[:-1]:
        print("  " + ln)
    return lines[-1]


def same_sound(it):
    """File B gets the sound of file A again (after --sound-only or --chain-in); the picture is copied."""
    b = (it.get("hook_b") or {}).get("file")
    if not b or not os.path.exists(b):
        return
    tmp = b + ".sound" + os.path.splitext(b)[1]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", b, "-i", it["file"], "-map", "0:v:0", "-map", "1:a:0", "-map_chapters", "-1",
                    "-c", "copy", "-movflags", "+faststart", tmp], check=True)
    os.replace(tmp, b)
    print("  hook B: ten sam dźwięk co w A")


def cmd_hooks(job, a):
    import vsp_review
    data = vsplib.load_json(path(job), {"items": {}})
    if a.style:
        vsp_review.title_style(job, a.style)   # refuses another brand
        data["style"] = a.style
    if a.file:
        data["items"] = {}
        for d in vsp_review.read_docs(a.file):
            if d.get("mat") and d.get("b"):
                data["items"][d["mat"]] = {k: d.get(k) for k in ("mat", "name", "b", "at", "by")}
    if a.file or a.style:
        vsplib.save_json(path(job), dict(data, job=job["name"], imported=vsplib.now()))
    vs = vsp_review.versions(job)
    if not vs:
        raise SystemExit("Brak wersji na stronie przeglądu")
    known = {it["mat"]: it["name"] for r in vs for it in r["items"]}
    for mat, h in sorted(data["items"].items()):
        if known.get(mat) != h["name"]:
            print("UWAGA: hook B do %s \"%s\" nie pasuje do żadnej rolki (jest: %s), pomijam" % (mat, h["name"], known.get(mat)), file=sys.stderr)
    full = vsp_review.full_versions(job)
    if not full:
        n = sum(1 for m, h in data["items"].items() if known.get(m) == h["name"])
        print("hooki B: %d; są tylko szkice, więc wersje B powstaną razem z pełnym renderem (vsp render)" % n)
        return
    todo = missing(job)
    for r, it, t in todo:
        print("%s %s v%d: hook B \"%s\" do renderu" % (it["mat"], it["name"], r["v"], t.replace("|", " / ")))
    newest = vsp_review.newest_items(job)
    for mat in sorted(m for m, h in data["items"].items() if m not in newest and known.get(m) == h["name"]):
        print("%s: hook B zapisany, ale ta rolka ma dopiero szkic; powstanie przy jej pełnym renderze" % mat)
    if not todo:
        print("hooki B: nic nie czeka na render")
        return
    if (job.get("workflow") or "resolve") == "hyperframes":
        print("dalej: vsp render %s --hook-b, vsp review %s build, publikacja plików z: vsp review %s files --hook-b" % ((job["name"],) * 3))
    else:
        print("dalej: ta sama rolka z drugą planszą w Resolve albo w edytorze, vsp review %s add PLIK --mat mNN --hook-b, build, files --hook-b" % job["name"])
    print("rolki już zaakceptowane: na koniec vsp review %s final wgra też wersję B" % job["name"])
