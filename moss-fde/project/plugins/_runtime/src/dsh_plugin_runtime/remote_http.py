"""Deployment-bound: deployment-bound HTTP forwarding, never an identity issuer.

Caller mounts before local Principal conversion. Shared JSON controls supply the
original already-read bytes; poll locator is a read-only same-Store hash lookup.
No app/main imports, database, logger, retry, redirect follower or runtime state.
"""
import asyncio
import hashlib
import http.client
import ipaddress
import json
import re
import socket
from urllib.parse import urlsplit, urljoin, unquote

CHUNK=65536
_HOP={b'connection',b'keep-alive',b'proxy-authenticate',b'proxy-authorization',b'te',b'trailer',b'transfer-encoding',b'upgrade'}
_HOSTED={'ready':{'GET'},'context':{'GET'},'query':{'POST'},'invoke':{'POST'},'cancel':{'POST'},'background':{'POST'},'control':{'POST'},'relations':{'GET'},'identity':{'GET'},'page':{'GET'},'governance':{'GET'},'governance/usage':{'GET'},'governance/checks':{'POST'}}
_CLIENT_BODY={'begin','upgrade','register','profile'}
_CLIENT_ID={'guide':{'GET'},'invitation':{'POST'},'':{'GET'},'approve':{'POST'},'rename':{'POST'},'revoke':{'POST'},'delete':{'POST'},'cleanup':{'POST'}}

class ProxyRejected(ValueError):
    """Safe preflight/upstream failure; no input, upstream text or secret repr."""


class ProxyBodyTooLarge(ProxyRejected):
    def __init__(self,observed,maximum):
        super().__init__('remote_request_too_large')
        self.observed,self.maximum=observed,maximum


def _path(raw):
    if not isinstance(raw,bytes):raise ProxyRejected('remote_path_rejected')
    try:raw=raw.decode('ascii');decoded=unquote(raw,errors='strict')
    except (UnicodeError,ValueError):raise ProxyRejected('remote_path_rejected') from None
    if (not raw.startswith('/') or raw.startswith('//') or any(c in raw for c in '\\?#\r\n')
        or re.search(r'%(?:2f|5c|25)',raw,re.I) or '%' in decoded
        or any(x in ('.','..') for x in decoded.split('/'))
        or any(ord(c)<32 or ord(c)==127 for c in decoded)):
        raise ProxyRejected('remote_path_rejected')
    return raw,decoded


def _headers(values):
    connection=set()
    for k,v in values:
        if k.lower()==b'connection':connection.update(x.strip().lower() for x in v.split(b','))
    return [(k.lower(),v) for k,v in values if k.lower() not in _HOP|connection|{b'host'}]


class _Connection:
    def __init__(self,origin):
        cls=http.client.HTTPSConnection if origin.scheme=='https' else http.client.HTTPConnection
        self.connection=cls(origin.hostname,origin.port,timeout=5)
        self.socket=None;self.response=None;self.stopped=False
    def connect(self):
        if self.stopped:raise OSError('closed')
        self.connection.connect();self.socket=self.connection.sock
        if self.stopped:
            self.interrupt();raise OSError('closed')
        self.socket.settimeout(None);self.connection.timeout=None
    def interrupt(self):
        self.stopped=True
        if self.socket is not None:
            try:self.socket.shutdown(socket.SHUT_RDWR)
            except OSError:pass
    async def call(self,fn,*args):
        task=asyncio.create_task(asyncio.to_thread(fn,*args))
        try:
            await asyncio.wait({task})
            return task.result()
        except asyncio.CancelledError:
            self.interrupt()
            while not task.done():
                try:await asyncio.wait({task})
                except asyncio.CancelledError:pass
            try:task.result()
            except Exception:pass
            raise
    def close(self):
        self.interrupt()
        if self.response:self.response.close()
        self.connection.close()


class RemoteHTTP:
    def __init__(self,deployments,*,locate_plugin=None,allow_loopback_http=False):
        self.targets={};self.locate_plugin=locate_plugin
        if not isinstance(deployments,dict):raise ValueError('trusted_remote_deployment_required')
        for plugin,origin in deployments.items():
            if not isinstance(plugin,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}',plugin):raise ValueError('trusted_remote_deployment_required')
            if not isinstance(origin,str) or any(ord(c)<33 for c in origin):raise ValueError('trusted_remote_origin_required')
            value=urlsplit(origin)
            try:
                port=value.port
                local=value.hostname is not None and ipaddress.ip_address(value.hostname).is_loopback
            except ValueError:
                local=False
                try:port=value.port
                except ValueError:raise ValueError('trusted_remote_origin_required') from None
            if (value.scheme not in ('https','http') or value.scheme=='http' and not (allow_loopback_http and local)
                or not value.hostname or value.username is not None or value.password is not None
                or value.path or value.query or value.fragment or '?' in origin or '#' in origin or '@' in value.netloc or '\\' in origin
                or port is not None and not 1<=port<=65535):raise ValueError('trusted_remote_origin_required')
            self.targets[plugin]=(origin,value)
    def _select(self,method,raw,headers,client_body):
        raw,decoded=_path(raw)
        prefix='/api/v1/hosted-plugins/'
        if decoded.startswith(prefix):
            if client_body is not None:raise ProxyRejected('remote_client_body_rejected')
            plugin,sep,tail=decoded[len(prefix):].partition('/')
            allowed=method in _HOSTED.get(tail,set())
            if method=='GET' and (re.fullmatch(r'assets/.+',tail) or re.fullmatch(r'asset-bundles/[A-Za-z0-9_.-]+/.+',tail) or re.fullmatch(r'methods/[A-Za-z0-9_.-]+/views/[A-Za-z0-9_.-]+/identity',tail)):allowed=True
            if not sep or not allowed:raise ProxyRejected('remote_route_rejected')
        elif decoded.startswith('/api/v1/client-access/'):
            rest=decoded[len('/api/v1/client-access/'):]
            if rest in _CLIENT_BODY and method=='POST':
                if not isinstance(client_body,bytes):raise ProxyRejected('remote_client_body_required')
                def pairs(items):
                    result={}
                    for k,v in items:
                        if k in result:raise ValueError()
                        result[k]=v
                    return result
                try:body=json.loads(client_body,object_pairs_hook=pairs);plugin=body['plugin']
                except (ValueError,KeyError,TypeError):raise ProxyRejected('remote_client_target_rejected') from None
            elif rest=='poll' and method=='GET':
                auth=[v for k,v in headers if k.lower()==b'authorization']
                if len(auth)!=1 or not auth[0].startswith(b'Bearer ') or self.locate_plugin is None:raise ProxyRejected('remote_client_target_rejected')
                plugin=self.locate_plugin(hashlib.sha256(auth[0][7:]).hexdigest())
            else:
                plugin,_,action=rest.partition('/')
                if method not in _CLIENT_ID.get(action,set()):raise ProxyRejected('remote_route_rejected')
        else:raise ProxyRejected('remote_route_rejected')
        if not isinstance(plugin,str) or plugin not in self.targets:raise ProxyRejected('remote_target_rejected')
        return plugin,raw
    async def forward_buffered(self,scope,receive,send,*,max_body,cancel_event=None):
        """Use the existing route's trusted byte budget, never a payload limit.

        Collect exact bytes before any outbound connection, as existing hosted
        entry does. Only then hand receive to the single disconnect listener.
        The caller retains its existing 413 envelope for the safe error below.
        """
        if type(max_body) is not int or max_body<0:raise ProxyRejected('trusted_body_budget_required')
        chunks=[];size=0
        while True:
            if cancel_event is not None and cancel_event.is_set():raise asyncio.CancelledError
            frame=await receive()
            if frame.get('type')=='http.disconnect':return
            if frame.get('type')!='http.request' or not isinstance(frame.get('body',b''),bytes):raise ProxyRejected('remote_request_protocol')
            chunk=frame.get('body',b'');size+=len(chunk)
            if size>max_body:raise ProxyBodyTooLarge(size,max_body)
            chunks.append(chunk)
            if not frame.get('more_body',False):break
        raw=b''.join(chunks)
        path=scope.get('raw_path',b'').decode('ascii',errors='replace')
        control=path.startswith('/api/v1/client-access/') and path.rsplit('/',1)[-1] in _CLIENT_BODY
        await self.forward(scope,receive,send,client_body=raw if control else None,
                           cancel_event=cancel_event,_received_body=raw)

    async def forward(self,scope,receive,send,*,client_body=None,cancel_event=None,_received_body=None):
        """Forward once. Caller catches ProxyRejected; never infer write outcome.

        client_body is the original bytes already consumed by the shared control
        adapter. No body re-encoding. It is validated before connecting and used
        as the only forwarded control body. Hosted attachment bodies stream.
        """
        if cancel_event is not None and not isinstance(cancel_event,asyncio.Event):raise ProxyRejected('remote_cancel_source_required')
        if cancel_event is not None and cancel_event.is_set():raise asyncio.CancelledError
        if scope.get('type')!='http':raise ProxyRejected('remote_http_only')
        method=scope.get('method');headers=scope.get('headers',[])
        plugin,path=self._select(method,scope.get('raw_path'),headers,client_body)
        query=scope.get('query_string',b'')
        if not isinstance(query,bytes) or any(x<32 or x>126 for x in query) or b'#' in query:raise ProxyRejected('remote_query_rejected')
        body_bytes=client_body if client_body is not None else _received_body
        if body_bytes is not None and not isinstance(body_bytes,bytes):raise ProxyRejected('remote_request_protocol')
        origin,parsed=self.targets[plugin];io=_Connection(parsed)
        queue=asyncio.Queue(maxsize=1);disconnected=asyncio.Event()
        async def pump():
            ended=False
            while True:
                frame=await receive()
                if frame.get('type')=='http.disconnect':disconnected.set();return
                if frame.get('type')!='http.request' or ended:raise ProxyRejected('remote_request_protocol')
                if body_bytes is None:await queue.put(frame)
                ended=not frame.get('more_body',False)
        async def relay():
            try:
                if disconnected.is_set():return
                await io.call(io.connect)
                target=path+('?' + query.decode('ascii') if query else '')
                outgoing=_headers(headers)
                if body_bytes is not None:outgoing=[(k,v) for k,v in outgoing if k!=b'content-length']+[(b'content-length',str(len(body_bytes)).encode())]
                lengths=[v for k,v in outgoing if k==b'content-length']
                if len(lengths)>1 or lengths and not lengths[0].isdigit():raise ProxyRejected('remote_request_protocol')
                chunked=not lengths
                def begin():
                    io.connection.putrequest(method,target,skip_accept_encoding=True)
                    for k,v in outgoing:io.connection.putheader(k.decode('latin1'),v.decode('latin1'))
                    if chunked:io.connection.putheader('Transfer-Encoding','chunked')
                    io.connection.endheaders()
                await io.call(begin)
                sent=0
                async def write(body):
                    nonlocal sent
                    for at in range(0,len(body),CHUNK):
                        data=body[at:at+CHUNK];sent+=len(data)
                        await io.call(io.connection.send,(f'{len(data):X}\r\n'.encode()+data+b'\r\n') if chunked else data)
                if body_bytes is not None:await write(body_bytes)
                else:
                    while True:
                        frame=await queue.get();await write(frame.get('body',b''))
                        if not frame.get('more_body',False):break
                if lengths and sent!=int(lengths[0]):raise ProxyRejected('remote_request_protocol')
                if chunked:await io.call(io.connection.send,b'0\r\n\r\n')
                response=await io.call(io.connection.getresponse);io.response=response
                values=[(k.lower().encode('latin1'),v.encode('latin1')) for k,v in response.getheaders()]
                safe=_headers(values)
                for index,(k,v) in enumerate(safe):
                    if k==b'location':
                        destination=urlsplit(urljoin(origin+target,v.decode('latin1')))
                        if (destination.scheme,destination.netloc)!=(parsed.scheme,parsed.netloc):raise ProxyRejected('remote_redirect_rejected')
                        selected,_=self._select('GET',destination.path.encode('ascii'),[],None)
                        if selected!=plugin:raise ProxyRejected('remote_redirect_rejected')
                        safe[index]=(k,(destination.path+('?' + destination.query if destination.query else '')).encode('ascii'))
                await send({'type':'http.response.start','status':response.status,'headers':safe})
                while True:
                    data=await io.call(response.read1,CHUNK)
                    if not data:break
                    await send({'type':'http.response.body','body':data,'more_body':True})
                await send({'type':'http.response.body','body':b'','more_body':False})
            except (OSError,http.client.HTTPException):raise ProxyRejected('remote_transport_outcome_unknown') from None
        pumping=asyncio.create_task(pump());work=asyncio.create_task(relay());gone=asyncio.create_task(disconnected.wait())
        cancelled=asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        tasks=(pumping,work,gone)+((cancelled,) if cancelled is not None else ())
        try:
            done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            if cancelled in done:raise asyncio.CancelledError
            if work in done:await work
            elif pumping in done:
                await pumping
                if not disconnected.is_set():raise ProxyRejected('remote_request_protocol')
            # Disconnect closes upstream and never retries a possibly submitted write.
        finally:
            io.interrupt()
            for task in tasks:
                if not task.done():task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            io.close()


def approved_remote_origins(ids,raw):
    """Deployment-only mapping. This rollout approves one numeric loopback origin."""
    try:
        def pairs(items):
            result={}
            for key,value in items:
                if key in result:raise ValueError
                result[key]=value
            return result
        values={} if raw is None else json.loads(raw,object_pairs_hook=pairs)
        if not isinstance(values,dict) or set(values)!=set(ids):raise ValueError
        if any(value!='http://127.0.0.1:18150' for value in values.values()):raise ValueError
        RemoteHTTP(values,allow_loopback_http=True)
        return values
    except (TypeError,ValueError):raise ValueError('approved_remote_plugin_origins_required') from None


def remote_ready(proxy,plugin):
    """Bounded observation only; never follows redirects or carries credentials."""
    if plugin not in proxy.targets:return False
    _,origin=proxy.targets[plugin]
    cls=http.client.HTTPSConnection if origin.scheme=='https' else http.client.HTTPConnection
    connection=cls(origin.hostname,origin.port,timeout=1.5)
    try:
        connection.request('GET','/api/v1/hosted-plugins/'+plugin+'/ready')
        response=connection.getresponse();raw=response.read(1025)
        value=json.loads(raw) if len(raw)<=1024 else None
        return response.status==200 and isinstance(value,dict) and value.get('ready') is True
    except (OSError,ValueError,http.client.HTTPException):return False
    finally:connection.close()


class RemoteHTTPMiddleware:
    """Selective raw ASGI routing, before local authentication dependencies."""
    def __init__(self,app,*,proxy,request_limits):
        self.app,self.proxy,self.request_limits=app,proxy,dict(request_limits)

    async def __call__(self,scope,receive,send):
        if scope.get('type')!='http':return await self.app(scope,receive,send)
        path=scope.get('path','');plugin=None;cached=None
        prefix='/api/v1/hosted-plugins/'
        if path.startswith(prefix):plugin=path[len(prefix):].split('/',1)[0]
        elif path.startswith('/api/v1/client-access/'):
            rest=path[len('/api/v1/client-access/'):]
            if rest in _CLIENT_BODY and scope.get('method')=='POST':
                parts=[];size=0
                while True:
                    frame=await receive()
                    if frame.get('type')=='http.disconnect':return
                    chunk=frame.get('body',b'');size+=len(chunk)
                    if size>1048576:return await self._error(send,413,'request_too_large')
                    parts.append(chunk)
                    if not frame.get('more_body',False):break
                cached=b''.join(parts)
                try:
                    def pairs(items):
                        out={}
                        for key,value in items:
                            if key in out:raise ValueError
                            out[key]=value
                        return out
                    body=json.loads(cached,object_pairs_hook=pairs)
                    plugin=body.get('plugin') if isinstance(body,dict) else None
                except (ValueError,UnicodeError):return await self._error(send,400,'invalid_json')
            elif rest=='poll' and scope.get('method')=='GET':
                auth=[v for k,v in scope.get('headers',[]) if k.lower()==b'authorization']
                if len(auth)==1 and auth[0].startswith(b'Bearer ') and self.proxy.locate_plugin:
                    plugin=self.proxy.locate_plugin(hashlib.sha256(auth[0][7:]).hexdigest())
            else:plugin=rest.split('/',1)[0]
        replayed=False
        async def replay():
            nonlocal replayed
            if cached is not None and not replayed:
                replayed=True;return {'type':'http.request','body':cached,'more_body':False}
            return await receive()
        if not isinstance(plugin,str) or plugin not in self.proxy.targets:
            return await self.app(scope,replay,send)
        # Validate the approved route before establishing any upstream connection.
        try:self.proxy._select(scope.get('method'),scope.get('raw_path'),scope.get('headers',[]),cached)
        except ProxyRejected:return await self._error(send,404,'remote_route_rejected')
        started=False
        async def tracked(message):
            nonlocal started
            if message.get('type')=='http.response.start':started=True
            await send(message)
        try:
            await self.proxy.forward_buffered(scope,replay,tracked,max_body=(self.request_limits.get(plugin,1048576) if path.endswith('/invoke') else 1048576))
        except ProxyBodyTooLarge:
            if not started:return await self._error(send,413,'request_too_large')
            raise
        except ProxyRejected:
            if not started:return await self._error(send,502,'remote_transport_outcome_unknown')
            raise

    @staticmethod
    async def _error(send,status,code):
        body=json.dumps({'ok':False,'error':{'code':code,'message':code}}).encode()
        await send({'type':'http.response.start','status':status,'headers':[(b'content-type',b'application/json'),(b'cache-control',b'no-store')]})
        await send({'type':'http.response.body','body':body})
