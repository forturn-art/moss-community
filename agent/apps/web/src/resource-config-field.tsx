import { useId } from 'react'
import type {PresentationMessages,PresentationContext} from './localization/presentation-metadata.mjs'
import {CONFIG_FIELDS_BASE,configFieldError} from './localization/config-fields.mjs'
import {useConfigFieldMessages} from './localization/useConfigFieldMessages'

export interface ConfigPresentation {messages:PresentationMessages;context:PresentationContext}
export interface ConfigFieldMessages {t:(key:string,params?:Record<string,string|number>)=>string;number:(value:number)=>string}
const baseMessages:ConfigFieldMessages={t:(key,params={})=>CONFIG_FIELDS_BASE[key].replace(/{{\s*(\w+)\s*}}/g,(_,name)=>String(params[name])),number:String}
function display(spec:any,field:string,fallback:string,presentation?:ConfigPresentation):string {
  if(!spec||typeof spec[field]!=='string'||!spec[field])return fallback
  return presentation?.messages.text(spec,field,presentation.context)??spec[field]
}
function enumLabel(spec:any,value:any,presentation?:ConfigPresentation):string {
  return presentation?presentation.messages.enumLabel(spec,value,presentation.context):spec?.enumLabels?.[String(value)]||String(value)
}

export interface SchemaField { key: string; type: string; label: string; placeholder: string; help: string; def: any; readOnly?: boolean; schema?: any }
export function normalizeSchema(schema: any): SchemaField[] {
  if (!schema || typeof schema !== 'object') return []
  return Object.entries(schema).map(([key, val]: [string, any]) => {
    if (typeof val === 'string') return { key, type: val, label: key, placeholder: '', help: '', def: undefined }
    return { key, type: val?.type || 'string', label: val?.label || key, placeholder: val?.placeholder || '', help: val?.help || '', def: val?.default, readOnly: val?.readOnly === true, schema: val }
  })
}
export function editableConfig(schema: any, values: Record<string, unknown>, retained: Record<string, unknown> = {}): Record<string, unknown> {
  const fields=normalizeSchema(schema),structured=fields.some(f=>['object','array'].includes(f.type))
  const readonly = new Set(fields.filter(f => f.readOnly).map(f => f.key))
  return { ...retained, ...Object.fromEntries(Object.entries(values).filter(([key]) => !readonly.has(key)).map(([key,value])=>{
    const spec=schema[key],type=spec?.type||spec
    if(typeof value!=='string')return [key,value]
    try{
      if(type==='object'||type==='array'){const parsed=JSON.parse(value);if(type==='array'?!Array.isArray(parsed):!parsed||typeof parsed!=='object'||Array.isArray(parsed))throw Error();return [key,parsed]}
      // Existing scalar-only forms keep their old save contract. The explicit
      // structured public contract requires typed siblings as well as children.
      if(structured&&['int','integer','float','number'].includes(type)){if(!value.trim())throw Error();const parsed=Number(value);if(!Number.isFinite(parsed)||(['int','integer'].includes(type)&&!Number.isInteger(parsed)))throw Error();return [key,parsed]}
      if(structured&&['bool','boolean'].includes(type)){if(!['true','false'].includes(value))throw Error();return [key,value==='true']}
    }catch{throw configFieldError('error.invalid',{label:String(spec?.label||key)},`请核对“${spec?.label||key}”的配置，输入已保留。`,key)}
    return [key,value]
  })) }
}
export function cfgStr(v: any): string {
  if (v == null) return ''
  if (typeof v === 'boolean') return v ? 'true' : 'false'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}
export function configSummary(f:SchemaField,value:any,presentation?:ConfigPresentation,messages:ConfigFieldMessages=baseMessages):string{
  const show=(spec:any,v:any,depth=0):string=>{
    if(depth>8)return messages.t('summary.deep')
    if(Array.isArray(spec?.enum)&&spec.enum.includes(v)&&typeof spec.enumLabels?.[String(v)]==='string')return enumLabel(spec,v,presentation)
    if(v==null||v==='')return messages.t('summary.unfilled')
    if(spec?.type==='object')return Object.entries(v).map(([k,item])=>messages.t('summary.field',{label:display(spec.properties?.[k],'label',k,presentation),value:show(spec.properties?.[k],item,depth+1)})).join(messages.t('summary.objectSeparator'))
    if(Array.isArray(v))return v.length?v.map(item=>show(spec?.items,item,depth+1)).join(messages.t('summary.arraySeparator')):messages.t('summary.empty')
    if(typeof v==='boolean'||spec?.type==='bool')return messages.t(v===true||v==='true'?'summary.on':'summary.off')
    return enumLabel(spec,v,presentation)
  };return show(f.schema||{type:f.type},value)
}
function StructuredValue({spec,value,onChange,disabled,messages,presentation,labelOverride,fallbackLabel,depth=0}:{spec:any;value:any;onChange:(v:any)=>void;disabled:boolean;messages:ConfigFieldMessages;presentation?:ConfigPresentation;labelOverride?:string;fallbackLabel?:string;depth?:number}){
 const id=useId(),off=disabled||spec.readOnly===true,label=labelOverride??display(spec,'label',fallbackLabel||messages.t('entry'),presentation)
 const help=display(spec,spec.help?'help':'hint',spec.help||spec.hint||'',presentation)
 if(depth>8)return <p role="alert">{messages.t('depthExceeded')}</p>
 if(spec.type==='object')return <fieldset disabled={off} className="pg-panel"><legend>{label}</legend>{Object.entries(spec.properties||{}).map(([key,child]:[string,any])=><StructuredValue key={key} spec={child} fallbackLabel={key} value={value?.[key]===undefined?child.default:value[key]} onChange={v=>onChange({...value,[key]:v})} disabled={off} depth={depth+1} messages={messages} presentation={presentation}/>)}</fieldset>
 if(spec.type==='array'){
  const rows=Array.isArray(value)?value:[],item=spec.items||{}
  if(Array.isArray(item.enum))return <fieldset disabled={off} className="pg-panel"><legend>{label}</legend>{item.enum.map((choice:any)=><label key={String(choice)} className="pg-switch-row"><span>{enumLabel(item,choice,presentation)}</span><input type="checkbox" checked={rows.includes(choice)} onChange={e=>onChange(e.target.checked?[...rows,choice]:rows.filter(v=>v!==choice))}/></label>)}</fieldset>
  return <fieldset disabled={off} className="pg-panel"><legend>{label}</legend>{rows.map((v,i)=><div key={i} className="pg-actions"><StructuredValue spec={item} labelOverride={messages.t('entry.index',{label,index:messages.number(i+1)})} value={v} onChange={next=>onChange(rows.map((old,j)=>j===i?next:old))} disabled={off} depth={depth+1} messages={messages} presentation={presentation}/><button type="button" className="btn" aria-label={messages.t('action.removeItem',{label,index:messages.number(i+1)})} disabled={off} onClick={()=>onChange(rows.filter((_,j)=>j!==i))}>{messages.t('action.remove')}</button></div>)}<button type="button" className="btn" disabled={off||rows.length>=Math.min(spec.maxItems??128,128)} onClick={()=>onChange([...rows,item.default??(item.type==='object'?{}:item.type==='array'?[]:'')])}>{messages.t('action.addItem',{label})}</button></fieldset>
 }
 const bool=['bool','boolean'].includes(spec.type),number=['int','integer','float','number'].includes(spec.type)
 return <div style={{marginTop:8}}><label className="cfg-label" htmlFor={id}>{label}</label>{bool?<input id={id} type="checkbox" role="switch" disabled={off} checked={value===true} onChange={e=>onChange(e.target.checked)}/>:Array.isArray(spec.enum)?<select id={id} className="cfg-input" disabled={off} value={value===undefined?'':String(value)} onChange={e=>onChange(spec.enum.find((v:any)=>String(v)===e.target.value))}>{spec.enum.map((v:any)=><option key={String(v)} value={String(v)}>{enumLabel(spec,v,presentation)}</option>)}</select>:<input id={id} className="cfg-input" disabled={off} type={number?'number':'text'} min={spec.minimum} max={spec.maximum} step={['integer','int'].includes(spec.type)?1:number?'any':undefined} maxLength={spec.maxLength} placeholder={display(spec,'placeholder','',presentation)} value={value??''} onChange={e=>onChange(number?(e.target.value===''?null:Number(e.target.value)):e.target.value)}/>} {help&&<p className="muted">{help}</p>}</div>
}
export function ConfigField({ f, value, onChange,presentation }: { f: SchemaField; value: string; onChange: (v: string) => void;presentation?:ConfigPresentation }) {
  const fieldId = useId(),messages=useConfigFieldMessages()
  const label=display(f.schema,'label',f.label,presentation),help=display(f.schema,f.schema?.help?'help':'hint',f.help||f.schema?.hint||'',presentation),placeholder=display(f.schema,'placeholder',f.placeholder,presentation)
  const fieldAttrs = { id: fieldId, disabled: f.readOnly === true, 'aria-describedby': help ? `${fieldId}-help` : undefined }
  if(f.type==='object'||f.type==='array'){
    let parsed:any;try{parsed=JSON.parse(value)}catch{return <p role="alert">{messages.resolve(configFieldError('error.read',{label},`“${f.label}”配置读取失败，原输入保留，请核对。`))}</p>}
    return <div><StructuredValue spec={f.schema||{type:f.type}} labelOverride={label} value={parsed} onChange={v=>onChange(JSON.stringify(v))} disabled={f.readOnly===true} messages={messages} presentation={presentation}/>{help&&<p className="muted">{help}</p>}</div>
  }
  if (f.type === 'bool') {
    return (
      <div className="cfg-toggle" style={{ marginTop: 10 }}>
        <input {...fieldAttrs} type="checkbox" checked={value === 'true'} onChange={(e) => !f.readOnly && onChange(e.target.checked ? 'true' : 'false')} />
        <label htmlFor={fieldId}>{label}</label>
        {help && <span id={`${fieldId}-help`} className="muted" style={{ marginInlineStart: 4 }}>{help}</span>}
      </div>
    )
  }
  return (
    <div style={{ marginTop: 8 }}>
      <div className="cfg-label" style={{ marginTop: 0 }}><label htmlFor={fieldId}>{label}</label>{help && <span id={`${fieldId}-help`} className="muted" style={{ marginInlineStart: 6, fontWeight: 400 }}>{help}</span>}</div>
      <input {...fieldAttrs} className="cfg-input" value={value || ''} onChange={(e) => !f.readOnly && onChange(e.target.value)} placeholder={placeholder} />
    </div>
  )
}

