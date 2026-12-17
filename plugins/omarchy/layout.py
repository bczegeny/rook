"""Dwindle layout tree extraction, declarative arrange DSL, and safe /proc inspection for Omarchy.

Pure Python standard library (zero third-party dependencies).
Layout DSL and dwindle tree algorithms adapted from oma-use (MIT license).
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Any

STAGE_WORKSPACE = "special:rook_arrange_stage"
SHELL_COMMS = frozenset({"bash", "zsh", "fish", "sh", "dash", "nu", "elvish"})
ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")
SECRET_KEY_RE = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|auth|bearer|cookie|credential|private[_-]?key)",
    re.I,
)


class SpecError(ValueError):
    """Raised when an arrange layout expression or window selector is invalid."""


@dataclass
class LeafNode:
    token: str
    weight: float = 1.0
    addr: str | None = None


@dataclass
class SplitNode:
    dir: str  # "h" (side-by-side `|`) or "v" (stacked `/`)
    ratio: float  # 0.05..0.95 fraction for `first`
    first: Node
    second: Node
    weight: float = 1.0


Node = LeafNode | SplitNode


def workspace_id_of(client: dict[str, Any]) -> int | None:
    """Safely read integer workspace ID; Hyprland 0.57+ special workspaces omit `id`."""
    ws = client.get("workspace")
    if isinstance(ws, dict):
        raw = ws.get("id")
        if isinstance(raw, int):
            return raw
        if isinstance(raw, str) and raw.lstrip("-").isdigit():
            return int(raw)
        return None
    if isinstance(ws, int):
        return ws
    return None


def workspace_name_of(client: dict[str, Any]) -> str:
    ws = client.get("workspace")
    if isinstance(ws, dict):
        name = ws.get("name")
        if name is not None and str(name) != "":
            return str(name)
        wid = ws.get("id")
        return "" if wid is None else str(wid)
    return "" if ws is None else str(ws)


# ---------- Safe /proc foreground process lookup ----------


def sanitize_cmdline(args: list[str]) -> list[str]:
    """Redact secret-like CLI flags and values."""
    safe: list[str] = []
    redact_next = False
    for a in args:
        if redact_next:
            safe.append("<REDACTED>")
            redact_next = False
        elif "=" in a and SECRET_KEY_RE.search(a.split("=", 1)[0]):
            safe.append(a.split("=", 1)[0] + "=<REDACTED>")
        elif a.startswith("-") and SECRET_KEY_RE.search(a):
            safe.append(a)
            redact_next = True
        else:
            safe.append(a)
    return safe


def _short_cmd(args: list[str], home: str = "") -> str:
    clean = sanitize_cmdline(args)
    if not clean:
        return ""
    base = Path(clean[0]).name
    out = base
    if len(clean) >= 2:
        arg1 = clean[1]
        if home and arg1.startswith(home + "/"):
            arg1 = "~" + arg1[len(home):]
        out = f"{base} {arg1}"
    if len(out) > 64:
        out = out[:61] + "..."
    return out


def scan_window_procs(pids: list[int] | set[int], *, proc_root: Path | None = None, home: str | None = None) -> dict[int, str]:
    """Resolve readable running command labels for window PIDs, descending into terminal foreground processes."""
    want = {int(p) for p in pids if isinstance(p, int) and p > 0}
    if not want:
        return {}
    root = proc_root or Path("/proc")
    home_str = str(Path.home()) if home is None else home
    info: dict[int, tuple[int, int, str, list[str]]] = {}
    children: dict[int, list[int]] = {}
    try:
        entries = os.listdir(root)
    except OSError:
        return {}
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        pdir = root / entry
        try:
            stat_text = (pdir / "stat").read_text(encoding="utf-8", errors="replace")
            rparen = stat_text.rfind(")")
            lparen = stat_text.find("(")
            if lparen < 0 or rparen < 0:
                continue
            comm = stat_text[lparen + 1:rparen]
            rest = stat_text[rparen + 2:].split()
            if len(rest) < 6:
                continue
            ppid = int(rest[1])
            tpgid = int(rest[5])
            try:
                raw_cmd = (pdir / "cmdline").read_bytes()
                argv = [a.decode("utf-8", errors="replace") for a in raw_cmd.split(b"\x00") if a]
            except OSError:
                argv = []
            info[pid] = (ppid, tpgid, comm, argv)
            children.setdefault(ppid, []).append(pid)
        except (OSError, ValueError):
            continue

    out: dict[int, str] = {}
    for pid in want:
        entry_info = info.get(pid)
        if not entry_info:
            continue
        _, _, comm, argv = entry_info
        label = comm
        # If a terminal spawned an interactive shell child, report the foreground job.
        shell_pid = None
        for child_pid in sorted(children.get(pid, [])):
            cinfo = info.get(child_pid)
            if cinfo and cinfo[2] in SHELL_COMMS:
                shell_pid = child_pid
                break
        if shell_pid is not None:
            s_tpgid = info[shell_pid][1]
            s_comm = info[shell_pid][2]
            fg_info = info.get(s_tpgid) if s_tpgid > 0 and s_tpgid != shell_pid else None
            if fg_info and fg_info[3]:
                label = _short_cmd(fg_info[3], home_str) or fg_info[2]
            else:
                direct = sorted(children.get(shell_pid, []))
                if direct and direct[0] in info and info[direct[0]][3]:
                    label = _short_cmd(info[direct[0]][3], home_str) or info[direct[0]][2]
                else:
                    label = s_comm
        elif argv:
            label = _short_cmd(argv, home_str) or comm
        out[pid] = label
    return out


# ---------- Dwindle binary split tree extraction ----------


def _rect(win: dict[str, Any]) -> tuple[int, int, int, int]:
    at = win.get("at") or [0, 0]
    sz = win.get("size") or [1, 1]
    x, y = int(at[0]), int(at[1])
    w, h = max(1, int(sz[0])), max(1, int(sz[1]))
    return x, y, x + w, y + h


def extract_dwindle_tree(windows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Reconstruct a binary guillotine split tree from tiled window bounding boxes."""
    if not windows:
        return None
    if len(windows) == 1:
        return {"type": "leaf", "window": windows[0]}

    rects = [_rect(w) for w in windows]
    min_x = min(r[0] for r in rects)
    min_y = min(r[1] for r in rects)
    max_x = max(r[2] for r in rects)
    max_y = max(r[3] for r in rects)
    total_w = max(1, max_x - min_x)
    total_h = max(1, max_y - min_y)

    tol = 4
    candidates: list[tuple[float, str, float, list[dict[str, Any]], list[dict[str, Any]]]] = []

    by_x = sorted(zip(windows, rects), key=lambda pair: (pair[1][0], pair[1][1]))
    for i in range(1, len(by_x)):
        left_pairs = by_x[:i]
        right_pairs = by_x[i:]
        max_left_x2 = max(p[1][2] for p in left_pairs)
        min_right_x1 = min(p[1][0] for p in right_pairs)
        if max_left_x2 <= min_right_x1 + tol:
            cut_x = (max_left_x2 + min_right_x1) / 2.0
            ratio = max(0.05, min(0.95, (cut_x - min_x) / total_w))
            candidates.append((abs(ratio - 0.5), "h", round(ratio, 4), [p[0] for p in left_pairs], [p[0] for p in right_pairs]))

    by_y = sorted(zip(windows, rects), key=lambda pair: (pair[1][1], pair[1][0]))
    for i in range(1, len(by_y)):
        top_pairs = by_y[:i]
        bot_pairs = by_y[i:]
        max_top_y2 = max(p[1][3] for p in top_pairs)
        min_bot_y1 = min(p[1][1] for p in bot_pairs)
        if max_top_y2 <= min_bot_y1 + tol:
            cut_y = (max_top_y2 + min_bot_y1) / 2.0
            ratio = max(0.05, min(0.95, (cut_y - min_y) / total_h))
            candidates.append((abs(ratio - 0.5), "v", round(ratio, 4), [p[0] for p in top_pairs], [p[0] for p in bot_pairs]))

    if candidates:
        candidates.sort(key=lambda c: (round(c[0], 3), 0 if c[1] == "h" else 1))
        _, split_dir, ratio, first_wins, second_wins = candidates[0]
        return {
            "type": "split",
            "dir": split_dir,
            "ratio": ratio,
            "first": extract_dwindle_tree(first_wins),
            "second": extract_dwindle_tree(second_wins),
        }

    ordered = sorted(windows, key=lambda w: (_rect(w)[0], _rect(w)[1]))
    mid = len(ordered) // 2
    return {
        "type": "split",
        "dir": "h" if total_w >= total_h else "v",
        "ratio": 0.5,
        "first": extract_dwindle_tree(ordered[:mid]),
        "second": extract_dwindle_tree(ordered[mid:]),
    }


def format_extracted_tree(tree: dict[str, Any] | None, *, parent_dir: str | None = None) -> str:
    """Format an extracted dwindle tree into readable arrange DSL syntax."""
    if not tree:
        return ""
    if tree.get("type") == "leaf":
        win = tree.get("window") or {}
        return str(win.get("address") or win.get("class") or "?")
    d = str(tree.get("dir") or "h")
    ratio = float(tree.get("ratio", 0.5))
    sep = " | " if d == "h" else "/"
    a = format_extracted_tree(tree.get("first"), parent_dir=d)
    b = format_extracted_tree(tree.get("second"), parent_dir=d)
    if abs(ratio - 0.5) > 0.04:
        pct = max(5, min(95, round(ratio * 100)))
        a = f"({a}):{pct}" if sep.strip() in a else f"{a}:{pct}"
        b = f"({b}):{100 - pct}" if sep.strip() in b else f"{b}:{100 - pct}"
    expr = f"{a}{sep}{b}"
    if parent_dir == "v" and d == "h":
        return f"({expr})"
    return expr


# ---------- Declarative arrange DSL parser ----------


def _tokenize(spec: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    i = 0
    n = len(spec)
    while i < n:
        ch = spec[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "|/():":
            tokens.append((ch, ch))
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            buf: list[str] = []
            while i < n and spec[i] != quote:
                if spec[i] == "\\" and i + 1 < n:
                    i += 1
                buf.append(spec[i])
                i += 1
            if i >= n or spec[i] != quote:
                raise SpecError(f"Unterminated string literal in layout spec: {spec!r}")
            i += 1
            tokens.append(("ATOM", "".join(buf)))
            continue
        j = i
        while j < n and not spec[j].isspace() and spec[j] not in "|/():\"'":
            j += 1
        tokens.append(("ATOM", spec[i:j]))
        i = j
    return tokens


def _build_balanced(items: list[Node], split_dir: str) -> Node:
    if not items:
        raise SpecError("Empty layout group")
    if len(items) == 1:
        return items[0]
    total_w = sum(max(0.01, it.weight) for it in items)
    half = total_w / 2.0
    acc = 0.0
    best_idx = 1
    best_diff = float("inf")
    for idx in range(1, len(items)):
        acc += max(0.01, items[idx - 1].weight)
        diff = abs(acc - half)
        if diff < best_diff:
            best_diff = diff
            best_idx = idx
    left_items = items[:best_idx]
    right_items = items[best_idx:]
    left_w = sum(max(0.01, it.weight) for it in left_items)
    right_w = sum(max(0.01, it.weight) for it in right_items)
    ratio = max(0.05, min(0.95, left_w / (left_w + right_w)))
    return SplitNode(
        dir=split_dir,
        ratio=round(ratio, 4),
        first=_build_balanced(left_items, split_dir),
        second=_build_balanced(right_items, split_dir),
        weight=left_w + right_w,
    )


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def consume(self, expected: str | None = None) -> tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise SpecError("Unexpected end of layout expression")
        if expected is not None and tok[0] != expected:
            raise SpecError(f"Expected {expected!r}, got {tok[1]!r}")
        self.pos += 1
        return tok

    def parse_expr(self) -> Node:
        return self.parse_horiz()

    def parse_horiz(self) -> Node:
        items = [self.parse_vert()]
        while self.peek() and self.peek()[0] == "|":
            self.consume("|")
            items.append(self.parse_vert())
        return _build_balanced(items, "h")

    def parse_vert(self) -> Node:
        items = [self.parse_weighted()]
        while self.peek() and self.peek()[0] == "/":
            self.consume("/")
            items.append(self.parse_weighted())
        return _build_balanced(items, "v")

    def parse_weighted(self) -> Node:
        node = self.parse_primary()
        if self.peek() and self.peek()[0] == ":":
            self.consume(":")
            tok = self.consume("ATOM")
            try:
                weight = float(tok[1])
            except ValueError as exc:
                raise SpecError(f"Invalid weight {tok[1]!r} (expected positive number)") from exc
            if weight <= 0:
                raise SpecError(f"Weight must be positive, got {weight}")
            node.weight = weight
        return node

    def parse_primary(self) -> Node:
        tok = self.peek()
        if tok is None:
            raise SpecError("Unexpected end of layout expression")
        if tok[0] == "(":
            self.consume("(")
            inner = self.parse_expr()
            self.consume(")")
            return inner
        if tok[0] == "ATOM":
            self.consume("ATOM")
            return LeafNode(token=tok[1])
        raise SpecError(f"Unexpected token {tok[1]!r} in layout expression")


def parse_spec(spec: str) -> Node:
    tokens = _tokenize(spec)
    if not tokens:
        raise SpecError("Empty layout expression")
    parser = _Parser(tokens)
    tree = parser.parse_expr()
    if parser.peek() is not None:
        raise SpecError(f"Unexpected trailing token {parser.peek()[1]!r}")
    return tree


def iter_leaves(node: Node) -> list[LeafNode]:
    if isinstance(node, LeafNode):
        return [node]
    return iter_leaves(node.first) + iter_leaves(node.second)


def first_leaf_addr(node: Node) -> str:
    cur: Node = node
    while isinstance(cur, SplitNode):
        cur = cur.first
    assert cur.addr is not None
    return cur.addr


def format_node(node: Node, *, parent_dir: str | None = None) -> str:
    if isinstance(node, LeafNode):
        return node.addr or node.token
    sep = " | " if node.dir == "h" else "/"
    a = format_node(node.first, parent_dir=node.dir)
    b = format_node(node.second, parent_dir=node.dir)
    if abs(node.ratio - 0.5) > 0.04:
        pct = max(5, min(95, round(node.ratio * 100)))
        a = f"({a}):{pct}" if sep.strip() in a else f"{a}:{pct}"
        b = f"({b}):{100 - pct}" if sep.strip() in b else f"{b}:{100 - pct}"
    expr = f"{a}{sep}{b}"
    if parent_dir == "v" and node.dir == "h":
        return f"({expr})"
    return expr


def resolve_selector(
    token: str,
    clients: list[dict[str, Any]],
    target_ws: int | None = None,
    procs: dict[int, str] | None = None,
) -> dict[str, Any]:
    """Resolve an address (`0x...`) or class/title/process selector to one live Hyprland client."""
    tok = token.strip()
    if not tok:
        raise SpecError("Empty window selector")
    if ADDR_RE.match(tok):
        low = tok.lower()
        for c in clients:
            if str(c.get("address") or "").lower() == low:
                return c
        raise SpecError(f"Window address not found: {tok}")

    q = tok.casefold()
    proc_map = procs or {}

    def _pick(matches: list[dict[str, Any]]) -> dict[str, Any] | None:
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1 and target_ws is not None:
            on_ws = [c for c in matches if workspace_id_of(c) == target_ws]
            if len(on_ws) == 1:
                return on_ws[0]
        return None

    exact_cls = [
        c for c in clients
        if str(c.get("class") or "").casefold() == q
        or str(c.get("initialClass") or "").casefold() == q
    ]
    if chosen := _pick(exact_cls):
        return chosen
    if len(exact_cls) > 1:
        desc = ", ".join(f"{c.get('address')} ({c.get('class')}: {c.get('title')!r})" for c in exact_cls[:5])
        raise SpecError(f"Ambiguous window selector {token!r}, matches: {desc}")

    sub = [
        c for c in clients
        if q in str(c.get("class") or "").casefold()
        or q in str(c.get("initialClass") or "").casefold()
        or q in str(c.get("title") or "").casefold()
        or q in str(c.get("initialTitle") or "").casefold()
        or q in proc_map.get(int(c.get("pid") or 0), "").casefold()
    ]
    if chosen := _pick(sub):
        return chosen
    if len(sub) > 1:
        desc = ", ".join(f"{c.get('address')} ({c.get('class')}: {c.get('title')!r})" for c in sub[:5])
        raise SpecError(f"Ambiguous window selector {token!r}, matches: {desc}")
    raise SpecError(f"No live window matches {token!r}")


def _replace_rest_node(node: Node, rest_nodes: list[LeafNode]) -> Node | None:
    if isinstance(node, LeafNode):
        if node.token.lower() in ("rest", "*"):
            if not rest_nodes:
                return None
            built = _build_balanced(list(rest_nodes), "v")
            built.weight = node.weight
            return built
        return node
    new_first = _replace_rest_node(node.first, rest_nodes)
    new_second = _replace_rest_node(node.second, rest_nodes)
    if new_first is None and new_second is None:
        return None
    if new_first is None:
        return new_second
    if new_second is None:
        return new_first
    return SplitNode(dir=node.dir, ratio=node.ratio, first=new_first, second=new_second, weight=node.weight)


def resolve_tree(
    tree: Node,
    clients: list[dict[str, Any]],
    target_ws: int,
    *,
    append_rest: bool = False,
    procs: dict[int, str] | None = None,
) -> tuple[Node, dict[str, dict[str, Any]]]:
    """Resolve every selector leaf to an exact Hyprland address and account for all tiled windows on target_ws."""
    leaves = iter_leaves(tree)
    has_rest = any(lf.token.lower() in ("rest", "*") for lf in leaves)
    seen: set[str] = set()
    by_addr: dict[str, dict[str, Any]] = {}

    for lf in leaves:
        if lf.token.lower() in ("rest", "*"):
            continue
        win = resolve_selector(lf.token, clients, target_ws=target_ws, procs=procs)
        addr = str(win.get("address") or "")
        if not ADDR_RE.match(addr):
            raise SpecError(f"Window {lf.token!r} has an invalid address {addr!r}")
        if addr in seen:
            raise SpecError(f"Duplicate window in layout spec: {addr} ({win.get('title')!r})")
        seen.add(addr)
        lf.addr = addr
        by_addr[addr] = win

    ws_tiled = [
        c for c in clients
        if workspace_id_of(c) == target_ws
        and not c.get("floating", False)
        and c.get("mapped", True)
        and not c.get("hidden", False)
    ]
    ws_tiled.sort(key=lambda c: ((c.get("at") or [0, 0])[0], (c.get("at") or [0, 0])[1]))
    unmentioned = [c for c in ws_tiled if str(c.get("address") or "") not in seen]

    if unmentioned:
        if has_rest:
            rest_leaves: list[LeafNode] = []
            for c in unmentioned:
                addr = str(c["address"])
                seen.add(addr)
                by_addr[addr] = c
                rest_leaves.append(LeafNode(token=addr, addr=addr))
            replaced = _replace_rest_node(tree, rest_leaves)
            if replaced is None:
                raise SpecError("No windows to arrange")
            tree = replaced
        elif append_rest:
            rest_leaves = []
            for c in unmentioned:
                addr = str(c["address"])
                seen.add(addr)
                by_addr[addr] = c
                rest_leaves.append(LeafNode(token=addr, addr=addr))
            rest_col = _build_balanced(rest_leaves, "v")
            tree = _build_balanced([tree, rest_col], "h")
        else:
            desc = ", ".join(f"{c.get('address')} ({c.get('class')}: {c.get('title')!r})" for c in unmentioned[:6])
            raise SpecError(
                f"Workspace {target_ws} has {len(unmentioned)} unmentioned tiled window(s): {desc}. "
                "Include them in the spec, use 'rest', or pass append_rest=true."
            )
    elif has_rest:
        replaced = _replace_rest_node(tree, [])
        if replaced is None:
            raise SpecError("No windows to arrange")
        tree = replaced

    return tree, by_addr


def plan_arrange_ops(
    tree: Node,
    by_addr: dict[str, dict[str, Any]],
    target_ws: int,
    *,
    restore_focus: str | None = None,
) -> list[tuple[str, str]]:
    """Compile a resolved dwindle tree into one atomic list of (lua_cmd, legacy_cmd) dispatch pairs."""
    ops: list[tuple[str, str]] = []
    all_addrs = [lf.addr for lf in iter_leaves(tree) if lf.addr is not None]

    # 1. Park participating windows on invisible staging workspace (untiling floats first).
    for addr in all_addrs:
        win = by_addr[addr]
        if win.get("floating", False):
            ops.append((
                f'hl.dsp.window.float({{ action = "unset", window = "address:{addr}" }})',
                f"settiled address:{addr}",
            ))
        ops.append((
            f'hl.dsp.window.move({{ workspace = "{STAGE_WORKSPACE}", follow = false, window = "address:{addr}" }})',
            f"movetoworkspacesilent {STAGE_WORKSPACE},address:{addr}",
        ))

    # 2. Place root anchor on the now-empty target workspace.
    root_anchor = first_leaf_addr(tree)
    ops.append((
        f'hl.dsp.window.move({{ workspace = "{target_ws}", follow = false, window = "address:{root_anchor}" }})',
        f"movetoworkspacesilent {target_ws},address:{root_anchor}",
    ))

    # 3. Recursively preselect, insert, and apply splitratio before recursing into children.
    def emit(node: Node, anchor: str) -> None:
        if isinstance(node, LeafNode):
            return
        second_anchor = first_leaf_addr(node.second)
        presel = "r" if node.dir == "h" else "d"
        ops.append((
            f'hl.dsp.focus({{ window = "address:{anchor}" }})',
            f"focuswindow address:{anchor}",
        ))
        ops.append((
            f'hl.dsp.layout("preselect {presel}")',
            f"layoutmsg preselect {presel}",
        ))
        ops.append((
            f'hl.dsp.window.move({{ workspace = "{target_ws}", follow = false, window = "address:{second_anchor}" }})',
            f"movetoworkspacesilent {target_ws},address:{second_anchor}",
        ))
        if abs(node.ratio - 0.5) > 0.005:
            hypr_ratio = round(max(0.1, min(1.9, node.ratio * 2.0)), 3)
            ops.append((
                f'hl.dsp.focus({{ window = "address:{anchor}" }})',
                f"focuswindow address:{anchor}",
            ))
            ops.append((
                f'hl.dsp.layout("splitratio exact {hypr_ratio}")',
                f"splitratio exact {hypr_ratio}",
            ))
        emit(node.first, anchor)
        emit(node.second, second_anchor)

    emit(tree, root_anchor)

    # 4. Restore focus in the exact same compositor frame.
    if restore_focus and ADDR_RE.match(restore_focus):
        ops.append((
            f'hl.dsp.focus({{ window = "address:{restore_focus}" }})',
            f"focuswindow address:{restore_focus}",
        ))

    return ops
