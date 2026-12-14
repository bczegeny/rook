"""Bake the Devs thinking grain seeds. Use the scratch XDG setup in reference.py."""

import math
import struct
import zlib
from pathlib import Path

from reference import ov

# Keep this order in sync with FORMS in thinking.rs.
FORMS = (
    "rook", "lattice", "astrolabe", "tesseract", "prism", "globe", "rows", "hourglass",
    "aperture", "spinner", "cloud", "question", "sink", "power",
)


def seed(name, point):
    if name == "lattice":
        x, y, z, weight, signs, facet = point
        return x, y, z, weight, *signs, facet
    if name == "astrolabe":
        _, y, ring, angle, radius, width = point
        c, s = radius * math.cos(angle), radius * math.sin(angle)
        return ((c, s, width), (c, width, s), (width, c, s), (c, y, width))[ring] + (ring,)
    if name == "hourglass":
        x, y, z, phase, side = point
        return x, y, z, -1.0 if phase is None else phase, side
    if name == "aperture":
        _, _, kind, angle, a, b = point
        return angle, a, b, ("ring", "arm", "ember").index(kind)
    if name == "spinner":
        return point[2:]
    return point


def bake():
    data = bytearray()
    for name in FORMS:
        fit = ov.FORM_FIT.get(name, (1.0, 0.0, 0.0))
        data.extend(struct.pack("<8f", *fit, *([0.0] * 5)))
        points = ov._form(name)
        assert len(points) == ov.GRAINS, name
        for point in points:
            row = seed(name, point)
            data.extend(struct.pack("<8f", *row, *([0.0] * (8 - len(row)))))
    planes = b"".join(data[i::32] for i in range(32))
    Path(__file__).with_name("thinking.z").write_bytes(zlib.compress(planes, 9))


if __name__ == "__main__":
    bake()
