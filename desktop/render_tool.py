# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=2"]
# ///
"""Rook's render tool over MCP: Rook's agent shows a diagram in the swarm, lights its nodes, or clears it. Each call goes
to the running Rook over its socket, and Rook passes it to the overlay. With --slides, which Rook passes when its
Excalidraw slide viewer can show, show_slide takes show_diagram's place."""

import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desk  # noqa: E402
import relay  # noqa: E402

import mcp.types as mcp_types  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

# The old scene tools are gone. An agent with a stale tool list, or an old session, gets this refusal, not a crash.
GONE = {"show_scene", "show_step"}
GONE_SAID = ("show_scene and show_step are gone. Call show_diagram with a graph such as \"browser > dns > server\", or "
             "start your answer with the {diagram} mark.")


class RenderServer(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        if name in GONE:
            raise ToolError(GONE_SAID)
        return await super().call_tool(name, arguments, context)


mcp = RenderServer("render")
SLIDES = "--slides" in sys.argv


def call(request):
    """Rook's answer to a render request, with the owner's name filled in."""
    return relay.settings.render(_call(request))


def _call(request):
    answer = relay.ask_rook("render", json.dumps(request), wait=15)
    if answer is None:
        return "Rook is not running, so nothing can show."
    if answer.get("ok"):
        return answer.get("said") or "Done."
    return answer.get("error") or "The diagram did not show."


def _format_diag(slide: int, diag: dict, warning: str = "") -> str:
    """Summarize off-screen layout diagnostics cleanly alongside the rendered PNG."""
    lines = [f"Drafted slide {slide} off-screen (not shown yet)."]
    if isinstance(diag, dict) and diag:
        sz = diag.get("size") or {}
        if sz.get("w") and sz.get("h"):
            lines.append(f"Size: {sz['w']}x{sz['h']} (aspect {diag.get('aspectRatio', '?')}), "
                         f"{diag.get('nodeCount', 0)} cards, {diag.get('zoneCount', 0)} zones, "
                         f"{diag.get('arrowCount', 0)} arrows.")
        issues = []
        if diag.get("zoneOverlaps"):
            issues.append(f"Overlapping zones: {diag['zoneOverlaps']}")
        if diag.get("cardOverlaps"):
            issues.append(f"Overlapping cards: {diag['cardOverlaps']}")
        if diag.get("tightArrows"):
            issues.append(f"Tight arrow labels: {diag['tightArrows']}")
        if diag.get("diamondWarnings"):
            issues.append(f"Diamonds with subtitle/badge (prefer rectangle cards): {diag['diamondWarnings']}")
        if issues:
            lines.append("Layout warnings: " + "; ".join(issues) + ".")
        else:
            lines.append("Layout diagnostics: clean (zero overlaps, centered).")
    if warning:
        lines.append(f"Note: {warning}")
    lines.append(f"Inspect the image carefully. Fix with draft_slide(..., slide={slide}) if anything looks off, "
                 f"or call show_slide(slide={slide}) to present this verified slide.")
    return " ".join(lines)


if SLIDES:
    @mcp.tool(structured_output=False)
    def draft_slide(title: str, elements: list[dict], slide: int = 1) -> list:
        """Render an Excalidraw slide OFF-SCREEN and return its rendered PNG screenshot plus layout diagnostics so you
        can visually verify centering, spacing, icons, zones, and arrow labels BEFORE presenting it. Nothing opens or
        changes on screen yet. Once it looks clean, call show_slide(slide=N) to present this verified draft."""
        answer = relay.ask_rook("render", json.dumps({"draft_slide": {"title": title, "elements": elements, "slide": slide}}), wait=20)
        if answer is None:
            return [mcp_types.TextContent(type="text", text="Rook is not running, so nothing can render.")]
        if not answer.get("ok"):
            return [mcp_types.TextContent(type="text", text=relay.settings.render(answer.get("error") or "The draft did not render."))]
        diag = answer.get("diag") if isinstance(answer.get("diag"), dict) else {}
        warning = str(answer.get("warning") or "")
        text = relay.settings.render(_format_diag(slide, diag, warning))
        content: list = [mcp_types.TextContent(type="text", text=text)]
        raw_path = answer.get("path")
        if isinstance(raw_path, str) and raw_path:
            preview_root = (desk.runtime_dir() / "rook-draw-preview").resolve()
            candidate = Path(raw_path).resolve()
            if candidate.is_relative_to(preview_root) and candidate.is_file():
                try:
                    png_bytes = candidate.read_bytes()
                    content.append(mcp_types.ImageContent(
                        type="image", data=base64.b64encode(png_bytes).decode("ascii"), mimeType="image/png",
                    ))
                finally:
                    candidate.unlink(missing_ok=True)
        return content

    @mcp.tool(structured_output=False)
    def show_slide(title: str = "", elements: list[dict] | None = None, slide: int = 1) -> str:
        """Present a verified Excalidraw slide on screen. If you already verified this slide with draft_slide(slide=N),
        just call show_slide(slide=N) with no elements needed. Slide 1 opens the viewer immediately; Slide 2+ stages
        silently while your voice finishes the prior slide and pans on cue when your next sentences begin."""
        payload: dict = {"slide": slide}
        if title:
            payload["title"] = title
        if elements is not None:
            payload["elements"] = elements
        return call({"slide": payload})
else:
    @mcp.tool(structured_output=False)
    def show_diagram(graph: str, title: str = "", shapes: dict[str, str] | None = None) -> str:
        """Show a diagram of how things connect, when you cannot start your answer with the {diagram} mark: outside
        speech, or after a tool call. graph is the mark's graph, such as "browser > dns:globe > server* > page:file". Its
        nodes light as your voice names them. shapes, as the mark's third section, draws a node that no icon fits:
        {node name: SVG path}, such as {"rocket": "M0-10C4-6 4 2 3 6H-3C-4 2-4-6 0-10ZM-4 1-7 7H-3M4 1 7 7H3"}, on
        viewBox -12 -12 24 24, centred on 0, y down. Draw one clear outline in a few strokes, with no fills or text, details
        2 units apart and points within 10.5 of the centre."""
        return call({"diagram": {"graph": graph, "title": title, **({"shapes": shapes} if shapes else {})}})


@mcp.tool(structured_output=False)
def clear_scene() -> str:
    """Clear the scene on screen now. Call it only when the scene no longer fits what you are saying; scenes also
    clear by themselves."""
    return call({"clear": True})


if __name__ == "__main__":
    mcp.run()
