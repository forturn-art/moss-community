"""Read-only supply of approved development metadata and standards sources."""
import json
from pathlib import Path

from dsh_plugin_runtime import get_client_context
from dsh_plugin_runtime.host import Principal
from dsh_plugin_runtime.public_services import ServiceDescriptor
from dsh_plugin_runtime.development_catalog import ProjectionError, build_projection, read_rule_texts, _canonical_revision


CORDIS_OWNER = 'platform-development-sources'


DESCRIPTORS = (
    ServiceDescriptor(
        "platform.development.sources.v1",
        "development_sources",
        "platform.development",
        "request",
    ),
)


class DevelopmentSourcesError(ValueError):
    """Stable, path-free error for source projection and full-text reads."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _forbidden() -> PermissionError:
    return PermissionError("development_sources_forbidden")


class DevelopmentSourceService:
    def __init__(self, workspace_root: str | Path, *, standalone=False):
        self._workspace_root = Path(workspace_root)
        self._standalone = standalone

    def _projection(self):
        snapshot = build_projection(self._workspace_root,
                                    include_private_governance_reference=not self._standalone)
        return snapshot

    def start(self) -> None:
        # Verify the existing bounded public projection before Cordis provides it.
        # Source file descriptors close in existing helpers; no projection is cached.
        try:
            self._projection()
        except ProjectionError as exc:
            raise DevelopmentSourcesError(exc.code) from None

    def _authorize(self, principal) -> None:
        if not isinstance(principal, Principal):
            raise _forbidden()
        try:
            context = get_client_context(principal)
        except Exception:
            raise _forbidden() from None
        if context is None and ("platform:admin" in principal.permissions or
                                self._standalone and "task:manage" in principal.permissions):
            return
        if (
            context is None
            or context.source_plugin != ("fde-platform" if self._standalone else "fde-task-management")
            or not context.conversation.strip()
            or not context.grant_id.strip()
            or not context.client_id.strip()
            or context.grant_id == context.client_id
        ):
            raise _forbidden()

    def snapshot(self, principal) -> dict:
        self._authorize(principal)
        try:
            return self._projection()
        except ProjectionError as exc:
            raise DevelopmentSourcesError(exc.code) from None

    def rules(self, principal) -> dict:
        self._authorize(principal)
        try:
            snapshot = self._projection()
            revision, rules = read_rule_texts(self._workspace_root, snapshot["rules"])
        except ProjectionError as exc:
            raise DevelopmentSourcesError(exc.code) from None
        return {"revision": revision, "rules": rules}


def create(options):
    workspace_root = options.get("workspace_root") or Path(__file__).resolve().parents[4]
    return {"development_sources": DevelopmentSourceService(workspace_root)}
