"""Shared model bridge and source policy; product lifecycle belongs to Cordis."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import shutil

from .processes import free_port
from .source_guard import SourceProtectionPolicy


def build_source_protection_policy(root):
    """Build the hard source-protection policy from deployment config.

    The guardrail plugin owns the declaration (relative sub-roots only, never a machine
    absolute path); the deployment root and data-dir environment supply the real paths.
    A missing or invalid declaration never disables protection: the whole source root
    stays protected and only runtime/business directories remain writable.
    """
    declaration = None
    try:
        manifest = json.loads((root / 'plugins' / 'guardrail' / 'plugin.json').read_text(encoding='utf-8'))
        declaration = manifest.get('hosting', {}).get('source_protection')
    except Exception:
        declaration = None
    def _join(items):
        return [Path(root) / item for item in items]
    if (not isinstance(declaration, dict) or not isinstance(declaration.get('protected_roots'), list)
            or not declaration['protected_roots']):
        protected = [root]
        allowed = [root / 'sandbox', root / 'apps' / 'server' / 'data']
    else:
        protected = _join(declaration['protected_roots'])
        allowed = _join(declaration.get('allowed_roots', []))
    env_data = os.environ.get('DSH_DATA_DIR')
    if env_data:
        allowed.append(Path(env_data))
    return SourceProtectionPolicy(protected, allowed)


# Compatibility for the retired composition and its original diagnostic callers.
_source_protection_policy = build_source_protection_policy


class ProductModelBridge:
    def __init__(self, project_root, processes, *, env_provider=None, entry=None):
        self.project_root = Path(project_root).resolve()
        self.entry = Path(entry).resolve() if entry is not None else self.project_root/'plugins'/'_runtime'/'model-bridge'/'bin'/'model-bridge.mjs'
        self.processes = processes
        self.env_provider = env_provider or (lambda: {})
        self.port = free_port()
        self.base_url = f'http://127.0.0.1:{self.port}/v1'
        self.api_key = secrets.token_hex(32)
        self._control_token = secrets.token_hex(32)
        self.instance_id = secrets.token_hex(24)
        self.handle = None

    def start(self):
        node = shutil.which('node')
        if not node:
            raise RuntimeError('node_runtime_missing')
        entry = self.entry
        inherited = dict(self.env_provider())
        inherited.update(DSH_PRODUCT_ROOT=str(self.project_root), PLUGIN_MODEL_BRIDGE_PORT=str(self.port),
                         PLUGIN_MODEL_BRIDGE_TOKEN=self.api_key, PLUGIN_MODEL_BRIDGE_CONTROL_TOKEN=self._control_token, PLUGIN_MODEL_BRIDGE_INSTANCE=self.instance_id)
        try:
            self.handle = self.processes.ensure('platform-model-bridge', [node, str(entry)],
                self.project_root, inherited, f'http://127.0.0.1:{self.port}/health',
                ready_timeout=90, health_headers={'Authorization':'Bearer '+self.api_key}, health_identity=self.instance_id, parent_lifetime=True,
                inherit_environment=inherited.get('MOSS_EDITION') != 'community')
        finally:
            self.handle = getattr(self.processes, 'handles', {}).get('platform-model-bridge', self.handle)

    def health(self):
        return {'state': self.handle.state if self.handle else 'unavailable',
                'error': self.handle.error if self.handle else 'model_bridge_not_started'}

    def close(self):
        self.processes.stop('platform-model-bridge')
