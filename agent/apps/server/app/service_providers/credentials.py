import re

from dsh_plugin_sdk.contracts import Manifest

from ..store import CredentialStore

# Kept as a deny rule only: old clients cannot restore a removed integration.
RETIRED_CREDENTIAL_PROVIDERS = frozenset({"tavily"})

CREDENTIAL_MAP = {
    ("deep-research", "deepseek_search_key"): ("deepseek-search", "access_key_secret"),
    ("ocr", "qwen_vl_api_key"): ("qwen-vl", "access_key_secret"),
    ("ocr", "glm_ocr_api_key"): ("zhipu", "access_key_secret"),
}

_PLUGIN_ID = re.compile(r"[a-z][a-z0-9-]{0,62}")
_SLOT = re.compile(r"[a-z][a-z0-9_]{0,31}")


def _declared_provider(manifest, plugin_id, slot):
    if (not isinstance(manifest, Manifest) or manifest.plugin_id != plugin_id
            or not _PLUGIN_ID.fullmatch(plugin_id) or not isinstance(manifest.metadata, dict)
            or manifest.metadata.get("plugin_type") != plugin_id):
        return None
    hosting = manifest.metadata.get("hosting")
    if not isinstance(hosting, dict):
        return None
    interfaces = hosting.get("public_interfaces")
    if not isinstance(interfaces, dict):
        return None
    consumes = interfaces.get("consumes")
    if not isinstance(consumes, list) or "platform.credentials.v1" not in consumes:
        return None
    slots = hosting.get("credential_slots")
    if not isinstance(slots, list) or not 1 <= len(slots) <= 16:
        return None
    namespace = f"plugin-{plugin_id}--"
    if any(not isinstance(name, str) or not _SLOT.fullmatch(name)
           or len(namespace) + len(name) > 64 for name in slots):
        return None
    if len(set(slots)) != len(slots) or slot not in slots:
        return None
    return namespace + slot


class HostedCredentialResolver:
    """把 (plugin_id, name) 映射到具体 provider 凭据字段，从 CredentialStore 读取。

    既有映射保持白名单；工作进程自有声明只从父端固定清单解析。
    请求租户来自可信 Principal，不回退平台空租户模板，不读其他 provider。
    每次外呼取最新凭据（密钥变更下次调用即生效，不要求重启），不把租户 Key 存共享实例字段。
    """

    def __init__(self, credential_store: CredentialStore):
        self._store = credential_store

    def get(self, plugin_id: str, name: str, tenant_id: str):
        mapping = CREDENTIAL_MAP.get((plugin_id, name))
        if not mapping:
            return None
        provider, field = mapping
        if not tenant_id:
            return None
        cred = self._store.get(provider, tenant_id)
        if not isinstance(cred, dict):
            return None
        return cred.get(field) or None

    def get_for_hosted_manifest(self, manifest, plugin_id: str, name: str, tenant_id: str):
        """Parent-side lookup. The worker cannot supply or replace this manifest."""
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            return None
        if (plugin_id, name) in CREDENTIAL_MAP:
            return self.get(plugin_id, name, tenant_id)
        provider = _declared_provider(manifest, plugin_id, name)
        if provider is None:
            return None
        credential = self._store.get(provider, tenant_id)
        value = credential.get("access_key_secret") if isinstance(credential, dict) else None
        return value if isinstance(value, str) and value.strip() else None
