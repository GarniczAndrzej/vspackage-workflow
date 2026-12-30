"""Host VST3 dla `vsp mix`, uruchamiany w ~/.vsp/mix-venv (Pedalboard, numpy) przez scripts/vsp_mix.py.

Czyta polecenia JSON ze stdin, po jednym w linii, i odpowiada JSON-em w linii:
  {"op": "voice", "in", "out", "gain", "clean": "auto" | null | dB, "channel": "mix" | "left" | "right", "context", "tune"}
      context: szerszy fragment źródła; tło mierzymy na nim, gdy w samym głosie nie ma przerw
      mono -> RX 12 Dialogue Isolate -> VOC 1 -> szyna Vocals -> -3 dB na kanał (pan law Resolve) -> stereo
  {"op": "tone", "in": [pliki]}    wzorzec barwy: mediana głosów, które przeszły już przez chain
  {"op": "master", "in", "out"}   stereo -> MASTER
Wtyczki ładują się raz na proces, przy pierwszym użyciu. Pliki: WAV 48 kHz.
"""
import base64
import json
import os
import struct
import sys

import numpy as np
from pedalboard import load_plugin
from pedalboard.io import AudioFile

import mix_tone

SR = 48000
VST3 = "/Library/Audio/Plug-Ins/VST3/"
WAVES = "WaveShell1-VST3 16.0"
PROQ4 = "ED57BD725C60467EA64DD2F400758B6F"
FABFILTER = ("Pro-Q 4", "Pro-C 3", "Pro-G", "Pro-L 2", "Pro-DS", "Pro-MB")
RX_SENSITIVITY = 5.0
CLEAN, CLEAN_LOUD, LOUD_NOISE = -18.0, -30.0, 25.0   # dB; tło bliżej mowy niż LOUD_NOISE -> CLEAN_LOUD
PAN_LAW = 10 ** (-3 / 20)
PROBE = 45   # s głosu, na których dobieramy ustawienia (--tune)
LEAD, TAIL = 2 * SR, SR // 2   # rozbieg z odwróconego początku: kompresory i RX startują ustalone


def vstpreset(plugin_id, data):
    """Stan zapisany przez Resolve -> plik .vstpreset."""
    if plugin_id.startswith("vst3:"):
        zero, a, b = struct.unpack_from("<III", data)
        if zero != 0 or 12 + a + b > len(data):
            raise ValueError("nieznany układ stanu VST3")
        cid, comp, cont = plugin_id[5:], data[12:12 + a], data[12 + a:12 + a + b]
    elif data[:4] == b"FFBS" and "Pro-Q 4" in plugin_id:   # Pro-Q 4 zapisany jako VST2: ten sam stan, inne opakowanie
        i = data.index(b"FQ4p")
        cid = PROQ4
        comp = data[:i] + b"FFpr" + struct.pack("<II", 1, 0)
        cont = data[i:] + b"FFed" + struct.pack("<If", 0, 1.0)
    else:
        raise ValueError("format %s nieobsługiwany" % plugin_id)
    chunks = [(b"Comp", 48, comp)] + ([(b"Cont", 48 + len(comp), cont)] if cont else [])
    table = b"List" + struct.pack("<I", len(chunks)) + b"".join(k + struct.pack("<qq", o, len(c)) for k, o, c in chunks)
    return b"VST3" + struct.pack("<I", 1) + cid.encode() + struct.pack("<q", 48 + len(comp) + len(cont)) + comp + cont + table


def open_plugin(name):
    short = name.replace("FabFilter ", "")
    if short in FABFILTER:
        return load_plugin(VST3 + "FabFilter %s.vst3" % short, initialization_timeout=60)
    if name.startswith("RX "):
        return load_plugin(VST3 + name + ".vst3", initialization_timeout=60)
    return load_plugin(VST3 + WAVES + ".vst3", plugin_name=name, initialization_timeout=60)


def load(items):
    out = []
    for p in items:
        try:
            plug = open_plugin(p["name"])
            plug.preset_data = vstpreset(p["id"], base64.b64decode(p["state"]))
        except Exception as e:
            raise RuntimeError("%s: %s" % (p["name"], e))
        out.append(plug)
    return out


def play(plugins, x):
    n = x.shape[1]
    for p in plugins:
        y = p(x, SR, buffer_size=1024, reset=True)[:, :n]
        x = np.pad(y, ((0, 0), (0, n - y.shape[1]))).astype(np.float32)
    return x


def with_lead(plugins, x):
    lead = x[:, 1:LEAD + 1][:, ::-1]
    y = play(plugins, np.concatenate([lead, x, np.zeros((x.shape[0], TAIL), np.float32)], 1))
    return y[:, lead.shape[1]:lead.shape[1] + x.shape[1]]


def read(path):
    with AudioFile(path) as f:
        if f.samplerate != SR:
            raise ValueError("%s: %s Hz zamiast 48000" % (path, f.samplerate))
        return f.read(f.frames).astype(np.float32)


def write(path, x):
    with AudioFile(path, "w", SR, x.shape[0], bit_depth=32) as f:
        f.write(x)


def to_mono(x, channel):
    """(mono, ile dB głos traci przez sumę kanałów; dużo = kanały w przeciwnej fazie)"""
    if x.shape[0] == 1:
        return x[:1], 0.0
    if channel in ("left", "right"):
        return x[int(channel == "right")][None], 0.0
    m = x[:2].mean(0, keepdims=True)
    return m, float(10 * np.log10(((x[:2] ** 2).mean(1).max() + 1e-14) / ((m ** 2).mean() + 1e-14)))


def noise_gap(x):
    """O ile dB stałe tło w przerwach jest ciszej niż mowa; None, gdy przerw jest za mało, żeby zmierzyć.
    Cyfrowa cisza (plansza końcowa, czarne przerwy) się nie liczy."""
    n = SR // 50
    f = x[:len(x) // n * n].reshape(-1, n).astype(float)
    level = 10 * np.log10((f ** 2).mean(1) + 1e-14)
    if not (level > -100).any():
        return None
    top = np.percentile(level[level > -100], 95)
    edge = np.diff(np.r_[0, ((level < top - 17) & (level > -100)).astype(int), 0])
    quiet = [np.arange(a + 3, b - 3) for a, b in zip(np.where(edge == 1)[0], np.where(edge == -1)[0]) if b - a >= 12]
    quiet = np.concatenate(quiet) if quiet else np.array([], int)
    if len(quiet) < 15:
        return None
    steady = quiet[level[quiet] < np.percentile(level[quiet], 25) + 4]
    db = lambda i: 10 * np.log10((10 ** (level[i] / 10)).mean())
    return float(db(np.where(level > top - 15)[0]) - db(steady))


class Host:
    def __init__(self, chain):
        self.chain, self.rx, self.parts = chain, None, {}

    def part(self, name):
        if name not in self.parts:
            self.parts[name] = load(self.chain[name])
        return self.parts[name]

    def clean(self, x, db):
        if self.rx is None:
            self.rx = open_plugin("RX 12 Dialogue Isolate")
        for key, want in (("noise_gain_db", db), ("sensitivity", RX_SENSITIVITY)):
            values = [v for v in self.rx.parameters[key].valid_values if str(v) != "-Inf"]   # parametr jest listą tekstów
            setattr(self.rx, key, min(values, key=lambda v: abs(float(str(v).replace(",", ".")) - want)))
        return with_lead([self.rx], x)

    def voice(self, q):
        x, lost = to_mono(read(q["in"]), q.get("channel") or "mix")
        x = x * np.float32(10 ** (q["gain"] / 20))
        gap, db = noise_gap(x[0]), q.get("clean")
        if gap is None and q.get("context"):
            gap = noise_gap(to_mono(read(q["context"]), q.get("channel") or "mix")[0][0])
        if db == "auto":
            db = mix_tone.clean_db(gap) if q.get("tune") else CLEAN_LOUD if gap is not None and gap < LOUD_NOISE else CLEAN
        if db is not None:
            x = self.clean(x, float(db))
        y = with_lead(self.part("voice") + self.part("bus"), x)
        tuned = None
        if q.get("tune"):
            y, tuned = self.tune(x, y)
        write(q["out"], np.repeat(y * np.float32(PAN_LAW), 2, 0))
        return {"clean": db, "noise_gap": gap, "mono_loss": lost, "tuned": tuned}

    def tune(self, x, y):
        """Chain jeszcze raz, z ustawieniami dobranymi do tego głosu; potem preset wraca. (dźwięk, co się zmieniło)"""
        target = self.chain.get("tone")
        if not target:
            raise ValueError("chain nie ma wzorca barwy: vsp mix tone PLIKI...")
        probe = x[:, :PROBE * SR]
        source, before = mix_tone.measure(probe[0]), mix_tone.measure(y[0, :PROBE * SR])
        if not source or not before:
            return y, None
        plugs = self.part("voice") + self.part("bus")
        q4 = next(i for i, p in enumerate(self.chain["voice"]) if "Pro-Q 4" in p["name"])
        ds = next((i for i, p in enumerate(self.chain["bus"]) if p["name"] == "Pro-DS"), None)
        want, limit = mix_tone.wanted(before, target, source["snr"])
        gains, excess, now = mix_tone.fit(want, limit), 0.0, before
        try:
            self.edit("voice", q4, lambda s: mix_tone.proq_state(s, gains))
            for _ in range(2):   # kompresory i dynamiczne pasma za EQ oddają część korekty: dokładamy tyle, ile zabrakło
                now = mix_tone.measure(with_lead(plugs, probe)[0])
                gains = mix_tone.fit(want - (np.array(now["bands"]) - before["bands"]), limit, gains)
                self.edit("voice", q4, lambda s: mix_tone.proq_state(s, gains))
            if ds is not None and abs(now["sib"] - target["sib"]) >= 1:   # "s", które zostały ponad wzorzec albo pod nim po EQ
                excess = now["sib"] - target["sib"]
                self.edit("bus", ds, lambda s: mix_tone.prods_state(s, excess)[0])
            y = with_lead(plugs, x)
        finally:
            self.edit("voice", q4, lambda s: s)
            if ds is not None:
                self.edit("bus", ds, lambda s: s)
        return y, {"eq": [[f, g] for (f, _), g in zip(mix_tone.NODES, gains) if g], "deesser": float(-np.clip(excess, -mix_tone.DS_LIMIT, mix_tone.DS_LIMIT)),
                   "want": want.tolist(), "before": before, "after": mix_tone.measure(y[0, :PROBE * SR]), "snr": source["snr"]}

    def edit(self, part, i, change):
        """Stan jednej wtyczki: ten z presetu po zmianie change."""
        p = self.chain[part][i]
        self.part(part)[i].preset_data = vstpreset(p["id"], change(base64.b64decode(p["state"])))

    def tone(self, q):
        all_ = [mix_tone.measure(to_mono(read(f), "mix")[0][0]) for f in q["in"]]
        return {"bands": np.round(np.median([m["bands"] for m in all_], 0), 2).tolist(), "sib": round(float(np.median([m["sib"] for m in all_])), 2)}

    def master(self, q):
        x = read(q["in"])
        write(q["out"], with_lead(self.part("master"), np.repeat(x, 2, 0) if x.shape[0] == 1 else x[:2]))
        return {}


def main():
    answers = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)   # wtyczki piszą na stdout; odpowiedzi idą osobnym deskryptorem
    with open(sys.argv[1], encoding="utf-8") as f:
        host = Host(json.load(f))
    for line in sys.stdin:
        q = json.loads(line)
        try:
            r = {"voice": host.voice, "tone": host.tone, "master": host.master}[q["op"]](q)
        except Exception as e:
            r = {"error": str(e) or repr(e)}
        answers.write(json.dumps(r) + "\n")
        answers.flush()


if __name__ == "__main__":
    main()
