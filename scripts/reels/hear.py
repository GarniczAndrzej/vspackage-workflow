"""Ponowna transkrypcja tego, co naprawdę słychać, i różnice względem tekstu (OG23).
  vsp reels JOB hear draft [--only r01]              szkice z kroku draft kontra "text" z reels.json
  vsp reels JOB hear render --version 5 [--only m01] gotowe rolki z Render kontra napisy z cues.json
--device mps szybciej na Macu. Wynik: work/hear_draft.json | hear_v<N>.json."""
import argparse, difflib, glob, json, os, re
import ep as E

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("what", choices=["draft", "render"]); ap.add_argument("--version", type=int)
ap.add_argument("--only"); ap.add_argument("--device", default="cpu", choices=["cpu", "mps"]); a = ap.parse_args(); ep = E.Ep(a.job, need=False)
norm = lambda s: re.sub(r"[^\w ]", " ", s.lower()).split()
todo, only = [], E.ids(a.only)
if a.what == "draft":
    for r in ep.reels():
        todo.append((r["id"], ep.w("draft", r["id"] + ".wav"), re.sub(r"\{[^}]*\}|[\^~*]", "", r.get("text", "")).replace("_", " ")))
    out = "hear_draft.json"
else:
    if not a.version:
        ap.error("render wymaga --version")
    P = json.load(open(ep.dir + "/cut/cut_plan.json"))["segments"]; cues = json.load(open(ep.dir + "/captions/cues.json"))["cues"]
    for i, s in enumerate(P):
        m = "m%02d" % (i + 1); f = sorted(glob.glob(glob.escape(ep.m("Render", m)) + " v%d *.mov" % a.version), key=os.path.getmtime, reverse=True)   # najnowszy, też "dzwiek-ok"
        cap = " ".join(w["t"] for c in cues if s["rec_in"] / ep.tl - .01 <= c["start"] < s["rec_out"] / ep.tl for l in c["lines"] for w in l)
        todo.append((m, f[0] if f else "", cap))
    out = "hear_v%d.json" % a.version
todo = [x for x in todo if not only or x[0] in only]
gone = [x[0] for x in todo if not os.path.exists(x[1])]
if gone:
    print("Brak pliku:", ", ".join(gone))
import whisperx  # noqa: E402
model = whisperx.load_model("large-v3", a.device, compute_type="int8" if a.device == "cpu" else "float16", language=ep.lang, threads=5)
res = ep.load(out) if os.path.exists(ep.w(out)) else {}
for k, f, cap in todo:
    if k in gone:
        continue
    t = " ".join(s["text"].strip() for s in model.transcribe(whisperx.load_audio(f), batch_size=8, language=ep.lang)["segments"])
    x, y = norm(cap), norm(t)
    d = [(" ".join(x[p:q]), "->", " ".join(y[r:z])) for tag, p, q, r, z in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes() if tag != "equal"]
    res[k] = {"heard": t, "text": cap, "diff": d}; ep.save(out, res); print(k, "|", *["[%s %s %s]" % z for z in d], flush=True)
