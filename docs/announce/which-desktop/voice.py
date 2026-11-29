"""Offline production aid, not an NDC runtime dependency.

Use two optional environments: Qwen3-TTS + soundfile for synth; faster-whisper for align.
The reference must be synthetic English VoiceDesign speech, never a recording of a person.
Local model paths only. Pass the same fresh working directory to both commands.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import subprocess
import wave
from pathlib import Path

FPS = 24
RATE = 24000
SAMPLES_PER_FRAME = RATE // FPS


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def synth(args, script):
    import numpy as np
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    card = json.loads(args.card.read_text())
    if (
        card.get("source_profile") != "steve23-purposeful-peaceful-en"
        or card["language"] != "English"
    ):
        raise ValueError("expected the fictional English VoiceDesign role; no real voices")
    model = Qwen3TTSModel.from_pretrained(
        str(args.model), device_map="cuda:0", dtype=torch.bfloat16
    )
    prompt = model.create_voice_clone_prompt(
        ref_audio=str(args.card.parent / card["reference_audio"]), ref_text=card["reference_text"]
    )
    for i, s in enumerate(script):
        if args.only and s["id"] not in args.only:
            continue
        path = args.work / (s["id"] + ".wav")
        if path.exists():
            raise FileExistsError(f"refusing to replace take: {path}")
        seed = args.seed + i
        random.seed(seed)
        np.random.seed(seed)
        torch.manual_seed(seed)
        with torch.inference_mode():
            wavs, rate = model.generate_voice_clone(
                text=s["text"], language="English", voice_clone_prompt=prompt, max_new_tokens=260
            )
        if rate != RATE:
            raise ValueError(f"unexpected sampling rate {rate}")
        sf.write(path, wavs[0], rate, subtype="PCM_16")
        print(s["id"], seed, round(len(wavs[0]) / rate, 3), flush=True)


def clean(word):
    return re.sub(r"[^a-z0-9]", "", word.lower())


def read_pcm(path):
    import numpy as np

    with wave.open(str(path), "rb") as f:
        if (f.getframerate(), f.getsampwidth(), f.getnchannels()) != (RATE, 2, 1):
            raise ValueError(f"not mono 24 kHz PCM16: {path}")
        pcm = np.frombuffer(f.readframes(f.getnframes()), "<i2")
    return pcm


def align(args, script):
    import numpy as np
    from faster_whisper import WhisperModel

    model = WhisperModel(str(args.model), device="cpu", cpu_threads=6, compute_type="int8")
    cursor = 0
    chunks, scenes, hearings = [], [], {}
    for i, s in enumerate(script):
        path = args.work / (s["id"] + ".wav")
        pcm = read_pcm(path)
        # Feed band-limited 16 kHz PCM; no decoder-specific PyAV interface required.
        signal = np.frombuffer(
            subprocess.check_output(
                ["ffmpeg", "-v", "error", "-i", str(path), "-ar", "16000", "-f", "f32le", "-"]
            ),
            np.float32,
        )
        # Neither the script nor an initial prompt goes to the recognizer.
        segs, _ = model.transcribe(
            signal,
            language="en",
            beam_size=5,
            temperature=0.0,
            word_timestamps=True,
            condition_on_previous_text=False,
        )
        tokens = [w for seg in segs for w in seg.words if clean(w.word)]
        hearings[s["id"]] = [
            [w.word.strip(), w.start, w.end, round(w.probability, 4)] for w in tokens
        ]
        save(args.work / "hearings.json", hearings)
        display = s["text"].split()
        heard = [clean(w.word) for w in tokens]
        print(s["id"], "heard:", " ".join(heard), flush=True)
        if heard != [clean(w) for w in display]:
            raise ValueError(f"recognition mismatch: {s['text']} vs {heard}; re-record take")
        # First Whisper words can start at zero during digital leading silence. Bound to
        # first and last audible material only; never guess an interior anchor by interpolation.
        ix = np.flatnonzero(np.abs(pcm.astype(np.int32)) > 220)
        if not len(ix):
            raise ValueError(f"silent {s['id']}")
        first, last = max(0, int(ix[0]) - 360) / RATE, min(len(pcm), int(ix[-1]) + 480) / RATE
        start = cursor / RATE
        lead = (12 if i == 0 else 7) * SAMPLES_PER_FRAME
        offset = (cursor + lead) / RATE
        words = []
        for j, (w, d) in enumerate(zip(tokens, display, strict=True)):
            a, b = w.start, w.end
            if j == 0:
                a = first
            if j == len(tokens) - 1:
                b = last
            if b <= a or a < 0 or b > len(pcm) / RATE + 0.001:
                raise ValueError(f"invalid word interval in {s['id']}: {d} at {a}:{b}")
            words.append({"word": d, "start": round(offset + a, 5), "end": round(offset + b, 5)})
        tail = (58 if i == len(script) - 1 else 18) * SAMPLES_PER_FRAME
        end = math.ceil((cursor + lead + len(pcm) + tail) / SAMPLES_PER_FRAME) * SAMPLES_PER_FRAME
        chunks.extend((np.zeros(lead, "<i2"), pcm, np.zeros(end - cursor - lead - len(pcm), "<i2")))
        cursor = end
        scenes.append({**s, "start": start, "end": cursor / RATE, "words": words})
    with wave.open(str(args.work / "voice.wav"), "wb") as wf:
        wf.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        for chunk in chunks:
            wf.writeframes(chunk.tobytes())
    save(args.work / "timing.json", {"duration": cursor / RATE, "fps": FPS, "scenes": scenes})


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["synth", "align"])
    ap.add_argument("work", type=Path)
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--card", type=Path)
    ap.add_argument("--seed", type=int, default=2304)
    ap.add_argument("--only", nargs="+")
    args = ap.parse_args()
    if not args.model.is_dir() or (
        args.mode == "synth" and (not args.card or not args.card.is_file())
    ):
        ap.error("provide local model directory and, for synth, a synthetic English voice card")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    args.work.mkdir(parents=True, exist_ok=True)
    script = json.loads(Path(__file__).with_name("script.json").read_text())
    (synth if args.mode == "synth" else align)(args, script)


if __name__ == "__main__":
    main()
