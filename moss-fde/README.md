# Moss FDE

Moss FDE is a standalone team workbench for recording development tasks, acceptance criteria and test results. This source distribution includes its web interface, authentication, original Cordis plugin runtime and bundled FDE plugins. The initial installation creates its own database and deployment identity.

## Install and start

Use Python 3.14 and Node.js 25 with npm. The steps below were tested on macOS arm64. The server listens on loopback. For team use, terminate HTTPS at your reverse proxy and forward to its local listening port. Set `FDE_ORIGIN` to the HTTPS address your team will use. The application directory and the private data directory must be separate. Choose a new path for `FDE_DATA` and use the same path when restarting.

```sh
cd moss-fde
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
npm ci --prefix sdk --ignore-scripts --no-audit --no-fund
export FDE_DATA="$HOME/moss-fde-data"
printf '%s' 'Your HTTPS origin: '
read -r FDE_ORIGIN
printf '%s' 'Choose your administrator username: '
read -r FDE_OWNER
.venv/bin/python fde.py --data "$FDE_DATA" init-admin --origin "$FDE_ORIGIN" --username "$FDE_OWNER"
.venv/bin/python fde.py --data "$FDE_DATA" serve --port 8765
```

The community lockfile omits the optional LibreOffice engines. Office-to-PDF conversion is unavailable in this distribution. Task coordination, model connections and viewing existing PDFs use separate components. Maintainers refreshing SDK dependencies should run `npm run --prefix sdk refresh-lock`, review the lockfile and test a fresh `npm ci` installation.

Enter an administrator password of at least 12 characters when prompted. For a local HTTPS trial, use `https://localhost:8765` at initialization and a certificate already trusted by your browser with `localhost` in its subject alternative names. Set `FDE_TLS_CERT` and `FDE_TLS_KEY` to the absolute paths to your PEM certificate and key. In place of the last command above, run:

```sh
.venv/bin/python fde.py --data "$FDE_DATA" serve --port 8765 \
  --tls-cert "$FDE_TLS_CERT" --tls-key "$FDE_TLS_KEY"
```

Open `https://localhost:8765/` in that browser. For a restart, run only `serve`. Back up the private data directory while the process is stopped. The initialization command refuses to overwrite an existing directory.

## Try a task

Open the configured origin, sign in, and go to **任务台** (Tasks). Choose **添加任务** (Add task). Set the title to `Document statistics`, enter `Count the characters in the submitted text` under **核心要求**, and put `The document statistics plugin returns 4 for Moss.` under **验收标准**. Click **保存任务**, refresh, open the task from the list, and expand **验收标准**. Recording the criterion leaves it pending until the team verifies the result. Use **账号与会话** to add team members.

## Configure models when needed

Task coordination works before a provider is configured. The workbench shows a first-login message and **模型接入** (Model settings). A deployment operator can allow a provider explicitly, from the same installation:

```sh
.venv/bin/python fde.py --data "$FDE_DATA" allow-provider --name "$PROVIDER_NAME" --url "$PROVIDER_HTTPS_BASE"
```

Supply your own display name and public HTTPS API base. Refresh **模型接入**, choose **添加模型** (Add model), select the approved address and enter your model ID and key. Save, test the connection, then choose it as your default. Accounts without model-setup permission should contact the site administrator. A provider may charge for test and generation requests. Keys and connection choices belong to this instance and are never distributed with source.

## License

Original Moss FDE components are covered by [Moss Community License 1.0](LICENSE.md). The [license index](THIRD-PARTY.md) identifies separately licensed components.
