#!/usr/bin/env bash
# Run with scripts/release-checks install-options.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHONPATH="$root/desktop" PYTHONDONTWRITEBYTECODE=1 python3 -c 'import desk; desk.refuse_real_state()'
cache="$XDG_CACHE_HOME/install-options"
bin="$XDG_RUNTIME_DIR/bin"
mkdir -p "$cache" "$bin"
stub() {
  printf '#!/bin/sh\n%s\n' "$2" > "$bin/$1"
  chmod +x "$bin/$1"
}
stub uname 'case "$1" in -s) echo Darwin;; -m) echo arm64;; *) exit 1;; esac'
stub sysctl 'case "$2" in hw.memsize) echo "${ROOK_TEST_MEMSIZE:-17179869184}";; machdep.cpu.brand_string) echo "Apple M1";; *) exit 1;; esac'
stub sw_vers 'echo 14.0'
stub xcode-select 'exit 0'
stub ffmpeg 'exit 0'
for forbidden in curl launchctl sudo claude codex agy pi; do
  stub "$forbidden" 'exit 97'
done
export PATH="$bin:/usr/bin:/bin"

dry_run() {
  bash "$root/install/install.sh" --dry-run --voice-model no --recogniser no --service no "$@"
}

source="https://example.invalid/rook.git"
out="$(dry_run --mac-host helper --build-particles)"
[[ "$out" == *"librook_particles.a"* && "$out" == *"Would build"* && "$out" == *"skipping prebuilt download"* ]]
stub xcode-select 'exit 97'
out="$(dry_run)"
[[ "$out" == *"librook_particles_v2.dylib"* && "$out" == *"UV_PYTHON_INSTALL_DIR="* && "$out" == *"tier 1"* && "$out" != *"Python shim"* && "$out" != *"build and sign"* ]]
out="$(dry_run --mac-tier=2 --build-particles)"
[[ "$out" == *"librook_particles_v2.dylib"* && "$out" == *"Would build"* && "$out" == *"Python shim"* ]]
stub xcode-select 'exit 0'
out="$(ROOK_BUILD_PARTICLES=1 dry_run --no-particles)"
[[ "$out" == *"Skipped native particles"* && "$out" != *"Would build"* ]]
expected="$(dry_run --source "$source" --from-cache "$cache" --voice small)"
for form in split equals; do
  if [ "$form" = split ]; then
    out="$(dry_run --from "$source" --from-cache="$cache" --voice small)"
  else
    out="$(dry_run --from="$source" --from-cache "$cache" --voice small)"
  fi
  [[ "$out" == "$expected" && "$out" == *"Source:     $source"* && "$out" == *"Cache:      $cache"* ]]
done

out="$(sh "$root/install/get.sh" "$root" --dry-run --service no)"
[[ "$out" == *"Voice:      medium"* ]]
out="$(sh "$root/install/get.sh" "$root" --dry-run --service no --voice small)"
[[ "$out" == *"Voice:      small"* ]]
out="$(ROOK_TEST_MEMSIZE=8589934592 sh "$root/install/get.sh" "$root" --dry-run --service no)"
[[ "$out" == *"needs Apple Silicon and 16 GB of memory"* && "$out" == *"Voice:      small"* ]]
out="$(ROOK_TEST_MEMSIZE=8589934592 dry_run --voice medium)"
[[ "$out" == *"needs Apple Silicon and 16 GB of memory"* && "$out" == *"Voice:      small"* ]]

# Keep the offline install away from the release runner's links to real speech caches.
export XDG_DATA_HOME="$cache/data" XDG_CACHE_HOME="$cache" XDG_CONFIG_HOME="$cache/config"
data="$XDG_DATA_HOME/rook"
legacy="$HOME/Library/Caches/airtype/models/example"
model="$cache/custom models/example"
settings="$XDG_CONFIG_HOME/rook/settings.json"
mkdir -p "$data/live/desktop" "$data/venv/bin" "$data/voice-phonon/bin" "$legacy"
touch "$data/live/desktop/rook.py"
stub uv 'case "$1:$2" in
  python:list) echo "cpython-3.12.14-macos-aarch64-none" ;;
  python:install)
    [ "$3" = 3.12.14 ] && [ "$UV_PYTHON_INSTALL_DIR" = "$XDG_DATA_HOME/rook/python" ] || exit 97
    dest="$UV_PYTHON_INSTALL_DIR/cpython-$3-macos-aarch64-none/bin"
    mkdir -p "$dest"
    ln -sf /usr/bin/python3 "$dest/python3.12" || exit 97 ;;
  *) exit 0 ;;
esac'
# Stand in for package imports, Phonon and AirType. Run the real settings writer.
cat >"$data/venv/bin/python" <<'SH'
#!/bin/sh
case "$1:$2" in
  -c:import*|-:*/snapshots/*) exit 0 ;;
  -:parakeet-*)
    if [ "$#" = 3 ]; then
      printf valid | cmp -s - "$3/tokens.txt"
      exit $?
    fi
    dir="$XDG_CACHE_HOME/custom models/example"
    printf "%s\n" "$2" example 1KB example.invalid "$dir"
    if [ -f "$dir/tokens.txt" ]; then echo 1; else echo 0; fi ;;
  -:*/settings.json|*/desktop/relay.py:verify|*/desktop/mac_host.py:--make-tier2-shim) exec /usr/bin/python3 "$@" ;;
  *) exit 97 ;;
esac
SH
chmod +x "$data/venv/bin/python"
ln -s "$data/venv/bin/python" "$data/voice-phonon/bin/python"
cat >"$data/live/desktop/relay.py" <<'PY'
import os, sys
assert sys.argv[1:] == ["verify", "--only", "python,models"]
assert "XDG_CONFIG_HOME" not in os.environ and "XDG_CACHE_HOME" not in os.environ
print("Verified without XDG")
if os.getenv("FAIL_VERIFY"):
    sys.exit("Fix: Restore the model.")
PY
install_mac() {
  bash "$root/install/install.sh" --from-cache "$cache" --use-existing-env --no-particles \
    --voice-model no --recogniser no --service no --agent codex
}

printf wrong >"$legacy/tokens.txt"
rc=0
out="$(install_mac)" || rc=$?
[[ "$rc" == 2 && ! -e "$model" && "$out" != *"Verified without XDG"* ]]
grep -qx wrong "$legacy/tokens.txt"
python3 -c 'import json, sys
saved = json.load(open(sys.argv[1]))
assert saved["voice_pace"] == -0.2 and saved["voice_medium"] == "sound-engineer"
saved.update(voice_pace=0.1, voice_medium="quiet-pilot", voice_engine="medium")
json.dump(saved, open(sys.argv[1], "w"))' "$settings"

printf valid >"$legacy/tokens.txt"
out="$(install_mac)"
cmp "$legacy/tokens.txt" "$model/tokens.txt"
[[ "$out" == *"$legacy ("[0-9]* && "$out" == *"Verified without XDG"* && "$out" != *"Download the speech recogniser"* ]]
python3 -c 'import json, sys
saved = json.load(open(sys.argv[1]))
assert (saved["voice_pace"], saved["voice_medium"], saved["voice_engine"]) == (0.1, "quiet-pilot", "medium")' "$settings"

rc=0
out="$(FAIL_VERIFY=1 install_mac 2>&1)" || rc=$?
[[ "$rc" == 1 && "$out" == *"Fix: Restore the model."* && "$out" != *"Rook install complete"* ]]

mv "$model" "$model.saved"
ln -s "$model.missing" "$model"
rc=0
out="$(install_mac)" || rc=$?
[[ "$rc" == 2 && -L "$model" && ! -e "$model.missing" ]]
out="$(sh "$root/install/get.sh" "$root" --dry-run --use-existing-env --service no)"
[[ "$out" == *"Voice:      medium (kept from your settings)"* ]]

# Verify package-particles.sh --check across all four Linux + macOS release targets (static + macOS dylib) and --fingerprint.
for target in x86_64-unknown-linux-gnu aarch64-unknown-linux-gnu aarch64-apple-darwin x86_64-apple-darwin; do
  out="$(sh "$root/scripts/package-particles.sh" --check --version main --target "$target")"
  [[ "$out" == *"rook-particles-main-$target.tar.gz"* && "$out" == *"ABI 2"* ]]
done
for target in aarch64-apple-darwin x86_64-apple-darwin; do
  out="$(sh "$root/scripts/package-particles.sh" --check --format dylib --version main --target "$target")"
  [[ "$out" == *"rook-particles-dylib-main-$target.tar.gz (librook_particles.dylib, ABI 2)"* ]]
done
fp="$(sh "$root/scripts/package-particles.sh" --fingerprint)"
[[ "$fp" =~ ^[0-9a-f]{64}$ ]]

# Verify dry-run shows native-main prebuilt fetch, and invalid ROOK_PARTICLES_RELEASE dies cleanly.
out="$(dry_run --use-existing-env)"
[[ "$out" == *"aarch64-apple-darwin"* && "$out" == *"native-main"* ]]
rc=0
out="$(ROOK_PARTICLES_RELEASE=bad dry_run --use-existing-env 2>&1)" || rc=$?
[[ "$rc" -ne 0 && "$out" == *"Invalid ROOK_PARTICLES_RELEASE"* && "$out" != *"command not found"* ]]

# Verify prebuilt native-main download, SHA-256 check, and tamper rejection without Cargo or rustup.
rm -f "$model"
mv "$model.saved" "$model"
release_dir="$cache/release"
mkdir -p "$release_dir"
for format in a dylib; do
python3 - "$release_dir" "$format" <<'PY'
import gzip, hashlib, io, json, sys, tarfile
from pathlib import Path

out = Path(sys.argv[1])
lib_name = "librook_particles." + sys.argv[2]
lib_bytes = b"!<arch>\nfake-metal-staticlib"
lib_sha = hashlib.sha256(lib_bytes).hexdigest()
manifest = dict(version="main", abi_version=2, target="aarch64-apple-darwin", filename=lib_name,
                sha256=lib_sha, raw_bytes=len(lib_bytes), commit="a" * 40)
tar_buf = io.BytesIO()
with tarfile.open(fileobj=tar_buf, mode="w") as tar:
    for fname, payload in [(lib_name, lib_bytes), ("SHA256SUMS.txt", f"{lib_sha}  {lib_name}\n".encode()),
                           ("particles-manifest.json", json.dumps(manifest).encode())]:
        info = tarfile.TarInfo(fname)
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
prefix = "rook-particles-dylib" if sys.argv[2] == "dylib" else "rook-particles"
archive_name = f"{prefix}-main-aarch64-apple-darwin.tar.gz"
archive_bytes = gzip.compress(tar_buf.getvalue(), 9, mtime=0)
(out / archive_name).write_bytes(archive_bytes)
with (out / "SHA256SUMS.txt").open("a") as sums:
    sums.write(f"{hashlib.sha256(archive_bytes).hexdigest()}  {archive_name}\n")
PY
done

stub uv 'case "$1:$2" in
  python:list) echo "cpython-3.12.14-macos-aarch64-none" ;;
  python:install)
    [ "$3" = 3.12.14 ] && [ "$UV_PYTHON_INSTALL_DIR" = "$XDG_DATA_HOME/rook/python" ] || exit 97
    dest="$UV_PYTHON_INSTALL_DIR/cpython-$3-macos-aarch64-none/bin"
    mkdir -p "$dest"
    ln -sf /usr/bin/python3 "$dest/python3.12" || exit 97 ;;
  *) exit 0 ;;
esac'
stub cargo 'echo "cargo should not be invoked" >&2; exit 97'
stub rustup 'echo "rustup must never be invoked" >&2; exit 97'
cat >"$bin/curl" <<SH
#!/bin/sh
set -eu
out=""
proto=""
url=""
while [ "\$#" -gt 0 ]; do
  case "\$1" in
    -o) out="\$2"; shift 2 ;;
    --proto) proto="\$2"; shift 2 ;;
    --max-time) shift 2 ;;
    --) shift; url="\$1"; shift ;;
    -*) shift ;;
    *) url="\$1"; shift ;;
  esac
done
[ "\$proto" = "=https" ] || exit 91
case "\$url" in
  https://github.com/topmass/rook/releases/download/native-main/SHA256SUMS.txt)
    cp "$release_dir/SHA256SUMS.txt" "\$out" ;;
  https://github.com/topmass/rook/releases/download/native-main/rook-particles-main-aarch64-apple-darwin.tar.gz)
    cp "$release_dir/rook-particles-main-aarch64-apple-darwin.tar.gz" "\$out" ;;
  https://github.com/topmass/rook/releases/download/native-main/rook-particles-dylib-main-aarch64-apple-darwin.tar.gz)
    cp "$release_dir/rook-particles-dylib-main-aarch64-apple-darwin.tar.gz" "\$out" ;;
  *) exit 92 ;;
esac
SH
chmod +x "$bin/curl"
cp "$bin/curl" "$cache/prebuilt-curl"

# Point HOME to scratch so ~/.cargo/bin on the host never leaks into the test.
out="$(HOME="$cache/empty-home" bash "$root/install/install.sh" --use-existing-env --voice-model no --recogniser no --service no --agent codex)"
[[ "$out" == *"Native Rust particle library at $data/native/librook_particles_v2.dylib (prebuilt (native-main))"* ]]
[[ "$(cat "$data/native/librook_particles_v2.dylib")" == *"fake-metal-staticlib"* ]]

# Tampered archive must be rejected loudly and never staged — AND must never implicitly invoke cargo!
rm -f "$data/native/librook_particles_v2.dylib"
stub cargo 'echo "implicit cargo must not run on download failure" >&2; exit 97'
printf 'corrupt' >"$release_dir/rook-particles-dylib-main-aarch64-apple-darwin.tar.gz"
out="$(HOME="$cache/empty-home" bash "$root/install/install.sh" --use-existing-env --voice-model no --recogniser no --service no --agent codex 2>&1)"
[[ ! -e "$data/native/librook_particles_v2.dylib" && "$out" == *"WARNING: Could not fetch verified prebuilt native Rust particles"* && "$out" == *"--build-particles"* ]]

# --build-particles skips curl completely, runs local build, persists mode="local", and skips rebuild when unchanged!
stub curl 'echo "curl must not run in local build mode" >&2; exit 97'
stub cargo 'exit 0'
mkdir -p "$data/live/scripts"
cat >"$data/live/scripts/package-particles.sh" <<'SH'
#!/bin/sh
set -eu
if [ "${1:-}" = "--fingerprint" ]; then
  echo "1111111111111111111111111111111111111111111111111111111111111111"
  exit 0
fi
out=""
format=a
while [ "$#" -gt 0 ]; do
  case "$1" in
    --out) out="$2"; shift 2 ;;
    --format) format="$2"; shift 2 ;;
    *) shift ;;
  esac
done
printf 'local-built-%s' "$format" >"$out/librook_particles.$format"
if [ -n "${ROOK_TEST_BUILD_LOG:-}" ]; then echo built >>"$ROOK_TEST_BUILD_LOG"; fi
SH
chmod +x "$data/live/scripts/package-particles.sh"
build_log="$cache/local-builds.log"
rm -f "$build_log"
out="$(ROOK_TEST_BUILD_LOG="$build_log" HOME="$cache/empty-home" bash "$root/install/install.sh" --build-particles --use-existing-env --voice-model no --recogniser no --service no --agent codex 2>&1)"
[[ "$out" == *"Native Rust particle library at $data/native/librook_particles_v2.dylib (local Cargo build)"* ]]
[[ "$(wc -l < "$build_log")" -eq 1 ]]
python3 -c 'import json, sys
m = json.load(open(sys.argv[1]))
assert m["particles_mode"] == "local", m
pe = [e for e in m["entries"] if e.get("role") == "particles"][0]
assert pe["mode"] == "local" and pe["source_fingerprint"] == "1" * 64, pe' "$data/install-manifest.json"

# Rerun without flags honors persisted local mode AND skips recompiling when source fingerprint is unchanged!
out="$(ROOK_TEST_BUILD_LOG="$build_log" HOME="$cache/empty-home" bash "$root/install/install.sh" --use-existing-env --voice-model no --recogniser no --service no --agent codex 2>&1)"
[[ "$out" == *"already up to date at $data/native/librook_particles_v2.dylib (local Cargo build)"* ]]
[[ "$(wc -l < "$build_log")" -eq 1 ]]

# --no-particles preserves stored local mode.
out="$(HOME="$cache/empty-home" bash "$root/install/install.sh" --no-particles --use-existing-env --voice-model no --recogniser no --service no --agent codex 2>&1)"
[[ "$out" == *"Skipped native particles"* ]]
python3 -c 'import json, sys; assert json.load(open(sys.argv[1]))["particles_mode"] == "local"' "$data/install-manifest.json"

# --prebuilt-particles fails cleanly without flipping persisted local mode when fetch fails.
rc=0
out="$(HOME="$cache/empty-home" bash "$root/install/install.sh" --prebuilt-particles --use-existing-env --voice-model no --recogniser no --service no --agent codex 2>&1)" || rc=$?
[[ "$rc" -ne 0 && "$out" == *"kept existing mode untouched"* ]]
python3 -c 'import json, sys; assert json.load(open(sys.argv[1]))["particles_mode"] == "local"' "$data/install-manifest.json"

# Local mode without cargo stops cleanly with an actionable error when a rebuild is needed.
rm -f "$bin/cargo" "$data/native/librook_particles_v2.dylib"
rc=0
out="$(HOME="$cache/empty-home" bash "$root/install/install.sh" --use-existing-env --voice-model no --recogniser no --service no --agent codex 2>&1)" || rc=$?
[[ "$rc" -ne 0 && "$out" == *"Cargo is not installed"* && "$out" == *"--prebuilt-particles"* ]]

# Restore uncorrupted dylib archive and verify default Python login service without --mac-host or compiler.
cp "$release_dir/rook-particles-main-aarch64-apple-darwin.tar.gz" "$release_dir/.keep"
python3 - "$release_dir" <<'PY'
import gzip, hashlib, io, json, sys, tarfile
from pathlib import Path
out = Path(sys.argv[1])
lib_name = "librook_particles.dylib"
lib_bytes = b"!<arch>\nfake-metal-staticlib"
lib_sha = hashlib.sha256(lib_bytes).hexdigest()
manifest = dict(version="main", abi_version=2, target="aarch64-apple-darwin", filename=lib_name,
                sha256=lib_sha, raw_bytes=len(lib_bytes), commit="a" * 40)
tar_buf = io.BytesIO()
with tarfile.open(fileobj=tar_buf, mode="w") as tar:
    for fname, payload in [(lib_name, lib_bytes), ("SHA256SUMS.txt", f"{lib_sha}  {lib_name}\n".encode()),
                           ("particles-manifest.json", json.dumps(manifest).encode())]:
        info = tarfile.TarInfo(fname); info.size = len(payload); tar.addfile(info, io.BytesIO(payload))
(out / "rook-particles-dylib-main-aarch64-apple-darwin.tar.gz").write_bytes(gzip.compress(tar_buf.getvalue(), 9, mtime=0))
PY
cp "$cache/prebuilt-curl" "$bin/curl"
stub xcode-select 'exit 97'
mkdir -p "$data/live/launchd" "$data/venv/lib/python3.12/site-packages"
cp "$root/launchd/install.sh" "$data/live/launchd/"
cp "$root/desktop/mac_host.py" "$root/desktop/mac_host_metal.py" "$data/live/desktop/"
install_python_host() {
  HOME="$cache/empty-home" ROOK_SYSTEM_APPS="$cache/no-apps" bash "$root/install/install.sh" \
    --use-existing-env --voice-model no --recogniser no --service yes --agent codex "$@"
}
out="$(install_python_host --prebuilt-particles)"
[[ "$out" == *"librook_particles_v2.dylib (prebuilt (native-main))"* && -s "$data/native/librook_particles_v2.dylib" ]]
plist="$cache/empty-home/Library/LaunchAgents/com.rook.companion.plist"
python3 - "$data" "$plist" "$cache/empty-home/Applications/Rook.app" <<'PY'
import json, plistlib, sys
from pathlib import Path
root = Path(sys.argv[1])
manifest = json.loads((root / "install-manifest.json").read_text())
assert (manifest["mac_host"], manifest["mac_tier"], manifest["mac_python"]) == ("python", 1, "3.12.14")
assert not Path(sys.argv[3]).exists()
agent = plistlib.loads(Path(sys.argv[2]).read_bytes())
assert agent["ProgramArguments"][:2] == [str(root / "venv/bin/python"), str(root / "live/desktop/rook.py")]
env = agent["EnvironmentVariables"]
assert env["ROOK_MAC_HOST"] == "python" and env["ROOK_MAC_TIER"] == "1" and ".cargo/bin" in env["PATH"]
PY
stub cargo 'exit 0'
stub curl 'exit 97'
out="$(install_python_host --build-particles)"
[[ "$(cat "$data/native/librook_particles_v2.dylib")" == local-built-dylib ]]
out="$(install_python_host)"
[[ "$out" == *"already up to date at $data/native/librook_particles_v2.dylib"* ]]

# Switch a loaded Tier 1 agent to opt-in Tier 2 and verify Rook.app creation and launchd reload.
stub launchctl 'echo "$*" >>"$HOME/reload.log"'
out="$(install_python_host --mac-tier 2)"
domain="gui/$(id -u)"
job="$domain/com.rook.companion"
diff -u "$cache/empty-home/reload.log" - <<EOF
print $job
bootout $job
bootstrap $domain $plist
bootout $job.daily
bootstrap $domain $cache/empty-home/Library/LaunchAgents/com.rook.companion.daily.plist
EOF
python3 - "$data" "$plist" <<'PY'
import json, plistlib, sys
from pathlib import Path
root = Path(sys.argv[1])
manifest = json.loads((root / "install-manifest.json").read_text())
assert (manifest["mac_host"], manifest["mac_tier"], manifest["mac_python"]) == ("python", 2, "3.12.14")
agent = plistlib.loads(Path(sys.argv[2]).read_bytes())
program, script = agent["ProgramArguments"][:2]
assert program.endswith("/Rook.app/Contents/MacOS/Rook") and Path(program).is_file()
assert script == str(root / "live/desktop/rook.py")
env = agent["EnvironmentVariables"]
assert env["ROOK_MAC_HOST"] == "python" and env["ROOK_MAC_TIER"] == "2" and ".cargo/bin" in env["PATH"]
assert env.get("PYTHONHOME") and env.get("ROOK_SITE_PACKAGES")
PY
printf 'Installer options passed.\n'
