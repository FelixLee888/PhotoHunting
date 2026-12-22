#!/bin/zsh

set -euo pipefail

PROJECT_DIR="${0:A:h}"
BUILD_DIR="${PROJECT_DIR}/.buildResult"

TIZEN_BIN="${TIZEN_BIN:-$HOME/tizen-studio/tools/ide/bin/tizen}"
SDB_BIN="${SDB_BIN:-$HOME/tizen-studio/tools/sdb}"
TV_SERIAL="${TV_SERIAL:-192.168.50.254:26101}"
SIGN_PROFILE="${SIGN_PROFILE:-P60}"
PACKAGE_FILENAME="${PACKAGE_FILENAME:-PhotoHuntingTV.wgt}"

echo "==> Building web app"
"$TIZEN_BIN" build-web -- "$PROJECT_DIR"

echo "==> Packaging with profile: ${SIGN_PROFILE}"
"$TIZEN_BIN" package -t wgt --sign "$SIGN_PROFILE" -- "$BUILD_DIR"

raw_package=""
for candidate in "$BUILD_DIR"/*.wgt; do
  if [[ -f "$candidate" ]]; then
    raw_package="$candidate"
    break
  fi
done

if [[ -z "$raw_package" ]]; then
  echo "No .wgt package found in $BUILD_DIR" >&2
  exit 1
fi

target_package="${BUILD_DIR}/${PACKAGE_FILENAME}"
if [[ "$raw_package" != "$target_package" ]]; then
  rm -f "$target_package"
  mv "$raw_package" "$target_package"
fi

echo "==> Checking TV connection"
"$SDB_BIN" devices

echo "==> Refreshing install permit"
"$TIZEN_BIN" install-permit -s "$TV_SERIAL" -- "$BUILD_DIR"

echo "==> Installing ${PACKAGE_FILENAME} to ${TV_SERIAL}"
"$TIZEN_BIN" install -n "$PACKAGE_FILENAME" -s "$TV_SERIAL" -- "$BUILD_DIR"

echo "==> Done"
echo "Installed package: $target_package"
