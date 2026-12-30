"""Shared helpers for VSPackage (Python stdlib only)."""
import datetime
import json
import os
import re
import subprocess
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config.json")
WHISPERX_PY = os.path.expanduser("~/.vsp/whisperx-venv/bin/python")
CV_PY = os.path.expanduser("~/.vsp/cv-venv/bin/python")   # opencv-python-headless + numpy (vsp stab)
MIX_PY = os.path.expanduser("~/.vsp/mix-venv/bin/python")   # pedalboard + numpy (vsp mix)

# Hesitations flagged in transcripts (never cut automatically: OG1). PL + EN.
FILLERS = set("eee yyy mmm eem yy ee mhm emm hmm eh em uh um uhm erm mm".split())


def bare(word):
    return re.sub(r"[^\w]", "", word.lower(), flags=re.UNICODE)


def ends_hard(word):
    return bool(re.search(r"[.?!]['\")]*$", word)) or word.endswith("...")


def frames(seconds, fps=25):
    return int(round(seconds * fps))


def tc(seconds, fps=25):
    f = frames(seconds, fps)
    fps_i = int(round(fps))
    return "%02d:%02d:%02d:%02d" % (f // (3600 * fps_i), (f // (60 * fps_i)) % 60, (f // fps_i) % 60, f % fps_i)


def ffprobe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration:stream=codec_type,width,height,r_frame_rate",
                          "-of", "json", path], capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    info = {"duration": float(data["format"].get("duration", 0) or 0), "video": None, "audio": False}
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and info["video"] is None:
            num, den = s.get("r_frame_rate", "25/1").split("/")
            info["video"] = {"width": s.get("width"), "height": s.get("height"),
                             "fps": round(float(num) / float(den or 1), 3)}
        elif s.get("codec_type") == "audio":
            info["audio"] = True
    return info


def audio_channels(path):
    """Channels of the first audio stream, 0 without sound."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return int((re.findall(r"\d+", r.stdout) or [0])[0])


_TRC = {}


def color_transfer(path):
    """Transfer characteristic of the first video stream (e.g. "arib-std-b67" for iPhone HLG), "" if untagged."""
    if path not in _TRC:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_transfer",
                            "-of", "default=nw=1:nk=1", path], capture_output=True, text=True)
        _TRC[path] = r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ""
    return _TRC[path]


def is_hlg(path):
    return color_transfer(path) == "arib-std-b67"


# HLG (BT.2100, BT.2020 primaries) to SDR (BT.709, gamma 2.4) as a 3D LUT, because the ffmpeg on the Mac has no zscale
# (no tonemap). Display light of a 1000 nit HLG display (OOTF, system gamma 1.2); HDR reference white 203 nit (HLG 75%,
# BT.2408) is SDR 100% before the knee; above the knee (SDR 75% linear) highlights roll off to SDR 100% at 1000 nit
# (extended Reinhard on max RGB, hue kept), so white comes out at about 95% and nothing clips like with Resolve's
# "HLG to Gamma 2.4" LUT. Then BT.2020 to BT.709 in linear light and gamma 2.4.
HLG_LUT_NAME = "hlg_to_sdr709_v1.cube"
_HLG_A, _HLG_B, _HLG_C = 0.17883277, 0.28466892, 0.55991073
_M2020_709 = ((1.660491, -0.587641, -0.072850), (-0.124550, 1.132900, -0.008349), (-0.018151, -0.100579, 1.118730))


def _hlg_inv_oetf(e):
    return e * e / 3.0 if e <= 0.5 else (2.718281828459045 ** ((e - _HLG_C) / _HLG_A) + _HLG_B) / 12.0


def hlg_to_sdr(r, g, b, peak=1000.0, ref_white=203.0, knee=0.75):
    """One HLG signal triple (0..1, BT.2020) to a BT.709 gamma 2.4 triple (0..1)."""
    rs, gs, bs = (_hlg_inv_oetf(min(1.0, max(0.0, v))) for v in (r, g, b))
    ys = 0.2627 * rs + 0.6780 * gs + 0.0593 * bs
    k = peak / ref_white * (ys ** 0.2 if ys > 0 else 0.0)   # OOTF, relative to reference white
    rgb = [rs * k, gs * k, bs * k]
    m = max(rgb)
    if m > knee:   # highlight roll-off: slope 1 at the knee, 1.0 at peak
        s, vmax, v = 1.0 - knee, (peak / ref_white - knee) / (1.0 - knee), (m - knee) / (1.0 - knee)
        y = knee + s * v * (1 + v / (vmax * vmax)) / (1 + v)
        rgb = [c * y / m for c in rgb]
    out = []
    for row in _M2020_709:
        c = sum(w * x for w, x in zip(row, rgb))
        out.append(min(1.0, max(0.0, c)) ** (1 / 2.4))
    return out


def hlg_lut(folder, n=33):
    """Path of the HLG to SDR .cube in folder, written once."""
    path = os.path.join(folder, HLG_LUT_NAME)
    if not os.path.exists(path):
        os.makedirs(folder, exist_ok=True)
        lines = ['TITLE "HLG BT.2100 to SDR BT.709 gamma 2.4 (VSPackage)"', "LUT_3D_SIZE %d" % n]
        for bi in range(n):
            for gi in range(n):
                for ri in range(n):   # red changes fastest
                    lines.append("%.6f %.6f %.6f" % tuple(hlg_to_sdr(ri / (n - 1.0), gi / (n - 1.0), bi / (n - 1.0))))
        tmp = path + ".part"
        with open(tmp, "w") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
    return path


def hlg_vf(path, lut_dir):
    """Filter (leading comma) taking an HLG source to SDR BT.709 RGB, "" for any other source."""
    if not is_hlg(path):
        return ""
    lut = hlg_lut(lut_dir).replace("\\", "/").replace("'", "\\'")
    return (",scale=in_color_matrix=bt2020,format=gbrp16le,lut3d=file='%s':interp=tetrahedral,scale=out_color_matrix=bt709:"
            "out_range=tv,format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709" % lut)


# The job chain (README.md). "gate" = the stage waits for the user before it counts as done.
STAGES = [
    ("intake", "materiał z Media Pool, design system", False),
    ("transcribe", "WhisperX, język, słownik", False),
    ("candidates", "kandydaci do cięcia lub na rolki", False),
    ("cut", "cięcie (Resolve + SmartSwitch przy multicamie; bez Resolve: sam plan)", False),
    ("readback", "odczyt timeline'u z Resolve (bez Resolve: z planu)", False),
    ("graphics", "animacje HyperFrames z alfą", False),
    ("captions", "napisy z alfą", False),
    ("sound", "muzyka i SFX na trakach", False),
    ("ai", "stocki i generacje Magnific (koszt przed pobraniem)", True),
    ("assemble", "zbliżenia (DRT), warstwy na traki, check wszystkich", False),
    ("render", "render każdego materiału (Resolve albo bez Resolve)", False),
    ("review", "przegląd renderów: markery i komentarze użytkownika, poprawki, kolejne wersje", True),
    ("learn", "poprawki do design systemu albo rules/", True),
]
STAGE_NAMES = [s[0] for s in STAGES]
# What kind of material a job cuts (stage candidates).
KINDS = ["webinar", "episode", "ads"]
# Where the material is finished: Resolve (layers on the timeline,
# the review render from Resolve), hyperframes (no Resolve: layers rendered by HyperFrames, composed by ffmpeg) or
# editor (another editor: the layer files next to the material, the review render without Resolve).
WORKFLOWS = ["resolve", "hyperframes", "editor"]
STATUSES = ["pending", "running", "waiting", "blocked", "done", "skipped"]
STATUS_PL = {"pending": "czeka w kolejce", "running": "w toku", "waiting": "czeka na użytkownika",
             "blocked": "STOP", "done": "zrobione", "skipped": "pominięte"}


def load_json(path, default=None):
    if not os.path.exists(path):
        if default is not None:
            return default
        raise FileNotFoundError(path)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())   # parallel sessions may write the same file
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def config():
    """config.json; folders and files in it may be relative to the repository or start with "~"."""
    cfg = load_json(CONFIG_PATH)
    full = lambda p: os.path.join(ROOT, os.path.expanduser(p)) if p else p
    for k in ("jobs_dir", "design_systems_dir", "rules_dir", "captions_kit_dir", "sfx_index", "sfx_inbox"):
        cfg[k] = full(cfg.get(k))
    for k in ("sfx_libraries", "music_libraries"):
        cfg[k] = [full(p) for p in cfg.get(k) or []]
    cfg["glossaries"] = {k: full(p) for k, p in (cfg.get("glossaries") or {}).items()}
    return cfg


def deep_merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def slugify(text):
    text = unicodedata.normalize("NFKD", text.replace("ł", "l").replace("Ł", "L"))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def today():
    return datetime.date.today().isoformat()


# ---------- design systems ----------

def ds_dir(name):
    return os.path.join(config()["design_systems_dir"], name)


def ds_exists(name):
    return bool(name) and os.path.isfile(os.path.join(ds_dir(name), "system.json"))


def ds_ready(name):
    """(True, "") when a job may use the design system; otherwise (False, why). Draft = not ready."""
    if not name:
        return False, "job nie ma design systemu"
    if not ds_exists(name):
        return False, "design system %s nie istnieje" % name
    try:
        ds = load_ds(name)
    except ValueError as e:
        return False, str(e)
    if ds.get("status") != "approved":
        return False, "design system %s nie jest zaakceptowany (status %s)" % (name, ds.get("status"))
    return True, ""


def ds_list():
    root = config()["design_systems_dir"]
    if not os.path.isdir(root):
        return []
    return sorted(d for d in os.listdir(root)
                  if not d.startswith(("_", ".")) and os.path.isfile(os.path.join(root, d, "system.json")))


def merge_ds(base, over, parent=None):
    """deep_merge for extends, plus lists of elements with "id" (graphics.components, effects.items, zooms.types, ...):
    the child adds its elements and overrides the parent's by id; {"id": X, "off": true} drops the parent's X.
    Elements taken from the parent carry "from": parent (the review page shows where they come from)."""
    out = dict(base)
    for k, v in (over or {}).items():
        b = out.get(k)
        if isinstance(v, dict) and isinstance(b, dict):
            out[k] = merge_ds(b, v, parent)
        elif (isinstance(v, list) and isinstance(b, list) and (v or b)
              and all(isinstance(x, dict) and x.get("id") for x in v + b)):
            mine, res = {x["id"]: x for x in v}, []
            for x in b:   # the parent's order first, the child's version of an element in its place
                res.append(mine.pop(x["id"]) if x["id"] in mine
                           else dict(x, **({"from": parent} if parent and "from" not in x else {})))
            res += [x for x in v if x["id"] in mine]   # the child's new elements, in its order
            out[k] = [x for x in res if not x.get("off")]
        else:
            out[k] = v
    return out


def load_ds(name):
    """system.json with its parent merged in. Only one level of extends is allowed."""
    path = os.path.join(ds_dir(name), "system.json")
    ds = load_json(path)
    parent = ds.get("extends")
    if parent:
        if not ds_exists(parent):
            raise ValueError("design system %s extends %s, which does not exist" % (name, parent))
        base = load_json(os.path.join(ds_dir(parent), "system.json"))
        if base.get("extends"):
            raise ValueError("design system %s extends %s, which itself extends %s: only one level is allowed"
                             % (name, parent, base["extends"]))
        ds = merge_ds(base, ds, parent)
        ds["extends"] = parent
    ds["_name"] = name
    ds["_dir"] = ds_dir(name)
    return ds


def ds_assets(ds):
    """Files the graphics engine loads next to its page (graphics.tokens.assets: textures, fonts of a graphic kind).
    A relative path is looked up in the design system, then in its parent; "~" paths are local files (fonts)."""
    out = []
    dirs = [ds.get("_dir")] + ([ds_dir(ds["extends"])] if ds.get("extends") else [])
    for p in ((ds.get("graphics") or {}).get("tokens") or {}).get("assets") or []:
        q = os.path.expanduser(p)
        if not os.path.isabs(q):
            q = next((os.path.join(d, q) for d in dirs if d and os.path.exists(os.path.join(d, q))), q)
        if not os.path.exists(q):
            raise SystemExit("Design system %s: brak pliku grafik %r (graphics.tokens.assets)" % (ds.get("_name"), p))
        out.append(q)
    return out


# ---------- files Resolve links to: next to the material ----------
# Rendered captions and graphics, stocks and music go to "VSP <job>" in the parent folder of the folder that holds the
# job's sources (Media Pool file paths), e.g. <projekt>/MATS/CAM 1/*.MP4 -> <projekt>/VSP <job>/Napisy/. Subfolders are
# named like the Media Pool bins. The job folder keeps only working data (transcript, plans, review page, compositions),
# so deleting a job (vsp job purge) never takes media out from under a Resolve timeline.

MEDIA_SUB = {"captions": "Napisy", "graphics": "Animacje", "ai": "Stocki", "music": "Muzyka", "render": "Render"}


def media_file(job, src):
    """(video file, source time at its t=0) for a source; multicam: the proxy rendered by Resolve. An audio-only
    source (e.g. the recorder's WAV under a cut) uses its picture proxy when the job made one (source_proxy.json)."""
    meta = os.path.join(job["_dir"], "transcribe", slugify(src["name"]), "source_proxy.json")
    if src.get("path") and os.path.exists(src["path"]) and not (src.get("type") == "Audio" and os.path.exists(meta)):
        return src["path"], 0.0
    if os.path.exists(meta):
        m = load_json(meta)
        return m["file"], m["start_s"]
    return None, 0.0


def default_media_dir(job):
    paths = [s["path"] for s in job.get("sources") or [] if s.get("path")]
    if not paths:
        raise SystemExit("STOP: job nie ma źródeł z plikiem, więc nie wiadomo, gdzie leżą materiały. "
                         "Zapytaj użytkownika i ustaw: vsp job set %s media_dir FOLDER" % job["name"])
    common = os.path.commonpath([os.path.dirname(os.path.abspath(p)) for p in paths])
    parent = os.path.dirname(common)
    if parent.rstrip(os.sep).count(os.sep) < 3:   # e.g. "/Volumes/DYSK": material on several disks or at the top
        raise SystemExit("STOP: materiały joba nie mają wspólnego folderu projektu (%s). Zapytaj użytkownika i ustaw: "
                         "vsp job set %s media_dir FOLDER" % (common, job["name"]))
    return os.path.join(parent, "VSP " + job["name"])


def media_dir(job, what=None):
    """The folder for the files Resolve links to (created on first use); with `what`, its subfolder."""
    d = job.get("media_dir")
    if not d:
        d = job["media_dir"] = default_media_dir(job)
        save_job(job)
    if what:
        d = os.path.join(d, MEDIA_SUB[what])
    os.makedirs(d, exist_ok=True)
    return d


# ---------- names of rendered files ----------
# Rendered files are named after what they are: "<materiał> - <co> - v<N>.mov". The cache key
# (OG4) is no longer the file name: <folder>/.vsp-nazwy.json maps key -> file name, so the same key finds the same file
# and new content of the same element gets the next N (the old file stays for older timelines).
NAMES_INDEX = ".vsp-nazwy.json"


def _clean_name(text, limit=110):
    t = re.sub(r"[/\\:*?\"<>|\n\r\t]+", " ", str(text))
    t = re.sub(r"\s+", " ", t).strip(" .-")
    return t[:limit].rstrip(" .-,") or "render"


def render_file(folder, what, key, ext=".mov", legacy=None):
    """Path of a rendered file in folder named after what it is: "<what> - vN<ext>" (what: "Ad 1 - tytuł rady 1 ...").
    key: the OG4 cache key; legacy: the file's old key-named path, renamed on first use (migration, its links in
    Resolve are then swapped with MediaPoolItem.ReplaceClip, see the index's "renamed")."""
    import fcntl
    os.makedirs(folder, exist_ok=True)
    ip = os.path.join(folder, NAMES_INDEX)
    with open(ip + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        idx = load_json(ip) if os.path.exists(ip) else {"keys": {}, "renamed": {}}
        base = _clean_name(what)
        name = idx["keys"].get(key)
        old = None
        if name and not re.match(re.escape(base) + r" - v\d+" + re.escape(ext) + "$", name):
            # the same content under a new description (e.g. "flesz - v2" -> "flesz przed cyfrą 2"): renamed
            old, name = os.path.join(folder, name), None
            legacy = old if os.path.exists(old) else legacy
        if not name:
            pat = re.compile(re.escape(base) + r" - v(\d+)" + re.escape(ext) + "$")
            taken = [int(m.group(1)) for m in (pat.match(x) for x in list(idx["keys"].values()) + os.listdir(folder)) if m]
            name = "%s - v%d%s" % (base, max(taken, default=0) + 1, ext)
            idx["keys"][key] = name
            if legacy and os.path.exists(legacy) and not os.path.exists(os.path.join(folder, name)):
                os.rename(legacy, os.path.join(folder, name))
                idx["renamed"][legacy] = os.path.join(folder, name)
                for k, v in list(idx["renamed"].items()):   # an earlier rename now points further
                    if v == legacy:
                        idx["renamed"][k] = os.path.join(folder, name)
            save_json(ip, idx)
        return os.path.join(folder, name)


def material_label(job, frame):
    """Short name of the material at a timeline frame for file names (OG15): the OG8 marker / cut plan name of the
    program part (vsp review materials) up to its first " - " ("Ad 1 - 5 rzeczy..." -> "Ad 1"); one material: the job title."""
    try:
        import vsp_review
        mats = vsp_review.materials(job, load_readback(job))
    except Exception:
        mats = []
    m = next((x for x in mats if x["rec_in"] <= frame < x["rec_out"]), None) or \
        min(mats, key=lambda x: min(abs(frame - x["rec_in"]), abs(frame - x["rec_out"])), default=None)
    if not m or len(mats) == 1:
        return _clean_name(job.get("title") or job["name"], 60)
    return _clean_name(m["name"].split(" - ")[0], 60)


# ---------- jobs without a design system ----------
# `vsp job init NAZWA --no-ds`: the look (captions preset, zooms, graphics, sound) lives only in <job>/ds/, a copy of
# design-systems/_template that the agent fills for this one job. Nothing goes back to the repository: no learn, no
# rules, no design system, no captions-kit preset, no config. `vsp job purge` deletes the whole job at the end, so the
# next conversations do not see it.

NO_DS_NAME = "ustawienia joba"


def bin_path(job, *parts):
    """Media Pool path of a job bin. resolve.bin "": the job's bins stand
    straight in Master next to the material, no separate job bin. bin_path(job, "") = "Master" for messages."""
    p = "/".join(x for x in (job["resolve"].get("bin") or "",) + parts if x)
    return p or "Master"


def is_no_ds(job):
    return bool(job.get("no_ds"))


def job_ds_dir(job):
    return os.path.join(job["_dir"], "ds")


def job_ds(job):
    """The design system a job works with: the named one, or the job's own settings (<job>/ds/) for --no-ds."""
    if is_no_ds(job):
        path = os.path.join(job_ds_dir(job), "system.json")
        if not os.path.exists(path):
            raise SystemExit("STOP: brak %s (job bez design systemu, vsp job init --no-ds)" % path)
        ds = load_json(path)
        if ds.get("extends"):
            raise SystemExit("Ustawienia joba bez design systemu nie mogą rozszerzać design systemu (extends)")
        ds["_name"], ds["_dir"] = NO_DS_NAME, job_ds_dir(job)
        return ds
    if not job.get("design_system"):
        raise SystemExit("STOP: job bez design systemu")
    return load_ds(job["design_system"])


def job_ds_ready(job):
    """ds_ready for a job: a --no-ds job is always ready (its settings are made during the job)."""
    if is_no_ds(job):
        return True, ""
    return ds_ready(job.get("design_system"))


def no_learn(job, what="learn"):
    """Stops anything that would leave rules or learning in the repository from a job without a design system."""
    if is_no_ds(job):
        raise SystemExit("STOP: %s jest wyłączony w jobie bez design systemu (nic nie zostaje w repozytorium). "
                         "Poprawki użytkownika dotyczą tylko tego joba: wprowadzasz je w planach i w <job>/ds/." % what)


# ---------- jobs ----------

def job_path(job):
    """A job by folder path or by name inside jobs_dir. Returns the job.json path."""
    if os.path.isfile(job) and job.endswith("job.json"):
        return os.path.abspath(job)
    if os.path.isdir(job):
        return os.path.join(os.path.abspath(job), "job.json")
    root = config()["jobs_dir"]
    direct = os.path.join(root, job, "job.json")
    if os.path.isfile(direct):
        return direct
    hits = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)) and d.endswith(job))
    if len(hits) == 1:
        return os.path.join(root, hits[0], "job.json")
    if len(hits) > 1:
        raise SystemExit("Kilka jobów pasuje do %r: %s" % (job, ", ".join(hits)))
    raise SystemExit("Nie ma joba %r w %s" % (job, root))


def load_job(job):
    path = job_path(job)
    data = load_json(path)
    data["_loaded"] = json.loads(json.dumps({"resolve": data.get("resolve") or {}, "stages": data.get("stages") or {},
                                             "sessions": data.get("sessions") or [], "notes": data.get("notes") or [],
                                             "top": _top_fields(data)}))
    data["_path"] = path
    data["_dir"] = os.path.dirname(path)
    return data


def save_job(job):
    """Writes job.json. Several vsp commands (and, from increment 6, parallel sessions of stage 7) may work on one job
    at once: what another one wrote meanwhile is kept, i.e. Resolve names this process did not know, stages and
    sessions it did not touch after loading (the newer "at" wins) and notes it did not have. The read-merge-write
    runs under an exclusive lock (job.json.lock). Lesson from increment 5: a background render dropped layers_timeline."""
    import fcntl
    path = job["_path"]
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        disk = load_json(path, {})
        loaded = job.get("_loaded") or {}
        # A Resolve name (or a top-level field) this process did not change after loading takes what is on disk.
        # A captions render loaded layers_timeline = None, the main session set it
        # meanwhile, and the render's save put None back - place_captions then went to the cut timeline itself.
        # Absent in the loaded copy counts as None: a key another process added is kept unless this one set it.
        lres = loaded.get("resolve") or {}
        for k, v in (disk.get("resolve") or {}).items():
            if job.get("resolve", {}).get(k) == lres.get(k):
                job.setdefault("resolve", {})[k] = v
        ltop = loaded.get("top") or {}
        for k, v in _top_fields(disk).items():
            if k not in job or job.get(k) == ltop.get(k):
                job[k] = v
        # An entry this process did not touch after loading takes what is on disk (another process may have changed
        # it). No time comparison: "at" has minute resolution, so two writes in one minute look equally new
        # (lesson from the increment 6 test: a parallel session's "ready" was overwritten by a stale "started").
        for name, st in (disk.get("stages") or {}).items():
            mine = job.get("stages", {}).get(name, {})
            if mine == (loaded.get("stages") or {}).get(name, mine):
                job.setdefault("stages", {})[name] = st
        mine = {s["stage"]: s for s in job.get("sessions") or []}
        was = {s["stage"]: s for s in loaded.get("sessions") or []}
        for s in disk.get("sessions") or []:
            m = mine.get(s["stage"])
            if m is None and s["stage"] not in was:
                mine[s["stage"]] = s                     # added by another process
            elif m is not None and m == was.get(s["stage"]):
                mine[s["stage"]] = s                     # untouched here: the disk has the latest
        if mine:
            job["sessions"] = [mine[k] for k in sorted(mine, key=lambda k: STAGE_NAMES.index(k) if k in STAGE_NAMES else 99)]
        have = {(n.get("at"), n.get("text")) for n in job.get("notes") or []}
        known = {(n.get("at"), n.get("text")) for n in loaded.get("notes") or []}
        extra = [n for n in disk.get("notes") or [] if (n.get("at"), n.get("text")) not in have | known]
        if extra:
            job["notes"] = sorted((job.get("notes") or []) + extra, key=lambda n: n.get("at") or "")
        if disk.get("media_dir") and not job.get("media_dir"):
            job["media_dir"] = disk["media_dir"]
        clean = {k: v for k, v in job.items() if not k.startswith("_")}
        clean["updated"] = now()
        save_json(path, clean)
        write_progress(job)
    job["_loaded"] = json.loads(json.dumps(dict({k: clean.get(k) or ({} if k in ("resolve", "stages") else [])
                                                 for k in ("resolve", "stages", "sessions", "notes")},
                                                top=_top_fields(clean))))


def _top_fields(data):
    """Top-level fields of job.json merged one by one in save_job (kind, fps, workflow, review_url, media_dir...)."""
    return {k: v for k, v in data.items()
            if not k.startswith("_") and k not in ("resolve", "stages", "sessions", "notes", "updated")}


def set_stage(job, stage, status, note=None):
    if stage not in STAGE_NAMES:
        raise SystemExit("Nie ma etapu %r. Etapy: %s" % (stage, ", ".join(STAGE_NAMES)))
    if status not in STATUSES:
        raise SystemExit("Nie ma statusu %r. Statusy: %s" % (status, ", ".join(STATUSES)))
    st = job["stages"].setdefault(stage, {})
    st["status"] = status
    st["at"] = now()
    if note:
        st["note"] = note
    else:
        st.pop("note", None)


def next_stage(job):
    for name in STAGE_NAMES:
        if job["stages"].get(name, {}).get("status") not in ("done", "skipped"):
            return name
    return None


def write_progress(job):
    """PROGRESS.md is generated from job.json (the single source of truth) for handover between sessions."""
    gates = {s[0]: s[2] for s in STAGES}
    lines = ["# PROGRESS: %s" % job["name"], "",
             "Generowany z `job.json` przez `vsp`. Nie edytuj ręcznie: notatki dodaje `vsp job note`.", "",
             ("- design system: **brak** - ustawienia tylko w `ds/` joba, learn wyłączony, na koniec `vsp job purge` "
              "(nic nie zostaje w repozytorium)" if is_no_ds(job) else
              "- design system: `%s`" % (job.get("design_system") or "BRAK")),
             "- rodzaj: %s" % (job.get("kind") or "BRAK (vsp job set JOB kind webinar|episode|ads)"),
             "- workflow: %s" % ({"resolve": "Resolve (render z timeline'u warstw)", "hyperframes": "bez Resolve (render HyperFrames + ffmpeg)",
                                  "editor": "inny edytor (pliki warstw obok materiału, render podglądowy bez Resolve)"}.get(job.get("workflow"))
                                 or "BRAK: zapytaj użytkownika (vsp job set JOB workflow resolve|hyperframes|editor)"),
             "- pauzy i \"yyy\" (OG1): %s" % ({"cut": "wycinamy (RL10, OG22)", "keep": "zostają"}.get(job.get("pauses"))
                                         or "BRAK: zapytaj użytkownika (vsp job set JOB pauses cut|keep)"),
             "- przegląd: %s" % (job.get("review_url") or "jeszcze nie opublikowany"),
             "- język: %s" % (job.get("language") or "wykryje transkrypcja"),
             "- biny w Media Pool: `%s`" % bin_path(job, "") ,
             "- pliki dla Resolve (napisy, grafiki, stocki, muzyka): `%s`" % (job.get("media_dir") or "obok materiału, "
                                                                               "wyznaczy import źródeł"),
             "- następny etap: **%s**" % (next_stage(job) or "koniec"), "",
             "| # | etap | status | akcept | kiedy | uwaga |", "|---|---|---|---|---|---|"]
    for i, (name, desc, _gate) in enumerate(STAGES):
        st = job["stages"].get(name, {})
        status = st.get("status", "pending")
        lines.append("| %d | %s (%s) | %s | %s | %s | %s |" % (
            i, name, desc, STATUS_PL.get(status, status), "tak" if gates[name] else "-",
            st.get("at", ""), st.get("note", "").replace("|", "/")))
    notes = job.get("notes") or []
    if notes:
        lines += ["", "## Notatki", ""] + ["- %s: %s" % (n["at"], n["text"]) for n in notes]
    sessions = job.get("sessions") or []
    if sessions:
        lines += ["", "## Sesje", ""] + ["- `%s` (%s): %s%s%s" % (s["brief"], s["stage"], s.get("status", ""),
                                                                (" - " + s["note"]) if s.get("note") else "",
                                                                (" [%s]" % s["session"]) if s.get("session") else "")
                                         for s in sessions]
    with open(os.path.join(job["_dir"], "PROGRESS.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# ---------- words and ranges (cut stages) ----------

def load_words(job):
    """words.json of the job, in order. Every word: id, src, text, start, end (seconds of the source)."""
    return load_json(os.path.join(job["_dir"], "transcribe", "words.json"))


def word_index(words):
    return {w["id"]: i for i, w in enumerate(words)}


def source_of(job, name):
    import unicodedata   # names from Resolve or macOS may be decomposed (NFD)
    n = unicodedata.normalize("NFC", name or "")
    hit = [s for s in job.get("sources") or [] if unicodedata.normalize("NFC", s["name"]) == n]
    if not hit:
        raise SystemExit("Nie ma źródła %r w jobie" % name)
    return hit[0]


def source_fps(job, src):
    return float(src.get("fps") or job.get("fps") or 25)


def margins(job):
    cfg = config().get("cut", {})
    m = job.get("cut_margins") or {}
    return (int(m.get("before", cfg.get("margin_before_frames", 6))),
            int(m.get("after", cfg.get("margin_after_frames", 10))))


def keep_bounds(words, i, j, fps, before, after):
    """Seconds (in, out) to keep words[i..j]: margin frames before the first and after the last word,
    never past the middle of the pause to the neighbouring word of the same source (OG1: the pause stays)."""
    a, b = words[i], words[j]
    lo = a["start"] - before / fps
    hi = b["end"] + after / fps
    if i > 0 and words[i - 1]["src"] == a["src"]:
        lo = max(lo, (words[i - 1]["end"] + a["start"]) / 2)
    if j + 1 < len(words) and words[j + 1]["src"] == b["src"]:
        hi = min(hi, (b["end"] + words[j + 1]["start"]) / 2)
    return max(0.0, lo), hi


def text_of(words, i, j):
    return " ".join(w["text"] for w in words[i:j + 1])


def remove_bounds(words, i, j, fps, before, after):
    """Seconds (in, out) to remove words[i..j]: the kept word before keeps its own margin, so does the one after."""
    lo = words[i]["start"] - before / fps
    hi = words[j]["end"] + after / fps
    if i > 0 and words[i - 1]["src"] == words[i]["src"]:
        lo = keep_bounds(words, i - 1, i - 1, fps, before, after)[1]
    if j + 1 < len(words) and words[j + 1]["src"] == words[j]["src"]:
        hi = keep_bounds(words, j + 1, j + 1, fps, before, after)[0]
    return max(0.0, lo), hi


# ---------- caption presets (captions-kit + design systems) ----------

def caption_preset(name, ds=None):
    """(name, preset, where). A design system preset (<ds>/captions/<name>.json, or its parent's) wins over the
    captions-kit one (captions-kit/presets/<name>.json). A design system preset may set "base": "<kit preset>"
    and list only what differs."""
    kit = os.path.join(config()["captions_kit_dir"], "presets")
    dirs = []
    if ds:
        dirs.append((os.path.join(ds["_dir"], "captions"), "design system %s" % ds["_name"]))
        if ds.get("extends"):
            dirs.append((os.path.join(ds_dir(ds["extends"]), "captions"), "design system %s" % ds["extends"]))
    for d, where in dirs:
        path = os.path.join(d, name + ".json")
        if os.path.exists(path):
            p = load_json(path)
            if p.get("base"):
                base = load_json(os.path.join(kit, p["base"] + ".json"))
                p = deep_merge(base, {k: v for k, v in p.items() if k != "base"})
            return name, p, where
    path = os.path.join(kit, name + ".json")
    if os.path.exists(path):
        return name, load_json(path), "captions-kit"
    raise SystemExit("Nie ma presetu napisów %r (ani w design systemie, ani w captions-kit/presets)" % name)


def caption_presets():
    kit = os.path.join(config()["captions_kit_dir"], "presets")
    return sorted(f[:-5] for f in os.listdir(kit) if f.endswith(".json")) if os.path.isdir(kit) else []


# ---------- layers (increment 5): timeline after readback, renders, DRT ----------

LAYER_DIRS = {"graphics": "graphics", "zooms": "zooms", "sound": "sound", "ai": "ai"}


def load_readback(job):
    path = os.path.join(job["_dir"], "cut", "readback.json")
    if not os.path.exists(path):
        raise SystemExit("STOP: brak cut/readback.json. Warstwy liczymy od timeline'u po readbacku (vsp readback JOB).")
    if job["stages"].get("readback", {}).get("status") != "done":
        print("uwaga: readback nie jest zaakceptowany (vsp readback JOB --accept); czasy mogą się jeszcze zmienić")
    return load_json(path)


def timeline_words(rb):
    """Words on the timeline after readback: {w, t, s, e} in timeline seconds, in timeline order."""
    fps = rb["fps"]
    return [{"w": p["id"], "t": p["text"], "s": round(p["rec_in"] / fps, 3), "e": round(p["rec_out"] / fps, 3)}
            for p in sorted(rb["words"], key=lambda p: p["rec_in"])]


def program_parts(rb, gap_frames=None):
    """Parts of the program on the timeline (a reel, the Ads, the episode): runs joined when they touch.
    [(rec_in, rec_out)] in frames. Webinar reels are separated by the 320-frame gap."""
    runs = sorted(rb["runs"], key=lambda r: r["rec_in"])
    parts = []
    for r in runs:
        if parts and r["rec_in"] - parts[-1][1] <= 1:
            parts[-1][1] = max(parts[-1][1], r["rec_out"])
        else:
            parts.append([r["rec_in"], r["rec_out"]])
    return [tuple(p) for p in parts]


def fmt_size(fmt):
    return config()["defaults"]["formats"][fmt]


def fmt_of_rb(job, rb):
    w, h = rb.get("width"), rb.get("height")
    if w and h:
        if abs(w / float(h) - 4 / 3.0) < 0.01:   # 4:3 (e.g. 4096x3072): layers rendered at 2048x1536, Resolve scales them
            return "4x3"
        return "9x16" if h > w else ("1x1" if h == w else "16x9")
    return "16x9" if job.get("kind") == "episode" else "9x16"


def sha(*parts):
    import hashlib
    h = hashlib.sha1()
    for p in parts:
        h.update(p if isinstance(p, bytes) else str(p).encode("utf-8"))
    return h.hexdigest()[:16]


def frames_of(path):
    """(frames, pix_fmt, codec) of the first video stream."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                          "stream=nb_read_packets,pix_fmt,codec_name", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    s = json.loads(out)["streams"][0]
    return int(s["nb_read_packets"]), s.get("pix_fmt"), s.get("codec_name")


def render_parallelism():
    """OG9: how many renders run side by side and how many workers each gets (all cores in use)."""
    n = os.cpu_count() or 4
    par = max(1, min(4, n // 4))
    return par, max(2, n // par)


def hf_fps(fps):
    """HyperFrames --fps: NTSC rates as fractions (29.97 -> 30000/1001), else the integer rate."""
    f = float(fps)
    n = int(round(f))
    if abs(f - n) > 0.001 and abs(f - n * 1000 / 1001) < 0.002:
        return "%d/1001" % (n * 1000)
    return str(n)


def hf_render(comp_dir, out, fps, workers=None, shared=False):
    """HyperFrames render of one composition to ProRes 4444 with alpha (OG4, OG9: workers from the core count).
    shared=True: other renders run side by side, so the one-at-a-time lock is off."""
    hf = os.path.join(ROOT, "node_modules", ".bin", "hyperframes")
    tmp = out + ".part.mov"
    env = dict(os.environ)
    if shared:
        env["HYPERFRAMES_RENDER_LOCK"] = "off"
    res = subprocess.run([hf, "render", comp_dir, "--format", "mov", "--workers", str(workers or render_parallelism()[1]),
                          "--fps", hf_fps(fps), "--output", tmp, "--quiet"], capture_output=True, text=True, env=env)
    if res.returncode != 0 or not os.path.exists(tmp):
        raise SystemExit("render %s nie wyszedł:\n%s\n%s" % (comp_dir, res.stdout[-2000:], res.stderr[-2000:]))
    os.replace(tmp, out)


def hf_render_many(items, fps):
    """OG9: render pieces in parallel. items = [(label, comp_dir, out)]; prints a line as each one finishes."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    par, workers = render_parallelism()
    total, n = len(items), 0
    print("render: %d kawałków, %d naraz po %d workerów" % (total, par, workers), flush=True)
    with ThreadPoolExecutor(max_workers=par) as ex:
        futs = {ex.submit(hf_render, d, o, fps, workers, par > 1): lab for lab, d, o in items}
        for f in as_completed(futs):
            f.result()
            n += 1
            print("gotowe %s (%d/%d)" % (futs[f], n, total), flush=True)


def num(x):
    r = round(x, 3)
    return ("%d" % r) if r == int(r) else ("%s" % r)


# DRT (Resolve timeline export, zip with SeqContainer/<seq>.xml) edited as text, never re-serialised
# (ElementTree output crashed Resolve). Adjustment clip template: resolve/adj_template.xml.
DRT_EL = re.compile(r'     <Element>\n      <(Sm2Ti\w+) DbId="[^"]+">.*?\n      </\1>\n     </Element>\n', re.S)


def _varint(n):
    out = b""
    while True:
        b = n & 0x7f
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def _ld(tag, payload):
    return bytes([tag]) + _varint(len(payload)) + payload


DZ_EASE = {"linear": 0, "in": 1, "out": 2, "in-out": 3}


def dz_filter(s0, s1, p0, p1, ease="in-out"):
    """Dynamic Zoom filter (id 118) of a clip in a DRT, measured on Resolve 21.2:
    param 59 ease, 60 the centres of the start/end rectangles (2 doubles each: offset from the frame centre in
    fractions of the frame, +x right, +y down), 61 the sizes of the rectangles (1.0 = whole frame, 0.5 = zoom x2).
    Values: int32 BE -(length of the rest), then per key (0 = start, 1000 = end): uint32 key, 00 00, type
    (0x0c double, 0x34 two doubles), 00, value."""
    import struct

    def vals(typ, a, b):
        body = b""
        for key, v in ((0, a), (1000, b)):
            body += struct.pack("<I", key) + b"\x00\x00" + bytes([typ]) + b"\x00" + (
                struct.pack("<d", v) if typ == 0x0c else struct.pack("<dd", *v))
        return struct.pack(">i", -len(body)) + body
    p59 = _ld(0x4a, b"\x08" + _varint(59) + _ld(0x1a, _ld(0x0a, b"\x20" + _varint(DZ_EASE.get(ease, 3)))))
    p60 = _ld(0x4a, b"\x08" + _varint(60) + _ld(0x52, vals(0x34, p0, p1)))
    p61 = _ld(0x4a, b"\x08" + _varint(61) + _ld(0x52, vals(0x0c, s0, s1)))
    return _ld(0x0a, b"\x08" + _varint(118) + p59 + p60 + p61)


def dz_blob(*filters):
    import struct
    from compression import zstd
    z = b"\x81" + zstd.compress(b"".join(filters))
    return (b"\x00\x00\x00\x02" + struct.pack(">I", len(z)) + z).hex()


def dz_decode(hexblob):
    """{start: (s, x, y), end: (s, x, y), ease} from an EffectFiltersBA with a Dynamic Zoom (for `check`)."""
    import struct
    from compression import zstd
    b = bytes.fromhex(hexblob)
    d = zstd.decompress(b[9:])
    out = {}
    for pid, typ in ((60, 0x34), (61, 0x0c)):
        k = d.find(b"\x08" + _varint(pid) + b"\x52")
        if k < 0:
            return None
        body = d[k + 4:]
        n = -struct.unpack(">i", body[:4])[0]
        body = body[4:4 + n]
        i, vals = 0, []
        while i < len(body):
            t = body[i + 6]
            if t == 0x0c:
                vals.append(struct.unpack("<d", body[i + 8:i + 16])[0])
                i += 16
            else:
                vals.append(struct.unpack("<dd", body[i + 8:i + 24]))
                i += 24
        out[pid] = vals
    m = d.find(b"\x08" + _varint(59) + b"\x1a")
    ease = d[m + 7] if m >= 0 else None
    return {"start": (out[61][0],) + tuple(out[60][0]), "end": (out[61][1],) + tuple(out[60][1]), "ease": ease}


def adj_fields():
    """FieldsBlob of an adjustment clip with the flag that makes Resolve apply its Dynamic Zoom (f1.f3)."""
    import random
    import struct
    inner = _ld(0x1a, b"\x08\x01\x10" + _varint(random.randint(1 << 20, 1 << 27))) + b"\xa8\x01\x00"
    z = b"\x80" + _ld(0x0a, inner) + bytes.fromhex("121100000024789c6366606420040000b20005")
    return (b"\x00\x00\x00\x02" + struct.pack(">I", len(z)) + z).hex()


def drt_track_spans(raw, vec):
    a = raw.index("<%s>" % vec)
    b = raw.index("</%s>" % vec, a)
    out = []
    for m in re.finditer(r'\n   <Sm2Ti(\w*)Track DbId="[^"]+">', raw[a:b]):
        ts = a + m.start()
        te = raw.index("\n   </Sm2Ti%sTrack>" % m.group(1), ts)
        out.append((ts, te))
    return out


def drt_blocks(raw, vec, ti):
    ts, te = drt_track_spans(raw, vec)[ti - 1]
    return [(m.start(), m.end(), m.group(0)) for m in DRT_EL.finditer(raw, ts, te)]


def drt_insert(raw, vec, ti, blocks):
    ts, te = drt_track_spans(raw, vec)[ti - 1]
    txt = "".join(blocks)
    k = raw.find("\n    <Items/>", ts, te)
    if k >= 0:
        k += 1
        return raw[:k] + "    <Items>\n" + txt + "    </Items>" + raw[k + len("    <Items/>"):]
    k = raw.rindex("\n    </Items>", ts, te) + 1
    return raw[:k] + txt + raw[k:]


def drt_setv(b, tag, val):
    m = re.search(r"<%s>(-?\d*)(\|[0-9a-f]+)?</%s>" % (tag, tag), b)
    assert m, tag
    return b[:m.start()] + "<%s>%s</%s>" % (tag, val, tag) + b[m.end():]


def drt_newids(b):
    import uuid
    for old in set(re.findall(r'DbId="([0-9a-f-]{36})"', b)):
        b = b.replace(old, str(uuid.uuid4()))
    return b


# ---------- Resolve: timeline import without leftovers ----------

def _pool_items(folder):
    for c in folder.GetClipList() or []:
        yield c
    for s in folder.GetSubFolderList() or []:
        yield from _pool_items(s)


def import_timeline(mp, path, options=None):
    """MediaPool.ImportTimelineFromFile that cleans up after itself.
    Resolve imports a DRT with a fresh copy of every multicam it holds ("OSOBA 1 import 3") into the current
    bin, even when the timeline links the originals; 83 such copies piled up in one job. After the import every
    multicam that was not in the Media Pool before and that the new timeline does not use is deleted.
    Returns (timeline, removed, kept): kept = new multicams the timeline does use (left alone)."""
    root = mp.GetRootFolder()
    before = {c.GetUniqueId() for c in _pool_items(root)}
    tl = mp.ImportTimelineFromFile(path, options) if options else mp.ImportTimelineFromFile(path)
    if not tl:
        return None, 0, 0
    new = [c for c in _pool_items(root) if c.GetUniqueId() not in before
           and c.GetClipProperty("Type") == "Multicam"]
    if not new:
        return tl, 0, 0
    used = set()
    for kind in ("video", "audio"):
        for t in range(1, tl.GetTrackCount(kind) + 1):
            for it in tl.GetItemListInTrack(kind, t) or []:
                m = it.GetMediaPoolItem()
                if m:
                    used.add(m.GetUniqueId())
    drop = [c for c in new if c.GetUniqueId() not in used]
    if drop and not mp.DeleteClips(drop):
        raise RuntimeError("could not delete %d multicam copies after the import" % len(drop))
    return tl, len(drop), len(new) - len(drop)
