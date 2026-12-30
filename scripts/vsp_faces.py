"""The only face detector of vsp: Apple Vision (scripts/eyes.swift), built once into ~/.vsp/bin/eyes.
Used by the framing (`vsp reels`, scripts/reels/frame.py) and by the check after the render (`vsp check`), so both measure
the same point. VSP_EYES = another program with the same output (tests outside a Mac)."""
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


def eyes_bin():
    """Path of the detector, None when it cannot be built here."""
    if os.environ.get("VSP_EYES"):
        return os.environ["VSP_EYES"]
    src, b = os.path.join(HERE, "eyes.swift"), os.path.expanduser("~/.vsp/bin/eyes")
    if not os.path.exists(b) or os.path.getmtime(b) < os.path.getmtime(src):
        os.makedirs(os.path.dirname(b), exist_ok=True)
        try:
            subprocess.run(["swiftc", "-O", "-suppress-warnings", src, "-o", b], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            return None
    return b


def measure(path, ts):
    """[[face]] in the order of ts, face = (x0, y0, x1, y1, x between the eyes, y of the eyes, x of the head), fractions of
    the frame (top = 0); a frame without a face is an empty list. None without a detector or when it fails."""
    b = eyes_bin()
    if not b:
        return None
    r = subprocess.run([b, path] + ["%.3f" % t for t in ts], capture_output=True, text=True)
    if r.returncode:
        return None
    return [[tuple(float(x) for x in q.split(",")) for q in line.split()[1:]] for line in r.stdout.strip("\n").split("\n")]
