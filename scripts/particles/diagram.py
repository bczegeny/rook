"""Bake a diagram into the native player's compressed seed format."""

import argparse
import json
import math
import struct
import sys
import zlib
from pathlib import Path


DEFAULT = {
    "title": "How a web page loads",
    "graph": "browser > DNS:globe > server* > page:file; server > database",
}
ROOM = (752, 240)
RASTER_SCALE = 2


def _rgba(sprite, fit, cairo):
    w = math.ceil(sprite.get_width() * fit)
    h = math.ceil(sprite.get_height() * fit)
    canvas = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(canvas)
    cr.scale(RASTER_SCALE * fit, RASTER_SCALE * fit)
    cr.set_source_surface(sprite, 0, 0)
    cr.paint()
    canvas.flush()
    pixels = bytearray(canvas.get_data())
    if sys.byteorder == "little":
        pixels[0::4], pixels[2::4] = pixels[2::4], pixels[0::4]
    else:
        pixels[0::4], pixels[1::4], pixels[2::4], pixels[3::4] = (
            pixels[1::4], pixels[2::4], pixels[3::4], pixels[0::4])
    return pixels, w, h


def _glow_art(filament, elements, size, fit, cairo):
    # The wider strokes give each halo pixel the same element and reveal data as the core.
    widened = [[(pts, shares, width + 24) for pts, shares, width in strokes] for strokes in elements]
    data, w, h = filament.art(widened, size, fit)
    plane = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    cr = cairo.Context(plane)
    cr.translate(w / 2, h / 2)
    cr.scale(fit, fit)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for extra, alpha in ((24, .04), (17, .06), (11, .10), (7, .18), (4, .34), (1, .42)):
        cr.set_source_rgba(0, 0, 0, alpha)
        for strokes in elements:
            for pts, _, width in strokes:
                cr.move_to(*pts[0])
                for p in pts[1:]:
                    cr.line_to(*p)
                cr.set_line_width(width + extra)
                cr.stroke()
    plane.flush()
    data = bytearray(data)
    data[0::4] = plane.get_data()
    return data, w, h


def _atlas(images):
    """Pack RGBA images with room for the label sampler at their edges."""
    width = max(w + 2 for _, w, _, _ in images)
    rows, x, y, height = [], 1, 1, 0
    for _, w, h, rect in images:
        if x + w >= width:
            x, y, height = 1, y + height + 2, 0
        rows.append((*rect, x, y, w, h))
        x += w + 2
        height = max(height, h)
    height += y + 1
    atlas = bytearray(width * height * 4)
    for (data, w, h, _), (_, _, _, _, x, y, _, _) in zip(images, rows):
        stride = 4 * w
        for row in range(h):
            start = 4 * ((y + row) * width + x)
            atlas[start:start + stride] = data[row * stride:(row + 1) * stride]
    return rows, atlas, width, height


def bake(event=DEFAULT):
    """Accept a graph mark, a diagram document, or a render event and return zlib bytes."""
    from reference import ov, scene

    doc = event.get("render", event) if isinstance(event, dict) else event
    if isinstance(doc, dict):
        doc = doc.get("diagram", doc)
    old_room, old_light = scene.diagram_room, ov.PALETTE is ov.THEMES["light"]
    try:
        ov._use_theme("dark")
        scene.diagram_room = ROOM
        _, form = scene.diagram_form(doc)
        if form is None:
            raise ValueError("A diagram needs at least two nodes.")
        con = form["con"]
        plan = con.plan
        fit = min(1, *(room / size for room, size in zip(ROOM, plan["size"])))
        art, w, h = ov.filament.art(con.elements, plan["size"], RASTER_SCALE * fit)
        images = [(art, w, h, (-w / 4, -h / 4, w / 2, h / 2))]
        glow, w, h = _glow_art(ov.filament, con.elements, plan["size"], fit, ov.cairo)
        images.append((glow, w, h, (-w / 2, -h / 2, w, h)))

        labels = [(text, box, 1.0) for text, box in zip(plan["labels"], plan["names"])]
        if plan["title_box"]:
            labels.append((plan["title"].upper(), plan["title_box"], ov.TITLE_GROW))
        probe = ov.cairo.Context(ov.cairo.ImageSurface(ov.cairo.FORMAT_ARGB32, 1, 1))
        for theme in ("dark", "light"):
            ov._use_theme(theme)
            for text, (x, y, _, _), grow in labels:
                data, w, h = _rgba(scene._diagram_sprite(probe, text, RASTER_SCALE, grow), fit, ov.cairo)
                images.append((data, w, h, ((x - 14) * fit, (y - 14) * fit, w / 2, h / 2)))
    finally:
        scene.diagram_room = old_room
        ov._use_theme("light" if old_light else "dark")

    rows, atlas, w, h = _atlas(images)
    links = plan["links"]
    blob = bytearray(struct.pack("<4s6I", b"DGM1", w, h, len(con.recs), con.n, len(links), len(labels)))
    for node in con.nodes:
        blob.extend(struct.pack("<I", node["lead"]))
    for a, b, arrow in links:
        blob.extend(struct.pack("<3I", a, b, arrow))
    for kind, owner, a, b, value, _ in con.recs:
        if kind == ov.constellation.G:
            x, y = plan["pos"][owner]
            x, y = x + a, y + b
        else:
            x, y = ov.constellation._on(con.curves[owner], a) if kind == ov.constellation.T else (0, 0)
            owner, value = -1, 0
        blob.extend(struct.pack("<4f", x * fit, y * fit, value, owner))
    for row in rows:
        blob.extend(struct.pack("<8f", *row))
    blob.extend(atlas)
    return zlib.compress(blob, 9)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", action="store_true", help="Read a JSON diagram event from stdin.")
    parser.add_argument("output", nargs="?", type=Path)
    args = parser.parse_args()
    data = bake(json.load(sys.stdin)) if args.event else bake()
    if args.event and args.output is None:
        sys.stdout.buffer.write(data)
    else:
        (args.output or Path(__file__).with_suffix(".z")).write_bytes(data)
