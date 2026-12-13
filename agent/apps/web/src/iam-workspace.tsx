import {useEffect, useRef, useState} from 'react'
import {TenantView, UserView, type IamSubject, type UserDirectoryTab} from './admin'
import {canAccessAdmin, canManageAccounts, canManageGroups, getAccount, hasPermission} from './auth'
import {BusinessAuthorization} from './business-authorization'
import {canViewBusiness, PermissionCatalogView, type MemberDetailTab, type PermissionCatalogTab, type TenantDetailTab, type TenantDirectoryFilters} from './iam-admin'
import {SiteResponsibilities, type PlatformDirectoryState} from './platforms-page'
import {API, jfetch} from './view-request'
import type {DraftLeaveGuard} from './plugin-draft'

type Page = 'tenant'|'authorization'
type Section = 'users'|'business'|'catalog'|'sites'|null
type Props = {
  page:Page; section:string|null; onSection:(section:string|null)=>void;
  onNavigate:(page:Page,section:string|null)=>void; platformDirectory:PlatformDirectoryState
  draftGuard:DraftLeaveGuard
}
type Position = {
  subject:IamSubject;detailId:string|null;detailTab?:TenantDetailTab
  usersTabs?:Partial<Record<Page,UserDirectoryTab>>;memberTab?:MemberDetailTab;catalogTab?:PermissionCatalogTab
  directoryFilters?:TenantDirectoryFilters;directoryScroll?:number
}
type DetailKind = 'tenant'|'member'
type SectionOption = {key:Section; label:string}

export function IamWorkspace(props:Props) {
  const actor=getAccount()
  if(!actor||!canAccessAdmin())return null
  const owner=JSON.stringify([actor.tenant_id,actor.id])
  return <WorkspaceBody key={owner} {...props} owner={owner} ownTenant={actor.tenant_id}/>
}

function WorkspaceBody({page,section,onSection,onNavigate,platformDirectory,draftGuard,owner,ownTenant}:Props & {owner:string;ownTenant:string}) {
  const [position,setPosition]=useState<Position>(()=>{
    const saved=window.history.state?.dshIamContext
    return saved?.owner===owner && typeof saved.position?.subject?.tenantId==='string'
      ? saved.position : {subject:{tenantId:ownTenant},detailId:null}
  })
  const [editMember,setEditMember]=useState<string|null>(null)
  const members=canManageAccounts()||canManageGroups()
  const readTenants=hasPermission('tenant:manage')||members
  const platform=hasPermission('platform:admin')
  const options:SectionOption[]=[]
  if(page==='tenant'){
    if(readTenants)options.push({key:null,label:'租户'})
    if(members)options.push({key:'users',label:'成员与组织'})
  }else{
    if(members)options.push({key:'users',label:'成员与组织授权'})
    if(canViewBusiness(ownTenant))options.push({key:'business',label:'业务与数据范围'})
    if(platform)options.push({key:'catalog',label:'权限目录'})
    options.push({key:'sites',label:'站点职责'})
  }
  const current=options.find(option=>option.key===section)||options[0]
  const active=current?.key
  const navigation=useRef<HTMLElement>(null)
  useEffect(()=>{
    const rail=navigation.current
    const button=rail?.querySelector('[aria-current="page"]')
    if(!rail||!button)return
    const viewport=rail.getBoundingClientRect()
    const item=button.getBoundingClientRect()
    if(item.left<viewport.left)rail.scrollLeft+=item.left-viewport.left
    else if(item.right>viewport.right)rail.scrollLeft+=item.right-viewport.right
  },[page,active])
  useEffect(()=>{
    if(active===undefined)onNavigate('authorization',null)
    else if(section!==null && section!==active)onSection(active)
  },[active,section,onSection,onNavigate])
  useEffect(()=>{
    // Save after the shell has committed this navigation's history entry.
    let current=true
    queueMicrotask(()=>{
      if(current)window.history.replaceState({...window.history.state,dshIamContext:{owner,position}},'')
    })
    return ()=>{current=false}
  },[owner,position,page,active])
  if(!current)return null

  const own:IamSubject={tenantId:ownTenant,tenantName:platformDirectory.data?.tenant}
  const subject=position.subject
  const globalUsers=hasPermission('account:manage')||hasPermission('group:manage')
  const authorizedSubject=(subject.tenantId===ownTenant||globalUsers)?subject:own
  const businessSubject=canViewBusiness(subject.tenantId)?subject:own
  const withSubject=(previous:Position,next:IamSubject):Position=>({
    ...previous,subject:next,
    memberTab:next.tenantId===previous.subject.tenantId&&next.memberId===previous.subject.memberId?previous.memberTab:undefined,
  })
  const update=(next:IamSubject)=>{
    setEditMember(null)
    setPosition(previous=>withSubject(previous,next))
  }
  const openDetail=(kind:DetailKind,previous:Position,next:Position)=>{
    const history=window.history
    history.replaceState({...history.state,dshIamContext:{owner,position:previous}},'')
    history.pushState({...history.state,dshIamDetail:{owner,kind},dshIamContext:{owner,position:next}},'')
    setPosition(next)
  }
  const returnFromDetail=(kind:DetailKind)=>{
    const current=window.history.state?.dshIamDetail
    if(current?.owner!==owner||current.kind!==kind)return false
    window.history.back()
    return true
  }
  const updateMember=(next:IamSubject,detail?:'open'|'close')=>{
    if(detail==='close'&&returnFromDetail('member'))return
    if(detail==='open'&&next.memberId!==position.subject.memberId){
      setEditMember(null)
      openDetail('member',position,withSubject(position,next))
    }else update(next)
  }
  const authorize=(next:IamSubject)=>{
    update(next)
    if(next.memberId)setPosition(previous=>({...previous,memberTab:'有效访问'}))
    setEditMember(next.memberId||null);onNavigate('authorization','users')
  }
  const business=(next:IamSubject)=>{
    update(next);onNavigate('authorization','business')
  }
  const openMembers=(next:IamSubject)=>{
    update(next);onSection('users')
  }
  const selectTenant=(next:IamSubject|null,directoryScroll?:number)=>{
    if(!next&&returnFromDetail('tenant'))return
    setEditMember(null)
    const previous=directoryScroll===undefined?position:{...position,directoryScroll}
    const selected={...withSubject(previous,next||own),detailId:next?.tenantId||null,detailTab:undefined}
    if(next&&next.tenantId!==position.detailId)openDetail('tenant',previous,selected)
    else setPosition(selected)
  }
  const toOverview=()=>{
    if(!position.detailId)return
    update({tenantId:position.detailId})
    onNavigate('tenant',null)
  }
  return <section className="view admin-page account-admin iam-workspace">
    <h1>{page==='tenant'?'租户与用户':'授权管理'}</h1>
    {options.length>1&&<nav ref={navigation} className="iam-section-nav asset-tabs admin-primary-tabs admin-connected-tabs" aria-label={page==='tenant'?'租户与用户分区':'授权管理分区'}>
      {options.map(option=><button type="button" key={option.key||'tenants'} className={current===option?'active':''} aria-current={current===option?'page':undefined}
        onClick={()=>{if(option.key!==active)void draftGuard.leave(()=>{setEditMember(null);onSection(option.key)})}}>{option.label}</button>)}
    </nav>}
    <div className={options.length>1?'iam-workspace-body admin-settings-body':'iam-workspace-body'}>
    {page==='tenant'&&active===null&&<TenantView selectedTenantId={position.detailId} detailTab={position.detailTab}
      directoryFilters={position.directoryFilters} directoryScroll={position.directoryScroll}
      onDirectoryFilters={directoryFilters=>setPosition(previous=>({...previous,directoryFilters}))}
      onDetailTabChange={detailTab=>setPosition(previous=>({...previous,detailTab}))}
      onSelectTenant={selectTenant} onMembers={openMembers} onBusiness={business}/>}
    {active==='users'&&<UserView key={page} embedded authorization={page==='authorization'} initialTenantId={authorizedSubject.tenantId} draftGuard={draftGuard}
      initialSubject={authorizedSubject} initialEdit={page==='authorization'&&!!editMember&&editMember===authorizedSubject.memberId}
      activeTab={position.usersTabs?.[page]} onTabChange={tab=>setPosition(previous=>({...previous,usersTabs:{...previous.usersTabs,[page]:tab}}))}
      memberTab={position.memberTab} onMemberTabChange={memberTab=>setPosition(previous=>({...previous,memberTab}))}
      onBack={page==='tenant'&&position.detailId?toOverview:undefined}
      onSubject={updateMember} onAuthorize={page==='tenant'?authorize:undefined} onBusiness={business} lockTenant={false}/>}
    {active==='business'&&<>
      <BusinessContext subject={businessSubject} platform={platform} onChange={next=>{void draftGuard.leave(()=>update(next))}}
        tenantName={platformDirectory.data?.tenant} ownTenant={ownTenant}/>
      <BusinessAuthorization fullPage tenantId={businessSubject.tenantId} accountId={businessSubject.memberId} orgId={businessSubject.orgId} draftGuard={draftGuard}/>
    </>}
    {active==='catalog'&&<PermissionCatalogView activeTab={position.catalogTab}
      onTabChange={catalogTab=>setPosition(previous=>({...previous,catalogTab}))}/>}
    {active==='sites'&&<SiteResponsibilities directory={platformDirectory} draftGuard={draftGuard}/>}
    </div>
  </section>
}

function BusinessContext({subject,platform,onChange,ownTenant,tenantName}:{
  subject:IamSubject;platform:boolean;onChange:(subject:IamSubject)=>void;ownTenant:string;tenantName?:string
}) {
  const [tenants,setTenants]=useState<{id:string;name:string}[]>([])
  const [error,setError]=useState('')
  const [attempt,retry]=useState(0)
  useEffect(()=>{
    if(!platform)return
    const controller=new AbortController()
    setError('')
    jfetch(API+'/tenants',{signal:controller.signal}).then(rows=>{if(!controller.signal.aborted)setTenants(rows)})
      .catch(reason=>{if(!controller.signal.aborted)setError(reason.message)})
    return ()=>controller.abort()
  },[platform,attempt])
  const label=subject.tenantName || (subject.tenantId===ownTenant?tenantName:undefined) || subject.tenantId
  return <div className="iam-workspace-context">
    {platform?<label>租户 <select className="cfg-select" value={subject.tenantId} aria-label="授权租户" onChange={event=>{
      const tenant=tenants.find(row=>row.id===event.target.value)
      if(tenant)onChange({tenantId:tenant.id,tenantName:tenant.name})
    }}>{!tenants.some(row=>row.id===subject.tenantId)&&<option value={subject.tenantId}>{label}</option>}
      {tenants.map(tenant=><option key={tenant.id} value={tenant.id}>{tenant.name}</option>)}</select></label>:<span>租户　{label}</span>}
    {error&&<span role="alert">{error} <button className="btn sm" onClick={()=>retry(value=>value+1)}>重试</button></span>}
    {subject.memberId&&<><span>成员　{subject.memberName||subject.memberId}</span>
      <button className="iam-link" onClick={()=>onChange({tenantId:subject.tenantId,tenantName:label})}>查看租户授权</button></>}
  </div>
}
