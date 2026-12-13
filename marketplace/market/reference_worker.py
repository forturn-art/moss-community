"""Public SDK-only reference consumer inside the OS sandbox."""
import importlib
import json
from pathlib import Path
import resource
import sys

resource.setrlimit(resource.RLIMIT_CPU,(5,5))
resource.setrlimit(resource.RLIMIT_FSIZE,(1024*1024,1024*1024))
resource.setrlimit(resource.RLIMIT_NOFILE,(64,64))
root=Path(sys.argv[1]);data=Path(sys.argv[2]);sdk=Path(sys.argv[3])
sys.path.insert(0,str(sdk))
from dsh_plugin_sdk.contracts import HostContext
from dsh_plugin_sdk.identity import Principal
manifest=json.loads((root/'plugin.json').read_text())
h=manifest['hosting'];sys.path.insert(0,str(root/h.get('python_path','src')))
module,name=h['entrypoint'].split(':');factory=getattr(importlib.import_module(module),name)
context=HostContext(manifest['plugin_type'],root,data,{}, {},None,principal=Principal('reference','market-check',frozenset()))
unit=factory(context)
try:
    if hasattr(unit,'start'):unit.start()
    health=unit.health() if hasattr(unit,'health') else {'state':'not_provided'}
    case=json.loads(Path(sys.argv[4]).read_text());method=case['method']
    arguments=[case['input']]
    if case['arguments']=='payload_principal':arguments.append(context.principal)
    result=getattr(unit,method)(*arguments)
    if hasattr(result,'model_dump'):result=result.model_dump(mode='json')
    elif hasattr(result,'dict'):result=result.dict()
finally:
    if hasattr(unit,'stop'):unit.stop()
print('MARKET_RESULT:'+json.dumps({'ok':True,'health':health,'public_method':method,'response':result},ensure_ascii=False))
