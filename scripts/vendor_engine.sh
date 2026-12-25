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
# arrolio-rs' release tarballs omit Cargo.lock (it is gitignored upstream),
# so a fresh resolve would pick whatever crates.io has today — including
# yanked versions such as claricle-pdf 0.1.0. Pin the resolved lockfile.
if [ ! -f "$ENGINE/Cargo.lock" ] && [ -f "$REPO_DIR/arrolio-rs.Cargo.lock" ]; then
  cp "$REPO_DIR/arrolio-rs.Cargo.lock" "$ENGINE/Cargo.lock"
fi

# The engine source used by the vendored build. The arrolio release binaries
# build libleptris from LEPTRIS_REF (default v1.9.470), so wheels pin the same
# tree instead of whatever engine the leptris crate happens to bundle.
LEPTRIS_SRC="tmp/libleptris-src-$LEPTRIS_REF"
needs_vendored_engine=0
if [ -n "$ZIG_TARGET" ] || [ "$TARGET" = "powerpc64le-unknown-linux-gnu" ]; then
  needs_vendored_engine=1
fi
if [ "$needs_vendored_engine" = "1" ] && [ ! -f "$LEPTRIS_SRC/src/include/leptris.h" ]; then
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

# yeptris' vendored C engine has two portability gaps the wheel matrix hits:
#  - 32-bit x86 (Linux i686, Windows win32): the 24-byte YeptrisValue assert
#    and MSVC's 64-bit bit-scan intrinsic;
#  - big-endian s390x: its SWAR line scanners assume little-endian byte
#    order in the 64-bit word window (byteswap the window on BE).
# Patch a copied crate source through a Cargo path patch instead of touching
# the shared registry cache.
patch_yeptris() {
  local ver src dst lock
  (cd "$ENGINE" && cargo fetch >/dev/null)
  lock="$ENGINE/Cargo.lock"
  ver="$(awk '/^name = / { gsub(/"/, "", $3); name = $3 } /^version = / { if (name == "yeptris") { gsub(/"/, "", $3); print $3; exit } }' "$lock")"
  if [ -z "$ver" ]; then
    echo "vendor_engine: yeptris not found in $lock" >&2
    exit 1
  fi
  src="$(find "${CARGO_HOME:-$HOME/.cargo}/registry/src" -maxdepth 2 -type d -name "yeptris-$ver" 2>/dev/null | head -1)"
  if [ -z "$src" ]; then
    echo "vendor_engine: yeptris-$ver source not found under CARGO_HOME" >&2
    exit 1
  fi
  dst="$REPO_DIR/tmp/yeptris-$ver-patched"
  if [ ! -d "$dst" ]; then
    mkdir -p "$(dirname "$dst")"
    cp -R "$src" "$dst"
  fi
  python3 - "$dst" <<'PY'
import pathlib
import sys

root = pathlib.Path(sys.argv[1])

values = root / "vendor/yeptris/src/include/yeptris/values.h"
text = values.read_text()
old = "YEPTRIS_CT_ASSERT(sizeof(YeptrisValue) == 24);"
new = "YEPTRIS_CT_ASSERT(sizeof(YeptrisValue) == 24 || sizeof(YeptrisValue) == 20);"
if old in text:
    values.write_text(text.replace(old, new))

port = root / "vendor/yeptris/src/yeptris/common/port.h"
text = port.read_text()
old = """#if defined(_MSC_VER) && !defined(__clang__)
    unsigned long i;
    _BitScanForward64(&i, v);
    return (unsigned)i;
#else"""
new = """#if defined(_MSC_VER) && !defined(__clang__)
#if defined(_M_X64) || defined(_M_ARM64)
    unsigned long i;
    _BitScanForward64(&i, v);
    return (unsigned)i;
#else
    unsigned long i;
    uint32_t lo = (uint32_t)v;
    if (lo != 0) {
        _BitScanForward(&i, lo);
        return (unsigned)i;
    }
    _BitScanForward(&i, (uint32_t)(v >> 32));
    return 32u + (unsigned)i;
#endif
#else"""
if old in text:
    text = text.replace(old, new)
marker = "static inline uint64_t yep_le64(uint64_t v) {"
if marker not in text:
    needle = "#define YEP_UNUSED(x) ((void)(x))\n"
    helper = needle + """
/* Little-endian SWAR word loads: the scan/mask code assumes byte 0 of a
 * window sits in the least-significant byte. Byteswap on big-endian hosts
 * so the same masks and ctz positions work there too. */
static inline uint64_t yep_le64(uint64_t v) {
#if defined(__BYTE_ORDER__) && defined(__ORDER_BIG_ENDIAN__) && \\
    (__BYTE_ORDER__ == __ORDER_BIG_ENDIAN__)
    return __builtin_bswap64(v);
#else
    return v;
#endif
}
"""
    assert needle in text, "port.h YEP_UNUSED anchor not found"
    text = text.replace(needle, helper, 1)
port.write_text(text)

for rel in ("vendor/yeptris/src/yeptris/common/simd_text_scalar.c",
            "vendor/yeptris/src/yeptris/dom/ytape.c"):
    p = root / rel
    text = p.read_text()
    # yeptris >= 0.6.119 loads its SWAR words little-endian itself
    # (yep_load_le64 / yep_le64), so there is nothing left to patch there.
    if "yep_le64(x);" in text or "yep_load_le64(" in text or "yep_le64(" in text:
        continue
    changed = text
    for load in (
        "memcpy(&x, s + pos + i, 8);",
        "memcpy(&x, p + pos + i, 8);",
        "memcpy(&x, buf, 8);",
    ):
        changed = changed.replace(load, load + "\n            x = yep_le64(x);")
    if changed == text:
        continue  # no SWAR word loads in this file (yeptris >= 0.6.119)
    p.write_text(changed)
PY
  if ! grep -q "path = \"../yeptris-$ver-patched\"" "$ENGINE/Cargo.toml"; then
    printf '\n[patch.crates-io]\nyeptris = { path = "../yeptris-%s-patched" }\n' "$ver" >> "$ENGINE/Cargo.toml"
  fi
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
    *-musl*)
      # musl targets default to crt-static, which cannot produce a cdylib;
      # wheels link against the dynamic musl libc (musllinux).
      export RUSTFLAGS="${RUSTFLAGS:-} -C target-feature=-crt-static"
      ;;
  esac
  case "$rust_target" in
    i686-* | s390x-*) patch_yeptris ;;
  esac
  (cd "$ENGINE" && cargo zigbuild -p arrolio-ffi --release \
    --target "$zig_target" --features arrolio/vendored)
  cp "$ENGINE/target/$rust_target/release/libarrolio.so" "$LIB_DIR/libarrolio.so"
}

# Zig has no powerpc64le glibc headers, so manylinux2014 ppc64le builds
# against the glibc 2.17 sysroot extracted from the pypa manylinux2014_ppc64le
# image, using host clang + lld for the C TUs and the cdylib link.
build_ppc64le_target() {
  local rust_target="$1"
  local sysroot="$REPO_DIR/tmp/manylinux2014-ppc64le-root"
  if [ ! -d "$sysroot/usr/include" ]; then
    echo "vendor_engine: missing $sysroot (extract the manylinux2014_ppc64le sysroot first)" >&2
    exit 1
  fi
  local wrap="$REPO_DIR/tmp/ppc64le-clang"
  mkdir -p "$REPO_DIR/tmp"
  local gcc_toolchain=""
  if [ -d "$sysroot/opt/rh/devtoolset-10/root/usr" ]; then
    gcc_toolchain="--gcc-toolchain=$sysroot/opt/rh/devtoolset-10/root/usr"
  fi
  cat > "$wrap" <<EOF
#!/bin/sh
exec clang --target=powerpc64le-linux-gnu --sysroot="$sysroot" $gcc_toolchain -fuse-ld=lld "\$@"
EOF
  chmod +x "$wrap"
  export CC_powerpc64le_unknown_linux_gnu="$wrap"
  export CXX_powerpc64le_unknown_linux_gnu="$wrap"
  if command -v llvm-ar >/dev/null 2>&1; then
    export AR_powerpc64le_unknown_linux_gnu="llvm-ar"
  fi
  export CARGO_TARGET_POWERPC64LE_UNKNOWN_LINUX_GNU_LINKER="$wrap"
  export LEPTRIS_SRC_PATH="$REPO_DIR/$LEPTRIS_SRC"
  export CFLAGS="${CFLAGS:-} -fPIC -D_GNU_SOURCE"
  (cd "$ENGINE" && cargo build -p arrolio-ffi --release \
    --target "$rust_target" --features arrolio/vendored)
  cp "$ENGINE/target/$rust_target/release/libarrolio.so" "$LIB_DIR/libarrolio.so"
}

if [ "$TARGET" = "powerpc64le-unknown-linux-gnu" ]; then
  build_ppc64le_target "$TARGET"
elif [ -n "$ZIG_TARGET" ]; then
  : "${TARGET:?ARROLIO_RUST_TARGET is required with ARROLIO_ZIG_TARGET}"
  build_zig_target "$TARGET" "$ZIG_TARGET"
else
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
      build_target "$TARGET"
      cp "$ENGINE/target/$TARGET/release/libarrolio.so" "$LIB_DIR/libarrolio.so"
      ;;
    MINGW* | MSYS* | CYGWIN*)
      if [ -z "$TARGET" ]; then
        TARGET="$(rustc -vV | sed -n 's/^host: //p')"
      fi
      rustup target add "$TARGET" >/dev/null 2>&1 || true
      case "$TARGET" in
        i686-*) patch_yeptris ;;
      esac
      build_target "$TARGET"
      cp "$ENGINE/target/$TARGET/release/arrolio.dll" "$LIB_DIR/arrolio.dll"
      ;;
    *)
      echo "vendor_engine: unsupported OS $OS" >&2
      exit 1
      ;;
  esac
fi

echo "vendored arrolio engine @${REV:0:12} into $LIB_DIR: $(ls "$LIB_DIR")"
