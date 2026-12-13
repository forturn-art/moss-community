"""Read-only supply of approved development metadata and standards sources."""
from pathlib import Path

from dsh_plugin_runtime import get_client_context
from dsh_plugin_runtime.host import Principal
from dsh_plugin_runtime.public_services import ServiceDescriptor
from dsh_plugin_runtime.development_catalog import ProjectionError, build_projection, read_rule_texts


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
    def __init__(self, workspace_root: str | Path):
        self._workspace_root = Path(workspace_root)

    def start(self) -> None:
        # Verify the existing bounded public projection before Cordis provides it.
        # Source file descriptors close in existing helpers; no projection is cached.
        try:
            build_projection(self._workspace_root)
        except ProjectionError as exc:
            raise DevelopmentSourcesError(exc.code) from None

    @staticmethod
    def _authorize(principal) -> None:
        if not isinstance(principal, Principal):
            raise _forbidden()
        if "platform:admin" in principal.permissions:
            return
        try:
            context = get_client_context(principal)
        except Exception:
            raise _forbidden() from None
        if (
            context is None
            or context.source_plugin != "fde-task-management"
            or not context.conversation.strip()
            or not context.grant_id.strip()
            or not context.client_id.strip()
            or context.grant_id == context.client_id
        ):
            raise _forbidden()

    def snapshot(self, principal) -> dict:
        self._authorize(principal)
        try:
            return build_projection(self._workspace_root)
        except ProjectionError as exc:
            raise DevelopmentSourcesError(exc.code) from None

    def presentation(self, principal, record_ids, *, schema_version=1, compound=False) -> dict:
        self._authorize(principal)
        import json
        from time import perf_counter
        from dsh_plugin_runtime.development_catalog import measure_catalog_reads, capture_presentation_births
        from dsh_plugin_runtime.development_catalog_presentation import validate_record_ids, build_field_presentation
        start = perf_counter()
        try:
            validate_record_ids(record_ids)
            if type(schema_version) is not int or schema_version not in (1, 2):
                raise ProjectionError('invalid_presentation_version')
            if type(compound) is not bool or compound and schema_version != 2:
                raise ProjectionError('invalid_presentation_features')
            with measure_catalog_reads() as reads:
                with capture_presentation_births(self._workspace_root, record_ids, compound=compound) as births:
                    snapshot = build_projection(self._workspace_root)
                    result = build_field_presentation(self._workspace_root, snapshot, record_ids,
                                                      schema_version=schema_version, births=births, compound=compound)
            if compound:
                from dsh_plugin_runtime.public_source_compound import encode_dependency_table
                result = encode_dependency_table(result, records=snapshot['records'])
            result['metrics'] = {**reads, 'projection_calls': 1, 'fields': len(result['fields']),
                                 'elapsed_ms': round((perf_counter()-start)*1000, 3), 'response_bytes': 0}
            for _ in range(4):
                size = len(json.dumps(result, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8'))
                if size > 1048576: raise ProjectionError('presentation_too_large')
                if size == result['metrics']['response_bytes']: break
                result['metrics']['response_bytes'] = size
            return result
        except ProjectionError as exc:
            raise DevelopmentSourcesError(exc.code) from None

    def rules(self, principal) -> dict:
        self._authorize(principal)
        try:
            snapshot = build_projection(self._workspace_root)
            revision, rules = read_rule_texts(self._workspace_root, snapshot["rules"])
        except ProjectionError as exc:
            raise DevelopmentSourcesError(exc.code) from None
        return {"revision": revision, "rules": rules}


def create(options):
    workspace_root = options.get("workspace_root") or Path(__file__).resolve().parents[4]
    return {"development_sources": DevelopmentSourceService(workspace_root)}
