"""vsp render: finished material without Resolve (workflow hyperframes or editor), for the review page.

  vsp render JOB [--only m01,m02] [--kbps 20000] [--no-covers | --covers-only] [--no-check]
  vsp render JOB --hook-b [--only m01] [--board m01=FILE]   only the second file of a reel, with hook B (vsp_hooks.py)

Renders every material of review/render_request.json (vsp review JOB plan) with ffmpeg, frame for frame on the
timeline after readback (`vsp readback JOB --from-plan`: the cut plan is the timeline):
  V1  the source pieces of the cut plan (webinar with webcams: the speaking person's webcam), filling the frame
  V2  zooms from zooms/plan.json (punch and push around the eyes, the same rectangle Resolve's dynamic zoom gets)
  V3  stocks from ai/plan.json (filling the frame)
  V4+ graphics pieces (graphics/render.json, HyperFrames ProRes 4444 with alpha), captions shadow and captions
      (captions/render.json), in the order of the Resolve tracks (config.json resolve_tracks)
  A   the source sound, SFX and music from sound/plan.json, mixed and mastered:
      music MUSIC_UNDER dB under the speech (integrated loudness, EBU R128), SFX SFX_OVER_MUSIC dB over the music (their max
      momentary loudness), then the
      material is normalized in two passes (loudnorm, linear) to TARGET_LUFS with a true peak of TARGET_TP
Extra layers (`layers/extra.json`, written by other tools: split screen, hook card
and logos, the reframed wide shot, the split's SFX): {"video": [{"track": N, "file", "rec_in", "frames", "file_in"?}],
"audio": [{"file", "start", "end"}]} in timeline frames / seconds; video files fill the frame (alpha kept), on track N
in the order of the Resolve tracks.
extra.json may also carry "grade" and "lut" (a .cube for V1, before the design system's) and "frames": [{"rec_in", "rec_out",
"zoom", "pan"}] in timeline frames: V1 framed like Resolve's Zoom/Pan there (source fitted to the frame width, zoom,
Pan in timeline pixels; e.g. a wide shot of a 16:9 camera in a 9:16 reel), else V1 fills the frame.
extra.json "speed": V1 and A1 are built at timeline speed and played that much faster (atempo keeps the pitch); every material
keeps its start and ends earlier; all layer plans (captions, graphics, zooms, sound, extra video/audio) are already in
the fast time (converted once, e.g. jobs/.../work/speed.py), so graphics and captions render in natural tempo;
extra.json "frames" stays in base frames.
A LUT from the design system (system.json "render": {"lut": "file.cube"}) goes on V1 and gets the source as shot;
without a LUT or a grade, iPhone HLG sources (V1 and stocks) are converted to SDR BT.709 (vsplib.hlg_vf).
Speed and size: base parts
ultrafast, the material x264 veryfast CRF 23 with a bitrate cap (about 8 Mb/s at 1080x1920), AAC 192k.
Graphics pieces with blend "screen" (on PRZEJŚCIA) are added to the picture in screen mode, like Resolve's
Composite Mode; other blend modes and the cover layers are plain overlays.
Sound items (sound/plan.json, extra.json "audio") may carry "gain_db" (added to the automatic level: music louder under
an end card, a flash SFX that has to be heard), "rise_db" (music grows by that many dB over the item), "fade_in" and "fade_out" in seconds; several music items with their own
"start", "end" and "offset" make music that stops on a cut and comes back on a beat.
sound/plan.json "voice": [{"start", "end", "file"}] with "file" plays that finished voice (e.g. from Fairlight) instead
of the source's, as loud as the source; without "file" it puts VOICE_CHAIN (low cut, EQ, de-esser, compressor) on the speech of the
materials in that stretch, at the same loudness as before; off without it and when vsp mix is on (extra.json "mix"). "mix": true with "file" = the finished mix (voice, music, SFX, e.g. after the
MASTER track in Fairlight): plays as it is, no other sound items are added; the final -14 LUFS stays. Any change of the
sound items needs a new mix file.
Size: render_request.json "size" (vsp review JOB plan): long form is rendered for the review at 720 px on the short
side, everything else at the timeline's size; the layers are scaled to it, Pan of extra.json "frames" too. The master
(`vsp review JOB plan --master`, after the user's accept) is at the timeline's size.
Draft: only V1 with its framing, zooms and color, and the speech at TARGET_LUFS, at
720 px on the short side, straight to review/renders/vN/<mNN>.mp4; no captions, graphics, stocks, SFX, music or cover
layers. The page draws the titles over it. "layers" (plan --draft --layers, or "draft": {"layers": true} in the design system):
with captions, the layers of extra.json without the hook board (the page draws the title in its place) and the full mix (vsp mix).
Output: <media_dir>/Render/<mNN> vN <name>.mov (H.264 20 000 kb/s, PCM 24-bit 48 kHz; the master: <mNN> master <name>.mov)
and review/renders/vN/result.json (master: review/renders/master/result.json) for `vsp review JOB build`. Cover layers: next to the render also review/renders/vN/covers/<mNN>-*.mp4 - the picture
without layers (only under the layers, the rest black) and every layer as colour on black next to its matte; the
review page puts a frame together from them. --covers-only: only these files, for materials already rendered in this
version from the same plans; --no-covers: without them (then vsp check cannot see the layers).
<mNN>-clean.mp4 there is the picture without layers, for vsp check, which runs after the render. Workflow editor: the user takes the layer files from <media_dir> into their editor; this render
is the reference for the review.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402
import vsp_check  # noqa: E402
import vsp_hooks  # noqa: E402
import vsp_mix  # noqa: E402
import vsp_review  # noqa: E402


TARGET_LUFS, TARGET_TP, TARGET_LRA = -14.0, -1.0, 11.0   # YouTube
# final file: H.264 in .mov, 20 000 kb/s, sound PCM 24-bit 48 kHz
VIDEO_KBPS, AUDIO_CODEC, OUT_EXT = 20000, "pcm_s24le", ".mov"
VOICE_CHAIN = ("highpass=f=80,equalizer=f=260:t=q:w=1.1:g=-2,equalizer=f=3600:t=q:w=0.9:g=1.5,deesser=i=0.25:m=0.4:f=0.5,"
               "acompressor=threshold=-26dB:ratio=3:attack=8:release=140:knee=6:detection=rms")   # like a Fairlight dialogue channel
MUSIC_UNDER, SFX_OVER_MUSIC = 18.0, 3.0   # music: dB under the speech's integrated loudness; SFX: the loudest moment
# (max momentary loudness, 400 ms) this many dB over the music
_LUFS = {}


def lufs(path, start=None, dur=None):
    """Integrated loudness (EBU R128) of a file or a part of it, None when silent or unreadable; cached."""
    key = (path, start, dur)
    if key not in _LUFS:
        cmd = ["ffmpeg", "-nostats", "-hide_banner"] + (["-ss", "%.3f" % start] if start is not None else []) + ["-i", path] + \
              (["-t", "%.3f" % dur] if dur is not None else []) + ["-vn", "-af", "ebur128", "-f", "null", "-"]
        err = subprocess.run(cmd, capture_output=True, text=True).stderr
        m = re.findall(r"^\s+I:\s+(-?[\d.]+) LUFS", err, flags=re.M)
        v = float(m[-1]) if m else None
        _LUFS[key] = v if v is not None and v > -70 else None
    return _LUFS[key]


def voice_chain(path):
    """VOICE_CHAIN for the speech of one material, brought back to its own loudness, so the music level still fits."""
    a = lufs(path)
    err = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-i", path, "-vn", "-af", VOICE_CHAIN + ",ebur128", "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.findall(r"^\s+I:\s+(-?[\d.]+) LUFS", err, flags=re.M)
    b = float(m[-1]) if m else None
    return VOICE_CHAIN + (",volume=%.2fdB" % (a - b) if a is not None and b is not None and b > -70 else "")


def max_momentary(path):
    """The loudest momentary loudness (LUFS, 400 ms window) of a file; cached."""
    key = ("M", path)
    if key not in _LUFS:
        out = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-i", path, "-vn", "-af",
                              "ebur128=metadata=1,ametadata=print:key=lavfi.r128.M:file=-", "-f", "null", "-"],
                             capture_output=True, text=True).stdout
        ms = [float(x) for x in re.findall(r"lavfi\.r128\.M=(-?[\d.]+)", out)]
        _LUFS[key] = max(ms) if ms and max(ms) > -70 else None
    return _LUFS[key]


def mix_gain(it, f, speech):
    """dB for a music or SFX input: music MUSIC_UNDER dB under the speech, SFX (its loudest moment) SFX_OVER_MUSIC
    dB over the music."""
    if speech is None:
        return 0.0
    if it["kind"] == "music":
        own = lufs(f)
        return 0.0 if own is None else max(-40.0, min(12.0, speech - MUSIC_UNDER - own))
    own = max_momentary(f)
    return 0.0 if own is None else max(-40.0, min(6.0, speech - MUSIC_UNDER + SFX_OVER_MUSIC - own))


def master(path, codec=(AUDIO_CODEC,)):
    """Two-pass loudnorm of the material's sound to TARGET_LUFS / TARGET_TP, picture copied."""
    af = "loudnorm=I=%s:TP=%s:LRA=%s" % (TARGET_LUFS, TARGET_TP, TARGET_LRA)
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn", "-af", af + ":print_format=json", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    js = err[err.rfind("{"):err.rfind("}") + 1]
    d = json.loads(js)
    af2 = "%s:measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true" % (
        af, d["input_i"], d["input_tp"], d["input_lra"], d["input_thresh"], d["target_offset"])
    tmp = path + ".master" + os.path.splitext(path)[1]
    up = 0.0
    for _ in range(3):   # the limiter takes some loudness away: make it up until the file is within 0.2 LU of the target
        run(["ffmpeg", "-v", "error", "-y", "-i", path, "-map", "0:v", "-map", "0:a", "-map_chapters", "-1", "-c:v", "copy",
             "-af", af2 + ",volume=%.2fdB,alimiter=limit=0.84:level=false:attack=1:release=50,aresample=48000" % up,
             "-c:a", *codec, "-movflags", "+faststart", tmp])
        _LUFS.clear()
        got = lufs(tmp)
        if got is None or abs(TARGET_LUFS - got) <= 0.2 or up >= 3:
            break
        up += TARGET_LUFS - got
    os.replace(tmp, path)
    return lufs(path)


def load(job, *parts):
    p = os.path.join(job["_dir"], *parts)
    return vsplib.load_json(p) if os.path.exists(p) else None


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("ffmpeg: %s\n%s" % (" ".join(cmd[:12]), r.stderr[-2000:]))


def fill(W, H):
    return "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,setsar=1" % (W, H, W, H)


def framed(W, H, f):
    """Resolve's Zoom/Pan: the source fitted to the frame width, times zoom, moved by Pan (timeline px); cut from the
    source first, scaled after."""
    z, pan = float(f.get("zoom") or 1.0), "%.3f" % float(f.get("pan") or 0.0)
    if f.get("track"):   # [[t s from the stretch's start, pan], ...]: Pan follows the face, linear between keys
        keys = [[k[0] - float(f.get("t0") or 0), k[1]] for k in f["track"]]
        pan = "%.3f" % keys[-1][1]
        for (ta, pa), (tb, pb) in reversed(list(zip(keys, keys[1:]))):
            pan = "if(lt(t,%.4f),%.3f+(%.3f)*(t-%.4f)/%.4f,%s)" % (tb, pa, pb - pa, ta, max(1e-3, tb - ta), pan)
        pan = "if(lt(t,%.4f),%.3f,%s)" % (keys[0][0], keys[0][1], pan)
    cw, ch = "trunc(iw/%.5f/2)*2" % z, "trunc(min(ih,%d*iw/(%d*%.5f))/2)*2" % (H, W, z)
    x = "max(0,min(iw-%s,(iw-%s)/2-(%s)*iw/(%d*%.5f)))" % (cw, cw, pan, W, z)
    return "crop=w='%s':h='%s':x='%s':y='(ih-%s)/2',scale=%d:%d:flags=bicubic,setsar=1" % (cw, ch, x, ch, W, H)


# Every part of the base leaves in one colour format: sources mix SDR, iPhone HLG and full range, and a change of
# frame parameters in the middle of the base makes ffmpeg rebuild the filter graph, which drops the overlays that
# were waiting (graphics after that moment went missing). HLG sources (iPhone) go to SDR through vsplib.hlg_vf, a
# generated 3D LUT with a highlight roll-off (this ffmpeg has no zscale; Resolve's LUT "HLG to Gamma 2.4" blows it
# out), after the crop to the frame so the LUT works on the small picture. Not under a grade LUT on V1: those are
# measured from the source as ffmpeg reads it (wo_lut.py), HLG included.
UNIFORM_VF = ",scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
UNIFORM_OUT = ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]


def ease(u, kind):
    if kind == "linear":
        return u
    if kind == "in":
        return "(%s)*(%s)" % (u, u)
    if kind == "expo-out":   # strong start, very soft landing
        return "((1-pow(2,-10*(%s)))/0.999023)" % u
    if kind == "expo-in-out":   # slow, very fast through the middle, slow
        return "if(lt(%s,0.5),(pow(2,20*(%s)-10)-0.000977)/1.998047,(2-pow(2,10-20*(%s))-0.000977)/1.998047)" % (u, u, u)
    if kind == "out":
        return "(1-(1-(%s))*(1-(%s)))" % (u, u)
    return "((%s)*(%s)*(3-2*(%s)))" % (u, u, u)


def zoom_expr(items, t0):
    """(Z, X, Y) ffmpeg expressions of t (material seconds): zoom factor and the crop's top-left as fractions of the
    scaled frame, from the zoom items (dz_params: rectangle of size s around the eyes)."""
    z, cx, cy = "1", "0.5", "0.5"
    for it in sorted(items, key=lambda i: i["start"], reverse=True):
        ex, ey = it.get("eyes") or [0.5, 0.5]
        a, b = it["start"] - t0, it["end"] - t0
        if it["kind"] == "push":
            s0, s1 = 1.0 / float(it.get("from", 1.0)), 1.0 / float(it.get("to", 1.1))
            u = "clip((t-%.4f)/%.4f,0,1)" % (a, max(1e-3, b - a))
            s = "(%.6f+(%.6f)*%s)" % (s0, s1 - s0, ease(u, it.get("ease", "in-out")))
        else:
            s = "%.6f" % (1.0 / float(it.get("scale", 1.2)))
        on = "between(t,%.4f,%.4f)" % (a, b - 1e-4)
        # max(1, ...): "expo-in-out" starts a hair below 0, the frame came out 2 px too small and the first frame after the
        # cut had a green line at the top
        z = "if(%s,max(1,1/%s),%s)" % (on, s, z)
        # centre of the rectangle (fraction of the frame): eyes stay where they are
        cx = "if(%s,%.6f+(%.6f)*(1-%s),%s)" % (on, 0.5, ex - 0.5, s, cx)
        cy = "if(%s,%.6f+(%.6f)*(1-%s),%s)" % (on, 0.5, ey - 0.5, s, cy)
    return z, cx, cy


def source_paths(job, s):
    src = vsplib.source_of(job, s["src"])
    vpath, voff = vsplib.media_file(job, src)
    apath = src.get("path") or vpath
    return src, vpath, voff, apath


def voice_pan(job, path):
    """job "voice_channel" left | right: that one channel of the speech in the middle (a recorder's stereo mix can have one
    channel out of phase)."""
    c = {"left": 0, "right": 1}.get(job.get("voice_channel"))
    if c is None or vsplib.audio_channels(path) < 2:
        return ""
    return "pan=stereo|c0=c%d|c1=c%d," % (c, c)


def base_parts(job, segs, m, W, H, fps, tmp, lut, frames=(), grade="", picture=True):
    """V1 and A1 of one material as two files (video-only and audio-only), exactly m's frames long; picture=False: only A1."""
    vparts, aparts = [], []
    pos = m["rec_in"]
    for s in segs:
        if s["rec_out"] <= m["rec_in"] or s["rec_in"] >= m["rec_out"]:
            continue
        if s["rec_in"] > pos:   # a hole: black and silence
            n = s["rec_in"] - pos
            vparts.append(("black", n))
            aparts.append(("silence", n))
        src, vpath, voff, apath = source_paths(job, s)
        n = s["rec_out"] - s["rec_in"]
        t_in = s["src_in"] / float(s["src_fps"])
        pieces = s.get("video") or [{"src_in": s["src_in"], "src_out": s["src_out"], "rec_in": s["rec_in"], "rec_out": s["rec_out"]}]
        for p in pieces:
            path = vpath
            if p.get("clip"):
                cam = next((c for c in src.get("speakers") or [] if os.path.basename(c["path"]) == p["clip"]), None)
                path = cam["path"] if cam else vpath
            t0p = p["src_in"] / float(s["src_fps"]) - (0 if p.get("clip") else voff)
            cuts = sorted({p["rec_in"], p["rec_out"]} | {x for f in frames for x in (f["rec_in"], f["rec_out"])
                                                       if p["rec_in"] < x < p["rec_out"]})
            for a, b in zip(cuts, cuts[1:]):   # a reframed stretch (extra.json "frames") is a part of its own
                f = next((f for f in frames if f["rec_in"] <= a < f["rec_out"]), None)
                if f and f.get("track"):   # the part's own t starts at 0: shift the stretch's keys to it
                    f = dict(f, t0=(a - f["rec_in"]) / float(fps))
                left = (p["src_out"] - p["src_in"] - 0.5) / float(s["src_fps"]) - (a - p["rec_in"]) / float(fps)
                vparts.append(("src", b - a, path, t0p + (a - p["rec_in"]) / float(fps), f, left))
        aparts.append(("src", n, apath, t_in))
        pos = s["rec_out"]
    if pos < m["rec_out"]:
        vparts.append(("black", m["rec_out"] - pos))
        aparts.append(("silence", m["rec_out"] - pos))
    vf_l = ("lut3d=file='%s'," % lut.replace("'", "\\'")) if lut else ""
    lut_dir = os.path.dirname(tmp)   # review/tmp: the generated HLG LUT is kept between renders
    cmds, vlist, alist = [], [], []
    for k, p in enumerate(vparts if picture else []):
        out = os.path.join(tmp, "v%03d.mp4" % k)
        if p[0] == "black":
            cmds.append(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=%dx%d:r=%s" % (W, H, fps), "-frames:v", str(p[1]),
                         "-vf", UNIFORM_VF[1:], "-c:v", "libx264", "-crf", "14", "-preset", "ultrafast", "-pix_fmt", "yuv420p"] + UNIFORM_OUT + [out])
        else:
            # only this piece of the source: "fps" rounds to the nearest frame, so without the limit the last frame could be
            # the one after the piece (black between the reels of a camera file); the piece's last frame is held instead. Not -t:
            # it counts from the first decoded frame, not from -ss, and lets one frame more through
            # 2 ms earlier: 2335 / 29.97 rounds to just after the frame's own time, the seek then lost that frame and the whole
            # reel's picture ran one frame ahead of its sound and boards 
            cmds.append(["ffmpeg", "-v", "error", "-y", "-ss", "%.4f" % max(0.0, p[3] - 0.002), "-i", p[2], "-an", "-vf",
                         "trim=end=%.4f," % max(0.001, p[5]) + vf_l + (framed(W, H, p[4]) if p[4] else fill(W, H)) + ("," + grade if grade else "" if lut else vsplib.hlg_vf(p[2], lut_dir))
                         + ",tpad=stop=-1:stop_mode=clone,fps=%s" % fps + UNIFORM_VF, "-frames:v", str(p[1]),
                         "-c:v", "libx264", "-crf", "14", "-preset", "ultrafast", "-pix_fmt", "yuv420p"] + UNIFORM_OUT + [out])
        vlist.append(out)
    for k, p in enumerate(aparts):
        out = os.path.join(tmp, "a%03d.wav" % k)
        d = p[1] / float(fps)
        if p[0] == "silence":
            cmds.append(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "%.5f" % d, out])
        else:
            cmds.append(["ffmpeg", "-v", "error", "-y", "-ss", "%.4f" % p[3], "-i", p[2], "-vn", "-af",
                         voice_pan(job, p[2]) + "aresample=48000,apad,atrim=0:%.5f" % d, "-ac", "2", "-c:a", "pcm_s16le", out])
        alist.append(out)
    with ThreadPoolExecutor(min(8, os.cpu_count() or 4)) as ex:   # the parts are independent: all cores
        list(ex.map(run, cmds))

    def concat(files, out, extra):
        lst = out + ".txt"
        with open(lst, "w") as f:
            f.write("".join("file '%s'\n" % x for x in files))
        run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst] + extra + [out])
        return out
    return (concat(vlist, os.path.join(tmp, "base_v.mp4"), ["-c", "copy"]) if picture else None,
            concat(alist, os.path.join(tmp, "base_a.wav"), ["-c", "copy"]))


def track_order():
    tr = vsplib.config()["resolve_tracks"]["video"]
    return {v: int(k) for k, v in tr.items()}


def speed_base(vbase, abase, S, n2, fps, tmp, tail=0):
    """The base (V1 and A1, timeline speed) played S times faster: picture setpts, sound atempo (pitch kept),
    exactly n2 frames. tail: frames after the speech, the last picture held and
    silence, for the end board."""
    vo, ao = os.path.join(tmp, "base_v_speed.mp4"), os.path.join(tmp, "base_a_speed.wav")
    cmds = [["ffmpeg", "-v", "error", "-y", "-i", vbase, "-an", "-vf", "setpts=(PTS-STARTPTS)/%.6f,fps=%s%s" % (S, fps, ",tpad=stop_mode=clone:stop=%d" % (tail + 5) if tail else ""), "-frames:v", str(n2 + tail),
             "-c:v", "libx264", "-crf", "14", "-preset", "ultrafast", "-pix_fmt", "yuv420p"] + UNIFORM_OUT + [vo],
            ["ffmpeg", "-v", "error", "-y", "-i", abase, "-af", "atempo=%.6f,apad,atrim=0:%.5f%s" % (S, n2 / float(fps), ",apad,atrim=0:%.5f" % ((n2 + tail) / float(fps)) if tail else ""),
             "-ac", "2", "-c:a", "pcm_s16le", ao]]
    with ThreadPoolExecutor(2) as ex:
        list(ex.map(run, cmds))
    return vo, ao


def speed_len(m, S):
    """Frames of material m at speed S (the material starts where it did; it ends earlier)."""
    return int(round((m["rec_out"] - m["rec_in"]) / S))


# ---------- cover layers ----------

LAYER_NAMES = {"STOCKI": "Stocki", "ANIMACJE": "Animacje", "PODPISY": "Podpis", "PRZEJŚCIA": "Przejścia"}
COVER_SHORT = 720   # px on the short side of the cover layers (speed and page size: they only fill the place of a removed layer)
CAPTIONS_LABEL, SHADE_LABEL = "Napisy", "Cień pod napisami"


def layer_label(it):
    """Name of an extra.json video on the review page: its "label", else from the file name
    ("r01 - plansza hook - v2.mov" -> "Plansza hook", "s01 karta i logo 25p.mov" -> "Karta i logo")."""
    if it.get("label"):
        return it["label"]
    n = os.path.splitext(os.path.basename(it["file"]))[0]
    parts = [x for x in n.split(" - ") if not re.fullmatch(r"v\d+", x.strip())]
    n = re.sub(r"^[a-zA-Z]\d+\s+|\s+\d+p$|\s+v\d+$", "", parts[-1].strip()).strip() or "Grafika"
    return n[0].upper() + n[1:]


def layer_runs(over):
    """The overlays (sorted from the bottom) as page layers: neighbours with the same label are one layer. A label that
    comes back above another layer is a second run (the page switches both with one checkbox)."""
    runs = []
    for o in over:
        if not runs or runs[-1][0] != o[-1]:
            runs.append((o[-1], []))
        runs[-1][1].append(o)
    return runs


def overlay_input(k, o, W, H, fps, out, job):
    """Filter of input k (an overlay of render_material) up to a yuva420p stream [out]; an HLG stock goes to SDR."""
    tr, mode, f, a, d, off, fade, label = o
    scale = fill(W, H) + vsplib.hlg_vf(f, os.path.join(job["_dir"], "review", "tmp")) if mode == "fill" else "scale=%d:%d" % (W, H)
    lead = max(0.0, -a)   # a piece that started before this material: skip its head
    fd = (",fade=t=in:st=%.4f:d=%.4f:alpha=1" % (max(0.0, a), fade)) if fade > 0 else ""
    return "[%d:v]trim=start=%.4f:duration=%.4f,setpts=PTS-STARTPTS+%.4f/TB,%s,fps=%s,format=yuva420p%s%s" % (
        k, off + lead, d - lead, max(0.0, a), scale, fps, fd, out)


def overlay_filter(o, glide):
    """The overlay of one layer; captions travel by the glide expression (extra.json "captions_glide")."""
    y = ":y='%s'" % glide if glide and o[-1] == CAPTIONS_LABEL else ""
    return "overlay=eof_action=pass:repeatlast=0%s" % y


def screen_blend(v, k, o, W, H, fps, n):
    """The piece [ok] over black, added to the picture in screen mode, in RGB, only while the piece is on."""
    rgb = "scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=gbrp"
    a, b = max(0.0, o[3]), o[3] + o[4]
    return ["color=black:s=%dx%d:r=%s:d=%.4f,format=yuv420p,setparams=range=tv:colorspace=bt709[k%d]" % (W, H, fps, (n + 2) / float(fps), k),
            "[k%d][o%d]overlay=eof_action=pass:repeatlast=0,%s[f%d]" % (k, k, rgb, k),
            "%s%s[b%d]" % (v, rgb, k),
            "[b%d][f%d]blend=all_mode=screen:shortest=0:enable='between(t,%.4f,%.4f)',scale=out_color_matrix=bt709:in_range=pc:out_range=tv,"
            "format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709[v%d]" % (k, k, a - 0.001, b - 0.001, k)]


def glide_expr(items, t0, t1, fps):
    """Vertical shift of the captions layer (overlay y, any frame height) for extra.json "captions_glide": [{"rec_in",
    "frames", "from", "to", "swap"}]. The captions pieces hold cues at height "from" until the frame "swap", then at "to";
    the line on screen travels between them in "frames" from "rec_in", ease out, and goes on smoothly when the words
    change."""
    parts = []
    for g in items:
        a = g["rec_in"] / fps
        if not t0 <= a < t1:
            continue
        s, d, e = a - t0, g["frames"] / fps, (g["swap"] - 0.5) / fps - t0
        left = "pow(1-clip((t-%.4f)/%.4f,0,1),2)" % (s, d)   # what is left of the way: 1 -> 0
        parts.append("H*(%.5f)*if(lt(t,%.4f),%s-1,%s)" % (g["from"] - g["to"], e, left, left))
    return "+".join(parts)


def render_covers(job, m, req, W, H, vbase, zoom_chain, over, n, glide=""):
    """review/renders/vN/covers/<mNN>-under.mp4 and <mNN>-L<k>.mp4 with <mNN>.json. A layer file holds the layer on
    black (colour times alpha) and its matte side by side (a landscape frame: one above the other), so it is a plain
    H.264 every browser plays. The matte comes from the layer drawn on black and on white: alpha = 1 - (white - black),
    which is right for any number of overlapping pieces."""
    if not over:   # nothing but the picture: vsp check needs to know there are no layers
        out_dir = os.path.join(req["out_dir"], "covers")
        os.makedirs(out_dir, exist_ok=True)
        for f in [os.path.join(out_dir, m["id"] + "-clean.mp4")]:   # from an earlier render of this version
            if os.path.exists(f):
                os.remove(f)
        vsplib.save_json(os.path.join(out_dir, "%s.json" % m["id"]), {"mat": m["id"], "v": req["v"], "w": W, "h": H, "layers": []})
        return None
    fps = req["fps"]
    q = min(1.0, COVER_SHORT / float(min(W, H)))
    W, H = int(round(W * q / 2)) * 2, int(round(H * q / 2)) * 2
    out_dir = os.path.join(req["out_dir"], "covers")
    os.makedirs(out_dir, exist_ok=True)
    runs = layer_runs(over)
    dur = n / float(fps)
    inputs = ["-reinit_filter", "0", "-i", vbase]
    chain = ["[0:v]%sscale=%d:%d,split[base][clean]" % (zoom_chain + "," if zoom_chain else "", W, H)]
    k, maps, layers, mattes = 1, [], [], []
    stack = "hstack" if H > W else "vstack"
    for r, (label, items) in enumerate(runs):
        for c in ("black", "white"):
            chain.append("color=%s:s=%dx%d:r=%s:d=%.4f,format=yuv420p,setparams=range=tv:colorspace=bt709[%s%d_0]" % (c, W, H, fps, dur + 1, c, r))
        for j, o in enumerate(items):
            inputs += ["-i", o[2]]
            chain.append(overlay_input(k, o, W, H, fps, ",split[p%d][q%d]" % (k, k), job))
            chain.append("[black%d_%d][p%d]%s[black%d_%d]" % (r, j, k, overlay_filter(o, glide), r, j + 1))
            chain.append("[white%d_%d][q%d]%s[white%d_%d]" % (r, j, k, overlay_filter(o, glide), r, j + 1))
            k += 1
        e = len(items)
        chain.append("[black%d_%d]split[c%d][cd%d]" % (r, e, r, r))
        chain.append("[white%d_%d][cd%d]blend=all_mode=difference,lutyuv=y='clip(235-val,16,235)':u=128:v=128,split[mt%d][mu%d]" % (r, e, r, r, r))
        chain.append("[c%d][mt%d]%s[l%d]" % (r, r, stack, r))
        maps.append(("[l%d]" % r, "%s-L%d.mp4" % (m["id"], r)))
        mattes.append("[mu%d]" % r)
        # neighbouring pieces up to 0.2 s apart count as one span on the page
        spans = []
        for a, b in sorted((max(0.0, o[3]), min(dur, o[3] + o[4])) for o in items):
            if spans and a <= spans[-1][1] + 0.2:
                spans[-1][1] = max(spans[-1][1], b)
            else:
                spans.append([a, b])
        layers.append({"label": label, "file": maps[-1][1], "spans": [[round(a, 3), round(b, 3)] for a, b in spans]})
    # the picture under the layers: kept where any matte is on (grown by about 24 px of the 720 px picture), black elsewhere (small files)
    u = mattes[0]
    for r in range(1, len(mattes)):
        chain.append("%s%sblend=all_mode=lighten[un%d]" % (u, mattes[r], r))
        u = "[un%d]" % r
    chain.append("%sformat=gray,lutyuv=y='if(gt(val,1),255,0)',scale=%d:%d:flags=area,dilation,dilation,dilation,"
                 "lutyuv=y='if(gt(val,2),255,0)',scale=%d:%d:flags=bilinear,format=gray[mask]" % (u, W // 8, H // 8, W, H))
    chain.append("[base]format=yuv420p[bm];[bm][mask]alphamerge[ba]")
    chain.append("color=black:s=%dx%d:r=%s:d=%.4f,format=yuv420p,setparams=range=tv:colorspace=bt709[bk];[bk][ba]overlay=eof_action=pass:repeatlast=0,format=yuv420p[under]" % (W, H, fps, dur + 1))
    chain.append("[clean]format=yuv420p[cleanout]")   # the whole picture without layers: vsp check looks for the face here
    maps = [("[under]", "%s-under.mp4" % m["id"])] + maps + [("[cleanout]", "%s-clean.mp4" % m["id"])]
    script = os.path.join(out_dir, "%s-graph.txt" % m["id"])
    with open(script, "w") as f:
        f.write(";\n".join(chain))
    cmd = ["ffmpeg", "-v", "error", "-y"] + inputs + ["-/filter_complex", script]
    for lab, name in maps:
        cmd += ["-map", lab, "-frames:v", str(n), "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-g", "25",
                "-pix_fmt", "yuv420p"] + UNIFORM_OUT + ["-movflags", "+faststart", os.path.join(out_dir, name)]
    run(cmd)
    info = {"mat": m["id"], "v": req["v"], "w": W, "h": H, "stack": stack[0], "under": maps[0][1], "layers": layers}
    vsplib.save_json(os.path.join(out_dir, "%s.json" % m["id"]), info)
    return info


def hook_layer(job, m, r, it, like, board, fps, W, H):
    """The board of hook B as a cover layer: covers/<mNN>b-hook.mp4 and <mNN>b.json (colour and matte like in render_covers).
    The other layers and the picture under them are those of file A."""
    q = min(1.0, COVER_SHORT / float(min(W, H)))
    W, H = int(round(W * q / 2)) * 2, int(round(H * q / 2)) * 2
    piece = bool(like.get("piece"))   # a piece of the graphics layer, else a board of extra.json
    a, d = (like["rec_in"] - m["rec_in"]) / float(fps), like["frames"] / float(fps)
    o = (0, "fit", board, a, d, 0.0 if piece else like.get("file_in", 0) / float(fps), 0.0, vsp_hooks.GRAPHIC if piece else layer_label(like))
    n, stack = m["rec_out"] - m["rec_in"], "hstack" if H > W else "vstack"
    chain = [overlay_input(0, o, W, H, fps, ",split[p][q]", job)]
    for c, p in (("black", "p"), ("white", "q")):
        chain.append("color=%s:s=%dx%d:r=%s:d=%.4f,format=yuv420p,setparams=range=tv:colorspace=bt709[%s0]" % (c, W, H, fps, n / float(fps) + 1, c))
        chain.append("[%s0][%s]%s[%s]" % (c, p, overlay_filter(o, ""), c))
    chain += ["[black]split[c][cd]", "[white][cd]blend=all_mode=difference,lutyuv=y='clip(235-val,16,235)':u=128:v=128[mt]", "[c][mt]%s[l]" % stack]
    out_dir = os.path.join(r["_dir"], "covers")
    os.makedirs(out_dir, exist_ok=True)
    name = "%sb-hook.mp4" % m["id"]
    part = os.path.join(out_dir, name + ".part.mp4")
    run(["ffmpeg", "-v", "error", "-y", "-reinit_filter", "0", "-i", board, "-filter_complex", ";".join(chain), "-map", "[l]", "-frames:v", str(n), "-r", str(fps),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-g", "25", "-pix_fmt", "yuv420p"] + UNIFORM_OUT + ["-movflags", "+faststart", part])
    os.replace(part, os.path.join(out_dir, name))
    vsplib.save_json(os.path.join(out_dir, "%sb.json" % m["id"]), {
        "mat": m["id"], "v": r["v"], "text": it["hook_b"]["text"], "label": o[-1], "file": name, "stack": stack[0],
        "spans": [[round(max(0.0, a), 3), round(min(n / float(fps), a + d), 3)]]})


def board_a(videos, r, it, fps):
    """Board A when the plan of the version is not known: the job's layers may have moved since then (the reel's
    place held the board of its neighbour), so the board is found by the reel's number and its time by the cover layers of the version."""
    rid = (it["name"].split() or [""])[0].lower()
    x = next((x for x in videos if rid and os.path.basename(x["file"]).lower().startswith(rid + " ") and vsp_hooks.BOARD.search(layer_label(x))), None)
    info = vsplib.load_json(os.path.join(r["_dir"], "covers", it["mat"] + ".json"), {"layers": []})
    ly = next((y for y in info["layers"] if vsp_hooks.BOARD.search(y["label"])), None)
    if not x or not ly:
        return None, False
    a, b = ly["spans"][0][0], ly["spans"][-1][1]
    if abs((b - a) * fps - x["frames"]) > 1 and b < (it["rec_out"] - it["rec_in"]) / float(fps) - 0.05:   # another length than then: not the same board
        return None, False
    return dict(x, rec_in=it["rec_in"] + int(round(a * fps))), True


def hook_layers(job, ctx, fps, only=None):
    """Cover layers of the boards of all B files that have none yet (files made by older versions). The board of a file that
    does not remember it is taken from the plan of its version; the drawing is kept by its key, so it is the same file."""
    bad = 0
    for mat, (r, it) in sorted(vsp_review.newest_items(job).items()):
        b = it.get("hook_b") or {}
        if not b.get("file") or only and mat not in only or vsplib.load_json(os.path.join(r["_dir"], "covers", mat + "b.json"), {}).get("text") == b["text"]:
            continue
        try:
            known = vsp_check.plan_of(job, r, it)
            videos = ((known and known[1]) or {}).get("video")
            like, plain = vsp_hooks.layer(videos, it["rec_in"], it["rec_out"], layer_label) if videos else board_a(ctx["extra_video"], r, it, fps)
            like = like or videos and vsp_hooks.graphic(job, ctx["graphics"], it["rec_in"], it["rec_out"])[0]
            board = b.get("board")
            if like and not board:
                if like.get("piece"):
                    board = vsp_hooks.redraw(job, like, b["text"], ctx["graphics"]["fps"])
                elif plain:
                    board = vsp_hooks.board(job, it["name"], b["text"], like)
            if not board or not os.path.exists(board):
                raise SystemExit("nie znam pliku planszy B")
            hook_layer(job, dict(it, id=mat), r, it, like, board, fps, ctx["W"], ctx["H"])
            print("%s v%d: warstwa planszy B do okładki (%s)" % (mat, r["v"], os.path.basename(board)), flush=True)
        except (SystemExit, subprocess.CalledProcessError, OSError) as e:
            print("  UWAGA %s: warstwa planszy B nie powstała: %s" % (mat, e), flush=True)
            bad += 1
    return bad


def render_material(job, m, req, ctx, tmp, kbps, covers=True, master_too=True, picture=None, hook_b=None):
    """picture: a finished file of an older version, its picture is copied as it is and only the sound is made again.
    hook_b: {"like": extra.json item of board A, "board": file of board B, "file": finished file A}: the same picture with the
    other board, the sound copied from file A, so the two files differ only in the hook."""
    fps, W, H = req["fps"], ctx["W"], ctx["H"]
    vbase, abase = base_parts(job, ctx["segs"], m, W, H, fps, tmp, ctx["lut"], ctx["frames"], ctx.get("grade") or "", not picture)
    if picture:
        if abs(float(ctx.get("speed") or 1.0) - 1.0) > 1e-6:
            raise SystemExit("--sound-only nie działa z \"speed\" w extra.json")
        vbase, covers = picture, False
        ctx = dict(ctx, stocks=[], graphics=None, captions=None, extra_video=[], zooms=[])
    if hook_b:
        covers = False
        if hook_b["like"].get("piece"):   # the hook is a piece of the graphics layer, not a board of extra.json
            ctx = dict(ctx, graphics=dict(ctx["graphics"], pieces=[dict(p, file=hook_b["board"]) if p is hook_b["like"] else p for p in ctx["graphics"]["pieces"]]))
        ctx = dict(ctx, sounds=[], voice=[], mixer=None, extra_video=[dict(x, file=hook_b["board"]) if x is hook_b["like"] else x for x in ctx["extra_video"]])
    S = float(ctx.get("speed") or 1.0)
    tail = int(ctx.get("tail") or 0)
    if abs(S - 1.0) > 1e-6 or tail:   # speech faster, layers stay in natural tempo: their plans are already in the fast time
        n2 = speed_len(m, S)
        m = dict(m, rec_out=m["rec_in"] + n2 + tail)
        vbase, abase = speed_base(vbase, abase, S, n2, fps, tmp, tail)
    t0, t1 = m["rec_in"] / fps, m["rec_out"] / fps
    done = next((x for x in ctx.get("voice") or [] if x.get("file") and x["start"] <= t0 + 1e-3 and x["end"] >= t1 - 0.05), None)
    mixer = ctx.get("mixer") if master_too and not done else None   # a finished voice or mix (e.g. Fairlight) has been through the plugins already
    if mixer:   # the speech through RX and the user's voice chain (vsp mix); music and SFX are levelled to the result
        voice = os.path.join(tmp, "base_a_voice.wav")
        s = max((s for s in ctx["segs"] if s["rec_out"] > m["rec_in"] and s["rec_in"] < m["rec_out"]), key=lambda s: s["rec_out"] - s["rec_in"])
        a, b = max(0.0, s["src_in"] / float(s["src_fps"]) - 60), s["src_out"] / float(s["src_fps"]) + 60
        print("  " + mixer.voice(abase, voice, (source_paths(job, s)[3], a, b - a)), flush=True)   # the background: also from the pauses around the cut
        abase = voice
    inputs = ["-reinit_filter", "0", "-i", vbase, "-i", abase]   # safety: no graph rebuild mid-base (see UNIFORM_VF)
    chain, n_in = [], 2
    v, zoom_chain = "[0:v]", None
    zi = [i for i in ctx["zooms"] if i["start"] < t1 and i["end"] > t0]
    if zi:
        Z, CX, CY = zoom_expr(zi, t0)
        # crop keeps the iw/ih of its first frame when the scale changes mid-stream (-reinit_filter 0), so the
        # scaled size is written out as W*Z / H*Z instead of iw/ih (zooms
        # were anchored top-left, the face drifted right and down)
        zoom_chain = ("scale=w='trunc(%d*(%s)/2)*2':h='trunc(%d*(%s)/2)*2':eval=frame,"
                     "crop=%d:%d:x='max(0,min(%d*(%s)-%d,(%s)*%d*(%s)-%d))':y='max(0,min(%d*(%s)-%d,(%s)*%d*(%s)-%d))'"
                     % (W, Z, H, Z, W, H, W, Z, W, CX, W, Z, W // 2, H, Z, H, CY, H, Z, H // 2))
        chain.append("%s%s[z]" % (v, zoom_chain))
        v = "[z]"
    order = track_order()
    over = []   # (track index, kind, file, start s, dur s, source offset s, fade-in s, label on the page)
    for it in ctx["stocks"]:
        if it["start"] < t1 and it["end"] > t0:
            over.append((order.get("STOCKI", 3), "fill", it["file"], it["start"] - t0, it["end"] - it["start"], 0.0, 0.0, LAYER_NAMES["STOCKI"]))
    # extra video with "shade_after": F: no captions shade under it, the shade dissolves in over F s after it
    hold = []
    for it in ctx["extra_video"]:
        a, d = it["rec_in"] / fps, it["frames"] / fps
        if a < t1 and a + d > t0:
            over.append((float(it["track"]), "fit", it["file"], a - t0, d, it.get("file_in", 0) / fps, 0.0, layer_label(it)))
            if it.get("shade_after") is not None:
                hold.append((a - t0, a + d - t0, float(it["shade_after"])))
    hook_id = (vsp_hooks.graphic(job, ctx["graphics"], m["rec_in"], m["rec_out"])[0] or {}).get("piece")
    for r, key in ((ctx["graphics"], "file"), (ctx["captions"], "file")):
        if not r:
            continue
        rf = float(r["fps"])
        for p in r["pieces"]:
            a, d = p["rec_in"] / rf, p["frames"] / rf
            if a < t1 and a + d > t0:
                if p.get("shade_file"):
                    sa, sd, so, sf = a - t0, d, 0.0, 0.0
                    for h0, h1, hf in hold:
                        if sa < h1 and sa + sd > h0:
                            cut = max(0.0, h1 - sa)
                            sa, sd, so, sf = sa + cut, sd - cut, so + cut, hf
                    if sd > 0:
                        over.append((order.get("CIEŃ NAPISÓW", 6), "fit", os.path.join(job["_dir"], p["shade_file"]), sa, sd, so, sf, SHADE_LABEL))
                tname = p.get("track") or ("NAPISY" if r is ctx["captions"] else "ANIMACJE")
                tr = order.get(tname, 4)
                if p.get("blend") == "screen":   # light lies over the shade (it greyed the lower half of the flash), under the captions
                    tr = max(tr, order.get("CIEŃ NAPISÓW", 6) + 0.5)
                label = CAPTIONS_LABEL if r is ctx["captions"] else LAYER_NAMES.get(tname, tname.capitalize())
                if r is ctx["graphics"] and hook_id and p["piece"] == hook_id:
                    label = vsp_hooks.GRAPHIC
                over.append((tr, "screen" if p.get("blend") == "screen" else "fit", os.path.join(job["_dir"], p[key]), a - t0, d, 0.0, 0.0, label))
    over.sort(key=lambda o: (o[0], o[3]))
    n = m["rec_out"] - m["rec_in"]
    glide = glide_expr(ctx.get("glide") or [], t0, t1, float(fps))

    def make_covers():   # a convenience of the page: a failure here must not lose the render
        try:
            info = render_covers(job, m, req, W, H, vbase, zoom_chain, over, n, glide)
            return "  okładka: %s" % (", ".join(sorted({x["label"] for x in info["layers"]})) if info else "bez warstw")
        except (SystemExit, Exception) as e:
            return "  UWAGA %s: warstwy okładki nie powstały: %s" % (m["id"], e)
    if not master_too:
        print(make_covers(), flush=True)
        return None
    pool = ThreadPoolExecutor(1)   # next to the master, which does not keep all cores busy
    side = pool.submit(make_covers) if covers else None
    for k, o in enumerate(over):
        inputs += ["-i", o[2]]
        chain.append(overlay_input(n_in, o, W, H, fps, "[o%d]" % k, job))
        if o[1] == "screen":
            chain += screen_blend(v, k, o, W, H, fps, n)
            v = "[v%d]" % k
            n_in += 1
            continue
        chain.append("%s[o%d]%s[v%d]" % (v, k, overlay_filter(o, glide), k))
        v = "[v%d]" % k
        n_in += 1
    alabels = ["[1:a]"]
    if done:   # "voice" with "file": the finished voice (e.g. Fairlight) from "start" on, as loud as the one it replaces
        base = inputs[inputs.index("-i", inputs.index("-i") + 1) + 1]
        inputs += ["-i", done["file"]]
        chain.append("[%d:a]atrim=start=%.5f,asetpts=PTS-STARTPTS,aresample=48000,%s,volume=%.2fdB,apad,atrim=0:%.5f[voice]" % (
            n_in, max(0.0, t0 - done["start"]), "aformat=channel_layouts=stereo" if done.get("mix") else "pan=stereo|c0=c0|c1=c0",
            (0 if done.get("mix") else (lufs(base) or 0) - (lufs(done["file"]) or 0)) + float(done.get("gain_db") or 0), t1 - t0))
        alabels = ["[voice]"]
        n_in += 1
    elif not mixer and any(x["start"] < t1 and x["end"] > t0 for x in ctx.get("voice") or []):   # sound/plan.json "voice": the mic chain
        chain.append("[1:a]%s[voice]" % voice_chain(inputs[inputs.index("-i", inputs.index("-i") + 1) + 1]))
        alabels = ["[voice]"]
    speech = lufs(abase) if ctx["sounds"] else None   # this material's own speech: guests are recorded at different levels
    for it in [] if done and done.get("mix") else ctx["sounds"]:
        if not (it["start"] < t1 and it["end"] > t0):
            continue
        f = ctx["music_file"] if it["kind"] == "music" else it.get("file")
        if not f or not os.path.exists(f):
            print("  pomijam dźwięk %s: brak pliku %s" % (it.get("id"), f))
            continue
        inputs += ["-i", f]
        lead = max(0.0, t0 - it["start"])
        off = float(it.get("offset") or 0) if it["kind"] == "music" else 0.0
        delay = int(round(max(0.0, it["start"] - t0) * 1000))
        gain = mix_gain(it, f, speech) + float(it.get("gain_db") or 0) + float(it.get("gain") or 0)   # dB on top of the mix rule
        fi, fo, dur = float(it.get("fade_in") or 0), float(it.get("fade_out") or 0), it["end"] - it["start"] - lead
        fades = (",afade=t=in:d=%.3f" % fi if fi else "") + (",afade=t=out:st=%.4f:d=%.3f" % (max(0.0, dur - fo), fo) if fo else "")
        if it.get("rise_db"):   # muzyka narasta: od -rise_db do 0 dB przez cały fragment
            fades += ",volume='pow(10,-%.3f*max(0,1-t/%.4f)/20)':eval=frame" % (float(it["rise_db"]), dur)
        if it.get("rise"):   # {"at": timeline s, "db"}: louder from there on (the speech is over, the end board plays)
            fades += ",volume='pow(10,%.3f*clip((t-%.4f)/0.6,0,1))':eval=frame" % (float(it["rise"]["db"]) / 20.0, it["rise"]["at"] - it["start"] - lead)
        chain.append("[%d:a]atrim=start=%.4f:duration=%.4f,asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo%s,"
                     "volume=%.2fdB,adelay=%d|%d[s%d]" % (n_in, off + lead, dur, fades, gain, delay, delay, n_in))
        alabels.append("[s%d]" % n_in)
        n_in += 1
    if len(alabels) > 1:
        chain.append("%samix=inputs=%d:duration=first:normalize=0[a]" % ("".join(alabels), len(alabels)))
        amap = "[a]"
    else:
        amap = alabels[0] if alabels[0] != "[1:a]" else "1:a"
    if hook_b:
        inputs += ["-i", hook_b["file"]]
        amap = "%d:a:0" % n_in
    if not picture:
        chain.append("%sformat=yuv420p[vout]" % v)
    name = re.sub(r"[^\w .,-]+", "", m["name"], flags=re.UNICODE).strip()[:60]
    acodec, enc = (AUDIO_CODEC,), ["-b:v", "%dk" % kbps, "-maxrate", "%dk" % kbps, "-bufsize", "%dk" % (2 * kbps), "-preset", "medium"]
    if req.get("draft"):   # the page plays this file as it is, so no second encode: CRF with a cap that fits the page
        r = int(req.get("kbps") or 2500)
        acodec, enc = ("aac", "-b:a", "128k"), ["-crf", "21", "-maxrate", "%dk" % r, "-bufsize", "%dk" % (2 * r), "-preset", "veryfast", "-g", "25"]
    out = os.path.join(req["out_dir"], "%s.mp4" % m["id"]) if req.get("draft") else os.path.join(vsplib.media_dir(job, "render"), "%s %s %s%s" % (m["id"], "master" if req.get("master") else "v%d" % req["v"], name, OUT_EXT))
    if hook_b:
        out, acodec = os.path.splitext(hook_b["file"])[0] + " - hook B" + OUT_EXT, ("copy",)
    if picture:
        out = os.path.splitext(picture)[0] + " dzwiek-ok" + os.path.splitext(picture)[1]
    script = os.path.join(os.path.dirname(tmp), ("sound-%s.txt" if picture else "graph-%s-b.txt" if hook_b else "graph-%s.txt") % m["id"])   # kept for checking (review/tmp)
    with open(script, "w") as f:
        f.write(";\n".join(chain))
    if picture:
        run(["ffmpeg", "-v", "error", "-y"] + inputs + (["-/filter_complex", script] if chain else []) + [
            "-map", "0:v:0", "-map", amap, "-map_chapters", "-1", "-c:v", "copy", "-c:a", *(("pcm_f32le",) if mixer else acodec), "-ar", "48000", "-movflags", "+faststart", out])
    else:
        run(["ffmpeg", "-v", "error", "-y"] + inputs + ["-/filter_complex", script, "-map", "[vout]", "-map", amap,
                                                    "-map_chapters", "-1",   # znaczniki z plików SFX robiły ścieżkę tekstową
                                                    "-frames:v", str(n), "-r", str(fps), "-c:v", "libx264"] + enc + [
                                                    "-pix_fmt", "yuv420p", "-c:a", *(("pcm_f32le",) if mixer else acodec)] + ([] if hook_b else ["-ar", "48000"]) + [   # float: peaks over 0 dB reach MASTER
                                                    "-movflags", "+faststart", out])
    if hook_b:   # the sound is file A's, already mastered
        pool.shutdown()
        return out
    if not (req.get("draft") or picture or done and done.get("mix")):   # the mix before the master, for the MASTER chain in Resolve
        # (--chain-out / --chain-in); a finished "mix" from sound/plan.json has been through it already
        run(["ffmpeg", "-v", "error", "-y", "-i", out, "-vn", "-c:a", "pcm_s24le", mix_path(job, req, m["id"])])
    print("  master: %s LUFS" % (mixer.master_video(out, acodec) if mixer else master(out, acodec)))
    if side:
        print(side.result(), flush=True)
    pool.shutdown()
    got = vsplib.frames_of(out)[0]
    if got != n:
        print("  UWAGA %s: %d kl. zamiast %d" % (m["id"], got, n))
    return out


def second_hook(job, m, req, ctx, tmp, kbps, it, text, given=None):
    """The file of material m with hook B -> it["hook_b"]. A failure is told, file A stays as it is."""
    try:
        like, plain = vsp_hooks.layer(ctx["extra_video"], m["rec_in"], m["rec_out"], layer_label)
        drawn = None if like else vsp_hooks.graphic(job, ctx["graphics"], m["rec_in"], m["rec_out"])[0]
        like = like or drawn
        if not like:
            raise SystemExit("rolka nie ma hooka w layers/extra.json ani w warstwie grafik, więc nie ma czego podmienić")
        if not plain and not given and not drawn:
            raise SystemExit("hook jest w jednej warstwie z czymś jeszcze (%s): zrób ją z nowym tekstem i podaj --board %s=PLIK" % (os.path.basename(like["file"]), m["id"]))
        if given and not os.path.exists(given):
            raise SystemExit("nie ma pliku %s" % given)
        b = given or (vsp_hooks.redraw(job, drawn, text, ctx["graphics"]["fps"]) if drawn else vsp_hooks.board(job, m["name"], text, like))
        out = render_material(job, m, req, ctx, tmp, kbps, hook_b={"like": like, "board": b, "file": it["file"]})
    except (SystemExit, subprocess.CalledProcessError, OSError) as e:
        print("  UWAGA %s: wersja z hookiem B nie powstała: %s" % (m["id"], e), flush=True)
        return False
    it["hook_b"] = {"text": text, "file": out, "at": vsplib.now(), "board": b}
    print("  hook B: %s" % out, flush=True)
    try:   # a switch in "Okładka" of the page: a failure here must not lose the render
        hook_layer(job, m, {"_dir": os.path.dirname(req["out_dir"].rstrip("/")) + "/v%d" % req["v"], "v": req["v"]}, it, like, b, req["fps"], ctx["W"], ctx["H"])
    except (SystemExit, subprocess.CalledProcessError, OSError) as e:
        print("  UWAGA %s: warstwa planszy B do okładki nie powstała: %s" % (m["id"], e), flush=True)
    return True


def hooks_only(job, req, ctx, mats, plan, kbps, boards):
    """--hook-b: B files to the newest version of each reel, from the plans it was rendered from."""
    if not vsp_review.full_versions(job):
        sys.exit("Brak gotowej wersji: najpierw vsp render")
    todo, bad = [], 0
    for r, it, text in vsp_hooks.missing(job):
        m = next((x for x in mats if x["id"] == it["mat"]), None)
        if not m:
            continue
        known = vsp_check.plan_of(job, r, it)
        segs = lambda p: [(s["src"], s["src_in"], s["src_out"], s["rec_in"]) for s in p.get("segments") or [] if s["rec_in"] < m["rec_out"] and s["rec_out"] > m["rec_in"]]
        if not known or segs(known[0]) != segs(plan) or m["rec_in"] != it["rec_in"] or m["name"] != it["name"]:
            print("%s: plan cięcia jest nowszy niż v%d, hook B powstanie razem z następną wersją (vsp render)" % (it["mat"], r["v"]))
            bad += 1
            continue
        todo.append((r, it, m, text))
    if not todo and not bad:
        print("hooki B: nic nie czeka na render (vsp review %s hooks PLIK)" % job["name"])
    for i, (r, it, m, text) in enumerate(todo):
        vsp_review.progress_count(job, i, len(todo))
        print("%s %s: hook B \"%s\"..." % (m["id"], m["name"], text), flush=True)
        with tempfile.TemporaryDirectory(prefix="render-", dir=os.path.join(job["_dir"], "review", "tmp")) as tmp:
            if not second_hook(job, m, dict(req, v=r["v"]), ctx, tmp, kbps, it, text, boards.get(m["id"])):
                bad += 1
                continue
        rpath = os.path.join(r["_dir"], "result.json")
        now = vsplib.load_json(rpath)
        next(x for x in now["items"] if x["mat"] == it["mat"])["hook_b"] = it["hook_b"]
        vsplib.save_json(rpath, now)
    if todo:
        vsp_review.progress_count(job, len(todo), len(todo))
    bad += hook_layers(job, ctx, req["fps"], {m["id"] for m in mats})
    print("dalej: vsp review %s build, potem publikacja plików z: vsp review %s files --hook-b" % (job["name"], job["name"]))
    if bad:
        sys.exit(1)


def newest_renders(job, req, mats):
    """{mat: (v, result.json, item)} of the newest version of each material, for --sound-only; same place and length as now."""
    out, root = {}, os.path.dirname(req["out_dir"].rstrip("/"))
    vs = sorted((int(d[1:]) for d in os.listdir(root) if re.fullmatch(r"v\d+", d)), reverse=True)
    for m in mats:
        for v in vs:
            p = os.path.join(root, "v%d" % v, "result.json")
            r = vsplib.load_json(p, {"items": []})
            it = None if r.get("draft") else next((i for i in r["items"] if i["mat"] == m["id"]), None)
            if it:
                break
        else:
            raise SystemExit("--sound-only: %s nie ma renderu" % m["id"])
        pic, n = it.get("sound_before") or it["file"], m["rec_out"] - m["rec_in"]
        if not os.path.exists(pic) or it["rec_out"] - it["rec_in"] != n or vsplib.frames_of(pic)[0] != n:
            raise SystemExit("--sound-only: %s v%d ma inną długość niż teraz albo brak pliku" % (m["id"], v))
        out[m["id"]] = (v, p, it)
    return out


def sound_only(job, req, ctx, mats, kbps):
    """New sound in the newest version of each material: the same number, the picture copied without encoding, a new file
    beside the old one ("... dzwiek-ok"); result.json points at the new file and keeps the old one as "sound_before"."""
    for mat, (v, p, it) in newest_renders(job, req, mats).items():
        m = next(x for x in mats if x["id"] == mat)
        pic = it.get("sound_before") or it["file"]
        with tempfile.TemporaryDirectory(prefix="render-", dir=os.path.join(job["_dir"], "review", "tmp")) as tmp:
            out = render_material(job, m, req, ctx, tmp, kbps, False, True, pic)
        r = vsplib.load_json(p)
        now = next(i for i in r["items"] if i["mat"] == mat)
        now.update({"file": out, "sound_before": pic, "sound_at": vsplib.now()})
        vsp_hooks.same_sound(now)
        vsplib.save_json(p, r)
        print("%s v%d: %s" % (mat, v, out), flush=True)


def mix_path(job, req, mat):
    d = os.path.join(job.get("media_dir") or job["_dir"], "Audio", "miks %s" % ("master" if req.get("master") else "v%d" % req["v"]))
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, mat + ".wav")


def chain(job, req, wav, back):
    """The finished mixes (speech, music, SFX) through the MASTER chain in Resolve. back False: all mixes one after another, 1 s apart, in wav + wav.json (the
    map). back True: wav is that file rendered through the chain; every material gets its part, then the -14 LUFS master."""
    gap, sr = 48000, 48000
    if not back:
        parts, t, cmd = [], 0, []
        for m in req["materials"]:
            f = mix_path(job, req, m["id"])
            if not os.path.exists(f):
                print("%s: bez pliku miksu (gotowy miks w sound/plan.json albo brak renderu), pominięte" % m["id"])
                continue
            n = int(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=duration_ts", "-of", "csv=p=0", f], capture_output=True, text=True).stdout.split(",")[0])
            parts.append({"mat": m["id"], "at": t, "samples": n})
            t += n + gap
            cmd += ["-i", f]
        if not parts:
            raise SystemExit("Brak miksów v%s: najpierw vsp render" % req["v"])
        g = ";".join("[%d:a]apad=pad_len=%d[a%d]" % (i, gap, i) for i in range(len(parts)))
        run(["ffmpeg", "-v", "error", "-y"] + cmd + ["-filter_complex", "%s;%sconcat=n=%d:v=0:a=1[a]" % (g, "".join("[a%d]" % i for i in range(len(parts))), len(parts)),
                                                     "-map", "[a]", "-ar", str(sr), "-c:a", "pcm_s24le", wav])
        vsplib.save_json(wav + ".json", {"v": req["v"], "parts": parts, "samples": t})
        print("%s: %d miksów, %.1f s" % (wav, len(parts), t / float(sr)))
        return
    M = vsplib.load_json(os.path.join(os.path.dirname(wav), os.path.basename(back) + ".json"))
    if M["v"] != req["v"]:
        raise SystemExit("mapa jest z v%s, plan z v%s" % (M["v"], req["v"]))
    its = {i["mat"]: i for i in load(job, "review", "renders", "v%d" % req["v"], "result.json")["items"]}
    res = {k: i["file"] for k, i in its.items()}

    def one(p):
        f = res[p["mat"]]
        tmp = f + ".chain" + OUT_EXT
        run(["ffmpeg", "-v", "error", "-y", "-i", f, "-i", wav, "-filter_complex", "[1:a]atrim=start_sample=%d:end_sample=%d,asetpts=PTS-STARTPTS[a]" % (p["at"], p["at"] + p["samples"]),
             "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", AUDIO_CODEC, "-ar", str(sr), "-movflags", "+faststart", tmp])
        os.replace(tmp, f)
        level = master(f)
        vsp_hooks.same_sound(its[p["mat"]])
        return p["mat"], level
    with ThreadPoolExecutor(4) as ex:
        for mat, v in ex.map(one, M["parts"]):
            print("%s przez MASTER: %s LUFS" % (mat, v), flush=True)


def main():
    ap = argparse.ArgumentParser(prog="vsp render", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    ap.add_argument("--only")
    ap.add_argument("--kbps", type=int, default=VIDEO_KBPS, help="bitrate obrazu w kb/s (domyślnie 20000)")
    ap.add_argument("--no-check", action="store_true", help="bez kontroli na końcu (vsp check JOB zrobisz sam, np. po zmianie głośności)")
    ap.add_argument("--sound-only", action="store_true", help="tylko nowy dźwięk w najnowszej wersji materiałów (numer bez zmian): "
                    "obraz skopiowany bez kodowania, nowy plik \"... dzwiek-ok\" obok starego")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--no-covers", action="store_true", help="bez warstw do okładek (przełączniki na stronie przeglądu)")
    g.add_argument("--covers-only", action="store_true", help="tylko warstwy do okładek, bez renderu materiałów")
    g.add_argument("--hook-b", action="store_true", help="tylko wersje z drugim hookiem (vsp review JOB hooks) do najnowszej wersji każdej rolki")
    ap.add_argument("--board", action="append", default=[], metavar="m01=PLIK", help="z --hook-b: gotowa warstwa z drugim hookiem")
    ap.add_argument("--chain-out", metavar="WAV", help="tylko: gotowe miksy materiałów w jednym pliku, do ścieżki MASTER w Resolve")
    ap.add_argument("--chain-in", nargs=2, metavar=("WAV", "WYSŁANY"), help="tylko: plik po MASTER z powrotem do rolek i master -14 LUFS")
    a = ap.parse_args()
    job = vsplib.load_job(a.job)
    req = load(job, "review", "render_request.json") or sys.exit("Brak review/render_request.json: vsp review %s plan" % job["name"])
    if a.sound_only and (a.covers_only or req.get("draft") or req.get("master")):
        raise SystemExit("--sound-only: tylko zwykła wersja do przeglądu")
    if a.hook_b and (a.sound_only or req.get("draft") or req.get("master")):
        raise SystemExit("--hook-b: tylko zwykła wersja do przeglądu (ostatni plan był szkicem albo masterem: vsp review %s plan --version N)" % job["name"])
    if a.chain_out or a.chain_in:
        return chain(job, req, a.chain_out or a.chain_in[0], a.chain_in and a.chain_in[1])
    rb = vsplib.load_readback(job)
    if abs(float(rb["fps"]) - float(req["fps"])) > 0.01:
        raise SystemExit("render_request ma %s kl./s, readback %s: vsp review JOB plan od nowa" % (req["fps"], rb["fps"]))
    fmt = vsplib.fmt_of_rb(job, rb)
    TW, TH = rb.get("width") or vsplib.fmt_size(fmt)[0], rb.get("height") or vsplib.fmt_size(fmt)[1]
    W, H = req.get("size") or (TW, TH)   # long form: 720p for the review (vsp review plan), master at TW x TH
    plan = load(job, "cut", "cut_plan.json") or sys.exit("Brak cut/cut_plan.json")
    ds = vsplib.job_ds(job) if vsplib.is_no_ds(job) else vsplib.load_ds(job["design_system"])
    extra = load(job, "layers", "extra.json") or {}
    lut = extra.get("lut") or ((ds or {}).get("render") or {}).get("lut")
    sound = load(job, "sound", "plan.json") or {}
    music = sound.get("music") or {}
    pick = next((c for c in music.get("candidates") or [] if c.get("id") == music.get("pick")), {})
    ctx = {"W": W, "H": H, "lut": lut, "grade": extra.get("grade") or "", "segs": sorted(plan["segments"], key=lambda s: s["rec_in"]),
           "zooms": [i for i in (load(job, "zooms", "plan.json") or {}).get("items", []) if not i.get("off")],
           "stocks": [i for i in (load(job, "ai", "plan.json") or {}).get("items", []) if not i.get("off") and i.get("file")],
           "graphics": load(job, "graphics", "render.json"), "captions": load(job, "captions", "render.json"),
           "sounds": [i for i in sound.get("items", []) if not i.get("off")], "music_file": pick.get("file")}
    # V1 framing in timeline frames of the base (before "speed"); Pan is in timeline px, so it follows the render's size
    px = W / float(TW)
    ctx["frames"] = [dict(f, pan=float(f.get("pan") or 0.0) * px, **({"track": [[k[0], k[1] * px] for k in f["track"]]} if f.get("track") else {}))
                     for f in extra.get("frames") or []]
    ctx["speed"] = float(extra.get("speed") or 1.0)
    ctx["voice"] = sound.get("voice") or []
    ctx["glide"] = extra.get("captions_glide") or []
    ctx["tail"] = int((extra.get("outro") or {}).get("tail") or 0)   # frames of the end board after the speech
    ctx["extra_video"] = extra.get("video") or []
    ctx["sounds"] += [dict(x, kind="sfx", id=os.path.basename(x["file"])) for x in extra.get("audio") or []]
    draft = bool(req.get("draft"))
    if draft:
        if a.covers_only:
            raise SystemExit("Szkic nie ma warstw do okładek")
        ctx.update({"stocks": [], "graphics": None, "sounds": []})
        if not req.get("layers"):   # --layers: captions and extra.json layers (logo) stay
            ctx.update({"captions": None, "extra_video": [], "glide": []})
        else:
            if not ctx["captions"]:
                raise SystemExit("Szkic z napisami: najpierw vsp captions %s build i render" % job["name"])
            ctx["extra_video"] = [x for x in ctx["extra_video"] if not vsp_hooks.BOARD.search(os.path.basename(x["file"]))]
    for key in ("graphics", "captions"):
        r = ctx[key]
        if r and abs(float(r["fps"]) - float(req["fps"])) > 0.01:
            raise SystemExit("%s wyrenderowane w %s kl./s, timeline %s" % (key, r["fps"], req["fps"]))
    mats = vsp_review.materials(job, rb) if a.sound_only or a.hook_b else req["materials"]
    if a.only:
        mats = [m for m in mats if m["id"] in set(a.only.split(","))]
    if not a.covers_only:
        vsp_check.stop_phase(job, {source_paths(job, s)[3] for s in ctx["segs"]
                                   if any(s["rec_in"] < m["rec_out"] and s["rec_out"] > m["rec_in"] for m in mats)})
    mix = None if draft and not req.get("layers") or a.covers_only else extra.get("mix")   # on in every new job without Resolve; vsp mix job JOB on|off
    plugins = lambda: vsp_mix.Mixer(mix["chain"], mix["clean"], mix["channel"], mix.get("tune", True)) if mix else nullcontext()
    if a.sound_only:
        with plugins() as ctx["mixer"]:
            return sound_only(job, req, ctx, mats, a.kbps)
    if a.hook_b:   # no mixer: the sound comes from the finished file A
        os.makedirs(os.path.join(job["_dir"], "review", "tmp"), exist_ok=True)
        return hooks_only(job, req, ctx, mats, plan, a.kbps, dict(x.split("=", 1) for x in a.board))
    items = []
    label = "master" if req.get("master") else "szkic v%d" % req["v"] if draft else "v%d" % req["v"]
    covers = not (a.no_covers or req.get("master") or draft)
    if not a.covers_only and not req.get("master"):
        vsplib.set_stage(job, "render", "running", "v%d: render %d materiałów bez Resolve (%dx%d)" % (req["v"], len(mats), W, H))
        vsplib.save_job(job)
    print("%s: %dx%d" % (label, W, H))
    with plugins() as ctx["mixer"]:
        for i, m in enumerate(mats):
            vsp_review.progress_count(job, i, len(mats))   # the page's progress strip (vsp review JOB progress)
            print("%s %s (%.1f s)..." % (m["id"], m["name"], (m["rec_out"] - m["rec_in"]) / req["fps"]), flush=True)
            tmpd = os.path.join(job["_dir"], "review", "tmp")
            os.makedirs(tmpd, exist_ok=True)
            if os.environ.get("VSP_KEEP_TMP"):   # debugging: keep the base files in review/tmp
                tmp = tempfile.mkdtemp(prefix="render-%s-" % m["id"], dir=tmpd)
                out = render_material(job, m, req, ctx, tmp, a.kbps, covers, not a.covers_only)
            else:
                with tempfile.TemporaryDirectory(prefix="render-", dir=tmpd) as tmp:
                    out = render_material(job, m, req, ctx, tmp, a.kbps, covers, not a.covers_only)
            if a.covers_only:
                continue
            r_out = m["rec_in"] + speed_len(m, ctx["speed"]) + ctx["tail"]
            items.append({"mat": m["id"], "name": m["name"], "file": out, "v": req["v"], "rec_in": m["rec_in"], "rec_out": r_out})
            print("  %s" % out)
            if draft or req.get("master"):
                continue
            hook = vsp_hooks.layer(ctx["extra_video"], m["rec_in"], m["rec_out"], layer_label)[0] or {}
            if not hook:
                hook = {"text": vsp_hooks.graphic(job, ctx["graphics"], m["rec_in"], m["rec_out"])[1]}
            if hook.get("text"):
                items[-1]["hook"] = hook["text"]
            text = vsp_hooks.wanted(job, m["id"], m["name"])
            if text:
                with tempfile.TemporaryDirectory(prefix="render-", dir=tmpd) as tmp:
                    second_hook(job, m, req, ctx, tmp, a.kbps, items[-1], text)
    vsp_review.progress_count(job, len(mats), len(mats))
    if a.covers_only:
        print("warstwy okładek v%d gotowe; dalej: vsp review %s build" % (req["v"], job["name"]))
        return
    rpath = os.path.join(req["out_dir"], "result.json")
    old = vsplib.load_json(rpath, {"items": []})
    keep = [i for i in old.get("items", []) if i["mat"] not in {x["mat"] for x in items}]
    vsplib.save_json(rpath, {"v": req["v"], "source": job.get("workflow") or "hyperframes", "timeline": rb["timeline"],
                             "fps": req["fps"], "note": req.get("note", ""), "created": vsplib.now(), "size": [W, H],
                             "master": bool(req.get("master")), "draft": draft, "items": sorted(keep + items, key=lambda i: i["mat"])})
    vsp_check.save_plan(req["out_dir"], items, plan, extra)
    if req.get("master"):
        print("master: %d materiałów %dx%d -> %s" % (len(items), W, H, rpath))
    else:
        print("v%d: %d materiałów -> %s" % (req["v"], len(items), rpath))
        if not a.no_check:
            vsp_check.after_render(job, req["v"], [i["mat"] for i in items])
        print("dalej: vsp review %s build" % job["name"])


if __name__ == "__main__":
    main()
