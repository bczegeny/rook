"""Record the native player at 60 Hz. Put the built rook-particles executable on PATH."""
import argparse
import math
from pathlib import Path
import subprocess
import tempfile

FPS = 60
# One continuous simulation, including the flights between shapes.
CHAPTERS = [
    ("Presence", [
        ("rest", "At rest", 3.5), ("listening", "Listening", 4),
        ("transcribing", "Transcribing", 2.5), ("rook", "Thinking", 3),
        ("lattice", "Lattice", 2.5), ("astrolabe", "Astrolabe", 2.5),
        ("tesseract", "Tesseract", 2.5), ("speaking", "Speaking", 4),
        ("permission", "Permission", 2.5), ("error", "Error", 2.5),
    ]),
    ("Listening", [
        ("ear", "Orb", 2.5), ("ridges", "Ridges", 2.5), ("burst", "Burst", 2.5),
        ("halo", "Ripples", 3), ("helix", "Helix", 3),
    ]),
    ("Tools", [
        ("globe3_a", "Web search", 2.5), ("globe3_c", "Search results", 2.5),
        ("prism3", "File search", 3), ("read7_a", "Reading", 3),
        ("read7_b", "Reviewing", 3), ("writing2_a", "Writing", 3.5),
        ("writing2_b", "Editing", 3.5), ("prompt2_c", "Terminal", 2.5),
        ("cog2_a", "Skills", 2.5), ("book2_a", "Memory", 3),
        ("message2_c", "Messages", 2.5), ("message3_a", "Replies", 2.5),
        ("overlook3_b", "Threads", 2.5), ("overlook3_d", "Projects", 2.5),
        ("power", "Stop", 2), ("eye2_c", "Screenshot", 2.5),
        ("film2_b", "Video", 2.5), ("film3_c", "Playback", 2.5),
        ("git4_d", "Version control", 3), ("tiles2_a", "Windows", 2.5),
        ("tiles2_c", "Workspaces", 2.5), ("power2_a", "Services", 2.5),
        ("hourglass", "Timer", 3), ("spinner2_b", "Background work", 2.5),
        ("spinner2_c", "Waiting", 2.5),
    ]),
    ("Game tools", [
        ("figure2_a", "Characters", 3), ("exclaim2_a", "Quests", 3),
        ("chest2_a", "Items", 3), ("sword3_a", "Upgrades", 3),
        ("coins2_a", "Prices", 3), ("coins2_c", "Auctions", 3),
        ("pickaxe3_e", "Objects", 3), ("prism", "Waypoint", 2.5),
    ]),
    ("Light theme", [
        ("rest", "At rest", 3), ("listening", "Listening", 3),
        ("rook", "Thinking", 3), ("speaking", "Speaking", 3),
        ("quiet", "Quiet turn", 3),
    ]),
    ("Diagrams", [
        ("frame 480x226", "Media frame", 3), ("diagram", "Constellation", 7),
    ]),
    ("Orrery", [
        ("bang 2", "Big Bang", 5.5), ("loop", "Ten planets", 3.5),
        ("family", "Family colors", 4), ("light", "Moons and trails", 4),
        ("dark", "Hover", 3), ("return 2", "Dust return", 2.5),
        ("rest", "Home", 4.5),
    ]),
]

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Text,Noto Sans,30,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def stamp(tick):
    cs = round(tick * 100 / FPS)
    return f"0:{cs // 6000:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def score():
    cues, captions, tick = [], [HEADER], 0
    for section, (chapter, shots) in enumerate(CHAPTERS, 1):
        for command, title, seconds in shots:
            length = round(FPS * seconds)
            light = chapter == "Light theme" or command == "light"
            if command == "rest" or chapter == "Diagrams":
                cues.append((tick, "light" if light else "dark"))
            cues.append((tick, command))
            if command in ("listening", "speaking", "ear", "ridges", "burst", "halo", "helix"):
                for i in range(0, length - 12, 3):
                    t = i / FPS
                    energy = (0.5 + 0.5 * math.sin(15 * t + 1.8 * math.cos(7 * t))) ** 2
                    level = (0.08 + 0.92 * energy) * (0.6 + 0.35 * math.sin(4 * t + 1))
                    cues.append((tick + i, f"level {level:.5f}"))
            if command == "quiet" or title == "Home":
                for i in range(61):
                    zoom = 0.5 - 0.5 * math.cos(math.pi * i / FPS)
                    scale = 5 - 3 * zoom if command == "quiet" else 2 + 3 * zoom
                    cues.append((tick + length - 75 + i, f"scale {scale:.5f}"))
            if chapter == "Diagrams":
                if command == "diagram":
                    cues.extend((tick + (i + 1) * FPS, f"step {i}") for i in range(1, 6))
                cues.append((tick + length - 36, "clear"))
            if chapter == "Orrery" and command in ("loop", "family", "light", "dark"):
                index = {"loop": 7, "family": 4, "light": 8, "dark": 2}[command]
                cues.extend([(tick + 12, f"send {index}"), (tick + 66, f"hover {index}"),
                             (tick + 80, f"send {(index + 3) % 10}"), (tick + length - 15, "hover")])
            accent, ink = ("87591A", "1A202D") if light else ("D8AD66", "FFF1D3")
            for y, size, spacing, font, color, text, fade in [
                (96, 29, 10, "Noto Sans", accent, "ROOK", 0),
                (917, 57, 0, "Noto Serif", ink, title, 180),
                (985, 22, 4, "Noto Sans", accent, f"{section:02}   /   {chapter.upper()}", 0),
            ]:
                bgr = color[4:] + color[2:4] + color[:2]
                style = rf"{{\pos(960,{y})\fn{font}\fs{size}\fsp{spacing}\c&H{bgr}&\fad({fade},{fade})}}"
                captions.append(f"Dialogue: 0,{stamp(tick)},{stamp(tick+length)},Text,,0,0,0,,{style}{text}\n")
            tick += length
    return tick, "".join(f"{i} {cmd}\n" for i, cmd in sorted(cues, key=lambda e: e[0])), "".join(captions)


def record(output, encoder):
    frames, events, captions = score()
    print(f"Rendering {frames} frames at {FPS} fps", flush=True)
    with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryFile() as script:
        script.write(events.encode())
        script.seek(0)
        Path(temp, "titles.ass").write_text(captions)
        codec = (["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "constqp", "-qp", "13"]
                 if encoder == "nvenc" else ["-c:v", "libx264", "-crf", "13", "-preset", "veryfast"])
        with subprocess.Popen(["rook-particles", "--film", str(frames)], stdin=script, stdout=subprocess.PIPE) as proc:
            try:
                subprocess.run(["ffmpeg", "-nostdin", "-n", "-v", "error", "-f", "rawvideo",
                                "-pixel_format", "bgra", "-video_size", "1920x1080", "-framerate", str(FPS),
                                "-i", "-", "-vf", "ass=titles.ass,scale=out_color_matrix=bt709,format=yuv420p",
                                *codec, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                                "-movflags", "+faststart", str(output.resolve())], cwd=temp, stdin=proc.stdout, check=True)
            finally:
                proc.stdout.close()
            if proc.wait():
                raise SystemExit("Native renderer failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--encoder", choices=("x264", "nvenc"), default="x264")
    options = parser.parse_args()
    record(options.output, options.encoder)
