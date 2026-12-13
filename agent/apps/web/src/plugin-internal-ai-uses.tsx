import {useEffect,useState} from 'react'
import type {GovernanceRequest} from './plugin-governance'
import './plugin-internal-ai-uses.css'

type Parameter={type:string;default?:string|number;enum?:string[];minimum?:number;maximum?:number;maxLength?:number}
export type InternalAIUse={id:string;label:string;description?:string;config_key:string;parameter_schema:Record<string,Parameter>}
type Model={id:string;display_name?:string;model?:string}
const effortLabels:Record<string,string>={provider_default:'按模型配置',off:'关闭',low:'低',medium:'中',high:'高'}
/** Edits the parent's tenant settings draft; saving and revision checks stay in governance. */
export function PluginInternalAIUses({items,draft,onChange,request,revision,configured,disabled=false}:{items:InternalAIUse[];draft:Record<string,any>|null;onChange:(draft:Record<string,any>)=>void;request:GovernanceRequest;revision?:number;configured?:boolean;disabled?:boolean}){
 const [models,setModels]=useState<Model[]>([]),[defaultId,setDefaultId]=useState(''),[error,setError]=useState(''),[loading,setLoading]=useState(true),[retry,setRetry]=useState(0)
 useEffect(()=>{let active=true;const controller=new AbortController();setLoading(true);setError('');setModels([]);setDefaultId('');request('/api/v1/settings/model/available',{signal:controller.signal}).then(value=>{if(!active)return;const list=value?.catalog??value?.models;if(!Array.isArray(list))throw Error('模型目录格式无效');setModels(list.filter((m:any)=>typeof m?.id==='string'));setDefaultId(value.default_model_id||'')}).catch(e=>{if(active&&e.name!=='AbortError')setError('模型目录读取失败；已有选择保留，请重试。')}).finally(()=>{if(active)setLoading(false)});return()=>{active=false;controller.abort()}},[request,retry])
 const update=(item:InternalAIUse,key:string,value:string|number)=>{if(!draft)return;onChange({...draft,[item.config_key]:{...(draft[item.config_key]||{}),[key]:value}})}
 return <article className="pg-panel pg-ai-uses"><div className="pg-heading"><div><h3>内部 AI 用途</h3><p>插件内部处理所用模型；专业业务方法仍在原入口使用。保存后供下一次调用读取。</p></div><span className="muted">{revision!=null?(configured?'已保存配置 · r':'平台默认 · r')+revision:'配置未读取'}</span></div>
 {error&&<p role="alert">{error} <button className="btn sm" onClick={()=>setRetry(v=>v+1)}>重试模型目录</button></p>}
 {loading&&<p role="status">正在读取可用模型…</p>}
 {items.map(item=>{const schema=item.parameter_schema,values=draft?.[item.config_key]||{},modelId=values.model_id??schema.model_id?.default??'',missing=!!modelId&&!models.some(m=>m.id===modelId),defaultModel=models.find(m=>m.id===defaultId);return <section className="pg-ai-use" key={item.id} aria-label={item.label}><div><h4>{item.label}</h4>{item.description&&<p>{item.description}</p>}</div><div className="pg-ai-fields">
 {schema.model_id&&<label>模型<select aria-label={item.label+'模型'} disabled={disabled||!draft} value={modelId} onChange={e=>update(item,'model_id',e.target.value)}><option value="">沿用原调用模型</option>{missing&&<option value={modelId} disabled>{modelId} · {loading||error?'待核对':'不可用（保留原值）'}</option>}{models.map(model=><option key={model.id} value={model.id}>{model.display_name||model.model||model.id}</option>)}</select><small>{modelId?missing?'原模型选择仍保留，不会自动替换。':'使用本用途指定模型。':'主会话中保留原会话选择；独立调用使用账号默认。'+(defaultModel?'（'+(defaultModel.display_name||defaultModel.model||defaultModel.id)+'）':'')}</small></label>}
 {schema.reasoning_effort&&<label>推理档位<select aria-label={item.label+'推理档位'} disabled={disabled||!draft} value={values.reasoning_effort??schema.reasoning_effort.default??'off'} onChange={e=>update(item,'reasoning_effort',e.target.value)}>{(schema.reasoning_effort.enum||[]).map(value=><option key={value} value={value}>{effortLabels[value]||value}</option>)}</select><small>按用途提交；供应商是否支持以实际调用回执为准。</small></label>}
 {schema.output_limit&&<label>输出预算<input aria-label={item.label+'输出预算'} type="number" step="1" min={schema.output_limit.minimum} max={schema.output_limit.maximum} disabled={disabled||!draft} value={values.output_limit??schema.output_limit.default??1200} onChange={e=>update(item,'output_limit',e.target.value===''?'':Number(e.target.value))}/><small>{schema.output_limit.minimum}–{schema.output_limit.maximum} Token</small></label>}
 </div></section>})}</article>
}
