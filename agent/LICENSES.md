# Component licenses

| Files | Terms |
| --- | --- |
| Moss Agent host, web application, managed Python plugin runtime, supplied platform and model-management plugins, build orchestration and Moss-specific UI | [Moss Community License 1.0](LICENSE.md), ben huang, 2026, forturn@gmail.com |
| Python developer SDK under `packages/dsh-plugin-sdk/` | [MIT](packages/dsh-plugin-sdk/LICENSE), ben huang |
| Official `@deepseek-ai/dsh` Node package | Installed from the integrity-pinned npm package 0.2.2-rc.5. See the separate [upstream MIT notice](deploy/native-sdk/LICENSE.upstream). Dependencies retain their respective terms. |
| Login challenge recordings in `packages/dsh_auth/digits.json` | CC BY-SA 4.0. The [audio notice](packages/dsh_auth/AUDIO.md) identifies the recordings, author, performers, transformation and license. |
| React, React DOM and Scheduler in the compiled model-management browser module | MIT. Full upstream license notices are supplied in the [notices directory](notices/). |
| Package-manager dependencies | Downloaded at installation from their registries. The [Python lock](deploy/python-macos-arm64.lock), [SDK lock](deploy/native-sdk/package-lock.json), [UI lock](packages/dsh-ui/package-lock.json) and [web lock](apps/web/pnpm-lock.yaml) identify versions. Installed distributions carry their own license materials. |

The source archive does not contain installed npm or Python dependencies. The model-management UI is built from the supplied source during installation.
