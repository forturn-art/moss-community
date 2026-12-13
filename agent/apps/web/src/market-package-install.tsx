import {useEffect, useRef, useState} from 'react'
import {getAccount} from './auth'
import {jfetch} from './view-request'
import {PLUGIN_MARKET} from './remote-application-navigation'
import {AssetModal} from '../../../packages/dsh-ui/react'

const path = '/api/v1/plugin-governance/cordis/market-packages'
type Ticket = {
  id:string
  name:string
  plugin_id:string
  version:string
  publisher:string
  market_origin:string
  sha256:string
  size:number
  state:'checked'|'installing'|'installed'|'unknown'|'expired'|'failed'
  operation?:'install'|'upgrade'|'rollback'
  from_version?:string
  blocked?:boolean
  permission_diff?:{retained:string[];added:string[];removed:string[];changed:string[];service_changed:boolean}
  error?:string
}
export type MarketAuthorizationPreview = Pick<Ticket,'name'|'version'|'from_version'|'operation'|'permission_diff'|'blocked'>
type Props = {
  request:(url:string,init?:RequestInit)=>Promise<any>
  disabled:boolean
  owner:string
  onInstalled:(id:string)=>void
  onPreview?:(value:MarketAuthorizationPreview|null)=>void
}
const messages:Record<string,string> = {
  market_combination_untested:'此发布版本未经当前主站版本验证，暂不能安装。',
  market_install_unavailable:'本实例尚未配置市场来源，或当前装配不可用。',
  market_package_size:'插件包超过大小限制，或文件为空。',
  market_package_format:'请选择市场下载的 .tar.gz 插件包。',
  market_package_files:'包内文件或路径未通过检查。',
  market_package_manifest:'包中缺少完整插件声明、源码或说明。',
  market_package_unsupported:'此包使用了当前安装入口未支持的插件能力。',
  market_package_incompatible:'此版本的入口、依赖或宿主版本与当前 Moss Agent 不兼容。',
  market_source_unavailable:'暂时无法向市场复核，请检查连接后重试。',
  market_release_unapproved:'市场未批准这份工件，或该版本当前已停止分发。',
  market_plugin_exists:'该版本已登记，或其来源只允许原有装配渠道更新。',
  market_issuer_unverified:'无法核实与已安装工件相同的发行来源。当前版本继续使用。',
  market_upgrade_unverified:'缺少可核对的业务动作契约，当前版本继续使用。',
  market_package_business_contract:'包内的动作或数据范围声明无效。',
  market_rollback_unverified:'回退目标缺少同一发行方的既有安装记录。',
  market_upgrade_review_required:'业务语义变化需要复核，当前版本继续使用。',
  market_install_conflict:'安装包内容与已暂存工件不一致。',
  market_install_capacity:'待确认的安装包过多，请稍后重试。',
  market_install_busy:'已有安装正在提交，请稍后读回结果。',
  market_install_stale:'装配已变化，请重新验包。',
  market_install_expired:'验包已过期，请重新选择文件。',
  market_install_new_check:'请重新验包后再安装。',
  market_install_not_found:'找不到本账号的安装回执。',
  market_install_storage:'安装存储暂不可用。',
  market_install_failed:'Cordis 未能完成安装，请读取当前装配后再验包。',
  market_install_unknown:'安装结果待核对，请检查原回执。',
}
const formatError=(error:unknown)=>{
  const code=error instanceof Error?error.message:String(error)
  return messages[code]||code
}

export function MarketPackageInstall({request,disabled,owner,onInstalled,onPreview}:Props){
  const key='dsh:market-package-install:'+owner
  const [open,setOpen]=useState(false)
  const [available,setAvailable]=useState<boolean|null>(null)
  const [maxBytes,setMaxBytes]=useState(20 * 1024 * 1024)
  const [file,setFile]=useState<File|null>(null)
  const [ticket,setTicket]=useState<Ticket|null>(null)
  const [pending,setPending]=useState('')
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const state=ticket?.state

  function report(result:Ticket){
    setTicket(result)
    if(result.state==='checked'||result.state==='installed')onPreview?.(result)
    else if(result.state==='failed'||result.state==='expired')onPreview?.(null)
    if(result.state==='checked'||result.state==='installed'||result.state==='failed'||result.state==='expired'){
      setPending('')
      try{sessionStorage.removeItem(key)}catch{}
    }
    if(result.state==='installed')onInstalled(result.plugin_id)
  }

  async function show(){
    setOpen(true)
    setError('')
    setBusy(true)
    try{
      const config=await request(path+'/config')
      setAvailable(config.available===true)
      setMaxBytes(config.max_bytes)
      const saved=sessionStorage.getItem(key)
      if(saved&&config.available){
        setPending(saved)
        report(await request(path+'/'+encodeURIComponent(saved)))
      }
    }catch(exc){setError(formatError(exc))}
    finally{setBusy(false)}
  }

  async function check(){
    if(!file||busy||pending)return
    if(file.size===0||file.size>maxBytes){
      setError(messages.market_package_size)
      return
    }
    setBusy(true)
    setError('')
    setTicket(null)
    try{
      report(await request(path,{method:'POST',headers:{'Content-Type':'application/gzip'},body:file}))
    }catch(exc){setError(formatError(exc))}
    finally{setBusy(false)}
  }

  async function install(){
    if(!ticket||ticket.state!=='checked'||busy||disabled)return
    const id=ticket.id
    setBusy(true)
    setError('')
    setPending(id)
    try{
      sessionStorage.setItem(key,id)
      report(await request(path+'/'+encodeURIComponent(id)+'/confirm',{method:'POST'}))
    }catch(exc){
      setError(formatError(exc))
      try{
        const current=await request(path+'/'+encodeURIComponent(id))
        if(current.state==='checked'){
          setPending('')
          sessionStorage.removeItem(key)
        }
        report(current)
      }catch{
        setError(messages.market_install_unknown)
      }
    }
    finally{setBusy(false)}
  }

  async function refresh(){
    const id=pending||ticket?.id
    if(!id||busy)return
    setBusy(true)
    setError('')
    try{
      const current=await request(path+'/'+encodeURIComponent(id))
      if(current.state==='checked'){
        setPending('')
        sessionStorage.removeItem(key)
      }
      report(current)
    }catch(exc){setError(formatError(exc))}
    finally{setBusy(false)}
  }

  function close(){
    if(busy)return
    setOpen(false)
    setFile(null)
    if(!pending)setTicket(null)
  }

  return <>
    <button type="button" className="btn primary" disabled={disabled} onClick={()=>void show()}>安装或更新插件</button>
    {open&&<AssetModal title="安装或更新市场插件" onClose={close}>
      <div className="pg-panel" aria-busy={busy}>
        {available===true&&!pending&&state!=='installed'&&<>
          <label htmlFor="market-package-file">市场插件包</label>
          <input id="market-package-file" className="cfg-input" type="file" accept=".tar.gz,.tgz,application/gzip"
            disabled={busy} onChange={event=>{setFile(event.target.files?.[0]||null);setTicket(null);onPreview?.(null);setError('')}}/>
          <p className="muted">上传市场下载的原包，最多 {Math.floor(maxBytes/1024/1024)} MiB。</p>
          <div className="pg-actions"><button type="button" className="btn" disabled={!file||busy} onClick={()=>void check()}>验包</button></div>
        </>}
        {available===false&&<p role="status">{messages.market_install_unavailable}</p>}
        {ticket&&<div className="pg-panel">
          <h4>{ticket.name} · v{ticket.version}</h4>
          <p>插件标识 {ticket.plugin_id} · 发布者 {ticket.publisher||'市场已认证'}</p>
          <p className="cordis-runtime-meta" style={{overflowWrap:'anywhere'}}>SHA256 {ticket.sha256}</p>
          {ticket.from_version&&<p>当前版本 {ticket.from_version} → 候选版本 {ticket.version}</p>}
          {ticket.permission_diff&&ticket.operation!=='install'&&<dl>{([
            ['继续沿用',ticket.permission_diff.retained],['新增，默认关闭',ticket.permission_diff.added],
            ['立即收回',ticket.permission_diff.removed],['语义变化，暂缓更新',ticket.permission_diff.changed],
          ] as [string,string[]][]).map(([name,items])=>items.length>0&&<div key={name}><dt>{name}</dt><dd>{items.join('、')}</dd></div>)}</dl>}
          {ticket.blocked&&<p role="alert">{messages.market_upgrade_review_required}</p>}
          {state==='checked'&&!ticket.blocked&&<p role="status">{ticket.operation==='install'?'验包通过。安装后保持停用，可在插件装配中启用。':'验包通过，确认后由 Cordis 切换版本。'}</p>}
          {state==='installed'&&<p role="status">工件已采用，可在插件装配查看运行状态。</p>}
          {state==='expired'&&<p role="status">{messages.market_install_expired}</p>}
          {state==='failed'&&<p role="alert">{messages[ticket.error||'']||messages.market_install_failed}</p>}
        </div>}
        {busy&&<p role="status">{pending?'正在读取或提交安装…':'正在处理…'}</p>}
        {!busy&&(pending||state==='unknown'||state==='installing')&&<p role="status">{messages.market_install_unknown}</p>}
        {error&&<p role="alert" className="asset-notice asset-error">{error}</p>}
        <div className="pg-actions">
          <button type="button" className="btn" disabled={busy} onClick={close}>{state==='installed'?'完成':'关闭'}</button>
          {state==='checked'&&!ticket?.blocked&&!pending&&<button type="button" className="btn primary" disabled={busy||disabled} onClick={()=>void install()}>{ticket?.operation==='upgrade'?'确认升级':ticket?.operation==='rollback'?'确认回退':'确认安装'}</button>}
          {!!pending&&<button type="button" className="btn" disabled={busy} onClick={()=>void refresh()}>读取安装结果</button>}
        </div>
      </div>
    </AssetModal>}
  </>
}


export function MarketReleasePage({plugin,release,sha}:{plugin:string;release:string;sha:string}) {
  const [ticket,setTicket]=useState<Ticket|null>(null)
  const [notice,setNotice]=useState('')
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(true)
  const [retry,setRetry]=useState(0)
  const account=getAccount()
  const key=JSON.stringify(['market-install',account?.tenant_id,account?.id,plugin,release,sha])
  const prepared=useRef<{key:string;promise:Promise<any>}|null>(null)
  useEffect(()=>{
    let active=true
    async function prepare(){
      if(!/^[a-z][a-z0-9_-]{1,63}$/.test(plugin)||!/^\d{1,12}$/.test(release)||!/^[a-f0-9]{64}$/.test(sha))throw Error('无效的市场版本链接。')
      const saved=sessionStorage.getItem(key)
      if(saved)return jfetch(path+'/'+encodeURIComponent(saved),{cache:'no-store'})
      return jfetch(path+'/releases/'+plugin+'/'+release+'?sha256='+sha,{method:'POST'})
    }
    const attempt=key+':'+retry
    if(prepared.current?.key!==attempt)prepared.current={key:attempt,promise:prepare()}
    setBusy(true);setError('')
    prepared.current.promise.then(result=>{
      if(!active)return
      if(result.state==='host_managed')setNotice('主站已装配 '+result.name+'，当前版本 '+result.version+'（主站管理），市场版本 '+result.requested_version+'。')
      else if(result.state==='present')setNotice('已安装 '+result.name+' '+result.version)
      else {
        setTicket(result)
        if(result.state==='expired'||result.state==='failed')sessionStorage.removeItem(key)
      }
    }).catch(e=>{if(active)setError(formatError(e))}).finally(()=>{if(active)setBusy(false)})
    return ()=>{active=false}
  },[key,plugin,release,sha,retry])
  async function install(){
    if(!ticket||busy)return
    setBusy(true);setError('')
    try{
      sessionStorage.setItem(key,ticket.id)
      const result=await jfetch(path+'/'+ticket.id+'/confirm',{method:'POST'})
      setTicket(result)
      if(result.state==='failed'||result.state==='expired')sessionStorage.removeItem(key)
    }catch(e){setError(formatError(e))}
    finally{setBusy(false)}
  }
  return <main className="card" style={{maxWidth:580,margin:'10vh auto',padding:24}}>
    <a className="btn" href={PLUGIN_MARKET.href}>返回插件市场</a>
    <h1>{ticket?.name||'插件安装'}</h1>
    {busy&&<p role="status">正在核对主站装配…</p>}
    {notice&&<p role="status">{notice}</p>}
    {ticket&&<><p>版本 {ticket.version} · {ticket.publisher}</p>
      {ticket.state==='checked'&&!ticket.blocked&&<><p>已核对市场发布版本。安装后可在插件装配中启用。</p><button className="btn primary" disabled={busy} onClick={()=>void install()}>{ticket.operation==='rollback'?'确认回退':ticket.operation==='upgrade'?'确认升级':'确认安装'}</button></>}
      {ticket.blocked&&<p role="alert">{messages.market_upgrade_review_required}</p>}
      {ticket.state==='installed'&&<p role="status">已安装 {ticket.name} {ticket.version}</p>}
      {['unknown','installing','expired','failed'].includes(ticket.state)&&<p role="status">{messages[ticket.error||'market_install_'+ticket.state]||messages.market_install_unknown}</p>}
    </>}
    {error&&<p role="alert">{error}</p>}
    {!busy&&(error||ticket&&['unknown','installing','expired','failed'].includes(ticket.state))&&<button className="btn" onClick={()=>setRetry(value=>value+1)}>重新核对</button>}
  </main>
}
