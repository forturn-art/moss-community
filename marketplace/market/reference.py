"""Run the public factory in an OS sandbox, never in the website interpreter."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import zipfile
import sys
import tempfile
from datetime import datetime, timezone
from .validation import ValidationError, canonical, digest, validate_reference_case

SDK_WHEEL=Path(os.environ.get('MARKET_REFERENCE_SDK_WHEEL',str(Path(__file__).resolve().parents[1]/'reference-dependencies/dsh_plugin_sdk-1.0.0-py3-none-any.whl')))
SDK_SHA256='d06f65a283bb14d9d4761be306ad85fae9c4b0fe4ef341ab5b34954c3bf8b90d'
WORKER=Path(__file__).with_name('reference_worker.py')

def sdk_files():
    raw=SDK_WHEEL.read_bytes()
    if digest(raw)!=SDK_SHA256:raise ValueError('固定公开SDK工件摘要不匹配')
    with zipfile.ZipFile(SDK_WHEEL) as wheel:
        return {name:wheel.read(name) for name in wheel.namelist() if name.startswith('dsh_plugin_sdk/') and name.endswith('.py')}

def environment():
    try:
        files=sdk_files();hashes={name:digest(raw) for name,raw in files.items()};available=True
    except (OSError,ValueError,zipfile.BadZipFile):hashes={};available=False
    return {'runner':'dsh-public-factory-reference/v1','python':platform.python_version(),'sdk':'dsh-plugin-sdk 1.0.0','sdk_sha256':digest(canonical(hashes)),'sdk_artifact':SDK_WHEEL.name,'sdk_artifact_sha256':SDK_SHA256,'sdk_available':available,'sandbox':'macOS Seatbelt deny-default, no network, no customer paths','host_runtime':'未使用客户Cordis；仅公开factory/start/health/query或invoke最小调用'}

def matches_expected(actual,expected):
    if isinstance(expected,dict):return isinstance(actual,dict) and all(key in actual and matches_expected(actual[key],value) for key,value in expected.items())
    return type(actual) is type(expected) and actual==expected

def result_frame(stdout):
    prefix = 'MARKET_RESULT:'
    frame = next((line[len(prefix):] for line in reversed(stdout.splitlines()) if line.startswith(prefix)), '')
    result = json.loads(frame)
    if not isinstance(result, dict):
        raise ValueError('参考进程回执须为对象')
    return result


def aap_receipt(package, case, fresh_after):
    directory = os.environ.get('MARKET_AAP_RECEIPTS')
    artifact_sha = package.get('sha256')
    if not directory or not re.fullmatch(r'[0-9a-f]{64}', artifact_sha or ''):
        return None
    try:
        root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(root)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                return None
            descriptor = os.open(artifact_sha + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=root)
            with os.fdopen(descriptor, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    return None
                raw = stream.read(65537)
                if len(raw) > 65536:
                    return None
        finally:
            os.close(root)
        receipt = json.loads(raw)
        if not isinstance(receipt, dict) or receipt.get('schema_version') != 1:
            return None
        verified_at = datetime.fromisoformat(receipt['verified_at'])
        if verified_at.utcoffset() is None or verified_at > datetime.now(timezone.utc):
            return None
        if fresh_after is not None and verified_at <= fresh_after:
            return None
        manifest = package['manifest']
        if (receipt.get('plugin_id') != manifest['plugin_type'] or receipt.get('version') != manifest['version']
                or receipt.get('artifact_sha256') != artifact_sha
                or receipt.get('case_sha256') != digest(canonical(case))
                or not re.fullmatch(r'[0-9A-Za-z_.-]{1,80}', receipt.get('aap_version', ''))
                or not re.fullmatch(r'[0-9A-Za-z_.-]{8,100}', receipt.get('run_id', ''))
                or not matches_expected(receipt.get('response'), case['expected'])):
            return None
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return {'status': 'passed', 'message': '隔离 AAP 实测回执与此版本工件及参考用例一致', 'case': case,
            'environment': {'runner': 'aap-isolated-receipt/v1', 'host_runtime': '隔离 AAP',
                            'aap_version': receipt['aap_version'], 'run_id': receipt['run_id'],
                            'verified_at': verified_at.isoformat()},
            'result': {'ok': True, 'public_method': case['method'], 'response': receipt['response']}}


def run_reference(package,reference_case=None,*,compare_expected=True,allow_aap_receipt=False,fresh_after=None):
    env=environment()
    if reference_case is None:return {'status':'incomplete','environment':env,'message':'未提供该版本的公开接口参考用例，未执行包'}
    interface=package.get('manifest',{}).get('hosting',{}).get('interface',{})
    mode=interface.get('mode') if isinstance(interface,dict) else None
    if mode!=reference_case['method']:return {'status':'incomplete','environment':env,'message':'参考用例方法与该版本公开声明不一致，需发布者补齐适用用例'}
    if mode=='config_only':
        env={'runner':'aap-isolated-receipt/v1','host_runtime':'隔离 AAP'}
        try:
            validate_reference_case(reference_case)
        except ValidationError as exc:
            return {'status':'incomplete','environment':env,'message':str(exc)}
    if allow_aap_receipt and compare_expected:
        proof = aap_receipt(package, reference_case, fresh_after)
        if proof is not None:
            return proof
    if mode=='config_only':
        return {'status':'incomplete','environment':env,'message':'需要与该工件和用例匹配的隔离 AAP 配置回执'}
    if sys.platform!='darwin' or not Path('/usr/bin/sandbox-exec').exists() or not env['sdk_available']:
        return {'status':'incomplete','environment':env,'message':'缺少受支持的OS隔离环境或固定公共SDK，未执行包'}
    with tempfile.TemporaryDirectory(prefix='dsh-market-reference-') as name:
        root=Path(name);source=root/'package';source.mkdir();data=root/'private-data';data.mkdir()
        sdk=root/'sdk';sdk.mkdir()
        for member,raw in sdk_files().items():
            path=sdk/member;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        for member,raw in package['files'].items():
            path=source/member;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        script=root/'worker.py';script.write_bytes(WORKER.read_bytes())
        manifest=source/package['prefix']/'plugin.json'
        case_file=root/'reference-case.json';case_file.write_bytes(canonical(reference_case))
        # Python runtime/venv and the public SDK are the only non-system readable paths.
        python_roots={str(Path(sys.base_prefix).resolve()),str(Path(sys.prefix).resolve()),str(Path(sys.executable).resolve().parent.parent),str(root.resolve())}
        reads=' '.join('(subpath '+json.dumps(p)+')' for p in sorted(python_roots))
        profile='(version 1)(deny default)(allow process-exec)(allow file-read-metadata)(allow file-map-executable)(allow process-info*)(allow sysctl-read)(allow mach-lookup (global-name "com.apple.system.logger"))(allow file-read-data (literal "/"))(allow file-read* (subpath "/System") (subpath "/usr/lib") (literal "/dev/null") '+reads+')(allow file-write* (subpath '+json.dumps(str(data.resolve()))+'))'
        command=['/usr/bin/sandbox-exec','-p',profile,str(Path(sys.executable).resolve()),'-I','-B',str(script),str(manifest.parent),str(data),str(sdk),str(case_file)]
        clean={'PATH':'/usr/bin:/bin','HOME':str(data),'TMPDIR':str(data),'PYTHONDONTWRITEBYTECODE':'1','LANG':'en_US.UTF-8'}
        try:
            # Output goes to bounded files; an untrusted package cannot fill website memory.
            output=root/'stdout';error=root/'stderr'
            with output.open('wb') as out,error.open('wb') as err:
                p=subprocess.Popen(command,stdout=out,stderr=err,stdin=subprocess.DEVNULL,cwd=data,env=clean,start_new_session=True)
                try:code=p.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    import signal
                    os.killpg(p.pid,signal.SIGKILL);p.wait()
                    return {'status':'failed','environment':env,'message':'参考调用超过12秒，已终止隔离进程'}
            stdout=output.read_bytes()[:65536].decode(errors='replace');stderr=error.read_bytes()[:4000].decode(errors='replace')
            if code:return {'status':'failed' if not any(x in stderr for x in ['sandbox_init','sandbox_apply','execvp()','ModuleNotFoundError']) else 'incomplete','environment':env,'exit_code':code,'message':'隔离加载或调用失败','stderr':stderr}
            try:result=result_frame(stdout)
            except (ValueError,IndexError):return {'status':'failed','environment':env,'message':'参考进程未返回有效公开调用回执','stdout':stdout[-2000:]}
            if result.get('ok') is not True:return {'status':'failed','environment':env,'message':'公开调用返回失败','result':result}
            if compare_expected and not matches_expected(result.get('response'),reference_case['expected']):return {'status':'failed','environment':env,'message':'参考调用返回结果与该版本业务预期不一致','case':reference_case,'result':result}
            return {'status':'passed','environment':env,'exit_code':code,'message':'独立隔离进程完成该版本声明的参考用例；不代表所有客户环境兼容' if compare_expected else '已在独立验证环境执行公开方法','case':reference_case,'result':result}
        except OSError as e:return {'status':'incomplete','environment':env,'message':'无法启动隔离进程：'+type(e).__name__}
