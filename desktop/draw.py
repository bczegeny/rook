"""Rook's Excalidraw slide viewer, Rook's side: the {slide TITLE [ELEMENTS]} answer mark, and the board that keeps what
the viewer page shows. The page lives in the repo's draw/ folder. desk.py opens and closes its window, and server.py
serves the page and passes the board's commands to it, one JSON command per event:
{"op": "reset"}, {"op": "slide", "n", "title", "elements"}, {"op": "show", "n"}, {"op": "light", "n", "ids"} and
{"op": "close"}. An empty ids lights the whole slide.

Run the check: python3 desktop/draw.py
"""
import asyncio
import json
import re
import secrets

SLIDE_OPENER = re.compile(r"\{\s*slide\b\s*", re.IGNORECASE)
# Where a slide mark was, the speech keeps this mark of its number: the voice shows that slide when the speech after
# it starts. Rook writes it, never the model, and no reader ever sees it.
SHOW_MARK = re.compile(r"\{show (\d+)\}")
NOT_NODES = ("arrow", "line", "text", "zone")  # Shapes and background frames with no voice-light step of their own.
# The spaces after a mark go with it, and a line break that starts no blank line: a blank line still ends the spoken
# paragraph. At the text's start every space goes, as after a diagram mark, so the speech starts with its words.
AFTER, LEAD = re.compile(r"[ \t]*(?:\n(?![ \t]*\n))?[ \t]*"), re.compile(r"\s*")


def find_slide(text, hold, start=0):
    """The first slide mark in text at or after start, or None. Return (kind, start, end, title, elements):
    - "mark": text[start:end] is a whole mark, with the spaces after it. elements is its JSON array of objects, or None
      when it holds none, and then it shows nothing.
    - "open": the mark is still open at the text's end. end is None.
    - "drop": a mark still open, or one closed, past hold characters is no mark: only its opener, text[start:end], goes.
    The end is found by matching brackets, and brackets inside the array's strings do not count."""
    opener = SLIDE_OPENER.search(text, start)
    if opener is None:
        return None
    at, depth, quoted, escaped, array = opener.end(), 1, False, False, None
    while at < len(text) and depth:
        ch = text[at]
        if quoted:
            quoted = ch != '"' if not escaped else True
            escaped = not escaped and ch == "\\"
        elif ch == '"' and depth > 1:  # A quote in the title is no string.
            quoted = True
        elif ch in "[{":
            depth += 1
            if ch == "[" and depth == 2 and array is None:
                array = [at, None]
        elif ch in "]}":
            depth -= 1
            if ch == "]" and depth == 1 and array and array[1] is None:
                array[1] = at + 1
        at += 1
    if depth or at - opener.start() > hold:
        if at - opener.start() > hold:
            return "drop", opener.start(), opener.end(), None, None
        return "open", opener.start(), None, None, None
    end = (AFTER if text[:opener.start()].strip() else LEAD).match(text, at).end()
    title = text[opener.end():array[0] if array else at - 1].strip()
    elements = None
    if array and array[1]:
        try:
            elements = json.loads(text[array[0]:array[1]])
        except ValueError:
            pass
    if not (isinstance(elements, list) and elements and all(isinstance(e, dict) for e in elements)):
        elements = None
    return "mark", opener.start(), end, title, elements


def unslid(text, hold):
    """text with every slide mark taken out: a whole one, one still open at the end with all after it, and the opener of
    one too long to be a mark. Rook's own {show N} marks stay."""
    at = 0
    while (found := find_slide(text, hold, at)) is not None:
        kind, start, end, _, _ = found
        if kind == "open":
            return text[:start]
        text, at = text[:start] + text[end:], start
    return text


def nodes(elements):
    """A slide's names for the voice to light: (id, label) of each shape that has both, in order. Arrows, lines and bare
    text have none. A label may be text, or Excalidraw's {"text": ...}."""
    out = []
    for element in elements:
        label = element.get("label")
        label = label.get("text") if isinstance(label, dict) else label
        if (element.get("type") not in NOT_NODES and isinstance(element.get("id"), str) and isinstance(label, str)
                and label.strip()):
            out.append((element["id"], label.strip()))
    return out


class Board:
    """What the viewer page shows: its slides, the slide shown and the light, and the pages that listen. A page that
    connects gets all of it first, so a reload or a late window loses nothing. on_ack(n) hears that slide n is painted."""

    def __init__(self):
        self.token = secrets.token_urlsafe(24)  # The viewer page's URL carries it: the /draw/ routes refuse any other.
        self.slides, self.shown, self.lit = {}, None, None
        self.listeners = set()
        self.on_ack = None

    def send(self, command):
        op = command["op"]
        if op in ("reset", "close"):
            self.slides, self.shown, self.lit = {}, None, None
        elif op == "slide":
            self.slides[command["n"]] = command
        elif op == "show":
            self.shown, self.lit = command, None
        elif op == "light":
            self.lit = command
        for queue in list(self.listeners):
            queue.put_nowait(command)

    def listen(self):
        """A queue for one page, filled with the board as it is now."""
        queue = asyncio.Queue()
        for command in ({"op": "reset"}, *(self.slides[n] for n in sorted(self.slides)), self.shown, self.lit):
            if command:
                queue.put_nowait(command)
        self.listeners.add(queue)
        return queue

    def ack(self, n):
        if self.on_ack:
            self.on_ack(n)


def _check():
    hold = 16000
    nested = '{slide How it flows [{"id":"a","type":"rectangle","label":"Ap}p {x}"},{"type":"arrow","from":"a","to":"b"}]} One.'
    kind, start, end, title, elements = find_slide(nested, hold)
    assert (kind, start, title, nested[end:]) == ("mark", 0, "How it flows", "One."), (kind, end, title)
    assert nodes(elements) == [("a", "Ap}p {x}")] and unslid("Hi. " + nested, hold) == "Hi. One."
    # Background zones are excluded from voice-lit nodes while designed cards (subtitle/badge/icon) keep their label.
    rich = [
        {"id": "z1", "type": "zone", "label": "Local Machine", "members": ["c1"]},
        {"id": "c1", "type": "rectangle", "label": "Thread Watcher", "subtitle": "Polls T3", "badge": "LOCAL", "icon": "eye"},
        {"type": "arrow", "from": "c1", "to": "c2", "label": "decisions"},
    ]
    assert nodes(rich) == [("c1", "Thread Watcher")], nodes(rich)
    assert find_slide('{slide T [{"id":"a","label":"x}]"}', hold)[0] == "open"  # A ] in a string closes nothing.
    assert unslid('One. {slide T [{"id":"a"', hold) == "One. " and unslid("{slide T [1, 2]} Hi.", hold) == "Hi."
    assert find_slide("{slide T [1, 2]} Hi.", hold)[4] is None  # Not objects: no slide, and still no speech.
    assert find_slide('{slide The "fast" path [{"id":"a"}]}', hold)[3] == 'The "fast" path'
    assert find_slide("{slide " + "x " * 20, 30)[:3] == ("drop", 0, 7)
    assert unslid("Go {show 2}on.", hold) == "Go {show 2}on."
    assert unslid('{slide T [{"id":"a"}]}\n\nOne. {slide U [{"id":"b"}]}\n\nTwo.', hold) == "One. \n\nTwo."
    board = Board()
    board.send({"op": "slide", "n": 1, "title": "T", "elements": []})
    board.send({"op": "show", "n": 1})
    board.send({"op": "light", "n": 1, "ids": ["a"]})
    queue = board.listen()
    assert [queue.get_nowait()["op"] for _ in range(4)] == ["reset", "slide", "show", "light"] and queue.empty()
    board.send({"op": "close"})
    assert queue.get_nowait() == {"op": "close"} and not board.slides and board.shown is None
    print("draw: all checks passed.")


if __name__ == "__main__":
    _check()
