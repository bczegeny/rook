"""Bake the viewer dust seeds with the scratch XDG setup in reference.py."""

import struct
import zlib

from reference import HERE, scene


def bake():
    scene._make_dust()
    dust = scene.dust
    rows = zip(dust["points"][:640], dust["freq"], dust["phase"])
    data = b"".join(struct.pack("<6f", *point[:4], freq, phase) for point, freq, phase in rows)
    (HERE / "card.z").write_bytes(zlib.compress(data, 9))


if __name__ == "__main__":
    bake()
