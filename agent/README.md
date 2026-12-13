# Moss Agent

Moss Agent provides an authenticated agent workspace, conversations, a personal file library and a versioned Cordis plugin runtime. Each organization configures its own models. Accounts, databases and model files are created or supplied by the operator.

## Install from the source archive

The installation was developed for macOS arm64 with Python 3.14.3, Node 25.8.1 and pnpm 10.33.0. Use a new local directory that will stay in place throughout the installation. The host binds its verified runtime and plugin artifacts to their actual filesystem locations.

```sh
./install.sh
.venv/bin/python deploy/first-install.py --organization "My organization" --tenant-code my-org --username my-admin
PATH="$PWD/.venv/bin:$PATH" ./deploy/start-community.sh serve --host 127.0.0.1 --port 8000
```

Choose a password when prompted. Open the local address printed by the server, sign in, select **Configure model**, add your own provider connection and model, open **Edit**, then select **Set as default**. A member without model-management permission sees guidance to contact the administrator. Installation fetches dependencies from their package registries. The official Node SDK is installed using the supplied lockfile. No model weights are required for the login or document-count workflow.

The default SDK installation is pinned for macOS arm64 and includes the native support packages for that platform. It omits the optional LibreOffice distributions and their sample databases. Frontend build tools are installed separately. The standard install supports personal file upload and download, plugin hosting and chat. An administrator who requires the external Hive SQL connector can separately install `PyHive[hive_pure_sasl]==0.7.0` in this virtual environment. Its upstream dependency includes synthetic TLS test fixtures.

Before the first file upload, open **Administration → System configuration → Storage control**. Select your tenant, set both **Data retention (days)** and **Temporary storage (MB)** under personal space, then save and confirm. Your organization chooses the retention and temporary-space limits. The file library can list, upload and download originals. Server-generated file previews require a separately installed preview service.

The optional environment variable `MOSS_MARKET_ORIGIN` designates the trusted Marketplace origin at server startup. The browser links for Moss FDE and Moss Marketplace can be set by providing `VITE_MOSS_FDE_URL` and `VITE_PLUGIN_MARKET_URL` when running the installer. Use a site operated or trusted by your organization. Server-side market admission requires the package fingerprint and a completed check on a compatible host.

Use the same startup command to restart an initialized installation. Preserve the installation path and the generated `instance/`, `sandbox/`, `.dsh-market-imports/`, and `.dsh-runtime-artifacts/` directories with the installation. The first-admin command refuses an existing organization or account. See [component licenses](LICENSES.md) for redistribution terms.
