"""Runs INSIDE the WhisperX venv (~/.vsp/whisperx-venv), called by vsp_check.py: what is really heard in finished files.

  hear_worker.py LIST.json [--language pl] [--model large-v3]

LIST.json: [[file, out.json], ...]. The model is loaded once. Every out.json: {"words": [{"text", "start", "end",
"score"}], "ctc": [{"text", "start", "end"}] or null}; words that are there already stay. "ctc" is what the alignment
model reads by itself, letter by letter, without guessing from the context: a second opinion on "not heard" and "said
twice" (Whisper drops and repeats words). The prompt is full of "eee" and "yyy", because Whisper leaves them out otherwise (rules/reels.md RL10).
"""
import argparse
import json
import os

PROMPTS = {"pl": "Eee, no więc, yyy, to jest, eee, tak jakby, mmm, transkrypcja dosłowna, yyy, ze wszystkimi wtrąceniami.",
           "en": "Uh, so, um, this is, uh, like, mmm, a verbatim transcript, um, with every filler."}


def spell(P, names, blank, sec):
    """Best letter of every frame (P: indexes) -> [{"text", "start", "end"}]; sec: seconds per frame."""
    out, cur, last = [], None, blank
    for k, i in enumerate(P + [None]):
        ch = names.get(i, "")
        if i is None or ch in ("|", " ") and i != blank:
            if cur:
                out.append(cur)
            cur = None
        elif i != blank and len(ch) == 1:
            if cur is None:
                cur = {"text": "", "start": round(k * sec, 2)}
            if i != last:
                cur["text"] += ch
            cur["end"] = round((k + 1) * sec, 2)
        last = i
    return out


def letters(model, meta, audio, rate=16000, piece=20):
    """The whole sound through the alignment model, in pieces cut where it is the quietest. None when the model is of
    another kind than the usual one."""
    import torch
    names = {i: c for c, i in meta["dictionary"].items()}
    blank = next((i for c, i in meta["dictionary"].items() if c in ("[pad]", "<pad>")), None)
    if meta.get("type") != "huggingface" or blank is None:
        return None
    out, a = [], 0
    while a < len(audio):
        b = min(len(audio), a + piece * rate)
        if b < len(audio):
            n = rate // 20
            b = min(range(b - 4 * rate, b, n), key=lambda i: float((audio[i:i + n] ** 2).sum())) + n // 2
        x = torch.from_numpy(audio[a:b].copy())
        if len(x) >= 400:   # the model's shortest input
            with torch.inference_mode():
                P = model(((x - x.mean()) / (x.std() + 1e-7)).unsqueeze(0)).logits[0].argmax(-1).tolist()
            t = a / float(rate)
            out += [dict(w, start=round(w["start"] + t, 2), end=round(w["end"] + t, 2)) for w in spell(P, names, blank, len(x) / float(rate) / len(P))]
        a = b
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("list")
    ap.add_argument("--language", default="pl")
    ap.add_argument("--model", default="large-v3")
    a = ap.parse_args()
    import whisperx  # heavy import only inside the venv

    opts = {"initial_prompt": PROMPTS[a.language]} if a.language in PROMPTS else None
    with open(a.list, encoding="utf-8") as f:
        todo = json.load(f)
    model = None if all(os.path.exists(out) for _, out in todo) else whisperx.load_model(
        a.model, device="cpu", compute_type="int8", language=a.language, threads=max(4, (os.cpu_count() or 8) - 2),
        asr_options=opts, vad_method="silero")
    align_model, meta = whisperx.load_align_model(language_code=a.language, device="cpu")
    for path, out in todo:
        audio = whisperx.load_audio(path)
        if os.path.exists(out):
            with open(out, encoding="utf-8") as f:
                words = json.load(f)["words"]
        else:
            words = []
            segs = model.transcribe(audio, batch_size=8, language=a.language)["segments"]
            if segs:
                for s in whisperx.align(segs, align_model, meta, audio, "cpu", return_char_alignments=False)["segments"]:
                    words += [{"text": w.get("word", "").strip(), "start": w.get("start"), "end": w.get("end"), "score": w.get("score")}
                              for w in s.get("words", [])]
        try:
            ctc = letters(align_model, meta, audio)
        except Exception as e:   # only a second opinion: the transcript must not be lost
            print("  odczyt literowy nie zadziałał: %s" % e, flush=True)
            ctc = None
        with open(out + ".part", "w", encoding="utf-8") as f:
            json.dump({"words": words, "ctc": ctc}, f, ensure_ascii=False)
        os.replace(out + ".part", out)
        print("  odsłuch %s: %d słów" % (os.path.basename(path), len(words)), flush=True)


if __name__ == "__main__":
    main()
