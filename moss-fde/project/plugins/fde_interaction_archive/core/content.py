"""Immutable, source-owned pages of anonymized conversation and memory content."""

import hashlib
import hmac
import re
import unicodedata
from collections import deque

from . import batches, stations
from .projection import ArchiveError, check, enum, get_record, integer, ref, review_text

PAGE_CHARS = 16384
ANONYMOUS_REF = re.compile(r"(?<![a-zA-Z0-9_])(?:ia_|bot_|prj_|case_|rel_)[0-9a-f]{32}(?![a-zA-Z0-9_])")
KEY = "tenant=:t AND ref=:ref AND version=:v"


class RecheckPages(ArchiveError):
    """The unpublishable final fragment was discarded. Earlier pieces may now be corrected."""


def inspect_text(text):
    for off in range(0, len(text), 512):
        review_text(text[max(0, off - 160) : off + 512], 672, checked=True, allow_empty=True)


def header(c, args):
    return c.row("SELECT * FROM content_versions WHERE " + KEY, **args)


def disposition(c, record):
    if record["state"] != "live":
        return record["state"] if record["state"] in {"withdrawn", "purged"} else "unavailable"
    latest = get_record(c, record["ref"])
    return "superseded" if latest["version"] != record["version"] else None


def receipt(c, p):
    sr, version = p["source_ref"], p["version"]
    r = get_record(c, sr, version)
    result = {k: p[k] for k in ("source_ref", "version", "index", "total", "digest")}
    reason = disposition(c, r)
    if reason:
        return {**result, "availability": reason, "disposition": reason, "complete": False}
    info = header(c, {"ref": sr, "v": version})
    return {**result, "availability": p["availability"], "complete": bool(info and info["ready"] == 1)}


def checked_material(c, args, digest, availability):
    # An identifier split between two transport pages must still be recognized. Keep the
    # original bytes for the digest and a bounded overlapping window for secondary checks.
    h = hashlib.sha256()
    tail = ""
    present = False
    for row in c.sql("SELECT text FROM content_fragments WHERE " + KEY + " ORDER BY idx", **args):
        text = row["text"]
        present = present or bool(text.strip())
        h.update(text.encode())
        # Delay the trailing window so that approved anonymous refs may cross a page boundary.
        window = ANONYMOUS_REF.sub("〔来源〕", tail + text)
        if len(window) > 512:
            cut = len(window) - 192
            inspect_text(window[:cut])
            tail = window[max(0, cut - 128) :]
        else:
            tail = window
    inspect_text(tail)
    check(hmac.compare_digest(h.hexdigest(), digest), "content_digest_mismatch", 409)
    check(availability != "available" or present, "content_missing")


def publish_identifiers(c, args):
    # Replacements have the same width as their source tokens, so existing page
    # cuts remain valid. Keep the longest possible unfinished identifier plus a
    # neighboring character while scanning, including across several short pages.
    pending = deque()
    buffer = rendered = previous = ""
    digest = hashlib.sha256()
    changed = False

    def flush(final=False):
        nonlocal buffer, rendered, previous, changed
        end = len(buffer) if final else max(0,len(buffer)-42)
        if end:
            material = previous + buffer
            base = len(previous)
            chunks = []
            start = base
            for token in stations.TOKEN.finditer(material,base):
                if token.start() >= base+end: break
                if token.end() > base+end:
                    end=token.start()-base
                    break
                value=token.group()
                kind="U" if value.startswith("U-") else value.partition("_")[0]
                chunks.extend((material[start:token.start()],stations.public_id(c,kind,value,create=True)))
                start=token.end()
            chunks.append(material[start:base+end])
            rendered += "".join(chunks)
            if end: previous,buffer=buffer[end-1],buffer[end:]
        while pending and len(rendered)>=len(pending[0][1]):
            idx, wire = pending.popleft()
            page,rendered=rendered[:len(wire)],rendered[len(wire):]
            digest.update(page.encode())
            if page!=wire:
                changed=True
                c.sql("INSERT INTO content_wire_hashes VALUES(:t,:ref,:v,:idx,:hash)",
                      **args,idx=idx,hash=hashlib.sha256(wire.encode()).hexdigest())
                c.sql("UPDATE content_fragments SET text=:page WHERE "+KEY+" AND idx=:idx",**args,idx=idx,page=page)

    after=-1
    while rows:=c.sql("SELECT idx,text FROM content_fragments WHERE "+KEY+
                      " AND idx>:after ORDER BY idx LIMIT 32",**args,after=after).fetchall():
        for row in rows:
            after=row["idx"]
            if not row["text"]: continue
            pending.append((after,row["text"]))
            buffer+=row["text"]
            flush()
    flush(final=True)
    if changed:
        c.sql("INSERT INTO content_display_digests VALUES(:t,:ref,:v,:digest)",**args,digest=digest.hexdigest())


def put(c, p):
    expected = {"request_id", "source_ref", "version", "index", "total", "digest", "text", "availability"}
    check(set(p) == expected, "invalid_content")
    r = get_record(c, p["source_ref"], integer(p["version"], 1))
    check(r["site"] == c.principal, "not_found", 404)
    total = integer(p["total"], 1, 2147483647)
    index = integer(p["index"], 0, total - 1)
    digest = p["digest"]
    check(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest), "invalid_content_digest")
    availability = enum(p["availability"], {"available", "partial", "unavailable"})
    text = p["text"]
    check(isinstance(text, str) and len(text) <= PAGE_CHARS, "invalid_content")
    check(
        not any(unicodedata.category(ch) in {"Cc", "Cf", "Cs"} and ch not in "\n\t\r" for ch in text),
        "invalid_content",
    )
    args = {"ref": r["ref"], "v": r["version"]}
    if disposition(c, r):
        return receipt(c, p)
    # A page can start or end in the middle of an approved anonymous reference. Check its edges
    # again with adjacent originals before publication, without storing recognizable identifiers.
    candidate = ANONYMOUS_REF.sub("〔来源〕", text)
    if index > 0:
        candidate = re.sub(r"^[a-f0-9]{1,32}(?![0-9a-f])", "", candidate)
    if index + 1 < total:
        candidate = re.sub(r"(?:ia_|bot_|prj_|case_|rel_)[a-f0-9]{0,31}$", "", candidate)
    inspect_text(candidate)
    info = header(c, args)
    if info:
        check(
            (info["total"], info["digest"], info["availability"]) == (total, digest, availability),
            "content_version_conflict",
            409,
        )
    else:
        c.sql(
            "INSERT INTO content_versions VALUES(:t,:ref,:v,:digest,:total,:availability,0)",
            **args,
            digest=digest,
            total=total,
            availability=availability
        )
    original = c.row("SELECT text FROM content_fragments WHERE " + KEY + " AND idx=:idx", **args, idx=index)
    if original and original["text"] != text and info["ready"] == -1:
        c.sql(
            "UPDATE content_fragments SET text=:text WHERE " + KEY + " AND idx=:idx",
            **args,
            idx=index,
            text=text
        )
    elif original:
        wire=c.row("SELECT digest FROM content_wire_hashes WHERE "+KEY+" AND idx=:idx",**args,idx=index)
        same=(wire["digest"]==hashlib.sha256(text.encode()).hexdigest()) if wire else original["text"]==text
        check(same,"content_page_conflict",409)
    else:
        c.sql("INSERT INTO content_fragments VALUES(:t,:ref,:v,:idx,:text)", **args, idx=index, text=text)
        received = c.row("SELECT COUNT(*) AS n FROM content_fragments WHERE " + KEY, **args)["n"]
        if received == total:
            try:
                checked_material(c, args, digest, availability)
            except ArchiveError as error:
                c.sql("DELETE FROM content_fragments WHERE " + KEY + " AND idx=:idx", **args, idx=index)
                c.sql("UPDATE content_versions SET ready=-1 WHERE " + KEY, **args)
                raise RecheckPages(error.status_code, error.code) from None
            if c.station is not None:
                publish_identifiers(c,args)
            c.sql("UPDATE content_versions SET ready=1 WHERE " + KEY, **args)
    return receipt(c, p)


def page_event(c, event, sr, version, index, batch, generation):
    r = c.row(
        """SELECT * FROM receipts WHERE tenant=:t AND event=:event AND reader=:reader AND tool=:tool
              AND conversation=:conv AND ref=:ref AND version=:v AND page_index=:idx
              AND batch IS :batch AND generation IS :gen""",
        event=event,
        reader=c.reader,
        tool=c.tool,
        conv=c.conversation,
        ref=sr,
        v=version,
        idx=index,
        batch=batch,
        gen=generation,
    )
    if r:
        return batches.receipt_view(r)
    if event == "content_received":
        check(get_record(c, sr, version)["state"] == "live", "source_unavailable", 410)
        info = header(c, {"ref": sr, "v": version})
        check(info is not None and info["ready"] == 1, "content_no_longer_available", 410)
    return batches.receipt(c, event, batch, sr, version, generation, page_index=index)


def ack(c, p):
    check(set(p) <= {"receipt_id", "request_id"}, "invalid_request")
    offered = c.need(
        """SELECT * FROM receipts WHERE tenant=:t AND id=:id AND event='content_served'
                    AND reader=:reader AND tool=:tool AND conversation=:conv""",
        id=ref(p.get("receipt_id"), "rc"),
        reader=c.reader,
        tool=c.tool,
        conv=c.conversation,
    )
    return page_event(
        c,
        "content_received",
        offered["ref"],
        offered["version"],
        offered["page_index"],
        offered["batch"],
        offered["generation"],
    )


def read(c, p):
    check(set(p) <= {"source_ref", "version", "index", "request_id", "batch_id"}, "invalid_content")
    index = integer(p.get("index", 0), 0, 2147483646)
    r = get_record(c, p.get("source_ref"), p.get("version"))
    args = {"ref": r["ref"], "v": r["version"]}
    batch = p.get("batch_id")
    generation = None
    if batch is not None:
        generation = c.need(
            """SELECT b.generation FROM batches b JOIN batch_items i ON i.tenant=b.tenant
             AND i.batch=b.id WHERE b.tenant=:t AND b.id=:batch AND i.ref=:ref AND i.version=:v""",
            batch=ref(batch, "ba"),
            **args
        )["generation"]
    result = {"source_ref": r["ref"], "version": r["version"], "index": index}
    info = header(c, args) if r["state"] == "live" else None
    if info and info["ready"] == 1:
        check(index < info["total"], "content_page_not_found", 404)
        page = c.need(
            "SELECT text FROM content_fragments WHERE " + KEY + " AND idx=:idx", **args, idx=index
        )
        if info["availability"] in {"available", "partial"} and page["text"]:
            served = page_event(c, "content_served", r["ref"], r["version"], index, batch, generation)
            result["read_receipt_id"] = served["receipt_id"]
        presented=c.row("SELECT digest FROM content_display_digests WHERE "+KEY,**args)
        return {
            **result,
            "text": page["text"],
            "availability": info["availability"],
            "digest": presented["digest"] if presented else info["digest"],
            "total": info["total"],
            "has_more": index + 1 < info["total"],
        }
    state = disposition(c, r) or "pending"
    return {**result, "text": "", "availability": state, "digest": None, "total": 0, "has_more": False}
