#!/bin/sh
# Install dependencies in this checkout; no application accounts, data or models are created.
set -eu
cd "$(dirname "$0")"
test ! -e instance || { echo 'Use a fresh source directory to install dependencies.' >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3,14) else "Python 3.14 is required")'
node -e 'if (Number(process.versions.node.split(".")[0]) < 22) process.exit(1)'
test "$(pnpm --version)" = 10.33.0 || { echo 'pnpm 10.33.0 is required' >&2; exit 1; }
python3 -m venv .venv
.venv/bin/python -m pip install -r deploy/python-macos-arm64.lock
.venv/bin/python -m pip check
pnpm --dir apps/web install --frozen-lockfile
npm ci --omit=dev --no-audit --no-fund --prefix packages/dsh-ui
sdk=sandbox/dsh-standalone/0.2.2-rc.5
mkdir -p "$sdk"
cp deploy/native-sdk/package.json deploy/native-sdk/package-lock.json "$sdk/"
npm ci --omit=dev --omit=optional --no-audit --no-fund --prefix "$sdk"
MODEL_UI_DEPENDENCIES="$PWD/apps/web" node plugins/model_management/ui/build.mjs
npm --prefix apps/web run build
