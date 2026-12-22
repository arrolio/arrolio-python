#!/usr/bin/env bash
# Fetch the pinned arrolio-rs engine and build the arrolio-ffi cdylib into
# src/arrolio/lib/ for the wheel build.
#
# Engine source: arrolio-rs-version.txt carries the arrolio-rs commit
# (the same pinned-commit pattern as parsanol-python). Native runners build
# for their host target; macOS builds arm64 + x86_64 slices and lipos a
# universal2 libarrolio.dylib when ARROLIO_RUST_TARGET is unset; musl legs
# pass ARROLIO_RUST_TARGET plus ARROLIO_MUSL_CC/CXX/LINKER.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

LIB_DIR="src/arrolio/lib"
mkdir -p "$LIB_DIR"

OS="$(uname -s)"
TARGET="${ARROLIO_RUST_TARGET:-}"
REV="$(tr -d '[:space:]' < arrolio-rs-version.txt)"
ENGINE="tmp/arrolio-rs"

if [ ! -f "$ENGINE/crates/arrolio-ffi/Cargo.toml" ]; then
  mkdir -p "$ENGINE"
  echo "vendor_engine: fetching arrolio-rs @${REV:0:12}"
  TGZ="$(mktemp "${TMPDIR:-/tmp}/arrolio-rs-XXXXXX.tgz")"
  ok=0
  for attempt in 1 2 3; do
    if curl -sfL --retry 4 --retry-delay 2 -o "$TGZ" \
      "https://codeload.github.com/arrolio/arrolio-rs/tar.gz/${REV}" &&
      [ "$(head -c 2 "$TGZ" | od -An -tx1 | tr -d ' \n')" = "1f8b" ]; then
      ok=1
      break
    fi
    echo "vendor_engine: download attempt ${attempt} failed; retrying" >&2
    sleep 3
  done
  if [ "$ok" != "1" ]; then
    echo "vendor_engine: could not download arrolio-rs @${REV}" >&2
    exit 1
  fi
  tar --strip-components=1 -xzf - -C "$ENGINE" < "$TGZ"
  rm -f "$TGZ"
fi

build_target() {
  local target="$1"
  local lib
  lib="$(cd "$ENGINE" && bash .github/scripts/build-libleptris-static.sh "$target" | tail -n 1)"
  export LEPTRIS_LIB_PATH="$lib"
  (cd "$ENGINE" && cargo build -p arrolio-ffi --release --target "$target")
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
    if [ -z "$TARGET" ]; then
      TARGET="$(rustc -vV | sed -n 's/^host: //p')"
    fi
    case "$TARGET" in
      *-musl)
        rustup target add "$TARGET" >/dev/null 2>&1 || true
        # musl targets default to crt-static, which cannot produce a cdylib;
        # wheels link against the dynamic musl libc (musllinux).
        export RUSTFLAGS="${RUSTFLAGS:-} -C target-feature=-crt-static -C link-arg=-static-libgcc"
        # musl-gcc's specs do not search the host multiarch directory for
        # libgcc_s.so.1, so the linker cannot resolve the libgcc_s linker
        # script. Point -lgcc_s at the static libgcc archive instead of
        # exposing the host glibc directory (which would also make -lc
        # resolve glibc's libc).
        host_libgcc="$(gcc -print-file-name=libgcc_s.so.1 2>/dev/null || true)"
        case "$host_libgcc" in
          /*)
            if [ -f "$host_libgcc" ]; then
              libgcc_wrap="$(pwd)/tmp/musl-libgcc-$TARGET"
              mkdir -p "$libgcc_wrap"
              printf 'INPUT(-lgcc)\n' > "$libgcc_wrap/libgcc_s.so"
              export RUSTFLAGS="$RUSTFLAGS -L native=$libgcc_wrap"
            fi
            ;;
        esac
        if [ -n "${ARROLIO_MUSL_CC:-}" ]; then
          export LEPTRIS_CC="$ARROLIO_MUSL_CC"
        fi
        if [ -n "${ARROLIO_MUSL_CXX:-}" ]; then
          export LEPTRIS_CXX="$ARROLIO_MUSL_CXX"
        fi
        if [ -n "${ARROLIO_MUSL_LINKER:-}" ]; then
          var="CARGO_TARGET_$(echo "$TARGET" | tr 'a-z-' 'A-Z_')_LINKER"
          export "$var=$ARROLIO_MUSL_LINKER"
        fi
        ;;
    esac
    build_target "$TARGET"
    cp "$ENGINE/target/$TARGET/release/libarrolio.so" "$LIB_DIR/libarrolio.so"
    ;;
  MINGW* | MSYS* | CYGWIN*)
    if [ -z "$TARGET" ]; then
      TARGET="$(rustc -vV | sed -n 's/^host: //p')"
    fi
    build_target "$TARGET"
    cp "$ENGINE/target/$TARGET/release/arrolio.dll" "$LIB_DIR/arrolio.dll"
    ;;
  *)
    echo "vendor_engine: unsupported OS $OS" >&2
    exit 1
    ;;
esac

echo "vendored arrolio engine @${REV:0:12} into $LIB_DIR: $(ls "$LIB_DIR")"
