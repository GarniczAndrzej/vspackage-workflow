"""vsp review: rendered materials on a review page with markers, in the manner of frame.io.

The user gets finished material. The agent builds everything to the end, renders every material, and the user watches the renders and
leaves markers: a frame or a range (In/Out), a comment and optionally a drawing on the frame. They tell the
agent in the chat when they are ready. The agent fixes, renders a new version (v2, v3...) on the
same page and answers at every marker.

  vsp review JOB plan [--version N] [--only m01,m02] [--full | --master]
        materials of the timeline after readback (program parts: a reel, an Ads version, the episode; the name from the
        OG8 marker at its start) -> review/render_request.json for the next version. Workflow resolve: then in
        Resolve start_review_render / finish_review_render (resolve/review.py). Workflow hyperframes or editor:
        `vsp render JOB` (vsp_render.py) renders without Resolve.
        Long form: a job of kind episode or a
        material of LONG_S or more is rendered for the review at 720 px on the short side ("size" in the request);
        reels and Ads stay at the timeline's size. --full: the review at the timeline's size anyway.
        --master (after `accept`): the master at the timeline's size, from the accepted timeline, into
        review/renders/master/ (not a version of the page); then the same render as above.
  vsp review JOB plan --draft [--only m01,m02] [--note TEXT]
        the draft before the full render: the cut reel with sound, framing and color at 720 px, without captions and graphics;
        then `vsp render JOB`, `titles`, `build`. A draft is an ordinary version vN with "draft": true (render_request,
        result.json, data.json). Later `plan` takes only the reels the user chose on it (--only: exactly these).
        --layers: the draft with captions, the layers of extra.json (logo) and the full mix (vsp mix). Always on when the
        design system has "draft": {"layers": true}, also when the titles are chosen after a
        round of notes
  vsp review JOB titles FILE  title variants shown over the draft, FILE = {"skill":
        "podcast-thumbnail-copy", "style": DESIGN_SYSTEM | {...}, "items": {"m01":
        ["line|second line", ...], "m02": {"titles": [...], "top": 0.615}}} -> review/titles.json (materials not in FILE
        keep theirs). "skill" is required: the titles come from that skill, run on the transcript of the cut reel. "style" may name only a design system of the
        job's family (itself, its parent or its child). Without "style": "title" from the job's design system (system.json), pixels at 1080 px width:
        {bg, ink, font (file), size, line, pad_x, pad_y, radius, top (part of the height), seconds}.
  vsp review JOB choices FILE [--fail TEXT]   what was chosen on the draft (db_list collection "choices" saved to FILE) ->
        review/choices.json: the title of every reel, rejected reels, reels without a decision; prints the db_write
        entries that show "powstaje pełny plik" at the chosen reels (--fail: why the full render could not be made).
  vsp review JOB hooks [FILE] [--style DS]   second hook of a reel: the texts from the page (db_list of the collection
        "hooks" saved to FILE) -> review/hooks.json and what waits for a render (vsp_hooks.py)
  vsp review JOB add FILE [--mat m01] [--name NAZWA] [--version N] [--hook-b]
        workflow editor (another editor renders): registers a finished file as material MAT of version N (default:
        the newest version, or 1) in review/renders/vN/result.json; the time on the timeline comes from
        render_request.json when there is one (else 0).
  vsp review JOB build [--note TEXT]
        every version in review/renders/v*/result.json -> light H.264 copies (720 px on the short side, pieces of
        2 min for long material) in review/site/media/, review/site/data.json and index.html (review/template.html).
        The newest version goes through `vsp check` first: a material with an error stays off the page.
  vsp review JOB dl          files to download from the page for the newest version (the "Pobierz" button): the
                             original render (copied when it fits the 32 MiB file limit of an artifact), 1080p when
                             the original is larger, 720p and 480p -> review/site/dl/, v.dl in data.json. `build` does
                             it too (unless --no-dl); `dl` alone does not touch the stages of the job.
  vsp review JOB files       [{as, path}] of review/site for publish_files (only the files of the newest version
                             with --new; only the files with hook B with --hook-b; first publish: all)
  vsp review JOB import FILE markers from the page's db (db_list collection "markers", saved to FILE as JSON: the
                             raw lines of db_list, a list of documents or a list of markers) -> review/markers.json;
                             prints the open ones with the timeline time and what is in the frame there (caption,
                             graphics, zoom, stock, sound) so each note maps to a fix.
  vsp review JOB frame ID    the marker's frame from the full-quality render with its drawing on top ->
                             review/frames/ID.png (Read it to see what the user drew)
  vsp review JOB done ID "odpowiedź" [--v N]   marks a marker done locally and prints the db_write op for it
  vsp review JOB progress [--start TEXT --steps "A|B|C" --mins "10|5|40" [--marks id,id]] [--step N] [--left MIN]
                          [--note TEXT] [--done | --fail TEXT]
                             progress of the agent's work for the strip on the page: keeps review/progress.json and
                             prints one db_write op (a new document progress/<id> each time, so no version is needed).
                             Minutes left: --mins is the
                             estimate per step, --left corrects the total; a running counter (vsp render) measures its
                             own pace. Real times of finished works are shown at the next --start.
                             The page sees only what was written with db_write: repeat it at every step and every few
                             minutes of a long render (without options: the current state with a fresh counter; `vsp render`
                             counts its materials here).
  vsp review JOB accept      the user has no more notes: stage review done
  vsp review JOB accepts [FILE] [--chat m01,m02|all] | final [--fail TEXT]
                             accepts given with the title on the draft, with the button of the page or in the chat: full quality of the accepted materials, Google Drive, the
                             link back on the page (vsp_accept.py)

Publishing (agent): first time `publish_files` with the list from `files` (title "Przegląd <job>"), then
declare_capabilities {"db": {}, "comments": {}, "user": {"scopes": ["profile"]}, "downloads": true,
"sample": {"images": true}} (the page saves markers in db collection markers, one document per marker, with the
author's user id in `by`; "Akceptuj" sends one comment to Claude; "Pobierz" saves the v.dl files;
"Okładka" saves a frame as PNG and asks Claude to propose frames with a good face). `vsp job set JOB review_url URL` and the slug
`vsp job set JOB review_slug SLUG`. A new version: `build`, publish_files with slug, base_version and `files --new`
(patch mode keeps the older versions' media).
"""
import argparse
import base64
import datetime
import glob
import shutil
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402
import vsp_check  # noqa: E402
import vsp_hooks  # noqa: E402

TEMPLATE = os.path.join(vsplib.ROOT, "review", "template.html")
SHORT = 720            # px on the short side of the review copy
LONG_S = 180.0         # a material this long (s) or a job of kind episode is long form: review render at SHORT, master after accept
CHUNK_S = 120.0        # long material: pieces of 2 min (each far below the 32 MiB file limit of an artifact)
CRF, MAXRATE = "26", 1800   # kb/s; many materials get less (review_rate)
MINRATE = 600
FILE_LIMIT = 31 * 2**20   # an artifact file is at most 32 MiB
SITE_LIMIT = 240 * 2**20  # one artifact version holds at most 256 MiB in all: older versions' review copies make room
COVER_SHARE = 0.35            # part of SITE_LIMIT kept for the cover layers of the newest version
COVER_TIERS = [None, "29", "31", "34"]   # cover layers: as rendered, else encoded again with this CRF when they do not fit
DL = [("1080p", 1080, "19", "160k"), ("720p", 720, "21", "128k"), ("480p", 480, "24", "96k")]


def rdir(job, *parts):
    d = os.path.join(job["_dir"], "review", *parts)
    os.makedirs(d, exist_ok=True)
    return d


# ---------- materials of the timeline ----------

def materials(job, rb):
    """[{id, name, rec_in, rec_out}] in timeline frames: the program parts (vsplib.program_parts) with the name from
    the OG8 marker at their start (its note, else its name), else from the cut plan, else the job title."""
    parts = vsplib.program_parts(rb)
    marks = sorted(rb.get("markers") or [], key=lambda m: m["frame"])
    plan_p = os.path.join(job["_dir"], "cut", "cut_plan.json")
    segs = vsplib.load_json(plan_p)["segments"] if os.path.exists(plan_p) else []
    out = []
    for n, (a, b) in enumerate(parts, 1):
        name = None
        mk = next((m for m in marks if a - 2 <= m["frame"] <= a + 2), None)
        if mk:
            name = (mk.get("note") or "").strip() or (mk.get("name") or "").strip()
        if not name:
            s = next((s for s in segs if a <= s.get("rec_in", -1) < b and (s.get("title") or s.get("version"))), None)
            name = s and (s.get("version") or s.get("title"))
        if not name:
            name = (job.get("title") or job["name"]) if len(parts) == 1 else "Materiał %d" % n
        out.append({"id": "m%02d" % n, "name": name.splitlines()[0][:90], "rec_in": a, "rec_out": b})
    return out


def versions(job):
    out = []
    for p in sorted(glob.glob(os.path.join(job["_dir"], "review", "renders", "v*", "result.json"))):
        r = vsplib.load_json(p)
        r["_dir"] = os.path.dirname(p)
        out.append(r)
    return sorted(out, key=lambda r: r["v"])


def full_versions(job):
    """Versions that are finished material (not drafts): downloads, cover layers and Drive are only for them."""
    return [r for r in versions(job) if not r.get("draft")]


def newest_items(job):
    """{mat: (version, item)}: the newest finished file of each material. They may come from different versions: a round of
    fixes can render single reels."""
    return {it["mat"]: (r, it) for r in full_versions(job) for it in r["items"]}


def next_version(job):
    vs = versions(job)
    return (vs[-1]["v"] + 1) if vs else 1


def is_long_form(job, mats, fps):
    return job.get("kind") == "episode" or any((m["rec_out"] - m["rec_in"]) / float(fps) >= LONG_S for m in mats)


def review_size(W, H, short=SHORT):
    """The timeline's size with the short side at `short` px (even numbers); never larger than the timeline."""
    k = min(1.0, short / float(min(W, H)))
    return [int(round(W * k / 2)) * 2, int(round(H * k / 2)) * 2]


# ---------- the draft: titles to choose from and the user's choice ----------

DRAFT_KBPS = 4000      # cap of a draft's picture (720 px); many reels get less, so that the version fits the page
LINE_WARN = 28         # characters in a line of a title: longer lines rarely fit the board
TITLE_DEFAULT = {"bg": "#ffffff", "ink": "#141416", "size": 58, "line": 66, "pad_x": 48, "pad_y": 40, "radius": 28, "top": 0.58}


def draft_versions(job):
    """{material id: (v, name)} of its newest draft."""
    return {it["mat"]: (r["v"], it["name"]) for r in versions(job) if r.get("draft") for it in r["items"]}


def decisions(job):
    """{material id: "keep" | "reject" | None (not decided)} for the materials with a draft. A choice counts only for the
    newest draft of the material and for the same reel (its name): after a change of the cut the ids may move."""
    items = vsplib.load_json(os.path.join(job["_dir"], "review", "choices.json"), {"items": {}})["items"]
    out = {}
    for mid, (v, name) in draft_versions(job).items():
        c = items.get(mid)
        ok = c and c.get("v") == v and c.get("name") == name
        out[mid] = {True: "keep", False: "reject"}.get(c.get("keep")) if ok else None
    return out


def by_name(job):
    """{reel name: decision}: a reel is known by its name, because its id is its place on the timeline."""
    dec = decisions(job)
    return {name: dec[mid] for mid, (_, name) in draft_versions(job).items()}


def wanted_pieces(job, pieces, fps):
    """Pieces of a layer (captions, graphics) without those that lie wholly in reels rejected on the draft: they are not
    rendered. The materials are taken from the current readback, so the spans follow the cut."""
    out = {n for n, d in by_name(job).items() if d == "reject"}
    if not out:
        return pieces
    rb = vsplib.load_readback(job)
    k = float(fps) / float(rb["fps"])
    spans = [(m["rec_in"] * k, m["rec_out"] * k) for m in materials(job, rb) if m["name"] in out]
    left = [p for p in pieces if not any(a - 1 <= p["rec_in"] and p["rec_in"] + p["frames"] <= b + 1 for a, b in spans)]
    if len(left) < len(pieces):
        print("pomijam %d kawałków z rolek odrzuconych na szkicu" % (len(pieces) - len(left)))
    return left


TITLE_SKILL = "podcast-thumbnail-copy"


def same_family(job, name):
    """A title in the look of another brand misleads."""
    own = None if vsplib.is_no_ds(job) else job.get("design_system")
    if not own or not vsplib.ds_exists(own):
        return False
    return name == own or vsplib.load_ds(own).get("extends") == name or vsplib.load_ds(name).get("extends") == own


def title_style(job, given=None):
    """The look of the titles over the draft; the font goes to the page as base64 (page: FontFace)."""
    if isinstance(given, str):
        if not vsplib.ds_exists(given):
            raise SystemExit("titles: nie ma design systemu %s" % given)
        if not same_family(job, given):
            raise SystemExit("titles: styl %s jest z innego design systemu niż job (%s)" % (given, job.get("design_system") or "bez design systemu"))
        ds = vsplib.load_ds(given)
        given = ds.get("title") or {}
    else:
        name = None if vsplib.is_no_ds(job) else job.get("design_system")
        ds = vsplib.job_ds(job) if vsplib.is_no_ds(job) else vsplib.load_ds(name) if name and vsplib.ds_exists(name) else {}
        given = dict((ds or {}).get("title") or {}, **(given or {}))
    st = dict(TITLE_DEFAULT, **given)
    f = st.pop("font", None)
    if f:
        dirs = [job["_dir"], (ds or {}).get("_dir")] + ([vsplib.ds_dir(ds["extends"])] if (ds or {}).get("extends") else [])
        path = next((p for p in [os.path.expanduser(f)] + [os.path.join(d, f) for d in dirs if d] if os.path.isfile(p)), None)
        if path:
            with open(path, "rb") as fh:
                st["font_data"] = base64.b64encode(fh.read()).decode()
        else:
            print("UWAGA: nie ma kroju tytułu %s, strona pokaże krój zastępczy" % f, file=sys.stderr)
    return st


def cmd_titles(job, a):
    data = vsplib.load_json(a.file)
    if data.get("skill") != TITLE_SKILL:
        raise SystemExit("titles: tytuły powstają skillem %s na transkrypcji pociętej rolki (RL12). Uruchom go i wpisz w pliku \"skill\": \"%s\"" % (TITLE_SKILL, TITLE_SKILL))
    path = os.path.join(rdir(job), "titles.json")
    old = vsplib.load_json(path, {"items": {}})
    mats = {m["id"]: m for m in materials(job, vsplib.load_readback(job))}
    for mid, x in data["items"].items():
        x = x if isinstance(x, dict) else {"titles": x}
        if mid not in mats:
            raise SystemExit("titles: nie ma materiału %s (są: %s)" % (mid, ", ".join(mats)))
        ts = x.get("titles")
        if not isinstance(ts, list) or not 1 <= len(ts) <= 4 or not all(isinstance(t, str) and t.strip() for t in ts):
            raise SystemExit("titles %s: od 1 do 4 niepustych tytułów (zwykle 3)" % mid)
        for t in ts:
            lines = t.split("|")
            if len(lines) > 2 or max(len(x.strip()) for x in lines) > LINE_WARN:
                print("UWAGA %s: \"%s\" ma %d linie, najdłuższa %d znaków (plansza: 2 linie, ok. %d znaków)"
                      % (mid, t, len(lines), max(len(x.strip()) for x in lines), LINE_WARN))
        old["items"][mid] = dict(x, name=mats[mid]["name"])
    if data.get("style") is not None:
        old["style"] = data["style"]
    title_style(job, old.get("style"))
    vsplib.save_json(path, old)
    miss = [m for m in mats if m not in old["items"]]
    print("tytuły: %d rolek%s; dalej: vsp review %s build" % (len(old["items"]), ", bez tytułów: " + ", ".join(miss) if miss else "", job["name"]))


def add_titles(job, data):
    """Titles of the drafts -> version["titles"] and data["title_style"]."""
    t = vsplib.load_json(os.path.join(job["_dir"], "review", "titles.json"), {"items": {}})
    used = False
    for m in data["materials"]:
        v = next((v for v in reversed(m["versions"]) if v.get("draft")), None)
        x = t["items"].get(m["id"])
        if not v:
            continue
        if x and x.get("name") != m["name"]:
            print("UWAGA %s: tytuły były do rolki \"%s\", teraz to \"%s\": vsp review %s titles od nowa" % (m["id"], x.get("name"), m["name"], job["name"]))
            x = None
        if not x:
            print("UWAGA %s: szkic bez tytułów do wyboru" % m["id"])
            continue
        v["titles"] = x["titles"]
        if x.get("top") is not None:
            v["title_top"] = x["top"]
        used = True
    # finished reels: the page shows hook B on the picture before it is rendered, but only in the look of the job's brand
    style = t.get("style") or vsplib.load_json(os.path.join(job["_dir"], "review", "hooks.json"), {}).get("style")
    own = (vsplib.job_ds(job) if vsplib.is_no_ds(job) else vsplib.load_ds(job["design_system"]) if vsplib.ds_exists(job.get("design_system") or "") else None) or {}
    if used or style or own.get("title"):
        data["title_style"] = title_style(job, style)


def cmd_choices(job, a):
    drafts, items = draft_versions(job), {}
    for c in read_docs(a.file):
        if c.get("mat") in drafts:
            items[c["mat"]] = {k: c.get(k) for k in ("mat", "name", "v", "keep", "accept", "title", "text", "at", "by")}
    vsplib.save_json(os.path.join(rdir(job), "choices.json"), {"job": job["name"], "imported": vsplib.now(), "items": items})
    dec = decisions(job)
    for mid in sorted(dec):
        c = items.get(mid) or {}
        print("%s %s: %s" % (mid, drafts[mid][1], {"keep": "tytuł \"%s\"" % c["text"] if c.get("text") else "zostaje", "reject": "ODRZUCONA"}.get(
            dec[mid], "wybór dotyczy innego szkicu albo innej rolki" if c.get("keep") is not None else "bez decyzji")))
    n = {k: sum(1 for d in dec.values() if d == k) for k in ("keep", "reject", None)}
    print("wybrane: %d, odrzucone: %d, bez decyzji: %d" % (n["keep"], n["reject"], n[None]))
    import vsp_accept
    todo = picked(job, dec)
    vsp_accept.print_ops([vsp_accept.op(m, drafts[m][0], "fail", note=a.fail[:200]) if a.fail else vsp_accept.op(m, drafts[m][0], "render") for m in todo])
    if a.fail:
        return
    if n["keep"] and not todo:
        print("wszystkie wybrane rolki mają już pełny render")
    if todo:
        print("do pełnego renderu: %s" % ", ".join(todo))
        print("drugie hooki (kolekcja hooks): vsp review %s hooks PLIK" % job["name"])
        print("dalej: wybrane tytuły do grafik (linie rozdziela |), napisy i warstwy, potem vsp review %s plan (bierze tylko wybrane rolki), render, build, publikacja" % job["name"])
        print("na koniec: vsp review %s accepts (akcept ze szkicu liczy się dla gotowej wersji) i final" % job["name"])


def picked_accepts(job):
    """Accepts given with the title on the draft: {material id: accept of the first finished version after it}. A reel with notes on that draft was changed since, so it waits for its own accept. The page
    counts the same way (pickedFor in template.html)."""
    items = vsplib.load_json(os.path.join(job["_dir"], "review", "choices.json"), {"items": {}})["items"]
    notes = {(m.get("mat"), m.get("v")) for m in vsplib.load_json(os.path.join(job["_dir"], "review", "markers.json"), {"items": []})["items"]}
    dec, out = decisions(job), {}
    for mid, (v, name) in draft_versions(job).items():
        c = items.get(mid) or {}
        first = next((r["v"] for r in full_versions(job) if r["v"] > v and any(i["mat"] == mid and i["name"] == name for i in r["items"])), None)
        if dec.get(mid) == "keep" and c.get("accept") and first and (mid, v) not in notes:
            out[mid] = {"mat": mid, "name": name, "v": first, "at": c.get("at"), "by": c.get("by"), "who": ""}
    return out


def picked(job, dec):
    """Reels chosen on the draft whose full render, newer than that draft, is not there yet: [material id]. By name: ids may move."""
    full = {}
    for r in full_versions(job):
        for it in r["items"]:
            full[it["name"]] = r["v"]
    return [m for m, (v, name) in sorted(draft_versions(job).items()) if dec.get(m) == "keep" and full.get(name, 0) < v]


def chosen(job, mats):
    """The materials for the full render: all without a draft and those the user chose on it."""
    dec = by_name(job)
    out = [m for m in mats if dec.get(m["name"], "keep") == "keep"]
    for what, k in (("odrzucone na szkicu", "reject"), ("bez decyzji na szkicu", None)):
        x = [m["id"] for m in mats if m["name"] in dec and dec[m["name"]] == k]
        if x:
            print("pomijam %s: %s" % (what, ", ".join(x)))
    x = [m["id"] for m in out if m["name"] not in dec]
    if dec and x:
        print("UWAGA: bez szkicu (nowa rolka albo zmieniona nazwa), a wchodzą do renderu: %s" % ", ".join(x))
    if not out:
        raise SystemExit("Użytkownik nie wybrał jeszcze żadnej rolki ze szkicu: db_list kolekcji choices do pliku i vsp review %s choices PLIK" % job["name"])
    return out


def draft_layers(job):
    """Does the design system of the reels ("style" of work/reels.json, else the job's own) want captions and the mix on a draft?"""
    if vsplib.is_no_ds(job):
        ds = vsplib.job_ds(job)
    else:
        style = vsplib.load_json(os.path.join(job["_dir"], "work", "reels.json"), {}).get("style")
        name = style if isinstance(style, str) else job.get("design_system")
        ds = vsplib.load_ds(name) if name and vsplib.ds_exists(name) else {}
    return bool(((ds or {}).get("draft") or {}).get("layers"))


def cmd_plan(job, a):
    rb = vsplib.load_readback(job)
    mats = materials(job, rb)
    if a.only:
        keep = set(a.only.split(","))
        mats = [m for m in mats if m["id"] in keep]
    elif a.draft:
        dec = by_name(job)
        mats = [m for m in mats if dec.get(m["name"]) != "reject"]
    else:
        mats = chosen(job, mats)
    long_form = is_long_form(job, mats, rb["fps"])
    if a.master:
        import vsp_accept
        vs = versions(job)
        v = a.version or (vs[-1]["v"] if vs else 1)
        if job["stages"].get("review", {}).get("status") != "done" and not (a.only and vsp_accept.is_accepted(job, a.only.split(","), v)):
            raise SystemExit("Master dopiero po akcepcie użytkownika: vsp review %s accepts PLIK (przycisk na stronie) albo accept (całość)" % job["name"])
        out = rdir(job, "renders", "master")
    else:
        v = a.version or next_version(job)
        out = rdir(job, "renders", "v%d" % v)
    wf = job.get("workflow") or "resolve"
    timeline = (job["resolve"].get("layers_timeline") or job["resolve"].get("cut_timeline") or rb["timeline"]) if wf == "resolve" else None
    if a.master and wf == "resolve":   # the accepted version's own timeline and places: newer versions may have moved on
        r = next((r for r in vs if r["v"] == v), {})
        timeline, at = r.get("timeline") or timeline, {i["mat"]: i for i in r.get("items", [])}
        mats = [dict(m, **{k: at[m["id"]][k] for k in ("name", "rec_in", "rec_out")}) if m["id"] in at else m for m in mats]
    W, H = rb.get("width") or vsplib.fmt_size(vsplib.fmt_of_rb(job, rb))[0], rb.get("height") or vsplib.fmt_size(vsplib.fmt_of_rb(job, rb))[1]
    size = review_size(W, H) if a.draft else [W, H] if (a.master or a.full or not long_form) else review_size(W, H)
    req = {"job": job["name"], "v": v, "workflow": wf, "timeline": timeline, "fps": rb["fps"], "out_dir": out,
           "note": a.note or "", "materials": mats, "created": vsplib.now(), "size": size, "timeline_size": [W, H],
           "master": bool(a.master), "long_form": long_form, "draft": bool(a.draft), "layers": bool(a.draft and (a.layers or draft_layers(job)))}
    if a.draft:
        dur = sum(m["rec_out"] - m["rec_in"] for m in mats) / float(rb["fps"])
        req["kbps"] = int(max(MINRATE, min(DRAFT_KBPS, SITE_LIMIT * 8 / 1000.0 / max(dur, 1.0) - 128)))
    vsplib.save_json(os.path.join(job["_dir"], "review", "render_request.json"), req)
    print("%s: %d materiałów (%s, %dx%d%s) -> %s" % ("master v%d" % v if a.master else "szkic v%d" % v if a.draft else "v%d" % v, len(mats), wf, size[0], size[1],
                                                 ", long form: przegląd 720p, master po akcepcie" if long_form and not a.master and not a.draft and size != [W, H] else "",
                                                 out))
    for m in mats:
        print("  %s %s  %s-%s (%.1f s)" % (m["id"], m["name"], vsplib.tc(m["rec_in"] / rb["fps"], rb["fps"]),
                                          vsplib.tc(m["rec_out"] / rb["fps"], rb["fps"]), (m["rec_out"] - m["rec_in"]) / rb["fps"]))
    then = "master gotowy (bez strony przeglądu)" if a.master else "vsp review %s build" % job["name"]
    if a.draft:
        print("dalej: vsp render %s  (szkic bez Resolve), vsp review %s titles PLIK (3 tytuły na rolkę), vsp review %s build" % ((job["name"],) * 3))
    elif wf == "resolve":
        print("dalej w Resolve (timeline %s):\n  exec(open(\"%s\").read()); result = start_review_render(resolve, \"%s\")"
              "\n  potem finish_review_render(resolve, \"%s\") aż done, i: %s"
              % (timeline, os.path.join(vsplib.ROOT, "resolve", "review.py"), os.path.join(job["_dir"], "job.json"), os.path.join(job["_dir"], "job.json"), then))
    else:
        print("dalej: vsp render %s  (bez Resolve), potem %s" % (job["name"], then))
    if not a.master:
        vsplib.set_stage(job, "render", "running", "v%d: %d materiałów" % (v, len(mats)))
        vsplib.save_job(job)


# ---------- the page ----------

def parts(v):
    """A material version on the page and, when it has one, its second file with hook B (the same fields: chunks, dl)."""
    return [v] + ([v["hook_b"]] if v.get("hook_b") else [])


def item_b(it):
    """The item of the second file of a material (hook B), as if it were a material of its own; None without one."""
    b = it.get("hook_b")
    return dict(it, mat=it["mat"] + "b", file=b["file"], file_t0=0.0) if b and os.path.exists(b["file"]) else None


def review_rate(r):
    """Bitrate cap (kb/s) of version r's review copies: all its materials and their cover layers must fit one page
    (27 reels: 175 MB of copies and 180 MB of layers did not)."""
    dur = sum((it["rec_out"] - it["rec_in"]) * (2 if item_b(it) else 1) for it in r["items"]) / float(r["fps"])
    if r.get("draft"):   # already rendered under the cap from plan --draft
        return DRAFT_KBPS
    share = 1.0 - (COVER_SHARE if os.path.isdir(os.path.join(r["_dir"], "covers")) else 0.0)
    return int(max(MINRATE, min(MAXRATE, SITE_LIMIT * share * 8 / 1000.0 / max(dur, 1.0) - 128)))   # 128: the sound


def light_copy(src, dst_base, t0, dur, short=SHORT, rate=MAXRATE):
    """H.264 copies of src from t0 for dur seconds, in pieces of CHUNK_S: [(file, t0 in material, dur)]. A copy made
    before with a clearly higher bitrate than `rate` is made again."""
    info = vsplib.ffprobe(src)["video"]
    w, h = info["width"], info["height"]
    scale = "scale=%d:-2" % short if w <= h else "scale=-2:%d" % short
    pieces, k, t = [], 0, 0.0
    while t < dur - 1e-3:
        d = min(CHUNK_S, dur - t)
        if dur - t - d < 10.0:   # no piece shorter than 10 s at the end
            d = dur - t
        out = "%s-%d.mp4" % (dst_base, k)
        heavy = rate < MAXRATE and os.path.exists(out) and os.path.getsize(out) * 8 / 1000.0 / d > 1.2 * (rate + 128)
        if heavy or not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(src):   # a re-render of the same version
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % (t0 + t), "-t", "%.3f" % d, "-i", src,
                            "-vf", scale, "-c:v", "libx264", "-preset", "veryfast", "-crf", CRF, "-maxrate", "%dk" % rate,
                            "-bufsize", "%dk" % (2 * rate), "-pix_fmt", "yuv420p", "-g", "25", "-c:a", "aac", "-b:a", "128k",
                            "-movflags", "+faststart", out + ".part.mp4"], check=True)
            os.replace(out + ".part.mp4", out)
        pieces.append((out, round(t, 3), round(vsplib.ffprobe(out)["duration"], 3)))
        t += d
        k += 1
    return pieces


def draft_copy(src, dst_base, dur):
    """A draft is rendered for the page: copied as it is; a file over the limit of an artifact goes through light_copy."""
    if os.path.getsize(src) > FILE_LIMIT:
        return light_copy(src, dst_base, 0.0, dur)
    out = dst_base + "-0.mp4"
    if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(src):
        shutil.copyfile(src, out + ".part")
        os.replace(out + ".part", out)
    return [(out, 0.0, round(vsplib.ffprobe(out)["duration"], 3))]


def add_descriptions(job, mats):
    """Opisy do publikacji: review/opisy.json {id: {name, v, yt_t, yt, ig_t, ig}} (_t = tytuł) -> material["desc"], zakładka "Opis".
    v = wersja, do której opis powstał; nowsza wersja materiału daje ostrzeżenie tutaj i na stronie."""
    p = os.path.join(job["_dir"], "review", "opisy.json")
    if not os.path.exists(p):
        return
    for mid, d in vsplib.load_json(p).items():
        m = mats.get(mid)
        if not m:
            print("UWAGA opisy.json: brak materiału %s (%s)" % (mid, d.get("name")))
            continue
        if d.get("name") != m["name"]:
            print("UWAGA opisy.json %s: opis do \"%s\", materiał to \"%s\"" % (mid, d.get("name"), m["name"]))
        last = m["versions"][-1]["v"]
        if d["v"] < last:
            print("UWAGA opisy.json %s: opis do v%d, materiał ma v%d (sprawdź tekst i podnieś v)" % (mid, d["v"], last))
        m["desc"] = {k: d[k] for k in ("v", "yt_t", "yt", "ig_t", "ig") if d.get(k)}


def cmd_build(job, a):
    vs = versions(job)
    if not vs:
        raise SystemExit("Brak renderów (review/renders/v*/result.json): vsp review %s plan, potem render" % job["name"])
    site = rdir(job, "site")
    media = rdir(job, "site", "media")
    fps = vs[-1]["fps"]
    newest = {mat: r["v"] for mat, (r, _) in newest_items(job).items()}
    mats, tops = {}, vsplib.load_json(os.path.join(job["_dir"], "review", "titles.json"), {"items": {}})["items"]
    vsp_check.run(job, vs[-1])
    stop = {r["v"]: vsp_check.held(r) for r in vs}   # empty unless config.json "check" has "block"
    if stop[vs[-1]["v"]] >= {it["mat"] for it in vs[-1]["items"]}:
        vsp_check.summary(job, vs[-1])
        raise SystemExit("v%d: żaden materiał nie przeszedł kontroli, strona bez zmian" % vs[-1]["v"])
    for r in vs:
        rate = review_rate(r) if r is vs[-1] else MAXRATE   # older versions make room in prune
        if rate < MAXRATE:
            print("v%d: kopie do przeglądu do %d kb/s, żeby wersja zmieściła się na stronie" % (r["v"], rate))
        for it in r["items"]:
            if it["mat"] in stop[r["v"]]:
                continue
            if not os.path.exists(it["file"]):
                raise SystemExit("v%d %s: brak pliku %s" % (r["v"], it["mat"], it["file"]))
            dur = (it["rec_out"] - it["rec_in"]) / float(r["fps"])
            pieces = draft_copy(it["file"], os.path.join(media, "%s-v%d" % (it["mat"], r["v"])), dur) if r.get("draft") else light_copy(it["file"], os.path.join(media, "%s-v%d" % (it["mat"], r["v"])), it.get("file_t0", 0.0), dur, rate=rate)
            info = vsplib.ffprobe(it["file"])["video"]
            m = mats.setdefault(it["mat"], {"id": it["mat"], "name": it["name"], "w": info["width"], "h": info["height"],
                                            "rec_in": it["rec_in"], "versions": []})
            m["name"], m["rec_in"] = it["name"], it["rec_in"]   # the newest version names the material
            m["versions"].append({"v": r["v"], "dur": round(dur, 3), "note": r.get("note") or "", "created": r.get("created"),
                                  "source": r.get("source"), "rec_in": it["rec_in"], **({"draft": True} if r.get("draft") else {}),
                                  "chunks": [{"src": os.path.relpath(p, site), "t0": t0, "dur": d} for p, t0, d in pieces]})
            if not r.get("draft"):
                hook = vsp_hooks.text_a(job, it["mat"], it["name"], it) if r["v"] == newest[it["mat"]] else it.get("hook")
                top = next((x["top"] for x in [tops.get(it["mat"]) or {}] if x.get("top") is not None and x.get("name") == it["name"]), None)
                m["versions"][-1].update({k: x for k, x in (("hook", hook), ("title_top", top)) if x is not None})
                if r["v"] == newest[it["mat"]] and vsp_hooks.no_board(job, r, it):
                    m["versions"][-1]["no_board"] = True   # nothing to swap: the page does not offer hook B
                b = item_b(it)
                if b:
                    copies = light_copy(b["file"], os.path.join(media, "%s-v%d" % (b["mat"], r["v"])), 0.0, dur, rate=rate)
                    m["versions"][-1]["hook_b"] = {"text": it["hook_b"]["text"], "chunks": [{"src": os.path.relpath(p, site), "t0": t0, "dur": d} for p, t0, d in copies]}
            chk = vsp_check.for_page(r, it["mat"])
            if chk:
                m["versions"][-1]["check"] = chk
            print("v%d %s %s: %d plik(ów)" % (r["v"], it["mat"], it["name"], len(pieces)), flush=True)
    # transcript of the newest version of each material: the timeline words after readback, in seconds from the material's start
    rb_path = os.path.join(job["_dir"], "cut", "readback.json")
    if os.path.exists(rb_path):
        rb = vsplib.load_json(rb_path)
        tw = vsplib.timeline_words(rb)
        for m in mats.values():
            v = m["versions"][-1]
            t0, t1 = v["rec_in"] / float(rb["fps"]), v["rec_in"] / float(rb["fps"]) + v["dur"]
            v["words"] = [{"w": w["w"], "t": w["t"], "s": round(w["s"] - t0, 3), "e": round(w["e"] - t0, 3)}
                          for w in tw if t0 <= (w["s"] + w["e"]) / 2 < t1]
    add_descriptions(job, mats)
    if not vs[-1].get("draft"):   # full renders are there: reels rejected on the draft leave the page
        for mid, d in decisions(job).items():
            if d == "reject" and mid in mats and all(v.get("draft") for v in mats[mid]["versions"]):
                del mats[mid]
    data = {"job": job["name"], "title": job.get("title") or job["name"], "fps": fps, "built": vsplib.now(),
            "workflow": job.get("workflow") or "resolve", "thread": job.get("review_thread"), "materials": sorted(mats.values(), key=lambda m: m["id"])}
    add_titles(job, data)
    if not a.no_dl:
        add_downloads(job, data, site)
    else:
        add_covers(job, data, site)
        prune(data, site)
    vsplib.save_json(os.path.join(site, "data.json"), data)
    with open(TEMPLATE, encoding="utf-8") as f:
        page = f.read().replace("<title>Przegląd VSP</title>",
                                "<title>Przegląd %s</title>" % (job.get("title") or job["name"]).replace("<", ""), 1)
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    size = sum(os.path.getsize(os.path.join(media, f)) for f in os.listdir(media))
    print("%s: %d materiałów, wersje %s, media %.0f MB" % (site, len(mats), ", ".join("v%d" % r["v"] for r in vs), size / 1e6))
    vsplib.set_stage(job, "render", "done", "v%d wyrenderowane" % vs[-1]["v"])
    bad = vsp_check.summary(job, vs[-1])
    vsplib.set_stage(job, "review", "waiting", "v%d na stronie przeglądu: użytkownik zostawia markery%s" % (
        vs[-1]["v"], "; do poprawki po kontroli: %s" % ", ".join(bad) if bad else ""))
    vsplib.save_job(job)


def downloads(job, r, site):
    """Download files of version r for the page: {mat: [{q, label, src, size}]}. The original is copied as it is when it
    is exactly the material and fits FILE_LIMIT; else a full-quality encode stands in for it."""
    out_dir = os.path.join(site, "dl")
    os.makedirs(out_dir, exist_ok=True)
    res = {}
    for it in r["items"]:
        src = it["file"]
        info = vsplib.ffprobe(src)
        w, h = info["video"]["width"], info["video"]["height"]
        dur = (it["rec_out"] - it["rec_in"]) / float(r["fps"])
        t0 = it.get("file_t0", 0.0)
        base = os.path.join(out_dir, "%s-v%d" % (it["mat"], r["v"]))
        lst = []

        def enc(path, short, crf, ab):
            if not os.path.exists(path) or os.path.getmtime(path) < os.path.getmtime(src):
                vf = ["-vf", ("scale=%d:-2" % short if w <= h else "scale=-2:%d" % short)] if short else []
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % t0, "-t", "%.3f" % dur, "-i", src] + vf +
                               ["-c:v", "libx264", "-preset", "medium", "-crf", crf, "-pix_fmt", "yuv420p", "-c:a", "aac",
                                "-b:a", ab, "-movflags", "+faststart", path + ".part.mp4"], check=True)
                os.replace(path + ".part.mp4", path)

        exact = t0 < 0.02 and abs(info["duration"] - dur) < 0.5
        # an artifact serves .mp4 but not .mov (OG20 renders are .mov with PCM 24-bit): those get a full-quality .mp4
        fits = exact and os.path.getsize(src) <= FILE_LIMIT and src.lower().endswith(".mp4")
        orig = base + "-oryginal.mp4"
        if fits:
            if not os.path.exists(orig) or os.path.getmtime(orig) < os.path.getmtime(src):
                shutil.copy2(src, orig + ".part")
                os.replace(orig + ".part", orig)
            lst.append({"q": "oryginal", "label": "Oryginał (%dx%d, bez zmian)" % (w, h), "path": orig})
        else:
            enc(orig, None, "17", "192k")
            if os.path.getsize(orig) <= FILE_LIMIT:
                lst.append({"q": "oryginal", "label": "Wysoka jakość (%dx%d; oryginał %.0f MB jest w folderze Render)" % (w, h, os.path.getsize(src) / 1e6), "path": orig})
            else:
                print("  %s: oryginał %.0f MB to za dużo na plik artefaktu (32 MiB): tylko mniejsze jakości"
                      % (it["mat"], os.path.getsize(src) / 2**20), file=sys.stderr)
        for q, short, crf, ab in DL:
            if short >= min(w, h):
                continue
            path = "%s-%s.mp4" % (base, q)
            enc(path, short, crf, ab)
            if os.path.getsize(path) > FILE_LIMIT:
                print("  %s %s: %.0f MB, pomijam (limit 32 MiB)" % (it["mat"], q, os.path.getsize(path) / 2**20), file=sys.stderr)
                continue
            sw, sh = (short, int(round(h * short / float(w) / 2)) * 2) if w <= h else (int(round(w * short / float(h) / 2)) * 2, short)
            lst.append({"q": q, "label": "%s (%dx%d%s)" % (q, sw, sh, ", lekki do wysyłki" if short == 480 else ""), "path": path})
        for d in lst:
            d["src"] = os.path.relpath(d.pop("path"), site)
            d["size"] = os.path.getsize(os.path.join(site, d["src"]))
        res[it["mat"]] = lst
        print("v%d %s pobieranie: %s" % (r["v"], it["mat"], ", ".join("%s %.1f MB" % (d["q"], d["size"] / 2**20) for d in lst)), flush=True)
    return res


def add_downloads(job, data, site):
    vs = full_versions(job)
    if not vs:   # only drafts: nothing to download
        prune(data, site)
        return
    r = vs[-1]
    stop = vsp_check.held(r)
    r = dict(r, items=[x for it in r["items"] if it["mat"] not in stop for x in (it, item_b(it)) if x])
    got = downloads(job, r, site)
    # full quality reaches Google Drive only after the accept (OG26, OG30): vsp review JOB final
    for m in data["materials"]:
        for v in m["versions"]:
            v.pop("dl", None)
            if v["v"] == r["v"] and got.get(m["id"]):
                v["dl"] = got[m["id"]]
                if v.get("hook_b"):
                    v["hook_b"]["dl"] = got.get(m["id"] + "b") or []
    fit_downloads(data, r["v"], site)
    add_covers(job, data, site)
    older_downloads(job, data, site, r["v"])
    prune(data, site)


def older_downloads(job, data, site, vn):
    """A reel with hook B is there to be downloaded twice: its two files get downloads also when its newest version is not the
    newest version of the job. The largest qualities give way when the newest versions of all reels fill the page."""
    pairs = []
    for m in data["materials"]:
        r, it = newest_items(job).get(m["id"]) or (None, None)
        v = m["versions"][-1]
        if not it or r["v"] == vn or v["v"] != r["v"] or not v.get("hook_b") or not item_b(it):
            continue
        got = downloads(job, dict(r, items=[it, item_b(it)]), site)
        v["dl"], v["hook_b"]["dl"] = got[m["id"]], got[m["id"] + "b"]
        pairs.append(v)
    for q in ["oryginal"] + [d[0] for d in DL]:
        if not pairs or sum(version_size(m["versions"][-1], site) for m in data["materials"]) <= SITE_LIMIT:
            return
        for v in pairs:
            for p in parts(v):
                p["dl"] = [d for d in p.get("dl") or [] if d["q"] != q]
        print("pobieranie rolek z hookiem B ze starszych wersji: bez jakości %s, strona jest pełna" % q)


def fit_downloads(data, vn, site):
    """Many materials: the downloads of the newest version alone can be over SITE_LIMIT. The largest qualities go first,
    until the version fits (the original reaches Drive after the accept, OG26)."""
    vs = [v for m in data["materials"] for v in m["versions"] if v["v"] == vn]
    for q in ["oryginal"] + [d[0] for d in DL]:
        size = sum(version_size(v, site) for v in vs)
        if size <= SITE_LIMIT:
            return
        for p in (p for v in vs for p in parts(v)):
            if p.get("dl"):
                p["dl"] = [d for d in p["dl"] if d["q"] != q]
        print("pobieranie v%d: %.0f MB to za dużo na stronę (%.0f MB), bez jakości %s" % (vn, size / 2**20, SITE_LIMIT / 2**20, q))


def add_covers(job, data, site):
    """Cover layers of the newest version (vsp render: review/renders/vN/covers) -> review/site/covers and v.cover:
    {"stack": "h"|"v", "under": [chunk], "layers": [{label, spans, chunks}]}. Only as much as fits with the newest
    version's other files (older versions make room in prune); else smaller, else the page has no layer switches."""
    vs = full_versions(job)
    for m in data["materials"]:
        for v in m["versions"]:
            for p in parts(v):
                p.pop("cover", None)
    if not vs:
        return
    vn = vs[-1]["v"]
    src_dir = os.path.join(vs[-1]["_dir"], "covers")
    todo = []
    room = SITE_LIMIT
    for m in data["materials"]:
        v = next((v for v in m["versions"] if v["v"] == vn), None)
        if not v:
            continue
        room -= version_size(v, site)
        info = vsplib.load_json(os.path.join(src_dir, m["id"] + ".json"), {})
        if info.get("under") and all(os.path.exists(os.path.join(src_dir, f)) for f in [info["under"]] + [x["file"] for x in info["layers"]]):
            todo.append((m, v, info))
    if not todo:
        print("okładki: v%d nie ma osobnych warstw (render z Resolve, z edytora albo bez warstw): strona zapisuje cały kadr" % vn)
        return
    out_dir = os.path.join(site, "covers")
    os.makedirs(out_dir, exist_ok=True)

    def copy(name, v, crf):
        """One covers file on the page in pieces like the review copy (CHUNK_S): [{src, t0, dur}]."""
        src = os.path.join(src_dir, name)
        res = []
        for i, c in enumerate(v["chunks"]):
            out = os.path.join(out_dir, "%s-v%d-%s-%d.mp4" % (os.path.splitext(name)[0], vn, crf or "org", i))
            if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(src):
                if not crf and len(v["chunks"]) == 1:
                    shutil.copyfile(src, out + ".part.mp4")
                else:
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % c["t0"], "-t", "%.3f" % c["dur"], "-i", src, "-an",
                                    "-c:v", "libx264", "-preset", "fast", "-crf", crf or "21", "-g", "25", "-pix_fmt", "yuv420p",
                                    "-movflags", "+faststart", out + ".part.mp4"], check=True)
                os.replace(out + ".part.mp4", out)
            res.append({"src": os.path.relpath(out, site), "t0": c["t0"], "dur": c["dur"]})
        return res

    for crf in COVER_TIERS:
        for m, v, info in todo:
            v["cover"] = {"stack": info["stack"], "under": copy(info["under"], v, crf),
                          "layers": [{"label": x["label"], "spans": x["spans"], "chunks": copy(x["file"], v, crf)} for x in info["layers"]]}
            b = vsplib.load_json(os.path.join(src_dir, m["id"] + "b.json"), {})   # the board of hook B: a layer of its own, the rest is common with A
            if v.get("hook_b") and b.get("text") == v["hook_b"]["text"] and os.path.exists(os.path.join(src_dir, b["file"])):
                v["hook_b"]["cover"] = {"label": b["label"], "spans": b["spans"], "chunks": copy(b["file"], v, crf)}
        files = [os.path.join(site, c["src"]) for _, v, _ in todo for c in cover_files(v)]
        size = sum(os.path.getsize(f) for f in files)
        if size <= room and max(os.path.getsize(f) for f in files) <= FILE_LIMIT:
            print("okładki v%d: warstwy %d materiałów, %.0f MB" % (vn, len(todo), size / 2**20))
            return
    for _, v, _ in todo:
        for p in parts(v):
            p.pop("cover", None)
    print("okładki v%d: warstwy (%.0f MB) nie mieszczą się na stronie (zostało %.0f MB): strona zapisuje cały kadr"
          % (vn, size / 2**20, room / 2**20), file=sys.stderr)


def cover_files(v):
    c, b = v.get("cover"), (v.get("hook_b") or {}).get("cover")
    return (c["under"] + [x for ly in c["layers"] for x in ly["chunks"]] if c else []) + (b["chunks"] if b else [])


def version_size(v, site):
    """Bytes of one material version on the page: review copy, downloads, cover layers."""
    paths = [c["src"] for p in parts(v) for c in p["chunks"] + (p.get("dl") or []) if c.get("src")] + [c["src"] for c in cover_files(v)]
    return sum(os.path.getsize(os.path.join(site, p)) for p in paths if os.path.exists(os.path.join(site, p)))


def prune(data, site):
    """Fit the site in one artifact version (256 MiB): the oldest versions lose their review copies ("gone": the
    page keeps them in the list with their markers but cannot play them) until the rest fits SITE_LIMIT."""
    vnums = sorted({v["v"] for m in data["materials"] for v in m["versions"]})
    def total():
        t = 0
        for m in data["materials"]:
            for v in m["versions"]:
                if not v.get("gone"):
                    t += version_size(v, site)
        return t
    for spare in (True, False):   # first the versions that have a newer one, only then the newest version of a reel
        for vn in vnums if spare else vnums[:-1]:
            if total() <= SITE_LIMIT:
                break
            for m in data["materials"]:
                for v in m["versions"]:
                    if v["v"] == vn and not (spare and v is m["versions"][-1]):
                        v["gone"] = True
    gone = sorted({v["v"] for m in data["materials"] for v in m["versions"] if v.get("gone")})
    if gone:
        print("limit artefaktu (256 MiB): bez kopii do odtwarzania wersje %s (zostają na liście z uwagami)"
              % ", ".join("v%d" % g for g in gone))


def cmd_dl(job, a):
    site = rdir(job, "site")
    p = os.path.join(site, "data.json")
    data = vsplib.load_json(p)
    add_downloads(job, data, site)
    vsplib.save_json(p, data)
    print("data.json: pliki do pobrania dopisane; dalej: vsp review %s files --new i publish_files" % job["name"])


def cmd_files(job, a):
    site = rdir(job, "site")
    data = vsplib.load_json(os.path.join(site, "data.json"))
    newest = max(v["v"] for m in data["materials"] for v in m["versions"])
    out = [{"as": "index.html", "path": os.path.join(site, "index.html")},
           {"as": "data.json", "path": os.path.join(site, "data.json")}]
    gone = []
    for m in data["materials"]:
        for v in m["versions"]:
            if v.get("gone"):
                gone += [c["src"] for p in parts(v) for c in p["chunks"]]
                continue
            if v["v"] != newest and (a.new or a.hook_b and v is not m["versions"][-1]):
                continue
            for p in parts(v)[1:]:
                out += [{"as": c["src"], "path": os.path.join(site, c["src"])} for c in p["chunks"] + (p.get("dl") or [])]
            if a.hook_b:
                if v.get("hook_b") and v["v"] != newest:   # an older version gets downloads of file A only now (older_downloads)
                    out += [{"as": d["src"], "path": os.path.join(site, d["src"])} for d in v.get("dl") or []]
                if (v.get("hook_b") or {}).get("cover"):
                    out += [{"as": c["src"], "path": os.path.join(site, c["src"])} for c in v["hook_b"]["cover"]["chunks"]]
                continue
            out += [{"as": c["src"], "path": os.path.join(site, c["src"])} for c in v["chunks"] + cover_files(v)]
            out += [{"as": d["src"], "path": os.path.join(site, d["src"])} for d in v.get("dl") or [] if d.get("src")]
    print(json.dumps(out, ensure_ascii=False))
    total = sum(os.path.getsize(f["path"]) for f in out)
    print("%d plików, %.0f MB (publish_files: do 64 MiB i 256 plików na wywołanie; dziel listę)" % (len(out), total / 2**20),
          file=sys.stderr)
    # download files and cover layers of older versions: the page keeps them only for the newest version
    keep = {d["src"] for m in data["materials"] for v in m["versions"] for d in [x for p in parts(v) for x in p.get("dl") or []] + cover_files(v) if d.get("src")}
    for sub in ("dl", "covers"):
        d = os.path.join(site, sub)
        if os.path.isdir(d):
            gone += sorted(sub + "/" + f for f in os.listdir(d) if f.endswith(".mp4") and sub + "/" + f not in keep)
    if gone:
        print("do usunięcia z artefaktu (publish_files remove, wersje bez kopii): %s" % json.dumps(gone), file=sys.stderr)


# ---------- markers from the page ----------

def read_docs(path):
    """Documents from what db_list gave (saved to a file): JSON list, JSON lines, documents {id, data} or bare data."""
    with open(path, encoding="utf-8") as f:
        raw = f.read().strip()
    items = []
    try:
        x = json.loads(raw)
        items = x if isinstance(x, list) else x.get("documents") or x.get("docs") or [x]
    except ValueError:
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    items.append(json.loads(line))
                except ValueError:
                    pass
    out = []
    for d in items:
        m = d.get("data") if isinstance(d.get("data"), dict) else d
        if isinstance(m, dict):
            out.append(dict(m, _version=d["version"]) if m is not d and d.get("version") else m)
    return out


def read_markers(path):
    return [m for m in read_docs(path) if m.get("mat") and m.get("f") is not None]


def in_frame(job, rb, t0, t1):
    """What the layers put between timeline seconds t0 and t1: [(layer, text)]."""
    hits = []
    cues = os.path.join(job["_dir"], "captions", "cues.json")
    if os.path.exists(cues):
        for c in vsplib.load_json(cues).get("cues", []):
            if c.get("start", 0) < t1 and c.get("end", 0) > t0 and not c.get("off"):
                hits.append(("napis %s" % c.get("id", ""), " / ".join(" ".join(w.get("t", "") for w in ln) for ln in c.get("lines", []))[:80]))
    for layer, label in (("zooms", "zbliżenie"), ("graphics", "grafika"), ("ai", "stock"), ("sound", "dźwięk")):
        p = os.path.join(job["_dir"], layer, "plan.json")
        if not os.path.exists(p):
            continue
        for it in vsplib.load_json(p).get("items", []):
            if it.get("off") or it.get("start") is None:
                continue
            end = it.get("end", it["start"] + float(it.get("dur") or 0))
            if it["start"] < t1 and end > t0:
                what = it.get("kind", "")
                for k in ("title", "text", "value", "query", "name"):
                    if it.get(k):
                        what += " " + str(it[k])[:50]
                        break
                hits.append(("%s %s" % (label, it.get("id", "")), what.strip()))
    return hits


def cmd_import(job, a):
    ms = read_markers(a.file)
    path = os.path.join(rdir(job), "markers.json")
    old = {m["id"]: m for m in vsplib.load_json(path, {"items": []})["items"]}
    for m in ms:
        if m["id"] in old and old[m["id"]].get("status") == "done" and m.get("status") != "done" and not m.get("sent"):
            pass   # reopened by the user: the page's state wins
        old[m["id"]] = m
    items = sorted(old.values(), key=lambda m: (m["mat"], m.get("v", 0), m["f"]))
    vsplib.save_json(path, {"job": job["name"], "imported": vsplib.now(), "items": items})
    rb = vsplib.load_readback(job)
    fps = rb["fps"]
    vs = {r["v"]: r for r in versions(job)}
    open_ = [m for m in items if m.get("status") != "done"]
    print("%d markerów, otwarte: %d" % (len(items), len(open_)))
    for m in open_:
        r = vs.get(m.get("v"))
        it = next((x for x in (r or {}).get("items", []) if x["mat"] == m["mat"]), None)
        base = it["rec_in"] if it else 0
        f0, f1 = base + m["f"], base + (m["f2"] if m.get("f2") is not None else m["f"])
        print("\n%s  %s v%s  %s%s  (timeline %s)%s" % (
            m["id"], m.get("name", m["mat"]), m.get("v"), m.get("tc", ""), ("-" + m["tc2"]) if m.get("tc2") else "",
            vsplib.tc(f0 / fps, fps) + (", w wersji z hookiem B" if m.get("hook") == "B" else ""), "  [rysunek: vsp review %s frame %s]" % (job["name"], m["id"]) if m.get("draw") else ""))
        print("  %s" % (m.get("text") or "(sam rysunek)"))
        if m.get("kind") == "cut":
            print("    wycięcie słów (transkrypt): %s" % ", ".join(m.get("words") or []))
        for layer, what in in_frame(job, rb, f0 / fps, (f1 + 1) / fps):
            print("    w kadrze: %s: %s" % (layer, what))
    if open_:
        vsplib.set_stage(job, "review", "running", "%d uwag do wprowadzenia" % len(open_))
        vsplib.save_job(job)
    if not vsplib.is_no_ds(job):   # every note is a lesson candidate from the moment it comes
        import vsp_learn
        c = vsp_learn.collect(job)
        print("\nLekcje: %d uwag zapisanych w learn/corrections.md (z przeglądu %d); na koniec rundy: vsp learn %s brief" % (
            len(c["items"]), sum(1 for i in c["items"] if i["data"].get("marker")), job["name"]))


def cmd_frame(job, a):
    ms = {m["id"]: m for m in vsplib.load_json(os.path.join(rdir(job), "markers.json"))["items"]}
    m = ms.get(a.id) or sys.exit("Nie ma markera %s (vsp review JOB import)" % a.id)
    r = next((r for r in versions(job) if r["v"] == m["v"]), None) or sys.exit("Brak renderu v%s" % m["v"])
    it = next(x for x in r["items"] if x["mat"] == m["mat"])
    info = vsplib.ffprobe(it["file"])["video"]
    W, H = info["width"], info["height"]
    k = max(1, int(round(max(W, H) / 1280.0)))
    W, H = W // k // 2 * 2, H // k // 2 * 2
    t = it.get("file_t0", 0.0) + (m["f"] + 0.5) / float(r["fps"])
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "%.3f" % t, "-i", it["file"], "-frames:v", "1", "-vf",
                          "scale=%d:%d" % (W, H), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    px = bytearray(raw)
    lw = max(3, W // 160)

    def dot(x, y, c):
        for dy in range(-lw // 2, lw // 2 + 1):
            for dx in range(-lw // 2, lw // 2 + 1):
                xx, yy = int(x + dx), int(y + dy)
                if 0 <= xx < W and 0 <= yy < H and dx * dx + dy * dy <= (lw // 2) ** 2 + 1:
                    i = (yy * W + xx) * 3
                    px[i:i + 3] = c

    def line(p, q, c):
        n = int(max(abs(q[0] - p[0]), abs(q[1] - p[1]))) + 1
        for s in range(n + 1):
            dot(p[0] + (q[0] - p[0]) * s / n, p[1] + (q[1] - p[1]) * s / n, c)

    import math
    for s in (m.get("draw") or "").split("|"):
        if ":" not in s:
            continue
        head, pts = s.split(":", 1)
        kind, col = head[0], head[1:].lstrip("#")
        c = bytes(int(col[i:i + 2], 16) for i in (0, 2, 4)) if re.fullmatch(r"[0-9a-fA-F]{6}", col) else b"\xff\x45\x3a"
        P = [(int(x) / 1000.0 * W, int(y) / 1000.0 * H) for x, y in (q.split(",") for q in pts.split() if "," in q)]
        if kind == "r" and len(P) > 1:
            (x0, y0), (x1, y1) = P[0], P[1]
            for p, q in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
                line(p, q, c)
            continue
        for p, q in zip(P, P[1:]):
            line(p, q, c)
        if kind == "a" and len(P) > 1:
            (ax, ay), (bx, by) = P[-2], P[-1]
            ang, L = math.atan2(by - ay, bx - ax), lw * 5
            for d in (-0.5, 0.5):
                line((bx, by), (bx - L * math.cos(ang + d), by - L * math.sin(ang + d)), c)
    out = os.path.join(rdir(job, "frames"), "%s.png" % m["id"])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H), "-i", "-", out],
                   input=bytes(px), check=True)
    print(out)


def cmd_done(job, a):
    path = os.path.join(rdir(job), "markers.json")
    data = vsplib.load_json(path)
    m = next((m for m in data["items"] if m["id"] == a.id), None) or sys.exit("Nie ma markera %s" % a.id)
    v = a.v or next_version(job) - 1
    m.update({"status": "done", "reply": a.reply, "done_v": v})
    vsplib.save_json(path, data)
    op = {"op": "merge", "path": "markers/%s" % a.id, "data": {"status": "done", "reply": a.reply, "done_v": v}}
    if m.get("_version"):
        op["ifVersion"] = m["_version"]
    print(json.dumps(op, ensure_ascii=False))
    left = [x for x in data["items"] if x.get("status") != "done"]
    if not left:
        vsplib.set_stage(job, "review", "waiting", "wszystkie uwagi wprowadzone w v%d: użytkownik ogląda" % v)
        vsplib.save_job(job)


def cmd_add(job, a):
    src = os.path.abspath(os.path.expanduser(a.file))
    if not os.path.isfile(src):
        raise SystemExit("Nie ma pliku: %s" % src)
    vs = versions(job)
    own = newest_items(job).get(a.mat) if a.hook_b else None
    v = a.version or (own[0]["v"] if own else vs[-1]["v"] if vs else 1)
    out = rdir(job, "renders", "v%d" % v)
    rpath = os.path.join(out, "result.json")
    req_p = os.path.join(job["_dir"], "review", "render_request.json")
    req = vsplib.load_json(req_p) if os.path.exists(req_p) else {}
    fps = req.get("fps") or job.get("fps") or 25
    res = vsplib.load_json(rpath) if os.path.exists(rpath) else {
        "v": v, "source": job.get("workflow") or "editor", "timeline": req.get("timeline"), "fps": fps,
        "note": req.get("note", "") if req.get("v") == v else "", "created": vsplib.now(), "items": []}
    items = res["items"]
    if a.hook_b:
        it = next((x for x in items if x["mat"] == a.mat), None) or sys.exit("--hook-b: podaj --mat materiału, który ma już plik w v%d" % v)
        text = vsp_hooks.wanted(job, it["mat"], it["name"]) or a.name or sys.exit("--hook-b: nie znam tekstu, dodaj --name \"linia|druga linia\"")
        n = int(round(vsplib.ffprobe(src)["duration"] * fps))
        if abs(n - (it["rec_out"] - it["rec_in"])) > 2:
            raise SystemExit("--hook-b: plik ma %d kl., a rolka %d: to nie jest ta sama wersja" % (n, it["rec_out"] - it["rec_in"]))
        it["hook_b"] = {"text": text, "file": src, "at": vsplib.now()}
        vsplib.save_json(rpath, res)
        print("v%d %s %s: hook B <- %s; dalej: vsp review %s build" % (v, it["mat"], it["name"], src, job["name"]))
        return
    mid = a.mat or "m%02d" % (len(items) + 1)
    rm = next((m for m in req.get("materials", []) if m["id"] == mid), None) or {}
    dur = vsplib.ffprobe(src)["duration"]
    rec_in = rm.get("rec_in", 0)
    it = {"mat": mid, "name": a.name or rm.get("name") or os.path.splitext(os.path.basename(src))[0], "file": src,
          "rec_in": rec_in, "rec_out": rec_in + int(round(dur * fps)), "ms": None}   # the file is the truth
    res["items"] = [x for x in items if x["mat"] != mid] + [it]
    res["items"].sort(key=lambda x: x["mat"])
    vsplib.save_json(rpath, res)
    print("v%d %s %s <- %s (%.1f s); dalej: vsp review %s build" % (v, mid, it["name"], src, dur, job["name"]))


# ---------- progress of the agent's work, for the page ----------

def progress_path(job):
    return os.path.join(job["_dir"], "review", "progress.json")


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def minutes(a, b):
    p = [datetime.datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (a, b)]
    return max(0.0, (p[1] - p[0]).total_seconds() / 60)


def minutes_left(p, now):
    """Minutes to the end of the running work, or None when there is nothing to count from."""
    if p.get("state") != "run":
        return None
    k, mins = p["step"], p.get("mins")
    if not mins:
        return minutes(now, p["end"]) if p.get("end") else None
    left = max(0.0, mins[k - 1] - minutes(p.get("step_at") or p["started"], now))
    done = p.get("i", 0) - p.get("count_from", 0)
    if p.get("n") and p.get("count_at") and done > 0:   # measured: the time of the finished materials, for the rest
        left = minutes(p["count_at"], p.get("count_last") or now) / done * (p["n"] - p["i"])
        left = max(0.0, left - (minutes(p["count_last"], now) if p.get("count_last") else 0))
    return left + sum(mins[k:])


def past_times(job):
    """Real minutes per step of the last finished works, this job's first: the base for --mins."""
    logs = glob.glob(os.path.join(os.path.dirname(os.path.abspath(job["_dir"])), "*", "review", "progress_log.json"))
    works = [w for p in logs for w in vsplib.load_json(p, [])]
    works.sort(key=lambda w: (w["job"] == job["name"], w["at"]), reverse=True)
    return ["  %s, %s: %s" % (w["job"], w["title"], " | ".join("%s %d min" % (s, round(m)) for s, m in zip(w["steps"], w["took"])))
            for w in works[:3]]


def progress_count(job, i, n):
    """The counter of the running step (vsp render: materials done of n); nothing when no progress was started."""
    p = vsplib.load_json(progress_path(job), {})
    if p and p.get("state") == "run":
        if i == 0 or not p.get("count_at"):
            p.update({"count_at": utcnow(), "count_from": i})
        p.update({"i": i, "n": n, "count_last": utcnow()})
        vsplib.save_json(progress_path(job), p)


def cmd_progress(job, a):
    p = vsplib.load_json(progress_path(job), {})
    now = utcnow()
    if a.start:
        steps = [s.strip() for s in (a.steps or "").split("|") if s.strip()]
        if not steps:
            raise SystemExit('--start wymaga --steps "Cięcie|Napisy|Render|Publikacja"')
        p = {"job": job["name"], "title": a.start, "steps": steps, "step": 1, "state": "run", "started": now, "step_at": now,
             "took": [0] * len(steps), "marks": [x for x in (a.marks or "").split(",") if x]}
        past = past_times(job)
        if past:
            print("Prawdziwe czasy ostatnich prac (podstawa do --mins):\n" + "\n".join(past), file=sys.stderr)
    if not p:
        raise SystemExit('Nie ma rozpoczętej pracy: vsp review %s progress --start "v4: uwagi" --steps "Cięcie|Napisy|Render|Publikacja"' % job["name"])
    if a.mins:
        try:
            p["mins"] = [float(x.replace(",", ".")) for x in a.mins.split("|")]
        except ValueError:
            raise SystemExit('--mins to minuty na każdy krok, np. "10|5|40|10"')
        if len(p["mins"]) != len(p["steps"]) or min(p["mins"]) < 0:
            raise SystemExit("--mins: %d liczb na %d kroków (%s)" % (len(p["mins"]), len(p["steps"]), " | ".join(p["steps"])))
    if a.step:
        if not 1 <= a.step <= len(p["steps"]):
            raise SystemExit("Krok %d: praca ma kroki 1-%d (%s)" % (a.step, len(p["steps"]), " | ".join(p["steps"])))
        if a.step != p["step"]:
            close_step(p, now)
            for k in ("i", "n", "note", "count_at", "count_from", "count_last"):
                p.pop(k, None)
        p.update({"step": a.step, "state": "run"})
    if a.note is not None:
        p["note"] = a.note
    if a.left is not None:   # the agent's own estimate of the whole rest
        if p.get("mins"):
            k = p["step"]
            rest = sum(p["mins"][k:])
            if rest > a.left:
                p["mins"][k:] = [m * a.left / rest for m in p["mins"][k:]]
                rest = a.left
            p["mins"][k - 1] = a.left - rest + minutes(p.get("step_at") or p["started"], now)
        else:
            p["end"] = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=a.left)).isoformat(
                timespec="milliseconds").replace("+00:00", "Z")
    if a.done:
        if p["state"] != "done":
            close_step(p, now)
            log = os.path.join(job["_dir"], "review", "progress_log.json")
            if p.get("took"):
                vsplib.save_json(log, vsplib.load_json(log, []) + [{"job": job["name"], "title": p["title"], "at": now,
                                                                    "steps": p["steps"], "took": p["took"]}])
        p.update({"state": "done", "step": len(p["steps"])})
    if a.fail:
        p.update({"state": "fail", "note": a.fail})
    p["at"] = now
    left = minutes_left(p, now)
    p.pop("left", None)
    if left is not None:
        p["left"] = round(left, 1)
    elif p["state"] == "run":
        print('Bez szacunku czasu strona nie pokaże, ile zostało: dodaj --mins "10|5|40|10" albo --left MINUTY', file=sys.stderr)
    vsplib.save_json(progress_path(job), p)
    # a new document each time: db_write on an existing one would need its version
    doc = "progress/p" + re.sub(r"\D", "", now)
    print(json.dumps({"op": "set", "path": doc, "data": p}, ensure_ascii=False))
    if a.done and not vsplib.is_no_ds(job):   # the end of a round: the user is asked about the lessons (OG12)
        import vsp_learn
        vsp_learn.round_end(job)


def close_step(p, now):
    """Adds the time of the step that ends to p.took and starts the clock of the next one."""
    if p.get("took") and p.get("step_at"):
        p["took"][p["step"] - 1] = round(p["took"][p["step"] - 1] + minutes(p["step_at"], now), 1)
    p["step_at"] = now


def cmd_accept(job, a):
    vsplib.set_stage(job, "review", "done", "użytkownik: bez kolejnych uwag")
    vsplib.save_job(job)
    print("przegląd zamknięty")
    req = vsplib.load_json(os.path.join(job["_dir"], "review", "render_request.json"), {})
    if req.get("size") and req.get("timeline_size") and req["size"] != req["timeline_size"]:
        print("long form: przegląd był w %dx%d; dalej master %dx%d: vsp review %s plan --master, potem render"
              % (tuple(req["size"]) + tuple(req["timeline_size"]) + (job["name"],)))


def cmd_accepts(job, a):
    import vsp_accept
    vsp_accept.cmd_accepts(job, a)


def cmd_final(job, a):
    import vsp_accept
    vsp_accept.cmd_final(job, a)


def cmd_hooks(job, a):
    vsp_hooks.cmd_hooks(job, a)


def main():
    ap = argparse.ArgumentParser(prog="vsp review", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan")
    s.add_argument("--version", type=int)
    s.add_argument("--only")
    s.add_argument("--note", help="krótki opis wersji na stronie (np. 'napisy wyżej')")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--full", action="store_true", help="long form: przegląd w rozdzielczości timeline'u zamiast 720p")
    g.add_argument("--master", action="store_true", help="po akcepcie: master w rozdzielczości timeline'u (review/renders/master)")
    g.add_argument("--draft", action="store_true", help="szkic przed pełnym renderem: rolka z dźwiękiem i tytułami do wyboru, 720p")
    s.add_argument("--layers", action="store_true", help="ze szkicem: napisy, warstwy z layers/extra.json (logo) i pełny miks; zawsze przy draft.layers w design systemie")
    s.set_defaults(f=cmd_plan)
    s = sub.add_parser("titles", help="tytuły do wyboru na szkicu")
    s.add_argument("file")
    s.set_defaults(f=cmd_titles)
    s = sub.add_parser("choices", help="wybór użytkownika ze szkicu")
    s.add_argument("file")
    s.add_argument("--fail", metavar="TEXT", help="pełny render się nie udał: powód na stronę")
    s.set_defaults(f=cmd_choices)
    s = sub.add_parser("add")
    s.add_argument("file")
    s.add_argument("--mat")
    s.add_argument("--name")
    s.add_argument("--version", type=int)
    s.add_argument("--hook-b", action="store_true", help="druga wersja rolki MAT, z hookiem B")
    s.set_defaults(f=cmd_add)
    s = sub.add_parser("hooks", help="drugi hook rolki: teksty ze strony i co czeka na render")
    s.add_argument("file", nargs="?")
    s.add_argument("--style", help="design system planszy, gdy ten z joba jej nie opisuje")
    s.set_defaults(f=cmd_hooks)
    s = sub.add_parser("build")
    s.add_argument("--no-dl", action="store_true", help="bez plików do pobrania (oryginał, 1080p, 720p, 480p)")
    s.set_defaults(f=cmd_build)
    s = sub.add_parser("dl")
    s.set_defaults(f=cmd_dl)
    s = sub.add_parser("files")
    s.add_argument("--new", action="store_true", help="tylko pliki najnowszej wersji (+ strona i data.json)")
    s.add_argument("--hook-b", action="store_true", help="tylko strona, data.json i pliki z hookiem B")
    s.set_defaults(f=cmd_files)
    s = sub.add_parser("import")
    s.add_argument("file")
    s.set_defaults(f=cmd_import)
    s = sub.add_parser("frame")
    s.add_argument("id")
    s.set_defaults(f=cmd_frame)
    s = sub.add_parser("done")
    s.add_argument("id")
    s.add_argument("reply")
    s.add_argument("--v", type=int, help="wersja z poprawką (domyślnie najnowsza)")
    s.set_defaults(f=cmd_done)
    s = sub.add_parser("progress")
    s.add_argument("--start", metavar="TEXT", help="nowa praca, np. 'v4: 7 uwag'")
    s.add_argument("--steps", help="kroki rozdzielone |")
    s.add_argument("--marks", help="id markerów, nad którymi pracujesz (na stronie: 'agent poprawia')")
    s.add_argument("--step", type=int, help="numer kroku, który właśnie trwa (od 1)")
    s.add_argument("--mins", help="szacowane minuty na każdy krok, rozdzielone |")
    s.add_argument("--left", type=float, metavar="MIN", help="ile minut zostało do końca całej pracy (poprawka szacunku)")
    s.add_argument("--note", help="krótki dopisek przy kroku")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--done", action="store_true", help="praca skończona, nowa wersja na stronie")
    g.add_argument("--fail", metavar="TEXT", help="praca stanęła: powód")
    s.set_defaults(f=cmd_progress)
    s = sub.add_parser("accept")
    s.set_defaults(f=cmd_accept)
    s = sub.add_parser("accepts", help="akcepty: ze szkicu, z przycisku na stronie (PLIK: db_list kolekcji accepts) i z czatu")
    s.add_argument("file", nargs="?")
    s.add_argument("--chat", metavar="MAT", help="akcept napisany na czacie: m01,m02 albo all (najnowsza gotowa wersja)")
    s.set_defaults(f=cmd_accepts)
    s = sub.add_parser("final", help="zaakceptowane pliki w pełnej jakości na Dysk Google, link na stronę")
    s.add_argument("--fail", metavar="TEXT", help="nie udało się: powód na stronę")
    s.set_defaults(f=cmd_final)
    a = ap.parse_args()
    a.f(vsplib.load_job(a.job), a)


if __name__ == "__main__":
    main()
