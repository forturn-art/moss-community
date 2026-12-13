"""工作台多挂载位（maintenance）：聚合各插件声明的 workbench_slots，供工作台按类型装配。"""
from __future__ import annotations

from pathlib import Path
import re

from fastapi import Depends
from dsh_plugin_runtime.localization_metadata import project_workbench_slots

_TYPES = ("header", "required", "summary", "optional")


def create_handlers(*, get_host, get_current_account, can_use=None):
    def providers(acct, kind, host=None):
        host = get_host() if host is None else host
        candidates=[]
        for pid, manifest in getattr(host, "manifests", {}).items():
            meta = getattr(manifest, "metadata", None)
            if not isinstance(meta, dict):
                continue
            if set(getattr(manifest, "required_permissions", ()) or ()) - set(acct.get("permissions") or []):
                continue
            hosting = meta.get("hosting")
            if not isinstance(hosting, dict):
                continue
            ui = hosting.get("ui")
            if not isinstance(ui, dict):
                continue
            module = ui.get("module")
            if not isinstance(module, str) or not re.fullmatch(r"(?:ui/|assets/)?[\w.-]+\.js", module):
                continue
            declared = (any(slot_priority(slot) is not None for slot in entries(hosting.get('workbench_slots')))
                        if kind == 'slots' else any(valid_action(action) for action in entries(ui.get('actions'))))
            if not declared:
                continue
            if can_use is not None and not can_use(pid, meta, acct):
                continue
            candidates.append((pid, hosting, ui, "assets/" + Path(module).name))
        if not candidates:
            return
        batch = getattr(host, 'can_invoke_many', None)
        if callable(batch):
            admission = batch([row[0] for row in candidates])
        elif getattr(host, 'native_lifecycle', False) is True:
            raise RuntimeError('native_batch_admission_required')
        else:
            # Preserve pre-Cordis local hosts; native hosts always use one batch.
            single = getattr(host, 'can_invoke', None)
            if callable(single):
                admission = {pid:single(pid) for pid, *_ in candidates}
            else:
                states = getattr(host, 'states', {})
                admission = {pid:states.get(pid, {}).get('state') == 'ready' for pid, *_ in candidates}
        for candidate in candidates:
            if admission.get(candidate[0]) is True:
                yield candidate

    def entries(value):
        return value if isinstance(value, (list, tuple)) else ()

    def valid_view(value):
        return isinstance(value, str) and re.fullmatch(r"[A-Za-z_$][\w$]*", value)

    def valid_action(action):
        return isinstance(action, dict) and action.get('type') == 'share' and valid_view(action.get('view'))

    def slot_priority(slot):
        if not isinstance(slot, dict) or slot.get('type') not in _TYPES or not valid_view(slot.get('view')):
            return None
        value = slot.get('priority')
        if isinstance(value, bool) or isinstance(value, float) and not value.is_integer():
            return None
        try:
            return int(value if value is not None else 0)
        except (ValueError, TypeError, OverflowError):
            return None

    def list_slots(acct: dict = Depends(get_current_account)):
        slots: list[dict] = []
        host = get_host()
        for pid, hosting, _ui, module in providers(acct, 'slots', host):
            provider_slots = []
            for slot in entries(hosting.get("workbench_slots")):
                priority = slot_priority(slot)
                if priority is None:
                    continue
                provider_slots.append({
                    "plugin_id": pid,
                    "type": slot["type"],
                    "title": str(slot.get("title") or ""),
                    "priority": priority,
                    "view": slot["view"],
                    "ui_module": module,
                    **({"selection":"workbench"} if slot.get("selection") == "workbench" else {}),
                    **({"replaces_front":True} if slot.get("replaces_front") is True and slot.get("selection") == "workbench" else {}),
                })
            # Legacy providers need no new registration snapshots for display.
            declared_display = any(isinstance(slot, dict) and 'title_descriptor' in slot
                                   for slot in entries(hosting.get('workbench_slots')))
            slots.extend(project_workbench_slots(provider_slots, host, pid) if declared_display else provider_slots)
        # 空挂载位不返回：工作台按声明装配，没有声明就不显示对应区块。
        slots.sort(key=lambda slot: -slot["priority"])
        return {"slots": slots, "account_id": acct.get("account_id"), "tenant_id": acct.get("tenant_id")}

    def list_actions(acct: dict = Depends(get_current_account)):
        actions = []
        for pid, _hosting, ui, module in providers(acct, 'actions'):
            for action in entries(ui.get("actions")):
                if not valid_action(action):
                    continue
                actions.append({"plugin_id": pid, "type": "share", "view": action["view"], "ui_module": module})
        return {"actions": actions, "account_id": acct.get("account_id"), "tenant_id": acct.get("tenant_id")}

    return {"list_slots": list_slots, "list_actions": list_actions}
