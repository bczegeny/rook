# draw

Rook's drawing viewer. It is a view-only Excalidraw canvas that Rook's local server serves at `/draw/`. It takes commands from the `events` stream: `reset`, `slide`, `show`, `light` and `close`. After it paints a slide, it posts `{"n": n}` to `ack`. Open `index.html?demo=1` to play a scripted demo with no server.

`vendor/` holds Excalidraw 0.18.1 and React 19.3.1 in one script, plus Excalidraw's CSS, the Excalifont files and the licences (`vendor/LICENSE.txt`). Run `draw/build.sh` to rebuild it. The script needs node with pnpm or npm, and it pins every version. The build leaves out the Mermaid import, every UI language except English, the export font subsetting, image resizing and every font except Excalifont.

## Prompt text

The model learns the `{slide}` mark from `SLIDE_PROMPT` in `desktop/rook.py`. A shape lights when Rook's voice names its label. Rook sends the shape's id in the `light` command.
