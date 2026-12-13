import { useCallback, useEffect, useMemo, useState } from 'react'
import { ErrorBanner } from '../../../packages/dsh-ui/react'
import { getAccount } from './auth'
import {useDraftReport, type DraftLeaveGuard} from './plugin-draft'
import './platforms-page.css'

type Site = {id:string; label:string; description:string; state:'current'|'bound'|'public'|'unbound'|'unconfigured'; url:string|null; roles:string[]}
type ManagedSite = {id:string; label:string; roles:string[]}
export type PlatformDirectory = {platforms:Site[]; managed_clients:ManagedSite[]; tenant:string; org:string|null; member:string}
type Member = {id:string; name:string; username:string; tenant:string}
type Binding = {revision:number; local_subject:string|null; roles:string[]}
const roles:Record<string,string> = {'market:publish':'发布本人的版本','market:review':'审核市场版本','fde:admin':'服务台管理','asset:read':'使用数据产品','asset:manage':'管理数据产品'}
async function read<T>(url:string, init:RequestInit={}):Promise<T> {
  const r = await fetch(url,{...init,credentials:'same-origin'})
  const data = await r.json()
  if (!r.ok) throw new Error(({binding_revision_conflict:'授权已被其他人修改，请重新选择成员后核对。',site_account_already_bound:'这个站点账号已与其他成员绑定。',access_denied:'当前账号没有这项管理权限。',identity_service_unconfigured:'统一身份服务配置不可用。',verified_site_email_required:'请输入数据目录中已核对的完整账号邮箱。'} as Record<string,string>)[data.error] || '读取或保存失败，请重试。')
  return data as T
}
export type PlatformDirectoryState = {data:PlatformDirectory|null; error:string; retry:()=>void}

export function usePlatformDirectory(owner:string|null):PlatformDirectoryState {
  const [attempt,setAttempt]=useState(0)
  const retry=useCallback(()=>setAttempt(value=>value+1),[])
  const request=useMemo(()=>({owner,attempt}),[owner,attempt])
  const [result,setResult]=useState<{request:typeof request;data:PlatformDirectory|null;error:string}|null>(null)
  useEffect(()=>{
    if(!request.owner)return
    const controller=new AbortController()
    read<PlatformDirectory>('/api/v1/me/platforms',{signal:controller.signal,cache:'no-store'})
      .then(data=>{if(!controller.signal.aborted)setResult({request,data,error:''})})
      .catch(error=>{if(!controller.signal.aborted)setResult({request,data:null,error:error.message})})
    return ()=>controller.abort()
  },[request])
  const current=owner&&result?.request===request?result:null
  return {data:current?.data??null,error:current?.error??'',retry}
}

export function SiteResponsibilities({directory,draftGuard}:{directory:PlatformDirectoryState;draftGuard:DraftLeaveGuard}) {
  const {data,error,retry}=directory
  if(error)return <ErrorBanner>{error} <button className="btn sm" onClick={retry}>重试</button></ErrorBanner>
  if(!data)return <p role="status">正在读取站点职责…</p>
  const assigned=data.platforms.filter(site=>site.state==='bound')
  return <div className="iam-site-responsibilities">
    <section aria-label="本人站点职责">
      <h2>本人站点职责</h2>
      <p>{[data.member,data.tenant,data.org].filter(Boolean).join(' · ')}</p>
      {assigned.length?<dl>{assigned.map(site=><div key={site.id}><dt>{site.label}</dt>
        <dd>{site.roles.length?site.roles.map(role=>roles[role]||role).join('、'):'已关联账号，暂无额外职责'}</dd></div>)}</dl>
        :<p>当前账号暂无已关联的外部站点职责。</p>}
    </section>
    {data.managed_clients.length>0&&<BindingEditor key={JSON.stringify(data.managed_clients)} sites={data.managed_clients} draftGuard={draftGuard}
      onSaved={account=>{if(account===getAccount()?.id)retry()}}/>}
  </div>
}

const siteLeavePrompt = {
  title:'站点职责尚未保存',message:'离开后会丢失尚未保存的站点职责更改。',
  cancelText:'继续编辑',okText:'放弃并离开',danger:true,
}

function BindingEditor({sites,onSaved,draftGuard}:{sites:ManagedSite[];onSaved:(account:string)=>void;draftGuard:DraftLeaveGuard}) {
  const [site,setSite]=useState(sites[0].id),[query,setQuery]=useState(''),[members,setMembers]=useState<Member[]>([])
  const [member,setMember]=useState<Member|null>(null),[binding,setBinding]=useState<Binding|null>(null)
  const [subject,setSubject]=useState(''),[selected,setSelected]=useState<string[]>([]),[status,setStatus]=useState('')
  const [busy,setBusy]=useState(false),[more,setMore]=useState(false)
  const account=member?.id||''
  const base='/api/v1/identity/clients/'+encodeURIComponent(site)
  const dirty=!!binding&&(subject!==(binding.local_subject||'') ||
    selected.length!==binding.roles.length || selected.some(role=>!binding.roles.includes(role)))
  useDraftReport(dirty,draftGuard.setDirty,undefined,siteLeavePrompt)
  const choices=member&&!members.some(row=>row.id===account)?[member,...members]:members
  useEffect(()=>{
    const c=new AbortController();setMembers([]);setMore(false)
    const timer=setTimeout(()=>{void read<{members:Member[],more:boolean}>(base+'/members?q='+encodeURIComponent(query),{signal:c.signal})
      .then(r=>{if(!c.signal.aborted){setMembers(r.members);setMore(r.more)}}).catch(e=>{if(!c.signal.aborted)setStatus(e.message)})},150)
    return ()=>{clearTimeout(timer);c.abort()}
  },[base,query])
  const path=base+'/accounts/'+encodeURIComponent(account)
  useEffect(()=>{
    const c=new AbortController();setBinding(null);setStatus('');setSubject('');setSelected([])
    if(account) void read<{binding:Binding}>(path,{signal:c.signal}).then(r=>{if(!c.signal.aborted){setBinding(r.binding);setSubject(r.binding.local_subject||'');setSelected(r.binding.roles)}})
      .catch(e=>{if(!c.signal.aborted)setStatus(e.message)})
    return ()=>c.abort()
  },[path,account])
  async function save(revoke:boolean) {
    if(!binding||busy)return
    setBusy(true);setStatus('')
    try {
      const r=await read<Binding>(path,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({local_subject:revoke?null:subject.trim(),roles:revoke?[]:selected,expected_revision:binding.revision})})
      setBinding(r);setSubject(r.local_subject||'');setSelected(r.roles);setStatus(revoke?'已撤回关联及本站授权。':'已保存账号关联与本站职责。');onSaved(account)
    } catch(e){setStatus(e instanceof Error?e.message:'保存失败。')} finally{setBusy(false)}
  }
  const siteDetails=sites.find(s=>s.id===site)!
  return <section className="sso-binding"><h2>站点职责委派</h2><fieldset disabled={busy}>
    <label>管理平台<select value={site} onChange={e=>{
      const next=e.target.value
      void draftGuard.leave(()=>{setBinding(null);setMember(null);setMembers([]);setSite(next)})
    }}>{sites.map(s=><option key={s.id} value={s.id}>{s.label}</option>)}</select></label>
    <label>查找成员<input value={query} onChange={e=>setQuery(e.target.value)} placeholder="姓名、登录名或账号 ID"/></label>
    <label>成员<select value={account} onChange={e=>{
      const next=choices.find(row=>row.id===e.target.value)??null
      void draftGuard.leave(()=>{setBinding(null);setMember(next)})
    }}><option value="">选择成员</option>{choices.map(m=><option key={m.id} value={m.id}>{m.name} · {m.username} · {m.tenant}</option>)}</select></label>
    {more && <p>还有更多成员，请输入姓名或登录名缩小范围。</p>}
    {binding && <><label>已核对的站点账号标识<input value={subject} maxLength={240} onChange={e=>setSubject(e.target.value)} placeholder="由该站点负责人核实的唯一标识"/></label>
      {siteDetails.roles.map(r=><label className="sso-check" key={r}><input type="checkbox" checked={selected.includes(r)} onChange={e=>setSelected(e.target.checked?[...selected,r]:selected.filter(v=>v!==r))}/>{roles[r]||r}</label>)}
      <div><button disabled={!subject.trim()} onClick={()=>void save(false)}>保存授权</button>{binding.local_subject && <button onClick={()=>void save(true)}>撤回本站授权</button>}</div></>}
    </fieldset>{status && <p role="status">{status}</p>}</section>
}
