"""Szkic dźwięku rolek z pieces_<REC>.json (bez obrazu) -> work/draft/<rolka>.wav, 16 kHz mono: do odsłuchu, kroków hear i align.
  vsp reels JOB draft [--only r01,r02]"""
import argparse, os, wave
import numpy as np
import ep as E

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("--only"); a = ap.parse_args(); ep = E.Ep(a.job); os.makedirs(ep.w("draft"), exist_ok=True)
for rec in ep.recs():
    mix = E.Mix(ep.mix(rec))
    for r in ep.load("pieces_%s.json" % rec):
        if a.only and r["id"] not in E.ids(a.only):
            continue
        o = []
        for x0, x1, _ in r["pieces"]:
            x = mix.mono(x0, x1); k = int(.004 * mix.sr); x[:k] *= np.linspace(0, 1, k); x[-k:] *= np.linspace(1, 0, k); o.append(x)
        x = np.concatenate(o); m = mix.sr // 16000; x = x[:len(x) // m * m].reshape(-1, m).mean(1); x = x / np.abs(x).max() * .8
        v = wave.open(ep.w("draft", r["id"] + ".wav"), "wb"); v.setnchannels(1); v.setsampwidth(2); v.setframerate(16000)
        v.writeframes((x * 32767).astype("<i2").tobytes()); v.close(); print(r["id"], "%.1f s" % (len(x) / 16000))
