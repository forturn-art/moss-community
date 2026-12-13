"""Host-owned core provider; never snapshots the whole shared capabilities database."""
from dsh_plugin_runtime.backup_sqlite import ScopedSQLiteProvider

def create_core_provider(db_path):
    def specs(p):
        # Core configuration is public platform administration scope. Personal assets
        # are restricted to this account; no tenant-wide implicit private grant.
        values = {t: ('1=1', []) for t in ('dialogue_plugin_config', 'capability_category', 'resource_category', 'plugin_category')}
        values['account'] = ('id=? AND tenant_id=?', [p.account_id, p.tenant_id])
        values['tenant'] = ('id=?', [p.tenant_id])
        return values
    return ScopedSQLiteProvider('core', db_path, specs, scope='account+platform-config', name='主程序配置与本人账号', supports_restore=False)
