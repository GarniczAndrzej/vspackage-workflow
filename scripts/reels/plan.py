"""Rolki z pliku kamery vN -> dane joba vsp: słowa (z align.json, bez ponownej transkrypcji), kandydaci, plan, warstwy, napisy.
  vsp reels JOB plan --version N
  vsp reels JOB plan --version N --merge   poprawka: tylko rolki z tego folderu pracy (VSP_REELS_WORK) zastępują swoje poprzedniki
                                           w planie joba; reszta zostaje taka sama, przesuwa się tylko na timelinie
Kolejno: raw.json plików kamery, vsp job source, transcribe --refix, candidates (stare wypadają), cut picks/plan, plan równy co do
klatki zakresom rolek, readback, layers/extra.json (plansze, podpisy, logo), captions cues i import poprawionych napisów.
Kolejność rolek = kolejność w reels.json (od najlepszej, OG8). Przed zmianą kopiuje pliki joba do work/przed_vN.
Na czas planszy napisy schodzą na "title.captions_y" z design systemu (cap_y w rolce: inna wysokość), a "title.glide" prowadzi je
płynnie z powrotem. Pola rolki: "cap_s" (ile sekund napisy stoją niżej, gdy plansza trwa inaczej niż w design systemie),
"graphics": true (plansza i podpisy tej rolki z vsp graphics: ten krok daje jej tylko logo, do "end_card"). "logo": nazwa pliku logo bez .mov, gdy zaakceptowana rolka ma
zostać przy starym wyglądzie logo. Kwestie osoby "red" z recordings.json idą kolorem "alert" z presetu napisów.
Potem z folderu repo: vsp captions JOB build, vsp captions JOB render."""
import argparse, json, os, shutil, subprocess
import ep as E, boards
from ep import vsplib

def ingest(src, align, lang):
    """(raw.json, meta): czas szkicu -> czas miksu -> czas pliku kamery; meta = [rolka, słowo, znaki, osoba] na słowo"""
    f, words, segs, meta = src["fps"], [], [], []
    for r in src["reels"]:
        cum, t, shots, k, S = [], 0, [], 0, r["shots"]
        for a, b, who in r["pieces"]:
            cum.append((t, t + b - a, a, who)); t += b - a
            g = []
            while k < len(S) and a - 0.02 <= S[k]["mix_a"] < b - 0.02 and (not g or S[k]["joined"]):
                g.append(S[k]); k += 1
            assert g, (r["id"], a, b)
            shots.append(g)
        assert k == len(S), (r["id"], k, len(S))

        def mp(x, end=False):
            i = next((i for i, c in enumerate(cum) if x < c[1] + (1e-6 if end else -1e-6)), len(cum) - 1); c = cum[i]; mix = c[2] + min(x, c[1]) - c[0]
            s = next((s for s in shots[i] if mix < s["mix_b"] + (1e-3 if end else -1e-3)), shots[i][-1])
            return s["src_in"] / f + min(max(0, mix - s["mix_a"]), (s["src_out"] - s["src_in"]) / f), c[3]
        L, new = align[r["id"]], True
        for i, (d, s, e, sc, fl) in enumerate(L):
            if s is None:
                s = L[i - 1][2]; e = s + .1
            nx = next((x[1] for x in L[i + 1:] if x[1] is not None), t); e = min(max(e, min(nx, e + .12)), t)
            (x, who), (y, _) = mp(s), mp(e, True)
            if new:
                segs.append({"start": x, "end": y, "text": []})
            segs[-1]["text"].append(d); segs[-1]["end"] = y
            words.append({"text": d, "start": round(x, 3), "end": round(max(y, x + .04), 3), "score": float(sc), "seg": len(segs) - 1})
            meta.append([r["id"], d, fl, who]); new = d[-1] in ".?!"
    for a, b in zip(words, words[1:]):
        if b["start"] < a["start"] + .02:
            b["start"] = round(a["start"] + .02, 3); b["end"] = max(b["end"], b["start"] + .04)
        a["end"] = round(min(a["end"], b["start"]), 3)
    for s in segs:
        s["text"] = " ".join(s["text"])
    return {"language": lang, "model": "large-v3", "align_model": lang, "seconds": {"transcribe": 0, "align": 0}, "words": words, "segments": segs, "offset": 0.0}, meta


def candidates(src, specs, words, name):
    res = []
    for r in src["reels"]:
        a, b, s = r["src_in"] / src["fps"], r["src_out"] / src["fps"], specs[r["id"]]
        ws = [w for w in words if w["src"] == name and w["start"] >= a - 0.05 and w["end"] <= b + 0.35]
        res.append({"from": ws[0]["id"], "to": ws[-1]["id"], "type": "reel", "title": "%s %s" % (r["id"].upper(), s["title"]),
                    "hook": " ".join(w["text"] for w in ws[:14]), "payoff": " ".join(w["text"] for w in ws[-10:]),
                    "why": "vsp reels: rolka %s, plansza: %s" % (r["id"], s.get("hook", "").replace("|", " ")), "reel_src": r["id"]})
    return res


rid = lambda title: title.split()[0].lower()


def glide(p, cues, tl, g, y):
    """Napis jedzie płynnie spod planszy na zwykłą wysokość y, ease out: extra.json "captions_glide", rusza nim vsp render.
    "swap" = pierwszy napis, który sam stoi już na y. g: "title.glide" design systemu (sekundy)."""
    out = []
    for s in p["segments"]:
        a, b = s["rec_in"] / tl, s["rec_out"] / tl; c = [x for x in cues if a - 0.01 <= x["start"] < b]
        low, up = [x for x in c if x.get("y")], [x for x in c if not x.get("y")]
        if low and up:
            out.append({"rec_in": s["rec_in"] + round(g["start"] * tl), "frames": round(g["seconds"] * tl), "from": low[-1]["y"], "to": y, "swap": round(up[0]["start"] * tl), "why": "napisy wracają spod planszy, ease out"})
    return out


def fix_plan(p, R, F, tl):
    """Rolka = dokładnie jej zakres w pliku kamery: bez czerni i bez klatek sąsiedniej rolki."""
    rec = 0
    for s in p["segments"]:
        r = R[rid(s["title"])]; s["src_in"], s["src_out"] = r["src_in"], r["src_out"]; n = int((r["src_out"] - r["src_in"]) / F[r["id"]] * tl)
        s["rec_in"], s["rec_out"] = rec, rec + n; rec += n + p["gap_frames"]
    p["frames"] = rec - p["gap_frames"]
    return p


def layers(p, R, F, specs, anim, v, look, tl, speed=1.0):
    """Warstwy w czasie timeline'u; przy "speed" z extra.json początek i długość są już w szybkim czasie."""
    out, hook = [], round(boards.hook_s(look) * tl)
    for s in p["segments"]:
        k = rid(s["title"]); a, n = s["rec_in"], round((s["rec_out"] - s["rec_in"]) / speed)
        own = specs[k].get("graphics"); tail = round(R[k].get("tail", 0) / F[k] * tl / speed)
        if hook and specs[k].get("hook") and not own:   # bez wybranego hooka (szkic) nie ma planszy
            out.append({"track": 8, "file": anim("%s - plansza hook - v%d.mov" % (k, v)), "rec_in": a, "frames": min(n, hook), "why": "plansza hooka", "text": specs[k]["hook"],
                        **({"split": boards.split_frames(R[k], F[k], tl)} if look["title"].get("split") and boards.split_frames(R[k], F[k], tl) else {})})
        if specs[k].get("name") and not own:
            at, m = boards.name_span(specs[k], R[k], F[k], look, tl)
            out.append({"track": 8, "file": anim("%s - podpis - v%d.mov" % (k, v)), "rec_in": a + round(at / speed), "frames": round(m / speed), "why": "podpis przy pierwszym ujęciu gościa po planszy"})
        if look["logo"]:
            out.append({"track": 9, "file": anim(specs[k]["logo"] + ".mov" if specs[k].get("logo") else boards.logo_file(look)), "rec_in": a, "frames": n - tail, "why": "logo w rogu"})
        if look["ds"].get("outro"):
            o = look["ds"]["outro"]; lead, total = round(o["lead"] * tl), round(o["seconds"] * tl)
            out[-1]["frames"] = n + total - lead   # logo stoi, aż zakryje je tło planszy końcowej
            out.append({"track": 10, "file": anim(None), "rec_in": a + n - lead, "frames": total, "why": "plansza końcowa", "label": "Plansza końcowa"})
    return out


def sounds(p, look, tl, speed):
    """extra.json "audio" (dźwięki planszy końcowej) i "outro" {"tail"}: klatki, o które vsp render przedłuża rolkę po mowie"""
    o = look["ds"].get("outro")
    if not o:
        return [], None
    A, tail = [], round(o["seconds"] * tl) - round(o["lead"] * tl)
    for s in p["segments"]:
        end = (s["rec_in"] + round((s["rec_out"] - s["rec_in"]) / speed) + tail) / tl; t = end - round(o["seconds"] * tl) / tl
        A += [{"file": x["file"], "start": round(t + x["at"], 3), "end": round(min(end, t + x["at"] + x.get("dur", 9)), 3), "fade_out": x.get("fade_out", 0.3), "gain": x.get("gain", 0)} for x in o.get("sfx", [])]
    return A, {"tail": tail}


def music(path, p, tl, speed, tail, rise=0):
    """sound/plan.json z wybranym utworem ("music.pick", plik na dysku): muzyka od pierwszej klatki każdej rolki do końca planszy końcowej"""
    d = vsplib.load_json(path, {}) if os.path.exists(path) else {}; m = d.get("music") or {}
    c = next((c for c in m.get("candidates") or [] if c.get("id") == m.get("pick")), None)
    if not c:
        return 0
    if any(i.get("kind") == "music" and not str(i.get("id")).startswith("mz") for i in d.get("items") or []):
        print("sound/plan.json ma muzykę ułożoną ręcznie: zostaje bez zmian")
        return 0
    d["items"] = [i for i in d.get("items") or [] if i.get("kind") != "music"]
    for n, s in enumerate(p["segments"], 1):
        f = round((s["rec_out"] - s["rec_in"]) / speed) + tail
        d["items"].append({"id": "mz%02d" % n, "kind": "music", "track": 5, "start": round(s["rec_in"] / tl, 4), "end": round((s["rec_in"] + f) / tl, 4), "offset": c.get("offset", 0), "fade_out": 1.2, "off": False,
                           **({"rise": {"at": round((s["rec_in"] + f - tail) / tl - 0.2, 4), "db": rise}} if rise and tail else {})})
    vsplib.save_json(path, d)
    return len(p["segments"])


def fast(D, p, speed, tl):
    """Napisy w szybkim czasie (extra.json "speed"): w rolce t -> początek + (t - początek) / speed, animacje bez zmian."""
    A = sorted(s["rec_in"] / tl for s in p["segments"])

    def f(t):
        a = max((x for x in A if x <= t + 0.05), default=A[0]); return round(a + (t - a) / speed, 4)
    for c in D["cues"]:
        c["start"], c["end"] = f(c["start"]), f(c["end"])
        for w in (w for l in c["lines"] for w in l):
            w["s"], w["e"] = f(w["s"]), f(w["e"])
    for w in D["words"]:
        w["s"], w["e"] = f(w["s"]), f(w["e"])
    D["covers"] = [[f(x), f(y)] for x, y in D.get("covers") or []]
    return D


def fix_cues(D, M, p, specs, red, title, tl, splits=None):
    """Podział napisów według osób i znaków ^ ~, krótkie doklejone do sąsiada, pytania na czerwono, pod planszą niżej."""
    starts = [s["rec_in"] / tl for s in p["segments"]]
    ends = {rid(s["title"]): (s["rec_in"] + (splits or {}).get(rid(s["title"]), 0)) / tl for s in p["segments"]}   # koniec split screenu: granica napisu
    T = {w["w"]: w for c in D["cues"] for l in c["lines"] for w in l}; out = []
    for c in D["cues"]:
        for w in c["words"]:
            r, _, fl, who = M[w]; q = out[-1][-1] if out else None; same = bool(q) and M[q][0] == r and (T[q]["s"] < ends[r] - 0.05) == (T[w]["s"] < ends[r] - 0.05)
            if same and specs[r].get("cap_split") == "text":   # podział tylko tam, gdzie ^ w tekście rolki (i przy zmianie osoby)
                if "^" in M[q][2] or M[q][3] != who:
                    out.append([w])
                else:
                    out[-1].append(w)
                continue
            if same and "~" in M[q][2]:
                out[-1].append(w)   # ~: następne słowo w tym samym napisie
            elif same and w != c["words"][0] and "^" not in M[q][2] and M[q][3] == who and "~" not in fl:
                out[-1].append(w)
            else:
                out.append([w])
    tx = lambda ws: " ".join(T[w]["t"] for w in ws)

    def ok(a, b):
        x, y = M[a[-1]], M[b[0]]
        return x[0] == y[0] and x[3] == y[3] and (T[a[-1]]["s"] < ends[x[0]] - 0.05) == (T[b[0]]["s"] < ends[x[0]] - 0.05) and "^" not in x[2] and not any("~" in M[w][2] for w in a + b) and len(tx(a + b)) <= 22 and len(a + b) <= 5
    i = 0
    while i < len(out):   # napis krótszy niż 0,32 s dołącza do sąsiada tej samej osoby, w obrębie zdania
        ws = out[i]; end = T[out[i + 1][0]]["s"] if i + 1 < len(out) and M[out[i + 1][0]][0] == M[ws[0]][0] else T[ws[-1]]["e"] + .3
        if end - T[ws[0]]["s"] < .32 - 1e-6:   # równo 0,32 s zostaje, niezależnie od miejsca na timelinie
            c = []
            if i and ok(out[i - 1], ws):
                c.append((tx(out[i - 1])[-1] in ".?!", len(tx(out[i - 1] + ws)), i - 1))
            if i + 1 < len(out) and ok(ws, out[i + 1]):
                c.append((tx(ws)[-1] in ".?!", len(tx(ws + out[i + 1])), i))
            c = [x for x in c if not x[0]]
            if c:
                k = min(c)[2]; out[k:k + 2] = [out[k] + out[k + 1]]; i = max(0, k - 1); continue
        i += 1
    cues = []
    for ws in out:
        e = {"words": ws}; r = M[ws[0]][0]
        if any(M[w][3] in red.get(r, ()) for w in ws):
            e["r"] = ws
        if any("*" in M[w][2] for w in ws):
            e["x"] = [w for w in ws if "*" in M[w][2]]
        y = specs[r].get("cap_y", (title or {}).get("captions_y"))
        if y and (title or specs[r].get("cap_s")) and ((title or {}).get("captions_all") or any(0 <= T[ws[0]]["s"] - a < float(specs[r].get("cap_s") or title.get("seconds", 12)) for a in starts)):
            e["y"] = y
        if T[ws[0]]["s"] < ends[r] - 0.05 and (title or {}).get("split"):   # napis na linii podziału, znika razem ze splitem
            e["y"] = title["split"]["captions_y"]
            if title["split"].get("alert") is False:   # na drewnie i ciemnych włosach czerwień jest nieczytelna
                e.pop("r", None)
            if T[ws[-1]]["e"] + 0.5 > ends[r]:
                e["until"] = round(ends[r], 3)
        cues.append(e)
    return {"base": D["updated"], "cues": cues, "look": {"alert": D["preset"]["alert"]} if D["preset"].get("alert") else {}}


def merge(ep, v, vsp, S, R, F, align, specs):
    """Rolki tego folderu pracy zastępują w planie joba rolki o tym samym numerze; pozostałe tylko się przesuwają."""
    at = lambda *p: os.path.join(ep.dir, *p); jl = lambda *p: json.load(open(at(*p))); look, tl = ep.look(), ep.tl; bak = ep.w("przed_v%d" % v)
    b = lambda f: json.load(open(os.path.join(bak, f))) if os.path.exists(os.path.join(bak, f)) else {}
    old, ex, oldw = b("cut_plan.json"), b("extra.json"), b("words.json"); OS = {rid(s["title"]): s for s in old["segments"]}
    miss = [k for k in R if k not in OS]
    if miss:
        raise SystemExit("--merge: nie ma w planie joba rolek %s" % ", ".join(miss))
    words = jl("transcribe", "words.json"); key = lambda w: (w["id"], w["text"], w["start"], w["src"]); new = {w["id"]: key(w) for w in words}
    if any(new.get(w["id"]) != key(w) for w in oldw if w["src"] not in {ep.camera_name(r, v) for r in S}):
        raise SystemExit("--merge: transkrypcja pozostałych rolek się zmieniła, nic nie podmieniam")
    M, W, name = {}, {k: [] for k in R}, {}
    for rec, (raw, meta) in ((r, ingest(S[r], align, ep.lang)) for r in S):
        ws = [w for w in words if w["src"] == ep.camera_name(rec, v)]; assert len(ws) == len(meta), (rec, len(ws), len(meta))
        for w, m in zip(ws, meta):
            M[w["id"]] = m; W[m[0]].append(w); name[m[0]] = ep.camera_name(rec, v)
            if w["text"] != m[1]:
                print("słownik zmienił:", m[1], "->", w["text"])
    p, cand, rec = b("cut_plan.json"), b("candidates.json"), 0; T = lambda k: "%s %s" % (k.upper(), specs[k]["title"])
    for s in p["segments"]:
        k, n = rid(s["title"]), s["rec_out"] - s["rec_in"]
        if k in R:
            r = R[k]; n = int((r["src_out"] - r["src_in"]) / F[k] * tl); tx = [w["text"] for w in W[k]]
            for i in cand["items"]:
                if i["id"] in s["cands"]:
                    i.update({"title": T(k), "src": name[k], "from": W[k][0]["id"], "to": W[k][-1]["id"], "start": W[k][0]["start"], "end": W[k][-1]["end"], "in_frame": r["src_in"],
                              "out_frame": r["src_out"], "in": round(r["src_in"] / F[k], 4), "out": round(r["src_out"] / F[k], 4), "duration": round((r["src_out"] - r["src_in"]) / F[k], 2),
                              "words": len(tx), "text": " ".join(tx), "hook": " ".join(tx[:14]), "payoff": " ".join(tx[-10:])})
            s.update({"title": T(k), "src": name[k], "src_in": r["src_in"], "src_out": r["src_out"], "from": W[k][0]["id"], "to": W[k][-1]["id"]})
        s["rec_in"], s["rec_out"] = rec, rec + n; rec += n + p["gap_frames"]
    p["frames"] = rec - p["gap_frames"]; NS = {rid(s["title"]): s for s in p["segments"]}
    vsplib.save_json(at("cut", "candidates.json"), cand); vsplib.save_json(at("cut", "cut_plan.json"), p); vsp("readback", ep.name, "--from-plan")
    own = lambda f: next(k for k, s in OS.items() if s["rec_in"] <= f < s["rec_out"]); mv = lambda k: NS[k]["rec_in"] - OS[k]["rec_in"]
    mine = {"segments": [s for s in p["segments"] if rid(s["title"]) in R]}
    # logo z poprzedniej wersji rolki, gdy design system joba go nie opisuje: na nową długość, do planszy końcowej
    full = [dict(x, rec_in=NS[k]["rec_in"], frames=NS[k]["rec_out"] - NS[k]["rec_in"] - round(R[k].get("tail", 0) / F[k] * tl)) for k in R for x in ex.get("video", [])
            if not look["logo"] and x["rec_in"] == OS[k]["rec_in"] and x["frames"] > 0.8 * (OS[k]["rec_out"] - OS[k]["rec_in"])]   # też skrócone wcześniej do planszy końcowej
    ex["video"] = sorted([dict(x, rec_in=x["rec_in"] + mv(own(x["rec_in"]))) for x in ex.get("video", []) if own(x["rec_in"]) not in R]
                         + full + layers(mine, R, F, specs, lambda n: ep.m("Animacje", n), v, look, tl), key=lambda x: x["rec_in"])
    vsplib.save_json(at("layers", "extra.json"), ex); vsp("captions", ep.name, "cues"); D, B = jl("captions", "cues.json"), b("cues.json")
    red = {k: {ep.rec(specs[k]["rec"]).get("red")} - {None} for k in R}
    f = fix_cues({**D, "cues": [c for c in D["cues"] if c["words"][0] in M]}, M, mine, specs, red, look["title"], tl, {k: boards.split_frames(R[k], F[k], tl) for k in R}); keep = []
    for c in B["cues"]:
        if own(round(c["start"] * tl)) not in R:
            keep.append({"words": [w["w"] for l in c["lines"] for w in l], **{a: c[a] for a in ("r", "y") if c.get(a)}})
    t = {w["w"]: w["s"] for c in D["cues"] for l in c["lines"] for w in l}
    f["cues"] = sorted(keep + f["cues"], key=lambda c: t[c["words"][0]])   # koniec napisu liczy się od następnego
    vsp("captions", ep.name, "import", ep.save("cues_fix_v%d.json" % v, f, None)); C = jl("captions", "cues.json")["cues"]
    rel = lambda L, S, k: [(round(c["start"] - S[k]["rec_in"] / tl, 2), round(c["end"] - S[k]["rec_in"] / tl, 2), c.get("y"), c.get("r"), " ".join(w["t"] for l in c["lines"] for w in l))
                           for c in L if S[k]["rec_in"] / tl - .01 <= c["start"] < S[k]["rec_out"] / tl]
    diff = [k for k in OS if k not in R and rel(B["cues"], OS, k) != rel(C, NS, k)]
    g = (look["title"] or {}).get("glide"); plain = {"segments": [s for s in mine["segments"] if not specs[rid(s["title"])].get("graphics")]}
    ex["captions_glide"] = sorted([dict(x, rec_in=x["rec_in"] + mv(own(x["rec_in"])), swap=x["swap"] + mv(own(x["rec_in"]))) for x in ex.get("captions_glide", []) if own(x["rec_in"]) not in R]
                                  + (glide(plain, C, tl, g, D["preset"]["area"]["y"]) if g else []), key=lambda x: x["rec_in"])
    vsplib.save_json(at("layers", "extra.json"), ex)
    for k in R:
        print("%s: timeline %d-%d (%.2f s)" % (k, NS[k]["rec_in"], NS[k]["rec_out"], (NS[k]["rec_out"] - NS[k]["rec_in"]) / tl)); print(" | ".join("%.2f%s %s" % (c[0], "v" if c[2] else "", c[4]) for c in rel(C, NS, k)))
    print("napisy pozostałych rolek:", "bez zmian" if not diff else "RÓŻNICE w " + ", ".join(diff))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job"); ap.add_argument("--version", type=int, required=True); ap.add_argument("--merge", action="store_true"); a = ap.parse_args()
    ep = E.Ep(a.job); J, v = ep.name, a.version; at = lambda *p: os.path.join(ep.dir, *p); jl = lambda *p: json.load(open(at(*p)))

    def vsp(*x):
        r = subprocess.run([E.VSP, *x], cwd=E.REPO, capture_output=True, text=True)
        print("$ vsp", " ".join(x[:3]), "|", (r.stdout.strip().split("\n") or [""])[-1][-200:], flush=True)
        if r.returncode:
            raise SystemExit(r.stdout[-1500:] + r.stderr[-1500:])
    align, recs = ep.load("align.json"), ep.recs(); specs = {r["id"]: r for r in ep.reels()}; S = {r: ep.src(r, v) for r in recs}; look, tl = ep.look(), ep.tl
    F = {r["id"]: s["fps"] for s in S.values() for r in s["reels"]}; R = {r["id"]: r for s in S.values() for r in s["reels"]}; meta = {}
    miss = [x for x in specs if x not in R or x not in align]
    if miss:
        raise SystemExit("Brak w pliku kamery v%d albo w align.json: %s" % (v, ", ".join(miss)))
    for rec in recs:   # szkic i plik kamery muszą pochodzić z tych samych kawałków
        P = {r["id"]: r["pieces"] for r in ep.load("pieces_%s.json" % rec)}
        bad = [r["id"] for r in S[rec]["reels"] if r["pieces"] != P[r["id"]]]
        if bad:
            raise SystemExit("Kawałki zmienione po kroku frame v%d (%s): zbuduj nową wersję" % (v, ", ".join(bad)))
    bak = ep.w("przed_v%d" % v)
    if not os.path.exists(bak):
        os.makedirs(bak)
        for f in ("captions/cues.json", "captions/render.json", "cut/candidates.json", "cut/picks.json", "cut/cut_plan.json", "layers/extra.json", "transcribe/words.json", "job.json"):
            if os.path.exists(at(f)):
                shutil.copy2(at(f), bak)
    known = {s["name"] for s in ep.job.get("sources", [])}
    for rec in recs:
        raw, meta[rec] = ingest(S[rec], align, ep.lang); n = ep.camera_name(rec, v); d = at("transcribe", vsplib.slugify(n)); os.makedirs(d, exist_ok=True)
        json.dump(raw, open(os.path.join(d, "raw.json"), "w"), ensure_ascii=False)
        if n not in known:
            vsp("job", "source", J, "--add", ep.m("Kamera", n))
    vsp("transcribe", J, "--refix")
    if a.merge:
        if look["ds"].get("outro"):   # merge() nie przelicza dźwięków, muzyki ani długości planszy końcowej
            raise SystemExit("--merge nie obsługuje jeszcze planszy końcowej z design systemu (\"outro\"): vsp reels %s plan --version %d bez --merge" % (J, v))
        return merge(ep, v, vsp, S, R, F, align, specs)
    words = jl("transcribe", "words.json")
    C = sum((candidates(S[rec], specs, words, ep.camera_name(rec, v)) for rec in recs), [])
    old = [i["id"] for i in jl("cut", "candidates.json")["items"]] if os.path.exists(at("cut", "candidates.json")) else []
    if old:
        vsp("candidates", J, "--remove", *old)
    vsp("candidates", J, "--add", ep.save("cands_v%d.json" % v, C))
    c = jl("cut", "candidates.json")
    for i in c["items"]:   # początek i koniec rolki na jej granicy w pliku kamery: bez czarnych klatek
        r = R[rid(i["title"])]; i["in_frame"], i["out_frame"] = r["src_in"], r["src_out"]
        i["in"], i["out"] = round(r["src_in"] / F[r["id"]], 4), round(r["src_out"] / F[r["id"]], 4); i["duration"] = round(i["out"] - i["in"], 2)
    vsplib.save_json(at("cut", "candidates.json"), c)
    num = {rid(i["title"]): i["id"] for i in c["items"]}
    vsp("cut", J, "picks", "--order", ",".join(num[x] for x in specs)); vsp("cut", J, "plan")
    p = fix_plan(jl("cut", "cut_plan.json"), R, F, tl); vsplib.save_json(at("cut", "cut_plan.json"), p); vsp("readback", J, "--from-plan")
    ex = jl("layers", "extra.json") if os.path.exists(at("layers", "extra.json")) else {}
    ex["video"] = layers(p, R, F, specs, lambda n: ep.m("Animacje", n) if n else boards.out_file(ep, look), v, look, tl, float(ex.get("speed") or 1.0)); os.makedirs(at("layers"), exist_ok=True); vsplib.save_json(at("layers", "extra.json"), ex)
    speed = float(ex.get("speed") or 1.0); ex["audio"], o = sounds(p, look, tl, speed); ex.update({"outro": o} if o else {}); vsplib.save_json(at("layers", "extra.json"), ex)
    print("muzyka w rolkach:", music(at("sound", "plan.json"), p, tl, speed, (o or {}).get("tail", 0), (look["ds"].get("outro") or {}).get("music_rise", 0)))
    gone = [x["file"] for x in ex["video"] if not os.path.exists(x["file"])]
    if gone:
        print("BRAK grafik (krok boards):", *sorted(set(gone)), sep="\n  ")
    vsp("captions", J, "cues")
    M = {}
    for rec in recs:
        ws = [w for w in words if w["src"] == ep.camera_name(rec, v)]; assert len(ws) == len(meta[rec]), (rec, len(ws), len(meta[rec]))
        for w, m in zip(ws, meta[rec]):
            M[w["id"]] = m
            if w["text"] != m[1]:
                print("słownik zmienił:", m[1], "->", w["text"])
    red = {r["id"]: {ep.rec(r["rec"]).get("red")} - {None} for r in specs.values()}; D = jl("captions", "cues.json")
    if any(red.values()) and not D["preset"].get("alert"):
        print("UWAGA: preset napisów nie ma koloru \"alert\", kwestie osoby \"red\" nie będą wyróżnione")
    T, y = look["title"], D["preset"]["area"]["y"]
    if T and T.get("captions_y") is None:   # napisy nie schodzą na czas planszy: czy pas napisów jest poza nią?
        low = T["top"] + (T["line"] * 2 + 2 * T["pad_y"]) / 1920
        if T["top"] - 0.04 < y < low + 0.04:
            print("UWAGA: napisy (%.2f H) mogą zachodzić na planszę (%.2f-%.2f H): ustaw title.captions_y w design systemie albo cap_y w rolkach" % (y, T["top"], low))
    f = fix_cues(D, M, p, specs, red, look["title"], tl, {k: boards.split_frames(R[k], F[k], tl) for k in R}); vsp("captions", J, "import", ep.save("cues_fix_v%d.json" % v, f, None))
    g, D, speed = (look["title"] or {}).get("glide"), jl("captions", "cues.json"), float(ex.get("speed") or 1.0)
    if speed != 1.0:
        D = fast(D, p, speed, tl); vsplib.save_json(at("captions", "cues.json"), D); print("napisy w tempie x%g" % speed)
    ex["captions_glide"] = glide(p, D["cues"], tl, g, D["preset"]["area"]["y"]) if g else []; vsplib.save_json(at("layers", "extra.json"), ex)
    print("rolki: %d, napisy: %d, czerwone: %d" % (len(p["segments"]), len(f["cues"]), sum("r" in c for c in f["cues"])))


if __name__ == "__main__":
    main()
