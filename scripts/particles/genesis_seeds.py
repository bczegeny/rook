"""Bake the desktop Genesis grains for the native player."""

import random
import struct
import sys
import zlib
from pathlib import Path


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here.parent.parent / "desktop"))
    from devs_pack import (build_send_genesis_3d, build_send_array_3d, build_send_turbine_3d,
                           TURBINE_ARRIVE, ARRAY_ARRIVE)

    grains = build_send_genesis_3d(640, random.Random(sum(map(ord, "send_genesis"))))
    data = b"".join(struct.pack("<5d", along, lag, x, y, z) for along, _, lag, _, x, y, z in grains)
    (here / "genesis.z").write_bytes(zlib.compress(data, 9))

    data = bytearray()
    for name, build, arrive in (("send_turbine", build_send_turbine_3d, TURBINE_ARRIVE),
                                ("send_array", build_send_array_3d, ARRAY_ARRIVE)):
        for along, part, lag, *shape in build(640, random.Random(sum(map(ord, name)))):
            data.extend(struct.pack("<12f", along, arrive[part], lag, *shape, *([0.] * (9 - len(shape)))))
    (here / "devices.z").write_bytes(zlib.compress(data, 9))
