"""Local operator lifecycle for content-addressed, independent market programs."""

import fcntl
import hashlib
import http.cookiejar
import importlib.metadata
import json
import os
import pwd
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

MANIFEST = "program-manifest.json"
INSTANCE = "program-instance.json"
SDK_PATH = "reference-dependencies/dsh_plugin_sdk-1.0.0-py3-none-any.whl"
SOURCE_ENTRY = ("manage.py", "settings.py", "urls.py", "run.sh")
RUNTIME_ROOT_FILES = {*SOURCE_ENTRY, "requirements-local.lock", "README.md", "README.zh-CN.md", "UPSTREAM.md", "LICENSE", "SOURCE-FILES.sha256", "source_manifest.py", "DEPENDENCIES.md"}
UPSTREAM_FILES = {"LICENSE", "AUTHORS.md", "REUSE.toml", "pyproject.toml", "poetry.lock"}
RUNTIME_EXTENSIONS = {
    ".css", ".crt", ".crl", ".eot", ".gif", ".html", ".jpeg", ".jpg", ".js", ".json",
    ".license", ".md", ".png", ".py", ".svg", ".toml", ".ts", ".ttf", ".txt", ".webp",
    ".woff", ".woff2", ".xml", ".xsd", ".xslt",
}
REQUIRED = {
    *SOURCE_ENTRY, "requirements-local.lock", "market/__init__.py",
    "market/static/app.js", "market/templates/index.html", "upstream/LICENSE",
    "upstream/poetry.lock", "upstream/nextcloudappstore/settings/base.py", SDK_PATH,
}
SHA256 = re.compile(r"[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?")
LIVE_PORTS = {5173, 8000, 18740, 18741}
PUBLIC_FIELDS = (
    "version", "artifact_sha256", "source_revision", "source_kind", "source_sha256",
    "web_sha256", "dependency_sha256", "migration_sha256", "migrations", "sealed_by", "sealed_at",
)


class ProgramReleaseError(ValueError):
    """An unsafe or inconsistent program release operation."""


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _operator():
    return pwd.getpwuid(os.geteuid()).pw_name


def _now():
    return datetime.now(timezone.utc).isoformat()


def _directory(path, *, must_exist=True):
    path = Path(path).absolute()
    if path.is_symlink():
        raise ProgramReleaseError("路径必须为非符号链接的规范目录")
    path = path.resolve()
    if must_exist and (not path.is_dir() or path.stat().st_uid != os.geteuid()):
        raise ProgramReleaseError("目录不存在或不属于当前本机维护用户")
    return path


def _private(path):
    path = _directory(path)
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ProgramReleaseError("运维目录需禁止其他用户读写")
    return path


def _read_json(path):
    if path.is_symlink() or not path.is_file():
        raise ProgramReleaseError(f"缺少可信记录 {path.name}")
    try:
        value = json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise ProgramReleaseError(f"记录不可读 {path.name}") from error
    if not isinstance(value, dict):
        raise ProgramReleaseError(f"记录格式错误 {path.name}")
    return value


def _write_json(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(_json(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


@contextmanager
def _lock(path):
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ProgramReleaseError("实例或制品目录在用，请待当前操作结束") from error
        yield descriptor
    finally:
        os.close(descriptor)


def _source_allowed(relative):
    parts = relative.parts
    if any(part.startswith(".") or part in {"__pycache__", "tests", "node_modules", "data"} for part in parts):
        return False
    if len(parts) == 1:
        return parts[0] in RUNTIME_ROOT_FILES
    if parts[0] == 'reference-dependencies' and parts[-1] in {'LICENSE','README.md','entry.py'}:
        return True
    if parts[0] == 'examples' and parts[-1] == 'LICENSE':
        return True
    if relative.as_posix() == SDK_PATH:
        return True
    if parts[0] in {"market", "examples"}:
        return relative.suffix in RUNTIME_EXTENSIONS
    if parts[0] == "upstream":
        if len(parts) == 2:
            return parts[1] in UPSTREAM_FILES
        return parts[1] in {"nextcloudappstore", "LICENSES"} and relative.suffix in RUNTIME_EXTENSIONS
    return False


def _walk_files(root, source=False):
    """Return regular file names and directory names without following links."""
    files = {}
    directories = set()
    def fail(error):
        raise error

    for base, children, names in os.walk(root, followlinks=False, onerror=fail):
        base = Path(base)
        for child in list(children):
            path = base / child
            relative = path.relative_to(root)
            if source and not _source_allowed(relative / "entry.py"):
                # The upstream and SDK entries have a special top-level allowlist.
                if relative.parts not in {("upstream",), ("reference-dependencies",)}:
                    children.remove(child)
                    continue
            if path.is_symlink():
                raise ProgramReleaseError(f"程序目录包含符号链接 {relative}")
            directories.add(relative.as_posix())
        for name in names:
            path = base / name
            relative = path.relative_to(root)
            if source and not _source_allowed(relative):
                continue
            if path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
                raise ProgramReleaseError(f"程序清单包含符号链接或特殊文件 {relative}")
            files[relative.as_posix()] = _file_sha(path)
    return dict(sorted(files.items())), directories


def _source_fingerprint(files):
    source = {
        name: value for name, value in files.items()
        if name in SOURCE_ENTRY or (
            name.startswith("market/") and Path(name).suffix in {".py", ".js", ".css", ".html"}
        ) or name == "market/static/moss-icon.png" or (
            name.startswith("market/static/product-screenshots/") and name.endswith(".webp")
        )
    }
    return _sha(_json(source))


def _manifest_fields(files):
    migrations = {name: value for name, value in files.items() if "/migrations/" in name}
    web = {name: value for name, value in files.items() if name.startswith(("market/static/", "market/templates/"))}
    dependencies = {name: files[name] for name in ("requirements-local.lock", "upstream/poetry.lock", SDK_PATH)}
    return {
        "files": files,
        "source_sha256": _source_fingerprint(files),
        "web_sha256": _sha(_json(web)),
        "dependency_sha256": _sha(_json(dependencies)),
        "migration_sha256": _sha(_json(migrations)),
        "migrations": sorted(migrations),
    }


def _source_revision(source, provided):
    process = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "--verify", "HEAD"],
        check=False, capture_output=True, text=True,
    )
    discovered = process.stdout.strip() if process.returncode == 0 else None
    if discovered and provided and discovered != provided:
        raise ProgramReleaseError("提交标识与当前工作树 HEAD 不一致")
    revision = discovered or provided
    if not revision or not REVISION.fullmatch(revision):
        raise ProgramReleaseError("缺少可追溯的源码提交标识")
    return revision


def _digest_value(value):
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise ProgramReleaseError("制品摘要必须是完整的 SHA-256")
    return value


def _artifact_path(store, digest):
    return _private(_private(store) / "artifacts") / _digest_value(digest)


def _manifest(artifact, digest):
    artifact = _directory(artifact)
    manifest = _read_json(artifact / MANIFEST)
    fields = {name: value for name, value in manifest.items() if name != "artifact_sha256"}
    if (
        manifest.get("artifact_sha256") != digest or _sha(_json(fields)) != digest
        or manifest.get("schema") != 1
    ):
        raise ProgramReleaseError("固定制品清单摘要错误")
    return manifest


def verify_release(store, digest):
    """Rehash every file and reject omissions, extra paths and links."""
    artifact = _artifact_path(store, digest)
    manifest = _manifest(artifact, digest)
    files, directories = _walk_files(artifact)
    files.pop(MANIFEST)
    expected_directories = {
        parent.as_posix() for name in files for parent in Path(name).parents if parent != Path(".")
    }
    if not REQUIRED <= files.keys() or directories != expected_directories:
        raise ProgramReleaseError("固定制品目录与完整清单不一致")
    if any(manifest.get(key) != value for key, value in _manifest_fields(files).items()):
        raise ProgramReleaseError("固定制品文件与完整清单不一致")
    return manifest


def seal(source, store, version, source_revision=None):
    """Seal the allowlisted bytes of a trusted operator's current market source."""
    if not VERSION.fullmatch(version):
        raise ProgramReleaseError("市场程序版本必须为可追溯的三段版本号")
    source = _directory(source)
    store = _directory(store, must_exist=False)
    if store.is_relative_to(source) or source.is_relative_to(store):
        raise ProgramReleaseError("源码与固定制品目录必须独立")
    revision = _source_revision(source, source_revision)
    files, _ = _walk_files(source, source=True)
    if not REQUIRED <= files.keys():
        raise ProgramReleaseError("市场源码缺少固定入口、依赖、网页资源或上游源码")
    store.mkdir(mode=0o700, exist_ok=True)
    _private(store)
    artifacts = store / "artifacts"
    artifacts.mkdir(mode=0o700, exist_ok=True)
    _private(artifacts)
    with _lock(store / "store.lock"):
        fields = {
            "schema": 1, "version": version, "source_revision": revision,
            "source_kind": "workspace-snapshot", **_manifest_fields(files),
        }
        for item in artifacts.iterdir():
            if not SHA256.fullmatch(item.name):
                continue
            existing = _manifest(item, item.name)
            if existing["version"] == version:
                if all(existing[key] == value for key, value in fields.items()):
                    return verify_release(store, item.name)
                raise ProgramReleaseError("已有同一市场程序版本，请使用新版本号")
        manifest = {**fields, "sealed_by": _operator(), "sealed_at": _now()}
        digest = _sha(_json(manifest))
        manifest["artifact_sha256"] = digest
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=artifacts) as temporary:
            staged = Path(temporary)
            for name in files:
                target = staged / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, target)
            if _walk_files(staged)[0] != files or _walk_files(source, source=True)[0] != files:
                raise ProgramReleaseError("封存期间源码发生变更，请重新准备候选")
            _write_json(staged / MANIFEST, manifest)
            for path in staged.rglob("*"):
                path.chmod(0o500 if path.is_dir() or path.name == "run.sh" else 0o400)
            staged.chmod(0o500)
            destination = artifacts / digest
            if destination.exists():
                raise ProgramReleaseError("制品摘要目标已存在")
            staged.rename(destination)
        return verify_release(store, digest)


def _instance(instance):
    instance = _private(instance)
    state = _read_json(instance / INSTANCE)
    if (
        state.get("schema") != 1 or state.get("instance") != str(instance)
        or state.get("owner") != os.geteuid()
        or state.get("port") in LIVE_PORTS or not 1024 <= state.get("port", 0) <= 65535
        or state.get("mode") not in {"validation", "deployment"}
    ):
        raise ProgramReleaseError("仅支持本机维护人员创建的独立市场实例")
    _private(state["release_root"])
    return instance, state


def init_instance(store, instance, port, validation=False):
    """Register only a new, private data directory for loopback market use."""
    store = _private(store)
    instance = _directory(instance, must_exist=False)
    if not 1024 <= port <= 65535 or port in LIVE_PORTS:
        raise ProgramReleaseError("请选择独立的高位端口，现有服务端口不可用")
    if instance.exists() or instance.is_relative_to(store) or store.is_relative_to(instance):
        raise ProgramReleaseError("请选择独立、全新的实例目录")
    if ".state" in instance.parts or instance.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ProgramReleaseError("实例数据必须独立于市场源码和现役数据目录")
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", port))
        except OSError as error:
            raise ProgramReleaseError("指定独立端口已被占用") from error
    instance.mkdir(mode=0o700)
    state = {
        "schema": 1, "instance": str(instance), "owner": os.geteuid(), "release_root": str(store),
        "port": port, "mode": "validation" if validation else "deployment",
        "selected": None, "confirmed": [], "operation": None, "history": [],
    }
    _write_json(instance / INSTANCE, state)
    return instance_status(instance)


def _database_identity(data):
    data = _private(data)
    database = data / "market.sqlite3"
    if not database.is_file() or database.is_symlink():
        raise ProgramReleaseError("实例缺少可核验的市场数据库")
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
            migrations = [list(row) for row in connection.execute(
                "SELECT app, name FROM django_migrations ORDER BY app, name"
            )]
            schema = list(connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT GLOB 'sqlite_*' ORDER BY type, name"
            ))
            user_version = connection.execute("PRAGMA user_version").fetchone()[0]
            return {
                "applied_migrations": migrations,
                "database_schema_sha256": _sha(_json([user_version, schema])),
            }
    except sqlite3.Error as error:
        raise ProgramReleaseError("市场数据库迁移记录或表结构无法读取") from error


def _require_compatible(actual, evidence):
    if actual["applied_migrations"] != evidence["applied_migrations"]:
        raise ProgramReleaseError("实际数据库迁移记录与验证制品不兼容")
    if actual["database_schema_sha256"] != evidence["database_schema_sha256"]:
        raise ProgramReleaseError("实际数据库表结构与验证制品不兼容")


def _release_environment(instance, state, artifact, digest, data):
    env = {name: os.environ[name] for name in ("HOME", "PATH", "LANG", "LC_ALL", "TMPDIR") if name in os.environ}
    for name in ("MARKET_PUBLIC_ORIGIN", "MARKET_LAN_ADDRESSES", "MARKET_LAN_NETWORK", "MARKET_LAN_APP_PORT"):
        if name in os.environ:
            env[name] = os.environ[name]
    env.update({
        "DJANGO_SETTINGS_MODULE": "settings",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
        "MARKET_STATE": str(data), "MARKET_PORT": str(state["port"]),
        "MARKET_PROGRAM_INSTANCE": str(instance), "MARKET_PROGRAM_RELEASE": digest,
        "MARKET_REFERENCE_SDK_WHEEL": str(artifact / SDK_PATH),
    })
    return env


def _check_dependencies(artifact):
    for line in (artifact / "requirements-local.lock").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, separator, version = line.partition("==")
        if not separator:
            raise ProgramReleaseError("程序依赖锁必须逐项绑定确切版本")
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            installed = None
        if installed != version:
            raise ProgramReleaseError(f"程序运行依赖版本不符 {name}，预期 {version}")


def _prepare_data(instance, state, artifact, digest):
    data = instance / "data"
    if data.exists():
        return _private(data)
    with tempfile.TemporaryDirectory(prefix=".market-data-", dir=instance) as temporary:
        staging = Path(temporary) / "data"
        staging.mkdir(mode=0o700)
        env = _release_environment(instance, state, artifact, digest, staging)
        for arguments in (["migrate", "--noinput"], ["init_market"]):
            process = subprocess.run(
                [sys.executable, "-B", str(artifact / "manage.py"), *arguments],
                cwd=artifact, env=env, capture_output=True, text=True, timeout=90,
            )
            if process.returncode:
                raise ProgramReleaseError(f"初始化独立市场数据失败 {arguments[0]}: {process.stderr[-1500:]}")
        _database_identity(staging)
        staging.rename(data)
    return data


def _validation_path(store, digest):
    directory = _private(store) / "validation"
    if directory.exists() or directory.is_symlink():
        _private(directory)
    return directory / f"{_digest_value(digest)}.json"


def _validated(store, digest):
    result = _read_json(_validation_path(store, digest))
    if result.get("artifact_sha256") != digest or not result.get("applied_migrations"):
        raise ProgramReleaseError("验证记录与候选制品不匹配")
    _digest_value(result.get("database_schema_sha256"))
    return result


def record_validation(instance, digest, evidence):
    """Store checks from the operator's measured HTTP validation."""
    instance, state = _instance(instance)
    if state["mode"] != "validation":
        raise ProgramReleaseError("验证仅在专用验证实例中执行")
    store = state["release_root"]
    manifest = verify_release(store, digest)
    for key in ("artifact_sha256", "source_sha256", "web_sha256"):
        if evidence.get(key) != manifest[key]:
            raise ProgramReleaseError("验证的实际版本或网页资源与候选制品不符")
    applied = evidence.get("applied_migrations")
    if (
        not isinstance(applied, list) or not applied
        or any(not isinstance(row, list) or len(row) != 2 or not all(isinstance(value, str) for value in row) for row in applied)
        or sorted({tuple(row) for row in applied}) != list(map(tuple, applied))
    ):
        raise ProgramReleaseError("验证结果缺少数据库迁移记录")
    _digest_value(evidence.get("database_schema_sha256"))
    _digest_value(evidence.get("download_sha256"))
    if type(evidence.get("download_id")) is not int or evidence["download_id"] <= 0:
        raise ProgramReleaseError("验证结果缺少确切下载版本")
    record = {
        **evidence, "artifact_sha256": digest, "operator": _operator(), "at": _now(),
        "environment": "isolated-market-loopback",
    }
    with _lock(Path(store) / "store.lock"):
        directory = Path(store) / "validation"
        directory.mkdir(mode=0o700, exist_ok=True)
        _private(directory)
        _write_json(_validation_path(store, digest), record)
    return record


def _backup(instance, data):
    secret = data / "secret.key"
    if secret.is_symlink() or not secret.is_file():
        raise ProgramReleaseError("独立市场数据缺少配套密钥，无法备份")
    backups = instance / "backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    _private(backups)
    target = Path(tempfile.mkdtemp(prefix="before-", dir=backups))
    database = target / "market.sqlite3"
    try:
        with (
            closing(sqlite3.connect((data / "market.sqlite3").as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(database)) as destination,
        ):
            source.backup(destination)
            if destination.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ProgramReleaseError("独立市场数据库备份校验失败")
        database.chmod(0o600)
        shutil.copyfile(secret, target / "secret.key")
        (target / "secret.key").chmod(0o600)
        return target.name, _file_sha(database)
    except (OSError, sqlite3.Error, ProgramReleaseError):
        shutil.rmtree(target)
        raise


def _rollback_target(state):
    return next((row for row in reversed(state.get("confirmed", []))
                 if row["digest"] != state["selected"]), None)


def _phase(instance, state, stage, **evidence):
    operation = state["operation"]
    operation.update(stage=stage, at=_now(), **evidence)
    state["history"].append({**operation, "action": stage, "operator": _operator()})
    _write_json(instance / INSTANCE, state)


def _select(instance, digest, action, operation_id=None, expected=None):
    instance, _ = _instance(instance)
    with _lock(instance / "instance.lock"), _lock(instance / "readback.lock"):
        _, state = _instance(instance)
        if state["mode"] != "deployment":
            raise ProgramReleaseError("程序采用及回退仅支持独立部署实例")
        previous = state["selected"]
        if operation_id is not None:
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{8,100}", operation_id):
                raise ProgramReleaseError("切换操作编号格式不正确")
            prior_action = next((row for row in state["history"]
                                 if row.get("operation_id") == operation_id and row["action"] in {"adopt", "rollback"}), None)
            if prior_action:
                if (prior_action["from"], prior_action["to"], prior_action["action"]) != (expected, digest, action):
                    raise ProgramReleaseError("操作编号已绑定另一项程序切换")
                return instance_status(instance)
        if (operation_id is not None or expected is not None) and expected != previous:
            raise ProgramReleaseError("实际选定程序已变化，请重新读取记录")
        store = state["release_root"]
        manifest = verify_release(store, digest)
        artifact = _artifact_path(store, digest)
        try:
            evidence = _validated(store, digest)
        except ProgramReleaseError as error:
            raise ProgramReleaseError("候选缺少匹配的独立验证记录") from error
        target = _rollback_target(state)
        if action == "rollback" and (not target or digest != target["digest"]):
            raise ProgramReleaseError("回退必须指定本实例上一个确实生效的兼容工件")
        if previous and action == "adopt":
            prior = _manifest(_artifact_path(store, previous), previous)
            if manifest["migration_sha256"] != prior["migration_sha256"]:
                raise ProgramReleaseError("程序迁移清单不同，本入口只切换兼容数据的制品")
        if not (instance / "data").exists():
            _check_dependencies(artifact)
        data = _prepare_data(instance, state, artifact, digest)
        database = _database_identity(data)
        _require_compatible(database, evidence)
        if digest == previous and state.get("operation"):
            return instance_status(instance)
        backup, backup_sha = _backup(instance, data)
        state["selected"] = digest
        state["operation"] = {"operation_id": operation_id or uuid.uuid4().hex, "from": previous,
                              "to": digest, "stage": "selected", "at": _now()}
        state["history"].append({
            **state["operation"], "action": action, "operator": _operator(),
            "backup": backup, "backup_sha256": backup_sha, **database,
        })
        _write_json(instance / INSTANCE, state)
    return instance_status(instance)


def adopt(instance, digest, operation_id=None, expected=None):
    """Select an explicitly validated fixed artifact while the instance is stopped."""
    return _select(instance, digest, "adopt", operation_id, expected)


def rollback(instance, digest, operation_id=None, expected=None):
    """Select a previously confirmed artifact and keep the current database."""
    return _select(instance, digest, "rollback", operation_id, expected)


def _public(manifest):
    return {key: manifest[key] for key in PUBLIC_FIELDS}


def instance_status(instance):
    """Return safe metadata about selections, evidence and compatibility."""
    instance, state = _instance(instance)
    store = Path(state["release_root"])
    releases = {}
    artifacts = store / "artifacts"
    for path in _private(artifacts).iterdir() if artifacts.exists() else ():
        if SHA256.fullmatch(path.name):
            try:
                release = _public(_manifest(path, path.name))
            except (ProgramReleaseError, KeyError):
                continue
            evidence_path = _validation_path(store, path.name)
            try:
                release["validation"] = _validated(store, path.name) if evidence_path.exists() else None
            except ProgramReleaseError:
                release["validation"] = None
            releases[path.name] = release
    selected = releases.get(state["selected"])
    target = _rollback_target(state)
    previous = releases.get(target["digest"]) if target else None
    confirmed = state.get("confirmed", [])
    last_confirmed = confirmed[-1] if confirmed else None
    rollback_reason = None
    if not previous:
        rollback_reason = "上一个生效工件无法核验" if target else "没有上一个实际生效工件"
    elif not previous["validation"]:
        rollback_reason = "上一个制品缺少验证记录"
    else:
        try:
            verify_release(store, previous["artifact_sha256"])
            actual = _database_identity(instance / "data")
            _require_compatible(actual, previous["validation"])
            _require_compatible(actual, target)
        except (ProgramReleaseError, OSError) as error:
            rollback_reason = str(error)
    return {
        "selected": selected, "previous": previous, "history": state["history"],
        "operation": state.get("operation"), "last_confirmed": last_confirmed,
        "candidates": sorted(releases.values(), key=lambda release: release["sealed_at"], reverse=True),
        "rollback_available": rollback_reason is None, "rollback_reason": rollback_reason,
    }


def run(instance, candidate=None):
    """Run the fixed program in front, holding its exclusive lock for its lifetime."""
    instance, _ = _instance(instance)
    with _lock(instance / "instance.lock") as descriptor:
        _, state = _instance(instance)
        if state["mode"] == "validation":
            if not candidate:
                raise ProgramReleaseError("验证实例启动时须明确指定候选摘要")
            check_path = instance / "candidate.txt"
            if check_path.exists() and _read_json(check_path).get("artifact_sha256") != candidate:
                raise ProgramReleaseError("请用新的验证实例核另一份候选")
        elif candidate:
            raise ProgramReleaseError("部署实例只能启动已明确采用的制品")
        digest = candidate or state["selected"]
        if not digest:
            raise ProgramReleaseError("此独立实例还没有采用程序制品")
        store = state["release_root"]
        boot = None
        if state["mode"] == "deployment":
            with _lock(instance / "readback.lock"):
                if not state.get("operation"):
                    state["operation"] = {"operation_id": uuid.uuid4().hex, "from": None, "to": digest}
                boot = uuid.uuid4().hex
                _phase(instance, state, "starting", boot=boot, pid=os.getpid(), failure=None)
        try:
            verify_release(store, digest)
            artifact = _artifact_path(store, digest)
            _check_dependencies(artifact)
            data = _prepare_data(instance, state, artifact, digest)
            if boot:
                _require_compatible(_database_identity(data), _validated(store, digest))
            else:
                _write_json(check_path, {"artifact_sha256": digest})
            env = _release_environment(instance, state, artifact, digest, data)
            if boot:
                env["MARKET_PROGRAM_BOOT"] = boot
            os.set_inheritable(descriptor, True)
            os.chdir(artifact)
            bind = '0.0.0.0' if env.get('MARKET_LAN_ADDRESSES') else '127.0.0.1'
            os.execve(sys.executable, [
                sys.executable, "-B", str(artifact / "manage.py"), "runserver",
                f"{bind}:{state['port']}", "--noreload", "--insecure",
            ], env)
        except (OSError, sqlite3.Error, ProgramReleaseError) as error:
            if boot:
                with _lock(instance / "readback.lock"):
                    _, current = _instance(instance)
                    if current["operation"]["boot"] == boot:
                        _phase(instance, current, "failed", failure=str(error)[:300])
            raise


def running_release():
    """Identify the actual fixed program and database of this market process."""
    digest = os.environ.get("MARKET_PROGRAM_RELEASE")
    instance_name = os.environ.get("MARKET_PROGRAM_INSTANCE")
    if not digest or not instance_name:
        return None
    from django.conf import settings

    instance, state = _instance(instance_name)
    artifact = _artifact_path(state["release_root"], digest)
    if (
        Path(settings.ROOT) != artifact or Path(settings.STATE) != instance / "data"
        or (state["mode"] == "deployment" and state["selected"] != digest)
    ):
        raise ProgramReleaseError("真实运行路径与所选市场制品或数据目录不一致")
    manifest = _manifest(artifact, digest)
    if manifest["source_sha256"] != settings.MARKET_SOURCE_SHA256:
        raise ProgramReleaseError("真实运行源码指纹与制品清单不一致")
    return {
        **_public(manifest),
        "runtime": {
            "pid": os.getpid(), "port": state["port"], "environment": state["mode"],
            "boot": os.environ.get("MARKET_PROGRAM_BOOT"),
            **_database_identity(instance / "data"),
        },
    }


def summary():
    """Read the program version for the authenticated market operator UI."""
    running = running_release()
    if running is None:
        return {
            "current": None, "selected": None, "candidates": [], "previous": None, "history": [],
            "operation": None, "last_confirmed": None,
            "rollback_available": False, "rollback_reason": "当前市场由工作目录中的源码启动",
        }
    return {"current": running, **instance_status(os.environ["MARKET_PROGRAM_INSTANCE"])}


def _http_get(opener, url, limit, payload=None, csrf=None):
    data = _json(payload) if payload is not None else None
    headers = {"Content-Type": "application/json", "X-CSRFToken": csrf} if data else {}
    with opener.open(urllib.request.Request(url, data, headers), timeout=20) as response:
        if response.url != url:
            raise ProgramReleaseError("验证请求发生重定向")
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ProgramReleaseError("验证响应超过约定大小")
        return body, response.headers


def _http_api(opener, origin, route, payload=None, csrf=None):
    body, _ = _http_get(opener, f"{origin}/api/v1/{route}", 4 * 1024 * 1024, payload, csrf)
    result = json.loads(body)
    if result.get("ok") is not True or not isinstance(result.get("result"), dict):
        raise ProgramReleaseError(f"真实接口核验失败 {route}")
    return result["result"]


def verify_candidate(instance, digest, download_id, download_sha256):
    """Read the live candidate, login, browse, and verify the exact package/asset bytes."""
    instance, state = _instance(instance)
    if state["mode"] != "validation":
        raise ProgramReleaseError("验证仅在专用验证实例中执行")
    if _read_json(instance / "candidate.txt").get("artifact_sha256") != digest:
        raise ProgramReleaseError("当前验证实例启动的候选与指定摘要不符")
    _digest_value(download_sha256)
    manifest = verify_release(state["release_root"], digest)
    origin = f"http://127.0.0.1:{state['port']}"
    cookies = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(cookies))
    return _validate_http(instance, digest, download_id, download_sha256, manifest, origin, cookies, opener)


def _probe_program(origin, opener, digest, manifest):
    _, home = _http_get(opener, origin + "/", 4 * 1024 * 1024)
    contract = _http_api(opener, origin, "contract")
    actual = contract.get("program_release") or {}
    if (
        actual.get("artifact_sha256") != digest
        or contract.get("source_sha256") != manifest["source_sha256"]
        or home.get("X-Market-Build") != manifest["source_sha256"]
    ):
        raise ProgramReleaseError("实际 HTTP 版本和首页构建与固定工件不符")
    assets = {}
    for path, expected in manifest["files"].items():
        if (path.startswith("market/static/") and path.endswith((".js", ".css"))) or (
            path.startswith("market/static/product-screenshots/") and path.endswith(".webp")
        ):
            name = path.removeprefix("market/static/")
            body, headers = _http_get(opener, f"{origin}/assets/{manifest['source_sha256']}/{name}", 4 * 1024 * 1024)
            if _sha(body) != expected or headers.get("X-Market-Build") != manifest["source_sha256"]:
                raise ProgramReleaseError(f"实际网页资源与固定候选不符 {name}")
            assets[name] = expected
    return actual, assets


def confirm(instance, operation_id=None):
    """Confirm the exact program boot using its real HTTP interface and current database."""
    instance, state = _instance(instance)
    operation = state.get("operation")
    if state["mode"] != "deployment" or not operation or operation["stage"] not in {"starting", "started", "active"}:
        raise ProgramReleaseError("当前部署没有可核验的启动记录")
    if operation_id is not None and operation["operation_id"] != operation_id:
        raise ProgramReleaseError("待核验的切换操作已变化")
    digest, boot, pid = state["selected"], operation["boot"], operation["pid"]
    origin = f"http://127.0.0.1:{state['port']}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    answered = False
    try:
        manifest = verify_release(state["release_root"], digest)
        actual, assets = _probe_program(origin, opener, digest, manifest)
        answered = True
        runtime = actual.get("runtime") or {}
        database = _database_identity(instance / "data")
        _require_compatible(database, _validated(state["release_root"], digest))
        _require_compatible(database, runtime)
        if runtime.get("boot") != boot or runtime.get("pid") != pid:
            raise ProgramReleaseError("实际 HTTP 服务不是本次登记启动的进程")
        with _lock(instance / "readback.lock"):
            _, current = _instance(instance)
            _same_boot(current, operation)
            if current["operation"]["stage"] == "starting":
                _phase(instance, current, "started")
        catalog = _http_api(opener, origin, "catalog")
        if not isinstance(catalog.get("items"), list) or type(catalog.get("total")) is not int:
            raise ProgramReleaseError("实际公开目录缺少预期数据")
        live = _http_api(opener, origin, "contract").get("program_release") or {}
        if (live.get("runtime") or {}).get("boot") != boot:
            raise ProgramReleaseError("读回期间实际启动已变化")
        with _lock(instance / "readback.lock"):
            _, current = _instance(instance)
            _same_boot(current, operation)
            # Verify that the runserver process still owns the deployment lock.
            try:
                with _lock(instance / "instance.lock"):
                    stopped = True
            except ProgramReleaseError:
                stopped = False
            if stopped or not _pid_alive(pid):
                raise ProgramReleaseError("确认前实际市场进程已经退出")
            if current["operation"]["stage"] != "active":
                receipt = {"digest": digest, "operation_id": operation["operation_id"], "boot": boot, "pid": pid,
                           "at": _now(), **database, "source_sha256": manifest["source_sha256"],
                           "web_sha256": manifest["web_sha256"], "assets": len(assets), "catalog_total": catalog["total"]}
                current.setdefault("confirmed", []).append(receipt)
                _phase(instance, current, "active", readback=receipt)
    except (urllib.error.URLError, OSError, ValueError, KeyError, sqlite3.Error) as error:
        with _lock(instance / "readback.lock"):
            _, current = _instance(instance)
            if ((current.get("operation") or {}).get("boot") == boot and
                    current["operation"]["stage"] in {"starting", "started"} and
                    (answered or not _pid_alive(pid) or isinstance(error, ProgramReleaseError))):
                _phase(instance, current, "failed", failure=str(error)[:300])
        raise ProgramReleaseError("实例读回未确认生效：" + str(error)[:300]) from error
    return instance_status(instance)


def _same_boot(state, operation):
    current = state.get("operation") or {}
    if (current.get("boot") != operation["boot"] or current.get("operation_id") != operation["operation_id"]
            or current.get("stage") not in {"starting", "started", "active"}):
        raise ProgramReleaseError("切换操作或启动实例已变化，读回已作废")


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def _validate_http(instance, digest, download_id, download_sha256, manifest, origin, cookies, opener):
    try:
        actual, assets = _probe_program(origin, opener, digest, manifest)
        data = instance / "data"
        account = _read_json(data / "local-accounts.json")["reader"]
        csrf = next((cookie.value for cookie in cookies if cookie.name == "csrftoken"), None)
        if not csrf:
            raise ProgramReleaseError("实际登录缺少 CSRF cookie")
        login = _http_api(opener, origin, "session", {"username": account["username"], "password": account["password"]}, csrf)
        if not login.get("authenticated") or login.get("username") != account["username"]:
            raise ProgramReleaseError("实际市场账号登录验证失败")
        catalog = _http_api(opener, origin, "catalog")
        if not catalog.get("items"):
            raise ProgramReleaseError("候选目录缺少已发布样例")
        download, headers = _http_get(opener, f"{origin}/api/v1/versions/{download_id}/download", 21 * 1024 * 1024)
        if _sha(download) != download_sha256 or headers.get("X-Artifact-SHA256") != download_sha256:
            raise ProgramReleaseError("实际确切版本下载摘要不符")
    except (urllib.error.URLError, OSError, ValueError, KeyError) as error:
        if isinstance(error, ProgramReleaseError):
            raise
        raise ProgramReleaseError(f"候选独立运行验证失败 {type(error).__name__}") from error
    return record_validation(instance, digest, {
        "artifact_sha256": digest, "source_sha256": manifest["source_sha256"],
        "web_sha256": manifest["web_sha256"], "assets": assets,
        **_database_identity(data), "download_id": download_id,
        "download_sha256": download_sha256, "catalog_total": catalog["total"],
        "checks": ["startup", "login", "catalog", "assets", "download", "migrations"],
    })
