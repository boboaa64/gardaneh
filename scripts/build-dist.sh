#!/usr/bin/env bash
# Byte-compile, run the test suite, then build the release tarball.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="src"
NAME="${1:-gardaneh.tar.gz}"

python3 -m compileall -q src tests
python3 -m unittest discover -s tests -t . -q

OUT="${OUT_DIR:-..}/$NAME"
tar --exclude='__pycache__' --exclude='*.pyc' \
    -czf "$OUT" -C "$ROOT/.." "$(basename "$ROOT")"
echo "wrote $OUT"
