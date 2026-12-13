"""Dedicated authority HTTP surface; no generic proxy or normal-login token."""
import hashlib
import json
import sqlite3
from pathlib import Path
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from urllib.parse import urlsplit

PREFIX="/api/v1/maintenance-authority"
_LOADED_API_SOURCE=Path(__file__).resolve()
_LOADED_API_SHA256=hashlib.sha256(_LOADED_API_SOURCE.read_bytes()).hexdigest()

async def read_body(request,fields,*,origin,browser=False,limit=65536):
    source=request.headers.get("origin")
    if source!=origin and (browser or source is not None):
        raise HTTPException(403,"maintenance_origin_mismatch")
    if browser and request.headers.get("sec-fetch-site") not in (None,"same-origin"):
        raise HTTPException(403,"maintenance_origin_mismatch")
    if request.headers.get("content-type","").split(";")[0].lower()!="application/json":
        raise HTTPException(400,"maintenance_json_required")
    chunks=[];size=0
    async for chunk in request.stream():
        size+=len(chunk)
        if size>limit:raise HTTPException(413,"maintenance_body_too_large")
        chunks.append(chunk)
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError()
            result[key]=value
        return result
    try:
        value=json.loads(b"".join(chunks),object_pairs_hook=unique)
        if type(value) is not dict or set(value)!=set(fields):raise ValueError()
    except (ValueError,UnicodeError):raise HTTPException(400,"maintenance_invalid_body") from None
    return value


def mount_authority(app,authority,*,origin,normal_auth,tool_auth,target_info=None):
    parsed=urlsplit(origin)
    if (parsed.scheme!="https" or not parsed.hostname or parsed.path or parsed.query or
            parsed.fragment or parsed.username or parsed.password):
        raise ValueError("maintenance_fixed_origin_required")
    authority.register_start_completion_api(_LOADED_API_SOURCE,_LOADED_API_SHA256)

    def no_query(request):
        if request.query_params:raise HTTPException(400,"maintenance_query_not_allowed")
        if len(request.headers.getlist("authorization"))!=1:
            raise HTTPException(401,"maintenance_authentication_required")

    def bearer(request,resolve):
        no_query(request)
        header=request.headers.get("authorization","")
        if not header.startswith("Bearer ") or header.startswith("Bearer dsh-maint."):
            raise HTTPException(401,"maintenance_normal_or_tool_identity_required")
        try:return resolve(header)
        except PermissionError:raise HTTPException(401,"maintenance_identity_invalid") from None
        except (OSError,sqlite3.Error):raise HTTPException(503,"maintenance_identity_unavailable") from None

    def delegated(request):
        no_query(request)
        header=request.headers.get("authorization","")
        if not header.startswith("Maintenance dsh-maint.v1."):
            raise HTTPException(401,"maintenance_dedicated_credential_required")
        return header[len("Maintenance "):]

    async def body(request,fields,*,browser=False,limit=65536):
        return await read_body(request,fields,origin=origin,browser=browser,limit=limit)

    async def call(method,*args,**kwargs):
        try:
            result=await run_in_threadpool(method,*args,**kwargs)
            return JSONResponse(result,headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})
        except PermissionError as exc:
            code=404 if exc.args and exc.args[0] in {"maintenance_not_found","maintenance_owner_required"} else 403
            raise HTTPException(code,"maintenance_not_authorized") from None
        except (ValueError,TypeError,KeyError):raise HTTPException(400,"maintenance_invalid_request") from None
        except (OSError,sqlite3.Error):raise HTTPException(503,"maintenance_authority_unavailable") from None

    if target_info is not None:
        @app.get(PREFIX+"/target")
        async def target(request:Request):
            await run_in_threadpool(bearer,request,tool_auth)
            return await call(target_info)

    @app.post(PREFIX+"/preparation")
    async def preparation(request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{"task"})
        return await call(authority.preparation,subject,value["task"])

    @app.post(PREFIX+"/requests")
    async def request_plan(request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{"plan","challenge"})
        return await call(authority.request,subject,value["plan"],value["challenge"])

    @app.get(PREFIX+"/requests/{identifier}")
    async def status(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        return await call(authority.status,identifier,subject)

    @app.post(PREFIX+"/requests/{identifier}/finish-takeover")
    async def finish_takeover(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{'task','plan_digest','runtime_id'})
        return await call(authority.issue_finish_takeover,identifier,subject,**value)

    @app.get(PREFIX+"/review/{identifier}")
    async def review(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        session_digest=hashlib.sha256(request.headers["authorization"][7:].encode()).hexdigest()
        return await call(authority.review,identifier,actor,session_digest)

    @app.get(PREFIX+"/review/{identifier}/receipts/{operation_id}")
    async def normal_receipt(identifier:str,operation_id:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        session_digest=hashlib.sha256(request.headers["authorization"][7:].encode()).hexdigest()
        return await call(authority.receipt,identifier,actor,session_digest,operation_id)

    @app.get(PREFIX+"/requests/{identifier}/receipts/{operation_id}")
    async def tool_receipt(identifier:str,operation_id:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        return await call(authority.receipt_for_subject,identifier,subject,operation_id)

    @app.post(PREFIX+"/confirm/{identifier}")
    async def confirm(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        value=await body(request,{"csrf_token"},browser=True)
        session_digest=hashlib.sha256(request.headers["authorization"][7:].encode()).hexdigest()
        return await call(authority.confirm,identifier,actor,session_digest,value["csrf_token"])

    @app.post(PREFIX+"/revoke/{identifier}")
    async def revoke(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        value=await body(request,{"csrf_token"},browser=True)
        session_digest=hashlib.sha256(request.headers["authorization"][7:].encode()).hexdigest()
        return await call(authority.revoke,identifier,actor,session_digest=session_digest,csrf=value["csrf_token"])

    @app.post(PREFIX+"/exchange/{identifier}")
    async def exchange(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{"verifier"})
        return await call(authority.exchange,identifier,subject,value["verifier"])

    @app.post(PREFIX+"/requests/{identifier}/recovery-tail")
    async def request_recovery_tail(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{'plan_digest','challenge','current_executor','operation_id','old_image','runtime_id'})
        return await call(authority.request_recovery_tail,identifier,subject,**value)

    @app.get(PREFIX+"/recovery-tail/review/{identifier}")
    async def review_recovery_tail(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        session_digest=hashlib.sha256(request.headers['authorization'][7:].encode()).hexdigest()
        return await call(authority.review_recovery_tail,identifier,actor,session_digest)

    @app.post(PREFIX+"/recovery-tail/confirm/{identifier}")
    async def confirm_recovery_tail(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        value=await body(request,{'csrf_token'},browser=True)
        session_digest=hashlib.sha256(request.headers['authorization'][7:].encode()).hexdigest()
        return await call(authority.confirm_recovery_tail,identifier,actor,session_digest,value['csrf_token'])

    @app.post(PREFIX+"/recovery-tail/revoke/{identifier}")
    async def revoke_recovery_tail(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        value=await body(request,{'csrf_token'},browser=True)
        session_digest=hashlib.sha256(request.headers['authorization'][7:].encode()).hexdigest()
        return await call(authority.revoke_recovery_tail,identifier,actor,session_digest,value['csrf_token'])

    @app.post(PREFIX+"/recovery-tail/exchange/{identifier}")
    async def exchange_recovery_tail(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{'verifier'})
        return await call(authority.exchange_recovery_tail,identifier,subject,value['verifier'])

    @app.post(PREFIX+"/requests/{identifier}/start-completion")
    async def request_start_completion(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{'plan_digest','challenge','body'})
        return await call(authority.request_start_completion,identifier,subject,**value)

    @app.get(PREFIX+"/start-completion/review/{identifier}")
    async def review_start_completion(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        session_digest=hashlib.sha256(request.headers['authorization'][7:].encode()).hexdigest()
        return await call(authority.review_start_completion,identifier,actor,session_digest)

    @app.post(PREFIX+"/start-completion/confirm/{identifier}")
    async def confirm_start_completion(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        value=await body(request,{'csrf_token'},browser=True)
        session_digest=hashlib.sha256(request.headers['authorization'][7:].encode()).hexdigest()
        return await call(authority.confirm_start_completion,identifier,actor,session_digest,value['csrf_token'])

    @app.post(PREFIX+"/start-completion/revoke/{identifier}")
    async def revoke_start_completion(identifier:str,request:Request):
        actor=await run_in_threadpool(bearer,request,normal_auth)
        value=await body(request,{'csrf_token'},browser=True)
        session_digest=hashlib.sha256(request.headers['authorization'][7:].encode()).hexdigest()
        return await call(authority.revoke_start_completion,identifier,actor,session_digest,value['csrf_token'])

    @app.post(PREFIX+"/start-completion/exchange/{identifier}")
    async def exchange_start_completion(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{'verifier'})
        return await call(authority.exchange_start_completion,identifier,subject,value['verifier'])

    @app.post(PREFIX+"/installed-basis/{identifier}")
    async def installed_basis(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{'task'})
        return await call(authority.installed_basis,identifier,subject,value['task'])

    @app.post(PREFIX+"/installed-basis/{identifier}/sealed-transaction")
    async def sealed_transaction_basis(identifier:str,request:Request):
        subject=await run_in_threadpool(bearer,request,tool_auth)
        value=await body(request,{'task'})
        return await call(authority.sealed_transaction_basis,identifier,subject,value['task'])

    @app.post(PREFIX+"/identity")
    async def identity(request:Request):
        token=delegated(request);value=await body(request,{"plan_digest"})
        return await call(authority.delegated_identity,token,value["plan_digest"])

    @app.post(PREFIX+"/projection-context")
    async def projection_context(request:Request):
        token=delegated(request);value=await body(request,{"plan_digest","kind"})
        return await call(authority.projection_context,token,value["plan_digest"],value["kind"])

    @app.post(PREFIX+"/dispatch")
    async def dispatch(request:Request):
        token=delegated(request);value=await body(request,{"plan_digest","action"})
        return await call(authority.target_dispatch,token,value["plan_digest"],value["action"])

    @app.post(PREFIX+"/begin")
    async def begin(request:Request):
        token=delegated(request);value=await body(request,{"plan_digest","action"})
        return await call(authority.begin,token,value["plan_digest"],value["action"])

    def executor_proof(request):
        if len(request.headers.getlist("x-dsh-maintenance-executor"))!=1:
            raise HTTPException(403,"maintenance_executor_proof_required")
        return request.headers["x-dsh-maintenance-executor"]

    @app.post(PREFIX+"/executor-begin")
    async def executor_begin(request:Request):
        token=delegated(request);proof=executor_proof(request)
        value=await body(request,{"plan_digest","action"})
        return await call(authority.executor_begin,token,value["plan_digest"],value["action"],proof=proof)

    @app.post(PREFIX+"/executor-seal")
    async def executor_seal(request:Request):
        token=delegated(request);proof=executor_proof(request)
        value=await body(request,{"plan_digest"})
        return await call(authority.executor_seal,token,value["plan_digest"],proof=proof)

    # Only a trusted executor may record actual results through core.complete.
    # A tool bearer cannot certify its own snapshot, backup or apply success.

    @app.post(PREFIX+"/executor-rejoin")
    async def executor_rejoin(request:Request):
        token=delegated(request);proof=executor_proof(request)
        value=await body(request,{"plan_digest","operation_id","result"},limit=1048576)
        return await call(authority.executor_rejoin,token,value["plan_digest"],
            value["operation_id"],value["result"],proof=proof)

    @app.post(PREFIX+"/executor-result")
    async def executor_result(request:Request):
        token=delegated(request)
        if len(request.headers.getlist("x-dsh-maintenance-executor"))!=1:
            raise HTTPException(403,"maintenance_executor_proof_required")
        value=await body(request,{"plan_digest","operation_id","result","success"},limit=1048576)
        return await call(authority.executor_complete,token,value["plan_digest"],
            value["operation_id"],value["result"],success=value["success"],
            proof=request.headers["x-dsh-maintenance-executor"])


def mount_target(app,executor,*,origin,probe=None,state=None,preparation=None):
    """Dedicated finite target surface; never mounts ordinary admin APIs."""
    prefix='/api/v1/maintenance-target'
    async def packet(request,fields):
        if (request.query_params or len(request.headers.getlist('authorization'))!=1
                or not request.headers['authorization'].startswith('Maintenance dsh-maint.v1.')):
            raise HTTPException(401,'maintenance_dedicated_credential_required')
        return request.headers['authorization'][len('Maintenance '):],await read_body(
            request,fields,origin=origin)

    async def result(method,*args):
        try:
            value=await run_in_threadpool(method,*args)
            return JSONResponse(value,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
        except PermissionError:raise HTTPException(403,'maintenance_not_authorized') from None
        except (ValueError,KeyError,TypeError):raise HTTPException(400,'maintenance_invalid_request') from None
        except (OSError,sqlite3.Error):raise HTTPException(503,'maintenance_target_unavailable') from None

    if executor is not None:
        @app.post(prefix+'/execute')
        async def execute(request:Request):
            token,value=await packet(request,{'plan_digest','action'})
            return await result(executor.execute,token,value['plan_digest'],value['action'])

        @app.post(prefix+'/projection')
        async def projection(request:Request):
            token,value=await packet(request,{'plan_digest','kind','parameters'})
            return await result(executor.projection,token,value['plan_digest'],value['kind'],value['parameters'])

    if probe is not None:
        @app.post(prefix+'/probe')
        async def source_probe(request:Request):
            value=await read_body(request,{'payload','signature'},origin=origin)
            return await result(probe,value)

    if state is not None:
        @app.post(prefix+'/state')
        async def target_state(request:Request):
            value=await read_body(request,{'payload','signature'},origin=origin)
            return await result(state,value)

    if preparation is not None:
        @app.post(prefix+'/preparation')
        async def target_preparation(request:Request):
            value=await read_body(request,{'payload','signature'},origin=origin)
            return await result(preparation,value)
