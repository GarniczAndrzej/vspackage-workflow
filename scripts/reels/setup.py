"""Krok 1: materiał -> miks, mikrofony, synchro kamer i szkic work/recordings.json.

  vsp reels JOB setup --source NAZWA [--source ID=NAZWA]        źródło joba: jeden plik z obrazem i dźwiękiem
  vsp reels JOB setup "<folder>" --rec ID=PODFOLDER:NAZWA ...   kilka kamer i osobny rejestrator (MixPre)

--source: plik jest i obrazem, i dźwiękiem (przesunięcie 0), słowa bierze z jego transkrypcji. Źródło z kamerkami StreamYard
(vsp job source JOB --speakers) dostaje od razu osoby, ich kamerki i poziomy ich mikrofonów.
--rec ID=PODFOLDER:NAZWA PLIKU (podfolder z kamerami i WAV-ami MixPre jednego nagrania). Dla każdego nagrania:
  - "<media_dir>/Audio/<ID> mix.wav": MixL/R wszystkich WAV-ów po kolei, 24 bit (źródło transkrypcji i dźwięk rolek),
  - work/sync/iso_env_<ID>.json: poziom mikrofonów Ch1.. co 0,1 s (kto mówi),
  - przesunięcie każdej kamery względem miksu z korelacji dźwięku: czas kamery = czas miksu + off.
Kolejne WAV-y MixPre traktuje jak jedno ciągłe nagranie; "rozrzut" przy kamerze mówi, czy to prawda.
Potem uzupełniasz w recordings.json: mics (osoba na kanał), cams (osoba -> plik), red (czyje kwestie idą kolorem "alert").
Istniejących plików i ustawień nie nadpisuje (--force liczy od nowa)."""
import argparse, glob, json, os, re, subprocess, wave
import numpy as np
import ep as E
from ep import vsplib
import vsp_check  # noqa: E402


def probe(f):
    o = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", f],
                                  capture_output=True, text=True, check=True).stdout)
    v = next((s for s in o["streams"] if s["codec_type"] == "video"), None)
    au = next((s for s in o["streams"] if s["codec_type"] == "audio"), None)
    tags = " ".join(str(x) for x in (o["format"].get("tags") or {}).values())
    turn = v and any(abs(int(d.get("rotation", 0))) % 180 == 90 for d in v.get("side_data_list", []))   # ffmpeg obraca sam (iPhone)
    return {"dur": float(o["format"]["duration"]), "size": ([v["height"], v["width"]] if turn else [v["width"], v["height"]]) if v else None, "fps": v["r_frame_rate"] if v else None,
            "channels": au["channels"] if au else 0, "tracks": re.findall(r"sTRK\d+=(\S+)", tags)}


def ff(*a):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)


def envelope(path, rate=200):
    w = wave.open(path); sr = w.getframerate()
    x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    hop = sr // rate; n = len(x) // hop
    e = np.log1p(np.abs(x[:n * hop]).reshape(n, hop).mean(1))
    return e - np.convolve(e, np.ones(rate) / rate, mode="same")


def offset(a, b, r=200):
    """t_a = t_b + off; drugi wynik: szczyt korelacji do drugiego najwyższego (poniżej ok. 1,5 nie ufaj)"""
    n = 1
    while n < len(a) + len(b):
        n *= 2
    c = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    k = int(np.argmax(c)); i = np.arange(n)
    return (k if k < n // 2 else k - n) / r, float(c[k] / np.max(np.abs(c[(i < k - r) | (i > k + r)])))


def levels(path, hz=10):
    """dB co 0,1 s z WAV-a 8 kHz mono"""
    w = wave.open(path); x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32); hop = w.getframerate() // hz; n = len(x) // hop
    return 20 * np.log10((np.sqrt((x[:n * hop].reshape(n, hop) ** 2).mean(1)) + 1) / 32768)


def from_source(ep, cfg, spec, force):
    """Źródło joba jako nagranie: miks z jego dźwięku, kamera = ten sam plik albo kamerki uczestników."""
    rid, _, name = spec.rpartition("="); src = vsplib.source_of(ep.job, name)
    if not src.get("path"):
        raise SystemExit("Źródło %s nie ma pliku (multicam): najpierw wyrenderuj je z Resolve (resolve/audio.py, video=True)" % name)
    path, rid = src["path"], rid or vsplib.slugify(os.path.splitext(src["name"])[0]); p = probe(path)
    if not p["channels"] or not p["size"]:
        raise SystemExit("%s: potrzebny plik z obrazem i dźwiękiem" % name)
    mix = ep.m("Audio", "%s mix.wav" % rid)
    if force or not os.path.exists(mix):   # first_pts=0: dźwięk pliku, który startuje później niż obraz, zostaje na swoim miejscu
        ff("-i", path, "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ar", "48000", "-ac", str(min(2, p["channels"])), "-c:a", "pcm_s24le", mix)
    if rid in cfg["recordings"] and not force:
        print(rid, "już jest"); return
    R = cfg["recordings"][rid] = {"label": rid, "mix": os.path.basename(mix), "words": src["name"], "mics": [], "red": None, "cams": {}, "files": []}
    cams, env = src.get("speakers") or [], []
    if cams:
        for k, c in enumerate(cams):   # czas kamerki = czas nagrania - offset (scripts/speakers.py)
            q, o = probe(c["path"]), ep.w("sync", "%s_cam%d.wav" % (rid, k)); who = vsplib.slugify(c["name"])
            R["files"].append({"file": c["path"], "off": round(-c["offset"], 3), "size": q["size"], "fps": q["fps"]})
            R["cams"][who] = {"file": c["path"]}; R["mics"].append(who)
            if q["channels"]:
                ff("-i", c["path"], "-vn", "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", o); L = levels(o)
            else:
                L = np.zeros(0)
            t = np.arange(int(p["dur"] * 10)) - round(c["offset"] * 10); row = np.full(len(t), -99.0); ok = (t >= 0) & (t < len(L)); row[ok] = L[t[ok]]; env.append(row)
        json.dump({"hop": 0.1, "db": np.round(np.stack(env, 1), 1).tolist()}, open(ep.w("sync", "iso_env_%s.json" % rid), "w"))
    else:
        R["files"].append({"file": path, "off": 0.0, "size": p["size"], "fps": p["fps"]}); R["cams"]["osoba"] = {"file": path}
    print("%s: %s, %.0f s, osoby: %s" % (rid, name, p["dur"], ", ".join(R["cams"])))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job"); ap.add_argument("folder", nargs="?"); ap.add_argument("--rec", action="append", default=[]); ap.add_argument("--source", action="append", default=[])
    ap.add_argument("--force", action="store_true"); a = ap.parse_args()
    ep = E.Ep(a.job, need=False); os.makedirs(ep.w("sync"), exist_ok=True)
    if bool(a.rec) == bool(a.source) or (a.rec and not a.folder):
        ap.error("podaj --source NAZWA albo folder i --rec ID=PODFOLDER:NAZWA")
    cfg = ep.cfg or {"folder": os.path.abspath(a.folder) if a.folder else "", "recordings": {}}
    for spec in a.source:
        from_source(ep, cfg, spec, a.force)
    for spec in a.rec:
        rid, rest = spec.split("=", 1); sub, _, label = rest.partition(":")
        base = os.path.join(a.folder, sub)
        files = sorted(f for f in glob.glob(os.path.join(glob.escape(base), "**", "*"), recursive=True) if not os.path.basename(f).startswith("._"))
        wavs = [f for f in files if f.lower().endswith(".wav")]
        vids = [f for f in files if f.lower().endswith((".mp4", ".mov", ".mxf"))]
        if not wavs or not vids:
            raise SystemExit("%s: potrzebne WAV-y MixPre i pliki kamer (jest %d i %d)" % (base, len(wavs), len(vids)))
        P = [probe(f) for f in wavs]; tr = P[0]["tracks"]
        if tr[:2] != ["MixL", "MixR"] or any(p["tracks"] != tr for p in P):
            raise SystemExit("%s: ścieżki WAV inne niż MixL, MixR, Ch1...: %s" % (rid, [p["tracks"] for p in P]))
        iso = [i for i, t in enumerate(tr) if t.startswith("Ch")]
        inp = sum((["-i", f] for f in wavs), []); cat = "".join("[%d]" % i for i in range(len(wavs))) + "concat=n=%d:v=0:a=1," % len(wavs)
        mix = ep.m("Audio", "%s mix.wav" % rid)
        if a.force or not os.path.exists(mix):
            ff(*inp, "-filter_complex", cat + "pan=stereo|c0=c0|c1=c1", "-c:a", "pcm_s24le", mix)
        env = ep.w("sync", "iso_env_%s.json" % rid)
        if a.force or not os.path.exists(env):
            tmp = ep.w("sync", "%s_iso.wav" % rid)
            ff(*inp, "-filter_complex", cat + "pan=%dc|%s" % (len(iso), "|".join("c%d=c%d" % (k, c) for k, c in enumerate(iso))), "-ar", "8000", "-c:a", "pcm_s16le", tmp)
            w = wave.open(tmp); sr, ch = w.getframerate(), w.getnchannels()
            x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, ch).astype(np.float32)
            hop = sr // 10; n = len(x) // hop
            db = 20 * np.log10((np.sqrt((x[:n * hop].reshape(n, hop, ch) ** 2).mean(1)) + 1) / 32768)
            json.dump({"hop": 0.1, "db": np.round(db.astype(float), 1).tolist()}, open(env, "w"))
        drop = vsp_check.mono_drop(mix, [(P[0]["dur"] * k / 10.0, 8.0) for k in range(1, 10)])
        if drop is not None and drop < vsp_check.MONO_DROP:
            print("%s: UWAGA, %s" % (rid, vsp_check.PHASE % vsp_check.pl(-drop)))
        R = cfg["recordings"].setdefault(rid, {"label": label or rid, "mix": "%s mix.wav" % rid, "mics": ["ch%d" % (k + 1) for k in range(len(iso))],
                                               "red": None, "cams": {}, "files": []})
        if R["files"] and not a.force:
            print(rid, "synchro już jest"); continue
        parts, t = [], 0.0
        for k, (f, p) in enumerate(zip(wavs, P)):
            o = ep.w("sync", "%s_mix%d.wav" % (rid, k)); ff("-i", f, "-af", "pan=mono|c0=0.5*c0+0.5*c1", "-ar", "8000", "-c:a", "pcm_s16le", o)
            parts.append((t, envelope(o))); t += p["dur"]
        R["files"] = []
        for k, f in enumerate(vids):
            p = probe(f); o = ep.w("sync", "%s_cam%d.wav" % (rid, k)); ff("-i", f, "-vn", "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", o)
            e = envelope(o); got = []
            for start, m in parts:
                off, peak = offset(e, m); got.append((off - start, peak))
            best = max(got, key=lambda x: x[1]); ok = [x[0] for x in got if x[1] > 1.5]
            R["files"].append({"file": os.path.relpath(f, a.folder), "off": round(best[0], 3), "size": p["size"], "fps": p["fps"]})
            print("%s  %s  off %.3f s, pewność %.1f, rozrzut %.3f s, %s, %.0f s" % (rid, os.path.basename(f), best[0], best[1], max(ok) - min(ok) if ok else 9, p["size"], p["dur"]))
    ep.cfg = cfg
    for rid in cfg["recordings"]:
        ep.rate(rid)   # staje, gdy kamery jednego nagrania mają różne klatki na sekundę
    print(ep.save(ep.cfg_name, cfg))


if __name__ == "__main__":
    main()
