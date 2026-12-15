---
name: show
description: "Show ⟦owner⟧ a picture or animation in Rook's media viewer, or open a video in the system default media player. Use when ⟦owner⟧ asks to see an image, a render, a screenshot, a chart, or a video clip, from this machine or from another one, or when a thread's message hands you media meant for ⟦him⟧, such as \"show me\", \"let me see it\", \"pull up that image\", \"play the clip\", \"grab the picture from Fable\" or \"close the picture\"."
allowed-tools: Bash(/usr/bin/python ${CLAUDE_SKILL_DIR}/../../desktop/relay.py show *)
---

# Showing media

The relay script is `${CLAUDE_SKILL_DIR}/../../desktop/relay.py`. Run it with `/usr/bin/python`.

- `relay.py show /full/path/file.png --title "A few words"` shows a picture or animated GIF/WebP in Rook's media viewer.
- `relay.py show /full/path/file.mp4 --title "A few words"` opens a video in the system default media player. On Omarchy/Hyprland it floats centered at an appropriate size on the focused monitor, and playback stays open at the end so ⟦owner⟧ can scrub or replay it. During a turn, Rook holds the player launch until your short spoken intro finishes so you never talk over the video.
- `relay.py show /full/path/file.mp4 --title "A few words" --machine <machine>` copies a file from another machine into Rook's temporary media folder first. Picture copies are removed when the viewer closes, and video copies stay available while the external media player uses them.
- `relay.py show --close` closes Rook's picture viewer.

Pictures and animations (PNG, JPEG, WebP, GIF, AVIF) open in Rook's viewer and print `Shown.`, or `Shown, in place of ...` when replacing an open picture. Videos (MP4, MOV, WebM, MKV, AVI) open in the system default media player (staged to open right after your intro line when called during a turn). A refused file moves nothing on screen and prints why in plain words.

## When

- Show media when ⟦owner⟧ asks to see it. Also show it when a thread's message hands you media and says it is for ⟦him⟧.
- Never show a screenshot of ⟦owner⟧'s own screen back to ⟦him⟧, and never show files ⟦he⟧ did not ask about.
- A diagram of how things connect is not media. Write the `{diagram ...}` mark or use the draw skill instead.
- Show one thing at a time. A new show replaces an open picture automatically, so never close it first. You can step through a few files when ⟦verb:he asks|they ask⟧.
- When you do not know the file's full path, find it first. On another machine, read the thread or run `ls` through the machine's route. Never guess a path.

## How

1. Run `relay.py show` with the full path and a title of two to five words, such as "Login page, dark mode". The title shows under the frame for pictures and in the player title when supported.
2. **For videos:** say only one ultra-short intro line (two to six words, such as "Here's the latest clip.") in your own voice and personality. Never announce that it is on screen, never describe or narrate what is in it, and never add filler. The player opens automatically right after your short line finishes so ⟦owner⟧ watches in silence. Put any extra notes or details in the written card only. Share thoughts on the video only after ⟦owner⟧ finishes or asks.
3. **For pictures and animations:** ⟦owner⟧ can see it, so do not describe it. Say what a friend next to ⟦him⟧ would say: one short, real reaction with its reason, such as "I really like the texture on that." With nothing real to add, just say "Here it is." Name what it is only when ⟦he⟧ would not know, such as a file a thread sent: then one clause of context, not a description. Look at the file first when you have not seen it. Describe it only when ⟦verb:he asks|they ask⟧ what is in it.
4. When the command fails, say why in one sentence, in plain words.

⟦Owner⟧ closes Rook's picture viewer with Escape, a click on a still picture, or the corner close button. For an animated GIF or WebP, a click or Space pauses it. Videos stay open in the system media player until ⟦owner⟧ closes the player. Close the picture viewer yourself only when ⟦verb:he asks|they ask⟧.
