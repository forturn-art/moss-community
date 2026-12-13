"""Private negotiated, request-local model RPC fanout; pipe reader stays in parent."""
import math
import threading
import time
from contextvars import copy_context
from .host import HostError
from .process_transport import PEER_CLEANUP_SECONDS


def serve_model_lanes(host, first, principal, deadline, cancel, request_state):
    from .model_service import model_scope
    bridge=host.context.services.get('models')
    research_scope=request_state.get('_model_routing_continuation') is True
    consumer='plugin:'+host.context.plugin_id+(':continuation' if research_scope else '')
    # Enter once before copying contexts: all calls inherit the same trusted
    # selection scope and existing host capacity policy, never a second queue.
    with model_scope(bridge,principal.tenant_id,principal.account_id,deadline=None if math.isinf(deadline) else deadline,
                     cancel_event=cancel,_request_state=request_state,consumer=consumer,
                     **({'_isolated_request':True,'principal':principal} if research_scope else {})):
        _serve(host,first,principal,deadline,cancel,request_state)


def _serve(host, first, principal, deadline, cancel, request_state):
    request_id=first['request_id'];active={};cleanup=None
    controls=request_state.setdefault('_service_controls',{})
    def start(frame):
        identifier=frame.get('id')
        if (frame.get('service')!='models' or type(frame.get('rpc_lane')) is not int or frame['rpc_lane']!=1
                or type(frame.get('cancel_control')) is not int or frame['cancel_control']!=1
                or type(frame.get('attempt')) is not int or frame['attempt']!=1 or frame.get('request_id')!=request_id
                or not isinstance(identifier,str) or len(identifier)!=32 or any(c not in '0123456789abcdef' for c in identifier)
                or identifier in controls or len(active)>=4):raise HostError('invalid_service_lane')
        item={'cancelled':False,'finished':False,'attempt':1,'cancel':threading.Event(),'done':threading.Event(),'result':[],'frame':frame}
        controls[identifier]=item;active[identifier]=item
        class Cancellation:
            def is_set(self):return cancel.is_set() or item['cancel'].is_set()
        context=copy_context()
        def run():
            try:item['result'].append((True,context.run(host._service,frame,principal,deadline,Cancellation(),request_state)))
            except BaseException as exc:item['result'].append((False,exc))
            finally:item['done'].set()
        item['thread']=threading.Thread(target=run,name='model-rpc',daemon=True);item['thread'].start()
    start(first)
    try:
        while active:
            interrupted=cancel.is_set() or time.monotonic()>=deadline
            if interrupted:
                if cleanup is None:cleanup=time.monotonic()+PEER_CLEANUP_SECONDS
                host._signal_request_cancel(request_id,cleanup)
                for item in active.values():item['cancel'].set()
                if time.monotonic()>=cleanup:raise HostError('peer_cleanup_pending')
            for identifier,item in list(active.items()):
                if not item['done'].is_set():continue
                # Recheck at the reply boundary: a provider may settle just as
                # trusted parent cancellation becomes visible.
                interrupted=cancel.is_set() or time.monotonic()>=deadline
                if interrupted:
                    if cleanup is None:cleanup=time.monotonic()+PEER_CLEANUP_SECONDS
                    host._signal_request_cancel(request_id,cleanup)
                ok,value=item['result'][0];item['finished']=True
                if interrupted:ok=False;value=HostError('request_cancelled' if cancel.is_set() else 'request_timeout')
                elif item['cancel'].is_set():ok=False;value=HostError('request_cancelled')
                code=str(value) if str(value) in {'request_cancelled','request_timeout','model_disabled','model_unavailable','model_not_found','model_selection_conflict','model_scope_unavailable','model_budget_unavailable','model_identity_unavailable'} else 'public_service_failed'
                reply={'type':'service_result','id':identifier,'request_id':request_id,'attempt':1,'ok':ok}
                reply.update({'result':value} if ok else {'error':code})
                host._send(reply,cleanup or deadline,None if interrupted else cancel)
                active.pop(identifier);item['thread'].join()
                while len(controls)>32:
                    retired=next((key for key,value in controls.items() if key not in active and value['finished']),None)
                    if retired is None:break
                    controls.pop(retired)
            if not active:break
            try:frame=host.reader.read(min(time.monotonic()+.025,cleanup or deadline))
            except HostError as exc:
                if str(exc)=='request_timeout':continue
                raise
            if frame.get('type')=='service':start(frame)
            elif frame.get('type')=='service_cancel':
                host._accept_service_cancel(frame,request_id,controls,active=frame.get('service_id') if frame.get('service_id') in active else None)
                controls[frame['service_id']]['cancel'].set()
            elif frame.get('type')=='progress' and frame.get('request_id')==request_id:
                if not interrupted:host._receive_progress(frame,principal)
            else:raise HostError('invalid_service_lane')
    except BaseException:
        for item in active.values():item['cancel'].set()
        end=time.monotonic()+PEER_CLEANUP_SECONDS if cleanup is None else cleanup
        for item in active.values():item['thread'].join(max(0,end-time.monotonic()))
        if any(item['thread'].is_alive() for item in active.values()):host._cleanup_required=True
        raise
