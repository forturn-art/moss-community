# Moss Marketplace

Submit source plugins, run a declared reference case, have another person review the version, and download its approved bytes. The marketplace starts with an empty catalog. It runs without a model connection. The included document-count example is available from the developer guide.

## Local deployment

Use Python 3.12 on macOS. The isolated plugin-reference runner uses macOS Seatbelt. Other systems can serve the site, but the bundled runner cannot approve executable plugin reference cases there. Use the same environment for the commands below.

```sh
cd marketplace
python3.12 -m venv ../market-venv
. ../market-venv/bin/activate
python -m pip install --index-url https://pypi.org/simple -r requirements-local.lock
export MARKET_STATE="$(mktemp -d)"
python manage.py migrate --noinput
python manage.py init_market
python manage.py init_market --publisher YOUR_PUBLISHER --reviewer YOUR_REVIEWER --reader YOUR_READER
sh run.sh
```

Replace the three account arguments with distinct usernames chosen by the operator. Initial passwords are generated locally and recorded in the owner-only `local-accounts.json` in `MARKET_STATE`. Use that same private data directory on restart. Treat it and its credentials as private. The local site listens at http://127.0.0.1:18741. Set `MARKET_PORT` for another local port. This is a development HTTP server. An Internet-facing installation needs a production WSGI server, HTTPS, and an explicit `MARKET_PUBLIC_ORIGIN`. For WSGI set `DJANGO_SETTINGS_MODULE=settings` and include the market directory and its `upstream` directory in the Python import path.

Sign in as the publisher, open the developer guide, download its SDK and example, and follow the displayed self-test and packaging commands. The example uses no model or external service. Create a plugin draft for `market-document-check` version `1.0.1`, set host compatibility to `0.6.30`, upload its tar.gz, run the reference check, and submit. Open the reviewer workspace using the separate reviewer account, inspect the reference result and approve the version. Download the resulting public version and compare its SHA-256 against the published value. Signed-in readers can install a supported version in the isolated marketplace trial and invoke it.

The JSON contract is available at `/api/v1/contract`. The footer links to the corresponding source for this installation at `/source.zip`. To verify or update the source manifest after changing this version, run `python source_manifest.py --check` or `python source_manifest.py --refresh` from an extracted source tree. The latter rehashes only the packaged file list. Explicitly add reviewed source paths to the list when introducing new files. Keep application state and secrets outside this tree. For subsequent upgrades, use a tested compatible release, back up the site's private data, migrate the existing database, and retain its private state. This first community release supports fresh installations. Migrating a pre-community private catalogue requires a separate operator-controlled transfer.

See [upstream and component notices](UPSTREAM.md), [dependencies](DEPENDENCIES.md) and [中文说明](README.zh-CN.md).
