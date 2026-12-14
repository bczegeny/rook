# draw

Rook's drawing viewer. It is a view-only Excalidraw canvas that Rook's local server serves at `/draw/`. It takes commands from the `events` stream: `reset`, `slide`, `show`, `light` and `close`. After it paints a slide, it posts `{"n": n}` to `ack`. Open `index.html?demo=1` to play a scripted demo with no server.

`vendor/` holds Excalidraw 0.18.1 and React 19.3.1 in one script, plus Excalidraw's CSS, the Excalifont files and the licences (`vendor/LICENSE.txt`). Run `draw/build.sh` to rebuild it. The script needs node with pnpm or npm, and it pins every version. The build leaves out the Mermaid import, every UI language except English, the export font subsetting, image resizing and every font except Excalifont.

## Prompt text

To explain with a drawing, write `{slide TITLE [ELEMENTS]}`. ELEMENTS is a JSON list. Shapes are `rectangle`, `ellipse` and `diamond`. Give each shape a short `id` and a `label`. As you speak, you light a shape by its id. Join two shapes with `{"type":"arrow","from":"a","to":"b"}`, and add a `label` if the link needs one. Free text is `{"type":"text","text":"..."}`. `color` takes gold, blue, green, red, purple or grey. Leave out x and y to get a left-to-right row, or set them in pixels, about 250 apart. Example:

`{slide How a request flows [{"id":"app","type":"rectangle","label":"App"},{"id":"api","type":"diamond","label":"API","color":"gold"},{"type":"arrow","from":"app","to":"api","label":"request"}]}`
