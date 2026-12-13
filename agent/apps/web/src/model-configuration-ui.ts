/** Public, bounded model-configuration UI operations. Auth stays in the host. */
export type ModelConfigurationResource = 'settings'|'catalog'|'connections'|'entries'|'entry-result'|'connection-models'|'special'|'ocr'|'asr'|'verification'|'receipts'|'usage'|'costs'|'prices'|'capacity'|'runtime'|'credentials'|'diagnostic-runs'|'execution-modes'
export type ModelConfigurationOptions = {method?:'GET'|'POST'|'PUT';query?:Record<string,string|number>;id?:string;body?:unknown;signal?:AbortSignal}
type Request=(path:string,options?:RequestInit)=>Promise<unknown>
const scopes=['tenant_id']
const targets:Record<string,{path:string;methods:string[];query:string[]}>= {
 settings:{path:'/settings/model',methods:['GET','PUT'],query:scopes},
 catalog:{path:'/settings/model/catalog',methods:['GET','PUT'],query:scopes},
 connections:{path:'/settings/model/connections',methods:['GET','PUT'],query:scopes},
 entries:{path:'/settings/model/entries',methods:['POST'],query:scopes},
 'entry-result':{path:'/settings/model/entries',methods:['GET'],query:scopes},
 'connection-models':{path:'/settings/model/connections',methods:['GET'],query:scopes},
 special:{path:'/settings/model/special',methods:['GET','PUT','POST'],query:scopes},
 ocr:{path:'/settings/model/ocr',methods:['GET','PUT'],query:scopes},
 asr:{path:'/settings/model/asr',methods:['GET','PUT'],query:scopes},
 verification:{path:'/settings/model/verify',methods:['POST'],query:scopes},
 receipts:{path:'/settings/model/receipts',methods:['GET'],query:[]},
 usage:{path:'/settings/model/usage',methods:['GET'],query:[]},
 costs:{path:'/settings/model/costs',methods:['GET'],query:['tenant','account','model','source','execution_status','provider','connection_id','date_from','date_to','page','page_size','view','group_key']},
 prices:{path:'/settings/model/prices',methods:['GET','PUT'],query:scopes},
 capacity:{path:'/settings/model/capacity',methods:['GET','PUT'],query:[]},
 runtime:{path:'/admin/conversation-runtime-config',methods:['GET','PUT'],query:scopes},
 credentials:{path:'/settings/credentials',methods:['GET','PUT'],query:scopes},
 'diagnostic-runs':{path:'/conversations',methods:['GET'],query:['kind']},
 'execution-modes':{path:'/conversation-execution-modes',methods:['GET'],query:['conversation_id']},
}
const plain=(value:unknown):value is Record<string,unknown>=>!!value&&typeof value==='object'&&!Array.isArray(value)&&(Object.getPrototypeOf(value)===Object.prototype||Object.getPrototypeOf(value)===null)
const invalid=()=>Error('model_configuration_operation_invalid')
function identifier(value:unknown):string {
 if(typeof value!=='string'||!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$/.test(value)||value==='__proto__')throw invalid()
 return encodeURIComponent(value)
}
function encodeBody(value:unknown):string {
 const parents=new Set<object>()
 function validate(item:unknown,depth:number){
  if(depth>64)throw invalid()
  if(item===null||typeof item==='string'||typeof item==='boolean'||item===undefined)return
  if(typeof item==='number'){if(!Number.isFinite(item))throw invalid();return}
  if(typeof item!=='object'||(!Array.isArray(item)&&!plain(item))||parents.has(item))throw invalid()
  parents.add(item);for(const field of Object.values(item))validate(field,depth+1);parents.delete(item)
 }
 validate(value,0)
 let result:string|undefined
 try{result=JSON.stringify(value)}catch{throw invalid()}
 if(typeof result!=='string'||new TextEncoder().encode(result).byteLength>2*1024*1024)throw invalid()
 return result
}
export function createModelConfigurationCapability({request,signal,ensureCurrent}:{request:Request;signal:AbortSignal;ensureCurrent:()=>void}) {
 const check=()=>{ensureCurrent();signal.throwIfAborted()}
 return Object.freeze({async request(resource:ModelConfigurationResource,options:ModelConfigurationOptions={}){
  check()
  if(typeof resource!=='string'||!Object.prototype.hasOwnProperty.call(targets,resource)||!plain(options)||Object.keys(options).some(k=>!['method','query','id','body','signal'].includes(k)))throw invalid()
  const target=targets[resource],method=options.method??'GET'
  if(!target.methods.includes(method))throw invalid()
  const query=options.query??{}
  if(!plain(query)||Object.entries(query).some(([key,value])=>!target.query.includes(key)||!['string','number'].includes(typeof value)||(typeof value==='number'&&!Number.isFinite(value))||String(value).length>500))throw invalid()
  let path=target.path
  if(resource==='entry-result')path+='/'+identifier(options.id)
  else if(resource==='connection-models')path+='/'+identifier(options.id)+'/models'
  else if(resource==='special'){
   if(method==='GET'){if(options.id!==undefined)throw invalid()}
   else path+='/'+identifier(options.id)+(method==='POST'?'/test':'')
  }else if(resource==='credentials'&&method==='PUT')path+='/'+identifier(options.id)
  else if(resource==='diagnostic-runs'){
   if(query.kind==='list'){if(options.id!==undefined)throw invalid()}
   else if(query.kind==='conversation')path+='/'+identifier(options.id)
   else if(query.kind==='run')path='/conversation-runs/'+identifier(options.id)
   else throw invalid()
  }else if(options.id!==undefined)throw invalid()
  const search=new URLSearchParams()
  for(const [key,value] of Object.entries(query))if(resource!=='diagnostic-runs'||key!=='kind')search.set(key,String(value))
  if(search.size)path+='?'+search.toString()
  if(method==='GET'&&options.body!==undefined)throw invalid()
  const init:RequestInit={method,signal}
  if(options.signal!==undefined){if(!(options.signal instanceof AbortSignal))throw invalid();options.signal.throwIfAborted();init.signal=AbortSignal.any([signal,options.signal])}
  if(options.body!==undefined){init.body=encodeBody(options.body);init.headers={'Content-Type':'application/json'}}
  let result:unknown
  try{result=await request(path,init)}catch(error){check();throw error}
  check();options.signal?.throwIfAborted();return result
 }})
}
