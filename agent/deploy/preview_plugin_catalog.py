"""Propose a Linux catalog for an explicit first install or a previously approved owner set."""
import argparse
import ast
import base64
import hashlib
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1] / "plugins"
MARKET_ARCHIVED_PLUGIN = "ocr"


def _legacy_bytes(path, maximum):
    if (not path.is_absolute() or '..' in path.parts
            or any(parent.is_symlink() for parent in (path, *path.parents))
            or not path.is_file()):
        raise ValueError("invalid legacy file")
    with path.open('rb') as source:
        data = source.read(maximum + 1)
    if not 0 < len(data) <= maximum:
        raise ValueError("invalid legacy file size")
    return data


def _literal_assignment(data, name):
    tree = ast.parse(data)
    values = [statement.value for statement in tree.body if isinstance(statement, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == name for target in statement.targets)]
    if len(values) != 1:
        raise ValueError("missing unique fixed assignment")
    return ast.literal_eval(values[0])


def legacy_reference(root, serve_sha256):
    """Read only the fixed 0.6.14 entry list from a previously identified program image."""
    try:
        serve = _legacy_bytes(root / 'plugins/_runtime/serve.py', 512 * 1024)
        if (not re.fullmatch('[0-9a-f]{64}', serve_sha256 or '')
                or hashlib.sha256(serve).hexdigest() != serve_sha256):
            raise ValueError("legacy entry digest mismatch")
        version = _legacy_bytes(root / 'apps/server/app/version.py', 64 * 1024)
        if _literal_assignment(version, '__version__') != '0.6.14':
            raise ValueError("wrong predecessor version")
        directories = _literal_assignment(serve, 'NATIVE_PLUGIN_DIRECTORIES')
        if (type(directories) is not tuple or len(directories) != 30
                or any(type(dirname) is not str or not re.fullmatch('[a-z][a-z0-9_]{0,63}', dirname)
                       for dirname in directories)
                or len(set(directories)) != len(directories)):
            raise ValueError("invalid legacy directory list")
        entries, seen = [], set()
        for dirname in directories:
            content = _legacy_bytes(root / 'plugins' / dirname / 'plugin.json', 1024 * 1024)
            identifier = json.loads(content)['plugin_type']
            if (type(identifier) is not str or not re.fullmatch('[a-z][a-z0-9_-]{0,127}', identifier)
                    or identifier in seen):
                raise ValueError("invalid legacy identifier")
            seen.add(identifier)
            entries.append({
                "plugin_id": identifier, "plugin_dir": f"/app/plugins/{dirname}",
                "manifest_base64": base64.b64encode(content).decode("ascii"),
                "manifest_sha256": hashlib.sha256(content).hexdigest(),
            })
        data = _catalog_bytes(entries)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("legacy reference too large")
        return data
    except (OSError, ValueError, TypeError, KeyError, SyntaxError, RecursionError):
        raise SystemExit("legacy_source_invalid") from None


def _catalog_bytes(entries):
    return (json.dumps({"version": 1, "plugins": entries}, ensure_ascii=False,
                       sort_keys=True, separators=(",", ":")) + "\n").encode()


def initial_candidate(directories):
    """Read only the explicitly selected manifests from this program tree."""
    from dsh_plugin_runtime.manifest_catalog import read_manifest_catalog
    from dsh_plugin_runtime.public_services import parse_optional_dependencies

    if (not 1 <= len(directories) <= 256 or len(set(directories)) != len(directories)
            or any(not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', name) for name in directories)):
        raise SystemExit("initial_catalog_invalid: select unique plugin directory names")
    entries = []
    encoded_size = 0
    for name in directories:
        if name == MARKET_ARCHIVED_PLUGIN:
            raise SystemExit("initial_catalog_invalid: OCR is archived")
        directory = ROOT / name
        try:
            content = _legacy_bytes(directory / 'plugin.json', 1024 * 1024)
            identifier = json.loads(content)['plugin_type']
            if not isinstance(identifier, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', identifier):
                raise ValueError("invalid plugin identifier")
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            raise SystemExit(f"initial_catalog_invalid: {name}: missing or invalid declaration") from None
        if identifier == MARKET_ARCHIVED_PLUGIN:
            raise SystemExit("initial_catalog_invalid: OCR is archived")
        encoded = base64.b64encode(content).decode('ascii')
        encoded_size += len(encoded)
        if encoded_size > 16 * 1024 * 1024:
            raise SystemExit("initial_catalog_invalid: catalog size limit exceeded")
        entries.append({
            "plugin_id": identifier, "plugin_dir": str(directory),
            "manifest_base64": encoded, "manifest_sha256": hashlib.sha256(content).hexdigest(),
        })
    data = _catalog_bytes(entries)
    if len(data) > 16 * 1024 * 1024:
        raise SystemExit("initial_catalog_invalid: catalog size limit exceeded")
    try:
        # The runtime reader validates schema, duplicate IDs and the selected root
        # using exactly the bytes that will be returned for independent approval.
        with TemporaryDirectory() as temp:
            candidate = Path(temp).resolve() / 'initial.json'
            candidate.write_bytes(data)
            selected = read_manifest_catalog(candidate, hashlib.sha256(data).hexdigest(), plugin_root=ROOT)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        raise SystemExit("initial_catalog_invalid: runtime catalog validation rejected the selection") from None
    for name, manifest in selected.items():
        optional = parse_optional_dependencies(manifest.metadata)['plugins']
        missing = sorted(set(manifest.dependencies) - set(optional) - selected.keys())
        if missing:
            raise SystemExit(f"initial_catalog_invalid: {name} requires selected plugins: {', '.join(missing)}")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--previous-catalog", type=Path)
    source.add_argument("--legacy-image-root", type=Path)
    source.add_argument("--initial-plugin", metavar="DIRECTORY", action="append",
                        help="first install only; repeat for each plugin directory in this image")
    parser.add_argument("--previous-sha256")
    parser.add_argument("--legacy-serve-sha256")
    parser.add_argument("--omit-retired-datasource", action="store_true")
    parser.add_argument("--omit-market-archived-ocr", action="store_true",
                        help="remove the archived OCR owner from a verified predecessor catalog")
    args = parser.parse_args()
    omit_previous_owner = args.omit_retired_datasource or args.omit_market_archived_ocr
    if args.omit_retired_datasource and args.omit_market_archived_ocr:
        parser.error("OCR withdrawal must be a separate catalog operation")
    if args.initial_plugin is not None:
        if args.previous_sha256 is not None or args.legacy_serve_sha256 is not None or omit_previous_owner:
            parser.error("initial preview takes no legacy or evolution options")
        data = initial_candidate(args.initial_plugin)
        print("UNAPPROVED initial candidate SHA256:", hashlib.sha256(data).hexdigest(), file=sys.stderr)
        sys.stdout.buffer.write(data)
        return
    if args.legacy_image_root is not None:
        if not args.legacy_serve_sha256 or args.previous_sha256 is not None or omit_previous_owner:
            parser.error("legacy extraction needs --legacy-serve-sha256 and no evolution options")
        data = legacy_reference(args.legacy_image_root, args.legacy_serve_sha256)
        print("UNAPPROVED legacy reference SHA256:", hashlib.sha256(data).hexdigest(), file=sys.stderr)
        sys.stdout.buffer.write(data)
        return
    if not args.previous_sha256 or args.legacy_serve_sha256 is not None:
        parser.error("catalog preview needs --previous-sha256 and no legacy options")
    from dsh_plugin_runtime.manifest_catalog import read_manifest_catalog

    raw = args.previous_catalog.read_bytes()
    if len(raw) > 16 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != args.previous_sha256:
        raise SystemExit("previous catalog does not match its approved SHA256")
    old = json.loads(raw)
    if set(old) != {"version", "plugins"} or type(old["version"]) is not int or old["version"] != 1:
        raise SystemExit("unsupported previous catalog")
    entries = []
    changes = []
    selected = []
    for row in old["plugins"]:
        if row["plugin_id"] == MARKET_ARCHIVED_PLUGIN:
            directory = ROOT / MARKET_ARCHIVED_PLUGIN
            if not args.omit_market_archived_ocr:
                raise SystemExit("OCR is archived; explicitly request omission from the predecessor catalog")
            if (row["plugin_dir"] != str(directory)
                    or (directory / "plugin.json").exists()
                    or (directory / "plugin.json").is_symlink()
                    or "remove market-archived ocr" in changes):
                raise SystemExit("invalid OCR archive transition")
            embedded = base64.b64decode(row["manifest_base64"], validate=True)
            if (hashlib.sha256(embedded).hexdigest() != row["manifest_sha256"]
                    or json.loads(embedded).get("plugin_type") != MARKET_ARCHIVED_PLUGIN):
                raise SystemExit("invalid OCR predecessor declaration")
            changes.append("remove market-archived ocr")
        elif (row["plugin_id"] == "datasource" and row["plugin_dir"] == str(ROOT / "datasource")
                and not (ROOT / "datasource").exists()):
            if not args.omit_retired_datasource:
                raise SystemExit("retired datasource in reference; review and explicitly request omission")
            embedded = base64.b64decode(row["manifest_base64"], validate=True)
            if (hashlib.sha256(embedded).hexdigest() != row["manifest_sha256"]
                    or json.loads(embedded).get("plugin_type") != "datasource"
                    or "remove absent datasource" in changes):
                raise SystemExit("invalid retired datasource reference")
            changes.append("remove absent datasource")
        else:
            selected.append(row)
    if args.omit_market_archived_ocr and "remove market-archived ocr" not in changes:
        raise SystemExit("predecessor catalog contains no OCR owner to omit")
    # Validate every retained old declaration using the public runtime reader.
    with TemporaryDirectory() as temp:
        retained = Path(temp).resolve() / "retained.json"
        check = json.dumps({"version": 1, "plugins": selected}).encode()
        retained.write_bytes(check)
        approved = read_manifest_catalog(retained, hashlib.sha256(check).hexdigest(), plugin_root=ROOT)
    if args.omit_market_archived_ocr:
        from dsh_plugin_runtime.public_services import parse_optional_dependencies

        for name, manifest in approved.items():
            optional = parse_optional_dependencies(manifest.metadata)
            if MARKET_ARCHIVED_PLUGIN in set(manifest.dependencies) | set(optional['plugins']):
                raise SystemExit(f"{name}: predecessor must remove the OCR dependency before withdrawal")
        # Cordis accepts one withdrawal with all other declarations byte-equivalent.
        entries = selected
    else:
        for row in selected:
            name = row["plugin_id"]
            root = Path(approved[name].plugin_dir)
            source = root / "plugin.json"
            if source.is_symlink() or not source.is_file():
                raise SystemExit(f"{name}: image has no matching plugin declaration")
            content = source.read_bytes()
            manifest = json.loads(content)
            if manifest.get("plugin_type") != name:
                raise SystemExit(f"{name}: image declaration has a different plugin ID")
            digest = hashlib.sha256(content).hexdigest()
            if digest != row["manifest_sha256"]:
                changes.append(f"review declaration update for {name}")
            entries.append({
                "plugin_id": name, "plugin_dir": str(root),
                "manifest_base64": base64.b64encode(content).decode(),
                "manifest_sha256": digest,
            })
    if not entries:
        raise SystemExit("empty candidate catalog")
    data = _catalog_bytes(entries)
    for change in changes:
        print(change, file=sys.stderr)
    print("UNAPPROVED candidate SHA256:", hashlib.sha256(data).hexdigest(), file=sys.stderr)
    sys.stdout.buffer.write(data)


if __name__ == "__main__":
    main()
