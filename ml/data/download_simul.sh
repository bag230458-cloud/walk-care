#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RAW_DIR="$ROOT/ml/data/raw"
TARGET="$RAW_DIR/SIMUL-dataset-master"
if [ -f "$TARGET/data/by-person/0/awindaRecording_20230425111726.csv" ]; then
  echo "SIMUL data already present: $TARGET"
  exit 0
fi
mkdir -p "$RAW_DIR"
TARBALL="$RAW_DIR/SIMUL-master.tar.gz"
URL="https://codeload.github.com/simpleLoc/SIMUL-dataset/tar.gz/refs/heads/master"
echo "Downloading SIMUL dataset from official GitHub repository..."
curl -L --fail --retry 3 -o "$TARBALL" "$URL"
tar -xzf "$TARBALL" -C "$RAW_DIR"
rm -f "$TARBALL"
echo "SIMUL dataset extracted: $TARGET"
echo "License: CC-BY-SA-4.0 (see $TARGET/LICENSE)"
