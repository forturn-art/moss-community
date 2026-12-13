#!/bin/sh
# Local isolated source entry; no main-site services are touched.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PYTHON=${MARKET_PYTHON:-python3}
export PYTHONDONTWRITEBYTECODE=1
bind=127.0.0.1
if [ -n "${MARKET_LAN_ADDRESSES:-}" ]; then bind=0.0.0.0; fi
exec "$PYTHON" "$ROOT/manage.py" runserver "$bind:${MARKET_PORT:-18741}" --noreload --insecure
