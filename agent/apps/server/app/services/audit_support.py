"""Audit support: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
import sqlite3
from ..configuration_policy import ConfigurationPolicyError, ConfigurationPolicyUnavailable



def create_handlers(*,
    _call__client_ip,
    get_audit_store,
):
    def _client_ip(request) -> str:
        """仅记录直连对端；可信代理配置未核实时不接受转发头。IP不是身份。"""
        if request is None:
            return ""
        return request.client.host if getattr(request, "client", None) else ""


    def _audit_record(action: str, subject: str, obj: str, acct: dict | None, request=None) -> None:
        """统一审计落库：时间(created_at)/地点(ip)/人物(account)/操作类型(action+op_type)。"""
        tenant = (acct or {}).get("tenant_id", "default")
        account = (acct or {}).get("account_id", "") or (acct or {}).get("id", "")
        get_audit_store().record(action, subject, obj, tenant, account=account, ip=_call__client_ip(request))


    return {
        '_client_ip': _client_ip,
        '_audit_record': _audit_record,
    }


def execute_asset_transition(store, identifier, operation, *, kind, actor, resolve_account,
                             expected, response, major=False):
    """Shared platform HTTP adapter; identity and target are supplied by the host."""
    from fastapi import HTTPException
    if operation not in ('publish', 'rollback') or kind not in ('capability', 'resource'):
        raise ValueError('invalid_asset_transition')
    options = {'actor': actor, 'resolve_account': resolve_account, 'expected': expected}
    if kind == 'capability' and operation == 'publish':
        options['major'] = major
    try:
        receipt = getattr(store, operation + '_audited')(identifier, **options)
    except ConfigurationPolicyError:
        raise HTTPException(422, 'configuration_policy_invalid') from None
    except ConfigurationPolicyUnavailable:
        raise HTTPException(503, 'configuration_policy_unavailable') from None
    except PermissionError:
        raise HTTPException(403, '当前平台管理权限已失效') from None
    except (sqlite3.Error, OSError):
        raise HTTPException(503, '无法共同保存版本变更与审计，请稍后重试') from None
    except ValueError as error:
        if str(error) == 'security_change_conflict':
            raise HTTPException(409, '版本已变化，请刷新后重新确认') from None
        raise
    if receipt['asset'] is None:
        raise HTTPException(404, '对象不存在')
    if response is not None:
        response.headers['X-Business-Committed'] = 'true'
        response.headers['X-Audit-Status'] = 'pending' if receipt['changed'] else 'unchanged'
        if receipt['event_id']:
            response.headers['X-Audit-Event'] = receipt['event_id']
    return receipt['asset']
