import { useEffect, useRef, useState, type FormEvent } from 'react'
import { API, jfetch } from './view-request'
import { useDialog } from './dialog'
import { BrandLogo } from './BrandLogo'
import './account-admin.css'

export type MemberInvitation = {token:string;expires_at:string}

export function InvitationLink({invitation,done}:{invitation:MemberInvitation;done?:()=>void}) {
  const ref=useRef<HTMLInputElement>(null),[notice,setNotice]=useState('')
  const link = new URL(window.location.pathname, window.location.origin)
  link.hash = 'join='+encodeURIComponent(invitation.token)
  const copy=async()=>{
    try{await navigator.clipboard.writeText(link.href);setNotice('邀请链接已复制')}
    catch{ref.current?.select();setNotice('链接已选中，可手动复制')}
  }
  return <section className="iam-panel iam-invite"><h3>成员邀请已生成</h3>
    <p>将链接交给受邀成员，由本人设置 APP 密码。有效期至 {new Date(invitation.expires_at).toLocaleString()}。</p>
    <label>一次性邀请链接<input ref={ref} className="cfg-input" readOnly value={link.href} onFocus={e=>e.currentTarget.select()}/></label>
    <div className="iam-actions"><button className="btn primary" onClick={copy}>复制邀请链接</button>{done&&<button className="btn" onClick={done}>完成</button>}</div>
    {notice&&<p role="status">{notice}</p>}</section>
}

export function MemberInvitationControl({accountId}:{accountId:string}) {
  const [state,setState]=useState<{state:string;revision:number;expires_at?:string}|null>(null)
  const [error,setError]=useState(''),[link,setLink]=useState<MemberInvitation|null>(null)
  const [busy,setBusy]=useState(false),[attempt,retry]=useState(0)
  const {confirm}=useDialog()
  const path=API+'/accounts/'+encodeURIComponent(accountId)+'/invitation'
  useEffect(()=>{
    const c=new AbortController()
    jfetch(path,{signal:c.signal,cache:'no-store'}).then(value=>{if(!c.signal.aborted)setState(value)})
      .catch(e=>{if(!c.signal.aborted)setError(String(e))})
    return ()=>c.abort()
  },[path,attempt])
  const change=async(kind:'reissue'|'revoke')=>{
    if(!state||busy)return
    if(!await confirm({title:kind==='reissue'?'重新生成成员邀请':'撤销成员邀请',message:'原邀请链接将立即失效。',danger:kind==='revoke'}))return
    setBusy(true);setError('');setLink(null)
    try{
      const result=await jfetch(path+'/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({expected_revision:state.revision})})
      if(kind==='reissue')setLink(result)
    }catch(e){setError(String(e))}finally{setBusy(false);retry(v=>v+1)}
  }
  if(!state||state.state==='none')return error?<p className="account-error" role="alert">邀请状态读取失败 {error}</p>:null
  const editable=['pending','revoked','expired'].includes(state.state)
  return <div className="iam-invite"><h4>成员邀请</h4><p>{({pending:'等待成员设置密码',revoked:'已撤销',accepted:'成员已设置密码',closed:'邀请已失效',expired:'邀请已过期'} as Record<string,string>)[state.state]}</p>
    {error&&<p role="alert" className="account-error">{error}</p>}
    {editable&&<div className="iam-actions"><button className="btn sm" disabled={busy} onClick={()=>change('reissue')}>生成新邀请</button>
      {state.state==='pending'&&<button className="btn sm danger" disabled={busy} onClick={()=>change('revoke')}>撤销邀请</button>}</div>}
    {link&&<InvitationLink invitation={link} done={()=>setLink(null)}/>}</div>
}

export function AccountInvitationPage({token,onDone}:{token:string;onDone:()=>void}) {
  const [password,setPassword]=useState(''),[repeat,setRepeat]=useState(''),[user,setUser]=useState('')
  const [error,setError]=useState(''),[busy,setBusy]=useState(false)
  const submit=async(e:FormEvent)=>{
    e.preventDefault()
    if(busy)return
    if(!password||password!==repeat){setError('请确保两次输入的密码一致。');return}
    setBusy(true);setError('')
    try{
      const response=await fetch(API+'/auth/member-invitations/redeem',{method:'POST',cache:'no-store',credentials:'omit',
        referrerPolicy:'no-referrer',headers:{'Content-Type':'application/json'},body:JSON.stringify({token,password})})
      const result=await response.json()
      if(!response.ok||result.ok!==true)throw Error(typeof result.detail==='string'?result.detail:'邀请暂时无法使用')
      setPassword('');setRepeat('');setUser(result.username)
    }catch(e){setError(e instanceof Error?e.message:'邀请暂时无法使用')}finally{setBusy(false)}
  }
  return <main className="iam-join"><section className="iam-panel"><p><BrandLogo height={22} /></p><h1>{user?'账号已开通':'接受成员邀请'}</h1>
    {user?<><p>登录账号为 {user}。可使用刚设置的密码登录。</p><button className="btn primary" onClick={onDone}>前往 APP 登录</button></>:
      <form onSubmit={submit}><p>设置自己的密码后，可使用受邀账号登录。</p>
        <label>设置密码<input className="cfg-input" type="password" autoComplete="new-password" maxLength={256} required value={password} onChange={e=>setPassword(e.target.value)}/></label>
        <label>确认密码<input className="cfg-input" type="password" autoComplete="new-password" maxLength={256} required value={repeat} onChange={e=>setRepeat(e.target.value)}/></label>
        {error&&<p className="account-error" role="alert">{error}</p>}
        <div className="iam-actions"><button className="btn primary" disabled={busy} type="submit">{busy?'正在开通…':'设置密码并开通'}</button>
          <button className="btn" type="button" onClick={onDone}>返回登录</button></div></form>}
  </section></main>
}
