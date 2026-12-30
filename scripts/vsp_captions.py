"""vsp captions: the caption layer of a job (captions-kit engine + the design system's preset).

  vsp captions JOB cues [--preset NAME] [--format 9x16|16x9|1x1]
                          cut/readback.json (words in timeline time) -> captions/cues.json; then build + render
                          straight away
  vsp captions JOB import PLIK.json
                          cue edits written by the agent from the user's markers ({base: cues.json "updated", cues:
                          [{words, lines, x...}], look: {...}}) -> captions/cues.json
  vsp captions JOB y Y --from S --to S
                          own height of the cues starting in [S, S) seconds (fraction of the frame, - = preset),
                          e.g. under the chin of a face that fills the frame; kept on import
  vsp captions JOB restyle
                          the design system's changed preset on the cues the job already has (cues.json keeps a
                          snapshot of the preset): cues, hidden words and text fixes stay
  vsp captions JOB read   NP11: every reel's captions as sentences, with marks ([?] low score, [cięcie], [ukryte],
                          changed words) for the agent's sense check before the render
  vsp captions JOB build  captions/pieces/pNN/ (HyperFrames compositions) + captions/render.json
  vsp captions JOB render [--force]
                          ProRes 4444 with alpha per piece, workers from the core count (OG9), cache by key (OG4): <media_dir>/Napisy/<key>.mov,
                          next to the material (vsplib.media_dir)
  vsp captions JOB check  resolve/captions_result.json (resolve/captions.py) against captions/render.json

Times: every word comes from cut/readback.json (rec_in/rec_out = frames from the timeline start), so the layer
matches the timeline the user confirmed. The layer is split into pieces at pauses longer than 2 s (and at most
60 s each): a change in one caption re-renders only its piece, and nothing is rendered over long silence.
"""
import argparse
import hashlib
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

KIT = os.path.join(vsplib.ROOT, "captions-kit")
RUNTIME = os.path.join(KIT, "runtime.js")
GSAP = os.path.join(vsplib.ROOT, "node_modules", "gsap", "dist", "gsap.min.js")
HF = os.path.join(vsplib.ROOT, "node_modules", ".bin", "hyperframes")
SPLIT = {"max_words": 5, "max_chars": 28, "max_lines": 2, "line_chars": 16, "max_dur": 2.6, "min_dur": 0.5,
         "gap_break": 0.6, "hold": 0.25, "lead": 0.0, "drop_fillers": True,  # = DEFAULTS.split in runtime.js
         "hold_gap": 0.0, "min_read": 0.0, "drop_openers": False, "borrow": 0.0}
# hold_gap (s): a caption stays up through a pause up to this long, until the next one; min_read (s): a phrase said faster than this costs
#   more in the split, so short flashes merge with a neighbour; borrow (s): a caption still shorter than min_dur starts
#   up to this much earlier when the previous one has time to spare; drop_openers: a reel does not open its captions with a
#   connector.
OPENERS = ("czyli", "i", "więc", "no", "a", "bo", "że", "natomiast", "jakby")
PIECE_GAP_S, PIECE_MAX_S = 2.0, 60.0


def cdir(job):
    d = os.path.join(job["_dir"], "captions")
    os.makedirs(d, exist_ok=True)
    return d


def preset_for(job, name=None):
    """(name, preset json, where) for the job: --preset, else the design system's system.json -> captions."""
    ds = vsplib.job_ds(job) if job.get("design_system") or vsplib.is_no_ds(job) else {}
    cap = ds.get("captions") or {}
    name = name or job.get("captions_preset") or cap.get("preset")
    if not name and vsplib.is_no_ds(job):
        raise SystemExit("STOP: ustawienia joba nie mają presetu napisów (ds/system.json -> captions.preset). Job bez "
                         "design systemu: preset zapisujesz tylko w %s/captions/NAZWA.json (może mieć \"base\": preset "
                         "z captions-kit), nigdy w captions-kit/presets ani w design systemie." % vsplib.job_ds_dir(job))
    if not name:
        raise SystemExit("STOP: design system %s nie ma presetu napisów (system.json -> captions.preset). "
                         "Nowy preset: pytanie do użytkownika, captions-kit czy design system (NP5)." % job.get("design_system"))
    name, preset, where = vsplib.caption_preset(name, ds)
    var = next((v for v in cap.get("variants") or [] if v.get("id") == cap.get("variant")), None)
    if var:  # the variant the user picked on the design system page: overrides on top of the preset
        preset = vsplib.deep_merge(preset, {k: v for k, v in var.items() if k not in ("id", "label", "note", "ref")})
        where += ", wariant %s" % var["id"]
    own = os.path.join(job["_dir"], "captions", "override.json")
    if os.path.exists(own):  # settings of this job only, the design system stays
        preset = vsplib.deep_merge(preset, vsplib.load_json(own))
        where += ", ustawienia joba captions/override.json"
    return name, preset, where


def fmt_of(job, rb, given=None):
    if given:
        return given
    return vsplib.fmt_of_rb(job, rb)   # 9x16 | 16x9 | 1x1 | 4x3 (e.g. 4096x3072, rendered at 2048x1536)


def orphan(t):
    """NP6: a one-letter word (w, z, i, a, o, u, W, Z...) never ends a line: it goes to the next line with its word."""
    t = str(t).strip()
    return len(t) == 1 and t.isalpha()


def split_lines(words, n_lines, line_chars):
    """Break a cue into at most n_lines lines, as even as possible; one line when it fits line_chars.
    NP6: never after a one-letter word (no break point left: one line)."""
    texts = [w["t"] for w in words]
    total = len(" ".join(texts))
    if n_lines < 2 or total <= line_chars or len(words) < 2:
        return [len(words)]
    best, cut = None, len(words)
    for k in range(1, len(words)):
        if orphan(texts[k - 1]):
            continue
        a, b = len(" ".join(texts[:k])), len(" ".join(texts[k:]))
        score = max(a, b) + (0.5 if a > b else 0)  # ties: the shorter line on top reads worse, prefer it below
        if best is None or score < best:
            best, cut = score, k
    return [cut, len(words) - cut] if cut < len(words) else [len(words)]


def timing(cues, sp, fps):
    """start/end of every cue from its words: lead before, hold after, never into the next cue, min_dur if room."""
    frame = 1.0 / fps
    for i, c in enumerate(cues):
        ws = [w for ln in c["lines"] for w in ln]
        # at / until: the cue's
        # own start and end in timeline seconds instead of the speech times
        c["start"] = round(max(0.0, c["at"] if c.get("at") is not None else ws[0]["s"] - sp["lead"]), 3)
        c["end"] = round(c["until"] if c.get("until") is not None else ws[-1]["e"] + sp["hold"], 3)
    for i, c in enumerate(cues):
        nxt = cues[i + 1]["start"] if i + 1 < len(cues) else None
        if nxt is not None:
            if sp.get("hold_gap") and c.get("until") is None and nxt - c["end"] <= sp["hold_gap"]:
                c["end"] = round(nxt - frame, 3)       # through the pause, up to the next caption
            c["end"] = min(c["end"], round(nxt - frame, 3))
        if c["end"] - c["start"] < sp["min_dur"] and c.get("until") is None:
            want = c["start"] + sp["min_dur"]
            c["end"] = round(min(want, nxt - frame) if nxt is not None else want, 3)
        c["end"] = max(c["end"], round(c["start"] + frame, 3))
    if sp.get("borrow"):   # a caption still too short starts a little earlier, on the previous one's spare time
        for i in range(1, len(cues)):
            c, p = cues[i], cues[i - 1]
            need = sp["min_dur"] - (c["end"] - c["start"])
            if need <= 0 or c.get("at") is not None or p.get("until") is not None or p["end"] < c["start"] - 2 * frame:
                continue
            k = min(need, sp["borrow"], (p["end"] - p["start"]) - sp["min_dur"])
            if k > frame:
                c["start"] = round(c["start"] - k, 3)
                p["end"] = round(c["start"] - frame, 3)
    return cues


# split.phrases: a caption is a phrase. Within
# the hard breaks (sentence end, pause >= gap_break, a cut) the break points are chosen together (least cost): after a
# comma, colon or dash; before a conjunction or a relative pronoun; never after a preposition, a conjunction, a number
# ("6 | razy") or before "się"; few one-word captions. The limits (max_words, max_chars, max_dur) stay hard.
PREP = set("w we z ze na do od po przez dla o u przy za pod nad przed bez ku między wśród dzięki według zamiast oprócz "
           "około obok wokół podczas spośród poza".split())
CONJ = set("i a ale lub albo oraz czy że żeby aby bo ponieważ więc gdy kiedy jeśli jeżeli jak niż choć chociaż "
           "a_nie który która które którzy którego której których którym którymi gdzie dlatego zanim dopóki "
           "tylko także też nawet".split())
OPEN = set("że żeby aby bo ponieważ gdy kiedy jeśli jeżeli który która które którzy którego której których "
           "którym którymi gdzie ale albo lub oraz czy niż dlatego zanim".split())
CLITIC = set("mi mu go nam nas wam was im".split())
WEAK_END = PREP | CONJ | set("nie się to ten ta te tak jest są być mój moja twój twoja nasz nasza swój swoja swoje "
                            "jeden jedna jedno co czy tym tego tej tych taki taka takie bardzo coraz ponad prawie aż".split())


def bare(t):
    return re.sub(r"[^\w%]", "", str(t).lower())


def gap_cost(prev, nxt):
    """Cost of a caption ending with prev and the next starting with nxt."""
    pt, nt = str(prev["t"]), str(nxt["t"])
    pb, nb = bare(pt), bare(nt)
    c = 0.0
    if re.search(r"[,;:]['\")]*$", pt) or pt.endswith(("-", "\u2013")):
        c -= 4
    if nb in OPEN:
        c -= 2.5
    if orphan(pt):
        c += 30                     # NP6
    elif pb in WEAK_END:
        c += 7
    if re.search(r"\d", pt) and not re.search(r"[,;:.]$", pt):
        c += 9                      # "6 | razy", "86 | tysięcy": a number stays with what it counts
    if nb == "się" or nb in CLITIC:
        c += 5                      # "się", "nam", "mu" lean on the word before
    if re.search(r"(ych|ich|ymi|imi|ego|iego|emu|iemu|ej|iej)$", pb) and not re.search(r"[,;:.?!]$", pt):
        c += 3                      # an adjective or a possessive before its noun ("prostych | promptach")
    return c


def phrase_cues(seg, sp):
    """Best split of one segment (list of words, no hard break inside) into captions: dynamic programming."""
    n = len(seg)
    best = [0.0] + [None] * n
    back = [0] * (n + 1)
    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            ws = seg[i:j]
            k = len(ws)
            if k > 1 and (k > sp["max_words"] or len(" ".join(w["t"] for w in ws)) > sp["max_chars"]
                          or ws[-1]["e"] - ws[0]["s"] > sp["max_dur"]):
                break
            if best[i] is None:
                continue
            cost = best[i] + 1.0 + (5.0 if k == 1 and n > 1 else 0) + (gap_cost(seg[j - 1], seg[j]) if j < n else 0)
            if sp.get("min_read") and n > 1 and ws[-1]["e"] - ws[0]["s"] < sp["min_read"]:
                cost += 16.0 * (sp["min_read"] - (ws[-1]["e"] - ws[0]["s"])) / sp["min_read"] + 4.0
            if best[j] is None or cost < best[j]:
                best[j], back[j] = cost, i
    out, j = [], n
    while j > 0:
        out.insert(0, seg[back[j]:j])
        j = back[j]
    return out


def make_cues(placed, sp, fps):
    if sp.get("phrases"):
        segs, cur = [], []
        for w in placed:
            if cur:
                prev = cur[-1]
                if w["s"] - prev["e"] >= sp["gap_break"] or vsplib.ends_hard(prev["t"]) or w.get("run") != prev.get("run"):
                    segs.append(cur)
                    cur = []
            cur.append(w)
        if cur:
            segs.append(cur)
        return [{"words": [w["w"] for w in ws], "l": split_lines(ws, sp["max_lines"], sp["line_chars"]), "_ws": list(ws)}
                for seg in segs for ws in phrase_cues(seg, sp)]
    cues, cur = [], []

    def close():
        if cur:
            cues.append({"words": [w["w"] for w in cur], "l": split_lines(cur, sp["max_lines"], sp["line_chars"]),
                         "_ws": list(cur)})
    for w in placed:
        if cur:
            prev = cur[-1]
            chars = len(" ".join(x["t"] for x in cur + [w]))
            if (len(cur) >= sp["max_words"] or chars > sp["max_chars"] or w["e"] - cur[0]["s"] > sp["max_dur"]
                    or w["s"] - prev["e"] >= sp["gap_break"] or vsplib.ends_hard(prev["t"])
                    or w.get("run") != prev.get("run")):   # a cut on V1: a caption never runs across it
                carry = []   # NP6: "w" opens the next cue; also "i w" (every one-letter word at the end goes along)
                while len(cur) > 1 and orphan(cur[-1]["t"]) and w.get("run") == prev.get("run"):
                    carry.insert(0, cur.pop())
                close()
                cur = carry
        cur.append(w)
    close()
    return cues


SENT_END = re.compile(r"[.?!\u2026][\"')\]]*$")


def sentence_case(cues, gap=8.0):
    """A caption sentence starts with a capital letter: the first word after . ? ! ... and the
    first word of a reel (a pause longer than `gap` s, i.e. the 320-frame gap) is capitalised. Words like iPhone or
    eBay (a capital inside) stay as they are. Returns the list of (cue id, word id) that changed."""
    prev, changed = None, []
    for c in cues:
        for ln in c["lines"]:
            for w in ln:
                t = w["t"]
                new_sentence = prev is None or SENT_END.search(prev["t"]) or w["s"] - prev["e"] > gap
                if new_sentence and t[:1].isalpha() and t[:1].islower() and not any(ch.isupper() for ch in t[1:]):
                    w["t"] = t[:1].upper() + t[1:]
                    changed.append((c["id"], w["w"]))
                prev = w
    return changed


def materialize(cues, words_by_id, sp, fps, texts=None):
    """cue list [{id?, words, l, t?}] -> cues with lines of {t, s, e, w} and times. texts: word id -> text override
    ("" hides the word)."""
    out = []
    for n, c in enumerate(cues, 1):
        ws = []
        for wid in c["words"]:
            w = words_by_id[wid]
            t = (c.get("t") or {}).get(wid, (texts or {}).get(wid, w["t"]))
            if t.strip():
                ws.append({"t": t.strip(), "s": w["s"], "e": w["e"], "w": wid, **({"x": True} if wid in (c.get("x") or []) else {}),
                           **({"r": True} if wid in (c.get("r") or []) else {}), **({"g": True} if wid in (c.get("g") or []) else {})})
        if not ws:
            continue
        if c.get("at") is not None:   # a cue with its own start: the words come in together from it (2 frames apart)
            for i, w in enumerate(ws):
                w["s"] = round(float(c["at"]) + i * 2.0 / fps, 3)
        counts, lines, k = [x for x in (c.get("l") or [len(ws)]) if x > 0], [], 0
        for cnt in counts:
            if k < len(ws):
                lines.append(ws[k:k + cnt])
                k += cnt
        if k < len(ws):
            if lines:
                lines[-1] += ws[k:]
            else:
                lines.append(ws[k:])
        out.append({"id": "c%03d" % n, "words": c["words"], "lines": lines,
                    **({"t": c["t"]} if c.get("t") else {}), **({"x": c["x"]} if c.get("x") else {}),
                    **({"r": c["r"]} if c.get("r") else {}), **({"g": c["g"]} if c.get("g") else {}),
                    **({"y": c["y"]} if c.get("y") is not None else {}),
                    **{k: round(float(c[k]), 3) for k in ("at", "until") if c.get(k) is not None}})
    sentence_case(out)
    return timing(out, sp, fps)


NO_RESOLVE_HIDE = ()   # without Resolve also these count as full-frame when a preset has
# through_boards: false; under a list only the captions go (their words hidden in the cues), the shade stays


def covers(job):
    """[start, end] of the graphics that fill the frame (graphics.components with full_frame): no captions under them."""
    # NP8: captions run through the whole reel, also over a
    # full-frame board; only a preset with through_boards: false hides them under the board
    # NP18: the same with and without Resolve, only
    # through_boards decides
    no_resolve = job.get("workflow") in ("hyperframes", "editor")
    if (preset_for(job)[1] or {}).get("through_boards", True):
        return []
    ds = vsplib.job_ds(job)
    full = {c["kind"] for c in (ds.get("graphics") or {}).get("components") or [] if c.get("full_frame")}
    if no_resolve:
        full |= set(NO_RESOLVE_HIDE)
    p = os.path.join(job["_dir"], "graphics", "plan.json")
    if not full or not os.path.exists(p):
        return []
    # a board with pos top / bottom is a split (half the frame, the speaker in the other half): the captions stay in the
    # middle
    return sorted([i["start"], i["end"]] for i in vsplib.load_json(p)["items"]
                  if i["kind"] in full and not i.get("off") and i.get("pos") not in ("top", "bottom")
                  and not i.get("captions"))   # "captions": true - captions and shade run over this board


def under(w, cov):
    m = (w["s"] + w["e"]) / 2
    return any(a <= m < b for a, b in cov)


def text_fixes(job):
    """captions/text.json: word id -> caption text (punctuation, capitals, a misheard word; `vsp captions JOB text`)."""
    path = os.path.join(cdir(job), "text.json")
    return vsplib.load_json(path) if os.path.exists(path) else {}


def placed_words(job, rb):
    """Words on the timeline in timeline seconds, fillers marked, in timeline order; captions/text.json applied."""
    words = {w["id"]: w for w in vsplib.load_words(job)}
    fix = text_fixes(job)
    fps = rb["fps"]
    out = []
    for p in sorted(rb["words"], key=lambda p: p["rec_in"]):
        w = words.get(p.get("src_id", p["id"]), {})
        out.append({"w": p["id"], "t": fix.get(p["id"], p["text"]), "s": round(p["rec_in"] / fps, 3), "e": round(p["rec_out"] / fps, 3),
                    "filler": "filler" in (w.get("flags") or []), "run": p.get("run")})
    return out


def drop_openers(shown, gap=8.0):
    """The first caption of a reel (after a pause longer than `gap` s) starts on the first word that carries meaning:
    "Czyli ...", "No i ...", "I ..." lose the connector (only on the caption; the audio stays)."""
    out, prev, i = [], None, 0
    while i < len(shown):
        w = shown[i]
        if prev is None or w["s"] - prev["e"] > gap:
            j = i
            while j < len(shown) - 1 and j - i < 2 and bare(shown[j]["t"]) in OPENERS and not re.search(r"[.?!]$", shown[j]["t"]):
                j += 1
            if j > i:
                nxt = dict(shown[j])
                t = nxt["t"]
                if t[:1].islower() and not any(ch.isupper() for ch in t[1:]):
                    nxt["t"] = t[:1].upper() + t[1:]
                out.append(nxt); prev = nxt; i = j + 1
                continue
        out.append(w); prev = w; i += 1
    return out


def cmd_text(job, a):
    """Word texts of the captions: a JSON {word id: text} merged into captions/text.json ('-' clears it). Applied by
    `cues` (the split into captions sees the punctuation). Ids come from cut/readback.json."""
    path = os.path.join(cdir(job), "text.json")
    rb = load_rb(job)
    ids = {w["id"] for w in rb["words"]}
    cur = {} if a.file == "-" else (vsplib.load_json(path) if os.path.exists(path) else {})
    new = {} if a.file == "-" else vsplib.load_json(a.file)
    bad = [k for k in new if k not in ids]
    if bad:
        raise SystemExit("słowa spoza timeline'u: %s" % ", ".join(bad[:10]))
    for k, v in new.items():
        if not str(v).strip():
            raise SystemExit("pusty tekst dla %s (ukrycie słowa: vsp captions JOB import)" % k)
        if re.search("[\u2018\u2019\u201c\u201d\u2013\u2014\u2026]", v):
            raise SystemExit("typografia: proste cudzysłowy, dywiz, trzy kropki (%s: %s)" % (k, v))
    cur.update(new)
    vsplib.save_json(path, cur)
    print("%s: %d poprawek tekstu (nowych %d); vsp captions JOB cues, żeby weszły" % (path, len(cur), len(new)))


def load_rb(job):
    path = os.path.join(job["_dir"], "cut", "readback.json")
    if not os.path.exists(path):
        raise SystemExit("STOP: brak cut/readback.json. Napisy liczymy od timeline'u po readbacku (vsp readback JOB).")
    rb = vsplib.load_json(path)
    if job["stages"].get("readback", {}).get("status") != "done":
        print("uwaga: readback nie jest zaakceptowany (vsp readback JOB --accept); czasy mogą się jeszcze zmienić")
    return rb


def cmd_cues(job, a):
    rb = load_rb(job)
    name, preset, where = preset_for(job, a.preset)
    fmt = fmt_of(job, rb, a.format)
    p = vsplib.deep_merge(preset, (preset.get("formats") or {}).get(fmt, {}))
    sp = vsplib.deep_merge(SPLIT, p.get("split") or {})
    if (p.get("anim") or {}).get("lead") is not None:  # a variant may move the lead with the animation 
        sp["lead"] = p["anim"]["lead"]
    words = placed_words(job, rb)
    cov = covers(job)
    shown = [w for w in words if not (sp["drop_fillers"] and w["filler"]) and not under(w, cov)]
    if sp.get("drop_openers"):
        shown = drop_openers(shown)
    by_id = {w["w"]: w for w in words}
    cues = materialize(make_cues(shown, sp, rb["fps"]), by_id, sp, rb["fps"])
    for c in cues:   # a caption never runs into a full-frame board
        c["end"] = round(min([c["end"]] + [a for a, b in cov if c["start"] < a < c["end"]]), 3)
    W, H = vsplib.config()["defaults"]["formats"][fmt]
    data = {"job": job["name"], "updated": vsplib.now(), "timeline": rb["timeline"], "readback_at": rb["read_at"],
            "fps": rb["fps"], "frames": rb["frames"], "format": fmt, "width": W, "height": H,
            "preset_name": name, "preset_from": where, "preset": preset, "split": sp,
            "words": [{"w": w["w"], "t": w["t"], "s": w["s"], "e": w["e"], **({"filler": True} if w["filler"] else {})}
                      for w in words],
            "cues": cues, "covers": cov, "confirmed": True, "look": {}}
    if a.preset:
        job["captions_preset"] = a.preset
    vsplib.save_json(os.path.join(cdir(job), "cues.json"), data)
    vsplib.save_json(os.path.join(cdir(job), "proposal.json"), data)   # before the user's corrections (vsp learn)
    vsplib.set_stage(job, "captions", "running", "napisy: %d linii z presetu %s; dalej build + render" % (len(cues), name))
    vsplib.save_job(job)
    nfill = sum(1 for w in words if sp["drop_fillers"] and w["filler"])
    print("%s: %d napisów z %d słów (preset %s z %s, format %s %dx%d, %d wahań ukrytych, %d słów pod %d planszami)" % (
        os.path.join(cdir(job), "cues.json"), len(cues), len(words), name, where, fmt, W, H, nfill,
        len(words) - len(shown) - nfill, len(cov)))


def cmd_import(job, a):
    raw = vsplib.load_json(a.file)
    raw = raw["data"] if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
    path = os.path.join(cdir(job), "cues.json")
    data = vsplib.load_json(path)
    if raw.get("base") != data["updated"]:
        raise SystemExit("Edycje zrobione na innej wersji napisów (%s, teraz %s): weź base z captions/cues.json"
                         % (raw.get("base"), data["updated"]))
    by_id = {w["w"]: w for w in data["words"]}
    seen = set()
    for c in raw.get("cues") or []:
        bad = [w for w in c.get("words", []) if w not in by_id]
        if bad or not c.get("words"):
            raise SystemExit("Napis z nieznanymi słowami: %s" % (bad or c))
        dup = seen.intersection(c["words"])
        if dup:
            raise SystemExit("Słowa w dwóch napisach: %s" % ", ".join(sorted(dup)))
        seen.update(c["words"])
    # an edit without "y" keeps the cue's own height (vsp captions JOB y) while the cue keeps its words
    ys = {tuple(c["words"]): c["y"] for c in data["cues"] if c.get("y") is not None}
    raw_cues = [dict(c, y=c.get("y", ys.get(tuple(c.get("words") or [])))) for c in raw.get("cues") or []]
    look = raw.get("look") or {}
    sp = vsplib.deep_merge(data["split"], look.get("split") or {})   # tempo (look.split)
    if (look.get("anim") or {}).get("lead") is not None:
        sp["lead"] = look["anim"]["lead"]
    cues = materialize(raw_cues, by_id, sp, data["fps"])
    if look.get("font"):  # only fonts from the catalog (config.json caption_fonts): the render needs the same file
        cat = {f["file"]: f for f in vsplib.config().get("caption_fonts", [])}
        if look["font"].get("file") not in cat:
            raise SystemExit("Font %r spoza katalogu caption_fonts" % look["font"])
        look["font"] = dict(cat[look["font"]["file"]])
    old = {tuple(c["words"]): c for c in data["cues"]}
    changed = sum(1 for c in cues if old.get(tuple(c["words"]), {}).get("lines") != c["lines"])
    data.update({"cues": cues, "confirmed": True, "imported": vsplib.now(),
                 "saved": raw.get("saved"), "notes": raw.get("notes") or "", "look": look})
    if look:
        print("wygląd zmieniony: %s" % ", ".join(sorted(look)))
    vsplib.save_json(path, data)
    vsplib.set_stage(job, "captions", "running", "napisy poprawione: %d linii; dalej build + render" % len(cues))
    vsplib.save_job(job)
    print("%s: %d napisów, zmienionych %d%s" % (
        job["name"], len(cues), changed,
        ("\n  uwaga użytkownika: " + data["notes"]) if data.get("notes") else ""))


# ---------- pieces + render ----------

PAGE = """<!doctype html>
<html lang="pl">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={W}, height={H}" />
    <title>Napisy {job} {piece}</title>
    <script src="assets/gsap.min.js"></script>
    <script src="assets/runtime.js"></script>
    <style>
      @font-face {{ font-family: "{family}"; src: url("assets/{font_file}"); font-weight: {weight}; font-display: block; }}{em_face}
      html, body {{ margin: 0; padding: 0; background: transparent; }}
      #root {{ position: relative; width: 100%; height: 100%; overflow: hidden; background: transparent; }}
    </style>
  </head>
  <body>
    <div id="root" class="ck" data-composition-id="captions" data-start="0" data-width="{W}" data-height="{H}" data-duration="{dur}">
{cues}
    </div>
    <script>
      var DATA = {data};
      document.fonts.ready.then(function () {{
        var P = CaptionsKit.resolve(DATA.preset, DATA.format);
        var tl = CaptionsKit.mount(document.getElementById("root"), DATA.cues, P, {{ W: {W}, H: {H}, dom: false, moves: DATA.moves, dur: {dur} }});
        window.__timelines["captions"] = tl;
      }});
    </script>
  </body>
</html>
"""


def esc(s):
    return html.escape(str(s), quote=True)


def cue_html(c):
    """Same markup as CaptionsKit.cueHTML(cue, {clip: true}) in runtime.js."""
    lines = "".join('<div class="ln">%s</div>' % "".join(
        '<span class="w%s" data-s="%s" data-e="%s">%s</span>' % ((" em" if w.get("x") else "") + (" rd" if w.get("r") else "") + (" bg" if w.get("g") else ""),
                                                             num(w["s"]), num(w["e"]), esc(w["t"])) for w in ln)
        for ln in c["lines"])
    top = (' style="top: %s%%"' % num(c["y"] * 100)) if c.get("y") is not None else ""
    return ('      <div class="cue clip" id="cue-%s"%s data-start="%s" data-duration="%s" data-track-index="1">'
            '<div class="cue-in">%s</div></div>' % (esc(c["id"]), top, num(c["start"]), num(max(0.04, c["end"] - c["start"])), lines))


def num(x):
    r = round(x, 3)
    return ("%d" % r) if r == int(r) else ("%s" % r)


def reels(rb, fps):
    """The reels of the timeline: program parts, with a short hole in V1 covered by a cutaway on a higher track counted as the same reel."""
    merged = []
    for a0, b0 in vsplib.program_parts(rb):
        if merged and a0 - merged[-1][1] <= PIECE_GAP_S * fps:
            merged[-1][1] = b0
        else:
            merged.append([a0, b0])
    return [tuple(x) for x in merged]


def pieces_of(cues, fps, cov=(), parts=None):
    """Cues in pieces; a full-frame board between two cues (cov) always ends the piece, so the shade under the
    captions never lies over the board.
    parts [(rec_in, rec_out)] (the program parts, when nothing hides the captions): NP8, one piece covers its reel from the first to the last frame, shade included,
    pauses inside do not split it; only a reel longer than 60 s is split, piece against piece without a gap."""
    if parts:
        out = []
        # a board that hides the captions (through_boards: false) cuts the reel's piece (captions and shade) for its whole length
        cut = sorted((int(round(x * fps)), int(round(y * fps))) for x, y in cov)
        spans = []
        for a, b in parts:
            cur = a
            for x, y in cut:
                if y <= cur or x >= b:
                    continue
                if x > cur:
                    spans.append((cur, x))
                cur = max(cur, y)
            if cur < b:
                spans.append((cur, b))
        for a, b in spans:
            # the last caption's hold
            # never runs past the end of the material, so the piece (and the shade) ends with the reel
            # a cue that starts up to 0.2 s before the first frame (lead of the first word) starts with the reel: it used to
            # fall between the pieces and never showed
            mine = [dict(c, start=round(max(c["start"], a / fps), 3), end=round(min(c["end"], b / fps), 3)) for c in cues
                    if a - 0.2 * fps <= round(c["start"] * fps, 3) < b and c["end"] * fps > a]
            if not mine:
                continue
            groups, cur = [], []
            for c in mine:
                if cur and c["end"] - cur[0]["start"] > PIECE_MAX_S:
                    groups.append(cur)
                    cur = []
                cur.append(c)
            groups.append(cur)
            bounds = [a] + [int(math.floor(g[0]["start"] * fps)) for g in groups[1:]] + [max(b, int(math.ceil(groups[-1][-1]["end"] * fps)))]
            for g, r0, r1 in zip(groups, bounds, bounds[1:]):
                out.append({"rec_in": r0, "frames": r1 - r0, "cues": g})
        for n, x in enumerate(out, 1):
            x["piece"] = "p%02d" % n
        return out
    groups, cur = [], []
    for c in cues:
        if cur and (c["start"] - cur[-1]["end"] > PIECE_GAP_S or c["end"] - cur[0]["start"] > PIECE_MAX_S
                    or any(cur[-1]["end"] - 0.01 <= a < c["start"] for a, b in cov)):
            groups.append(cur)
            cur = []
        cur.append(c)
    if cur:
        groups.append(cur)
    out, prev_out = [], 0
    for n, g in enumerate(groups, 1):
        # one frame of air on each side, but pieces never overlap (one track) and never cut into the next caption
        rec_in = max(prev_out, int(math.floor(g[0]["start"] * fps)) - 1)
        rec_out = int(math.ceil(g[-1]["end"] * fps)) + 1
        if n < len(groups):
            rec_out = max(rec_in + 1, min(rec_out, int(math.floor(groups[n][0]["start"] * fps))))
        # the frame of air never reaches onto a board that starts right after the piece
        rec_out = max(rec_in + 1, min([rec_out] + [int(round(x * fps)) for x, _ in cov if g[-1]["start"] < x]))
        prev_out = rec_out
        out.append({"piece": "p%02d" % n, "rec_in": rec_in, "frames": rec_out - rec_in, "cues": g})
    return out


def shift(c, t0):
    return dict(c, start=round(max(0.0, c["start"] - t0), 3), end=round(c["end"] - t0, 3),
                lines=[[dict(w, s=round(w["s"] - t0, 3), e=round(w["e"] - t0, 3)) for w in ln] for ln in c["lines"]])


def font_file(preset):
    f = os.path.expanduser((preset.get("font") or {}).get("file") or "")
    if not f or not os.path.exists(f):
        raise SystemExit("Preset %s: brak pliku fontu %r (font.file)" % (preset.get("name"), f))
    return f


def em_font_file(preset):
    """The file of the emphasised word's own face (emphasis.family, e.g. Newsreader Italic), None when it uses the
    line's font. The preview takes it from Google Fonts (font.google), the render needs the same face as a file."""
    em, font = preset.get("emphasis") or {}, preset.get("font") or {}
    if not (em.get("family") or em.get("style") or em.get("weight")):
        return None
    f = os.path.expanduser(em.get("file") or "")
    if not f and (em.get("family") or font.get("family")) == font.get("family") and not em.get("style"):
        return None  # only another weight of the line's (variable) font file
    if not f or not os.path.exists(f):
        raise SystemExit("Preset %s: wyróżnienie w %s %s %s bez pliku fontu (emphasis.file): render musi mieć ten sam krój "
                         "co podgląd" % (preset.get("name"), em.get("family") or font.get("family"), em.get("style") or "",
                                         em.get("weight") or ""))
    if em.get("style") == "italic" and not is_italic(f):
        raise SystemExit("Preset %s: emphasis.file %s nie jest kursywą (italicAngle 0), a emphasis.style = italic: "
                         "potrzebny plik Italic, inaczej render da prosty krój" % (preset.get("name"), f))
    return f


def is_italic(path):
    """post.italicAngle != 0 or OS/2 fsSelection bit 0 (stdlib, sfnt tables)."""
    import struct
    with open(path, "rb") as fh:
        d = fh.read()
    tabs = {}
    for i in range(struct.unpack(">H", d[4:6])[0]):
        tag, _, off, ln = struct.unpack(">4sIII", d[12 + 16 * i:28 + 16 * i])
        tabs[tag] = off
    if b"post" in tabs and struct.unpack(">i", d[tabs[b"post"] + 4:tabs[b"post"] + 8])[0] != 0:
        return True
    return b"OS/2" in tabs and bool(struct.unpack(">H", d[tabs[b"OS/2"] + 62:tabs[b"OS/2"] + 64])[0] & 1)


def sha(*parts):
    h = hashlib.sha1()
    for p in parts:
        h.update(p if isinstance(p, bytes) else str(p).encode("utf-8"))
    return h.hexdigest()[:16]


def fsfx(data, a):
    """("", format) for the job's own format, ("-1x1", "1x1") for the Ads 1:1 copy (layout of that format)."""
    f = getattr(a, "format", None)
    return ("", data["format"]) if not f or f == data["format"] else ("-" + f, f)


def cmd_y(job, a):
    """Own height of the cues that start in [from, to) seconds: e.g. under the chin of a face that fills the frame
   . Keeps the accept; the next build re-renders those pieces."""
    path = os.path.join(cdir(job), "cues.json")
    data = vsplib.load_json(path)
    y = None if a.value == "-" else float(a.value)
    if y is not None and not 0.12 <= y <= 0.8:   # RL1: the hard limits; the default is 0.72 H (RL5)
        raise SystemExit("y %.3f poza pasem z RL1 (0,12-0,80 H)" % y)
    hit = []
    for c in data["cues"]:
        if a.t0 - 0.001 <= c["start"] < a.t1:
            if y is None:
                c.pop("y", None)
            else:
                c["y"] = y
            hit.append(c["id"])
    vsplib.save_json(path, data)
    print("%s: %d napisów %s-%s s -> y %s (%s)" % (path, len(hit), a.t0, a.t1, a.value, ", ".join(hit)))


def cmd_moves(job, a):
    """Moves of the whole caption layer: a JSON list [{start, end, y, d?, in?, out?}] in seconds of the timeline: between
    start and end the cues sit at height y and travel there with the split screen . '-' clears them.
    Keeps the accept; the next build re-renders the pieces they touch."""
    path = os.path.join(cdir(job), "cues.json")
    data = vsplib.load_json(path)
    moves = [] if a.file == "-" else vsplib.load_json(a.file)
    # RL1 (0,12-0,80 H) is the safe zone of a vertical reel; a 16:9 video (a website, no app UI over it) may put the
    # captions in the band under a split screen
    top = 0.8 if data.get("height", 1920) > data.get("width", 1080) else 0.95
    for m in moves:
        if not 0.12 <= float(m["y"]) <= top:
            raise SystemExit("y %.3f poza pasem (0,12-%.2f H)" % (m["y"], top))
        if not m["end"] > m["start"]:
            raise SystemExit("ruch bez długości: %s" % m)
    data["moves"] = sorted(moves, key=lambda m: m["start"])
    vsplib.save_json(path, data)
    print("%s: %d ruchów warstwy napisów" % (path, len(moves)))


def cmd_build(job, a):
    data = vsplib.load_json(os.path.join(cdir(job), "cues.json"))
    suf, fmt = fsfx(data, a)
    if suf:
        W, H = vsplib.config()["defaults"]["formats"][fmt]
        data = dict(data, format=fmt, width=W, height=H)
    fps, W, H = data["fps"], data["width"], data["height"]
    preset = effective_preset(data)
    resolved = vsplib.deep_merge(preset, (preset.get("formats") or {}).get(data["format"], {}))
    ffile = font_file(resolved)
    efile = em_font_file(resolved)
    with open(RUNTIME, "rb") as f:
        runtime = f.read()
    with open(GSAP, "rb") as f:
        gsap = f.read()
    with open(ffile, "rb") as f:
        font_key = sha(f.read())
    em_face = ""
    if efile:
        em = resolved["emphasis"]
        with open(efile, "rb") as f:
            font_key = sha(font_key, f.read())
        em_face = ('\n      @font-face { font-family: "%s"; src: url("assets/%s"); font-style: %s; font-weight: %s; font-display: block; }'
                   % (esc(em.get("family") or resolved["font"]["family"]), esc(os.path.basename(efile)), em.get("style") or "normal",
                      em.get("weight") or resolved["font"].get("weight", 800)))
    root = os.path.join(cdir(job), "pieces" + suf)

    def part_of(p):   # OG15: a material with its captions in several pieces: "napisy cz. 2", never a second "v"
        same = [q for q in groups if vsplib.material_label(job, q["rec_in"]) == vsplib.material_label(job, p["rec_in"])]
        return " cz. %d" % (same.index(p) + 1) if len(same) > 1 else ""
    if os.path.isdir(root):
        shutil.rmtree(root)  # rebuilt every time from cues.json (OG5); renders live in <media_dir>/Napisy
    items = []
    # boards of the current graphics plan (the plan can move after the cues were proposed): a caption never runs onto a
    # full-frame board
    cov = covers(job)   # NP8 / NP18: the preset now, not the cues' old covers
    cues = [dict(c, end=round(min([c["end"]] + [x for x, _ in cov if c["start"] < x < c["end"]]), 3)) for c in data["cues"]]
    rb_path = os.path.join(job["_dir"], "cut", "readback.json")
    parts = reels(vsplib.load_json(rb_path), fps) if os.path.exists(rb_path) else None
    groups = list(pieces_of(cues, fps, cov, parts))
    for p in groups:
        t0 = p["rec_in"] / fps
        cues = [shift(c, t0) for c in p["cues"]]
        d = os.path.join(root, p["piece"])
        os.makedirs(os.path.join(d, "assets"))
        shutil.copy(RUNTIME, os.path.join(d, "assets", "runtime.js"))
        shutil.copy(GSAP, os.path.join(d, "assets", "gsap.min.js"))
        shutil.copy(ffile, os.path.join(d, "assets", os.path.basename(ffile)))
        if efile:
            shutil.copy(efile, os.path.join(d, "assets", os.path.basename(efile)))
        pdur = p["frames"] / fps
        moves = [dict(m, start=round(m["start"] - t0, 3), end=round(m["end"] - t0, 3)) for m in data.get("moves") or []
                 if m["end"] > t0 and m["start"] < t0 + pdur]   # the layer moves with a split screen (cmd_moves)
        payload = json.dumps({"preset": preset, "format": data["format"], "cues": cues, "moves": moves}, ensure_ascii=False).replace("<", "\\u003c")
        page = PAGE.format(W=W, H=H, job=esc(job["name"]), piece=p["piece"], dur=num(math.floor(p["frames"] / fps * 1000) / 1000),  # never round up: HF would add a frame
                           family=esc(resolved["font"]["family"]), font_file=esc(os.path.basename(ffile)),
                           weight=resolved["font"].get("weight", 800), em_face=em_face, cues="\n".join(cue_html(c) for c in cues),
                           data=payload)
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
            f.write(page)
        vsplib.save_json(os.path.join(d, "hyperframes.json"), {"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
                                                               "paths": {"assets": "assets"}})
        key = sha(page, runtime, gsap, font_key, fps, W, H)
        item = {"piece": p["piece"], "rec_in": p["rec_in"], "frames": p["frames"], "key": key,
                "cues": [c["id"] for c in p["cues"]], "dir": os.path.relpath(d, job["_dir"]),
                "file": vsplib.render_file(vsplib.media_dir(job, "captions"), "%s - napisy%s%s" % (vsplib.material_label(job, p["rec_in"]), part_of(p), (" " + suf.strip("-")) if suf else ""),
                                           key, legacy=os.path.join(vsplib.media_dir(job, "captions"), key + ".mov"))}
        sh = resolved.get("shade") or {}
        if sh.get("enabled"):  # the gradient under the captions: its own layer and track (CIEŃ NAPISÓW)
            clear = split_until(job, p["rec_in"])
            if clear:
                sh = dict(sh, skip=clear)
            skey = sha(json.dumps(sh, sort_keys=True), W, H, fps, p["frames"])
            item["shade"] = sh
            item["shade_file"] = vsplib.render_file(vsplib.media_dir(job, "captions"), "%s - cień napisów%s%s" % (vsplib.material_label(job, p["rec_in"]), part_of(p), (" " + suf.strip("-")) if suf else ""),
                                                    skey, legacy=os.path.join(vsplib.media_dir(job, "captions"), "shade-" + skey + ".mov"))
        items.append(item)
    if getattr(a, "only", None):
        items = keep_rendered(job, items, os.path.join(cdir(job), "render%s.json" % suf), set(a.only.split(",")))
    out = {"job": job["name"], "built": vsplib.now(), "timeline": data["timeline"], "fps": fps, "width": W, "height": H,
           "format": data["format"], "preset": data["preset_name"], "pieces": items}
    vsplib.save_json(os.path.join(cdir(job), "render%s.json" % suf), out)
    cached = sum(1 for i in items if os.path.exists(os.path.join(job["_dir"], i["file"])))
    print("%d kawałków (%s), w cache: %d, do renderu: %d" % (len(items), ", ".join(
        "%s %s+%d kl." % (i["piece"], vsplib.tc(i["rec_in"] / fps, fps), i["frames"]) for i in items), cached, len(items) - cached))


def keep_rendered(job, items, path, only):
    """build --only m28: a fix of one material. The pieces of the other materials keep their finished files, also when the
    captions kit has changed since (their look was accepted as rendered); they are only moved on the timeline."""
    import vsp_review
    mats = vsp_review.materials(job, vsplib.load_readback(job))
    if only - {m["id"] for m in mats}:
        raise SystemExit("--only: nie ma materiału %s" % ", ".join(sorted(only - {m["id"] for m in mats})))
    mat = lambda p: next((m["id"] for m in mats if m["rec_in"] <= p["rec_in"] < m["rec_out"]), None)
    old = {}
    for p in vsplib.load_json(path, {"pieces": []})["pieces"]:
        if os.path.exists(os.path.join(job["_dir"], p["file"])):
            old.setdefault((tuple(p["cues"]), p["frames"]), p)
    out, miss = [], []
    for p in items:
        q = old.get((tuple(p["cues"]), p["frames"])) if mat(p) not in only else None
        if q:
            p = dict(q, piece=p["piece"], rec_in=p["rec_in"], dir=p["dir"])
        elif mat(p) not in only:
            miss.append(p["piece"])
        out.append(p)
    if miss:
        print("UWAGA: bez gotowego pliku o tych samych napisach, do renderu: %s" % ", ".join(miss))
    return out


def effective_preset(data):
    """The preset of the job with the job's look changes (cues.json "look") on top."""
    return vsplib.deep_merge(data["preset"], data.get("look") or {})


def split_until(job, rec_in):
    """Frames from the start of a reel that stand in a split screen (vsp reels, the hook board's "split" in extra.json): the lower
    half is a full picture of its own there, so the shade under the captions begins after it."""
    vs = vsplib.load_json(os.path.join(job["_dir"], "layers", "extra.json"), {}).get("video") or []
    return next((int(x["split"]) for x in vs if x.get("split") and x["rec_in"] == rec_in), 0)


def render_shade(sh, W, H, fps, frames, out):
    """A vertical gradient with alpha (ProRes 4444): one frame drawn by ffmpeg geq, repeated."""
    h = max(0.05, min(1.0, float(sh.get("height", 0.45))))
    op = max(0.0, min(1.0, float(sh.get("opacity", 0.55))))
    col = (sh.get("color") or "#000000").lstrip("#")
    r, g, b = int(col[0:2], 16), int(col[2:4], 16), int(col[4:6], 16)
    rp = h * max(0.05, min(1.0, float(sh.get("ramp", 1.0))))   # ramp: the part of the height where it rises to opacity
    y0 = "H*%f" % (1 - h)
    a = ("if(gte(Y,%s),255*%f*min(1,(Y-%s)/(H*%f)),0)" % (y0, op, y0, rp) if sh.get("side", "bottom") != "top"
         else "if(lte(Y,H*%f),255*%f*min(1,(H*%f-Y)/(H*%f)),0)" % (h, op, h, rp))
    png = out + ".png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=%dx%d:d=1" % (W, H),
                    "-vf", "format=rgba,geq=r=%d:g=%d:b=%d:a='%s'" % (r, g, b, a), "-frames:v", "1", png], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", str(fps), "-i", png,
                    *(["-vf", "colorchannelmixer=aa=0:enable='lt(n,%d)'" % sh["skip"]] if sh.get("skip") else []), "-frames:v", str(frames),
                    "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-r", str(fps), out + ".part.mov"], check=True)
    os.replace(out + ".part.mov", out)
    os.remove(png)


def frames_of(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                          "stream=nb_read_packets,pix_fmt,codec_name", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    s = json.loads(out)["streams"][0]
    return int(s["nb_read_packets"]), s.get("pix_fmt"), s.get("codec_name")


def cmd_render(job, a):
    suf, _ = fsfx(vsplib.load_json(os.path.join(cdir(job), "cues.json")), a)
    rpath = os.path.join(cdir(job), "render%s.json" % suf)
    r = vsplib.load_json(rpath)
    import vsp_review   # reels rejected on the draft are not rendered
    pieces = vsp_review.wanted_pieces(job, r["pieces"], r["fps"])
    for p in pieces:   # files next to the material (vsplib.media_dir); old jobs: captions/cache in the job
        for f in (p["file"], p.get("shade_file")):
            if f:
                os.makedirs(os.path.dirname(os.path.join(job["_dir"], f)), exist_ok=True)
    vsplib.set_stage(job, "captions", "running", "render %d kawałków" % len(pieces))
    vsplib.save_job(job)
    todo = []
    for p in pieces:
        out = os.path.join(job["_dir"], p["file"])
        if os.path.exists(out) and not a.force:
            p["cached"] = True
            continue
        p["cached"] = False
        todo.append((p["piece"], os.path.join(job["_dir"], p["dir"]), out))
    if todo:
        vsplib.hf_render_many(todo, r["fps"])   # OG9: równolegle, wszystkie rdzenie
    done = len(todo)
    for p in pieces:
        if p.get("shade_file") and not os.path.exists(os.path.join(job["_dir"], p["shade_file"])):
            print("cień %s (%d kl.)..." % (p["piece"], p["frames"]), flush=True)
            render_shade(p["shade"], r["width"], r["height"], vsplib.hf_fps(r["fps"]), p["frames"], os.path.join(job["_dir"], p["shade_file"]))
    bad = []
    for p in pieces:
        n, pix, codec = frames_of(os.path.join(job["_dir"], p["file"]))
        p.update({"rendered_frames": n, "pix_fmt": pix, "codec": codec})
        if n != p["frames"]:
            bad.append("%s: %d kl. zamiast %d" % (p["piece"], n, p["frames"]))
        if not (pix or "").startswith(("yuva", "rgba", "argb", "bgra", "abgr", "gbrap")):
            bad.append("%s: %s bez alfy" % (p["piece"], pix))
        if p.get("shade_file"):
            n2, pix2, _ = frames_of(os.path.join(job["_dir"], p["shade_file"]))
            if n2 != p["frames"] or not (pix2 or "").startswith("yuva"):
                bad.append("%s: cień %d kl. %s" % (p["piece"], n2, pix2))
    r["rendered"] = vsplib.now()
    vsplib.save_json(rpath, r)
    size = sum(os.path.getsize(os.path.join(job["_dir"], f)) for p in pieces for f in (p["file"], p.get("shade_file")) if f)
    print("wyrenderowane: %d, z cache: %d, razem %.0f MB%s" % (done, len(pieces) - done, size / 1e6,
                                                              ("\nBŁĘDY: " + "; ".join(bad)) if bad else ""))
    if bad:
        sys.exit(1)
    vsplib.set_stage(job, "captions", "running", "warstwa gotowa (%d kawałków); wstaw: resolve/captions.py" % len(pieces))
    vsplib.save_job(job)


def cmd_check(job, a):
    suf, _ = fsfx(vsplib.load_json(os.path.join(cdir(job), "cues.json")), a)
    r = vsplib.load_json(os.path.join(cdir(job), "render%s.json" % suf))
    res = vsplib.load_json(os.path.join(job["_dir"], "resolve", "captions_result%s.json" % suf))
    # the user cuts the captions track by hand (graphics put in place of captions); these fragments are
    # kept, so a piece may stand on the track in parts: every part lies inside the piece and plays the matching
    # frames of its file (src_in = rec_in - piece start).
    frags = {}
    for it in res["items"]:
        frags.setdefault(it["clip"], []).append(it)
    bad = []
    mine = {os.path.basename(p["file"]) for p in r["pieces"]}
    for p in r["pieces"]:
        name = os.path.basename(p["file"])
        its = frags.get(name)
        if not its:
            if any(i["rec_in"] < p["rec_in"] + p["frames"] and i["rec_out"] > p["rec_in"] for k, v in frags.items() if k not in mine for i in v):
                continue   # the whole piece was replaced by the user's own clips
            bad.append("%s: nie ma na traku" % p["piece"])
            continue
        for it in its:
            if it["rec_in"] < p["rec_in"] or it["rec_out"] > p["rec_in"] + p["frames"] or it["src_in"] != it["rec_in"] - p["rec_in"]:
                bad.append("%s: na timeline %d-%d (źródło od %d), plan %d-%d" % (p["piece"], it["rec_in"], it["rec_out"], it["src_in"], p["rec_in"], p["rec_in"] + p["frames"]))
        whole = len(its) == 1 and its[0]["rec_in"] == p["rec_in"] and its[0]["rec_out"] - its[0]["rec_in"] == p["frames"]
        if not whole and sum(i["rec_out"] - i["rec_in"] for i in its) > p["frames"]:
            bad.append("%s: kawałki na traku dłuższe niż kawałek planu" % p["piece"])
    manual = [k for k in frags if k not in mine]
    if manual:
        print("ręczne podmiany użytkownika na traku napisów (zostają): %d klipów" % sum(len(frags[k]) for k in manual))
    for p in r["pieces"]:
        if p.get("shade_file"):
            # pieces of the same length share one shade file: match by file and position
            it = {(i["clip"], i["rec_in"]): i for i in res.get("shade_items", [])}.get((os.path.basename(p["shade_file"]), p["rec_in"]))
            if not it or it["rec_out"] - it["rec_in"] != p["frames"]:
                bad.append("%s: cień nie zgadza się z planem" % p["piece"])
    extra = [k for k, v in frags.items() if k not in mine and not any(
        any(i["rec_in"] >= p["rec_in"] and i["rec_out"] <= p["rec_in"] + p["frames"] for i in v) for p in r["pieces"])]
    if extra:
        bad.append("na traku są inne klipy poza kawałkami napisów: %s" % ", ".join(extra))
    if bad:
        print("NIEZGODNE z planem:\n  " + "\n  ".join(bad))
        sys.exit(1)
    print("OK: %d kawałków napisów na %s (trak V%d %s), klatka w klatkę z planem" % (
        len(r["pieces"]), res["timeline"], res["track"], res.get("track_name", "")))
    if suf:
        return
    vsplib.set_stage(job, "captions", "done", "%d kawałków na V%d %s" % (len(r["pieces"]), res["track"], res["timeline"]))
    vsplib.save_job(job)


# ---------- read: sense check (NP11) ----------

LOW_SCORE = 0.3   # WhisperX alignment score: a weak hint only ('ludzie' instead of 'luzie' had 0.82); reading decides


def cmd_read(job, a):
    """NP11: the captions of
    every reel as whole sentences, for the agent to read before the render. Marks what usually hides an error:
    [?] a word WhisperX heard with low confidence (score < 0.3), [cięcie] a change of clip on V1 inside a sentence
    (a word cut off, a sentence glued from two people), [ukryte] hidden words, [x->y] a word whose text was changed."""
    data = vsplib.load_json(os.path.join(cdir(job), "cues.json"))
    rb = vsplib.load_json(os.path.join(job["_dir"], "cut", "readback.json"))
    fps = data["fps"]
    src = {w["id"]: w for w in vsplib.load_words(job)}
    run_of = {w["id"]: w["run"] for w in rb["words"]}
    parts = reels(rb, fps)
    marks = sorted(rb.get("markers") or [], key=lambda m: m["frame"])
    shown = {}
    for c in data["cues"]:
        for ln in c["lines"]:
            for w in ln:
                shown[w["w"]] = w["t"]
    flags = 0
    for n, (p0, p1) in enumerate(parts, 1):
        mk = next((m for m in marks if p0 - 2 <= m["frame"] <= p0 + 2), None)
        print("== %s (%s-%s)" % ((mk or {}).get("name") or "Materiał %d" % n, vsplib.tc(p0 / fps, fps), vsplib.tc(p1 / fps, fps)))
        out, prev_run, prev_t = [], None, ""
        for w in data["words"]:
            if not p0 <= w["s"] * fps < p1 + 1:
                continue
            base = src.get(w["w"].split("~")[0], {})
            raw = base.get("text", w["t"])
            t = shown.get(w["w"])
            run = run_of.get(w["w"])
            tag = ""
            if prev_run and run and run != prev_run and prev_t and not vsplib.ends_hard(prev_t):
                tag += "[cięcie] "
            prev_run = run or prev_run
            if t is None or not t.strip():
                out.append(tag + "[ukryte: %s]" % raw)
                flags += 1
                continue
            if t.lower() != raw.lower():   # sentence case alone is not a change
                tag += "[%s->]" % raw
            if (base.get("score") if base.get("score") is not None else 1) < LOW_SCORE:
                tag += "[?]"
            flags += bool(tag)
            out.append(tag + t)
            prev_t = t
        print(" ".join(out))
    print("\nznaczniki: %d. Przeczytaj każde zdanie: ma mieć sens, zgadzać się z tym, co słychać, i kończyć się tam, gdzie kończy "
          "się wypowiedź (NP11). Poprawki: vsp captions JOB import / text." % flags)


def cmd_restyle(job, a):
    """New look of the design system's preset on the cues the job already has: cues.json "preset" is a snapshot taken by `cues`, so a changed preset would only reach the job by
    cutting the cues again and losing the corrections. restyle swaps the snapshot; cues, hidden words, text fixes, heights
    and the job's own look stay as they are."""
    path = os.path.join(cdir(job), "cues.json")
    data = vsplib.load_json(path)
    name, preset, where = preset_for(job, data.get("preset_name"))
    if preset == data.get("preset"):
        print("%s: preset %s bez zmian" % (job["name"], name))
        return
    keys = sorted(k for k in set(preset) | set(data.get("preset") or {}) if preset.get(k) != (data.get("preset") or {}).get(k))
    data.update({"preset": preset, "preset_from": where, "updated": vsplib.now()})
    vsplib.save_json(path, data)
    vsplib.set_stage(job, "captions", "running", "nowy wygląd presetu %s (%s); dalej build + render" % (name, ", ".join(keys)))
    vsplib.save_job(job)
    print("%s: preset %s odświeżony (%s), napisów %d bez zmian" % (job["name"], name, ", ".join(keys), len(data["cues"])))


def main():
    ap = argparse.ArgumentParser(prog="vsp captions", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("cues")
    s.add_argument("--preset")
    s.add_argument("--format", choices=["9x16", "16x9", "1x1", "4x3"])
    s.set_defaults(f=cmd_cues)
    s = sub.add_parser("import")
    s.add_argument("file")
    s.set_defaults(f=cmd_import)
    s = sub.add_parser("y")
    s.add_argument("value", help="wysokość napisu jako część kadru (np. 0.74) albo - (z presetu)")
    s.add_argument("--from", dest="t0", type=float, required=True, help="s na timeline, początek napisu")
    s.add_argument("--to", dest="t1", type=float, required=True)
    s.set_defaults(f=cmd_y)
    s = sub.add_parser("text", help="poprawki tekstu słów (interpunkcja, wielkie litery, przekręcone słowo)")
    s.add_argument("file", help="JSON {id słowa: tekst} albo - (bez poprawek)")
    s.set_defaults(f=cmd_text)
    s = sub.add_parser("moves", help="ruchy całej warstwy napisów (np. do góry przy split screenie)")
    s.add_argument("file", help="JSON [{start, end, y, d?, in?, out?}] w s timeline'u albo - (bez ruchów)")
    s.set_defaults(f=cmd_moves)
    s = sub.add_parser("restyle", help="nowy wygląd presetu design systemu na istniejących napisach (cięcia i poprawki zostają)")
    s.set_defaults(f=cmd_restyle)
    s = sub.add_parser("read", help="NP11: napisy całymi zdaniami ze znacznikami do sprawdzenia sensu")
    s.set_defaults(f=cmd_read)
    s = sub.add_parser("build")
    s.add_argument("--unconfirmed", action="store_true", help="bez znaczenia (zgodność wstecz)")
    s.add_argument("--only", help="m28,...: poprawka tych materiałów, pozostałe zostają przy gotowych plikach napisów")
    s.add_argument("--format", choices=["9x16", "16x9", "1x1", "4x3"], help="Ads 1:1: ta sama warstwa w układzie 1:1")
    s.set_defaults(f=cmd_build)
    s = sub.add_parser("render")
    s.add_argument("--force", action="store_true")
    s.add_argument("--format", choices=["9x16", "16x9", "1x1", "4x3"])
    s.set_defaults(f=cmd_render)
    s = sub.add_parser("check")
    s.add_argument("--format", choices=["9x16", "16x9", "1x1", "4x3"])
    s.set_defaults(f=cmd_check)
    a = ap.parse_args()
    a.f(vsplib.load_job(a.job), a)


if __name__ == "__main__":
    main()
