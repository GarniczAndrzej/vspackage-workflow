"""Runs INSIDE the WhisperX venv (~/.vsp/whisperx-venv), called by vsp_transcribe.py.

  whisperx_worker.py AUDIO OUT.json [--language pl|en] [--model large-v3] [--compute int8]
                                    [--batch 8] [--threads 8] [--align-device cpu]

Transcribes with faster-whisper through WhisperX, detects the language when none is given, then aligns every
word with the wav2vec2 model for that language. Writes {"language", "model", "words": [...], "segments": [...]}.
Words WhisperX cannot align (digits, symbols) come back without times; vsp_transcribe.py fills them in.
"""
import argparse
import json
import os
import sys
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio")
    ap.add_argument("out")
    ap.add_argument("--language")
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--compute", default="int8")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--threads", type=int, default=max(4, (os.cpu_count() or 8) - 2))
    ap.add_argument("--align-device", default="cpu")
    ap.add_argument("--prompt", help="initial_prompt for Whisper (terms it should spell right)")
    a = ap.parse_args()

    import whisperx  # heavy import only inside the venv

    t0 = time.time()
    audio = whisperx.load_audio(a.audio)
    opts = {"initial_prompt": a.prompt} if a.prompt else None
    # CTranslate2 has no Metal backend: Whisper runs on the CPU (int8 is the fast CPU path)
    model = whisperx.load_model(a.model, device="cpu", compute_type=a.compute, language=a.language,
                                threads=a.threads, asr_options=opts, vad_method="silero")
    result = model.transcribe(audio, batch_size=a.batch, language=a.language)
    lang = result.get("language") or a.language
    t1 = time.time()
    print("transcribed in %.1fs, language %s" % (t1 - t0, lang), file=sys.stderr)

    align_model, meta = whisperx.load_align_model(language_code=lang, device=a.align_device)
    aligned = whisperx.align(result["segments"], align_model, meta, audio, a.align_device,
                             return_char_alignments=False)
    t2 = time.time()
    print("aligned in %.1fs" % (t2 - t1), file=sys.stderr)

    words, segments = [], []
    for si, seg in enumerate(aligned.get("segments", [])):
        segments.append({"start": seg.get("start"), "end": seg.get("end"), "text": seg.get("text", "").strip()})
        for w in seg.get("words", []):
            words.append({"text": w.get("word", "").strip(), "start": w.get("start"), "end": w.get("end"),
                          "score": w.get("score"), "seg": si})
    out = {"language": lang, "model": a.model, "align_model": getattr(meta, "get", lambda k: None)("language"),
           "seconds": {"transcribe": round(t1 - t0, 1), "align": round(t2 - t1, 1)},
           "words": [w for w in words if w["text"]], "segments": segments}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
