"""One bounded model request. Secrets arrive over a private pipe, never argv/env."""
import json
import sys
import time
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from dsh_plugin_runtime.process_transport import FrameReader,encode

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def main():
    config=FrameReader(sys.stdin.buffer).read(time.monotonic()+10)
    timeout_ms=config.get('timeout_ms')
    if type(timeout_ms) is not int or not 1<=timeout_ms<=350000:
        sys.stdout.buffer.write(encode({'ok':False,'error':'model_deadline_invalid'}));sys.stdout.buffer.flush();return
    base=config['base_url'].rstrip('/')
    url=base+('' if base.endswith('/v1') else '/v1')+'/chat/completions'
    headers={'Content-Type':'application/json','X-DSH-Execution-Timeout-Ms':str(timeout_ms)}
    if config.get('api_key'):headers['Authorization']='Bearer '+config['api_key']
    request=Request(url,json.dumps(config['payload']).encode(),headers)
    try:
        with build_opener(ProxyHandler({}),NoRedirect()).open(request,timeout=timeout_ms/1000) as response:
            raw=response.read(262145)
            if len(raw)>262144:raise ValueError('model_response_too_large')
            result={'ok':True,'result':json.loads(raw)}
    except Exception:result={'ok':False,'error':'model_upstream_failed'}
    sys.stdout.buffer.write(encode(result));sys.stdout.buffer.flush()

if __name__=='__main__':main()
