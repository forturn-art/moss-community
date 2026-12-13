"""Synchronous, bounded JSONL bridge to the installed official DSH Agent loop.

Host callbacks own trusted identity, model selection, permissions and accounting.
Cancellation is propagated through the shared cancel_event; callbacks MUST respect
it (and model remaining_s). Python cannot forcibly kill a callback thread.
"""
from __future__ import annotations

import json
import contextvars
import os
from pathlib import Path
import queue
import selectors
import shutil
import subprocess
import threading
import time
import uuid

FRAME_LIMIT = 4 * 1024 * 1024
MAX_FRAMES = 512
ENGINE = "dsh-agent-loop@0.1.2-alpha.1"
ROOT = Path(__file__).resolve().parents[3]
# Both apps/server/app and plugins/_runtime/native-agent sit three levels below root.
CLIENT = ROOT / "plugins/_runtime/native-agent/server.mjs"


def native_agent_available():
    """Local package/version/Node capability check only; no models or long process."""
    node = shutil.which("node")
    if not node or not CLIENT.is_file():
        return False
    code = """const {createRequire}=require('node:module');const r=createRequire(process.argv[1]);for(const n of ['cordis','dsh-agent','dsh-agent-loop','dsh-session','dsh-system-prompt','dsh-tools','dsh-llm']){r.resolve('@deepseek-ai/'+n)}const fs=require('node:fs'),path=require('node:path');for(const n of ['dsh-agent','dsh-agent-loop']){const p=JSON.parse(fs.readFileSync(path.join(path.dirname(r.resolve('@deepseek-ai/'+n)),'../package.json')));if(p.version!=='0.1.2-alpha.1')process.exit(1)}if(!Promise.withResolvers)process.exit(1);"""
    try:
        return subprocess.run([node, "-e", code, str(ROOT / "sandbox/dsh-home/profiles/headless/package.json")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def run_native_agent(*, messages, tools, execute, model_call, timeout_s=120,
                     max_rounds=24, on_event=None, cancel_event=None):
    """Run native loop; callbacks are sync model_call(body, remaining_s), execute(name,args).

    tools is a caller-preauthorized OpenAI function list, never a discovery source.
    No model/identity/credential values are sent to the Node worker.
    """
    def failure(status, error):
        return {"ok": False, "output": "", "status": status, "error": error, "engine": ENGINE}
    if not isinstance(timeout_s, (int, float)) or not 0 < timeout_s <= 3600 or not isinstance(max_rounds, int) or not 1 <= max_rounds <= 128:
        return failure("failed", "INVALID_LIMITS")
    if not isinstance(messages, list) or not isinstance(tools, list) or len(messages) > 4096 or len(tools) > 128:
        return failure("failed", "INVALID_INPUT")
    try:
        names = [t["function"]["name"] for t in tools if t["type"] == "function"]
        if len(names) != len(tools) or len(set(names)) != len(names) or any(not isinstance(n, str) or not n or n in {"run_code", "shell", "exec", "write_file", "spawn_agent"} for n in names):
            return failure("failed", "INVALID_TOOLS")
        init = {"type": "init", "messages": messages, "tools": tools, "timeout_ms": int(timeout_s * 1000), "max_rounds": max_rounds, "run_id": str(uuid.uuid4())}
        encoded = json.dumps(init, ensure_ascii=False, allow_nan=False).encode() + b"\n"
        if len(encoded) > FRAME_LIMIT:
            return failure("failed", "FRAME_TOO_LARGE")
    except (KeyError, TypeError, ValueError):
        return failure("failed", "INVALID_INPUT")
    event = cancel_event if cancel_event is not None else threading.Event()
    if event.is_set():
        return failure("cancelled", "CANCELLED")
    deadline = time.monotonic() + timeout_s
    node = shutil.which("node")
    if not node:
        return failure("unavailable", "NODE_UNAVAILABLE")
    # Remove inherited provider secrets; Python alone owns model credentials.
    env = {k: v for k, v in os.environ.items() if not any(x in k.upper() for x in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL"))}
    proc = None
    pending = set()
    replies = queue.Queue()
    reader = selectors.DefaultSelector()
    try:
        proc = subprocess.Popen([node, str(CLIENT), str(ROOT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, bufsize=0)
        reader.register(proc.stdout, selectors.EVENT_READ)
        proc.stdin.write(encoded)
        buffer = b""
        count = 0
        cancelled_at = None
        stopped_status = None
        def write(frame):
            raw = json.dumps(frame, ensure_ascii=False, allow_nan=False).encode() + b"\n"
            if len(raw) > FRAME_LIMIT:
                raise ValueError("FRAME_TOO_LARGE")
            proc.stdin.write(raw)
        def callback(frame):
            try:
                value = model_call(frame["body"], max(0, deadline-time.monotonic())) if frame["kind"] == "model" else execute(frame["name"], frame["args"])
                replies.put({"type": "rpc_result", "id": frame["id"], "ok": True, "value": value})
            except Exception:
                replies.put({"type": "rpc_result", "id": frame["id"], "ok": False})
        while True:
            now = time.monotonic()
            if cancelled_at is None and (event.is_set() or now >= deadline):
                stopped_status = "cancelled" if event.is_set() else "timeout"
                event.set()
                cancelled_at = now
                write({"type": "cancel"})
            if cancelled_at is not None and now - cancelled_at > 1.5:
                return failure(stopped_status, stopped_status.upper())
            while not replies.empty():
                frame = replies.get_nowait()
                if frame["id"] in pending and cancelled_at is None:
                    pending.remove(frame["id"])
                    write(frame)
            if not reader.select(0.025):
                if proc.poll() is not None:
                    return failure(stopped_status or "failed", (stopped_status or "CHILD_EXITED").upper())
                continue
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                return failure(stopped_status or "failed", (stopped_status or "CHILD_EXITED").upper())
            buffer += chunk
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                count += 1
                if len(raw) > FRAME_LIMIT or count > MAX_FRAMES:
                    return failure("failed", "PROTOCOL_LIMIT")
                frame = json.loads(raw)
                kind = frame.get("type")
                if kind == "result":
                    result = frame["result"]
                    if stopped_status:
                        result.update(ok=False, status=stopped_status, error=stopped_status.upper())
                    return result
                if kind == "event":
                    if on_event:
                        on_event(frame["event"])
                elif kind == "rpc_cancel":
                    pending.discard(frame["id"])
                    event.set()
                elif kind == "rpc":
                    if frame["id"] in pending or len(pending) >= 1 or frame.get("kind") not in {"model", "tool"}:
                        return failure("failed", "INVALID_RPC")
                    if frame["kind"] == "tool" and frame.get("name") not in names:
                        return failure("failed", "TOOL_NOT_ALLOWED")
                    if cancelled_at is None:
                        pending.add(frame["id"])
                        threading.Thread(target=contextvars.copy_context().run, args=(callback, frame), daemon=True).start()
                else:
                    return failure("failed", "INVALID_FRAME")
            if len(buffer) > FRAME_LIMIT:
                return failure("failed", "FRAME_TOO_LARGE")
    except (OSError, ValueError, TypeError, KeyError):
        return failure("failed", "NATIVE_PROTOCOL_FAILED")
    finally:
        if pending:
            event.set()
        reader.close()
        if proc:
            try:
                proc.stdin.close()
                proc.wait(timeout=0.5)
            except (OSError, subprocess.TimeoutExpired):
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=0.5)
            if proc.stdout:
                proc.stdout.close()
