"""Original 'Which desktop?' cue sheet. Render a stereo 48 kHz PCM bed before mixing.

    python sound.py timing.json bed.wav

Only word timestamps conduct it. There is no loop, metronome or footage audio. The
same two-note signature identifies the ticket before and after the timer save.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import wave
from array import array
from pathlib import Path

RATE = 48_000
# Entries: offset from the spoken anchor (s), MIDI note, ring length (s), gain, pan.
# The little F#--A figure is the HELD ticket. The NEW ticket doesn't get that figure.
HELD = ((0.00, 66, 0.82, 0.31, -0.19), (0.20, 69, 0.94, 0.24, 0.15))
SCORE = {
    "boot": ("keyboard", ((0, 57, 1.10, 0.23, -0.13), (0.22, 62, 1.22, 0.20, 0.13))),
    # 'Nothing opens' deliberately has no sound effect.
    "ticket": ("ticket", HELD),
    "newer": ("arrives", ((0, 71, 0.39, 0.22, 0.21), (0.11, 76, 0.43, 0.18, 0.31))),
    "choice": ("this", ((0, 50, 1.55, 0.16, 0), *HELD)),
    "preview": ("preview", ((0, 64, 0.62, 0.19, -0.10),)),
    "apply": (
        "apply",
        ((0, 57, 0.77, 0.28, -0.24), (0.14, 62, 1.1, 0.25, 0), (0.31, 66, 1.12, 0.21, 0.18)),
    ),
    # After the upward return, resolve D(add9) into the hold at the end.
    "end": (
        "time",
        (
            (0, 50, 1.96, 0.27, -0.05),
            (0.11, 57, 1.64, 0.18, -0.19),
            (0.21, 64, 1.52, 0.15, 0.19),
            (0.34, 66, 1.58, 0.19, 0.08),
        ),
    ),
}


def notes(data):
    duration = data["duration"]
    if not math.isfinite(duration) or not 0 < duration <= 180:
        raise ValueError("expected a positive film duration of at most three minutes")
    scenes = {s["id"]: s for s in data["scenes"]}
    if len(scenes) != len(data["scenes"]):
        raise ValueError("duplicate scene")
    for scene_id, (anchor, phrase) in SCORE.items():
        scene = scenes[scene_id]
        hits = [w for w in scene["words"] if w["word"].casefold().strip(".,!?;: ") == anchor]
        if len(hits) != 1:
            raise ValueError(f"{scene_id}: expected one aligned {anchor!r}")
        onset = hits[0]["start"]
        if not 0 <= scene["start"] <= onset < scene["end"] <= duration + 0.00001:
            raise ValueError(f"{scene_id}: word not inside film/scene")
        for offset, pitch, ring, gain, pan in phrase:
            yield onset + offset, pitch, ring, gain, pan


def felt(buf, start, pitch, ring, gain, pan):
    freq = 440 * 2 ** ((pitch - 69) / 12)
    pos = round(start * RATE)
    length = min(round(ring * RATE), len(buf) // 2 - pos)
    if length < 2:
        return
    # Equal-power stereo, rounded attacks, quiet decaying overtones. End even a
    # shortened last note at a zero envelope, not an abruptly clipped sine.
    left, right = math.cos((pan + 1) * math.pi / 4), math.sin((pan + 1) * math.pi / 4)
    omega = math.tau * freq / RATE
    attack, release = 0.018 * RATE, 0.13 * RATE
    for i in range(length):
        t = i / RATE
        edge = min(1.0, i / attack, (length - 1 - i) / release)
        env = gain * edge * edge * (3 - 2 * edge)
        phase = i * omega
        # Non-looped original tone; harmonics bloom briefly and then fall away.
        sample = env * (
            math.sin(phase) * math.exp(-2.5 * t)
            + 0.23 * math.sin(2.002 * phase) * math.exp(-5.3 * t)
            + 0.10 * math.sin(3.001 * phase) * math.exp(-8.5 * t)
        )
        j = 2 * (pos + i)
        buf[j] += left * sample
        buf[j + 1] += right * sample


def render(data, output):
    events = list(notes(data))
    buf = array("f", [0]) * (2 * round(data["duration"] * RATE))
    for event in events:
        felt(buf, *event)
    peak = max(map(abs, buf))
    if not 0 < peak < 0.95:
        raise ValueError(f"unexpected bed peak {peak}")
    pcm = array("h", (round(v * 32767) for v in buf))
    if sys.byteorder != "little":
        pcm.byteswap()
    with output.open("xb") as handle, wave.open(handle, "wb") as wav:
        wav.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(pcm.tobytes())
    return {
        "notes": len(events),
        "sample_frames": len(buf) // 2,
        "peak_dbfs": 20 * math.log10(peak),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(render(json.loads(args.timing.read_text()), args.output)))
