"""Maska postaci Robust Video Matting (rvm_resnet50) dla pokolorowanego plate'u.

Uruchamiany w ~/.vsp/whisperx-venv (torch + MPS) przez `vsp stab` (scripts/vsp_stab.py):

    python matte_worker.py PLATE.mov OUT.mkv --cuts 0,20,72 [--ratio 0.15] [--start N --count M]

Czyta klatki przez ffmpeg (rgb24), stan rekurencyjny RVM zeruje na każdym cięciu (--cuts: numery klatek
plate'u, od których zaczyna się nowe ujęcie), zapisuje alfę w pełnej rozdzielczości jako FFV1 gray (bezstratnie).
Model: ~/.vsp/models/rvm_resnet50.pth, kod: ~/.vsp/models/rvm-src (GitHub PeterL1n/RobustVideoMatting, GPL-3.0).
"""
import argparse
import json
import os
import subprocess
import sys
import time

import numpy as np
import torch

MODELS = os.path.expanduser("~/.vsp/models")
sys.path.insert(0, os.path.join(MODELS, "rvm-src"))
from model import MattingNetwork  # noqa: E402


def probe(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                   "stream=width,height", "-of", "json", path])
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plate")
    ap.add_argument("out")
    ap.add_argument("--cuts", default="0")
    ap.add_argument("--ratio", type=float, default=0.15)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--count", type=int, default=0)
    a = ap.parse_args()
    w, h = probe(a.plate)
    cuts = set(int(x) for x in a.cuts.split(",") if x != "")
    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    net = MattingNetwork("resnet50").eval().to(dev)
    net.load_state_dict(torch.load(os.path.join(MODELS, "rvm_resnet50.pth"), map_location=dev))
    cmd = ["ffmpeg", "-v", "error"]
    if a.start:
        cmd += ["-ss", "%.4f" % (a.start / 25.0)]
    cmd += ["-i", a.plate]
    if a.count:
        cmd += ["-frames:v", str(a.count)]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    dec = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=w * h * 3 * 2)
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "%dx%d" % (w, h),
                            "-r", "25", "-i", "-", "-c:v", "ffv1", "-level", "3", "-threads", "4", a.out],
                           stdin=subprocess.PIPE)
    rec = [None] * 4
    n = a.start
    t0 = time.time()
    fsize = w * h * 3
    with torch.no_grad():
        while True:
            buf = dec.stdout.read(fsize)
            if len(buf) < fsize:
                break
            if n in cuts:
                rec = [None] * 4
            src = torch.from_numpy(np.frombuffer(buf, np.uint8).reshape(h, w, 3)).to(dev)
            src = src.permute(2, 0, 1).unsqueeze(0).float().div_(255)
            fgr, pha, *rec = net(src, *rec, downsample_ratio=a.ratio)
            out = pha[0, 0].mul(255).round().clamp(0, 255).byte().cpu().numpy()
            enc.stdin.write(out.tobytes())
            n += 1
            if (n - a.start) % 100 == 0:
                print("matte %d kl. %.2f kl./s" % (n - a.start, (n - a.start) / (time.time() - t0)), flush=True)
    enc.stdin.close()
    enc.wait()
    dec.wait()
    print(json.dumps({"frames": n - a.start, "sec": round(time.time() - t0, 1)}))


if __name__ == "__main__":
    main()
