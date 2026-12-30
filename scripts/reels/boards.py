"""Grafiki rolek z design systemu joba -> "<media_dir>/Animacje", ProRes 4444 z alfą, klatki timeline'u joba, macierz BT.709:
  "<rolka> - plansza hook - vN.mov"  tekst "hook" z reels.json, wygląd z "title" w system.json (hook_top w rolce: inna wysokość);
                                     stoi "seconds" (domyślnie 12), na końcu zanika przez "fade" (domyślnie 0: twarde zejście)
                                     albo schodzi animacją "out" {"kind": "cells"} (siatka gaśnie kwadratami)
  plansza końcowa                    "outro" z system.json: grafika z graphics-kit ("graphic"), jeden plik dla wszystkich rolek;
                                     wchodzi "lead" s przed końcem mowy, dźwięki "sfx" (sekundy od początku planszy)
  "<rolka> - podpis - vN.mov"        "name" z reels.json, rysuje skrypt design systemu ("name_tag")
  logo w rogu                        "logo" z system.json; nowy wygląd logo = nowa nazwa ("name"), gotowego pliku nie rysuje drugi raz
Czego design system nie opisuje, tego krok nie rysuje i mówi o tym.
  vsp reels JOB boards --version N [--only r01,r02]
Podpis wymaga <REC>_src_vN.json z kroku frame, bo staje na pierwszym ujęciu gościa po planszy."""
import argparse, json, math, os, shutil, subprocess, sys
import ep as E
from ep import vsplib

VF = "scale=out_color_matrix=bt709:out_range=tv,format=yuva444p10le,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"


def hook_s(look):
    """sekundy planszy; 0, gdy design system jej nie ma"""
    return float(look["title"].get("seconds", 12)) if look["title"] else 0.0


def logo_file(look):
    return "%s.mov" % (look["logo"].get("name") or "%s - logo w rogu" % look["ds"]["_name"])


def out_file(ep, look):
    """plik planszy końcowej; nowy wygląd (treść "graphic", silnik) = nowa wersja nazwy"""
    o = look["ds"]["outro"]; kit = os.path.join(E.REPO, "graphics-kit", "runtime.js")
    key = vsplib.sha(json.dumps([o["graphic"], o["seconds"], ep.tl], sort_keys=True), open(kit, "rb").read())
    return vsplib.render_file(ep.m("Animacje", ""), "%s - plansza końcowa" % look["ds"]["_name"], key)


def outro(ep, look):
    """Plansza końcowa z design systemu ("outro") renderowana raz, z alfą, tym samym silnikiem co vsp graphics."""
    import html, vsp_layers as VL
    out, o, ds = out_file(ep, look), look["ds"]["outro"], look["ds"]
    if os.path.exists(out):
        return out
    d = ep.w("outro"); shutil.rmtree(d, ignore_errors=True); os.makedirs(os.path.join(d, "assets")); T = ds["graphics"]["tokens"]; sec = float(o["seconds"])
    font = VL.font_path(ds, T["font_file"]); files = [font] + vsplib.ds_assets(ds) + [q for q in (VL.font_path(ds, T.get(k)) for k in ("emph_font_file", "body_font_file") if T.get(k)) if os.path.exists(q)]
    for f in files + [VL.GSAP]:
        shutil.copy(f, os.path.join(d, "assets"))
    shutil.copy(VL.GK_RUNTIME, os.path.join(d, "assets", "runtime.js")); item = dict(o["graphic"], id="outro", start=0, end=sec, fps=ep.tl)
    clip = '      <div class="g clip" data-gid="outro" data-start="0" data-duration="%s" data-track-index="1"></div>' % vsplib.num(sec)
    n = round(sec * ep.tl); data = json.dumps({"items": [item], "tokens": T}, ensure_ascii=False).replace("<", "\\u003c")
    with open(os.path.join(d, "index.html"), "w") as f:
        f.write(VL.PAGE.format(W=1080, H=1920, job=html.escape(ep.name), piece="outro", clips=clip, data=data, dur=vsplib.num(math.floor(n / ep.tl * 1000) / 1000),
                               family=html.escape(T.get("font", "sans-serif")), font_file=os.path.basename(font), weight=T.get("weight", 500)))
    vsplib.save_json(os.path.join(d, "hyperframes.json"), {"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json", "paths": {"assets": "assets"}})
    vsplib.hf_render_many([("plansza końcowa", d, out)], ep.tl)
    return out


def name_span(spec, reel, fps, look, tl):
    """(start, klatki) podpisu na timelinie: pierwsze ujęcie osoby name[2] po planszy, najwyżej "seconds" z name_tag"""
    f = lambda x: (x - reel["src_in"]) / fps * tl; runs = []; hook, longest = round(hook_s(look) * tl), round((look["name_tag"] or {}).get("seconds", 3) * tl)
    if len(spec["name"]) < 3:
        raise SystemExit("%s: \"name\" to [\"Imię Nazwisko\", \"stanowisko\", \"klucz osoby\"]" % spec["id"])
    for s in reel["shots"]:
        if runs and runs[-1][0] == s["who"]:
            runs[-1][2] = f(s["src_out"])
        else:
            runs.append([s["who"], f(s["src_in"]), f(s["src_out"])])
    for who, a, b in runs:
        a, b = max(math.ceil(a - 1e-6), hook), math.floor(b + 1e-6)   # do środka: ani klatki podpisu na innej osobie
        if who == spec["name"][2] and b - a >= tl:
            return a, min(longest, b - a)
    raise SystemExit("%s: po planszy nie ma ujęcia osoby %s dłuższego niż 1 s" % (spec["id"], spec["name"][2]))


def split_frames(reel, fps, tl):
    """klatki timeline'u, przez które rolka stoi w split screenie (0: bez splitu)"""
    n = max([s["src_out"] for s in reel["shots"] if s.get("split")] or [reel["src_in"]]) - reel["src_in"]
    return round(n / fps * tl)   # jak filtr fps w vsp render


def two(first, n, png, mov, dur, tl, fade=0):
    """plansza w dwóch miejscach: n klatek na linii splitu, potem na zwykłej wysokości, dalej jak still()"""
    vf = "[0][1]concat=n=2:v=1,format=rgba%s,%s[o]" % (",fade=t=out:st=%.2f:d=%.2f:alpha=1" % (dur - fade, fade) if fade else "", VF)
    src = lambda p, k: ["-loop", "1", "-framerate", "%g" % tl, "-t", "%.4f" % (k / tl), "-i", p]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *src(first, n), *src(png, round(dur * tl) - n), "-filter_complex", vf, "-map", "[o]", "-c:v", "prores_ks", "-profile:v", "4444",
                    "-pix_fmt", "yuva444p10le", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", mov], check=True)


def animated(png, mov, dur, tl, st):
    """plansza stoi, a ostatnie sekundy to jej zejście (title.out)"""
    import board
    tail = list(board.exit_cells(png, st, tl)); hold = round(dur * tl) - len(tail); first = board.Image.open(png).convert("RGBA").tobytes()
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "1080x1920", "-framerate", "%g" % tl, "-i", "-", "-vf", VF, "-c:v", "prores_ks", "-profile:v", "4444",
                          "-pix_fmt", "yuva444p10le", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", mov], stdin=subprocess.PIPE)
    for f in [first] * hold + tail:
        p.stdin.write(f)
    p.stdin.close()
    if p.wait():
        raise SystemExit("ffmpeg: %s" % mov)


def still(png, mov, dur, tl, fade=0, fade_in=0):
    vf = ("format=rgba,fade=t=in:st=0:d=%.2f:alpha=1," % fade_in if fade_in else "") + ("format=rgba,fade=t=out:st=%.2f:d=%.2f:alpha=1," % (dur - fade, fade) if fade else "") + VF
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", "%g" % tl, "-t", "%g" % dur, "-i", png, "-vf", vf, "-c:v", "prores_ks", "-profile:v", "4444",
                    "-pix_fmt", "yuva444p10le", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", mov], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job"); ap.add_argument("--version", type=int, required=True); ap.add_argument("--only"); a = ap.parse_args()
    import board   # Pillow tylko do rysowania
    ep = E.Ep(a.job); os.makedirs(ep.w("cards"), exist_ok=True); L = ep.look(); reels = ep.reels(ids=E.ids(a.only)); T = L["title"]
    names = [r["id"] for r in reels if r.get("name")]
    if not T:
        print("Design system %s nie opisuje planszy (system.json \"title\"): rolki bez planszy hooka" % L["ds"].get("_name"))
    if names and not L["name_tag"]:
        raise SystemExit("Podpisy (%s): design system nie ma \"name_tag\" w system.json; użyj vsp graphics albo usuń name z rolek" % ", ".join(names))
    if L["logo"]:
        mov = ep.m("Animacje", logo_file(L))
        if not os.path.exists(mov):
            board.logo([ep.ds_file(x["file"]) for x in L["logo"].get("items") or [L["logo"]]], L["logo"], ep.w("cards", "logo.png")); still(ep.w("cards", "logo.png"), mov, 180, ep.tl, fade_in=0.4)
    if L["ds"].get("outro"):
        print("plansza końcowa:", outro(ep, L))
    for r in reels:
        if T:
            if not r.get("hook"):   # na szkicu tytuły rysuje strona, tekst wybiera użytkownik
                print(r["id"], "bez planszy: hook w reels.json jest pusty"); continue
            png = ep.w("cards", r["id"] + ".png"); low = board.draw(r["hook"], T, png, r.get("hook_top"))
            mov = ep.m("Animacje", "%s - plansza hook - v%d.mov" % (r["id"], a.version))
            n = 0
            if T.get("split") and os.path.exists(ep.w("%s_src_v%d.json" % (r["rec"], a.version))):
                S = ep.src(r["rec"], a.version); n = split_frames(next(x for x in S["reels"] if x["id"] == r["id"]), S["fps"], ep.tl)
            if n:
                up = ep.w("cards", r["id"] + "-split.png"); board.draw(r["hook"], T, up, T["split"]["top"]); two(up, n, png, mov, hook_s(L), ep.tl, T.get("fade", 0))
            elif T.get("out"):
                animated(png, mov, hook_s(L), ep.tl, T)
            else:
                still(png, mov, hook_s(L), ep.tl, T.get("fade", 0))
            print(r["id"], r["hook"], "dół %.3f H" % low)
        if r.get("name"):
            S = ep.src(r["rec"], a.version); at, n = name_span(r, next(x for x in S["reels"] if x["id"] == r["id"]), S["fps"], L, ep.tl)
            subprocess.run([sys.executable, ep.ds_file(L["name_tag"]["script"]), r["name"][0], r["name"][1], ep.m("Animacje", "%s - podpis - v%d.mov" % (r["id"], a.version)),
                            "--dur", "%.2f" % (n / ep.tl), "--fps", "%g" % ep.tl], check=True)


if __name__ == "__main__":
    main()
