#!/usr/bin/env python3
"""Generate the silent 0.4.0 Director film. Usage: build_040.py DIRECTOR_CHECKOUT OUTPUT_DIR."""

from __future__ import annotations

import shutil
import sys
from html import escape
from pathlib import Path

from build import FONTS

W, H, FPS = 1440, 810, 24
# Frame-exact boundaries: a master cut and four independently legible excerpts.
CHAPTERS = (("hold", 9), ("ticket", 11), ("signal", 9), ("place", 10))
INK, PAPER, LIME, LILAC, ORANGE = "#141627", "#fbf5e6", "#d4ff69", "#bcadff", "#ffae68"
CSS = """
@font-face {font-family:Inter;src:url("assets/fonts/Inter-Bold.ttf");font-weight:700;}
@font-face {font-family:Inter;src:url("assets/fonts/Inter-Regular.ttf");font-weight:400;}
@font-face {font-family:Mono;src:url("assets/fonts/JetBrainsMono-Regular.ttf");}
* {box-sizing:border-box;margin:0;padding:0;}
html,body,#film,.scene {width:1440px;height:810px;overflow:hidden;}
#film,.scene {position:relative;font-family:Inter;background:#141627;}
.scene,.item {position:absolute;}
@keyframes drop {from {opacity:0;transform:translateY(-42px);} to {opacity:1;transform:translateY(0);}}
@keyframes rise {from {opacity:0;transform:translateY(30px);} to {opacity:1;transform:translateY(0);}}
@keyframes glide {from {opacity:0;transform:translateX(105px);} to {opacity:1;transform:translateX(0);}}
@keyframes strike {from {opacity:0;transform:scale(.65);} to {opacity:1;transform:scale(1);}}
@keyframes cursor {0%,100% {opacity:.35;} 50% {opacity:1;}}
"""


def elem(x, y, w, h, inner="", css="", motion=""):
    return f'<div class="item" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;{css}{motion}">{inner}</div>'


def anim(t, key="rise", sec=0.48):
    return f"animation:{key} {sec}s ease-out {t:.2f}s both;"


def text(x, y, w, h, s, size, color, *, mono=False, bold=False, motion=""):
    face = "Mono" if mono else "Inter"
    return elem(
        x,
        y,
        w,
        h,
        escape(s),
        f"font-family:{face};font-size:{size}px;font-weight:{700 if bold else 400};line-height:1.08;color:{color};",
        motion,
    )


def rect(x, y, w, h, c, motion="", r=0):
    return elem(x, y, w, h, css=f"background:{c};border-radius:{r}px;", motion=motion)


def group(x, y, w, h, parts, motion=""):
    return elem(x, y, w, h, "".join(parts), motion=motion)


def ticket(x, y, label, number, color, bg, t):
    # Punch holes and barcode are graphic marks, never a real saved digest.
    parts = [
        rect(0, 0, 456, 152, color, r=13),
        rect(0, 66, 14, 24, bg, r=7),
        rect(442, 66, 14, 24, bg, r=7),
        text(27, 22, 312, 30, label, 18, INK, mono=True),
        text(25, 64, 310, 72, number, 55, INK, bold=True),
    ]
    pos = 342
    for width in [4, 10, 3, 6, 3, 11, 4, 7]:
        parts.append(rect(pos, 26, width, 98, INK))
        pos += width + 4
    return group(x, y, 456, 152, parts, anim(t, "glide"))


def window(x, y, w, h, label, color, t):
    return group(
        x,
        y,
        w,
        h,
        [
            rect(0, 0, w, h, color, r=8),
            text(15, 13, w - 24, 30, label, 21, INK, mono=True),
            rect(15, 56, int(w * 0.62), 5, INK),
            rect(15, 72, int(w * 0.37), 5, INK),
        ],
        anim(t, "drop"),
    )


def frame(i, t, label, bg, fg, parts):
    strip = [
        rect(74, 61, 27, 8, fg),
        text(117, 48, 650, 36, "NIRI DESKTOP CONTINUITY   /   0.4.0", 20, fg, mono=True),
        text(1042, 48, 345, 36, f"0{i + 1} / 04   {label}", 20, fg, mono=True),
        rect(74, 96, 1292, 2, fg),
    ]
    return (
        f'<div class="scene" id="{CHAPTERS[i][0]}" data-start="{t}" data-duration="{CHAPTERS[i][1]}" style="left:0;top:0;background:{bg};">'
        + "".join(strip + parts)
        + "</div>"
    )


def build():
    a = [
        text(74, 145, 900, 126, "Your keyboard", 104, PAPER, bold=True),
        text(74, 259, 926, 126, "comes first.", 104, LIME, bold=True, motion=anim(0.22)),
        rect(716, 277, 14, 89, LIME, "animation:cursor 1.5s ease-in-out infinite;"),
        ticket(900, 224, "SAVED DESKTOP", "HELD", LILAC, INK, 0.65),
        text(
            80,
            489,
            1230,
            70,
            "After reboot, deferred login holds your desktop.",
            44,
            PAPER,
            motion=anim(1.25),
        ),
        text(
            80,
            565,
            1260,
            62,
            "Nothing launches. Type now; reopen your windows later.",
            40,
            PAPER,
            motion=anim(2.05),
        ),
        text(
            80,
            719,
            1270,
            34,
            "OPT-IN LOGIN MODE     /     NO AUTOMATIC RESUME",
            23,
            LIME,
            mono=True,
        ),
    ]
    # Typed characters continue while the ticket stays held. Reproducible, not real input.
    a.append(text(80, 403, 265, 42, "NOTES   >", 26, LILAC, mono=True))
    for i, ch in enumerate("ship the notes"):
        if ch != " ":
            a.append(
                text(
                    260 + 20 * i,
                    399,
                    25,
                    45,
                    ch,
                    33,
                    PAPER,
                    mono=True,
                    motion=anim(2.65 + i * 0.135, "rise", 0.13),
                )
            )
    t = 9
    b = [
        text(74, 139, 1020, 102, "Which save comes back?", 80, INK, bold=True, motion=anim(t)),
        text(
            74, 233, 1260, 105, "The one held at login.", 80, INK, bold=True, motion=anim(t + 0.18)
        ),
        ticket(900, 369, "AT LOGIN  /  SELECTED", "SAVE A", LIME, PAPER, t + 0.55),
        group(
            900,
            547,
            456,
            86,
            [
                rect(0, 0, 456, 86, LILAC, r=9),
                text(20, 15, 400, 30, "LATER TIMER SAVE", 18, INK, mono=True),
                text(19, 44, 420, 35, "SAVE B  /  NOT SELECTED", 23, INK, mono=True),
            ],
            anim(t + 3.15, "glide"),
        ),
        text(80, 385, 760, 57, "01   Preview. Nothing opens.", 32, INK),
        text(80, 449, 775, 66, "NDC restore", 52, INK, mono=True, motion=anim(t + 0.65)),
        text(80, 551, 770, 54, "02   Ready? Stay idle during apply.", 32, INK),
        text(80, 614, 805, 70, "NDC restore --apply", 51, INK, mono=True, motion=anim(t + 2.1)),
        text(80, 735, 1260, 34, "DEFERRED LOGIN     /     NO DIGEST TO COPY", 22, INK, mono=True),
    ]
    t = 20
    c = [
        text(74, 139, 1310, 107, "Hear it. Then check it.", 84, PAPER, bold=True, motion=anim(t)),
        text(
            78,
            272,
            1280,
            80,
            "Window events wake restore. The window list confirms what appeared.",
            34,
            PAPER,
        ),
        rect(109, 478, 1205, 5, LILAC),
    ]
    for j, (name, sub, col) in enumerate(
        [
            ("LAUNCH", "One group", PAPER),
            ("EVENT", "Wake early", LILAC),
            ("QUERY", "Read windows", LIME),
        ]
    ):
        x = 78 + 439 * j
        c.append(
            group(
                x,
                395,
                389,
                171,
                [
                    rect(0, 0, 389, 171, col, r=12),
                    text(24, 22, 340, 34, name, 23, INK, mono=True),
                    text(23, 78, 351, 62, sub, 41, INK, bold=True),
                ],
                anim(t + 0.45 + 0.45 * j, "strike"),
            )
        )
    c += [
        text(
            80,
            630,
            1280,
            57,
            "No event stream? Poll instead. Don’t launch twice.",
            38,
            PAPER,
            motion=anim(t + 2.1),
        ),
        text(
            80,
            735,
            1280,
            32,
            "SERIAL RESTORE     /     TIMINGS IN THE RECEIPT",
            22,
            LIME,
            mono=True,
        ),
    ]
    t = 29
    d = [
        text(74, 140, 1160, 100, "Just the workspaces.", 83, INK, bold=True, motion=anim(t)),
        text(
            78,
            274,
            785,
            116,
            "Place the windows. Skip rebuilding columns and opening the report.",
            40,
            INK,
        ),
        text(80, 441, 780, 66, "--workspace-only", 53, INK, mono=True, motion=anim(t + 0.4)),
        text(
            79,
            543,
            765,
            107,
            "Stay idle during apply: an app can still take focus.",
            34,
            INK,
            bold=True,
        ),
        rect(906, 293, 458, 297, INK, r=14),
        text(929, 313, 406, 42, "SAVED WORKSPACE", 22, PAPER, mono=True),
        window(930, 379, 183, 178, "EDITOR", PAPER, t + 0.65),
        window(1127, 379, 212, 178, "SHELL", LIME, t + 1.15),
        rect(74, 668, 1292, 2, INK),
        text(78, 710, 1290, 47, "pipx install niri-desktop-continuity", 35, INK, mono=True),
    ]
    content = "".join(
        (
            frame(0, 0, "HOLD", INK, PAPER, a),
            frame(1, 9, "TICKET", PAPER, INK, b),
            frame(2, 20, "SIGNAL", INK, LILAC, c),
            frame(3, 29, "PLACE", LILAC, INK, d),
        )
    )
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>'
        f'<div id="film" data-composition-id="ndc-040" data-no-timeline data-width="{W}" data-height="{H}" data-fps="{FPS}" data-duration="{sum(n for _, n in CHAPTERS)}">'
        + content
        + "</div></body></html>"
    )


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    source, dest = map(Path, sys.argv[1:])
    fonts = dest / "assets/fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    for name, path in FONTS.items():
        if name.startswith(("Inter-", "JetBrains")):
            shutil.copyfile(source / path, fonts / name)
    (dest / "tour.html").write_text(build(), encoding="utf-8")
