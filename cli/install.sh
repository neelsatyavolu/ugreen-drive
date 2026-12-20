#!/bin/sh
# Install ugd, the Ugreen Drive command-line tool, on macOS or Linux:
#   curl -fsSL https://raw.githubusercontent.com/neelsatyavolu/ugreen-drive/main/cli/install.sh | sh
# Puts ugd in ~/.local/bin (or $UGD_INSTALL_DIR). Run it again to update.
# Optional: UGD_VERSION=1.2.3 to pin a release.
set -eu

REPO="neelsatyavolu/ugreen-drive"
fail() { printf 'ugd install: %s\n' "$1" >&2; exit 1; }

case "$(uname -s)" in
  Darwin) OS=darwin ;;
  Linux) OS=linux ;;
  *) fail "unsupported system $(uname -s); on Windows run in PowerShell: irm https://raw.githubusercontent.com/$REPO/main/cli/install.ps1 | iex" ;;
esac
case "$(uname -m)" in
  x86_64 | amd64) ARCH=amd64 ;;
  arm64 | aarch64) ARCH=arm64 ;;
  *) fail "unsupported CPU $(uname -m)" ;;
esac
command -v curl >/dev/null 2>&1 || fail "curl is required."
if command -v sha256sum >/dev/null 2>&1; then SUM="sha256sum -c -"; else SUM="shasum -a 256 -c -"; fi

if [ -n "${UGD_VERSION:-}" ]; then
  BASE="https://github.com/$REPO/releases/download/v$UGD_VERSION"
else
  BASE="https://github.com/$REPO/releases/latest/download"
fi
ASSET="ugd-$OS-$ARCH"
DEST="${UGD_INSTALL_DIR:-$HOME/.local/bin}"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT INT TERM
curl -fsSL "$BASE/$ASSET" -o "$TMP/$ASSET" || fail "download failed ($BASE/$ASSET)."
curl -fsSL "$BASE/SHA256SUMS" -o "$TMP/SHA256SUMS" || fail "checksum download failed."
(cd "$TMP" && grep " $ASSET\$" SHA256SUMS | $SUM >/dev/null) || fail "checksum mismatch — refusing to install."

mkdir -p "$DEST"
chmod 755 "$TMP/$ASSET"
mv "$TMP/$ASSET" "$DEST/ugd"
printf 'Installed %s\n' "$("$DEST/ugd" version)"
case ":$PATH:" in
  *":$DEST:"*) ;;
  *) printf 'Add %s to your PATH, or run it as %s/ugd\n' "$DEST" "$DEST" ;;
esac
