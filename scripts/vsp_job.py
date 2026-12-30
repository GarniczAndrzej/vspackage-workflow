"""vsp job: create a job, show it, move its stages, notes and session briefs.

job.json is the single source of truth; PROGRESS.md is regenerated on every change.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsp_mix  # noqa: E402
import vsplib  # noqa: E402

STAGE_DIRS = ["transcribe", "cut", "review", "graphics", "captions", "sound", "ai", "resolve", "sessions"]

# What each stage reads and writes, for the session brief.
BRIEFS = {
    "transcribe": ("WhisperX z wykryciem języka, potem słownik pisowni.",
                   "źródła z binu `Źródła`", "transcribe/words.json, transcribe/transcript.txt"),
    "candidates": ("Kandydaci do cięcia (odcinek: jawne pomyłki) albo kandydaci na rolki "
                   "(webinar). Ads: użytkownik wybiera układkę.", "transcribe/", "cut/candidates.json"),
    "cut": ("Wybór agenta (`vsp cut JOB picks`), cięcie w Resolve z cut/picks.json (bez Resolve: sam plan). Pauz nie "
            "wycinamy. Multicam: PerformMulticamSmartSwitch (audio).",
            "cut/candidates.json", "cut/picks.json, cut/cut_plan.json, timeline w binie `Timeline`"),
    "readback": ("Odczyt timeline'u (Resolve: `dump_timeline`; bez Resolve: `vsp readback JOB --from-plan`). Od tej "
                 "wersji liczą się czasy warstw.", "timeline w Resolve albo cut/cut_plan.json", "cut/readback.json"),
    "graphics": ("Grafiki: `vsp graphics JOB build`, potem `vsp graphics JOB render` (ProRes 4444 z alfą, równolegle (OG9), "
                 "cache po kluczu). Sprawdź, że każdy kawałek ma tyle klatek, ile w render.json.",
                 "graphics/plan.json, design system: graphics.tokens",
                 "graphics/render.json + <media_dir>/Animacje/*.mov (obok materiału)"),
    "captions": ("Napisy: `vsp captions JOB build` + `vsp captions JOB render` (silnik captions-kit, preset design systemu, "
                 "ProRes 4444 z alfą + cień, cache po kluczu).",
                 "captions/cues.json, cut/readback.json",
                 "captions/render.json + <media_dir>/Napisy/*.mov (obok materiału)"),
    "sound": ("Dźwięk: SFX z planu są na dysku (indeks); muzyka: wybrany utwór pobierasz z Artlist (`download_track`, wav) "
              "dopiero po zgodzie użytkownika w oknie pytań (nazwa, rozmiar), potem `vsp sound JOB attach ID URL` (oryginalny "
              "WAV, bez zmiany poziomu). Bez zgody: `vsp sound JOB previews` i podgląd jako plik (dopisek PODGLAD). 0 dB, "
              "bez duckingu i miksu (OG2, DZ5).", "sound/plan.json",
              "sound/plan.json z plikami (<media_dir>/Muzyka/, SFX z dysku)"),
    "ai": ("Stocki Magnific: `vsp ai JOB costs`, koszt (kredyty) do użytkownika w oknie pytań, po zgodzie `stock_download` i "
           "`vsp ai JOB attach ID URL` (plik bez zmian). Bez zgody: `vsp ai JOB previews` i podgląd jako plik (PODGLAD). "
           "Tylko stocki, bez generacji.", "ai/plan.json",
           "ai/plan.json z plikami"),
    "assemble": ("Warstwy na traki w Resolve, zbliżenia jako adjustment + dynamic zoom.", "graphics, captions, "
                 "sound, ai", "timeline w Resolve"),
    "render": ("Render każdego materiału do przeglądu: `vsp review JOB plan`, potem Resolve (`start_review_render`, "
               "`finish_review_render`) albo `vsp render JOB` (bez Resolve), na koniec `vsp review JOB build`.",
               "timeline warstw albo plany warstw z renderami", "review/renders/vN/result.json, review/site/"),
    "review": ("Strona przeglądu (jak frame.io): użytkownik ogląda rendery i zostawia markery (klatka albo zakres, komentarz, "
               "rysunek). Agent czyta markery (db_list, `vsp review JOB import`), poprawia, renderuje nową wersję i "
               "odpowiada przy każdym markerze.", "review/site, baza przeglądu (markers)", "kolejne wersje renderów"),
    "learn": ("Poprawki użytkownika -> zasady. W Resolve `dump_layers` (resolve/layers.py), potem `vsp learn JOB collect`; "
              "z poprawek propozycje zasad (`vsp learn JOB propose --add PLIK`), każda osobnym pytaniem w oknie pytań "
              "(ogólna w rules/, design system, jednorazowa, odrzucona), decyzja `vsp learn JOB decide ID ...`.",
              "cut/readback.json, plany warstw + proposal.json, captions/, resolve/layers_dump.json, learn/answers.json",
              "learn/corrections.md, nowe zasady w rules/ albo w design systemie, rules/learned.json"),
}


# asked at the start of every job, valid for that job only (OG1).
PAUSES = {"cut": "wycinamy według RL10 i OG22", "keep": "zostają"}


def repo_state():
    """What keeps this folder from being the current main: [reasons], [] when all is well. Lessons that stayed on side
    branches do not reach the next job."""
    def git(*args, timeout=20):
        try:
            r = subprocess.run(["git", "-C", vsplib.ROOT] + list(args), capture_output=True, text=True, timeout=timeout,
                               env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout.strip() if r.returncode == 0 else None
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch is None:
        return []   # not a git folder
    out = []
    if git("fetch", "-q", "origin", "main") is None:
        print("uwaga: nie da się pobrać main z GitHuba, porównuję z ostatnim pobranym")
    if branch != "main":
        out.append("gałąź %s zamiast main" % branch)
    behind = git("rev-list", "--count", "HEAD..origin/main")
    if behind and int(behind):
        out.append("brakuje %s commitów z main (git pull)" % behind)
    dirty = git("status", "--porcelain", "--untracked-files=normal")
    if dirty:
        out.append("niezapisane zmiany w %d plikach (commit albo pytanie do użytkownika)" % len(dirty.splitlines()))
    return out


def cmd_init(a):
    cfg = vsplib.config()
    old = [] if a.any_version else repo_state()
    if old:
        raise SystemExit("STOP: nowy job startuje tylko z aktualnego main.\n  - %s\n"
                         "Folder pokazuje stary albo niepełny stan zasad. Najpierw go wyrównaj; --any-version tylko, gdy użytkownik tak zdecyduje."
                         % "\n  - ".join(old))
    if bool(a.ds) == bool(a.no_ds):
        raise SystemExit("Podaj --ds DESIGN_SYSTEM albo --no-ds (job bez design systemu)")
    if not a.pauses:
        raise SystemExit("STOP: zapytaj użytkownika, czy w tym jobie wycinamy pauzy i \"yyy\" (OG1), i podaj --pauses cut albo --pauses keep.")
    jobs_size_hint(cfg["jobs_dir"])
    name = "%s-%s" % (vsplib.today(), vsplib.slugify(a.name))
    jdir = os.path.join(cfg["jobs_dir"], name)
    if os.path.exists(jdir):
        raise SystemExit("Job %s już istnieje: %s" % (name, jdir))
    for d in STAGE_DIRS:
        os.makedirs(os.path.join(jdir, d), exist_ok=True)
    job = {
        "version": 2,
        "name": name,
        "title": a.name,
        "created": vsplib.now(),
        "design_system": a.ds,
        "kind": a.kind,
        "workflow": a.workflow,
        "pauses": a.pauses,
        "language": None,
        "fps": a.fps or cfg["defaults"]["fps"],
        "resolve": {"project": a.project, "bin": "", "source_timeline": None, "cut_timeline": None},
        "sources": [],
        "stages": {s: {"status": "pending"} for s in vsplib.STAGE_NAMES},
        "notes": [],
        "sessions": [],
        "_path": os.path.join(jdir, "job.json"),
        "_dir": jdir,
    }
    if a.workflow and a.workflow != "resolve":
        vsplib.set_stage(job, "assemble", "skipped", "workflow %s: bez Resolve" % a.workflow)
        vsp_mix.job_default(job)
    if a.no_ds:
        # The job's own settings: a copy of the template, filled by the agent for this job only.
        job["no_ds"] = True
        dst = vsplib.job_ds_dir(job)
        shutil.copytree(os.path.join(cfg["design_systems_dir"], "_template"), dst)
        sj = os.path.join(dst, "system.json")
        ds = vsplib.load_json(sj)
        ds.update({"name": vsplib.NO_DS_NAME, "description": "tylko job %s, usuwane razem z jobem" % name,
                   "status": "job", "extends": None})
        if a.kind:
            ds.setdefault("edit", {})["kind"] = a.kind
        vsplib.save_json(sj, ds)
        vsplib.set_stage(job, "learn", "skipped", "job bez design systemu: nic nie zostaje w repozytorium")
        vsplib.save_job(job)
        print(jdir)
        print("Job bez design systemu: ustawienia w %s (napisy, zbliżenia, grafiki, dźwięk ustalasz w jobie), "
              "learn wyłączony, na koniec vsp job purge %s." % (dst, name))
        return
    ok, why = vsplib.ds_ready(a.ds)
    if not ok:
        vsplib.set_stage(job, "intake", "blocked", "%s: skill nowy-design-system" % why)
    vsplib.save_job(job)
    print(jdir)
    if not ok:
        print("STOP: %s. Dostępne: %s" % (why, ", ".join(vsplib.ds_list()) or "brak"))
        sys.exit(2)


def cmd_show(a):
    job = vsplib.load_job(a.job)
    with open(os.path.join(job["_dir"], "PROGRESS.md"), encoding="utf-8") as f:
        print(f.read())


def cmd_list(a):
    root = vsplib.config()["jobs_dir"]
    for d in sorted(os.listdir(root)):
        p = os.path.join(root, d, "job.json")
        if os.path.isfile(p):
            job = vsplib.load_json(p)
            job["_path"], job["_dir"] = p, os.path.dirname(p)
            ds = "(bez DS)" if vsplib.is_no_ds(job) else job.get("design_system") or "BRAK"
            print("%-40s %-22s następny: %s" % (d, ds, vsplib.next_stage(job) or "-"))


def cmd_stage(a):
    job = vsplib.load_job(a.job)
    if a.stage == "learn" and a.status != "skipped":
        vsplib.no_learn(job)
    if a.stage == "intake" and a.status in ("running", "done"):
        ok, why = vsplib.job_ds_ready(job)
        if not ok:
            raise SystemExit("STOP: %s. Najpierw skill nowy-design-system." % why)
    vsplib.set_stage(job, a.stage, a.status, a.note)
    vsplib.save_job(job)
    print("%s: %s -> %s" % (job["name"], a.stage, a.status))


def cmd_set(a):
    job = vsplib.load_job(a.job)
    if a.key == "design_system":
        if vsplib.is_no_ds(job):
            raise SystemExit("Job %s jest bez design systemu i taki zostaje (learn i zasady by wtedy wróciły do "
                             "repozytorium). Z design systemem: nowy job z --ds." % job["name"])
        if not vsplib.ds_exists(a.value):
            raise SystemExit("Design system %r nie istnieje" % a.value)
        job["design_system"] = a.value
        ok, why = vsplib.ds_ready(a.value)
        if ok and job["stages"]["intake"].get("status") == "blocked":
            vsplib.set_stage(job, "intake", "pending")
        elif not ok:
            vsplib.set_stage(job, "intake", "blocked", "%s: skill nowy-design-system" % why)
            print("STOP: %s" % why)
    elif a.key == "kind":
        if a.value not in vsplib.KINDS:
            raise SystemExit("kind: %s" % " | ".join(vsplib.KINDS))
        job["kind"] = a.value
    elif a.key == "media_dir":
        job["media_dir"] = os.path.abspath(os.path.expanduser(a.value))
        if os.path.realpath(job["media_dir"]).startswith(os.path.realpath(job["_dir"])):
            raise SystemExit("media_dir nie może być w folderze joba (job się usuwa, Resolve linkuje te pliki)")
    elif a.key in ("review_url", "review_slug"):
        job[a.key] = a.value
    elif a.key == "review_thread":   # who renders: the page's accept message names it (vsp_accept.py)
        if not a.value.startswith("https://claude.ai/"):
            raise SystemExit("review_thread: link do wątku montażu (https://claude.ai/...)")
        job[a.key] = a.value
    elif a.key == "pauses":
        if a.value not in PAUSES:
            raise SystemExit("pauses: %s" % " | ".join(PAUSES))
        job["pauses"] = a.value
    elif a.key == "voice_channel":
        if a.value not in ("left", "right", "stereo"):
            raise SystemExit("voice_channel: left | right (ten kanał głosu na środku) | stereo (tak jak w pliku, świadomie)")
        job["voice_channel"] = a.value
    elif a.key == "workflow":
        if a.value not in vsplib.WORKFLOWS:
            raise SystemExit("workflow: %s" % " | ".join(vsplib.WORKFLOWS))
        if a.value != job.get("workflow"):   # the same workflow again leaves "vsp mix job JOB off" as it is
            if a.value == "resolve" or job.get("workflow") in (None, "resolve"):
                vsp_mix.job_default(job, a.value != "resolve")
        job["workflow"] = a.value
        if a.value != "resolve":   # no Resolve: the cut is the plan, the layers are not placed on a timeline
            vsplib.set_stage(job, "assemble", "skipped", "workflow %s: bez Resolve" % a.value)
    elif a.key in ("language", "fps"):
        job[a.key] = _fps(a.value) if a.key == "fps" else a.value   # 29.97 stays a float
    elif a.key == "source_fps":   # NAZWA=FPS: frames of an audio source as Resolve counts them (e.g. a WAV in a 29.97 project)
        name, _, fps = a.value.rpartition("=")
        src = next((s for s in job["sources"] if s["name"] == name), None)
        if not src:
            raise SystemExit("Nie ma źródła %r (vsp job show)" % name)
        src["fps"] = float(fps)
    elif a.key in ("project", "source_timeline", "cut_timeline", "layers_timeline"):
        job["resolve"][a.key] = a.value
    elif a.key == "bin":   # "Master" or "" = the job's bins straight in Master
        job["resolve"]["bin"] = "" if a.value in ("", "Master") else a.value
    else:
        raise SystemExit("Nieznany klucz %r" % a.key)
    vsplib.save_job(job)
    print("%s: %s = %s" % (job["name"], a.key, a.value))


def _fps(v):
    """25 -> 25, 29.97 -> 29.97 (frame rate of the job's timeline)."""
    f = round(float(v), 3)
    return int(f) if f == int(f) else f


def cmd_source(a):
    """Sources of the job: imported from resolve/intake.py (Media Pool) or added by hand."""
    job = vsplib.load_job(a.job)
    srcs = job.setdefault("sources", [])
    if a.do_import:
        data = vsplib.load_json(os.path.join(job["_dir"], "resolve", "sources.json"))
        known = {s["name"] for s in srcs}
        for s in data["sources"]:
            if s["name"] not in known:
                srcs.append(s)
        if not job["resolve"].get("project"):
            job["resolve"]["project"] = data.get("project")
    for path in a.add or []:
        path = os.path.abspath(path)
        if not os.path.exists(path):
            raise SystemExit("Nie ma pliku %s" % path)
        info = vsplib.ffprobe(path)
        name = os.path.basename(path)
        if any(s["name"] == name for s in srcs):
            raise SystemExit("Źródło %s już jest w jobie" % name)
        srcs.append({"name": name, "path": path, "type": "Video" if info["video"] else "Audio",
                     "fps": (info["video"] or {}).get("fps"), "duration": round(info["duration"], 3)})
    if a.speakers:
        # Webinar from StreamYard: the participants' webcams for vertical reels (scripts/speakers.py).
        import speakers
        main = [s for s in srcs if s.get("path")][0]
        at = (main.get("range") or [60.0])[0] + 30.0
        cams = []
        for c in speakers.find(main["path"]):
            off, score = speakers.sync(main["path"], c["path"], at)
            cams.append(dict(c, offset=off, sync_score=score))
            print("kamerka %-22s offset %+.3f s (zgodność %.2f)" % (c["name"], off, score))
        good = sorted(c["offset"] for c in cams if c["sync_score"] >= 0.3)
        for c in cams:
            if c["sync_score"] < 0.3 and good:
                c["offset"] = good[len(good) // 2]  # this person did not speak in the window: median of the others
        main["speakers"] = cams
    for name in a.transcribe or []:
        hit = [s for s in srcs if s["name"] == name]
        if not hit:
            raise SystemExit("Nie ma źródła %s" % name)
        hit[0]["transcribe"] = True
    if not job.get("media_dir") and any(s.get("path") for s in srcs):
        try:   # where captions, graphics, stocks and music for Resolve go: next to the material
            job["media_dir"] = vsplib.default_media_dir(job)
        except SystemExit as e:
            print(e)
    vsplib.save_job(job)
    if job.get("media_dir"):
        print("pliki dla Resolve: %s" % job["media_dir"])
    for s in srcs:
        print("%-40s %-9s %s%s" % (s["name"], s.get("type") or "?", s.get("path") or "(bez pliku: multicam?)",
                                    "  [transkrypcja]" if s.get("transcribe") else ""))


def cmd_note(a):
    job = vsplib.load_job(a.job)
    job.setdefault("notes", []).append({"at": vsplib.now(), "text": a.text})
    vsplib.save_job(job)


PARALLEL = ["ai", "graphics", "captions", "sound"]   # stage 7; also the order the main session places them in Resolve
SESSION_STATUSES = ["brief", "started", "ready", "placed", "failed"]
PLACE = {"ai": 'place_layer(resolve, "{j}", "ai")', "graphics": 'place_layer(resolve, "{j}", "graphics")',
         "captions": 'place_captions(resolve, "{j}")', "sound": 'place_layer(resolve, "{j}", "sound")'}
PLACE_FILE = {"ai": "layers.py", "graphics": "layers.py", "captions": "captions.py", "sound": "layers.py"}


def ds_line(job):
    if vsplib.is_no_ds(job):
        return "ustawienia joba `ds/system.json` (job bez design systemu)"
    return "design system `%s`" % job.get("design_system")


def no_ds_rules(job):
    """What a session of a job without a design system must not do."""
    if not vsplib.is_no_ds(job):
        return []
    return ["- **Job bez design systemu: nic nie zostaje w repozytorium.** Ustawienia (preset napisów, grafiki, "
            "zbliżenia, dźwięk) tylko w `ds/` joba. Nie zapisujesz nic w `design-systems/`, `captions-kit/presets/`, "
            "`rules/`, `glossary/`, `config.json` ani w pamięci Claude'a; bez `vsp ds`, bez `vsp learn`, "
            "bez pytania \"czy do design systemu\". Poprawki użytkownika dotyczą tylko tego joba."]


def parallel_brief(job, stage):
    """The brief of one stage-7 session: it works OUTSIDE Resolve and reports "ready"; the main session places the
    layer in Resolve."""
    goal, inputs, outputs = BRIEFS[stage]
    j = job["name"]
    return "\n".join([
        "# Sesja równoległa: %s / %s" % (j, stage), "",
        "Job: `%s`. Komenda: `bin/vsp`." % job["_dir"],
        "Najpierw przeczytaj `PROGRESS.md` joba, `rules/README.md`, plik zasad etapu i %s." % ds_line(job), "",
        "**Cel:** %s" % goal.replace("JOB", j),
        "**Wejście:** %s" % inputs,
        "**Wyjście:** %s" % outputs, "",
        "**Zasady tej sesji:**",
        "- **Nie dotykasz Resolve** (żadnego `run_script`): Resolve obsługuje tylko jedna sesja naraz, warstwę wstawia "
        "sesja główna po zgłoszeniu gotowości.",
        "- Zmieniasz tylko pliki swojego etapu (`%s/`). Nie zmieniasz planów innych warstw." % stage,
        "- Stan joba tylko przez `vsp`: równoległe komendy na jednym jobie są bezpieczne (`save_job` scala zmiany pod blokadą).",
        "- Pobrania i koszty tylko za zgodą użytkownika w oknie pytań (AskUserQuestion), rekomendacja jako pierwsza opcja.",
        "- Pauzy i \"yyy\" (OG1): %s. Głośność według OG2. Po sobie sprzątasz (OG5)." % PAUSES.get(job.get("pauses"), "brak decyzji, zapytaj użytkownika i zapisz: vsp job set %s pauses cut|keep" % j),
        *no_ds_rules(job), "",
        "**Na start:** `vsp job session %s %s started --session <nazwa tej sesji z polecenia startu>`" % (j, stage),
        "**Na koniec:** `vsp job session %s %s ready --note \"co zrobione\"` (komenda sprawdza pliki; gdy czegoś brakuje, "
        "mówi czego). Gdy utkniesz: `vsp job session %s %s failed --note \"dlaczego\"`." % (j, stage, j, stage),
        "**Raport do sesji głównej:** jedno zdanie, co gotowe, i ścieżki plików.", ""])


def ready_check(job, stage):
    """(ok, what) - is the stage's work there for the main session to place in Resolve?"""
    d = job["_dir"]
    if stage in ("graphics", "captions"):
        r = os.path.join(d, stage, "render.json")
        if not os.path.exists(r):
            return False, "brak %s/render.json (build + render)" % stage
        r = vsplib.load_json(r)
        if stage == "graphics":
            plan = vsplib.load_json(os.path.join(d, "graphics", "plan.json"))
            if r.get("plan_updated") != plan["updated"]:
                return False, "render z innej wersji planu (vsp graphics JOB build)"
        miss = [p["piece"] for p in r["pieces"] for f in (p["file"], p.get("shade_file")) if f and not os.path.exists(os.path.join(d, f))]
        if miss:
            return False, "brak plików kawałków: %s" % ", ".join(sorted(set(miss)))
        if stage == "captions" and not r.get("rendered"):
            return False, "napisy niewyrenderowane (vsp captions JOB render)"
        return True, "%d kawałków" % len(r["pieces"])
    plan = vsplib.load_json(os.path.join(d, stage, "plan.json"))
    items = [i for i in plan["items"] if not i.get("off")]
    if stage == "ai":
        miss = [i["id"] for i in items if not (i.get("file") and os.path.exists(i["file"]))]
        return (not miss), ("brak plików: %s (vsp ai JOB attach)" % ", ".join(miss)) if miss else "%d stocków" % len(items)
    miss = [i["id"] for i in items if i["kind"] == "sfx" and not os.path.exists(i.get("file") or "")]
    mus = plan.get("music") or {}
    pick = next((c for c in mus.get("candidates") or [] if c["id"] == mus.get("pick")), None)
    if any(i["kind"] == "music" for i in items) and not (pick and pick.get("file") and os.path.exists(pick["file"])):
        miss.append("muzyka %s" % mus.get("pick"))
    return (not miss), ("brak plików: %s" % ", ".join(miss)) if miss else "%d klipów audio" % len(items)


def has_work(job, stage):
    d = job["_dir"]
    if stage == "captions":
        c = os.path.join(d, "captions", "cues.json")
        return os.path.exists(c) and bool(vsplib.load_json(c).get("cues")), "captions/cues.json"
    p = os.path.join(d, stage, "plan.json")
    if not os.path.exists(p):
        return False, "brak planu"
    plan = vsplib.load_json(p)
    return any(not i.get("off") for i in plan["items"]), "%s/plan.json" % stage


def cmd_parallel(a):
    """Stage 7 in parallel sessions. start: checks that the zooms are in Resolve (the
    zooms make the new layers timeline, so they go first, in the main session), writes a brief per stage with work and
    registers the sessions. status: what each session reported, checked against the files, and the Resolve steps of
    the main session for the stages that are ready (in order: ai V3, graphics V4, captions V6/V7, sound A2-A5)."""
    job = vsplib.load_job(a.job)
    if a.action == "start":
        todo, skip, stop = [], [], []
        for st in PARALLEL:
            ok, why = has_work(job, st)
            if not ok:
                skip.append((st, why))
            else:
                todo.append(st)
        zp = os.path.join(job["_dir"], "zooms", "plan.json")
        if (job.get("workflow") or "resolve") == "resolve" and os.path.exists(zp) and any(not i.get("off") for i in vsplib.load_json(zp)["items"]) and not job["resolve"].get("layers_timeline"):
            stop.append("zbliżenia nie są jeszcze w Resolve: najpierw sesja główna (export_base, vsp zooms JOB drt, "
                        "import_zooms, vsp zooms JOB check), bo tworzą nowy timeline warstw")
        if stop:
            raise SystemExit("STOP: " + "; ".join(stop))
        have = {s["stage"]: s for s in job.get("sessions") or []}
        for st in todo:
            path = os.path.join(job["_dir"], "sessions", "%s.md" % st)
            with open(path, "w", encoding="utf-8") as f:
                f.write(parallel_brief(job, st))
            have[st] = {"stage": st, "brief": os.path.relpath(path, job["_dir"]), "status": "brief", "at": vsplib.now(),
                        "parallel": True}
        for st, why in skip:
            if job["stages"][st].get("status") not in ("done", "skipped"):
                vsplib.set_stage(job, st, "skipped", why)
        job["sessions"] = list(have.values())
        vsplib.save_job(job)
        print("Briefy (%d): otwórz po jednej sesji na brief (start_session, context fresh), w briefie jest wszystko:" % len(todo))
        for st in todo:
            print("  %-9s %s" % (st, os.path.join(job["_dir"], "sessions", "%s.md" % st)))
        for st, why in skip:
            print("  %-9s pominięty: %s" % (st, why))
        print("Potem: `vsp job parallel %s status`; warstwy do Resolve wstawia tylko ta sesja." % job["name"])
        return
    rows, ready = [], []
    sess = {s["stage"]: s for s in job.get("sessions") or [] if s.get("parallel")}
    if not sess:
        raise SystemExit("Brak sesji równoległych: vsp job parallel %s start" % job["name"])
    for st in PARALLEL:
        if st not in sess:
            continue
        s = sess[st]
        ok, what = ready_check(job, st)
        rows.append((st, s["status"], "gotowe" if ok else "NIE", what, s.get("note") or "", s.get("session") or ""))
        if s["status"] == "ready" and ok:
            ready.append(st)
    for r in rows:
        print("%-9s %-8s pliki: %-6s %s%s%s" % (r[0], r[1], r[2], r[3], ("  | " + r[4]) if r[4] else "", ("  [%s]" % r[5]) if r[5] else ""))
    waiting = [st for st in sess if sess[st]["status"] not in ("ready", "placed")]
    if ready:
        jj = job["_path"]
        print("\nW Resolve (sesja główna, po kolei, MCP run_script_unsafe), potem check:")
        for st in ready:
            print('  exec(open("%s/resolve/%s").read()); result = %s' % (vsplib.ROOT, PLACE_FILE[st], PLACE[st].format(j=jj)))
            print("  vsp %s %s check   ->   vsp job session %s %s placed" % (st, job["name"], job["name"], st))
    if waiting:
        print("\nCzekają: %s" % ", ".join("%s (%s)" % (st, sess[st]["status"]) for st in waiting))
    elif all(sess[st]["status"] == "placed" for st in sess):
        print("\nWszystkie warstwy wstawione: vsp assemble %s" % job["name"])


def cmd_session(a):
    """A parallel session reports its state; "ready" is refused when the stage's files are not there; "placed" when
    the layer's check against Resolve has not passed."""
    job = vsplib.load_job(a.job)
    sess = {s["stage"]: s for s in job.get("sessions") or []}
    if a.stage not in sess:
        raise SystemExit("Etap %s nie ma sesji (vsp job parallel %s start)" % (a.stage, job["name"]))
    s = sess[a.stage]
    if a.status == "ready":
        ok, what = ready_check(job, a.stage)
        if not ok:
            raise SystemExit("Jeszcze nie gotowe: %s" % what)
        a.note = a.note or what
    if a.status == "placed" and job["stages"][a.stage].get("status") != "done":
        raise SystemExit("%s: check w Resolve jeszcze nie przeszedł (vsp %s %s check)" % (a.stage, a.stage, job["name"]))
    s.update({"status": a.status, "at": vsplib.now()})
    if a.note:
        s["note"] = a.note
    if a.session:
        s["session"] = a.session
    if a.status == "started" and job["stages"][a.stage].get("status") not in ("done",):
        vsplib.set_stage(job, a.stage, "running", "sesja równoległa%s" % ((" " + a.session) if a.session else ""))
    if a.status == "ready":
        vsplib.set_stage(job, a.stage, "running", "gotowe do wstawienia w Resolve (sesja główna): %s" % a.note)
    if a.status == "failed":
        vsplib.set_stage(job, a.stage, "blocked", a.note or "sesja równoległa: błąd")
    vsplib.save_job(job)
    print("%s / %s: sesja %s" % (job["name"], a.stage, a.status))


def cmd_brief(a):
    """A session brief (export: sessions/), so a separate session can do one stage on its own."""
    job = vsplib.load_job(a.job)
    if a.stage not in BRIEFS:
        raise SystemExit("Brief jest dla etapów: %s" % ", ".join(BRIEFS))
    if a.stage in PARALLEL:   # stage 7: the same brief as `vsp job parallel start` writes
        path = os.path.join(job["_dir"], "sessions", "%s.md" % a.stage)
        with open(path, "w", encoding="utf-8") as f:
            f.write(parallel_brief(job, a.stage) + ("\n**Dodatkowo:** %s\n" % a.extra if a.extra else ""))
        job["sessions"] = [s for s in job.get("sessions") or [] if s["stage"] != a.stage]
        job["sessions"].append({"stage": a.stage, "brief": os.path.relpath(path, job["_dir"]), "status": "brief",
                                "at": vsplib.now(), "parallel": True})
        vsplib.save_job(job)
        print(path)
        return
    goal, inputs, outputs = BRIEFS[a.stage]
    path = os.path.join(job["_dir"], "sessions", "%s.md" % a.stage)
    text = "\n".join([
        "# Sesja: %s / %s" % (job["name"], a.stage), "",
        "Najpierw przeczytaj `PROGRESS.md` w folderze joba, `rules/README.md` i %s." % ds_line(job),
        *no_ds_rules(job), "",
        "**Cel:** %s" % goal,
        "**Wejście:** %s" % inputs,
        "**Wyjście:** %s" % outputs, "",
        "**Na start:** `vsp job stage %s %s running`" % (job["name"], a.stage),
        "**Na koniec:** `vsp job stage %s %s %s`" % (job["name"], a.stage,
                                                      "waiting" if dict((s[0], s[2]) for s in vsplib.STAGES)[a.stage]
                                                      else "done"),
        "", "Pytania i decyzje do użytkownika: przez okno pytań (AskUserQuestion).",
        "" if not a.extra else "\n**Dodatkowo:** %s" % a.extra,
    ])
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    job.setdefault("sessions", [])
    job["sessions"] = [s for s in job["sessions"] if s["stage"] != a.stage]
    job["sessions"].append({"stage": a.stage, "brief": os.path.relpath(path, job["_dir"]), "status": "brief", "at": vsplib.now()})
    vsplib.save_job(job)
    print(path)


def traces(job):
    """Where this job may still be visible outside its folder: changes in the repository (outside jobs/), its name in
    tracked files or in rules/learned.json, Claude's memory of this project."""
    out = []
    names = [job["name"], job.get("title") or job["name"]]
    git = ["git", "-C", vsplib.ROOT]
    st = subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True).stdout.splitlines()
    changed = [l[3:] for l in st if not l[3:].startswith("jobs/")]
    if changed:
        out.append("zmiany w repozytorium poza jobs/ (sprawdź, czy nie są z tego joba): %s" % ", ".join(changed))
    for n in names:
        hits = subprocess.run(git + ["grep", "-l", "-F", n], capture_output=True, text=True).stdout.split()
        if hits:
            out.append("nazwa %r w plikach repozytorium: %s" % (n, ", ".join(hits)))
    mem = os.path.expanduser("~/.claude/projects/%s/memory" % re.sub(r"[^A-Za-z0-9]", "-", vsplib.ROOT))
    if os.path.isdir(mem):
        for f in sorted(os.listdir(mem)):
            p = os.path.join(mem, f)
            if os.path.isfile(p):
                txt = open(p, encoding="utf-8", errors="replace").read()
                if any(n in txt for n in names):
                    out.append("pamięć Claude'a wspomina job: %s" % p)
    return out


def dir_size(d):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs
               if not os.path.islink(os.path.join(r, f)))


def cmd_purge(a):
    """End of a job without a design system: deletes the whole job folder (after the user's yes) and checks that
    nothing from the job is left in the repository or in Claude's memory."""
    job = vsplib.load_job(a.job)
    if not vsplib.is_no_ds(job):
        raise SystemExit("purge jest tylko dla jobów bez design systemu (--no-ds). Zwykły job sprzątasz według OG5.")
    jdir = job["_dir"]
    root = os.path.realpath(vsplib.config()["jobs_dir"])
    if os.path.dirname(os.path.realpath(jdir)) != root:
        raise SystemExit("Folder joba %s nie jest w %s: nie usuwam" % (jdir, root))
    # What Resolve links to but sits inside the job folder (older jobs, or a file attached by hand).
    linked = []
    for rel in ("captions/render.json", "captions/render-1x1.json", "graphics/render.json", "graphics/render-1x1.json"):
        r = vsplib.load_json(os.path.join(jdir, rel), {})
        linked += [os.path.join(jdir, f) for p in r.get("pieces") or [] for f in (p.get("file"), p.get("shade_file")) if f]
    for rel in ("ai/plan.json", "sound/plan.json"):
        pl = vsplib.load_json(os.path.join(jdir, rel), {})
        linked += [i["file"] for i in pl.get("items") or [] if i.get("file")]
        linked += [c["file"] for c in (pl.get("music") or {}).get("candidates") or [] if c.get("file")]
    inside = sorted({f for f in linked if os.path.realpath(f).startswith(os.path.realpath(jdir) + os.sep) and os.path.exists(f)})
    left = traces(job)
    print("Job bez design systemu: %s" % job["name"])
    print("  folder: %s (%.1f MB)" % (jdir, dir_size(jdir) / 1e6))
    if job.get("resolve", {}).get("project"):
        print("  Resolve: projekt %s, biny %s - zostają (to praca użytkownika)" % (job["resolve"]["project"], vsplib.bin_path(job, "")))
    if job.get("media_dir"):
        print("  zostaje obok materiału (pliki tego montażu, Resolve je linkuje): %s" % job["media_dir"])
    for f in inside:
        print("  UWAGA: Resolve linkuje plik z folderu joba, po usunięciu będzie offline: %s" % f)
    for k in ("review_url", "storyboard_url"):
        if job.get(k):
            print("  strona do usunięcia (Artifact delete, za zgodą użytkownika): %s" % job[k])
    for s in job.get("sessions") or []:
        if s.get("session"):
            print("  sesja do zarchiwizowania (za zgodą użytkownika): %s (%s)" % (s["session"], s["stage"]))
    for t in left:
        print("  ŚLAD: %s" % t)
    if not a.yes:
        print("Nic nie usunięte. Po zgodzie użytkownika w oknie pytań: vsp job purge %s --yes" % job["name"])
        return
    shutil.rmtree(jdir)
    print("Usunięty folder joba %s." % jdir)
    if left:
        print("Zostały ślady poza folderem (wyżej): usuń je albo zapytaj użytkownika.")
        sys.exit(1)
    print("W repozytorium i pamięci Claude'a nie ma śladu joba.")


CLEAN_EXT = {".mov", ".mp4", ".m4v", ".mkv", ".mxf", ".avi", ".wav", ".aif", ".aiff", ".m4a", ".mp3", ".flac"}
CLEAN_DIRS = ("work", "review", "storyboard")      # pliki pośrednie i rendery; zapis joba (JSON-y, learn, napisy) zostaje
CLEAN_KEEP = ("/review/site/media/", "/review/renders/master/", "/final/", "/master/")   # strona przeglądu i finały zostają
DBLIST = os.path.expanduser("~/Library/Preferences/Blackmagic Design/DaVinci Resolve/dblist.conf")


def _nfc(t):
    import unicodedata
    return unicodedata.normalize("NFC", t)


def resolve_linked(jobs_root):
    """Ścieżki z jobs/, do których linkuje jakikolwiek projekt Resolve (Project.db w bibliotekach z dblist.conf).
    Ścieżki leżą w bazie jako tekst; czytamy je bajtowo."""
    libs = []
    for line in open(DBLIST, encoding="utf-8", errors="replace") if os.path.exists(DBLIST) else []:
        parts = line.strip().split(":")
        if len(parts) > 1 and parts[1].startswith("/"):
            libs.append(parts[1])
    marker = ("/" + os.path.basename(os.path.dirname(os.path.realpath(jobs_root))) + "/"
              + os.path.basename(os.path.realpath(jobs_root)) + "/").encode()   # b"/VSPackage/jobs/"
    pat = re.compile(re.escape(marker) + rb"[^\x00-\x1f\"<>|]+")
    found = set()
    for lib in libs:
        for r, _, fs in os.walk(lib):
            for f in fs:
                if f != "Project.db":
                    continue
                try:
                    data = open(os.path.join(r, f), "rb").read()
                except OSError:
                    continue
                for m in pat.finditer(data):
                    rel = m.group(0)[len(marker):].decode("utf-8", "ignore")
                    found.add(_nfc(rel.rstrip("/")))
    return found, libs


def _version(name):
    m = re.search(r"(?:^|[ _-])v(\d+)(?:$|[ _-])", name)
    return int(m.group(1)) if m else None


def clean_candidates(jdir, linked, min_mb, min_age_h, work=False):
    """Duże pliki audio/wideo w review/ i storyboard/ (z work=True także w całym work/, bez tego tylko w folderach
    tmp i src_tmp w work/) starsze niż min_age_h, których nie linkuje Resolve, poza finałami, stroną przeglądu,
    najnowszą i zaakceptowaną wersją renderów."""
    import time
    name = os.path.basename(jdir)
    keep_v = set()
    for rel in ("review/accepts.json", "review/final.json"):
        for it in (vsplib.load_json(os.path.join(jdir, rel), {}) or {}).get("items", {}).values():
            if isinstance(it, dict) and isinstance(it.get("v"), int):
                keep_v.add(it["v"])
    for base in ("review/renders", "review"):
        vs = [_version(d) for d in os.listdir(os.path.join(jdir, base))] if os.path.isdir(os.path.join(jdir, base)) else []
        vs = [v for v in vs if v is not None]
        if vs:
            keep_v.add(max(vs))
    for rel in ("captions/render.json", "captions/render-1x1.json", "graphics/render.json", "graphics/render-1x1.json"):
        r = vsplib.load_json(os.path.join(jdir, rel), {}) or {}
        for pc in r.get("pieces") or []:
            for f in (pc.get("file"), pc.get("shade_file")):
                if f:
                    linked.add(_nfc(os.path.relpath(os.path.join(jdir, f), os.path.dirname(jdir))))
    now = time.time()
    out = []
    for top in CLEAN_DIRS:
        for r, ds, fs in os.walk(os.path.join(jdir, top)):
            relr = _nfc(os.path.relpath(r, jdir))
            if any(k in "/" + relr + "/" for k in CLEAN_KEEP):
                ds[:] = []
                continue
            if relr.startswith("work") and not work and not ({"tmp", "src_tmp"} & set(relr.split(os.sep))):
                continue
            if relr.startswith("review") and any(_version(x) in keep_v for x in relr.split(os.sep)[1:3] if _version(x)):
                continue
            for f in fs:
                path = os.path.join(r, f)
                if os.path.islink(path) or os.path.splitext(f)[1].lower() not in CLEAN_EXT:
                    continue
                st = os.stat(path)
                if st.st_size < min_mb * 1e6 or now - st.st_mtime < min_age_h * 3600:
                    continue
                rel = _nfc(os.path.join(name, os.path.relpath(path, jdir)))
                if any(rel == l or rel.startswith(l + "/") for l in linked):
                    continue
                out.append((path, st.st_size))
    return out


def to_trash(paths):
    """Do Kosza przez Findera (OG17): da się przywrócić ("Odłóż"), miejsce zwalnia opróżnienie Kosza."""
    bad = []
    for p in paths:
        q = p.replace("\\", "\\\\").replace('"', '\\"')
        r = subprocess.run(["osascript", "-e", 'tell application "Finder" to delete (POSIX file "%s" as alias)' % q],
                           capture_output=True, text=True)
        if r.returncode != 0 or os.path.exists(p):
            bad.append(p)
    return bad


def cmd_clean(a):
    """Sprzątanie po rundzie i na koniec joba. Bez --yes tylko lista; z --yes pliki idą do Kosza (nie usuwamy na stałe)."""
    cfg = vsplib.config()
    root = cfg["jobs_dir"]
    linked, libs = resolve_linked(root)
    if not libs:
        raise SystemExit("Nie widzę bibliotek Resolve (%s): bez sprawdzenia linków nic nie przenoszę." % DBLIST)
    jobs = sorted(d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "job.json"))) if a.all \
        else [vsplib.load_job(a.job)["name"]]
    total, every = 0, []
    for name in jobs:
        jdir = os.path.join(root, name)
        c = clean_candidates(jdir, set(linked), a.min_mb, a.min_age_h, a.work)
        if not c:
            continue
        groups = {}
        for p, sz in c:
            g = os.sep.join(os.path.relpath(p, jdir).split(os.sep)[:2])
            groups.setdefault(g, [0, 0])
            groups[g][0] += 1
            groups[g][1] += sz
        size = sum(sz for _, sz in c)
        total += size
        every += [p for p, _ in c]
        print("%s: %.1f GB w %d plikach" % (name, size / 1e9, len(c)))
        for g, (n, sz) in sorted(groups.items(), key=lambda x: -x[1][1]):
            print("  %6.1f GB  %4d  %s" % (sz / 1e9, n, g))
    print("Razem do Kosza: %.1f GB. Zostają: źródła, zapis joba, finały, strona przeglądu, najnowsza i zaakceptowane "
          "wersje renderów, pliki młodsze niż %g h i wszystko, do czego linkuje Resolve." % (total / 1e9, a.min_age_h))
    if not a.yes:
        print("Nic nie przeniesione. Do Kosza: vsp job clean %s%s --yes" % ("--all" if a.all else jobs[0], " --work" if a.work else ""))
        return
    bad = to_trash(every)
    print("Przeniesione do Kosza: %d plików. Miejsce zwolni się po opróżnieniu Kosza." % (len(every) - len(bad)))
    for p in bad:
        print("  NIE PRZENIESIONY: %s" % p)
    if bad:
        sys.exit(1)


def jobs_size_hint(root, limit_gb=60):
    size = dir_size(root) / 1e9
    if size > limit_gb:
        print("UWAGA: jobs/ zajmuje %.0f GB. Sprzątnij: vsp job clean --all, a zamknięte joby z --work (OG17)." % size)


def main():
    p = argparse.ArgumentParser(prog="vsp job")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="nowy job w jobs/<data>-<slug>")
    s.add_argument("name")
    s.add_argument("--ds", help="design system (folder w design-systems/)")
    s.add_argument("--no-ds", action="store_true", help="job bez design systemu: ustawienia tylko w <job>/ds/, "
                   "bez learn, na koniec vsp job purge")
    s.add_argument("--project", help="projekt w Resolve")
    s.add_argument("--fps", type=_fps)   # 25, 30, 29.97
    s.add_argument("--kind", choices=vsplib.KINDS, help="webinar (rolki) | episode (odcinek) | ads (podejścia)")
    s.add_argument("--workflow", choices=vsplib.WORKFLOWS, help="resolve | hyperframes (bez Resolve) | editor (inny edytor); "
                   "agent pyta użytkownika na starcie joba")
    s.add_argument("--pauses", choices=list(PAUSES), help="pauzy i \"yyy\": cut (wycinamy) | keep (zostają); pytanie do użytkownika przy każdym jobie (OG1)")
    s.add_argument("--any-version", action="store_true", help="mimo że folder nie jest aktualnym main (decyzja użytkownika)")
    s.set_defaults(f=cmd_init)
    s = sub.add_parser("show")
    s.add_argument("job")
    s.set_defaults(f=cmd_show)
    s = sub.add_parser("list")
    s.set_defaults(f=cmd_list)
    s = sub.add_parser("stage", help="zmień status etapu")
    s.add_argument("job")
    s.add_argument("stage", choices=vsplib.STAGE_NAMES)
    s.add_argument("status", choices=vsplib.STATUSES)
    s.add_argument("--note")
    s.set_defaults(f=cmd_stage)
    s = sub.add_parser("set", help="design_system | kind | workflow | pauses | voice_channel | review_url | review_slug | language | fps | project | source_timeline | cut_timeline | media_dir")
    s.add_argument("job")
    s.add_argument("key")
    s.add_argument("value")
    s.set_defaults(f=cmd_set)
    s = sub.add_parser("source", help="źródła joba: --import (z resolve/intake.py) | --add PLIK | --transcribe NAZWA")
    s.add_argument("job")
    s.add_argument("--import", dest="do_import", action="store_true")
    s.add_argument("--add", nargs="*")
    s.add_argument("--transcribe", nargs="*", help="oznacz źródła do transkrypcji")
    s.add_argument("--speakers", action="store_true", help="webinar ze StreamYard: kamerki uczestników do pionowych rolek")
    s.set_defaults(f=cmd_source)
    s = sub.add_parser("note")
    s.add_argument("job")
    s.add_argument("text")
    s.set_defaults(f=cmd_note)
    s = sub.add_parser("parallel", help="etap 7 w sesjach równoległych: start (briefy) | status (zebranie wyników)")
    s.add_argument("job")
    s.add_argument("action", choices=["start", "status"])
    s.set_defaults(f=cmd_parallel)
    s = sub.add_parser("session", help="sesja równoległa zgłasza stan: started | ready | placed | failed")
    s.add_argument("job")
    s.add_argument("stage", choices=PARALLEL)
    s.add_argument("status", choices=SESSION_STATUSES)
    s.add_argument("--note")
    s.add_argument("--session", help="id sesji Claude Code")
    s.set_defaults(f=cmd_session)
    s = sub.add_parser("brief", help="brief sesji dla jednego etapu")
    s.add_argument("job")
    s.add_argument("stage")
    s.add_argument("--extra")
    s.set_defaults(f=cmd_brief)
    s = sub.add_parser("purge", help="koniec joba bez design systemu: usuwa folder joba i sprawdza ślady")
    s.add_argument("job")
    s.add_argument("--yes", action="store_true", help="usuń (tylko po zgodzie użytkownika)")
    s.set_defaults(f=cmd_purge)
    s = sub.add_parser("clean", help="pliki pośrednie i stare rendery do Kosza (po rundzie i na koniec joba, OG17)")
    s.add_argument("job", nargs="?")
    s.add_argument("--all", action="store_true", help="wszystkie joby")
    s.add_argument("--min-mb", type=float, default=50, help="pomija mniejsze pliki (domyślnie 50 MB)")
    s.add_argument("--min-age-h", type=float, default=24, help="pomija pliki młodsze niż tyle godzin (bieżąca runda)")
    s.add_argument("--work", action="store_true", help="także cały work/ (koniec joba po akcepcie; w trakcie tylko tmp i src_tmp)")
    s.add_argument("--yes", action="store_true", help="przenieś do Kosza")
    s.set_defaults(f=cmd_clean)
    a = p.parse_args()
    if a.cmd == "clean" and not (a.job or a.all):
        p.error("podaj JOB albo --all")
    a.f(a)


if __name__ == "__main__":
    main()
