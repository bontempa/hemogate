#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
: "${TMPDIR:?set TMPDIR to a private scratch directory}"
ctx=$(mktemp -d "$TMPDIR/hemogate.XXXXXXXX")
trap 'rm -rf -- "$ctx"' EXIT
mkdir -m 755 "$ctx/root"
install -m 755 ./hemogate "$ctx/root/hemogate"
loader=$(LC_ALL=C readelf -l ./hemogate | awk '/Requesting program interpreter/ {sub(/\]$/, "", $NF); print $NF}')
[[ $loader == /lib64/ld-linux-* || $loader == /lib/ld-linux-* ]]
install -D -m 755 "$loader" "$ctx/root$loader"
ldd ./hemogate > "$ctx/deps"
if grep -q 'not found' "$ctx/deps"; then exit 1; fi
while read -r lib; do
  case $lib in /usr/lib/*|/usr/lib64/*|/lib/*|/lib64/*) ;; *) exit 1;; esac
  install -D -m 755 "$lib" "$ctx/root$lib"

done < <(awk '$2=="=>" {print $3;next} $1~/^\// {print $1}' "$ctx/deps")
install -m 644 Dockerfile "$ctx/Dockerfile"
rm "$ctx/deps"
docker build --network none \
  --build-arg "VERSION=${VERSION:-dev}" --build-arg "REVISION=${REVISION:-unknown}" \
  -t "${1:-hemogate:local}" "$ctx"
