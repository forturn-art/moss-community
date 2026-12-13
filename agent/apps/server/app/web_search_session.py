"""网页搜索会话适配层（WEB-SEARCH-01）。

负责主会话两项工具（search_web / read_web_page）的：
- 可信单轮预算（搜索次数 / 不同 URL 读取次数 / 整轮累计时长与字符量）；
- 来源登记（source_ref 绑定租户/账号/会话/运行）；
- 读取正文分页（8000 字符/块，续读复用快照，不重复外呼）。

本模块不直接 import 插件私有实现，只经宿主公共边界
`hosting_call(plugin_id, operation, payload, principal, config, cancel_event=...)` 调用当前可信声明。
"""

from __future__ import annotations

import time
import re
import logging
from copy import deepcopy
from typing import Optional

# —— 单轮可信预算（会话层，与插件 per-call 限制互补）——
TURN_SEARCH_BUDGET = 2          # 每轮最多 2 次搜索（重试占次数）
TURN_READ_BUDGET = 3            # 每轮最多尝试读取 3 个不同 URL（续读同一快照不占）
TURN_WALL_CLOCK_SECONDS = 35.0  # 整轮网页外呼累计时长上限
TURN_TOTAL_CHARS = 24000        # 整轮送入模型的网页字符合计上限
READ_CHUNK_CHARS = 8000         # 每块送入模型的正文字符数

# Both provider permission and a known transient category are required.
_RETRYABLE_READ_ERRORS = frozenset({'browser_unavailable', 'browser_busy'})


def _missing_page(data: dict) -> bool:
    """Recognize explicit missing-page notices, not articles discussing HTTP 404.

    Browser DOM extraction has no trustworthy HTTP status. Require a missing-page
    title AND a standalone server notice; never infer a 404 status or match any
    occurrence of '404' in prose. Unknown/custom error templates remain unknown.
    """
    title = ' '.join(str(data.get('title') or '').split()).casefold()
    page_title = re.fullmatch(r'page not found(?:\s+[—–|]\s+.+)?', title)
    status_title = title in {'404', '404 not found', '404 - not found', 'not found'}
    if not (page_title or status_title):
        return False
    lines = {' '.join(line.split()).casefold() for line in str(data.get('text') or '').splitlines()}
    notices = {
        "unfortunately we couldn't find the content you were looking for.",
        'the requested url was not found on this server.',
        'the page you requested could not be found.',
        'the requested page could not be found.',
    }
    return bool(lines & notices)

def select_web_plugin(rows, ready):
    """Use only the current trusted declaration, never a provider id fallback."""
    from .plugin_dialogue import bounded_source_binding
    return bounded_source_binding(rows,ready)


class WebSearchSession:
    """单次会话运行的可信网页搜索会话状态。

    由 conversation_session._run_conversation 创建并注入 _dialogue_tool_executor；
    持有本轮预算、来源登记与读取快照。
    """

    def __init__(
        self,
        hosting_call,
        principal,
        account: dict,
        conversation_id: str,
        run_id: str,
        cancel,
        *, binding=None,
    ):
        self.binding = deepcopy(binding)
        self.plugin_id = binding["plugin_id"] if binding else None
        self._roles = {item["tool_adapter"]["role"]:item for item in binding["tools"].values()} if binding else {}
        self.hosting_call = hosting_call
        self.principal = principal
        self.account = account or {}
        self.conversation_id = conversation_id
        self.run_id = run_id
        self.cancel = cancel

        self.search_count = 0
        self.read_url_count = 0
        self._attempted_read_urls: set[str] = set()
        self._failed_reads: dict[str, dict] = {}
        self._elapsed_calls = 0.0
        self._terminal_error = None
        self._total_chars = 0
        self.sources: list[dict] = []      # 已登记来源（进 output.web_sources）
        self._snapshots: dict[str, dict] = {}  # url -> 原始包络（正文与来源回执各保留一份）

    # —— 预算 / 取消 ——
    def _budget_error(self) -> Optional[str]:
        if self.cancel is not None and self.cancel.is_set():
            return "cancelled"
        if self._terminal_error:return self._terminal_error
        if self._elapsed_calls >= TURN_WALL_CLOCK_SECONDS:
            return "turn_timeout"
        if self._total_chars>=TURN_TOTAL_CHARS:
            return "turn_budget_exceeded"
        return None

    def execute(self, name, args, *, binding, declaration):
        if (self.binding is None or binding!=self.binding['binding']
                or self.binding['tools'].get(name)!=declaration):
            return {'ok':False,'error':'source_authority_changed'}
        role=declaration['tool_adapter']['role']
        return self.search_web(args) if role=='search' else self.read_web_page(args)

    def execution_tools(self, tools):
        """Filter the next native request by this run's existing trusted budget.

        Never add tools or rewrite schemas. A retained cached read still goes
        through its current authority check when executed.
        """
        stopped = self._budget_error()
        roles = {name: item['tool_adapter']['role']
                 for name, item in (self.binding or {}).get('tools', {}).items()}
        can_read = self.read_url_count < TURN_READ_BUDGET or any(
            isinstance((snapshot.get('meta') or {}).get('read_receipt'), dict)
            for snapshot in self._snapshots.values())
        return [tool for tool in tools
                if (role := roles.get(tool.get('function', {}).get('name'))) is None
                or (not stopped and (self.search_count < TURN_SEARCH_BUDGET
                                      if role == 'search' else can_read))]

    def _invoke(self, role: str, arguments: dict) -> dict:
        if self.plugin_id is None:
            return {"ok": False, "error": "web_search_unavailable", "retryable": False}
        item=self._roles['read' if role=='validate' else role]
        action=item['tool_adapter']['validate_action'] if role=='validate' else item['action']
        from dsh_plugin_runtime.execution_scope import execution_scope
        from dsh_plugin_runtime.host import HostError
        from dsh_plugin_runtime.cordis_host import CordisInvocationInterrupted
        started = time.monotonic()
        try:
            with execution_scope(deadline=started + TURN_WALL_CLOCK_SECONDS - self._elapsed_calls,
                                 cancel_event=self.cancel):
                # The scope propagates parent cancellation downward. Let Cordis
                # own its ticket Event so child cleanup cannot cancel the chat.
                result = self.hosting_call(self.plugin_id, "invoke", {'action':action, **arguments},
                                           self.principal, None, cancel_event=None)
        except HostError as error:
            if type(error) is CordisInvocationInterrupted:
                receipt = error.receipt
                fields = receipt if isinstance(receipt, dict) else {}
                failure = fields.get('error')
                code = failure.get('code') if isinstance(failure, dict) else None
                status, reason = fields.get('status'), fields.get('interruption_reason')
                # Correlate the failure without logging raw receipts, page data,
                # tickets or arbitrary exception strings from a provider.
                logging.getLogger(__name__).warning(
                    'web_invocation_interrupted run_id=%s action=%s class=CordisInvocationInterrupted '
                    'parent_cancel=%s status=%s reason=%s code=%s elapsed_s=%.3f',
                    self.run_id, role, bool(self.cancel is not None and self.cancel.is_set()),
                    status if type(status) is str and status in ('completed','cancelled','revoked') else 'unknown',
                    reason if type(reason) is str and reason in ('native_timeout','request_cancelled') else 'unknown',
                    code if type(code) is str and code in ('native_timeout','request_cancelled','execution_failed') else 'unknown',
                    self._elapsed_calls + time.monotonic() - started)
                # Cordis uses a cancelled terminal for a settled child deadline;
                # only its explicit timeout receipt is recoverable web failure.
                # User cancellation, revocation and failed cleanup still escape.
                if (self.cancel is not None and self.cancel.is_set()
                        or not isinstance(receipt, dict)
                        or receipt.get('status') != 'cancelled'
                        or receipt.get('interruption_reason') != 'native_timeout'
                        or type(receipt.get('error')) is not dict
                        or receipt['error'].get('code') != 'native_timeout'):
                    raise
                reason = 'request_timeout'
            else:
                reason = str(error)
                if reason not in ('request_timeout','request_cancelled'):raise
            # A known descendant deadline is failed web evidence, not an
            # unhandled callback that makes the SDK stop the whole chat.
            self._terminal_error='turn_timeout' if reason=='request_timeout' else 'cancelled'
            result={'ok':False,'error':self._terminal_error,'retryable':False,
                    'message':'本轮网页读取超时或取消，未取得该正文；只能依据已有成功来源答复并说明缺口。'}
        finally:
            self._elapsed_calls += time.monotonic() - started
        from .model_projection import mark_public_result
        result=mark_public_result(result,self.plugin_id)
        stopped=self._budget_error()
        if stopped:
            return {'ok':False,'error':stopped,'retryable':False,**self._provider_metadata(result.get('result') or {}),**self._public_metadata(result)}
        return result

    @staticmethod
    def _public_metadata(envelope: dict) -> dict:
        """Preserve public source/config receipts without copying raw text twice."""
        return {key: deepcopy(envelope[key]) for key in ('meta', 'execution_source') if key in envelope}

    @staticmethod
    def _provider_metadata(data: dict) -> dict:
        # Missing or unknown usage remains missing/unknown, never fabricated zero.
        return {key: deepcopy(data[key]) for key in
                ('usage', 'provider_request_id', 'extraction_complete') if key in data}

    # —— 来源登记 ——
    def _register_source(self, *, kind: str, title: str, url: str, snippet: str = "",
                         text_hash: str = "", retrieved_at: str = "", published_at: str = "",
                         content_kind: str = "", provider: str = "") -> str:
        source_id = f"web-source-{len(self.sources) + 1}"
        self.sources.append({
            "source_id": source_id,
            "provider": provider,
            "kind": kind,               # search_excerpt | extracted_text
            "content_kind": content_kind or kind,
            "title": title,
            "url": url,
            "snippet": snippet,
            "text_hash": text_hash,
            "retrieved_at": retrieved_at,
            "published_at": published_at,
            "tenant_id": self.account.get("tenant_id", ""),
            "account_id": self.account.get("account_id", ""),
            "conversation_id": self.conversation_id,
            "run_id": self.run_id,
        })
        return source_id

    # —— search_web ——
    def search_web(self, args: dict) -> dict:
        err = self._budget_error()
        if err:
            return {"ok": False, "error": err, "message": "本轮网页外呼已停止或超时。", "retryable": False}
        if self.search_count >= TURN_SEARCH_BUDGET:
            return {"ok": False, "error": "turn_budget_exceeded",
                    "message": "本轮搜索次数已达上限，请基于已有结果继续。", "retryable": False}

        self.search_count += 1
        result = self._invoke('search', args)
        if result.get('error')=='invalid_query':self.search_count-=1
        if not result.get("ok"):
            # 搜索失败：区分"读取失败"与摘要——此处直接透传稳定错误码与中文说明
            return result

        data = result.get("result") or {}
        if self._total_chars+sum(len(item.get('snippet','')) for item in data.get('items') or [])>TURN_TOTAL_CHARS:
            return {'ok':False,'error':'turn_budget_exceeded','retryable':False,**self._provider_metadata(data),**self._public_metadata(result)}
        items = []
        source_refs = []
        for item in data.get("items") or []:
            url = item.get("url", "")
            snippet = item.get("snippet", "")
            self._total_chars += len(snippet)
            source_id = self._register_source(
                kind="search_excerpt", title=item.get("title", ""), url=url,
                snippet=snippet, retrieved_at=item.get("retrieved_at", ""),
                published_at=item.get("published_at", ""), content_kind="search_excerpt", provider=data.get("provider", ""),
            )
            source_refs.append(source_id)
            items.append({**item, "source_ref": source_id})

        return {
            "ok": True,
            "provider": data.get("provider", ""),
            "kind": "search_excerpt",
            "returned_count": len(items),
            "items": items,
            "source_refs": source_refs,
            **self._provider_metadata(data),
            **self._public_metadata(result),
            "note": "以下为「搜索摘要」（非网页全文）。如需完整正文，请用 read_web_page 读取具体网址。",
        }

    # —— read_web_page ——
    def _resolve_url(self, args: dict) -> tuple[Optional[str], Optional[dict]]:
        source_ref = (args.get("source_ref") or "").strip()
        url = (args.get("url") or "").strip()
        if source_ref and not url:
            # 在本轮已登记来源中按 source_ref 解析
            for src in self.sources:
                if src["source_id"] == source_ref:
                    return src["url"], None
            return None, {"ok": False, "error": "unknown_source_ref",
                          "message": "找不到该来源引用，请改用 url 或重新搜索。", "retryable": False}
        if not url:
            return None, {"ok": False, "error": "invalid_url",
                          "message": "请提供 url 或 source_ref（二选一）。", "retryable": False}
        if not (url.startswith("http://") or url.startswith("https://")):
            return None, {"ok": False, "error": "invalid_url",
                          "message": "仅支持 http/https 公开网址。", "retryable": False}
        return url, None

    def read_web_page(self, args: dict) -> dict:
        err = self._budget_error()
        if err:
            return {"ok": False, "error": err, "message": "本轮网页外呼已停止或超时。", "retryable": False}

        url, resolve_err = self._resolve_url(args)
        if resolve_err is not None:
            return resolve_err

        offset = args.get("offset", 0)
        max_chars = args.get("max_chars", READ_CHUNK_CHARS)
        if type(offset) is not int or offset < 0:
            return {"ok": False, "error": "invalid_offset", "retryable": False}
        if type(max_chars) is not int or not 1 <= max_chars <= READ_CHUNK_CHARS:
            return {"ok": False, "error": "invalid_max_chars", "retryable": False}

        snapshot = self._snapshots.get(url)
        if snapshot is not None:
            # Re-enter the public boundary for current authority/version, never refetch text.
            receipt = (snapshot.get('meta') or {}).get('read_receipt')
            if not isinstance(receipt, dict):
                return {'ok': False, 'error': 'snapshot_unverifiable', 'retryable': False,
                        'message': '网页快照缺少可验证回执，请重新读取。'}
            validated = self._invoke('validate', {'read_receipt': deepcopy(receipt)})
            if validated.get('ok') is not True:
                from .model_projection import with_metadata
                return with_metadata(validated,kind='read_failed',note='旧网页快照不可继续读取。')
            if (validated.get('result') or {}).get('read_receipt') != receipt:
                return {'ok': False, 'error': 'snapshot_invalidated', 'retryable': False,
                        'message': '网页快照已失效，请重新读取。'}
            return self._page(snapshot, offset, max_chars=max_chars, cached=True)

        if url in self._failed_reads:
            return deepcopy(self._failed_reads[url])

        if url not in self._attempted_read_urls:
            if self.read_url_count >= TURN_READ_BUDGET:
                return {"ok": False, "error": "turn_budget_exceeded",
                        "message": "本轮已尝试读取 3 个不同网址，请基于已有结果继续。", "retryable": False}
            self._attempted_read_urls.add(url)
            self.read_url_count = len(self._attempted_read_urls)

        # Record an unknown failure before dispatch as exceptions are not retry
        # permission. The original exception still propagates to the caller.
        self._failed_reads[url] = {'ok': False, 'error': 'read_failed',
                                  'retryable': False, 'kind': 'read_failed',
                                  'note': '读取失败：未取得明确可重试回执，本轮不重复访问。'}
        for attempt in range(2):
            stopped = self._budget_error()
            result = ({'ok': False, 'error': stopped, 'retryable': False} if stopped else
                      self._invoke('read', {'url': url}))
            if (result.get('ok') or attempt == 1 or result.get('retryable') is not True
                    or result.get('error') not in _RETRYABLE_READ_ERRORS):
                break
        if not result.get('ok'):
            from .model_projection import with_metadata
            failure = with_metadata(result, retryable=False, kind='read_failed',
                       note='读取失败：未能取得该网页正文；本轮不再重复访问该网址。')
            self._failed_reads[url] = deepcopy(failure)
            return failure

        data = result.get("result") or {}
        if _missing_page(data):
            failure = {'ok': False, 'error': 'page_unavailable', 'retryable': False,
                       'kind': 'read_failed', 'message': '网页返回缺失内容提示，未取得指定正文。',
                       **self._provider_metadata(data), **self._public_metadata(result)}
            self._failed_reads[url] = deepcopy(failure)
            return failure
        self._failed_reads.pop(url, None)
        snapshot = {"result": deepcopy(data), **self._public_metadata(result)}
        self._snapshots[url] = snapshot
        self._register_source(
            kind="extracted_text", title=data.get("title", ""), url=data.get("url", url),
            text_hash=data.get("content_hash", ""),
            retrieved_at=data.get("retrieved_at", ""),
            published_at=data.get("published_at", ""),
            content_kind="extracted_text", provider=data.get("provider", ""),
        )
        return self._page(snapshot, offset, max_chars=max_chars)

    def _page(self, envelope: dict, offset: int, *, max_chars: int = READ_CHUNK_CHARS,
              cached: bool = False) -> dict:
        snapshot = envelope["result"]
        text = snapshot.get("text") or ""
        total = len(text)
        remaining=TURN_TOTAL_CHARS-self._total_chars
        if remaining<=0:
            return {'ok':False,'error':'turn_budget_exceeded','retryable':False}
        chunk = text[offset:offset + min(max_chars,remaining)]
        self._total_chars += len(chunk)
        next_offset = offset + len(chunk)
        read_complete = next_offset >= total
        return {
            "ok": True,
            "kind": "extracted_text",
            "provider": snapshot.get("provider", ""),
            "url": snapshot.get("url", ""),
            "title": snapshot.get("title", ""),
            "text": chunk,
            "total_characters": total,
            "returned_characters": len(chunk),
            "remaining_characters": max(0, total - next_offset),
            "turn_remaining_characters": TURN_TOTAL_CHARS - self._total_chars,
            "next_offset": None if read_complete else next_offset,
            "read_complete": read_complete,
            "truncated": bool(snapshot.get("truncated")),
            "retrieved_at": snapshot.get("retrieved_at", ""),
            "published_at": snapshot.get("published_at", ""),
            "content_hash": snapshot.get("content_hash", ""),
            **self._provider_metadata(snapshot),
            **self._public_metadata(envelope),
            "usage_scope": "original_extraction",
            "provider_read_performed": not cached,
            "note": ("已提取网页内容" + ("（部分内容）" if snapshot.get("truncated") else "")
                     + ("（本轮快照续读，未重新抓取）" if cached else "")),
        }
