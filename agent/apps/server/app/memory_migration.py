"""Read-only export of retired platform memory tables for the owning plugin."""
import sqlite3
from pathlib import Path

TABLES = ('user_memory','project_context','project_documents','memory_versions','user_memory_preferences')


def legacy_memory_snapshot(path):
    path = Path(path).resolve()
    if not path.exists():
        return {}
    connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('BEGIN')
        existing = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {table:[dict(row) for row in connection.execute(f'SELECT * FROM {table}')] for table in TABLES if table in existing}
    finally:
        connection.close()
