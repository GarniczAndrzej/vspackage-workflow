"""Plansza drugiego hooka (hook B) do gotowej rolki: wygląd z design systemu ("title"), wysokość i długość z planszy A.
Uruchamia ją vsp render (scripts/vsp_hooks.py): python hookb.py JOB --name "R01 Tytuł" --text "linia|linia" --like PLANSZA_A --frames N
Ostatnia wypisana linia to plik; ta sama treść i wygląd nie rysują się drugi raz (klucz OG4)."""
import argparse, json, os, subprocess
import board, boards, ep as E
from ep import vsplib

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("job"); ap.add_argument("--name", required=True); ap.add_argument("--text", required=True)
ap.add_argument("--like", required=True); ap.add_argument("--frames", type=int, required=True)
ap.add_argument("--split", type=int, default=0, help="tyle klatek plansza stoi na linii split screenu"); a = ap.parse_args()
ep = E.Ep(a.job, need=False); T = ep.look()["title"]
if not T:
    raise SystemExit("design system nie opisuje planszy (system.json \"title\"): vsp review %s hooks --style DESIGN_SYSTEM" % ep.name)
if not os.path.exists(a.like):
    raise SystemExit("nie ma pliku planszy A: %s" % a.like)
os.makedirs(ep.w("cards"), exist_ok=True); rid = a.name.split()[0].lower(); png, ref = ep.w("cards", rid + "-b.png"), ep.w("cards", rid + "-a.png")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.3f" % ((max(a.frames * .4, (a.split + a.frames) / 2 - 6) if a.split else a.frames * .4) / ep.tl), "-i", a.like, "-frames:v", "1", "-pix_fmt", "rgba", ref], check=True)
with board.Image.open(ref) as im:   # góra planszy A: rolka mogła mieć własną wysokość (hook_top)
    box = im.convert("RGBA").getchannel("A").point(lambda p: 255 if p > 128 else 0).getbbox(); top = box[1] / im.height if box else None
low = board.draw(a.text, T, png, top)
print("hook B \"%s\", dół %.3f H%s" % (a.text, low, "" if low <= .73 else ": UWAGA, niżej niż 0,72 H (RL5)"))
key = vsplib.sha(json.dumps([a.text, {k: v for k, v in T.items() if k != "font_data"}, vsplib.sha(T["font_data"]), top, a.frames, ep.tl] + ([a.split, T["split"]["top"]] if a.split else []), sort_keys=True))
mov = vsplib.render_file(ep.m("Animacje", ""), "%s - plansza hook B" % rid, key)
if not os.path.exists(mov):
    part = mov[:-4] + ".part.mov"; dur = a.frames / ep.tl
    if a.split:
        up = ep.w("cards", rid + "-b-split.png"); board.draw(a.text, T, up, T["split"]["top"]); boards.two(up, a.split, png, part, dur, ep.tl, T.get("fade", 0))
    elif T.get("out"):
        boards.animated(png, part, dur, ep.tl, T)
    else:
        boards.still(png, part, dur, ep.tl, T.get("fade", 0))
    os.replace(part, mov)
print(mov)
