#!/bin/sh
# The installer uses --lib-only to skip compression.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
crate=$root/scripts/particles
out=$root/dist
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$crate/Cargo.toml")
target=
commit=
format=
mode=package
while [ "$#" -gt 0 ]; do
  case "$1" in
    --out) out=${2:?missing output directory}; shift 2 ;;
    --version) version=${2:?missing version}; shift 2 ;;
    --target) target=${2:?missing target triple}; shift 2 ;;
    --commit) commit=${2:?missing commit sha}; shift 2 ;;
    --format) format=${2:?missing artifact format}; shift 2 ;;
    --fingerprint) mode=fingerprint; shift ;;
    --check) mode=check; shift ;;
    --lib-only) mode=library; shift ;;
    *) echo "Usage: $0 [--out DIR] [--version VER] [--target TRIPLE] [--commit SHA] [--format static|dylib] [--fingerprint | --check | --lib-only]" >&2; exit 2 ;;
  esac
done
if [ "$mode" = fingerprint ]; then
  python3 - "$root" <<'PY'
import hashlib, os, sys
from pathlib import Path

root = Path(sys.argv[1])
h = hashlib.sha256()
roots = [root / "scripts/particles"]
extra = [root / "themes/devs/manifest.json", root / "scripts/package-particles.sh"]
files = []
for base in roots:
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in ("target", ".git", "__pycache__"))
        for fn in sorted(filenames):
            files.append(Path(dirpath) / fn)
for p in extra:
    if p.is_file():
        files.append(p)
for path in sorted(set(files)):
    rel = path.relative_to(root).as_posix().encode("utf-8")
    data = path.read_bytes()
    h.update(rel + b"\0" + str(len(data)).encode("ascii") + b"\0" + data + b"\0")
print(h.hexdigest())
PY
  exit 0
fi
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
archive_prefix="rook-particles"
artifact_format="shared"
case "$target" in
  x86_64-unknown-linux-gnu|aarch64-unknown-linux-gnu)
    if [ -n "$format" ] && [ "$format" != shared ]; then
      echo "Unsupported format '$format' for Linux target $target" >&2; exit 2
    fi
    lib=librook_particles.so
    artifact_format=shared
    set -- build ;;
  aarch64-apple-darwin|x86_64-apple-darwin)
    format=${format:-static}
    case "$format" in
      static)
        lib=librook_particles.a
        artifact_format=static
        set -- rustc --crate-type staticlib ;;
      dylib)
        lib=librook_particles.dylib
        archive_prefix="rook-particles-dylib"
        artifact_format=dylib
        set -- rustc --crate-type cdylib ;;
      *) echo "Unsupported macOS format: $format (use static or dylib)" >&2; exit 2 ;;
    esac ;;
  *) echo "Unsupported particle target: $target" >&2; exit 1 ;;
esac
[ -s "$crate/Cargo.lock" ] && [ -s "$crate/src/lib.rs" ] || exit 1
echo "${archive_prefix}-${version}-${target}.tar.gz ($lib, ABI 2)"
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
  *.dylib)
        # Preserve the Apple Silicon linker ad-hoc signature (Cargo release already strips symbols).
        cp "$built" "$stage/librook_particles.dylib"
        for sym in _rook_metal_engine_new _rook_metal_engine_command _rook_metal_engine_tick \
                   _rook_metal_engine_hit_test _rook_metal_engine_free; do
          nm -gU "$stage/$lib" | grep -q " ${sym}\$" || {
            echo "The library lacks ${sym#_}." >&2; exit 1; }
        done
        if command -v codesign >/dev/null 2>&1; then
          # Apple ld auto-enables ad-hoc signing for arm64 only; x86_64 dylibs need explicit ad-hoc signing.
          if [ "$target" = x86_64-apple-darwin ]; then
            codesign --force --sign - "$stage/$lib" || {
              echo "Could not ad-hoc sign x86_64 dylib." >&2; exit 1; }
          fi
          codesign --verify --strict "$stage/$lib" || {
            echo "The dylib failed codesign verification." >&2; exit 1; }
        fi ;;
esac
size=$(wc -c < "$stage/$lib")
case "$lib" in
  *.dylib) [ "$size" -gt 0 ] && [ "$size" -ge "$(wc -c < "$built")" ] ;;
  *) [ "$size" -gt 0 ] && [ "$size" -le "$(wc -c < "$built")" ] ;;
esac
echo "Staged $lib ($size bytes)."
if [ "$mode" = library ]; then
  mv "$stage/$lib" "$out/$lib"
  exit 0
fi

python3 - "$stage" "$version" "$target" "$lib" "$commit" "$archive_prefix" "$artifact_format" <<'PY'
import gzip, hashlib, io, json, shutil, subprocess, sys, tarfile
from pathlib import Path

stage, version, target, name, commit, archive_prefix, artifact_format = sys.argv[1:]
out = Path(stage)
library = (out / name).read_bytes()
digest = hashlib.sha256(library).hexdigest()
manifest = dict(version=version, abi_version=2, target=target, filename=name,
                artifact_format=artifact_format, sha256=digest,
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

base = f"{archive_prefix}-{version}-{target}.tar"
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
mv "$stage"/${archive_prefix}-*.tar.* "$stage/SHA256SUMS.txt" "$stage/particles-manifest.json" "$out/"
