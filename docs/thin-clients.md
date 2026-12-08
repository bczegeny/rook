# Thin clients

A thin client is any front end that pairs with Rook as a device and leaves the thinking, memory, voice and agent on
the computer where Rook runs. The device protocol is served by `desktop/server.py`. A tablet or a second laptop could
be a thin client, and a client kept in its own repository works the same way.

Rook already lets a client send words and recordings, follow a turn, hear its speech, and answer cards. Protocol
version 4 adds two things a client can do, both optional, so a version 1 to 3 client keeps working unchanged:

1. **Attach images** to a request: a photo, a screenshot, a picture of a page.
2. **Offer a surface**: a small HTTP endpoint on the client that Rook may call while a turn from that client runs, to
   see the client's focused window, capture it, type approved text into it, or hand an app on it a note. With a
   surface, a request from that device carries the same screen context a request at the desk does.

The home network listener (`ROOK_PHONE_LISTEN`) lets clients on the LAN reach Rook without a tailnet.

## Listening on the home network

`ROOK_PHONE_LISTEN=<address>` (an IPv4 address of this computer, or `0.0.0.0`) makes the device server also listen
there, on `ROOK_PHONE_PORT` (default: the loopback port, 47326). Unset, the server listens on loopback only, as
before, and the tailnet path is unchanged. A value that is not an IPv4 address, a port outside 1 to 65535, or an
address this computer does not hold turns the LAN listener off with one line in Rook's log; the loopback and tailnet
path still starts.

A connection on that address is accepted only with the Host it arrived on (`<address>:<port>`, or `<address>` alone on
port 80) and the Origin `http://` with that Host. Its cookie has no `Secure` flag, because the connection is plain
http. A browser on plain http cannot use the microphone (getUserMedia needs a secure page), so a browser client over
the LAN can type and attach images but not record; a native client is not affected.

## Protocol version 4

The snapshot's `protocol` field reads 4; a client reads a snapshot without it as version 1. Everything below needs a
paired device's cookie, and POSTs need the usual Origin.

### Attaching images

`POST /image` with the image as the body: `Content-Type: image/jpeg`, `image/png` or `image/webp`, at most 4 MB, and
`X-Rook-Command: <command id>`, the id of the request it belongs to. An optional `X-Rook-Image-Label` header (one line
of plain text) says what it is, such as `a photo` or `the whole window`. Answer `{"ok": true, "image": "<id>"}`. The
same bytes sent again with the same command id, as by a retry, are the same image: the same id, counted once, and its
time starts again. A body whose first bytes are not its Content-Type's is refused with 415, a bad label or an empty
body with 400, a larger one with 413.

Upload the images first, then send the request with the same command id and the number of images sent for it:
`POST /command {"kind": "ask", ..., "images": 2}` or `POST /audio` with `X-Rook-Images: 2`. Rook keeps images in
memory only, so a restart, or 10 minutes with no request, drops a request's images, all of them together. A request
that names more images than Rook holds for it is refused with 409 and `{"error": "images"}`, before it is admitted,
and Rook clears the images it held for it: send every one of its images again, then the request. Rook keeps the same
photo once, so a request with the same photo twice is refused this way once; after it, each upload counts, and the
request goes.

Rook holds at most 16 MB of images for one device, and 32 MB for all devices together, as a guard on its memory. A
request whose own images pass 16 MB is refused with 413. Images that wait for other requests get 429, and every
device's together 503: try again soon. The turn's first line then reads, for example, `Images: 1 is a photo <owner>
sent from the Tablet. <owner> typed this on the Tablet.`, with the device's name as it paired.

Images follow Rook's settings. With screenshots off they are dropped, and the line says so. While Rook is dark, or
holds updates, the images the owner sent go with the request, as the owner's own words are answered then; dark only
stops Rook capturing the device's window.

### Offering a surface

`POST /command {"id": "<command id>", "kind": "surface", "port": <int>, "token": "<secret>", "abilities": [...]}`
registers the device's surface, in place of any it had; `{"kind": "surface", "port": null}` removes it. The token is 32
or more printable characters with no space. An ability Rook does not know is left out, so a newer client still
registers. Answer `{"ok": true, "surface": {"abilities": [...], "reachable": bool}}`, where reachable says whether
Rook can call it now (see below). Abilities, each optional:

| ability   | the client serves | Rook uses it for |
|-----------|-------------------|------------------|
| `window`  | `GET /window` → `{"app": str or null, "title": str or null, "width": int, "height": int}` | the focused window |
| `capture` | `GET /capture?x=&y=&w=&h=&scale=&kind=jpeg\|png` → JPEG or PNG bytes, as `kind` asks; 503 with no frame | a screenshot of it, like the desk's. Rook asks for `jpeg` for a whole window, and a caller may ask for `png` for exact pixels |
| `type`    | `POST /type {"text": str, "approved": true}` → 200, 400, or 409 while busy | text the owner approved, typed into the focused window |
| `note`    | `POST /note {"text": str}` → 200, 404 or 503 | a note for an app on the client |

Rook calls `http://<the address this device's connection came from>:<port>` with `Authorization: Bearer <token>`. It
never takes a host from the client, so a client cannot point Rook at another machine. The address counts while it is
fresh: an open event stream from it, or a request from it within the last 2 minutes. When the device's connection
arrives over loopback (as through `tailscale serve`), the surface is used only if the device also connects over the
home network listener later; until then it is registered but idle. Every call has a short time limit (1 s for
`/window`, 3 s for `/capture` and `/note`, 20 s for `/type`, which answers once the text is typed), and any failure
means no context, never a stuck turn.

The registration lives in the device store, so it survives a restart of Rook. Revoking the device drops it at once.

### What Rook does with a surface

- A request from a device with `window` and `capture` carries that device's focused window as its image, the way a
  request at the desk carries the focused window there: `Images: 1 is the focused window on the Tablet (Notes:
  Shopping list). <owner> typed this on the Tablet.` Screenshots off and dark apply as at the desk: while dark nothing
  is captured.
- The `type` and `note` abilities are used only by skills that say so, through `relay.py surface type TEXT` and
  `relay.py surface note TEXT`, each one line with no control characters; how long a line may be is the client's own
  rule, which it answers with a status. `relay.py surface window` reads the focused window. Only Rook's own agent may
  run them, and each goes only to the device whose request runs now, and prints Rook's answer as one JSON line; with no
  device's request running, nothing takes it. Nothing is typed without the owner's yes in the conversation, and Rook
  logs no text it hands over.

## A client's own skills

A client that needs Rook to know something new, such as how to draft and send a chat reply through its `type` ability,
ships a Rook plugin: a folder with a `plugin.json` and its skills (see `desktop/plugin_loader.py`), installed in
`~/.config/rook/plugins/<id>/`. Plugins never run code in Rook; the client does the work behind its surface.

## Native phone client inputs (specification)

The browser web app is frozen, and a future native phone client uses the same device protocol (`desktop/server.py`).
No server code changes here until the native app work starts; push delivery is deferred with it.

- **Share to Rook:** uses the existing `POST /image` per file, then `POST /command` with `kind: "ask"` and the `images`
  count. A share with no caption sends a default sentence, because `ask` refuses empty text. Images live in memory only,
  so after a `409` or a Rook restart the client uploads every image for that request again before resending `ask`.
- **Approve:** uses the existing `card` command with the card id. A stale card answers `409`, and the client shows that
  the card is gone. A question card can be answered at the desk only, so it exposes no Approve action on the phone.
- **Reply:** sends a new `ask` command (a new turn). It does not answer an open card.
- **Idempotent command ids:** the client keeps the same `id` across retries of one action, so Rook admits a repeat once.
- **Dismiss everywhere:** the stored `card` event with `state: "resolved"` already propagates to every connected client.
- **Push as a hint:** a push payload holds ids only, never content, because push services are third parties. Before
  acting, the client fetches the live card over its paired connection. A push token registers under a paired device,
  lives with that device record, and is deleted when the device is revoked. Push key ownership (decision D11) is decided
  when native app work begins.
- **Authentication:** a native client sends the paired device cookie and `Origin` header as a browser does, or the
  server gains an explicit bearer header when native app work starts.
