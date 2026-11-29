"""Compile the picture against measured English speech; refuse a stale or guessed cue sheet."""

import argparse
import json
import math
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_score(timing):
    script = json.loads((HERE / "script.json").read_text())
    score = json.loads(Path(timing).read_text())
    scenes = score["scenes"]
    duration = score["duration"]
    if not math.isfinite(duration) or abs(24 * duration - round(24 * duration)) > 0.002:
        raise ValueError("duration must end on a video frame")
    last = 0.0
    for line, scene in zip(script, scenes, strict=True):
        if line["id"] != scene["id"] or line["text"] != scene["text"]:
            raise ValueError("voice and picture scripts differ")
        start, end = scene["start"], scene["end"]
        if not last <= start < end <= duration + 0.001:
            raise ValueError(f"scene timing out of sequence: {line['id']}")
        words = scene["words"]
        if [w["word"] for w in words] != line["text"].split():
            raise ValueError(f"caption does not match script: {line['id']}")
        anchors = [w for w in words if re.sub('[^a-z]', '', w['word'].lower()) == line['anchor']]
        if len(anchors) != 1:
            raise ValueError(f"ambiguous picture cue: {line['id']}")
        cursor = start
        for w in words:
            if not cursor - 0.001 <= w["start"] < w["end"] <= end + 0.001:
                raise ValueError(f"word outside its scene: {w}")
            cursor = w["end"]
        last = end
    return score


def compose(timing, output):
    data = json.dumps(load_score(timing), ensure_ascii=False).replace("<", "\\u003c")
    with Path(output).open("x") as page:
        page.write((HERE / "picture.html").read_text().replace("__TIMELINE__", data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing")
    parser.add_argument("output")
    args = parser.parse_args()
    compose(args.timing, args.output)
