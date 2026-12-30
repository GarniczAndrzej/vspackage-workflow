"""vsp reels: rolki 9:16 bez Resolve, jeden kod dla każdego joba i design systemu. Cięcie szukane w samym dźwięku (RL10, OG22), jeden stały kadr na osobę (RL16), plansze, logo i podpisy.

  vsp reels JOB KROK [opcje]        vsp reels JOB KROK --help: opis kroku

  setup       miks, przesunięcia kamer, poziomy mikrofonów -> work/recordings.json
  speakers    transkrypcja z osobami -> work/transcript_<REC>.txt; z niej powstaje work/reels.json
  letters     litery wprost z dźwięku -> work/ctc_<REC>.json
  cut         granice kawałków (pauzy według decyzji użytkownika: job.json "pauses") -> work/pieces_<REC>.json
  gaps        przerwy i "yyy" schowane w środku kawałków
  draft       szkic dźwięku rolek
  hear        ponowna transkrypcja szkicu albo gotowych rolek i różnice względem tekstu
  align       czas każdego słowa napisów -> work/align.json
  frame       plik kamery 9:16: jeden X na osobę w rolce (--plan-only: sam plan)
  framecheck  czy kadr stoi, a twarz średnio jest na środku
  look        po jednej klatce z każdego ujęcia na jednym obrazie
  boards      plansze hooka, podpisy, logo z design systemu joba (system.json: title, name_tag, logo)
  plan        rolki -> plan cięcia, warstwy i napisy joba (dalej vsp captions, vsp review, vsp render)
  ctrl        klatki kontrolne ze wszystkimi warstwami, bez renderu
  loudness    dorównanie gotowych rolek do -14 LUFS

Pola plików i cały przebieg: scripts/reels/README.md. Kroki są w scripts/reels/; ta komenda dobiera im Pythona (config.json
"python": "data" ma numpy i Pillow, "whisperx" ma torch i whisperx)."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reels")
STEPS = {"setup": "data", "speakers": None, "letters": "whisperx", "cut": "data", "gaps": "data", "draft": "data", "hear": "whisperx",
         "align": "whisperx", "frame": None, "framecheck": None, "look": None, "boards": "data", "plan": None, "ctrl": None, "loudness": None}
FILES = {"speakers": "who"}   # scripts/speakers.py już jest (StreamYard)
NEEDS = {"data": "numpy, PIL", "whisperx": "whisperx"}


def python(env):
    if not env:
        return sys.executable
    p = os.path.expanduser(vsplib.config()["python"][env])
    if os.path.exists(p):
        return p
    if subprocess.run([sys.executable, "-c", "import " + NEEDS[env]], capture_output=True).returncode == 0:
        return sys.executable
    raise SystemExit("STOP: ten krok potrzebuje Pythona z %s (config.json \"python\".%s: %s, nie ma tego pliku)" % (NEEDS[env], env, p))


def main():
    a = sys.argv[1:]
    if len(a) < 2 or a[0] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0 if a and a[0] in ("-h", "--help") else 2)
    job, step, rest = a[0], a[1], a[2:]
    if step not in STEPS:
        raise SystemExit("Nie ma kroku %r. Kroki: %s" % (step, ", ".join(STEPS)))
    env = STEPS[step] if "--show" not in rest else None   # letters --show czyta tylko gotowy plik
    py = python(env)
    os.execv(py, [py, os.path.join(HERE, FILES.get(step, step) + ".py"), job] + rest)


if __name__ == "__main__":
    main()
