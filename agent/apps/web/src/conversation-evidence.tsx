import { CopyablePre } from './copyable-pre'
import { StateDot } from './state-dot'

const hasItems = (value: unknown): value is unknown[] => Array.isArray(value) && value.length > 0

export function hasConfirmedModelRouting(routing?: { runtime_confirmed?: boolean } | null) {
  return routing?.runtime_confirmed === true
}

type PublicFailure = { code?: string; message?: string; action?: string }
const knownFailureCodes = new Set([
  'execution_error', 'conversation_preparation_failed', 'conversation_worker_failed',
  'unsupported_request_limit', 'news_scope_required', 'resource_unavailable',
  'model_configuration', 'model_authorization', 'conversation_capacity', 'model_queue_timeout',
  'model_capacity', 'provider_rate_limit', 'busy', 'execution_mode_not_applicable',
  'native_result_too_large', 'native_event_callback_failed', 'native_workspace_changed',
  'final_delivery_invalid', 'model_protocol', 'timeout', 'record_storage',
  'model_unavailable', 'budget_exhausted', 'no_result', 'permission_changed', 'model_request_limit_exhausted',
])
const unknownFailureAction = '本轮记录已保留，请反馈这条会话以便定位；原因未明前不建议重复发送同题。'

// Only remove exact trailing copies of the public failure, never business text in the body.
export function retainedConversationText(answer: string, failure?: PublicFailure | null) {
  if(!failure?.code || !knownFailureCodes.has(failure.code))return answer
  let text=answer.trimEnd()
  const tails=[failure.action?.trim(),failure.message?.trim()].filter((value):value is string=>!!value)
  for(const tail of tails){if(text===tail)text='';else if(text.endsWith('\n'+tail))text=text.slice(0,-tail.length).trimEnd()}
  return text
}

export function ConversationFailureNotice({ failure }: { failure?: PublicFailure | null }) {
  const known = !!failure?.code && knownFailureCodes.has(failure.code)
  const message = failure?.code === 'model_request_limit_exhausted'
    ? '已达到本次模型请求上限，后续请求未发送。'
    : known && failure?.message?.trim() ? failure.message : '本轮执行异常，具体原因尚未确认。'
  const action = known && failure?.action?.trim() && !failure.action.startsWith('可重新发送')
    ? failure.action : unknownFailureAction
  const title = failure?.code === 'timeout' || failure?.code === 'model_queue_timeout' ? '服务响应超时'
    : failure?.code === 'budget_exhausted' || failure?.code === 'model_request_limit_exhausted' ? '本轮提前结束'
    : known ? '执行受阻' : '执行异常'
  return <div className="conversation-failure" role="status">
    <div className="conversation-failure-title"><StateDot state="error" size={12} /><strong>{title}</strong></div>
    <p>{message}</p>
    <p className="muted">{action}</p>
  </div>
}

const record = (value: unknown): value is Record<string, any> => value !== null && typeof value === 'object' && !Array.isArray(value)
const isSettings = (value: unknown) => record(value) && record(value.applied) && ('mode' in value || value.label === '本轮实际处理设置')
const isMemoryContext = (value: Record<string, any>) => ['personal_preferences','project_core'].includes(value.source) || isSettings(value)

/** Final consumer output outranks the earlier preparation step, including an explicit empty context. */
export function resolveConversationContext(full?: string, output?: Record<string, any>) {
  let items: Record<string, any>[] | null = null
  if (Array.isArray(output?.context)) items = output.context.filter(record)
  else if (full) { try { const parsed = JSON.parse(full); if (Array.isArray(parsed)) items = parsed.filter(record) } catch { /* Keep legacy text readable. */ } }
  let settings = record(output?.settings) ? output.settings : items?.slice().reverse().find(isSettings)
  if (!record(output?.settings) && items) {
    const preferences=items.slice().reverse().find(item=>item.source==='personal_preferences')
    const project=items.slice().reverse().find(item=>item.source==='project_core')
    if(settings&&(record(preferences?.versions)||project))settings={...settings,...(record(preferences?.versions)?{applied:preferences.versions}:{}),...(project?{project_core:project}:{})}
  }
  return {items, settings}
}

type AdoptionRow = {key:string; label:string; description:string; version:string}

function methodAdoptionRows(settings: Record<string, any> | undefined, preferences?: Record<string, any>): AdoptionRow[] {
  const selection = settings?.method_selection
  if (!record(selection)) {
    const available = settings?.method_recall?.available
    if (available === false) return [{key:'method-inactive', label:'方法', description:'当时没有已启用的方法', version:''}]
    if (available === true && preferences?.included === false && preferences.reason === 'current_request_scope') {
      return [{key:'method-scope', label:'方法', description:'本轮限制了背景读取，未检索方法', version:''}]
    }
    return []
  }
  const rows: AdoptionRow[] = []
  const sends = selection.provider_projections
  const sent = Number.isSafeInteger(sends) && sends > 0 ? '已采用'
    : sends === 0 ? '已选中，本轮未送入模型' : '已选中，送入状态未记录'
  if (Array.isArray(selection.sources)) {
    for (const source of selection.sources) {
      if (!record(source) || typeof source.title !== 'string' || !source.title.trim()) continue
      // Method versions are positive integers. Referenced project documents use their original version strings.
      const method = Number.isSafeInteger(source.version) && source.version > 0
      if (!method && !(typeof source.version === 'string' && source.version.trim())) continue
      rows.push({key:'source-'+rows.length, label:method ? '方法' : '方法引用资料',
        description:source.title+' · '+sent, version:String(source.version)})
    }
  }
  const omissions = new Map([
    ['file_budget','文件数已达上限'], ['input_budget','记忆输入额度不足'],
    ['unavailable_reference','引用资料不可用'], ['ambiguous','需要指明要使用的方法'],
  ])
  if (Array.isArray(selection.omitted)) {
    for (const item of selection.omitted) {
      if (!record(item) || typeof item.title !== 'string' || !item.title.trim()) continue
      const reason = omissions.get(item.reason) || '原因未记录'
      rows.push({key:'omitted-'+rows.length, label:'未采用', description:item.title+' · '+reason, version:''})
    }
  }
  if (!selection.reason && Array.isArray(selection.sources) && !selection.sources.length
      && Array.isArray(selection.omitted) && !selection.omitted.length) {
    rows.push({key:'method-no-match',label:'方法',description:'本轮没有匹配到已启用的方法',version:''})
  }
  if (selection.reason === 'request_too_long' || selection.reason === 'unavailable') {
    rows.push({key:'method-read',label:'方法',description:selection.reason === 'unavailable'
      ? '方法暂不可读取' : '本轮请求过长，未检索方法',version:''})
  }
  return rows
}

export function memoryAdoptionRows(settings?: Record<string, any>, context: Record<string, any>[] = []) {
  const preferences = context.slice().reverse().find(item => item.source === 'personal_preferences')
  const project = record(settings?.project_core) ? settings.project_core : context.slice().reverse().find(item => item.source === 'project_core')
  const applied = record(settings?.applied) ? settings.applied : record(preferences?.versions) ? preferences.versions : null
  const methods = methodAdoptionRows(settings, preferences)
  if (!applied && !project) return methods
  const count = (value: unknown) => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? String(value) : '未返回'
  const reasons: Record<string, string> = {partial:'容量限制',budget:'容量限制',turn_budget:'本轮记忆额度不足',memory_off:'读取不可用',memory_unavailable:'记忆服务不可用',project_not_found:'项目不存在或无权访问',version_conflict:'版本已变化',permission_changed:'权限已变化',cancelled:'已取消'}
  return [['custom_instructions','全局指令'],['writing_style','对话风格'],['project_core','项目记忆']].map(([key,label]) => {
    const value = key === 'project_core' ? project?.applied : applied?.[key]
    if (key === 'project_core' && project?.ok === true && project.project_id === null) return {key,label,description:'本轮未选择项目',version:''}
    if (!record(value) || !Object.keys(value).length) return {key,label,description:'采用范围未返回',version:''}
    const state = value.included === true ? value.truncated === true ? '已采用部分 · 已截断' : '已采用' : value.included === false ? value.total_characters === 0 ? '正文为空，未采用' : `未采用${reasons[value.reason] ? ' · '+reasons[value.reason] : value.reason ? ' · 原因未确认' : ''}` : '采用状态未返回'
    const partialReason = value.included === true && value.truncated === true && reasons[value.reason] ? ` · ${reasons[value.reason]}` : ''
    return {key,label,description:`${state}${partialReason} · ${count(value.characters)} / ${count(value.total_characters)} 字`,version:typeof value.version === 'string' ? value.version : ''}
  }).concat(methods)
}

/** Metadata only: shared by the process step and the final receipt, without exposing private text. */
export function ConversationContextDetails({items,settings,toolLabels={}}: {items:Record<string,any>[];settings?:Record<string,any>;toolLabels?:Record<string,string>}) {
  const rows=memoryAdoptionRows(settings,items)
  const metadata=record(settings) ? settings : items.slice().reverse().find(isSettings)
  const sourceLabels:Record<string,string>={trial:'本次试用草稿',round_override:'本轮选择',personal_default:'个人默认'}
  return <dl className="traj-context">
    {metadata&&<div><dt>本轮处理设置</dt><dd>{metadata.missing_information==='partial'?'材料不足先做确定部分':metadata.missing_information==='ask'?'材料不足先问关键问题':'材料策略未返回'} · {sourceLabels[metadata.source]||'来源未返回'}</dd></div>}
    {rows.map(row=><div key={row.key}><dt>{row.label}</dt><dd>{row.description}{row.version&&<> · 版本 <span style={{overflowWrap:'anywhere'}}>{row.version}</span></>}</dd></div>)}
    {items.filter(item=>!isMemoryContext(item)).map((item,i)=><div key={`context-${i}`}>
      <dt>{typeof item.label==='string'?item.label:typeof item.source==='string'?item.source:'上下文'}</dt>
      <dd>{item.source==='tools'?`${item.count??item.tools?.length??0} 项可用（不代表已调用）`:item.included===true?`已提供 · ${typeof item.characters==='number'?item.characters:'未返回'} 字${item.truncated?' · 已按长度截取':''}`:item.included===false?'本轮未注入':'采用状态未返回'}
        {Array.isArray(item.tools)&&<span className="traj-context-tools">{item.tools.filter((name:unknown)=>typeof name==='string').map((name:string)=>toolLabels[name]||name).join('、')}</span>}
        {typeof item.preview==='string'&&item.preview&&<details><summary>查看实际参考片段</summary><CopyablePre className="traj-full">{item.preview}{item.preview_truncated?'\n…（展示前1000字）':''}</CopyablePre></details>}
      </dd>
    </div>)}
  </dl>
}

export function ConversationReceipt({ output }: { output: Record<string, any> }) {
  const context=resolveConversationContext(undefined,output)
  const memoryRows=memoryAdoptionRows(context.settings,context.items||[])
  if (!output.receipt && !memoryRows.length) return null
  const receipt = output.receipt || {}
  const hasRecordedContent = memoryRows.length > 0 || (output.context || []).some((x: any) => x.included)
    || hasItems(output.read_sources) || hasItems(output.web_sources)
    || hasItems(receipt.deliverables) || hasItems(receipt.evidence) || hasItems(receipt.gaps)
    || hasItems(output.applied_input)
  if (!hasRecordedContent) return null
  return <details className="summary-fold conversation-receipt">
    <summary className="summary-toggle">本轮参考与交付核对</summary>
    <div className="summary-body">
      <p>以下是实际执行记录，工具成功不代表业务结论已经核验。</p>
      <ConversationContextDetails items={(context.items||[]).filter(item=>item.included===true||isMemoryContext(item))} settings={context.settings}/>
      {(output.read_sources || []).map((r: any) => <p key={r.file_id}>{r.name}：{typeof r.total_pages === 'number' ? `已覆盖 ${r.covered_pages ?? 0}/${r.total_pages} 页文字` : `已读 ${r.covered_characters ?? 0}/${r.total_characters ?? 0} 字`} · {r.complete ? '可抽取文本已覆盖' : '仍有未读内容'}</p>)}
      {(output.web_sources || []).map((s: any, i: number) => (
        <p key={s.source_id || i} className="web-source">
          <a href={s.url} target="_blank" rel="noopener noreferrer">{s.title || s.url}</a>
          <span className="muted">{s.provider === 'browserskill' ? ' · 腾讯（BrowserSkill）' : s.provider === 'tavily' ? ' · 联网搜索（Tavily）' : ''} · {s.kind === 'extracted_text' ? '已提取网页内容' : '搜索摘要'}{s.published_at ? ` · ${s.published_at}` : ''}</span>
          {s.snippet ? <span className="muted"> · {s.snippet.slice(0, 80)}{s.snippet.length > 80 ? '…' : ''}</span> : null}
        </p>
      ))}
      <p>文件成果：{receipt.deliverables?.join('、') || '未生成文件'}</p>
      <p>成功调用：{receipt.evidence?.join('、') || '无工具调用'}</p>
      <p>范围与缺口：{receipt.gaps?.join('；') || '执行记录中未发现缺口；业务准确性仍需结合依据判断。'}</p>
      {output.applied_input?.length > 0 && <p>本轮已应用的补充：{output.applied_input.join('；')}</p>}
    </div>
  </details>
}


type ConversationUsageValue = {
  total_tokens: number | null; known_tokens?: number | null; calls: number; reported_calls: number
  unknown_calls?: number; completeness?: string; includes_plugin_models?: boolean
}

export function ConversationUsage({ usage }: { usage?: ConversationUsageValue }) {
  const valid = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0
  const totalKnown = valid(usage?.total_tokens)
  const subtotal = usage?.known_tokens
  const subtotalKnown = !totalKnown && valid(subtotal) && valid(usage?.reported_calls) && usage!.reported_calls >= 1
  const count = totalKnown ? usage!.total_tokens! : subtotalKnown ? subtotal! : null
  const compact = (value: number) => value.toFixed(1).replace(/\.0$/, '')
  const formatted = count === null ? '' : count >= 1e6 ? `${compact(count / 1e6)}M` : count >= 1e3 ? `${compact(count / 1e3)}K` : String(count)
  const unknownCalls = valid(usage?.unknown_calls) ? usage!.unknown_calls! : Math.max(0, (usage?.calls ?? 0) - (usage?.reported_calls ?? 0))
  const partial = subtotalKnown || (totalKnown && unknownCalls > 0)
  const coverage = usage?.includes_plugin_models === true
    ? '包含已记录的工具内部模型用量；未回传的用量仍未知。'
    : '不含工具内部未回传的模型用量。'
  const title = count !== null
    ? `${subtotalKnown ? '总用量未知；已知小计' : '本轮会话模型调用已记录'} ${count.toLocaleString('zh-CN')} token（${usage!.reported_calls}/${usage!.calls} 次调用返回用量）。${coverage}`
    : '模型未返回用量，或历史记录未保存；不按字数估算。'
  return <div className="muted conversation-usage" title={title}>
    本轮用量 {count !== null ? `${subtotalKnown ? '已知 ' : ''}${formatted} tok${partial ? '（部分）' : ''}${unknownCalls > 0 ? ` · 另 ${unknownCalls} 次未返回` : ''}` : '未返回'}
  </div>
}
