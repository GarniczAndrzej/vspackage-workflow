"""Kontrola cięć przed renderem (OG22): przerwy i "yyy" schowane w środku kawałków.
Szuka miejsc bez liter CTC (od 0,7 s) i ciszy w miksie (od 0,26 s poniżej -50 dB). Przy każdym mówi, czy słychać głos
("głos 0,42 s": zwykle przeciągnięte "yyy", ale też samogłoska albo szmer, więc posłuchaj) i drukuje zakres do trims.
Przy decyzji "keep" (OG1) pauzy zostają, więc lista jest tylko do wiadomości.
  vsp reels JOB gaps [REC]"""
import argparse
import numpy as np
import ep as E

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("rec", nargs="?"); a_ = ap.parse_args(); ep = E.Ep(a_.job)


def voiced(x, sr):
    """sekundy dźwięcznego głosu (autokorelacja 70-300 Hz, okna 80 ms)"""
    n, k = int(.08 * sr), 0
    for i in range(0, len(x) - n, n):
        s = x[i:i + n]; e = 20 * np.log10(np.sqrt((s ** 2).mean()) + 1e-9); s = s - s.mean()
        ac = np.correlate(s, s, "full")[n - 1:]; lo, hi = int(sr / 300), int(sr / 70)
        k += ac[lo:hi].max() / (ac[0] + 1e-12) > .6 and e > -45
    return k * .08


for rec in ep.recs(a_.rec):
    C, mix, found = ep.load("ctc_%s.json" % rec), E.Mix(ep.mix(rec)), 0
    for r in ep.load("pieces_%s.json" % rec):
        t = 0
        for a, b, who in r["pieces"]:
            hits = []
            T = [a] + [c[0] for c in C if a <= c[0] <= b and c[1] != "|"] + [b]
            hits += [("bez liter", p, q) for p, q in zip(T, T[1:]) if q - p > .7]
            x = mix.mono(a, b); h = int(.02 * mix.sr)
            q = np.array([20 * np.log10(np.sqrt((x[i:i + h] ** 2).mean()) + 1e-9) for i in range(0, len(x) - h, h)]) < -50; i = 0
            while i < len(q):
                if q[i]:
                    j = i
                    while j < len(q) and (q[j] or q[j:j + 3].any()):
                        j += 1
                    if (j - i) * .02 >= .26:
                        hits.append(("cisza", a + i * .02, a + j * .02))
                    i = j
                i += 1
            for kind, p, q_ in hits:
                found += 1
                print("%s rolka %.1f s  %s  [%.2f, %.2f]  %.2f s  głos %.2f s  %s" % (r["id"], t + p - a, kind, p, q_, q_ - p, voiced(mix.mono(p, q_), mix.sr), who))
            t += b - a
    print(rec, "miejsc do sprawdzenia:", found)
