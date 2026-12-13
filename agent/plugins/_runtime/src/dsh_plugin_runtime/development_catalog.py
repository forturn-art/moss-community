"""Public, fail-closed projection of approved development sources.

This module is the single source reader used by the platform provider and the
local preview CLI. It inspects only the named public manifests, SDK descriptors,
UI exports, governance reference, and six standards documents; it never imports
or executes plugin code.
"""
from __future__ import annotations

import ast
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Any

SCHEMA_VERSION = 1
_INTERFACE = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*\.v[1-9][0-9]*\Z")
_PLUGIN_ID = re.compile(r"[a-z0-9][a-z0-9_-]*\Z")
_RECORD_ID = re.compile(r"[a-z0-9][a-z0-9:._-]*\Z")
_SDK_REFERENCE = "plugins/_runtime/src/dsh_plugin_runtime/public_services.py"
_PACKAGE_REFERENCE = "packages/dsh-ui/package.json"
_UI_EXPORTS = (
    ("./pagination", "ui:pagination", "dom-component", "@dsh/ui-dom/pagination", None),
    ("./notice", "ui:notice", "dom-component", "@dsh/ui-dom/notice", None),
    (
        "./file-preview",
        "ui:file-preview",
        "dom-component",
        "文件预览",
        "原件预览控件；授权与读取由调用方提供；运行演示未验证。",
    ),
    (
        "./theme.css",
        "ui:theme",
        "stylesheet",
        "基础主题样式",
        "公共主题样式表；样式资产，无独立运行演示。",
    ),
    (
        "./file-input-runner",
        "ui:file-input-runner",
        "dom-component",
        "文件输入执行器",
        "公开文件输入与结果控件；执行和支持方法由插件提供；运行演示未验证。",
    ),
    (
        "./build-plugin",
        "ui:build-plugin",
        "build-tool",
        "插件界面构建工具",
        "公开插件构建入口；仅供构建时使用；运行演示未验证。",
    ),
    (
        "./react",
        "ui:react",
        "react-component",
        "React 公用控件包",
        "React 展示组件出口；来源未提供模块级说明；运行演示未验证。",
    ),
    (
        "./assets.css",
        "ui:assets",
        "stylesheet",
        "资产样式",
        "界面组件样式资源；样式资产，无独立运行演示。",
    ),
    (
        "./professional.css",
        "ui:professional",
        "stylesheet",
        "专业页面样式",
        "专业页面样式资源；样式资产，无独立运行演示。",
    ),
    ("./model-routing-receipt", "ui:model-routing-receipt", "react-component", "模型路由回执",
     "只读展示服务端模型路由投影；不读取身份配置或凭据，不发请求。"),
)
_OPTIONAL_UI_EXPORTS = frozenset({'./model-routing-receipt', './localization', './localization-dom', './messages'})
_UI_EXPORTS += (
    ('./localization', 'ui:localization', 'react-component', '语言展示上下文', 'React只读语言展示上下文；不注册资源或执行请求。'),
    ('./localization-dom', 'ui:localization-dom', 'dom-component', '只读语言门面', 'DOM只读语言展示门面；不授予身份、请求或资源注册权限。'),
    ('./messages', 'ui:messages', 'dom-component', '结构化显示消息', '公开纯文本显示描述符校验与文字绑定；不改变业务记录。'),
)
_RULE_REFERENCES = (
    ("standard:project-entry", "README.md"),
    ("standard:plugin-development", "packages/dsh-plugin-sdk/README.md"),
)
_GOVERNANCE_REFERENCE = "apps/web/src/plugin-governance.tsx"
MAX_SOURCE_BYTES = 1_048_576
MAX_PLUGIN_MANIFESTS = 512
_READ_METRICS = ContextVar("development_catalog_read_metrics", default=None)
_PRESENTATION_BIRTHS = ContextVar("development_catalog_presentation_births", default=None)
CATALOG_REFERENCE = "plugins/_runtime/src/dsh_plugin_runtime/development_catalog.py"

_SERVICE_ALIASES = {
    "platform.plugin.settings.v1": ("service:plugin-settings", "settings", "插件配置保存"),
    "platform.files.access.v1": ("service:files-access", "files-access", "可信文件访问"),
    "runtime.office.inspect.v1": ("sdk:office-reader", "office-reader", "Office分段读取"),
}
_PURPOSE_BY_INTERFACE = {
    interface: purpose for interface, (_, purpose, _) in _SERVICE_ALIASES.items()
}


class ProjectionError(ValueError):
    """A safe build error containing only a stable code and source reference."""

    def __init__(self, code: str, reference: str | None = None) -> None:
        self.code = code
        self.reference = reference
        super().__init__(code if reference is None else f"{code}: {reference}")


class _DuplicateJsonKey(ValueError):
    pass


@dataclass(frozen=True)
class _Source:
    reference: str
    sha256: str

    def as_catalog_source(self) -> dict[str, str]:
        return {
            "reference": self.reference,
            "revision": self.sha256,
            "sha256": self.sha256,
        }


def _fail(code: str, reference: str | None = None) -> None:
    raise ProjectionError(code, reference)


def _relative_reference(reference: str) -> PurePosixPath:
    if type(reference) is not str or not reference:
        _fail("unsafe_source_reference")
    path = PurePosixPath(reference)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        _fail("unsafe_source_reference")
    return path


def _read_source(root: Path, reference: str, *, optional: bool = False) -> bytes | None:
    relative = _relative_reference(reference)
    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    file_flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptors: list[int] = []
    pending_component: str | Path | None = root
    pending_parent_fd: int | None = None
    try:
        current_fd = os.open(root, directory_flags)
        descriptors.append(current_fd)
        for part in relative.parts[:-1]:
            pending_component = part
            pending_parent_fd = current_fd
            current_fd = os.open(part, directory_flags, dir_fd=current_fd)
            descriptors.append(current_fd)
        pending_component = relative.parts[-1]
        pending_parent_fd = current_fd
        file_fd = os.open(relative.parts[-1], file_flags, dir_fd=current_fd)
        descriptors.append(file_fd)
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            _fail("invalid_source", reference)
        if metadata.st_size > MAX_SOURCE_BYTES:
            _fail("source_too_large", reference)
        content = bytearray()
        while len(content) <= MAX_SOURCE_BYTES:
            chunk = os.read(file_fd, min(65_536, MAX_SOURCE_BYTES + 1 - len(content)))
            if not chunk:
                break
            content.extend(chunk)
        if len(content) > MAX_SOURCE_BYTES:
            _fail("source_too_large", reference)
        metrics = _READ_METRICS.get()
        if metrics is not None:
            metrics["files"] += 1
            metrics["bytes"] += len(content)
        return bytes(content)
    except FileNotFoundError:
        if optional:
            return None
        _fail("missing_source", reference)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            _fail("unsafe_symlink", reference)
        if exc.errno == errno.ENOTDIR and pending_component is not None:
            try:
                metadata = os.stat(
                    pending_component,
                    dir_fd=pending_parent_fd,
                    follow_symlinks=False,
                )
            except OSError:
                metadata = None
            if metadata is not None and stat.S_ISLNK(metadata.st_mode):
                _fail("unsafe_symlink", reference)
        _fail("invalid_source", reference)
    finally:
        for descriptor in reversed(descriptors):
            try:
                os.close(descriptor)
            except OSError:
                pass


def _source(root: Path, reference: str, *, optional: bool = False) -> tuple[_Source, bytes] | None:
    content = _read_source(root, reference, optional=optional)
    if content is None:
        return None
    digest = hashlib.sha256(content).hexdigest()
    capture = _PRESENTATION_BIRTHS.get()
    if capture is not None:
        previous = capture['sources'].setdefault(reference, digest)
        if previous != digest:
            _fail('source_changed', reference)
    return _Source(reference, digest), content


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise _DuplicateJsonKey
        value[key] = item
    return value


def _load_json_source(root: Path, reference: str) -> tuple[_Source, dict[str, Any]]:
    source_and_bytes = _source(root, reference)
    assert source_and_bytes is not None
    source, content = source_and_bytes
    try:
        value = json.loads(
            content.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except _DuplicateJsonKey:
        _fail("duplicate_json_key", reference)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        _fail("invalid_json", reference)
    if type(value) is not dict:
        _fail("invalid_json_object", reference)
    return source, value


def _nonempty_string(value: Any) -> bool:
    return type(value) is str and bool(value)


def _manifest_directory(root: Path) -> Path:
    plugins = root / "plugins"
    if plugins.is_symlink():
        _fail("unsafe_symlink", "plugins")
    if not plugins.is_dir():
        _fail("missing_source", "plugins")
    return plugins


def _manifest_inputs(root: Path) -> dict[str, tuple[_Source, dict[str, Any]]]:
    plugins = _manifest_directory(root)
    paths = sorted(plugins.glob("*/plugin.json"), key=lambda path: path.as_posix())
    if not paths:
        _fail("missing_source", "plugins/*/plugin.json")
    if len(paths) > MAX_PLUGIN_MANIFESTS:
        _fail("too_many_sources", "plugins/*/plugin.json")

    manifests: dict[str, tuple[_Source, dict[str, Any]]] = {}
    for path in paths:
        reference = path.relative_to(root).as_posix()
        source, manifest = _load_json_source(root, reference)
        plugin_id = path.parent.name
        if not _PLUGIN_ID.fullmatch(plugin_id):
            _fail("invalid_plugin_id", reference)
        if "id" in manifest and manifest["id"] != plugin_id:
            _fail("invalid_plugin_id", reference)
        if plugin_id in manifests:
            _fail("duplicate_plugin_id", reference)
        if not _nonempty_string(manifest.get("name")):
            _fail("invalid_manifest", reference)
        if not _nonempty_string(manifest.get("version")):
            _fail("invalid_manifest", reference)
        if "description" in manifest and type(manifest["description"]) is not str:
            _fail("invalid_manifest", reference)
        if type(manifest.get("hosting")) is not dict:
            _fail("invalid_manifest", reference)
        manifests[plugin_id] = (source, manifest)
    return manifests


def _interface_lists(
    plugin_id: str, manifest: dict[str, Any], reference: str
) -> tuple[str, list[str], list[str]]:
    hosting = manifest["hosting"]
    if "public_interfaces" not in hosting:
        return "missing", [], []
    value = hosting["public_interfaces"]
    if type(value) is not dict or set(value) - {"provides", "consumes"}:
        _fail("invalid_interfaces", reference)

    parsed: dict[str, list[str]] = {}
    for field in ("provides", "consumes"):
        items = value.get(field, [])
        if type(items) is not list or any(type(item) is not str or not _INTERFACE.fullmatch(item) for item in items):
            _fail("invalid_interfaces", reference)
        if len(items) != len(set(items)):
            _fail("duplicate_interface", reference)
        parsed[field] = list(items)
    return ("declared" if parsed["provides"] else "none"), parsed["provides"], parsed["consumes"]


def _record(
    *,
    record_id: str,
    name: str,
    category: str,
    summary: str,
    public_entry: str,
    source: _Source,
    purpose_tags: list[str] | None = None,
    service_keys: list[str] | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": record_id,
        "name": name,
        "category": category,
        "summary": summary,
        "publicEntry": public_entry,
        "source": source.as_catalog_source(),
        "verification": {"runtime": "UNVERIFIED"},
        "purposeTags": list(purpose_tags or []),
        "serviceKeys": list(service_keys or []),
        "details": dict(details or {}),
    }


def _manifest_records(
    manifests: dict[str, tuple[_Source, dict[str, Any]]],
    service_by_interface: dict[str, dict[str, str]],
    consumers_by_interface: dict[str, list[dict[str, str]]],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for plugin_id, (source, manifest) in sorted(manifests.items()):
        reference = source.reference
        declaration, provides, consumes = _interface_lists(plugin_id, manifest, reference)
        display_name = manifest["name"]
        summary = manifest.get("description", "")
        version = manifest["version"]
        entry = ""
        purposes = sorted({_PURPOSE_BY_INTERFACE[item] for item in consumes if item in _PURPOSE_BY_INTERFACE})
        keys = sorted({service_by_interface[item]["key"] for item in consumes if item in service_by_interface})
        common_details: dict[str, Any] = {
            "provider": display_name,
            "providerId": plugin_id,
            "declaration": declaration,
            "consumes": consumes,
            "status": declaration,
            "version": version,
        }
        if declaration == "declared":
            for interface in provides:
                details = {
                    **common_details,
                    "interface": interface,
                    "consumers": consumers_by_interface.get(interface, []),
                }
                records.append(
                    _record(
                        record_id=f"plugin:{plugin_id}:{interface}",
                        name=interface,
                        category="接口",
                        summary=summary,
                        public_entry=interface,
                        source=source,
                        purpose_tags=purposes,
                        service_keys=keys,
                        details=details,
                    )
                )
                _capture_compound_consumers(records[-1])
            continue

        if declaration == "missing":
            status_name = "接口声明缺失"
            reason = "hosting.public_interfaces 未声明"
        else:
            status_name = "未提供公开接口"
            reason = "hosting.public_interfaces.provides 为空"
        details = {**common_details, "reason": reason}
        records.append(
            _record(
                record_id=f"manifest:{plugin_id}:interfaces:{declaration}",
                name=f"{display_name} · {status_name}",
                category="接口",
                summary=summary,
                public_entry=entry,
                source=source,
                purpose_tags=purposes,
                service_keys=keys,
                details=details,
            )
        )
    return records


def _literal_string(node: ast.expr, reference: str) -> str:
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError):
        _fail("invalid_sdk_descriptor", reference)
    if type(value) is not str:
        _fail("invalid_sdk_descriptor", reference)
    return value


def _sdk_descriptors(root: Path) -> tuple[_Source, dict[str, dict[str, str]]]:
    source_and_bytes = _source(root, _SDK_REFERENCE)
    assert source_and_bytes is not None
    source, content = source_and_bytes
    try:
        tree = ast.parse(content.decode("utf-8"), filename=_SDK_REFERENCE)
    except (UnicodeDecodeError, SyntaxError, RecursionError):
        _fail("invalid_sdk_source", _SDK_REFERENCE)

    assignments: list[ast.expr] = []
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "STANDARD_DESCRIPTORS"
            for target in statement.targets
        ):
            assignments.append(statement.value)
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) and statement.target.id == "STANDARD_DESCRIPTORS":
            assignments.append(statement.value)
    if len(assignments) != 1 or not isinstance(assignments[0], (ast.Tuple, ast.List)):
        _fail("invalid_sdk_source", _SDK_REFERENCE)

    descriptors: dict[str, dict[str, str]] = {}
    seen_keys: set[str] = set()
    for item in assignments[0].elts:
        if not isinstance(item, ast.Call) or not isinstance(item.func, ast.Name) or item.func.id != "ServiceDescriptor":
            _fail("invalid_sdk_descriptor", _SDK_REFERENCE)
        if any(isinstance(argument, ast.Starred) for argument in item.args) or any(
            keyword.arg is None for keyword in item.keywords
        ):
            _fail("invalid_sdk_descriptor", _SDK_REFERENCE)
        if len(item.args) not in (4, 5):
            _fail("invalid_sdk_descriptor", _SDK_REFERENCE)
        positional = [_literal_string(argument, _SDK_REFERENCE) for argument in item.args]
        values = {
            "interface": positional[0],
            "key": positional[1],
            "provider": positional[2],
            "scope": positional[3],
            "config_owner": positional[4] if len(positional) == 5 else "none",
            "kind": "platform",
        }
        for keyword in item.keywords:
            if keyword.arg not in {"config_owner", "kind"}:
                _fail("invalid_sdk_descriptor", _SDK_REFERENCE)
            if keyword.arg == "config_owner" and len(positional) == 5:
                _fail("invalid_sdk_descriptor", _SDK_REFERENCE)
            values[keyword.arg] = _literal_string(keyword.value, _SDK_REFERENCE)
        if (
            not _INTERFACE.fullmatch(values["interface"])
            or not values["key"]
            or not values["provider"]
            or values["scope"] not in {"platform", "tenant", "request", "package"}
            or values["kind"] not in {"platform", "package"}
        ):
            _fail("invalid_sdk_descriptor", _SDK_REFERENCE)
        if values["interface"] in descriptors or values["key"] in seen_keys:
            _fail("duplicate_sdk_descriptor", _SDK_REFERENCE)
        descriptors[values["interface"]] = values
        seen_keys.add(values["key"])
    usage_assignments = [statement.value for statement in tree.body
        if isinstance(statement, (ast.Assign, ast.AnnAssign)) and (
            isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "STANDARD_USAGE" for target in statement.targets)
            or isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) and statement.target.id == "STANDARD_USAGE")]
    if len(usage_assignments) > 1:
        _fail("invalid_sdk_usage", _SDK_REFERENCE)
    if usage_assignments:
        try:
            usage = ast.literal_eval(usage_assignments[0])
        except (ValueError, TypeError, SyntaxError, RecursionError):
            _fail("invalid_sdk_usage", _SDK_REFERENCE)
        allowed = {"name", "summary", "input", "output", "permissions", "example", "failure"}
        if not isinstance(usage, dict) or len(usage) > len(descriptors):
            _fail("invalid_sdk_usage", _SDK_REFERENCE)
        for interface, fields in usage.items():
            if (interface not in descriptors or not isinstance(fields, dict) or set(fields) - allowed
                    or any(type(value) is not str or not value.strip() or len(value) > 2000 for value in fields.values())):
                _fail("invalid_sdk_usage", _SDK_REFERENCE)
            descriptors[interface].update(fields)
    return source, descriptors


def _sdk_records(source: _Source, descriptors: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    records = []
    for interface, descriptor in sorted(descriptors.items()):
        record_id = f"platform-sdk:{interface}"
        details = {
            "provider": "平台 SDK",
            "providerId": "platform-sdk",
            "declaration": "declared",
            "consumes": [],
            "status": "declared",
            "interface": interface,
            "key": descriptor["key"],
            "descriptorProvider": descriptor["provider"],
            "scope": descriptor["scope"],
            "config_owner": descriptor["config_owner"],
            "kind": descriptor["kind"],
        }
        details.update({key: descriptor[key] for key in ("input", "output", "permissions", "example", "failure") if key in descriptor})
        records.append(
            _record(
                record_id=record_id,
                name=descriptor.get("name", interface),
                category="接口",
                summary=descriptor.get("summary", descriptor["provider"]),
                public_entry=interface,
                source=source,
                service_keys=[descriptor["key"]],
                details=details,
            )
        )
        points = {'details.provider': (CATALOG_REFERENCE, '_sdk_records.details.provider')}
        for field in ('name', 'summary', 'input', 'output', 'permissions', 'example', 'failure'):
            if field in descriptor:
                path = field if field in ('name', 'summary') else 'details.' + field
                points[path] = (source.reference, 'STANDARD_USAGE.' + interface + '.' + field)
        _capture_field_births(records[-1], points, [source.reference, CATALOG_REFERENCE])
    return records


def _sdk_alias_records(
    source: _Source,
    descriptors: dict[str, dict[str, str]],
    consumers_by_interface: dict[str, list[dict[str, str]]],
) -> list[dict[str, Any]]:
    """Expose the three confirmed SDK-backed gallery assets as source aliases."""

    records = []
    for interface, (record_id, purpose, name) in sorted(_SERVICE_ALIASES.items()):
        descriptor = descriptors.get(interface)
        if descriptor is None:
            continue
        records.append(
            _record(
                record_id=record_id,
                name=name,
                category="后台能力",
                summary=descriptor["provider"],
                public_entry=interface,
                source=source,
                purpose_tags=[purpose],
                service_keys=[descriptor["key"]],
                details={
                    "provider": "平台 SDK",
                    "providerId": "platform-sdk",
                    "declaration": "declared",
                    "consumes": [],
                    "status": "declared",
                    "interface": interface,
                    "key": descriptor["key"],
                    "descriptorProvider": descriptor["provider"],
                    "scope": descriptor["scope"],
                    "config_owner": descriptor["config_owner"],
                    "kind": descriptor["kind"],
                    "aliasOf": f"platform-sdk:{interface}",
                    "sourceAlias": True,
                    "consumers": consumers_by_interface.get(interface, []),
                },
            )
        )
        _capture_field_births(records[-1], {
            'name': (CATALOG_REFERENCE, '_SERVICE_ALIASES.' + interface + '.name'),
            'details.provider': (CATALOG_REFERENCE, '_sdk_alias_records.details.provider'),
        }, [source.reference, CATALOG_REFERENCE])
        _capture_compound_consumers(records[-1])
    return records


def _leading_jsdoc(content: bytes, reference: str) -> str:
    description = _optional_leading_jsdoc(content, reference)
    if description is None:
        _fail("missing_source_description", reference)
    return description


def _optional_leading_jsdoc(content: bytes, reference: str) -> str | None:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        _fail("invalid_ui_source", reference)
    match = re.match(r"\s*/\*\*(.*?)\*/", text, flags=re.DOTALL)
    if not match:
        return None
    lines = [line.strip().removeprefix("*").strip() for line in match.group(1).splitlines()]
    description = " ".join(line for line in lines if line)
    if not description:
        return None
    return description


def _package_dependency(
    package: dict[str, Any],
    name: str,
    *,
    section: str,
    reference: str,
) -> dict[str, Any]:
    dependencies = package.get(section)
    if type(dependencies) is not dict or not _nonempty_string(dependencies.get(name)):
        _fail("invalid_ui_dependency", reference)
    result: dict[str, Any] = {
        "name": name,
        "version": dependencies[name],
        "type": "peer" if section == "peerDependencies" else "runtime",
    }
    if section == "peerDependencies":
        metadata = package.get("peerDependenciesMeta", {})
        if type(metadata) is not dict:
            _fail("invalid_ui_dependency", reference)
        item = metadata.get(name, {})
        if type(item) is not dict or ("optional" in item and type(item["optional"]) is not bool):
            _fail("invalid_ui_dependency", reference)
        result["optional"] = item.get("optional", False)
    return result


def _ui_usage_documentation(root: Path) -> tuple[Any, dict[str, dict[str, Any]]]:
    reference = "packages/dsh-ui/README.md"
    source_and_bytes = _source(root, reference)
    assert source_and_bytes is not None
    source, content = source_and_bytes
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        _fail("invalid_ui_documentation", reference)
    heading = "## 九个公开出口的最小用法"
    if text.splitlines().count(heading) != 1:
        _fail("invalid_ui_documentation", reference)
    section = text.split(heading, 1)[1].split("\n## ", 1)[0]
    expected = {"/" + name.removeprefix("./") for name, *_ in _UI_EXPORTS if name not in _OPTIONAL_UI_EXPORTS}
    records: dict[str, dict[str, Any]] = {}
    for line in section.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 3 or not re.fullmatch(r"`/[^`]+`", cells[0]):
            _fail("invalid_ui_documentation", reference)
        key = cells[0][1:-1]
        examples = re.findall(r"`([^`]+)`", cells[2])
        if key not in expected or key in records or not cells[1] or not examples:
            _fail("invalid_ui_documentation", reference)
        records[key] = {
            "steps": [cells[1], cells[2]],
            "example": examples[0],
            "documentationReference": reference,
            "documentationSha256": source.sha256,
        }
    if set(records) != expected:
        _fail("invalid_ui_documentation", reference)
    for export_name in _OPTIONAL_UI_EXPORTS:
        short = export_name.removeprefix('./')
        marker = f"`@dsh/ui-dom/{short}`"
        if marker in text:
            paragraph = next((line for line in text.splitlines() if line.startswith(marker)), "")
            if not paragraph or len(paragraph) > 2000:
                _fail("invalid_ui_documentation", reference)
            records['/' + short] = {
                "steps": [paragraph], "example": ("import { ModelRoutingReceipt } from '@dsh/ui-dom/model-routing-receipt';" if short == 'model-routing-receipt' else f"import * as api from '@dsh/ui-dom/{short}';"),
                "documentationReference": reference, "documentationSha256": source.sha256,
            }
    for export_name, documentation in records.items():
        _remember_step_births(export_name, documentation['steps'])
    return source, records


def _ui_records(root: Path) -> list[dict[str, Any]]:
    package_source, package = _load_json_source(root, _PACKAGE_REFERENCE)
    if package.get("name") != "@dsh/ui-dom" or not _nonempty_string(package.get("version")):
        _fail("invalid_ui_package", _PACKAGE_REFERENCE)
    exports = package.get("exports")
    if type(exports) is not dict:
        _fail("invalid_ui_package", _PACKAGE_REFERENCE)
    documentation_source, usage_documentation = _ui_usage_documentation(root)
    expected_exports = {export_name for export_name, _, _, _, _ in _UI_EXPORTS}
    if set(exports) - expected_exports:
        _fail("unsupported_ui_export", _PACKAGE_REFERENCE)

    records = []
    for export_name, record_id, role, display_name, fallback_summary in _UI_EXPORTS:
        if export_name not in exports and export_name in _OPTIONAL_UI_EXPORTS:
            continue
        if export_name not in exports:
            _fail("missing_ui_export", _PACKAGE_REFERENCE)
        target = exports[export_name]
        type_source = None
        if type(target) is dict:
            if set(target) != {'import', 'types'}:
                _fail('invalid_ui_export_condition', _PACKAGE_REFERENCE)
            type_target = target['types']
            if (type(type_target) is not str or not type_target.startswith('./') or chr(92) in type_target
                    or chr(0) in type_target or any(p in {'', '.', '..'} for p in type_target[2:].split('/'))
                    or not type_target.endswith(('.d.mts', '.d.ts'))
                    or type(target['import']) is not str or not target['import'].endswith(('.js', '.mjs', '.tsx'))):
                _fail('invalid_ui_export_types', _PACKAGE_REFERENCE)
            type_source, _ = _source(root, 'packages/dsh-ui/' + type_target[2:])
            target = target['import']
        if (
            type(target) is not str
            or not target.startswith("./")
            or "\\" in target
            or "\x00" in target
        ):
            _fail("invalid_ui_export", _PACKAGE_REFERENCE)
        raw_parts = target[2:].split("/")
        relative_target = PurePosixPath(*raw_parts)
        if (
            not raw_parts
            or any(part in {"", ".", ".."} for part in raw_parts)
            or relative_target.is_absolute()
        ):
            _fail("invalid_ui_export", _PACKAGE_REFERENCE)
        implementation_reference = f"packages/dsh-ui/{relative_target.as_posix()}"
        implementation = _source(root, implementation_reference)
        assert implementation is not None
        source, content = implementation
        short_name = export_name.removeprefix("./")
        source_summary = _optional_leading_jsdoc(content, implementation_reference)
        summary = source_summary or fallback_summary
        if summary is None:
            _fail("missing_source_description", implementation_reference)
        details: dict[str, Any] = {
            "export": export_name,
            "exportTarget": target,
            "packageName": package["name"],
            "packageVersion": package["version"],
            "packageReference": package_source.reference,
            "packageSha256": package_source.sha256,
        }
        if type_source is not None:
            details.update({'typesReference': type_source.reference, 'typesSha256': type_source.sha256})
        if "/" + short_name not in usage_documentation:
            _fail("invalid_ui_documentation", "packages/dsh-ui/README.md")
        details.update(usage_documentation["/" + short_name])
        if record_id not in {"ui:pagination", "ui:notice"}:
            details.update({"role": role, "runtimeDemo": "UNVERIFIED"})
            if record_id == "ui:file-preview":
                details["limit"] = "调用方提供已授权读取；组件不处理身份或文件路径。"
                details["dependencies"] = [
                    _package_dependency(
                        package,
                        "pdfjs-dist",
                        section="dependencies",
                        reference=_PACKAGE_REFERENCE,
                    )
                ]
            elif record_id == "ui:theme":
                details["limit"] = "样式表需由宿主加载；无独立运行演示。"
            elif record_id == "ui:file-input-runner":
                details["limit"] = "执行逻辑与支持方法由插件提供。"
            elif record_id == "ui:build-plugin":
                details["limit"] = "仅供构建时使用；esbuild 是可选 peer，不是浏览器控件依赖。"
                details["dependencies"] = [
                    _package_dependency(
                        package,
                        "esbuild",
                        section="peerDependencies",
                        reference=_PACKAGE_REFERENCE,
                    )
                ]
            elif record_id == "ui:react":
                details["limit"] = "使用该导出时依赖 React ^18.3.1；运行演示未验证。"
                details["dependencies"] = [
                    _package_dependency(
                        package,
                        "react",
                        section="peerDependencies",
                        reference=_PACKAGE_REFERENCE,
                    )
                ]
                details["imports"] = ["./assets.css"]
                details["symbols"] = [
                    "AssetLayout",
                    "AssetNavToggle",
                    "ASSET_ICON_OPTIONS",
                    "AssetIcon",
                    "assetGroupColor",
                    "AssetGroupSwatch",
                    "AssetGroupBadge",
                    "AssetToolbar",
                    "AssetCard",
                    "AssetEmpty",
                    "AssetModal",
                    "BackButton",
                    "SegmentedControl",
                    "SegmentButton",
                    "ErrorBanner",
                    "EmptyState",
                    "PageHeading",
                ]
            elif record_id in {"ui:assets", "ui:professional"}:
                details["limit"] = "样式资源需由消费方加载；无独立运行演示。"
        records.append(
            _record(
                record_id=record_id,
                name=display_name,
                category="界面组件",
                summary=summary,
                public_entry=f"@dsh/ui-dom/{short_name}",
                source=source,
                details=details,
            )
        )
        points = {'name': (CATALOG_REFERENCE, '_UI_EXPORTS.' + export_name + '.name'),
                  'summary': (source.reference, 'leading_jsdoc') if source_summary else
                             (CATALOG_REFERENCE, '_UI_EXPORTS.' + export_name + '.summary')}
        references = [source.reference, package_source.reference, documentation_source.reference, CATALOG_REFERENCE]
        if type_source is not None:
            references.append(type_source.reference)
        if 'limit' in details:
            points['details.limit'] = (CATALOG_REFERENCE, '_ui_records.' + record_id + '.limit')
        _capture_field_births(records[-1], points, references)
        _capture_compound_steps(records[-1], '/' + short_name, references)
    return records


def _governance_reference_record(root: Path) -> dict[str, Any]:
    source_and_bytes = _source(root, _GOVERNANCE_REFERENCE)
    assert source_and_bytes is not None
    source, content = source_and_bytes
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        _fail("invalid_ui_source", _GOVERNANCE_REFERENCE)
    record = _record(
        record_id="ui:governance-container",
        name="插件治理容器",
        category="界面组件",
        summary="主站插件治理页面仅作设计示意；它不是公开可复用组件。",
        public_entry="",
        source=source,
        details={"classification": "design-only/private", "publicReuse": False},
    )
    _capture_field_births(record, {
        field: (CATALOG_REFERENCE, '_governance_reference_record.' + field)
        for field in ('name', 'summary')
    }, [source.reference, CATALOG_REFERENCE])
    return record


def _markdown_title_and_first_section(content: bytes, reference: str) -> tuple[str, str]:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        _fail("invalid_rule_source", reference)
    title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), None)
    section = next((line[3:].strip() for line in text.splitlines() if line.startswith("## ")), None)
    if not title or not section:
        _fail("invalid_rule_source", reference)
    return title, section


def _rule_references(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rules = []
    plugin_development: tuple[_Source, str, str] | None = None
    for rule_id, reference in _RULE_REFERENCES:
        source_and_bytes = _source(root, reference)
        assert source_and_bytes is not None
        source, content = source_and_bytes
        title, description = _markdown_title_and_first_section(content, reference)
        rules.append(
            {
                "id": rule_id,
                "name": title,
                "description": description,
                "source": source.as_catalog_source(),
            }
        )
        if rule_id == "standard:plugin-development":
            plugin_development = (source, title, description)
    assert plugin_development is not None
    source, title, description = plugin_development
    record = _record(
        record_id="standard:plugin-development",
        name=title,
        category="开发规范",
        summary=description,
        public_entry=source.reference,
        source=source,
        details={"referenceOnly": True},
    )
    return rules, record


def _testing_reference_record(
    manifests: dict[str, tuple[_Source, dict[str, Any]]]
) -> dict[str, Any] | None:
    item = manifests.get("fde_testing")
    if item is None:
        return None
    source, manifest = item
    if source.reference != "plugins/fde_testing/plugin.json":
        _fail("invalid_manifest", source.reference)
    declaration, provides, consumes = _interface_lists("fde_testing", manifest, source.reference)
    return _record(
        record_id="test:business-regression",
        name=manifest["name"],
        category="测试材料",
        summary=f"{manifest.get('description', '')}；仅验证入口，不代表已有业务材料。",
        public_entry=f"{source.reference}#hosting.public_interfaces",
        source=source,
        details={
            "providerId": "fde_testing",
            "declaration": declaration,
            "interfaces": provides,
            "consumes": consumes,
            "sourceOnly": True,
            "classification": "verification-entry",
        },
    )


def _consumers_by_interface(
    manifests: dict[str, tuple[_Source, dict[str, Any]]]
) -> dict[str, list[dict[str, str]]]:
    consumers: dict[str, list[dict[str, str]]] = {}
    for _, (source, manifest) in sorted(manifests.items()):
        _, _, consumed = _interface_lists(
            source.reference.removeprefix("plugins/").split("/", 1)[0],
            manifest,
            source.reference,
        )
        for interface in consumed:
            row = {
                    "file": source.reference,
                    "symbol": "",
                    "note": f"{manifest['name']} · hosting.public_interfaces.consumes源码声明；运行未核验",
                }
            consumers.setdefault(interface, []).append(row)
            _remember_consumer_birth(row, interface, source, manifest['name'])
    for items in consumers.values():
        items.sort(key=lambda item: (item["file"], item["note"]))
    return consumers


def _canonical_revision(records: list[dict[str, Any]], rules: list[dict[str, Any]]) -> str:
    payload = {"schemaVersion": SCHEMA_VERSION, "records": records, "rules": rules}
    serialized = json.dumps(
        payload, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def rules_revision(rules: list[dict[str, Any]]) -> str:
    """Hash the canonical sorted rule-id/source-SHA pairs."""
    pairs = []
    seen: set[str] = set()
    for rule in rules:
        if type(rule) is not dict or type(rule.get("id")) is not str:
            _fail("invalid_rule_metadata")
        source = rule.get("source")
        digest = source.get("sha256") if type(source) is dict else None
        if (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or source.get("revision") != digest):
            _fail("invalid_rule_metadata")
        if rule["id"] in seen:
            _fail("duplicate_rule_id")
        seen.add(rule["id"])
        pairs.append({"id": rule["id"], "sourceSha256": digest})
    pairs.sort(key=lambda item: item["id"])
    serialized = json.dumps(
        {"rules": pairs}, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def read_rule_texts(source_root: str | Path, expected_rules: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Read the six approved standards and require an exact metadata SHA match."""
    try:
        root = Path(source_root).resolve(strict=True)
    except (OSError, RuntimeError):
        _fail("invalid_source_root")
    if not root.is_dir():
        _fail("invalid_source_root")

    expected_by_id = {rule_id: reference for rule_id, reference in _RULE_REFERENCES}
    if type(expected_rules) is not list or len(expected_rules) != len(_RULE_REFERENCES):
        _fail("invalid_rule_metadata")
    by_id: dict[str, dict[str, Any]] = {}
    for item in expected_rules:
        if type(item) is not dict or type(item.get("id")) is not str or item["id"] not in expected_by_id:
            _fail("invalid_rule_metadata")
        if item["id"] in by_id:
            _fail("duplicate_rule_id")
        source = item.get("source")
        if (type(source) is not dict or source.get("reference") != expected_by_id[item["id"]]
                or source.get("revision") != source.get("sha256")):
            _fail("invalid_rule_metadata")
        name = item.get("name")
        if type(name) is not str or not name:
            _fail("invalid_rule_metadata")
        by_id[item["id"]] = item
    if set(by_id) != set(expected_by_id):
        _fail("invalid_rule_metadata")

    texts = []
    for rule_id, reference in _RULE_REFERENCES:
        metadata_rule = by_id[rule_id]
        source_and_bytes = _source(root, reference)
        assert source_and_bytes is not None
        source, content = source_and_bytes
        if source.sha256 != metadata_rule["source"].get("sha256"):
            _fail("source_changed", reference)
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            _fail("invalid_rule_source", reference)
        texts.append({"id": rule_id, "name": metadata_rule["name"], "source": source.as_catalog_source(), "text": text})
    return rules_revision(expected_rules), texts


def _verify_projection_sources(root: Path, records: list[dict[str, Any]], rules: list[dict[str, Any]]) -> None:
    expected: dict[str, str] = {}

    def add(reference: str, digest: str) -> None:
        previous = expected.get(reference)
        if previous is not None and previous != digest:
            _fail("source_changed", reference)
        expected[reference] = digest

    for record in records:
        source = record["source"]
        add(source["reference"], source["sha256"])
        details = record.get("details")
        if type(details) is dict and type(details.get("packageReference")) is str:
            add(details["packageReference"], details["packageSha256"])
        if type(details) is dict and type(details.get("documentationReference")) is str:
            add(details["documentationReference"], details["documentationSha256"])
        if type(details) is dict and type(details.get('typesReference')) is str:
            add(details['typesReference'], details['typesSha256'])
    for rule in rules:
        add(rule["source"]["reference"], rule["source"]["sha256"])
    for reference, digest in sorted(expected.items()):
        source_and_bytes = _source(root, reference)
        assert source_and_bytes is not None
        source, _ = source_and_bytes
        if source.sha256 != digest:
            _fail("source_changed", reference)


def _assert_unique_record_ids(records: list[dict[str, Any]]) -> None:
    seen: set[str] = set()
    for item in records:
        record_id = item.get("id") if type(item) is dict else None
        if type(record_id) is not str or not _RECORD_ID.fullmatch(record_id):
            _fail("invalid_record_id")
        if record_id in seen:
            _fail("duplicate_record_id")
        seen.add(record_id)


def build_projection(source_root: str | Path) -> dict[str, Any]:
    """Build the schema-v1 projection from only the documented public sources."""

    try:
        root = Path(source_root).resolve(strict=True)
    except (OSError, RuntimeError):
        _fail("invalid_source_root")
    if not root.is_dir():
        _fail("invalid_source_root")

    manifests = _manifest_inputs(root)
    sdk_source, sdk_descriptors = _sdk_descriptors(root)
    rules, standard_record = _rule_references(root)

    consumers_by_interface = _consumers_by_interface(manifests)
    records = _manifest_records(manifests, sdk_descriptors, consumers_by_interface)
    sdk_records = _sdk_records(sdk_source, sdk_descriptors)
    for record in sdk_records:
        interface = record["details"]["interface"]
        record["details"]["consumers"] = consumers_by_interface.get(interface, [])
        _capture_compound_consumers(record)
    records.extend(sdk_records)
    records.extend(_sdk_alias_records(sdk_source, sdk_descriptors, consumers_by_interface))
    records.extend(_ui_records(root))
    records.append(standard_record)
    records.append(_governance_reference_record(root))
    testing_record = _testing_reference_record(manifests)
    if testing_record is not None:
        records.append(testing_record)

    records.sort(key=lambda item: item["id"])
    _assert_unique_record_ids(records)
    _verify_projection_sources(root, records, rules)
    revision = _canonical_revision(records, rules)
    return {"schemaVersion": SCHEMA_VERSION, "revision": revision, "records": records, "rules": rules}


@contextmanager
def capture_presentation_births(root, record_ids, *, compound=False):
    """Private request-local provenance; never becomes part of a v1 snapshot."""
    capture = {'record_ids': frozenset(record_ids), 'fields': {}, 'sources': {}}
    if compound:
        capture.update(compound_fields={}, step_births={}, consumer_births={})
    token = _PRESENTATION_BIRTHS.set(capture)
    try:
        aliases = frozenset(value[0] for value in _SERVICE_ALIASES.values())
        if any(value.startswith(('ui:', 'platform-sdk:')) or value in aliases
               or compound and value.startswith('plugin:') for value in record_ids):
            _source(Path(root), CATALOG_REFERENCE)
        yield capture
    finally:
        _PRESENTATION_BIRTHS.reset(token)


def _capture_field_births(record, points, references):
    capture = _PRESENTATION_BIRTHS.get()
    if capture is None or record['id'] not in capture['record_ids']:
        return
    for field, (reference, point) in points.items():
        raw = record.get(field) if '.' not in field else record['details'].get(field[8:])
        capture['fields'][(record['id'], field)] = {
            'reference': reference, 'point': point, 'raw': raw,
            'source': dict(record['source']), 'references': tuple(references)}


def _remember_step_births(export_name, steps):
    capture = _PRESENTATION_BIRTHS.get()
    if capture is None or 'compound_fields' not in capture:
        return
    for index, raw in enumerate(steps):
        params = {}
        def slot(match):
            key = 'code' + str(len(params))
            params[key] = match[1]
            return '`{{' + key + '}}`'
        template = re.sub(r'`([^`]+)`', slot, raw)
        capture['step_births'][(export_name, index)] = (raw, template, params)


def _capture_compound_steps(record, export_name, references):
    capture = _PRESENTATION_BIRTHS.get()
    if capture is None or 'compound_fields' not in capture or record['id'] not in capture['record_ids']:
        return
    for index, raw in enumerate(record['details']['steps']):
        evidence = capture['step_births'].get((export_name, index))
        if evidence is None or evidence[0] != raw:
            continue
        capture['compound_fields'][(record['id'], 'details.steps.' + str(index))] = {
            'reference': 'packages/dsh-ui/README.md',
            'point': '_ui_usage_documentation.' + export_name + '.steps.' + str(index),
            'raw': raw, 'template': evidence[1], 'params': dict(evidence[2]),
            'source': dict(record['source']), 'references': tuple(references)}


def _remember_consumer_birth(row, interface, source, name):
    capture = _PRESENTATION_BIRTHS.get()
    if capture is None or 'compound_fields' not in capture:
        return
    # The producer, rather than a matching string or caller DTO, supplies this binding.
    capture['consumer_births'][id(row)] = {
        'row': row, 'raw': row['note'], 'file': row['file'], 'symbol': row['symbol'],
        'interface': interface, 'params': {'consumerName': name},
        'template': '{{consumerName}}' + row['note'][len(name):], 'manifest': source.reference}


def _capture_compound_consumers(record):
    capture = _PRESENTATION_BIRTHS.get()
    if capture is None or 'compound_fields' not in capture or record['id'] not in capture['record_ids']:
        return
    for index, row in enumerate(record['details']['consumers']):
        evidence = capture['consumer_births'].get(id(row))
        if evidence is None or evidence['row'] is not row or evidence['interface'] != record['details']['interface']:
            continue
        capture['compound_fields'][(record['id'], 'details.consumers.' + str(index) + '.note')] = {
            'reference': CATALOG_REFERENCE, 'point': '_consumers_by_interface.note',
            'raw': evidence['raw'], 'template': evidence['template'], 'params': dict(evidence['params']),
            'source': dict(record['source']),
            'context': {'index': index, 'file': evidence['file'], 'symbol': evidence['symbol'],
                        'interface': evidence['interface']},
            'references': (record['source']['reference'], CATALOG_REFERENCE, evidence['manifest'])}


@contextmanager
def measure_catalog_reads():
    """Request-local actual source reads, including existing projection verification."""
    metrics = {"files": 0, "bytes": 0}
    token = _READ_METRICS.set(metrics)
    try:
        yield metrics
    finally:
        _READ_METRICS.reset(token)


def read_catalog_source(root, reference):
    """Reuse the bounded, descriptor-closing, no-symlink source reader."""
    return _source(Path(root), reference)


def load_catalog_json(root, reference):
    """Reuse the same source reader and duplicate-key rejecting JSON decoder."""
    return _load_json_source(Path(root), reference)
