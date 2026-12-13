import { useEffect, useId, useState, type ReactNode } from 'react'
import { BackButton, ErrorBanner, PageHeading, SegmentedControl, SegmentButton } from '../../../packages/dsh-ui/react'
import { BusinessAuthorization } from './business-authorization'
import { canManageGroups, getAccount, getToken, hasPermission } from './auth'
import { useDialog } from './dialog'
import { useDraftReport, type DraftLeaveGuard } from './plugin-draft'
import { API, jfetch } from './view-request'

type Tenant = {id: string; code: string; name: string; status: string; seats: number; account_count: number;
  org_count: number; primary_contact?: string | null; expires_at?: string | null; days_left?: number}
type Overview = Tenant & {used_accounts: number; seats_left: number; customer_admins: {id:string;name:string}[]|null;
  active_members_30d: number|null; activity_source: string; license_revision: string; as_of: string;
  org_assignments: {id:string;name:string;asset_ids:string[]}[]|null;can_edit_contact:boolean;
  primary_contact_id:string|null;primary_contact_status:string|null;contact_revision:string}
type Entry = {key:string;label:string;group:string;scope:string;consumer:string;explicit:boolean;review:string;lifecycle:string;
  templates?:string[];source_counts?:Record<string,number>}
export type PermissionOptions = {catalog: Entry[]; grantable:string[]; templates:Record<string,string[]>}
type Decision = Entry & {decision:string;sources:string[];reason:string}
type Effective = {subject_id:string;name:string;username:string;account_status:string;organization:string|null;tenant_name:string;
  tenant_live:boolean;can_edit:boolean;rows:Decision[];permission_add:string[];permission_remove:string[];policy_revision:string}
type Preview = {preview_id:string;expected_revision:string;changes:
  {key:string;label:string;before:string;after:string;sources_before:string[];sources_after:string[]}[]}
type HistoryItem = {event_id:string;occurred_at:string;action:string;outcome:string}
type ChangeReceipt = {operation:string; created_at:string; audit_ref:string}
type Catalog = {items:Entry[];templates:Record<string,string[]>;recent_changes:{operation:string;created_at:string;audit_ref:string}[]}

const json = (value:unknown): RequestInit => ({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)})
const dateText = (value?:string|null) => value ? value.slice(0,10).replace(/-/g,'.') : '未设到期'
const statusText = (active:boolean) => active ? '启用' : '停用'
export function canViewBusiness(tenant:string) {
  return hasPermission('platform:admin') || (getAccount()?.tenant_id === tenant && (hasPermission('tenant:admin') || canManageGroups()))
}
const statusBadge = (text:string,tone='') => <span className={'badge ' + tone}>{text}</span>
const actionName:Record<string,string> = {'identity.tenant_license_changed':'调整续期与席位','identity.account_changed':'调整成员资料或授权',
  'identity.tenant_contact_changed':'调整主要联系人',
  'identity.credential_reset':'重置账号凭据','identity.account_created':'新增成员','identity.account_deleted':'删除成员',
  'identity.organization_changed':'调整组织权限'}

function useProjection<T>(path:string, revision=0) {
  const [state,setState] = useState<{key:string;data?:T;error?:string}>({key:''})
  const actor = getAccount()
  const key = JSON.stringify([path, revision, actor?.tenant_id, actor?.id, actor?.permissions])
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    jfetch(API + path, {signal:controller.signal, cache:'no-store'}).then((data:T) => {
      if (!controller.signal.aborted) setState({key,data})
    }).catch((reason:Error) => {if (!controller.signal.aborted) setState({key,error:reason.message})})
    return () => controller.abort()
  }, [path,key])
  return state.key === key ? state : {key}
}

function ReadState({error,retry}:{error?:string;retry?:()=>void}) {
  return error ? <ErrorBanner role="alert">{error} {retry && <button className="btn sm" onClick={retry}>重新读取</button>}</ErrorBanner>
    : <p className="iam-muted" role="status">正在读取…</p>
}

function Tabs<Tab extends string>({items,value,onChange,label}:{items:Tab[];value:Tab;onChange:(v:Tab)=>void;label:string}) {
  return <SegmentedControl className="library-tabs" aria-label={label}>
    {items.map(item=><SegmentButton key={item} selected={item===value} className={item===value?'active':''} onClick={()=>onChange(item)}>{item}</SegmentButton>)}
  </SegmentedControl>
}

function attention(tenant:Tenant) {
  if (tenant.status!=='active') return []
  const alerts = []
  if (tenant.days_left !== undefined && tenant.days_left<=30)
    alerts.push(tenant.days_left<0?'服务已到期':tenant.days_left===0?'今日到期':tenant.days_left+' 天后到期')
  if (tenant.account_count>=tenant.seats) alerts.push('席位已满')
  return alerts
}

export type TenantDirectoryFilters = {tab:string;query:string;condition:string;expanded:boolean}

export function TenantDirectory({tenants,loaded,error,filters,onFilterChange,onSelect}:{
  tenants:Tenant[];loaded:boolean;error:string;filters:TenantDirectoryFilters;
  onFilterChange:(filters:TenantDirectoryFilters)=>void;onSelect:(t:Tenant)=>void
}) {
  const {tab,query,condition:filter,expanded:filterOpen}=filters
  const conditionId=useId()
  const enabled=tenants.filter(t=>t.status==='active'), due=enabled.filter(t=>t.days_left!==undefined && t.days_left>=0 && t.days_left<=30)
  const full=enabled.filter(t=>t.account_count>=t.seats)
  const filtered=tenants.filter(t=>(tab==='全部'||(tab==='需跟进'?attention(t).length:t.status!=='active'))
    &&(!filter || (filter==='席位已满'?full.includes(t):filter==='30 天内到期'?due.includes(t):t.days_left!==undefined && t.days_left<0 && t.status==='active'))
    && (t.name+' '+t.code).toLowerCase().includes(query.trim().toLowerCase()))
  return <>
    <div className="iam-stats">{[
      ['启用租户',enabled.length,'共 '+tenants.length+' 个租户'],['30 天内到期',due.length,due[0]?.name||''],
      ['席位已满',full.length,full[0]?.name||'']].map(([label,n,detail])=>
      <div className="iam-stat" key={label}><span>{label}</span><strong>{loaded?n:'—'}</strong><small>{loaded?detail:''}</small></div>)}</div>
    <section className="iam-panel">
      <div className="iam-panel-head iam-tenant-list-head">
        <h3>租户列表</h3>
        <div className="iam-actions iam-tenant-list-tools">
          <input className="cfg-input" type="search" aria-label="搜索租户名称或编码" placeholder="搜索租户名称或编码" value={query} onChange={e=>onFilterChange({...filters,query:e.target.value})}/>
          <button className="btn sm" aria-expanded={filterOpen} aria-controls={filterOpen?conditionId:undefined}
            onClick={()=>onFilterChange({...filters,expanded:!filterOpen})}>筛选{filter?' · '+filter:''}</button>
        </div>
      </div>
      <Tabs label="租户状态" items={['全部','需跟进','已停用']} value={tab} onChange={next=>onFilterChange({...filters,tab:next})}/>
      {filterOpen && <div className="iam-filter" id={conditionId}><label>跟进条件 <select className="cfg-select" value={filter} onChange={e=>onFilterChange({...filters,condition:e.target.value})}><option value="">全部条件</option><option>30 天内到期</option><option>席位已满</option><option>服务已到期</option></select></label></div>}
      <div className="account-table-wrap"><table className="account-table iam-table"><thead><tr><th>租户 / 编码</th><th>联系人 / 组织数</th><th>状态</th><th>已用 / 授权席位</th><th>服务到期日</th><th>需跟进</th></tr></thead>
        <tbody>{filtered.map(t=><tr key={t.id} onClick={()=>onSelect(t)}><td><button className="iam-name" onClick={e=>{e.stopPropagation();onSelect(t)}}><span className="account-avatar">{t.name.slice(0,1)}</span><span>{t.name}<small>{t.code}</small></span></button></td>
          <td>{t.primary_contact||'未提供'}<small>{t.org_count} 个组织</small></td><td>{statusBadge(statusText(t.status==='active'),t.status==='active'?'formal':'personal')}</td>
          <td><strong>{t.account_count}</strong> / {t.seats}<meter min={0} max={Math.max(1,t.seats,t.account_count)} value={t.account_count} aria-label="席位使用"/></td>
          <td>{dateText(t.expires_at)}</td><td>{attention(t).map(text=><span className="badge pending" key={text}>{text}</span>)}{!attention(t).length && '—'}</td></tr>)}
          {!filtered.length&&<tr><td colSpan={6} role="status">{error?'读取失败':!loaded?'正在读取租户…':tenants.length?'没有匹配的租户':'暂无租户'}</td></tr>}</tbody></table></div>
      <p className="account-footnote">显示 {loaded?filtered.length:'—'} 个租户</p>
    </section>
  </>
}

function AuditHistory({tenantId,accountId,limit=10}:{tenantId?:string;accountId?:string;limit?:number}) {
  const [attempt,retry]=useState(0)
  const actor=getAccount()
  const scope=JSON.stringify([actor?.id,actor?.tenant_id,tenantId,accountId,limit,attempt])
  const [state,setState]=useState<{scope:string;items?:HistoryItem[];limited?:boolean;error?:string}>({scope:''})
  const allowed=hasPermission('audit:read')
  useEffect(()=>{
    if(!allowed)return
    const c=new AbortController()
    async function load() {
      const params=new URLSearchParams({limit:String(limit)})
      if(tenantId)params.set('tenant_id',tenantId)
      if(accountId)params.set('account_id',accountId)
      const local=await jfetch(API+'/admin/identity-change-receipts?'+params,{signal:c.signal,cache:'no-store'})
      if(!Array.isArray(local?.items))throw Error()
      if(local.audit_query_ready===true){
        const filters={category:'identity',...(tenantId?{tenant_id:tenantId}:{}),...(accountId?{q:accountId}:{})}
        const response=await fetch(API+'/hosted-plugins/security-audit/query',{
          method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+getToken()},
          body:JSON.stringify({action:'page',filters,page:1,page_size:limit}),signal:c.signal,cache:'no-store'})
        if(response.status===403 || response.status===401)throw Error('当前账号无法读取该范围的变更记录。')
        if(response.ok){
          const packet=await response.json()
          if(packet?.ok!==true || !Array.isArray(packet.result?.items))throw Error()
          if(!c.signal.aborted)setState({scope,items:packet.result.items})
          return
        }
        if(response.status!==404 && response.status<500)throw Error()
      }
      const items=local.items.map((r:ChangeReceipt)=>({event_id:r.audit_ref,occurred_at:r.created_at,action:r.operation,outcome:'success'}))
      if(!c.signal.aborted)setState({scope,items,limited:true})
    }
    void load().catch((e:unknown)=>{
      if(!c.signal.aborted)setState({scope,error:e instanceof Error && e.message.startsWith('当前账号')?e.message:'暂时无法读取变更记录，请重试。'})
    })
    return ()=>c.abort()
  },[scope,tenantId,accountId,limit,allowed])
  if(!allowed)return <p className="iam-muted">当前账号没有审计记录读取权限。</p>
  if(state.scope!==scope || !state.items)return <ReadState error={state.scope===scope?state.error:undefined} retry={()=>retry(v=>v+1)}/>
  return <>{state.items.length?<ul className="iam-history">{state.items.map(item=><li key={item.event_id}><time>{dateText(item.occurred_at)}</time>
    <div>{actionName[item.action]||item.action}<small>{item.outcome==='success'?'成功':item.outcome}</small></div></li>)}</ul>:
    <p className="iam-muted">{state.limited?'当前范围暂无 APP 管理变更。':'当前范围暂无身份变更记录。'}</p>}
    {state.limited&&<p className="iam-muted">完整审计暂不可用，此处显示 APP 已保存的管理变更。 <button className="iam-link" onClick={()=>retry(v=>v+1)}>重新读取</button></p>}</>
}

function Info({items}:{items:[string,ReactNode][]}) {
  return <dl className="iam-info">{items.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
}

function PrimaryContactEditor({tenant,onClose,onSaved}:{tenant:Overview;onClose:()=>void;onSaved:()=>void}) {
  const [query,setQuery]=useState(''),[selected,setSelected]=useState(tenant.primary_contact_id||'')
  const [error,setError]=useState(''),[busy,setBusy]=useState(false),[id,setId]=useState(()=>crypto.randomUUID())
  const [attempt,retry]=useState(0)
  const base='/tenants/'+encodeURIComponent(tenant.id)
  const candidates=useProjection<{id:string;name:string;username:string}[]>(base+'/contact-candidates?q='+encodeURIComponent(query),attempt)
  const save=async()=>{
    setBusy(true);setError('')
    try{
      await jfetch(API+base+'/primary-contact',json({account_id:selected||null,expected_revision:tenant.contact_revision,
        request_id:id,reason:selected?'管理员确认主要联系人':'管理员清除主要联系人'}))
      onSaved()
    }catch(e){setError(String(e))}finally{setBusy(false)}
  }
  return <section className="iam-panel iam-license"><h3>设置主要联系人</h3>
    <p>从本租户的启用成员中选择联系人。成员的权限沿用已有授权。</p>
    {error&&<ErrorBanner role="alert">{error}</ErrorBanner>}
    <label>搜索成员 <input className="cfg-input" type="search" maxLength={120} value={query} disabled={busy} onChange={e=>setQuery(e.target.value)} placeholder="姓名或登录账号"/></label>
    <label>主要联系人 <select className="cfg-select" disabled={busy||!candidates.data} value={selected} onChange={e=>{setId(crypto.randomUUID());setSelected(e.target.value)}}>
      <option value="">未指定（清除）</option>
      {selected===tenant.primary_contact_id && !candidates.data?.some(a=>a.id===selected) &&
        <option value={selected}>{tenant.primary_contact||'原联系人'}</option>}
      {candidates.data?.map(a=><option key={a.id} value={a.id}>{a.name} · {a.username}</option>)}</select></label>
    {candidates.error&&<ReadState error={candidates.error} retry={()=>retry(n=>n+1)}/>}
    <div className="iam-actions"><button className="btn" disabled={busy} onClick={onClose}>取消</button>
      <button className="btn primary" disabled={busy || !candidates.data || selected===(tenant.primary_contact_id||'')} onClick={save}>保存联系人</button></div>
  </section>
}

export type TenantDetailTab = '概览'|'成员与组织'|'服务授权'|'变更记录'

export function TenantOverview({id,activeTab,onTabChange,onBack,onMembers,onBusiness,onChanged}:{
  id:string;activeTab?:TenantDetailTab;onTabChange?:(tab:TenantDetailTab)=>void
  onBack?:()=>void;onMembers?:()=>void;onBusiness?:()=>void;onChanged:()=>void
}) {
  const {prompt,confirm}=useDialog()
  const [attempt,retry]=useState(0),[localTab,setLocalTab]=useState<TenantDetailTab>('概览'),[error,setError]=useState(''),[more,setMore]=useState(false)
  const selectedTab=activeTab ?? localTab
  const setTab=onTabChange ?? setLocalTab
  const [contact,setContact]=useState(false)
  const [license,setLicense]=useState<{days:number;seats:number;requestId:string;revision:string}|null>(null),[busy,setBusy]=useState(false)
  const {data:t,error:loadError}=useProjection<Overview>('/tenants/'+encodeURIComponent(id)+'/overview',attempt)
  const manage=hasPermission('tenant:manage')
  const business=canViewBusiness(id)
  const tabs:TenantDetailTab[]=business?['概览','成员与组织','服务授权','变更记录']:['概览','成员与组织','变更记录']
  const tab=tabs.includes(selectedTab)?selectedTab:'概览'
  const refresh=()=>{retry(v=>v+1);onChanged()}
  const mutate=async (method:string,body?:unknown)=>{
    setBusy(true);setError('')
    try{await jfetch(API+'/tenants/'+encodeURIComponent(id),{method,headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})})
      if(method==='DELETE'){onChanged();onBack?.()}else refresh();setMore(false)
    }catch(e){setError(String(e))}finally{setBusy(false)}
  }
  const saveLicense=async()=>{
    if(!license||!t)return
    setBusy(true);setError('')
    try {
      await jfetch(API+'/tenants/'+encodeURIComponent(id)+'/license-adjustment',json({
        days:license.days,seats:license.seats,expected_revision:license.revision,request_id:license.requestId,reason:'管理员确认调整续期与席位'}))
      setLicense(null);refresh()
    }catch(e){setError(String(e))}finally{setBusy(false)}
  }
  const assignments=t && <section className="iam-panel"><div className="iam-panel-head"><h3>组织业务授权</h3>
    {business&&tab==='概览'&&<button className="iam-link" onClick={()=>setTab('服务授权')}>查看服务授权</button>}
    {tab==='服务授权'&&onBusiness&&<button className="btn primary" onClick={onBusiness}>进入业务与数据范围</button>}</div>
    {t.org_assignments?.length?<ul className="iam-history">{t.org_assignments.map(o=><li key={o.id}><strong>{o.name}</strong><span>{o.asset_ids.length} 项组织资产分配</span></li>)}</ul>:<p className="iam-muted">{t.org_assignments?'暂无既有组织资产分配。':'当前账号无权查看组织分配。'}</p>}
  </section>
  const content=t && <>
    <PageHeading variant="admin"><div className="iam-identity"><span className="account-avatar">{t.name.slice(0,1)}</span>
      <div><h2>{t.name} {statusBadge(statusText(t.status==='active'),t.status==='active'?'formal':'personal')}</h2>
        <p className="account-subtitle">租户编码 {t.code} · 主要联系人 {t.primary_contact||'未提供'}</p></div></div>
      {manage&&<div className="iam-actions"><button className="btn" onClick={()=>setMore(!more)} aria-expanded={more}>更多</button>
        <button className="btn primary" onClick={()=>{setError('');setLicense({days:365,seats:t.seats,requestId:crypto.randomUUID(),revision:t.license_revision})}}>续期与席位</button></div>}
    </PageHeading>
    {more && manage && <div className="iam-actions iam-menu">
      <button className="btn sm" disabled={busy} onClick={async()=>{const name=await prompt({title:'租户改名',value:t.name});if(name?.trim())void mutate('PATCH',{name:name.trim(),code:t.code,status:t.status})}}>改名</button>
      <button className="btn sm" disabled={busy} onClick={async()=>{if(await confirm({title:t.status==='active'?'停用租户':'启用租户',message:t.name,object:t.name,danger:t.status==='active'}))void mutate('PATCH',{name:t.name,code:t.code,status:t.status==='active'?'disabled':'active'})}}>{t.status==='active'?'停用':'启用'}</button>
      <button className="btn sm danger" disabled={busy} onClick={async()=>{if(await confirm({title:'删除租户',message:'已有组织或账号时禁止删除。',object:t.name,danger:true}))void mutate('DELETE')}}>删除</button>
    </div>}
    {license&&<section className="iam-panel iam-license" aria-label="续期与授权席位"><h3>续期与授权席位</h3>
      <p>当前到期日 {dateText(t.expires_at)} · 已用 {t.used_accounts} 席</p>
      <label>续期时长 <select className="cfg-select" disabled={busy} value={license.days} onChange={e=>setLicense({...license,requestId:crypto.randomUUID(),days:Number(e.target.value)})}>
        <option value={0}>仅调整席位</option><option value={90}>90 天</option><option value={180}>180 天</option><option value={365}>365 天</option></select></label>
      <label>授权席位 <input className="cfg-input" type="number" min={t.used_accounts} value={license.seats} disabled={busy}
        onChange={e=>setLicense({...license,requestId:crypto.randomUUID(),seats:Number(e.target.value)})}/></label>
      <div className="iam-actions"><button className="btn" disabled={busy} onClick={()=>{setLicense(null);setError('');retry(v=>v+1)}}>取消</button><button className="btn primary" onClick={saveLicense} disabled={busy||!Number.isInteger(license.seats)||license.seats<t.used_accounts}>确认保存</button></div></section>}
    <Tabs items={tabs} value={tab} onChange={setTab} label="租户详情"/>
    {contact&&t.can_edit_contact&&<PrimaryContactEditor key={t.contact_revision} tenant={t} onClose={()=>{setContact(false);retry(v=>v+1)}} onSaved={()=>{setContact(false);refresh()}}/>}
    {tab==='概览'&&<div className="iam-overview-grid">
      <section className="iam-panel"><h3>服务与席位</h3><Info items={[
        ['服务到期日',dateText(t.expires_at)],['已用 / 授权席位',t.used_accounts+' / '+t.seats+' 席'],
        ['可新增账号',t.seats_left+' 个'],['近 30 天活跃成员',t.active_members_30d==null?'暂不可用':t.active_members_30d+' 人']]}/>
        <p className="account-footnote">{t.activity_source}</p></section>
      <section className="iam-panel"><div className="iam-panel-head"><h3>租户资料</h3><div className="iam-actions">
        {t.can_edit_contact&&<button className="iam-link" aria-expanded={contact} onClick={()=>setContact(!contact)}>设置联系人</button>}
        {onMembers&&<button className="iam-link" onClick={onMembers}>查看成员</button>}</div></div><Info items={[
        ['租户编码',t.code],['主要联系人',t.primary_contact?(t.primary_contact+(t.primary_contact_status==='disabled'?'（已停用）':'')):'未提供'],
        ['客户侧管理员',t.customer_admins?.map(a=>a.name).join('、')??'无查看权限'],
        ['组织与成员',t.org_count+' 个组织 · '+t.used_accounts+' 名成员']] .map(([k,v])=>[k,v||'暂无'] as [string,ReactNode])}/></section>
      {assignments}
      <section className="iam-panel"><div className="iam-panel-head"><h3>最近变更</h3><button className="iam-link" onClick={()=>setTab('变更记录')}>查看记录</button></div><AuditHistory tenantId={id} limit={3}/></section>
    </div>}
    {tab==='成员与组织'&&<section className="iam-panel"><h3>成员与组织</h3><p>{t.org_count} 个组织 · {t.used_accounts} 个成员</p>{onMembers?<button className="btn primary" onClick={onMembers}>进入成员与组织</button>:<p className="iam-muted">当前账号无成员与组织管理权限。</p>}</section>}
    {tab==='服务授权'&&(onBusiness?assignments:<BusinessAuthorization tenantId={id}/>)}
    {tab==='变更记录'&&<section className="iam-panel"><h3>租户变更记录</h3><AuditHistory tenantId={id}/></section>}
  </>
  return <section className="view account-admin admin-page"><div className="detail admin-content iam-shell">
    {onBack&&<BackButton label="返回租户目录" onClick={onBack} marginBottom={0}/>}
    {error&&<ErrorBanner role="alert">{error}</ErrorBanner>}
    {content||<ReadState error={loadError} retry={()=>retry(v=>v+1)}/>}
  </div></section>
}

export const applyAccountTemplate = (template:string[], current:string[], options:PermissionOptions) => {
  const preserve = new Set(options.catalog.filter(p=>p.explicit||p.key==='cross_tenant:read').map(p=>p.key))
  const visible = new Set(options.grantable)
  return [...new Set([...template,...current.filter(key=>preserve.has(key)||!visible.has(key))])]
}

const exceptionLeavePrompt = {
  title:'个人例外尚未保存',
  message:'离开后会丢失尚未保存的权限更改。',
  cancelText:'继续编辑',
  okText:'放弃并离开',
  danger:true,
}

function ExceptionEditor({account,onClose,onSaved,draftGuard}:{
  account:Effective;onClose:()=>void;onSaved:()=>void;draftGuard?:DraftLeaveGuard
}) {
  const [added,setAdded]=useState(account.permission_add),[removed,setRemoved]=useState(account.permission_remove)
  const [reason,setReason]=useState(''),[preview,setPreview]=useState<Preview|null>(null),[requestId,setRequestId]=useState('')
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[retry,setRetry]=useState(0)
  const options=useProjection<PermissionOptions>('/admin/account-permission-options',retry)
  const formId=useId()
  const base=API+'/accounts/'+encodeURIComponent(account.subject_id)
  const grantable=new Set(options.data?.grantable)
  const catalog=options.data?.catalog??[]
  const known=new Set(catalog.map(row=>row.key))
  const existing=new Set([...account.permission_add,...account.permission_remove])
  const historical=[...existing].filter(key=>!known.has(key))
  const rows=[
    ...catalog.filter(row=>grantable.has(row.key)||existing.has(row.key)),
    ...historical.map(key=>({key,label:account.rows.find(row=>row.key===key)?.label??key})),
  ]
  const addedWithdrawn=account.permission_add.filter(key=>!added.includes(key))
  const removedWithdrawn=account.permission_remove.filter(key=>!removed.includes(key))
  const dirty=addedWithdrawn.length>0 || removedWithdrawn.length>0 ||
    added.length!==account.permission_add.length || removed.length!==account.permission_remove.length || reason.length>0
  useDraftReport(dirty,draftGuard?.setDirty,undefined,exceptionLeavePrompt)
  const toggle=(items:string[],key:string)=>items.includes(key)?items.filter(value=>value!==key):[...items,key]
  const prepare=async()=>{
    setBusy(true);setError('')
    try{const result:Preview=await jfetch(base+'/permission-preview',json({
      expected_revision:account.policy_revision,permission_add:added,permission_remove:removed}))
      setPreview(result);setRequestId(crypto.randomUUID())
    }catch(e){setError(String(e))}finally{setBusy(false)}
  }
  const commit=async()=>{
    if(!preview||!reason.trim())return
    setBusy(true);setError('')
    try{
      await jfetch(base+'/permission-confirm',json({preview_id:preview.preview_id,expected_revision:preview.expected_revision,
        reason:reason.trim(),request_id:requestId}))
      onSaved()
    }catch(e){setError(String(e))}finally{setBusy(false)}
  }
  return <section className="iam-panel iam-exceptions"><div className="iam-panel-head"><h3>调整个人例外</h3>
    <button className="btn sm" disabled={busy} onClick={onClose}>取消</button></div>
    {error&&<ErrorBanner role="alert">{error}</ErrorBanner>}
    {!options.data?<ReadState error={options.error} retry={()=>setRetry(v=>v+1)}/>:preview?<div className="iam-preview">
      <h4>确认授权变化</h4><p>{account.name} · {account.tenant_name} / {account.organization||'未分组'}</p>
      {preview.changes.length?<ul className="iam-history">{preview.changes.map(row=><li key={row.key}><strong>{row.label}</strong><div>{row.before} → {row.after}
        <small>{row.sources_before.join('、')||'无授权来源'} → {row.sources_after.join('、')||'无授权来源'}</small></div></li>)}</ul>:<p className="iam-muted">当前有效操作判定无变化。</p>}
      {addedWithdrawn.length>0&&<p>撤回个人附加记录 {addedWithdrawn.join('、')}</p>}
      {removedWithdrawn.length>0&&<p>撤回个人排除记录 {removedWithdrawn.join('、')}</p>}
      <label className="detail-field" htmlFor={formId}>变更理由</label><input id={formId} className="cfg-input" value={reason} maxLength={500} disabled={busy} onChange={e=>setReason(e.target.value)}/>
      <div className="iam-actions"><button className="btn" disabled={busy} onClick={()=>setPreview(null)}>返回调整</button>
        <button className="btn primary" disabled={busy||!reason.trim()} onClick={commit}>{busy?'保存中…':'确认并保存'}</button></div>
    </div>:<>
      <div className="account-template"><span>套用服务端模板</span><div className="iam-actions">{Object.entries(options.data.templates).map(([name,keys])=>
        <button className="btn sm" key={name} onClick={()=>setAdded(applyAccountTemplate(keys,added,options.data!))}>{name}</button>)}</div>
        <small>套用时保留既有敏感授权、个人排除和旧值。可逐项调整，预览后确认。</small></div>
      <div className="account-table-wrap"><table className="account-table iam-table"><thead><tr><th>操作权限</th><th>个人附加</th><th>个人排除</th></tr></thead>
        <tbody>{rows.map(row=>
        <tr key={row.key}><td>{row.label}<small>{row.key}{!known.has(row.key)&&' · 历史记录'}</small></td>
          <td><input type="checkbox" aria-label={'附加 '+row.label} checked={added.includes(row.key)} disabled={busy||(!grantable.has(row.key)&&!added.includes(row.key))}
            onChange={()=>setAdded(toggle(added,row.key))}/></td>
          <td><input type="checkbox" aria-label={'排除 '+row.label} checked={removed.includes(row.key)} disabled={busy||(!known.has(row.key)&&!removed.includes(row.key))}
            onChange={()=>setRemoved(toggle(removed,row.key))}/></td></tr>)}</tbody></table></div>
      <button className="btn primary" disabled={busy} onClick={prepare}>{busy?'正在预览…':'预览变更'}</button>
    </>}
  </section>
}

export type MemberDetailTab = '有效访问'|'账号资料与安全'|'变更记录'

export function MemberAccess({id,tenantId,onBack,profile,onBusiness,onAuthorize,authorization=false,initialEdit=false,draftGuard,activeTab,onTabChange}:{
  id:string;tenantId:string;onBack:()=>void;profile:(saved:()=>void)=>ReactNode;
  onBusiness?:()=>void;onAuthorize?:()=>void;authorization?:boolean;initialEdit?:boolean;draftGuard?:DraftLeaveGuard
  activeTab?:MemberDetailTab;onTabChange?:(tab:MemberDetailTab)=>void
}) {
  const [attempt,retry]=useState(0),[localTab,setLocalTab]=useState<MemberDetailTab>('有效访问'),[editing,setEditing]=useState(initialEdit)
  const tabs:MemberDetailTab[]=authorization?['有效访问','变更记录']:['有效访问','账号资料与安全','变更记录']
  const requestedTab=activeTab ?? localTab
  const tab=tabs.includes(requestedTab)?requestedTab:'有效访问'
  const setTab=onTabChange ?? setLocalTab
  const [all,setAll]=useState(false),[business,setBusiness]=useState(false)
  const [notice,setNotice]=useState('')
  const {data,error}=useProjection<Effective>('/accounts/'+encodeURIComponent(id)+'/effective-access',attempt)
  const saved=()=>{setEditing(false);setTab('有效访问');setNotice('已保存，以下为重新读取的权限。');retry(v=>v+1)}
  const leave=(next:()=>void)=>{if(draftGuard)void draftGuard.leave(next);else next()}
  const changeTab=(next:MemberDetailTab)=>{if(next!==tab)leave(()=>{setTab(next);setEditing(false)})}
  const shown=data?.rows.filter(row=>all||row.decision==='允许') ?? []
  return <section className="view account-admin admin-page"><div className="detail admin-content iam-shell">
    <BackButton label="返回成员与组织" onClick={()=>leave(onBack)} marginBottom={0}/>
    {!data?<ReadState error={error} retry={()=>retry(v=>v+1)}/>:<>
      <PageHeading variant="admin"><div className="iam-identity"><span className="account-avatar">{data.name.slice(0,1)}</span>
        <div><h2>{data.name} {statusBadge(statusText(data.account_status==='active'),data.account_status==='active'?'formal':'personal')}</h2>
          <p className="account-subtitle">{data.username} · {data.tenant_name} / {data.organization||'未分组'}</p></div></div>
        <div className="iam-actions">{!authorization&&<button className="btn" onClick={()=>changeTab('账号资料与安全')}>账号资料</button>}
          {data.can_edit&&<button className="btn primary" onClick={()=>{if(onAuthorize){onAuthorize();return}setTab('有效访问');setEditing(true);setNotice('')}}>调整个人例外</button>}</div></PageHeading>
      <Tabs items={tabs} value={tab} onChange={changeTab} label="成员详情"/>
      {notice&&<p role="status" className="iam-muted">{notice}</p>}
      {tab==='账号资料与安全'?profile(saved):tab==='变更记录'?<section className="iam-panel"><h3>成员变更记录</h3><AuditHistory tenantId={tenantId} accountId={id}/></section>:
      editing&&data.can_edit?<ExceptionEditor account={data} draftGuard={draftGuard}
        onClose={()=>leave(()=>{setEditing(false);retry(v=>v+1)})} onSaved={saved}/>:<>
        <section className="iam-panel"><div className="iam-panel-head"><h3>有效操作权限</h3>
          <button type="button" className="btn sm" onClick={()=>setAll(!all)}>{all?'仅看已获授权':'查看全部操作'}</button></div>
          {shown.length?<div className="account-table-wrap"><table className="account-table iam-table"><thead><tr><th>操作</th>{all&&<th>判定</th>}<th>授权来源</th></tr></thead>
            <tbody>{shown.map(p=><tr key={p.key}><td>{p.label.replace('（需显式授予）','')}{all&&<small>{p.key}</small>}</td>
              {all&&<td>{statusBadge(p.decision,p.decision==='允许'?'formal':p.decision==='已排除'?'pending':'personal')}</td>}
              <td>{p.decision==='允许'&&p.sources.length?p.sources.filter(source=>source!=='个人排除').join('、'):p.reason}</td></tr>)}</tbody></table></div>
            :<p className="iam-muted">该账号当前没有可用的操作权限。</p>}</section>
        {canViewBusiness(tenantId)&&<section className="iam-panel"><div className="iam-panel-head"><h3>业务动作</h3><button className="iam-link" aria-expanded={onBusiness?undefined:business} onClick={onBusiness||(()=>setBusiness(!business))}>{business?'收起业务授权':'查看业务授权与范围'}</button></div>
          {business&&<BusinessAuthorization tenantId={tenantId} accountId={id}/>}</section>}
      </>}
    </>}
  </div></section>
}

export type PermissionCatalogTab = '目录'|'模板复核'|'迁移记录'

export function PermissionCatalogView({activeTab,onTabChange}:{activeTab?:PermissionCatalogTab;onTabChange?:(tab:PermissionCatalogTab)=>void} = {}) {
  const [attempt,retry]=useState(0),[localTab,setLocalTab]=useState<PermissionCatalogTab>('目录'),[selected,choose]=useState('audit:export')
  const tab=activeTab ?? localTab
  const setTab=onTabChange ?? setLocalTab
  const [query,setQuery]=useState(''),[attentionOnly,setAttention]=useState(true)
  const {data,error}=useProjection<Catalog>('/admin/permission-catalog',attempt)
  const list=data?.items.filter(row=>(!attentionOnly||row.review)&&(row.key+' '+row.label).toLowerCase().includes(query.trim().toLowerCase()))||[]
  const row=list.find(r=>r.key===selected)||list[0]
  const [showSources,setSources]=useState(false),[audit,setAudit]=useState(false)
  const names:Record<string,string>={organizations:'组织授予',data_records:'组织数据配置',added:'账号显式附加',excluded:'账号明确排除',legacy:'历史影子记录'}
  return <section className="view account-admin admin-page"><div className="detail admin-content iam-shell">
    <PageHeading variant="admin"><div><h2>权限目录</h2><p className="account-subtitle">查看权限含义、实际使用位置和历史授权。</p></div>
      <button className="btn" onClick={()=>{setTab('迁移记录');setAudit(true)}}>查看变更记录</button></PageHeading>
    <Tabs items={['目录','模板复核','迁移记录']} value={tab} onChange={setTab} label="权限治理"/>
    {!data?<ReadState error={error} retry={()=>retry(v=>v+1)}/>:tab==='目录'?<>
      <div className="iam-toolbar"><input className="cfg-input" type="search" aria-label="搜索业务名或技术键" placeholder="搜索业务名或技术键" value={query} onChange={e=>setQuery(e.target.value)}/>
        <label><input type="checkbox" checked={attentionOnly} onChange={e=>setAttention(e.target.checked)}/> 需关注的条目</label></div>
      <div className="iam-access-grid"><section className="iam-panel"><div className="iam-panel-head"><h3>权限条目</h3><small>当前筛选 {list.length} 项</small></div>
        <div className="account-table-wrap"><table className="account-table iam-table"><thead><tr><th>业务名称 / 技术键</th><th>生命周期</th><th>复核事项</th></tr></thead><tbody>
          {list.map(p=><tr key={p.key} aria-selected={p.key===row?.key} onClick={()=>choose(p.key)}><td><button className="iam-name" onClick={()=>choose(p.key)}>{p.label}</button><small>{p.key}</small></td>
            <td>{statusBadge(p.lifecycle,p.lifecycle==='在用'?'formal':'personal')}</td><td>{p.review||'—'}</td></tr>)}
          {!list.length&&<tr><td colSpan={3}>{attentionOnly?'当前仅显示需关注的条目，没有匹配结果。':'没有匹配的权限条目。'}
            {attentionOnly&&<button type="button" className="iam-link" onClick={()=>setAttention(false)}>在全部权限中搜索</button>}</td></tr>}</tbody></table></div></section>
        {row&&<aside className="iam-panel"><h3>模板影响预览</h3><p className="iam-eyebrow">{row.group}</p><h4>{row.label}</h4><code>{row.key}</code>
          <Info items={[[ '授权方式',row.explicit?'需显式授权':row.lifecycle],['实际消费者',row.consumer],['对象范围',row.scope],
            ['新模板默认授予',row.templates?.join('、')||'无']]}/><p className="iam-conclusion">{row.review||'现行模板和消费范围以服务端为准。'}</p>
          <button className="iam-link" onClick={()=>setSources(!showSources)} aria-expanded={showSources}>查看受影响的授权来源</button>
          {showSources&&<Info items={Object.entries(names).map(([key,name])=>[name,row.source_counts?.[key]||0])}/>}</aside>}</div>
    </>:tab==='模板复核'?<div className="iam-overview-grid">{Object.entries(data.templates).map(([name,keys])=>
      <section className="iam-panel" key={name}><h3>{name}</h3><p>{keys.length} 项默认操作</p><div className="iam-chips">{keys.map(key=><span key={key} className="badge" title={key}>{data.items.find(p=>p.key===key)?.label||key}</span>)}</div></section>)}</div>:
    <section className="iam-panel"><h3>权限与租户变更</h3><p className="iam-muted">本次治理入口保存的变更保留原授权及审计引用。</p>
      {data.recent_changes.length?<ul className="iam-history">{data.recent_changes.map(change=><li key={change.audit_ref}><time>{dateText(change.created_at)}</time><div>{actionName[change.operation]||change.operation}<small>审计引用 {change.audit_ref}</small></div></li>)}</ul>:<p className="iam-muted">暂无通过本入口确认的变更。</p>}
      <button className="iam-link" aria-expanded={audit} onClick={()=>setAudit(!audit)}>{audit?'收起审计记录':'查看身份审计记录'}</button>{audit&&<AuditHistory/>}</section>}
  </div></section>
}
