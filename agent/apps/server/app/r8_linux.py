"""Root-only adapter for the fixed, existing R8 Lima environment.

No installation, networking, source mounts, generic shell endpoint or persistent
VM is provided. Caller reserves the sole snapshot budget before creating a job.
"""
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import platform
import shutil
from pathlib import Path
import selectors
import signal
import subprocess
import time

from . import r8_supervisor

IMAGE = 'docker.io/library/python:3.13-slim@sha256:7c61056e61ac89e852de05f3dc6fa51a6dd2181797bceed46aa725dd7cb2cd3b'
MAX_FRAME = 24 * 1024 * 1024
RESERVED_BYTES = 8 * 1024 * 1024 + 16 * 1024 * 1024 + 128 * 1024


class R8RuntimeError(RuntimeError):
    pass


class BoundedControl:
    def __init__(self, env=None):
        self.env = env

    def run(self, args, *, timeout, check=lambda:None, data=b'', max_stdout=MAX_FRAME):
        """Bound both control pipes; cancellation kills this control process tree."""
        check()
        process = subprocess.Popen(args, stdin=subprocess.PIPE if data else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env, start_new_session=True)
        output, errors = bytearray(), bytearray()
        end = time.monotonic() + timeout
        try:
            with selectors.DefaultSelector() as selector:
                for stream, role in ((process.stdout, 'out'), (process.stderr, 'err')):
                    os.set_blocking(stream.fileno(), False)
                    selector.register(stream, selectors.EVENT_READ, role)
                offset = 0
                if data:
                    os.set_blocking(process.stdin.fileno(), False)
                    selector.register(process.stdin, selectors.EVENT_WRITE, 'in')
                # WNOWAIT retains the exited parent's PID until group cleanup,
                # preventing PID/PGID reuse while a child still owns a pipe.
                while selector.get_map() or os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
                    check()
                    if time.monotonic() >= end:raise R8RuntimeError('control_timeout')
                    for key, _ in selector.select(.05):
                        if key.data == 'in':
                            try:offset += os.write(key.fd, memoryview(data)[offset:offset+65536])
                            except BrokenPipeError:offset = len(data)
                            if offset == len(data):
                                selector.unregister(key.fileobj);key.fileobj.close()
                            continue
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            selector.unregister(key.fileobj);continue
                        target, maximum = (output, max_stdout) if key.data == 'out' else (errors, 65536)
                        if len(target) + len(chunk) > maximum:raise R8RuntimeError('control_output_limit')
                        target.extend(chunk)
        finally:
            try:
                try:os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:pass
                except PermissionError:
                    # Darwin rejects signalling a zombie-only group. Do not
                    # mistake that for a live group we failed to terminate.
                    rows = subprocess.run(['ps','-axo','pid=,pgid=,stat='],
                        capture_output=True,text=True,check=True,timeout=2).stdout.splitlines()
                    if any(len(parts)==3 and parts[1]==str(process.pid) and not parts[2].startswith('Z')
                           for parts in (row.split() for row in rows)):
                        raise R8RuntimeError('control_cleanup_pending') from None
            finally:
                process.wait(timeout=3)
                for stream in (process.stdin, process.stdout, process.stderr):
                    if stream is not None and not stream.closed:stream.close()
        if process.returncode != 0:raise R8RuntimeError('control_command_failed')
        return subprocess.CompletedProcess(args, process.returncode, bytes(output), bytes(errors))


class R8LinuxRunner:
    """Constructor paths are trusted deployment options, never RPC parameters."""
    def __init__(self, *, lima_home='/private/tmp/dsh-r8-129/lima', vm='r8-129'):
        self.lima_home, self.vm = Path(lima_home), vm
        self.env = {k:os.environ[k] for k in ('PATH','HOME','USER','TMPDIR') if k in os.environ}
        self.env.update(LIMA_HOME=str(self.lima_home), XDG_CACHE_HOME=str(self.lima_home.parent/'cache'))
        self.control = BoundedControl(self.env)

    def require_available(self):
        """Read-only admission probe; never install, start or allocate a job."""
        try:
            if (platform.system() != 'Darwin' or platform.machine() != 'arm64'
                    or shutil.which('limactl', path=self.env.get('PATH')) is None
                    or not self.lima_home.is_dir() or self.lima_home.is_symlink()):
                raise R8RuntimeError('r8_environment_unavailable')
            if self._inspect_vm().get('status') not in ('Running', 'Stopped'):
                raise R8RuntimeError('r8_environment_unavailable')
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            raise R8RuntimeError('r8_environment_unavailable') from None

    def _run(self, args, **kwargs):
        try:return self.control.run(args, **kwargs)
        except OSError:raise R8RuntimeError('r8_environment_unavailable') from None

    def _guest(self, *args, **kwargs):
        return self._run(['limactl','shell','--workdir=/tmp',self.vm,*args], **kwargs)

    def _ctl(self, *args, **kwargs):
        return self._guest('nerdctl','--namespace','r8-129',*args, **kwargs)

    @contextmanager
    def _exclusive(self):
        # The lock is execution mutual exclusion, never a budget or task ledger.
        path = self.lima_home/'r8-product.lock'
        with path.open('a+b') as stream:
            try:fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:raise R8RuntimeError('r8_busy') from None
            try:yield
            finally:fcntl.flock(stream, fcntl.LOCK_UN)

    def _inspect_vm(self):
        raw = self._run(['limactl','list','--json'], timeout=10, max_stdout=262144).stdout
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        row = next((item for item in rows if item['name'] == self.vm), None)
        if row is None:raise R8RuntimeError('r8_existing_environment_required')
        # Lima omits empty mounts in list JSON. Read the trusted existing
        # instance configuration; absence of a field is never isolation proof.
        config_path = self.lima_home/self.vm/'lima.yaml'
        try:
            import yaml
            if config_path.is_symlink() or not config_path.is_file():raise ValueError()
            config = yaml.safe_load(config_path.read_text())
        except (ImportError, OSError, ValueError):
            raise R8RuntimeError('r8_configuration_unverified') from None
        expected_image = 'sha256:fbf6b15c50c474dc6dee5b3c74da212bb687a2625e877227828e6492d88dc151'
        forwarding = [{'guestPortRange':[1,65535],'guestIP':'0.0.0.0','proto':'any','ignore':True}]
        if (not isinstance(config,dict) or config.get('mounts') != []
                or config.get('cpus') != 2 or config.get('memory') != '2GiB' or config.get('disk') != '8GiB'
                or config.get('arch') != 'aarch64' or config.get('vmType') != 'vz'
                or config.get('propagateProxyEnv') is not False or config.get('portForwards') != forwarding
                or not isinstance(config.get('images'),list) or len(config['images']) != 1
                or config['images'][0].get('digest') != expected_image
                or row.get('cpus') != 2 or row.get('memory') != 2147483648 or row.get('disk') != 8589934592
                or row.get('config',{}).get('mounts')):
            raise R8RuntimeError('r8_environment_mismatch')
        return row

    def cleanup_guest(self, job):
        """Only root-held exact metadata is accepted; never public caller paths."""
        identifier = job['job_id']
        if len(identifier) != 32 or any(c not in '0123456789abcdef' for c in identifier):
            raise R8RuntimeError('invalid_job_metadata')
        name, workspace = 'r8-job-'+identifier, '/tmp/dsh-r8-jobs/'+identifier
        names = self._ctl('ps','-a','--format','{{.Names}}',timeout=10).stdout.decode().splitlines()
        if name in names:
            info = json.loads(self._ctl('inspect',name,timeout=10).stdout)[0]
            if info.get('Config',{}).get('Labels',{}).get('dsh.r8.job') != identifier:
                raise R8RuntimeError('r8_container_identity_changed')
            self._ctl('rm','-f',name,timeout=10)
        names = self._ctl('ps','-a','--format','{{.Names}}',timeout=10).stdout.decode().splitlines()
        if name in names:raise R8RuntimeError('r8_container_cleanup_pending')
        code = "import pathlib,shutil,sys;p=pathlib.Path(sys.argv[1]);assert p.parent==pathlib.Path('/tmp/dsh-r8-jobs');assert not p.is_symlink();i=p/'input';i.chmod(0o700) if i.exists() else None;shutil.rmtree(p) if p.exists() else None;assert not p.exists()"
        self._guest('python3','-c',code,workspace,timeout=10)
        job['guest_deleted'] = True

    def execute(self, selected, charge, host_directory):
        """Run with an already reserved charge and registered private directory.

        All exported bytes remain bounded RAM. Private recovery metadata is kept
        when guest cleanup fails; the caller must then keep the reservation.
        """
        selected.check()
        folder = Path(host_directory)
        identifier = charge.resource_id.removeprefix('snapshot:')
        if len(identifier) != 32 or any(c not in '0123456789abcdef' for c in identifier):
            raise R8RuntimeError('invalid_job_resource')
        job = {'job_id':identifier, 'resource_id':charge.resource_id, 'guest_deleted':True, 'vm_stopped':True}
        marker = folder/'runtime.json'
        started = False
        with self._exclusive():
            state = self._inspect_vm()
            if state['status'] != 'Stopped':raise R8RuntimeError('r8_busy')
            marker.write_text(json.dumps(job));marker.chmod(0o600)
            charge.register_directory(folder, automatic_recovery=False)
            try:
                started = True
                job['vm_stopped'] = False;marker.write_text(json.dumps(job))
                self._run(['limactl','start','--tty=false',self.vm],timeout=60,check=selected.check)
                if self._inspect_vm()['status'] != 'Running':raise R8RuntimeError('r8_start_failed')
                workspace = '/tmp/dsh-r8-jobs/'+identifier
                data = selected.path.read_bytes()
                if len(data) != selected.size_bytes or hashlib.sha256(data).hexdigest() != selected.sha256:
                    raise R8RuntimeError('input_changed')
                stage = "import pathlib,sys,hashlib,os;p=pathlib.Path(sys.argv[1]);p.parent.mkdir(mode=0o700,exist_ok=True);p.mkdir(mode=0o700);i=p/'input';i.mkdir(mode=0o755);data=sys.stdin.buffer.read(8388609);assert len(data)==int(sys.argv[3]);assert hashlib.sha256(data).hexdigest()==sys.argv[4];f=i/sys.argv[2];f.write_bytes(data);f.chmod(0o444);i.chmod(0o555)"
                job['guest_deleted'] = False;marker.write_text(json.dumps(job))
                self._guest('python3','-c',stage,workspace,selected.name,str(len(data)),selected.sha256,
                            timeout=15,check=selected.check,data=data,max_stdout=65536)
                selected.check()
                seconds = max(.001, min(60, selected.deadline-time.monotonic()))
                args = ['run','--pull=never','--name','r8-job-'+identifier,'--label','dsh.r8.job='+identifier,
                    '--read-only','--network','none','--cpus','1','--memory','512m','--memory-swap','512m',
                    '--pids-limit','64','--cap-drop','ALL','--security-opt','no-new-privileges','--user','65534:65534',
                    '--tmpfs','/tmp:rw,nosuid,nodev,noexec,size=128m,mode=1777',
                    '--tmpfs','/out:rw,nosuid,nodev,noexec,size=16m,mode=1777',
                    '--mount','type=bind,src='+workspace+'/input,dst=/input,ro',IMAGE,'python','-I','-c',
                    Path(r8_supervisor.__file__).read_text(),base64.b64encode(selected.script.encode()).decode(),str(seconds)]
                raw = self._ctl(*args,timeout=seconds+5,check=selected.check).stdout
                value = json.loads(raw)
                if value.get('protocol') != 'r8-supervisor-v1' or value.get('ok') is not True or value.get('tree_stopped') is not True:
                    raise R8RuntimeError('r8_execution_failed')
                files = []
                total = 0
                if not isinstance(value.get('files'),list) or len(value['files'])>16:raise R8RuntimeError('invalid_runtime_output')
                for item in value['files']:
                    name = item['name']
                    if not isinstance(name,str) or not name or '/' in name or '\\' in name or '\x00' in name or name in ('.','..'):
                        raise R8RuntimeError('invalid_runtime_output')
                    content = base64.b64decode(item['content_base64'],validate=True)
                    total += len(content)
                    if (total>r8_supervisor.MAX_OUTPUT or len(content)!=item['size_bytes']
                            or hashlib.sha256(content).hexdigest()!=item['sha256']):raise R8RuntimeError('invalid_runtime_output')
                    files.append({'name':name,'content':content,'sha256':item['sha256']})
                logs = base64.b64decode(value['log_base64'],validate=True)
                if len(logs)>r8_supervisor.MAX_LOG:raise R8RuntimeError('invalid_runtime_output')
                selected.check()
                return {'files':files,'log':logs,'tree_stopped':True}
            finally:
                if started:
                    try:
                        if not job['guest_deleted']:
                            if self._inspect_vm()['status'] != 'Running':raise R8RuntimeError('r8_guest_cleanup_pending')
                            self.cleanup_guest(job)
                    finally:
                        try:self._run(['limactl','stop',self.vm],timeout=60)
                        finally:
                            job['vm_stopped'] = self._inspect_vm()['status'] == 'Stopped'
                            marker.write_text(json.dumps(job))
                    if not job['guest_deleted'] or not job['vm_stopped']:
                        raise R8RuntimeError('r8_cleanup_pending')


    def recover_resource(self, resource_id):
        """Root-only physical cleanup before the sole budget recovery CAS.

        Job paths derive from the existing reservation, so lost local metadata
        never licenses returning quota without checking the guest.
        """
        if (not isinstance(resource_id,str) or not resource_id.startswith('snapshot:')
                or len(resource_id)!=41 or any(c not in '0123456789abcdef' for c in resource_id[9:])):
            raise R8RuntimeError('invalid_job_resource')
        job={'job_id':resource_id[9:],'resource_id':resource_id,'guest_deleted':False}
        with self._exclusive():
            state=self._inspect_vm()
            started=state['status']=='Stopped'
            if state['status'] not in ('Stopped','Running'):raise R8RuntimeError('r8_busy')
            # A running foreign job is never stopped by this recovery attempt.
            if not started:
                names=self._ctl('ps','-a','--format','{{.Names}}',timeout=10).stdout.decode().splitlines()
                if any(name!='r8-job-'+job['job_id'] for name in names):raise R8RuntimeError('r8_busy')
            try:
                if started:self._run(['limactl','start','--tty=false',self.vm],timeout=60)
                names=self._ctl('ps','-a','--format','{{.Names}}',timeout=10).stdout.decode().splitlines()
                if any(name!='r8-job-'+job['job_id'] for name in names):raise R8RuntimeError('r8_busy')
                self.cleanup_guest(job)
            finally:
                self._run(['limactl','stop',self.vm],timeout=60)
            return job['guest_deleted'] and self._inspect_vm()['status']=='Stopped'
