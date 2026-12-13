"""Bounded facts from this consuming interpreter; no registry, RPC or discovery."""
import hashlib
import os
from pathlib import Path


def loaded_packages():
    """Report actual imported package values; artifact ownership is checked by host."""
    import dsh_plugin_runtime
    import dsh_plugin_sdk

    def facts(module):
        path = Path(module.__file__).resolve()
        return {'version': module.__version__, 'module': str(path),
                'module_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

    return {'schema_version': 1, 'pid': os.getpid(),
            'runtime': facts(dsh_plugin_runtime), 'sdk': facts(dsh_plugin_sdk)}
