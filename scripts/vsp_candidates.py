"""vsp candidates: candidates for the cut, on word boundaries, in cut/candidates.json.

  vsp candidates JOB                    summary of cut/candidates.json
  vsp candidates JOB --auto [--script SKRYPT.md]
        episode: clear slips only: the same phrase (>= 2 words) said twice in a row with a pause (action: remove)
        ads:  takes of the same line said again, side by side (action: keep one take per group);
              with --script: the takes of each script sentence (draft_cut logic: last good take preselected)
        webinar: nothing mechanical; the agent picks reels (see --add)
  vsp candidates JOB --add PLIK.json    candidates written by the agent (list of objects, see below)
  vsp candidates JOB --remove c03 c07   drop candidates
  vsp candidates JOB --clear-auto       drop the mechanical ones before a new --auto
  vsp candidates JOB --set c05 default=false why="..."   the agent's verdict on a candidate

Agent candidate object: {"from": "w120", "to": "w188", "type": "reel|digression|repeat|false-start|take|other",
  "title": "...", "hook": "...", "payoff": "...", "why": "...", "group": "g01" (ads), "default": true|false,
  "segments": [["w150", "w170"], ["w120", "w149"]] (optional, webinar: the reel arranged, e.g. the hook sentence from
  the middle first; every piece inside from-to, in the order the reel plays; vsp cut plan cuts on their edges)}
"from"/"to" are word ids from transcribe/words.json (the same as in transcript.txt). The code checks the ids,
the order, the source and the length; it never judges the content (the agent does, rules/reels.md RP1-RP9).

Each candidate keeps whole words: "in"/"out" add the margin (config.json cut, default 6 frames before the first
word, 10 after the last), never past the middle of the pause to the next word. This step never cuts pauses; whether the job does is job.json "pauses" (OG1).
"""
import argparse
import os
import re
import sys
from difflib import SequenceMatcher

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

TYPES = ["reel", "take", "repeat", "false-start", "filler", "digression", "other"]
ACTION = {"webinar": "keep", "ads": "keep", "episode": "remove"}
NATURAL_REPEATS = {"tak", "nie", "no", "bardzo", "yes", "no", "very", "ok", "okej"}


def cut_dir(job):
    d = os.path.join(job["_dir"], "cut")
    os.makedirs(d, exist_ok=True)
    return d


def load(job):
    path = os.path.join(cut_dir(job), "candidates.json")
    data = vsplib.load_json(path, {"items": []})
    return path, data


def kind_of(job):
    k = job.get("kind")
    if k not in vsplib.KINDS:
        raise SystemExit("Job nie ma rodzaju. `vsp job set %s kind webinar|episode|ads`" % job["name"])
    return k


# ---------- one candidate ----------

def make(job, words, idx, raw, action, origin):
    """Validated candidate with times and margins, or SystemExit with what is wrong."""
    for key in ("from", "to"):
        if raw.get(key) not in idx:
            raise SystemExit("Kandydat %r: nie ma słowa %r w words.json" % (raw.get("title") or raw, raw.get(key)))
    i, j = idx[raw["from"]], idx[raw["to"]]
    if j < i:
        raise SystemExit("Kandydat %s-%s: 'to' jest przed 'from'" % (raw["from"], raw["to"]))
    srcs = {w["src"] for w in words[i:j + 1]}
    if len(srcs) > 1:
        raise SystemExit("Kandydat %s-%s obejmuje kilka źródeł: %s" % (raw["from"], raw["to"], ", ".join(srcs)))
    src = vsplib.source_of(job, words[i]["src"])
    fps = vsplib.source_fps(job, src)
    before, after = vsplib.margins(job)
    if action == "keep":
        lo, hi = vsplib.keep_bounds(words, i, j, fps, before, after)
    else:
        lo, hi = vsplib.remove_bounds(words, i, j, fps, before, after)
    typ = raw.get("type") or ("reel" if action == "keep" and not raw.get("group") else "other")
    if typ not in TYPES:
        raise SystemExit("Nieznany typ %r (typy: %s)" % (typ, ", ".join(TYPES)))
    item = {
        "type": typ, "action": action, "origin": origin, "src": src["name"],
        "from": raw["from"], "to": raw["to"],
        "start": words[i]["start"], "end": words[j]["end"],
        "in": round(lo, 3), "out": round(hi, 3), "duration": round(hi - lo, 2),
        "in_frame": vsplib.frames(lo, fps), "out_frame": vsplib.frames(hi, fps), "fps": fps,
        "words": j - i + 1, "text": vsplib.text_of(words, i, j),
    }
    for a, b in raw.get("segments") or []:
        if a not in idx or b not in idx or not (i <= idx[a] <= idx[b] <= j):
            raise SystemExit("Kandydat %s-%s: fragment %s-%s poza kandydatem albo odwrócony" % (raw["from"], raw["to"], a, b))
    for key in ("title", "hook", "payoff", "why", "group", "take", "default", "score", "segments"):
        if raw.get(key) not in (None, ""):
            item[key] = raw[key]
    item.setdefault("default", action == "keep" and typ != "take")
    return item


def renumber(items):
    def key(c):
        return (c.get("group") or "", c["start"]) if c.get("group") else ("", c["start"])
    items.sort(key=lambda c: (c["src"], c["start"], c.get("take", 0)))
    for n, c in enumerate(items, 1):
        c["id"] = "c%02d" % n
    return items


# ---------- episode: repeats, false starts, hesitations ----------

def units(words, pause):
    """Runs of words split at a hard sentence end or a pause >= `pause` s (and at a change of source)."""
    out, cur = [], []
    for k, w in enumerate(words):
        if cur and (w["src"] != words[cur[-1]]["src"] or w["start"] - words[cur[-1]]["end"] >= pause):
            out.append(cur)
            cur = []
        cur.append(k)
        if vsplib.ends_hard(w["text"]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def auto_episode(words, window, pause=0.3):
    """Only clear slips: the same phrase of at least 2 words said twice in a row, with a
    pause (or only hesitations) between the two sayings. The first saying goes, the second stays. A single
    repeated word, a rephrased restart, hesitations and digressions are not candidates."""
    toks = [vsplib.bare(w["text"]) for w in words]
    found, taken = [], set()
    n = len(words)
    for i in range(n):
        if i in taken or not toks[i] or "filler" in (words[i].get("flags") or []):
            continue
        for L in range(8, 1, -1):
            if i + L > n:
                continue
            phrase = toks[i:i + L]
            if not all(phrase) or set(phrase) <= NATURAL_REPEATS:
                continue
            k = i + L
            while k < n and "filler" in (words[k].get("flags") or []):
                k += 1  # only hesitations may sit between the two sayings
            if k + L > n or toks[k:k + L] != phrase or words[k]["src"] != words[i]["src"]:
                continue
            gap = words[k]["start"] - words[i + L - 1]["end"]
            if words[i + L - 1]["text"].endswith("?") or words[k]["start"] - words[i]["start"] > window:
                continue
            if gap < pause and k == i + L:
                continue  # said twice without a stop: usually emphasis, not a slip
            said = " ".join(w["text"] for w in words[i:i + L])
            taken.update(range(i, k))
            found.append({"from": words[i]["id"], "to": words[k - 1]["id"], "type": "repeat", "default": True,
                          "why": "%r powiedziane dwa razy (pauza %.1f s): zostaje drugie" % (said, gap)})
            break
    return found


# ---------- ads: takes ----------

def toks_of(words, unit):
    return [t for t in (vsplib.bare(words[k]["text"]) for k in unit) if t and t not in vsplib.FILLERS]


def auto_ads(words):
    """Group the sentences said more than once; each group is one line of the ad, its members are takes."""
    us = [u for u in units(words, 0.5) if toks_of(words, u)]
    tk = [toks_of(words, u) for u in us]
    parent = list(range(len(us)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a in range(len(us)):
        for b in range(a + 1, len(us)):
            ta, tb = tk[a], tk[b]
            short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
            sm = SequenceMatcher(None, ta, tb, autojunk=False)
            whole = sm.ratio()
            matched = sum(bl.size for bl in sm.get_matching_blocks())
            prefix = SequenceMatcher(None, short, long_[:len(short)], autojunk=False).ratio()
            if (min(len(ta), len(tb)) >= 3 and whole >= 0.6) or (len(short) >= 2 and prefix >= 0.8
                                                                  and matched >= len(short) * 0.8):
                parent[find(b)] = find(a)
    groups = {}
    for k in range(len(us)):
        groups.setdefault(find(k), []).append(k)
    # Script order: by the last take of each line (the final reading is usually in order).
    order = sorted(groups.values(), key=lambda g: g[-1])
    found = []
    for gn, members in enumerate(order, 1):
        longest = max(len(tk[m]) for m in members)
        full = [m for m in members if len(tk[m]) >= 0.8 * longest]
        pick = full[-1]
        for t, m in enumerate(members, 1):
            u = us[m]
            found.append({"from": words[u[0]]["id"], "to": words[u[-1]]["id"], "type": "take",
                          "group": "g%02d" % gn, "take": t, "default": m == pick,
                          "why": ("ostatnie pełne podejście" if m == pick else
                                  "niepełne podejście" if len(tk[m]) < 0.8 * longest else "wcześniejsze podejście")
                          if len(members) > 1 else "powiedziane raz"})
    return found


def script_sentences(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"^\s*#.*$", " ", text, flags=re.M)
    text = re.sub(r"[*_`\[\]()>]", " ", text)
    parts = re.split(r"(?<=[.!?])\s+|\n\s*\n", text)
    return [p.strip() for p in parts if len(p.split()) >= 2]


def auto_ads_script(words, script):
    """draft_cut logic from the export: every place each script sentence was (mostly) said is a take."""
    trans = [vsplib.bare(w["text"]) for w in words]
    found = []
    sents = script_sentences(script)
    all_takes = []
    for s in sents:
        sent = [t for t in (vsplib.bare(x) for x in s.split()) if t]
        anchors, width, takes = set(sent[:3]), len(sent) + max(2, len(sent) // 4), []
        for j, tok in enumerate(trans):
            if tok not in anchors:
                continue
            sm = SequenceMatcher(None, sent, trans[j:j + width], autojunk=False)
            blocks = [bl for bl in sm.get_matching_blocks() if bl.size]
            score = sum(bl.size for bl in blocks) / max(1, len(sent))
            if score < 0.6 or not blocks:
                continue
            a, b = j + blocks[0].b, j + blocks[-1].b + blocks[-1].size - 1
            if takes and a <= takes[-1]["end"]:
                if score > takes[-1]["score"]:
                    takes[-1] = {"start": a, "end": b, "score": score}
                continue
            takes.append({"start": a, "end": b, "score": score})
        all_takes.append(takes)
    pos = 0
    for k, takes in enumerate(all_takes):
        cands = [t for t in takes if t["start"] >= pos]
        nxt = [t for t in all_takes[k + 1] if t["start"] >= pos] if k + 1 < len(all_takes) else []
        good = [t for t in cands if not nxt or any(x["start"] > t["end"] for x in nxt)]
        pick = (good or cands or [None])[-1] if (good or cands) else None
        if pick:
            pos = pick["end"] + 1
        for t_n, t in enumerate(takes, 1):
            found.append({"from": words[t["start"]]["id"], "to": words[t["end"]]["id"], "type": "take",
                          "group": "g%02d" % (k + 1), "take": t_n, "default": t is pick, "score": round(t["score"], 2),
                          "title": sents[k][:80],
                          "why": "zgodność ze skryptem %.0f%%%s" % (t["score"] * 100,
                                                                   ", ostatnie dobre podejście" if t is pick else "")})
    return found


# ---------- report ----------

def write_report(job, data):
    fps = job.get("fps", 25)
    lines = ["# Kandydaci: %s (%s)" % (job["name"], data["kind"]), "",
             "Generowany przez `vsp candidates`. Akcja: %s. Margines: %d kl. przed, %d kl. po." % (
                 "zostawiamy zaznaczone" if data["action"] == "keep" else "wycinamy zaznaczone",
                 data["margin"][0], data["margin"][1]), "",
             "| id | typ | od-do | tc | długość | domyślnie | tekst | dlaczego |", "|---|---|---|---|---|---|---|---|"]
    for c in data["items"]:
        text = c["text"] if len(c["text"]) < 90 else c["text"][:87] + "..."
        lines.append("| %s | %s%s | %s-%s | %s | %.1f s | %s | %s | %s |" % (
            c["id"], c["type"], " %s/%s" % (c["group"], c.get("take")) if c.get("group") else "",
            c["from"], c["to"], vsplib.tc(c["in"], fps), c["duration"], "tak" if c.get("default") else "-",
            ((c.get("title") + ": ") if c.get("title") else "") + text.replace("|", "/"),
            (c.get("why") or "").replace("|", "/")))
    with open(os.path.join(cut_dir(job), "candidates.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def save(job, path, data):
    renumber(data["items"])
    data["updated"] = vsplib.now()
    vsplib.save_json(path, data)
    write_report(job, data)


def main():
    ap = argparse.ArgumentParser(prog="vsp candidates", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--script", help="ads: skrypt reklamy (markdown/tekst)")
    ap.add_argument("--add", help="plik JSON z kandydatami od agenta")
    ap.add_argument("--remove", nargs="*")
    ap.add_argument("--clear-auto", action="store_true")
    ap.add_argument("--set", nargs="+", metavar=("ID", "KEY=VALUE"), help="np. --set c05 default=false why=...")
    a = ap.parse_args()

    job = vsplib.load_job(a.job)
    kind = kind_of(job)
    words = vsplib.load_words(job)
    idx = vsplib.word_index(words)
    path, data = load(job)
    data.update({"job": job["name"], "kind": kind, "action": ACTION[kind], "margin": list(vsplib.margins(job))})
    items = data["items"]
    changed = False

    if a.clear_auto or a.auto:
        items[:] = [c for c in items if c.get("origin") != "auto"]
        changed = True
    if a.auto:
        if kind == "episode":
            raw = auto_episode(words, vsplib.config()["cut"].get("repeat_window_s", 8))
        elif kind == "ads":
            raw = auto_ads_script(words, open(a.script, encoding="utf-8").read()) if a.script else auto_ads(words)
        else:
            raw = []
            print("webinar: kandydatów na rolki wybiera agent (rules/reels.md RP1-RP9, 'nie na siłę'). "
                  "Zapisz je w JSON i daj `vsp candidates %s --add PLIK`." % job["name"])
        items += [make(job, words, idx, r, ACTION[kind], "auto") for r in raw]
    if a.add:
        raw = vsplib.load_json(a.add)
        raw = raw.get("items", raw) if isinstance(raw, dict) else raw
        new = [make(job, words, idx, r, ACTION[kind], "agent") for r in raw]
        cfg = vsplib.config()["cut"]
        for c in new:
            if c["type"] == "reel" and not cfg["reel_min_s"] <= c["duration"] <= cfg["reel_max_s"]:
                print("uwaga: rolka %s-%s ma %.1f s (zakres %d-%d s)" % (c["from"], c["to"], c["duration"],
                                                                      cfg["reel_min_s"], cfg["reel_max_s"]))
        items += new
        changed = True
    if a.remove:
        before = len(items)
        items[:] = [c for c in items if c.get("id") not in set(a.remove)]
        print("usunięte: %d" % (before - len(items)))
        changed = True
    if a.set:
        hit = [c for c in items if c.get("id") == a.set[0]]
        if not hit:
            raise SystemExit("Nie ma kandydata %s" % a.set[0])
        for kv in a.set[1:]:
            k, _, v = kv.partition("=")
            if k not in ("default", "why", "title", "hook", "payoff", "type"):
                raise SystemExit("--set zmienia tylko: default, why, title, hook, payoff, type")
            hit[0][k] = (v.lower() in ("1", "true", "tak")) if k == "default" else v
        changed = True
    if changed:
        data.setdefault("created", vsplib.now())
        save(job, path, data)
        vsplib.set_stage(job, "candidates", "done" if items else "pending", "%d kandydatów" % len(items))
        vsplib.save_job(job)
    by = {}
    for c in items:
        by[c["type"]] = by.get(c["type"], 0) + 1
    print("%s: %d kandydatów (%s), akcja: %s" % (job["name"], len(items),
                                               ", ".join("%s %d" % kv for kv in sorted(by.items())) or "-",
                                               data["action"]))
    print(os.path.join(cut_dir(job), "candidates.md"))


if __name__ == "__main__":
    main()
