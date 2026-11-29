# Thin clients

A thin client is any front end that pairs with Rook the way the phone app does and leaves the thinking, memory, voice
and agent on the computer where Rook runs. The phone app in `phone/` is one. A tablet, a second laptop, or a game
overlay could be another; [rook-deck](https://github.com/bczegeny/rook-deck), kept outside this repository, is one
such client.

Rook already lets a client send words and recordings, follow a turn, hear its speech, and answer cards. Protocol
version 4 adds two things a client can do, both optional, so a version 1 to 3 client keeps working unchanged:

1. **Attach images** to a request: a photo, a screenshot, a picture of a page.
2. **Offer a surface**: a small HTTP endpoint on the client that Rook may call while a turn from that client runs, to
   see the client's focused window, capture it, type approved text into it, or hand an app on it a short note. With a
   surface, a request from that device carries the same screen context a request at the desk does.

The home network listener (`ROOK_PHONE_LISTEN`) lets clients on the LAN reach Rook without a tailnet.

## Listening on the home network

`ROOK_PHONE_LISTEN=<address>` (an IPv4 address of this computer, or `0.0.0.0`) makes the phone server also listen there,
on `ROOK_PHONE_PORT` (default: the loopback port, 47326). Unset, the server listens on loopback only, as before, and
the tailnet path is unchanged.

A connection on that address is accepted only with the Host it arrived on (`<address>:<port>`) and the Origin
`http://<address>:<port>`. Its cookie has no `Secure` flag, because the connection is plain http. A browser on plain
http cannot use the microphone (getUserMedia needs a secure page), so the phone app over the LAN can type and attach
images but not record; a native client is not affected.

## Protocol version 4

The snapshot's `protocol` field reads 4; a client reads a snapshot without it as version 1. Everything below needs a
paired device's cookie, and POSTs need the usual Origin.

### Attaching images

`POST /image` with the image as the body: `Content-Type: image/jpeg`, `image/png` or `image/webp`, at most 4 MB, and
`X-Rook-Command: <command id>`, the id of the request it belongs to. An optional `X-Rook-Image-Label` header (at most
80 characters of plain text) says what it is, such as `a photo` or `the whole window`. Answer
`{"ok": true, "image": "<id>"}`. The same bytes sent again with the same command id, as by a retry, are the same image:
the same id, counted once. A body whose first bytes are not its Content-Type's is refused with 415, a bad label or an
empty body with 400, a larger one with 413.

Upload the images first, then send the request (`POST /command` or `POST /audio`) with the same command id. A request
takes at most 4 images: a fifth is refused with 409. A device may upload a request's 4 at once, and may have at most 8
images (16 MB) waiting for their requests (429). The turn's first line then reads, for example, `Images: 1 is a photo
<owner> sent from the Pixel. <owner> typed this on the phone.`, with the device's name as it paired. Images not claimed by a
request within 10 minutes are dropped. Images follow Rook's settings: with screenshots off, or while Rook is dark,
they are dropped and the line says so.

### Offering a surface

`POST /command {"id": "<command id>", "kind": "surface", "port": <int>, "token": "<secret>", "abilities": [...]}`
registers the device's surface, in place of any it had; `{"kind": "surface", "port": null}` removes it. The token is 32
to 128 printable characters with no space. An ability Rook does not know is left out, so a newer client still
registers. Answer `{"ok": true, "surface": {"abilities": [...], "reachable": bool}}`, where reachable says whether
Rook can call it now (see below). Abilities, each optional:

| ability   | the client serves | Rook uses it for |
|-----------|-------------------|------------------|
| `window`  | `GET /window` → `{"app": str or null, "title": str or null, "width": int, "height": int}` | the focused window |
| `capture` | `GET /capture?x=&y=&w=&h=&scale=&kind=jpeg\|ppm` → image bytes; 503 with no frame | a screenshot of it, like the desk's |
| `type`    | `POST /type {"text": str, "approved": true}` → 200, 400, or 409 while busy | text the owner approved, typed into the focused window |
| `note`    | `POST /note {"text": str}` → 200, 404 or 503 | a short note for an app on the client, such as a game add-on |

Rook calls `http://<the address this device's connection came from>:<port>` with `Authorization: Bearer <token>`. It
never takes a host from the client, so a client cannot point Rook at another machine. The address counts while it is
fresh: an open event stream from it, or a request from it within the last 2 minutes. When the device's connection
arrives over loopback (as through `tailscale serve`), the surface is used only if the device also connects over the
home network listener later; until then it is registered but idle. Every call has a short time limit (1 s for
`/window`, 3 s for `/capture` and `/note`, 20 s for `/type`, which answers once the text is typed), and any failure
means no context, never a stuck turn.

The registration lives in the device store, so it survives a restart of Rook, and is dropped when the device is
revoked.

### What Rook does with a surface

- A request from a device with `window` and `capture` carries that device's focused window as its image, the way a
  request at the desk carries the focused window there: `Images: 1 is the focused window on the Tablet (Notes:
  Shopping list). <owner> typed this on the Tablet.` Screenshots off and dark apply as at the desk.
- The `type` and `note` abilities are used only by skills that say so, through `relay.py surface type TEXT` (at most
  255 characters) and `relay.py surface note TEXT` (at most 300), both one line with no control characters.
  `relay.py surface window` reads the focused window. Each goes only to the device whose request runs now, and
  prints Rook's answer as one JSON line; with no device's request running, nothing takes it. Nothing is typed without
  the owner's yes in the conversation, and Rook logs no text it hands over.

## A client's own skills

A client that needs Rook to know something new, such as how to draft and send a chat reply through its `type` ability,
ships a Rook plugin: a folder with a `plugin.json` and its skills (see `desktop/plugin_loader.py`), installed in
`~/.config/rook/plugins/<id>/`. Plugins never run code in Rook; the client does the work behind its surface.
