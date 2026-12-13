"""Fixed native resource inventory; never search a business working directory."""
import hashlib
import json
from pathlib import Path

ASSETS=(
 'native-agent/product-entry.mjs','native-agent/session-owner.mjs',
 'native-agent/platform-stream.mjs','native-agent/client.mjs','native-agent/interactions.mjs',
 'cordis-bridge/governance.mjs','cordis-bridge/python-service.mjs',
 'model-bridge/bin/model-bridge.mjs','model-bridge/src/native.mjs',
 'model-bridge/src/server.mjs','model-bridge/src/errors.mjs','model-bridge/src/protocol.mjs',
 'model-bridge/src/config-snapshot.mjs','model-bridge/src/chat-provider.mjs','model-bridge/src/compatible.mjs',
 'model-bridge/src/connection-profile.mjs',
)


def asset_path(relative):
    if relative not in ASSETS:raise ValueError('native_asset_invalid')
    package=Path(__file__).resolve().parent
    installed=package/'_native'
    if installed.is_dir():
        candidate=installed/relative
        try:
            fingerprints=json.loads((installed/'SHA256.json').read_text())
            if hashlib.sha256(candidate.read_bytes()).hexdigest()!=fingerprints[relative]:
                raise ValueError('native_asset_changed')
        except (OSError,KeyError,TypeError,json.JSONDecodeError):
            raise ValueError('native_asset_unavailable') from None
        return candidate
    source=package.parents[1]
    candidate=source/relative
    if package.parent.name!='src' or not (source/'pyproject.toml').is_file() or not candidate.is_file():
        raise ValueError('native_asset_unavailable')
    return candidate
