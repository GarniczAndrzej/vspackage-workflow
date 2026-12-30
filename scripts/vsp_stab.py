"""vsp stab: stabilizacja "jak ze statywu" przyczepiona do tła i wycięcie postaci z pokolorowanych plate'ów (OG14).

    vsp stab JOB matte  NAZWA          maska postaci RVM (whisperx-venv, MPS) -> stab/work/NAZWA_matte_src.mkv
    vsp stab JOB analyze NAZWA         ustawienia kamery + rejestracja każdej klatki do referencji (cv-venv)
    vsp stab JOB render NAZWA [--books] [--sigma 1.0] [--zoom 1.08] [--head 0.09]
                                       <media_dir>/Stabilizacja/NAZWA_stab.mov (ProRes 422 HQ),
                                       <media_dir>/Wycięcia/NAZWA_postac.mov (ProRes 4444, alfa premultiplied),
                                       stab/NAZWA_matte.mov (+ NAZWA_books.mov), stab/hero.json
    vsp stab JOB check NAZWA           resztkowy ruch tła w px wyjścia (cel < 0,5 px średnio)
    vsp stab JOB all NAZWA [--books]   matte, analyze, render, check

Wejście: <job>/stab/plates/NAZWA_plate.mov (render V1 z Resolve z gradingiem, pełna rozdzielczość źródła, bez
zoomu klipów) i <job>/stab/work/cuts.json ({NAZWA: {start, cuts}}: klatki cięć
w plate'cie, na nich RVM zeruje stan, a stabilizacja grupuje ujęcia na ustawienia kamery).
Środowiska: ~/.vsp/cv-venv (opencv-python-headless, numpy), ~/.vsp/whisperx-venv (torch), model
~/.vsp/models/rvm_resnet50.pth + rvm-src (PeterL1n/RobustVideoMatting, GPL-3.0).
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def run(cmd):
    print("+", " ".join(cmd[:3]), "...", flush=True)
    subprocess.run(cmd, check=True)


def main():
    ap = argparse.ArgumentParser(prog="vsp stab", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    ap.add_argument("cmd", choices=["matte", "analyze", "render", "check", "all"])
    ap.add_argument("name")
    ap.add_argument("--books", action="store_true")
    ap.add_argument("--sigma", type=float, default=1.0)
    ap.add_argument("--ratio", type=float, default=0.18)
    ap.add_argument("--zoom", type=float, default=1.0, help="minimalny zoom względem kadru użytkownika (1.0 = 1.185 klipu)")
    ap.add_argument("--head", type=float, default=None, help="czubek głowy na tej wysokości kadru (ułamek H); domyślnie jak w kadrze użytkownika")
    a = ap.parse_args()
    job = vsplib.load_job(a.job)
    d = os.path.join(job["_dir"], "stab")
    work = os.path.join(d, "work")
    plate = os.path.join(d, "plates", "%s_plate.mov" % a.name)
    msrc = os.path.join(work, "%s_matte_src.mkv" % a.name)
    cuts = os.path.join(work, "cuts.json")
    media = job.get("media_dir")
    if not media:
        raise SystemExit("Brak media_dir w jobie (vsp job set JOB media_dir FOLDER).")
    for p, what in ((vsplib.CV_PY, "cv-venv"), (vsplib.WHISPERX_PY, "whisperx-venv")):
        if not os.path.exists(p):
            raise SystemExit("Brak środowiska %s (%s)." % (what, p))
    steps = ["matte", "analyze", "render", "check"] if a.cmd == "all" else [a.cmd]
    for st in steps:
        if st == "matte":
            c = json.load(open(cuts))[a.name]["cuts"]
            run([vsplib.WHISPERX_PY, os.path.join(HERE, "matte_worker.py"), plate, msrc, "--ratio", str(a.ratio),
                 "--cuts", ",".join(map(str, c))])
        elif st == "analyze":
            run([vsplib.CV_PY, os.path.join(HERE, "stab_worker.py"), "analyze", plate, msrc, cuts, d, "--tag", a.name])
        elif st == "render":
            cmd = [vsplib.CV_PY, os.path.join(HERE, "stab_worker.py"), "render", plate, msrc, d, "--tag", a.name,
                   "--sigma", str(a.sigma), "--zoom", str(a.zoom)] + (["--head", str(a.head)] if a.head is not None else []) + [
                   "--stab-out", os.path.join(media, "Stabilizacja", "%s_stab.mov" % a.name),
                   "--cut-out", os.path.join(media, "Wycięcia", "%s_postac.mov" % a.name),
                   "--matte-out", os.path.join(d, "%s_matte.mov" % a.name)]
            if a.books:
                cmd += ["--books", "--books-out", os.path.join(d, "%s_books.mov" % a.name)]
            run(cmd)
            hero_json(d)
        elif st == "check":
            run([vsplib.CV_PY, os.path.join(HERE, "stab_worker.py"), "check", d, "--tag", a.name])


def hero_json(d):
    """stab/hero.json: wszystkie wyrenderowane plate'y razem (ustawienia kamery, okna, dane klatek)."""
    out = {"note": "Współrzędne w px wyjścia 1080x1920, klatka n = klatka plate'u (start ada w cuts.json).", "ads": {}}
    cuts = json.load(open(os.path.join(d, "work", "cuts.json")))
    for f in sorted(os.listdir(d)):
        if f.endswith("_solve.json"):
            s = json.load(open(os.path.join(d, f)))
            tag = s["tag"]
            out["ads"][tag] = {"timeline_start": cuts.get(tag, {}).get("start"), "frames": s["frames"],
                               "files": s["files"], "setups": s["setups"], "per_frame": s["per_frame"]}
    with open(os.path.join(d, "hero.json"), "w") as fh:
        json.dump(out, fh, ensure_ascii=False)


if __name__ == "__main__":
    main()
