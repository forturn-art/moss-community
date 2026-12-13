// Public manifest/resource policy only. No network, account or plugin-specific behavior.
export type FormalResolution = {kind:'hidden'|'loading'|'blocked'|'empty'|'ready'; message?:string; reason?:string; schema?:Record<string,any>; resource?:any; initial?:boolean; resources?:any[]}
const object=(v:any):boolean=>!!v&&typeof v==='object'&&!Array.isArray(v)
// Mirrors SDK is_nonsecret_configuration_field and HostedPluginConfig._declaration.
const fieldKey=/^[a-zA-Z_][a-zA-Z0-9_]{0,63}$/
const sensitiveKey=(key:string)=>/secret|password|token|appkey|api_?key|access_?key|private_?key/i.test(key)
export function isPublicConfigurationField(key:any,spec:any,depth=0):boolean {
 if(depth>8||typeof key!=='string'||!fieldKey.test(key)||sensitiveKey(key)||!object(spec)||spec.writeOnly===true||spec.sensitive===true||spec.secret===true)return false
 const kind=({bool:'boolean',int:'integer',float:'number'} as Record<string,string>)[spec.type]||spec.type
 if(['boolean','number','integer','string','textarea'].includes(kind))return true
 if(kind==='object'){
  const properties=spec.properties,required=spec.required===undefined?[]:spec.required
  return object(properties)&&Object.keys(properties).length<=32&&(spec.additionalProperties===undefined||spec.additionalProperties===false)&&Array.isArray(required)&&new Set(required).size===required.length&&required.every(k=>typeof k==='string'&&Object.prototype.hasOwnProperty.call(properties,k))&&Object.entries(properties).every(([k,f])=>isPublicConfigurationField(k,f,depth+1))
 }
 if(kind==='array')return Number.isInteger(spec.maxItems)&&spec.maxItems>=0&&spec.maxItems<=128&&isPublicConfigurationField('item',spec.items,depth+1)
 return false
}
export function configurationVersion(resource:any,initial=false):any {
 if(!Array.isArray(resource?.versions))return undefined
 const formal=resource.versions.filter((v:any)=>v.status==='formal'),pending=resource.versions.filter((v:any)=>v.status==='pending')
 const active=formal.filter((v:any)=>v.version_no===resource.active_version_no)
 if(active.length===1&&object(active[0].spec?.config))return active[0]
 if(initial&&formal.length===0&&!resource.active_version_no&&pending.length===1&&object(pending[0].spec?.config))return pending[0]
 return undefined
}
export function isFormalConfigurationCandidate(p:any):boolean {
 return p.interface_mode==='invoke'&&(p.kind==='system'||(p.kind==='resource'&&p.plugin_kind==='system'&&p.plugin===p.id))
}
export function resolveFormalConfiguration(p:any,discovered:any[]|null,resources:any[]|null,error?:string):FormalResolution {
 if(!isFormalConfigurationCandidate(p))return {kind:'hidden'}
 if(error)return {kind:'blocked',reason:'source_unreadable',message:'正式资源配置暂不可读取，请重新进入后重试。'}
 if(discovered===null)return {kind:'loading'}
 if(!Array.isArray(discovered))return {kind:'blocked',reason:'invalid_source',message:'插件声明来源无效。'}
 const matches=discovered.filter(m=>m.plugin_type===p.id)
 if(!matches.length)return {kind:'hidden'}
 if(matches.length!==1)return {kind:'blocked',reason:'ambiguous_declaration',message:'插件声明不唯一。'}
 const m=matches[0],d=m.hosting?.formal_configuration
 if(!Object.prototype.hasOwnProperty.call(m.hosting||{},'formal_configuration'))return {kind:'hidden'}
 if(!object(d))return {kind:'blocked',reason:'invalid_declaration',message:'正式配置声明无效。'}
 if(m.hosting.kind!=='system'||m.hosting.interface?.mode!=='invoke'||typeof p.version!=='string'||m.version!==p.version||(p.loaded_version&&p.loaded_version!==m.version))return {kind:'blocked',reason:'version_mismatch',message:'声明与当前插件版本不一致。'}
 const fields=d.fields,permissions=d.required_permissions
 if(!object(d)||Object.keys(d).length!==2||!Object.prototype.hasOwnProperty.call(d,'fields')||!Object.prototype.hasOwnProperty.call(d,'required_permissions')||!Array.isArray(fields)||fields.length<1||fields.length>32||new Set(fields).size!==fields.length||!object(m.config_schema)||fields.some((k:any)=>!Object.prototype.hasOwnProperty.call(m.config_schema,k)||!isPublicConfigurationField(k,m.config_schema[k]))||!Array.isArray(permissions)||new Set(permissions).size!==permissions.length||permissions.some((k:any)=>typeof k!=='string'||!/^[a-z][a-z0-9_.:-]{0,127}$/.test(k)))return {kind:'blocked',reason:'invalid_fields',message:'正式配置字段或权限声明无效，无法编辑。'}
 const schema=Object.fromEntries(fields.map((k:string)=>[k,m.config_schema[k]]))
 if(resources===null)return {kind:'loading'}
 if(!Array.isArray(resources))return {kind:'blocked',reason:'invalid_resources',message:'资源来源无效。'}
 const all=resources.filter(r=>r.plugin===p.id),live=all.filter(r=>!r.archived)
 if(live.length>1)return {kind:'blocked',reason:'multiple_resources',message:'存在多个资源，请先在原资源维护中核对。',resources:all}
 if(!live.length)return all.length?{kind:'blocked',reason:'archived_resources',message:'存在归档资源，请先在原资源维护中处理。',resources:all}:{kind:'empty',schema}
 const r=live[0],base=configurationVersion(r,true)
 if(typeof r.id!=='string'||!r.id||!base)return {kind:'blocked',reason:'invalid_version',message:'资源版本结构不确定，请先在原资源维护中核对。',resources:all}
 return {kind:'ready',schema,resource:r,initial:base.status==='pending'}
}
const configurationErrorOrigins=new WeakMap<Error,string>()
const markConfigurationError=(error:Error,reason:string)=>{configurationErrorOrigins.set(error,reason);return Object.assign(error,{reason})}
/** Read-only provenance: public properties and serialized copies cannot create ownership. */
export function formalConfigurationErrorReason(value:unknown):string|undefined {return value instanceof Error?configurationErrorOrigins.get(value):undefined}
const configurationError=(message:string,reason:string)=>markConfigurationError(new Error(message),reason)
export function mergeFormalConfiguration(schema:Record<string,any>,values:Record<string,unknown>,retained:Record<string,unknown>):Record<string,unknown> {
 const next={...retained}
 for(const [key,field] of Object.entries(schema)){
  if(field?.readOnly||!Object.prototype.hasOwnProperty.call(values,key))continue
  let value=values[key];const type=field?.type||field
  if(['bool','boolean'].includes(type)){if(value!==true&&value!==false&&value!=='true'&&value!=='false')throw configurationError('请核对布尔配置，输入已保留。','boolean_invalid');value=value===true||value==='true'}
  else if(['integer','int','number','float'].includes(type)){if(typeof value==='string'&&!value.trim())throw configurationError('数值配置不能为空。','number_empty');value=Number(value);if(!Number.isFinite(value)||(['integer','int'].includes(type)&&!Number.isInteger(value)))throw configurationError('数值配置无效。','number_invalid')}
  else if(['object','array'].includes(type)&&typeof value==='string'){try{value=JSON.parse(value)}catch(error){throw markConfigurationError(error instanceof Error?error:new Error(String(error)),'structure_invalid')};if(type==='array'?!Array.isArray(value):!object(value))throw configurationError('结构配置无效。','structure_invalid')}
  next[key]=value
 }
 return next
}
