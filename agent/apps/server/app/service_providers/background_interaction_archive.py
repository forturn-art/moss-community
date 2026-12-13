"""Private observation of the existing background admission and settlement."""
from contextlib import closing, contextmanager, nullcontext
import hashlib
import json
import logging
import re
import sqlite3
from pathlib import Path

from ..background_task_store import EXTERNAL_KEY
from ..interaction_archive import ArchiveBinding, archive_scope, current_archive


_AUTHORITY_FIELD = re.compile(
    r"grant|handle|token|credential|password|secret|webhook|(?:^|_)lease_?id$|"
    r"authorization|cookie|api_?key|private_?key|signing_?key", re.I)
_USAGE_FIELD = re.compile(r"^(?:tokens|token_?(?:count|usage)|[a-z_]+tokens(?:_?details)?)$", re.I)
_OPAQUE_VALUE = re.compile(r"[a-f0-9]{64}|[a-f0-9]{32}", re.I)


def private_value(value, secrets=()):
    if isinstance(value, dict):
        return {key: private_value(item, secrets) for key, item in value.items()
                if not _AUTHORITY_FIELD.search(str(key)) or
                (_USAGE_FIELD.fullmatch(str(key)) and isinstance(item,(int,float,dict)))}
    if isinstance(value, (list, tuple)):
        return [private_value(item, secrets) for item in value]
    if isinstance(value, str) and secrets:
        return _OPAQUE_VALUE.sub(lambda match: "[redacted]" if
            hashlib.sha256(match[0].encode()).digest() in secrets else match[0], value)
    return value


class BackgroundArchiveBinding(ArchiveBinding):
    def __init__(self, archive, receipt, principal, secrets=(), *, capture=True):
        super().__init__(archive, receipt, principal.tenant_id, principal.account_id)
        self.secrets = secrets
        self.capture = capture

    def summary(self):
        return self.archive.summary(self.receipt_id, tenant=self.identity[0], account_id=self.identity[1])

    def bind(self, **links):
        try:
            super().bind(**links)
        except ValueError:
            if self.summary()["status"] != "purged":
                raise

    def event(self, kind, data, event_id=None):
        if not self.capture:
            return
        try:
            return super().event(kind, private_value(data, self.secrets), event_id)
        except sqlite3.IntegrityError:
            if self.summary()["status"] != "purged":
                raise

    def execution_result(self, run_id, result):
        try:
            self.event("background_execution_result", {"run_id":run_id,"result":result})
        except (sqlite3.Error,OSError,ValueError):
            # The plugin already returned. Observation cannot turn its real write into a failure.
            logging.getLogger(__name__).warning("Background result stage unavailable for receipt %s",self.receipt_id)

    def settle(self, status, output):
        if not self.capture:
            return
        if status == "cleanup_pending":
            # The monitor may check this state repeatedly while writes are outstanding.
            self.event("background_settlement", {"primary_status": status}, "cleanup_pending")
            return
        if self.summary()["status"] != "open":
            return
        error = output.get("error")
        archived = {"success":"completed", "incomplete":"partial", "over_quota":"partial", "stopped":"cancelled",
                    "unknown":"delivery_unknown", "interrupted":"delivery_unknown",
                    "denied":"refused"}.get(status, "failed")
        if error in ("request_timeout", "background_continuation_timeout"):
            archived = "timeout"
        elif error == "request_cancelled":
            archived = "cancelled"
        elif error == "background_interrupted" or status == "success" and output.get("session_write") == "unknown":
            archived = "delivery_unknown"
        try:
            self.archive.finish(self.receipt_id, status=archived, output={
                "primary_status":status, "result":private_value(output, self.secrets)})
        except ValueError:
            if self.summary()["status"] != "purged":
                raise

    def late_report(self, primary_status, reported_status, output):
        data = {"primary_status":primary_status, "reported_status":reported_status,
                "result":private_value(output, self.secrets)}
        digest = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.event("background_late_report", data, "late-"+digest)

    def restore(self, path, record_id):
        """Repair an observed run from its original scoped receipt, without dispatching work."""
        if self.summary()["status"] != "open":
            return
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as db:
            row=db.execute("""SELECT status,output,json_extract(input,'$.background.grant_id'),
                json_extract(input,?),json_extract(input,?) FROM task_run_record
                WHERE id=? AND tenant=? AND owner_account_id=?""",
                ("$."+EXTERNAL_KEY+".handle_hash","$."+EXTERNAL_KEY+".occurrences",record_id,*self.identity)).fetchone()
        if not row or row[0] in ("running","cleanup_pending"):
            return
        status, raw, grant, handle_hash, occurrences = row
        ids = ([grant] if grant else []) + [member[0] for member in json.loads(occurrences or "[]")]
        hashes = {hashlib.sha256(value.encode()).digest() for value in ids}
        if handle_hash:
            hashes.add(bytes.fromhex(handle_hash))
        self.secrets = frozenset(self.secrets) | hashes
        output=json.loads(raw)
        if status == "interrupted" and isinstance(output.get("recovery"),dict):
            recovery=output["recovery"]
            output["recovery"]={k:recovery[k] for k in ("verified_at","commit_outcome","result") if k in recovery}
        self.settle(status,output)


def begin(archive, principal, source, value, links, *, request_id=None, conversation=None, secrets=()):
    if archive is None:
        return None
    owner = dict(tenant=principal.tenant_id, account_id=principal.account_id)
    parent = current_archive()
    parent_row = None
    if parent and parent.identity == (principal.tenant_id, principal.account_id) and parent.archive.path == archive.path:
        links = dict(links, parent_receipt_id=parent.receipt_id)
        parent_row = archive.summary(parent.receipt_id, **owner)
        if parent_row:
            conversation = conversation or parent_row["links"].get("conversation_id")
    receipt = archive.admit(**owner, source=source, request_id=request_id,
                            links=dict(links, scenario=source, conversation_id=conversation))
    if parent_row and parent_row["status"] == "purged":
        return BackgroundArchiveBinding(archive,receipt,principal,capture=False)
    if conversation:
        try:
            archive.bind_sources(receipt, [conversation])
        except ValueError as error:
            if str(error) != "archive_source_unavailable":
                raise
            # A source deleted between dispatch and admission cannot retain new copies.
            return BackgroundArchiveBinding(archive,receipt,principal,capture=False)
    # Suppress echoed authenticators even inside text without retaining usable authority.
    hashes = frozenset(hashlib.sha256(secret.encode()).digest() for secret in secrets)
    try:
        archive.record_input(receipt, private_value(value, hashes))
    except ValueError:
        if archive.summary(receipt, **owner)["status"] != "purged":
            raise
        return BackgroundArchiveBinding(archive,receipt,principal,capture=False)
    return BackgroundArchiveBinding(archive, receipt, principal, hashes)


def primary_binding(archive, principal, source, record_id):
    if archive is None:
        return None
    items = archive.page(tenant=principal.tenant_id, account_id=principal.account_id,
                         source=source, job_id=record_id, limit=1)["items"]
    return BackgroundArchiveBinding(archive, items[0]["receipt_id"], principal) if items else None


@contextmanager
def running(binding):
    with archive_scope(binding), (binding.executing() if binding else nullcontext()):
        yield
