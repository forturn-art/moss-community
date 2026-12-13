"""`TaskStore`：从 store.py 拆分（2026-11-11），行为未变。"""
from __future__ import annotations

import json
import base64
import binascii
import os
import sqlite3
import secrets
import threading
import uuid
import weakref
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import json
import base64
import binascii
import os
import sqlite3
import secrets
import threading
import uuid
import weakref
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from ..store_base import (
    DB_PATH,
    Task,
    TaskRunRecord,
    TaskSpec,
    _DB_LOCK,
    _db_exec,
    compute_next_run,
    now_iso,
)

from ..file_lifecycle import FileLifecycle  # noqa: F401 基类

class TaskStore:
    """任务对象 · SQLite 存储（能力 + 调度 + 运行历史）。§13 轻工作台"""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        cur = self._conn.cursor()
        cur.execute(
            "CREATE TABLE IF NOT EXISTS task ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, capability_id TEXT NOT NULL, "
            "schedule TEXT NOT NULL, input TEXT NOT NULL, enabled INTEGER NOT NULL, "
            "last_run_at TEXT, next_run_at TEXT, created_at TEXT NOT NULL, "
            "tenant TEXT NOT NULL DEFAULT 'default', "
            "owner_account_id TEXT NOT NULL DEFAULT '', "
            "status TEXT NOT NULL DEFAULT 'enabled', "
            "key_requirement TEXT NOT NULL DEFAULT '')"
        )
        # 兼容旧库：task 补列（决定账 #17 租户隔离 + 自动化任务实施 + 对话驱动模型）
        for col, ddl in (
            ("tenant", "TEXT NOT NULL DEFAULT 'default'"),
            ("owner_account_id", "TEXT NOT NULL DEFAULT ''"),
            ("status", "TEXT NOT NULL DEFAULT 'enabled'"),
            ("key_requirement", "TEXT NOT NULL DEFAULT ''"),
            ("prompt", "TEXT NOT NULL DEFAULT ''"),
            ("refined_prompt", "TEXT NOT NULL DEFAULT ''"),
            ("capability_ids", "TEXT NOT NULL DEFAULT '[]'"),
            ("project_id", "TEXT NOT NULL DEFAULT ''"),
        ):
            try:
                cur.execute(f"ALTER TABLE task ADD COLUMN {col} {ddl}")
            except Exception:
                pass
        cur.execute(
            "CREATE TABLE IF NOT EXISTS task_run_record ("
            "id TEXT PRIMARY KEY, task_id TEXT NOT NULL, capability_id TEXT NOT NULL, "
            "input TEXT NOT NULL, output TEXT NOT NULL, created_at TEXT NOT NULL, "
            "tenant TEXT NOT NULL DEFAULT 'default', "
            "owner_account_id TEXT NOT NULL DEFAULT '', "
            "capability_name TEXT NOT NULL DEFAULT '', "
            "task_name TEXT NOT NULL DEFAULT '', "
            "version_no INTEGER NOT NULL DEFAULT 0, "
            "minor_no INTEGER NOT NULL DEFAULT 0, "
            "status TEXT NOT NULL DEFAULT 'success', "
            "started_at TEXT NOT NULL DEFAULT '', "
            "finished_at TEXT NOT NULL DEFAULT '', "
            "is_trial INTEGER NOT NULL DEFAULT 0, "
            "size_limit_bytes INTEGER)"
        )
        for col, ddl in (
            ("tenant", "TEXT NOT NULL DEFAULT 'default'"),
            ("owner_account_id", "TEXT NOT NULL DEFAULT ''"),
            ("capability_name", "TEXT NOT NULL DEFAULT ''"),
            ("task_name", "TEXT NOT NULL DEFAULT ''"),
            ("version_no", "INTEGER NOT NULL DEFAULT 0"),
            ("minor_no", "INTEGER NOT NULL DEFAULT 0"),
            ("status", "TEXT NOT NULL DEFAULT 'success'"),
            ("started_at", "TEXT NOT NULL DEFAULT ''"),
            ("finished_at", "TEXT NOT NULL DEFAULT ''"),
            ("is_trial", "INTEGER NOT NULL DEFAULT 0"),
            ("size_limit_bytes", "INTEGER"),
        ):
            try:
                cur.execute(f"ALTER TABLE task_run_record ADD COLUMN {col} {ddl}")
            except Exception:
                pass
        self._conn.commit()

    def _row_to_task(self, row: sqlite3.Row) -> Task:
        keys = row.keys()
        # 向后兼容：旧数据 capability_id 迁移为 capability_ids 单元素列表
        cap_id = row["capability_id"] if "capability_id" in keys else ""
        cap_ids_raw = row["capability_ids"] if "capability_ids" in keys else "[]"
        try:
            cap_ids = json.loads(cap_ids_raw) if cap_ids_raw else []
        except (json.JSONDecodeError, TypeError):
            cap_ids = []
        if not cap_ids and cap_id:
            cap_ids = [cap_id]
        return Task(
            id=row["id"],
            name=row["name"],
            prompt=row["prompt"] if "prompt" in keys else "",
            refined_prompt=row["refined_prompt"] if "refined_prompt" in keys else "",
            capability_id=cap_id,
            capability_ids=cap_ids,
            project_id=row["project_id"] if "project_id" in keys else "",
            schedule=json.loads(row["schedule"]),
            input=json.loads(row["input"]),
            enabled=bool(row["enabled"]),
            last_run_at=row["last_run_at"],
            next_run_at=row["next_run_at"],
            created_at=row["created_at"],
            tenant=row["tenant"],
            owner_account_id=row["owner_account_id"] if "owner_account_id" in keys else "",
            status=row["status"] if "status" in keys else ("enabled" if bool(row["enabled"]) else "paused"),
            key_requirement=row["key_requirement"] if "key_requirement" in keys else "",
        )

    def get(self, task_id: str) -> Task | None:
        row = _db_exec(self._conn, "SELECT * FROM task WHERE id=?", (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    def list_all(self, tenant: str | None = None, owner_account_id: str | None = None) -> list[Task]:
        if tenant is not None and owner_account_id:
            # 本账号任务 + 未归属旧任务（可见但只读，待可信迁移，不误归管理员）
            rows = _db_exec(self._conn,
                "SELECT * FROM task WHERE tenant=? AND (owner_account_id=? OR owner_account_id='') ORDER BY created_at DESC",
                (tenant, owner_account_id)).fetchall()
        elif tenant is not None:
            rows = _db_exec(self._conn, "SELECT * FROM task WHERE tenant=? ORDER BY created_at DESC", (tenant,)).fetchall()
        else:
            rows = _db_exec(self._conn, "SELECT * FROM task ORDER BY created_at DESC").fetchall()
        return [self._row_to_task(r) for r in rows]

    def define(self, spec: TaskSpec, tenant: str = "default", owner_account_id: str = "") -> Task:
        task_id = str(uuid.uuid4())
        now = now_iso()
        next_run = compute_next_run(spec.schedule)
        # 向后兼容：capability_ids 为空时从 capability_id 取
        cap_ids = spec.capability_ids or ([spec.capability_id] if spec.capability_id else [])
        cap_id = spec.capability_id or (cap_ids[0] if cap_ids else "")
        _db_exec(self._conn, 
            "INSERT INTO task (id, name, capability_id, schedule, input, enabled, last_run_at, next_run_at, created_at, tenant, owner_account_id, status, key_requirement, prompt, refined_prompt, capability_ids, project_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                spec.name.strip(),
                cap_id,
                json.dumps(spec.schedule, ensure_ascii=False),
                json.dumps(spec.input, ensure_ascii=False),
                1 if spec.enabled else 0,
                None,
                next_run,
                now,
                tenant,
                owner_account_id,
                "enabled" if spec.enabled else "paused",
                (spec.key_requirement or "").strip(),
                (spec.prompt or "").strip(),
                (spec.refined_prompt or "").strip(),
                json.dumps(cap_ids, ensure_ascii=False),
                (spec.project_id or "").strip(),
            ),
        )
        self._conn.commit()
        return self.get(task_id)  # type: ignore[return-value]

    def update(self, task_id: str, spec: TaskSpec) -> Task | None:
        task = self.get(task_id)
        if task is None:
            return None
        next_run = compute_next_run(spec.schedule)
        cap_ids = spec.capability_ids or ([spec.capability_id] if spec.capability_id else [])
        cap_id = spec.capability_id or (cap_ids[0] if cap_ids else "")
        # B1：enabled 与 status 单一真源，与 toggle 同口径——
        # 运行中/停止中保持原值（不覆盖运行态，运行中保护不被削弱）；
        # 用户显式停止过的保留 stopped（不降级成 paused，尊重显式操作）；
        # 其余一律按本次 enabled 落 enabled/paused，消除「界面显示停止、实际仍在调度」。
        if task.status in ("running", "stopping"):
            status = task.status
        elif spec.enabled:
            status = "enabled"
        elif task.status == "stopped":
            status = "stopped"
        else:
            status = "paused"
        _db_exec(self._conn, 
            "UPDATE task SET name=?, capability_id=?, schedule=?, input=?, enabled=?, status=?, next_run_at=?, key_requirement=?, prompt=?, refined_prompt=?, capability_ids=?, project_id=? WHERE id=?",
            (
                spec.name.strip(),
                cap_id,
                json.dumps(spec.schedule, ensure_ascii=False),
                json.dumps(spec.input, ensure_ascii=False),
                1 if spec.enabled else 0,
                status,
                next_run,
                (spec.key_requirement or "").strip(),
                (spec.prompt or "").strip(),
                (spec.refined_prompt or "").strip(),
                json.dumps(cap_ids, ensure_ascii=False),
                (spec.project_id or "").strip(),
                task_id,
            ),
        )
        self._conn.commit()
        return self.get(task_id)

    def toggle(self, task_id: str, enabled: bool) -> Task | None:
        task = self.get(task_id)
        if task is None:
            return None
        # 运行中/停止中只改未来调度开关，不覆盖运行态 status（否则可绕过运行中删除保护）
        status = task.status if task.status in ("running", "stopping") else ("enabled" if enabled else "paused")
        _db_exec(self._conn, 
            "UPDATE task SET enabled=?, status=? WHERE id=?", (1 if enabled else 0, status, task_id)
        )
        self._conn.commit()
        return self.get(task_id)

    def stop(self, task_id: str) -> Task | None:
        """停止任务：暂停后续调度。运行中→stopping；已 stopping 保持 stopping（重复停止不绕过）。"""
        task = self.get(task_id)
        if task is None:
            return None
        if task.status == "running":
            status = "stopping"
        elif task.status == "stopping":
            status = "stopping"
        else:
            status = "stopped"
        _db_exec(self._conn, 
            "UPDATE task SET enabled=0, status=? WHERE id=?", (status, task_id)
        )
        self._conn.commit()
        return self.get(task_id)

    def mark_running(self, task_id: str, running: bool) -> Task | None:
        task = self.get(task_id)
        if task is None:
            return None
        if running:
            status = "running"
        elif task.status in ("stopping", "stopped"):
            # 运行结束：停止请求已发起 → 落定 stopped
            status = "stopped"
        else:
            status = "enabled" if task.enabled else "paused"
        _db_exec(self._conn, "UPDATE task SET status=? WHERE id=?", (status, task_id))
        self._conn.commit()
        return self.get(task_id)

    def _has_running_record(self, task_id: str) -> bool:
        row = _db_exec(self._conn,
            "SELECT COUNT(*) AS c FROM task_run_record WHERE task_id=? AND status='running'",
            (task_id,),
        ).fetchone()
        return (row["c"] or 0) > 0

    def delete(self, task_id: str) -> bool:
        """删除任务及其运行历史。与 reserve_run 在同一把锁内互斥，检查+删除原子完成，防删除/预留竞态。"""
        with _DB_LOCK:
            trow = self._conn.execute("SELECT * FROM task WHERE id=?", (task_id,)).fetchone()
            if trow is None:
                return False
            task = self._row_to_task(trow)
            if task.status in ("running", "stopping"):
                return False
            busy = self._conn.execute(
                "SELECT COUNT(*) AS c FROM task_run_record WHERE task_id=? AND status='running'",
                (task_id,),
            ).fetchone()
            if (busy["c"] or 0) > 0:
                return False
            self._conn.execute("DELETE FROM task_run_record WHERE task_id=?", (task_id,))
            self._conn.execute("DELETE FROM task WHERE id=?", (task_id,))
            self._conn.commit()
        return True

    def force_release(self, task_id: str) -> tuple[Task | None, str]:
        """Only recover a stopped execution's stale stopping state; never erase active records."""
        with _DB_LOCK:
            task = self.get(task_id)
            if task is None:
                return None, "not_found"
            if task.status == "running":
                return None, "task_running"
            if task.status != "stopping":
                return None, "not_stuck"
            if self._has_running_record(task_id):
                return None, "execution_active"
            self._conn.execute("UPDATE task SET enabled=0,status='stopped' WHERE id=?", (task_id,))
            self._conn.commit()
        return self.get(task_id), ""


    def reserve_run(
        self, task_id: str, capability_id: str, tenant: str, owner: str, payload: dict, is_trial: bool,
        count_limit, size_limit_bytes, task_name: str = "",
    ) -> TaskRunRecord | None:
        """原子预留一条 running 记录（含配额校验），避免并发突破数量/容量上限、同任务重复执行、删除竞态。

        ⛔ **兼容入口，签名与返回语义一字不改** —— `service_providers/background_tasks.py`
        依赖 `None` 表示「配额/互斥/任务已删」。需要区分拒因的调用方用 `reserve_run_with_reason`。
        """
        rec, _reason = self.reserve_run_with_reason(
            task_id, capability_id, tenant, owner, payload, is_trial,
            count_limit, size_limit_bytes, task_name=task_name)
        return rec

    def reserve_run_with_reason(
        self, task_id: str, capability_id: str, tenant: str, owner: str, payload: dict, is_trial: bool,
        count_limit, size_limit_bytes, task_name: str = "",
    ) -> tuple[TaskRunRecord | None, str]:
        """同 `reserve_run`，但返回 `(记录, 拒因)`，拒因为空串即成功。

        拒因四种，互斥且在此一次判定，调用方按原因给不同提示，不再混成一句：
        `task_deleted` 任务已删除／`task_running` 同任务正在运行／
        `count_limit` 运行记录数量达上限／`size_limit` 运行记录容量达上限。
        ⚠️ 「任务已删除」⛔ 不得提示成「正在运行」。
        """
        with _DB_LOCK:
            if task_id:
                # 任务存在校验（删除后不再预留，防孤儿记录）
                trow = self._conn.execute("SELECT id FROM task WHERE id=?", (task_id,)).fetchone()
                if trow is None:
                    return None, "task_deleted"
                busy = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM task_run_record WHERE task_id=? AND status='running'",
                    (task_id,),
                ).fetchone()
                if (busy["c"] or 0) > 0:
                    return None, "task_running"
            row = self._conn.execute(
                "SELECT COUNT(*) AS c, COALESCE(SUM(LENGTH(CAST(input AS BLOB)) + LENGTH(CAST(output AS BLOB))),0) AS s "
                "FROM task_run_record WHERE tenant=? AND owner_account_id=?",
                (tenant, owner),
            ).fetchone()
            count = int(row["c"] or 0)
            size = int(row["s"] or 0)
            if count_limit is not None and count >= int(count_limit):
                return None, "count_limit"
            placeholder = json.dumps({"answer": "", "values": {}, "outputs": [], "capability_name": ""}, ensure_ascii=False)
            input_bytes = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            reserved_bytes = input_bytes + len(placeholder.encode("utf-8"))
            if size_limit_bytes is not None and size + reserved_bytes > int(size_limit_bytes):
                return None, "size_limit"
            rec_id = str(uuid.uuid4())
            started = now_iso()
            _db_exec(self._conn,
                "INSERT INTO task_run_record (id, task_id, capability_id, input, output, created_at, tenant, "
                "owner_account_id, capability_name, task_name, version_no, minor_no, status, started_at, finished_at, is_trial, size_limit_bytes) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, 0, 0, 'running', ?, '', ?, ?)",
                (rec_id, task_id, capability_id, json.dumps(payload, ensure_ascii=False),
                 placeholder, started, tenant, owner, task_name, started, 1 if is_trial else 0,
                 int(size_limit_bytes) if size_limit_bytes is not None else None),
            )
            self._conn.commit()
        return TaskRunRecord(
            id=rec_id, task_id=task_id, capability_id=capability_id, input=payload,
            output={"answer": "", "values": {}, "outputs": [], "capability_name": ""},
            created_at=started, tenant=tenant, owner_account_id=owner, capability_name="", task_name=task_name,
            version_no=0, minor_no=0, status="running", started_at=started, finished_at="", is_trial=is_trial,
        ), ""

    def finish_run(self, record_id: str, output: dict, status: str, capability_name: str = "", task_name: str = "", version_no: int = 0, minor_no: int = 0, finished_at: str = "") -> TaskRunRecord | None:
        """运行结束后回写同一条预留记录；写回后若该账号容量超限，标记 over_quota（保留成果，如实显示，不静默丢）。"""
        with _DB_LOCK:
            row = self._conn.execute("SELECT * FROM task_run_record WHERE id=?", (record_id,)).fetchone()
            if row is None:
                return None
            output_json = json.dumps(output, ensure_ascii=False)
            self._conn.execute(
                "UPDATE task_run_record SET output=?, status=?, capability_name=?, task_name=?, version_no=?, minor_no=?, finished_at=? WHERE id=?",
                (output_json, status, capability_name, task_name, version_no, minor_no, finished_at, record_id),
            )
            limit = row["size_limit_bytes"] if "size_limit_bytes" in row.keys() else None
            final_status = status
            if limit is not None and status in ("success", "incomplete"):
                total = self._conn.execute(
                    "SELECT COALESCE(SUM(LENGTH(CAST(input AS BLOB)) + LENGTH(CAST(output AS BLOB))),0) AS s "
                    "FROM task_run_record WHERE tenant=? AND owner_account_id=?",
                    (row["tenant"], row["owner_account_id"]),
                ).fetchone()
                if int(total["s"] or 0) > int(limit):
                    final_status = "over_quota"
                    self._conn.execute("UPDATE task_run_record SET status='over_quota' WHERE id=?", (record_id,))
            self._conn.commit()
        return self._row_to_run(self._conn.execute("SELECT * FROM task_run_record WHERE id=?", (record_id,)).fetchone())

    def mark_run(self, task_id: str) -> Task | None:
        """运行后：更新 last_run_at + 重算 next_run_at；一次性任务执行完即终结调度（不再重复）。"""
        task = self.get(task_id)
        if task is None:
            return None
        now = now_iso()
        if task.schedule.get("type") == "once":
            _db_exec(self._conn,
                "UPDATE task SET last_run_at=?, next_run_at=NULL, enabled=0, status='stopped' WHERE id=?",
                (now, task_id),
            )
        else:
            next_run = compute_next_run(task.schedule)
            _db_exec(self._conn,
                "UPDATE task SET last_run_at=?, next_run_at=? WHERE id=?",
                (now, next_run, task_id),
            )
        self._conn.commit()
        return self.get(task_id)

    def record_run(
        self, task_id: str, capability_id: str, payload: dict, output: dict, tenant: str = "default",
        owner_account_id: str = "", capability_name: str = "", task_name: str = "", version_no: int = 0, minor_no: int = 0,
        status: str = "success", started_at: str = "", finished_at: str = "", is_trial: bool = False,
    ) -> TaskRunRecord:
        rec = TaskRunRecord(
            id=str(uuid.uuid4()),
            task_id=task_id,
            capability_id=capability_id,
            input=payload,
            output=output,
            created_at=now_iso(),
            tenant=tenant,
            owner_account_id=owner_account_id,
            capability_name=capability_name,
            task_name=task_name,
            version_no=version_no,
            minor_no=minor_no,
            status=status,
            started_at=started_at,
            finished_at=finished_at,
            is_trial=is_trial,
        )
        _db_exec(self._conn, 
            "INSERT INTO task_run_record (id, task_id, capability_id, input, output, created_at, tenant, "
            "owner_account_id, capability_name, task_name, version_no, minor_no, status, started_at, finished_at, is_trial) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rec.id,
                rec.task_id,
                rec.capability_id,
                json.dumps(payload, ensure_ascii=False),
                json.dumps(output, ensure_ascii=False),
                rec.created_at,
                tenant,
                owner_account_id,
                capability_name,
                task_name,
                version_no,
                minor_no,
                status,
                started_at,
                finished_at,
                1 if is_trial else 0,
            ),
        )
        self._conn.commit()
        return rec

    def _row_to_run(self, r: sqlite3.Row) -> TaskRunRecord:
        keys = r.keys()
        return TaskRunRecord(
            id=r["id"],
            task_id=r["task_id"],
            capability_id=r["capability_id"],
            input=json.loads(r["input"]),
            output=json.loads(r["output"]),
            created_at=r["created_at"],
            tenant=r["tenant"],
            owner_account_id=r["owner_account_id"] if "owner_account_id" in keys else "",
            capability_name=r["capability_name"] if "capability_name" in keys else "",
            task_name=r["task_name"] if "task_name" in keys else "",
            version_no=r["version_no"] if "version_no" in keys else 0,
            minor_no=r["minor_no"] if "minor_no" in keys else 0,
            status=r["status"] if "status" in keys else "success",
            started_at=r["started_at"] if "started_at" in keys else "",
            finished_at=r["finished_at"] if "finished_at" in keys else "",
            is_trial=bool(r["is_trial"]) if "is_trial" in keys else False,
        )

    def runs(self, task_id: str) -> list[TaskRunRecord]:
        rows = _db_exec(self._conn, 
            "SELECT * FROM task_run_record WHERE task_id=? ORDER BY created_at DESC",
            (task_id,),
        ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def runs_all(self, tenant: str | None = None, owner_account_id: str | None = None) -> list[TaskRunRecord]:
        """全部运行记录（运行记录清单）：按租户/账号隔离，倒序。"""
        if tenant is not None and owner_account_id:
            rows = _db_exec(self._conn,
                "SELECT * FROM task_run_record WHERE tenant=? AND owner_account_id=? ORDER BY created_at DESC",
                (tenant, owner_account_id)).fetchall()
        elif tenant is not None:
            rows = _db_exec(self._conn,
                "SELECT * FROM task_run_record WHERE tenant=? ORDER BY created_at DESC", (tenant,)).fetchall()
        else:
            rows = _db_exec(self._conn, "SELECT * FROM task_run_record ORDER BY created_at DESC").fetchall()
        return [self._row_to_run(r) for r in rows]

