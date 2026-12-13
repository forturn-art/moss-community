import {useModelCopy} from './model-copy'
import { useEffect, useRef, useState } from 'react'
import { ExecutionModeConfigPanel } from './conversation-execution-modes'
import {useModelRequestScope,type ModelOwner,type ModelRequest} from './request-scope'
export {useModelRequestScope} from './request-scope'
import { ErrorBanner } from '@dsh/ui-dom/react'

type BudgetValues = {
  query_budget_s: number
  text_budget_s: number
  office_budget_s: number
  final_reply_reserve_s: number
  max_rounds: number
}
type RuntimeConfig = {
  values: BudgetValues
  defaults: BudgetValues
  limits: Record<string, [number, number]>
  revision: number
  updated_at: string
  effective_from: string
}

const budgetFields = [
  ['query_budget_s', '普通问答与查询', '解答问题、查资料，未确认成稿目标时使用。'],
  ['text_budget_s', '纯文本成稿', '通知、报告等完整正文直接在对话中给出。'],
  ['office_budget_s', '文件与操作处理', '创建或修改Word/Excel，以及有回执的准备、提交等操作共用此预算；不代替正文回复，也不延长后台作业时限。'],
] as const

export type ConfigEditState = {dirty:boolean;busy:boolean}
type ConfigEditReporter = (state:ConfigEditState) => void
// Only boolean status leaves the editor. Draft values and credentials stay local.
function useConfigEditReport(dirty:boolean,busy:boolean,onEditState?:ConfigEditReporter) {
  useEffect(()=>{onEditState?.({dirty,busy});return()=>onEditState?.({dirty:false,busy:false})},[dirty,busy,onEditState])
}
function useConfigEditAggregate(lifetime:ReturnType<typeof useModelRequestScope>,onEditState:ConfigEditReporter|undefined,dirty:boolean,busy:boolean) {
  const [children,setChildren]=useState<{scope:object;values:Record<string,ConfigEditState>}|null>(null)
  const callbacks=useRef<{scope:object;values:Record<string,ConfigEditReporter>}|null>(null)
  if(callbacks.current?.scope!==lifetime.scope)callbacks.current={scope:lifetime.scope,values:{}}
  const child=(name:string)=>callbacks.current!.values[name]??(callbacks.current!.values[name]=(state)=>{
    if(!lifetime.current())return
    setChildren(previous=>{
      const values=previous?.scope===lifetime.scope?previous.values:{}
      if(values[name]?.dirty===state.dirty&&values[name]?.busy===state.busy)return previous
      return{scope:lifetime.scope,values:{...values,[name]:{dirty:state.dirty,busy:state.busy}}}
    })
  })
  const values=children?.scope===lifetime.scope?Object.values(children.values):[]
  useConfigEditReport(dirty||values.some(value=>value.dirty),busy||values.some(value=>value.busy),onEditState)
  return child
}

export function sameConversationBudget(left:BudgetValues,right:BudgetValues) {
  return (['query_budget_s','text_budget_s','office_budget_s','final_reply_reserve_s','max_rounds'] as const).every(key=>Object.is(left[key],right[key]))
}

function fmt(t?: string | null) { return t ? new Date(t).toLocaleString() : '—' }

export function ModelManagementEntry({onOpen,blockedReason}:{onOpen?:()=>void;blockedReason?:string}) {
  return <section className="card" aria-label="模型设置入口">
    <div className="section-head"><h2>模型接入统一管理</h2></div>
    <p className="description">添加模型、维护供应商连接与密钥、设置默认模型，统一在「系统配置 → 模型管理」完成。</p>
    <p className="panel-hint">对话中仍可选择本次使用的模型。这里不重复保存连接；当前已选模型和凭据保持原值。</p>
    <button type="button" className="btn primary" disabled={!onOpen||!!blockedReason} onClick={()=>{if(onOpen&&!blockedReason)onOpen()}}>前往模型设置</button>
    {blockedReason ? <p className="muted" role="status">{blockedReason}</p> : !onOpen && <p className="muted">请从后台系统配置打开；入口不可用时联系管理员。</p>}
  </section>
}

export function ConversationRuntimeConfigPanel({ request, onEditState, onOpenModelSettings, unified=false }: { unified?:boolean; request: (url: string, init?: RequestInit) => Promise<RuntimeConfig>; onEditState?:ConfigEditReporter; onOpenModelSettings?:()=>void }) {
 const copy = useModelCopy()
  const lifetime=useModelRequestScope(request)
  const budgetOwner=useRef<ModelOwner|null>(null)
  const [loading,setLoading]=useState(false)
  const [storedConfig, setConfig] = useState<RuntimeConfig | null>(null)
  const [storedDraft, setDraft] = useState<BudgetValues | null>(null)
  const ownedBudget=budgetOwner.current===lifetime.owner&&lifetime.current()
  const config=ownedBudget?storedConfig:null,draft=ownedBudget?storedDraft:null
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [saving, setSaving] = useState(false)
  const [advanced, setAdvanced] = useState(unified)
  const [diagnostics,setDiagnostics]=useState(false)
  const [sub, setSub] = useState<'model' | 'budget' | 'execution' | 'receipt'>(unified?'budget':'model')

  const refresh = async () => {
    const task=lifetime.begin();setLoading(true)
    try{const v=await task.request(centralTenantEndpoint('/api/v1/admin/conversation-runtime-config')!) as RuntimeConfig
      if(task.current()){budgetOwner.current=lifetime.owner;setConfig(v);setDraft(prev=>prev??v.values);setError('')}
    }catch(e){if(task.current())setError(modelErrorMessage(e))}finally{if(task.current())setLoading(false)}
  }
  useEffect(() => {budgetOwner.current=null;setConfig(null);setDraft(null);setSaving(false);setNotice('');setError('');void refresh()}, [lifetime.scope])

  const dirty = budgetOwner.current===lifetime.owner && !!config && !!draft && !sameConversationBudget(config.values,draft)
  const report=useConfigEditAggregate(lifetime,onEditState,dirty,saving||loading)
  const atDefault = !!config && !!draft && sameConversationBudget(config.defaults,draft)
  const limit = (key: keyof BudgetValues) => config?.limits?.[key] ?? [30, 350]
  const setNum = (key: keyof BudgetValues, v: string) => {
    setDraft((d) => d ? { ...d, [key]: v === '' ? NaN : Number(v) } : d)
    setNotice('')
  }

  const save = async () => {
    if (!draft || !config || saving || loading || budgetOwner.current!==lifetime.owner) return
    const task=lifetime.begin()
    setSaving(true); setNotice(''); setError('')
    try {
      const body = {
        query_budget_s: draft.query_budget_s,
        text_budget_s: draft.text_budget_s,
        office_budget_s: draft.office_budget_s,
        final_reply_reserve_s: draft.final_reply_reserve_s,
        expected_revision: config.revision,
      }
      await task.request(centralTenantEndpoint('/api/v1/admin/conversation-runtime-config')!, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      })
      if(!task.current())return
      const saved=await task.request(centralTenantEndpoint('/api/v1/admin/conversation-runtime-config')!) as RuntimeConfig
      if(!task.current())return
      if(!sameConversationBudget(saved.values,draft))throw Error(copy("保存已提交，但读回未确认；草稿保留，请核对后再操作。"))
      setConfig(saved); setDraft(saved.values)
      setNotice(copy("已保存，版本 {{version}}，下一轮采用。", {version: saved.revision}))
    } catch (e) {
      if(!task.current())return
      const msg = modelErrorMessage(e)
      if (msg.includes('409') || msg.includes('已被') || msg.includes('重读')) {
        setNotice(copy("配置已被其他人修改，已重读最新值；草稿保留，请核对后再保存。"))
        setSaving(false);void refresh()
      } else {
        setError(msg)
      }
    } finally { if(task.current())setSaving(false) }
  }

  const valid = !!draft && budgetFields.every(([k]) => {
    const v = draft[k]
    const [lo, hi] = limit(k)
    return Number.isInteger(v) && v >= lo && v <= hi
  }) && Number.isInteger(draft.final_reply_reserve_s) && draft.final_reply_reserve_s >= limit('final_reply_reserve_s')[0] && draft.final_reply_reserve_s <= limit('final_reply_reserve_s')[1]

  if(unified)return <div className="conversation-runtime-config unified-runtime">
    <section className="card runtime-budget-panel" aria-label={copy("智能会话运行配置")}>
      <div className="section-head"><h2>{copy("运行时限")}</h2><span className="subtle">{copy("保存后下一轮采用")}</span></div>
      {error&&<ErrorBanner>{copy(error)}</ErrorBanner>}
      {!config&&!error&&<p className="muted">{copy("正在读取运行时限…")}</p>}
      {config&&draft&&<>
        <div className="runtime-time-grid">{budgetFields.map(([key,,],index)=>{const [lo,hi]=limit(key);return <label className="runtime-time-card" key={key}><span>{[copy("问答与查询"),copy("正文成稿"),copy("文件与操作")][index]}</span><span className="runtime-unit-input"><input aria-label={[copy("问答与查询"),copy("正文成稿"),copy("文件与操作")][index]} className="cfg-input" type="number" min={lo} max={hi} step={1} title={copy("允许 {{min}}–{{max}} 秒", {min: lo, max: hi})} disabled={saving||loading} value={Number.isNaN(draft[key])?'':draft[key]} onChange={event=>setNum(key,event.target.value)}/><span>{copy("秒")}</span></span></label>})}</div>
        <div className="runtime-extras"><label className="runtime-time-card"><span>{copy("收尾预留")}</span><span className="runtime-unit-input"><input aria-label={copy("收尾预留")} className="cfg-input" type="number" min={limit('final_reply_reserve_s')[0]} max={limit('final_reply_reserve_s')[1]} step={1} disabled={saving||loading} value={Number.isNaN(draft.final_reply_reserve_s)?'':draft.final_reply_reserve_s} onChange={event=>setNum('final_reply_reserve_s',event.target.value)}/><span>{copy("秒")}</span></span></label><div className="runtime-time-card"><span>{copy("最多循环轮数 ")}<small>{copy("只读")}</small></span><span className="runtime-readonly"><output aria-label={copy("最多循环轮数")}>{config.values.max_rounds}</output><span>{copy("轮")}</span></span></div></div>
        {!valid&&<p className="feedback" role="alert">{copy("请填写允许范围内的整数秒。")}</p>}
        <div className="footer"><p className="feedback" role="status" aria-live="polite">{notice||(dirty?copy("有未保存修改"):'')}</p><div className="footer-actions"><button type="button" className="btn" disabled={saving||loading||atDefault} onClick={()=>{setDraft(config.defaults);setNotice(copy("默认值已放入草稿。"))}}>{copy("恢复默认")}</button><button type="button" className="btn" disabled={saving||loading||!dirty} onClick={()=>{setDraft(config.values);setNotice(copy("已放弃修改。"))}}>{copy("放弃修改")}</button><button type="button" className="btn primary" disabled={saving||loading||!dirty||!valid} onClick={()=>void save()}>{saving?copy("保存中…"):copy("保存配置")}</button></div></div>
      </>}
    </section>
    <details className="advanced runtime-diagnostics" onToggle={event=>setDiagnostics(event.currentTarget.open)}><summary>{copy("维护诊断与实际采用")}</summary>{diagnostics&&<><p className="muted">{copy("保存版本 ")}{config?.revision??'—'} · {fmt(config?.updated_at)}{copy("。收尾预留计入总时限，实际不超过选定时限的 20%。")}</p><ModelVerificationPanel request={request} active onEditState={report('verification')}/><ExecutionModeConfigPanel request={request} onEditState={report('execution')} onSaved={()=>void refresh()}/></>}</details>
  </div>

  return (
    <div className="conversation-runtime-config">
    {!unified&&<nav className="subtabs" role="tablist" aria-label="模型与运行设置">
      <button type="button" role="tab" aria-selected={sub === 'model'} onClick={() => setSub('model')}>模型与API</button>
      <button type="button" role="tab" aria-selected={sub === 'budget'} onClick={() => setSub('budget')}>运行预算</button>
      <button type="button" role="tab" aria-selected={sub === 'execution'} onClick={() => setSub('execution')}>执行方式</button>
    <button type="button" role="tab" aria-selected={sub === 'receipt'} onClick={() => setSub('receipt')}>验证与实际采用</button>
    </nav>}
    <div hidden={sub !== 'model'}><ModelManagementEntry onOpen={onOpenModelSettings} blockedReason={dirty?'运行预算有未保存修改，请先保存或放弃后再打开模型设置。':saving||loading?'运行配置正在读写，请稍后打开模型设置。':undefined} /></div>
    {!unified&&<div hidden={sub !== 'execution'} role="tabpanel" aria-label="执行方式"><ExecutionModeConfigPanel request={request} onEditState={report('execution')} onSaved={()=>void refresh()}/></div>}
    <div hidden={sub !== 'budget'} role="tabpanel" aria-label="运行预算">
      <section className="card runtime-budget-panel" aria-label={copy("智能会话运行配置")}>
        <div className="section-head"><h2>执行预算</h2><button type="button" className="btn sm" disabled={saving || !config || atDefault} onClick={() => { if (config) { setDraft(config.defaults); setNotice('默认值已放入草稿；保存后才会采用。') } }}>{copy("恢复默认")}</button></div>
        <p className="description">设置一轮任务最多可用的时间。保存后从下一轮采用，正在运行的会话保持原配置。</p>
        {config && <p className="subtle">预算版本 {config.revision} · {fmt(config.updated_at)}</p>}
        {error && <ErrorBanner>{copy(error)}</ErrorBanner>}
        {config && draft && <>
          {budgetFields.map(([key, label, help]) => { const [lo, hi] = limit(key); return <label key={key} className="runtime-budget-field"><span>{label}<small>{help}</small></span><span className="field-edit"><input className="cfg-input" type="number" min={lo} max={hi} step={1} disabled={saving} value={Number.isNaN(draft[key]) ? '' : draft[key]} onChange={e => setNum(key, e.target.value)} /><span>{copy("秒")}</span><span className="field-hint">默认 {config.defaults[key]}{copy(" 秒")}</span></span></label> })}
          <p className="subtle">可填 {limit('query_budget_s')[0]}–{limit('query_budget_s')[1]} 的整数。预算不是等待时长，也不是质量保证。</p>
          <details className="advanced" open={advanced} onToggle={e => setAdvanced((e.target as HTMLDetailsElement).open)}><summary>高级设置 · 循环与收尾</summary>
            <div className="runtime-budget-field"><span>{copy("最多循环轮数")}<small>包含理解、工具调用后的处理、修正与收尾；保持现有上限。</small></span><span><b className="readonly-value">{draft.max_rounds}</b>轮 <span className="subtle"> · 只读</span></span></div>
            <label className="runtime-budget-field"><span>收尾预留上限<small>计入总预算，实际取本值与选定预算 20% 中的较小值。</small></span><span className="field-edit"><input className="cfg-input" type="number" min={limit('final_reply_reserve_s')[0]} max={limit('final_reply_reserve_s')[1]} step={1} disabled={saving} value={Number.isNaN(draft.final_reply_reserve_s) ? '' : draft.final_reply_reserve_s} onChange={e => setNum('final_reply_reserve_s', e.target.value)} /><span>{copy("秒")}</span><span className="field-hint">默认 {config.defaults.final_reply_reserve_s}{copy(" 秒")}</span></span></label>
            <p className="subtle">{valid ? <>草稿计算：查询 {Math.min(draft.final_reply_reserve_s, draft.query_budget_s * .2)} 秒 / 文本 {Math.min(draft.final_reply_reserve_s, draft.text_budget_s * .2)} 秒 / 文件 {Math.min(draft.final_reply_reserve_s, draft.office_budget_s * .2)}{copy(" 秒")}</> : '草稿数字未完成或超出允许范围，暂不能计算或保存；请填写各项允许范围内的整数。'}</p>
          </details>
          <div className="footer"><p className="feedback" role="status" aria-live="polite">{notice || (dirty ? '有未保存修改；保存后下一轮采用。' : '草稿未修改；保存值与实际采用分别核对。')}</p><div className="footer-actions"><button type="button" className="btn" disabled={saving || !dirty} onClick={() => { setDraft(config.values); setNotice('已放弃修改，恢复保存值。') }}>{copy("放弃修改")}</button><button type="button" className="btn primary" disabled={saving || !dirty || !valid} onClick={() => void save()}>{saving ? copy("保存中…") : copy("保存配置")}</button></div></div>
        </>}
      </section>
    </div>
    
    <div hidden={sub !== 'receipt'} role="tabpanel" aria-label="验证与实际采用">
      <ModelVerificationPanel request={request} active={sub === 'receipt'} onEditState={report('verification')} />
      <details className="card disclosure"><summary><div className="summary-text"><h2>已保存预算与平台边界</h2><p className="description">仅为配置来源；不是本轮实际采用记录。</p></div><span className="badge primary">只读来源</span></summary>
        {config && <div className="metrics">{budgetFields.map(([key,label]) => <div className="metric" key={key}><span>{label}</span><strong>{config.values[key]}<small>{copy("秒")}</small></strong></div>)}<div className="metric"><span>收尾预留上限</span><strong>{config.values.final_reply_reserve_s}<small>{copy("秒")}</small></strong></div></div>}
        <p className="subtle">当前保存版本 {config?.revision ?? '—'} · 下一轮生效。真实每轮预算、已用/剩余时间与收尾预留以运行日志为准。</p>
        <div className="limit-row"><span>内部执行请求允许上限<strong>350 秒</strong></span><span>普通模型请求源码默认<strong>180 秒</strong></span><span>后台任务<strong>使用自身预算</strong></span></div>
        <p className="description">平台普通请求的实际值沿集中模型 API 管理读取，详细容量仅平台管理员可见。合法内部预算可以替代普通请求默认，纯文本任务不会因此被截到 180 秒。嵌入式插件助手仍用自己的配置。</p>
      </details>
    <details className="card disclosure">
      <summary><div className="summary-text"><h2>上下文与整理</h2><p className="description">查看内容来源，以及哪些设置尚未实际消费。</p></div><span className="badge primary">只读来源</span></summary>
      <div className="source-list">
        {[
          ['会话历史与压缩', 'DSH原生会话管理', '历史从原生会话恢复，压缩沿原生容量与运行记录；不再注入旧历史正文或运行旧摘要整理。'],
          ['文件与专业依据', '按获权引用读取', '文件、专业工作与业务证据仍由平台校验身份、范围和版本；不会随上下文控制退役而取消。'],
        ].map(([title, value, desc]) => <div className="source-row" key={title}><div className="source-title">{title}</div><div className="number">{value}</div><div className="secondary">{desc}</div></div>)}
        <div className="compat">旧上下文设置只读保留，供追溯及旧兼容路径使用；原生会话不再读取这些设置，业务回执按可信身份独立回查，历史与压缩由DSH管理。</div>
      </div>
    </details>
    <details className="card disclosure">
      <summary><div className="summary-text"><h2>对话插件配置来源</h2><p className="description">下列说明区分各自职责；当前字段与启停以实际加载的插件声明为准。</p></div><span className="badge primary">来源核对</span></summary>
      <div className="source-list">
        {[
          ['Markdown', '展示设置', 'GFM 渲染，影响输出排版，不改变模型预算。'],
          ['思考展示', '展示设置', '显示与默认展开，不是模型的推理强度。'],
          ['工具展示', '展示设置', '列表数量与默认展开，不控制后台实际执行次数。'],
          ['资源检索', '指定链路消费', '条目数配置作用于现有资源组合，不是所有搜索的统一返回数。'],
          ['执行防护', '调用确认', '资源调用确认；不得关闭必要权限和强制审批。'],
          ['表达风格', '部分消费', '部分消费：引用来源、实用提示只在特定资源摘要链路消费；个人写作偏好另有来源。'],
          ['记忆', '插件专用配置', '个人、团队、策略、额度、超时与跨域，保留实际权限与自身时限。'],
          ['任务对话助手', '独立助手配置', '由调用业务提供提示、获权工具与输出协议，助手使用自身预算和配置。'],
        ].map(([name, status, desc]) => (
          <div className="source-row" key={name}><div className="source-title">{name}</div><div className="secondary">{status}</div><div className="secondary">{desc}</div></div>
        ))}
        <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>以上为源码审查说明，不是当前实例健康检查。专用配置继续在插件治理中维护，本页只做来源核对，不做另一套编辑器。</p>
      </div>
    </details>
    </div>
    </div>
  )
}

type CatalogModel = DirectoryItem & { selected?: boolean; effective?: boolean }
type ModelSettings = {
  main: { model?: string; model_api_key?: string }
  selected: string
  effective: string
  save_effective: boolean
  model_policy_supported?: boolean
  model_selection_supported?: boolean
  model_verification_supported?: boolean
  configuration_scope?: string
  chat_models?: { desktop?: string; mobile?: string }
  plugin_model?: string
  default_model_id?: string | null
  selection_mode?: 'default' | 'purpose'
  purposes?: Record<string, string>
  connection: { name: string; api_base: string }
  catalog: CatalogModel[]
  catalog_count: number
  catalog_revision?: number
  key_state: { tenant_configured: boolean; source: string; masked: string; count: number; default_available?: boolean | null | 'unknown' }
  consumers: { plugin_id: string; label: string }[]
}

export const configurationScopeLabel = (value: ModelSettings | null, field: '密钥' | '连接') => value?.configuration_scope === 'platform_default_template' ? `平台默认模板${field}` : value?.configuration_scope === 'tenant' ? `租户配置${field}` : `${field}配置范围未确认`
export const modelErrorMessage = (error: unknown) => {
  const message = String(error)
  if (message.includes('model_disabled')) return '该模型已停用；请在模型配置中启用，或选择其他已启用模型'
  if (message.includes('model_binding_unconfirmed')) return '旧主模型绑定未确认；请先核对配置或指定真实默认模型'
  if (message.includes('model_alias_source_conflict')) return '型号别名与来源配置冲突：该型号存在旧 ID 合卡，且两端策略或来源不一致。请核对「兼容旧型号」卡与原生来源后重试；若持续出现请联系管理员核对目录与默认引用，不要反复保存。'
  if (message.includes('model_alias_unconfirmed')) return '型号别名的原生来源未确认，暂不能用于本次保存；请刷新后核对来源。'
  if (message.includes('model_source_unavailable')) return '底座原生来源暂不可用，本次保存未提交；请稍后刷新重试，不自动重发。'
  if (message.includes('source_revision_conflict')) return '来源版本已变化，旧草稿保留；请刷新后重新编辑再保存。'
  if (message.includes('revision_conflict')) return '配置已被其他人修改，请刷新后重新编辑再保存。'
  return message.replace(/[。.!！]+$/, '')
}
const MODEL_ENDPOINT = '/api/v1/settings/model'
export const modelSelectionValue = (value?: string) => !value || ['main', 'default', 'product-main'].includes(value) ? 'main' : value

export const withTimeout = <T,>(pending: Promise<T>, ms = 15000): Promise<T> => new Promise<T>((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error('请求超时，请稍后重试（服务可能正在重载）。')), ms)
  pending.then(
    (value) => { clearTimeout(timer); resolve(value) },
    (error) => { clearTimeout(timer); reject(error) },
  )
})

/** A write receipt is not the complete settings view; never retry an ambiguous write. */

type DirectoryItem={id:string;provider:string;model:string;connection_id?:string;display_name?:string;description?:string;capabilities?:string[];enabled?:boolean}
export const centralTenantEndpoint=(endpoint:string)=>endpoint
export async function saveAndReadCentralConfig<T>(request:ModelRequest, endpoint:string, body:Record<string,unknown>):Promise<T> {
  await withTimeout(request(endpoint,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}))
  try{return await withTimeout(request(endpoint)) as T}
  catch{throw new Error('保存已提交，但读回未确认；草稿保留，请核对，不自动重发。')}
}
import {ModelRoutingReceipt,type ModelRouting} from '@dsh/ui-dom/model-routing-receipt'
export {ModelRoutingReceipt} from '@dsh/ui-dom/model-routing-receipt'
type VerificationResult = { ok: boolean; status: string; response_received: boolean; model_routing: ModelRouting | null; elapsed_ms: number; error: string | null }
type ModelReceipt = { id: string; consumer: string; created_at: string; status: string; model_routing: ModelRouting | null; elapsed_ms: number }

export const temporaryModelFields = (value?: string, _allowed = true) => value?.trim() ? {requested_model: value.trim()} : {}


type BudgetConversation = {id: string; name?: string; title?: string}
type BudgetRunChoice = {id: string; label: string}
type BudgetRunDetail = {id: string; conversation_id: string; status: string; output?: {runtime_budget?: {revision?: number; actual?: Record<string, unknown> | null}; model_routing?: ModelRouting | null}}

/** Account-private, explicitly selected run; configuration and model receipts never supply budget values. */
export function ConversationRunBudgetReceipt({request, active = true}: {request: ModelRequest; active?: boolean}) {
  const lifetime = useModelRequestScope(request)
  const activation = useRef<{scope: object; active: boolean; id: object} | null>(null)
  if (!activation.current || activation.current.scope !== lifetime.scope || activation.current.active !== active) activation.current = {scope:lifetime.scope,active,id:{}}
  const epoch = activation.current
  type Selection = {epoch: object; conversations: BudgetConversation[]; conversation: string; runs: BudgetRunChoice[]; run: string; detail: BudgetRunDetail | null; busy: boolean; error: string}
  const blank = (): Selection => ({epoch:epoch.id,conversations:[],conversation:'',runs:[],run:'',detail:null,busy:false,error:''})
  const [stored, setStored] = useState<Selection | null>(null)
  const ui = active && stored?.epoch === epoch.id ? stored : blank()
  const selection = useRef<Selection | null>(null)
  selection.current = ui
  const eligible = () => active && activation.current === epoch && lifetime.current()
  const update = (change: Partial<Selection>) => {
    if (!eligible()) return
    const next = {...(selection.current?.epoch === epoch.id ? selection.current : blank()),...change,epoch:epoch.id}
    selection.current = next; setStored(next)
  }
  const unavailable = (error: unknown) => /401|403|404/.test(String(error)) ? '本轮记录不可读或不存在；未采用旧值，不自动切换或重试。' : `读取未确认：${String(error)}；未采用旧值。`
  useEffect(() => {
    const task = lifetime.begin()
    if (!active) {setStored(null);return}
    update({...blank(),busy:true})
    void withTimeout(task.request('/api/v1/conversations')).then(value => {
      if (!task.current() || !eligible()) return
      if (!Array.isArray(value)) throw Error('会话列表格式不匹配')
      update({conversations:value.filter((item): item is BudgetConversation => !!item && typeof item.id === 'string' && !!item.id).map(item => ({id:item.id,name:typeof item.name === 'string' && item.name.trim() ? item.name.trim() : undefined,title:typeof item.title === 'string' && item.title.trim() ? item.title.trim() : undefined})),busy:false})
    }).catch(error => {if(task.current() && eligible())update({error:unavailable(error),busy:false})})
  }, [lifetime.scope, epoch])
  const selectConversation = async (id: string) => {
    if (!eligible() || selection.current !== ui || id && !ui.conversations.some(item => item.id === id)) return
    const task = lifetime.begin()
    update({conversation:id,runs:[],run:'',detail:null,error:'',busy:!!id})
    if (!id) return
    try {
      const value = await withTimeout(task.request(`/api/v1/conversations/${encodeURIComponent(id)}`)) as {conversation?: {id?: string}; messages?: {role?: string; meta?: unknown}[]; active_run?: {id?: string; conversation_id?: string} | null}
      if (!task.current() || !eligible()) return
      if (value?.conversation?.id !== id || !Array.isArray(value.messages)) throw Error('会话标识或内容格式不匹配')
      const runs: BudgetRunChoice[] = []
      for (const message of value.messages) {
        if (message?.role !== 'assistant') continue
        let meta: unknown = message.meta
        if (typeof meta === 'string') {try {meta=JSON.parse(meta)} catch {continue}}
        const rid = meta && typeof meta === 'object' ? (meta as {run_id?: unknown}).run_id : null
        if (typeof rid === 'string' && rid && !runs.some(run => run.id === rid)) runs.push({id:rid,label:`第 ${runs.length + 1} 轮回答`})
      }
      const running = value.active_run
      if (running?.id && running.conversation_id === id && !runs.some(run => run.id === running.id)) runs.push({id:running.id,label:`第 ${runs.length + 1} 轮回答 · 运行中`})
      update({runs,busy:false})
    } catch(error) {if(task.current() && eligible())update({error:unavailable(error),busy:false})}
  }
  const readRun = async (id: string) => {
    if (!eligible() || selection.current !== ui || id && !ui.runs.some(run => run.id === id)) return
    const cid = ui.conversation, task = lifetime.begin()
    update({run:id,detail:null,error:'',busy:!!id})
    if (!id) return
    try {
      const value = await withTimeout(task.request(`/api/v1/conversation-runs/${encodeURIComponent(id)}`)) as BudgetRunDetail
      if (!task.current() || !eligible()) return
      if (value?.id !== id || value.conversation_id !== cid) throw Error('本轮运行标识或会话归属不匹配')
      update({detail:value,busy:false})
    } catch(error) {if(task.current() && eligible())update({error:unavailable(error),busy:false})}
  }
  const detail = ui.detail
  const terminal = !!detail && ['ok','partial','needs_input','no_result','failed','cancelled','budget_exhausted','timeout','interrupted'].includes(detail.status)
  const statusLabel = detail ? ({ok:'已完成',partial:'部分完成',needs_input:'需要补充',no_result:'无结果',failed:'失败',cancelled:'已取消',budget_exhausted:'预算耗尽',timeout:'超时',interrupted:'已中断',running:'运行中'} as Record<string,string>)[detail.status] || '未知' : '未知'
  const budget = terminal ? detail.output?.runtime_budget : null
  const actual = budget?.actual && typeof budget.actual === 'object' ? budget.actual : null
  const seconds = (value: unknown) => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? `${Number(value.toFixed(3))} 秒` : '未知'
  const category = actual?.selected_category === 'query' ? '普通问答与查询' : actual?.selected_category === 'text' ? '纯文本成稿' : actual?.selected_category === 'office' ? 'Word / Excel 成稿' : actual?.selected_category === 'operation' ? '操作处理' : '未知'
  return <div className="selected-run-budget">
    <p className="description">选择我的会话和本轮回答，读取同一轮真实运行记录；不采用当前配置或未保存草稿补值。</p>
    <div className="model-grid"><div className="model-field"><label htmlFor="budgetConversation">我的会话</label><select id="budgetConversation" className="model-input" value={ui.conversation} disabled={!active || !ui.conversations.length} onChange={e=>void selectConversation(e.target.value)}><option value="">请选择我的会话</option>{ui.conversations.map(item=><option key={item.id} value={item.id}>{item.name || item.title || '未命名会话'}</option>)}</select></div><div className="model-field"><label htmlFor="budgetRun">本轮回答</label><select id="budgetRun" className="model-input" value={ui.run} disabled={!active || !ui.runs.length} onChange={e=>void readRun(e.target.value)}><option value="">请选择本轮回答</option>{ui.runs.map(run=><option key={run.id} value={run.id}>{run.label}</option>)}</select></div></div>
    <div className="inline-actions"><button type="button" className="btn" disabled={!active || !ui.run || ui.busy} onClick={()=>void readRun(ui.run)}>刷新本轮回执</button><span className="panel-hint" role="status">{ui.busy ? '读取中；旧值已清空。' : !ui.run ? '尚未选择本轮运行记录。' : ''}</span></div>
    {ui.error && <ErrorBanner>{ui.error}</ErrorBanner>}
    {detail && <p className="panel-hint" role="status">本轮状态：{statusLabel}</p>}
    {detail?.status === 'running' ? <p className="panel-hint">本轮仍在运行，终态回执未生成。</p> : detail && !terminal ? <p className="panel-hint">本轮终态未知，尚无可确认的预算回执。</p> : terminal && !actual ? <p className="panel-hint">旧轮未记录实际预算，或本轮在进入执行前结束；无法确认预算值。</p> : null}
    {actual && <div className="receipt"><div className="receipt-head"><span>本轮：{category}</span><span>预算版本 {typeof budget?.revision === 'number' && Number.isInteger(budget.revision) && budget.revision >= 0 ? budget.revision : '未知'}</span></div><div className="metrics">{[['选定总预算','selected_budget_s'],['已用时间','budget_used_s'],['剩余时间','remaining_s'],['实际收尾预留','final_reply_reserve_s']].map(([label,key])=>{const value=seconds(actual[key]);return <div className="metric" key={key}><span>{label}</span><strong>{value === '未知' ? value : <>{value.slice(0,-2)}<small>秒</small></>}</strong></div>})}</div><p className="receipt-note">{actual.selection_changed === true ? '本轮选择发生变化；按最终当前真实选择显示。' : '本轮真实记录；不从保存配置推算。'} 结束原因：{typeof actual.execution_end_reason === 'string' && ['ok','partial','needs_input','no_result','failed','cancelled','budget_exhausted','timeout'].includes(actual.execution_end_reason) ? actual.execution_end_reason : '未知'}。</p><p className="receipt-note">执行阶段耗时：{seconds(actual.execution_used_s)} · 收尾阶段消耗：{seconds(actual.reserve_used_s)}。总预算已包含理解耗时，不包含进入工具循环前的名额等待。</p></div>}
    {terminal && <ModelRoutingReceipt routing={detail.output?.model_routing} />}
  </div>
}

export function ModelVerificationPanel({request, active = true, onEditState}: {request: ModelRequest; active?: boolean;onEditState?:ConfigEditReporter}) {
  const lifetime = useModelRequestScope(request)
  const [draft, setDraft] = useState<{owner: ModelOwner; model: string} | null>(null)
  const [saved, setSaved] = useState<{owner: ModelOwner; scope:object; data: ModelSettings; items: ModelReceipt[]} | null>(null)
  const [state, setState] = useState<{scope: object; busy: boolean; error: string; notice: string; result: VerificationResult | null} | null>(null)
  const pending = useRef<{cancel: () => void; scope: object} | null>(null)
  const data = saved?.owner === lifetime.owner ? saved.data : null
  const items = saved?.owner === lifetime.owner ? saved.items : []
  const verificationSupported = data?.model_verification_supported === true && saved?.scope === lifetime.scope
  const model = draft?.owner === lifetime.owner ? draft.model : ''
  const ui = state?.scope === lifetime.scope ? state : {busy:false,error:'',notice:'',result:null}
  useConfigEditReport(false,ui.busy,onEditState)
  const update = (change: Partial<Omit<NonNullable<typeof state>, 'scope'>>) => {
    if (lifetime.current()) setState(previous => ({scope:lifetime.scope,busy:false,error:'',notice:'',result:null,...(previous?.scope === lifetime.scope ? previous : {}),...change}))
  }
  const refresh = async () => {
    if (!active || ui.busy || !lifetime.current()) return
    const task = lifetime.begin()
    try {
      const value = await withTimeout(task.request(MODEL_ENDPOINT)) as ModelSettings
      if (!task.current()) return
      setSaved({owner:lifetime.owner,scope:lifetime.scope,data:value,items:[]}); update({error:''})
      if (value.model_verification_supported !== true) return
      const history = await withTimeout(task.request(`${MODEL_ENDPOINT}/receipts`)) as {items: ModelReceipt[]}
      if (task.current()) setSaved({owner:lifetime.owner,scope:lifetime.scope,data:value,items:history.items})
    } catch (e) {if (task.current()) update({error:`读取未确认：${modelErrorMessage(e)}`})}
  }
  useEffect(() => {
    if (active) void refresh()
    else {pending.current?.cancel(); lifetime.begin()}
    return () => {pending.current?.cancel()}
  }, [lifetime.scope, active])
  const verify = async () => {
    if (!active || ui.busy || !data || !verificationSupported || !lifetime.current()) return
    const task = lifetime.begin(), controller = new AbortController()
    let cancelled = false
    const cancel = () => {cancelled = true; controller.abort(); if(task.current()) update({busy:false,result:null,notice:'已请求取消；选择保留，不自动重发。'})}
    pending.current = {cancel,scope:lifetime.scope}
    update({busy:true,error:'',notice:'',result:null})
    // Transport guard only; the server owns the fixed 20-second verification deadline.
    const timer = setTimeout(cancel, 25000)
    try {
      const value = await task.request(`${MODEL_ENDPOINT}/verify`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(temporaryModelFields(model)),signal:controller.signal}) as VerificationResult
      if (!task.current() || cancelled) return
      update({result:value,notice:value.response_received ? '已收到真实响应；引擎与实际采用以回执为准。' : '未确认真实响应；选择保留，不自动重发。'})
      const history = await withTimeout(task.request(`${MODEL_ENDPOINT}/receipts`)) as {items:ModelReceipt[]}
      if (task.current() && !cancelled) setSaved({owner:lifetime.owner,scope:lifetime.scope,data,items:history.items})
    } catch (e) {if(task.current() && !cancelled) update({error:`验证未确认：${modelErrorMessage(e)}。选择保留，不自动重发。`})}
    finally {clearTimeout(timer); if(pending.current?.cancel === cancel) pending.current=null; if(task.current()) update({busy:false})}
  }
  return <><section className="card model-api-panel" aria-label="单次验证">
    <div className="section-head"><h2>单次验证</h2><span className="badge">管理员 · 真实只读调用</span></div>
    <p className="description">仅验证当前登录账号所属租户已保存配置与临时模型选择；平台默认模板及未保存草稿不参与本次验证，不保存默认或Key。主对话、插件助手的实际采用在下方分别核对；此验证不冒充业务消费者。</p>
    {ui.error && <ErrorBanner>{ui.error}</ErrorBanner>}
    {!verificationSupported && <p className="panel-hint">当前运行后端尚未支持单次验证；目录与保存支持不代表运行能力，需加载支持版本后核对。</p>}
    <div className="model-grid"><div className="model-field"><label htmlFor="trialCaller">调用方</label><select id="trialCaller" className="model-input" disabled><option>模型连接验证</option></select><small>真实消费方由宿主记录，不接受客户端自报。</small></div>
      <div className="model-field"><label htmlFor="trialModel">本次模型</label><select id="trialModel" className="model-input" disabled={ui.busy || !data || !verificationSupported} value={model} onChange={e=>{if(lifetime.current())setDraft({owner:lifetime.owner,model:e.target.value})}}><option value="">{data?.catalog.find(item=>item.id===data.effective)?.display_name||data?.effective||'型号未读取'}</option><option value="main">{data?.main.model||'型号未读取'}</option>{(data?.catalog || []).map(item=><option key={item.id} value={item.id}>{item.id}</option>)}</select><small>仅本次调用；未保存的连接与策略草稿不参与。</small></div></div>
    <div className="inline-actions"><button type="button" className="btn primary" disabled={ui.busy || !data || !verificationSupported} onClick={()=>void verify()}>验证本次模型</button>{ui.busy && <button type="button" className="btn" onClick={()=>pending.current?.cancel()}>取消验证</button>}<button type="button" className="btn" disabled={ui.busy} onClick={()=>void refresh()}>核对实际回执</button></div>
    <p className="feedback" role="status">{ui.notice || (ui.busy ? '验证中…' : '尚未发起验证。')}</p>
    {ui.result && <div><p>验证状态：{ui.result.status}{ui.result.error ? ` · ${modelErrorMessage(ui.result.error)}` : ''}</p><ModelRoutingReceipt routing={ui.result.model_routing} elapsedMs={ui.result.elapsed_ms}/></div>}
    </section><section className="card model-api-panel" aria-label="实际采用情况"><div className="section-head"><h2>实际采用情况</h2><span className="subtle">服务端记录 · 最近20条</span></div>
    <ConversationRunBudgetReceipt request={request} active={active} />
    <details className="advanced"><summary>模型调用回执 · 最近20条</summary>
    {items.length ? items.map(item=><details className="advanced" key={item.id}><summary>{item.consumer} · {item.status} · {fmt(item.created_at)}</summary><ModelRoutingReceipt routing={item.model_routing} elapsedMs={item.elapsed_ms}/></details>) : <p className="panel-hint">暂无可读实际回执；不从配置声明推算运行成功。</p>}
    </details>
    <p className="panel-hint">已声明消费方：{data?.consumers?.map(c=>c.label).join('、') || '尚未读取或无声明'}。声明列表不代表实际调用记录。</p>
  </section></>
}


