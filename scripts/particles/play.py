"""Launch only the native prototype. The events use the player's 60 Hz clock."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

parser = argparse.ArgumentParser(description="Rook particle prototype. Space toggles the Orrery. C changes colours. "
                                             "L switches themes. T or a click sends a trail. Escape closes the window.")
parser.add_argument("--orrery", action="store_true", help="Start with ten planets and twenty moons.")
parser.add_argument("--family", action="store_true", help="Use each family's colours.")
parser.add_argument("--light", action="store_true", help="Start with the light theme.")
parser.add_argument("--form", help="Choose an initial form such as listening, thinking, speaking or diagram.")
parser.add_argument("--activity", help="Choose a Rook activity such as WebSearch or Read.")
parser.add_argument("--events", type=Path, help="Read one tick and command per line, such as 120 activity Edit.")
parser.add_argument("--rotation", action="store_true", help="Play the showcase in the native window.")
parser.add_argument("--demo", action="store_true", help="Replay sends, a reversal and an audio envelope.")
parser.add_argument("--frames", type=int, help="Stop after this many window submissions.")
parser.add_argument("--bench", action="store_true", help="Measure the native scenes offscreen.")
parser.add_argument("--2x", dest="retina", action="store_true", help="Benchmark at double pixel density.")
parser.add_argument("--capture", type=Path, help="Write frames and motion samples for reference.py.")
args = parser.parse_args()
command = [os.environ["ROOK_PARTICLES"]] if "ROOK_PARTICLES" in os.environ else [
    shutil.which("cargo") or str(Path.home() / ".cargo/bin/cargo"), "run", "--locked", "--features", "player", "--manifest-path", str(Path(__file__).with_name("Cargo.toml")), "--"]
if args.orrery or args.demo:
    command.append("--orrery")
if args.family:
    command.append("--family")
script = "0 light\n" if args.light else ""
if args.form:
    script += f"0 {args.form}\n"
if args.activity:
    script += f"0 activity {args.activity}\n"
if args.rotation:
    from showcase import score

    frames, events, _ = score()
    script += "".join(line for line in events.splitlines(True) if " scale " not in line)
    args.frames = args.frames or frames
if args.events:
    script += args.events.read_text() + "\n"
if args.frames:
    command.extend(["--frames", str(args.frames)])
if args.bench:
    command.append("--bench")
if args.retina:
    command.append("--2x")
if args.capture:
    args.capture.mkdir(parents=True, exist_ok=True)
    command.extend(["--capture", str(args.capture)])
events = [(0, "send"), (60, "family"), (65, "send"), (120, "rest"), (155, "orrery"),
          (190, "level 0.35"), (195, "level 0.8"), (220, "send"), (280, "gold"), (300, "rest")]
if args.demo:
    script += "".join(f"{tick} {event}\n" for tick, event in events)
raise SystemExit(subprocess.run(command, input=script, text=True).returncode)
