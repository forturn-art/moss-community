"""Tenant-owned analysis copies, work receipts and per-source deliveries."""

DETAIL_TABLES = (
    """CREATE TABLE IF NOT EXISTS detail_drafts(
        tenant TEXT NOT NULL, finding TEXT NOT NULL, revision INTEGER NOT NULL, draft TEXT NOT NULL,
        PRIMARY KEY(tenant,finding,revision),
        FOREIGN KEY(tenant,finding,revision) REFERENCES findings(tenant,id,revision))""",
    """CREATE TABLE IF NOT EXISTS delivery_details(
        tenant TEXT NOT NULL, dispatch TEXT NOT NULL, approved TEXT NOT NULL, PRIMARY KEY(tenant,dispatch),
        FOREIGN KEY(tenant,dispatch) REFERENCES deliveries(tenant,id))""",
)

ANALYSIS_TABLES = (
    """CREATE TABLE IF NOT EXISTS content_versions(
      tenant TEXT NOT NULL,ref TEXT NOT NULL,version INTEGER NOT NULL,digest TEXT NOT NULL,
      total INTEGER NOT NULL,availability TEXT NOT NULL,ready INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY(tenant,ref,version),FOREIGN KEY(tenant,ref,version) REFERENCES records(tenant,ref,version))""",
    """CREATE TABLE IF NOT EXISTS content_fragments(
      tenant TEXT NOT NULL,ref TEXT NOT NULL,version INTEGER NOT NULL,idx INTEGER NOT NULL,text TEXT NOT NULL,
      PRIMARY KEY(tenant,ref,version,idx),FOREIGN KEY(tenant,ref,version)
      REFERENCES content_versions(tenant,ref,version) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS personal_lookups(
      tenant TEXT NOT NULL,ticket TEXT NOT NULL,site TEXT NOT NULL,viewer TEXT NOT NULL,alias TEXT NOT NULL,
      requested REAL NOT NULL,expires REAL NOT NULL,viewed REAL,outcome TEXT NOT NULL DEFAULT 'pending',
      PRIMARY KEY(tenant,ticket))""",
    """CREATE INDEX IF NOT EXISTS pending_lookups ON personal_lookups(tenant,site,outcome,expires)""",
)

STATION_TABLES = (
    """CREATE TABLE IF NOT EXISTS station_sites(tenant TEXT NOT NULL,site TEXT NOT NULL,ref TEXT NOT NULL,
       position INTEGER NOT NULL,legacy INTEGER NOT NULL,PRIMARY KEY(tenant,site),UNIQUE(tenant,ref))""",
    """CREATE TABLE IF NOT EXISTS station_identifiers(tenant TEXT NOT NULL,site TEXT NOT NULL,kind TEXT NOT NULL,
       local TEXT NOT NULL,public TEXT NOT NULL,PRIMARY KEY(tenant,site,kind,local),UNIQUE(tenant,kind,public))""",
    """CREATE TABLE IF NOT EXISTS content_wire_hashes(tenant TEXT NOT NULL,ref TEXT NOT NULL,version INTEGER NOT NULL,
       idx INTEGER NOT NULL,digest TEXT NOT NULL,PRIMARY KEY(tenant,ref,version,idx),FOREIGN KEY(tenant,ref,version,idx)
       REFERENCES content_fragments(tenant,ref,version,idx) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS content_display_digests(tenant TEXT NOT NULL,ref TEXT NOT NULL,version INTEGER NOT NULL,
       digest TEXT NOT NULL,PRIMARY KEY(tenant,ref,version),FOREIGN KEY(tenant,ref,version)
       REFERENCES content_versions(tenant,ref,version) ON DELETE CASCADE)""",
)

READ_TABLES = (
    """CREATE TABLE IF NOT EXISTS retired_sources(tenant TEXT NOT NULL,ref TEXT NOT NULL,
       PRIMARY KEY(tenant,ref))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS content_page_receipt ON receipts(
       tenant,event,reader,tool,conversation,ref,version,page_index,COALESCE(batch,''),COALESCE(generation,0))
       WHERE event IN ('content_served','content_received')""",
)

SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS archive_keys(key TEXT PRIMARY KEY, secret BLOB NOT NULL);
INSERT OR IGNORE INTO archive_keys VALUES ('local_identity',randomblob(32));
CREATE TABLE IF NOT EXISTS records(
 seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL, site TEXT NOT NULL, ref TEXT NOT NULL,
 version INTEGER NOT NULL, state TEXT NOT NULL, body TEXT NOT NULL, digest TEXT NOT NULL,
 at REAL NOT NULL, UNIQUE(tenant,ref,version)
);
CREATE INDEX IF NOT EXISTS record_versions ON records(tenant,ref,version DESC);
CREATE INDEX IF NOT EXISTS record_changes ON records(tenant,seq);
CREATE TABLE IF NOT EXISTS scopes(
 tenant TEXT NOT NULL, id TEXT NOT NULL, filters TEXT NOT NULL, cadence INTEGER NOT NULL,
 tool TEXT NOT NULL, enabled INTEGER NOT NULL, cursor INTEGER NOT NULL, due REAL NOT NULL,
 completed REAL, owner TEXT NOT NULL, PRIMARY KEY(tenant,id)
);
CREATE TABLE IF NOT EXISTS batches(
 seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL, id TEXT NOT NULL, scope TEXT NOT NULL,
 owner TEXT NOT NULL, generation INTEGER NOT NULL, end_seq INTEGER NOT NULL, created REAL NOT NULL,
 completed REAL, UNIQUE(tenant,id), FOREIGN KEY(tenant,scope) REFERENCES scopes(tenant,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS active_scope ON batches(tenant,scope) WHERE completed IS NULL;
CREATE TABLE IF NOT EXISTS batch_items(
 tenant TEXT NOT NULL, batch TEXT NOT NULL, ref TEXT NOT NULL, version INTEGER NOT NULL,
 position INTEGER NOT NULL, state TEXT NOT NULL, outcome TEXT, conclusion TEXT,
 PRIMARY KEY(tenant,batch,ref,version), FOREIGN KEY(tenant,batch) REFERENCES batches(tenant,id),
 FOREIGN KEY(tenant,ref,version) REFERENCES records(tenant,ref,version)
);
CREATE INDEX IF NOT EXISTS item_source ON batch_items(tenant,ref,version,state);
CREATE TABLE IF NOT EXISTS receipts(
 seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL, id TEXT NOT NULL, event TEXT NOT NULL,
 reader TEXT NOT NULL, tool TEXT NOT NULL, conversation TEXT NOT NULL, batch TEXT,
 ref TEXT, version INTEGER, conclusion TEXT, generation INTEGER, outcome TEXT, at REAL NOT NULL,page_index INTEGER,
 UNIQUE(tenant,id)
);
CREATE INDEX IF NOT EXISTS receipt_source ON receipts(tenant,ref,seq);
CREATE TABLE IF NOT EXISTS findings(
 seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
 body TEXT NOT NULL, at REAL NOT NULL, UNIQUE(tenant,id,revision)
);
CREATE INDEX IF NOT EXISTS finding_versions ON findings(tenant,id,revision DESC);
CREATE TABLE IF NOT EXISTS evidence(
 tenant TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL, ref TEXT NOT NULL,
 version INTEGER NOT NULL, PRIMARY KEY(tenant,id,revision,ref),
 FOREIGN KEY(tenant,id,revision) REFERENCES findings(tenant,id,revision),
 FOREIGN KEY(tenant,ref,version) REFERENCES records(tenant,ref,version)
);
CREATE INDEX IF NOT EXISTS evidence_source ON evidence(tenant,ref,version);
CREATE TABLE IF NOT EXISTS deliveries(
 seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL, site TEXT NOT NULL, id TEXT NOT NULL, finding TEXT NOT NULL,
 revision INTEGER NOT NULL, ref TEXT NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL,
 state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, at REAL NOT NULL,
 received REAL, viewed REAL, UNIQUE(tenant,id), UNIQUE(tenant,finding,revision,ref)
);
CREATE INDEX IF NOT EXISTS pending_delivery ON deliveries(tenant,site,state,seq);
CREATE TABLE IF NOT EXISTS contributions(
 seq INTEGER PRIMARY KEY,tenant TEXT NOT NULL,id TEXT NOT NULL,finding TEXT NOT NULL,
 person TEXT NOT NULL,kind TEXT NOT NULL,account_kind TEXT NOT NULL,state TEXT NOT NULL,
 method TEXT NOT NULL,occurred REAL NOT NULL,verified REAL,reviewer TEXT,
 UNIQUE(tenant,id),UNIQUE(tenant,finding,person,kind)
);
CREATE TABLE IF NOT EXISTS contribution_evidence(
 tenant TEXT NOT NULL,id TEXT NOT NULL,ref TEXT NOT NULL,version INTEGER NOT NULL,
 confirmed INTEGER NOT NULL,PRIMARY KEY(tenant,id,ref,version),
 FOREIGN KEY(tenant,id) REFERENCES contributions(tenant,id),
 FOREIGN KEY(tenant,ref,version) REFERENCES records(tenant,ref,version)
);
CREATE INDEX IF NOT EXISTS contributor_evidence_source ON contribution_evidence(tenant,ref,version);
CREATE TABLE IF NOT EXISTS contribution_history(
 seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL,id TEXT NOT NULL,decision TEXT NOT NULL,
 ref TEXT,version INTEGER,reviewer TEXT,at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS followups(
 seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL,finding TEXT NOT NULL,body TEXT NOT NULL,at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cleanup_plans(
 tenant TEXT NOT NULL,id TEXT NOT NULL,owner TEXT NOT NULL,params TEXT NOT NULL,
 candidates TEXT NOT NULL,at REAL NOT NULL,result TEXT,PRIMARY KEY(tenant,id)
);
CREATE TABLE IF NOT EXISTS requests(
 tenant TEXT NOT NULL,actor TEXT NOT NULL,key TEXT NOT NULL,action TEXT NOT NULL,
 digest TEXT NOT NULL,receipt TEXT NOT NULL,PRIMARY KEY(tenant,actor,key)
);
""" + ";\n".join((*DETAIL_TABLES, *ANALYSIS_TABLES, *READ_TABLES, *STATION_TABLES)) + ";\nPRAGMA user_version=6;\nCOMMIT;"
