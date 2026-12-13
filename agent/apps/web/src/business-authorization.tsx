import {useCallback, useEffect, useRef, useState} from 'react'
import {PageHeading} from '../../../packages/dsh-ui/react'
import {getAccount} from './auth'
import {jfetch} from './view-request'
import {MarketPackageInstall, type MarketAuthorizationPreview} from './market-package-install'
import {useDraftReport, type DraftLeaveGuard} from './plugin-draft'
import type {ConfirmOpts} from './dialog'
import './account-admin.css'
import './business-authorization.css'

type Entity = {id:string;name:string}
type Grant = {kind:string; subject:string; decision:string; objects:string[]|null; recipients:string[]}
type MemberScope = {recipient:string|null; objects:string[]|null; excluded_objects:string[]}
type Action = {
  id:string; label:string; effect:string; granularity:string; purpose:string; recipient:string
  resource:string; authority:string; digest:string; grants:Grant[]; delegable:Grant|null
  member_decision?:{allowed:boolean; reason:string; scopes:MemberScope[]}
}
type Service = {key:string; label:string; enabled:boolean; legacy:boolean; revision:number; providers:string[]; actions:Action[]; data_scope_status:string}
type Directory = {tenant_id:string; services:Service[]; organizations:Entity[]; members:Entity[]; platform_admin:boolean}
type Props = {tenantId?:string|null; accountId?:string|null; orgId?:string; fullPage?:boolean; draftGuard?:DraftLeaveGuard}
type GrantFields = {decision:string; objects:string; recipient:string}
type GrantDraft = GrantFields & {revision:number}
const discardAuthorization:ConfirmOpts = {
  title:'授权更改尚未保存',
  message:'离开后会丢失尚未保存的授权更改。',
  cancelText:'继续编辑',
  okText:'放弃并离开',
  danger:true,
}
const reasons:Record<string,string> = {
  service_disabled:'租户服务未开通', personal_exclusion:'个人排除', organization_exclusion:'组织排除',
  combined_grant:'组织与个人共同授予', personal_grant:'个人单独授予', organization_grant:'组织默认授予', equivalent_organization_asset:'原组织资源分配沿用',
  action_or_scope_required:'尚未授予该动作或范围', account_disabled:'成员或租户已停用',
}
const messages:Record<string,string> = {
  business_policy_changed:'其他管理员已修改授权，请刷新后重试。', business_delegation_required:'当前账号没有委派此动作的权限。',
  business_delegation_scope:'授权范围超出可委派范围。',business_recipient_required:'请指定接收方。',business_object_scope_required:'请指定对象范围。',
}
const grains:Record<string,string> = {summary:'机构汇总', 'unmatched-charge-line':'未关联收费行', 'patient-detail':'患者明细', 'source-record':'来源记录', product:'数据产品'}
const purposes:Record<string,string> = {'fee-reconciliation':'费用对账','monthly-analysis':'月度分析','case-review':'个案复核','settlement-trace':'结算追溯','official-submission':'正式报送','source-adoption':'来源导入','product-administration':'产品治理'}
const labels:Record<string,string> = {org:'组织',account:'成员',delegation:'租户管理员可委派'}
const split=(value:string)=>value.trim().split(/[\s,，]+/).filter(Boolean)

export function BusinessAuthorization({tenantId,accountId,orgId,fullPage,draftGuard}:Props) {
  const tenant=tenantId||getAccount()?.tenant_id||''
  const standalone=fullPage??(!tenantId&&!accountId)
  const directory=<BusinessDirectory key={JSON.stringify([tenant,accountId,orgId])} tenant={tenant} accountId={accountId||undefined} orgId={orgId} standalone={standalone} draftGuard={draftGuard}/>
  return standalone?<section className="view account-admin admin-page business-auth-page"><div className="detail admin-content">{directory}</div></section>:directory
}

function BusinessDirectory({tenant,accountId,orgId,standalone,draftGuard}:{tenant:string;accountId?:string;orgId?:string;standalone:boolean;draftGuard?:DraftLeaveGuard}) {
  const [data,setData]=useState<Directory|null>(null)
  const [serviceId,setService]=useState('')
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const [saving,setSaving]=useState(false)
  const [preview,setPreview]=useState<MarketAuthorizationPreview|null>(null)
  const [drafts,setDrafts]=useState<Record<string,GrantDraft>>({})
  const discard=()=>setDrafts({})
  useDraftReport(Object.keys(drafts).length>0,draftGuard?.setDirty,discard,discardAuthorization)
  const leave=(next:()=>void)=>{
    if(draftGuard)void draftGuard.leave(next)
    else next()
  }
  const setDraft=(action:string,draft:GrantDraft|null)=>{
    setDrafts(previous=>{
      if(draft)return {...previous,[action]:draft}
      if(!Object.prototype.hasOwnProperty.call(previous,action))return previous
      const remaining={...previous}
      delete remaining[action]
      return remaining
    })
  }
  const active=useRef(true)
  const writeInFlight=useRef(false)
  const base='/api/v1/business-authorization/tenants/'+encodeURIComponent(tenant)
  const refresh=useCallback(async(signal?:AbortSignal)=>{
    if(!tenant)return
    const value:Directory=await jfetch(base+(accountId?'?account_id='+encodeURIComponent(accountId):''),{cache:'no-store',signal})
    if(active.current&&!signal?.aborted){setData(value);setService(old=>value.services.some(s=>s.key===old)?old:(value.services.find(service=>service.enabled)?.key||value.services[0]?.key||''))}
  },[base,tenant,accountId])
  useEffect(()=>{
    const controller=new AbortController()
    active.current=true
    void refresh(controller.signal).catch(e=>{if(!controller.signal.aborted)setError(e.message)})
    return ()=>{active.current=false;controller.abort()}
  },[refresh])
  const selected=data?.services.find(s=>s.key===serviceId)
  async function save(change:Record<string,unknown>, actionId?:string) {
    if(!selected||writeInFlight.current)return
    writeInFlight.current=true
    setSaving(true);setError('');setNotice('')
    try {
      const draft = actionId ? drafts[actionId] : undefined
      await jfetch(base+'/services/'+encodeURIComponent(selected.key),{method:'PUT',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({expected_revision:draft?.revision ?? selected.revision,...change})})
      if(active.current&&actionId)setDraft(actionId,null)
      await refresh()
      if(active.current)setNotice('已保存，新的调用按当前授权执行。')
    } catch(e) {
      if(active.current){const code=e instanceof Error?e.message:String(e);setError(messages[code]||code)}
    } finally {writeInFlight.current=false;if(active.current)setSaving(false)}
  }
  const reload=<button type="button" className="btn sm" disabled={saving} onClick={()=>leave(()=>{setError('');void refresh().catch(e=>setError(e.message))})}>刷新</button>
  const installer=data?.platform_admin&&!accountId&&<MarketPackageInstall owner={String(getAccount()?.id||'')+':'+tenant}
    request={jfetch} disabled={saving} onPreview={setPreview} onInstalled={()=>{void refresh().catch(e=>setError(e.message))}}/>
  return <section className="business-auth" aria-label="业务授权" aria-busy={saving}>
    {standalone?<PageHeading variant="admin"><div><h2>{accountId?'成员的业务动作与数据范围':'业务授权与插件升级'}</h2></div>{reload}</PageHeading>
      :<header><h3>{accountId?'成员的业务动作':'业务授权与插件升级'}</h3><div className="business-auth-actions">{installer}{reload}</div></header>}
    {error&&<p className="asset-notice asset-error" role="alert">{error}</p>}
    {notice&&<p role="status">{notice}</p>}
    {!data&&!error&&<p role="status">正在读取租户服务…</p>}
    {data&&!data.services.length&&<><p>当前没有已登记的业务服务。</p>{standalone&&installer}</>}
    {selected&&data&&<div className={standalone&&installer?'business-auth-columns':undefined}><div className={standalone?'business-auth-panel':undefined}>
      {standalone&&!accountId&&<h3>业务动作与数据范围</h3>}
      <div className="business-auth-service">
        <label>业务服务<select value={serviceId} disabled={saving} onChange={e=>{const next=e.target.value;leave(()=>{setService(next);setNotice('')})}}>
          {data.services.map(s=><option value={s.key} key={s.key}>{s.label}</option>)}</select></label>
        <strong className={'business-auth-badge'+(selected.enabled?' enabled':'')}>{selected.enabled?'已开通':'未开通'}</strong>
        {data.platform_admin&&!accountId&&<button className="btn sm" disabled={saving} onClick={()=>void save({kind:'service',enabled:!selected.enabled})}>
          {selected.enabled?'停用租户服务':'开通租户服务'}</button>}
      </div>
      {!selected.enabled?<p className="muted">本租户尚未开通此服务。</p>:<>
      <p className="muted">{selected.legacy?'服务沿用已有组织的正式资源分配。':''}{selected.data_scope_status}。</p>
      <div className="business-auth-list">
        {selected.actions.map(a=><AuthorizationAction key={[selected.key,a.id].join('/')} action={a} data={data}
          accountId={accountId} orgId={orgId} saving={saving} draft={drafts[a.id]} revision={selected.revision}
          save={change=>save(change,a.id)} onDraft={draft=>setDraft(a.id,draft)} leave={leave}/>)}
      </div></>}
    </div>
      {standalone&&installer&&<aside className="business-auth-panel business-auth-upgrade">
        <h3>升级影响预览</h3>
        {preview?<div className="business-auth-preview" aria-live="polite">
          <strong>{preview.name}</strong><p>{preview.from_version?'当前 '+preview.from_version+' → 候选 '+preview.version:'候选版本 '+preview.version}</p>
          {preview.permission_diff&&<dl>{([
            ['继续沿用',preview.permission_diff.retained],['新增，默认关闭',preview.permission_diff.added],
            ['立即收回',preview.permission_diff.removed],['需要单独复核',preview.permission_diff.changed],
          ] as [string,string[]][]).filter(([,actions])=>actions.length).map(([label,actions])=><div key={label}><dt>{label}</dt><dd>{actions.join('、')}</dd></div>)}</dl>}
          {preview.blocked&&<p>此版本需要单独复核，当前版本继续使用。</p>}
        </div>:<p>选择市场插件包，先核对版本和授权差异，再决定是否更新。</p>}
        {installer}
        <dl className="business-auth-rules"><div><dt>等价更新</dt><dd>沿用当前有效授权</dd></div>
          <div><dt>新增业务动作</dt><dd>默认关闭</dd></div><div><dt>撤回或缩小授权</dt><dd>按最新授权执行</dd></div></dl>
      </aside>}
    </div>}
  </section>
}

function AuthorizationAction({action:a,data,accountId,orgId,saving,save,draft,revision,onDraft,leave}:{
  action:Action;data:Directory;accountId?:string;orgId?:string;saving:boolean
  save:(v:Record<string,unknown>)=>Promise<void>;draft?:GrantDraft;revision:number
  onDraft:(draft:GrantDraft|null)=>void;leave:(next:()=>void)=>void
}) {
  const [kind,setKind]=useState(accountId?'account':'org')
  const [subject,setSubject]=useState(accountId||data.organizations.find(org=>org.id===orgId)?.id||data.organizations[0]?.id||'')
  const groups=kind==='org'?data.organizations:data.members
  const target=kind==='delegation'?data.tenant_id:subject
  const active=kind==='delegation'?a.delegable:a.grants.find(g=>g.kind===kind&&g.subject===target)
  const initial:GrantFields={decision:active?.decision||'allow',objects:active?.objects?.join(', ')||'',recipient:active?.recipients.join(', ')||''}
  const fields=draft ?? initial
  const {decision,objects,recipient}=fields
  function edit(field:keyof GrantFields,value:string) {
    const next={...fields,[field]:value}
    const changed=next.decision!==initial.decision || next.objects!==initial.objects || next.recipient!==initial.recipient
    onDraft(changed?{...next,revision:draft?.revision??revision}:null)
  }
  const existing=a.grants.filter(g=>g.kind!=='delegation')
  const lookup=(g:Grant)=>(g.kind==='org'?data.organizations:data.members).find(x=>x.id===g.subject)?.name||g.subject
  const canWrite=data.platform_admin||!!a.delegable
  const outcome=a.member_decision
  const displayed=outcome?(outcome.allowed?'已获动作权限':'未获动作权限'):(existing.length?existing.length+' 项分配':'尚无单独分配')
  function selectKind(v:string) {
    setKind(v);setSubject(v==='org'?data.organizations[0]?.id||'':v==='account'?data.members[0]?.id||'':data.tenant_id)
  }
  return <details><summary><span><strong>{a.label}</strong><small>{grains[a.granularity]||a.granularity} · {purposes[a.purpose]||a.purpose}</small></span><span className="business-auth-state">{displayed}</span></summary>
    <div className="business-auth-content">
      {outcome&&<p>授权依据　{reasons[outcome.reason]||outcome.reason}</p>}
      {outcome?.scopes?.map(scope=><p key={scope.recipient||'self'}>APP 有效对象　{scope.objects?.join('、')||'数据所有方允许的对象'}
        {scope.excluded_objects.length>0?'（排除 '+scope.excluded_objects.join('、')+'）':''}{scope.recipient?' · 接收方 '+scope.recipient:''}</p>)}
      <p>数据产品　<code>{a.resource}</code>{a.recipient==='designated'?'　·　仅指定接收方':''}</p>
      {existing.map(g=><p key={g.kind+g.subject}>{labels[g.kind]} {lookup(g)} · {g.decision==='deny'?'排除':'允许'} · {g.objects?.join('、')||'数据所有方允许的对象'}{g.recipients.length?' · '+g.recipients.join('、'):''}</p>)}
      {a.delegable&&<p>管理员可委派　{a.delegable.objects?.join('、')||'数据所有方允许的对象'}{a.delegable.recipients.length?' · '+a.delegable.recipients.join('、'):''}</p>}
      {canWrite&&<form onSubmit={e=>{e.preventDefault();void save({kind,subject:target,decision,action:a.id,semantic:a.digest,
        objects:decision==='clear'?null:(split(objects).length?split(objects):null),recipients:decision==='clear'?[]:split(recipient)})}}>
        <label>授权对象<select disabled={!!accountId||saving} value={kind} onChange={e=>{const next=e.target.value;leave(()=>selectKind(next))}}>
          <option value="org">组织默认</option><option value="account">成员例外</option>
          {data.platform_admin&&<option value="delegation">可委派给租户管理员</option>}</select></label>
        {kind!=='delegation'&&<label>{labels[kind]}<select disabled={!!accountId||saving} value={subject} onChange={e=>{const next=e.target.value;leave(()=>setSubject(next))}}>
          {groups.map(g=><option key={g.id} value={g.id}>{g.name}</option>)}</select></label>}
        <label>处理方式<select value={decision} disabled={saving} onChange={e=>edit('decision',e.target.value)}><option value="allow">授予</option>
          {kind!=='delegation'&&<option value="deny">明确排除</option>}<option value="clear">清除这项设置</option></select></label>
        {decision!=='clear'&&<label>限用对象编号<input disabled={saving} value={objects} onChange={e=>edit('objects',e.target.value)} placeholder="留空沿用数据所有方范围，多个编号用逗号分开"/></label>}
        {decision!=='clear'&&a.recipient==='designated'&&<label>指定接收方编号<input required={decision==='allow'} disabled={saving} value={recipient} onChange={e=>edit('recipient',e.target.value)} placeholder="多个编号用逗号分开"/></label>}
        <button className="btn sm" type="submit" disabled={saving||!target||(decision==='clear'&&!active&&kind!=='delegation')}>保存授权</button>
      </form>}
    </div>
  </details>
}
