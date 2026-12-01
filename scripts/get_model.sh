#!/bin/sh
# Download the MobileNet-SSD person detector into models/ (not in git: 23 MB).
# Hashes are pinned; a changed upstream file fails instead of loading silently.
set -eu
cd "$(dirname "$0")/.."
mkdir -p models
BASE=https://raw.githubusercontent.com/djmv/MobilNet_SSD_opencv/master

# Linux has sha256sum; macOS has shasum
if command -v sha256sum >/dev/null; then SHA="sha256sum"; else SHA="shasum -a 256"; fi

fetch() {
    name=$1; sha=$2
    if [ -f "models/$name" ] && echo "$sha  models/$name" | $SHA -c --status 2>/dev/null; then
        echo "ok      $name"; return
    fi
    curl -fsSL -o "models/$name.part" "$BASE/$name"
    if echo "$sha  models/$name.part" | $SHA -c --status; then
        mv "models/$name.part" "models/$name"; echo "fetched $name"
    else
        rm -f "models/$name.part"; echo "hash mismatch for $name" >&2; exit 1
    fi
}

fetch MobileNetSSD_deploy.prototxt e781559c4f5beaec2a486ccd952af5b6fa408e9498761bf5f4fb80b4e9f0d25e
fetch MobileNetSSD_deploy.caffemodel 761c86fbae3d8361dd454f7c740a964f62975ed32f4324b8b85994edec30f6af
