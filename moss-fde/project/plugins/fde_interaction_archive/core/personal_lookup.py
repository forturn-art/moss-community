"""One-person, one-time registered-name lookup; only its non-name audit survives a restart."""

import threading
import time
import unicodedata

from .projection import anonymous, check, integer, key, ref

LIFETIME_SECONDS = 180


class Replies:
    def __init__(self):
        self.lock = threading.RLock()
        self.data = {}

    def clear(self, key):
        with self.lock:
            item = self.data.pop(key, None)
            if item:
                item[1].cancel()

    def clear_all(self):
        with self.lock:
            for key in tuple(self.data):
                self.clear(key)

    def has(self, key):
        with self.lock:
            return key in self.data

    def offer(self, key, value, remaining):
        with self.lock:
            if key in self.data:
                check(self.data[key][0] == value, "lookup_answer_conflict", 409)
                return
            timer = threading.Timer(max(0, remaining), self.clear, args=(key,))
            timer.daemon = True
            self.data[key] = (value, timer)
            timer.start()

    def take(self, key):
        with self.lock:
            if key not in self.data:
                return False, None
            value = self.data[key][0]
            self.clear(key)
            return True, value


def request(c, p):
    check(set(p) <= {"anonymous_id", "request_id"}, "invalid_request")
    alias = anonymous(p.get("anonymous_id"))
    check(alias is not None, "invalid_anonymous_id")
    source = c.need(
        """SELECT site FROM records WHERE tenant=:t AND state='live' AND
                     json_extract(body,'$.anonymous_id')=:alias ORDER BY seq DESC LIMIT 1""",
        alias=alias,
    )
    old = c.row(
        """SELECT ticket,expires FROM personal_lookups WHERE tenant=:t AND site=:site AND viewer=:viewer
                 AND alias=:alias AND outcome='pending' AND expires>:now ORDER BY requested DESC LIMIT 1""",
        site=source["site"],
        viewer=c.principal,
        alias=alias,
        now=c.now,
    )
    if old:
        return {"ticket_id": old["ticket"], "status": "pending", "expires_at": old["expires"]}
    ticket = key("it")
    expires = c.now + LIFETIME_SECONDS
    c.sql(
        """INSERT INTO personal_lookups(tenant,ticket,site,viewer,alias,requested,expires)
             VALUES(:t,:ticket,:site,:viewer,:alias,:now,:expires)""",
        ticket=ticket,
        site=source["site"],
        viewer=c.principal,
        alias=alias,
        now=c.now,
        expires=expires,
    )
    return {"ticket_id": ticket, "status": "pending", "expires_at": expires}


def still_live(c, r):
    return c.row(
        """SELECT 1 FROM records WHERE tenant=:t AND site=:site AND state='live' AND
                    json_extract(body,'$.anonymous_id')=:alias LIMIT 1""",
        site=r["site"],
        alias=r["alias"],
    )


def pending(c, p):
    check(set(p) <= {"limit", "request_id"}, "invalid_request")
    limit = integer(p.get("limit", 20), 1, 100)
    items = []
    for r in c.sql(
        """SELECT * FROM personal_lookups l WHERE tenant=:t AND site=:site AND
                      outcome='pending' AND expires>:now AND EXISTS(SELECT 1 FROM records r WHERE
                      r.tenant=l.tenant AND r.site=l.site AND r.state='live' AND
                      json_extract(r.body,'$.anonymous_id')=l.alias) ORDER BY requested,ticket""",
        site=c.principal,
        now=c.now,
    ):
        if not c.replies.has((c.tenant, r["ticket"])):
            items.append({"ticket_id": r["ticket"], "anonymous_id": r["alias"]})
            if len(items) == limit:
                break
    return {"items": items}


def answer(c, p):
    check(
        "registered_name" in p and set(p) <= {"ticket_id", "registered_name", "request_id"},
        "invalid_request",
    )
    ticket = ref(p.get("ticket_id"), "it")
    name = p["registered_name"]
    check(
        name is None
        or isinstance(name, str)
        and 1 <= len(name) <= 100
        and name == name.strip()
        and not any(unicodedata.category(ch).startswith("C") for ch in name),
        "invalid_registered_name",
    )
    r = c.need(
        "SELECT * FROM personal_lookups WHERE tenant=:t AND ticket=:ticket AND site=:site",
        ticket=ticket,
        site=c.principal,
    )
    if r["outcome"] == "pending" and r["expires"] > c.now and still_live(c, r):
        c.replies.offer((c.tenant, ticket), name, r["expires"] - time.time())
    return {"ticket_id": ticket, "accepted": True}


def get(c, p):
    check(set(p) <= {"ticket_id", "request_id"}, "invalid_request")
    ticket = ref(p.get("ticket_id"), "it")
    r = c.need(
        "SELECT * FROM personal_lookups WHERE tenant=:t AND ticket=:ticket AND viewer=:viewer",
        ticket=ticket,
        viewer=c.principal,
    )
    check(r["outcome"] == "pending" and r["expires"] > c.now, "lookup_expired", 410)
    if not still_live(c, r):
        c.replies.clear((c.tenant, ticket))
        check(False, "not_found", 404)
    ready, name = c.replies.take((c.tenant, ticket))
    if not ready:
        return {"ticket_id": ticket, "status": "pending"}
    status = "found" if name is not None else "unregistered"
    c.sql(
        "UPDATE personal_lookups SET viewed=:now,outcome=:status WHERE tenant=:t AND ticket=:ticket",
        now=c.now,
        status=status,
        ticket=ticket,
    )
    return {"ticket_id": ticket, "status": status, "registered_name": name}
