"""Public progress transport and user-wait capacity, without a scheduler."""
from datetime import datetime, timezone
from contextlib import contextmanager
import json
import threading
import time
from .conversation_receipts import public_context


class _QuestionSlot:
    """One conversation's existing permit; waiting does not create a scheduler."""
    def __init__(self, gate):
        self.gate, self.held, self.waiters = gate, True, 0
        self.lock = threading.Lock()

    def release(self):
        with self.lock:
            if self.held:
                self.gate.release()
                self.held = False

    @contextmanager
    def waiting(self, cancel, authorize, publish, *, queue_limit, queue_seconds):
        with self.lock:
            self.waiters += 1
            if self.held:
                self.gate.release()
                self.held = False
        try:
            yield
        except BaseException:
            with self.lock:self.waiters -= 1
            cancel.set()
            raise
        else:
            with self.lock:self.waiters -= 1
            queued = False
            started = time.monotonic()
            try:
                publish('waiting_capacity')
                while True:
                    authorize()
                    if cancel.is_set():raise ValueError('interaction_cancelled')
                    with self.lock:
                        if self.held:break
                        if not self.waiters and self.gate.acquire(blocking=False):
                            self.held = True
                            break
                    if not queued:
                        queued = self.gate.queue(queue_limit)
                        if not queued:raise ValueError('conversation_queue_full')
                    if time.monotonic() - started >= queue_seconds:
                        raise ValueError('conversation_queue_timeout')
                    cancel.wait(.05)
                publish('resumed')
            except BaseException:
                cancel.set()
                raise
            finally:
                if queued:self.gate.unqueue()


_LABELS = {"search_policy": "查政策库", "search_rule": "查规则库", "search_three": "查三目目录",
           "search_caliber": "查正式口径", "query_data": "查数据", "list_database_connections": "查看可查询连接", "list_database_tables": "查看获授权表结构", "read_document": "按来源读条款",
           "read_project_doc": "读项目文档", "search_project_docs": "检索项目正文", "read_office": "读取办公文件",
           "search_web": "搜索网页", "read_web_page": "读取网页",
           "read_conversation_history": "回查会话原文", "read_memory": "查相关记忆", "find_files": "查找文件", "search_file": "检索文件片段",
           "analyze_sheet": "统计工作表", "update_analysis": "核对分析任务",
           "find_business_tools": "查找业务工具", "use_resource": "查询业务资源", "use_capability": "执行业务能力",
           "read_tool_result": "续读工具结果", "create_office": "生成办公成果", "edit_office": "另存修改版本", "save_file": "保存到个人空间", "document_help": "读取文档方法", "review_office": "检查文档成品"}

def make_event_sink(app, *, run_id, native_session_id, answer_quality, public_chunks, events, journal, state, cancel):
    def event(value):
        # Only SDK assistant text-delta is public answer text. Other native
        # chunks may contain tool or reasoning data and must not be replayed.
        if (value.get('type') == 'chunk'
                and isinstance(value.get('text'), str)):
            if answer_quality.buffer_output:
                return app._ndjson({'type':'heartbeat','run_id':run_id})
            public_chunks.append(value['text'])
        if value.get('type') == 'native_plan':
            from .native_interactions import plan_event
            value = plan_event(run_id, value)
        value = {"type": "trajectory_step", "run_id": run_id, "recorded_at": datetime.now(timezone.utc).isoformat(), **value}
        value.update(schema_version=1, session_id=native_session_id)
        value.setdefault("elapsed", 0)
        value.setdefault("label", _LABELS.get(value.get("name"), value.get("name", "执行")))
        if value.get("args") is not None:
            value["detail"] = json.dumps(value["args"], ensure_ascii=False)
        if value.get("cache_hit"):
            value["detail"] = "复用本轮相同查询 · " + value.get("detail", "")
        # Actual provider usage is operational metadata, not hidden reasoning.
        if value.get("usage"):
            value["detail"] = "模型：" + value.get("model", "") + "；用量：" + json.dumps(value["usage"], ensure_ascii=False)
        stored = dict(value)
        if value.get("name") == "read_memory":
            stored["full"] = "个人记忆内容仅保存在本人运行记录"
            stored.pop("args", None)
            stored["detail"] = "按需读取个人记忆"
        if value.get('key') == 'context':
            stored['full'] = json.dumps(public_context(json.loads(value['full'])), ensure_ascii=False)
        events.append(stored)
        if journal and not state.get("journal_failed"):
            try:
                value["seq"] = journal.append(run_id, value)
            except Exception:
                state["journal_failed"] = True
                state.setdefault("unapplied_input", []).extend(journal.abandon(run_id))
                cancel.set()
        return app._ndjson(value)

    return event
