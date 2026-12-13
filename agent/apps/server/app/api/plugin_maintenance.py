"""Extracted handlers; retain existing behavior and explicit dynamic dependencies."""
from fastapi import Depends, HTTPException
from pathlib import Path
import shutil
import json
import os



def _verified_runtime_wheel(runtime, env):
    """Use an explicitly supplied public artifact; do not build or guess one."""
    import hashlib
    import re
    import zipfile
    from email.parser import Parser
    filename = env.get("DSH_RUNTIME_WHEEL", "")
    expected = env.get("DSH_RUNTIME_WHEEL_SHA256", "")
    if not filename or not Path(filename).is_file():
        raise ValueError("runtime_wheel_unavailable")
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("runtime_wheel_fingerprint_unavailable")
    wheel = Path(filename).resolve()
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != expected:
        raise ValueError("runtime_wheel_fingerprint_mismatch")
    public = Path(runtime.__file__).resolve().parent
    supported = {".py", ".js", ".css", ".json", ".ts"}
    files = {"dsh_plugin_runtime/" + path.relative_to(public).as_posix(): path
             for path in public.rglob("*") if path.is_file() and path.suffix in supported}
    # NativeBuild has one generated manifest; every listed asset must still
    # match its trusted maintained source (or verified installed SDK asset).
    from dsh_plugin_runtime.native_assets import ASSETS, asset_path
    manifest_name = "dsh_plugin_runtime/_native/SHA256.json"
    files.pop(manifest_name, None)
    try:
        native_files = {"dsh_plugin_runtime/_native/" + relative: asset_path(relative)
                        for relative in ASSETS}
        files.update(native_files)

        def unique_keys(pairs):
            value = dict(pairs)
            if len(value) != len(pairs):
                raise ValueError("duplicate_native_asset")
            return value

        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
            actual = {name for name in names if name.startswith("dsh_plugin_runtime/") and not name.endswith("/")}
            metadata = [name for name in names if name.startswith("dsh_plugin_runtime-") and name.endswith(".dist-info/METADATA")]
            if (len(names) != len(set(names)) or actual != set(files) | {manifest_name} or len(metadata) != 1
                    or "Version: " + runtime.__version__ not in archive.read(metadata[0]).decode().splitlines()
                    or any(archive.read(name) != path.read_bytes() for name, path in files.items())):
                raise ValueError("runtime_wheel_source_mismatch")
            hashes = json.loads(archive.read(manifest_name), object_pairs_hook=unique_keys)
            if (not isinstance(hashes, dict) or set(hashes) != set(ASSETS)
                    or any(hashes[relative] != hashlib.sha256(archive.read("dsh_plugin_runtime/_native/" + relative)).hexdigest()
                           for relative in ASSETS)):
                raise ValueError("runtime_wheel_source_mismatch")
            package_metadata = Parser().parsestr(archive.read(metadata[0]).decode())
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        raise ValueError("runtime_wheel_source_mismatch") from exc
    env["DSH_RUNTIME_WHEEL"] = str(wheel)
    return package_metadata


def _source_project_metadata(root, name, version):
    from email.message import Message
    import tomllib
    from packaging.markers import Marker
    from packaging.requirements import Requirement

    with (root / "pyproject.toml").open("rb") as manifest:
        project = tomllib.load(manifest)["project"]
    if project["name"] != name or project["version"] != version:
        raise ValueError("runtime_source_metadata_mismatch")
    metadata = Message()
    metadata["Version"] = version
    for dependency in project.get("dependencies", []):
        metadata["Requires-Dist"] = dependency
    for extra, dependencies in project.get("optional-dependencies", {}).items():
        metadata["Provides-Extra"] = extra
        for dependency in dependencies:
            requirement = Requirement(dependency)
            marker = f'extra == "{extra}"'
            if requirement.marker:
                marker += f" and ({requirement.marker})"
            requirement.marker = Marker(marker)
            metadata["Requires-Dist"] = str(requirement)
    return metadata


def _source_gate_packages(runtime, env):
    """Use the two public source packages from the app's own workspace only."""
    selectors = ("DSH_PROJECT_ROOT", "DSH_PLATFORM_SOURCE_ROOT", "DSH_RUNTIME_WHEEL",
                 "DSH_RUNTIME_WHEEL_SHA256", "DSH_PLUGIN_SDK_WHEEL", "DSH_PLUGIN_SDK_WHEEL_SHA256")
    if any(key in env for key in selectors):
        return {}, []
    workspace = Path(__file__).resolve().parents[4]
    runtime_root = workspace / "plugins/_runtime"
    if Path(runtime.__file__).resolve() != runtime_root / "src/dsh_plugin_runtime/__init__.py":
        return {}, []

    import dsh_plugin_sdk
    sdk_root = workspace / "packages/dsh-plugin-sdk"
    if Path(dsh_plugin_sdk.__file__).resolve() != sdk_root / "src/dsh_plugin_sdk/__init__.py":
        raise ValueError("runtime_source_sdk_mismatch")
    return {
        "dsh-plugin-runtime": _source_project_metadata(runtime_root, "dsh-plugin-runtime", runtime.__version__),
        "dsh-plugin-sdk": _source_project_metadata(sdk_root, "dsh-plugin-sdk", dsh_plugin_sdk.__version__),
    }, [str(runtime_root / "src"), str(sdk_root / "src")]


def _gate_dependency(requirement, source_packages):
    import importlib.metadata
    from packaging.utils import canonicalize_name

    name = canonicalize_name(requirement.name)
    if requirement.url:
        raise ValueError("url_dependency_unavailable: " + requirement.name)
    metadata = source_packages.get(name)
    if metadata is None:
        try:
            distribution = importlib.metadata.distribution(requirement.name)
        except importlib.metadata.PackageNotFoundError:
            raise ValueError("dependency_not_installed: " + name) from None
        metadata = distribution.metadata
    if metadata["Version"] not in requirement.specifier:
        raise ValueError("dependency_version_unavailable: " + name)
    return metadata


def _check_gate_extras(metadata, extras, *, runtime=False, checked=None, source_packages=None):
    """Check declared, applicable dependencies without installing anything."""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    source_packages = source_packages or {}
    selected = {canonicalize_name(extra) for extra in extras}
    available = {canonicalize_name(extra) for extra in metadata.get_all("Provides-Extra", [])}
    unknown = selected - available
    if unknown:
        code = "runtime_extra_unavailable" if runtime else "dependency_extra_unavailable"
        raise ValueError(code + ": " + ",".join(sorted(unknown)))
    checked = set() if checked is None else checked
    for item in metadata.get_all("Requires-Dist", []):
        requirement = Requirement(item)
        if requirement.marker and not any(requirement.marker.evaluate({"extra": extra})
                                           for extra in selected | {""}):
            continue
        name = canonicalize_name(requirement.name)
        dependency = _gate_dependency(requirement, source_packages)
        if requirement.extras or name in source_packages:
            key = (name, frozenset(canonicalize_name(extra) for extra in requirement.extras))
            if key not in checked:
                checked.add(key)
                _check_gate_extras(dependency, requirement.extras, checked=checked,
                                   source_packages=source_packages)


def _test_gate_environment(code_dir, report_dir):
    """Expose own declared source and the host's public SDK only; never install."""
    import tomllib
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    root = Path(code_dir).resolve()
    env = {**os.environ, "DSH_DATA_DIR": str(Path(report_dir) / "data"), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)
    paths = []
    package = root / "pyproject.toml"
    metadata = json.loads((root / "plugin.json").read_text()) if (root / "plugin.json").is_file() else {}
    hosted = isinstance(metadata.get("hosting"), dict)
    if hosted and not package.is_file():
        raise ValueError("plugin_package_manifest_unavailable")
    dependencies = tomllib.loads(package.read_text()).get("project", {}).get("dependencies", []) if package.is_file() else []
    if not isinstance(dependencies, list) or any(not isinstance(item, str) for item in dependencies):
        raise ValueError("invalid_plugin_dependencies")
    runtime = None
    runtime_extras = set()
    plugin_dependencies = []
    for item in dependencies:
        requirement = Requirement(item)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        if requirement.url:
            raise ValueError("url_dependency_unavailable: " + requirement.name)
        name = canonicalize_name(requirement.name)
        if name == "dsh-plugin-runtime":
            import dsh_plugin_runtime as current_runtime
            version = current_runtime.__version__
            # Source hosting already uses this SDK. A test subprocess gets exactly
            # that public package only when the declared range accepts its actual version.
            if not requirement.specifier or version not in requirement.specifier:
                raise ValueError("runtime_version_incompatible")
            runtime = current_runtime
            runtime_extras.update(requirement.extras)
        else:
            plugin_dependencies.append(requirement)
    source_packages, source_paths = _source_gate_packages(runtime, env) if runtime is not None else ({}, [])
    for requirement in plugin_dependencies:
        dependency = _gate_dependency(requirement, source_packages)
        if canonicalize_name(requirement.name) in source_packages:
            _check_gate_extras(dependency, requirement.extras, source_packages=source_packages)
    if hosted:
        if runtime is None:
            raise ValueError("runtime_dependency_pin_unavailable")
        # Reuse the public SDK manifest validator, including its contained-path
        # guard, instead of assuming src or accepting an external python_path.
        from dsh_plugin_runtime.host import read_manifest
        manifest = read_manifest(root / "plugin.json")
        public_config_only = (manifest.interface_mode == "config_only"
                              and manifest.entrypoint == "dsh_plugin_runtime.adapters:create_config_only")
        if not public_config_only:
            if not manifest.python_path.is_dir():
                raise ValueError("plugin_source_unavailable")
            paths.append(str(manifest.python_path))
    if runtime is not None:
        public = Path(runtime.__file__).resolve().parent.parent
        if public.is_relative_to(root):
            raise ValueError("runtime_source_conflict")
        package_metadata = source_packages.get("dsh-plugin-runtime")
        if package_metadata is None:
            package_metadata = _verified_runtime_wheel(runtime, env)
        _check_gate_extras(package_metadata, runtime_extras, runtime=True, source_packages=source_packages)
        if not source_paths and ("DSH_PLUGIN_SDK_WHEEL" in env or "DSH_PLUGIN_SDK_WHEEL_SHA256" in env):
            # Fixed deployments store the public SDK in a separate, hash-bound layer.
            # Recheck the selected pair without installing or repairing any cache.
            from app.platform_paths import platform_source_root, workspace_root
            import importlib.util
            bootstrap = platform_source_root() / "plugins/_runtime/runtime_bootstrap.py"
            if any(path.is_symlink() for path in (bootstrap, *bootstrap.parents)):
                raise ValueError("platform_source_incomplete")
            spec = importlib.util.spec_from_file_location("_dsh_gate_runtime_bootstrap", bootstrap)
            selector = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(selector)
            selected = selector.prepare_runtime_packages(workspace_root(), verify_only=True)
            if selected["runtime"] != str(public) or not selected["sdk"]:
                raise ValueError("runtime_source_conflict")
            if Path(selected["sdk"]).is_relative_to(root):
                raise ValueError("runtime_source_conflict")
            paths.insert(0, selected["sdk"])
        paths[:0] = source_paths or [str(public)]
    if paths:
        env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def create_handlers(get_store, get_resource_store, get_tool_store, get_plugin_store, require_permission, _plugin_kind_of, read_plugin_meta, plugin_code_dir, get_plugins_root, get_audit_store):
    def delete_plugin(plugin_id: str, delete_code: bool = False, acct: dict = Depends(require_permission("platform:admin"))):
        """彻底删除插件（回收站 → 彻底删除）。delete_code=true 时同时删除其代码目录。"""
        kind = _plugin_kind_of(plugin_id)
        source_store = {"capability": get_store(), "resource": get_resource_store(), "tool": get_tool_store()}.get(kind)
        if source_store is None:
            raise HTTPException(status_code=404, detail="插件不存在或为系统插件（不可删除）")
        obj = source_store.get(plugin_id)
        archived = obj.get("archived", False) if isinstance(obj, dict) else obj.archived
        if not archived:
            raise HTTPException(status_code=409, detail="请先将插件移入回收站，再彻底删除")
        if kind == "tool":
            # 托管内置工具的注册行承载归档状态，删除会让宿主清单重新暴露为系统插件。
            # 根据随应用发布的声明判定，宿主暂未绑定时也不能绕过。
            metadata = read_plugin_meta(obj.get("front_key") or "") or {}
            if isinstance(metadata.get("hosting"), dict):
                raise HTTPException(status_code=409, detail="托管工具由统一发布维护，请保留在回收站或停用，不能彻底删除")
        code_dir: Path | None = None
        if kind == "resource":
            r = get_resource_store().get(plugin_id)
            if r is not None and r.plugin:
                code_dir = plugin_code_dir(r.plugin)
            get_resource_store().delete(plugin_id)
        elif kind == "capability":
            get_store().hard_delete(plugin_id)
        elif kind == "tool":
            get_tool_store().delete(plugin_id)
        else:
            raise HTTPException(status_code=404, detail="插件不存在或为系统插件（不可删除）")
        get_plugin_store().delete(plugin_id)
        deleted_code: str | None = None
        if delete_code and code_dir is not None:
            plugins_root = get_plugins_root()
            try:
                if code_dir.is_dir() and code_dir.parent.resolve() == plugins_root.resolve():
                    shutil.rmtree(code_dir)
                    deleted_code = str(code_dir)
            except Exception as e:
                return {"ok": True, "deleted_code": None, "code_delete_error": str(e)}
        return {"ok": True, "deleted_code": deleted_code}


    def run_test_gate(plugin_id: str):
        """S4 门禁：运行插件 tests/ 目录下的 pytest，返回 passed/failed 计数。

        注册/发布时如果测试未过，拒绝（负证 N5）。
        """
        import subprocess
        code_dir = plugin_code_dir(plugin_id)
        if code_dir is None:
            raise HTTPException(status_code=404, detail=f"插件 {plugin_id} 代码目录不存在")
        tests_dir = code_dir / "tests"
        if not tests_dir.is_dir():
            return {"plugin_id": plugin_id, "passed": 0, "failed": 0, "error": "no_tests_directory", "gate": "skip"}
        try:
            import sys as _sys
            import tempfile
            import xml.etree.ElementTree as _ET
            # 使用本次进程的结构化报告，不能用 stdout 中的“passed”字样放行。
            with tempfile.TemporaryDirectory(prefix="dsh-test-gate-") as report_dir:
                report = Path(report_dir) / "junit.xml"
                result = subprocess.run(
                    [_sys.executable, "-m", "pytest", str(tests_dir), "-q", "--tb=no",
                     "--no-header", "-p", "no:cacheprovider", f"--junitxml={report}"],
                    capture_output=True, text=True, timeout=120, cwd=str(code_dir),
                    env=_test_gate_environment(code_dir, report_dir),
                )
                cases = list(_ET.parse(report).getroot().iter("testcase")) if report.is_file() else []
                failed = sum(c.find("failure") is not None for c in cases)
                errors = sum(c.find("error") is not None for c in cases)
                skipped = sum(c.find("skipped") is not None for c in cases)
                passed = sum(all(c.find(tag) is None for tag in ("failure", "error", "skipped")) for c in cases)
                gate = "pass" if result.returncode == 0 and passed > 0 and not (failed or errors or skipped) else "fail"
            return {
                "plugin_id": plugin_id,
                "passed": passed,
                "failed": failed,
                "returncode": result.returncode,
                "errors": errors,
                "skipped": skipped,
                "gate": gate,
            }
        except subprocess.TimeoutExpired:
            return {"plugin_id": plugin_id, "passed": 0, "failed": 0, "error": "timeout", "gate": "fail"}
        except Exception as e:
            return {"plugin_id": plugin_id, "passed": 0, "failed": 0, "error": str(e), "gate": "fail"}

    def plugin_test_gate(plugin_id: str, acct: dict = Depends(require_permission("platform:admin"))):
        resource = get_resource_store().get(plugin_id)
        tool = get_tool_store().get(plugin_id) if resource is None else None
        code_id = resource.plugin if resource is not None else ((tool or {}).get("front_key") or plugin_id)
        result = run_test_gate(code_id)
        result["plugin_id"] = plugin_id
        result["code_id"] = code_id
        get_audit_store().record("plugin_test_gate", plugin_id, json.dumps(result, ensure_ascii=False),
                                 acct.get("tenant_id", ""), acct.get("account_id", acct.get("id", "")))
        return result

    return {'delete_plugin': delete_plugin, 'plugin_test_gate': plugin_test_gate}
