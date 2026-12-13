"""源库内的租户发现和匿名引用归属；所有返回值只供本机机器同步进程使用。"""


class StationDirectory:
    def __init__(self, open_database, station):
        self._db = open_database
        self.station = station
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS interaction_sync_tenant_window(
                station TEXT PRIMARY KEY,last_tenant TEXT NOT NULL)""")

    def window(self, limit):
        with self._db() as db:
            last = db.execute("SELECT last_tenant FROM interaction_sync_tenant_window WHERE station=?",
                              (self.station,)).fetchone()
            cursor = last[0] if last else ""
            # A retained admission can outlive a registry entry. Old message-only
            # conversations must still have an account in their original tenant to be recovered.
            providers = [("tenant","id"),("account","tenant_id")]
            providers = [(table,column) for table,column in providers
                         if any(row[1] == column for row in db.execute(f"PRAGMA table_info({table})"))]
            def following(start, size):
                candidates = set()
                for table,column in providers:
                    rows = db.execute(f"SELECT DISTINCT {column} FROM {table} WHERE {column}>? "
                                      f"ORDER BY {column} LIMIT ?", (start,size))
                    candidates.update(row[0] for row in rows)
                # Seek the first row of successive tenants in the (tenant,seq)
                # index. A large tenant's entire archive is never scanned here.
                last_source = start
                for _ in range(size):
                    row = db.execute("SELECT tenant FROM interaction_review_index WHERE tenant>? "
                                     "ORDER BY tenant LIMIT 1", (last_source,)).fetchone()
                    if row is None:
                        break
                    last_source = row[0]
                    candidates.add(last_source)
                return sorted(candidates)[:size]
            result = following(cursor, limit)
            if cursor and len(result) < limit:
                result.extend(tenant for tenant in following("",limit-len(result)) if tenant <= cursor)
            return result

    def advance(self, tenant):
        with self._db() as db:
            db.execute("""INSERT INTO interaction_sync_tenant_window(station,last_tenant) VALUES(?,?)
                ON CONFLICT(station) DO UPDATE SET last_tenant=excluded.last_tenant""", (self.station, tenant))

    def owner_of_source(self, source_ref):
        with self._db() as db:
            row = db.execute("SELECT tenant FROM interaction_review_index WHERE source_ref=?", (source_ref,)).fetchone()
            return row[0] if row else None

    def owner_of_alias(self, anonymous_id):
        with self._db() as db:
            row = db.execute("SELECT tenant FROM interaction_review_account WHERE anonymous_id=?",
                             (anonymous_id,)).fetchone()
            return row[0] if row else None
