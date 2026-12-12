# Moss Marketplace install-state client

A browser ES module for storefronts that display the installation state of plugin releases in a connected Moss Agent host. Runtime dependencies: none. This component contains the Marketplace client only. It requires an existing compatible host to show real installation states.

Serve the module from your storefront and call it with the trusted, configured host origin. A compatible host exposes the iframe bridge at /api/v1/plugin-governance/cordis/market-packages/state-bridge. Browser restrictions on embedded sessions can require the user to sign in at the host.

```js
import { readInstallStates, installAction } from './install-state.js';

const readback = await readInstallStates(hostOrigin, [pluginId]);
const action = installAction(readback, pluginId, release, '查看安装');
button.textContent = action.label;
button.disabled = Boolean(action.disabled);
```

Supply the release's id, sha256 and version. The module returns Simplified Chinese action labels. The caller handles navigation. The module reads state and does not install packages.

Distributed as corresponding source under AGPL-3.0-or-later, as part of the Moss Marketplace adaptation of Nextcloud App Store. See LICENSE for the full license. The upstream project is https://github.com/nextcloud/appstore (v5.0.0).
