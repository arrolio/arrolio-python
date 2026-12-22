#!/usr/bin/env bash
# Fetch the pinned arrolio-rs engine and build the arrolio-ffi cdylib into
# src/arrolio/lib/ for the wheel build.
#
# Engine source: arrolio-rs-version.txt carries the arrolio-rs commit
# (the same pinned-commit pattern as parsanol-python). Linux wheels are
# cross-built with cargo-zigbuild against the vendored engine (the same
# LEPTRIS_REF source the arrolio release binaries use), so one runner can
# produce every manylinux/musllinux arch. macOS builds arm64 + x86_64 slices
# and lipos a universal2 libarrolio.dylib; Windows legs build through MSVC
# and CMake.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

LIB_DIR="src/arrolio/lib"
mkdir -p "$LIB_DIR"

OS="$(uname -s)"
TARGET="${ARROLIO_RUST_TARGET:-}"
ZIG_TARGET="${ARROLIO_ZIG_TARGET:-}"
REV="$(tr -d '[:space:]' < arrolio-rs-version.txt)"
LEPTRIS_REF="${LEPTRIS_REF:-v1.9.470}"
ENGINE="tmp/arrolio-rs"

fetch_tgz() {
  local url="$1" dest="$2" label="$3"
  mkdir -p "$dest"
  echo "vendor_engine: fetching $label"
  local tgz attempt ok
  tgz="$(mktemp "${TMPDIR:-/tmp}/arrolio-fetch-XXXXXX.tgz")"
  ok=0
  for attempt in 1 2 3; do
    if curl -sfL --retry 4 --retry-delay 2 -o "$tgz" "$url" &&
      [ "$(head -c 2 "$tgz" | od -An -tx1 | tr -d ' \n')" = "1f8b" ]; then
      ok=1
      break
    fi
    echo "vendor_engine: download attempt ${attempt} failed; retrying" >&2
    sleep 3
  done
  if [ "$ok" != "1" ]; then
    echo "vendor_engine: could not download $url" >&2
    exit 1
  fi
  tar --strip-components=1 -xzf - -C "$dest" < "$tgz"
  rm -f "$tgz"
}

if [ ! -f "$ENGINE/crates/arrolio-ffi/Cargo.toml" ]; then
  fetch_tgz "https://codeload.github.com/arrolio/arrolio-rs/tar.gz/${REV}" \
    "$ENGINE" "arrolio-rs @${REV:0:12}"
fi

# The engine source used by the vendored build. The arrolio release binaries
# build libleptris from LEPTRIS_REF (default v1.9.470), so wheels pin the same
# tree instead of whatever engine the leptris crate happens to bundle.
LEPTRIS_SRC="tmp/libleptris-src-$LEPTRIS_REF"
if [ -n "$ZIG_TARGET" ] && [ ! -f "$LEPTRIS_SRC/src/include/leptris.h" ]; then
  fetch_tgz "https://codeload.github.com/leptris/leptris/tar.gz/refs/tags/$LEPTRIS_REF" \
    "$LEPTRIS_SRC" "libleptris $LEPTRIS_REF"
fi

build_target() {
  local target="$1"
  local lib
  lib="$(cd "$ENGINE" && bash .github/scripts/build-libleptris-static.sh "$target" | tail -n 1)"
  export LEPTRIS_LIB_PATH="$lib"
  (cd "$ENGINE" && cargo build -p arrolio-ffi --release --target "$target")
}

build_zig_target() {
  local rust_target="$1" zig_target="$2"
  export LEPTRIS_SRC_PATH="$REPO_DIR/$LEPTRIS_SRC"
  # libleptris' cpu.c references libgcc's __cpu_model through
  # __builtin_cpu_supports; Zig's compiler-rt defines it such that the
  # non-PIC relocation breaks the cdylib link. Force the scalar CPU path
  # (correctness unchanged; the engine's other SIMD TUs are dispatch-gated).
  local cpu_c="$LEPTRIS_SRC_PATH/src/leptris/common/cpu.c"
  if [ -f "$cpu_c" ] && ! grep -q 'ARROLIO_NO_X86_CPU_BUILTINS' "$cpu_c"; then
    sed 's/#if defined(LEPTRIS_ARCH_X86) && (defined(__GNUC__) || defined(__clang__))/#if defined(LEPTRIS_ARCH_X86) \&\& (defined(__GNUC__) || defined(__clang__)) \&\& !defined(ARROLIO_NO_X86_CPU_BUILTINS)/' "$cpu_c" > "$cpu_c.tmp"
    mv "$cpu_c.tmp" "$cpu_c"
  fi
  export CFLAGS="${CFLAGS:-} -fPIC -DARROLIO_NO_X86_CPU_BUILTINS"
  case "$zig_target" in
    *-musl)
      # musl targets default to crt-static, which cannot produce a cdylib;
      # wheels link against the dynamic musl libc (musllinux).
      export RUSTFLAGS="${RUSTFLAGS:-} -C target-feature=-crt-static"
      ;;
  esac
  (cd "$ENGINE" && cargo zigbuild -p arrolio-ffi --release \
    --target "$zig_target" --features arrolio/vendored)
  cp "$ENGINE/target/$rust_target/release/libarrolio.so" "$LIB_DIR/libarrolio.so"
}

case "$OS" in
  Darwin)
    if [ -n "$TARGET" ]; then
      build_target "$TARGET"
      cp "$ENGINE/target/$TARGET/release/libarrolio.dylib" "$LIB_DIR/libarrolio.dylib"
    else
      # universal2: both slices built against their own-arch libleptris
      # (libleptris' NEON source is aarch64-only), then lipo'd.
      rustup target add aarch64-apple-darwin x86_64-apple-darwin >/dev/null 2>&1 || true
      build_target aarch64-apple-darwin
      cp "$ENGINE/target/aarch64-apple-darwin/release/libarrolio.dylib" \
        "$LIB_DIR/libarrolio.dylib.arm64"
      build_target x86_64-apple-darwin
      lipo -create \
        "$LIB_DIR/libarrolio.dylib.arm64" \
        "$ENGINE/target/x86_64-apple-darwin/release/libarrolio.dylib" \
        -output "$LIB_DIR/libarrolio.dylib"
      rm "$LIB_DIR/libarrolio.dylib.arm64"
    fi
    ;;
  Linux)
    if [ -n "$ZIG_TARGET" ]; then
      : "${TARGET:?ARROLIO_RUST_TARGET is required with ARROLIO_ZIG_TARGET}"
      build_zig_target "$TARGET" "$ZIG_TARGET"
    else
      if [ -z "$TARGET" ]; then
        TARGET="$(rustc -vV | sed -n 's/^host: //p')"
      fi
      build_target "$TARGET"
      cp "$ENGINE/target/$TARGET/release/libarrolio.so" "$LIB_DIR/libarrolio.so"
    fi
    ;;
  MINGW* | MSYS* | CYGWIN*)
    if [ -z "$TARGET" ]; then
      TARGET="$(rustc -vV | sed -n 's/^host: //p')"
    fi
    rustup target add "$TARGET" >/dev/null 2>&1 || true
    build_target "$TARGET"
    cp "$ENGINE/target/$TARGET/release/arrolio.dll" "$LIB_DIR/arrolio.dll"
    ;;
  *)
    echo "vendor_engine: unsupported OS $OS" >&2
    exit 1
    ;;
esac

echo "vendored arrolio engine @${REV:0:12} into $LIB_DIR: $(ls "$LIB_DIR")"
