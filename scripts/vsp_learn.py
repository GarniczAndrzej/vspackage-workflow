"""vsp learn: the user's corrections of a job -> rule proposals -> rules/ or the design system (stage 9, increment 6).

  vsp learn JOB note "TEKST" [--area OBSZAR]   an answer from the question window that should count as a correction
  vsp learn JOB collect                        every correction of the job -> learn/corrections.json (+ .md)
  vsp learn JOB propose --add PLIK.json        the agent's rule proposals -> learn/proposals.json (stage waiting)
  vsp learn JOB decide ID [ds|rules|reject] [--text ...] [--file PLIK] [--prefix PFX] [--no-param]
                                               The user's decision from the question window (AskUserQuestion, one
                                               question per proposal); without a decision: ds (the default target)
  vsp learn JOB once p03 p07                   notes the user saw and left as one-off (no rule)
  vsp learn JOB brief                          the end of a round: collect + sessions/learn.md, the task for a separate
                                               thread that asks the user about the lessons
  vsp learn JOB show                           corrections and proposals with their state

Sources of corrections:
  readback   the cut: candidates dropped or added against the agent's default (cut/picks.json against
             cut/candidates.json) and what the user changed in Resolve before the readback (cut/readback.json)
  przegląd   the markers the user left on the review page (review/markers.json, vsp review import): each one a
             correction at its moment; and every layer plan after the fixes against what the system proposed
             (<layer>/proposal.json): items moved, trimmed, edited, switched off, removed, added; captions (text,
             split, look)
  resolve    the layers timeline as the user left it (resolve/layers_dump.json from dump_layers in resolve/layers.py)
             against what the system placed (resolve/<layer>_result.json): clips moved, trimmed, disabled, removed,
             added, zooms changed
  okno pytań answers written down with `vsp learn JOB note`

No note of the user's is lost: markers are collected
by `vsp review import`, ids (p01...) stay the same in later rounds, and every note (marker, answer) ends in a proposal or,
after the user saw it, in `once`; until then learn is not done.

Every correction carries `at`: {t} timeline seconds after readback (= the layers timeline) or {src_t, cand} for what
is not on the timeline (a dropped candidate, cut words), so the question can name the moment.

A proposal (written by the agent from the corrections): {key, text, area, from: [p01, ...], why?, file?, prefix?,
param?: {key: "zooms.every_s", value: 8, file?: "captions/<preset>.json"}} (param.file: another JSON of the design
system instead of system.json, e.g. its caption preset). key is a short slug that names the rule across jobs: a key that was
rejected before is not proposed again without saying so. The user decides in the chat, in the question window:
one question per proposal with the moments of the material it comes
from and three choices; `vsp learn JOB decide` writes the answer. Learn works on both levels; the design system is the
DEFAULT target.
  ds     (default) a rule of the job's design system: a row "DSn" in the design system's file for the area; param ->
         its system.json (the code already reads these values)
  rules  a general rule, for every design system: a new row (next number, date, source) in rules/<file>.md;
         param -> config.json
  reject not a rule; the key is remembered in rules/learned.json
A new check in the code (beyond parameters) is written only after a separate question.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

AREAS = ["cut", "zooms", "graphics", "captions", "sound", "ai", "general"]
AREA_PL = {"cut": "cięcie", "zooms": "zbliżenia", "graphics": "grafiki", "captions": "napisy", "sound": "dźwięk",
           "ai": "AI", "general": "ogólne"}
# Where a general rule of an area goes: rules/<file>.md, numbering prefix. Cut depends on the kind of job.
RULES_AT = {"zooms": ("zooms", "ZB"), "captions": ("captions", "NP"), "graphics": ("effects", "EF"),
            "sound": ("effects", "DZ"), "ai": ("effects", "EF"), "general": ("README", "OG")}
# The design system's file for an area.
DS_FILE = {"cut": "edit.md", "zooms": "zooms.md", "graphics": "graphics/README.md", "captions": "captions/README.md",
           "sound": "sound.md", "ai": "ai.md", "general": "README.md"}
LEARNED = os.path.join(vsplib.ROOT, "rules", "learned.json")
LAYERS = ("zooms", "graphics", "ai", "sound")
FIELDS = {"graphics": ("kind", "title", "sub", "text", "items", "at", "value", "style"),
          "zooms": ("kind", "scale", "ease", "eyes"), "sound": ("file", "name", "category"), "ai": ("pick",)}


def ldir(job):
    d = os.path.join(job["_dir"], "learn")
    os.makedirs(d, exist_ok=True)
    return d


def jload(job, *parts):
    p = os.path.join(job["_dir"], *parts)
    return vsplib.load_json(p) if os.path.exists(p) else None


def fsec(x, fps):
    return "%s (%+d kl.)" % (vsplib.tc(abs(x), fps), int(round(x * fps))) if x else "0"


# ---------- collect ----------

def from_cut(job, out):
    cands, picks, rb = jload(job, "cut", "candidates.json"), jload(job, "cut", "picks.json"), jload(job, "cut", "readback.json")
    if cands and picks:
        picked = set(picks.get("picked") or [])
        for c in cands.get("items") or []:
            label = c.get("title") or c.get("text") or c["id"]
            if c.get("default") and c["id"] not in picked:
                out.append(("cut", "picks", "propozycja %s odrzucona: %s" % (c["id"], label[:90]),
                            {"cand": c["id"], "why": c.get("why")}))
            elif not c.get("default") and c["id"] in picked:
                out.append(("cut", "picks", "dodany kandydat %s, którego system nie zaznaczył: %s" % (c["id"], label[:90]),
                            {"cand": c["id"], "why": c.get("why")}))
        for cid, runs in (picks.get("segments") or {}).items():
            if cid.startswith("m") or cid == "manual":
                out.append(("cut", "picks", "%s: %d fragment(y) zaznaczone ręcznie" % (cid, len(runs)), {"cand": cid, "runs": runs}))
        for cid, note in (picks.get("notes") or {}).items():
            out.append(("cut", "picks", "uwaga do %s: %s" % (cid, note), {"cand": cid}))
    if rb:
        for s in rb.get("segments") or []:
            st = s["status"]
            if st == "same":
                continue
            if st == "trimmed":
                what = "przycięty w Resolve: początek %+d kl., koniec %+d kl." % (s.get("in_delta", 0), s.get("out_delta", 0))
            elif st == "split":
                what = "rozcięty w Resolve: %d kl. ze środka wycięte" % s.get("frames_out", 0)
            elif st == "moved":
                what = "przesunięty w Resolve o %+d kl." % s.get("rec_delta", 0)
            else:
                what = "usunięty w Resolve"
            out.append(("cut", "resolve", "segment %s (%s) %s" % (s["seg"], ",".join(s.get("cands") or []) or "-", what), s))
        words = {w["id"]: w for w in vsplib.load_words(job)} if os.path.exists(os.path.join(job["_dir"], "transcribe", "words.json")) else {}
        ch = rb.get("changed") or {}
        for key, verb in (("words_removed", "wycięte"), ("words_added", "dodane")):
            ids = ch.get(key) or []
            if ids:
                text = " ".join(words[i]["text"] for i in ids if i in words)
                out.append(("cut", "resolve", "słowa %s w Resolve (%d): %s" % (verb, len(ids), text[:200]), {"words": ids}))
        if rb.get("added_runs"):
            out.append(("cut", "resolve", "dodane w Resolve fragmenty spoza planu: %s" % ", ".join(rb["added_runs"]), {}))


def diff_items(layer, prop, plan):
    """(what, data) for every difference between the proposal and the plan the user accepted."""
    fps = plan.get("fps") or 25
    out = []
    before = {it["id"]: it for it in prop.get("items") or []}
    for it in plan.get("items") or []:
        p = before.pop(it["id"], None)
        label = "%s %s" % (it["id"], it.get("kind") or "")
        if p is None or it.get("src") == "user":
            out.append(("dodany %s na %s: %s" % (label, vsplib.tc(it["start"], fps), short(it)), {"item": it}))
            continue
        if it.get("off") and not p.get("off"):
            out.append(("wyłączony %s (%s): %s" % (label, vsplib.tc(it["start"], fps), short(it)), {"item": it, "proposal": p}))
            continue
        moves = []
        d0, d1 = it["start"] - p["start"], it["end"] - p["end"]
        if abs(d0 - d1) < 1e-6 and abs(d0) > 1e-6:
            moves.append("przesunięty o %s" % fsec(d0, fps))
        else:
            if abs(d0) > 1e-6:
                moves.append("początek %s" % fsec(d0, fps))
            if abs(d1) > 1e-6:
                moves.append("koniec %s" % fsec(d1, fps))
        for k in FIELDS[layer]:
            if json.dumps(it.get(k), sort_keys=True) != json.dumps(p.get(k), sort_keys=True):
                moves.append("%s: %s -> %s" % (k, show(p.get(k)), show(it.get(k))))
        if moves:
            out.append(("zmieniony %s (%s): %s" % (label, vsplib.tc(p["start"], fps), "; ".join(moves)),
                        {"item": it["id"], "proposal": {k: p.get(k) for k in ("start", "end") + FIELDS[layer]},
                         "plan": {k: it.get(k) for k in ("start", "end") + FIELDS[layer]}}))
    for i, p in before.items():
        out.append(("usunięty %s %s (%s): %s" % (i, p.get("kind") or "", vsplib.tc(p["start"], fps), short(p)), {"proposal": p}))
    for it in plan.get("items") or []:
        if it.get("note"):
            out.append(("uwaga \"Co nie gra?\" do %s: %s" % (it["id"], it["note"]), {"item": it["id"]}))
    if plan.get("notes"):
        out.append(("uwaga do strony: %s" % plan["notes"], {}))
    if layer == "sound":
        mus = plan.get("music") or {}
        rec = next((c for c in mus.get("candidates") or [] if c.get("recommended")), None)
        pick = next((c for c in mus.get("candidates") or [] if c["id"] == mus.get("pick")), None)
        if rec and pick and rec["id"] != pick["id"]:
            out.append(("muzyka: wybrany %s \"%s\" zamiast rekomendowanego %s \"%s\"" % (pick["id"], pick.get("title"), rec["id"], rec.get("title")),
                        {"pick": pick, "recommended": rec}))
    return out


def short(it):
    for k in ("title", "text", "query", "name", "category"):
        if it.get(k):
            return show(it[k])
    if it.get("items"):
        return show(it["items"])
    if it.get("scale"):
        return "x%s" % it["scale"]
    return "-"


def show(v):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= 80 else s[:77] + "..."


def from_review(job, out):
    rb = jload(job, "cut", "readback.json") or {}
    vs = {}
    for p in sorted(__import__("glob").glob(os.path.join(job["_dir"], "review", "renders", "v*", "result.json"))):
        r = vsplib.load_json(p)
        vs[r["v"]] = {it["mat"]: it["rec_in"] for it in r.get("items", [])}
    for m in (jload(job, "review", "markers.json") or {}).get("items", []):
        base = vs.get(m.get("v"), {}).get(m["mat"], 0)
        what = "marker %s v%s %s%s: %s%s%s" % (m.get("name", m["mat"]), m.get("v"), m.get("tc", ""), ("-" + m["tc2"]) if m.get("tc2") else "",
                                              m.get("text") or "(rysunek)", " [rysunek]" if m.get("draw") else "",
                                              (" -> %s" % m["reply"]) if m.get("reply") else "")
        out.append(("general", "przegląd", what, {"now": {"rec_in": base + m["f"]}, "marker": m["id"]}))


def from_plans(job, out):
    for layer in LAYERS:
        prop, plan = jload(job, layer, "proposal.json"), jload(job, layer, "plan.json")
        if not plan:
            continue
        if not prop:
            prop = {"items": [it for it in plan["items"] if it.get("src") != "user"]}
        for what, data in diff_items(layer, prop, plan):
            out.append((layer, "przegląd", what, data))
    prop, cues = jload(job, "captions", "proposal.json"), jload(job, "captions", "cues.json")
    if cues:
        if prop:
            old = {tuple(c["words"]): c for c in prop.get("cues") or []}
            new = {tuple(c["words"]): c for c in cues.get("cues") or []}
            txt = lambda c: " / ".join(" ".join(w["t"] for w in ln) for ln in c.get("lines") or [])
            text = [(c, old[k]) for k, c in new.items() if k in old and txt(c) != txt(old[k])]
            for c, o in text:
                out.append(("captions", "przegląd", "napis zmieniony: \"%s\" -> \"%s\"" % (txt(o), txt(c)),
                            {"words": list(c["words"])}))
            regroup = len(set(new) - set(old))
            if regroup:
                out.append(("captions", "przegląd", "podział napisów zmieniony w %d miejscach (połącz / split): przed %d napisów, po %d"
                            % (regroup, len(old), len(new)), {"before": len(old), "after": len(new)}))
            hl = [c for c in cues["cues"] if c.get("x") and c.get("x") != (old.get(tuple(c["words"])) or {}).get("x")]
            if hl:
                out.append(("captions", "przegląd", "wyróżnione słowa zmienione w %d napisach" % len(hl), {}))
        for k, v in sorted((cues.get("look") or {}).items()):
            base = (cues.get("preset") or {}).get(k)
            out.append(("captions", "przegląd", "wygląd: %s %s -> %s" % (k, show(base) if base is not None else "(preset)", show(v)),
                        {"key": k, "value": v, "preset": cues.get("preset_name")}))
        if cues.get("notes"):
            out.append(("captions", "przegląd", "uwaga do napisów: %s" % cues["notes"], {}))


def from_resolve(job, out, fmt=None):
    suf = "-" + fmt if fmt else ""
    dump = jload(job, "resolve", "layers_dump%s.json" % suf)
    if not dump:
        return False
    fps = dump["fps"]
    tracks = dump["tracks"]
    for layer in ("graphics", "ai", "sound", "captions"):
        res = jload(job, "resolve", "%s_result%s.json" % (layer, suf))
        if not res:
            continue
        if layer == "captions":
            groups = [("V%d" % res["track"], res["items"]), ("V%d" % res["shade_track"], res.get("shade_items") or [])]
        else:
            kind = "A" if layer == "sound" else "V"
            by = {}
            for it in res["items"]:
                by.setdefault("%s%d" % (kind, it["track"]), []).append(it)
            groups = list(by.items())
        for tname, want in groups:
            have = list((tracks.get(tname) or {}).get("items") or [])
            # one clip file can be on a track several times (the same SFX): pair placed and found clips of the same
            # file nearest first, so a deleted middle copy is "removed", not "the next one moved"
            pairs = sorted((abs(h["rec_in"] - w["rec_in"]), i, j) for i, w in enumerate(want) for j, h in enumerate(have)
                           if h["clip"] == w["clip"])
            wi, hj = {}, set()
            for _, i, j in pairs:
                if i not in wi and j not in hj:
                    wi[i] = j
                    hj.add(j)
            for i, w in enumerate(want):
                if i not in wi:
                    out.append((layer, "resolve", "%s %s usunięty w Resolve (był %s)" % (tname, w["clip"], vsplib.tc(w["rec_in"] / fps, fps)), {"placed": w}))
                    continue
                h = have[wi[i]]
                d_in, d_out = h["rec_in"] - w["rec_in"], h["rec_out"] - w["rec_out"]
                s_in = h.get("src_in", 0) - w.get("src_in", 0)
                bits = []
                if d_in == d_out and d_in and s_in == 0:
                    bits.append("przesunięty o %+d kl." % d_in)
                else:
                    if d_in:
                        bits.append("początek %+d kl." % d_in)
                    if d_out:
                        bits.append("koniec %+d kl." % d_out)
                if h.get("enabled") is False:
                    bits.append("wyłączony")
                if bits:
                    out.append((layer, "resolve", "%s %s (%s): %s" % (tname, w["clip"], vsplib.tc(w["rec_in"] / fps, fps), ", ".join(bits)),
                                {"placed": w, "now": h}))
            have = [h for j, h in enumerate(have) if j not in hj]
            for h in have:
                out.append((layer, "resolve", "%s: dodany w Resolve klip %s na %s" % (tname, h["clip"], vsplib.tc(h["rec_in"] / fps, fps)), {"now": h}))
    zres = jload(job, "resolve", "zooms_result%s.json" % suf)
    if zres:
        want = sorted(zres["items"], key=lambda i: i["rec_in"])
        have = sorted(dump.get("zooms") or [], key=lambda i: i["rec_in"])
        for w in want:
            h = next((h for h in have if h["rec_in"] < w["rec_out"] and w["rec_in"] < h["rec_out"]), None)
            if not h:
                out.append(("zooms", "resolve", "zbliżenie %s-%s usunięte w Resolve" % (vsplib.tc(w["rec_in"] / fps, fps), vsplib.tc(w["rec_out"] / fps, fps)), {"placed": w}))
                continue
            have.remove(h)
            bits = []
            if (h["rec_in"], h["rec_out"]) != (w["rec_in"], w["rec_out"]):
                bits.append("kadr %+d / %+d kl." % (h["rec_in"] - w["rec_in"], h["rec_out"] - w["rec_out"]))
            if (h.get("dz") or {}) != (w.get("dz") or {}):
                bits.append("zoom %s -> %s" % (zdesc(w.get("dz")), zdesc(h.get("dz"))))
            if bits:
                out.append(("zooms", "resolve", "zbliżenie na %s: %s" % (vsplib.tc(w["rec_in"] / fps, fps), ", ".join(bits)), {"placed": w, "now": h}))
        for h in have:
            out.append(("zooms", "resolve", "dodane w Resolve zbliżenie %s-%s %s" % (vsplib.tc(h["rec_in"] / fps, fps), vsplib.tc(h["rec_out"] / fps, fps), zdesc(h.get("dz"))), {"now": h}))
        v1 = len((tracks.get("V1") or {}).get("items") or [])
        if zres.get("v1_items") is not None and v1 != zres["v1_items"]:
            out.append(("cut", "resolve", "V1 timeline'u warstw: %d klipów, po złożeniu %d (cięcie zmienione po warstwach: readback i przeliczenie warstw)"
                        % (v1, zres["v1_items"]), {}))
    return True


def zdesc(dz):
    if not dz:
        return "bez dynamic zoom"
    s0, s1 = dz["start"][0], dz["end"][0]
    z0, z1 = (1 / s0 if s0 else 0), (1 / s1 if s1 else 0)
    return "x%.2f" % z0 if abs(z0 - z1) < 1e-3 else "x%.2f->x%.2f" % (z0, z1)


def moments(job):
    """f(area, data) -> {t: timeline seconds (the timeline after readback, = the layers timeline)} or
    {src_t: source seconds, cand: candidate id} for what is not on the timeline (dropped candidates, cut words), or
    {} when the correction has no single moment (notes, answers)."""
    rb = jload(job, "cut", "readback.json") or {}
    fps = rb.get("fps") or job.get("fps") or 25
    on_tl = {w["id"]: w["rec_in"] / fps for w in rb.get("words") or []}
    wpath = os.path.join(job["_dir"], "transcribe", "words.json")
    words = {w["id"]: w for w in vsplib.load_json(wpath)} if os.path.exists(wpath) else {}
    cands = {c["id"]: c for c in (jload(job, "cut", "candidates.json") or {}).get("items") or []}
    plan = {s["seg"]: s for s in (jload(job, "cut", "cut_plan.json") or {}).get("segments") or [] if s.get("seg")}
    plans = {k: {it["id"]: it for it in ((jload(job, k, "plan.json") or {}).get("items") or []) if it.get("id")} for k in LAYERS}

    def src_of_cand(cid):
        c = cands.get(cid)
        if not c:
            return {}
        w0 = c.get("from")
        return {"src_t": round(c.get("start", 0), 3), "cand": cid, **({"t": round(on_tl[w0], 3)} if w0 in on_tl else {})}

    def f(area, data):
        if data.get("cand"):
            return src_of_cand(data["cand"])
        if data.get("seg"):
            if data.get("rec_in") is not None and data.get("status") != "removed":
                return {"t": round(data["rec_in"] / fps, 3)}
            s0 = plan.get(data["seg"])
            out = {"src_t": round(s0["src_in"] / s0["src_fps"], 3)} if s0 else {}
            if data.get("cands"):
                out["cand"] = data["cands"][0]
            return out
        ids = data.get("words") or []
        if ids:
            if ids[0] in on_tl:
                return {"t": round(on_tl[ids[0]], 3)}
            w = words.get(ids[0])
            return {"src_t": round(w["start"], 3)} if w else {}
        for key in ("now", "placed"):
            if isinstance(data.get(key), dict) and "rec_in" in data[key]:
                return {"t": round(data[key]["rec_in"] / fps, 3)}
        it = data.get("item")
        if isinstance(it, str):
            it = plans.get(area, {}).get(it)
        it = it if isinstance(it, dict) else data.get("proposal") if isinstance(data.get("proposal"), dict) else None
        if it and "start" in it:
            return {"t": round(float(it["start"]), 3)}
        return {}
    return f


def ident(area, source, what, data):
    """What makes a correction the same one in the next collect (a marker's text grows by the agent's reply)."""
    return "marker " + data["marker"] if data.get("marker") else "%s %s %s" % (area, source, what)


def collect(job):
    """learn/corrections.json from all sources. Ids are kept from the previous collect: proposals point at them."""
    rows = []
    has_dump = False
    for name, src, args in (("cięcie", from_cut, ()), ("plany warstw", from_plans, ()), ("przegląd", from_review, ()),
                            ("Resolve", from_resolve, ()), ("Resolve 1x1", from_resolve, ("1x1",))):
        got = []
        try:
            has_dump = bool(src(job, got, *args)) or has_dump
        except (KeyError, TypeError, ValueError) as e:   # a plan written by hand must not lose the user's notes
            print("UWAGA: %s: część poprawek nieodczytana (%s: %s)" % (name, type(e).__name__, e), file=sys.stderr)
        rows += got
    for n in vsplib.load_json(os.path.join(ldir(job), "answers.json"), []):
        rows.append((n.get("area") or "general", "okno pytań", n["text"], {"at": n["at"]}))
    mom = moments(job)
    prev = (jload(job, "learn", "corrections.json") or {}).get("items") or []
    known = {}
    for i in prev:
        known.setdefault(ident(i["area"], i["source"], i["what"], i["data"]), []).append(i["id"])
    top = max([int(i["id"][1:]) for i in prev] or [0])
    items = []
    for ar, src, what, data in rows:
        ids = known.get(ident(ar, src, what, data))
        if ids:
            pid = ids.pop(0)
        else:
            top += 1
            pid = "p%02d" % top
        items.append({"id": pid, "area": ar, "source": src, "what": what, "at": mom(ar, data), "data": data})
    props = jload(job, "learn", "proposals.json") or {}
    used = {x for p in props.get("items") or [] for x in p["from"]} | set(props.get("once") or [])
    have = {i["id"] for i in items}
    items += [i for i in prev if i["id"] not in have and (i["id"] in used or i["data"].get("marker"))]
    items.sort(key=lambda i: int(i["id"][1:]))
    out = {"job": job["name"], "design_system": job.get("design_system"), "kind": job.get("kind"),
           "collected": vsplib.now(), "resolve_dump": has_dump, "items": items}
    vsplib.save_json(os.path.join(ldir(job), "corrections.json"), out)
    write_md(job)
    return out


def cmd_collect(job, a):
    out = collect(job)
    items, has_dump = out["items"], out["resolve_dump"]
    vsplib.set_stage(job, "learn", "running", "%d poprawek zebranych%s" % (len(items), "" if has_dump else "; bez odczytu Resolve (dump_layers)"))
    vsplib.save_job(job)
    print("%s: %d poprawek (%s)" % (os.path.join(ldir(job), "corrections.json"), len(items),
                                   ", ".join("%s %d" % (AREA_PL[ar], sum(1 for i in items if i["area"] == ar)) for ar in AREAS
                                             if any(i["area"] == ar for i in items)) or "brak"))
    if not has_dump:
        print("UWAGA: brak resolve/layers_dump.json: ręczne zmiany w Resolve na timeline'ie warstw nie są policzone "
              "(w Resolve: dump_layers z resolve/layers.py)")
    fps = job.get("fps") or 25
    for i in items:
        at = i["at"]
        where = ("TL " + vsplib.tc(at["t"], fps)) if "t" in at else ("źródło " + vsplib.tc(at["src_t"], fps)) if "src_t" in at else "-"
        print("  %s [%s, %s] %s  @ %s" % (i["id"], AREA_PL[i["area"]], i["source"], i["what"], where))


# ---------- the end of a round ----------

def undecided(job):
    """The user's own notes (markers, answers) that no proposal takes and that were not left as one-off."""
    corr = jload(job, "learn", "corrections.json") or {"items": []}
    props = jload(job, "learn", "proposals.json") or {}
    used = {x for p in props.get("items") or [] for x in p["from"]} | set(props.get("once") or [])
    return [i for i in corr["items"] if i["id"] not in used and (i["data"].get("marker") or i["source"] == "okno pytań")]


def round_end(job):
    """Printed after vsp review progress --done."""
    collect(job)
    props = (jload(job, "learn", "proposals.json") or {}).get("items") or []
    n, k = len(undecided(job)), sum(1 for p in props if p["status"] == "open")
    if n or k:
        print("KONIEC RUNDY: %d uwag bez decyzji o lekcji, %d propozycji czeka. Teraz: vsp learn %s brief i osobny wątek, "
              "w którym Claude pyta użytkownika o lekcje (skill vsp, krok 13)." % (n, k, job["name"]), file=sys.stderr)


def cmd_once(job, a):
    path = os.path.join(ldir(job), "proposals.json")
    ids = {i["id"] for i in (jload(job, "learn", "corrections.json") or {"items": []})["items"]}
    bad = [x for x in a.ids if x not in ids]
    if bad:
        raise SystemExit("Nieznane poprawki: %s" % ", ".join(bad))
    data = vsplib.load_json(path, {"job": job["name"], "items": []})
    data["once"] = sorted(set(data.get("once") or []) | set(a.ids))
    vsplib.save_json(path, data)
    finish(job)
    print("jednorazowe: %s; bez decyzji zostało %d" % (", ".join(a.ids), len(undecided(job))))


def cmd_brief(job, a):
    collect(job)
    rows = undecided(job)
    waiting = [p for p in (jload(job, "learn", "proposals.json") or {}).get("items") or [] if p["status"] == "open"]
    if not rows and not waiting:
        print("Nie ma uwag bez decyzji: nie trzeba pytać o lekcje")
        return
    n = job["name"]
    lines = ["# Lekcje z rundy: %s" % n, "",
             "Zadanie dla osobnego wątku. Pytasz użytkownika, co z jego uwag idzie do lekcji i gdzie. Rolek ani planów joba nie zmieniasz.", "",
             "1. Przeczytaj skill `vsp` (krok 13), `rules/` i design system `%s`: uwaga, którą istniejąca zasada już obejmuje, to sygnał, że zasada nie zadziałała. Powiedz to przy pytaniu." % job.get("design_system"),
             "2. Zgrupuj uwagi w propozycje i zapisz je: `vsp learn %s propose --add PLIK.json`." % n,
             "3. Pytaj w oknie pytań (w wątku projektu: karta decyzji), po jednej propozycji: design system (pierwsza opcja), ogólna, odrzuć. Odpowiedź od razu: `vsp learn %s decide ID ds|rules|reject`." % n,
             "4. Uwagi, z których nie robisz zasady, pokaż na końcu jedną listą i zapytaj, czy zostają jednorazowe. Po zgodzie: `vsp learn %s once p01 p02 ...`." % n,
             "5. Skończone, gdy `vsp learn %s brief` mówi, że nie ma uwag bez decyzji. Potem commit i push zmian w `rules/` i design systemie." % n,
             "", "## Uwagi bez decyzji (%d)" % len(rows), ""]
    lines += ["- %s [%s] %s" % (i["id"], i["source"], i["what"].replace("\n", " ")) for i in rows] or ["Brak."]
    if waiting:
        lines += ["", "## Propozycje, które już czekają (%d)" % len(waiting), ""] + ["- %s %s" % (p["id"], p["text"]) for p in waiting]
    d = os.path.join(job["_dir"], "sessions")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "learn.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    vsplib.set_stage(job, "learn", "waiting", "%d uwag i %d propozycji czeka na decyzje (osobny wątek)" % (len(rows), len(waiting)))
    vsplib.save_job(job)
    print("%s: %d uwag bez decyzji, %d propozycji czeka" % (path, len(rows), len(waiting)))


# ---------- proposals ----------

def learned():
    return vsplib.load_json(LEARNED, [])


def cmd_propose(job, a):
    corr = vsplib.load_json(os.path.join(ldir(job), "corrections.json"))
    ids = {i["id"] for i in corr["items"]}
    raw = vsplib.load_json(a.add)
    path = os.path.join(ldir(job), "proposals.json")
    data = vsplib.load_json(path, {"job": job["name"], "items": []})
    log = learned()
    n = len(data["items"])
    for p in raw:
        for k in ("key", "text", "area", "from"):
            if not p.get(k):
                raise SystemExit("Propozycja bez %s: %s" % (k, p))
        if p["area"] not in AREAS:
            raise SystemExit("area: %s" % " | ".join(AREAS))
        bad = [x for x in p["from"] if x not in ids]
        if bad:
            raise SystemExit("%s: nieznane poprawki %s" % (p["key"], ", ".join(bad)))
        p["key"] = vsplib.slugify(p["key"])
        if any(x["key"] == p["key"] for x in data["items"]):
            raise SystemExit("Propozycja %s już jest w tym jobie" % p["key"])
        if p.get("param"):
            p["param"] = p["param"] if isinstance(p["param"], list) else [p["param"]]
            if any(not x.get("key") or "value" not in x for x in p["param"]):
                raise SystemExit("%s: każdy param potrzebuje key i value" % p["key"])
        p["text"] = typo(p["text"])
        seen = [x for x in log if x["key"] == p["key"]]
        n += 1
        p.update({"id": "z%02d" % n, "status": "open", "seen": [{"decision": x["decision"], "date": x["date"], "job": x["job"],
                                                                 "number": x.get("number")} for x in seen]})
        data["items"].append(p)
    data["updated"] = vsplib.now()
    vsplib.save_json(path, data)
    write_md(job)
    vsplib.set_stage(job, "learn", "waiting", "%d propozycji zasad czeka na użytkownika (okno pytań, vsp learn JOB decide)" % sum(1 for p in data["items"] if p["status"] == "open"))
    vsplib.save_job(job)
    for p in data["items"]:
        if p["status"] == "open":
            print_prop(job, p, corr)
    rest = undecided(job)
    if rest:
        print("\nBez propozycji (%d), pokaż użytkownikowi jako jednorazowe, potem vsp learn %s once ID...:" % (len(rest), job["name"]))
        for i in rest:
            print("  %s %s" % (i["id"], i["what"]))


def typo(s):
    """Plain typography for anything written into rules/ and design systems: straight quotes, hyphen, three dots."""
    for x, y in (("“", '"'), ("”", '"'), ("„", '"'), ("‘", "'"), ("’", "'"), ("—", "-"),
                 ("–", "-"), ("…", "..."), ("|", "/")):
        s = s.replace(x, y)
    return re.sub(r"\bdewelop", "develop", s)


def print_prop(job, p, corr):
    by = {i["id"]: i for i in corr["items"]}
    ds_t, gen_t = targets(job, p)
    print("\n%s [%s] %s" % (p["id"], AREA_PL[p["area"]], p["text"]))
    if p.get("why"):
        print("   dlaczego: %s" % p["why"])
    for x in p["from"]:
        print("   z %s (%s): %s" % (x, by[x]["source"], by[x]["what"]))
    print("   design system (domyślnie): %s | ogólna: %s" % (ds_t, gen_t))
    for x in p.get("param") or []:
        print("   parametr: %s%s = %s" % ((x["file"] + ": ") if x.get("file") else "", x["key"], json.dumps(x["value"], ensure_ascii=False)))
    for s in p.get("seen") or []:
        print("   UWAGA: ten klucz był już: %s %s (job %s%s)" % (s["decision"], s["date"], s["job"], (", " + s["number"]) if s.get("number") else ""))


def rules_target(job, p):
    if p.get("file"):
        f = p["file"].replace(".md", "")
        pfx = p.get("prefix") or prefix_of(rules_file(f))
        return f, pfx
    if p["area"] == "cut":
        return ("horizontal", "PZ") if job.get("kind") == "episode" else ("reels", "RL")
    return RULES_AT[p["area"]]


def rules_file(name):
    return os.path.join(vsplib.config()["rules_dir"], name + ".md")


def prefix_of(path):
    m = re.search(r"^\| ([A-Z]{2,3})\d+ \|", open(path, encoding="utf-8").read(), re.M)
    if not m:
        raise SystemExit("W %s nie ma tabeli zasad: podaj --prefix" % path)
    return m.group(1)


def next_number(path, pfx):
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    nums = [int(x) for x in re.findall(r"^\| %s(\d+) \|" % re.escape(pfx), text, re.M)]
    return max(nums or [0]) + 1


def ds_files(job):
    d = vsplib.ds_dir(job["design_system"])
    return [os.path.join(d, f) for f in sorted(set(DS_FILE.values()))]


def next_ds_number(job):
    """Next free DS number in the whole design system: table rows in the area files and "**DSn**" points in README.md
    and every other .md (a README can hold rules as points; otherwise learn gives the same numbers to new table rows)."""
    if not job.get("design_system"):
        return 1
    d = vsplib.ds_dir(job["design_system"])
    nums = [next_number(f, "DS") - 1 for f in ds_files(job)]
    for root, _, files in os.walk(d):
        for f in files:
            if f.endswith(".md"):
                text = open(os.path.join(root, f), encoding="utf-8").read()
                for a, b in re.findall(r"(?:^\| DS(\d+) \||\*\*DS(\d+)\*\*)", text, re.M):
                    nums.append(int(a or b))
    return max(nums + [0]) + 1


def insert_row(path, pfx, row):
    """Adds the row after the last row of the table that holds pfx rules (or a new table at the end)."""
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    lines = text.rstrip("\n").split("\n") if text else []
    last = max([i for i, ln in enumerate(lines) if re.match(r"^\| %s\d+ \|" % re.escape(pfx), ln)] or [-1])
    if last < 0:
        lines += ["", "## Zasady z poprawek (vsp learn)", "", "| # | zasada | źródło |", "|---|---|---|", row]
    else:
        lines.insert(last + 1, row)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def set_param(path, key, value):
    data = vsplib.load_json(path)
    cur, parts = data, key.split(".")
    for k in parts[:-1]:
        if not isinstance(cur.get(k), dict):
            raise SystemExit("%s: nie ma %s w %s" % (key, k, path))
        cur = cur[k]
    old = cur.get(parts[-1], None)
    if parts[-1] not in cur and path == vsplib.CONFIG_PATH:
        raise SystemExit("%s: config.json nie ma takiego parametru (ogólna zasada zmienia tylko istniejące ustawienia)" % key)
    cur[parts[-1]] = value
    vsplib.save_json(path, data)
    return old


def cmd_decide(job, a):
    decide(job, a.id, a.decision, text=a.text, file=a.file, prefix=a.prefix, no_param=a.no_param, via="okno pytań", ds=a.ds)
    finish(job)


def decide(job, pid, decision, text=None, file=None, prefix=None, no_param=False, via="okno pytań", note=None, ds=None):
    a = argparse.Namespace(id=pid, decision=decision, text=text, file=file, prefix=prefix, no_param=no_param, ds=ds)
    path = os.path.join(ldir(job), "proposals.json")
    data = vsplib.load_json(path)
    p = next((x for x in data["items"] if x["id"] == a.id), None)
    if not p:
        raise SystemExit("Nie ma propozycji %s" % a.id)
    if p["status"] != "open":
        raise SystemExit("%s jest już rozstrzygnięta: %s" % (a.id, p["status"]))
    if note:
        p["note"] = note
    if a.text:
        p["text_proposed"], p["text"] = p["text"], typo(a.text)
    if a.file:
        p["file"] = a.file
    if a.prefix:
        p["prefix"] = a.prefix
    date = vsplib.today()
    source = "learn %s, job %s (%s)" % (date, job["name"], ", ".join(p["from"]))
    rec = {"key": p["key"], "text": p["text"], "area": p["area"], "decision": a.decision, "date": date, "job": job["name"],
           "from": p["from"], "ds": job.get("design_system"), "via": via}
    params = [] if a.no_param else (p.get("param") if isinstance(p.get("param"), list) else [p["param"]] if p.get("param") else [])
    if a.decision == "rules":
        f, pfx = rules_target(job, p)
        fp = rules_file(f)
        num = "%s%d" % (pfx, next_number(fp, pfx))
        if any(x.get("file") for x in params):
            raise SystemExit("param.file dotyczy tylko design systemu; zasada ogólna zmienia config.json (albo --no-param)")
        rec["param"] = [dict(x, target="config.json", old=set_param(vsplib.CONFIG_PATH, x["key"], x["value"])) for x in params]
        insert_row(fp, pfx, "| %s | %s | %s |" % (num, p["text"] + param_note(params), source))
        rec.update({"number": num, "where": "rules/%s.md" % f})
    elif a.decision == "ds":
        if not job.get("design_system"):
            raise SystemExit("Job nie ma design systemu")
        if a.ds:   # a rule for a subgroup while the job still runs on its parent
            if not vsplib.ds_exists(a.ds):
                raise SystemExit("Design system %r nie istnieje" % a.ds)
            job = dict(job, design_system=a.ds)
            rec["ds"] = a.ds
        fp = os.path.join(vsplib.ds_dir(job["design_system"]), DS_FILE[p["area"]])
        num = "DS%d" % next_ds_number(job)
        rec["param"] = []
        for x in params:   # x.file: another JSON of the design system (e.g. its caption preset captions/<name>.json)
            target = x.get("file") or "system.json"
            tp = os.path.normpath(os.path.join(vsplib.ds_dir(job["design_system"]), target))
            if not tp.startswith(vsplib.ds_dir(job["design_system"]) + os.sep) or not tp.endswith(".json") or not os.path.exists(tp):
                raise SystemExit("param.file %r: nie ma takiego pliku JSON w design systemie" % target)
            rec["param"].append(dict(x, target=target, old=set_param(tp, x["key"], x["value"])))
        insert_row(fp, "DS", "| %s | %s | %s |" % (num, p["text"] + param_note(params), source))
        rec.update({"number": num, "where": os.path.relpath(fp, vsplib.ROOT)})
    p.update({"status": a.decision, "decided": vsplib.now(), "number": rec.get("number"), "where": rec.get("where"), "via": via})
    log = learned()
    log.append(rec)
    vsplib.save_json(LEARNED, log)
    vsplib.save_json(path, data)
    print("%s: %s%s%s" % (p["id"], {"rules": "zasada ogólna", "ds": "zasada design systemu", "reject": "odrzucona"}[a.decision],
                          (" %s w %s" % (rec["number"], rec["where"])) if rec.get("number") else "",
                          "".join(", %s%s = %s (było %s)" % ((x["target"] + ": "), x["key"], json.dumps(x["value"], ensure_ascii=False),
                                                              json.dumps(x["old"], ensure_ascii=False)) for x in rec.get("param") or [])))


def finish(job):
    """Report + stage: learn is done when no proposal waits and every note of the user's has a decision."""
    data = vsplib.load_json(os.path.join(ldir(job), "proposals.json"))
    write_md(job)
    left = [x for x in data["items"] if x["status"] == "open"]
    rest = undecided(job)
    vsplib.set_stage(job, "learn", "waiting" if left or rest else "done",
                     ("%d propozycji czeka (okno pytań), %d uwag bez decyzji" % (len(left), len(rest))) if left or rest else "zasady: %s" % (", ".join(
                         "%s %s" % (x["number"], x["where"]) for x in data["items"] if x.get("number")) or "żadna nowa"))
    vsplib.save_job(job)



def targets(job, p):
    """Where the proposal would land: (design system target, general target) for the questions."""
    f, pfx = rules_target(job, p)
    ds = "%s/%s jako DS%d" % (job.get("design_system"), DS_FILE[p["area"]], next_ds_number(job)) if job.get("design_system") else None
    return ds, "rules/%s.md jako %s%d" % (f, pfx, next_number(rules_file(f), pfx))



def param_note(params):
    return "".join(" Parametr: `%s%s` = %s." % ((x["file"] + ": ") if x.get("file") else "", x["key"],
                                                json.dumps(x["value"], ensure_ascii=False)) for x in params or [])


# ---------- report ----------

def write_md(job):
    corr = jload(job, "learn", "corrections.json") or {"items": []}
    props = jload(job, "learn", "proposals.json") or {"items": []}
    lines = ["# Learn: %s" % job["name"], "", "Generowany przez `vsp learn`. Design system: `%s`." % job.get("design_system"), "",
             "## Poprawki użytkownika", ""]
    if not corr["items"]:
        lines.append("Brak.")
    for i in corr["items"]:
        lines.append("- %s [%s, %s] %s" % (i["id"], AREA_PL[i["area"]], i["source"], i["what"].replace("\n", " ")))
    lines += ["", "## Propozycje zasad", ""]
    if not props["items"]:
        lines.append("Jeszcze nie ma.")
    for p in props["items"]:
        st = {"open": "czeka na użytkownika", "rules": "zasada ogólna", "ds": "zasada design systemu", "once": "jednorazowa",
              "reject": "odrzucona"}.get(p["status"], p["status"])
        lines.append("- %s [%s] %s (z %s): **%s**%s" % (p["id"], AREA_PL[p["area"]], p["text"], ", ".join(p["from"]), st,
                                                       (" %s w `%s`" % (p["number"], p["where"])) if p.get("number") else ""))
    with open(os.path.join(ldir(job), "corrections.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def cmd_show(job, a):
    write_md(job)
    with open(os.path.join(ldir(job), "corrections.md"), encoding="utf-8") as f:
        print(f.read())


def cmd_note(job, a):
    path = os.path.join(ldir(job), "answers.json")
    notes = vsplib.load_json(path, [])
    notes.append({"at": vsplib.now(), "area": a.area, "text": typo(a.text)})
    vsplib.save_json(path, notes)
    print("zapisane (%d odpowiedzi z okna pytań w jobie)" % len(notes))


def main():
    ap = argparse.ArgumentParser(prog="vsp learn", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("collect")
    s.set_defaults(f=cmd_collect)
    s = sub.add_parser("once")
    s.add_argument("ids", nargs="+", metavar="pNN")
    s.set_defaults(f=cmd_once)
    s = sub.add_parser("brief")
    s.set_defaults(f=cmd_brief)
    s = sub.add_parser("propose")
    s.add_argument("--add", required=True)
    s.set_defaults(f=cmd_propose)
    s = sub.add_parser("decide")
    s.add_argument("id")
    s.add_argument("decision", nargs="?", default="ds", choices=["ds", "rules", "reject"],
                   help="domyślnie ds: zasada design systemu joba")
    s.add_argument("--text", help="treść po poprawce użytkownika")
    s.add_argument("--file", help="plik w rules/ (bez .md), gdy inny niż domyślny dla obszaru")
    s.add_argument("--prefix", help="prefiks numeru, gdy inny niż w pliku")
    s.add_argument("--no-param", action="store_true", help="zasada bez zmiany parametru")
    s.add_argument("--ds", help="inny design system niż joba (np. podgrupa, gdy job jest jeszcze na rodzicu)")
    s.set_defaults(f=cmd_decide)
    s = sub.add_parser("show")
    s.set_defaults(f=cmd_show)
    s = sub.add_parser("note")
    s.add_argument("text")
    s.add_argument("--area", choices=AREAS, default="general")
    s.set_defaults(f=cmd_note)
    a = ap.parse_args()
    job = vsplib.load_job(a.job)
    vsplib.no_learn(job, "vsp learn")   # a job without a design system leaves no rules or learning
    a.f(job, a)


if __name__ == "__main__":
    main()
