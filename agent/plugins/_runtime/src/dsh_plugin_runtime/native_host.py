"""Explicit trusted native host startup; no preview accounts or storage authority."""
import argparse
from contextlib import asynccontextmanager
from dataclasses import dataclass
import importlib
import json
from pathlib import Path
import sys
from .native_runtime import NativeRuntime

def attach_native_to_app(app,managed,get_current_account, *, login_path=None, freeze_locale_context=None):
    from dsh_plugin_runtime.asgi import mount_hosted_plugins
    from dsh_plugin_runtime.governance_asgi import mount_plugin_governance
    from starlette.concurrency import run_in_threadpool
    from .cordis_control_asgi import mount_cordis_governance
    original=app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(application):
        async with original(application):
            try:
                await run_in_threadpool(managed.start)
                yield
            finally:await run_in_threadpool(managed.close)
    app.router.lifespan_context=lifespan
    app.state.plugin_runtime=managed
    mount_hosted_plugins(app,managed.host,get_current_account, freeze_locale_context=freeze_locale_context, **({'login_path':login_path} if login_path is not None else {}))
    mount_plugin_governance(app,managed.host,get_current_account)
    mount_cordis_governance(app,lambda:managed.governance,get_current_account)
    return app


@dataclass(frozen=True)
class NativeHost:
    runtime: NativeRuntime
    authenticate: object

    def __post_init__(self):
        if not isinstance(self.runtime,NativeRuntime) or not callable(self.authenticate):
            raise ValueError('native_trusted_supply_required')


def create_native_app(runtime,authenticate):
    if not isinstance(runtime,NativeRuntime) or not callable(authenticate):
        raise ValueError('native_trusted_supply_required')
    from fastapi import FastAPI
    return attach_native_to_app(FastAPI(),runtime,authenticate)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--factory',required=True,help='Trusted installed module:function; not business input')
    parser.add_argument('--config',type=Path,required=True)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check',action='store_true')
    mode.add_argument('--port',type=int)
    args=parser.parse_args(argv)
    if args.port is not None and (not 1024<=args.port<=65535 or args.port in (5173,8000,18125)):
        parser.error('use a separate explicit native host port')
    spec=None
    try:
        module,sep,name=args.factory.partition(':')
        if not sep or not module or not name or not name.isidentifier():
            raise ValueError('native_trusted_supply_required')
        value=json.loads(args.config.read_text())
        if not isinstance(value,dict):raise ValueError('native_trusted_supply_required')
        candidate=getattr(importlib.import_module(module),name)(value)
        if not isinstance(candidate,NativeHost):raise ValueError('native_trusted_supply_required')
        spec=candidate
        if args.check:
            try:
                spec.runtime.start()
                state=spec.runtime.status()
                print(json.dumps({'phase':state['phase'],'plugins':state['plugins']},ensure_ascii=False))
            finally:spec.runtime.close()
        else:
            import uvicorn
            uvicorn.run(create_native_app(spec.runtime,spec.authenticate),host='127.0.0.1',port=args.port)
        return 0
    except Exception:
        print('native_trusted_supply_required' if spec is None else 'native_host_failed',file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
