"""Configuration support: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from fastapi import HTTPException
from pathlib import Path
import json



def create_handlers(*,
    get_PRODUCT_CONFIG_PATH,
    _call__credential_for,
    _call__mask_key,
    get_credential_store,
    get_current_account,
    require_permission,
):
    def _sanitize_storage_config(cfg: dict) -> dict:
        """校验并归一化存储控制配置。数量正整数，容量至少 0.1GB；不限必须显式 None。"""
        def _limit(v, min_size_bytes: bool = False):
            if v is None or v == "" or v is False:
                return None
            try:
                n = float(v) if min_size_bytes else int(v)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="数量上限须为正整数，容量上限至少 0.1 GB")
            if min_size_bytes:
                if n < 0.1 * 10**9:
                    raise HTTPException(status_code=400, detail="容量上限至少 0.1 GB")
                return int(n)
            if n <= 0:
                raise HTTPException(status_code=400, detail="数量上限须为正整数")
            return int(n)

        lib = cfg.get("library", {}) or {}
        rr = cfg.get("run_records", {}) or {}
        out = {
            "library": {
                "count_limit": _limit(lib.get("count_limit")),
                "size_limit_bytes": _limit(lib.get("size_limit_bytes"), min_size_bytes=True),
            },
            "run_records": {
                "count_limit": _limit(rr.get("count_limit")),
                "size_limit_bytes": _limit(rr.get("size_limit_bytes"), min_size_bytes=True),
                "cleanup_enabled": bool(rr.get("cleanup_enabled")),
                "retention_days": int(rr.get("retention_days") or 90),
            },
        }
        if out["run_records"]["cleanup_enabled"] and not (1 <= out["run_records"]["retention_days"] <= 3650):
            raise HTTPException(status_code=400, detail="保留天数须为 1–3650 的整数")
        # Dataset policy is optional for legacy file users; absence prevents
        # dataset commit, never silently adopts office/run-record retention.
        for key in ('dataset_retention_days','dataset_temp_limit_bytes',
                    'tenant_count_limit','tenant_size_limit_bytes','tenant_dataset_temp_limit_bytes'):
            value = lib.get(key)
            if value is not None:
                if type(value) is not int or value <= 0 or key=='dataset_retention_days' and value>3650:
                    raise HTTPException(status_code=400, detail="数据集保留天数须为1–3650整数，临时容量须为正整数字节")
                out['library'][key] = value
        return out


    def _resolve_config_tenant(acct: dict, tenant_id: str | None) -> str:
        """决定账 #55：读配置的租户解析。platform:admin 可指定任意租户；否则只能本租户。"""
        perms = set(acct.get("permissions") or [])
        if "platform:admin" in perms:
            if tenant_id:
                return tenant_id
            return ""  # 平台管理员缺省 = 平台默认模板
        return acct["tenant_id"]  # 普通/租户管理员只能本租户


    def _require_config_write_tenant(acct: dict, tenant_id: str | None) -> str:
        """决定账 #55：写配置的租户解析与鉴权。platform:admin 写任意（缺省=平台默认模板 ''）；tenant:admin 写本租户；其余 403。"""
        perms = set(acct.get("permissions") or [])
        if "platform:admin" in perms:
            # 与 _resolve_config_tenant 一致：无 tenant_id 缺省 = 平台默认模板 ''
            return tenant_id if tenant_id else ""
        if "tenant:admin" in perms:
            if tenant_id and tenant_id != acct["tenant_id"]:
                raise HTTPException(status_code=404, detail="对象不存在")
            return acct["tenant_id"]
        raise HTTPException(status_code=403, detail="缺少配置权限")


    def _tenant_license(t: dict) -> dict:
        """租户有效期附加字段：expired（是否已过期）、license_status（正常/即将到期/已过期）。"""
        out = dict(t)
        exp = t.get("expires_at")
        from datetime import date

        if not exp:
            out["license_status"] = "未设置"
            out["expired"] = False
            return out
        try:
            d = date.fromisoformat(exp)
        except Exception:
            out["license_status"] = "未设置"
            out["expired"] = False
            return out
        days = (d - date.today()).days
        out["expired"] = days < 0
        out["days_left"] = days
        out["license_status"] = "已过期" if days < 0 else ("即将到期" if days <= 30 else "有效")
        return out


    def _read_product_config() -> dict:
        try:
            return json.loads(get_PRODUCT_CONFIG_PATH().read_text(encoding="utf-8"))
        except Exception:
            return {}


    def _write_product_config(cfg: dict) -> dict:
        get_PRODUCT_CONFIG_PATH().parent.mkdir(parents=True, exist_ok=True)
        get_PRODUCT_CONFIG_PATH().write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return cfg


    def _mask_key(key: str) -> str:
        key = (key or "").strip()
        return (key[:4] + "****" + key[-4:]) if len(key) > 8 else ("****" if key else "")


    def _entry_view(entry: dict | None) -> dict:
        e = entry or {}
        key = (e.get("model_api_key") or "").strip()
        return {"configured": bool(key), "masked": _call__mask_key(key), "model": e.get("model") or "",
                "source": "product" if key else "unconfigured"}


    def _read_credentials(tenant: str = "") -> dict:
        """读外部账号凭证（决定账 #55 阶段3：credential 表，加密；tenant='' 为平台级）。"""
        out = {}
        for provider in get_credential_store().list_providers(tenant):
            c = get_credential_store().get(provider, tenant) or {}
            out[provider] = c
        return out


    def _credential_for(provider: str, tenant: str = "") -> dict:
        """取某服务商的账号凭证（供插件从系统配置读取 AK/SK，credential 表，按租户）。"""
        return dict(get_credential_store().get(provider, tenant) or {})


    def _asr_config(tenant: str = ""):
        """Compatibility read delegates to the same public central resolver."""
        from types import SimpleNamespace
        from ..service_providers.config_supply import _asr_load
        return _asr_load(get_credential_store().db_path)(SimpleNamespace(tenant_id=tenant))



    return {
        '_sanitize_storage_config': _sanitize_storage_config,
        '_resolve_config_tenant': _resolve_config_tenant,
        '_require_config_write_tenant': _require_config_write_tenant,
        '_tenant_license': _tenant_license,
        '_read_product_config': _read_product_config,
        '_write_product_config': _write_product_config,
        '_mask_key': _mask_key,
        '_entry_view': _entry_view,
        '_read_credentials': _read_credentials,
        '_credential_for': _credential_for,
        '_asr_config': _asr_config,
    }
