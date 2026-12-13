"""Bake Devs activity geometry and the Orbit spinner from the Linux reference.

Run with DISPLAY and WAYLAND_DISPLAY unset and PYTHONDONTWRITEBYTECODE=1.
Point XDG cache, data, config and state at separate folders under /tmp/rook-sketch.
"""

import math
import struct
import zlib
from pathlib import Path

from reference import ov, scene

import devs_pack as dp
import icons_system2 as system
import icons_wow2 as sketches
import icons_writing as writing


def names():
    forms = {name for value in ov.ACTIVITY_FORMS.values()
             for name in ((value,) if isinstance(value, str) else value)}
    forms.add("spinner2_a")
    return sorted(forms - set(dp.SEND_FORMS) - {"power", "prism", "hourglass"})


def encode_rows(rows, kinds):
    return [[kinds.index(v) if isinstance(v, str) else -1 if v is None else v for v in row]
            for row in rows]


def extras(name):
    if name == "film2_b":
        path = system.STRIP_B
        return [path.length, *(v for p in path.pts for v in p)]
    if name == "writing2_a":
        words = [writing._words(11 + r, writing.NIB_X0, end)
                 for r, (_, end) in enumerate(writing.NIB_ROWS)]
        return [*(len(line) for line in words), *(v for line in words for pair in line for v in pair)]
    if name == "writing2_b":
        words = [writing._words(21 + r, writing.STR_X0, end)
                 for r, (_, end) in enumerate(writing.STR_ROWS)]
        spans = [words[-1][-1][1] + writing.STR_PAD, writing.STR_ROWS[-1][0]]
        for r, rank in writing.STR_ORDER:
            w = sorted(range(len(words[r])), key=lambda k: words[r][k][0] - words[r][k][1])[rank]
            spans.extend((r, w, *words[r][w], writing.STR_ROWS[r][0]))
        return spans
    return []


KINDS = {
    "book2_a": ("edge", "cover", "text", "sheet"),
    "globe3_a": ("grid", "skin", "rim", "handle"),
    "globe3_c": ("grid", "skin", "line"),
    "message2_c": ("bubble", "text"),
    "message3_a": ("bubble", "text"),
    "overlook3_b": ("cube", "edge", "mark", "text"),
    "overlook3_d": ("cube", "mark", "text"),
    "prompt2_c": ("screen", "prompt", "row"),
}


def bake():
    data = bytearray()

    def put(*values):
        data.extend(struct.pack(f"<{len(values)}f", *values))

    for name in names():
        points = ov._form(name)
        if name in sketches.SKETCHES:
            sk = sketches.SKETCHES[name]
            delays, fit = sk.arrive, sketches._FIT[name]
            rows = [(along, part, lag, *g) for along, part, lag, g in points]
        else:
            delays, fit = (), (1, 0, 0)
            rows = encode_rows(points, KINDS.get(name, ()))
        # Keep the reference's exact ordering across the loop crossing.
        order = sorted(range(len(points)), key=lambda i: points[i][0] % math.tau) if delays else []
        width = max(map(len, rows))
        tail = extras(name)
        put(width, len(delays), len(tail), dp.FORMS_META.get(name, {}).get("persp", 320),
            *fit, *ov.FORM_FIT.get(name, (1, 0, 0)))
        put(*delays, *order)
        for column in range(width):
            put(*(row[column] if column < len(row) else 0 for row in rows))
        put(*tail)
        print(name, len(rows), width)

    compressed = zlib.compress(data, 9)
    Path(__file__).with_name("sketch.z").write_bytes(compressed)
    print(f"{len(scene.idx)} grains per form, {len(compressed)} bytes")


if __name__ == "__main__":
    bake()
