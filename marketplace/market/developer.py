"""Fixed public developer artifacts for the isolated market."""
import io
import json
from pathlib import Path
import platform
import zipfile

from django.http import HttpResponse

from . import reference
from .services import MarketError
from .validation import digest


SDK_NAME = 'dsh_plugin_sdk-1.0.0-py3-none-any.whl'
EXAMPLE_NAME = 'dsh-market-reference-tool-1.0.1.zip'
EXAMPLE_SHA256 = '68a0c9069ee74aaee5aa1fd10b6ac99a13b873f785f8275218c4127cde09b0e4'
EXAMPLE_ROOT = Path(__file__).resolve().parents[1] / 'examples' / 'reference_tool'
EXAMPLE_FILES = (
    'package_reference.py',
    'LICENSE.txt',
    'DESIGN.md',
    'plugin.json',
    'pyproject.toml',
    'market_reference_tool/__init__.py',
)
PACKAGE_COMMAND = 'python -I -B package_reference.py'
LOCAL_COMMANDS = f'''unzip {EXAMPLE_NAME}
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --no-index --no-deps ./{SDK_NAME}
cd reference_tool
python -I -B verify_reference.py'''
REFERENCE_CASE = {
    'description': '核对输入文本的字符数',
    'method': 'invoke',
    'arguments': 'payload_principal',
    'input': {'action': 'count', 'text': '市场参考'},
    'expected': {'ok': True, 'result': {'characters': 4}},
}
README = f'''# 文档统计示例 1.0.1

在空目录保存配套的固定 SDK wheel 和示例 ZIP。示例及 SDK 要求 Python 3.11 或更新版本。
用 `shasum -a 256 文件名` 计算下载摘要，与市场开发者指南中对应的 SHA-256 比对。
在下载目录执行：

```sh
{LOCAL_COMMANDS}
```

试着更换 plugin.json 的 plugin_type，修改 market_reference_tool/__init__.py 的计数规则，
按新的业务预期更新 reference_case.json，再运行自测。脚本使用临时数据目录及合成身份。

在 reference_tool 目录生成供市场上传的源码包：

```sh
{PACKAGE_COMMAND}
```

用具备作者权限的市场账号建立草稿，把 reference_case.json 的内容填入市场版本的参考用例。
上传 tar.gz，检查通过后提交另一账号审核。发布后可按版本比对下载摘要。
版本更新时同步更新 plugin.json、pyproject.toml、市场草稿和包文件名。
'''
VERIFY_REFERENCE = '''"""Run the example's public reference case with the installed SDK."""
import importlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from dsh_plugin_sdk.contracts import HostContext
from dsh_plugin_sdk.identity import Principal


def matches(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and matches(actual[key], value) for key, value in expected.items()
        )
    return type(actual) is type(expected) and actual == expected


def main():
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / 'plugin.json').read_text(encoding='utf-8'))
    case = json.loads((root / 'reference_case.json').read_text(encoding='utf-8'))
    hosting = manifest['hosting']
    if case['method'] != hosting['interface']['mode'] or case['method'] not in ('query', 'invoke'):
        raise SystemExit('参考用例方法须与 hosting.interface.mode 一致。')
    sys.path.insert(0, str(root / hosting['python_path']))
    module, name = hosting['entrypoint'].split(':')
    factory = getattr(importlib.import_module(module), name)
    principal = Principal('reference', 'local-check', frozenset())
    with TemporaryDirectory(prefix='dsh-reference-') as name:
        plugin = factory(HostContext(manifest['plugin_type'], root, Path(name), {}, {}, None, principal=principal))
        args = [case['input']]
        if case['arguments'] == 'payload_principal':
            args.append(principal)
        try:
            if hasattr(plugin, 'start'):
                plugin.start()
            result = getattr(plugin, case['method'])(*args)
        finally:
            if hasattr(plugin, 'stop'):
                plugin.stop()
    if not matches(result, case['expected']):
        raise SystemExit(f'业务结果与预期不一致：{result!r}')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
'''


def _example_zip() -> bytes:
    files = {}
    for name in EXAMPLE_FILES:
        path = EXAMPLE_ROOT / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise OSError('示例源文件须为固定目录内的常规文件')
        files[name] = path.read_bytes()
    files.update({
        'README.md': README.encode('utf-8'),
        'reference_case.json': (json.dumps(REFERENCE_CASE, ensure_ascii=False, indent=2) + '\n').encode('utf-8'),
        'verify_reference.py': VERIFY_REFERENCE.encode('utf-8'),
    })
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        for name, content in sorted(files.items()):
            entry = zipfile.ZipInfo(f'reference_tool/{name}')
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content)
    return output.getvalue()


def _read_artifact(name: str) -> tuple[bytes, str, str]:
    if name == SDK_NAME:
        load, expected, content_type = reference.SDK_WHEEL.read_bytes, reference.SDK_SHA256, 'application/octet-stream'
    elif name == EXAMPLE_NAME:
        load, expected, content_type = _example_zip, EXAMPLE_SHA256, 'application/zip'
    else:
        raise MarketError('not_found', '开发工件不存在', 404)
    try:
        raw = load()
    except (OSError, RuntimeError):
        raise MarketError('temporarily_unavailable', '固定开发工件暂不可用', 503) from None
    if digest(raw) != expected:
        raise MarketError('temporarily_unavailable', '固定开发工件摘要不匹配', 503)
    return raw, expected, content_type


def _artifact_info(name: str, sha256: str) -> dict:
    try:
        _read_artifact(name)
        available = True
    except MarketError:
        available = False
    return {'name': name, 'sha256': sha256, 'url': f'/api/v1/developer/{name}', 'available': available}


def info() -> dict:
    """Return the public guide's versioned examples and download metadata."""
    return {
        'api_version': 1,
        'sdk_version': '1.0.0',
        'python_requires': '>=3.11',
        'reference_python': platform.python_version(),
        'artifacts': {
            'sdk': _artifact_info(SDK_NAME, reference.SDK_SHA256),
            'example': _artifact_info(EXAMPLE_NAME, EXAMPLE_SHA256),
        },
        'case': REFERENCE_CASE,
        'local_commands': LOCAL_COMMANDS,
        'package_command': PACKAGE_COMMAND,
    }


def download(name: str) -> HttpResponse:
    """Serve only a named fixed artifact whose bytes match its published digest."""
    raw, sha256, content_type = _read_artifact(name)
    response = HttpResponse(raw, content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{name}"'
    response['X-Artifact-SHA256'] = sha256
    response['Cache-Control'] = 'no-store'
    return response
