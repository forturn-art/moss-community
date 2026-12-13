import {useEffect,useState} from 'react'
import {centralTenantEndpoint,useModelRequestScope,type ConfigEditState} from './conversation-runtime-config'
export type ExecutionModeId = 'general'|'workflow'|'expert'|'dsh_native'
export type ExecutionMode = {id:ExecutionModeId;label:string;description:string;enabled:boolean;available:boolean;reason:string}
export type ExecutionCatalog = {modes:ExecutionMode[];default_mode:ExecutionModeId;selected_mode:ExecutionModeId;config_revision:number;selection_revision:number;effective_from:string}
type Request = (url:string,init?:RequestInit)=>Promise<unknown>
const endpoint='/api/v1/conversation-execution-modes'
const nativeMode:ExecutionModeId='dsh_native'
type ModesConfig={values:Record<string,unknown>&{execution_modes:{enabled:ExecutionModeId[];default_mode:ExecutionModeId}};revision:number}
const nativeConfig=(value:ModesConfig['values']['execution_modes']):ModesConfig['values']['execution_modes']=>({enabled:value.enabled.includes(nativeMode)?[nativeMode]:[],default_mode:nativeMode})
export function ExecutionModeConfigPanel({request,onEditState,onSaved}:{request:Request;onEditState?:(state:ConfigEditState)=>void;onSaved?:()=>void}) {
 const lifetime=useModelRequestScope(request)
 const scopedEndpoint=centralTenantEndpoint('/api/v1/admin/conversation-runtime-config')
 const [reload,setReload]=useState(0)
 const [data,setData]=useState<{scope:object;endpoint:string;config:ModesConfig;catalog:ExecutionCatalog;draft:ModesConfig['values']['execution_modes']}|null>(null)
 const [status,setStatus]=useState<{scope:object;endpoint:string|null;busy:boolean;error:string;notice:string}|null>(null)
 const owned=data?.scope===lifetime.scope&&data.endpoint===scopedEndpoint?data:null
 const ui=status?.scope===lifetime.scope&&status.endpoint===scopedEndpoint?status:null
 const dirty=!!owned&&JSON.stringify(owned.draft)!==JSON.stringify(owned.config.values.execution_modes)
 useEffect(()=>{onEditState?.({dirty,busy:ui?.busy??true});return()=>onEditState?.({dirty:false,busy:false})},[dirty,ui?.busy,onEditState])
 useEffect(()=>{const task=lifetime.begin();if(!scopedEndpoint){setData(null);setStatus({scope:lifetime.scope,endpoint:scopedEndpoint,busy:false,error:'未取得当前账号所属租户，无法读取或保存执行方式配置。',notice:''});return}setStatus({scope:lifetime.scope,endpoint:scopedEndpoint,busy:true,error:'',notice:''});Promise.all([task.request(scopedEndpoint),task.request(endpoint)]).then(([config,catalog])=>{if(task.current()){const c=config as ModesConfig;if(!c.values?.execution_modes)throw new Error('当前服务尚未提供执行方式配置，请核对加载版本。');setData(previous=>({scope:lifetime.scope,endpoint:scopedEndpoint,config:c,catalog:catalog as ExecutionCatalog,draft:previous?.scope===lifetime.scope&&previous.endpoint===scopedEndpoint?previous.draft:nativeConfig(c.values.execution_modes)}))}}).catch(e=>{if(task.current())setStatus({scope:lifetime.scope,endpoint:scopedEndpoint,busy:false,error:String(e),notice:''})}).finally(()=>{if(task.current())setStatus(p=>p?{...p,busy:false}:p)})},[lifetime.scope,reload,scopedEndpoint])
 const save=async()=>{
  if(!owned||!scopedEndpoint||ui?.busy||!dirty)return
  const task=lifetime.begin();setStatus({scope:lifetime.scope,endpoint:scopedEndpoint,busy:true,error:'',notice:''})
  try{await task.request(scopedEndpoint,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({execution_modes:nativeConfig(owned.draft),expected_revision:owned.config.revision})});const [config,catalog]=await Promise.all([task.request(scopedEndpoint),task.request(endpoint)]);if(task.current()){const c=config as ModesConfig;if(!c.values?.execution_modes)throw new Error('当前服务尚未提供执行方式配置，请核对加载版本。');setData({scope:lifetime.scope,endpoint:scopedEndpoint,config:c,catalog:catalog as ExecutionCatalog,draft:nativeConfig(c.values.execution_modes)});setStatus({scope:lifetime.scope,endpoint:scopedEndpoint,busy:false,error:'',notice:`已保存并读回版本 ${c.revision}；下一轮采用。`});onSaved?.()}}
  catch(e){if(task.current())setStatus({scope:lifetime.scope,endpoint:scopedEndpoint,busy:false,error:String(e),notice:'草稿保留，请核对配置版本后重试。'})}
 }
 return <section className="card execution-mode-config"><h2>执行方式</h2><p className="description">只保留 DSH 原生会话。旧执行方式配置可在此保存时封存；实际依赖就绪以公共目录为准。</p>
 {owned&&!owned.catalog.modes.some(mode=>mode.id===nativeMode)&&<p role="alert" className="execution-mode-error">当前服务未提供 DSH 原生会话，请核对加载版本。</p>}
 {owned?.catalog.modes.filter(mode=>mode.id===nativeMode).map(mode=>{const enabled=owned.draft.enabled.includes(mode.id);return <div className="execution-mode-config-row" key={mode.id}><div><strong>{mode.label}</strong><p>{mode.description}</p><small>{mode.available?'当前依赖就绪':`不可用：${mode.reason||'依赖尚未就绪'}`}</small></div><div className="execution-mode-config-actions"><button type="button" role="switch" aria-checked={enabled} aria-label={`启用${mode.label}`} className={`switch${enabled?' on':''}`} disabled={ui?.busy} onClick={()=>setData({...owned,draft:{...owned.draft,enabled:enabled?[]:[nativeMode]}})}><span/></button><button type="button" className="btn sm primary" aria-pressed={true} disabled>默认</button></div></div>})}
 {owned&&!owned.draft.enabled.includes(owned.draft.default_mode)&&<p role="status" className="execution-mode-error">默认方式必须启用；请启用它或选择另一默认方式后保存。</p>}
 {ui?.error&&<p role="alert" className="execution-mode-error">{ui.error}</p>}
 <div className="footer"><p role="status">{ui?.notice||(dirty?'有未保存修改':'配置与实际采用分别核对')}</p><div className="footer-actions"><button className="btn" disabled={ui?.busy} onClick={()=>setReload(v=>v+1)}>重读配置</button><button className="btn" disabled={!dirty||ui?.busy} onClick={()=>owned&&setData({...owned,draft:nativeConfig(owned.config.values.execution_modes)})}>放弃修改</button><button className="btn primary" disabled={!dirty||ui?.busy||!owned?.catalog.modes.some(mode=>mode.id===nativeMode)||!owned?.draft.enabled.includes(nativeMode)} onClick={()=>void save()}>{ui?.busy?'处理中…':'保存配置'}</button></div></div></section>
}
