"""Transkrypcja miksu z podpisaną osobą (najgłośniejszy mikrofon; bez mikrofonów: jedyna osoba nagrania) -> work/transcript_<REC>.txt; z tego wybierasz rolki.
Wiersz: osoba, id słów, sekundy miksu od-do, tekst.   vsp reels JOB speakers [REC]"""
import argparse, json, re, statistics
import ep as E

ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("job"); ap.add_argument("rec", nargs="?"); a = ap.parse_args()
ep = E.Ep(a.job)
words = json.load(open(ep.dir + "/transcribe/words.json"))
for rec in [a.rec] if a.rec else list(ep.cfg["recordings"]):
    R = ep.rec(rec); n = len(R["mics"]); env = ep.load("sync/iso_env_%s.json" % rec)["db"] if n else None

    def spk(x, y):
        if not n:
            return list(R["cams"])[0] if len(R["cams"]) == 1 else "?"
        rows = env[int(x * 10):max(int(x * 10) + 1, int(y * 10))] or env[-1:]
        m = [statistics.mean(r[c] for r in rows) for c in range(n)]
        return R["mics"][max(range(n), key=lambda c: m[c])]
    out, cur = [], None
    for w in (w for w in words if w["src"] == (R.get("words") or R["mix"])):
        s = spk(w["start"], w["end"])
        if cur and cur["s"] == s and w["start"] - cur["b"] < 1.5 and not re.search(r"[.?!]$", cur["t"][-1]):
            cur["t"].append(w["text"]); cur["b"] = w["end"]; cur["z"] = w["id"]
        else:
            cur = {"s": s, "a": w["start"], "b": w["end"], "f": w["id"], "z": w["id"], "t": [w["text"]]}; out.append(cur)
    lines = []
    for c in out:   # kolejne zdania tej samej osoby w jednym wierszu
        p = lines[-1] if lines else None
        if p and p["s"] == c["s"] and c["a"] - p["b"] < 1.5 and len(p["t"]) < 60:
            p["t"] += c["t"]; p["b"] = c["b"]; p["z"] = c["z"]
        else:
            lines.append(c)
    with open(ep.w("transcript_%s.txt" % rec), "w") as f:
        for c in lines:
            f.write("%s #%s-%s [%.1f-%.1f] %s\n" % (c["s"], c["f"], c["z"], c["a"], c["b"], " ".join(c["t"])))
    print(ep.w("transcript_%s.txt" % rec), len(lines))
