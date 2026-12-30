"""Litery wprost z dźwięku (CTC, bez modelu języka), co 20 ms: widać też "yyy", urwane słowa i ciszę, którą transkrypcja chowa.
Czyta miks 3 s przed i po każdym kawałku z reels.json -> work/ctc_<REC>.json [[sekunda, litera]], "|" = granica słowa.
  vsp reels JOB letters [REC]                 policz
  vsp reels JOB letters REC --show 87.3-92.1  pokaż litery z czasem przerw"""
import argparse, json, subprocess
import ep as E

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("rec", nargs="?"); ap.add_argument("--show", nargs="+"); a = ap.parse_args()
ep = E.Ep(a.job)
if a.show:
    C = ep.load("ctc_%s.json" % a.rec)
    for z in a.show:
        x, y = map(float, z.split("-")); o, p = "", 0
        for t, c in C:
            if x <= t <= y:
                o += ("<%.2f>" % t if t - p > .13 else "") + (" " if c == "|" else c); p = t
        print(z, ":", o)
    raise SystemExit
import numpy as np, torch, whisperx  # noqa: E402
model, meta = whisperx.load_align_model(ep.lang, "cpu"); inv = {v: k for k, v in meta["dictionary"].items()}
for rec in ep.recs(a.rec):
    M = []
    for x, y in sorted((max(0, r[1] - 3), r[2] + 3) for q in ep.reels(rec) for r in q["runs"]):
        if M and x <= M[-1][1]:
            M[-1][1] = max(M[-1][1], y)
        else:
            M.append([x, y])
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", ep.mix(rec), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True, check=True).stdout
    au = np.frombuffer(raw, np.float32); ch = []
    for x, y in M:
        t = x
        while t < y:
            e = min(y, t + 20); o = max(0, t - 1); s = au[int(o * 16000):int((e + 1) * 16000)]
            g = (s - s.mean()) / (s.std() + 1e-7)
            with torch.inference_mode():
                em = model(torch.from_numpy(g.copy())[None]).logits[0] if meta["type"] == "huggingface" else model(torch.from_numpy(s.copy())[None])[0][0]
            k_ = em.softmax(-1).argmax(-1).tolist(); dt = len(s) / 16000 / len(k_); prev = None
            for i, k in enumerate(k_):
                T = o + i * dt
                if t <= T < e and k != prev and inv.get(k) not in ("<pad>", "[PAD]", "<s>", "</s>", None):
                    ch.append((round(T, 3), inv[k]))
                prev = k
            t = e
    print(ep.save("ctc_%s.json" % rec, ch, None), len(ch), "liter,", round(sum(y - x for x, y in M)), "s", flush=True)
