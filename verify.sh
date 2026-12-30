#!/bin/bash
# Run from a clean checkout with Blood, Chromium and playwright-core available.
set -euo pipefail
cd "$(dirname "$0")"
: "${TMPDIR:?set private scratch directory}" "${CHROMIUM:?set browser path}"
work=$(mktemp -d "$TMPDIR/gate-check.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
(cd hemocore && sha256sum -c SHA256SUMS)
blood pkg fetch --offline
blood check
blood lint
blood test
blood build hemogate.main --release -o "$work/hemogate"
install -m 755 "$work/hemogate" ./hemogate
./hemogate dashboard gate.test:443 127.0.0.1:9122 > "$work/dashboard.html"
node tests/ui.cjs "$work/dashboard.html"
./image.sh "${IMAGE:-hemogate:local}"
python3 -B smoke.py "${IMAGE:-hemogate:local}" "$@"
