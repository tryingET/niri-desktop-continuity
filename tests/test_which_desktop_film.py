"""Handwritten oracle for the spoken film's identity and action cues."""

import json
import runpy
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "docs/announce/which-desktop"
ORACLE = [
    ("boot", "keyboard"),
    ("defer", "nothing"),
    ("ticket", "ticket"),
    ("newer", "arrives"),
    ("choice", "this"),
    ("preview", "preview"),
    ("apply", "apply"),
    ("settle", "settle"),
    ("end", "time"),
]


def test_signed_picture_cues_and_caption_contract(tmp_path):
    script = json.loads((SRC / "script.json").read_text())
    assert [(s["id"], s["anchor"]) for s in script] == ORACLE
    scenes = []
    for i, s in enumerate(script):
        words = [
            {"word": word, "start": 10 * i + j, "end": 10 * i + j + 0.75}
            for j, word in enumerate(s["text"].split())
        ]
        scenes.append({**s, "start": 10 * i, "end": 10 * i + 10, "words": words})
    path = tmp_path / "timing.json"
    path.write_text(json.dumps({"duration": 90, "scenes": scenes}))
    compile_page = runpy.run_path(str(SRC / "compose.py"))["compose"]
    dest = tmp_path / "page.html"
    compile_page(path, dest)
    assert "__TIMELINE__" not in dest.read_text()
    assert "NDC restore --apply" in dest.read_text()
    scenes[4]["words"][-2]["word"] = "that"
    path.write_text(json.dumps({"duration": 90, "scenes": scenes}))
    with pytest.raises(ValueError, match="caption does not match"):
        compile_page(path, tmp_path / "bad.html")
