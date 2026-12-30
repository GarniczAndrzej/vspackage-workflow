"""Plik kamery 9:16 z kawałków (RL16): jeden nieruchomy kadr na osobę w całej rolce (X = średnia ze wszystkich pozycji jej
twarzy), wspólna linia oczu, zbliżenia wokół tego samego punktu, tylko w "zooms" ("reels.zoom" z design systemu, domyślnie 1,15; "zoom" przy osobie ma pierwszeństwo), dźwięk wprost z miksu z mikrofade 4/6 ms. Między rolkami 1 s czerni (rolki tnie plan).
"end_card" w rolce (sekundy): na końcu tyle czerni i ciszy należy do rolki, pod planszę końcową z vsp graphics.
"centre": "run" w rolce (na życzenie, domyślnie RL16): X liczony osobno dla każdego ciągu ujęć tej samej osoby (zmiana osoby albo skok
w nagraniu o ponad RUN_GAP s zaczyna nowy ciąg), w ciągu dalej nieruchomy; na końcu tabela odchyłek twarzy od środka przed i po.
"x": [[osoba, od, do, X], ...] w rolce: ręczny X (ułamek szerokości) dla ujęć tej osoby z tego miejsca nagrania, np. przebitka na słuchającego.
"track": [[od, do], ...] w rolce (wyjątek na życzenie, domyślnie wyłączone): w ujęciach z tego miejsca nagrania kadr płynnie idzie w osi X za
twarzą; drobne ruchy głowy go nie ruszają (TRACK_DEAD), a bez wychylenia stoi na X osoby jak w pozostałych ujęciach.
"cover": [[od, do, osoba, T], ...] w rolce: przebitka, obraz bez cięcia od T (czas miksu) tej osoby na dźwięku ujęć od-do. Zakrywa cięcia w środku
wypowiedzi, po których ta sama osoba przeskakuje w kadrze; lista takich cięć jest na końcu planu.
"hold": {osoba: linia oczu} w rolce: twarz tej
osoby w każdym ujęciu w tym samym miejscu ekranu (środek, podana linia oczu) i tej samej wielkości; w ujęciu kadr łagodnie idzie za twarzą.
"split" przy nagraniu w recordings.json: rolka zaczyna się split screenem góra/dół, 1080x960 każdy.
{"top": [kamera, x, y, szerokość] (px źródła, stały wycinek planu ogólnego), "bottom": [osoba, wysokość wycinka, linia oczu] (ułamki; X osoby jak w RL16)}.
Trwa pierwsze pytanie i pierwszą odpowiedź; w rolce "split": {"to": s miksu} kończy wcześniej (cięcie na początku słowa), false wyłącza.
"level": true w rolce: kawałki z różnych miejsc nagrania dorównane głośnością do środka rolki (najwyżej o 7 dB); przy workflow Resolve
zostaw bez tego (OG2).
  vsp reels JOB frame REC --version N --plan-only         sam plan i kadry (minuty); potem framecheck i look
  vsp reels JOB frame REC --version N [--from-version K]  render; z K bierze kadry i ujęcia rolek, które się nie zmieniły
Wynik: "<media_dir>/Kamera/<nazwa> - kamera 9x16 - vN.mov", work/<REC>_src_vN.json (rolka -> klatki pliku), work/fix_<REC>_vN.json.
Kolor: LUT wskazany w recordings.json (cams.OSOBA.lut = plik w <job>/luts); bez niego obraz jak z kamery, a HLG z iPhone'a na SDR.
Biblioteka standardowa, ffmpeg, detektor twarzy scripts/vsp_faces.py (ten sam co w vsp check). Klatki na sekundę jak w kamerach."""
import argparse, concurrent.futures as cf, json, math, os, statistics, subprocess, wave
import ep as E, vsp_faces
from ep import vsplib


RUN_GAP = 10.0   # s: dalszy skok w nagraniu to inne ustawienie kamery albo inna poza
RUN_MAX = 6.0   # % szerokości: gdy ujęcie ciągu odstaje bardziej, każdy kawałek tego ciągu dostaje własny X


HOLD_SIGMA = 0.3   # s: wygładzenie drogi kadru w "hold"
TRACK_DEAD, TRACK_SIGMA, TRACK_STEP = 0.04, 0.22, 2   # śledzenie: martwa strefa (część szerokości kadru), wygładzenie (s), klatki między punktami


class Build:
    def __init__(self, ep, rec):
        self.ep, self.rec, self.cfg = ep, rec, ep.rec(rec)
        self.rate = ep.rate(rec); self.fps, self.black = float(self.rate), round(float(self.rate))   # 1 s czerni między rolkami
        self.look = ep.look()["reels"]; self.cams = {}
        files = {f["file"]: f for f in self.cfg.get("files", [])}
        for who, c in self.cfg["cams"].items():   # off i size z listy files, gdy nie ma ich przy osobie
            self.cams[who] = {**files.get(c["file"], {}), **c}
        self.spec = {r["id"]: r for r in ep.reels(rec)}
        words = json.load(open(os.path.join(ep.dir, "transcribe", "words.json")))
        self.wt = sorted((w["start"], w["end"]) for w in words if w["src"] == (self.cfg.get("words") or self.cfg["mix"]))
        self.cache, self.fix, self.eye, self.run_x, self.path_x, self.path_y, self.held = {}, {}, {}, {}, {}, {}, {}

    def path(self, cam):
        return os.path.join(self.ep.cfg["folder"], cam["file"])

    def zoomed(self, r):
        """[(a, b, osoba, z)]: kawałki rolki; zbliżenie tylko w "zooms" (granica w środku kawałka na początku słowa)"""
        out, zooms = [], self.spec[r["id"]].get("zooms", [])
        for a0, b0, who in r["pieces"]:
            cuts = [a0, b0]
            for q in (q for z in zooms for q in z):
                if a0 + 0.35 < q < b0 - 0.35:
                    ws = [w[0] for w in self.wt if a0 + 0.3 < w[0] < b0 - 0.3]
                    cuts.append(min(ws, key=lambda w: abs(w - q)) - 0.03 if ws else q)
            to = (self.split_spec(r["id"]) or {}).get("to")
            if to and a0 + 0.1 < to < b0 - 0.1:   # koniec splitu w środku wypowiedzi
                cuts.append(to)
            cuts = sorted(set(cuts))
            for p, q in zip(cuts, cuts[1:]):
                out.append((p, q, who, self.cams[who].get("zoom", self.look["zoom"]) if any(x <= (p + q) / 2 <= y for x, y in zooms) else 1.0))
        return out

    def plan(self, reels):
        self.jobs, self.reels, pos = [], [], 0
        for r in reels:
            r_in, shots, raw_b = pos, [], None
            for s in self.zoomed(r):
                joined = bool(shots) and abs(s[0] - raw_b) < 0.002   # zmiana planu w środku mowy: granica na siatce klatek, dźwięk bez szwu
                raw_b = s[1]
                a = shots[-1]["_b"] if joined else s[0]
                n = round((s[1] - a) * self.fps)
                if n < 1:
                    continue
                b = a + n / self.fps
                self.jobs.append((a, b, s[2], s[3], r["id"]))
                shots.append({"mix_a": round(a, 3), "mix_b": round(b, 3), "who": s[2], "z": s[3], "src_in": pos, "src_out": pos + n, "joined": joined, "_a": a, "_b": b})
                pos += n
            self.cover(r["id"], shots); self.mark_split(r["id"], shots)
            tail = round(float(self.spec[r["id"]].get("end_card") or 0) * self.fps); pos += tail   # czerń pod planszą końcową
            self.reels.append({"id": r["id"], "tail": tail, "title": self.spec[r["id"]].get("title"), "src_in": r_in, "src_out": pos, "pieces": r["pieces"], "shots": shots})
            pos += self.black
        return pos

    # ---------- split screen na początku ----------
    def split_spec(self, rid):
        own = self.spec[rid].get("split")
        return None if own is False or not (own or self.cfg.get("split")) else {**self.cfg.get("split", {}), **(own or {})}

    def mark_split(self, rid, shots):
        """shot["split"] = True w ujęciach pierwszego pytania i pierwszej odpowiedzi (albo do "to")"""
        sp = self.split_spec(rid)
        if not sp:
            return
        turns, last = 0, None
        for s in shots:
            turns += s["who"] != last; last = s["who"]
            if turns > 2 or sp.get("to") and s["_a"] >= sp["to"] - 0.02 and turns == 2:
                break
            s["split"] = True
        d = sum(s["src_out"] - s["src_in"] for s in shots if s.get("split")) / self.fps
        print("%s: split screen %.2f s%s" % (rid, d, ": UWAGA, długo (zwykle 3-5 s), skróć przez \"split\": {\"to\": s miksu}" if d > 5.5 else ""))

    def split_boxes(self, rid):
        """{"top": [kamera, w, h, x, y], "bottom": [...]}: stałe wycinki 9:8 w px źródła"""
        sp = self.split_spec(rid); cam, x, y, w = sp["top"]; who, k, eye = sp["bottom"]; w = int(w) // 2 * 2
        if (rid, who) not in self.fix:
            raise SystemExit("%s: split: osoby %s nie ma w rolce" % (rid, who))
        (fx, fy), (sw, sh) = self.fix[(rid, who)], self.cams[who]["size"]; h = int(sh * k) // 2 * 2; bw = int(h * 9 / 8) // 2 * 2
        box = lambda W, H, X, Y, S: [W, H, max(0, min(S[0] - W, int(X))), max(0, min(S[1] - H, int(Y)))]
        return {"top": [cam] + box(w, int(w * 8 / 9) // 2 * 2, x, y, self.cams[cam]["size"]), "bottom": [who] + box(bw, h, fx * sw - bw / 2, fy * sh - h * eye, (sw, sh))}

    def split_cmd(self, boxes, t):
        """(wejścia ffmpeg, filtr do [v]) splitu od czasu miksu t"""
        inp, vf = [], []
        for k, (who, w, h, x, y) in enumerate((boxes["top"], boxes["bottom"])):
            inp += [*E.HW, "-ss", "%.3f" % (t + self.cams[who]["off"]), "-i", self.path(self.cams[who])]
            vf.append("[%d:v]crop=%d:%d:%d:%d,scale=1080:960:flags=lanczos,%sscale=out_color_matrix=bt709:out_range=tv,format=yuv420p10le,setpts=PTS-STARTPTS[s%d]" % (k, w, h, x, y, self.lut(who), k))
        return inp, ";".join(vf) + ";[s0][s1]vstack,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709,setsar=1[v]"

    def cover(self, rid, shots):
        """"cover": obraz ujęć od-do z jednego, nieprzerwanego ujęcia innej (albo tej samej) osoby; dźwięk i długości bez zmian"""
        base = len(self.jobs) - len(shots)
        for a, b, who, t in self.spec[rid].get("cover", []):
            ks = [k for k, s in enumerate(shots) if a <= (s["_a"] + s["_b"]) / 2 <= b]
            if not ks or ks != list(range(ks[0], ks[-1] + 1)):
                raise SystemExit("%s: cover %s-%s nie trafia w kolejne ujęcia" % (rid, a, b))
            for k in ks:
                q = t + (shots[k]["src_in"] - shots[ks[0]]["src_in"]) / self.fps; n = shots[k]["src_out"] - shots[k]["src_in"]
                self.jobs[base + k] = (q, q + n / self.fps, who, self.jobs[base + k][3], rid)
                shots[k].update(who=who, pic=q)

    def jumps(self):
        """cięcia, po których ta sama osoba zostaje w kadrze, a obraz przeskakuje: do obejrzenia i zakrycia przez "cover" """
        for p, j, s in zip(self.jobs, self.jobs[1:], [s for r in self.reels for s in r["shots"]][1:]):
            if not s.get("split") and p[4] == j[4] and p[2] == j[2] and abs(j[0] - p[1]) > 0.01:
                (w, _, x0, _), (_, _, x1, _) = self.crop(p), self.crop(j)
                print("PRZESKOK %s %-8s w %.2f s pliku: ta sama osoba po cięciu%s" % (j[4], j[2], s["src_in"] / self.fps, ", kadr przesunięty o %.0f%% szerokości" % (100 * abs(x1 - x0) / w) if x0 != x1 else ""))

    # ---------- kadr: jeden punkt i linia oczu na (rolka, osoba) ----------
    def points(self, path, ts, sel=None):
        """[(t, x, y)]: x to połowa drogi między oczami a środkiem głowy, y linia oczu (ułamki kadru); klatki bez twarzy wypadają.
        Same oczy dawały głowę z boku, gdy osoba patrzy w bok."""
        xs = []
        M = vsp_faces.measure(path, ts)
        if M is None:
            raise SystemExit("Nie działa pomiar twarzy w %s (scripts/eyes.swift, potrzebny Mac ze swiftc)" % path)
        for t, fs in zip(ts, M):
            if sel is not None:   # plan ogólny: twarz najbliżej "pick", inne osoby się nie liczą
                fs = [q for q in fs if q[0] < sel < q[2] or abs((q[0] + q[2]) / 2 - sel) < 0.03]
            if fs:
                f0 = min(fs, key=lambda q: abs((q[0] + q[2]) / 2 - sel)) if sel is not None else max(fs, key=lambda q: q[2] - q[0])
                xs.append((t, (f0[4] + f0[6]) / 2, f0[5]))
        return xs

    def face(self, cam, t0, t1, n=3):
        """Punkt twarzy (x, y): mediana z n klatek; None bez twarzy."""
        xs = self.points(self.path(cam), [t0 + (t1 - t0) * (k + 0.5) / n for k in range(n)], cam.get("pick"))
        return (statistics.median(p[1] for p in xs), statistics.median(p[2] for p in xs)) if xs else None

    def fix_point(self, key):
        rid, who = key; cam = self.cams[who]
        if cam.get("point"):   # zmierzony raz (profil: detektor nie zawsze go łapie)
            return key, tuple(cam["point"])
        pts = []
        for a, b, w, _, r in self.jobs:
            if (r, w) == key:
                t, k = a + cam["off"], (cam["file"], int((a + cam["off"]) // 6))
                if k not in self.cache:
                    self.cache[k] = self.face(cam, t, max(b + cam["off"], t + 1.5)) or (cam.get("x", 0.5), cam.get("y", 0.4))
                pts.append(self.cache[k])
        return key, (statistics.median(p[0] for p in pts), statistics.median(p[1] for p in pts))

    def frames(self, old):
        """Kadry: z poprzedniej wersji (old) tam, gdzie rolka ma wszystkie osoby, reszta z pomiaru."""
        need = sorted({(j[4], j[2]) for j in self.jobs})
        keep = {r for r in {k[0] for k in need} if all("%s %s" % k in old for k in need if k[0] == r)}
        for k in need:   # nowa "eye_line" rolki: stary kadr już nie pasuje, liczymy od nowa
            line = self.spec[k[0]].get("eye_line")
            if k[0] in keep and line and not line[0] - 0.0005 <= old["%s %s" % k][2] <= line[1] + 0.0005:
                keep.discard(k[0])
        for k in need:
            if k[0] in keep:
                v = old["%s %s" % k]; self.fix[k], self.eye[k] = tuple(v[:2]), tuple(v[2:])
        new = [k for k in need if k[0] not in keep]
        if not new:
            return
        vsp_faces.eyes_bin()   # kompilacja raz, przed wątkami
        with cf.ThreadPoolExecutor(4) as ex:
            self.fix.update(ex.map(self.fix_point, new))
        for key in new:
            rid, who = key
            own = self.spec[rid].get("face", {}).get(who)   # ręczny punkt z reels.json: [x, y], null = z pomiaru
            if own:
                self.fix[key] = tuple(o if o is not None else f for o, f in zip(own, self.fix[key]))
        for rid in {k[0] for k in new}:   # jedna linia oczu na rolkę przy najmniejszym bazowym powiększeniu
            who = [k[1] for k in new if k[0] == rid]

            def scale(w, e):
                fy, c = self.fix[(rid, w)][1], self.cams[w].get("crop_h", 1.0)
                return max(1.0, c * e / fy, c * (1 - e) / (1 - fy))
            lo, hi, best = self.spec[rid].get("eye_line") or self.look["eye_line"]   # rolka może mieć własną linię oczu
            e = min((x / 1000 for x in range(round(lo * 1000), round(hi * 1000) + 1)), key=lambda x: max(scale(w, x) for w in who) + 0.02 * abs(x - best))
            for w in who:
                self.eye[(rid, w)] = (e, scale(w, e) * 1.002)

    def centre(self):
        """X kadru: średnia ze wszystkich pozycji twarzy osoby w rolce (klatka co 0,2 s, ujęcia ważone czasem), ten sam w każdym ujęciu
        i zbliżeniu.
        "point" z recordings.json i ręczny "face" z reels.json mają pierwszeństwo."""
        def one(j):
            c = self.cams[j[2]]; t0, d = j[0] + c["off"], j[1] - j[0]; n = max(3, round(d / 0.2))
            return [p[1] for p in self.points(self.path(c), [t0 + d * (k + 0.5) / n for k in range(n)], c.get("pick"))]
        manual = lambda rid, who: self.cams[who].get("point") or (self.spec[rid].get("face", {}).get(who) or [None])[0] is not None
        J = [j for j in self.jobs if not manual(j[4], j[2])]
        vsp_faces.eyes_bin(); acc, seen = {}, {}
        with cf.ThreadPoolExecutor(6) as ex:
            for j, xs in zip(J, ex.map(one, J)):
                if xs:
                    seen[j] = (statistics.mean(xs), j[1] - j[0])
                    acc.setdefault((j[4], j[2]), []).append((statistics.mean(xs), j[1] - j[0]))
        for key in sorted({(j[4], j[2]) for j in J}):
            if key in acc:
                self.fix[key] = (sum(x * d for x, d in acc[key]) / sum(d for _, d in acc[key]), self.fix[key][1])
            else:
                print("BEZ POMIARU twarzy (oceń okiem):", *key)
        for j in self.jobs:   # ręczny X fragmentu
            for who, a, b, x in self.spec[j[4]].get("x", []):
                if who == j[2] and a <= (j[0] + j[1]) / 2 <= b:
                    self.run_x[j] = x
        self.runs([j for j in self.jobs if self.spec[j[4]].get("centre") == "run" and not manual(j[4], j[2])], seen)

    def runs(self, J, seen):
        """"centre": "run": jeden X na ciąg ujęć tej samej osoby (średnia ważona czasem) zamiast jednego na całą rolkę"""
        groups = []
        for j in J:
            p = groups[-1][-1] if groups else None
            if p and p[2] == j[2] and p[4] == j[4] and -0.01 <= j[0] - p[1] <= RUN_GAP:
                groups[-1].append(j)
            else:
                groups.append([j])
        old, k = {j: self.crop(j) for j in J}, 0
        off = lambda j, c: 100 * ((seen[j][0] * self.cams[j[2]]["size"][0] - c[2]) / c[0] - 0.5)
        while k < len(groups):
            g = groups[k]; m = [seen[j] for j in g if j in seen]; k += 1
            if m:
                x = sum(a * d for a, d in m) / sum(d for _, d in m); self.run_x.update((j, x) for j in g)
                if any(q[0] - p[1] > 0.01 for p, q in zip(g, g[1:])) and any(abs(off(j, self.crop(j))) > RUN_MAX for j in g if j in seen):   # osoba przesunęła się między kawałkami
                    k -= 1; groups[k:k + 1] = [[j] for j in g]
        for n, g in enumerate(groups, 1):
            for j in g:
                if j not in seen:
                    print("BEZ POMIARU twarzy (oceń okiem): ciąg %d, %s, %.2f s" % (n, j[2], j[0])); continue
                a, b = off(j, old[j]), off(j, self.crop(j))
                print("ciąg %2d  %-8s %9.2f s  %4.1f s  przed %+6.1f%%  po %+5.1f%%%s" % (n, j[2], j[0], j[1] - j[0], a, b, "  ODSTAJE" if abs(b) > RUN_MAX else ""))

    def hold(self):
        """"hold": kadr na ujęcie z wielkości twarzy (mediana szerokości), droga X i Y z pomiaru co TRACK_STEP klatek, wygładzona prostą lokalną"""
        J = [j for j in self.jobs if j[2] in self.spec[j[4]].get("hold", {})]
        if not J:
            return

        def one(j):
            c = self.cams[j[2]]; n = round((j[1] - j[0]) * self.fps); ts = [j[0] + c["off"] + k / self.fps for k in range(0, n, TRACK_STEP)]
            fs = [(t, max(f, key=lambda q: q[2] - q[0])) for t, f in zip(ts, vsp_faces.measure(self.path(c), ts)) if f]
            if len(fs) < 0.7 * len(ts):
                raise SystemExit("hold: za mało klatek z twarzą: %s %.2f s" % (j[2], j[0]))
            return [(t - c["off"] - j[0], (f[4] + f[6]) / 2, f[5]) for t, f in fs], statistics.median(f[2] - f[0] for _, f in fs)
        with cf.ThreadPoolExecutor(4) as ex:
            M = dict(zip(J, ex.map(one, J)))

        def smooth(pts, t, i):   # prosta dopasowana wagami Gaussa: na początku i końcu ujęcia nie ciągnie do środka
            w = [math.exp(-((p[0] - t) / HOLD_SIGMA) ** 2 / 2) for p in pts]; W = sum(w)
            mt, mv = sum(a * p[0] for a, p in zip(w, pts)) / W, sum(a * p[i] for a, p in zip(w, pts)) / W
            d = sum(a * (p[0] - mt) ** 2 for a, p in zip(w, pts))
            return mv + (sum(a * (p[0] - mt) * (p[i] - mv) for a, p in zip(w, pts)) / d * (t - mt) if d > 1e-9 else 0)
        for key in {(j[4], j[2]) for j in J}:
            mine = [j for j in J if (j[4], j[2]) == key]; e, (sw, sh) = float(self.spec[key[0]]["hold"][key[1]]), self.cams[key[1]]["size"]; P = {}
            for j in mine:
                n = round((j[1] - j[0]) * self.fps); P[j] = [(smooth(M[j][0], k / self.fps, 1), smooth(M[j][0], k / self.fps, 2)) for k in range(0, n + TRACK_STEP, TRACK_STEP)]
            wide = max(M[j][1] for j in mine); fit = lambda y: min(y / e, (1 - y) / (1 - e))
            c0 = min(statistics.quantiles([fit(y) for _, y in P[j]], n=10)[1] * wide / M[j][1] for j in mine)   # najwyżej 10-20% klatek ujęcia przy krawędzi obrazu
            for j in mine:
                ch = int(min(1.0, c0 * M[j][1] / wide) * sh) // 2 * 2; cw = int(ch * 9 / 16) // 2 * 2
                X = [max(0, min(sw - cw, x * sw - cw / 2)) for x, _ in P[j]]; Y = [max(0, min(sh - ch, y * sh - ch * e)) for _, y in P[j]]
                self.held[j] = (cw, ch, int(X[0]), int(Y[0])); self.path_x[j] = [round(x - int(X[0]), 1) for x in X]; self.path_y[j] = [round(y - int(Y[0]), 1) for y in Y]
                print("hold %s %8.2f s: kadr %dx%d, ruch X %.1f%%, Y %.1f%% kadru, najszybciej %.2f%% na klatkę" % (j[2], j[0], cw, ch, 100 * (max(X) - min(X)) / cw,
                      100 * (max(Y) - min(Y)) / ch, 100 * max(abs(b - a) for a, b in zip(X, X[1:])) / TRACK_STEP / cw))

    def crop(self, job):
        if job in self.held:
            return self.held[job]
        _, _, who, z, rid = job; cam = self.cams[who]; (fx, fy), (e, z0), (sw, sh) = self.fix[(rid, who)], self.eye[(rid, who)], cam["size"]
        fx = self.run_x.get(job, fx)
        dx = cam.get("dx", 0) if cam.get("point") else 0   # przesunięcie tylko przy stałym punkcie: pomiar ma już środek głowy
        ch = int(sh * cam.get("crop_h", 1.0) / (z * z0)) // 2 * 2; cw = int(ch * 9 / 16) // 2 * 2
        x = max(0, min(sw - cw, int((fx + dx) * sw - cw / 2)))
        return cw, ch, x, max(0, min(sh - ch, int(fy * sh - ch * e))) if ch < sh else 0

    def track(self):
        """"track": przesunięcie X kadru co TRACK_STEP klatek (piksele kamery): odchyłka twarzy od środka ponad martwą strefę, wygładzona Gaussem"""
        for j in self.jobs:
            if not any(a <= (j[0] + j[1]) / 2 <= b for a, b in self.spec[j[4]].get("track", [])):
                continue
            c, (cw, _, x0, _) = self.cams[j[2]], self.crop(j); n = round((j[1] - j[0]) * self.fps); ks = list(range(0, n + TRACK_STEP, TRACK_STEP))
            pts = [(t - c["off"], x * c["size"][0] - x0 - cw / 2) for t, x, _ in
                   self.points(self.path(c), [j[0] + c["off"] + min(k, n - 1) / self.fps for k in ks], c.get("pick"))]
            if len(pts) < 0.7 * len(ks):
                print("BEZ ŚLEDZENIA (za mało klatek z twarzą): %s %.2f s" % (j[2], j[0])); continue
            dead = TRACK_DEAD * cw; soft = [(t, math.copysign(max(0.0, abs(d) - dead), d)) for t, d in pts]; out = []
            for k in ks:
                w = [(math.exp(-((j[0] + k / self.fps - t) / TRACK_SIGMA) ** 2 / 2), d) for t, d in soft]
                out.append(round(max(-x0, min(c["size"][0] - cw - x0, sum(a * d for a, d in w) / sum(a for a, _ in w))), 1))
            self.path_x[j] = out
            at = lambda t: out[min(len(out) - 1, round((t - j[0]) * self.fps / TRACK_STEP))]
            print("śledzenie %s %.2f s: kadr od %+.1f%% do %+.1f%% szerokości, twarz od środka przed %.1f%%, po %.1f%%, najszybciej %.1f%% na klatkę" % (
                j[2], j[0], 100 * min(out) / cw, 100 * max(out) / cw, 100 * max(abs(d) for _, d in pts) / cw, 100 * max(abs(d - at(t)) for t, d in pts) / cw,
                100 * max(abs(q - p) for p, q in zip(out, out[1:])) / TRACK_STEP / cw))

    def crop_x(self, job, x, path=None):
        """X (albo Y z "hold") w filtrze crop: liczba albo wyrażenie po numerze klatki (śledzenie, odcinki proste między punktami)"""
        T = (self.path_x if path is None else path).get(job)
        if not T:
            return str(x)
        return "'%.1f%s'" % (x + T[0], "".join("%+.3f*clip(n-%d,0,%d)" % ((q - p) / TRACK_STEP, k * TRACK_STEP, TRACK_STEP) for k, (p, q) in enumerate(zip(T, T[1:]))))

    def lut(self, who):
        """fragment filtra ffmpeg z kolorem kamery: LUT z <job>/luts, bez niego HLG na SDR albo nic"""
        if not self.cams[who].get("lut"):
            hlg = vsplib.hlg_vf(self.path(self.cams[who]), self.ep.w("luts"))
            return hlg[1:] + "," if hlg else ""
        p = os.path.join(self.ep.dir, "luts", self.cams[who]["lut"])
        if not os.path.exists(p):
            raise SystemExit("Brak LUT-a %s" % p)
        g = float(self.cams[who].get("gain", 1.0))   # ekspozycja przed LUT-em, gdy LUT jest z innej kamery
        return "format=gbrpf32le,%slut3d='%s':interp=tetrahedral," % ("colorchannelmixer=rr=%g:gg=%g:bb=%g," % (g, g, g) if g != 1.0 else "", p)   # jak w v6 i v7

    def render_shot(self, job, out, split=None):
        a, b, who, z, rid = job; cam = self.cams[who]
        if split:
            inp, fc = self.split_cmd(split, a)
            subprocess.run(["ffmpeg", "-v", "error", "-y", *inp, "-filter_complex", fc, "-map", "[v]", "-frames:v", str(round((b - a) * self.fps)), "-r", str(self.rate), "-an",
                            "-c:v", "libx264", "-crf", "15", "-preset", "fast", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv", out], check=True)
            return out
        cw, ch, x, y = self.crop(job); pre = "format=yuv444p10le," if job in self.path_x else ""   # exact tylko w 4:4:4: przy p010 z nieparzystym X zamienia U z V
        vf = (pre + "crop=%d:%d:%s:%s%s,scale=1080:1920:flags=lanczos,%sscale=out_color_matrix=bt709:out_range=tv,format=yuv420p10le,"
              "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709,setsar=1") % (cw, ch, self.crop_x(job, x), self.crop_x(job, y, self.path_y), ":exact=1" if pre else "", self.lut(who))
        subprocess.run(["ffmpeg", "-v", "error", "-y", *E.HW, "-ss", "%.3f" % (a + cam["off"]), "-i", self.path(cam),
                        "-frames:v", str(round((b - a) * self.fps)), "-vf", vf, "-r", str(self.rate), "-an", "-c:v", "libx264", "-crf", "15", "-preset", "fast",
                        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv", out], check=True)
        return out

    def levels(self, r, wi):
        """{pierwsze ujęcie ciągłego kawałka: mnożnik}: głośność mowy kawałka (80. percentyl okien 50 ms) do mediany rolki, +-7 dB"""
        SR, CH, S, L, k = wi.getframerate(), wi.getnchannels(), r["shots"], {}, 0
        while k < len(S):
            m = k + 1
            while m < len(S) and S[m]["joined"]:
                m += 1
            wi.setpos(round(S[k]["_a"] * SR)); b = wi.readframes(round((S[m - 1]["_b"] - S[k]["_a"]) * SR)); w = SR // 20 * CH * 3; E = []
            for o in range(0, len(b) - w + 1, w):
                x = [int.from_bytes(b[q:q + 3], "little", signed=True) for q in range(o, o + w, 3 * CH * 4)]   # co czwarta próbka starcza do pomiaru
                E.append(10 * math.log10(sum(v * v for v in x) / len(x) / 2 ** 46 + 1e-9))
            E.sort(); L[k] = (E[int(0.8 * (len(E) - 1))] if E else None, S[m - 1]["_b"] - S[k]["_a"]); k = m
        V = sorted((v, d) for v, d in L.values() if v is not None); half, mid = sum(d for _, d in V) / 2, None
        for v, d in V:
            half -= d
            if half <= 0:
                mid = v; break
        G = {k: max(-7.0, min(7.0, mid - v)) for k, (v, _) in L.items() if v is not None}
        print(r["id"], "wyrównanie głośności kawałków (dB):", [round(x, 1) for x in G.values()])
        return {k: 10 ** (x / 20) for k, x in G.items()}

    def audio(self, out):
        """Próbki wprost z miksu (24 bit), mikrofade 4/6 ms tylko na prawdziwych cięciach, czerń = cisza."""
        wi = wave.open(self.ep.mix(self.rec), "rb"); SR, CH, SW = wi.getframerate(), wi.getnchannels(), wi.getsampwidth()
        wo = wave.open(out, "wb"); wo.setnchannels(CH); wo.setsampwidth(SW); wo.setframerate(SR)
        at = lambda f: round(f / self.fps * SR)   # próbka dla klatki pliku: długości bez dryfu
        fi, fo = int(0.004 * SR), int(0.006 * SR)
        for r in self.reels:
            k, S = 0, r["shots"]; gain = self.levels(r, wi) if self.spec[r["id"]].get("level") else {}
            while k < len(S):
                m = k + 1
                while m < len(S) and S[m]["joined"]:
                    m += 1
                n = at(S[m - 1]["src_out"]) - at(S[k]["src_in"])
                wi.setpos(round(S[k]["_a"] * SR)); buf = bytearray(wi.readframes(n))
                for q, g in [(q, q / fi) for q in range(fi)] + [(n - 1 - q, q / fo) for q in range(fo)]:
                    for c in range(CH):
                        o = (q * CH + c) * 3
                        buf[o:o + 3] = int(int.from_bytes(buf[o:o + 3], "little", signed=True) * g).to_bytes(3, "little", signed=True)
                if gain.get(k, 1.0) != 1.0:
                    g = gain[k]
                    for o in range(0, len(buf), 3):
                        buf[o:o + 3] = max(-8388608, min(8388607, int(int.from_bytes(buf[o:o + 3], "little", signed=True) * g))).to_bytes(3, "little", signed=True)
                wo.writeframes(bytes(buf)); k = m
            end = r["src_out"] - r.get("tail", 0)
            wo.writeframes(bytes(CH * SW * (at(r["src_out"] + self.black) - at(end))))
        wo.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job"); ap.add_argument("rec"); ap.add_argument("--version", type=int, required=True)
    ap.add_argument("--from-version", type=int); ap.add_argument("--plan-only", action="store_true"); a = ap.parse_args()
    if a.from_version == a.version:
        ap.error("--from-version musi być starsza niż --version (nowe ujęcia nadpisałyby stare)")
    ep = E.Ep(a.job); b = Build(ep, a.rec)
    raw = [w for w in b.cams if not b.cams[w].get("lut")]
    if raw:
        print("UWAGA: bez koloru (brak lut):", ", ".join(raw))
    order = [r["id"] for r in ep.reels(a.rec)]; P = {r["id"]: r for r in ep.load("pieces_%s.json" % a.rec)}
    gone = [i for i in order if i not in P]
    if gone:
        raise SystemExit("Brak kawałków dla %s: vsp reels %s cut" % (", ".join(gone), a.job))
    total = b.plan([P[i] for i in order])
    old, OLD = {}, {}
    key = lambda j: (j[4], j[2], round(j[3], 3), round(j[0], 3), round((j[1] - j[0]) * b.fps))
    if a.from_version:
        old = ep.load("fix_%s_v%d.json" % (a.rec, a.from_version)); k = 0
        for r in ep.src(a.rec, a.from_version)["reels"]:
            for s in r["shots"]:
                OLD[key((s.get("pic", s["_a"]), s.get("pic", s["_a"]) + s["_b"] - s["_a"], s["who"], s["z"], r["id"]))] = (s.get("file"), s.get("crop"), s.get("track"), s.get("track_y"), s.get("split")); k += 1
    b.frames(old); b.centre(); b.track(); b.hold(); b.jumps()
    CR = [list(b.crop(j)) for j in b.jobs]; shots = [s for r in b.reels for s in r["shots"]]
    for s, c, j in zip(shots, CR, b.jobs):
        s["crop"] = c
        if s.get("split"):
            s["split"] = b.split_boxes(j[4])
        if j in b.path_x:
            s["track"] = b.path_x[j]
        if j in b.path_y:
            s["track_y"] = b.path_y[j]
    fixes = {"%s %s" % k: list(b.fix[k] + b.eye[k]) for k in sorted(b.fix)}
    ep.save("fix_%s_v%d.json" % (a.rec, a.version), fixes)
    print({k: [round(x, 3) for x in v] for k, v in fixes.items()}, flush=True)
    out = ep.m("Kamera", ep.camera_name(a.rec, a.version))
    src = {"file": out, "fps": b.fps, "reels": b.reels}
    if a.plan_only:
        print(ep.save("%s_plan_v%d.json" % (a.rec, a.version), src)); return
    if os.path.exists(out):
        raise SystemExit("%s już jest: użyj nowego --version" % out)
    tmp = ep.w("shots", "%s_v%d" % (a.rec, a.version)); os.makedirs(tmp, exist_ok=True)
    SP = dict(zip(b.jobs, (s.get("split") for s in shots)))
    same = lambda j, c: bool(OLD.get(key(j))) and OLD[key(j)][1] == c and OLD[key(j)][2] == b.path_x.get(j) and OLD[key(j)][3] == b.path_y.get(j) and OLD[key(j)][4] == SP[j] and os.path.exists(OLD[key(j)][0] or "")
    fresh = {j[4] for j, c in zip(b.jobs, CR) if not same(j, c)}   # zmieniona rolka cała od nowa
    print("ujęć:", len(b.jobs), "rolki od nowa:", sorted(fresh), flush=True)
    with cf.ThreadPoolExecutor(4) as ex:
        files = list(ex.map(lambda kj: OLD[key(kj[1])][0] if kj[1][4] not in fresh else b.render_shot(kj[1], os.path.join(tmp, "%04d.mov" % kj[0]), SP[kj[1]]), enumerate(b.jobs)))

    def black(n):
        p = os.path.join(tmp, "black%d.mov" % n)
        if not os.path.exists(p):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=1080x1920:r=%s" % b.rate, "-frames:v", str(n),
                            "-c:v", "libx264", "-crf", "15", "-pix_fmt", "yuv420p10le", p], check=True)
        return p
    k = 0
    with open(os.path.join(tmp, "list.txt"), "w") as f:
        for r in b.reels:
            for s in r["shots"]:
                s["file"] = files[k]; f.write("file '%s'\n" % files[k].replace("'", "'\\''")); k += 1
            f.write("file '%s'\n" % black(b.black + r["tail"]).replace("'", "'\\''"))
    b.audio(os.path.join(tmp, "audio.wav"))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", os.path.join(tmp, "list.txt"), "-i", os.path.join(tmp, "audio.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s24le", out], check=True)
    ep.save("%s_src_v%d.json" % (a.rec, a.version), src); print(out, total, "kl.")


if __name__ == "__main__":
    main()
