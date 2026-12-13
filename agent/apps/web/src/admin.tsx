import type {GovernanceNetworkView} from './plugin-governance-network'
import type {CordisView} from './cordis-governance'
import {CategoryColorEditor, normalizeCategoryColor, saveCategoryColor} from './plugin-category-colors'
import {useAdminMessages} from './localization/useAdminMessages'
import {useAssetMessages} from './localization/useAssetMessages'
import {usePresentationMessages} from './localization/usePresentationMessages'
import {declaredPanelOwner} from './panels/declared-panels'
import {localizationIdentity} from './localization/usePluginTextResources'
import type {PresentationContext} from './localization/presentation-metadata.mjs'
import {useConfigFieldMessages} from './localization/useConfigFieldMessages'
import {useFormalConfigMessages} from './localization/useFormalConfigMessages'
import {getConfigFieldErrorKey,resolveConfigFieldError} from './localization/config-fields.mjs'
import {localizationHost} from './localization/browser'
import { LocalizationCoverage } from './localization-coverage'
import {attachMessageDescriptor,readErrorBody,parseMessageDescriptor,type LocalizedText} from '../../../packages/dsh-ui/messages.mjs'
import { DismissibleMenu } from '../../../packages/dsh-ui/popup'
import {FormalResourceConfiguration,formalIdentity} from './formal-resource-configuration'
import {configurationVersion,mergeFormalConfiguration,isFormalConfigurationCandidate,formalConfigurationErrorReason} from './formal-resource-configuration-policy'
import { canEnablePlugin, hasQueryLifecycleControls, isNativeLifecycleManaged } from './plugin-recovery-policy'
import {fdeInterfaceUrl} from './remote-application-navigation'
import { editableConfig, ConfigField, normalizeSchema, cfgStr, configSummary } from './resource-config-field'
import {usePluginDisplay} from './plugin-display'
import {PluginGovernanceManagement} from './plugin-governance-management'
import {PluginUseEntries} from './plugin-use-entries'
import {useDraftReport, type DraftLeaveGuard} from './plugin-draft'
import { useModelRequestScope } from './conversation-runtime-config'
import { PluginGovernance, ProfessionalMethodNavigation, professionalPageMethods } from './plugin-governance'

import { SegmentedControl, SegmentButton, ErrorBanner, PageHeading, ASSET_ICON_GROUPS, AssetGroupSwatch } from '../../../packages/dsh-ui/react'
import './account-admin.css'
import { AssetCard, AssetModal, AssetEmpty, AssetIcon, AssetToolbar, BackButton, useAssetLayout } from './asset-ui'
import { assetMetaId, assetStatusClass, governanceAssetScope, governanceCategoryValue, governanceCategoryLabel, governanceDisplayName, canDeleteCategory, hasToolPage, matchesAsset, preferenceKey, withAssetOrder } from './asset-ui-model'
import { HostedPluginSurface } from './hosted-plugin-surface'
import {PluginReadiness} from './plugin-readiness'
import {DeclaredResourceSurface} from './declared-resource-surface'
import { ToolFrontContent } from './tool-front-content'
import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties, type FormEvent, type ReactNode } from 'react'
import { lazy, Suspense } from 'react'
const PluginGovernanceNetwork = lazy(() => import('./plugin-governance-network').then(m => ({default:m.PluginGovernanceNetwork})))
const CordisGovernance = lazy(() => import('./cordis-governance').then(m => ({default:m.CordisGovernance})))
const CapabilityDetail = lazy(() => import('./views').then(m => ({default:m.CapabilityDetail})))
const CapSpecView = lazy(() => import('./views').then(m => ({default:m.CapSpecView})))
const ResourceFrontPanel = lazy(() => import('./views').then(m => ({default:m.ResourceFrontPanel})))
import { StatCard } from './stat-card'
import { CapabilityRunHistory, type CapabilityHistoryItem } from './capability-output'
import { useDialog } from './dialog'
import { getAccount, getToken, canManageAccounts, canManageGroups, hasPermission } from './auth'
import { permLabel } from './perms'
import { applyAccountTemplate, MemberAccess, TenantDirectory, TenantOverview, type MemberDetailTab, type PermissionOptions, type TenantDetailTab, type TenantDirectoryFilters } from './iam-admin'
export { PermissionCatalogView } from './iam-admin'
import { InvitationLink, MemberInvitationControl, type MemberInvitation } from './account-invitation'
import { httpErrorMessage } from './http-error'

const API = '/api/v1'
async function jfetch(url: string, init?: RequestInit) {
  const headers = new Headers(init?.headers || {})
  const token = getToken()
  if (token && !headers.has('Authorization')) headers.set('Authorization', 'Bearer ' + token)
  const res = await fetch(url, { ...init, headers })
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    const body = await readErrorBody(res,{signal:init?.signal??undefined})
    if (body) msg = httpErrorMessage(body,res.status)
    throw attachMessageDescriptor(Object.assign(new Error(msg),{status:res.status}),body)
  }
  return res.json()
}

interface CapStepResource { target: string; tag: string }
interface CapStep { id: string; name: string; desc: string; resources: CapStepResource[]; rules: string[]; exception: string; gate: string; process_doc: string; output_format: string }
interface CapOutputField { name: string; type: string; desc: string; optional: boolean }
interface CapRef { kind: string; target: string; role: string }
interface CapSpec { goal: string; inputs: string[]; ability?: { steps: CapStep[] }; outputs: CapOutputField[]; refs: CapRef[] }
interface Cap { id: string; name: string; category?: string; active_version_no: number; active_minor_no?: number; sort_order?: number; tags?: string[]; icon?: string; archived?: boolean; mount?: string; expires_at?: string | null; status?: string; offline_reason?: string | null; versions: { version_no: number; minor_no?: number; status: string; created_at?: string; spec: CapSpec }[] }
interface Res { id: string; name: string; plugin: string; category?: string; archived?: boolean; sort_order?: number; tags?: string[]; icon?: string; mount?: string; expires_at?: string | null; status?: string; offline_reason?: string | null; active_version_no: number; versions: { version_no: number; status: string; spec: { name?: string; description: string; plugin?: string; tag?: string; config: Record<string, unknown> } }[] }
interface ChatSummary { total: number; by_route: Record<string, number>; by_intent: Record<string, number> }

const ROUTE_LABEL_KEYS: Record<string, string> = { resource: 'admin.route.resource', task: 'admin.route.task', question: 'admin.route.question', greeting: 'admin.route.greeting', change: 'admin.route.change', meta: 'admin.route.meta' }

// ---------- 概览 · 用户使用情况（§13/§22.3：真实记录按北京时间统计，缺失字段单列待采集） ----------
// ---------- 能力调用（后台概览 · 统计框架） ----------
interface CapCallItem { capability_id: string; name: string; category: string; kind: string; count: number; tenant_count: number; last_called: string; daily: { date: string; count: number }[] }
interface CapToolItem { tool_id: string; name: string; front_key: string; total: number; done: number; done_rate: number; tenant_count?: number; daily?: { date: string; count: number }[]; [k: string]: any }

// ---------- 租户管理（含有效期 / 续期 / 组织描述 / 删除保护） ----------
export type IamSubject = {tenantId:string;tenantName?:string;memberId?:string;memberName?:string;orgId?:string}

export function TenantView({selectedTenantId,detailTab,onDetailTabChange,onSelectTenant,onMembers,onBusiness,directoryFilters,onDirectoryFilters,directoryScroll}:{
  selectedTenantId?:string|null;detailTab?:TenantDetailTab;onDetailTabChange?:(tab:TenantDetailTab)=>void;
  directoryFilters?:TenantDirectoryFilters;onDirectoryFilters?:(filters:TenantDirectoryFilters)=>void;directoryScroll?:number;
  onSelectTenant?:(tenant:IamSubject|null,scrollTop?:number)=>void;
  onMembers?:(tenant:IamSubject)=>void;onBusiness?:(tenant:IamSubject)=>void
} = {}) {
  const ui = useAdminMessages()
  const [membersOpen, setMembersOpen] = useState(false)
  const directory = ['platform:admin','tenant:manage','account:manage','group:manage'].some(hasPermission)
  const [tenants, setTenants] = useState<any[]>([])
  const [tenantsLoaded, setTenantsLoaded] = useState(false)
  const [localFilters, setLocalFilters] = useState<TenantDirectoryFilters>({ tab: '全部', query: '', condition: '', expanded: false })
  const dirFilters = directoryFilters ?? localFilters
  const setDirFilters = onDirectoryFilters ?? setLocalFilters
  const directoryElement = useRef<HTMLElement>(null)
  const returnScroll = useRef<number | null>(null)
  const [selected, setSelected] = useState<any | null>(null)
  const [error, setError] = useState<LocalizedText>('')
  const [showNew, setShowNew] = useState(false)
  const [newName, setNewName] = useState('')
  const [newCode, setNewCode] = useState('')
  const [createAttempted, setCreateAttempted] = useState(false)
  const [createError, setCreateError] = useState('')
  const [creating, setCreating] = useState(false)
  const createFormId = useId()
  const nameInput = useRef<HTMLInputElement>(null)
  const codeInput = useRef<HTMLInputElement>(null)
  const nameMissing = createAttempted && !newName.trim()
  const codeMissing = createAttempted && !newCode.trim()
  const load = async () => {
    setError('')
    try {
      const rows = await jfetch(`${API}/tenants`, {cache: 'no-store'})
      setTenants(rows)
      setTenantsLoaded(true)
      setSelected((current: any) => current ? rows.find((tenant: any) => tenant.id === current.id) ?? null : null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }
  useEffect(() => { if (directory) void load() }, [directory])
  useEffect(() => { if (showNew) nameInput.current?.focus() }, [showNew])
  const createTenant = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (creating) return
    const name = newName.trim()
    const code = newCode.trim()
    setCreateAttempted(true)
    setCreateError('')
    if (!name || !code) {
      (!name ? nameInput : codeInput).current?.focus()
      return
    }

    setCreating(true)
    setError('')
    try {
      await jfetch(`${API}/tenants`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, code }),
      })
      setShowNew(false)
      setNewName('')
      setNewCode('')
      setCreateAttempted(false)
      await load()
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : String(err))
    } finally {
      setCreating(false)
    }
  }
  const detailId = directory ? (selectedTenantId === undefined ? selected?.id : selectedTenantId) : getAccount()?.tenant_id
  const detail = {tenantId:detailId||'',tenantName:tenants.find(t=>t.id===detailId)?.name}
  const directoryScroller = () => directoryElement.current?.closest<HTMLElement>('.iam-workspace') ?? directoryElement.current
  useLayoutEffect(() => {
    const scroll = directoryScroller()
    const savedScroll = returnScroll.current ?? directoryScroll
    if (scroll && !detailId && tenantsLoaded && savedScroll !== undefined) {
      scroll.scrollTop = savedScroll
      returnScroll.current = null
    }
  }, [detailId, tenantsLoaded, directoryScroll])
  const selectTenant = (tenant:any|null) => {
    if (tenant) returnScroll.current = directoryScroller()?.scrollTop ?? null
    setSelected(tenant)
    onSelectTenant?.(tenant?{tenantId:tenant.id,tenantName:tenant.name}:null, returnScroll.current ?? undefined)
  }
  const memberPermission = hasPermission('account:manage') || hasPermission('group:manage') ||
    detailId===getAccount()?.tenant_id && (canManageAccounts() || canManageGroups())
  if (detailId && membersOpen) {
    return <UserView initialTenantId={detailId} onBack={() => setMembersOpen(false)}/>
  }
  if (detailId) {
    return <TenantOverview key={detailId} id={detailId} activeTab={detailTab} onTabChange={onDetailTabChange}
      onBack={directory ? () => selectTenant(null) : undefined}
      onMembers={memberPermission ? () => onMembers?onMembers(detail):setMembersOpen(true) : undefined}
      onBusiness={onBusiness?()=>onBusiness(detail):undefined} onChanged={() => { if (directory) void load() }}/>
  }

  // ---------- 全宽列表 ----------
  return (
    <section ref={directoryElement} className="view account-admin admin-page"><div className="detail admin-content iam-shell">
      <PageHeading variant="admin"><div><h2>租户目录</h2><p className="account-subtitle">查看客户服务期限、席位使用与需要跟进的租户。</p></div>
        {hasPermission('tenant:manage') && <button type="button" className={`btn${showNew ? '' : ' primary'}`} aria-expanded={showNew} aria-controls={showNew ? createFormId : undefined} disabled={creating} onClick={() => setShowNew((v) => !v)}>{showNew ? '取消新增' : '新增租户'}</button>}
      </PageHeading>
      {error && <ErrorBanner className="desc-banner" style={{ margin: '8px 0' }}>{ui.resolve(error)} <button type="button" className="btn sm" onClick={() => void load()}>重新读取</button></ErrorBanner>}
      {showNew && (
        <form id={createFormId} className="card admin-tenant-form" aria-labelledby={`${createFormId}-title`} noValidate onSubmit={createTenant}>
          <h3 id={`${createFormId}-title`}>新建租户</h3>
          <div className="admin-tenant-fields">
            <div className="admin-tenant-field">
              <label htmlFor={`${createFormId}-name`}>租户名称 <span aria-hidden="true">必填</span></label>
              <input ref={nameInput} id={`${createFormId}-name`} className="cfg-input" required disabled={creating}
                aria-invalid={nameMissing} aria-describedby={nameMissing ? `${createFormId}-name-error` : undefined}
                value={newName} onChange={(event) => setNewName(event.target.value)} />
              {nameMissing && <p className="admin-tenant-field-error" id={`${createFormId}-name-error`} role="alert">请输入租户名称</p>}
            </div>
            <div className="admin-tenant-field">
              <label htmlFor={`${createFormId}-code`}>租户编码 <span aria-hidden="true">必填</span></label>
              <input ref={codeInput} id={`${createFormId}-code`} className="cfg-input" required disabled={creating}
                aria-invalid={codeMissing} aria-describedby={`${createFormId}-code-${codeMissing ? 'error' : 'help'}`}
                autoCapitalize="none" spellCheck={false} value={newCode} onChange={(event) => setNewCode(event.target.value)} />
              {codeMissing && <p className="admin-tenant-field-error" id={`${createFormId}-code-error`} role="alert">请输入租户编码</p>}
              <p className="admin-tenant-field-help" id={`${createFormId}-code-help`}>用于区分租户，不能重复。例如 fuling-yibao。</p>
            </div>
          </div>
          {createError && <ErrorBanner>创建失败。{createError}</ErrorBanner>}
          <button className="btn primary" type="submit" disabled={creating}>{creating ? '创建中…' : '创建租户'}</button>
        </form>
      )}
      <TenantDirectory tenants={tenants} loaded={tenantsLoaded} error={ui.resolve(error)} filters={dirFilters} onFilterChange={setDirFilters} onSelect={selectTenant}/>
    </div></section>
  )
}

// ---------- 用户与权限 ----------
function PermRow({ label, on, onChange }: { label: string; on: boolean; onChange: () => void }) {
  return (
    <label className="perm-row">
      <span className="switch"><input type="checkbox" checked={on} onChange={onChange} /><span /></span>
      <span>{label}</span>
    </label>
  )
}

export type UserDirectoryTab = 'account'|'org'

export function UserView({initialTenantId='',initialSubject,initialEdit=false,authorization=false,lockTenant=!!initialTenantId,onBack,onSubject,onAuthorize,onBusiness,draftGuard,embedded=false,activeTab,onTabChange,memberTab,onMemberTabChange}:{
  initialTenantId?:string;initialSubject?:IamSubject;initialEdit?:boolean;authorization?:boolean;lockTenant?:boolean;onBack?:()=>void;
  onSubject?:(subject:IamSubject,detail?:'open'|'close')=>void;onAuthorize?:(subject:IamSubject)=>void;onBusiness?:(subject:IamSubject)=>void;draftGuard?:DraftLeaveGuard
  embedded?:boolean;activeTab?:UserDirectoryTab;onTabChange?:(tab:UserDirectoryTab)=>void
  memberTab?:MemberDetailTab;onMemberTabChange?:(tab:MemberDetailTab)=>void
} = {}) {
  const ui = useAdminMessages()
  const { confirm } = useDialog()
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [localTab, setLocalTab] = useState<UserDirectoryTab>(initialSubject?.orgId || !canManageAccounts() ? 'org' : 'account')
  const setTab = onTabChange ?? setLocalTab
  const [tenantId, setTenantId] = useState(initialTenantId)
  const [tenants, setTenants] = useState<any[]>([])
  const [accounts, setAccounts] = useState<any[]>([])
  const [orgs, setOrgs] = useState<any[]>([])
  const [orgError, setOrgError] = useState('')
  const [error, setError] = useState<LocalizedText>('')
  const [editingId, setEditingId] = useState<string | 'new' | null>(initialSubject?.memberId||null)
  const [rightPanel, setRightPanel] = useState<null | { type: 'rights' | 'addOrg' | 'editOrg'; orgId?: string; orgData?: { name: string; description: string; parent_id?: string | null } }>(initialSubject?.orgId?{type:'rights',orgId:initialSubject.orgId}:null)
  const [collapsedOrgs, setCollapsedOrgs] = useState<Set<string>>(new Set())
  const sequence = useRef(0)
  const accountScope = (id:string) => hasPermission('account:manage') || id===getAccount()?.tenant_id && canManageAccounts()
  const groupScope = (id:string) => hasPermission('group:manage') || id===getAccount()?.tenant_id && canManageGroups()
  const preferredTab = initialSubject?.memberId ? 'account' : initialSubject?.orgId ? 'org' : activeTab ?? localTab
  const tab = preferredTab === 'org' && groupScope(tenantId) || !accountScope(tenantId) ? 'org' : 'account'
  const load = async (keepOrganizations=false) => {
    const request = ++sequence.current
    setLoading(true); setError(''); setOrgError(''); setAccounts([])
    if (!keepOrganizations) setOrgs([])
    try {
      const t = await jfetch(API + '/tenants')
      if (sequence.current !== request) return
      const accessible=t.filter((row:any)=>accountScope(row.id)||groupScope(row.id))
      setTenants(accessible)
      const tid = accessible.find((row:any)=>row.id===tenantId)?.id || accessible.find((row:any)=>row.id===getAccount()?.tenant_id)?.id || accessible[0]?.id || ''
      if (!tid) return
      if (tid!==tenantId) {setEditingId(null);setRightPanel(null);setTenantId(tid);onSubject?.({tenantId:tid,tenantName:accessible.find((row:any)=>row.id===tid)?.name});return}
      const [accountsResult, orgsResult] = await Promise.allSettled([
        accountScope(tid) ? jfetch(API+'/accounts?tenant_id='+encodeURIComponent(tid)) : Promise.resolve([]),
        jfetch(API+'/tenants/'+encodeURIComponent(tid)+'/orgs'),
      ])
      if (sequence.current !== request) return
      if (accountsResult.status==='fulfilled') setAccounts(accountsResult.value)
      else setError(String(accountsResult.reason))
      if (orgsResult.status==='fulfilled') setOrgs(orgsResult.value)
      else setOrgError(String(orgsResult.reason))
      if(!accountScope(tid))setTab('org')
    } catch (e) { if (sequence.current===request) setError(String(e)) }
    finally { if (sequence.current===request) setLoading(false) }
  }
  useEffect(() => { void load(); return ()=>{sequence.current++} }, [tenantId])
  const act = async (fn: () => Promise<unknown>) => { setError(''); try { await fn(); await load() } catch (e) { setError(String(e)) } }
  const orgName = (oid?: string) => orgs.find((o: any) => o.id === oid)?.name || '—'
  const filteredAccounts = accounts.filter(a => `${a.username} ${a.name} ${orgName(a.org_id)}`.toLowerCase().includes(query.trim().toLowerCase()))
  const curTenant = tenants.find((t) => t.id === tenantId)
  const tenantSubject:IamSubject = {tenantId,tenantName:curTenant?.name||initialSubject?.tenantName}
  const selectMember = (member?:{id:string;name:string}) => {
    setEditingId(member?.id||null)
    onSubject?.(member?{...tenantSubject,memberId:member.id,memberName:member.name}:tenantSubject,member?'open':'close')
  }
  const leaveOrgRights = (next:()=>void) => {
    if(rightPanel?.type==='rights'&&draftGuard)void draftGuard.leave(next)
    else next()
  }
  const replaceOrgPanel = (next:typeof rightPanel) => leaveOrgRights(()=>setRightPanel(next))
  const openOrgRights = (orgId:string) => {
    if(rightPanel?.type==='rights'&&rightPanel.orgId===orgId)return
    const subject={...tenantSubject,orgId}
    if(onAuthorize){onAuthorize(subject);return}
    leaveOrgRights(()=>{
      setRightPanel({type:'rights',orgId})
      onSubject?.(subject)
    })
  }
  const changeTab = (next:UserDirectoryTab) => {
    if(next===tab)return
    leaveOrgRights(()=>{setTab(next);setEditingId(null);setRightPanel(null);onSubject?.(tenantSubject)})
  }

  const saveOrg = async () => {
    if (!rightPanel || !rightPanel.orgData || !rightPanel.orgData.name.trim() || !tenantId) return
    const orgData = rightPanel.orgData
    setError('')
    try {
      if (rightPanel.type === 'addOrg') await jfetch(`${API}/tenants/${tenantId}/orgs`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: orgData.name.trim(), description: orgData.description, parent_id: orgData.parent_id || null }) })
      else await jfetch(`${API}/orgs/${rightPanel.orgId}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: orgData.name.trim(), description: orgData.description }) })
      setRightPanel(null)
      await load()
    } catch (e) { setError(ui.failure(e)) }
  }

  // 组织树：按 parent_id 建层级，递归渲染 + 展开/收起
  const orgTree = (() => {
    const map = new Map(orgs.map((o) => [o.id, { ...o, children: [] as any[] }]))
    const roots: any[] = []
    for (const o of map.values()) {
      if (o.parent_id && map.has(o.parent_id)) map.get(o.parent_id)!.children.push(o)
      else roots.push(o)
    }
    return roots
  })()
  const toggleOrg = (id: string) => setCollapsedOrgs((prev) => { const n = new Set(prev); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const renderOrgNodes = (nodes: any[], depth: number): React.ReactNode => nodes.map((o) => (
    <div key={o.id}>
      <div className={`account-org-row ${rightPanel?.orgId === o.id ? 'is-selected' : ''}`} style={{ paddingLeft: 12 + depth * 20 }}>
        <div className="account-org-identity">
          {o.children.length > 0 ? (
            <button className="account-org-expand" aria-label={ui.t('orgTree.childrenAria',{action:collapsedOrgs.has(o.id) ? ui.t('orgTree.expand') : ui.t('orgTree.collapse'),organizationName:ui.bidi(o.name)})} aria-expanded={!collapsedOrgs.has(o.id)} onClick={() => toggleOrg(o.id)}>{collapsedOrgs.has(o.id) ? '▸' : '▾'}</button>
          ) : <span className="account-org-expand-placeholder" />}
          <div className="account-org-name">
            <button dir="auto" className="account-org-select" onClick={() => openOrgRights(o.id)}>{o.name}</button>
            {o.description && <div className="account-org-description" dir="auto">{o.description}</div>}
            <div className="account-org-meta">{ui.t('orgTree.assignedPlugins',{count:ui.number((o.capabilities || []).length)})}</div>
          </div>
        </div>
        <span className="account-org-actions">
          <button className="btn sm" onClick={() => openOrgRights(o.id)}>{ui.t('organization.action.assignPermissions')}</button>
          {!authorization&&<>
          <button className="btn sm" onClick={() => replaceOrgPanel({ type: 'addOrg', orgData: { name: '', description: '', parent_id: o.id } })}>{ui.t('organization.action.addChild')}</button>
          <button className="btn sm" onClick={() => replaceOrgPanel({ type: 'editOrg', orgId: o.id, orgData: { name: o.name, description: o.description || '', parent_id: o.parent_id } })}>{ui.t('account.action.edit')}</button>
          <button className="btn sm danger" onClick={()=>leaveOrgRights(async () => { setRightPanel(null); if (await confirm({ title: ui.message('organization.confirm.deleteTitle'), message: ui.message('organization.confirm.deleteMessage',{organizationName:o.name}), danger: true, object: o.name })) act(() => jfetch(`${API}/orgs/${o.id}`, { method: 'DELETE' })) })}>{ui.t('organization.confirm.deleteTitle')}</button>
          </>}
        </span>
      </div>
      {!collapsedOrgs.has(o.id) && o.children.length > 0 && renderOrgNodes(o.children, depth + 1)}
    </div>
  ))

  if (tab === 'account' && editingId && accountScope(tenantId)) {
    if (editingId === 'new' && !authorization) return <AccountDetail accountId={null} tenantId={tenantId} orgs={orgs}
      onBack={() => setEditingId(null)} onSaved={async () => { setEditingId(null); await load() }}/>
    const member=accounts.find(a=>a.id===editingId)
    const subject={...tenantSubject,memberId:editingId,memberName:member?.name||initialSubject?.memberName}
    return <MemberAccess key={editingId} id={editingId} tenantId={tenantId} authorization={authorization} initialEdit={initialEdit} draftGuard={draftGuard}
      activeTab={memberTab} onTabChange={onMemberTabChange} onBack={() => {selectMember(); void load()}}
      onBusiness={onBusiness?()=>onBusiness(subject):undefined} onAuthorize={onAuthorize?()=>onAuthorize(subject):undefined}
      profile={saved => <AccountDetail embedded accountId={editingId} tenantId={tenantId} orgs={orgs}
        onBack={() => selectMember()} onSaved={() => {saved(); void load()}} onDeleted={async()=>{selectMember();await load()}}/>}/>
  }

  const tenantPicker = <div className="admin-heading-actions">
    <label htmlFor="admin-current-tenant">{ui.t('tenant.title')}</label><select id="admin-current-tenant" aria-label={ui.t('tenant.aria.current')} className="cfg-select" style={{ width: 150, flex: 'none' }} value={tenantId} disabled={lockTenant||tenants.length<2} onChange={e=>{const tid=e.target.value;leaveOrgRights(()=>{setRightPanel(null);setEditingId(null);setTenantId(tid);setTab(accountScope(tid)?'account':'org');onSubject?.({tenantId:tid,tenantName:tenants.find(t=>t.id===tid)?.name})})}}>
      {tenants.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
    </select>
  </div>
  const memberNavigation = <SegmentedControl className={embedded?'admin-secondary-tabs':'asset-tabs admin-primary-tabs admin-connected-tabs'} aria-label={ui.t('permission.tabs.aria')}>
    {accountScope(tenantId)&&<SegmentButton className={tab==='account'?'active':''} onClick={()=>changeTab('account')}>{ui.t('account.tab.users')}</SegmentButton>}
    {groupScope(tenantId)&&<SegmentButton className={tab==='org'?'active':''} onClick={()=>changeTab('org')}>{ui.t('organization.tab')}</SegmentButton>}
  </SegmentedControl>
  return (
    <section className="view account-admin admin-page"><div className="detail account-shell admin-content">
      {onBack && <BackButton label="返回租户详情" onClick={()=>leaveOrgRights(onBack)} marginBottom={0} />}
      {embedded?<div className="iam-member-toolbar">{memberNavigation}{tenantPicker}</div>:<>
        <PageHeading variant="admin"><div><h2>{authorization?'成员与组织授权':'成员与组织'}</h2></div>{tenantPicker}</PageHeading>
        {memberNavigation}
      </>}
      <div className={embedded?undefined:'admin-settings-body'}>
      {error && <ErrorBanner role="alert" className="desc-banner" style={{ margin: '8px 0' }}>{ui.resolve(error)}</ErrorBanner>}

      {tab === 'account' && accountScope(tenantId) && (<>
        <div className="account-toolbar">
          <div><h3>账号列表 <span className="account-count">{accounts.length}</span></h3><p className="account-subtitle">{curTenant?.name || '当前租户'} · 账号权限默认继承所属组织</p></div>
          <div className="account-toolbar-actions"><input className="cfg-input" type="search" aria-label="搜索账号" placeholder="搜索姓名、账号或组织" value={query} onChange={e => setQuery(e.target.value)} />{!authorization&&<button className="btn primary" disabled={!tenantId || loading} onClick={() => setEditingId('new')}>新增账号</button>}</div>
        </div>
        <div className="account-table-wrap" aria-busy={loading}>
          <table className="account-table"><thead><tr><th>{ui.t('account.tab.users')}</th><th>{ui.t('account.column.organization')}</th><th>{ui.t('account.column.extraPermissions')}</th><th>{ui.t('table.status')}</th><th><span className="account-sr-only">{ui.t('table.operations')}</span></th></tr></thead><tbody>
            {!loading && !error && filteredAccounts.map(a => <tr key={a.id} className="row-link" onClick={() => selectMember(a)}>
              <td><div className="account-identity"><span className="account-avatar" aria-hidden="true">{(a.name || a.username || '?').slice(0, 1)}</span><div><strong>{a.name || a.username}</strong><span className="account-username">{a.username}</span></div></div></td>
              <td>{orgName(a.org_id)}</td><td><span>{(a.permission_add ?? a.permissions ?? []).length} 项</span><small className="account-cell-note">另继承组织权限{a.permission_remove?.length ? ` · 排除 ${a.permission_remove.length} 项` : ''}</small></td>
              <td><span className={`badge ${a.status === 'active' ? 'formal' : 'pending'}`}>{a.status === 'active' ? '启用' : '停用'}</span></td>
              <td><button className="btn sm" aria-label={authorization ? '查看授权'+(a.name || a.username) : '查看详情：'+(a.name || a.username)} onClick={e => {e.stopPropagation();selectMember(a)}}>{authorization?'查看授权':'查看详情'}</button></td>
            </tr>)}
            {(loading || error || filteredAccounts.length === 0) && <tr><td colSpan={5}><div className="account-empty" role="status">{loading ? ui.t('account.loading') : error ? <><span>{ui.t('account.error.loadList')}</span><button className="btn sm" onClick={() => void load()}>{ui.t('common.reload')}</button></> : query ? ui.t('account.empty.filtered') : authorization?'当前租户暂无账号。':'暂无账号，点击“新增账号”开始。'}</div></td></tr>}
          </tbody></table>
        </div>
        <p className="account-footnote">{ui.t('account.countFootnote',{count:loading || error ? '—' : ui.number(filteredAccounts.length)})}</p>
      </>)}

      {tab === 'org' && groupScope(tenantId) && (<>
        {orgError && <div role="alert" className="account-error">{ui.t('organization.error.load',{error:orgError})} <button className="btn sm" onClick={() => void load()}>{ui.t('common.reload')}</button></div>}
        <div className="account-toolbar">
          <div><h3>组织 <span className="account-count">{orgs.length}</span></h3><p className="account-subtitle">{curTenant?.name || '当前租户'} · 每个组织独立分配业务插件和权限，成员按所属组织继承</p></div>
          {!authorization&&<button className="btn primary" disabled={!tenantId || loading} onClick={() => replaceOrgPanel({ type: 'addOrg', orgData: { name: '', description: '' } })}>{ui.t('organization.action.add')}</button>}
        </div>
        <div className={`account-org-layout ${rightPanel ? 'has-panel' : ''}`}>
          <div className="account-org-list" aria-busy={loading}>
            <div className="account-org-list-head"><strong>{ui.t('organization.list.title')}</strong><span>{ui.t('organization.list.hint')}</span></div>
            {renderOrgNodes(orgTree, 0)}
            {orgs.length === 0 && <div className="account-org-empty">{loading ? ui.t('organization.loading') : orgError ? ui.t('organization.error.retry') : authorization?'当前租户暂无组织。':'暂无组织，点击“新增组织”开始。'}</div>}
          </div>
          {rightPanel && (() => {
            if (rightPanel.type === 'rights' && rightPanel.orgId) {
              const org = orgs.find((o) => o.id === rightPanel.orgId)
              if (!org) return null
              return <OrgRightsPanel key={rightPanel.orgId} tenantId={tenantId} orgId={rightPanel.orgId} orgName={org.name} draftGuard={draftGuard}
                onClose={()=>leaveOrgRights(()=>{setRightPanel(null);onSubject?.(tenantSubject)})} onSaved={()=>void load(true)} />
            }
            if ((rightPanel.type === 'addOrg' || rightPanel.type === 'editOrg') && rightPanel.orgData) {
              return <OrgFormPanel mode={rightPanel.type} orgId={rightPanel.orgId} orgData={rightPanel.orgData} orgs={orgs} onClose={() => setRightPanel(null)} onSave={saveOrg} onChange={(d) => setRightPanel((p) => p ? ({ ...p, orgData: d }) : null)} />
            }
            return null
          })()}
        </div>
      </>)}
      </div>
    </div>
</section>
  )
}

// ---------- 组织三权分配（内联版，决定账 #59：统一布局，不弹 modal） ----------
// ---------- 右侧面板样式（有边框无阴影，符合设计语言） ----------
// ---------- 组织三权分配面板（决定账 #59：右侧内联，modal-box 风格；业务插件经组织授权） ----------
type OrgRightsSnapshot = { capabilities:string[]; permissions:string[]; data_permissions:string[]; rights_revision:string }
const orgRightsConflict = '组织已变化，请刷新后重试'
const orgRightsLeave = {
  title:'组织权限尚未保存', message:'离开后会丢失尚未保存的组织权限更改。',
  cancelText:'继续编辑', okText:'放弃并离开', danger:true,
}

function OrgRightsPanel({ tenantId, orgId, orgName, onClose, onSaved, draftGuard }: {
  tenantId: string; orgId: string; orgName: string; onClose: () => void; onSaved: () => void; draftGuard?:DraftLeaveGuard
}) {
  const ui = useAdminMessages()
  const [selected, setSelected] = useState<string[]>([])
  const [perms, setPerms] = useState<string[]>([])
  const [dperms, setDperms] = useState<string[]>([])
  const [permCatalog, setPermCatalog] = useState<PermissionOptions['catalog']>([])
  const [grantable,setGrantable] = useState<string[]>([])
  const [businessPlugins, setBusinessPlugins] = useState<any[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<LocalizedText>('')
  const [loadError, setLoadError] = useState<LocalizedText>('')
  const [loaded, setLoaded] = useState(false)
  const [superAdmin, setSuperAdmin] = useState(false)
  const [snapshot, setSnapshot] = useState<OrgRightsSnapshot|null>(null)
  const [reload, setReload] = useState(0)
  const [notice, setNotice] = useState('')
  const [conflict, setConflict] = useState(false)
  const saved = (rights:OrgRightsSnapshot) => {
    setSnapshot(rights)
    setSelected(rights.capabilities)
    setPerms(rights.permissions)
    setDperms(rights.data_permissions)
    setSuperAdmin(false)
  }
  useEffect(() => {
    let active = true
    setLoaded(false); setLoadError(''); setError(''); setSnapshot(null); setNotice(''); setConflict(false)
    const loadRights = async () => {
      try {
        const [plugins, orgs, options] = await Promise.all([
          jfetch(API+'/plugins/unified'),
          jfetch(API+'/tenants/'+encodeURIComponent(tenantId)+'/orgs',{cache:'no-store'}), jfetch(API+'/admin/account-permission-options'),
        ])
        const org = orgs.find((o:any) => o.id === orgId)
        if (!org) throw new Error('找不到当前组织')
        if (!org.rights_revision) throw new Error('未读到权限版本')
        if (!active) return
        setPermCatalog(options.catalog)
        setGrantable(options.grantable)
        // 平台托管插件不参与组织分配；保留旧分类排除以兼容历史资源投影。
        setBusinessPlugins((plugins || []).filter((p: any) => p.kind !== 'system' && !['系统插件', '对话插件'].includes(p.category) && !p.archived))
        saved(org)
      } catch (e) { if (active) setLoadError(`权限配置读取失败：${e instanceof Error ? e.message : String(e)}。`) }
      finally { if (active) setLoaded(true) }
    }
    void loadRights()
    return () => { active = false }
  }, [orgId,tenantId,reload])
  const toggle = (cid: string) => setSelected((s) => (s.includes(cid) ? s.filter((x) => x !== cid) : [...s, cid]))
  const togglePerm = (p: string) => setPerms((s) => (s.includes(p) ? s.filter((x) => x !== p) : [...s, p]))
  const toggleDperm = (p: string) => setDperms((s) => (s.includes(p) ? s.filter((x) => x !== p) : [...s, p]))
  const finalPerms = superAdmin
    ? [...new Set([...perms, ...permCatalog.filter(p => !p.explicit && grantable.includes(p.key)).map(p=>p.key)])]
    : perms
  const differs = (applied:string[], original:string[]) => applied.length!==original.length || applied.some(key=>!original.includes(key))
  const dirty = !!snapshot && (differs(selected,snapshot.capabilities) || differs(finalPerms,snapshot.permissions) || differs(dperms,snapshot.data_permissions))
  useDraftReport(dirty,draftGuard?.setDirty,undefined,orgRightsLeave)
  const historicalControls = snapshot?.permissions.filter(key=>!permCatalog.some(p=>p.key===key))??[]
  const historicalData = snapshot?.data_permissions ?? []
  const reloadRights = () => {
    if(draftGuard)void draftGuard.leave(()=>setReload(n=>n+1))
    else setReload(n=>n+1)
  }
  const save = async () => {
    if(busy || !snapshot || conflict)return
    setBusy(true); setError(''); setNotice('')
    try {
      const current:OrgRightsSnapshot = await jfetch(`${API}/orgs/${orgId}/rights`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ capabilities:selected, permissions:finalPerms, data_permissions:dperms, expected_revision:snapshot.rights_revision }) })
      saved(current)
      setNotice('组织权限已保存。')
      onSaved()
    } catch (e) {
      const message=e instanceof Error ? e.message : String(e)
      setError(message)
      setConflict(message===orgRightsConflict)
    } finally { setBusy(false) }
  }
  return (
    <div className="account-panel account-org-panel">
      <div className="account-org-panel-head">
        <div><h3><bdi>{orgName}</bdi> · {ui.t('permission.panel.title')}</h3><p className="account-subtitle">{ui.t('permission.panel.subtitle')}</p></div>
        <button className="btn sm" onClick={onClose} aria-label={ui.t('permission.panel.closeAria')}>{ui.t('common.close')}</button>
      </div>
      <label className="account-org-super"><input type="checkbox" checked={superAdmin} disabled={busy||!snapshot} onChange={(e) => setSuperAdmin(e.target.checked)} /><span>{ui.t('permission.superAdminView')}</span><small>全选可委派的常规操作。敏感操作须逐项明确选择。</small></label>
      {error && <ErrorBanner role="alert" className="desc-banner" style={{ margin: '0 0 12px' }}>{ui.resolve(error)}
        {conflict&&<button className="btn sm" onClick={reloadRights}>读取最新权限</button>}</ErrorBanner>}
      {notice&&<p role="status">{notice}</p>}
      {loadError && <div role="alert" className="account-error">{ui.resolve(loadError)} <button className="btn sm" onClick={reloadRights}>重新读取</button></div>}
      {!loaded ? <div className="muted" style={{ padding: 20 }}>{ui.t('common.loading')}</div> : (
        <>
          <div className="account-org-section-head"><strong>{ui.t('plugin.business.title')}<span className="account-count">{selected.length}</span></strong><span>{ui.t('permission.plugin.visibleHint')}</span></div>
          {businessPlugins.length === 0 ? <div className="muted" style={{ padding: 8 }}>{ui.t('plugin.business.empty')}</div> : (
            <div className="account-org-check-grid">
              {businessPlugins.map((p: any) => {
                const grantId = p.kind === 'resource' ? (typeof p.resource_id === 'string' ? p.resource_id.trim() : '') : p.id
                return <label key={p.id} className="account-org-check"><input type="checkbox" checked={!!grantId && selected.includes(grantId)} disabled={busy||!snapshot||!grantId} onChange={() => { if (grantId) toggle(grantId) }} /><span>{p.name}<small>{p.kind === 'capability' ? '能力' : p.kind === 'tool' ? '工具' : '资源'}{!grantId && ' · 资源标识未确认，暂不可分配'}</small></span></label>
              })}
            </div>
          )}
          <div className="account-org-section-head"><strong>{ui.t('permission.control.title')} <span className="account-count">{superAdmin ? new Set([...perms,...permCatalog.filter(p=>!p.explicit && grantable.includes(p.key)).map(p=>p.key)]).size : perms.length}</span></strong><span>{superAdmin ? '可委派的常规操作已选中' : ui.t('permission.manageOperate')}</span></div>
          <div className="account-org-check-grid">
            {permCatalog.map((p) => (
              <label key={p.key} className="account-org-check"><input type="checkbox" checked={finalPerms.includes(p.key)} onChange={() => togglePerm(p.key)} disabled={busy||!snapshot||(!grantable.includes(p.key)&&!perms.includes(p.key))||(superAdmin&&!p.explicit&&grantable.includes(p.key))} /><span>{p.label}<small>{p.key}</small></span></label>
            ))}
            {historicalControls.map(key=><label key={key} className="account-org-check"><input type="checkbox" aria-label={'保留历史控制权限 '+key}
              checked={perms.includes(key)} disabled={busy||!perms.includes(key)} onChange={()=>togglePerm(key)}/><span>{key}<small>历史控制权限，取消勾选后撤回</small></span></label>)}
          </div>
          {historicalData.length>0&&<>
            <div className="account-org-section-head"><strong>历史数据配置</strong><span>仅供核对和撤回。读取资料按实际文件或业务资源授权。</span></div>
            <div className="account-org-check-grid">
              {historicalData.map(key=><label key={key} className="account-org-check"><input type="checkbox" aria-label={'保留历史数据配置 '+key}
                checked={dperms.includes(key)} disabled={busy||!dperms.includes(key)} onChange={()=>toggleDperm(key)}/><span>{key}<small>取消勾选后撤回</small></span></label>)}
            </div>
          </>}
          <div className="account-org-panel-actions">
            <button className="btn" onClick={onClose}>{ui.t('common.cancel')}</button>
            <button className="btn primary" onClick={save} disabled={busy||!snapshot||conflict}>{busy ? ui.t('common.saving') : ui.t('common.save')}</button>
          </div>
        </>
      )}
    </div>
  )
}

// ---------- 组织新增/编辑面板（右侧内联，modal-box 风格） ----------
function OrgFormPanel({ mode, orgId, orgData, orgs, onClose, onSave, onChange }: {
  mode: 'addOrg' | 'editOrg'; orgId?: string; orgData: { name: string; description: string; parent_id?: string | null };
  orgs: any[]; onClose: () => void; onSave: () => void; onChange: (d: { name: string; description: string; parent_id?: string | null }) => void;
}) {
  const ui = useAdminMessages()
  return (
    <div className="account-panel account-org-panel">
      <div className="account-org-panel-head">
        <div><h3>{mode === 'addOrg' ? ui.t('organization.action.add') : ui.t('organization.form.edit')}</h3><p className="account-subtitle">{ui.t('organization.form.hierarchyHint')}</p></div>
        <button className="btn sm" onClick={onClose} aria-label={ui.t('organization.form.closeAria')}>{ui.t('common.close')}</button>
      </div>
      <label className="account-org-field">
        {ui.t('organization.field.name')}<input className="cfg-input" dir="auto" value={orgData.name} onChange={(e) => onChange({ ...orgData, name: e.target.value })} autoFocus placeholder={ui.t('organization.field.nameExample')} />
      </label>
      {mode === 'addOrg' && (
        <label className="account-org-field">
          {ui.t('organization.field.parent')}<select className="cfg-select" value={orgData.parent_id || ''} onChange={(e) => onChange({ ...orgData, parent_id: e.target.value || null })}>
            <option value="">{ui.t('organization.field.noParent')}</option>
            {orgs.filter((o) => o.id !== orgId).map((o) => <option key={o.id} value={o.id}>{ui.bidi(o.name)}</option>)}
          </select>
        </label>
      )}
      <label className="account-org-field">
        {ui.t('organization.field.description')}<textarea className="cfg-textarea" dir="auto" value={orgData.description} onChange={(e) => onChange({ ...orgData, description: e.target.value })} placeholder={ui.t('organization.field.descriptionExample')} />
      </label>
      <div className="account-org-panel-actions">
        <button className="btn" onClick={onClose}>{ui.t('common.cancel')}</button>
        <button className="btn primary" onClick={onSave}>{ui.t('common.save')}</button>
      </div>
    </div>
  )
}

// ---------- 账号编辑内页（资料 / 权限 / 状态，都在内页执行） ----------
function AccountDetail({ accountId, tenantId, orgs, onBack, onSaved, onDeleted, embedded = false }: {
  accountId: string | null; tenantId: string; orgs: any[]; embedded?: boolean; onDeleted?:()=>void;
  onBack: () => void; onSaved: () => void;
}) {
  const ui = useAdminMessages()
  const { confirm } = useDialog()
  const [error, setError] = useState<LocalizedText>('')
  const [busy, setBusy] = useState(false)
  const [username, setUsername] = useState('')
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [inviteMember,setInviteMember]=useState(false)
  const [issuedInvite,setIssuedInvite]=useState<MemberInvitation|null>(null)
  const [orgId, setOrgId] = useState('')
  const [status, setStatus] = useState('active')
  const [perms, setPerms] = useState<string[]>([])
  const [excludedPerms, setExcludedPerms] = useState<string[]>([])
  const [phone, setPhone] = useState('')
  const [email, setEmail] = useState('')
  const [phoneConfirmed, setPhoneConfirmed] = useState(false)
  const [emailConfirmed, setEmailConfirmed] = useState(false)
  const [smsOn, setSmsOn] = useState(false)
  const [emailOn, setEmailOn] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [pwdOpen, setPwdOpen] = useState(false)
  const [newPwd, setNewPwd] = useState('')
  const [chatChoices, setChatChoices] = useState<any[]>([])
  const [chatFoundation,setChatFoundation]=useState<any[]>([])
  const [chatMounted, setChatMounted] = useState<Set<string>>(new Set())
  const [chatReady, setChatReady] = useState(false)
  const [chatError, setChatError] = useState<LocalizedText>('')
  const [chatBusy, setChatBusy] = useState<string | null>(null)
  const chatOwner = useRef(accountId)
  chatOwner.current = accountId

  const loadChat = async () => {
    if (!accountId) return
    const owner = accountId
    setChatReady(false); setChatError(''); setChatChoices([]); setChatMounted(new Set()); setChatBusy(null)
    try {
      const d: any = await jfetch(`${API}/accounts/${encodeURIComponent(accountId)}/asset-mounts`)
      if (chatOwner.current !== owner) return
      if (!Array.isArray(d?.available) || !Array.isArray(d?.mounted)) throw ui.error('account.chatCapabilities.invalidResponse')
      const picked = new Set<string>(d.mounted.map((m: any) => `${m.asset_type}:${m.asset_id}`))
      setChatFoundation(d.foundation||[])
      const choices = [...d.available,...(d.unavailable||[]).map((r:any)=>({...r,unavailable:true}))]
      for (const m of d.mounted) if (!choices.some(c => c.asset_type === m.asset_type && c.asset_id === m.asset_id)) choices.push({ ...m, name: '保留的旧选择', reason:'不参与当前可选插件装配；清理记录不停止基础供给', retained:true, unavailable: true })
      setChatChoices(choices); setChatMounted(picked); setChatReady(true)
    } catch (e) { if (chatOwner.current === owner) setChatError(ui.failure(e)) }
  }
  useEffect(() => { void loadChat() }, [accountId, tenantId])
  const toggleChatChoice = async (row: any) => {
    if (!chatReady || chatBusy || !accountId) return
    const owner = accountId
    const key = `${row.asset_type}:${row.asset_id}`, added = chatMounted.has(key)
    setChatBusy(key); setChatError('')
    try {
      await jfetch(`${API}/accounts/${encodeURIComponent(accountId)}/asset-mounts`, { method: added ? 'DELETE' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ asset_type: row.asset_type, asset_id: row.asset_id }) })
      if (chatOwner.current !== owner) return
      setChatMounted(prev => { const next = new Set(prev); if (added) next.delete(key); else next.add(key); return next })
      window.dispatchEvent(new Event('conversation-shortcuts-changed'))
    } catch (e) { if (chatOwner.current === owner) setChatError(ui.failure(e)) } finally { if (chatOwner.current === owner) setChatBusy(null) }
  }

  const isNew = accountId === null
  const [options,setOptions] = useState<PermissionOptions|null>(null)
  const [optionsError,setOptionsError] = useState('')
  useEffect(() => {
    if (!isNew) return
    let active = true
    jfetch(API+'/admin/account-permission-options').then(value=>{if(active)setOptions(value)})
      .catch(e=>{if(active)setOptionsError(String(e))})
    return () => {active=false}
  }, [isNew,tenantId])
  const available = (options?.catalog || []).filter(row=>options?.grantable.includes(row.key))
  const permissionGroups = [...new Set(available.map(row=>row.group))].map(name=>({name,items:available.filter(row=>row.group===name)}))

  useEffect(() => {
    // 短信/邮件插件生效时才显示「确认为发送用」开关（已登记 + 未归档 + 未停用/失败）
    jfetch(`${API}/plugins/unified`).then((list: any[]) => {
      const on = (plugin: string) => list.some((p: any) => p.plugin === plugin && !p.archived && !['stopped', 'failed', 'quarantined'].includes(p.state))
      setSmsOn(on('sms')); setEmailOn(on('email'))
    }).catch(() => {})
    if (isNew) { setLoaded(true); return }
    jfetch(`${API}/accounts?tenant_id=${tenantId}`).then((list: any[]) => {
      const a = list.find((x: any) => x.id === accountId)
      if (a) {
        setUsername(a.username); setName(a.name); setOrgId(a.org_id || '')
        setStatus(a.status || 'active'); setPerms(a.permission_add ?? a.permissions ?? [])
        setExcludedPerms(a.permission_remove || [])
        setPhone(a.phone || ''); setEmail(a.email || '')
        setPhoneConfirmed(!!a.phone_confirmed); setEmailConfirmed(!!a.email_confirmed)
        setLoaded(true)
      }
    }).catch(() => { setError(ui.error('account.error.load')); setLoaded(true) })
  }, [accountId, tenantId])

  const togglePerm = (key: string) => setPerms((p) => (p.includes(key) ? p.filter((x) => x !== key) : [...p, key]))
  const applyTemplate = (t: string[]) => {if(options)setPerms(applyAccountTemplate(t,perms,options))}
  const inheritedPerms: string[] = orgs.find(o => o.id === orgId)?.permissions || []
  const exclusionKeys = [...new Set([...available.map(row=>row.key), ...inheritedPerms, ...perms, ...excludedPerms])]
  const hasPlatformAdmin = [...inheritedPerms, ...perms].includes('platform:admin') && !excludedPerms.includes('platform:admin')
  const toggleExcluded = (key: string) => setExcludedPerms(p => p.includes(key) ? p.filter(x => x !== key) : [...p, key])

  const save = async () => {
    if (!name.trim()) { setError(ui.error('account.error.nameRequired')); return }
    setBusy(true); setError('')
    const base = { name: name.trim(), org_id: orgId || null, status, ...(isNew ? {permissions: perms, permission_remove: excludedPerms} : {}), phone: phone.trim(), email: email.trim(), phone_confirmed: phoneConfirmed, email_confirmed: emailConfirmed }
    try {
      if (isNew) {
        if (!username.trim()) { setError('请填写登录账号'); setBusy(false); return }
        const created=await jfetch(`${API}/accounts`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...base, tenant_id: tenantId, username: username.trim(), password:inviteMember?'':password, invite_member:inviteMember }) })
        if(inviteMember){if(!created.invitation?.token)throw Error('未能取得邀请链接，请到该成员的账号安全页核对');setIssuedInvite(created.invitation);return}
      } else {
        await jfetch(`${API}/accounts/${accountId}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(base) })
      }
      onSaved()
    } catch (e) { setError(ui.failure(e)) } finally { setBusy(false) }
  }

  const resetPwd = async () => {
    if (!newPwd) { setError(ui.error('account.error.passwordRequired')); return }
    try {
      await jfetch(`${API}/accounts/${accountId}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, password: newPwd }) })
      setPwdOpen(false); setNewPwd('')
    } catch (e) { setError(ui.failure(e)) }
  }

  const remove = async () => {
    if (!(await confirm({ title: ui.message('account.confirm.deleteTitle'), message: ui.message('account.confirm.deleteMessage',{username}), danger: true, object: username }))) return
    try { await jfetch(`${API}/accounts/${accountId}`, { method: 'DELETE' }); (onDeleted || onSaved)() } catch (e) { setError(String(e)) }
  }

  if (!loaded) return <section className="view account-admin"><div className="detail account-shell"><p role="status">{ui.t('account.loading')}</p><button className="btn sm" onClick={onBack}>{ui.t('account.action.backList')}</button></div></section>
  if (issuedInvite) return <section className="view account-admin"><div className="detail account-shell"><InvitationLink invitation={issuedInvite} done={onSaved}/></div></section>

  return (
    <section className="view account-admin account-detail">
      <div className="detail account-shell">
        {!embedded && <header className="account-page-head">
          <div><h2>{isNew ? '新增账号' : name || '编辑账号'}</h2><p className="account-subtitle">{isNew ? '填写基本资料，并设置账号的访问权限。' : `${username} · 账号资料与访问权限`}</p></div>
          <button className="btn" disabled={busy} onClick={onBack}>返回账号列表</button>
        </header>}
        {error && <div className="account-error" role="alert">{ui.resolve(error)}</div>}
        <div className="account-editor-grid">
          <div className="account-profile-column">
            <section className="card account-panel">
              <div className="account-section-head"><h3>{ui.t('account.section.basic')}</h3>{!isNew && <span className={`badge ${status === 'active' ? 'formal' : 'pending'}`}>{status === 'active' ? ui.t('tenant.action.toggleEnable') : ui.t('tenant.action.toggleDisable')}</span>}</div>
              <div className="account-fields">
                {isNew && <label className="detail-field"><span>{ui.t('account.field.login')}</span><input className="cfg-input" value={username} onChange={e => setUsername(e.target.value)} placeholder="输入登录账号" autoFocus autoComplete="off" /></label>}
                <label className="detail-field"><span>姓名</span><input className="cfg-input" value={name} onChange={e => setName(e.target.value)} placeholder="输入姓名" /></label>
                <label className="detail-field"><span>{ui.t('account.column.organization')}</span><select className="cfg-select" value={orgId} onChange={e => setOrgId(e.target.value)}><option value="">未分组</option>{orgs.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
                <div className="detail-field"><span>电话</span><input className="cfg-input" type="tel" value={phone} onChange={e => setPhone(e.target.value)} placeholder="填写联系电话" />{smsOn && <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12, color: 'var(--ink-2)', cursor: 'pointer' }}><span className="switch"><input type="checkbox" checked={phoneConfirmed} onChange={e => setPhoneConfirmed(e.target.checked)} /><span /></span>确认为短信发送手机号</label>}</div>
                <div className="detail-field"><span>邮箱</span><input className="cfg-input" type="email" value={email} onChange={e => setEmail(e.target.value)} placeholder="填写邮箱地址" />{emailOn && <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12, color: 'var(--ink-2)', cursor: 'pointer' }}><span className="switch"><input type="checkbox" checked={emailConfirmed} onChange={e => setEmailConfirmed(e.target.checked)} /><span /></span>确认为邮件发送地址</label>}</div>
                {isNew && <label className="detail-field"><span>开通方式</span><select className="cfg-select" value={inviteMember?'invite':'direct'} onChange={e=>setInviteMember(e.target.value==='invite')}>
                  <option value="direct">直接创建账号</option><option value="invite">发出一次性邀请，由成员设置密码</option></select></label>}
                {isNew && !inviteMember && <label className="detail-field"><span>初始密码</span><input className="cfg-input" type="password" autoComplete="new-password" value={password} onChange={e => setPassword(e.target.value)} placeholder="留空表示不设" /></label>}
                {!isNew && <label className="detail-field"><span>账号状态</span><select className="cfg-select" value={status} onChange={e => setStatus(e.target.value)}><option value="active">启用</option><option value="disabled">停用</option></select></label>}
              </div>
            </section>
            {!isNew && <section className="card account-panel account-security">
              <h3>{ui.t('account.security.title')}</h3>
              {accountId && <MemberInvitationControl accountId={accountId}/>}
              <div className="account-security-row"><div><strong>登录密码</strong><p>管理员可为此账号重置密码。</p></div>{!pwdOpen && <button className="btn sm" disabled={busy} onClick={() => setPwdOpen(true)}>重置密码</button>}</div>
              {pwdOpen && <div className="account-password"><label className="detail-field"><span>新密码</span><input className="cfg-input" type="password" autoComplete="new-password" value={newPwd} onChange={e => setNewPwd(e.target.value)} autoFocus /></label><div className="account-inline-actions"><button className="btn primary sm" disabled={busy} onClick={resetPwd}>确认重置</button><button className="btn sm" disabled={busy} onClick={() => { setPwdOpen(false); setNewPwd('') }}>取消重置</button></div></div>}
              <div className="account-security-row account-delete"><div><strong>删除账号</strong><p>删除前将再次确认账号。</p></div><button className="btn sm" disabled={busy} onClick={remove}>删除账号</button></div>
            </section>}
          </div>
          <section className="card account-panel account-permissions">
            {isNew && <>
            {optionsError && <ErrorBanner>{optionsError}</ErrorBanner>}
            <div className="account-section-head"><h3>账号附加权限</h3><span className="account-count">已选 {perms.length} 项</span></div>
            <div className="account-inheritance"><strong>继承自 · {orgs.find(o => o.id === orgId)?.name || '未分组'}</strong><p>以下为账号额外附加权限。取消勾选不会移除组织已授予的权限。</p></div>
            <div className="account-template"><span>快速套用</span><div className="account-inline-actions">{Object.entries(options?.templates || {}).map(([tname, tperms]) => <button key={tname} className="btn sm" onClick={() => applyTemplate(tperms)}>{tname}</button>)}</div><small>套用模板会替换本页勾选，保存后生效。</small></div>
            {permissionGroups.map(g => <fieldset className="account-perm-group" key={g.name}><legend>{g.name}</legend><div className="account-perm-grid">{g.items.map(it => <PermRow key={it.key} label={it.label} on={perms.includes(it.key)} onChange={() => togglePerm(it.key)} />)}</div></fieldset>)}
            <fieldset className="account-perm-group"><legend>排除权限 · 已选 {excludedPerms.length} 项</legend>
              <p className="muted">排除优先于组织继承和账号附加权限，保存后生效。取消排除后恢复原有授权。</p>
              {hasPlatformAdmin && <p className="muted">平台管理员保留最高管理权限，排除单项权限不会限制其管理能力；需同时移除平台管理员权限。</p>}
              <div className="account-perm-grid">{exclusionKeys.map(key => <PermRow key={key} label={`排除 · ${permLabel(key)}`} on={excludedPerms.includes(key)} onChange={() => toggleExcluded(key)} />)}</div>
            </fieldset></>}
            {!isNew && <div className="account-perm-group">
              {chatReady&&<p className="muted">{ui.t('account.systemSupply',{statusList:chatFoundation.map(r=>`${ui.bidi(r.name)} (${r.status==='ready'?ui.t('account.foundation.ready'):ui.t('account.foundation.unavailable')})`).join(' · ')||ui.t('account.foundation.noResponse')})}</p>}
              <div className="account-section-head"><h3>{ui.t('account.chatCapabilities.title')}</h3><span className="account-count">{ui.t('account.chatCapabilities.counts',{availableCount:ui.number(chatChoices.filter(r=>!r.unavailable&&chatMounted.has(`${r.asset_type}:${r.asset_id}`)).length),retainedCount:ui.number(chatMounted.size)})}</span></div>
              <p className="muted">{ui.t('account.chatCapabilities.hint')}</p>
              {chatError && <div role="alert">{ui.resolve(chatError)}<button className="btn sm" onClick={() => void loadChat()}>{ui.t('common.retry')}</button></div>}
              {!chatReady && !chatError ? <p role="status">{ui.t('account.chatCapabilities.loading')}</p> : chatReady && chatChoices.length === 0 ? <p className="muted">{ui.t('account.chatCapabilities.empty')}</p> : <div className="account-perm-grid">{chatChoices.map(row => {
                const key = `${row.asset_type}:${row.asset_id}`, added = chatMounted.has(key)
                return <label className="perm-row" key={key}><input type="checkbox" checked={added} disabled={!chatReady || chatBusy !== null || (row.unavailable && !added)} onChange={() => toggleChatChoice(row)} /><span><bdi>{row.retained ? ui.t('account.chatCapabilities.retainedName') : row.name}</bdi>{row.unavailable ? ' · ' + (row.retained ? ui.t('account.chatCapabilities.retainedReason') : row.reason||ui.t('account.chatCapabilities.unavailable')) : ''}</span></label>
              })}</div>}
            </div>}
          </section>
        </div>
        <footer className="account-savebar"><span>{ui.t('account.savebar.hint')}</span><button className="btn primary" onClick={save} disabled={busy || (isNew && !options)}>{busy ? ui.t('common.saving') : isNew ? ui.t('account.action.create') : ui.t('account.action.saveChanges')}</button></footer>
      </div>
    </section>
  )
}

// ---------- 能力治理 ----------
const TAG_CLS: Record<string, string> = { input: 'in', in: 'in', proc: 'proc', know: 'know', out: 'out', man: 'man' }
const TAG_LABEL_KEYS: Record<string, string> = { input: 'capability.editor.inputs', in: 'capability.editor.inputs', proc: 'editor.tag.process', know: 'editor.tag.knowledge', out: 'capability.editor.outputs', man: 'editor.tag.confirmation' }
const QUICK_LABEL_KEYS: Record<string,string> = {'改目标':'editor.quick.goal','改输入':'editor.quick.inputs','改输出':'editor.quick.outputs','加步骤':'editor.quick.step','加规则':'editor.quick.rule','引用资源':'editor.quick.resource','加样例':'editor.quick.example'}
const CIRCLED = ['⓪', '①', '②', '③', '④', '⑤', '⑥', '⑦', '⑧', '⑨']
function circled(n: number) { return n >= 1 && n <= 9 ? CIRCLED[n] : `${n}.` }
function outTypeLabel(type: string, ui: ReturnType<typeof useAdminMessages>) { return ['enum','number','text'].includes(type) ? ui.t('editor.type.'+type) : type }

function specOf(c: Cap): CapSpec | null {
  const v = c.versions.find((x) => x.status === 'pending')
    || c.versions.find((x) => x.status === 'formal' && x.version_no === c.active_version_no && (x.minor_no || 0) === (c.active_minor_no || 0))
    || c.versions[0]
  return v?.spec || null
}
function capStatus(c: Cap): 'formal' | 'pending' | 'draft' {
  if (c.versions.some((v) => v.status === 'pending')) return 'pending'
  if (c.active_version_no > 0) return 'formal'
  return 'draft'
}
function capVersionLabel(c: Cap): string {
  if (c.versions.some((v) => v.status === 'pending')) return '待发布'
  if (c.active_version_no > 0) return `v${c.active_version_no}.${c.active_minor_no || 0}`
  return '草稿'
}

function StatusBadge({ status }: { status: 'formal' | 'pending' | 'draft' }) {
  const ui = useAdminMessages()
  if (status === 'pending') return <span className="badge pending">{ui.t('capability.status.pending')}</span>
  if (status === 'formal') return <span className="badge formal">{ui.t('capability.status.formal')}</span>
  return <span className="badge">{ui.t('capability.status.draft')}</span>
}

function SecTitle({ no, hint, children }: { no?: string; hint?: string; children: ReactNode }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6, fontSize: 12.5, fontWeight: 650, color: 'var(--ink-2)', marginBottom: 10 }}>
      {no && <span style={{ width: 18, height: 18, borderRadius: 6, background: 'var(--accent-soft)', color: 'var(--accent)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 10.5, fontWeight: 700, flexShrink: 0 }}>{no}</span>}
      {children}
      {hint && <span style={{ marginInlineStart: 'auto', fontSize: 10.5, color: 'var(--ink-3)', fontWeight: 400 }}>{hint}</span>}
    </div>
  )
}

function FlowArrow() {
  return <svg style={{ color: 'var(--ink-3)', width: 14, height: 14, margin: '3px 0' }} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m6 9 6 6 6-6" /></svg>
}

// ---------- 受控对话（R15）：护栏 + 快捷 + 复述确认 ----------
function newStep(name: string, desc = ''): CapStep {
  return { id: '', name, desc, resources: [], rules: [], exception: '', gate: '', process_doc: '', output_format: '' }
}
function newOut(name: string): CapOutputField {
  return { name, type: 'text', desc: '', optional: false }
}
type ChatIntent = { summary: LocalizedText; apply: (s: CapSpec) => CapSpec }

function buildIntent(kind: string, value: string, ui: ReturnType<typeof useAdminMessages>): ChatIntent | null {
  const v = value.trim()
  if (!v) return null
  const split = () => v.split(/[,，、\n]/).map((x) => x.trim()).filter(Boolean)
  if (kind === '改目标') return { summary: ui.message('editor.patch.goal',{value:v}), apply: (s) => ({ ...s, goal: v }) }
  if (kind === '改输入') return { summary: ui.message('editor.patch.inputs',{value:split().join('、')}), apply: (s) => ({ ...s, inputs: split() }) }
  if (kind === '改输出') return { summary: ui.message('editor.patch.outputs',{value:split().join('、')}), apply: (s) => ({ ...s, outputs: split().map((n) => newOut(n)) }) }
  if (kind === '加步骤') return { summary: ui.message('capability.editor.addStep',{name:v}), apply: (s) => ({ ...s, ability: { steps: [...(s.ability?.steps || []), newStep(v)] } }) }
  if (kind === '加规则') return {
    summary: ui.message('capability.editor.addRule',{rule:v}),
    apply: (s) => { const steps = [...(s.ability?.steps || [])]; if (!steps.length) steps.push(newStep(ui.t('editor.defaultStep',{number:ui.number(1)}))); steps[0] = { ...steps[0], rules: [...(steps[0].rules || []), v] }; return { ...s, ability: { steps } } },
  }
  if (kind === '引用资源') return {
    summary: ui.message('capability.editor.addResource',{resource:v}),
    apply: (s) => { const steps = [...(s.ability?.steps || [])]; if (!steps.length) steps.push(newStep(ui.t('editor.defaultStep',{number:ui.number(1)}))); steps[0] = { ...steps[0], resources: [...(steps[0].resources || []), { target: v, tag: 'know' }] }; return { ...s, ability: { steps } } },
  }
  return null
}

type CapStepPatch = { name: string; desc: string; rules?: string[] }
type CapPatch = { goal?: string; inputs?: string[]; outputs?: string[]; steps?: CapStepPatch[]; steps_add?: { name: string; desc: string }[]; rules_add?: string[]; refs_add?: string[] }

function applyPatch(s: CapSpec, p: CapPatch, defaultStepName: string): CapSpec {
  const out: CapSpec = { ...s }
  if (p.goal) out.goal = p.goal
  if (p.inputs?.length) out.inputs = p.inputs
  if (p.outputs?.length) out.outputs = p.outputs.map((n) => newOut(n))
  let steps: CapStep[]
  if (p.steps?.length) {
    // 完整重述流程 → 替换旧流程（不与旧步骤混合），规则跟着所属步骤走
    steps = p.steps.map((st) => ({ ...newStep(st.name, st.desc), rules: st.rules || [] }))
  } else {
    steps = [...(s.ability?.steps || [])]
    for (const st of p.steps_add || []) steps.push(newStep(st.name, st.desc))
    for (const r of p.rules_add || []) {
      if (!steps.length) steps.push(newStep(defaultStepName))
      steps[0] = { ...steps[0], rules: [...(steps[0].rules || []), r] }
    }
    for (const t of p.refs_add || []) {
      if (!steps.length) steps.push(newStep(defaultStepName))
      steps[0] = { ...steps[0], resources: [...(steps[0].resources || []), { target: t, tag: 'know' }] }
    }
  }
  if (steps.length) out.ability = { steps }
  return out
}

function patchSummary(p: CapPatch, ui: ReturnType<typeof useAdminMessages>): LocalizedText[] {
  const lines: LocalizedText[] = []
  if (p.goal) lines.push(ui.message('editor.patch.goal',{value:p.goal}))
  if (p.inputs?.length) lines.push(ui.message('editor.patch.inputs',{value:p.inputs.join('、')}))
  if (p.outputs?.length) lines.push(ui.message('editor.patch.outputs',{value:p.outputs.join('、')}))
  if (p.steps?.length) lines.push(() => ui.t('editor.patch.steps',{count:ui.number(p.steps!.length),value:p.steps!.map(step=>step.name).join('、')}))
  if (p.steps_add?.length) lines.push(ui.message('editor.patch.addSteps',{value:p.steps_add.map(step=>step.name).join('、')}))
  if (p.rules_add?.length) lines.push(ui.message('editor.patch.addRules',{value:p.rules_add.join('；')}))
  if (p.refs_add?.length) lines.push(ui.message('editor.patch.addRefs',{value:p.refs_add.join('、')}))
  return lines
}

// ---------- 能力校准视图（能力定义 + 运行结果展开，不经过对话） ----------
function CalibrationView({ capId }: { capId: string }) {
  const ui = useAdminMessages()
  const [spec, setSpec] = useState<any>(null)
  const [runs, setRuns] = useState<CapabilityHistoryItem[]>([])
  const [query, setQuery] = useState('')
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<LocalizedText>('')
  const [selRun, setSelRun] = useState<string | null>(null)

  const load = () => {
    jfetch(`${API}/capabilities/${capId}`).then((c: any) => {
      const formal = (c.versions || []).find((v: any) => v.status === 'formal' && v.version_no === c.active_version_no && v.minor_no === c.active_minor_no)
      setSpec(formal?.spec || null)
    }).catch(() => setSpec(null))
    jfetch(`${API}/capabilities/${capId}/runs`).then(setRuns).catch(() => setRuns([]))
  }
  useEffect(() => { load() }, [capId])

  const run = async () => {
    if (!query.trim()) return
    setRunning(true); setError('')
    try {
      await jfetch(`${API}/capabilities/${capId}/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ input: { query: query.trim() } }) })
      setQuery(''); setSelRun(null); load()
    } catch (e) { setError(ui.failure(e)) } finally { setRunning(false) }
  }

  return (
    <div>
      {spec && <CapSpecView spec={spec} />}
      <div className="card" style={{ marginBottom: 14 }}>
        <div className="cfg-label" style={{ marginTop: 0 }}>{ui.t('calibration.inputHint')}</div>
        <div style={{ display: 'flex', gap: 8 }}>
          <textarea dir="auto" className="cfg-input" rows={2} style={{ flex: 1, resize: 'none' }} value={query} onChange={(e) => setQuery(e.target.value)} placeholder={ui.t('calibration.placeholder')} />
          <button className="btn primary" onClick={run} disabled={running || !query.trim()}>{ui.t(running ? 'capability.calibration.running' : 'capability.calibration.run')}</button>
        </div>
        {error && <div className="muted" style={{ color: 'var(--danger)', marginTop: 8 }}>{ui.resolve(error)}</div>}
      </div>
      <div className="section-title">{ui.t('capability.calibration.results')}</div>
      <CapabilityRunHistory runs={runs} expandedId={selRun} onExpand={setSelRun} emptyText={ui.t('capability.calibration.empty')} />
    </div>
  )
}

export function CapabilityEditor({ capId, onBack, onDirtyChange }: { capId: string; onBack?: () => void; onDirtyChange?: (dirty:boolean)=>void }) {
  const ui = useAdminMessages()
  const { prompt } = useDialog()
  const [cap, setCap] = useState<Cap | null>(null)
  const [resources, setResources] = useState<Res[]>([])
  const [error, setError] = useState<LocalizedText>('')
  const aiMessage = (display: LocalizedText, intent?: ChatIntent) => ({who:'ai' as const,text:ui.resolve(display),display,intent})
  const [messages, setMessages] = useState<{ who: 'me' | 'ai'; text: string; display?: LocalizedText; intent?: ChatIntent }[]>(() => [aiMessage(ui.message('capability.editor.assistantGreeting'))])
  const [draft, setDraft] = useState('')
  const [localSpec, setLocalSpec] = useState<CapSpec | null>(null)  // 本地未保存草稿（人工点「保存为草稿」才落库，决定账 #22）
  const [inputsText, setInputsText] = useState('')  // 输入框原始文本（受控，onBlur 才拆分成数组）
  const [selNode, setSelNode] = useState<string | null>(null)
  const bodyRef = useRef<HTMLDivElement | null>(null)
  const fileRef = useRef<HTMLInputElement | null>(null)
  const nearBottomRef = useRef(true)
  // 左右分隔：拖动/键盘/双击复位（§12 能力设计空间）
  const gridRef = useRef<HTMLDivElement | null>(null)
  const [leftPct, setLeftPct] = useState(40)
  const [mode, setMode] = useState<'edit' | 'calibrate'>('calibrate')
  const startResize = (e: React.PointerEvent) => {
    e.preventDefault()
    const grid = gridRef.current
    if (!grid) return
    const move = (ev: PointerEvent) => {
      const r = grid.getBoundingClientRect()
      setLeftPct(Math.max(22, Math.min(60, ((ev.clientX - r.left) / r.width) * 100)))
    }
    const up = () => { document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', up) }
    document.addEventListener('pointermove', move)
    document.addEventListener('pointerup', up)
  }
  const onSplitterKey = (e: React.KeyboardEvent) => {
    if (e.key === 'Home') { e.preventDefault(); setLeftPct(40) }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); setLeftPct((p) => Math.max(22, p - 2)) }
    else if (e.key === 'ArrowRight') { e.preventDefault(); setLeftPct((p) => Math.min(60, p + 2)) }
  }

  const reload = async () => {
    const c = await jfetch(`${API}/capabilities/${capId}`).catch(() => null)
    setCap(c)
    setResources(await jfetch(`${API}/resources`).catch(() => [] as Res[]))
    if (c) { setLocalSpec(specOf(c)); setInputsText((specOf(c)?.inputs || []).join('、')) }  // 加载/保存后同步本地草稿
  }
  useEffect(() => { reload().catch(() => {}) }, [capId])

  const spec = localSpec ?? (cap ? specOf(cap) : null)
  const steps = spec?.ability?.steps || []
  const inputs = spec?.inputs || []
  const outputs = spec?.outputs || []

  const resName = (target: string) => { const r = resources.find((x) => x.id === target || x.name === target); return r?.name || target }
  const resTag = (target: string): string => { const r = resources.find((x) => x.id === target || x.name === target); const s = r?.versions.find((v) => v.status === 'formal')?.spec; return s?.tag || 'know' }
  const tagCls = (tag: string) => TAG_CLS[tag] || 'know'
  const inputResources = steps.flatMap((s) => (s.resources || []).filter((r) => r.tag === 'input' || r.tag === 'in'))
  const allStepResources = (() => { const seen = new Set<string>(); const out: { target: string; tag: string }[] = []; for (const s of steps) for (const r of (s.resources || [])) { const key = `${r.target}|${r.tag}`; if (!seen.has(key)) { seen.add(key); out.push({ target: r.target, tag: r.tag }) } } return out })()
  const resourceRefs = (spec?.refs || []).filter((r) => r.kind === 'resource')

  const onChatScroll = () => { const el = bodyRef.current; if (!el) return; nearBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80 }
  useEffect(() => { const el = bodyRef.current; if (el && nearBottomRef.current) el.scrollTop = el.scrollHeight }, [messages])

  const saveSpec = (patch: Partial<CapSpec>) => {
    // 编辑只累积到本地草稿，不落库；点「保存为草稿」才 PUT（决定账 #22 草稿人工保存）
    setLocalSpec((d) => (d ? { ...d, ...patch } : d))
  }
  const dirty = !!localSpec && !!cap && JSON.stringify(localSpec) !== JSON.stringify(specOf(cap))
  useDraftReport(dirty, onDirtyChange)
  const saveDraft = async () => {
    if (!cap || !localSpec) return
    setError('')
    try { await jfetch(`${API}/capabilities/${cap.id}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ spec: localSpec }) }); await reload() } catch (e) { setError(ui.failure(e)) }
  }
const send = async () => {
    const v = draft.trim()
    if (!v || !cap) return
    setMessages((m) => [...m, { who: 'me', text: v }])
    setDraft('')
    try {
      const r = await jfetch(`${API}/capabilities/${cap.id}/intent`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ message: v, history: messages.map((m) => ({ role: m.who === 'me' ? 'user' : 'assistant', content: m.text })) }) })
      const patch: CapPatch = r.patch || {}
      const questions: string[] = Array.isArray(r.questions) ? r.questions : []
      if (r.offtopic) { setMessages((m) => [...m, aiMessage(ui.message('editor.guideFull'))]); return }
      const lines = patchSummary(patch,ui)
      const head = (r.summary && String(r.summary).trim()) || ''
      if (questions.length) {
        const qText = questions.map((q) => `· ${q}`).join('\n')
        if (lines.length) {
          const text = () => (head ? head+'\n' : '') + ui.t('capability.editor.confirmSummary',{changes:lines.map(ui.resolve).join('；'),questions:qText})
          const intent: ChatIntent = { summary: () => lines.map(ui.resolve).join('；'), apply: (s) => applyPatch(s,patch,ui.t('editor.defaultStep',{number:ui.number(1)})) }
          setMessages((m) => [...m, aiMessage(text,intent)])
        } else { setMessages((m) => [...m, aiMessage(ui.message('capability.editor.uncertain',{questions:qText}))]) }
        return
      }
      if (!lines.length) { setMessages((m) => [...m, aiMessage(ui.message('editor.guideFull'))]); return }
      const text = () => (head ? head+'\n' : '') + lines.map(line=>'· '+ui.resolve(line)).join('\n')+'\n'+ui.t('capability.editor.correct')
      const intent: ChatIntent = { summary: () => lines.map(ui.resolve).join('；'), apply: (s) => applyPatch(s,patch,ui.t('editor.defaultStep',{number:ui.number(1)})) }
      setMessages((m) => [...m, aiMessage(text,intent)])
    } catch (e) { setMessages((m) => [...m, aiMessage(ui.message('editor.guideFull'))]) }
  }
  const quick = async (q: string) => {
    if (q === '加样例') { const display = () => '＋'+ui.t(QUICK_LABEL_KEYS[q]); setMessages(m => [...m,{who:'me',text:display(),display},aiMessage(ui.message('editor.exampleUnavailable'))]); return }
    const value = await prompt({ title: ui.message(QUICK_LABEL_KEYS[q]), value: '' })
    if (!value?.trim()) return
    const intent = buildIntent(q,value,ui)
    if (!intent) return
    const display = () => ui.t(QUICK_LABEL_KEYS[q])+'：'+value.trim()
    setMessages(m => [...m,{who:'me',text:display(),display},aiMessage(() => ui.t('editor.youMean',{summary:ui.resolve(intent.summary)}),intent)])
  }
  const confirmIntent = (idx: number) => {
    const m = messages[idx]
    if (!m?.intent || !spec) return
    setLocalSpec(m.intent.apply(spec))  // 应用到本地草稿，不落库
    setMessages((mm) => [...mm.map((x, j) => (j === idx ? { ...x, intent: undefined } : x)), aiMessage(ui.message('capability.editor.confirmed'))])
  }

  const selIdx = selNode ? steps.findIndex((s, i) => (s.id || `step-${i}`) === selNode) : -1
  const selStep = selIdx >= 0 ? steps[selIdx] : null

  if (!cap) return <section className="view"><div className="muted" style={{ padding: 40 }}>{ui.t('usage.loading')}</div></section>

  if (mode === 'calibrate') {
    return (
      <section className="view capability-editor" style={{ padding: 14, gap: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          {onBack && <BackButton label={ui.t('editor.backGovernance')} onClick={onBack} marginBottom={0} />}
          <button className="btn sm" onClick={() => setMode('edit')}>{ui.t('capability.editor.returnEdit')}</button>
          <h2 style={{ margin: 0, fontSize: 16 }}>{ui.t('editor.calibrationHeading',{name:ui.bidi(cap.name)})}</h2>
          <span className="muted" style={{ fontSize: 12 }}>{ui.t('capability.editor.calibrationHint')}</span>
        </div>
        <CalibrationView capId={capId} />
      </section>
    )
  }

  return (
    <section className="view capability-editor" style={{ padding: 14, gap: 16 }}>
      <div className="editor-grid" ref={gridRef} style={{ '--editor-left': `${leftPct}%` } as CSSProperties}>
        <div className="chat-panel">
          <div className="chat-head">
            {onBack && <BackButton label={ui.t('editor.backGovernance')} onClick={onBack} marginBottom={0} />}
            <span style={{ width: 8, height: 8, borderRadius: '50%', background: 'var(--accent)' }} />
            <span>{ui.t('capability.editor.discuss',{capabilityName:ui.bidi(cap.name)})}</span>
            <button className="btn sm primary" style={{ marginLeft: 'auto' }} onClick={() => setMode('calibrate')} title={ui.t('capability.editor.calibrationTitleTip')}>{ui.t('capability.editor.calibrationTitle')}</button>
          </div>
          <div className="chat-body" ref={bodyRef} onScroll={onChatScroll}>
            {messages.map((m, i) => (
              <div key={i} className={`msg ${m.who}`}>
                <span className="who">{ui.t(m.who === 'me' ? 'editor.you' : 'capability.editor.aiLabel')}</span>
                <div className="bub" dir="auto">{ui.resolve(m.display ?? m.text)}</div>
                {m.intent && (<div style={{ display: 'flex', gap: 6, marginTop: 6 }}><button className="btn primary sm" onClick={() => confirmIntent(i)}>{ui.t('capability.editor.confirm')}</button><button className="btn sm" onClick={() => setMessages((mm) => [...mm, aiMessage(ui.message('editor.changeHint'))])}>{ui.t('capability.editor.editRequest')}</button></div>)}
              </div>
            ))}
          </div>
          <div className="chat-quick">{['加步骤', '加规则', '引用资源', '改输入', '改输出', '加样例'].map((q) => <span key={q} className="q" onClick={() => quick(q)}>＋{ui.t(QUICK_LABEL_KEYS[q])}</span>)}</div>
          <div className="chat-input">
            <input ref={fileRef} type="file" style={{ display: 'none' }} onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = ''; if (!f) return; try { const fd = new FormData(); fd.append('file', f); const rec = await jfetch(`${API}/files/upload`, { method: 'POST', body: fd }); setDraft((d) => (d ? `${d} ` : '') + `@${rec.name} `) } catch { setMessages((m) => [...m, aiMessage(ui.message('capability.editor.fileUploadFailed'))]) } }} />
            <button className="btn sm" title={ui.t('capability.editor.attachFile')} onClick={() => fileRef.current?.click()}>📎</button>
            <textarea dir="auto" rows={2} placeholder={ui.t('editor.inputPlaceholder')} value={draft} onChange={(e) => setDraft(e.target.value)} onInput={(e) => { const el = e.currentTarget; el.style.height = 'auto'; el.style.height = Math.min(el.scrollHeight, 160) + 'px' }} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }} />
            <button className="btn primary" onClick={send}>{ui.t('common.send')}</button>
          </div>
        </div>
        <div className="editor-splitter" role="separator" tabIndex={0} aria-label={ui.t('capability.editor.splitterAria')} aria-orientation="vertical" title={ui.t('capability.editor.splitterTip')} onPointerDown={startResize} onDoubleClick={() => setLeftPct(40)} onKeyDown={onSplitterKey} />
        <div className="editor-doc" style={{ display: 'flex', flexDirection: 'column', gap: 12, minWidth: 0 }}>
          {error && <ErrorBanner className="desc-banner" >{ui.resolve(error)}</ErrorBanner>}
          <div className="card" style={{ padding: '12px 16px', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <h2 style={{ fontSize: 16, margin: 0 }}><bdi>{cap.name}</bdi></h2>
            <StatusBadge status={capStatus(cap)} />
            <span className="badge mono">{capStatus(cap)==='formal' ? capVersionLabel(cap) : ui.t('capability.status.'+capStatus(cap))}</span>
            <button className={`btn sm${dirty ? ' primary' : ''}`} onClick={saveDraft} disabled={!dirty} title={ui.t(dirty ? 'editor.saveDraftHint' : 'capability.editor.noUnsavedChanges')}>{ui.t(dirty ? 'capability.editor.saveDraft' : 'editor.saved')}</button>

          </div>
          <div className="card"><SecTitle no="1" hint={ui.t('editor.goalHint')}>{ui.t('capability.editor.goalTitle')}</SecTitle><textarea dir="auto" className="cfg-input" rows={2} style={{ resize: 'none', overflow: 'hidden', minHeight: 44 }} value={spec?.goal || ''} placeholder={ui.t('capability.editor.goalPlaceholder')} onInput={(e) => { const el = e.currentTarget; el.style.height = 'auto'; el.style.height = el.scrollHeight + 'px' }} onChange={(e) => saveSpec({ goal: e.target.value })} /></div>
          <div className="card"><SecTitle no="2" hint={ui.t('editor.inputHint')}>{ui.t('capability.editor.inputTitle')}</SecTitle><textarea dir="auto" className="cfg-input" rows={2} style={{ resize: 'none', overflow: 'hidden', minHeight: 44 }} value={inputsText} placeholder={ui.t('editor.inputsPlaceholder')} onInput={(e) => { const el = e.currentTarget; el.style.height = 'auto'; el.style.height = el.scrollHeight + 'px' }} onChange={(e) => setInputsText(e.target.value)} onBlur={(e) => { saveSpec({ inputs: e.target.value.split(/[、，,]/).map((x) => x.trim()).filter(Boolean) }) }} />{inputResources.length > 0 && (<div style={{ marginTop: 8, display: 'flex', flexWrap: 'wrap', gap: 4 }}>{inputResources.map((r, i) => <span key={`${r.target}-${i}`} className={`tag ${tagCls(r.tag)}`}>{resName(r.target)}</span>)}</div>)}</div>
          <div className="card">
            <SecTitle no="3" hint={ui.t('editor.flowDetailHint')}>{ui.t('capability.editor.flowTitle')}</SecTitle>
            <div className="flow-note">{ui.t('editor.fullFlowHint')}</div>
            <div className="fcol">
              <div className="fnode io"><span className="io-tag">{ui.t('capability.editor.inputs')}</span><div className="nm">{inputs.slice(0, 2).join('、') || ui.t('capability.editor.inputs')}</div></div>
              {steps.length > 0 && <FlowArrow />}
              {steps.map((s, i) => { const nid = s.id || `step-${i}`; return (<Fragment key={nid}><div className={`fnode${selNode === nid ? ' sel' : ''}`} onClick={() => setSelNode(selNode === nid ? null : nid)}><div className="nm">{circled(i + 1)} {s.name || ui.t('editor.unnamedStep')}</div>{(s.resources || []).length > 0 && (<div style={{ display: 'flex', justifyContent: 'center', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>{s.resources.map((r, j) => <span key={`${r.target}-${j}`} className={`tag ${tagCls(r.tag)}`}>{resName(r.target)}</span>)}</div>)}</div>{i < steps.length - 1 && <FlowArrow />}</Fragment>) })}
              <FlowArrow />
              <div className="fnode io"><span className="io-tag">{ui.t('capability.editor.outputs')}</span><div className="nm">{outputs.map((o) => o.name).join('、') || ui.t('capability.editor.outputs')}</div></div>
            </div>
            {selStep && (<div className="node-detail"><div style={{ fontWeight: 650, fontSize: 12.5, marginBottom: 8, color: 'var(--accent)' }}>{circled(selIdx + 1)} {selStep.name}</div><div className="k">{ui.t('editor.description')}</div><div className="v">{selStep.desc || '—'}</div><div className="k">{ui.t('capability.editor.resourceTitle')}</div><div className="v" style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>{(selStep.resources || []).length ? selStep.resources.map((r, j) => <span key={`${r.target}-${j}`} className={`tag ${tagCls(r.tag)}`}>{resName(r.target)}</span>) : <span className="muted">{ui.t('editor.none')}</span>}</div>{(selStep.rules || []).length > 0 && (<><div className="k">{ui.t('editor.rules')}</div><div className="v">{selStep.rules.map((r, j) => <div key={j} style={{ borderBottom: '1px dashed var(--border-soft)', padding: '2px 0' }}>· {r}</div>)}</div></>)}{selStep.exception && <><div className="k">{ui.t('editor.exception')}</div><div className="v" style={{ color: 'var(--danger)' }}>{selStep.exception}</div></>}{selStep.gate && <><div className="k">{ui.t('editor.gate')}</div><div className="v">{selStep.gate}</div></>}{selStep.process_doc && <><div className="k">{ui.t('editor.processDocument')}</div><div className="v">{selStep.process_doc}</div></>}{selStep.output_format && <><div className="k">{ui.t('editor.outputFormat')}</div><div className="v">{selStep.output_format}</div></>}</div>)}
          </div>
          <div className="card"><SecTitle no="4" hint={ui.t('editor.outputHint')}>{ui.t('capability.editor.outputTitle')}</SecTitle>{outputs.length === 0 && <div className="muted">{ui.t('capability.editor.noOutputFields')}</div>}{outputs.map((o) => (<div key={o.name} style={{ display: 'flex', gap: 10, fontSize: 12.5, padding: '4px 0', alignItems: 'flex-start', borderBottom: '1px solid var(--border-soft)' }}><span style={{ fontWeight: 650, flex: '0 0 auto', minWidth: 96, maxWidth: 220, lineHeight: 1.5, wordBreak: 'break-all' }}>{o.name}</span><span className="muted" style={{ lineHeight: 1.5, wordBreak: 'break-word' }}>{outTypeLabel(o.type,ui)}{o.optional ? ' · '+ui.t('editor.optional') : ''}{o.desc ? ` · ${o.desc}` : ''}</span></div>))}</div>
          <div className="card">
            <SecTitle hint={ui.t('editor.resourceHint')}>{ui.t('capability.editor.resourceTitle')}</SecTitle>
            {(allStepResources.length === 0 && resourceRefs.length === 0) && <div className="muted">{ui.t('capability.editor.noResourceRefs')}</div>}
            {allStepResources.map((r) => (<div key={`${r.target}-${r.tag}`} style={{ padding: '5px 0', borderBottom: '1px solid var(--border-soft)', display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}><span className={`tag ${tagCls(r.tag)}`}>{TAG_LABEL_KEYS[r.tag] ? ui.t(TAG_LABEL_KEYS[r.tag]) : r.tag}</span><b style={{ fontWeight: 600 }}>{resName(r.target)}</b></div>))}
            {resourceRefs.map((r, i) => (<div key={`${r.target}-${i}`} style={{ padding: '5px 0', borderBottom: '1px solid var(--border-soft)', display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}><span className={`tag ${tagCls(resTag(r.target))}`}>{TAG_LABEL_KEYS[resTag(r.target)] ? ui.t(TAG_LABEL_KEYS[resTag(r.target)]) : resTag(r.target)}</span><b style={{ fontWeight: 600 }}>{resName(r.target)}</b>{r.role && <span className="muted">· {r.role}</span>}</div>))}
          </div>
        </div>
      </div>
    </section>
  )
}

// ---------- 发布治理 ----------
interface DeduceDiff { field: string; old: string; new: string }
interface DeduceMetrics { runs: number; last_run_at: string | null; steps: { before: number; after: number }; rules: { before: number; after: number }; outputs: { before: number; after: number }; inputs: { before: number; after: number } }
interface DeduceResult { capability_id: string; version_no: number; diff: DeduceDiff[]; metrics: DeduceMetrics; conflicts: { capability_id: string; version_no: number; instance_id: string; diffs: DeduceDiff[] }[]; samples: { input: unknown; output: unknown; created_at: string }[] }

export function PublishView() {
  const ui = useAdminMessages()
  const { confirm } = useDialog()
  const [queue, setQueue] = useState<{ type: string; id: string; name: string; pending_versions: number[] }[]>([])
  const [caps, setCaps] = useState<Cap[]>([])
  const [resources, setResources] = useState<Res[]>([])
  const [sel, setSel] = useState<{ type: string; id: string } | null>(null)
  const [error, setError] = useState<LocalizedText>('')

  const reload = () => {
    jfetch(`${API}/publish/queue`).then(setQueue).catch((e) => setError(ui.failure(e)))
    jfetch(`${API}/capabilities`).then(setCaps).catch(() => setCaps([]))
    jfetch(`${API}/resources`).then(setResources).catch(() => setResources([]))
  }
  useEffect(() => { reload() }, [])

  const selCap = sel?.type === 'capability' ? caps.find((c) => c.id === sel.id) || null : null
  const selRes = sel?.type === 'resource' ? resources.find((r) => r.id === sel.id) || null : null
  const capPending = selCap?.versions.find((v) => v.status === 'pending')
  const formalCaps = caps.filter((c) => c.active_version_no > 0)
  const hasFormal = !!selCap && selCap.active_version_no > 0
  const nextMinor = selCap ? `v${selCap.active_version_no || 1}.${hasFormal ? (selCap.active_minor_no || 0) + 1 : 0}` : ''
  const nextMajor = selCap ? `v${(selCap.active_version_no || 0) + 1}.0` : ''

  const [deduce, setDeduce] = useState<DeduceResult | null>(null)
  const [deduceState, setDeduceState] = useState<'idle' | 'loading' | 'ok' | 'error'>('idle')
  useEffect(() => {
    if (selCap && capPending) {
      let stale = false
      setDeduceState('loading')
      setDeduce(null)
      jfetch(`${API}/capabilities/${selCap.id}/deduce`)
        .then((d) => { if (!stale) { setDeduce(d); setDeduceState('ok') } })
        .catch(() => { if (!stale) setDeduceState('error') })
      return () => { stale = true }
    }
    setDeduce(null)
    setDeduceState('idle')
  }, [selCap?.id, capPending?.version_no])

  const publish = async (t: string, id: string, major = false) => {
    const name = t === 'capability' ? selCap?.name : selRes?.name
    const ver = t === 'capability' ? (major ? nextMajor : nextMinor) : ''
    const messageKey = t === 'capability' ? (major ? 'capability.publish.confirmMajorCapability' : 'capability.publish.confirmCapability') : 'capability.publish.confirmResource'
    const ok = await confirm({ title: ui.message('capability.publish.reviewTitle'), message: ui.message(messageKey,{name:ui.bidi(name || ''),...(ver ? {version:ui.bidi(ver)} : {})}), okText: ui.message('capability.publish.confirmButton') })
    if (!ok) return
    setError('')
    const base = t === 'capability' ? 'capabilities' : 'resources'
    const url = `${API}/${base}/${id}/publish${t === 'capability' && major ? '?major=true' : ''}`
    try { await jfetch(url, { method: 'POST' }); await reload() } catch (e) { setError(ui.failure(e)) }
  }
  const reject = async (t: string, id: string) => {
    setError('')
    const base = t === 'capability' ? 'capabilities' : 'resources'
    try { await jfetch(`${API}/${base}/${id}/reject`, { method: 'POST' }); await reload() } catch (e) { setError(ui.failure(e)) }
  }
  const rollback = async (id: string) => {
    setError('')
    try { await jfetch(`${API}/capabilities/${id}/rollback`, { method: 'POST' }); await reload() } catch (e) { setError(ui.failure(e)) }
  }

  // ---------- 全宽详情 ----------
  if (sel) {
    return (
      <section className="view" style={{ justifyContent: 'center' }}>
        <div style={{ flex: 1, width: '100%' }}>
          {error && <ErrorBanner className="desc-banner" style={{ marginBottom: 10 }}>{ui.resolve(error)}</ErrorBanner>}
          <BackButton label={ui.t('common.back')} onClick={() => setSel(null)} />

          {selCap && (<>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', margin: '10px 0' }}>
              <h2><bdi>{selCap.name}</bdi></h2>
              <StatusBadge status={capStatus(selCap)} />
              <span className="badge mono">{capStatus(selCap)==='formal' ? capVersionLabel(selCap) : ui.t('capability.status.'+capStatus(selCap))}</span>
            </div>
            {capPending && (
              <div className="card" style={{ margin: '12px 0' }}>
                <SecTitle hint={ui.t('capability.review.hint')}>{ui.t('capability.review.diffTitle')}</SecTitle>
                {deduceState === 'loading' && <div className="muted">{ui.t('capability.review.loading')}</div>}
                {deduceState === 'error' && <ErrorBanner className="desc-banner" style={{ margin: '8px 0' }}>{ui.t('capability.review.failed')}</ErrorBanner>}
                {deduceState === 'ok' && (deduce?.diff || []).length === 0 && <div className="muted">{ui.t('capability.review.noDiff')}</div>}
                {deduceState === 'ok' && (deduce?.diff || []).map((d, i) => (
                  <div key={i} style={{ padding: '5px 0', borderBottom: '1px solid var(--border-soft)' }}>
                    <b style={{ fontSize: 12.5, marginRight: 8 }}>{d.field}</b>
                    <span className="d-chg" style={{ fontSize: 12.5 }}>{d.old || '—'} → {d.new || '—'}</span>
                  </div>
                ))}
                {deduceState === 'ok' && deduce && (
                  <div className="muted" style={{ marginTop: 8, fontSize: 12, lineHeight: 1.7 }}>
                    {ui.t('capability.review.metrics',{runs:ui.number(deduce.metrics.runs),stepsBefore:ui.number(deduce.metrics.steps.before),stepsAfter:ui.number(deduce.metrics.steps.after),rulesBefore:ui.number(deduce.metrics.rules.before),rulesAfter:ui.number(deduce.metrics.rules.after),outputsBefore:ui.number(deduce.metrics.outputs.before),outputsAfter:ui.number(deduce.metrics.outputs.after),inputsBefore:ui.number(deduce.metrics.inputs.before),inputsAfter:ui.number(deduce.metrics.inputs.after)})}
                  </div>
                )}
                <div style={{ display: 'flex', gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
                  {!hasFormal ? (
                    <button className="btn primary" disabled={deduceState !== 'ok'} onClick={() => publish('capability', selCap.id)}>{ui.t('capability.publish.initial')}</button>
                  ) : (
                    <>
                      <button className="btn primary" disabled={deduceState !== 'ok'} onClick={() => publish('capability', selCap.id)}>{ui.t('capability.publish.minor',{version:ui.bidi(nextMinor)})}</button>
                      <button className="btn" disabled={deduceState !== 'ok'} onClick={() => publish('capability', selCap.id, true)}>{ui.t('capability.publish.major',{version:ui.bidi(nextMajor)})}</button>
                    </>
                  )}
                  <button className="btn" onClick={() => reject('capability', selCap.id)}>{ui.t('capability.publish.reject')}</button>
                </div>
                {hasFormal && <div className="muted" style={{ marginTop: 6, fontSize: 12 }}>{ui.t('capability.publish.versioningHint')}</div>}
              </div>
            )}
            <div className="card" style={{ margin: '12px 0' }}>
              <SecTitle hint={ui.t('capability.conflict.hint')}>{ui.t('capability.conflict.title')}</SecTitle>
              {deduceState === 'loading' && <div className="muted">{ui.t('capability.conflict.loading')}</div>}
              {deduceState === 'error' && <div className="muted">{ui.t('capability.conflict.unavailable')}</div>}
              {deduceState === 'ok' && (deduce?.conflicts || []).length === 0 && <div className="muted">{ui.t('capability.conflict.empty')}</div>}
              {deduceState === 'ok' && (deduce?.conflicts || []).map((c) => (
                <div key={c.instance_id} style={{ padding: '8px 0', borderBottom: '1px solid var(--border-soft)' }}>
                  <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 4 }}>{ui.t('capability.instance.localChanges',{instanceId:ui.bidi(c.instance_id.slice(0,8))})}</div>
                  {c.diffs.map((d, i) => (
                    <div key={i} style={{ fontSize: 12, color: 'var(--ink-2)', padding: '2px 0' }}>
                      <b style={{ marginRight: 6 }}>{d.field}</b><span className="d-chg">{d.old || '—'} → {d.new || '—'}</span>
                    </div>
                  ))}
                </div>
              ))}
            </div>
            {capPending && (
              <div className="card" style={{ margin: '12px 0' }}>
                <SecTitle hint={ui.t('capability.history.hint')}>{ui.t('capability.history.samples')}</SecTitle>
                {deduceState === 'ok' && (deduce?.samples || []).length === 0 && <div className="muted">{ui.t('capability.history.empty')}</div>}
                {deduceState === 'ok' && (deduce?.samples || []).map((s, i) => (
                  <div key={i} style={{ padding: '6px 0', borderBottom: '1px solid var(--border-soft)', fontSize: 12.5 }}>
                    <div className="muted" style={{ fontSize: 12 }}>{s.created_at ? ui.timestamp(s.created_at) : ''}</div>
                    <div style={{ color: 'var(--ink-2)', lineHeight: 1.6 }}>{ui.t('common.input',{value:ui.bidi(JSON.stringify(s.input) ?? '')})}</div>
                    <div style={{ color: 'var(--ink-2)', lineHeight: 1.6, wordBreak: 'break-all' }}>{ui.t('common.output',{value:ui.bidi(String((s.output as any)?.answer ?? JSON.stringify(s.output)).slice(0,160))})}</div>
                  </div>
                ))}
              </div>
            )}
            <div className="section-title">{ui.t('common.versionHistory')}</div>
            {selCap.versions.map((v) => (
              <div key={`${v.version_no}.${v.minor_no || 0}-${v.status}`} style={{ display: 'flex', gap: 10, alignItems: 'center', fontSize: 13, padding: '4px 0' }}>
                <span className="badge">{v.status === 'pending' ? ui.t('capability.status.pending') : `v${v.version_no}.${v.minor_no || 0}`}</span>
                <span className={`badge ${v.status}`}>{v.status === 'pending' ? ui.t('capability.status.pending') : ui.t('capability.status.formal')}</span>
                <span className="muted" style={{ fontSize: 12 }}>{v.created_at ? ui.timestamp(v.created_at) : ''}</span>
                {v.status === 'formal' && v.version_no === selCap.active_version_no && (v.minor_no || 0) === (selCap.active_minor_no || 0) && <span className="tag">{ui.t('common.current')}</span>}
              </div>
            ))}
            <div style={{ marginTop: 10 }}>
              <button className="btn" onClick={() => rollback(selCap.id)} disabled={selCap.versions.filter((v) => v.status === 'formal').length < 2}>{ui.t('capability.rollback.previous')}</button>
            </div>
          </>)}

          {selRes && (<>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', margin: '10px 0' }}>
              <h2><bdi>{selRes.name}</bdi></h2>
              <span className="badge mono">{selRes.plugin}</span>
              {selRes.versions.some((v) => v.status === 'pending') && <span className="badge pending">{ui.t('capability.status.pending')}</span>}
            </div>
            <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
              <button className="btn primary" onClick={() => publish('resource', selRes.id)}>{ui.t('common.publish')}</button>
              <button className="btn" onClick={() => reject('resource', selRes.id)}>{ui.t('resource.action.reject')}</button>
            </div>
            <div className="section-title">{ui.t('common.versionHistory')}</div>
            {selRes.versions.map((v) => (
              <div key={`${v.version_no}-${v.status}`} style={{ display: 'flex', gap: 10, alignItems: 'center', fontSize: 13, padding: '4px 0' }}>
                <span className="badge">v{v.version_no}</span>
                <span className={`badge ${v.status}`}>{v.status === 'pending' ? ui.t('capability.status.pending') : ui.t('capability.status.formal')}</span>
              </div>
            ))}
          </>)}
        </div>
      </section>
    )
  }

  // ---------- 全宽列表 ----------
  return (
    <section className="view admin-page"><div className="detail admin-content">
      <PageHeading variant="admin"><div><h2>{ui.t('release.title')}</h2></div></PageHeading>
      {error && <ErrorBanner className="desc-banner" style={{ margin: '8px 0' }}>{ui.resolve(error)}</ErrorBanner>}
      <div className="section-title">{ui.t('release.pendingCount',{count:ui.number(queue.length)})}</div>
      <table style={{ marginBottom: 16 }}><thead><tr><th>{ui.t('release.column.type')}</th><th>{ui.t('table.name')}</th><th>{ui.t('release.column.pendingVersion')}</th></tr></thead><tbody>
        {queue.length === 0 && <tr><td colSpan={3} className="muted">{ui.t('release.empty')}</td></tr>}
        {queue.map((q) => (
          <tr key={q.type + q.id} style={{ cursor: 'pointer' }} onClick={() => setSel({ type: q.type, id: q.id })}>
            <td><span className="badge mono">{q.type === 'capability' ? ui.t('release.type.capability') : ui.t('release.type.resource')}</span></td>
            <td><b><bdi>{q.name}</bdi></b></td>
            <td className="muted">{q.pending_versions.map((v) => `v${v}`).join('、')}</td>
          </tr>
        ))}
      </tbody></table>
      <div className="section-title">{ui.t('release.formalCapabilities',{count:ui.number(formalCaps.length)})}</div>
      <table><thead><tr><th>{ui.t('table.name')}</th><th>{ui.t('release.column.currentVersion')}</th><th>{ui.t('table.status')}</th></tr></thead><tbody>
        {formalCaps.length === 0 && <tr><td colSpan={3} className="muted">{ui.t('release.emptyCapabilities')}</td></tr>}
        {formalCaps.map((c) => (
          <tr key={c.id} style={{ cursor: 'pointer' }} onClick={() => setSel({ type: 'capability', id: c.id })}>
            <td><b><bdi>{c.name}</bdi></b></td>
            <td><span className="badge formal">v{c.active_version_no}.{c.active_minor_no || 0}</span></td>
            <td>{c.versions.some((v) => v.status === 'pending') ? <span className="badge pending">{ui.t('capability.status.pending')}</span> : <span className="muted">{ui.t('capability.status.formal')}</span>}</td>
          </tr>
        ))}
      </tbody></table>
    </div></section>
  )
}

// ---------- 主程序（对话）使用概览（能力使用 tab 的首个统计单元） ----------
function MainProgramSummary() {
  const ui = useAdminMessages()
  const [summary, setSummary] = useState<ChatSummary | null>(null)
  useEffect(() => { jfetch(`${API}/chat/logs/summary`).then(setSummary).catch(() => {}) }, [])
  if (!summary) return <div className="muted">{ui.t('usage.empty.conversationRuns')}</div>
  const routes = Object.entries(summary.by_route || {}).sort((a, b) => b[1] - a[1])
  return (
    <div className="card" style={{ marginBottom: 14 }}>
      <div className="section-title" style={{ margin: 0 }}>{ui.t('usage.mainAppChat')}</div>
      <div className="muted" style={{ fontSize: 12 }}>{ui.t('usage.chatIndependentMetric')}</div>
      <div className="stat-grid" style={{ margin: '12px 0 4px' }}>
        <StatCard label={ui.t('usage.totalConversations')} value={ui.number(summary.total)} />
        {routes.map(([k, v]) => <StatCard key={k} label={ROUTE_LABEL_KEYS[k] ? ui.t(ROUTE_LABEL_KEYS[k]) : k} value={ui.number(v)} />)}
      </div>
    </div>
  )
}

// ---------- 用户使用（租户管理员视角：租户 → 用户） ----------
function UserUsageBody() {
  const ui = useAdminMessages()
  const [stats, setStats] = useState<any>(null)
  useEffect(() => { jfetch(`${API}/stats/operations`).then(setStats).catch(() => setStats(null)) }, [])
  if (!stats) return <p className="muted">{ui.t('common.loading')}</p>
  const llm = stats.llm || {}
  const conv = stats.conversation || {}
  const capsOv = stats.capabilities?.overview || {}
  const users = stats.users?.tenants || []
  const tokenOf = (tenant: string) => Number((llm.by_tenant || []).find((t: any) => t.tenant === tenant)?.tokens || 0)
  const totalUsers = users.reduce((n: number, t: any) => n + t.users.length, 0)
  const dur = (ms: number) => ms >= 3600000 ? ui.t('usage.duration.hours',{duration:ui.number(ms/3600000,{minimumFractionDigits:1,maximumFractionDigits:1})}) : ms >= 60000 ? ui.t('usage.duration.minutes',{duration:ui.number(ms/60000,{minimumFractionDigits:1,maximumFractionDigits:1})}) : ms > 0 ? ui.t('usage.duration.seconds',{duration:ui.number(Math.round(ms/1000))}) : '—'
  return (
    <>
      <div className="stat-grid" style={{ margin: '0 0 14px' }}>
        <StatCard label={ui.t('tenant.title')} value={ui.number(users.length)} />
        <StatCard label={ui.t('account.tab.users')} value={ui.number(totalUsers)} />
        <StatCard label={ui.t('usage.totalConversations')} value={conv.total==null?'—':ui.number(conv.total)} />
        <StatCard label={ui.t('usage.metric.tokens')} value={llm.tokens != null ? ui.number(Number(llm.tokens)) : '—'} />
        <StatCard label={ui.t('usage.metric.tasks')} value={ui.number(capsOv.capability_calls ?? 0)} />
        <StatCard label={ui.t('usage.metric.toolCalls')} value={ui.number(capsOv.tool_calls ?? 0)} />
      </div>
      <div className="desc-banner" style={{ margin: '0 0 12px' }}>{ui.t('usage.adminViewNote')}</div>
      {users.length === 0 && <p className="muted">{ui.t('usage.empty.users')}</p>}
      {users.map((t: any) => (
        <div key={t.tenant} style={{ marginBottom: 20 }}>
          <div className="section-title">{ui.t('usage.tenantSummary',{tenantName:ui.bidi(t.tenant),userCount:ui.number(t.users.length),tokens:ui.number(tokenOf(t.tenant))})}</div>
          <table><thead><tr><th>{ui.t('usage.column.account')}</th><th>{ui.t('account.field.name')}</th><th>{ui.t('usage.column.conversation')}</th><th>{ui.t('usage.column.session')}</th><th>{ui.t('admin.route.task')}</th><th>{ui.t('usage.column.tokens')}</th><th>{ui.t('usage.column.duration')}</th><th>{ui.t('usage.column.activeDays')}</th><th>{ui.t('usage.column.lastActive')}</th></tr></thead><tbody>
            {t.users.map((u: any) => (
              <tr key={u.account_id}>
                <td dir="auto">{u.username || '—'}</td><td dir="auto">{u.name || '—'}</td>
                <td>{u.conversations==null?'—':ui.number(u.conversations)}</td><td>{u.sessions==null?'—':ui.number(u.sessions)}</td><td>{u.tasks==null?'—':ui.number(u.tasks)}</td>
                <td>{u.tokens > 0 ? ui.number(Number(u.tokens)) : '—'}</td>
                <td>{dur(u.duration_ms)}</td><td>{u.active_days==null?'—':ui.number(u.active_days)}</td>
                <td className="muted">{ui.timestamp(u.last_active)}</td>
              </tr>
            ))}
          </tbody></table>
        </div>
      ))}
    </>
  )
}

// ---------- 能力使用（主程序对话 + 专业能力[分组·重点] + 专业工具[简要]） ----------
function CapabilityUsageBody() {
  const ui = useAdminMessages()
  const [stats, setStats] = useState<any>(null)
  useEffect(() => { jfetch(`${API}/stats/capability-calls`).then(setStats).catch(() => setStats(null)) }, [])
  if (!stats) return <p className="muted">{ui.t('usage.empty.capabilityCalls')}</p>
  const caps: CapCallItem[] = stats.capabilities || []
  const tools: CapToolItem[] = stats.tools || []
  const groups = new Map<string, CapCallItem[]>()
  caps.forEach((c) => { const cat = c.category || '未分类'; groups.set(cat, [...(groups.get(cat) || []), c]) })
  const sortedGroups = [...groups.entries()].sort((a, b) =>
    b[1].reduce((n, x) => n + x.count, 0) - a[1].reduce((n, x) => n + x.count, 0))
  return (
    <>
      <div className="stat-grid" style={{ marginBottom: 6 }}>
        <StatCard label={ui.t('usage.metric.capabilityCalls')} value={ui.number(stats.overview?.capability_calls ?? 0)} />
        <StatCard label={ui.t('usage.metric.toolCalls')} value={ui.number(stats.overview?.tool_calls ?? 0)} />
        <StatCard label={ui.t('usage.metric.capabilitiesUsed')} value={ui.number(stats.overview?.capabilities_used ?? 0)} />
        <StatCard label={ui.t('usage.metric.tenantsInvolved')} value={ui.number(stats.overview?.tenants_used ?? 0)} />
      </div>
      {sortedGroups.map(([cat, items]) => (
        <div key={cat} style={{ marginBottom: 16 }}>
          <div className="section-title">{ui.t('usage.professionalCapabilities',{category:ui.bidi(items.some(item=>item.category)?cat:ui.t('usage.uncategorized')),count:ui.number(items.length)})}</div>
          <table><thead><tr><th>{ui.t('plugin.kind.capability')}</th><th>{ui.t('usage.column.callCount')}</th><th>{ui.t('usage.metric.tenantsInvolved')}</th><th>{ui.t('usage.column.lastCall')}</th></tr></thead><tbody>
            {items.map((c) => <tr key={c.capability_id}><td dir="auto">{c.name}</td><td>{ui.number(c.count)}</td><td className="muted">{ui.number(c.tenant_count)}</td><td className="muted">{ui.timestamp(c.last_called)}</td></tr>)}
          </tbody></table>
        </div>
      ))}
      <div className="section-title">{ui.t('usage.professionalTools')}</div>
      <table><thead><tr><th>{ui.t('plugin.kind.tool')}</th><th>{ui.t('usage.column.callCount')}</th><th>{ui.t('usage.column.completionRate')}</th></tr></thead><tbody>
        {tools.map((t) => <tr key={t.tool_id}><td dir="auto">{t.name}</td><td>{ui.number(t.total)}</td><td>{t.done_rate != null ? ui.number(t.done_rate,{style:'percent',minimumFractionDigits:1,maximumFractionDigits:1}) : '—'}</td></tr>)}
      </tbody></table>
    </>
  )
}

// ---------- 运营数据（用户使用 + 能力使用；审计迁入唯一安全入口） ----------
export function OpsDataView() {
  const ui = useAdminMessages()
  const [tab, setTab] = useState<'users' | 'caps'>('users')
  return (
    <section className="view admin-page"><div className="detail admin-content">
      <PageHeading variant="admin"><div><h2>{ui.t('usage.title')}</h2></div></PageHeading>
      <SegmentedControl className="asset-tabs admin-primary-tabs admin-connected-tabs" aria-label={ui.t('usage.tabs.aria')}>
        <SegmentButton className={tab === 'users' ? 'active' : ''} onClick={() => setTab('users')}>{ui.t('usage.tab.users')}</SegmentButton>
        <SegmentButton className={tab === 'caps' ? 'active' : ''} onClick={() => setTab('caps')}>{ui.t('usage.tab.capabilities')}</SegmentButton>
      </SegmentedControl>
      <div className="admin-settings-body">
      {tab === 'users' ? <UserUsageBody /> : <><MainProgramSummary /><CapabilityUsageBody /></>}
      </div>
    </div></section>
  )
}

// ---------- 对话控制插件（记忆/检索/工具展示/意图识别 等；体验层与执行层分离） ----------
interface DialoguePlugin {
  plugin_type: string
  presentation_generation?: string
  label: string
  description: string
  config_schema: Record<string, { type: string; label: string; default: any; hint?: string; readOnly?: boolean }>
  default_config: Record<string, any>
  config: Record<string, any>
  configuration_source?: string
  configuration_revision?: number
  saved_config?: Record<string, any>
  saved_configuration_source?: string
  saved_configuration_revision?: number
}

// 对话控制插件（config_only）配置编辑器：供「能力/插件治理」中的对话控制插件复用，
// 真源 = /dialogue-plugins（plugin.json 的 config_schema/default），已保存覆盖默认。
export function DialoguePluginConfigEditor({ pluginId, onClose, embedded = false, onDirtyChange }: { pluginId: string; onClose: () => void; embedded?: boolean; onDirtyChange?: (dirty: boolean) => void }) {
  const ui = useAdminMessages()
  const formId = useId()
  const { confirm } = useDialog()
  const identity = localizationIdentity(), requestKey = JSON.stringify([identity, pluginId])
  const currentKey = useRef(requestKey); currentKey.current = requestKey
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  const [loaded, setLoaded] = useState<{ key: string; identity: string; plugin: DialoguePlugin } | null>(null)
  const plugin = loaded?.key === requestKey && loaded.identity === identity ? loaded.plugin : null
  const messages = usePresentationMessages(plugin?.presentation_generation ? [plugin.plugin_type] : [], !!identity)
  const context = { owner: plugin?.plugin_type ?? '', identity: loaded?.identity ?? '', generation: plugin?.presentation_generation }
  const pluginLabel = plugin ? messages.text(plugin, 'label', context) : ''
  const [draft, setDraft] = useState<Record<string, any> | null>(null)
  const [savingKey, setSavingKey] = useState('')
  const saving = savingKey === requestKey
  const [failure, setFailure] = useState<{ key: string; value: LocalizedText } | null>(null)
  const error = failure?.key === requestKey ? failure.value : null
  const isCurrent = () => alive.current && !!identity && currentKey.current === requestKey && localizationIdentity() === identity
  const setError = (value: LocalizedText | null) => setFailure(value ? { key: requestKey, value } : null)

  useEffect(() => {
    const controller = new AbortController()
    let disposed = false
    const current = () => !disposed && !controller.signal.aborted && isCurrent()
    setLoaded(null); setDraft(null); setError(null)
    if (!identity) return () => controller.abort()
    jfetch(`${API}/dialogue-plugins`, { signal: controller.signal }).then((d: DialoguePlugin[]) => {
      if (!current()) return
      const p = d.find((x) => x.plugin_type === pluginId) || null
      if (!p) { setError(ui.error('config.unavailable')); return }
      setLoaded({ key: requestKey, identity, plugin: p })
      setDraft(p ? { ...(p.saved_config ?? p.config) } : null)
    }).catch((e) => { if (current()) setError(ui.failure(e)) })
    return () => { disposed = true; controller.abort() }
  }, [pluginId, identity])

  const dirty = plugin && draft ? JSON.stringify(draft) !== JSON.stringify(plugin.saved_config ?? plugin.config) : false
  useEffect(() => { onDirtyChange?.(!!dirty) }, [dirty, onDirtyChange])
  const setField = (key: string, val: any) => {
    if (!isCurrent() || !plugin || plugin.config_schema[key]?.readOnly === true) return
    setDraft((d) => (d ? { ...d, [key]: val } : d))
  }

  const close = async () => {
    if (!isCurrent()) return
    if (dirty && !(await confirm({ title: ui.message('config.unsaved.leaveTitle'), message: () => ui.t('config.unsaved.leaveMessage', { pluginName: ui.bidi(plugin ? messages.text(plugin, 'label', context) : '') }), danger: true, okText: ui.message('config.unsaved.leaveButton') }))) return
    if (!isCurrent()) return
    setDraft(plugin ? { ...(plugin.saved_config ?? plugin.config) } : null)
    setError(null)
    onClose()
  }

  const save = async () => {
    if (!isCurrent() || !plugin || !draft || saving) return
    setSavingKey(requestKey); setError(null)
    let persisted = false
    try {
      await jfetch(`${API}/dialogue-plugins/${plugin.plugin_type}/config`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ config: draft }) })
      if (!isCurrent()) return
      persisted = true
      const rows: DialoguePlugin[] = await jfetch(`${API}/dialogue-plugins`)
      if (!isCurrent()) return
      const current = rows.find(row => row.plugin_type === plugin.plugin_type)
      if (!current) throw ui.error('config.error.notReadAfterSave')
      setLoaded({ key: requestKey, identity, plugin: current })
      setDraft({ ...(current.saved_config ?? current.config) })
      onClose()
    } catch (e) {
      if (isCurrent()) setError(persisted ? () => ui.t('config.error.reloadAfterSave', { error: ui.bidi(ui.resolve(ui.failure(e))) }) : ui.failure(e))
    } finally { if (isCurrent()) setSavingKey('') }
  }

  return (
    <div className={embedded ? 'asset-config-inline' : 'modal'} onClick={embedded ? undefined : close}>
      <div className={embedded ? 'card' : 'modal-box'} style={embedded ? undefined : { width: 560, maxHeight: '82vh', overflow: 'auto' }} onClick={(e) => e.stopPropagation()}>
        {!plugin && !error && <div className="muted" style={{ padding: 8 }}>{ui.t('common.loading')}</div>}
        {error && !plugin && <ErrorBanner className="desc-banner" >{ui.resolve(error)}</ErrorBanner>}
        {plugin && (
          <>
            {!embedded && <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <h3 style={{ margin: 0 }}>{pluginLabel}</h3>
              <span className="badge mono" style={{ fontSize: 12 }}>{plugin.plugin_type}</span>
              <span className="badge" title={ui.t('config.dialogueControl.title')}>{ui.t('config.dialogueControl.title')}</span>
              {dirty && <span className="badge pending">{ui.t('config.unsaved.badge')}</span>}
            </div>}
            {!embedded && <div className="muted" style={{ fontSize: 13, margin: '4px 0' }}>{messages.text(plugin, 'description', context)}</div>}
            {error && <ErrorBanner className="desc-banner" style={{ margin: '8px 0' }}>{ui.resolve(error)}</ErrorBanner>}
            <div className="muted" style={{ fontSize: 12, marginBottom: 10 }}>
              {ui.t(plugin.configuration_source === 'inactive_defaults' ? 'config.source.inactive' : plugin.configuration_source === 'tenant' ? 'config.source.tenant' : plugin.configuration_source === 'legacy_defaults' ? 'config.source.legacy' : plugin.configuration_source === 'manifest_defaults' ? 'config.source.manifest' : 'config.source.unverified')}
              {typeof plugin.configuration_revision === 'number' && <> · <bdi>r{plugin.configuration_revision}</bdi></>} · {ui.t('config.source.scopeNote')}
            </div>
            {Object.keys(plugin.config_schema).length === 0 && <div className="muted" style={{ marginTop: 10 }}>{ui.t('config.empty.fields')}</div>}
            {Object.entries(plugin.config_schema).map(([key, f]) => {
              const value = draft?.[key]
              const fieldId = `${formId}-${key}`
              const fieldLabel = messages.text(f, 'label', context)
              const fieldAttrs = { id: fieldId, disabled: saving || f.readOnly === true, 'aria-describedby': f.hint ? `${fieldId}-hint` : undefined }
              const overridden = JSON.stringify(draft?.[key]) !== JSON.stringify(plugin.default_config[key])
              return (
                <div key={key} style={{ padding: '10px 0', borderTop: '1px solid var(--border-soft)' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <label htmlFor={fieldId} style={{ fontSize: 13, fontWeight: 500 }}>{fieldLabel}</label>
                    {overridden && <span className="badge" style={{ fontSize: 12 }}>{ui.t('config.overridden')}</span>}
                    {f.readOnly && <span className="badge" style={{ fontSize: 12 }}>{ui.t('config.readOnlyRetained')}</span>}
                    <button disabled={saving || f.readOnly === true} aria-label={ui.t('config.restoreAria', {label: ui.bidi(fieldLabel)})} style={{ marginInlineStart: 'auto', fontSize: 12, color: 'var(--ink-3)', background: 'none', border: 'none', cursor: 'pointer' }} onClick={() => setField(key, plugin.default_config[key])}>{ui.t('config.action.restoreDefault')}</button>
                  </div>
                  {f.hint && <div id={`${fieldId}-hint`} className="muted" style={{ fontSize: 12, marginTop: 2 }}>{messages.text(f, 'hint', context)}</div>}
                  {f.type === 'boolean' ? (
                    <div className="cfg-toggle" style={{ marginTop: 8 }}>
                      <input {...fieldAttrs} type="checkbox" checked={!!value} onChange={(e) => setField(key, e.target.checked)} />
                      <span>{ui.t(f.readOnly ? (value ? 'config.value.retainedYes' : 'config.value.retainedNo') : (value ? 'common.enabled' : 'common.disabled'))}</span>
                    </div>
                  ) : f.type === 'textarea' ? (
                    <textarea {...fieldAttrs} dir="auto" className="cfg-textarea" style={{ marginTop: 8, minHeight: 150, width: '100%', resize: 'vertical', fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: 12, lineHeight: 1.6 }} value={value ?? ''} onChange={(e) => setField(key, e.target.value)} />
                  ) : (
                    <input {...fieldAttrs} dir="auto" className="cfg-input" style={{ marginTop: 8 }} type={f.type === 'number' ? 'number' : 'text'} value={value ?? ''} onChange={(e) => setField(key, f.type === 'number' ? (e.target.value === '' ? '' : Number(e.target.value)) : e.target.value)} />
                  )}
                </div>
              )
            })}
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, paddingTop: 12, borderTop: '1px solid var(--border-soft)' }}>
              <button className="btn" onClick={close}>{ui.t(dirty ? 'config.unsaved.leaveTitle' : 'common.close')}</button>
              <button className="btn primary" disabled={!dirty || saving} onClick={save}>{ui.t(saving ? 'common.saving' : 'common.save')}</button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function StorageControlPanel({ tenantId = '', targetLabel, isTemplate, onDirtyChange }: { tenantId?: string; targetLabel: string; isTemplate: boolean; onDirtyChange?: (dirty: boolean) => void }) {
  const {t,message}=useAdminMessages()
  const storageUrl = `${API}/admin/storage-control${tenantId ? `?tenant_id=${encodeURIComponent(tenantId)}` : ''}`
  const formId = useId()
  const { confirm } = useDialog()
  const [cfg, setCfg] = useState<any>(null)
  const [draft, setDraft] = useState<any>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const toGB = (b: any) => (b == null ? null : Math.round((Number(b) / 1e9) * 10) / 10)
  const sizeBytes = (original: any, editedGB: any) => editedGB === toGB(original) ? original : editedGB == null ? null : Math.round(editedGB * 1e9)
  const toDraft = (d: any) => ({
    library: { count_limit: d.library.count_limit, size_gb: toGB(d.library.size_limit_bytes), dataset_retention_days: d.library.dataset_retention_days ?? null, dataset_temp_mb: d.library.dataset_temp_limit_bytes == null ? null : Number(d.library.dataset_temp_limit_bytes) / 1e6 },
    run_records: { count_limit: d.run_records.count_limit, size_gb: toGB(d.run_records.size_limit_bytes), cleanup_enabled: d.run_records.cleanup_enabled, retention_days: d.run_records.retention_days },
  })
  const load = async () => {
    setError('')
    try {
      const cfg = await jfetch(storageUrl)
      const draft = toDraft(cfg)
      setCfg(cfg)
      setDraft(draft)
    } catch (e) { setError(`读取存储配置失败：${e}`) }
  }
  useEffect(() => { load() }, [])
  const dirty = !!cfg && !!draft && JSON.stringify(draft) !== JSON.stringify(toDraft(cfg))
  useDraftReport(dirty, onDirtyChange)

  const numOrNull = (v: any) => (v === null || v === undefined || v === '' ? null : Number(v))
  const setLib = (k: string, v: any) => setDraft((d: any) => ({ ...d, library: { ...d.library, [k]: v } }))
  const setRR = (k: string, v: any) => setDraft((d: any) => ({ ...d, run_records: { ...d.run_records, [k]: v } }))

  const save = async () => {
    setError('')
    const rr = draft.run_records
    const msg = [
      `保存「${targetLabel}」的存储控制？`,
      ...(isTemplate ? ['模板仅供新租户继承，不修改已有租户。'] : []),
      `个人空间：${draft.library.count_limit ?? '不限'} 个文件 / ${draft.library.size_gb ?? '不限'} GB`,
      `整理数据：保留 ${draft.library.dataset_retention_days ?? '未设置'} 天；临时空间 ${draft.library.dataset_temp_mb ?? '未设置'} MB。上传原件保留规则不变。`,
      `运行记录：${rr.count_limit ?? '不限'} 条 / ${rr.size_gb ?? '不限'} GB`,
      rr.cleanup_enabled ? `开启定期删除，保留最近 ${rr.retention_days} 天。${isTemplate ? '' : '到期历史及其成果将无法查看，个人空间文件保留。'}` : '定期删除关闭。',
    ].join('\n')
    if (!(await confirm({title: message('common.confirmSave'), message: msg, danger: rr.cleanup_enabled, okText: message('common.save')}))) return
    setSaving(true)
    try {
      const body = {
        library: { ...cfg.library, count_limit: numOrNull(draft.library.count_limit), size_limit_bytes: sizeBytes(cfg.library.size_limit_bytes, draft.library.size_gb), dataset_retention_days: numOrNull(draft.library.dataset_retention_days), dataset_temp_limit_bytes: draft.library.dataset_temp_mb == null ? null : Math.round(draft.library.dataset_temp_mb * 1e6) },
        run_records: { count_limit: numOrNull(rr.count_limit), size_limit_bytes: sizeBytes(cfg.run_records.size_limit_bytes, rr.size_gb), cleanup_enabled: !!rr.cleanup_enabled, retention_days: Number(rr.retention_days) || 90 },
      }
      await jfetch(storageUrl, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      // Notification carries no quota or identity; consumers reread trusted policy.
      window.dispatchEvent(new Event('dsh:storage-policy-changed'))
      try { window.localStorage.setItem('dsh:storage-policy-changed', String(Date.now())) } catch { /* Returning to the page also rereads policy. */ }
      await load()
    } catch (e) { setError(String(e)) } finally { setSaving(false) }
  }

  if (!cfg || !draft) return error ? <div><ErrorBanner>{error}</ErrorBanner><button className="btn" onClick={() => void load()}>{t('common.reload')}</button></div> : <div className="muted" role="status">{t('common.loading')}</div>
  const numInput = (key: string, val: any, onChange: (v: any) => void, min = 1, step = 1, placeholder = t('storage.value.unlimited')) => (
    <input id={`${formId}-${key}`} aria-labelledby={`${formId}-${key.startsWith('library') ? 'library' : 'runs'} ${formId}-${key}-label`} aria-describedby={`${formId}-${key}-hint`} className="cfg-input" style={{ width: 130 }} type="number" min={min} step={step} value={val === null || val === undefined ? '' : val} onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))} placeholder={placeholder} />
  )
  const gbInput = (key: string, val: any, onChange: (v: any) => void) => numInput(key, val, onChange, 0.1, 0.1)

  return (
    <div className="storage-control-panel">
      {error && <ErrorBanner className="desc-banner" style={{ marginBottom: 10 }}>{error}</ErrorBanner>}
      <div className="muted" style={{ fontSize: 12.5 }}>{isTemplate ? '平台默认模板仅供新租户继承，不用于清理现有租户。' : '额度按本租户内的每个账号分别计量。降低额度不会即时删除数据。'}</div>
      <div className="card" style={{ marginTop: 14 }}>
        <h3 id={`${formId}-library`} style={{ margin: '0 0 8px' }}>{t('storage.personal.title')}</h3>
        <div className="cfg-row"><b><label id={`${formId}-library-count-label`} htmlFor={`${formId}-library-count`}>{t('storage.field.fileLimit')}</label></b>{numInput('library-count', draft.library.count_limit, (v) => setLib('count_limit', v))}<span id={`${formId}-library-count-hint`} className="muted" style={{ fontSize: 12 }}>{draft.library.count_limit == null ? '不限' : '个（留空 = 不限）'}</span></div>
        <div className="cfg-row"><b><label id={`${formId}-library-size-label`} htmlFor={`${formId}-library-size`}>{t('storage.field.sizeLimit')}</label></b>{gbInput('library-size', draft.library.size_gb, (v) => setLib('size_gb', v))}<span id={`${formId}-library-size-hint`} className="muted" style={{ fontSize: 12 }}>{draft.library.size_gb == null ? '不限' : 'GB（留空 = 不限）'}</span></div>
        <div className="cfg-row"><b><label id={`${formId}-library-dataset-days-label`} htmlFor={`${formId}-library-dataset-days`}>{t('storage.field.datasetRetention')}</label></b>{numInput('library-dataset-days', draft.library.dataset_retention_days, (v) => setLib('dataset_retention_days', v), 1, 1, '未设置')}<span id={`${formId}-library-dataset-days-hint`} className="muted" style={{ fontSize: 12 }}>{draft.library.dataset_retention_days == null ? '未设置' : '天（1–3650）'}；上传原件不受影响</span></div>
        <div className="cfg-row"><b><label id={`${formId}-library-dataset-temp-label`} htmlFor={`${formId}-library-dataset-temp`}>{t('storage.field.datasetTemporarySpace')}</label></b>{numInput('library-dataset-temp', draft.library.dataset_temp_mb, (v) => setLib('dataset_temp_mb', v), 1, 1, '未设置')}<span id={`${formId}-library-dataset-temp-hint`} className="muted" style={{ fontSize: 12 }}>{draft.library.dataset_temp_mb == null ? '未设置；设置后才能导入' : 'MB；超限停止'}</span></div>
      </div>
      <div className="card" style={{ marginTop: 14 }}>
        <h3 id={`${formId}-runs`} style={{ margin: '0 0 8px' }}>{t('storage.runRecords.title')}</h3>
        <div className="cfg-row"><b><label id={`${formId}-runs-count-label`} htmlFor={`${formId}-runs-count`}>{t('storage.field.runCountLimit')}</label></b>{numInput('runs-count', draft.run_records.count_limit, (v) => setRR('count_limit', v))}<span id={`${formId}-runs-count-hint`} className="muted" style={{ fontSize: 12 }}>{draft.run_records.count_limit == null ? '不限' : '条（留空 = 不限）'}</span></div>
        <div className="cfg-row"><b><label id={`${formId}-runs-size-label`} htmlFor={`${formId}-runs-size`}>{t('storage.field.runSizeLimit')}</label></b>{gbInput('runs-size', draft.run_records.size_gb, (v) => setRR('size_gb', v))}<span id={`${formId}-runs-size-hint`} className="muted" style={{ fontSize: 12 }}>{draft.run_records.size_gb == null ? '不限' : 'GB（留空 = 不限）'}</span></div>
        <div className="cfg-row"><b>{t('storage.cleanup.label')}</b><label className="cfg-toggle"><input type="checkbox" aria-label="开启定期删除" checked={!!draft.run_records.cleanup_enabled} onChange={(e) => setRR('cleanup_enabled', e.target.checked)} />{draft.run_records.cleanup_enabled ? '已开启' : '已关闭'}</label><span className="muted">{isTemplate ? '新租户继承此默认值' : '每天北京时间 02:00 检查'}</span></div>
        {draft.run_records.cleanup_enabled && <div className="cfg-row"><b><label id={`${formId}-runs-days-label`} htmlFor={`${formId}-runs-days`}>{t('storage.field.retentionDays')}</label></b>{numInput('runs-days', draft.run_records.retention_days, (v) => setRR('retention_days', v), 1)}<span id={`${formId}-runs-days-hint`} className="muted" style={{ fontSize: 12 }}>天（1–3650）</span></div>}
      </div>
      <div style={{ marginTop: 14 }}><button className="btn primary" onClick={save} disabled={saving}>{t(saving ? 'common.saving' : 'common.save')}</button></div>
    </div>
  )
}

// ---------- 资源详情（决定账 #41：资源卡片直达详情，无汇总列表层） ----------
export function ResourceDetailView({ resourceId, onBack, embeddedTab, onDirtyChange, governancePanel, assetKind = 'resource', allowInitialDraftConfiguration = false, formalConfigurationSchema, formalConfigurationPresentation }: { formalConfigurationPresentation?: PresentationContext; allowInitialDraftConfiguration?: boolean; formalConfigurationSchema?: Record<string,any>; governancePanel?: 'configuration' | 'usage' | 'versions'; assetKind?: 'resource' | 'capability'; resourceId: string; onBack: () => void; embeddedTab?: 'front' | 'admin'; onDirtyChange?: (dirty:boolean)=>void }) {
  const ui=useAdminMessages(),fieldMessages=useConfigFieldMessages(),formalMessages=useFormalConfigMessages()
  const resolveResourceError=(value:unknown)=>formalConfigurationErrorReason(value)||parseMessageDescriptor((value as {message_descriptor?:unknown}|null)?.message_descriptor)
    ? formalMessages.failure(value):String(value)
  const [configForbidden,setConfigForbidden]=useState(false)
  const configOwner=useRef(formalIdentity())
  const configAlive=useRef(true)
  const targetKey=JSON.stringify([assetKind,resourceId]),configTarget=useRef(targetKey);configTarget.current=targetKey
  const validConfigOwner=()=>configAlive.current&&configTarget.current===targetKey&&formalIdentity()===configOwner.current
  const resourceRequest=async(url:string,init?:RequestInit)=>{
    if(!validConfigOwner()||(formalConfigurationSchema&&init?.method&&!hasPermission('platform:admin')))throw ui.error('config.error.accountOrPermissionChanged')
    let result:any
    try{result=await jfetch(url,init)}catch(e){if(formalConfigurationSchema&&(e as any)?.status===403&&validConfigOwner()){setConfigForbidden(true)}throw e}
    if(!validConfigOwner())throw ui.error('config.error.accountOrPermissionChanged')
    return result
  }
  useEffect(()=>{configAlive.current=true;return()=>{configAlive.current=false}},[])
  const [storedResource,setStoredResource]=useState<{key:string;value:Res|null}|null>(null)
  const res=storedResource?.key===targetKey?storedResource.value:null
  const [loadingFlag, setLoading] = useState(true)
  const loading=loadingFlag||storedResource?.key!==targetKey
  const [plugins, setPlugins] = useState<any[]>([])
  const [metadataIdentity,setMetadataIdentity]=useState('')
  const selectedMetadata=plugins.find(p=>p.plugin_type===res?.plugin)
  const presentationContext=formalConfigurationSchema?formalConfigurationPresentation:selectedMetadata?{owner:selectedMetadata.plugin_type,identity:metadataIdentity,generation:selectedMetadata.presentation_generation}:undefined
  const presentationCurrent=validConfigOwner()&&!!presentationContext?.identity&&presentationContext.identity===localizationIdentity()
  const pluginMessages=usePresentationMessages(presentationCurrent&&presentationContext?.generation?[presentationContext.owner]:[],presentationCurrent)
  const presentation=presentationContext?{messages:pluginMessages,context:presentationContext}:undefined
  const [localTab, setTab] = useState<'front' | 'admin'>('admin')
  const tab = embeddedTab || localTab
  const [error, setError] = useState<LocalizedText>('')
  const [editing, setEditing] = useState(false)
  const [cfgEdit, setCfgEdit] = useState<Record<string, string>>({})
  const [publicationCheck, setPublicationCheck] = useState<LocalizedText>('')
  const [checkingPublication, setCheckingPublication] = useState(false)

  const savedConfig = (formalConfigurationSchema?configurationVersion(res,allowInitialDraftConfiguration):res?.versions.find(v=>v.status==='formal' && v.version_no===res.active_version_no))?.spec?.config || {}
  const [hostedDirty,setHostedDirty]=useState(false)
  const {confirm}=useDialog()
  const dirty=hostedDirty||(editing && JSON.stringify(cfgEdit)!==JSON.stringify(savedConfig))
  useDraftReport(dirty, onDirtyChange)
  const changeTab=async(next:'front'|'admin')=>{if(next===tab||!validConfigOwner())return;if(dirty&&!await confirm({title:ui.message('config.unsaved.leaveTitle'),message:ui.message('config.unsaved.switchMessage'),danger:true,okText:ui.message('unsaved.dialog.button')}))return;if(!validConfigOwner())return;setEditing(false);setHostedDirty(false);setTab(next)}

  const reload = async () => {
    const c: Res | null = await resourceRequest(`${API}/${assetKind === 'capability' ? 'capabilities' : 'resources'}/${resourceId}`).catch(() => null)
    if(!validConfigOwner())return
    setStoredResource({key:targetKey,value:c && Array.isArray(c.versions) ? c : null})
  }
  useEffect(() => {
    setLoading(true)
    reload().finally(() => {if(validConfigOwner())setLoading(false)})
    let disposed=false
    const metadataOwner=localizationIdentity()
    if (!formalConfigurationSchema && (!governancePanel || governancePanel === 'configuration')) resourceRequest(`${API}/plugins/discover`).then(value=>{if(!disposed&&validConfigOwner()&&localizationIdentity()===metadataOwner){setMetadataIdentity(metadataOwner);setPlugins(value)}}).catch(() => {if(!disposed&&validConfigOwner())setPlugins([])})
    // eslint-disable-next-line react-hooks/exhaustive-deps
    const changed = (event: Event) => { if ((event as CustomEvent).detail === resourceId) void reload() }
    window.addEventListener('dsh:legacy-asset-changed', changed)
    return () => {disposed=true;window.removeEventListener('dsh:legacy-asset-changed', changed)}
  }, [resourceId, assetKind])

  if(!validConfigOwner())return <ErrorBanner>{ui.t('config.error.accountOrPermissionChanged')}</ErrorBanner>
  if(formalConfigurationSchema&&configForbidden)return <><ErrorBanner>{ui.t('config.error.permissionInsufficient')}</ErrorBanner>{editing&&normalizeSchema(formalConfigurationSchema).map(f=><ConfigField presentation={presentation} key={f.key} f={{...f,readOnly:true}} value={cfgEdit[f.key]||''} onChange={()=>{}}/>)}</>
  if (loading) return <section className="view"><div className="muted" style={{ padding: 40 }}>{ui.t('common.loading')}</div></section>
  if (!res) {
    if (governancePanel) return <ErrorBanner>{ui.t('config.error.directoryDataUnavailable')}</ErrorBanner>
    return (
      <section className={embeddedTab ? undefined : "view"} style={{ justifyContent: 'center' }}>
        <div style={{ flex: 1, maxWidth: 560, margin: '0 auto', textAlign: 'center' }}>
          <div className="muted" style={{ fontSize: 14 }}>{ui.t('resource.error.notFound')}</div>
          <BackButton label={ui.t('editor.backGovernance')} onClick={onBack} />
        </div>
      </section>
    )
  }

  const act = async (fn: () => Promise<unknown>) => { setError(''); try { await fn(); await reload(); window.dispatchEvent(new CustomEvent('dsh:legacy-asset-changed', {detail: resourceId})) } catch (e) { if(validConfigOwner())setError(() => () => resolveResourceError(e)) } }
  const checkPublication = async () => {
    if (checkingPublication) return
    const owner = getToken()
    setCheckingPublication(true); setPublicationCheck(''); setError('')
    try {
      const report = await resourceRequest(`${API}/plugins/${encodeURIComponent(resourceId)}/test-gate`, {method:'POST'})
      if (getToken() !== owner) return
      if (report.gate !== 'pass' || report.returncode !== 0 || report.passed <= 0 || report.failed || report.errors || report.skipped) {
        setError(() => () => ui.t('publication.error.failed',{failed:ui.number(report.failed||0),errors:ui.number(report.errors||0),skipped:ui.number(report.skipped||0),errorText:report.error?' · '+ui.bidi(String(report.error)):''}));return
      }
      setPublicationCheck(() => () => ui.t('publication.success',{count:ui.number(report.passed)}))
    } catch (e) { if (getToken() === owner) setError(() => () => resolveResourceError(e)) }
    finally { if (getToken() === owner) setCheckingPublication(false) }
  }
  const setResMount = (key: 'chat' | 'task') => {
    const chatOn = res.mount === 'chat' || res.mount === 'both'
    const taskOn = res.mount === 'task' || res.mount === 'both'
    const nChat = key === 'chat' ? !chatOn : chatOn
    const nTask = key === 'task' ? !taskOn : taskOn
    const mount = nChat && nTask ? 'both' : nChat ? 'chat' : nTask ? 'task' : 'none'
    act(() => resourceRequest(`${API}/${assetKind === 'capability' ? 'capabilities' : 'resources'}/${res.id}/mount`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mount }) }))
  }
  const active = formalConfigurationSchema?configurationVersion(res,allowInitialDraftConfiguration):res.versions.find((v) => v.status === 'formal' && v.version_no === res.active_version_no)
  const activeSchema: any = formalConfigurationSchema || plugins.find((p) => p.plugin_type === res.plugin)?.config_schema || {}
  const selMeta = plugins.find((p) => p.plugin_type === res.plugin)
  const resolveConfigurationFailure=(value:unknown)=>getConfigFieldErrorKey(value)!==undefined
    ? resolveConfigFieldError(localizationHost.client,value,key=>{
      const field=activeSchema[key]
      return presentation&&field?String(pluginMessages.text(field,'label',presentation.context)||key):String(field?.label||key)
    }):resolveResourceError(value)
  const saveConfig = async () => {
    if (!active || !validConfigOwner() || (formalConfigurationSchema&&!hasPermission('platform:admin'))) return
    setError('')
    try {
      await resourceRequest(`${API}/resources/${res.id}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ spec: { ...active.spec, name: (active.spec as any)?.name || res.name, description: (active.spec as any)?.description || '', plugin: res.plugin, config: (formalConfigurationSchema?mergeFormalConfiguration(activeSchema,cfgEdit,active.spec.config):editableConfig(activeSchema, cfgEdit, active.spec.config)) } }) })
      if(!validConfigOwner())return
      setEditing(false)
      await reload()
      window.dispatchEvent(new CustomEvent('dsh:legacy-asset-changed', {detail: resourceId}))
    } catch (e) { if(validConfigOwner())setError(() => () => resolveConfigurationFailure(e)) }
  }
  const pending = res.versions.find((v) => v.status === 'pending')


  if (governancePanel) return <>{error && <ErrorBanner>{ui.resolve(error)}</ErrorBanner>}{governancePanel === 'usage' ? <article className="pg-panel"><h4>{ui.t('resource.usage.title')}</h4><p className="muted">{ui.t('resource.usage.description')}</p>{(['chat','task'] as const).map(key=><label key={key} className="pg-switch-row"><span>{ui.t(key==='chat'?'resource.usage.chatToggle':'resource.usage.taskScope')}<small>{ui.t(key==='chat'?'resource.usage.chatHint':'resource.usage.taskHint')}</small></span><input type="checkbox" role="switch" aria-label={ui.t(key==='chat'?'resource.usage.chatToggle':'resource.usage.taskScope')} checked={res.mount===key||res.mount==='both'} onChange={()=>setResMount(key)}/></label>)}</article> : governancePanel === 'configuration' ? <><p className="muted">{ui.t('resource.configuration.hint')}</p>          <div className="card" style={{ margin: '12px 0' }}>
            <div className="cfg-label" style={{ marginTop: 0 }}>{ui.t('resource.configuration.title')}</div>
            {normalizeSchema(activeSchema).length > 0 ? (
              editing ? (
                <>
                  {normalizeSchema(activeSchema).map((f) => (
                    <ConfigField presentation={presentation} key={f.key} f={formalConfigurationSchema&&f.type==='boolean'?{...f,type:'bool'}:f} value={cfgEdit[f.key] || ''} onChange={(v) => setCfgEdit({ ...cfgEdit, [f.key]: v })} />
                  ))}
                  <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
                    <button className="btn primary sm" onClick={saveConfig}>{ui.t('resource.configuration.savePending')}</button>
                    <button className="btn sm" onClick={() => setEditing(false)}>{ui.t('common.cancel')}</button>
                  </div>
                </>
              ) : (
                <>
                  {normalizeSchema(activeSchema).map((f) => {
                    const raw = (active?.spec.config as any)?.[f.key]
                    const v = raw != null && raw !== '' ? raw : f.def
                    const shown = configSummary(f, v, presentation, fieldMessages)
                    return (
                      <div key={f.key} style={{ fontSize: 13, padding: '4px 0' }}>
                        <b style={{ color: 'var(--ink-2)', fontWeight: 500 }}>{presentation&&f.schema?pluginMessages.text(f.schema,'label',presentation.context)||f.label:f.label}</b>
                        <span style={{ marginLeft: 8 }}>{shown}</span>
                        {f.help && <div className="muted" style={{ fontSize: 12, marginTop: 1 }}>{presentation&&f.schema?pluginMessages.text(f.schema,'help',presentation.context)||f.help:f.help}</div>}
                      </div>
                    )
                  })}
                  <button className="btn sm" style={{ marginTop: 10 }} disabled={!!formalConfigurationSchema&&!hasPermission('platform:admin')} onClick={() => { if(!validConfigOwner())return;setCfgEdit(Object.fromEntries(normalizeSchema(activeSchema).map((f) => [f.key, cfgStr((active?.spec.config as any)?.[f.key] ?? f.def ?? (formalConfigurationSchema&&f.type==='object'?{}:formalConfigurationSchema&&f.type==='array'?[]:undefined))]))); setEditing(true) }}>{ui.t('resource.configuration.edit')}</button>
                </>
              )
            ) : (
              <div className="muted">{ui.t('resource.configuration.noExtra')}</div>
            )}
          </div>
{pending && <p role="status">{ui.t('resource.configuration.savedPending')}</p>}</> : <><p>{ui.t('resource.version.current',{version:ui.bidi(String(res.active_version_no||'—'))})}</p>          <div style={{ display: 'flex', gap: 8 }}>
            {assetKind==='resource' && hasPermission('platform:admin') && <button className="btn" onClick={()=>void checkPublication()} disabled={checkingPublication}>{ui.t(checkingPublication?'publication.check.running':'publication.check.run')}</button>}
            <button className="btn" onClick={async() => {if(formalConfigurationSchema&&!await confirm({title:ui.message('resource.configuration.confirmPublishTitle'),message:ui.message('resource.configuration.confirmPublishMessage'),okText:ui.message('common.publish')}))return;if(!validConfigOwner())return;void act(() => resourceRequest(`${API}/resources/${res.id}/publish`, { method: 'POST' }))}} disabled={!pending||checkingPublication||!!formalConfigurationSchema&&!hasPermission('platform:admin')}>{ui.t('common.publish')}</button>
            <button className="btn" onClick={() => act(() => resourceRequest(`${API}/resources/${res.id}/rollback`, { method: 'POST' }))} disabled={res.active_version_no <= 1}>{ui.t('common.rollback')}</button>
          </div>
          {publicationCheck && <p role="status">{ui.resolve(publicationCheck)}</p>}
          <div className="section-title">{ui.t('resource.versions.title')}</div>
          {res.versions.map((v) => (
            <div key={`${v.version_no}-${v.status}`} style={{ display: 'flex', gap: 10, alignItems: 'center', fontSize: 13, padding: '4px 0' }}>
              <span className="badge">v{v.version_no}</span><span className={`badge ${v.status}`}>{ui.t(v.status === 'pending' ? 'capability.status.pending' : 'capability.status.formal')}</span>
            </div>
          ))}</>}</>

  return (
    <section className={embeddedTab ? undefined : "view"} style={{ justifyContent: 'center' }}>
      <div style={{ flex: 1, width: '100%' }}>
        {!embeddedTab && <BackButton label={ui.t('editor.backGovernance')} onClick={onBack} marginBottom={8} />}
        {error && <ErrorBanner className="desc-banner" style={{ margin: '12px 0' }}>{ui.resolve(error)}</ErrorBanner>}
        {!embeddedTab && <h2>{res.name}</h2>}
        {!embeddedTab && <SegmentedControl className="seg" style={{ margin: '12px 0 4px' }}>
          <SegmentButton className={tab === 'front' ? 'active' : ''} onClick={() => void changeTab('front')}>{ui.t('resource.view.front')}</SegmentButton>
          <SegmentButton className={tab === 'admin' ? 'active' : ''} onClick={() => void changeTab('admin')}>{ui.t('resource.view.admin')}</SegmentButton>
        </SegmentedControl>}

        <DeclaredResourceSurface pluginId={res.plugin} pluginMeta={selMeta} resourceId={res.id} resourceScope="declared" view={tab} request={jfetch} onDirtyChange={setHostedDirty}>
        {resolvedMeta => tab === 'front' ? (
          <ResourceFrontPanel resource={res} pluginMeta={resolvedMeta} onSaved={reload} />
        ) : (
          <>
            <div className="card" style={{ margin: '12px 0' }}>
              <div className="section-title" style={{ marginTop: 0 }}>{ui.t('resource.analytics.title')}</div>
              <p className="muted" role="status">{ui.t('resource.analytics.unavailable')}</p>
            </div>
          </>
        )}
        </DeclaredResourceSurface>
      </div>
    </section>
  )
}

// ---------- 工具后台配置（决定账 #41：工具卡片在后台进后台配置，不跳前台） ----------
export function ToolAdminView({ frontKey, onBack, embedded = false, onDirtyChange, onTest }: { frontKey: string; onBack: () => void; embedded?: boolean; onDirtyChange?:(dirty:boolean)=>void; onTest?:()=>void }) {
  const {t}=useAdminMessages()
  return <HostedPluginSurface pluginId={frontKey} view="admin" embedded={embedded} onDirtyChange={onDirtyChange}
    onBack={onBack} backLabel={t('editor.backGovernance')} onOpenWorkbench={onTest || (()=>window.dispatchEvent(new CustomEvent('dsh:open-tool',{detail:frontKey})))}/>
}

// ---------- 系统托管（统一查看插件/资源/能力的托管与挂载状态） ----------
export function PluginDetailHeader({ name, pluginId, description, icon, version, status, statusClass, onBack, backLabel='返回插件治理', headerActions, children }: {
  name: string; pluginId: string; description?: string; icon?: string; version?: string
  status: string; statusClass: string; onBack: () => void; backLabel?:string; headerActions?: ReactNode; children: ReactNode
}) {
  const {t}=useAdminMessages()
  const shellRef = useRef<HTMLDivElement>(null)
  useEffect(() => { shellRef.current?.scrollIntoView({ block: 'start' }) }, [pluginId])
  useEffect(() => {
    const tabs = shellRef.current?.querySelector<HTMLElement>(':scope > .admin-connected-tabs[role="tablist"]')
    if (!tabs) return
    const revealSelection = () => {
      const selected = tabs.querySelector<HTMLElement>(':scope > [aria-selected="true"]')
      if (!selected || tabs.scrollWidth <= tabs.clientWidth) return
      const left = tabs.getBoundingClientRect().left + tabs.clientLeft
      const right = left + tabs.clientWidth
      const item = selected.getBoundingClientRect()
      if (item.right > right) tabs.scrollLeft += Math.ceil(item.right - right)
      else if (item.left < left) tabs.scrollLeft -= Math.ceil(left - item.left)
    }
    revealSelection()
    const selection = new MutationObserver(revealSelection)
    selection.observe(tabs, { childList: true, subtree: true, attributeFilter: ['aria-selected'] })
    const width = new ResizeObserver(revealSelection)
    width.observe(tabs)
    return () => { selection.disconnect(); width.disconnect() }
  }, [pluginId])
  return <div className="asset-detail-shell pg-detail-shell" ref={shellRef}>
    <BackButton label={backLabel==='返回插件治理'?t('editor.backGovernance'):backLabel} onClick={onBack} marginBottom={12} />
    <header className="asset-detail-head">
      <AssetIcon name={icon}/>
      <div className="pg-plugin-title">
        <h2 title={pluginId}><bdi>{name}</bdi><span className={`badge ${statusClass}`}>{status}</span>{version&&<small className="pg-version"><bdi>v{version}</bdi></small>}</h2>
        <p dir="auto">{description || t('resource.description.unavailable')}</p>
      </div>
      <div className="pg-header-actions">{headerActions}</div>
    </header>
    {children}
  </div>
}

export function HostOverviewView({onDirtyChange}: {onDirtyChange?: (dirty: boolean) => void} = {}) {
  const ui=useAdminMessages(),{t,number,bidi}=ui
  const {status}=useAssetMessages()
  const display=usePluginDisplay()
  const { confirm } = useDialog()
  const identity=localizationIdentity()
  const [storedAssets, setAssets] = useState<any[]>([])
  const [assetIdentity,setAssetIdentity]=useState('')
  const assets=assetIdentity===identity?storedAssets:[]
  const presentation=usePresentationMessages(assets.flatMap(p=>{
    const owner=declaredPanelOwner(p)
    return owner&&/^[a-f0-9]{64}$/.test(p.presentation_generation||'')&&['name','description'].some(field=>{
      const descriptor=parseMessageDescriptor(p[field+'_descriptor'],{expectedNamespace:owner})
      return descriptor&&descriptor.fallback===p[field]
    })?[owner]:[]
  }),assetIdentity===identity)
  const contextFor=(p:any):PresentationContext=>({owner:declaredPanelOwner(p)||'',identity:assetIdentity,generation:p.presentation_generation})
  const displayText=(p:any,field:'name'|'description')=>presentation.text(p,field,contextFor(p))
  const inventoryGeneration=useRef(0),inventoryAlive=useRef(true)
  useEffect(()=>{inventoryAlive.current=true;return()=>{inventoryAlive.current=false;inventoryGeneration.current++}},[])
  // Keep only the selected public node across destination unmount/remount.
  // Scope this ephemeral UI state to the live identity; never persist it.
  const wiringIdentity=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id])
  const routeOwner=wiringIdentity()
  const views=useRef<{owner:string;networks:Map<string,GovernanceNetworkView>;cordis?:CordisView}>({owner:'',networks:new Map()})
  if(views.current.owner!==routeOwner)views.current={owner:routeOwner,networks:new Map()}
  const rememberNetwork=(scope:string,view:GovernanceNetworkView)=>{if(views.current.owner===routeOwner)views.current.networks.set(scope,view)}
  const rememberCordis=(view:CordisView)=>{if(views.current.owner===routeOwner)views.current.cordis=view}
  const [returnRoute,setReturnRoute]=useState<{owner:string;label:string;go:()=>void}|null>(null)
  const origin=returnRoute?.owner===routeOwner?returnRoute:null

  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<LocalizedText>('')
  const failure=(value:any,withPrefix=false)=>setError(()=>()=>parseMessageDescriptor(value?.message_descriptor)?ui.resolve(value):String(withPrefix?value:value?.message||value))
  const current=()=>inventoryAlive.current&&!!identity&&assetIdentity===identity&&localizationIdentity()===identity
  const [detailPlugin, setDetailPlugin] = useState<string | null>(null)
  const [detailTab, setDetailTab] = useState<'overview' | 'front' | 'admin'>('overview')
  const [cordisTarget,setCordisTarget]=useState<{identity:string;id:string}|null>(null)
  type GovernanceTab = 'plugins' | 'entries' | 'network' | 'cordis' | 'coverage'
  const [tabState,setTabState]=useState<{tab:GovernanceTab;identity?:string}>({tab:'plugins'})
  const canReadCoverage=!!identity&&hasPermission('platform:admin')
  const coverageTabId=useId(),coveragePanelId=useId()
  const governanceTab=tabState.tab==='coverage'&&(!canReadCoverage||tabState.identity!==identity)?'plugins':tabState.tab
  const setGovernanceTab=(tab:GovernanceTab)=>setTabState({tab,identity:tab==='coverage'?identity:undefined})
  useEffect(()=>{
    setTabState(current=>current.tab==='coverage'&&(!canReadCoverage||current.identity!==identity)?{tab:'plugins'}:current)
  },[identity,canReadCoverage])
  const [selectedMethod,setSelectedMethod]=useState('')
  const [configDirty, setConfigDirty] = useState(false)
  const dirtyParts = useRef<Record<string, boolean>>({})
  const markDirty = (part: string, dirty: boolean) => { dirtyParts.current[part] = dirty; setConfigDirty(Object.values(dirtyParts.current).some(Boolean)) }
  useDraftReport(configDirty, onDirtyChange)
  const [governancePage,setGovernancePage]=useState('overview'),[governanceSection,setGovernanceSection]=useState('overview'),[managementFocus,setManagementFocus]=useState(''),[governanceNavigation,setGovernanceNavigation]=useState(0)
  const [query, setQuery] = useState('')
  const [retirementFilter,setRetirementFilter]=useState<'all'|'retired'|'current'>('all')
  const [layout, setLayout] = useAssetLayout('governance')
  const [loading, setLoading] = useState(true)
  const [catManager, setCatManager] = useState(false)
  const [categories, setCategories] = useState<string[]>([])
  const [categoryScopes,setCategoryScopes]=useState<Record<string,unknown>>({})
  const [categoryColors,setCategoryColors]=useState<Record<string,string|null>>({})
  const [recat, setRecat] = useState<any | null>(null)
  const account = getAccount()
  const collapsedCatsKey = preferenceKey(account?.tenant_id || '', account?.id || '', 'governance:collapsed-groups')
  const [collapsedCats, setCollapsedCats] = useState<Set<string>>(() => {
    try {
      const stored = JSON.parse(localStorage.getItem(collapsedCatsKey) || 'null')
      if (Array.isArray(stored) && stored.every(value => typeof value === 'string')) return new Set(stored)
    } catch { /* damaged or unavailable display preferences use existing defaults */ }
    return new Set(['__trash__'])
  })
  const [dragId, setDragId] = useState<string | null>(null)
  const [overId, setOverId] = useState<string | null>(null)
  const listScrollRef = useRef(0)  // 返回列表时恢复滚动位置
  useEffect(()=>{
    try{const stored=JSON.parse(localStorage.getItem(collapsedCatsKey)||'null');if(Array.isArray(stored)&&stored.every(value=>typeof value==='string')){setCollapsedCats(new Set(stored));return}}catch{/* display preference only */}
    setCollapsedCats(new Set(['__trash__']))
  },[collapsedCatsKey])

  // 详情打开前保存列表滚动位置；返回列表后恢复（停留在拖动/滚动处）
  useEffect(() => {
    if (detailPlugin === null) {
      requestAnimationFrame(() => {
        const el = document.querySelector('.view') as HTMLElement | null
        if (el) el.scrollTop = listScrollRef.current
      })
    }
  }, [detailPlugin])

  const openDetail = (id: string) => {setReturnRoute(null);setSelectedMethod('');setGovernancePage('overview');setManagementFocus('');
    const el = document.querySelector('.view') as HTMLElement | null
    if (el) listScrollRef.current = el.scrollTop
    setDetailPlugin(id); setDetailTab('overview')
  }

  const load = () => {
    const requestIdentity=localizationIdentity(),run=++inventoryGeneration.current
    const current=()=>inventoryAlive.current&&localizationIdentity()===requestIdentity&&run===inventoryGeneration.current
    setError(''); setLoading(true)
    // Unified inventory omits persisted sort_order. Read the existing metadata APIs;
    // resource control uses the hosting ID, while metadata/reorder uses resource_id.
    return Promise.all([jfetch(`${API}/plugins/unified`), jfetch(`${API}/resources?include_archived=true`), jfetch(`${API}/capabilities?include_archived=true`), jfetch(`${API}/tools`)])
      .then(([inventory, resources, capabilities, tools]) => { if(current()){setAssetIdentity(requestIdentity);setAssets(withAssetOrder(inventory, [...resources, ...capabilities, ...tools]))} })
      .catch(e => {if(current())failure(e,true)}).finally(() => {if(current())setLoading(false)})
  }
  useEffect(() => {
    setDetailPlugin(null);setRecat(null);setCatManager(false);setBusy(null)
    dirtyParts.current={};setConfigDirty(false);setDragId(null);setOverId(null)
    void load()
  }, [identity])
  const applyCategories = (d: any[]) => {setCategories(d.map(x => x.name));setCategoryScopes(Object.fromEntries(d.map(x=>[x.name,x.governance_scope])));setCategoryColors(Object.fromEntries(d.map(x=>[x.name,normalizeCategoryColor(x.color)??null])))}
  const categoryRequest=useRef(0)
  const loadCats = () => {
    const owner=localizationIdentity(),run=++categoryRequest.current
    const valid=()=>inventoryAlive.current&&owner===localizationIdentity()&&run===categoryRequest.current
    return jfetch(`${API}/plugin-categories`).then(rows=>{if(valid())applyCategories(rows)}).catch(e=>{if(valid())failure(e,true)})
  }
  useEffect(() => {setCategories([]);setCategoryScopes({});setCategoryColors({});void loadCats()}, [identity])
  const saveRecat = async () => {
    if (!recat||!current()) return
    setError('')
    try {
      await jfetch(`${API}/plugins/${recat.id}/meta`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ category: recat.category }) })
      if(current()){setRecat(null);await load()}
    } catch (e: any) {if(current())failure(e)}
  }

  const control = async (pid: string, action: 'enable' | 'disable' | 'quarantine' | 'recover') => {
    if(!current())return
    setBusy(pid); setError('')
    try {
      const asset = assets.find(p => p.id === pid)
      if(!asset)return
      if (asset?.interface_mode) {
        const hostId = asset.hosted_plugin_id || pid
        // Failed workers may remain registered; recover must succeed before enable.
        if (action === 'enable' && asset.state === 'failed') {
          await jfetch(`${API}/hosted-plugins/${encodeURIComponent(hostId)}/control`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'recover' }) })
          if(!current())return
        }
        await jfetch(`${API}/hosted-plugins/${encodeURIComponent(hostId)}/control`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action }) })
        if(current())window.dispatchEvent(new CustomEvent('dsh:plugin-state-changed',{detail:hostId}))
      } else if (asset?.kind === 'tool') {
        await jfetch(`${API}/tools/${encodeURIComponent(pid)}/status`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: action === 'enable' ? 'active' : 'disabled' }) })
      }
      if(current())await load()
    } catch (e: any) {if(current())failure(e)} finally {if(current())setBusy(null)}
  }

  const governanceName=(p:any)=>governanceDisplayName([displayText(p,'name'),p.name,p.label],undefined,p.hosted_plugin_id||p.plugin||p.id);
  const filteredAssets = assets.filter(a => matchesAsset({...a, description:[displayText(a,'description'),a.description,a.label,a.hosted_plugin_id,a.front_key,a.plugin,a.plugin_type].filter(Boolean).join(' ')}, query) && (retirementFilter==='all'||(a.retired===true)===(retirementFilter==='retired')))
  const hosted = filteredAssets.filter(a => a.interface_mode && !a.archived)
  const readyCount = hosted.filter((s) => ['ready','ACTIVE'].includes(s.state)).length
  const archivedAssets = assets.filter((a) => a.archived)
  const unclassifiedCount=filteredAssets.filter(asset=>!asset.archived&&governanceAssetScope(asset)==='unclassified').length
  const scopedActiveAssets=filteredAssets.filter(a=>!a.archived)
  const scopedArchivedAssets=filteredAssets.filter(a=>a.archived)
  const trashRef=useRef<HTMLButtonElement>(null)
  const [trashNavigation,setTrashNavigation]=useState(0)
  useEffect(()=>{if(trashNavigation){trashRef.current?.scrollIntoView({block:'start'});trashRef.current?.focus()}},[trashNavigation])
  const openTrash=(all=false)=>{
    if(all){setRetirementFilter('all');setQuery('')}
    setCollapsedCats(previous=>{const next=new Set(previous);next.delete('__trash__');return next})
    setTrashNavigation(value=>value+1)
  }
  const trashExpanded=!!query.trim()||!collapsedCats.has('__trash__')
  // 各分类插件数量（含归档，用于分类管理显示数量）
  const catCounts = (() => {
    const m: Record<string, number> = {}
    for (const a of assets) { const c = governanceCategoryLabel(a.category); m[c] = (m[c] || 0) + 1 }
    return m
  })()

  const toggleCat = (cat: string) => setCollapsedCats((prev) => {
    const n = new Set(prev); if (n.has(cat)) n.delete(cat); else n.add(cat)
    try { localStorage.setItem(collapsedCatsKey, JSON.stringify([...n])) } catch { /* display preference only */ }
    return n
  })

  // 按分类分组（顺序跟随分类管理；不在分类清单里的兜底排最后）；归档插件进回收站、不进分组
  const grouped = (() => {
    const groups: Record<string, any[]> = {}
    for (const a of scopedActiveAssets) { const cat = governanceCategoryLabel(a.category); (groups[cat] ||= []).push(a) }
    const known = categories.filter((c) => groups[c])
    const unknown = Object.keys(groups).filter((c) => !categories.includes(c))
    return [...known, ...unknown].map((cat) => ({ cat, items: groups[cat] }))
  })()

  const stateCls = assetStatusClass
  // 统一元数据/删除操作的 id：资源用 resource_id，其余用自身 id
  const metaIdOf = assetMetaId
  const removePlugin = async (p: any) => {
    if(!current()||!(await confirm({title:ui.message('plugin.delete.toTrashTitle'),message:()=>t('plugin.delete.toTrashMessage',{pluginName:bidi(displayText(p,'name'))}),danger:true,okText:ui.message('plugin.delete.toTrashButton')}))||!current())return
    setError('')
    try {await jfetch(`${API}/plugins/${metaIdOf(p)}/archive`,{method:'POST'});if(current()){setDetailPlugin(null);await load()}}catch(e){if(current())failure(e)}
  }
  const restorePlugin = async (p: any) => {
    if(!current())return
    setError('')
    try {await jfetch(`${API}/plugins/${metaIdOf(p)}/restore`,{method:'POST'});if(current())await load()}catch(e){if(current())failure(e)}
  }
  const hardDeletePlugin = async (p: any) => {
    if(!current())return
    if(p.can_permanently_delete===false){setError(()=>ui.message('plugin.delete.protectedHint'));return}
    if(!(await confirm({title:ui.message('plugin.delete.permanentTitle'),message:()=>t('plugin.delete.permanentMessage',{pluginName:bidi(displayText(p,'name')),codeWarning:p.code_dir?'\n\n'+t('plugin.delete.pathWarning',{path:'\n'+bidi(p.code_dir)}):''}),danger:true,okText:ui.message('plugin.delete.permanentButton')}))||!current())return
    setError('')
    try {
      const result = await jfetch(`${API}/plugins/${encodeURIComponent(metaIdOf(p))}?delete_code=true`, { method: 'DELETE' })
      if(!current())return
      await load()
      if(!current())return
      if (result?.ok !== true) setError('删除结果未确认，请以刷新后的回收站和登记记录为准。')
      else if (result.code_delete_error) setError(`「${p.name}」的登记记录已删除，代码目录清理失败。请勿重复删除，需单独核对目录。`)
    } catch (e: any) { if(current())failure(e) }
  }
  // 分类内拖拽排序（能力/资源/工具；系统插件不参与）
  const moveCard = async (targetId: string, pos: 'before' | 'after') => {
    if (!current()||!dragId || dragId === targetId) return
    const src = assets.find((a) => a.id === dragId)
    const tgt = assets.find((a) => a.id === targetId)
    if (!src || !tgt || src.kind === 'system' || (src.category || '') !== (tgt.category || '')) return
    const cat = src.category || ''
    const list = assets.filter((a) => !a.archived && (a.category || '') === cat)
    const from = list.findIndex((a) => a.id === dragId)
    const [moved] = list.splice(from, 1)
    const to = list.findIndex((a) => a.id === targetId)
    list.splice(pos === 'after' ? to + 1 : to, 0, moved)
    setDragId(null); setOverId(null); setError('')
    try {
      await jfetch(`${API}/plugins/reorder`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: list.map(metaIdOf) }) })
      if(current())await load()
    } catch (e: any) {if(current())failure(e)}
  }
  const selectedPlugin = assets.find(p => p.id === detailPlugin)
  const leaveDetail = async (next: () => void) => {
    if(!current())return
    if(configDirty&&!(await confirm({title:ui.message('unsaved.dialog.title'),message:ui.message('config.unsaved.switchMessage'),danger:true,okText:ui.message('config.unsaved.leaveButton')})))return
    if(!current())return
    next() // Mounted editors keep reporting their own state; unmount clears only their part.
  }
  const openGovernancePage = (page: string, focus = '') => {
    const navigate = () => {setDetailTab('overview');setGovernancePage(page);setManagementFocus(focus);setGovernanceNavigation(value=>value+1)}
    // Internal governance navigation keeps editors mounted and their drafts intact.
    if (detailTab === 'overview') navigate()
    else void leaveDetail(navigate)
  }
  const openInterface = (summary:Parameters<typeof fdeInterfaceUrl>[0]) => {
    const target=fdeInterfaceUrl(summary)
    if(!target){setError(()=>ui.message('plugin.error.interfaceNotOpened'));return}
    if (!busy) void leaveDetail(() => {
      if (wiringIdentity() === routeOwner) window.location.assign(target)
    })
  }
  const pushReturn=(label:string,restore:()=>void)=>setReturnRoute({owner:routeOwner,label,go:()=>{
    if(wiringIdentity()!==routeOwner)return
    restore();setReturnRoute(origin)
  }})
  const openCordisForPlugin=(plugin:any)=>void leaveDetail(()=>{
    const previousTarget=cordisTarget,previousView=views.current.cordis
    const detailBack=origin
    // Preserve the prior assembly pane if this trip is nested.
    setReturnRoute({owner:routeOwner,label:'返回原插件详情',go:()=>{
      if(wiringIdentity()!==routeOwner)return
      views.current.cordis=previousView;setCordisTarget(previousTarget)
      setDetailPlugin(plugin.id);setDetailTab(detailTab);setSelectedMethod(selectedMethod);setGovernancePage(governanceSection);setManagementFocus(managementFocus);setReturnRoute(detailBack)
    }})
    views.current.cordis=undefined
    setCordisTarget({identity:routeOwner,id:plugin.hosted_plugin_id||plugin.id})
    setDetailPlugin(null)
    setGovernanceTab('cordis')
  })
  const openGlobalNetwork=(id:string,kind:'node'|'entry',backLabel:string,restore:()=>void)=>{
    const previous=views.current.networks.get('global')
    pushReturn(backLabel,()=>{if(previous)rememberNetwork('global',previous);else views.current.networks.delete('global');restore()})
    rememberNetwork('global',{mode:previous?.mode??'graph',variant:previous?.variant??'star',query:'',filter:'all',selection:{id,kind},focused:false,status:'all',relations:'all',neighbors:false,positions:previous?.positions??{}})
    setDetailPlugin(null);setGovernanceTab('network')
  }
  const openDetailFromPane=(id:string,pane:'cordis'|'network')=>{
    if(!assets.some(item=>item.id===id)){setError('当前账号没有读取到该插件，未切换页面。');return}
    openDetail(id)
    if(pane==='network')setGovernancePage('interfaces')
    pushReturn(pane==='network'?'返回原接线图':'返回原装配位置',()=>{setDetailPlugin(null);setGovernanceTab(pane)})
  }
  const selectGovernanceTab=(tab:typeof governanceTab)=>{
    if(tab===governanceTab)return
    if(governanceTab==='cordis'&&tab==='plugins')void load()
    if(tab==='cordis')setCordisTarget(null)
    setReturnRoute(null);setGovernanceTab(tab)
  }
  const renderCard = (p: any) => <div key={p.id} className={`asset-governance-card${dragId === p.id ? ' dragging' : ''}${overId === p.id && dragId !== p.id ? ' drag-over' : ''}`}
    onDragOver={e => { if (p.kind === 'system') return; e.preventDefault(); setOverId(p.id) }}
    onDrop={e => { e.preventDefault(); const rect = e.currentTarget.getBoundingClientRect(); moveCard(p.id, e.clientY < rect.top + rect.height / 2 ? 'before' : 'after') }}>
    {p.kind !== 'system' && <span className="drag-grip" draggable title={t('plugin.directory.dragSort')} onDragStart={e => { setDragId(p.id); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', p.id) }} onDragEnd={() => { setDragId(null); setOverId(null) }}>⠿</span>}
    <AssetCard name={governanceName(p)} description={displayText(p,'description')} icon={p.icon} onOpen={() => openDetail(p.id)} meta={<><span className={`badge ${stateCls(p)}`}>{p.retired?t('plugin.status.retired'):status(p)}</span>{p.version && <span>v{p.version}</span>}{governanceAssetScope(p)==='unclassified'&&<span>{t('plugin.status.unconfirmedBusinessScope')}</span>}</>}/>
  </div>
  return <section className="asset-page admin-page"><div className="asset-page-inner">
    {display.error&&<div className="asset-notice asset-error" role="alert">{display.error}</div>}
    {error && <div className="asset-notice asset-error" role="alert">{ui.resolve(error)} <button className="btn sm" onClick={load}>{t('common.retry')}</button></div>}
    {selectedPlugin ? (() => {
      const p = selectedPlugin
      const gov = p.governance || {}
      const professionalView = detailTab === 'admin' ? 'admin' : 'front'
      const professional = professionalPageMethods(p.methods, professionalView, selectedMethod)
      const nativeLifecycle = isNativeLifecycleManaged(p)
      const lifecycleControls = !nativeLifecycle && (hasQueryLifecycleControls(p) || p.kind !== 'system' || ['web-search', 'file_markitdown', 'backup'].includes(p.hosted_plugin_id || p.id))
      const hostedPlugin = !!p.interface_mode
      const hasFront = display.visible(metaIdOf(p),'front') && (p.kind === 'capability' || p.kind === 'resource' || (p.kind === 'tool' ? hasToolPage(p.front_key,p.front_available) : (p.has_ui && gov.has_front)))
      const hasAdmin = display.visible(metaIdOf(p),'admin') && (p.kind === 'capability' || p.kind === 'resource' || (p.has_ui && gov.has_admin))
      return <>
        <PluginDetailHeader key={p.id} name={governanceName(p)} pluginId={p.id} description={displayText(p,'description')} icon={p.icon} version={p.version} status={p.retired?t('plugin.status.retired'):status(p)} statusClass={stateCls(p)} backLabel={origin?.label} onBack={() => leaveDetail(origin?.go??(()=>setDetailPlugin(null)))} headerActions={<>
          {hasFront&&<button className="btn" onClick={()=>void leaveDetail(()=>setDetailTab('front'))}>{t('plugin.action.front')}</button>}{hasAdmin&&<button className="btn" onClick={()=>void leaveDetail(()=>setDetailTab('admin'))}>{t('plugin.action.admin')}</button>}
          {nativeLifecycle && hasPermission('platform:admin') && <button className="btn danger" onClick={() => openCordisForPlugin(p)}>{t('plugin.action.lifecycle')}</button>}
          {canEnablePlugin(p, lifecycleControls, p.governance?.default_enabled) && <button className="btn" disabled={busy === p.id} onClick={() => control(p.id, 'enable')}>{t('plugin.action.enable')}</button>}
          {lifecycleControls && ((hostedPlugin && ['ready', 'degraded'].includes(p.state)) || (!hostedPlugin && p.kind === 'tool' && p.status === 'active')) && <button className="btn danger" disabled={busy === p.id} onClick={async () => { if (await confirm({ title: '停用插件', message: `停用「${p.name}」？依赖它的插件与会话可能受影响，数据保留。`, danger: true, okText: '停用插件' })) control(p.id, 'disable') }}>{t('plugin.action.disable')}</button>}
        <div className="pg-inline-operation" aria-label={t('plugin.operations.aria')}>

          <DismissibleMenu className="pg-more-actions" summary={<>{t('plugin.operations.more')} <span aria-hidden="true">⌄</span></>}><div className="pg-more-menu" onClick={event => { if ((event.target as HTMLElement).closest('button')) event.currentTarget.closest('details')?.removeAttribute('open') }}>
            <button onClick={() => openGovernancePage('manage','display')}>{t('plugin.action.entryDisplay')}</button>
            {[['name',t('plugin.action.rename')],['group',t('plugin.action.changeGroup')],['icon',t('plugin.action.changeIcon')]].map(([field,label]) => <button key={field} onClick={() => openGovernancePage('manage',field)}>{label}</button>)}
            <button onClick={() => leaveDetail(() => window.dispatchEvent(new CustomEvent('dsh:open-publish')))}>{t('plugin.action.publishManagement')}</button>
            <button onClick={() => openGovernancePage('manage','description')}>{t('plugin.action.editDescriptionTags')}</button>
            <button onClick={() => leaveDetail(() => {setDetailPlugin(null);setCatManager(true)})}>{t('plugin.action.adjustCategory')}</button>
            {lifecycleControls && hostedPlugin && p.state !== 'quarantined' && <button disabled={busy === p.id} onClick={async () => { if (current()&&await confirm({title:ui.message('plugin.confirm.quarantineTitle'),message:()=>t('plugin.confirm.quarantineMessage',{pluginName:bidi(displayText(p,'name'))}),danger:true,okText:ui.message('plugin.action.quarantine')})&&current()) void control(p.id,'quarantine') }}>{t('plugin.action.quarantine')}</button>}
            {lifecycleControls && hostedPlugin && p.state === 'quarantined' && <button disabled={busy === p.id} onClick={() => control(p.id, 'recover')}>{t('plugin.action.recoverQuarantine')}</button>}
            {p.kind !== 'system' && <button onClick={() => removePlugin(p)}>{t('plugin.delete.toTrashButton')}</button>}
            <button onClick={() => openGovernancePage('manage','recovery')}>{t('plugin.action.viewRecovery')}</button>
          </div></DismissibleMenu>
        </div>
        </>}>
        <nav className="asset-tabs admin-primary-tabs admin-connected-tabs" role="tablist" aria-label={t('plugin.detail.tabs.aria')}>
          {[['overview',t('plugin.detail.tab.overview')],['methods',t('plugin.detail.tab.methods')],['health',t('plugin.detail.tab.health')],['interfaces',t('plugin.detail.tab.interfaces')]].map(([key,label])=><button key={key} role="tab" aria-selected={detailTab==='overview'&&governanceSection===key} onClick={()=>openGovernancePage(key)}>{label}</button>)}
          {detailTab!=='overview'&&<button role="tab" aria-selected="true">{detailTab==='front'?t('plugin.detail.tab.front'):t('plugin.detail.tab.admin')}</button>}
        </nav>
        </PluginDetailHeader>
        <div className="asset-detail-body pg-detail-body admin-settings-body" role="tabpanel">
          {detailTab!=='overview'&&<ProfessionalMethodNavigation catalog={p.methods} presentation={contextFor(p)} view={professionalView} selected={selectedMethod} onSelect={id=>void leaveDetail(()=>setSelectedMethod(id))}/>}
          {detailTab === 'overview' && <PluginGovernance onOpenCordis={p.interface_mode?()=>openCordisForPlugin(p):undefined} initialNetworkView={views.current.networks.get(p.id)} onNetworkViewChange={view=>rememberNetwork(p.id,view)} onOpenInterface={openInterface} key={JSON.stringify([routeOwner,p.id])} plugin={p} networkAssets={assets} request={jfetch} hideOperations hideNavigation onPageChange={setGovernanceSection} initialPage={governancePage} navigationSerial={governanceNavigation} configuration={p.interface_mode==='config_only'?<DialoguePluginConfigEditor pluginId={p.id} embedded onDirtyChange={value=>markDirty('config',value)} onClose={()=>{markDirty('config',false);load()}}/>:isFormalConfigurationCandidate(p)?<FormalResourceConfiguration plugin={p} request={jfetch} fallback={p.resource_id&&Object.keys(p.config_schema||{}).length>0?<ResourceDetailView resourceId={p.resource_id} governancePanel="configuration" embeddedTab="admin" onDirtyChange={value=>markDirty('resource-config',value)} onBack={()=>{}}/>:undefined} renderResource={(id,schema,initial)=><Fragment key={id}><ResourceDetailView resourceId={id} governancePanel="configuration" embeddedTab="admin" formalConfigurationSchema={schema} allowInitialDraftConfiguration={initial} onDirtyChange={value=>markDirty('resource-config',value)} onBack={()=>{}}/><ResourceDetailView resourceId={id} governancePanel="versions" embeddedTab="admin" formalConfigurationSchema={schema} allowInitialDraftConfiguration={initial} onBack={()=>{}}/></Fragment>}/>:p.resource_id&&Object.keys(p.config_schema||{}).length>0?<ResourceDetailView resourceId={p.resource_id} governancePanel="configuration" embeddedTab="admin" onDirtyChange={value=>markDirty('resource-config',value)} onBack={()=>{}}/>:undefined} selectedMethod={selectedMethod} availableViews={{front:hasFront,admin:hasAdmin}} onMethodChange={setSelectedMethod} onDirtyChange={value=>markDirty('governance',value)} onOpenView={view=>{if(view==='front'?hasFront:hasAdmin)void leaveDetail(()=>setDetailTab(view));else setError('该专业入口未声明或已被当前租户隐藏，请在管理与显示中查看。')}} onOpenGlobal={()=>leaveDetail(()=>openGlobalNetwork(p.hosted_plugin_id||p.id,'node','返回原插件详情',()=>{setDetailPlugin(p.id);setGovernancePage('interfaces')}))} management={<PluginGovernanceManagement plugin={p} metadataId={metaIdOf(p)} categories={categories} request={jfetch} onSaved={load} focus={managementFocus} assetUsage={(p.resource_id||p.kind==='capability')?<ResourceDetailView resourceId={p.resource_id||p.id} assetKind={p.kind==='capability'?'capability':'resource'} governancePanel="usage" embeddedTab="admin" onBack={()=>{}}/>:undefined} assetVersions={p.resource_id?<ResourceDetailView resourceId={p.resource_id} governancePanel="versions" embeddedTab="admin" onBack={()=>{}}/>:undefined} onDirtyChange={value=>markDirty("metadata",value)} renderIcons={(value,save,disabled)=><IconPicker value={value} onSave={save} disabled={disabled}/>}/>}/>}
          {detailTab==='front'&&!hasFront&&<p role="status">该前台入口已隐藏；能力和数据保留。</p>}
          {detailTab === 'front' && hasFront && <PluginReadiness pluginId={p.hosted_plugin_id||p.id} enabled={hostedPlugin||p.kind==='tool'} state={hostedPlugin?p.state:p.kind==='tool'?(p.status==='active'?'ready':'stopped'):undefined} request={jfetch}>{p.has_ui && gov.has_front ? <HostedPluginSurface embedded onDirtyChange={value=>markDirty('hosted',value)} pluginId={p.hosted_plugin_id || p.id} resourceId={gov.selected_resource_ui === true ? p.resource_id : undefined} methodId={professional.methodId} view="front" onBack={() => leaveDetail(() => setDetailPlugin(null))} backLabel="返回插件治理"/>
            : p.kind === 'tool' ? <ToolFrontContent embedded onDirtyChange={value=>markDirty('tool-front',value)} backLabel="返回插件治理" frontKey={p.front_key} onBack={() => leaveDetail(() => setDetailPlugin(null))} onNewChat={() => window.dispatchEvent(new CustomEvent('dsh:open-chat'))}/>
            : p.kind === 'resource' ? <ResourceDetailView key={p.id} resourceId={p.resource_id} embeddedTab="front" onBack={() => leaveDetail(() => setDetailPlugin(null))}/>
            : p.kind === 'capability' ? <CapabilityDetail capId={p.id} onBack={() => leaveDetail(() => setDetailPlugin(null))}/>
            : <HostedPluginSurface embedded onDirtyChange={value=>markDirty('hosted',value)} pluginId={p.hosted_plugin_id || p.id} resourceId={gov.selected_resource_ui === true ? p.resource_id : undefined} methodId={professional.methodId} view="front" onBack={() => leaveDetail(() => setDetailPlugin(null))} backLabel={t('editor.backGovernance')}/>}</PluginReadiness>}
          {detailTab==='admin'&&!hasAdmin&&<p role="status">{t('plugin.detail.adminHidden')}</p>}
          {detailTab === 'admin' && hasAdmin && (p.has_ui && gov.has_admin ? <HostedPluginSurface embedded onDirtyChange={value=>markDirty('hosted',value)} pluginId={p.hosted_plugin_id || p.id} resourceId={gov.selected_resource_ui === true ? p.resource_id : undefined} methodId={professional.methodId} view="admin" onOpenWorkbench={hasFront?()=>leaveDetail(()=>setDetailTab('front')):undefined} onBack={() => leaveDetail(() => setDetailPlugin(null))} backLabel={t('editor.backGovernance')}/>
            : p.kind === 'resource' ? <ResourceDetailView key={p.id} resourceId={p.resource_id} onDirtyChange={value=>markDirty('resource',value)} embeddedTab="admin" onBack={() => leaveDetail(() => setDetailPlugin(null))}/>
            : p.kind === 'capability' ? <CapabilityEditor capId={p.id} onDirtyChange={value=>markDirty('capability',value)}/>
            : p.kind === 'tool' ? <ToolAdminView frontKey={p.front_key} embedded onDirtyChange={value=>markDirty('tool',value)} onTest={()=>leaveDetail(()=>window.dispatchEvent(new CustomEvent('dsh:open-tool',{detail:p.front_key})))} onBack={() => leaveDetail(() => setDetailPlugin(null))}/>
            : <HostedPluginSurface embedded onDirtyChange={value=>markDirty('hosted',value)} pluginId={p.hosted_plugin_id || p.id} resourceId={gov.selected_resource_ui === true ? p.resource_id : undefined} methodId={professional.methodId} view="admin" onOpenWorkbench={hasFront?()=>leaveDetail(()=>setDetailTab('front')):undefined} onBack={() => leaveDetail(() => setDetailPlugin(null))} backLabel={t('editor.backGovernance')}/>)}

        </div>
      </>
    })() : <>
      <PageHeading variant="admin"><div><h2>{t('plugin.title.governance')}</h2><p>{t('plugin.governance.subtitle')}</p></div></PageHeading>
      <nav className={`asset-tabs admin-primary-tabs admin-connected-tabs${canReadCoverage ? ' localization-coverage-tabs' : ''}`} role="tablist" aria-label={t('plugin.governance.aria')}><button role="tab" aria-selected={governanceTab==='plugins'} onClick={()=>selectGovernanceTab('plugins')} >{t('plugin.governance.tab.plugins')}</button><button role="tab" aria-selected={governanceTab==='entries'} onClick={()=>selectGovernanceTab('entries')}>使用入口</button><button role="tab" aria-selected={governanceTab==='network'} onClick={()=>selectGovernanceTab('network')}>{t('plugin.governance.tab.wiring')}</button><button role="tab" aria-selected={governanceTab==='cordis'} onClick={()=>selectGovernanceTab('cordis')}>{t('plugin.governance.tab.assembly')}</button>{canReadCoverage&&<button id={coverageTabId} role="tab" aria-selected={governanceTab==='coverage'} aria-controls={governanceTab==='coverage'?coveragePanelId:undefined} onClick={()=>selectGovernanceTab('coverage')}>{t('plugin.governance.tab.coverage')}</button>}</nav>
      <div className="admin-settings-body">
      {governanceTab==='coverage'?<LocalizationCoverage key={identity} identity={identity} tabId={coverageTabId} panelId={coveragePanelId} request={jfetch}/>:governanceTab==='entries'?<PluginUseEntries key={routeOwner} request={jfetch}/>:governanceTab==='cordis'?<Suspense fallback={<p role="status">{t('plugin.assembly.loading')}</p>}><CordisGovernance key={routeOwner} initialView={views.current.cordis} onViewChange={rememberCordis} onBack={origin?.go} backLabel={origin?.label} onOpenNetwork={id=>{const previous=views.current.cordis;openGlobalNetwork(id,'entry','返回原装配位置',()=>{views.current.cordis=previous;setCordisTarget(cordisTarget);setGovernanceTab('cordis')})}} request={jfetch} initialRegistrationId={cordisTarget?.identity===routeOwner?cordisTarget.id:undefined} productIds={assets.map(asset=>asset.hosted_plugin_id||asset.id)} onOpenPlugin={registrationId=>{const asset=assets.find(item=>(item.hosted_plugin_id||item.id)===registrationId);if(asset)openDetailFromPane(asset.id,'cordis');else setError('当前账号没有读取到该登记插件，未按名称跳转。')}}/></Suspense>:governanceTab==='network'?<PluginGovernanceNetwork key={routeOwner} assets={assets} initialView={views.current.networks.get('global')} onViewChange={view=>rememberNetwork('global',view)} onBack={origin?.go} backLabel={origin?.label} request={jfetch} onOpenPlugin={id=>openDetailFromPane(id,'network')} onOpenInterface={openInterface}/>:<>
      <div className="asset-stats"><StatCard label={t('plugin.stats.unarchived')} value={scopedActiveAssets.length}/><StatCard label={t('plugin.stats.loaded')} value={readyCount}/><StatCard label={t('plugin.stats.attention')} value={hosted.filter(p => ['quarantined','failed','degraded','FAILED','ERROR'].includes(p.state)).length}/><StatCard label={t('plugin.trash.title')} value={scopedArchivedAssets.length} onClick={scopedArchivedAssets.length?()=>openTrash():undefined}/></div>
      <p className="muted" role="status">当前显示：{retirementFilter==='retired'?'已退役':retirementFilter==='current'?'未退役':'全部状态'}{query.trim()?' · 搜索结果':''}（{filteredAssets.length} 项）。上方为当前筛选统计，不是全站插件总数。{archivedAssets.length>0&&<> <button className="pg-link" onClick={()=>openTrash(true)}>全部回收站（{archivedAssets.length}项）</button>（清空筛选和搜索）</>}</p>
      <div className="pg-plugin-toolbar"><AssetToolbar searchLabel={t('plugin.directory.search')} query={query} onQuery={setQuery} layout={layout} onLayout={setLayout}><SegmentedControl aria-label="退役筛选">{([['all','全部状态'],['current','未退役'],['retired','已退役']] as const).map(([value,label])=><SegmentButton key={value} selected={retirementFilter===value} className={retirementFilter===value?'active':''} onClick={()=>setRetirementFilter(value)}>{label}</SegmentButton>)}</SegmentedControl><button className="btn sm" onClick={() => setCatManager(true)}>分类管理与排序</button></AssetToolbar></div>{unclassifiedCount>0&&<p className="muted" role="status">{unclassifiedCount} 个插件的业务归属尚未确认，已在当前列表标注；入口显示和运行状态保持原设置。</p>}
      {grouped.map(({cat, items}) => { const collapsed = !query.trim() && collapsedCats.has(cat); return <div key={cat}>
        <button className="asset-group-toggle" aria-expanded={!collapsed} onClick={() => toggleCat(cat)}><span className="asset-caret">{collapsed ? '▸' : '▾'}</span><AssetGroupSwatch name={cat} color={categoryColors[cat]}/>{items.every(item=>!governanceCategoryValue(item.category))?t('category.uncategorized'):<bdi>{cat}</bdi>}<small>{t('plugin.category.itemsCount',{count:number(items.length)})}</small></button>
        {!collapsed && <div className={`asset-grid${layout === 'list' ? ' is-list' : ''}`}>{items.map(renderCard)}</div>}
      </div> })}
      {!grouped.length && !scopedArchivedAssets.length && !error && <AssetEmpty>{loading?t('common.loading'):<><p>{query.trim()?t('plugin.empty.search'):retirementFilter==='retired'?'没有仅标记退役、尚未撤项的插件':t('plugin.empty')}</p>{retirementFilter==='retired'&&<p>已正式撤项的插件不再出现在这里，其他插件仍可在全部列表中查看。</p>}{(retirementFilter!=='all'||query.trim())&&<button className="btn" onClick={()=>{setRetirementFilter('all');setQuery('')}}>查看全部插件</button>}</>}</AssetEmpty>}
      {scopedArchivedAssets.length > 0 && <div>
        <button ref={trashRef} className="asset-group-toggle" aria-expanded={trashExpanded} onClick={() => toggleCat('__trash__')}><span className="asset-caret">{trashExpanded ? '▾' : '▸'}</span>{t('plugin.trash.title')}<small>{t('plugin.category.itemsCount',{count:number(scopedArchivedAssets.length)})}</small></button>
        {trashExpanded && <div className={`asset-grid${layout === 'list' ? ' is-list' : ''}`}>{scopedArchivedAssets.map(p => <article key={p.id} className="asset-card"><div className="asset-card-main"><AssetIcon name={p.icon}/><strong>{governanceName(p)}</strong><span className="muted">{governanceCategoryLabel(p.category)}</span></div><div className="asset-card-footer"><button className="btn sm" onClick={() => restorePlugin(p)}>{t('plugin.action.restore')}</button><button className="btn sm danger" disabled={p.can_permanently_delete === false} title={p.can_permanently_delete === false ? '内置托管工具请停用或保留在回收站，代码随应用统一维护。' : undefined} onClick={() => hardDeletePlugin(p)}>{t('plugin.action.permanentDelete')}</button></div>{p.can_permanently_delete===false&&<p className="muted">内置托管工具由统一发布维护，不能彻底删除。</p>}</article>)}</div>}
      </div>}
      </>}
      </div>
    </>}
    {current()&&catManager && <AssetModal title={t('category.modal.title')} onClose={() => setCatManager(false)}><p className="muted" style={{ fontSize: 12 }}>{t('category.modal.guidance')}</p><CategoryManager categories={categories} governanceScopes={categoryScopes} colors={categoryColors} onCategoriesReadback={applyCategories} apiBase={`${API}/plugin-categories`} protectedNames={[]} counts={catCounts} onChanged={async () => { await loadCats(); await load() }}/></AssetModal>}
    {current()&&recat && <div className="modal" onClick={() => setRecat(null)}><div className="modal-box" style={{ width: 380 }} onClick={e => e.stopPropagation()}><div className="dlg-head"><h3>{t('category.action.change')} · <bdi>{displayText(recat,'name')}</bdi></h3><button className="dlg-x" aria-label={ui.common('action.close')} onClick={() => setRecat(null)}>✕</button></div><select aria-label={t('category.select.aria')} dir="auto" className="cfg-select" style={{ width: '100%' }} value={governanceCategoryValue(recat.category)} onChange={e => setRecat({...recat, category: e.target.value})}><option value="">{t('category.uncategorized')}</option>{categories.map(c => <option key={c} value={c}>{c}</option>)}</select><div className="btns"><button className="btn" onClick={() => setRecat(null)}>{t('common.cancel')}</button><button className="btn primary" onClick={saveRecat}>{t('common.save')}</button></div></div></div>}
  </div></section>
}

// System configuration keeps its unrelated sections; model editors stay in the public surface.
export function PluginsAdminView({initialTab='apikey',menuPanel,settingsAllowed=true,onDirtyChange}:{initialTab?:'apikey'|'menu'|'storage';menuPanel?:(onDirty:(dirty:boolean)=>void)=>ReactNode;settingsAllowed?:boolean;onDirtyChange?:(dirty:boolean)=>void}={}) {
  const {t,message}=useAdminMessages()
  const [tab,setTab]=useState(initialTab)
  const [selectedStorageTenant,setStorageTenant]=useState<string|null>(null)
  const [storageTenants,setStorageTenants]=useState<{id:string;name:string}[]>([])
  const [storageTenantsError,setStorageTenantsError]=useState('')
  const [storageTenantsLoading,setStorageTenantsLoading]=useState(true)
  const [storageTenantsRetry,retryStorageTenants]=useState(0)
  const dirty=useRef(false)
  const {confirm}=useDialog()
  const currentAccount=getAccount()
  const isPlatformAdmin=!!currentAccount?.permissions?.includes('platform:admin')
  const currentTenant=currentAccount?.tenant_id || ''
  const active=settingsAllowed?tab:'menu'
  const storageTenant=isPlatformAdmin?selectedStorageTenant ?? currentTenant:currentTenant
  const isStorageTemplate=isPlatformAdmin&&!storageTenant
  const currentTenantName=storageTenants.find(t=>t.id===currentTenant)?.name
  const currentTenantLabel=currentTenantName?`当前租户 · ${currentTenantName}`:'当前账号所在租户'
  const storageTargetLabel=isStorageTemplate?'平台默认模板':storageTenant===currentTenant?currentTenantLabel:storageTenants.find(t=>t.id===storageTenant)?.name || '所选租户'
  useEffect(()=>{setTab(initialTab);dirty.current=false},[initialTab])
  useEffect(()=>{
    if(active!=='storage'||!isPlatformAdmin)return
    const request=new AbortController()
    setStorageTenantsLoading(true);setStorageTenantsError('')
    void jfetch(`${API}/tenants`,{signal:request.signal}).then((rows:{id:string;name:string}[])=>{
      if(!request.signal.aborted)setStorageTenants(rows)
    }).catch(()=>{
      if(!request.signal.aborted)setStorageTenantsError('无法读取租户列表。')
    }).finally(()=>{
      if(!request.signal.aborted)setStorageTenantsLoading(false)
    })
    return ()=>request.abort()
  },[active,isPlatformAdmin,currentAccount?.id,storageTenantsRetry])
  const reportDirty=(value:boolean)=>{dirty.current=value;onDirtyChange?.(value)}
  const confirmDiscard=()=>confirm({
    title:message('unsaved.dialog.title'),
    message:message('unsaved.dialog.message'),
    danger:true,
    okText:message('unsaved.dialog.button'),
  })
  const changeTab=async(next:typeof tab)=>{
    if(next===tab)return
    if(dirty.current&&!await confirmDiscard())return
    reportDirty(false);setTab(next)
  }
  const changeStorageTenant=async(next:string)=>{
    if(next===storageTenant)return
    if(dirty.current&&!await confirmDiscard())return
    reportDirty(false);setStorageTenant(next)
  }
  if(!settingsAllowed&&!menuPanel)return null
  return <section className="admin-page system-configuration-page">
    <PageHeading variant="admin"><div><h2>{t('systemConfig.title')}</h2></div></PageHeading>
    <nav className="asset-tabs system-configuration-tabs admin-primary-tabs admin-connected-tabs" role="tablist" aria-label={t('systemConfig.categories.aria')}>
      {settingsAllowed&&<><button role="tab" aria-selected={active==='apikey'} onClick={()=>void changeTab('apikey')}>{t('systemConfig.tab.models')}</button><button role="tab" aria-selected={active==='storage'} onClick={()=>void changeTab('storage')}>{t('systemConfig.tab.storage')}</button></>}
      {menuPanel&&<button role="tab" aria-selected={active==='menu'} onClick={()=>void changeTab('menu')}>{t('systemConfig.tab.menu')}</button>}
    </nav>
    <div className={`admin-settings-body${active==='apikey'?' admin-nested-surface':''}`}>
    {active==='menu'?menuPanel?.(reportDirty):active==='storage'?<div className="storage-control-page">
      {isPlatformAdmin&&<><div className="cfg-row storage-control-target"><label htmlFor="storage-config-target">{t('storage.target.label')}</label><select id="storage-config-target" className="cfg-input" value={storageTenant} onChange={e=>void changeStorageTenant(e.target.value)}>
        {currentTenant&&<option value={currentTenant}>{currentTenantLabel}</option>}
        {storageTenants.filter(t=>t.id!==currentTenant).map(t=><option key={t.id} value={t.id}>{t.name}</option>)}
        {storageTenant&&storageTenant!==currentTenant&&!storageTenants.some(t=>t.id===storageTenant)&&<option value={storageTenant} disabled>租户不在当前目录中</option>}
        <option value="">{t('storage.target.platformDefault')}</option>
      </select>{storageTenantsLoading&&<span className="muted" role="status">正在读取租户列表…</span>}</div>
      {storageTenantsError&&<div><ErrorBanner>{storageTenantsError}</ErrorBanner><button className="btn" onClick={()=>retryStorageTenants(n=>n+1)}>重试读取租户</button></div>}</>}
      {(!isPlatformAdmin||!storageTenant||storageTenant===currentTenant||storageTenants.some(t=>t.id===storageTenant))&&<StorageControlPanel key={`${currentAccount?.id||''}:${storageTenant}`} tenantId={storageTenant} targetLabel={storageTargetLabel} isTemplate={isStorageTemplate} onDirtyChange={reportDirty}/>}
    </div>:<PublicModelManagement initialPage="models" onDirtyChange={reportDirty}/>}
    </div>
  </section>
}

function PublicModelManagement({initialPage,onDirtyChange}:{initialPage:'models'|'special';onDirtyChange?:(dirty:boolean)=>void}) {
 const {t}=useAdminMessages()
 const lifetime=useModelRequestScope(jfetch)
 const [state,setState]=useState<{scope:object;target?:{plugin_id:string;view:'admin'};error?:'modelManagement.error.unavailable'|'modelManagement.error.load'}|null>(null)
 const initialContext=useRef({page:initialPage}).current
 useEffect(()=>{const task=lifetime.begin();setState(null);void task.request('/api/v1/settings/model').then(value=>{if(!task.current())return;const target=(value as any)?.management_ui;if(target?.available===true&&typeof target.plugin_id==='string'&&target.view==='admin')setState({scope:lifetime.scope,target});else setState({scope:lifetime.scope,error:'modelManagement.error.unavailable'})}).catch(()=>{if(task.current())setState({scope:lifetime.scope,error:'modelManagement.error.load'})})},[lifetime.scope])
 const current=state?.scope===lifetime.scope?state:null
 if(!current)return <p className="muted" role="status">{t('modelManagement.loading')}</p>
 if(!current.target)return <ErrorBanner>{current.error&&t(current.error)}</ErrorBanner>
 return <HostedPluginSurface pluginId={current.target.plugin_id} view={current.target.view} embedded headingProvided initialContext={initialContext} onDirtyChange={onDirtyChange}/>
}
function CategoryManager({ categories, apiBase, onChanged, protectedNames = [], counts,governanceScopes,colors,onCategoriesReadback }: { categories: string[]; apiBase: string; onChanged: () => void | Promise<void>; protectedNames?: string[]; counts?: Record<string, number>;governanceScopes?:Record<string,unknown>;colors?:Record<string,string|null>;onCategoriesReadback?:(rows:any[])=>void }) {
  const ui=useAdminMessages(),{t,number,bidi}=ui
  const {prompt,confirm}=useDialog()
  const owner=useRef(localizationIdentity()).current,alive=useRef(true)
  useEffect(()=>{alive.current=true;return()=>{alive.current=false}},[])
  const current=()=>alive.current&&!!owner&&localizationIdentity()===owner&&hasPermission('platform:admin')
  const ensureCurrent=()=>{if(!current())throw new DOMException('Category identity changed','AbortError')}
  const token=JSON.parse(owner||'[]')[0]
  const request=async(url:string,init?:RequestInit)=>{ensureCurrent();const value=await jfetch(url,{...init,headers:{...init?.headers,Authorization:`Bearer ${token}`}});ensureCurrent();return value}
  const [newName,setNewName]=useState(''),[error,setError]=useState<LocalizedText>(''),[scopeNotice,setScopeNotice]=useState<LocalizedText>('')
  const [dragId,setDragId]=useState<string|null>(null),[overId,setOverId]=useState<string|null>(null),[saving,setSaving]=useState(false)
  const savingRef=useRef(false)
  const startSave=()=>{if(!current()||savingRef.current)return false;savingRef.current=true;setSaving(true);setError('');return true}
  const endSave=()=>{savingRef.current=false;if(current())setSaving(false)}
  const failure=(value:any)=>{if(current())setError(()=>value instanceof Error?value:String(value))}
  const changed=async()=>{ensureCurrent();await onChanged();ensureCurrent()}
  const saveColor=async(name:string,color:string|null)=>{
    if(!startSave())return;setScopeNotice('')
    try{const rows=await saveCategoryColor(request,apiBase,name,color,ensureCurrent);ensureCurrent();if(onCategoriesReadback)onCategoriesReadback(rows);else await changed();ensureCurrent();setScopeNotice(()=>ui.message('category.notice.colorSaved'))}catch(e){failure(e)}finally{endSave()}
  }
  const saveScope=async(name:string,scope:string)=>{
    if(!startSave())return;setScopeNotice('')
    try{await request(`${apiBase}/${encodeURIComponent(name)}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,governance_scope:scope})});ensureCurrent();const rows=await request(apiBase);ensureCurrent();if(!Array.isArray(rows)||rows.find(row=>row.name===name)?.governance_scope!==scope)throw ui.error('category.error.scopeReadback');await changed();ensureCurrent();setScopeNotice(()=>ui.message('category.notice.scopeSaved'))}catch(e){failure(e)}finally{endSave()}
  }
  const addCat=async()=>{
    if(!newName.trim()||!startSave())return
    try{await request(apiBase,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:newName.trim()})});ensureCurrent();setNewName('');await changed();ensureCurrent()}catch(e){failure(e)}finally{endSave()}
  }
  const renameCat=async(oldName:string)=>{
    if(!current()||protectedNames.includes(oldName))return
    const value=await prompt({title:ui.message('category.dialog.rename'),value:oldName})
    if(!current()||!value?.trim()||value.trim()===oldName||!startSave())return
    try{await request(`${apiBase}/${encodeURIComponent(oldName)}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:value.trim()})});ensureCurrent();await changed();ensureCurrent()}catch(e){failure(e)}finally{endSave()}
  }
  const delCat=async(name:string)=>{
    if(!current()||protectedNames.includes(name))return
    if(counts&&!canDeleteCategory(name,counts[name]||0,protectedNames)){setError(()=>ui.message('category.error.notEmpty'));return}
    const agreed=await confirm({title:ui.message('category.confirm.deleteTitle'),message:ui.message('category.confirm.deleteMessage',{categoryName:bidi(name)}),danger:true})
    if(!current()||!agreed||!startSave())return
    try{await request(`${apiBase}/${encodeURIComponent(name)}`,{method:'DELETE'});ensureCurrent();await changed();ensureCurrent()}catch(e){failure(e)}finally{endSave()}
  }
  const moveCat=async(target:string,pos:'before'|'after')=>{
    if(!dragId||dragId===target||!categories.includes(dragId)||!categories.includes(target)||!startSave())return
    const names=[...categories],[moved]=names.splice(names.indexOf(dragId),1),to=names.indexOf(target);names.splice(pos==='after'?to+1:to,0,moved)
    setDragId(null);setOverId(null)
    try{await request(`${apiBase}/reorder`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({names})});ensureCurrent();await changed();ensureCurrent()}catch(e){failure(e)}finally{endSave()}
  }

  return (
    <div>
      {scopeNotice&&<p className="muted" role="status">{ui.resolve(scopeNotice)}</p>}
      {error && <ErrorBanner className="desc-banner" style={{ margin: '0 0 10px' }}>{ui.resolve(error)}</ErrorBanner>}
      <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
        <input className="cfg-input" style={{ minWidth: 0 }} disabled={saving} placeholder={t('category.field.newName')} value={newName} onChange={(e) => setNewName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) addCat() }} />
        <button className="btn primary sm" style={{ flexShrink: 0 }} disabled={saving || !newName.trim()} onClick={addCat}>{saving ? '保存中…' : '添加'}</button>
      </div>
      {categories.map((name) => (
        <div key={name}
          className={`cap-card compact${dragId === name ? ' dragging' : ''}${overId === name && dragId && dragId !== name ? ' drag-over' : ''}`}
          style={{ flexDirection: 'row', flexWrap:'wrap', alignItems: 'center', gap: 8, marginBottom: 6 }}
          onDragOver={(e) => { e.preventDefault(); setOverId(name) }}
          onDrop={(e) => { e.preventDefault(); const rect = (e.currentTarget as HTMLElement).getBoundingClientRect(); moveCat(name, e.clientY < rect.top + rect.height / 2 ? 'before' : 'after') }}>
          <span className="drag-grip" draggable={!saving} onDragStart={() => setDragId(name)} onDragEnd={() => { setDragId(null); setOverId(null) }} title="拖动排序">⠿</span>
          <AssetGroupSwatch name={name} color={colors?.[name]}/><span style={{ flex: 1, fontWeight: 500 }}>{name}{protectedNames.includes(name) && <span className="badge" style={{ marginLeft: 6, fontSize: 12 }}>{t('category.badge.builtin')}</span>}<span className="muted" style={{ marginLeft: 8, fontSize: 12, fontWeight: 400 }}>{t('plugin.category.itemsCount',{count:number(counts?.[name]??0)})}</span></span>
          <button className="btn sm" disabled={saving || protectedNames.includes(name)} onClick={() => renameCat(name)}>{t('category.action.rename')}</button>
          <button className="btn sm danger" title={counts?.[name] ? '分类内有插件，不能删除' : undefined} disabled={saving || protectedNames.includes(name) || !!counts?.[name]} onClick={() => delCat(name)}>{t('category.confirm.deleteTitle')}</button>
          {colors&&hasPermission('platform:admin')&&<CategoryColorEditor name={name} color={colors[name]??null} disabled={saving} onSave={color=>saveColor(name,color)}/>}
          {governanceScopes&&<div style={{width:'100%'}}><p className="muted">归属变更影响本分类全部 {counts?.[name] ?? 0} 个插件：归属信息与运行状态独立；混合分类请先调整插件分类。</p><span className="muted">治理显示归属 · </span><SegmentedControl aria-label={`${name}的治理显示归属`}>{[['business','业务'],['infrastructure','基础支撑'],['unclassified','未确认']].map(([value,label])=><SegmentButton key={value} className={governanceScopes[name]===value?'active':''} selected={governanceScopes[name]===value} aria-label={`${name}：${label}`} disabled={saving||!hasPermission('platform:admin')||!['business','infrastructure','unclassified'].includes(String(governanceScopes[name]))} onClick={()=>void saveScope(name,value)}>{label}</SegmentButton>)}</SegmentedControl>{!['business','infrastructure','unclassified'].includes(String(governanceScopes[name]))&&<p className="muted">当前服务尚未提供分类归属，请在加载新合同后刷新。</p>}</div>}
        </div>
      ))}
    </div>
  )
}

export function IconPicker({ value, onSave, disabled }: { value: string; onSave: (icon: string) => void; disabled?: boolean }) {
  const [query, setQuery] = useState('')
  const needle = query.trim().toLowerCase()
  const groups = ASSET_ICON_GROUPS.map(({ label, icons }) => ({
    label, icons: icons.filter(icon => `${label} ${icon.label} ${icon.id}`.toLowerCase().includes(needle)),
  })).filter(group => group.icons.length > 0)
  return <div className="asset-icon-picker" role="group" aria-label="插件图标">
    <label className="asset-icon-search">查找图标
      <input className="cfg-input" type="search" value={query} placeholder="名称或用途，如备份" onChange={e => setQuery(e.target.value)}/>
    </label>
    {groups.map(group => <section key={group.label} className="asset-icon-category" aria-label={group.label}>
      <h5>{group.label}</h5>
      <div className="asset-icon-choices">{group.icons.map(({id,label}) => <button key={id} type="button" className="asset-icon-choice" aria-pressed={value === id} disabled={disabled} onClick={() => onSave(id)}><AssetIcon name={id}/><span>{label}</span></button>)}</div>
    </section>)}
    {groups.length === 0 && <p role="status">没有匹配的图标</p>}
  </div>
}
