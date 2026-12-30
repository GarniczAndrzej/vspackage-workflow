"""vsp mix: miks bez Resolve na wtyczkach VST3 z presetu Fairlight użytkownika.

  vsp mix setup                                 środowisko ~/.vsp/mix-venv (raz na komputer)
  vsp mix file GŁOS OUT.wav [--music PLIK] [--sfx PLIK...] [--chain NAZWA] [--clean auto|off|-18] [--channel mix|left|right] [--no-tune]
                                                gotowy miks z plików: muzyka i SFX zaczynają się razem z głosem
  vsp mix job JOB on|off [--chain ...] [--clean ...] [--channel ...] [--no-tune]
                                                vsp render tego joba miksuje tak samo (layers/extra.json "mix"). Nowy job bez Resolve ma
                                                to włączone od startu; off, gdy głos przeszedł już przez preset w Resolve
  vsp mix chain PLIK NAZWA [--timeline NAZWA]   zapisuje chain do audio/chains/NAZWA.json: PLIK to preset Fairlight (.dat)
                                                albo eksport .drt / .drp. Po każdej zmianie presetu w Resolve.
  vsp mix tone PLIK... [--chain NAZWA]       wzorzec barwy do dopasowania: mediana głosów po chainie (jeden plik na osobę)

Chain dopasowuje się do głosu. Zmieniają się tylko ustawienia wtyczek, które już w nim są: wolne pasma Pro-Q 4, próg i zakres
Pro-DS oraz siła RX. Jedno dopasowanie na materiał, więc w rolce z dwiema osobami jest wspólne. Zasady: scripts/mix_tone.py.

Kolejność: głos na -22 LUFS (na takim poziomie działały progi presetu) -> RX 12 Dialogue Isolate zamiast Voice Isolation ->
VOC 1 -> szyna Vocals -> muzyka 18 dB pod głosem, SFX 3 dB nad muzyką (OG2) -> MASTER -> -14 LUFS, true peak do -1 dB.
--clean auto: od -18 dB do -30 dB, im głośniejsze tło, tym mocniej; progi z jednego nagrania, więc przy szumie sprawdź odsłuchem.
Wtyczki (FabFilter, RX 12, Waves) i ich licencje musisz mieć na swoim komputerze. Waves ma blokadę wspólną z Resolve: naraz działa
jeden host (plik ~/.vsp/mix.lock), a gdy padnie, Resolve może zawisnąć przy wtyczce Waves.
"""
import argparse
import base64
import datetime
import fcntl
import json
import os
import re
import select
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

PY = vsplib.MIX_PY
VENV = os.path.dirname(os.path.dirname(PY))
LOCK, LOG = os.path.expanduser("~/.vsp/mix.lock"), os.path.expanduser("~/.vsp/mix.log")
PACKAGES = ("pedalboard==0.9.26", "numpy==2.5.5")
CHAINS = os.path.join(vsplib.ROOT, "audio", "chains")
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mix_worker.py")
VOICE_IN, TARGET = -22.0, -14.0   # LUFS
LIMIT = "aresample=192000,volume=%.3fdB,alimiter=limit=0.8710:level=disabled:attack=2:release=50,aresample=48000"
TIMEOUT = 900   # s na jedno polecenie, razem z ładowaniem wtyczek


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("vsp mix: %s" % r.stderr.strip()[-1500:])


def loudness(path, mono=False):
    """(LUFS, true peak) pliku; None, gdy cisza. mono: suma kanałów, tak jak głos wchodzi do chainu."""
    af = ("aformat=channel_layouts=mono," if mono else "") + "ebur128=peak=true"
    err = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", path, "-vn", "-af", af, "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    i, pk = re.findall(r"I:\s+(-?[\d.]+) LUFS", err), re.findall(r"Peak:\s+(-?[\d.]+) dBFS", err)
    return (float(i[-1]), float(pk[-1])) if i and pk and float(i[-1]) > -70 else None


def chain_path(name):
    p = os.path.join(CHAINS, name + ".json")
    if not os.path.exists(p):
        raise SystemExit("Brak chainu %s w audio/chains/. Zapisz go: vsp mix chain PLIK %s" % (name, name))
    return p


class Mixer:
    """Jeden host VST3 na cały render. Druga sesja czeka na blokadę, bo dwa hosty Waves naraz potrafią się wywrócić."""

    def __init__(self, chain="default", clean="auto", channel="mix", tune=True):
        self.clean, self.channel, self.tune, self.proc = clean, channel, tune, None
        self.chain = chain_path(chain)
        if tune and not vsplib.load_json(self.chain).get("tone"):
            print("  chain %s nie ma wzorca barwy, więc gra bez dopasowania do głosu: vsp mix tone PLIKI" % chain)
            self.tune = False
        if not os.path.exists(PY):
            raise SystemExit("Brak środowiska miksu: vsp mix setup")

    def __enter__(self):
        self.lock = open(LOCK, "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("  inny miks używa wtyczek, czekam...", flush=True)
            fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.log = open(LOG, "w")
        # własna sesja: Ctrl-C kończy vsp, a host sam zamyka wtyczki; blokada pliku trwa, dopóki host żyje
        self.proc = subprocess.Popen([PY, WORKER, self.chain], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True,
                                     start_new_session=True, pass_fds=[self.lock.fileno()])
        return self

    def __exit__(self, *exc):
        try:
            self.proc.stdin.close()   # host kończy się sam: ubity zostawiłby zajętą blokadę Waves
        except BrokenPipeError:
            pass
        try:
            self.proc.wait(60)
        except subprocess.TimeoutExpired:
            print("  UWAGA: host wtyczek (PID %d) nie zakończył się sam" % self.proc.pid)
        self.log.close()
        self.lock.close()

    def ask(self, **q):
        try:
            self.proc.stdin.write(json.dumps(q) + "\n")
            self.proc.stdin.flush()
            ready = select.select([self.proc.stdout], [], [], TIMEOUT)[0]
        except BrokenPipeError:
            ready = True
        if not ready:
            raise SystemExit("vsp mix: host wtyczek (PID %d) nie odpowiada od %d s. Log: %s" % (self.proc.pid, TIMEOUT, LOG))
        line = self.proc.stdout.readline()
        if not line:
            raise SystemExit("vsp mix: host wtyczek padł. Mógł zostawić zajętą blokadę Waves, wspólną z Resolve: sprawdź to, zanim ktoś "
                             "użyje tam wtyczki Waves. Log: %s" % LOG)
        r = json.loads(line)
        if r.get("error"):
            raise SystemExit("vsp mix: %s" % r["error"])
        return r

    def voice(self, src, out, context=None):
        """Głos na poziom wejścia presetu, czyszczenie i chain głosu -> stereo. context (plik, start s, długość s): fragment
        źródła z pauzami, na którym mierzymy tło, gdy w pociętej rolce nie zostały żadne przerwy."""
        tmp = out + ".in.wav"
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-vn", "-ar", "48000", "-c:a", "pcm_f32le"]
            + (["-af", "pan=mono|c0=c%d" % (self.channel == "right")] if self.channel != "mix" else []) + [tmp])
        level = loudness(tmp, mono=True)
        if level is None:   # materiał bez mowy: nie ma czego czyścić
            run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", tmp, "-ac", "2", "-c:a", "pcm_f32le", out])
            os.remove(tmp)
            return "głos: cisza"
        around = None
        if context:
            around = out + ".context.wav"
            run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", "%.3f" % context[1], "-t", "%.3f" % context[2], "-i", context[0], "-vn",
                 "-ar", "48000", "-c:a", "pcm_f32le", around])
        r = self.ask(op="voice", out=out, context=around, tune=self.tune, gain=VOICE_IN - level[0], clean=self.clean, **{"in": tmp})
        os.remove(tmp)
        if around:
            os.remove(around)
        if r["mono_loss"] > 1.5:
            print("  UWAGA: kanały głosu znoszą się w mono (%.1f dB). Wybierz jeden: --channel left albo right" % r["mono_loss"])
        gap = "tło %.0f dB pod mową" % r["noise_gap"] if r["noise_gap"] is not None else "za mało przerw, żeby zmierzyć tło"
        out = "głos: %s, RX %s" % (gap, "wyłączony" if r["clean"] is None else "%.0f dB" % r["clean"])
        if r["tuned"]:
            out += "\n  dopasowanie: EQ %s, próg Pro-DS %+.1f dB" % (", ".join("%d Hz %+.1f" % (f, g) for f, g in r["tuned"]["eq"]) or "bez zmian", r["tuned"]["deesser"])
        self.tuned = r["tuned"]
        return out

    def master(self, src, out):
        """MASTER, potem -14 LUFS z limiterem. src: dowolny plik z dźwiękiem, out: WAV 24-bit."""
        a, b = out + ".in.wav", out + ".master.wav"
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_f32le", a])
        self.ask(op="master", out=b, **{"in": a})
        level, got = loudness(b), None
        gain = TARGET - level[0] if level else 0.0
        for _ in range(5):   # limiter zjada część wzmocnienia
            run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", b, "-af", LIMIT % gain, "-c:a", "pcm_s24le", out])
            got = loudness(out)
            if got is None or abs(got[0] - TARGET) < 0.06:
                break
            gain += TARGET - got[0]
        os.remove(a)
        os.remove(b)
        return got

    def master_video(self, path, codec):
        """To samo na gotowym pliku wideo, obraz kopiowany bez zmian. Zwraca LUFS."""
        wav, tmp = path + ".mix.wav", path + ".mix" + os.path.splitext(path)[1]
        got = self.master(path, wav)
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", *codec,
             "-movflags", "+faststart", tmp])
        os.remove(wav)
        os.replace(tmp, path)
        return got[0] if got else None


def clean_value(v):
    if v in ("auto", None):
        return v
    if v == "off":
        return None
    try:
        return float(v)
    except ValueError:
        raise argparse.ArgumentTypeError("auto, off albo dB, np. -18")


# --- zapis chainu z Resolve -----------------------------------------------------------------------------------------

MODEL = "FLStudioModelBA".encode("utf-16-be")


def mixers(path):
    """(nazwa timeline'u, stan miksera Fairlight) z presetu .dat albo eksportu .drt / .drp"""
    if not zipfile.is_zipfile(path):
        with open(path, "rb") as f:
            blobs = [(os.path.basename(path), f.read())]
    else:
        blobs = []
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                t = z.read(n).decode("utf-8", "replace") if n.endswith(".xml") else ""
                for m in re.finditer(r"<FieldsBlob>([0-9a-f]{500,})</FieldsBlob>", t):
                    names = re.findall(r"<Name>([^<]*)</Name>", t[max(0, m.start() - 6000):m.start()])
                    blobs.append((names[-1] if names else "?", bytes.fromhex(m[1])))
    for name, b in blobs:
        i = 0 if b"EffectPresets" in b else b.find(MODEL)
        while i >= 0:
            if b"EffectPresets" in b:
                yield name, b
                break
            i = b.find(b"\x78\x9c", i)
            if i < 0:
                break
            try:
                d = zlib.decompressobj().decompress(b[i:])
                if b"EffectPresets" in d:
                    yield name, d
                    break
            except zlib.error:
                pass
            i += 2


def track_names(d):
    for m in re.finditer(rb"\xbc\0\0\0(..\0\0)", d, re.S):
        n, o, out = struct.unpack("<I", m[1])[0], m.end(), []
        if not 0 < n < 200:
            continue
        try:
            for _ in range(n):
                k = struct.unpack_from("<I", d, o)[0]
                if k > 200:
                    raise ValueError
                out.append(d[o + 4:o + 4 + k].decode("utf-8"))
                o += 4 + k
        except (ValueError, struct.error):   # UnicodeDecodeError to też ValueError
            continue
        if any(out):
            return out
    return []


def plugins(d):
    """Wtyczki miksera: klucz = slot << 24 | kanał << 8 | typ (0 ścieżka, 7 szyna)."""
    m = re.compile(rb"(?:vst3|vst2|au|bmd):").search(d, d.find(b"EffectPresets"))
    if not m:
        return
    p = m.start() - 12
    for _ in range(struct.unpack_from("<I", d, p - 4)[0]):
        key, size = struct.unpack_from("<II", d, p)
        names = re.findall(rb"[ -~]{3,}", d[p + 268:p + 424])
        yield {"slot": key >> 24, "channel": (key >> 8) & 0xffff, "type": key & 255, "name": names[-1].decode() if names else "?",
               "id": d[p + 12:p + 268].split(b"\0")[0].decode("latin1"), "state": d[p + 424:p + 424 + size]}
        p += 424 + size


def save_chain(path, name, timeline):
    found = {n: d for n, d in mixers(path) if timeline in (None, n)}
    if len(found) != 1:
        raise SystemExit("Podaj --timeline: %s" % ", ".join(sorted(found)) if found else "Nie ma tu miksera Fairlight z wtyczkami")
    d = next(iter(found.values()))
    tracks, plugs = track_names(d), sorted(plugins(d), key=lambda p: p["slot"])

    def pick(track):
        if track not in tracks:
            raise SystemExit("Nie ma ścieżki %s. Są: %s" % (track, ", ".join(dict.fromkeys(tracks))))
        return [p for p in plugs if p["type"] == 0 and p["channel"] == tracks.index(track)]
    parts = {"voice": pick("VOC 1"), "bus": [p for p in plugs if p["type"] == 7], "master": pick("MASTER")}
    if len({p["channel"] for p in parts["bus"]}) > 1:
        raise SystemExit("W mikserze jest więcej niż jedna szyna z wtyczkami, a vsp mix obsługuje jedną")
    old = vsplib.load_json(os.path.join(CHAINS, name + ".json"), {})
    out = {"name": name, "source": os.path.basename(path), "saved": datetime.date.today().isoformat()}
    for k, v in parts.items():
        out[k] = [{"name": p["name"], "id": p["id"], "state": base64.b64encode(p["state"]).decode()} for p in v]
        print("%s: %s" % (k, ", ".join(p["name"] for p in v) or "bez wtyczek"))
    if old.get("tone"):
        out["tone"] = old["tone"]
        print("wzorzec barwy zostaje z %s; po większej zmianie presetu zrób nowy: vsp mix tone" % old["tone"]["saved"])
    os.makedirs(CHAINS, exist_ok=True)
    vsplib.save_json(os.path.join(CHAINS, name + ".json"), out)
    print("zapisany audio/chains/%s.json" % name)


# --- polecenia ------------------------------------------------------------------------------------------------------

def setup():
    if not os.path.exists(PY):
        run([sys.executable, "-m", "venv", VENV])
    run([PY, "-m", "pip", "install", "--quiet", *PACKAGES])
    print("gotowe: %s" % VENV)


def save_tone(a):
    path = chain_path(a.chain)
    with Mixer(a.chain) as mx:
        r = mx.ask(op="tone", **{"in": [os.path.abspath(f) for f in a.files]})
    data = vsplib.load_json(path)
    data["tone"] = {"saved": datetime.date.today().isoformat(), "voices": len(a.files), **r}
    vsplib.save_json(path, data)
    print("wzorzec barwy z %d głosów zapisany w audio/chains/%s.json" % (len(a.files), a.chain))


def mix_files(a):
    import vsp_render   # głośności muzyki i SFX jak w vsp render
    for f in [a.voice] + ([a.music] if a.music else []) + a.sfx:
        if not os.path.exists(f):
            raise SystemExit("Brak pliku %s" % f)
    with tempfile.TemporaryDirectory(prefix="vsp-mix-") as tmp, Mixer(a.chain, a.clean, a.channel, a.tune) as mx:
        voice, mixed = os.path.join(tmp, "voice.wav"), os.path.join(tmp, "mix.wav")
        print("  " + mx.voice(a.voice, voice), flush=True)
        speech = vsp_render.lufs(voice)
        cmd, chain, labels = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", voice], [], ["[0:a]"]
        for n, (kind, f) in enumerate([("music", a.music)] * bool(a.music) + [("sfx", f) for f in a.sfx], 1):
            cmd += ["-i", f]
            chain.append("[%d:a]aresample=48000,aformat=channel_layouts=stereo,volume=%.2fdB[s%d]" % (n, vsp_render.mix_gain({"kind": kind}, f, speech), n))
            labels.append("[s%d]" % n)
        chain.append("%samix=inputs=%d:duration=first:normalize=0[a]" % ("".join(labels), len(labels)))
        run(cmd + ["-filter_complex", ";".join(chain), "-map", "[a]", "-c:a", "pcm_f32le", mixed])
        got = mx.master(mixed, a.out)
    print("%s: %s" % (a.out, "%.1f LUFS, true peak %.1f dB" % got if got else "cisza"))


def job_default(job, on=True):
    """Standard joba bez Resolve."""
    path = os.path.join(job["_dir"], "layers", "extra.json")
    extra = vsplib.load_json(path, {})
    if on == ("mix" in extra):
        return
    if on and not os.path.exists(os.path.join(CHAINS, "default.json")):
        print("dźwięk: vsp render robi miks i master -14 LUFS bez wtyczek (własny chain: audio/README.md)")
        return
    if on:
        extra["mix"] = {"chain": "default", "clean": "auto", "channel": "mix", "tune": True}
    else:
        del extra["mix"]
    vsplib.save_json(path, extra)
    print("dźwięk: %s" % ("vsp render miksuje na wtyczkach użytkownika (vsp mix). Głos przeszedł już przez preset w Resolve: vsp mix job %s off" % job["name"]
                          if on else "miks w Resolve, vsp mix wyłączony"))


def set_job(a):
    job = vsplib.load_job(a.job)
    path = os.path.join(job["_dir"], "layers", "extra.json")
    extra = vsplib.load_json(path, {})
    if a.state == "on":
        chain_path(a.chain)
        extra["mix"] = {"chain": a.chain, "clean": a.clean, "channel": a.channel, "tune": a.tune}
    else:
        extra.pop("mix", None)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    vsplib.save_json(path, extra)
    print("%s: miks na chainie %s" % (job["name"], a.chain) if a.state == "on" else "%s: miks bez wtyczek" % job["name"])


def main():
    ap = argparse.ArgumentParser(prog="vsp mix", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    opts = argparse.ArgumentParser(add_help=False)
    opts.add_argument("--chain", default="default")
    opts.add_argument("--clean", type=clean_value, default="auto", help="auto, off albo dB, np. --clean=-30")
    opts.add_argument("--channel", choices=["mix", "left", "right"], default="mix")
    opts.add_argument("--tune", action=argparse.BooleanOptionalAction, default=True, help="dopasowanie ustawień chainu do głosu")
    sub.add_parser("setup")
    p = sub.add_parser("tone")
    p.add_argument("files", nargs="+")
    p.add_argument("--chain", default="default")
    p = sub.add_parser("file", parents=[opts])
    p.add_argument("voice")
    p.add_argument("out")
    p.add_argument("--music")
    p.add_argument("--sfx", nargs="*", default=[])
    p = sub.add_parser("job", parents=[opts])
    p.add_argument("job")
    p.add_argument("state", choices=["on", "off"])
    p = sub.add_parser("chain")
    p.add_argument("path")
    p.add_argument("name")
    p.add_argument("--timeline")
    a = ap.parse_args()
    if a.cmd == "setup":
        setup()
    elif a.cmd == "chain":
        save_chain(a.path, a.name, a.timeline)
    elif a.cmd == "tone":
        save_tone(a)
    elif a.cmd == "job":
        set_job(a)
    else:
        mix_files(a)


if __name__ == "__main__":
    main()
