#!/bin/sh
# The installer uses --lib-only to skip compression.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
crate=$root/scripts/particles
out=$root/dist
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$crate/Cargo.toml")
target=
commit=
mode=package
while [ "$#" -gt 0 ]; do
  case "$1" in
    --out) out=${2:?missing output directory}; shift 2 ;;
    --version) version=${2:?missing version}; shift 2 ;;
    --target) target=${2:?missing target triple}; shift 2 ;;
    --commit) commit=${2:?missing commit sha}; shift 2 ;;
    --check) mode=check; shift ;;
    --lib-only) mode=library; shift ;;
    *) echo "Usage: $0 [--out DIR] [--version VER] [--target TRIPLE] [--commit SHA] [--check | --lib-only]" >&2; exit 2 ;;
  esac
done
case "$version" in
  ''|[!A-Za-z0-9]*|*[!A-Za-z0-9.+-]*) echo "Invalid version" >&2; exit 2 ;;
esac
if [ -z "$commit" ] && command -v git >/dev/null 2>&1; then
  commit=$(git -C "$root" rev-parse HEAD 2>/dev/null || true)
fi
if [ -n "$commit" ]; then
  case "$commit" in
    *[!0-9a-fA-F]*) echo "Invalid commit sha" >&2; exit 2 ;;
  esac
fi
if [ -z "$target" ]; then
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) target=x86_64-unknown-linux-gnu ;;
    Linux-aarch64) target=aarch64-unknown-linux-gnu ;;
    Darwin-arm64) target=aarch64-apple-darwin ;;
    Darwin-x86_64) target=x86_64-apple-darwin ;;
    *) echo "Unsupported particle target" >&2; exit 1 ;;
  esac
fi
case "$target" in
  x86_64-unknown-linux-gnu|aarch64-unknown-linux-gnu)
    lib=librook_particles.so
    set -- build ;;
  aarch64-apple-darwin|x86_64-apple-darwin)
    lib=librook_particles.a
    set -- rustc --crate-type staticlib ;;
  *) echo "Unsupported particle target: $target" >&2; exit 1 ;;
esac
[ -s "$crate/Cargo.lock" ] && [ -s "$crate/src/lib.rs" ] || exit 1
echo "rook-particles-$version-$target.tar.gz ($lib, ABI 2)"
[ "$mode" != check ] || exit 0

export PATH="$PATH:$HOME/.cargo/bin"
command -v cargo >/dev/null 2>&1 || { echo "The particle build needs Cargo." >&2; exit 1; }
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$crate/target}"
cargo "$@" --locked --release --lib --target "$target" --manifest-path "$crate/Cargo.toml"
built=$CARGO_TARGET_DIR/$target/release/$lib
mkdir -p "$out"
stage=$(mktemp -d "$out/.particles.XXXXXX")
trap 'rm -r "$stage"' EXIT
case "$lib" in
  *.so) strip --strip-unneeded -o "$stage/librook_particles.so" "$built"
        nm -D --defined-only "$stage/$lib" | grep -q ' rook_engine_new$' || {
          echo "The library lacks rook_engine_new." >&2; exit 1; } ;;
  *.a)  strip -S -o "$stage/librook_particles.a" "$built"
        nm -gU "$stage/$lib" | grep -q ' _rook_metal_engine_new$' || {
          echo "The library lacks rook_metal_engine_new." >&2; exit 1; } ;;
esac
size=$(wc -c < "$stage/$lib")
[ "$size" -gt 0 ] && [ "$size" -le "$(wc -c < "$built")" ]
echo "Stripped $lib to $size bytes."
if [ "$mode" = library ]; then
  mv "$stage/$lib" "$out/$lib"
  exit 0
fi

python3 - "$stage" "$version" "$target" "$lib" "$commit" <<'PY'
import gzip, hashlib, io, json, shutil, subprocess, sys, tarfile
from pathlib import Path

stage, version, target, name, commit = sys.argv[1:]
out = Path(stage)
library = (out / name).read_bytes()
digest = hashlib.sha256(library).hexdigest()
manifest = dict(version=version, abi_version=2, target=target, filename=name, sha256=digest,
                raw_bytes=len(library), compressed_bytes=len(gzip.compress(library, 9, mtime=0)))
if commit:
    manifest["commit"] = commit.lower()
tar = io.BytesIO()
with tarfile.open(fileobj=tar, mode="w") as archive:
    for filename, data in [(name, library), ("SHA256SUMS.txt", f"{digest}  {name}\n".encode()),
                           ("particles-manifest.json", json.dumps(manifest).encode())]:
        info = tarfile.TarInfo(filename)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))

base = f"rook-particles-{version}-{target}.tar"
archives = {base + ".gz": gzip.compress(tar.getvalue(), 9, mtime=0)}
if shutil.which("zstd"):
    archives[base + ".zst"] = subprocess.check_output(["zstd", "-q", "-19", "-c"], input=tar.getvalue())
with (out / "SHA256SUMS.txt").open("w") as sums:
    for filename, data in archives.items():
        (out / filename).write_bytes(data)
        sums.write(f"{hashlib.sha256(data).hexdigest()}  {filename}\n")
manifest["archives"] = {filename: len(data) for filename, data in archives.items()}
(out / "particles-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
PY
mv "$stage"/rook-particles-*.tar.* "$stage/SHA256SUMS.txt" "$stage/particles-manifest.json" "$out/"
