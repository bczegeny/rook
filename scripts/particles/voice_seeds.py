"""Bake the angle-sorted Devs voice grain seeds for the native prototype."""

import struct
import zlib

from reference import HERE, ov


def helix(point):
    x, _, u, turn, rung, oy, oz, lag = point
    return x, u, turn, 2.0 if rung is None else rung, oy, oz, lag


def ear(point):
    x, y, z, _, lag, _ = point
    return x, y, z, lag


def bake():
    data = bytearray()
    forms = (("helix", helix), ("ear", ear), ("sphere", tuple))
    for name, encode in forms:
        for point in ov._form(name):
            row = encode(point)
            data.extend(struct.pack(f"<{len(row)}f", *row))
    (HERE / "voice.z").write_bytes(zlib.compress(data, 9))


if __name__ == "__main__":
    bake()
