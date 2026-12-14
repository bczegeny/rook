#!/bin/sh
# Build and sign Rook.app for this Mac user (no sudo, no Xcode IDE needed).
# launchd runs Rook.app, and Rook.app runs Python, so every macOS permission belongs to this bundle.
# Uses a dedicated dev keychain (~/Library/Keychains/rook-dev.keychain-db) and a
# self-signed "Rook Dev" code-signing certificate so macOS TCC keeps each grant across
# rebuilds. Override with ROOK_SIGN_IDENTITY for release signing. Both paths sign with
# hardened runtime and Rook.entitlements (microphone and Apple Events).
# Usage: macos/RookHelper/build.sh [OUTPUT_APP_PATH]
set -eu

here=$(cd "$(dirname "$0")" && pwd)
out="${1:-$HOME/Applications/Rook.app}"
macos_dir="$out/Contents/MacOS"
bundle_id="com.rook.helper"
entitlements="$here/Rook.entitlements"

mkdir -p "$macos_dir"
cp "$here/Info.plist" "$out/Contents/Info.plist"

# Link the renderer into the signed helper. A host without Cargo can still build the WebKit helper.
set --
if [ "${ROOK_PARTICLES_STATIC+x}" ]; then
  lib=$ROOK_PARTICLES_STATIC
else
  lib="${XDG_DATA_HOME:-$HOME/.local/share}/rook/native/librook_particles.a"
  manifest="$here/../../scripts/particles/Cargo.toml"
  stale=0
  if [ -f "$lib" ] && [ -r "$lib" ] && [ -d "${manifest%/*}/src" ] &&
      [ -n "$(find "${manifest%/*}/src" -type f -newer "$lib" -print -quit)" ]; then
    stale=1
  fi
  if [ ! -f "$lib" ] || [ ! -r "$lib" ] || { [ "$stale" -eq 1 ] && [ "${ROOK_BUILD_PARTICLES:-0}" = 1 ]; }; then
    if [ "${ROOK_BUILD_PARTICLES:-0}" = 1 ]; then
      if [ -x "$HOME/.cargo/bin/cargo" ]; then PATH="$PATH:$HOME/.cargo/bin"; fi
      if [ -f "$manifest" ] && command -v cargo >/dev/null 2>&1; then
        if cargo rustc --manifest-path "$manifest" --lib --locked --release -j 4 --crate-type staticlib; then
          target=$(cargo metadata --manifest-path "$manifest" --locked --format-version 1 --no-deps |
            python3 -c 'import json, sys; print(json.load(sys.stdin)["target_directory"])')
          lib="$target/release/librook_particles.a"
        else
          echo "WARNING: Local Cargo build for native Rust particles failed. Rook will use the WebKit fallback." >&2
          lib=
        fi
      else
        echo "WARNING: ROOK_BUILD_PARTICLES=1 was requested, but Cargo is not installed." >&2
        lib=
      fi
    else
      echo "WARNING: Native Rust particle library not found at $lib. Run install/install.sh (or ROOK_BUILD_PARTICLES=1 for local Cargo). Rook will use the WebKit fallback." >&2
      lib=
    fi
  elif [ "$stale" -eq 1 ]; then
    echo "WARNING: Particle sources under scripts/particles/src are newer than $lib. Re-run with ROOK_BUILD_PARTICLES=1 to rebuild locally." >&2
  fi
fi
if [ -n "$lib" ]; then
  if [ ! -f "$lib" ] || [ ! -r "$lib" ]; then
    echo "Cannot read the particle library at $lib" >&2
    exit 1
  fi
  set -- -DROOK_METAL "$lib" -framework Metal -framework QuartzCore
fi

clang -O2 -fobjc-arc -Wall -Wextra -mmacosx-version-min=14.0 \
  -framework Cocoa -framework Carbon -framework WebKit -framework CoreGraphics \
  -framework AVFoundation -framework ApplicationServices -framework ScreenCaptureKit \
  "$here/main.m" "$@" -o "$macos_dir/RookHelper"

if [ -n "${ROOK_SIGN_IDENTITY:-}" ]; then
  codesign --force --options runtime --entitlements "$entitlements" \
    --sign "$ROOK_SIGN_IDENTITY" --identifier "$bundle_id" "$out"
else
  kc="$HOME/Library/Keychains/rook-dev.keychain-db"
  pass_dir="${XDG_CONFIG_HOME:-$HOME/.config}/rook"
  pass_file="$pass_dir/dev-keychain.pass"
  cert_cn="Rook Dev"

  mkdir -p "$pass_dir"
  chmod 700 "$pass_dir"
  if [ ! -f "$pass_file" ]; then
    (umask 077 && openssl rand -hex 24 > "$pass_file")
    chmod 600 "$pass_file"
  fi
  pass=$(cat "$pass_file")

  if [ ! -f "$kc" ]; then
    security create-keychain -p "$pass" "$kc"
    security set-keychain-settings "$kc"
  fi
  security unlock-keychain -p "$pass" "$kc"

  if ! security find-identity -p codesigning "$kc" 2>/dev/null | grep -Fq "\"$cert_cn\""; then
    tmpd=$(mktemp -d /tmp/rook-cert-XXXXXX)
    trap 'rm -rf "$tmpd"' EXIT
    (
      umask 077
      cat > "$tmpd/cert.cnf" <<EOF
[req]
distinguished_name = dn
x509_extensions = v3_codesign
prompt = no

[dn]
CN = $cert_cn

[v3_codesign]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
subjectKeyIdentifier = hash
EOF
      openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
        -keyout "$tmpd/key.pem" -out "$tmpd/cert.pem" -config "$tmpd/cert.cnf" 2>/dev/null
      if openssl pkcs12 -help 2>&1 | grep -q -- '-legacy'; then
        openssl pkcs12 -export -legacy -inkey "$tmpd/key.pem" -in "$tmpd/cert.pem" \
          -out "$tmpd/dev.p12" -passout "pass:$pass"
      else
        openssl pkcs12 -export -inkey "$tmpd/key.pem" -in "$tmpd/cert.pem" \
          -out "$tmpd/dev.p12" -passout "pass:$pass"
      fi
    )
    security import "$tmpd/dev.p12" -k "$kc" -P "$pass" -T /usr/bin/codesign -T /usr/bin/security >/dev/null
    security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$pass" "$kc" >/dev/null
    rm -rf "$tmpd"
    trap - EXIT
  fi

  # Ensure rook-dev.keychain-db is in the user keychain search list without touching login.keychain-db.
  python3 - "$kc" <<'PY'
import subprocess, sys
kc = sys.argv[1]
out = subprocess.check_output(["security", "list-keychains", "-d", "user"], text=True)
chains = [ln.strip().strip('"') for ln in out.splitlines() if ln.strip()]
if kc not in chains:
    chains.append(kc)
    subprocess.check_call(["security", "list-keychains", "-d", "user", "-s", *chains])
PY

  codesign --force --options runtime --entitlements "$entitlements" \
    --keychain "$kc" --sign "$cert_cn" --identifier "$bundle_id" "$out"
fi

codesign --verify --deep --strict "$out"
codesign -d -r- "$out" 2>&1 | grep 'designated =>' || true
echo "Built and signed $out"
