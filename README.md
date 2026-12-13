# Moss Agent

**A trusted AI agent platform built for organizations.** Start with a tool someone on your team already uses. Record what it should do in Moss FDE, publish a reviewed plugin version in Moss Marketplace, then let people use that version in Moss Agent with their own accounts and permissions.

[简体中文](README.zh-CN.md) · [Product vision](docs/VISION.md) · [Component licenses](LICENSE.md)

## Install the applications

Download [the main branch ZIP](https://github.com/forturn-art/moss-community/archive/refs/heads/main.zip) or clone this repository. Each application has its own installer and private state. Start the Agent guide inside `agent/` (`cd agent`). The FDE and Marketplace command blocks begin in the repository root and change into their respective folders.

| Application | Start here | What to try first |
| --- | --- | --- |
| Moss Agent | [Agent setup](agent/README.md) | Create your administrator, sign in and follow the model setup prompt. |
| Moss FDE | [FDE setup](moss-fde/README.md) | Initialize your team workspace, create a task and record its acceptance criterion. |
| Moss Marketplace | [Marketplace setup](marketplace/README.md) | Create separate publisher and reviewer accounts and submit a plugin version for review. |

For a team deployment, developers can share one FDE and one Marketplace. During setup you choose the service addresses, initial accounts and storage for each instance. Agent and FDE guide you through adding your own model connection. Ordinary Marketplace operations, FDE task tracking and the document-count example work without one. Keep provider credentials in your installation.

The complete local workflow is tested on macOS with Apple Silicon. Marketplace uses macOS Seatbelt to isolate executable plugin review. See each setup guide for its Python and Node.js versions and HTTPS requirements. For ongoing use, choose a persistent private data directory for each service.

## Walk a plugin through the team

1. In FDE, create a task with the acceptance criterion “counting the characters in `Moss` returns 4.”
2. In Marketplace, use the developer guide to build the bundled document-count example. Submit the version as its publisher and have a different reviewer approve it.
3. Configure Agent to use that Marketplace. As an administrator, install the approved archive, confirm the requested permissions and enable the plugin. Invoke its count action with `Moss` and record the returned count and plugin version in FDE.

Agent checks an uploaded archive against the published version on the Marketplace you configured. For one-click online installation, the Marketplace version must also carry a matching test receipt from an isolated Agent deployment. Operators can establish that first receipt using the reviewed archive, then publish a version with the receipt through the normal review process. [Marketplace guide](marketplace/README.md)

For a quick look at the counting logic, run `python3 examples/document-count/demo.py "Moss"` from the repository root with Python 3.11 or later. This standalone preview prints `4`. The Marketplace developer guide supplies the separately versioned installable plugin.

## Use and contribute

The Agent and FDE application code carries the Moss Community License. In the specified mainland Chinese sectors, using covered components requires prior written authorization and the designated Marketplace for all project plugins. The Python plugin SDK uses MIT. Marketplace adaptations and the example use AGPL-3.0-or-later. Third-party notices accompany the applicable files. [Licensing guide](licensing/LICENSING.md) · [Industry authorization](licensing/INDUSTRY-AUTHORIZATION.md)

Questions and ideas are welcome in [Discussions](https://github.com/forturn-art/moss-community/discussions). For a bug, include the application, version and steps that showed the problem. [Issues](https://github.com/forturn-art/moss-community/issues) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

Maintained by ben huang.
