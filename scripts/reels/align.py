"""Czas każdego słowa napisów: "text" z reels.json wyrównany do szkicu dźwięku (krok draft) -> work/align.json.
Znaki w text: słowo{wymowa} pomaga wyrównać (np. SaaS{sas}), ^ kończy napis po słowie, ~ skleja napis z następnym słowem, *słowo* wyróżnia je w napisie.
  vsp reels JOB align [--only r01]"""
import argparse, re
import ep as E

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("--only"); a_ = ap.parse_args(); ep = E.Ep(a_.job)
import os, whisperx  # noqa: E402,E401
m, meta = whisperx.load_align_model(language_code=ep.lang, device="cpu")
o = ep.load("align.json") if a_.only and os.path.exists(ep.w("align.json")) else {}
for r in ep.reels(ids=E.ids(a_.only)):
    if not r.get("text"):
        raise SystemExit("%s nie ma text w reels.json" % r["id"])
    toks = []
    for x in re.findall(r"(?:[^\s{]|\{[^}]*\})+", re.sub(r"(\d+,) (\d+\{)", r"\1_\2", r["text"])):
        g = re.match(r"^([^{]*)(?:\{([^}]*)\})?(.*)$", x); d = g[1] + g[3]; fl = "".join(c for c in "^~*" if c in d)
        toks.append((re.sub(r"[\^~*]", "", d).replace("_", " "), (g[2] or re.sub(r"[^\w]", "", g[1])).split(), fl))
    au = whisperx.load_audio(ep.w("draft", r["id"] + ".wav")); s = " ".join(w for x in toks for w in x[1])
    W = [w for g in whisperx.align([{"start": 0, "end": len(au) / 16000, "text": s}], m, meta, au, "cpu")["segments"] for w in g["words"]]
    if len(W) != sum(len(x[1]) for x in toks):
        raise SystemExit("%s: słowa bez wymowy w tekście (liczby i znaki zapisz jako 2010{dwa tysiące dziesięć})" % r["id"])
    i, L = 0, []
    for d, sp, fl in toks:
        q = [w for w in W[i:i + len(sp)] if "start" in w]; i += len(sp)
        L.append([d, q[0]["start"] if q else None, q[-1]["end"] if q else None, round(sum(w["score"] for w in q) / max(1, len(q)), 2), fl])
    o[r["id"]] = L; print(r["id"], len(L), "słabe:", [(x[0], x[1], x[3]) for x in L if x[1] is None or x[3] < .25][:12], flush=True)
print(ep.save("align.json", o, 0))
