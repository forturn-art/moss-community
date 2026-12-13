#!/bin/sh
set -eu
root=$(CDPATH= cd "$(dirname "$0")/.." && pwd -P)
state="$root/instance"
test -f "$state/catalog.sha256" || { echo 'Run deploy/first-install.py first.' >&2; exit 1; }
mkdir -p "$state/home"
exec env -i PATH="$PATH" HOME="$state/home" LANG="${LANG:-C.UTF-8}" MOSS_EDITION=community PYTHONNOUSERSITE=1 DSH_MARKET_INSTALL_ORIGIN="${MOSS_MARKET_ORIGIN:-}" DSH_DATA_DIR="$state/data" DSH_RUNTIME_DIR="$state/runtime" DSH_MANIFEST_CATALOG="$state/catalog.json" DSH_MANIFEST_CATALOG_SHA256="$(cat "$state/catalog.sha256")" python3 "$root/plugins/_runtime/serve.py" "$@"
