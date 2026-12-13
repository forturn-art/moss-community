"""Library support: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from pathlib import Path
import json


def create_handlers(*,
    get_FILES_DIR,
    get_file_store,
    resolve_account,
):
    def _disk_path(fid: str, name: str) -> Path:
        """文件磁盘路径：存为 {fid}_{原名}，避免重名覆盖；返回 Path。"""
        return get_FILES_DIR() / f"{fid}_{name}"


    def _own_file(fid: str, acct: dict) -> dict | None:
        """读判定：本租户文件且当前账号可读（owner 或 shared 或 platform:admin）。跨租户/非共享空 owner → None。"""
        f = get_file_store().get(fid)
        if f is None:
            return None
        perms = set(acct.get("permissions") or [])
        if "platform:admin" in perms:
            return f  # platform:admin 跨租户读（后台查看各租户附件）
        if f.get("tenant") != acct["tenant_id"]:
            return None
        # 决定账 #55 复验收口：共享文件同租户可读（含空 owner 转共享的旧文件）；shared 判断先于空 owner 拒绝
        if f.get("shared"):
            return f
        if acct["account_id"] in get_file_store().shared_with(fid):
            return f
        # 非共享：仅 owner 可读（owner 为空 → 拒绝，不直达绕过）
        if not f.get("owner_account_id") or f.get("owner_account_id") != acct["account_id"]:
            return None
        return f


    def _own_file_write(fid: str, acct: dict) -> dict | None:
        """写判定：删除/移动/收藏/改共享等修改操作仅 owner 或 platform:admin。共享只赋予同租户读取，非 owner 不得改。"""
        f = get_file_store().get(fid)
        if f is None:
            return None
        perms = set(acct.get("permissions") or [])
        if "platform:admin" in perms:
            return f
        if f.get("tenant") != acct["tenant_id"]:
            return None
        # 决定账 #55 复验阻断5：owner 为空默认拒绝（仅 platform:admin 可改）
        if not f.get("owner_account_id") or f.get("owner_account_id") != acct["account_id"]:
            return None
        return f


    def _account_from_token_or_header(token: str | None, authorization: str | None) -> dict | None:
        """文件预览/下载走 window.open / img / iframe src，无法带 Authorization 头 → 支持 ?token= 兜底。"""
        if token:
            acct = resolve_account(token)
            if acct:
                return acct
        if authorization and authorization.lower().startswith("bearer "):
            return resolve_account(authorization[7:].strip())
        return None


    def _own_folder(fid: str, acct: dict, write: bool = False) -> dict | None:
        """目录读/写判定（决定账 #55 复验阻断4）：owner 或 platform:admin；共享目录同租户可读，非 owner 不得改。"""
        f = get_file_store().get_folder(fid)
        if f is None:
            return None
        perms = set(acct.get("permissions") or [])
        if "platform:admin" in perms:
            return f
        if f.get("tenant") != acct["tenant_id"]:
            return None
        # 决定账 #55 复验阻断5：owner 为空默认拒绝普通账号
        if not f.get("owner_account_id"):
            return None
        if write:
            if f.get("owner_account_id") != acct["account_id"]:
                return None
        else:
            if not f.get("shared") and f.get("owner_account_id") != acct["account_id"]:
                return None
        return f


    def _extract_json_object(text: str) -> dict | None:
        """从 LLM 输出中提取首个 JSON 对象（容错包裹/前后缀）。"""
        if not text:
            return None
        s = text.find("{")
        e = text.rfind("}")
        if s == -1 or e == -1 or e <= s:
            return None
        try:
            return json.loads(text[s:e + 1])
        except Exception:
            return None


    return {
        '_disk_path': _disk_path,
        '_own_file': _own_file,
        '_own_file_write': _own_file_write,
        '_account_from_token_or_header': _account_from_token_or_header,
        '_own_folder': _own_folder,
        '_extract_json_object': _extract_json_object,
    }
