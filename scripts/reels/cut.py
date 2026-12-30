"""Granice cięć z dźwięku (RL10, OG22): litery CTC mówią, gdzie jest mowa, energia miksu, gdzie słowo się zaczyna i wybrzmiewa.
Pauza dłuższa niż --gap między literami wypada, słowo nie traci początku ani końca. Czyta runs z reels.json, potem trims
(zakresy miksu wycinane dokładnie) i edges (ręczna granica kawałka) -> work/pieces_<REC>.json.
Pauzy według decyzji użytkownika z job.json (OG1): "cut" wycina je, "keep" zostawia (wypadają tylko zakresy wskazane w runs i trims).
  vsp reels JOB cut [REC] [-v] [--gap S]      --gap: domyślnie "reels.gap_s" z design systemu (0,28)"""
import argparse
import numpy as np
import ep as EP

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("rec", nargs="?"); ap.add_argument("-v", action="store_true"); ap.add_argument("--gap", type=float)
a_ = ap.parse_args(); ep = EP.Ep(a_.job)
if a_.gap is None:
    a_.gap = ep.look()["reels"]["gap_s"]
KEEP = ep.job.get("pauses") == "keep"
if not ep.job.get("pauses"):
    print("UWAGA: job nie ma decyzji o pauzach, wycinam je. Zapytaj użytkownika (OG1): vsp job set %s pauses cut|keep" % ep.name)


def runs_to_pieces(C, mix, runs, log):
    pcs = []
    for who, a, b, *rest in runs:
        drops = rest[0] if rest else []
        x = mix.mono(a - 1, b + 1); h = mix.sr // 100; n = len(x) // h
        E = 10 * np.log10((x[:n * h].reshape(n, h) ** 2).mean(1) + 1e-10)   # dB co 10 ms
        at = lambda t: E[max(0, min(len(E) - 1, int(round((t - a + 1) * 100))))]
        near = [(t, c) for t, c in C if a - 2 < t < b + 2]
        ch = [(t, c) for t, c in near if a <= t <= b and c != "|" and not any(p <= t <= q for p, q in drops)]
        if not ch:
            raise SystemExit("Brak liter w %s %.2f-%.2f: po zmianie reels.json policz litery jeszcze raz (letters)" % (who, a, b))
        allc = [t for t, c in near if c != "|"]
        L = np.percentile([at(t) for t, _ in ch], 70)

        def tail(t, lim):   # koniec słowa po ostatniej literze
            e = t + 0.10
            while e < min(lim, t + 0.42) and max(at(e), at(e + 0.01), at(e + 0.02)) > L - 17:
                e += 0.01
            return min(e + 0.03, lim)

        def head(t, lim):   # początek słowa przed pierwszą literą
            s = t - 0.06
            while s > max(lim, t - 0.24) and max(at(s), at(s - 0.01), at(s - 0.02)) > L - 21:
                s -= 0.01
            return max(s - 0.03, lim)
        prev = max([t for t in allc if t < ch[0][0]], default=0); nxt = min([t for t in allc if t > ch[-1][0]], default=1e9)
        cur = head(ch[0][0], max(min(prev + 0.08, (prev + ch[0][0]) / 2), a - 0.15)); txt = ch[0][1]
        for (t0, _), (t1, c1) in zip(ch, ch[1:]):
            bet = [t for t in allc if t0 < t < t1]; sp = any(c == "|" and t0 < t < t1 for t, c in near)
            dr = any(p >= t0 - .02 and q <= t1 + .02 for p, q in drops)
            if bet or dr or (sp and not KEEP and t1 - t0 > a_.gap):
                e = tail(t0, max(bet[0] - 0.03, (bet[0] + t0) / 2) if bet else t1 - 0.08)
                s = head(t1, min(bet[-1] + 0.07, (bet[-1] + t1) / 2) if bet else t0 + 0.1)
                if s - e > 0.15 or bet or dr:
                    if s < e:
                        s = e = (s + e) / 2
                    pcs.append([round(cur, 3), round(e, 3), who]); cur = s; txt += " /%.2f-%.2f/ " % (e, s)
            elif sp:
                txt += " "
            txt += c1
        e = tail(ch[-1][0], min(max(nxt - 0.03, (nxt + ch[-1][0]) / 2), b + 0.35)); pcs.append([round(cur, 3), round(e, 3), who])
        log.append("  %s %.2f-%.2f: %s" % (who, cur, e, txt))
    for p, q in zip(pcs, pcs[1:]):   # sąsiednie kawałki nie nakładają się (dźwięk bez powtórzenia)
        if p[0] < q[0] < p[1]:
            p[1] = q[0] = round((p[1] + q[0]) / 2, 3)
    return pcs


def trim(pcs, trims, edges, hit):
    out = []
    for a, b, w in pcs:
        for side, old, new in edges:
            if abs((a if side == "a" else b) - old) < .02:
                a, b = (new, b) if side == "a" else (a, new); hit.add((side, old))
        for u, v in sorted(trims):
            if a < u and v < b:
                out.append([a, u, w]); a = v; hit.add((u, v))
        out.append([a, b, w])
    return out


for rec in ep.recs(a_.rec):
    C, mix, out, hit = ep.load("ctc_%s.json" % rec), EP.Mix(ep.mix(rec)), [], set()
    T = [tuple(x) for x in ep.load("reels.json").get("trims", {}).get(rec, [])]; miss = []
    for r in ep.reels(rec):
        log = []; pcs = trim(runs_to_pieces(C, mix, r["runs"], log), T, r.get("edges", []), hit)
        miss += [(r["id"], *e) for e in r.get("edges", []) if (e[0], e[1]) not in hit]
        out.append({"id": r["id"], "pieces": pcs})
        print("%s %.1f s, %d kawałków, najkrótszy %.2f" % (r["id"], sum(y - x for x, y, _ in pcs), len(pcs), min(y - x for x, y, _ in pcs)))
        if a_.v:
            print("\n".join(log))
    miss += [t for t in T if t not in hit]
    if miss:
        print("UWAGA, nietrafione trims/edges:", miss)
    print(ep.save("pieces_%s.json" % rec, out, None))
