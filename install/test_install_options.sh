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
out="$(dry_run --build-particles)"
[[ "$out" == *"librook_particles.a"* && "$out" == *"Would try Cargo"* ]]
out="$(ROOK_BUILD_PARTICLES=1 dry_run --no-particles)"
[[ "$out" == *"Skipped native particles"* && "$out" != *"Would try Cargo"* ]]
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
stub uv 'exit 0'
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
  -:*/settings.json|*/desktop/relay.py:verify) exec /usr/bin/python3 "$@" ;;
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
printf 'Installer options passed.\n'
