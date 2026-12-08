#!/usr/bin/env python3
"""Every State: model-check each docs/formal/*.tla spec with everystate, against its own .cfg file.

everystate runs from PATH, else through "npx --yes everystate@0.4.2". npm stays offline, so a check never downloads.
Without everystate or a cached copy of it, the check is skipped with a note, so a contributor needs no Node.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
PINNED = "everystate@0.4.2"


def command():
    """The argv that runs everystate, or None."""
    if found := shutil.which("everystate"):
        return [found]
    if found := shutil.which("npx"):
        return [found, "--yes", PINNED]
    return None


def main():
    specs = sorted((ROOT / "docs/formal").glob("*.tla"))
    run = command()
    if not run:
        print("Every State skipped: neither everystate nor npx is on PATH.")
        return
    # Offline, with no install scripts, no log files and no update check.
    env = os.environ | {"npm_config_ignore_scripts": "true", "npm_config_offline": "true", "npm_config_logs_max": "0",
                        "npm_config_update_notifier": "false"}
    failed = []
    for spec in specs:
        done = subprocess.run([*run, spec.name], cwd=spec.parent, env=env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        out = done.stdout + done.stderr
        if "TLC2 Version" not in out:  # everystate never started: npx has no cached copy offline.
            print(f"Every State skipped: everystate did not start offline (exit {done.returncode}): "
                  f"{out.strip().splitlines()[0] if out.strip() else 'no output'}")
            return
        if done.returncode or "No error has been found" not in out:
            failed.append(spec.name)
            print(f"FAIL: {spec.name}\n{out.strip()[-1500:]}")
        else:
            states = next((line for line in out.splitlines() if "distinct states found" in line), "")
            print(f"ok    {spec.name}: {states}")
    if failed:
        sys.exit(f"Every State: {len(failed)} of {len(specs)} specs failed.")
    print(f"Every State: {len(specs)} specs pass.")


if __name__ == "__main__":
    main()
