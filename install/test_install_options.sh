#!/usr/bin/env bash
# Run with scripts/release-checks install-options. Every installer invocation is a dry run.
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
printf 'Installer options passed.\n'
