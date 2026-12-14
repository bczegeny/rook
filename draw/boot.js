// Runs before Excalidraw. Its fonts come from vendor/ only. Excalidraw makes a
// FontFace for every font it knows, each with a CDN fallback URL, and the CSP
// reports each blocked URL as the face is made, used or not. So every face
// keeps only this page's own URLs; a font the page does not ship gets a local()
// source that matches nothing, and the canvas falls back to the next font.
"use strict";
window.EXCALIDRAW_ASSET_PATH = new URL("vendor/", location.href).href;
{
  const Face = window.FontFace;
  window.FontFace = function FontFace(family, source, descriptors) {
    if (typeof source === "string") {
      source = source.split(/,\s*(?=url\()/).filter((s) => !s.startsWith("url(") || s.startsWith(`url(${location.origin}/`)).join(", ") || 'local("Rook none")';
    }
    return new Face(family, source, descriptors);
  };
  window.FontFace.prototype = Face.prototype;
}
