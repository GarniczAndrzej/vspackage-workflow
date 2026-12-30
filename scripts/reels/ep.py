"""Wspólne funkcje kroków `vsp reels`: job, nagrania (work/recordings.json), rolki (work/reels.json), wygląd z design systemu, dźwięk WAV.

work/recordings.json  {"folder", "recordings": {REC: {"label", "mix", "mics", "red", "files", "cams": {OSOBA: {...}}}}}
work/reels.json       {"trims": {REC: [[od, do]]}, "style", "reels": [{"id", "rec", "title", "hook", "runs", "zooms", "text", ...}]}
Opis pól: scripts/reels/README.md. Czasy w reels.json to sekundy miksu nagrania.
Biblioteka standardowa (numpy tylko w pcm i Mix). VSP_REELS_WORK i VSP_REELS_MEDIA podmieniają folder roboczy
i folder plików (próba bez dotykania joba)."""
import json, os, sys, wave
from fractions import Fraction

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(1, os.path.join(REPO, "scripts"))   # za folderem kroków
import vsplib  # noqa: E402

VSP = os.path.join(REPO, "bin", "vsp")
MAC = sys.platform == "darwin"
HW = ["-hwaccel", "videotoolbox"] if MAC else []


class Ep:
    """Job z rolkami: ustawienia, pliki robocze i wygląd."""

    def __init__(self, name, need=True):
        self.job = vsplib.load_job(name)
        self.name, self.dir = self.job["name"], self.job["_dir"]
        self.work = os.environ.get("VSP_REELS_WORK") or os.path.join(self.dir, "work")
        os.makedirs(self.work, exist_ok=True)
        self.media = os.environ.get("VSP_REELS_MEDIA") or self.job.get("media_dir")
        self.cfg_name = "recordings.json"
        self.cfg = self.load(self.cfg_name) if need or os.path.exists(self.w(self.cfg_name)) else {}
        self.tl = float(self.job.get("fps") or 25)   # klatki timeline'u joba
        self.lang = (self.job.get("language") or "pl").lower()
        self._look = None

    def w(self, *p):
        return os.path.join(self.work, *p)

    def m(self, *p):
        if not self.media:
            raise SystemExit("Job nie ma media_dir: vsp job set %s media_dir \"<folder materiału>/VSP <job>\"" % self.name)
        os.makedirs(os.path.join(self.media, *p[:-1]), exist_ok=True)
        return os.path.join(self.media, *p)

    def load(self, name):
        if not os.path.exists(self.w(name)):
            raise SystemExit("Brak %s" % self.w(name))
        with open(self.w(name)) as f:
            return json.load(f)

    def save(self, name, data, indent=1):
        with open(self.w(name), "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
        return self.w(name)

    # ---------- nagrania i rolki ----------
    def rec(self, r):
        if r not in self.cfg["recordings"]:
            raise SystemExit("Nie ma nagrania %s w %s (są: %s)" % (r, self.cfg_name, ", ".join(self.cfg["recordings"])))
        return self.cfg["recordings"][r]

    def recs(self, only=None):
        """nagrania, które mają rolki"""
        have = {r["rec"] for r in self.reels()}
        return [r for r in self.cfg["recordings"] if r in have and (not only or r == only)]

    def reels(self, rec=None, ids=None):
        return [r for r in self.load("reels.json")["reels"] if (not rec or r["rec"] == rec) and (not ids or r["id"] in ids)]

    def mix(self, rec):
        return self.m("Audio", self.rec(rec)["mix"])

    def rate(self, rec):
        """klatki na sekundę kamer nagrania jako ułamek; starsze joby bez "fps" przy plikach: 30000/1001"""
        F = {f.get("fps") or "30000/1001" for f in self.rec(rec).get("files", [])} or {"30000/1001"}
        if len(F) > 1:
            raise SystemExit("%s: kamery mają różne klatki na sekundę (%s), przekonwertuj je do jednej wartości" % (rec, ", ".join(sorted(F))))
        return Fraction(F.pop())

    def camera_name(self, rec, version):
        return "%s - kamera 9x16 - v%d.mov" % (self.rec(rec)["label"], version)

    def src(self, rec, version):
        return self.load("%s_src_v%d.json" % (rec, version))

    # ---------- wygląd: design system joba ----------
    def look(self):
        """{"ds", "title", "logo", "name_tag", "reels"}: plansza, logo, podpis i liczby kadru oraz cięcia.
        Źródło: "style" z work/reels.json (nazwa design systemu z rodziny joba albo same zmiany pól planszy), potem styl tytułów
        szkicu (review/titles.json), na końcu design system joba. Czytanie planszy jest to samo co na szkicu (vsp_review.title_style)."""
        if self._look is None:
            import vsp_review
            own = json.load(open(self.w("reels.json"))).get("style") if os.path.exists(self.w("reels.json")) else None
            saved = lambda f: vsplib.load_json(os.path.join(self.dir, "review", f), {}).get("style")
            given = own or saved("titles.json") or saved("hooks.json")   # hooks.json: vsp review JOB hooks --style
            if isinstance(given, str):
                if not vsplib.ds_exists(given) or not vsp_review.same_family(self.job, given):
                    raise SystemExit("style: %s nie jest design systemem z rodziny joba (%s)" % (given, self.job.get("design_system")))
                ds = vsplib.load_ds(given)
            else:
                ds = vsplib.job_ds(self.job) if vsplib.is_no_ds(self.job) or self.job.get("design_system") else {}
            has = bool(ds.get("title")) or isinstance(given, dict)
            self._look = {"ds": ds, "title": vsp_review.title_style(self.job, given) if has else None, "logo": ds.get("logo"),
                          "name_tag": ds.get("name_tag"), "reels": dict(vsplib.config()["reels"], **(ds.get("reels") or {}))}
        return self._look

    def ds_file(self, path):
        """plik design systemu: w nim, potem w rodzicu"""
        ds = self.look()["ds"]
        for d in [ds.get("_dir")] + ([vsplib.ds_dir(ds["extends"])] if ds.get("extends") else []):
            if d and os.path.exists(os.path.join(d, path)):
                return os.path.join(d, path)
        raise SystemExit("Design system %s: brak pliku %s" % (ds.get("_name"), path))


def ids(s):
    return set(s.split(",")) if s else None


def pcm(buf, ch):
    """bajty PCM 24 bit -> mono float (średnia kanałów)"""
    import numpy as np
    d = np.frombuffer(buf, np.uint8).reshape(-1, ch, 3)
    return (d[..., 0].astype(np.int32) | (d[..., 1].astype(np.int32) << 8) | (d[..., 2].astype(np.int8).astype(np.int32) << 16)).mean(1) / 8388608.


class Mix:
    """Miks WAV 24 bit: wycinki w sekundach."""

    def __init__(self, path):
        self.w = wave.open(path, "rb")
        self.sr, self.ch = self.w.getframerate(), self.w.getnchannels()
        if self.w.getsampwidth() != 3:
            raise SystemExit("%s: potrzebny WAV 24 bit (robi go krok setup)" % path)

    def mono(self, a, b):
        self.w.setpos(max(0, int(a * self.sr)))
        return pcm(self.w.readframes(int((b - a) * self.sr)), self.ch)
