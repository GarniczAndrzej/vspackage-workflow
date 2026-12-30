"""vsp transcribe: WhisperX words with aligned timing, language detection, PL/EN glossary.

  vsp transcribe JOB [--source NAME] [--language pl|en] [--model large-v3] [--force]
  vsp transcribe JOB --refix          # only re-apply the glossary and flags to the saved raw output
  vsp transcribe JOB --source NAME --range 600-1200   # only that part of the source (seconds)

A source without a file (a multicam clip) is transcribed from the audio Resolve renders for it
(resolve/audio.py -> transcribe/<source-slug>/source_audio.wav + source_audio.json with its start in the source).
Word times are always seconds of the SOURCE (the clip in Media Pool), whatever part was transcribed.

Per source, in <job>/transcribe/<source-slug>/: audio.wav (16 kHz mono), raw.json (WhisperX output, untouched).
For the job, in <job>/transcribe/:
  words.json      every word: id, src, text, start, end (seconds in the source file), score, flags
  transcript.txt  readable lines with word ids and pause markers (the format from the export)
Nothing is cut here: fillers and stutters are only flagged (rules OG1, RL10).
"""
import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "whisperx_worker.py")
PAUSE_MARK = 0.6  # seconds; a longer gap gets its own line in transcript.txt


# ---------- sources ----------

def pick_sources(job, name):
    srcs = job.get("sources") or []
    if not srcs:
        raise SystemExit("Job nie ma źródeł. Najpierw intake (resolve/intake.py) albo `vsp job source JOB --add PLIK`.")
    if name:
        hit = [s for s in srcs if s["name"] == name or vsplib.slugify(s["name"]) == vsplib.slugify(name)]
        if not hit:
            raise SystemExit("Nie ma źródła %r. Są: %s" % (name, ", ".join(s["name"] for s in srcs)))
        return hit
    chosen = [s for s in srcs if s.get("transcribe")]
    return chosen or srcs[:1]


def pick_model(path):
    """large-v3 (config.json transcribe.model). Long recordings can take a faster
    model (transcribe.long_model); large-v3 is the default for both."""
    cfg = vsplib.config()["transcribe"]
    minutes = vsplib.ffprobe(path)["duration"] / 60
    return cfg["long_model"] if minutes > cfg["long_minutes"] else cfg["model"]


def extract_audio(src, dst, start=None, end=None):
    cmd = ["ffmpeg", "-v", "error", "-y"]
    if start:
        cmd += ["-ss", "%.3f" % start]
    if end:
        cmd += ["-to", "%.3f" % end]
    subprocess.run(cmd + ["-i", src, "-vn", "-ac", "1", "-ar", "16000", dst], check=True)


def audio_input(job, src, sdir):
    """(file, offset, start, end): the file to read, the source time at its t=0, and the part to cut from it
    (in the file's own time). Raises SystemExit with the next step when a multicam has no rendered audio yet."""
    rng = src.get("range") or [None, None]
    if src.get("path") and os.path.exists(src["path"]):
        return src["path"], 0.0, rng[0], rng[1]
    meta = os.path.join(sdir, "source_audio.json")
    if os.path.exists(meta):
        m = vsplib.load_json(meta)
        off = m["start_s"]
        a = max(0.0, rng[0] - off) if rng[0] is not None else None
        b = (rng[1] - off) if rng[1] is not None else None
        return m["wav"], off, a, b
    raise SystemExit(
        "Źródło %s nie ma pliku (%s). Najpierw audio z Resolve (MCP run_script_unsafe):\n"
        "  exec(open(\"%s/resolve/audio.py\").read()); result = start_source_audio(resolve, \"%s\", \"%s\", %s, %s)\n"
        "  potem finish_source_audio(resolve, \"%s\", result[\"job_id\"]) aż done=True."
        % (src["name"], src.get("type"), vsplib.ROOT, job["_path"], src["name"], rng[0], rng[1], job["_path"]))


def run_worker(audio, out, language, model, prompt):
    if not os.path.exists(vsplib.WHISPERX_PY):
        raise SystemExit("Brak środowiska WhisperX (%s). Instalacja: README.md, sekcja WhisperX." % vsplib.WHISPERX_PY)
    cmd = [vsplib.WHISPERX_PY, WORKER, audio, out, "--model", model]
    if language:
        cmd += ["--language", language]
    if prompt:
        cmd += ["--prompt", prompt]
    p = subprocess.run(cmd, stderr=subprocess.PIPE, text=True)
    info = [l for l in p.stderr.splitlines() if l.startswith(("transcribed", "aligned"))]
    for l in info:
        print("  " + l)
    if p.returncode != 0:
        sys.stderr.write(p.stderr[-3000:])
        raise SystemExit("WhisperX zakończył się błędem (kod %d)" % p.returncode)


# ---------- words ----------

def fill_times(words):
    """WhisperX leaves digits and symbols unaligned: give them the gap between their neighbours."""
    n = len(words)
    for i, w in enumerate(words):
        if w.get("start") is not None and w.get("end") is not None:
            continue
        prev_end = next((words[j]["end"] for j in range(i - 1, -1, -1) if words[j].get("end") is not None), 0.0)
        nxt = next((words[j]["start"] for j in range(i + 1, n) if words[j].get("start") is not None), None)
        if i == 0 or all(words[j].get("end") is None for j in range(i)):
            prev_end = max(0.0, (nxt or 0.25) - 0.25)
        start = prev_end
        end = nxt if nxt is not None and nxt > start else start + 0.25
        w["start"], w["end"], w["filled"] = round(start, 3), round(end, 3), True
    return words


def load_rules(job, lang):
    """Glossary rules in order: common, the language's own, the design system's (and its parent's)."""
    cfg = vsplib.config()
    paths = [cfg["glossaries"].get("common"), cfg["glossaries"].get(lang)]
    ds = job.get("design_system")
    if vsplib.is_no_ds(job):   # job without a design system: its own glossary only, in <job>/ds/
        paths.append(os.path.join(vsplib.job_ds_dir(job), "glossary.json"))
    elif ds and vsplib.ds_exists(ds):
        meta = vsplib.load_json(os.path.join(vsplib.ds_dir(ds), "system.json"))
        if meta.get("extends"):
            paths.append(os.path.join(vsplib.ds_dir(meta["extends"]), "glossary.json"))
        paths.append(os.path.join(vsplib.ds_dir(ds), "glossary.json"))
    rules = []
    for p in paths:
        if p and os.path.exists(p):
            rules += [r for r in vsplib.load_json(p).get("replace", []) if r.get("lang", lang) == lang]
    return rules


def _keep_case(orig, new):
    if orig[:1].isupper() and new[:1].islower():
        return new[:1].upper() + new[1:]
    return new


def apply_glossary(words, rules):
    """Phrase rules ("from": [...]) across words and single-word regex rules. Returns (words, log)."""
    log, out = [], list(words)
    for rule in rules:
        to = rule["to"]
        if "regex" in rule:
            rx = re.compile(rule["regex"], re.IGNORECASE)
            for w in out:
                core = re.sub(r"[^\w]+$", "", w["text"], flags=re.UNICODE)
                tail = w["text"][len(core):]
                lead = re.match(r"^[^\w]*", core, flags=re.UNICODE).group(0)
                core2 = core[len(lead):]
                if rx.search(core2):
                    new = _keep_case(core2, rx.sub(to, core2))
                    if new != core2:
                        log.append("%s -> %s" % (w["text"], lead + new + tail))
                        w["text"] = lead + new + tail
            continue
        for phrase in rule.get("from", []):
            ptoks = [vsplib.bare(t) for t in phrase.split()]
            n, i = len(ptoks), 0
            while i <= len(out) - n:
                if [vsplib.bare(out[i + k]["text"]) for k in range(n)] == ptoks and \
                        len({out[i + k].get("src") for k in range(n)}) == 1:
                    last = out[i + n - 1]
                    tail = re.search(r"[^\w]*$", last["text"], flags=re.UNICODE).group(0)
                    merged = dict(out[i])
                    merged["text"] = to + tail
                    merged["end"] = last["end"]
                    log.append("%s -> %s" % (" ".join(o["text"] for o in out[i:i + n]), merged["text"]))
                    out[i:i + n] = [merged]
                i += 1
    return out, log


def flag(words):
    for i, w in enumerate(words):
        flags = []
        b = vsplib.bare(w["text"])
        if b in vsplib.FILLERS:
            flags.append("filler")
        elif i + 1 < len(words) and b and b == vsplib.bare(words[i + 1]["text"]) \
                and words[i + 1].get("src") == w.get("src") and not re.search(r"[.?!,]$", w["text"]):
            flags.append("stutter")
        if w.get("score") is not None and w["score"] < 0.3:
            flags.append("low-score")
        if flags:
            w["flags"] = flags
        else:
            w.pop("flags", None)
    return words


def write_transcript(words, sources, fps, path):
    by_src = {}
    for w in words:
        by_src.setdefault(w["src"], []).append(w)
    lines = ["# Transkrypcja", "",
             "Format: `#pierwsze-ostatnie  [start-koniec]  tekst` (id słów z words.json, czasy w sekundach pliku źródła,",
             "w nawiasie timecode). `...pauza` = przerwa >= %.1f s. Słowa w [[ ]] to wahania lub powtórzenia (tylko oznaczone)." % PAUSE_MARK]
    for src in sources:
        ws = by_src.get(src["name"], [])
        if not ws:
            continue
        lines += ["", "## %s (%s)" % (src["name"], src.get("language") or "?"), ""]
        cur = []

        def flush():
            if cur:
                a, b = cur[0], cur[-1]
                text = " ".join("[[%s]]" % w["text"] if w.get("flags") and set(w["flags"]) & {"filler", "stutter"}
                                else w["text"] for w in cur)
                lines.append("#%s-%s  [%.2f-%.2f] (%s)  %s" % (a["id"][1:], b["id"][1:], a["start"], b["end"],
                                                              vsplib.tc(a["start"], fps), text))
                del cur[:]

        for w in ws:
            if cur and w["start"] - cur[-1]["end"] >= PAUSE_MARK:
                gap = w["start"] - cur[-1]["end"]
                flush()
                lines.append("    ...pauza %.1f s" % gap)
            cur.append(w)
            if vsplib.ends_hard(w["text"]):
                flush()
        flush()
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def build(job):
    """words.json + transcript.txt from every source's raw.json (ids stable while raw.json does not change)."""
    tdir = os.path.join(job["_dir"], "transcribe")
    words, langs, fixes = [], {}, []
    for src in job["sources"]:
        raw_path = os.path.join(tdir, vsplib.slugify(src["name"]), "raw.json")
        if not os.path.exists(raw_path):
            continue
        raw = vsplib.load_json(raw_path)
        lang = raw["language"]
        src["language"] = lang
        langs[src["name"]] = lang
        off = raw.get("offset", 0.0)
        ws = [{"src": src["name"], "text": w["text"],
               "start": None if w.get("start") is None else w["start"] + off,
               "end": None if w.get("end") is None else w["end"] + off,
               "score": None if w.get("score") is None else round(w["score"], 3)} for w in raw["words"]]
        ws = fill_times(ws)
        ws, log = apply_glossary(ws, load_rules(job, lang))
        fixes += log
        words += ws
    for i, w in enumerate(words):
        w["id"] = "w%d" % i
        w["start"], w["end"] = round(w["start"], 3), round(w["end"], 3)
    words = flag(words)
    vsplib.save_json(os.path.join(tdir, "words.json"), words)
    write_transcript(words, job["sources"], job.get("fps", 25), os.path.join(tdir, "transcript.txt"))
    distinct = sorted(set(langs.values()))
    job["language"] = distinct[0] if len(distinct) == 1 else "mixed"
    return words, fixes, langs


def main():
    ap = argparse.ArgumentParser(prog="vsp transcribe")
    ap.add_argument("job")
    ap.add_argument("--source", help="nazwa źródła (domyślnie: źródła z transcribe=true albo pierwsze)")
    ap.add_argument("--language", help="wymuś język (domyślnie wykrywa WhisperX)")
    ap.add_argument("--model", help="domyślnie z config.json: large-v3")
    ap.add_argument("--prompt", help="initial_prompt dla Whispera (terminy do poprawnej pisowni)")
    ap.add_argument("--force", action="store_true", help="transkrybuj ponownie (zmienia id słów)")
    ap.add_argument("--refix", action="store_true", help="tylko słownik i oznaczenia na zapisanym raw.json")
    ap.add_argument("--range", help="tylko część źródła, sekundy OD-DO (np. 600-1200); zapisane w źródle joba")
    a = ap.parse_args()

    job = vsplib.load_job(a.job)
    if not a.refix:
        for src in pick_sources(job, a.source):
            sdir = os.path.join(job["_dir"], "transcribe", vsplib.slugify(src["name"]))
            raw = os.path.join(sdir, "raw.json")
            if os.path.exists(raw) and not a.force:
                print("%s: już jest (raw.json). --force transkrybuje ponownie, --refix tylko słownik." % src["name"])
                continue
            if a.range:
                lo, hi = (float(x) for x in a.range.split("-"))
                src["range"] = [lo, hi]
            os.makedirs(sdir, exist_ok=True)
            infile, offset, cut_a, cut_b = audio_input(job, src, sdir)
            vsplib.set_stage(job, "transcribe", "running", src["name"])
            vsplib.save_job(job)
            audio = os.path.join(sdir, "audio.wav")
            print("%s: audio..." % src["name"])
            extract_audio(infile, audio, cut_a, cut_b)
            model = a.model or pick_model(audio)
            print("%s: WhisperX %s..." % (src["name"], model))
            run_worker(audio, raw, a.language, model, a.prompt)
            # raw.json keeps WhisperX's own times; "offset" moves them to source time in build().
            data = vsplib.load_json(raw)
            data["offset"] = round(offset + (cut_a or 0.0), 3)
            vsplib.save_json(raw, data)
            src["transcribe"] = True
    words, fixes, langs = build(job)
    if not words:
        raise SystemExit("Brak słów: żadne źródło nie ma jeszcze raw.json")
    flagged = sum(1 for w in words if w.get("flags"))
    # A transcription runs for minutes: save onto a fresh job.json, so changes made meanwhile
    # (vsp job set kind/fps, other stages) are not overwritten. Only what this command owns changes.
    fresh = vsplib.load_job(a.job)
    fresh["sources"], fresh["language"] = job["sources"], job["language"]
    vsplib.set_stage(fresh, "transcribe", "done", "%d słów, język: %s" % (len(words), job["language"]))
    vsplib.save_job(fresh)
    print("słowa: %d  oznaczone: %d  poprawki słownika: %d  język: %s"
          % (len(words), flagged, len(fixes), ", ".join("%s=%s" % kv for kv in langs.items())))
    for f in fixes:
        print("  słownik: " + f)
    print(os.path.join(job["_dir"], "transcribe", "transcript.txt"))


if __name__ == "__main__":
    main()
