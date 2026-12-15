#!/bin/sh
# Rebuild draw/vendor: Excalidraw and React in one script, Excalidraw's CSS,
# the Excalifont files, and the licences. Needs node with pnpm or npm.
# Usage: draw/build.sh [work-dir]
set -eu
EXCALIDRAW=0.18.1
REACT=19.3.1
ESBUILD=0.28.2

here=$(cd "$(dirname "$0")" && pwd)
out="$here/vendor"
work=${1:-$(mktemp -d)}
mkdir -p "$work" "$out"
cd "$work"

echo '{"name":"rook-draw-build","private":true}' > package.json
pkgs="@excalidraw/excalidraw@$EXCALIDRAW react@$REACT react-dom@$REACT esbuild@$ESBUILD"
if command -v pnpm >/dev/null; then pnpm add --save-exact $pkgs; else npm install --save-exact $pkgs; fi

cat > entry.mjs <<'JS'
import * as React from "react";
import { createRoot } from "react-dom/client";
import { Excalidraw, convertToExcalidrawElements } from "@excalidraw/excalidraw";
window.ExcalidrawLib = { React, createRoot, Excalidraw, convertToExcalidrawElements };
JS

# Stubs: features a view-only canvas never calls (Mermaid import, other UI
# languages, font subsetting for export, image resizing).
cat > build.mjs <<'JS'
import { build } from "esbuild";
const stub = /^@excalidraw\/mermaid-to-excalidraw$|^image-blob-reduce$|^pica$|\/locales\/|subset-(shared|worker)\.chunk\.js$/;
await build({
  entryPoints: ["entry.mjs"],
  bundle: true,
  minify: true,
  format: "iife",
  target: "es2020",
  conditions: ["production"],
  define: { "process.env.NODE_ENV": '"production"' },
  outfile: process.argv[2] + "/excalidraw.js",
  legalComments: "none",
  logLevel: "warning",
  plugins: [{
    name: "stub",
    setup(b) {
      b.onResolve({ filter: stub }, (a) => (a.path.includes("/locales/en-") ? undefined : { path: a.path, namespace: "stub" }));
      b.onLoad({ filter: /.*/, namespace: "stub" }, () => ({ contents: "export default {}" }));
    },
  }],
});
JS
node build.mjs "$out"
# Strip upstream Excalidraw's unused Firebase collab config so scanners never flag its public web API key.
node -e '
const fs = require("fs"), p = process.argv[1];
const before = fs.readFileSync(p, "utf8");
const after = before.replace(/VITE_APP_FIREBASE_CONFIG:\x27\{[^}]*\}\x27/g, "VITE_APP_FIREBASE_CONFIG:\x27{}\x27");
if (after.includes("AIzaSy") || after.includes("firebaseapp.com")) {
  throw new Error("draw/build.sh: Firebase config still present in excalidraw.js");
}
fs.writeFileSync(p, after);
' "$out/excalidraw.js"

dist=node_modules/@excalidraw/excalidraw/dist/prod
cp "$dist/index.css" "$out/excalidraw.css"
rm -rf "$out/fonts"
mkdir -p "$out/fonts"
cp -r "$dist/fonts/Excalifont" "$out/fonts/"

{
  echo "Excalidraw $EXCALIDRAW (https://github.com/excalidraw/excalidraw)"
  cat <<'TXT'
MIT License

Copyright (c) 2020 Excalidraw

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
TXT
  echo
  echo "React and React DOM $REACT (https://github.com/facebook/react)"
  cat node_modules/react/LICENSE
} > "$out/LICENSE.txt"

ls -l "$out" "$out/fonts/Excalifont"
