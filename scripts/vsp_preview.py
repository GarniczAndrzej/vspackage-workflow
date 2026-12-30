"""vsp preview: watch the picked cut without a render (HyperFrames composition straight from the source files).

  vsp preview JOB [--gap 1.0]     <job>/preview/: index.html + hyperframes.json + assets/ (symlinks to the sources)
  then:  vsp hf lint <job>/preview   and   vsp hf preview <job>/preview   (Studio URL for the user)

Segments come from the same plan as `vsp cut` (cut/picks.json; no confirmation needed for a preview). Each
segment is a <video> of the source with its own sound, trimmed with data-media-start/data-duration. Nothing is
re-encoded or copied. Webinar reels play one after another with --gap seconds of black (not the 320 frames of
the Resolve timeline). A multicam has no file: the preview plays the proxy Resolve rendered (resolve/audio.py,
video=True) with its sound (angle 1 audio).
"""
import argparse
import html
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402
import vsp_cut  # noqa: E402


PAGE = """<!doctype html>
<html lang="pl">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={w}, height={h}" />
    <title>{title}</title>
    <style>
      * {{ margin: 0; padding: 0; box-sizing: border-box; }}
      html, body {{ width: {w}px; height: {h}px; overflow: hidden; background: #000; }}
      #root {{ position: relative; width: 100%; height: 100%; }}
      .seg {{ position: absolute; left: 0; top: 0; width: {w}px; height: {h}px; object-fit: contain; }}
      .label {{ position: absolute; left: 24px; top: 24px; font: 600 28px system-ui, sans-serif; color: #fff;
                background: rgba(0, 0, 0, .55); padding: 6px 12px; border-radius: 6px; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-no-timeline data-start="0" data-duration="{total}" data-width="{w}" data-height="{h}">
{clips}
    </div>
  </body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(prog="vsp preview", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job")
    ap.add_argument("--gap", type=float, default=1.0, help="sekundy czerni między rolkami (webinar)")
    a = ap.parse_args()
    job = vsplib.load_job(a.job)
    fps = float(job.get("fps") or 25)
    plan = vsp_cut.make_plan(job, force=True, gap=int(round(a.gap * fps)), timeline_fps=fps)
    if not plan["segments"]:
        raise SystemExit("Brak zaznaczonych fragmentów w cut/picks.json")
    out = os.path.join(job["_dir"], "preview")
    assets = os.path.join(out, "assets")
    os.makedirs(assets, exist_ok=True)
    names, offsets, size = {}, {}, None
    for s in plan["segments"]:
        if s["src"] in names:
            continue
        src = vsplib.source_of(job, s["src"])
        path, off = vsplib.media_file(job, src)
        if not path:
            raise SystemExit("%s nie ma pliku ani proxy z Resolve (resolve/audio.py, video=True)" % s["src"])
        name = "src%d%s" % (len(names) + 1, os.path.splitext(path)[1].lower())
        link = os.path.join(assets, name)
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(path, link)
        names[s["src"]], offsets[s["src"]] = name, off
        if size is None:
            v = vsplib.ffprobe(path)["video"]
            w, h = v["width"], v["height"]
            size = (int(round(1080 * w / h / 2)) * 2, 1080) if w >= h else (1080, int(round(1080 * h / w / 2)) * 2)
    clips = []
    for s in plan["segments"]:
        start = s["rec_in"] / fps
        dur = (s["rec_out"] - s["rec_in"]) / fps
        media_start = s["src_in"] / s["src_fps"] - offsets[s["src"]]
        sid = "%s-%s" % (s["seg"], "-".join(s.get("cands") or []) or "keep")
        clips.append('      <video id="%s" class="seg" src="assets/%s" data-start="%.3f" data-duration="%.3f" '
                     'data-media-start="%.3f" data-track-index="0" data-has-audio="true" playsinline></video>'
                     % (html.escape(sid), html.escape(names[s["src"]]), start, dur, media_start))
        label = ",".join(s.get("cands") or []) or s["seg"]
        clips.append('      <div id="lbl-%s" class="clip label" data-start="%.3f" data-duration="%.3f" '
                     'data-track-index="1">%s</div>' % (html.escape(sid), start, min(dur, 2.0), html.escape(label)))
    total = plan["frames"] / fps
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(PAGE.format(w=size[0], h=size[1], total="%.3f" % total, clips="\n".join(clips),
                            title=html.escape("Podgląd " + job["name"])))
    cfg = os.path.join(out, "hyperframes.json")
    if not os.path.exists(cfg):
        vsplib.save_json(cfg, {"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
                               "paths": {"blocks": "compositions", "components": "compositions/components",
                                         "assets": "assets"}, "media": {"autoProxy": True}})
    print("%s: %d segmentów, %.1f s, %dx%d" % (out, len(plan["segments"]), total, size[0], size[1]))
    print("dalej: vsp hf lint %s && vsp hf preview %s" % (out, out))


if __name__ == "__main__":
    main()
