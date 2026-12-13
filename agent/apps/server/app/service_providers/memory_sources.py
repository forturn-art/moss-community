"""Current metadata-only project authorization for personal learning receipts."""
from dsh_plugin_runtime.public_services import ServiceDescriptor


DESCRIPTORS = (
    ServiceDescriptor('platform.memory.source_access.v1', 'memory_source_access',
                      'platform.memory', 'request'),
)


class MemorySourceAccess:
    """Return strict bool; never return source text or inherit supplied permissions.

    The caller must release its own document locks before this check. This live
    check is the authorization point; independent platform/project transactions
    are not made atomic by the plugin's later document CAS.
    """
    def __init__(self, account_for, project_for):
        self.account_for = account_for
        self.project_for = project_for

    def __call__(self, principal, source):
        if (isinstance(principal, dict) or not isinstance(source, dict)
                or set(source) != {'project_id'}):
            return False
        account_id = getattr(principal, 'account_id', None)
        tenant_id = getattr(principal, 'tenant_id', None)
        project_id = source.get('project_id')
        if not all(isinstance(value, str) and 0 < len(value) <= 200
                   for value in (account_id, tenant_id, project_id)):
            return False
        try:
            actor = self.account_for(account_id)
            if (not isinstance(actor, dict) or actor.get('account_id') != account_id
                    or actor.get('tenant_id') != tenant_id
                    or 'memory:read' not in (actor.get('permissions') or [])):
                return False
            project = self.project_for(project_id, tenant=tenant_id, owner_account_id=account_id)
            return (isinstance(project, dict) and project.get('id') == project_id
                    and project.get('tenant') == tenant_id and not project.get('deleted_at'))
        except Exception:
            return False


def create(options):
    from pathlib import Path
    from ..store import DB_PATH
    configured = options.get('db_path')
    if configured is not None and Path(configured).resolve() != Path(DB_PATH).resolve():
        # An independent in-process host cannot borrow this platform's global
        # identities/projects. SDK binding facts accurately report unavailable.
        return {'memory_source_access': None}
    # Platform identities/projects use their existing live authority, resolved
    # after startup just like navigation's public host provider. No plugin DB.
    def account_for(account_id):
        from ..auth import account_context
        return account_context(account_id)
    from ..personal_projects import PersonalProjects
    projects=PersonalProjects(DB_PATH)
    def project_for(project_id, *, tenant, owner_account_id):
        if not Path(DB_PATH).is_file():return None
        return projects.get(project_id,tenant,owner_account_id)
    return {'memory_source_access': MemorySourceAccess(account_for, project_for)}
