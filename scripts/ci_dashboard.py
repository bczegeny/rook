#!/usr/bin/env python3
"""Rook's CI telemetry dashboard: one record per Linux CI run, a history file, and a self-contained HTML page.

  ci_dashboard.py record --log-dir D --cores N --wall S --wall-start T --vulkan true|false --cache-dir C --out-dir O
      Reads the run's track results, logs and 1 Hz samples from D. Prints the step summary's nerd-stats table. Appends
      one record to C/history.jsonl, writes C/dashboard.html, and copies both to O for the run's artifact.
  ci_dashboard.py render HISTORY OUT       Writes the page for a history file.
  ci_dashboard.py demo OUT_DIR             Writes a sample history and its page, for a preview or a check.
  ci_dashboard.py latest [--repo R]        Downloads the newest run's ci-dashboard artifact with gh and opens it.

Records are public, since the artifact is: they hold numbers, the commit, the branch and generic runner labels, never a
host name, an address, a user name or a path."""
import argparse
import base64
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent / "ci-dashboard"
TRACKS = ("release-checks", "parity", "rust-particles", "install-options")
KEEP = 500  # Records kept in history.jsonl. The page shows them all.


def read(path, default=""):
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return default


def track_results(log_dir, wall_start):
    """Each track's status, seconds and start offset from the run's wall clock start."""
    tracks = {}
    for name in TRACKS:
        parts = read(log_dir / f"{name}.res").split()
        if not parts:
            continue
        rc, secs = parts[0], int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        start = int(parts[2]) - wall_start if len(parts) > 2 and parts[2].isdigit() and wall_start else 0
        status = "skip" if rc == "SKIP" else "pass" if rc == "0" else "fail"
        tracks[name] = {"status": status, "secs": secs, "start": max(0, start)}
    return tracks


def rust_details(log_dir, has_vulkan):
    """Compile and test timings from cargo's own lines in the rust-particles log."""
    log = read(log_dir / "rust-particles.log")
    if not log:
        return None
    compiles = {profile: float(secs) for profile, secs in
                re.findall(r"Finished `(\w+)` profile .*? in ([\d.]+)s", log)}
    results = re.findall(r"test result: \w+\. (\d+) passed; (\d+) failed;.*?finished in ([\d.]+)s", log)
    split = read(log_dir / "rust-split.res").split()
    return {
        "test_compile_s": compiles.get("test"),
        "release_compile_s": compiles.get("release"),
        "tests_passed": sum(int(p) for p, _, _ in results),
        "tests_failed": sum(int(f) for _, f, _ in results),
        "tests_s": round(sum(float(s) for _, _, s in results), 2) if results else None,
        "gpu": has_vulkan,
        "test_step_s": int(split[0]) if len(split) > 1 else None,
        "build_step_s": int(split[1]) if len(split) > 1 else None,
    }


def cache_bytes(cache_dir):
    try:
        return int(subprocess.check_output(["du", "-sb", str(cache_dir)], text=True).split()[0])
    except (OSError, subprocess.CalledProcessError, ValueError, IndexError):
        return None


def git_subject(sha):
    try:
        return subprocess.check_output(["git", "log", "-1", "--format=%s", sha], text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def build_record(log_dir, cores, wall, wall_start, has_vulkan, cache_dir):
    stats = json.loads(read(log_dir / "stats.json", "{}") or "{}")
    tracks = track_results(log_dir, wall_start)
    checks = [{"name": n, "secs": int(s), "ok": r == "ok"} for r, n, s in
              re.findall(r"^(ok|FAIL)\s+(\S+)\s+\((\d+)\s*s\)", read(log_dir / "release-checks.log"), re.M)]
    rc_sum = sum(c["secs"] for c in checks)
    other = sum(tracks.get(t, {}).get("secs", 0) for t in TRACKS[1:])
    serial = (rc_sum or tracks.get("release-checks", {}).get("secs", 0)) + other
    # A rough 4-core single-job runner: release-checks at about 4 workers, then the other tracks one after another.
    four_core = round((rc_sum / 3.2 if rc_sum else tracks.get("release-checks", {}).get("secs", 0)) + other)
    env = os.environ
    sha = env.get("GITHUB_SHA", "")
    server, repo, run_id = env.get("GITHUB_SERVER_URL", ""), env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_RUN_ID", "")
    return {
        "v": 1,
        "run_id": run_id,
        "run_number": int(env.get("GITHUB_RUN_NUMBER", "0") or 0),
        "attempt": int(env.get("GITHUB_RUN_ATTEMPT", "1") or 1),
        "url": f"{server}/{repo}/actions/runs/{run_id}" if server and repo and run_id else "",
        "event": env.get("GITHUB_EVENT_NAME", ""),
        "branch": env.get("GITHUB_HEAD_REF") or env.get("GITHUB_REF_NAME", ""),
        "sha": sha,
        "subject": git_subject(sha) if sha else "",
        "time": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "fail" if any(t["status"] == "fail" for t in tracks.values()) else "pass",
        "wall_s": wall,
        "runner": {"label": f"{cores}-core Linux runner", "cores": cores, "mem_gib": stats.get("mem_total_gib")},
        "tracks": tracks,
        "checks": checks,
        "rust": rust_details(log_dir, has_vulkan),
        "cpu": {"avg": stats.get("cpu_avg_pct"), "peak": stats.get("cpu_peak_pct"),
                "load_peak": stats.get("load_peak_1m"), "runnable_peak": stats.get("runnable_peak"),
                "series": stats.get("cpu_series", [])},
        "mem": {"base": stats.get("mem_base_gib"), "peak": stats.get("mem_peak_gib"),
                "delta": stats.get("mem_delta_gib"), "series": stats.get("mem_series", [])},
        "load_series": stats.get("load_series", []),
        "serial_s": serial,
        "four_core_s": four_core,
        "cache_bytes": cache_bytes(cache_dir),
    }


def summary(rec):
    """The step summary's nerd-stats table, as the workflow printed it before the dashboard."""
    cores, cpu, mem, rust, wall = rec["runner"]["cores"], rec["cpu"], rec["mem"], rec["rust"], max(1, rec["wall_s"])
    lines = ["", "### Hardware & Speedup Nerd Stats", "| Metric | Value |", "|---|---|"]
    if cpu["avg"] is not None:
        lines += [
            f"| CPU utilization | avg **{cpu['avg']}%** (~{round(cpu['avg'] * cores / 100, 1)}/{cores} cores), peak "
            f"**{cpu['peak']}%** (~{round(cpu['peak'] * cores / 100, 1)}/{cores} cores) |",
            f"| Peak load / runnable | 1m load **{cpu['load_peak']}**, peak **{cpu['runnable_peak']}** runnable threads |",
            f"| RAM usage (for VM sizing) | peak **{mem['peak']} GiB** of {rec['runner']['mem_gib']} GiB (baseline "
            f"{mem['base']} GiB, CI delta **+{mem['delta']} GiB**) |"]
    if rust and rust["test_step_s"] is not None:
        mode = f"{rust['tests_passed']} wgpu tests + compile" if rust["gpu"] else "test compile only"
        lines.append(f"| Rust particles (`scripts/particles`) | `cargo test` ({mode}): **{rust['test_step_s']}s**, "
                     f"`cargo build --release`: **{rust['build_step_s']}s** |")
    lines += [f"| Total parallel wall clock | **{rec['wall_s']}s** across {len(rec['checks'])} checks + 3 tracks |",
              f"| Speedup vs serial / est. 4-core | **{rec['serial_s'] / wall:.1f}x** vs serial (~{rec['serial_s']}s), "
              f"**~{rec['four_core_s'] / wall:.1f}x** vs est. 4-core single-job (~{rec['four_core_s']}s) |"]
    size = rec["cache_bytes"]
    lines.append(f"| Persistent CI cache (`~/.cache/rook-ci`) | **{f'{size / 2 ** 30:.1f} GiB' if size else 'n/a'}** |")
    lines.append("| Dashboard | download the `ci-dashboard` artifact and open `dashboard.html` |")
    return "\n".join(lines)


def load_history(path):
    records = []
    for line in read(path).splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:
            continue  # A torn line costs that one record, never the page.
    return records


def render(records, out):
    fonts = {name: base64.b64encode((HERE / f"martian-mono-{name}.woff2").read_bytes()).decode()
             for name in ("condensedregular", "condensedmedium", "medium")}
    page = (HERE / "dashboard.html").read_text()
    for name, data in fonts.items():
        page = page.replace(f"__FONT_{name.upper()}__", data)
    # "</" inside a script block would end it early, so it is escaped in the embedded JSON.
    data = json.dumps({"runs": records,
                       "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
                      separators=(",", ":")).replace("</", "<\\/")
    Path(out).write_text(page.replace("__DATA__", data))


def record_command(args):
    log_dir, cache_dir, out_dir = Path(args.log_dir), Path(args.cache_dir), Path(args.out_dir)
    rec = build_record(log_dir, args.cores, args.wall, args.wall_start, args.vulkan == "true", cache_dir)
    print(summary(rec))
    history = cache_dir / "history.jsonl"
    records = (load_history(history) + [rec])[-KEEP:]
    with tempfile.NamedTemporaryFile("w", dir=cache_dir, delete=False) as tmp:
        tmp.write("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records))
    os.replace(tmp.name, history)
    render(records, cache_dir / "dashboard.html")
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in ("history.jsonl", "dashboard.html"):
        shutil.copy(cache_dir / name, out_dir / name)


def demo_records():
    """A sample history: twelve runs shaped like the 48-core runner's real ones, the newest from a measured run."""
    import math
    import random
    rng = random.Random(7)
    runs, now = [], datetime.datetime(2026, 12, 15, 21, 40, tzinfo=datetime.timezone.utc)
    subjects = ["Cache Noto fonts in Linux CI", "Ship six start and six end talk sounds", "Lock Panel width to the exclusive zone",
                "Add Overlay class defaults for __new__ checks", "Widen Panel edge snap", "Play the picked talk cues",
                "Show Rook moving from Panel to Overlay in the README", "Make the talk release a dry double",
                "Isolate the fontconfig cache in Linux CI", "Speed up the parity mutation check",
                "Remove private names from tracked docs", "Add the hardware nerd-stats summary card"]
    check_names = ("agent-inbox agy-harness antigravity-home codex-harness desk formal jobs lint mailbox models "
                   "overlay-placement overlay-viewer phone-forms pi-harness recall reflect relay relay-dream-arcs "
                   "relay-herdr relay-memory relay-plugins relay-settings relay-shared-memory relay-verify render "
                   "restart-needs rook-agent rook-dark rook-desktop rook-journal rook-mailbox rook-replay rook-restart "
                   "rook-speech rook-start rook-steps rook-timing server snapshot speech-warm speech-words start-limit "
                   "surface t3-state turn-end update-check watch work phone flights boundaries install onboard "
                   "settings-file state-paths check-guard voice banner parity-mutate").split()
    for i in range(12):
        newest = i == 11
        cold = i in (0, 6)  # A fresh cache: the newest run is warm, as the measured one was.
        rc, parity, rust, install = (78, 104, 38, 22) if newest else (
            rng.randint(74, 96), rng.randint(98, 124), 92 if cold else rng.randint(30, 44), rng.randint(19, 27))
        wall = 112 if newest else max(rc, parity, rust, install) + rng.randint(4, 12)
        status = "fail" if i == 3 else "pass"
        n = wall
        cpu, mem, load = [], [], []
        peak_ram = 21.5 if newest else rng.uniform(17, 27)
        for t in range(n):
            ramp = min(1, t / 6)
            busy = 0.78 if t < rc else 0.34 if t < parity else 0.06
            v = 100 * ramp * busy * (0.9 + 0.12 * math.sin(t / 3.1) + rng.uniform(-0.06, 0.06))
            cpu.append(max(1, min(99, round(v))))
            mem.append(round(9.6 + peak_ram * ramp * (1 if t < rc else 0.45) + rng.uniform(-0.6, 0.6), 1))
            load.append(round(48 * ramp * busy * 1.1 + rng.uniform(-1, 1), 1))
        checks = sorted(({"name": c, "secs": max(1, int(rng.expovariate(1 / 6))), "ok": True} for c in check_names),
                        key=lambda c: -c["secs"])
        checks[0]["secs"] = 61 if newest else rng.randint(52, 66)
        if status == "fail":
            checks[4]["ok"] = False
        runs.append({
            "v": 1, "run_id": str(49666718276 - (11 - i) * 1873), "run_number": 120 + i, "attempt": 1, "url": "",
            "event": "push", "branch": "dev", "sha": "%040x" % rng.getrandbits(160), "subject": subjects[i],
            "time": (now - datetime.timedelta(hours=(11 - i) * 3.4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": status, "wall_s": wall,
            "runner": {"label": "48-core Linux runner", "cores": 48, "mem_gib": 499.0},
            "tracks": {"release-checks": {"status": "fail" if status == "fail" else "pass", "secs": rc, "start": 0},
                       "parity": {"status": "pass", "secs": parity, "start": 0},
                       "rust-particles": {"status": "pass", "secs": rust, "start": 0},
                       "install-options": {"status": "pass", "secs": install, "start": 0}},
            "checks": checks,
            "rust": {"test_compile_s": 32.0 if cold else 0.06 if newest else round(rng.uniform(0.05, 0.4), 2),
                     "release_compile_s": 45.86 if cold else 0.06 if newest else round(rng.uniform(0.04, 0.2), 2),
                     "tests_passed": 26, "tests_failed": 0, "tests_s": 37.17 if newest else round(rng.uniform(29, 38), 2),
                     "gpu": True, "test_step_s": 70 if cold else 37, "build_step_s": 46 if cold else 1},
            "cpu": {"avg": round(sum(cpu) / n, 1), "peak": float(max(cpu)), "load_peak": max(load),
                    "runnable_peak": rng.randint(52, 71), "series": cpu},
            "mem": {"base": 9.6, "peak": max(mem), "delta": round(max(mem) - 9.6, 2), "series": mem},
            "load_series": load,
            "serial_s": sum(c["secs"] for c in checks) + parity + rust + install,
            "four_core_s": round(sum(c["secs"] for c in checks) / 3.2) + parity + rust + install,
            "cache_bytes": int((14.2 + i * 0.05) * 2 ** 30),
        })
    return runs


def latest_command(args):
    """Download the newest Linux CI run's dashboard with gh and open it in the browser."""
    run = subprocess.check_output(["gh", "run", "list", "--repo", args.repo, "--workflow", "Linux CI", "--limit", "1",
                                   "--json", "databaseId", "--jq", ".[0].databaseId"], text=True).strip()
    if not run:
        sys.exit("No Linux CI run was found.")
    target = Path(tempfile.gettempdir()) / f"rook-ci-dashboard-{run}"
    if not (target / "dashboard.html").exists():
        subprocess.run(["gh", "run", "download", run, "--repo", args.repo, "--name", "ci-dashboard",
                        "--dir", str(target)], check=True)
    page = target / "dashboard.html"
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, str(page)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"Opened the dashboard for run {run}: {page}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--log-dir", required=True)
    rec.add_argument("--cores", type=int, required=True)
    rec.add_argument("--wall", type=int, required=True)
    rec.add_argument("--wall-start", type=int, default=0)
    rec.add_argument("--vulkan", default="false")
    rec.add_argument("--cache-dir", required=True)
    rec.add_argument("--out-dir", required=True)
    ren = sub.add_parser("render")
    ren.add_argument("history")
    ren.add_argument("out")
    dem = sub.add_parser("demo")
    dem.add_argument("out_dir")
    lat = sub.add_parser("latest")
    lat.add_argument("--repo", default="topmass/rook")
    args = parser.parse_args()
    if args.command == "record":
        record_command(args)
    elif args.command == "render":
        render(load_history(args.history), args.out)
    elif args.command == "demo":
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        records = demo_records()
        (out / "history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
        render(records, out / "dashboard.html")
        print(out / "dashboard.html")
    else:
        latest_command(args)


if __name__ == "__main__":
    main()
