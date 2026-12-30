"""Stabilizacja "jak ze statywu" przyczepiona do tła + wycięcie postaci. Uruchamiany w ~/.vsp/cv-venv
(OpenCV + numpy) przez `vsp stab` (scripts/vsp_stab.py). Kroki:

    analyze PLATE MATTE_SRC CUTS.json OUT_DIR --tag ad1     ustawienia kamery, transformacje klatek do referencji
    render  PLATE MATTE_SRC OUT_DIR --tag ad1 [--books]     plate stab (ProRes 422 HQ), postać (ProRes 4444 + alfa),
                                                            maska (i książki) w tych samych współrzędnych, hero.json
    check   OUT_DIR --tag ad1                               resztkowy ruch tła w px wyjścia

Zasada: każda klatka rejestrowana bezpośrednio do klatki referencyjnej swojego ustawienia (nie łańcuchem),
cechy SIFT tylko z tła (maska postaci RVM rozszerzona, bez brzegów kadru) jako start, potem gęste ECC (afiniczne)\nna tle obu klatek; ujęcie łączy się z ustawieniem jednym dopasowaniem środek-środek (SIFT + ECC).
Okno kadru stałe na ustawienie: skala jak kadr użytkownika (zoom 1.185 na 9:16), poziomo na średnim środku
bohatera, pionowo na środku; gdy brzeg wyszedłby pusty, okno minimalnie się zmniejsza (zoom) dla całego ustawienia.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
from multiprocessing import Pool

import cv2
import numpy as np

FPS = 25
AS = 0.5            # skala analizy (2560x3840 -> 1280x1920)
OUT_W, OUT_H = 1080, 1920
BASE_ZOOM = 1.185185185  # kadr użytkownika: scaleToFit + zoom 1.185


def probe(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                                   "-show_entries", "stream=width,height,nb_read_packets", "-of", "json", path])
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"], int(s["nb_read_packets"])


def reader(path, start, count, w, h, fmt, ch, bpc=1):
    cmd = ["ffmpeg", "-v", "error"]
    if start:
        cmd += ["-ss", "%.4f" % (start / FPS)]
    cmd += ["-i", path, "-frames:v", str(count)]
    vf = "scale=%d:%d:flags=area" % (w, h)
    if fmt.startswith("rgb"):
        vf += ":in_color_matrix=bt709:in_range=tv"
    cmd += ["-vf", vf, "-f", "rawvideo", "-pix_fmt", fmt, "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=w * h * ch * bpc * 2)
    size = w * h * ch * bpc
    dt = np.uint16 if bpc == 2 else np.uint8
    try:
        for _ in range(count):
            b = p.stdout.read(size)
            if len(b) < size:
                break
            a = np.frombuffer(b, dt).reshape(h, w, ch) if ch > 1 else np.frombuffer(b, dt).reshape(h, w)
            yield a
    finally:
        p.stdout.close()
        p.wait()


def bg_mask(matte, border):
    """Tło = maska postaci < 0.03, postać rozszerzona; bez pasa przy brzegach kadru."""
    m = (matte < 8).astype(np.uint8)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 41))
    m = cv2.erode(m, k)
    m[:border, :] = 0
    m[-border:, :] = 0
    m[:, :border] = 0
    m[:, -border:] = 0
    return m * 255


SIFT = None


def sift():
    global SIFT
    if SIFT is None:
        SIFT = cv2.SIFT_create(nfeatures=6000, contrastThreshold=0.008)
    return SIFT


CLAHE = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 12))


def features(gray, matte):
    """Cechy SIFT tylko z tła; CLAHE wyciąga strukturę z ciemnych zasłon i ściany."""
    return sift().detectAndCompute(CLAHE.apply(gray), bg_mask(matte, 16))


def register(ref, kd):
    """Podobieństwo klatka -> referencja (w skali analizy). Zwraca (A 2x3, inliers, rms) albo (None, 0, 0)."""
    kr, dr = ref
    kf, df = kd
    if df is None or dr is None or len(kf) < 10:
        return None, 0, 0.0
    bf = cv2.BFMatcher(cv2.NORM_L2)
    ms = bf.knnMatch(df, dr, k=2)
    good = [m for m, n in (x for x in ms if len(x) == 2) if m.distance < 0.75 * n.distance]
    if len(good) < 12:
        return None, len(good), 0.0
    src = np.float32([kf[m.queryIdx].pt for m in good])
    dst = np.float32([kr[m.trainIdx].pt for m in good])
    A, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=1.5,
                                         maxIters=5000, confidence=0.999, refineIters=20)
    if A is None:
        return None, 0, 0.0
    inl = inl.ravel().astype(bool)
    pr = src[inl] @ A[:, :2].T + A[:, 2]
    rms = float(np.sqrt(np.mean(np.sum((pr - dst[inl]) ** 2, axis=1)))) if inl.sum() else 0.0
    return A, int(inl.sum()), rms


def prep(gray):
    return cv2.GaussianBlur(CLAHE.apply(gray), (0, 0), 1.2).astype(np.float32)


def refine(ref_p, ref_m, g_p, g_m, A_init):
    """Gęste dopasowanie ECC (afiniczne) klatki do referencji, tylko na tle obu klatek.
    A_init: klatka -> referencja (2x3). Zwraca (A, cc) albo (A_init, 0)."""
    Ai = cv2.invertAffineTransform(np.array(A_init, np.float64)).astype(np.float32)   # ref -> klatka
    h, w = ref_p.shape
    fm = cv2.warpAffine(bg_mask(g_m, 16), np.array(A_init, np.float32), (w, h), flags=cv2.INTER_NEAREST)
    mask = cv2.bitwise_and(bg_mask(ref_m, 16), fm)
    if cv2.countNonZero(mask) < 0.05 * w * h:
        return np.array(A_init), 0.0
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 80, 1e-5)
    try:
        cc, Wm = cv2.findTransformECC(ref_p, g_p, Ai.copy(), cv2.MOTION_AFFINE, crit, mask, 5)
    except cv2.error:
        return np.array(A_init), 0.0
    return cv2.invertAffineTransform(Wm.astype(np.float64)), float(cc)


def phase_init(ref_p, ref_m, g_p, g_m):
    """Translacja klatka -> referencja z korelacji fazowej samego tła (postać wypełniona średnią)."""
    def bg(img, m):
        k = bg_mask(m, 16) > 0
        mu = float(img[k].mean()) if k.any() else float(img.mean())
        out = np.where(k, img, mu).astype(np.float32)
        return out
    h, w = ref_p.shape
    win = cv2.createHanningWindow((w, h), cv2.CV_32F)
    (dx, dy), _ = cv2.phaseCorrelate(bg(g_p, g_m), bg(ref_p, ref_m), win)
    return np.array([[1.0, 0, dx], [0, 1.0, dy]])


def centroid(matte):
    """Środek masy postaci i czubek głowy (x środka głowy, y najwyższego wiersza) w skali analizy."""
    on = matte > 128
    ys, xs = np.nonzero(on)
    if len(xs) < 50:
        return None
    top = int(ys.min())
    hx = np.nonzero(on[top:top + 40].any(axis=0))[0]
    return float(xs.mean()), float(ys.mean()), float(hx.mean()) if len(hx) else float(xs.mean()), float(top)


# ---------------------------------------------------------------- analyze

def _load_ref(plate, msrc, idx, w, h):
    g = next(reader(plate, idx, 1, w, h, "gray", 1))
    m = next(reader(msrc, idx, 1, w, h, "gray", 1))
    return g, m


def _an_chunk(args):
    """Każda klatka rejestrowana bezpośrednio do środkowej klatki swojego ujęcia: SIFT (start) + ECC (dokładnie)."""
    plate, msrc, a, b, w, h, shot_of, mids = args
    refd = {}
    out = []
    last = {}
    for i, (g, m) in enumerate(zip(reader(plate, a, b - a, w, h, "gray", 1), reader(msrc, a, b - a, w, h, "gray", 1))):
        n = a + i
        sh = shot_of[n]
        if sh not in refd:
            rg, rm = _load_ref(plate, msrc, mids[sh], w, h)
            refd[sh] = (features(rg, rm), prep(rg), rm)
        feat, rp, rm = refd[sh]
        if n == mids[sh]:
            A, ninl, rms, cc = np.array([[1.0, 0, 0], [0, 1.0, 0]]), 9999, 0.0, 1.0
        else:
            A0, ninl, rms = register(feat, features(g, m))
            # kilka startów ECC: przy powtarzalnych fałdach zasłon pojedynczy start potrafi utknąć o fałdę obok
            inits = []
            if A0 is not None and ninl >= 8 and 0.9 < math.hypot(A0[0, 0], A0[1, 0]) < 1.1:
                inits.append(A0)
            if sh in last:
                inits.append(last[sh])
            inits.append(np.array([[1.0, 0, 0], [0, 1.0, 0]]))
            gp = prep(g)
            A, cc = inits[0], 0.0
            for A_i in inits:
                A2, c2 = refine(rp, rm, gp, m, A_i)
                if c2 > cc:
                    A, cc = A2, c2
        last[sh] = A
        c = centroid(m)
        out.append({"n": n, "shot": sh, "A_shot": np.array(A).tolist(), "inliers": ninl, "rms": rms, "cc": cc,
                    "hero": c})
    return out


def _compose(L, A):
    """(L o A): najpierw A, potem L; macierze 2x3."""
    L3 = np.vstack([np.array(L), [0, 0, 1]])
    A3 = np.vstack([np.array(A), [0, 0, 1]])
    return (L3 @ A3)[:2]


def analyze(a):
    W, H, N = probe(a.plate)
    w, h = int(W * AS), int(H * AS)
    cuts = json.load(open(a.cuts))[a.tag]["cuts"]
    shots = [(c, (cuts[i + 1] if i + 1 < len(cuts) else N)) for i, c in enumerate(cuts)]
    mids = [(s0 + s1) // 2 for s0, s1 in shots]
    feats, preps, mats = [], [], []
    for mid in mids:
        g, m = _load_ref(a.plate, a.matte, mid, w, h)
        feats.append(features(g, m))
        preps.append(prep(g))
        mats.append(m)
    # ustawienia kamery: ujęcie łączy się z najlepiej pasującym wcześniejszym ujęciem (środek do środka);
    # link = podobieństwo środek ujęcia -> środek ujęcia korzenia ustawienia
    setup_of_shot, link = [], []
    links_log = []
    for i in range(len(shots)):
        best = None
        for j in range(i):
            A, ninl, rms = register(feats[j], feats[i])
            if A is None:
                continue
            sc = math.hypot(A[0, 0], A[1, 0])
            if ninl >= a.min_link and 0.85 < sc < 1.18:
                A2, cc = refine(preps[j], mats[j], preps[i], mats[i], A)
                if cc >= 0.6:
                    A = A2
                score = cc if cc >= a.min_cc else 0
                if score and (best is None or (score, ninl) > (best[4], best[1])):
                    best = (j, ninl, A, rms, score)
        if best is None:
            # bez pewnego SIFT (ciemne, powtarzalne tło): start z korelacji fazowej tła, potem ECC; próg wyższy
            for j in range(i):
                A = phase_init(preps[j], mats[j], preps[i], mats[i])
                A2, cc = refine(preps[j], mats[j], preps[i], mats[i], A)
                sc = math.hypot(A2[0, 0], A2[1, 0])
                if cc >= a.min_cc_phase and 0.9 < sc < 1.1 and (best is None or cc > best[4]):
                    best = (j, 0, A2, 0.0, cc)
        if best is None:
            setup_of_shot.append(max(setup_of_shot, default=-1) + 1)
            link.append(np.array([[1.0, 0, 0], [0, 1.0, 0]]))
            links_log.append({"shot": i, "root": True})
        else:
            j, ninl, A, rms, cc = best
            setup_of_shot.append(setup_of_shot[j])
            link.append(_compose(link[j], A))
            links_log.append({"shot": i, "to": j, "inliers": ninl, "rms": round(rms, 3),
                              "dx": round(float(A[0, 2] / AS), 1), "dy": round(float(A[1, 2] / AS), 1),
                              "scale": round(math.hypot(A[0, 0], A[1, 0]), 4), "cc": round(cc, 3)})
    shot_of = {}
    for k, (s0, s1) in enumerate(shots):
        for n in range(s0, s1):
            shot_of[n] = k
    ncpu = os.cpu_count() or 8
    nch = max(1, min(ncpu, N // 40))
    bounds = [(N * k // nch, N * (k + 1) // nch) for k in range(nch)]
    t0 = time.time()
    with Pool(nch) as pool:
        res = pool.map(_an_chunk, [(a.plate, a.matte, x, y, w, h, shot_of, mids) for x, y in bounds])
    frames = sorted([f for r in res for f in r], key=lambda f: f["n"])
    for f in frames:
        sh = f["shot"]
        f["setup"] = setup_of_shot[sh]
        f["A"] = _compose(link[sh], f["A_shot"]).tolist() if f["A_shot"] is not None else None
    setups = []
    for si in sorted(set(setup_of_shot)):
        sh = [k for k, x in enumerate(setup_of_shot) if x == si]
        setups.append({"ref": mids[sh[0]], "shots": [list(shots[k]) for k in sh]})
    out = {"tag": a.tag, "plate": a.plate, "matte": a.matte, "W": W, "H": H, "N": N, "analysis_scale": AS,
           "shots": shots, "setups": setups, "links": links_log, "frames": frames, "sec": round(time.time() - t0, 1)}
    os.makedirs(a.out, exist_ok=True)
    json.dump(out, open(os.path.join(a.out, "%s_analysis.json" % a.tag), "w"))
    bad = [f["n"] for f in frames if f["A"] is None or f["inliers"] < 40]
    print(json.dumps({"setups": len(setups), "shots_per_setup": [len(s["shots"]) for s in setups], "links": links_log,
                      "n_bad": len(bad), "bad": bad[:30],
                      "median_inliers": float(np.median([f["inliers"] for f in frames])),
                      "median_rms": float(np.median([f["rms"] for f in frames])), "sec": out["sec"]}))


# ---------------------------------------------------------------- solve (wygładzenie + okno)

def _params(A):
    return [A[0][0], A[0][1], A[0][2], A[1][0], A[1][1], A[1][2]]


def _mat(p):
    return np.array([[p[0], p[1], p[2]], [p[3], p[4], p[5]]], np.float64)


def _smooth(vals, sigma):
    if sigma <= 0 or len(vals) < 3:
        return vals
    r = int(math.ceil(3 * sigma))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    pad = np.pad(vals, ((r, r), (0, 0)), mode="edge")
    return np.stack([np.convolve(pad[:, j], k, mode="valid") for j in range(vals.shape[1])], axis=1)


def solve(an, sigma=1.0, margin=4.0, zoom=1.0, head=None):
    """Macierze klatka(pełna rozdz.) -> referencja(pełna rozdz.), wygładzone w obrębie ujęcia; okno na ustawienie."""
    s = an["analysis_scale"]
    W, H = an["W"], an["H"]
    frames = an["frames"]
    P = []
    for f in frames:
        A = f["A"]
        if A is None or f.get("cc", 1.0) < 0.6:
            P.append(None)
            continue
        A = np.array(A)
        sc = math.sqrt(abs(np.linalg.det(A[:, :2])))
        if not 0.85 < sc < 1.15:
            P.append(None)
            continue
        A[:, 2] /= s            # skala analizy -> pełna (afiniczna: tylko translacja się skaluje)
        P.append(_params(A))
    # skoki: klatka, której translacja odstaje o > 12 px od mediany 9 sąsiednich w ujęciu, idzie do interpolacji
    rejected = []
    for (s0, s1) in an["shots"]:
        for i in range(s0, s1):
            if P[i] is None:
                continue
            nb = [P[k] for k in range(max(s0, i - 4), min(s1, i + 5)) if k != i and P[k] is not None]
            if len(nb) >= 4:
                mx, my = np.median([q[2] for q in nb]), np.median([q[5] for q in nb])
                if math.hypot(P[i][2] - mx, P[i][5] - my) > 12:
                    rejected.append(i)
    for i in rejected:
        P[i] = None
    an["_rejected"] = [i for i, p in enumerate(P) if p is None]
    # dziury: interpolacja liniowa z sąsiadów w ujęciu
    for (s0, s1) in an["shots"]:
        idx = list(range(s0, s1))
        good = [i for i in idx if P[i] is not None]
        if not good:
            for i in idx:
                P[i] = [1, 0, 0, 0, 1, 0]
            continue
        for i in idx:
            if P[i] is None:
                lo = max([g for g in good if g < i], default=None)
                hi = min([g for g in good if g > i], default=None)
                if lo is None:
                    P[i] = list(P[hi])
                elif hi is None:
                    P[i] = list(P[lo])
                else:
                    t = (i - lo) / (hi - lo)
                    P[i] = [P[lo][k] * (1 - t) + P[hi][k] * t for k in range(6)]
    P = np.array(P, np.float64)
    for (s0, s1) in an["shots"]:
        P[s0:s1] = _smooth(P[s0:s1], sigma)
    M = [_mat(p) for p in P]
    Mi = np.array([cv2.invertAffineTransform(m) for m in M])      # referencja -> klatka
    ww, wh = OUT_W / (OUT_H / H * BASE_ZOOM), OUT_H / (OUT_H / H * BASE_ZOOM)
    # wysokość głowy w kadrze użytkownika (okno na środku źródła): cel dla wszystkich ustawień
    tops = [f["hero"][3] / s for f in frames if f["hero"]]
    head_out = (float(np.median(tops)) - (H / 2 - wh / 2)) * OUT_H / wh if tops else 0.12 * OUT_H
    if head is not None:   # czubek głowy na tej wysokości wyjścia (ułamek H), np. 0.09: postać niżej w kadrze
        head_out = head * OUT_H
    info = []
    for si, st in enumerate(an["setups"]):
        ns = np.array([n for (a0, a1) in st["shots"] for n in range(a0, a1)])
        hx, ht = [], []
        for n in ns:
            c = frames[n]["hero"]
            if c is None:
                continue
            p = M[n] @ np.array([c[0] / s, c[1] / s, 1.0])
            q = M[n] @ np.array([c[2] / s, c[3] / s, 1.0])
            hx.append(0.5 * (p[0] + q[0]))      # oś głowa-tułów
            ht.append(q[1])
        info.append({"ns": ns, "hx": float(np.median(hx)) if hx else W / 2, "ht": float(np.median(ht)) if ht else None})

    def feasible(ns, z, cx, cy):
        hw, hh = ww / z / 2, wh / z / 2
        C = np.array([[cx - hw, cy - hh, 1], [cx + hw, cy - hh, 1], [cx - hw, cy + hh, 1], [cx + hw, cy + hh, 1]])
        q = np.einsum("nij,kj->nki", Mi[ns], C)
        return (q[..., 0].min() >= margin and q[..., 1].min() >= margin and q[..., 0].max() <= W - margin
                and q[..., 1].max() <= H - margin)

    def want(it, z):
        wz = wh / z
        cy = it["ht"] + wz / 2 - head_out * wz / OUT_H if it["ht"] is not None else H / 2
        return it["hx"], cy

    def place(it, z):
        """Najbliższy środkowi bohatera środek okna bez pustych brzegów (siatka co 4 px, do 320 px)."""
        cx0, cy0 = want(it, z)
        best = None
        for r in range(0, 321, 4):
            for dx in range(-r, r + 1, 4):
                for dy in (range(-r, r + 1, 4) if abs(dx) == r else (-r, r)):
                    if feasible(it["ns"], z, cx0 + dx, cy0 + dy):
                        d = math.hypot(dx, 1.5 * dy)
                        if best is None or d < best[0]:
                            best = (d, cx0 + dx, cy0 + dy)
            if best is not None and best[0] <= r:
                break
        return best

    # jedna skala na cały materiał: najmniejszy zoom, przy którym każde ustawienie ma okno bez pustych brzegów
    z = zoom
    while z < 1.6 and any(place(it, z) is None for it in info):
        z += 0.01
    setups = []
    for si, (st, it) in enumerate(zip(an["setups"], info)):
        pl = place(it, z) or (None, it["hx"], H / 2)
        cx0, cy0 = want(it, z)
        setups.append({"setup": si, "ref": st["ref"], "hero_x_ref": round(it["hx"], 1), "head_top_ref": it["ht"],
                       "cx": round(pl[1], 1), "cy": round(pl[2], 1), "shift_from_hero": [round(pl[1] - cx0, 1), round(pl[2] - cy0, 1)],
                       "zoom": round(z, 4), "zoom_vs_user": round(z, 4), "window": [ww / z, wh / z],
                       "frames": [int(it["ns"].min()), int(it["ns"].max()) + 1], "shots": st["shots"]})
    return M, setups


# ---------------------------------------------------------------- render

def _enc(path, fmt, w, h, vcodec_args):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", fmt, "-s", "%dx%d" % (w, h), "-r", str(FPS),
           "-i", "-"] + vcodec_args + [path]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


PRORES_HQ = ["-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "prores_ks", "-profile:v", "3",
             "-pix_fmt", "yuv422p10le", "-vendor", "apl0", "-colorspace", "bt709", "-color_primaries", "bt709",
             "-color_trc", "bt709"]
PRORES_4444 = ["-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "prores_ks", "-profile:v", "4444",
               "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", "-vendor", "apl0", "-colorspace", "bt709",
               "-color_primaries", "bt709", "-color_trc", "bt709"]
GRAY_MOV = ["-c:v", "libx264", "-preset", "medium", "-crf", "10", "-pix_fmt", "yuv420p", "-tune", "grain"]


def books_mask(rgb8, matte8, chin=None):
    """Jaskrawa czerwień okładek w obrębie postaci (ręce), bez kanapy (ciemna czerwień), skóry i ust (nasycenie
    i jasność niższe: pomiar ad1 - okładki S ~211 V ~231, twarz S ~140 V ~155) i bez niczego powyżej brody.
    Czarne "5" i napisy okładki: ciemne piksele wewnątrz otoczki czerwieni."""
    hsv = cv2.cvtColor(rgb8, cv2.COLOR_RGB2HSV)
    hch, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    hue = (hch <= 9) | (hch >= 172)
    # jasna czerwień okładki; rozmyta w ruchu ma niższe nasycenie (S ~150), ale zostaje bardzo jasna (V ~235)
    red = (hue & (((s >= 175) & (v >= 150)) | ((s >= 115) & (v >= 205)))).astype(np.uint8)
    person = cv2.dilate((matte8 > 100).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
    m = red & person
    if chin is not None:
        m[:max(0, chin + 15)] = 0
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21)))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    # okładka: czerwień + czarne "5" i napisy (ciemne piksele wewnątrz otoczki czerwieni); jasny sweter i skóra
    # w otoczce (gdy stos i książka w drugiej ręce się stykają) zostają poza maską
    dark = (v < 95).astype(np.uint8)
    keep = np.zeros_like(m)
    for c in cnts:
        if cv2.contourArea(c) < 4000:
            continue
        one = np.zeros_like(m)
        cv2.fillPoly(one, [c], 1)
        near = cv2.dilate(one, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (91, 91)))
        hull = np.zeros_like(m)
        cv2.fillPoly(hull, [cv2.convexHull(c)], 1)
        comp = one | (dark & (near | hull) & person)
        ccs, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        big = max(ccs, key=cv2.contourArea)
        h2 = cv2.convexHull(big)
        if cv2.contourArea(h2) <= 1.2 * cv2.contourArea(big):     # pojedyncza książka albo sam stos: prostokąt
            cv2.fillPoly(comp, [h2], 1)
        keep |= comp
    keep = cv2.morphologyEx(keep, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    keep = cv2.morphologyEx(keep, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    cc2, _ = cv2.findContours(keep, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    keep = np.zeros_like(m)
    cv2.fillPoly(keep, [c for c in cc2 if cv2.contourArea(c) >= 4000], 1)
    return cv2.GaussianBlur(keep * 255, (5, 5), 0)


def hero_stats(m):
    on = m > 128
    ys, xs = np.nonzero(on)
    if len(xs) < 100:
        return None
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    rows = on.sum(axis=1)
    top = y0
    # szerokość głowy: mediana szerokości w pasie 8-14% wysokości kadru od czubka
    band = rows[top + 40: top + 140]
    hw = float(np.median(band)) if len(band) else 150.0
    # broda / szyja: najwęższy wiersz między czubek+0,9 hw a czubek+2,2 hw
    a, b = int(top + 0.9 * hw), int(min(len(rows) - 1, top + 2.2 * hw))
    chin = int(a + np.argmin(rows[a:b])) if b > a else int(top + 1.4 * hw)
    head_cols = np.nonzero(on[top + 40: top + 140].any(axis=0))[0]
    head_cx = float(head_cols.mean()) if len(head_cols) else float(xs.mean())
    return {"bbox": [x0, y0, x1, y1], "cx": round(float(xs.mean()), 1), "cy": round(float(ys.mean()), 1),
            "head_top": top, "chin": chin, "head_cx": round(head_cx, 1), "head_w": round(hw, 1)}


def _render_chunk(args):
    (plate, msrc, a, b, W, H, Ms, wins, outs, books) = args
    encs = {
        "stab": _enc(outs["stab"], "rgb48le", OUT_W, OUT_H, PRORES_HQ),
        "cut": _enc(outs["cut"], "rgba64le", OUT_W, OUT_H, PRORES_4444),
        "matte": _enc(outs["matte"], "gray", OUT_W, OUT_H, GRAY_MOV),
    }
    if books:
        encs["books"] = _enc(outs["books"], "gray", OUT_W, OUT_H, GRAY_MOV)
    stats = []
    W2, H2 = OUT_W * 2, OUT_H * 2
    for i, (img, mt) in enumerate(zip(reader(plate, a, b - a, W, H, "rgb48le", 3, 2),
                                      reader(msrc, a, b - a, W, H, "gray", 1))):
        n = a + i
        cx, cy, ww, wh = wins[n]
        sx = W2 / ww
        T = np.array([[sx, 0, -(cx - ww / 2) * sx], [0, sx, -(cy - wh / 2) * sx], [0, 0, 1.0]])
        A = np.vstack([np.array(Ms[n]), [0, 0, 1]])
        F = (T @ A)[:2]
        big = cv2.warpAffine(img, F, (W2, H2), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        out = cv2.resize(big, (OUT_W, OUT_H), interpolation=cv2.INTER_AREA)
        mb = cv2.warpAffine(mt, F, (W2, H2), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        mo = cv2.resize(mb, (OUT_W, OUT_H), interpolation=cv2.INTER_AREA)
        encs["stab"].stdin.write(out.tobytes())
        al = mo.astype(np.uint32) * 257
        pre = (out.astype(np.uint32) * al[..., None] // 65535).astype(np.uint16)   # premultiplied
        rgba = np.dstack([pre, al.astype(np.uint16)])
        encs["cut"].stdin.write(rgba.tobytes())
        encs["matte"].stdin.write(mo.tobytes())
        st = hero_stats(mo) or {}
        st["n"] = n
        if books:
            o8 = (out >> 8).astype(np.uint8)
            bm = books_mask(o8, mo, st.get("chin"))
            encs["books"].stdin.write(bm.tobytes())
            ys, xs = np.nonzero(bm > 128)
            st["books_bbox"] = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if len(xs) > 200 else None
        stats.append(st)
    for e in encs.values():
        e.stdin.close()
        e.wait()
    return stats


def render(a):
    an = json.load(open(os.path.join(a.out, "%s_analysis.json" % a.tag)))
    W, H, N = an["W"], an["H"], an["N"]
    M, setups = solve(an, sigma=a.sigma, zoom=a.zoom, head=a.head)
    wins = [None] * N
    for st in setups:
        for (s0, s1) in st["shots"]:
            for n in range(s0, s1):
                wins[n] = (st["cx"], st["cy"], st["window"][0], st["window"][1])
    work = os.path.abspath(os.path.join(a.out, "work", a.tag))
    os.makedirs(work, exist_ok=True)
    ncpu = os.cpu_count() or 8
    nch = max(1, min(a.jobs or max(2, ncpu // 2), N // 30))
    bounds = [(N * k // nch, N * (k + 1) // nch) for k in range(nch)]
    tasks = []
    for k, (x, y) in enumerate(bounds):
        outs = {kk: os.path.join(work, "%s_%02d.mov" % (kk, k)) for kk in ("stab", "cut", "matte", "books")}
        tasks.append((a.plate, a.matte, x, y, W, H, [m.tolist() for m in M], wins, outs, a.books))
    t0 = time.time()
    with Pool(nch) as pool:
        res = pool.map(_render_chunk, tasks)
    stats = [s for r in res for s in r]
    finals = {"stab": a.stab_out, "cut": a.cut_out, "matte": a.matte_out}
    if a.books:
        finals["books"] = a.books_out
    for kk, dst in finals.items():
        lst = os.path.join(work, "%s.txt" % kk)
        with open(lst, "w") as f:
            for t in tasks:
                f.write("file '%s'\n" % t[8][kk])
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy",
                        dst + ".part.mov"], check=True)
        os.replace(dst + ".part.mov", dst)
    sol = {"tag": a.tag, "frames": N, "out": [OUT_W, OUT_H], "base_window": [OUT_W / (OUT_H / H * BASE_ZOOM),
                                                                            OUT_H / (OUT_H / H * BASE_ZOOM)],
           "setups": setups, "sigma": a.sigma, "zoom_min": a.zoom, "head": a.head, "per_frame": stats, "sec": round(time.time() - t0, 1),
           "files": finals}
    json.dump(sol, open(os.path.join(a.out, "%s_solve.json" % a.tag), "w"))
    print(json.dumps({"setups": [{k: v for k, v in s.items() if k != "shots"} for s in setups], "sec": sol["sec"]}))


# ---------------------------------------------------------------- check

def _check_chunk(args):
    stab, matte, a, b, refs_of = args
    w, h = OUT_W // 2, OUT_H // 2
    lk = dict(winSize=(31, 31), maxLevel=3, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
    cache = {}
    out = []
    prev = None
    for i, (g, m) in enumerate(zip(reader(stab, a, b - a, w, h, "gray", 1), reader(matte, a, b - a, w, h, "gray", 1))):
        n = a + i
        r = refs_of[n]
        if r not in cache:
            rg = next(reader(stab, r, 1, w, h, "gray", 1))
            rm = next(reader(matte, r, 1, w, h, "gray", 1))
            msk = bg_mask(rm, 12)
            pts = cv2.goodFeaturesToTrack(rg, 600, 0.01, 10, mask=msk)
            cache[r] = (rg, pts)
        rg, pts = cache[r]
        bgm = bg_mask(m, 12)
        p1, st, _ = cv2.calcOpticalFlowPyrLK(rg, g, pts, None, **lk)
        ok = st.ravel() == 1
        p0, p1 = pts.reshape(-1, 2)[ok], p1.reshape(-1, 2)[ok]
        keep = bgm[np.clip(p1[:, 1].astype(int), 0, h - 1), np.clip(p1[:, 0].astype(int), 0, w - 1)] > 0
        d = (p1 - p0)[keep] * 2   # px wyjścia (1080x1920)
        dv = np.median(d, axis=0) if len(d) else np.array([np.nan, np.nan])
        out.append({"n": n, "ref": r, "dx": float(dv[0]), "dy": float(dv[1]), "pts": int(len(d))})
    return out


def check(a):
    sol = json.load(open(os.path.join(a.out, "%s_solve.json" % a.tag)))
    N = sol["frames"]
    refs_of = {}
    # ruch kamery widać tylko w obrębie ujęcia (między ujęciami jest cięcie): odniesienie = środek ujęcia
    for st in sol["setups"]:
        for (s0, s1) in st["shots"]:
            for n in range(s0, s1):
                refs_of[n] = (s0 + s1) // 2
    ncpu = os.cpu_count() or 8
    nch = max(1, min(ncpu, N // 40))
    bounds = [(N * k // nch, N * (k + 1) // nch) for k in range(nch)]
    with Pool(nch) as pool:
        res = pool.map(_check_chunk, [(sol["files"]["stab"], sol["files"]["matte"], x, y, refs_of) for x, y in bounds])
    rows = sorted([r for x in res for r in x], key=lambda r: r["n"])
    mag = np.array([math.hypot(r["dx"], r["dy"]) for r in rows if not math.isnan(r["dx"])])
    jit = []
    for r0, r1 in zip(rows, rows[1:]):
        if r0["ref"] == r1["ref"] and not math.isnan(r0["dx"]) and not math.isnan(r1["dx"]):
            jit.append(math.hypot(r1["dx"] - r0["dx"], r1["dy"] - r0["dy"]))
    rep = {"tag": a.tag, "drift_to_ref_mean_px": round(float(mag.mean()), 3), "drift_p95_px": round(float(np.percentile(mag, 95)), 3),
           "drift_max_px": round(float(mag.max()), 3), "jitter_mean_px": round(float(np.mean(jit)), 3),
           "jitter_p95_px": round(float(np.percentile(jit, 95)), 3),
           "worst": sorted(rows, key=lambda r: -math.hypot(r["dx"], r["dy"]) if not math.isnan(r["dx"]) else 0)[:8]}
    json.dump({"summary": rep, "rows": rows}, open(os.path.join(a.out, "%s_check.json" % a.tag), "w"))
    print(json.dumps(rep))


def _books_chunk(args):
    stab, matte, a, b, chins, out = args
    enc = _enc(out, "gray", OUT_W, OUT_H, GRAY_MOV)
    boxes = []
    for i, (rgb, m) in enumerate(zip(reader(stab, a, b - a, OUT_W, OUT_H, "rgb24", 3),
                                     reader(matte, a, b - a, OUT_W, OUT_H, "gray", 1))):
        bm = books_mask(rgb, m, chins[a + i])
        enc.stdin.write(bm.tobytes())
        ys, xs = np.nonzero(bm > 128)
        boxes.append([int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if len(xs) > 200 else None)
    enc.stdin.close()
    enc.wait()
    return boxes


def books_cmd(a):
    """Tylko maska książek od nowa, z gotowego plate'u stab i maski (bez ponownego renderu)."""
    path = os.path.join(a.out, "%s_solve.json" % a.tag)
    sol = json.load(open(path))
    N = sol["frames"]
    chins = [pf.get("chin") for pf in sol["per_frame"]]
    work = os.path.abspath(os.path.join(a.out, "work", a.tag))
    os.makedirs(work, exist_ok=True)
    nch = max(1, min(os.cpu_count() or 8, N // 40))
    bounds = [(N * k // nch, N * (k + 1) // nch) for k in range(nch)]
    parts = [os.path.join(work, "books_%02d.mov" % k) for k in range(nch)]
    with Pool(nch) as pool:
        res = pool.map(_books_chunk, [(sol["files"]["stab"], sol["files"]["matte"], x, y, chins, p)
                                      for (x, y), p in zip(bounds, parts)])
    boxes = [b for r in res for b in r]
    lst = os.path.join(work, "books.txt")
    with open(lst, "w") as f:
        f.writelines("file '%s'\n" % p for p in parts)
    dst = sol["files"].get("books") or os.path.join(a.out, "%s_books.mov" % a.tag)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", dst + ".part.mov"],
                   check=True)
    os.replace(dst + ".part.mov", dst)
    for pf, bx in zip(sol["per_frame"], boxes):
        pf["books_bbox"] = bx
    sol["files"]["books"] = dst
    json.dump(sol, open(path, "w"))
    print(json.dumps({"frames": len(boxes), "with_books": sum(1 for b in boxes if b)}))


def solve_cmd(a):
    an = json.load(open(os.path.join(a.out, "%s_analysis.json" % a.tag)))
    M, setups = solve(an, sigma=a.sigma, zoom=a.zoom, head=a.head)
    for st in setups:
        print(json.dumps({k: v for k, v in st.items() if k != "shots"}))
    print("odrzucone klatki (interpolacja):", an.get("_rejected"))


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("analyze")
    p.add_argument("plate"), p.add_argument("matte"), p.add_argument("cuts"), p.add_argument("out")
    p.add_argument("--tag", required=True)
    p.add_argument("--min-link", type=int, default=12)
    p.add_argument("--min-cc", type=float, default=0.95)
    p.add_argument("--min-cc-phase", type=float, default=0.95)
    p = sp.add_parser("render")
    p.add_argument("plate"), p.add_argument("matte"), p.add_argument("out")
    p.add_argument("--tag", required=True)
    p.add_argument("--zoom", type=float, default=1.0)
    p.add_argument("--head", type=float, default=None)
    p.add_argument("--sigma", type=float, default=1.0)
    p.add_argument("--jobs", type=int, default=0)
    p.add_argument("--books", action="store_true")
    p.add_argument("--stab-out", required=True), p.add_argument("--cut-out", required=True)
    p.add_argument("--matte-out", required=True), p.add_argument("--books-out", default="")
    p = sp.add_parser("solve")
    p.add_argument("out")
    p.add_argument("--tag", required=True)
    p.add_argument("--zoom", type=float, default=1.0)
    p.add_argument("--head", type=float, default=None)
    p.add_argument("--sigma", type=float, default=1.0)
    p = sp.add_parser("books")
    p.add_argument("out")
    p.add_argument("--tag", required=True)
    p = sp.add_parser("check")
    p.add_argument("out")
    p.add_argument("--tag", required=True)
    a = ap.parse_args()
    {"analyze": analyze, "render": render, "check": check, "solve": solve_cmd, "books": books_cmd}[a.cmd](a)


if __name__ == "__main__":
    main()
