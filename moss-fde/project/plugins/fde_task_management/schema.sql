CREATE TABLE IF NOT EXISTS tasks (tenant TEXT,id TEXT,data TEXT,PRIMARY KEY(tenant,id));
CREATE TABLE IF NOT EXISTS rules (tenant TEXT,revision INTEGER,data TEXT,PRIMARY KEY(tenant,revision));
CREATE TABLE IF NOT EXISTS requests (tenant TEXT,actor TEXT,id TEXT,digest TEXT,response TEXT,PRIMARY KEY(tenant,actor,id));
CREATE TABLE IF NOT EXISTS aliases (tenant TEXT,alias TEXT,canonical TEXT,PRIMARY KEY(tenant,alias));
CREATE TABLE IF NOT EXISTS task_settings (tenant TEXT PRIMARY KEY,data TEXT);
CREATE TABLE IF NOT EXISTS attachments (tenant TEXT,task_id TEXT,id TEXT,name TEXT,mime TEXT,content BLOB,author TEXT,created_at TEXT,PRIMARY KEY(tenant,task_id,id));
CREATE TABLE IF NOT EXISTS sequence (id INTEGER PRIMARY KEY CHECK(id=1),value INTEGER NOT NULL);
INSERT OR IGNORE INTO sequence VALUES(1,0);
