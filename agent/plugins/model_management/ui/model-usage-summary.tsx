import {useModelCopy} from './model-copy'
import {PageActions} from './page-actions'
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { withTimeout, centralTenantEndpoint, saveAndReadCentralConfig, useModelRequestScope, type ConfigEditState } from './conversation-runtime-config'
import { AssetModal, ErrorBanner, SegmentedControl, SegmentButton } from '@dsh/ui-dom/react'
import { createPagination } from '@dsh/ui-dom/pagination'

type Request = (url: string, init?: RequestInit) => Promise<unknown>
const number = (value: number) => value.toLocaleString('zh-CN')

type Target = {tenant:string;connection_id:string;provider:string;model:string}
type Rates = {input:string;output:string;cache_read:string;cache_write:string}
type Price = {id:number;target:Target;rates:Rates;currency:'CNY'|'USD';cache_mode:'flat'|'split';effective_at:string}
type Prices = {revision:number;tenant:string;items:Price[];candidates:{target:Target;label:string;source:string}[]}
type UsageTotals={count:number;ok:number;failed:number;cancelled:number;input_tokens:number|null;output_tokens:number|null;total_tokens:number|null;cache_read_tokens:number|null;cache_write_tokens:number|null;usage_unknown:number;cache_unknown:number;avg_duration_ms:number|null}
type CurrencyTotal={currency:string;amount:string;calls:number}
type CostGroup=UsageTotals&{
  group_key:string;tenant:string|null;account:string|null;display_name?:string|null;tenant_name?:string|null;
  model:string|null;provider:string|null;known:number;unknown:number;by_currency:CurrencyTotal[];
  runtime_confirmed_count:number;runtime_unconfirmed_count:number;
}
type CostAttempt={
  id:string;model:string|null;created_at:string;status:string;execution_status?:string;source?:string;
  provider?:string|null;connection_id?:string|null;runtime_confirmed?:boolean;
  buckets?:{cache_read?:number;cache_write?:number}|null;amount:string|null;currency:string|null;usage?:Record<string,number>|null;
}
type CostPage<T>={total:number;page:number;page_size:number;items:T[]}
type GroupedCosts={totals:UsageTotals;total:number;known:number;unknown:number;by_currency:CurrencyTotal[];
  coverage:{from:string|null;to:string|null;note:string};groups:CostPage<CostGroup>}
const costStatus:Record<string,string>={known:'已核算',historical_unpriced:'历史信息不足',started_at_unknown:'缺少调用开始时间',connection_unknown:'缺少连接信息',price_unavailable:'调用时未设置费率',usage_incomplete:'用量未完整返回',cache_breakdown_unknown:'缓存明细未返回',usage_conflict:'用量回执冲突',usage_invalid:'用量回执异常'}
const amountLabel=(value:string)=>{const n=Number(value);return n>0&&n<0.000001?'< 0.000001':n.toLocaleString('zh-CN',{maximumFractionDigits:6})}
const connectionLabel=(value:string)=>value==='product'?'底座连接':value==='legacy-tenant'?'原租户连接':value.replace(/^central:/,'')
const dateLabelUtc=(value:string|null)=>value?new Date(value).toLocaleString('zh-CN',{hourCycle:'h23',timeZone:'UTC'}):'—'
const targetId=(target:Target)=>JSON.stringify([target.tenant,target.connection_id,target.provider,target.model])
const priceEndpoint=()=>centralTenantEndpoint('/api/v1/settings/model/prices')
const validPrices=(value:Prices)=>!!value&&Number.isInteger(value.revision)&&Array.isArray(value.items)&&Array.isArray(value.candidates)
const rateFields=[['input','普通输入'],['output','输出'],['cache_read','缓存读取'],['cache_write','缓存写入']] as const

const SOURCE_LABELS: Record<string,string> = {
  chat:'主对话', plugin:'插件（含识别）', ocr:'文字识别', asr:'语音识别', other:'其他',
}
const EXECUTION_LABELS: Record<string,string> = {ok:'成功', failed:'失败', cancelled:'取消', timeout:'超时'}
const emptyFilters = {tenant:'', account:'', model:'', provider:'', connection_id:'', source:'', execution_status:'', date_from:'', date_to:''}
type Filters = typeof emptyFilters
type Period = '7'|'30'|'custom'
type Pagination = Pick<CostPage<unknown>,'total'|'page'|'page_size'>

function periodDates(period: Exclude<Period,'custom'>): Pick<Filters,'date_from'|'date_to'> {
  const today = new Date()
  const date_to = today.toISOString().slice(0,10)
  today.setUTCDate(today.getUTCDate() - Number(period) + 1)
  return {date_from:today.toISOString().slice(0,10), date_to}
}

function costsUrl(filters: Filters, page: number, groupKey?: string) {
  const params = new URLSearchParams({
    view:groupKey ? 'account_model_attempts' : 'account_model', page:String(page), page_size:'25',
  })
  if (groupKey) params.set('group_key',groupKey)
  for (const key of ['tenant','account','model','provider','connection_id','source','execution_status'] as const) {
    const value = filters[key].trim()
    if (value) params.set(key,value)
  }
  if (filters.date_from) params.set('date_from',filters.date_from+'T00:00:00.000000Z')
  if (filters.date_to) {
    const until = new Date(filters.date_to+'T00:00:00Z')
    until.setUTCDate(until.getUTCDate()+1)
    params.set('date_to',until.toISOString())
  }
  return '/api/v1/settings/model/costs?'+params
}

const isCostPage = <T,>(page: CostPage<T>|undefined): page is CostPage<T> =>
  !!page && Number.isInteger(page.total) && Number.isInteger(page.page) && Number.isInteger(page.page_size) && Array.isArray(page.items)
const count = (value: number|null|undefined) => typeof value === 'number' ? number(value) : '未知'
const userLabel = (group: CostGroup) => group.display_name || group.account || '未记录用户'
const tenantLabel = (group: CostGroup) => group.tenant_name || group.tenant || '未记录单位'
const modelLabel = (group: CostGroup) => group.model || '未记录型号'
const periodLabel = (filters: Filters) => [filters.date_from || '不限起日', filters.date_to || '不限止日'].join(' 至 ')+'（UTC）'

function FilterSuggestions({id,groups,field,label}:{id:string;groups:CostGroup[];field:'account'|'model'|'tenant';label:(group:CostGroup)=>string}) {
  const suggestions = new Map<string,Set<string>>()
  for (const group of groups) {
    const value = group[field]
    if (!value) continue
    const labels = suggestions.get(value) || new Set<string>()
    labels.add(label(group))
    suggestions.set(value,labels)
  }
  return <datalist id={id}>{[...suggestions].map(([value,labels])=><option key={value} value={value} label={[...labels].filter(Boolean).join(' / ')}/>)}</datalist>
}

function CostPagination({result,onPage,busy,position}:{
  result:Pagination;onPage:(page:number)=>Promise<void>;busy:boolean;position:'top'|'bottom'
}) {
  const host = useRef<HTMLDivElement>(null)
  const action = useRef(onPage)
  action.current = onPage
  useEffect(()=>{
    if (!host.current) return
    const node = createPagination({total:result.total,page:result.page,pageSize:result.page_size,position,onPage:page=>action.current(page)})
    host.current.replaceChildren(node)
    return ()=>node.remove()
  },[result.total,result.page,result.page_size,position])
  return <fieldset className="cost-pager" disabled={busy}><div ref={host}/></fieldset>
}

function CostAmounts({currency}: {currency:CurrencyTotal[]}) {
 const copy = useModelCopy()
  return currency.length > 0
    ? <span className="cost-money">{currency.map(item=><span key={item.currency} title={item.amount}>{item.currency} {amountLabel(item.amount)}</span>)}</span>
    : <>{copy("未知")}</>
}

function UsageMetrics({costs}: {costs:GroupedCosts}) {
 const copy = useModelCopy()
  const totals = costs.totals
  return <div className="cost-metrics">
    <div>
      <span>{copy("已知估算费用")}</span><strong><CostAmounts currency={costs.by_currency}/></strong>
      <small>{copy("已核算 ")}{number(costs.known)}{copy(" 次 · 费用未核算 ")}{number(costs.unknown)}{copy(" 次")}</small>
    </div>
    <div>
      <span>{copy("模型调用")}</span><strong>{number(costs.total)}{copy(" 次")}</strong>
      <small>{copy("成功 ")}{number(totals.ok)}{copy(" · 失败 ")}{number(totals.failed)}{copy(" · 取消 ")}{number(totals.cancelled)}</small>
      <small>{copy("成功率 ")}{totals.count > 0 ? (100*totals.ok/totals.count).toFixed(1)+'%' : copy("未知")}{copy(" · 平均 ")}{totals.avg_duration_ms !== null ? (totals.avg_duration_ms/1000).toFixed(2)+copy(" 秒") : copy("未记录")}</small>
    </div>
    <div>
      <span>{copy("已知 Token")}</span><strong>{count(totals.total_tokens)}</strong>
      <small>{copy("输入 ")}{count(totals.input_tokens)}{copy(" / 输出 ")}{count(totals.output_tokens)}</small>
      <small>{copy("缓存读取 ")}{count(totals.cache_read_tokens)}{copy(" / 写入 ")}{count(totals.cache_write_tokens)}</small>
      <small>{copy("用量未全 ")}{number(totals.usage_unknown)}{copy(" 次 · 缓存未全 ")}{number(totals.cache_unknown)}{copy(" 次")}</small>
    </div>
  </div>
}

function UsageGroups({groups,busy,onDetail}: {groups:CostGroup[];busy:boolean;onDetail:(group:CostGroup)=>void}) {
 const copy = useModelCopy()
  if (!groups.length) return <p className="cost-empty">{copy("所选范围内没有调用。")}</p>
  return <table className="cost-table cost-group-table" role="table" aria-label={copy("按用户与型号统计")}>
    <thead role="rowgroup"><tr role="row">{[copy("用户 / 单位"),copy("型号"),copy("调用次数"),copy("已知 Token"),copy("已知估算费用"),copy("明细")].map(label=><th key={label} scope="col" role="columnheader">{copy(label)}</th>)}</tr></thead>
    <tbody role="rowgroup">{groups.map(group=><tr key={group.group_key} role="row">
      <td role="cell" title={[group.account,group.tenant].filter(Boolean).join(' · ')}>
        <b>{userLabel(group)}</b><small>{tenantLabel(group)}</small>
      </td>
      <td role="cell">
        <b>{modelLabel(group)}</b>
        <small>{group.provider || copy("未记录供应商")}</small>
        {group.runtime_unconfirmed_count > 0 && <small>{number(group.runtime_unconfirmed_count)}{copy(" 次实际采用未确认")}</small>}
      </td>
      <td role="cell" data-label={copy("调用次数")}>
        {number(group.count)}{copy(" 次")}<small>{copy("成功 ")}{number(group.ok)}{copy(" / 失败 ")}{number(group.failed)}{copy(" / 取消 ")}{number(group.cancelled)}</small>
      </td>
      <td role="cell" data-label={copy("已知 Token")}>
        {count(group.total_tokens)}
        <small>{copy("输入 ")}{count(group.input_tokens)}{copy(" / 输出 ")}{count(group.output_tokens)}</small>
        <small>{copy("缓存读 ")}{count(group.cache_read_tokens)}{copy(" / 写 ")}{count(group.cache_write_tokens)}</small>
        {group.usage_unknown > 0 && <small>{copy("用量未全 ")}{number(group.usage_unknown)}{copy(" 次")}</small>}
      </td>
      <td role="cell" data-label={copy("已知估算费用")}>
        <CostAmounts currency={group.by_currency}/>
        {group.unknown > 0 && <small>{number(group.unknown)}{copy(" 次费用未核算")}</small>}
      </td>
      <td role="cell" className="cost-group-action">
        <button type="button" className="btn sm" disabled={busy}
          aria-label={copy("查看 ")+userLabel(group)+' '+tenantLabel(group)+' '+modelLabel(group)+copy(" 用量明细")}
          onClick={()=>onDetail(group)}>{copy("查看明细")}</button>
      </td>
    </tr>)}</tbody>
  </table>
}

function UsageAttemptDialog({request,group,filters,onClose}: {
  request:Request;group:CostGroup;filters:Filters;onClose:()=>void
}) {
 const copy = useModelCopy()
  const lifetime = useModelRequestScope(request)
  const [state,setState] = useState<{value?:CostPage<CostAttempt>; loading:boolean; error?:string; page:number}>({loading:true,page:1})
  const load = async (page:number) => {
    const task = lifetime.begin()
    setState(previous=>({...previous,page,loading:true,error:undefined}))
    try {
      const result = await withTimeout(task.request(costsUrl(filters,page,group.group_key))) as CostPage<CostAttempt>
      if (!isCostPage(result)) throw new Error('invalid_attempts_receipt')
      if (task.current()) setState({value:result,page,loading:false})
    } catch {
      if (task.current()) setState(previous=>({...previous,loading:false,error:copy("调用明细读取失败，请重试。")}))
    }
  }
  useEffect(()=>{void load(1)},[lifetime.scope])
  const {value,loading,error,page} = state
  return <AssetModal title={copy("调用明细")} onClose={onClose}>
    <div className="cost-attempts">
      <p className="cost-dialog-context">
        <b>{userLabel(group)} · {tenantLabel(group)} · {modelLabel(group)}</b>
        <small>{group.provider || copy("未记录供应商")} · {periodLabel(filters)} · {number(group.count)}{copy(" 次调用")}</small>
      </p>
      {error && <ErrorBanner>{error} <button type="button" className="btn sm" onClick={()=>void load(page)}>{copy("重试")}</button></ErrorBanner>}
      {loading && <p className="muted" role="status">{copy("正在读取调用明细…")}</p>}
      {value && <>
        <CostPagination result={value} position="top" busy={loading} onPage={load}/>
        {value.items.length > 0 ? <div className="cost-table-wrap" tabIndex={0} role="region" aria-label={copy("调用明细表")}>
          <table className="cost-table"><thead><tr>{[copy("时间 / 型号"),copy("调用类型 / 状态"),copy("供应商用量"),copy("估算费用")].map(label=><th key={label} scope="col">{copy(label)}</th>)}</tr></thead>
          <tbody>{value.items.map(item=><tr key={item.id}>
            <td><b>{dateLabelUtc(item.created_at)}</b><small>{item.model || copy("未记录型号")}</small><small>{item.provider || copy("未记录供应商")} · {item.connection_id ? connectionLabel(item.connection_id) : copy("未记录连接")}</small></td>
            <td>{SOURCE_LABELS[item.source || ''] || copy("来源未记录")}<small>{EXECUTION_LABELS[item.execution_status || ''] || copy("执行状态未记录")}</small>
              {item.runtime_confirmed !== true && <small>{copy("实际采用未确认")}</small>}</td>
            <td>{copy("输入 ")}{count(item.usage?.prompt_tokens ?? item.usage?.input_tokens)}<small>{copy("输出 ")}{count(item.usage?.completion_tokens ?? item.usage?.output_tokens)}</small>
              <small>{copy("缓存读 ")}{count(item.buckets?.cache_read ?? item.usage?.prompt_cache_hit_tokens ?? item.usage?.cached_tokens)}{copy(" / 写 ")}{count(item.buckets?.cache_write ?? item.usage?.cache_creation_input_tokens)}</small></td>
            <td>{item.status === 'known' && item.amount !== null && item.currency
              ? <span title={item.amount}>{item.currency} {amountLabel(item.amount)}</span>
              : <span className="cost-unknown">{costStatus[item.status] || copy("信息不足")}</span>}</td>
          </tr>)}</tbody></table>
        </div> : <p className="cost-empty">{copy("暂无调用记录。")}</p>}
        <CostPagination result={value} position="bottom" busy={loading} onPage={load}/>
      </>}
    </div>
  </AssetModal>
}

function UsagePriceDialog({request,onEditState,onClose}: {request:Request;onEditState?:(state:ConfigEditState)=>void;onClose:()=>void}) {
 const copy = useModelCopy()
  const [edit,setEdit] = useState<ConfigEditState>({dirty:false,busy:false})
  const [closeWarning,setCloseWarning] = useState(false)
  const report = useCallback((value:ConfigEditState)=>{
    setEdit(value)
    onEditState?.(value)
  },[onEditState])
  return <AssetModal title={copy("费率设置")} onClose={()=>{
    if (edit.dirty) setCloseWarning(true)
    else onClose()
  }}>
    <div className="cost-rate-dialog">
      {closeWarning && edit.dirty && <ErrorBanner>{edit.busy ? copy("费率正在保存，请等待保存完成。") : copy("请保存或放弃费率草稿后再关闭。")}</ErrorBanner>}
      <ModelPriceEditor request={request} onEditState={report}/>
    </div>
  </AssetModal>
}

export function ModelUsageSummary({request,onEditState,active=true,actionTarget}:{
  request:Request;active?:boolean;actionTarget?:HTMLElement|null;onEditState?:(state:ConfigEditState)=>void
}) {
 const copy = useModelCopy()
  const lifetime = useModelRequestScope(request)
  const filterHost = useRef<HTMLFormElement>(null)
  const filtersId = useId()
  const [draftState,setDraft] = useState<{scope:object;period:Period;value:Filters}|null>(null)
  const [state,setState] = useState<{scope:object;value?:GroupedCosts;loading:boolean;error?:string;applied:Filters}|null>(null)
  const [dialog,setDialog] = useState<{scope:object;group?:CostGroup;applied?:Filters}|null>(null)
  const initialFilters = {...emptyFilters,...periodDates('7')}
  const owned = state?.scope === lifetime.scope && lifetime.current() ? state : null
  const {period,value:draft} = draftState?.scope === lifetime.scope ? draftState : {period:'7' as const,value:initialFilters}
  const selected = dialog?.scope === lifetime.scope && lifetime.current() ? dialog : null
  const update = (key:keyof Filters,value:string) => setDraft({scope:lifetime.scope,period,value:{...draft,[key]:value}})
  const changePeriod = (next:Period) => setDraft({
    scope:lifetime.scope,period:next,value:next === 'custom' ? draft : {...draft,...periodDates(next)},
  })

  const load = async (filters:Filters,page=1) => {
    if (!lifetime.current()) return
    const task = lifetime.begin()
    if (filters.date_from && filters.date_to && filters.date_to < filters.date_from) {
      setState({scope:lifetime.scope,loading:false,value:owned?.value,applied:owned?.applied || filters,error:copy("结束日期不能早于开始日期。")})
      return
    }
    const previous = {scope:lifetime.scope,value:owned?.value,applied:owned?.applied || filters}
    setState({...previous,loading:true})
    try {
      const result = await withTimeout(task.request(costsUrl(filters,page))) as GroupedCosts
      if (!task.current()) return
      if (!result?.totals || !Number.isInteger(result.total) || !Number.isInteger(result.known) || !Number.isInteger(result.unknown) ||
          !Array.isArray(result.by_currency) || !result.coverage || !isCostPage(result.groups)) {
        setState({...previous,loading:false,error:copy("当前运行版本未返回按用户和型号的费用统计。")})
        return
      }
      setState({scope:lifetime.scope,loading:false,value:result,applied:filters})
      if (owned?.value && owned.value.groups.page !== page) {
        requestAnimationFrame(()=>{if (task.current()) filterHost.current?.scrollIntoView({block:'start'})})
      }
    } catch {
      if (task.current()) setState({...previous,loading:false,error:copy("费用读取失败，请重试。")})
    }
  }
  useEffect(()=>{void load(initialFilters)},[lifetime.scope])
  useEffect(()=>{
    if (!active) setDialog(previous=>previous?.group ? null : previous)
  },[active])
  const costs = owned?.value
  const groups = costs?.groups.items || []
  const busy = !owned || owned.loading
  return <div className="model-cost-management">
    <section className="card model-cost-panel" aria-label={copy("用量与费用")}>
      <header className="cost-heading"><div><h2>{copy("用量与费用")}</h2><p>{copy("按调用当时的费率估算。金额按币种列示，供内部核算。")}</p></div>
        <PageActions target={actionTarget} active={active}>
          <button type="button" className="btn" disabled={busy} onClick={()=>void load(owned?.applied || initialFilters)}>{copy("刷新")}</button>
          <button type="button" className="btn" onClick={()=>setDialog({scope:lifetime.scope})}>{copy("费率设置")}</button>
        </PageActions>
      </header>
      <form className="cost-filters" ref={filterHost} onSubmit={event=>{
        event.preventDefault()
        setDialog(previous=>previous?.group ? null : previous)
        void load(draft)
      }}>
        <div className="cost-filter-grid">
          <label>{copy("时间范围")}<select className="cfg-select" aria-label={copy("时间范围")} value={period} onChange={event=>changePeriod(event.target.value as Period)}>
            <option value="7">{copy("最近 7 天")}</option><option value="30">{copy("最近 30 天")}</option><option value="custom">{copy("自定义")}</option>
          </select></label>
          <label>{copy("用户")}<input className="cfg-input" name="account" placeholder={copy("筛选用户")} title={copy("选择建议或输入账号 ID")} list={filtersId+'-accounts'} value={draft.account} onChange={event=>update('account',event.target.value)}/></label>
          <FilterSuggestions id={filtersId+'-accounts'} groups={groups} field="account" label={group=>userLabel(group)+' · '+tenantLabel(group)}/>
          <label>{copy("型号")}<input className="cfg-input" name="model" placeholder={copy("筛选型号")} title={copy("选择建议或输入准确型号")} list={filtersId+'-models'} value={draft.model} onChange={event=>update('model',event.target.value)}/></label>
          <FilterSuggestions id={filtersId+'-models'} groups={groups} field="model" label={group=>group.provider || ''}/>
          <label>{copy("调用类型")}<select className="cfg-select" aria-label={copy("调用类型")} name="source" value={draft.source} onChange={event=>update('source',event.target.value)}>
            <option value="">{copy("全部类型")}</option>{Object.entries(SOURCE_LABELS).map(([key,label])=><option key={key} value={key}>{copy(label)}</option>)}
          </select></label>
        </div>
        {period === 'custom' && <div className="cost-filter-grid cost-date-filters">
          <label>{copy("开始日期（UTC）")}<input className="cfg-input" type="date" name="date_from" value={draft.date_from} onChange={event=>update('date_from',event.target.value)}/></label>
          <label>{copy("结束日期（UTC，含当天）")}<input className="cfg-input" type="date" name="date_to" value={draft.date_to} onChange={event=>update('date_to',event.target.value)}/></label>
        </div>}
        <details className="cost-advanced"><summary>{copy("更多筛选")}</summary>
          <div className="cost-filter-grid">
            <label>{copy("单位")}<input className="cfg-input" name="tenant" placeholder={copy("选择单位或输入单位 ID")} list={filtersId+'-tenants'} value={draft.tenant} onChange={event=>update('tenant',event.target.value)}/></label>
            <FilterSuggestions id={filtersId+'-tenants'} groups={groups} field="tenant" label={tenantLabel}/>
            <label>{copy("执行状态")}<select className="cfg-select" aria-label={copy("执行状态")} name="execution_status" value={draft.execution_status} onChange={event=>update('execution_status',event.target.value)}>
              <option value="">{copy("全部状态")}</option>{Object.entries(EXECUTION_LABELS).map(([key,label])=><option key={key} value={key}>{copy(label)}</option>)}
            </select></label>
            <label>{copy("供应商")}<input className="cfg-input" name="provider" placeholder={copy("按供应商 ID 筛选")} value={draft.provider} onChange={event=>update('provider',event.target.value)}/></label>
            <label>{copy("连接")}<input className="cfg-input" name="connection_id" placeholder={copy("按连接 ID 筛选")} value={draft.connection_id} onChange={event=>update('connection_id',event.target.value)}/></label>
          </div>
        </details>
        <div className="cost-filter-footer">
          <small>{periodLabel(owned?.applied || initialFilters)}</small>
          <button type="submit" className="btn primary">{copy("查询")}</button>
        </div>
      </form>
      {owned?.error && <ErrorBanner>{owned.error}</ErrorBanner>}
      {busy && <p className="muted" role="status">{copy("正在读取费用…")}</p>}
      {costs && owned && <>
        <UsageMetrics costs={costs}/>
        <h3 className="cost-section-title">{copy("按用户与型号统计")}</h3>
        <CostPagination result={costs.groups} position="top" busy={busy} onPage={page=>load(owned.applied,page)}/>
        <UsageGroups groups={costs.groups.items} busy={busy} onDetail={group=>setDialog({scope:lifetime.scope,group,applied:owned.applied})}/>
        <CostPagination result={costs.groups} position="bottom" busy={busy} onPage={page=>load(owned.applied,page)}/>
        <p className="cost-coverage">{copy("统计单位为模型调用尝试。")}{costs.coverage.note}<br/>{copy("记录范围（UTC）")}{dateLabelUtc(costs.coverage.from)}{copy(" 至 ")}{dateLabelUtc(costs.coverage.to)}</p>
      </>}
    </section>
    {selected?.group && selected.applied && active && <UsageAttemptDialog key={selected.group.group_key} request={request}
      group={selected.group} filters={selected.applied} onClose={()=>setDialog(null)}/>}
    {selected && !selected.group && <UsagePriceDialog request={request} onEditState={onEditState} onClose={()=>setDialog(null)}/>}
  </div>
}

type PriceDraft={scope:object;target:Target;rates:Rates;currency:'CNY'|'USD';cache_mode:'flat'|'split';expected_revision:number}

function PriceTable({items,candidates,label}:{items:Price[];candidates:Prices['candidates'];label:string}) {
 const copy = useModelCopy()
  const names = new Map(candidates.map(candidate=>[targetId(candidate.target),candidate.label]))
  return <div className="cost-table-wrap">
    <table className="cost-table cost-price-table" aria-label={label}>
      <thead><tr><th scope="col">{copy("模型 / 连接")}</th><th scope="col">{copy("输入 / 输出（每百万 Token）")}</th><th scope="col">{copy("开始生效")}</th></tr></thead>
      <tbody>{items.map(item=><tr key={item.id}>
        <td>{names.get(targetId(item.target)) || item.target.model}<small>{connectionLabel(item.target.connection_id)}</small></td>
        <td>{item.currency} {item.rates.input} / {item.rates.output}<small>{item.cache_mode==='flat'?copy("全部输入同价"):copy("缓存读 {{read}} / 写 {{write}}", {read: item.rates.cache_read, write: item.rates.cache_write})}</small></td>
        <td>{dateLabelUtc(item.effective_at)} UTC</td>
      </tr>)}</tbody>
    </table>
  </div>
}

function ModelPriceEditor({request,onEditState}:{request:Request;onEditState?:(state:ConfigEditState)=>void}) {
 const copy = useModelCopy()
  const lifetime=useModelRequestScope(request)
  const lock=useRef<{scope:object;busy:boolean}>({scope:lifetime.scope,busy:false})
  if(lock.current.scope!==lifetime.scope)lock.current={scope:lifetime.scope,busy:false}
  const [state,setState]=useState<{scope:object;value?:Prices;busy:boolean;error?:string;notice?:string}|null>(null)
  const [draftState,setDraft]=useState<PriceDraft|null>(null)
  const owned=state?.scope===lifetime.scope&&lifetime.current()?state:null
  const draft=draftState?.scope===lifetime.scope&&lifetime.current()?draftState:null
  const prices=owned?.value
  const load=async()=>{
    const endpoint=priceEndpoint();if(!lifetime.current()||lock.current.busy)return
    if(!endpoint){setState({scope:lifetime.scope,busy:false,error:copy("当前账号的租户信息不可用，请重新登录后查看费率。")});return}
    const task=lifetime.begin();setState({scope:lifetime.scope,busy:true})
    try{const value=await withTimeout(task.request(endpoint)) as Prices;if(!validPrices(value))throw Error(copy("费率回执不完整。"));if(task.current())setState({scope:lifetime.scope,value,busy:false})}
    catch(error){if(task.current())setState({scope:lifetime.scope,busy:false,error:copy("费率读取失败：{{reason}}", {reason: String(error)})})}
  }
  useEffect(()=>{void load()},[lifetime.scope])
  const dirty = !!draft, saving = dirty && !!owned?.busy
  useEffect(()=>{onEditState?.({dirty,busy:saving})},[dirty,saving,onEditState])
  useEffect(()=>()=>onEditState?.({dirty:false,busy:false}),[onEditState])
  const selectTarget=(target:Target)=>{
    if(!lifetime.current()||!prices||owned?.busy)return
    const previous=prices.items.find(item=>targetId(item.target)===targetId(target))
    setDraft({scope:lifetime.scope,target,rates:previous?{...previous.rates}:{input:'',output:'',cache_read:'',cache_write:''},currency:previous?.currency||'CNY',cache_mode:previous?.cache_mode||'split',expected_revision:prices.revision})
  }
  const change=(values:Partial<PriceDraft>)=>{if(lifetime.current()&&draft&&!owned?.busy)setDraft({...draft,...values})}
  const save=async()=>{
    const endpoint=priceEndpoint();if(!lifetime.current()||!draft||!endpoint||lock.current.busy)return
    const task=lifetime.begin();lock.current.busy=true;setState({scope:lifetime.scope,value:prices,busy:true})
    const {scope,...body}=draft
    const rates=body.cache_mode==='flat'?{...body.rates,cache_read:'0',cache_write:'0'}:body.rates
    try{
      const value=await saveAndReadCentralConfig<Prices>(task.request,endpoint,{...body,rates})
      const found=validPrices(value)&&value.items.find(item=>item.id>body.expected_revision&&targetId(item.target)===targetId(body.target)&&item.currency===body.currency&&item.cache_mode===body.cache_mode&&rateFields.every(([key])=>item.rates[key]===rates[key]))
      if(!found)throw Error(copy("保存请求已提交，但读回未确认；请刷新核对，草稿保留。"))
      if(task.current()){setDraft(null);setState({scope:lifetime.scope,value,busy:false,notice:copy("已保存并读回，从 {{time}}（UTC）后开始的调用采用此费率。", {time: dateLabelUtc(found.effective_at)})})}
    }catch(error){if(task.current())setState({scope:lifetime.scope,value:prices,busy:false,error:String(error).includes('revision_conflict')?copy("其他管理员已更新费率。草稿已保留，请放弃草稿并刷新后重新核对。"):String(error)})}
    finally{if(lifetime.current())lock.current.busy=false}
  }
  const valid=!!draft&&rateFields.filter(([key])=>draft.cache_mode==='split'||key==='input'||key==='output').every(([key])=>/^(0|[1-9]\d{0,8})(\.\d{1,8})?$/.test(draft.rates[key]))
  const latest: Price[] = [], history: Price[] = [], seen = new Set<string>()
  for (const item of prices?.items || []) {
    const key = targetId(item.target)
    if (seen.has(key)) history.push(item)
    else { seen.add(key); latest.push(item) }
  }
  return <section className="cost-price-editor" aria-label={copy("模型费率设置")}>
    <header className="cost-heading"><p>{copy("维护当前租户的内部核算价格。保存新版本只影响之后开始的调用，历史费用保留原价。")}</p>{!draft&&<div className="inline-actions"><button className="btn" disabled={owned?.busy} onClick={()=>void load()}>{copy("刷新费率")}</button><button className="btn primary" disabled={!prices?.candidates.length||owned?.busy} onClick={()=>selectTarget(prices!.candidates[0].target)}>{copy("设置费率")}</button></div>}</header>
    {(!owned||owned.busy)&&<p className="muted" role="status">{draft?copy("正在保存并核对…"):copy("正在读取费率…")}</p>}
    {owned?.error&&<ErrorBanner>{owned.error}</ErrorBanner>}
    {owned?.notice&&<p className="cost-notice" role="status">{owned.notice}</p>}
    {draft&&prices?<fieldset className="cost-price-form" disabled={owned?.busy}>
      <div className="cost-price-target"><label>{copy("模型与连接")}<select className="cfg-select" value={targetId(draft.target)} onChange={e=>{const candidate=prices.candidates.find(item=>targetId(item.target)===e.target.value);if(candidate)selectTarget(candidate.target)}}>{prices.candidates.map(item=><option key={targetId(item.target)} value={targetId(item.target)}>{item.label} · {connectionLabel(item.target.connection_id)}</option>)}</select></label>
        <div className="cost-choice"><span>{copy("币种")}</span><SegmentedControl aria-label={copy("币种")}>{(['CNY','USD'] as const).map(currency=><SegmentButton key={currency} selected={draft.currency===currency} className={draft.currency===currency?'active':''} onClick={()=>change({currency})}>{currency==='CNY'?copy("人民币"):copy("美元")} {currency}</SegmentButton>)}</SegmentedControl></div>
        <div className="cost-choice"><span>{copy("输入计价方式")}</span><SegmentedControl aria-label={copy("输入计价方式")}>{(['split','flat'] as const).map(mode=><SegmentButton key={mode} selected={draft.cache_mode===mode} className={draft.cache_mode===mode?'active':''} onClick={()=>change({cache_mode:mode})}>{mode==='split'?copy("缓存单独计价"):copy("全部输入同价")}</SegmentButton>)}</SegmentedControl></div></div>
      <div className="cost-rate-grid">{rateFields.filter(([key])=>draft.cache_mode==='split'||key==='input'||key==='output').map(([key,label])=><label key={key}>{draft.cache_mode==='flat'&&key==='input'?copy("全部输入"):label}<span className="cost-rate-input"><input className="cfg-input" name={key} inputMode="decimal" value={draft.rates[key]} onChange={e=>change({rates:{...draft.rates,[key]:e.target.value}})} placeholder={copy("填写供应商费率")}/><span>{draft.currency}{copy(" / 百万 Token")}</span></span></label>)}</div>
      <p className="cost-coverage">{draft.cache_mode==='split'?copy("缓存量未完整返回时，会标记为无法核算；不会猜测为 0。"):copy("选择同一价格表示全部输入均按上述费率估算，不区分缓存优惠。")}{copy(" 请按实际合同或供应商账单填写，最多 8 位小数。")}</p>
      <div className="inline-actions"><button className="btn primary" disabled={!valid||owned?.busy} onClick={()=>void save()}>{copy("保存新费率")}</button><button className="btn" disabled={owned?.busy} onClick={()=>{if(lifetime.current()){setDraft(null);void load()}}}>{copy("放弃草稿并刷新")}</button></div>
    </fieldset>:prices&&<>
      {latest.length ? <PriceTable items={latest} candidates={prices.candidates} label={copy("当前费率")}/> : <p className="cost-empty">{copy("尚未设置费率，相关调用会显示为无法核算。")}</p>}
      <details className="cost-price-history"><summary tabIndex={0}>{copy("版本历史")}</summary>
        {history.length ? <PriceTable items={history} candidates={prices.candidates} label={copy("历史费率")}/> : <p className="cost-empty">{copy("暂无历史费率版本。")}</p>}
      </details>
      {!prices.candidates.length&&<p className="cost-coverage">{copy("暂无可设置费率的模型。请先在「模型与连接」完成接入；沿用底座的模型在取得真实调用记录后会出现在这里。")}</p>}
    </>}
  </section>
}
