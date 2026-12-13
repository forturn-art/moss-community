import { ShareButton } from './plugin-share'
import { ErrorBanner } from '../../../packages/dsh-ui/react'
import { BackButton } from './asset-ui'
import { useCallback, useEffect, useRef, useState } from 'react'
import { getAccount, getToken } from './auth'
import { useDialog } from './dialog'
import { API, jfetch, fmt } from './view-request'
import { lazy, Suspense } from 'react'
import './task-workbench.css'
const CapabilityOutput = lazy(() => import('./capability-output').then(m => ({default:m.CapabilityOutput})))

interface Task { id: string; name: string; prompt?: string; refined_prompt?: string; capability_id: string; capability_ids?: string[]; project_id?: string; schedule: Record<string, any>; input: Record<string, any>; enabled: boolean; last_run_at: string | null; next_run_at: string | null; created_at: string; status?: string; key_requirement?: string; owner_account_id?: string }
interface TaskProject { id: string; name: string }
function taskProjectIdentityKey() {
  const account = getAccount()
  return JSON.stringify([account?.tenant_id || '', account?.id || '', getToken()])
}
interface TaskRunRecord { id: string; task_id: string; capability_id: string; input: Record<string, any>; output: Record<string, any>; created_at: string; capability_name?: string; task_name?: string; version_no?: number; minor_no?: number; status?: string; started_at?: string; finished_at?: string; is_trial?: boolean }
type MobileTaskRunsState = { identity: string; status: 'loading' } | { identity: string; status: 'error'; message: string } | { identity: string; status: 'success'; records: TaskRunRecord[] }
function isTaskRunList(value: unknown): value is TaskRunRecord[] {
  return Array.isArray(value) && value.every((record: any) => record && typeof record === 'object' && !Array.isArray(record) &&
    typeof record.id === 'string' && typeof record.task_id === 'string' && typeof record.capability_id === 'string' && typeof record.created_at === 'string' &&
    record.input && typeof record.input === 'object' && !Array.isArray(record.input) && record.output && typeof record.output === 'object' && !Array.isArray(record.output))
}
interface Cap { id: string; name: string; active_version_no: number; active_minor_no?: number; versions?: any[] }

export function findVisibleTask<T extends {id: string}>(tasks: T[], requestedId?: string | null): T | null {
  return requestedId ? tasks.find(task => task.id === requestedId) || null : null
}
export function taskRunSummary(output?: Record<string, any>): string {
  if (typeof output?.error === 'string' && output.error.trim()) return output.error
  if (typeof output?.answer === 'string' && output.answer.trim()) return output.answer
  const values = output?.values
  return values && typeof values === 'object' && Object.keys(values).length ? JSON.stringify(values).slice(0, 60) : '—'
}
export function taskRunDuration(run: {started_at?: string; finished_at?: string}): string {
  const start = Date.parse(run.started_at || ''), end = Date.parse(run.finished_at || '')
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return '耗时未提供'
  const ms = Math.round(end - start)
  return ms < 1000 ? `${ms} 毫秒` : `${(ms / 1000).toFixed(1)} 秒`
}
export function taskConversationHref(value: unknown, origin: string): string | null {
  if (typeof value !== 'string' || !value.trim()) return null
  try {
    const base = new URL(origin), url = new URL(value, base)
    const id = url.searchParams.get('conversation_id') || ''
    if (url.origin !== base.origin || url.username || url.password || url.pathname !== '/' || url.searchParams.get('dsh_view') !== 'chat' || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id)) return null
    return `/?dsh_view=chat&conversation_id=${encodeURIComponent(id)}`
  } catch { return null }
}

// Without an output-definition snapshot, serialized records remain available as details.
// Do not mistake them for a readable business conclusion or invent plugin-specific fields.
function TaskBoardOutput({output}:{output:Record<string, any>}) {
  let structured = false
  if (!output.error && !output.outputs?.length) {
    if (typeof output.answer === 'string' && output.answer.trim()) {
      try { const value = JSON.parse(output.answer); structured = value !== null && typeof value === 'object' } catch { /* Plain text stays the primary result. */ }
    } else structured = !!output.values && typeof output.values === 'object' && Object.keys(output.values).length > 0
  }
  const preview = <Suspense fallback={<p className="muted">正在加载成果预览…</p>}><CapabilityOutput output={output} /></Suspense>
  return structured ? <div><p className="muted">本次返回结构化记录，可展开查看完整内容。</p><details className="task-structured-result"><summary>查看完整结构化成果</summary>{preview}</details></div> : preview
}

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
const _taskStatus = (t: Task) => {
  if (t.status === 'stopping') return { label: '停止中', cls: 'pending' }
  if (t.status === 'stopped') return { label: '停止', cls: 'personal' }
  if (t.status === 'running') return { label: '运行中', cls: 'pending' }
  if (t.enabled) return { label: '启用', cls: 'formal' }
  return { label: '暂停', cls: 'personal' }
}
const _schedText = (s: Record<string, any> | undefined) => {
  if (!s) return '一次性'
  if (s.type === 'monthly') return `每月 ${s.day || 1} 号 ${s.at || ''}`.trim()
  if (s.type === 'weekly') return `每周${s.weekday != null && s.weekday !== '' ? WEEKDAYS[Number(s.weekday) % 7] : ''} ${s.at || ''}`.trim()
  if (s.type === 'daily') return `每天 ${s.at || ''}`.trim()
  if (s.type === 'once') return s.date ? `${s.date} ${s.at || ''}`.trim() : '一次性'
  return '一次性'
}
const _runStatus = (r: TaskRunRecord) => {
  if (r.status === 'running') return { label: '运行中', cls: 'pending' }
  if (r.status === 'stopped') return { label: '停止', cls: 'personal' }
  if (r.status === 'failed') return { label: '失败', cls: 'personal' }
  if (r.status === 'incomplete') return { label: '成果不完整', cls: 'pending' }
  if (r.status === 'over_quota') return { label: '容量超限', cls: 'personal' }
  return { label: '成功', cls: 'formal' }
}

// ---------- 工作台（定时任务：统一对话驱动 + 整合视图） ----------
export function WorkbenchView({ onBack, backLabel = '返回工作台', onNewChat: _onNewChat, focusTaskId = null, mobile = false }: { onBack?: () => void; backLabel?: string; onNewChat?: () => void; focusTaskId?: string | null; mobile?: boolean }) {
  const { confirm } = useDialog()
  const [tasks, setTasks] = useState<Task[]>([])
  const [caps, setCaps] = useState<Cap[]>([])
  const [records, setRecords] = useState<TaskRunRecord[]>([])
  const [runsError, setRunsError] = useState('')
  const [mobileRunsState, setMobileRunsState] = useState<MobileTaskRunsState | null>(null)
  const [error, setError] = useState('')
  const [taskLoading, setTaskLoading] = useState(true)
  const [taskLoadFailed, setTaskLoadFailed] = useState(false)
  const [busy, setBusy] = useState('')
  const [searchQ, setSearchQ] = useState('')
  const [listView, setListView] = useState<'results' | 'tasks'>('results')
  const [taskProjectFilter, setTaskProjectFilter] = useState('all')
  const projectIdentity = taskProjectIdentityKey()
  const [projectList, setProjectList] = useState<{ identity: string; items: TaskProject[] }>({ identity: projectIdentity, items: [] })
  const projects = projectList.identity === projectIdentity ? projectList.items : []
  const [projectsLoading, setProjectsLoading] = useState(false)
  const [projectsError, setProjectsError] = useState('')
  const projectReadSequence = useRef(0)
  const runReadSequence = useRef(0)
  const currentMobileRuns = mobileRunsState?.identity === projectIdentity ? mobileRunsState : null
  const visibleRecords = mobile ? (currentMobileRuns?.status === 'success' ? currentMobileRuns.records : []) : records

  // 编辑草稿
  const [editingId, setEditingId] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [prompt, setPrompt] = useState('')
  const [refinedPrompt, setRefinedPrompt] = useState('')
  const [selCapIds, setSelCapIds] = useState<string[]>([])
  const [projectId, setProjectId] = useState('')
  const [keyReq, setKeyReq] = useState('')
  const [input, setInput] = useState<Record<string, any>>({})
  const [stype, setStype] = useState('daily')
  const [sat, setSat] = useState('09:00')
  const [sday, setSday] = useState(1)
  const [sweekday, setSweekday] = useState(0)
  const [sdate, setSdate] = useState('')
  const [trialResult, setTrialResult] = useState<Record<string, any> | null>(null)
  const [trialing, setTrialing] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [refining, setRefining] = useState(false)

  // 内嵌运行记录展开
  const [openRuns, setOpenRuns] = useState<string | null>(null)
  // D2：运行记录默认只列最近 5 条，可逐任务展开看全部
  const [allRunsOpen, setAllRunsOpen] = useState<Record<string, boolean>>({})
  const [boardTask, setBoardTask] = useState<{id: string; identity: string} | null>(null)
  const [boardRunId, setBoardRunId] = useState<string | null>(null)
  const focusedTask = useRef('')
  useEffect(() => {
    const task = findVisibleTask(tasks, focusTaskId)
    if (!task || focusedTask.current === projectIdentity+'|'+task.id) return
    focusedTask.current=projectIdentity+'|'+task.id
    if (!mobile) { setBoardTask({id:task.id,identity:projectIdentity}); setBoardRunId(null); return }
    setListView('tasks')
    setOpenRuns(task.id)
    requestAnimationFrame(() => document.querySelector(`[data-task-id=\"${task.id}\"]`)?.scrollIntoView({block: 'center'}))
  }, [focusTaskId, tasks, mobile, projectIdentity])

  const reload = async () => {
    setTaskLoading(true); setTaskLoadFailed(false)
    try {
      if (mobile) {
        const [t, c] = await Promise.all([
          jfetch(`${API}/tasks`),
          jfetch(`${API}/capabilities`).catch(() => [] as Cap[]),
        ])
        if (!Array.isArray(t)) throw new Error('定时任务数据无法读取，请重试。')
        setTasks(t); setCaps(c)
        await loadMobileRuns()
      } else {
        const [t, c, runRead] = await Promise.all([
          jfetch(`${API}/tasks`),
          jfetch(`${API}/capabilities`).catch(() => [] as Cap[]),
          jfetch(`${API}/tasks/runs`).then((value: unknown) => {
            if (!isTaskRunList(value)) throw new Error('运行记录格式不正确，请重试。')
            return { records: value, error: '' }
          }).catch((e: unknown) => ({ records: null, error: e instanceof Error ? e.message : String(e) })),
        ])
        if (!Array.isArray(t)) throw new Error('定时任务数据无法读取，请重试。')
        setTasks(t); setCaps(c)
        if (runRead.records) setRecords(runRead.records)
        setRunsError(runRead.error)
      }
    } catch (e) { setTaskLoadFailed(true); throw e } finally { setTaskLoading(false) }
  }
  useEffect(() => { reload().catch((e) => setError(`定时任务加载失败：${e}`)) }, [])
  const loadMobileRuns = useCallback(async () => {
    const identity = taskProjectIdentityKey()
    const request = ++runReadSequence.current
    const isCurrent = () => request === runReadSequence.current && identity === taskProjectIdentityKey()
    setMobileRunsState({ identity, status: 'loading' })
    try {
      const result = await jfetch(`${API}/tasks/runs`)
      if (!isTaskRunList(result)) throw new Error('运行记录格式不正确，请重试。')
      if (isCurrent()) setMobileRunsState({ identity, status: 'success', records: result })
    } catch (e) {
      if (isCurrent()) setMobileRunsState({ identity, status: 'error', message: e instanceof Error ? e.message : String(e) })
    }
  }, [])
  useEffect(() => {
    if (!mobile) return
    void loadMobileRuns()
    return () => { runReadSequence.current += 1 }
  }, [mobile, projectIdentity, loadMobileRuns])
  const loadProjects = useCallback(async () => {
    const identity = taskProjectIdentityKey()
    const request = ++projectReadSequence.current
    const isCurrent = () => request === projectReadSequence.current && identity === taskProjectIdentityKey()
    setProjectsLoading(true); setProjectsError('')
    try {
      const result = await jfetch(`${API}/projects`)
      if (!Array.isArray(result) || result.some((project: any) => !project || typeof project.id !== 'string' || typeof project.name !== 'string')) {
        throw new Error('项目列表格式不正确，请重试。')
      }
      if (isCurrent()) setProjectList({ identity, items: result.map((project: TaskProject) => ({ id: project.id, name: project.name })) })
    } catch (e) {
      if (isCurrent()) setProjectsError(`项目列表读取失败：${e instanceof Error ? e.message : String(e)}`)
    } finally { if (isCurrent()) setProjectsLoading(false) }
  }, [])
  useEffect(() => {
    if (!mobile) return
    void loadProjects()
    return () => { projectReadSequence.current += 1 }
  }, [mobile, projectIdentity, loadProjects])
  const isUnassigned = (t: Task) => !t.owner_account_id

  const guardDiscard = (fn: () => void) => {
    if (dirty) {
      confirm({ title: '放弃未保存修改', message: '当前草稿有未保存修改，切换将丢失。', danger: true, okText: '放弃并离开' }).then((ok) => { if (ok) fn() })
    } else fn()
  }
  const resetDraft = () => { setName(''); setPrompt(''); setRefinedPrompt(''); setSelCapIds([]); setProjectId(''); setKeyReq(''); setInput({}); setStype('daily'); setSat('09:00'); setSday(1); setSweekday(0); setSdate(''); setTrialResult(null); setDirty(false) }
  const openNew = () => guardDiscard(() => { setEditingId('new'); resetDraft() })
  const closeEditor = () => guardDiscard(() => { setEditingId(null); resetDraft() })
  const openEdit = (t: Task) => guardDiscard(() => {
    setEditingId(t.id); setName(t.name); setPrompt(t.prompt || ''); setRefinedPrompt(t.refined_prompt || '')
    setSelCapIds(t.capability_ids || (t.capability_id ? [t.capability_id] : []))
    setProjectId(t.project_id || ''); setKeyReq(t.key_requirement || ''); setInput(t.input || {})
    const s = t.schedule || {}
    setStype(['monthly', 'weekly', 'daily'].includes(String(s.type)) ? String(s.type) : 'once')
    setSat(String(s.at || '09:00')); setSday(Number(s.day || 1)); setSweekday(Number(s.weekday ?? 0)); setSdate(String(s.date || ''))
    setTrialResult(null); setDirty(false)
  })
  const touch = () => setDirty(true)

  const buildSchedule = (): Record<string, any> => {
    if (stype === 'monthly') return { type: 'monthly', at: sat, day: sday }
    if (stype === 'weekly') return { type: 'weekly', at: sat, weekday: sweekday }
    if (stype === 'daily') return { type: 'daily', at: sat }
    return { type: 'once', at: sat, date: sdate || undefined }
  }

  const save = async (enable: boolean) => {
    if (!prompt.trim() && !selCapIds.length) { setError('请填写任务描述或选择能力'); return }
    if (stype === 'once' && (!sdate || !sat)) { setError('请选择一次性任务的执行日期和时间'); return }
    setError(''); setBusy('save')
    const body = {
      name: name.trim() || prompt.trim().slice(0, 30) || caps.find(c => c.id === selCapIds[0])?.name || '定时任务', prompt: prompt.trim(), refined_prompt: refinedPrompt.trim(),
      capability_id: selCapIds[0] || '', capability_ids: selCapIds, project_id: projectId,
      schedule: buildSchedule(), input, enabled: enable, key_requirement: keyReq,
    }
    try {
      if (editingId && editingId !== 'new') await jfetch(`${API}/tasks/${editingId}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      else await jfetch(`${API}/tasks`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      setDirty(false); setEditingId(null); resetDraft(); await reload()
    } catch (e) { setError(String(e)) } finally { setBusy('') }
  }

  const doRefine = async () => {
    if (!prompt.trim()) return
    setRefining(true)
    try {
      const res = await jfetch(`${API}/tasks/refine-prompt`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ prompt: prompt.trim() }) })
      if (res.refined_prompt) setRefinedPrompt(res.refined_prompt)
      if (res.name) setName(res.name)
      if (res.schedule_suggestion) {
        const s = res.schedule_suggestion
        if (s.type) setStype(s.type)
        if (s.at) setSat(s.at)
      }
      touch()
    } catch (e) { setError(`智能整理失败：${e}`) } finally { setRefining(false) }
  }

  const trialRun = async () => {
    const capId = selCapIds[0] || ''
    if (!capId && !prompt.trim()) { setError('请填写任务描述或选择能力'); return }
    setError(''); setTrialing(true); setTrialResult(null)
    const body = { capability_id: capId, capability_ids: selCapIds, prompt: prompt.trim(), refined_prompt: refinedPrompt.trim(), project_id: projectId, input, key_requirement: keyReq }
    try {
      let rec: any
      if (editingId && editingId !== 'new') rec = await jfetch(`${API}/tasks/${editingId}/trial`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      else rec = await jfetch(`${API}/tasks/trial`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      setTrialResult(rec.output || {}); await reload()
    } catch (e) { setError(String(e)) } finally { setTrialing(false) }
  }

  const toggleTask = async (t: Task) => { setError(''); try { await jfetch(`${API}/tasks/${t.id}/toggle`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !t.enabled }) }); await reload() } catch (e) { setError(String(e)) } }
  const stopTask = async (t: Task) => {
    if (!(await confirm({ title: '停止任务', message: `停止「${t.name}」？将暂停后续调度。`, danger: true, object: t.name }))) return
    setError(''); try { await jfetch(`${API}/tasks/${t.id}/stop`, { method: 'POST' }); await reload() } catch (e) { setError(String(e)) }
  }
  const runNow = async (t: Task) => { setError(''); setBusy('run-' + t.id); try { await jfetch(`${API}/tasks/${t.id}/run`, { method: 'POST' }); await reload() } catch (e) { setError(String(e)) } finally { setBusy('') } }
  const delTask = async (t: Task) => {
    if (!(await confirm({ title: '删除任务', message: `删除任务「${t.name}」？其全部运行历史会一并清除，且不可恢复。`, danger: true, object: t.name }))) return
    setError(''); try { await jfetch(`${API}/tasks/${t.id}`, { method: 'DELETE' }); if (editingId === t.id) { setEditingId(null); resetDraft() }; await reload() } catch (e) { setError(String(e)) }
  }
  // B2：只有「运行中/停止中」才给人工解除入口。stopping 常显；
  // 超时不构成执行已停止的证据，运行中的任务不能人工复位。
  const isStuck = (t: Task) => t.status === 'stopping'
  const releaseStuck = async (t: Task) => {
    if (!(await confirm({ title: '解除卡住状态', message: `「${t.name}」当前停止中。仅在执行已结束且无运行记录时复位；若仍在执行会拒绝解除，避免重复执行。确认尝试解除？`, danger: true, object: t.name }))) return
    setError(''); try { await jfetch(`${API}/tasks/${t.id}/release`, { method: 'POST' }); await reload() } catch (e) { setError(String(e)) }
  }

  const toggleCapId = (id: string) => { setSelCapIds((prev) => prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]); touch() }
  const RUNS_PAGE = 5
  const tasksRunCount = (taskId: string) => visibleRecords.filter((r) => r.task_id === taskId).length
  const runsOf = (taskId: string) => {
    const all = visibleRecords.filter((r) => r.task_id === taskId)
    return allRunsOpen[taskId] ? all : all.slice(0, RUNS_PAGE)
  }

  // 手机项目筛选只按任务记录中的 project_id 与可读取项目列表匹配。
  const filteredTasks = tasks.filter((t) => {
    if (searchQ && !t.name.toLowerCase().includes(searchQ.toLowerCase())) return false
    if (!mobile || taskProjectFilter === 'all') return true
    if (taskProjectFilter === 'unassigned') return !t.project_id
    return t.project_id === taskProjectFilter
  })
  const enabledCount = tasks.filter((t) => t.enabled).length
  const visibleEnabledCount = filteredTasks.filter((t) => t.enabled).length
  const emptyMessage = searchQ ? '没有匹配的任务'
    : mobile && taskProjectFilter === 'unassigned' ? '未归属项目下没有任务'
      : mobile && taskProjectFilter !== 'all' ? `${projects.find(project => project.id === taskProjectFilter)?.name || '所选项目'}下没有任务`
        : '还没有定时任务'

  const editor = (showTrial: boolean) => (
    <div className="card" style={{ marginBottom: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <h3 style={{ margin: 0 }}>{editingId && editingId !== 'new' ? '编辑任务' : '新建任务'}</h3>
        {dirty && <span className="badge pending">有未保存修改</span>}
      </div>
      {/* 任务描述 */}
      <div className="cfg-label">任务描述</div>
      <textarea className="cfg-textarea" style={{ minHeight: 72 }} value={prompt} onChange={(e) => { setPrompt(e.target.value); setRefinedPrompt(''); setName(''); touch() }} placeholder={"用自然语言描述你想定期完成的事\n例如：每天早上帮我查一下待审的报销单，金额大的标出来"} />
      <div style={{ display: 'flex', gap: 8, marginTop: 6, alignItems: 'center' }}>
        <button className="btn sm" onClick={doRefine} disabled={!prompt.trim() || refining}>{refining ? '整理中...' : '智能整理'}</button>
        <span className="muted">AI 帮你精炼描述、建议调度</span>
      </div>
      {refinedPrompt && (
        <div style={{ marginTop: 10, padding: '12px 14px', background: 'var(--sidebar-bg)', border: '1px solid var(--border-soft)', borderRadius: 10 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--accent)', marginBottom: 8 }}>AI 整理结果（可修改）</div>
          <div className="cfg-label" style={{ marginTop: 0 }}>精炼描述</div>
          <textarea className="cfg-textarea" style={{ minHeight: 40 }} value={refinedPrompt} onChange={(e) => { setRefinedPrompt(e.target.value); touch() }} />
        </div>
      )}
      {/* 引用能力（多选 chip）*/}
      <div className="cfg-label">引用能力 <span className="muted">（可选，可多选）</span></div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 6 }}>
        {caps.map((c) => (
          <span key={c.id} onClick={() => toggleCapId(c.id)} style={{ display: 'inline-flex', alignItems: 'center', padding: '3px 10px', border: `1px solid ${selCapIds.includes(c.id) ? 'var(--accent)' : 'var(--border)'}`, borderRadius: 6, fontSize: 12, color: selCapIds.includes(c.id) ? 'var(--accent)' : 'var(--ink-2)', background: selCapIds.includes(c.id) ? 'var(--accent-soft)' : 'var(--card)', cursor: 'pointer', fontWeight: selCapIds.includes(c.id) ? 500 : 400 }}>{c.name}</span>
        ))}
        {caps.length === 0 && <span className="muted" style={{ fontSize: 12 }}>暂无可用能力</span>}
      </div>
      <div className="muted" style={{ marginTop: 4, fontSize: 12 }}>选中后 AI 执行时优先调用这些能力；不选则纯对话推理</div>
      {/* 作用项目 */}
      <div className="cfg-label">作用项目 <span className="muted">（可选，仅作归属标注，当前不影响执行）</span></div>
      <select className="cfg-select" value={projectId} onChange={(e) => { setProjectId(e.target.value); touch() }}>
        <option value="">不限项目（全局）</option>
        <option value="reimburse">异地就医手工报销</option>
        <option value="fund-monitor">基金运行监测</option>
      </select>
      {/* 调度 */}
      <div className="cfg-label">调度</div>
      <div className="cfg-grid">
        <div><select className="cfg-select" value={stype} onChange={(e) => { setStype(e.target.value); touch() }}><option value="daily">每天</option><option value="weekly">每周</option><option value="monthly">每月</option><option value="once">一次性</option></select></div>
        {<div><input aria-label="执行时间（北京时间）" className="cfg-input" type="time" value={sat} onChange={(e) => { setSat(e.target.value); touch() }} /></div>}
        {stype === 'monthly' && <div><input className="cfg-input" type="number" min={1} max={31} value={sday} onChange={(e) => { setSday(Number(e.target.value)); touch() }} placeholder="几号" /></div>}
        {stype === 'weekly' && <div><select className="cfg-select" value={sweekday} onChange={(e) => { setSweekday(Number(e.target.value)); touch() }}>{WEEKDAYS.map((w, i) => <option key={i} value={i}>{w}</option>)}</select></div>}
        {stype === 'once' && <div><input className="cfg-input" type="date" aria-label="执行日期" value={sdate} onChange={(e) => { setSdate(e.target.value); touch() }} /></div>}
      </div>
      {/* 操作 */}
      <div style={{ marginTop: 14, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <button className="btn primary" onClick={() => save(true)} disabled={(!prompt.trim() && !selCapIds.length) || busy === 'save'}>保存并开启</button>
        {showTrial && <button className="btn" style={mobile ? { minHeight: 44 } : undefined} onClick={trialRun} disabled={trialing}>{trialing ? '试运行中...' : '试运行'}</button>}
        <button className="btn" onClick={closeEditor}>取消</button>
      </div>
      <p className="muted" style={{ margin: '8px 0 0', fontSize: 12 }}>保存后立即启用；若只想先存下不启用，保存后在列表行点「暂停」即可。</p>
      {trialResult && (<div style={{ marginTop: 14 }}><div className="section-title" style={{ margin: '0 0 8px' }}>试运行成果</div><Suspense fallback={<p className="muted">正在加载成果预览…</p>}><CapabilityOutput output={trialResult} /></Suspense></div>)}
    </div>
  )

  const taskRow = (t: Task) => {
    const st = _taskStatus(t)
    const unassigned = isUnassigned(t)
    const tRuns = runsOf(t.id)
    const capLabel = (t.capability_ids || []).length > 0 ? `引用: ${(t.capability_ids || []).map((id) => caps.find((c) => c.id === id)?.name || id).join(', ')}` : ''
    const projectLabel = t.project_id ? (mobile ? projects.find(project => project.id === t.project_id)?.name || '不可用归属' : t.project_id) : ''
    return (
      <div key={t.id} data-task-id={t.id} className="record-item" style={{ padding: '14px 16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <b style={{ fontSize: 14, flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{t.name}</b>
          <span className={`badge ${st.cls}`}>{st.label}</span>
          {capLabel && <span className="muted" style={{ fontSize: 12 }}>{capLabel}</span>}
        </div>
        <div className="muted" style={{ marginTop: 6, fontSize: 12, display: 'flex', gap: 14, flexWrap: 'wrap' }}>
          <span>{_schedText(t.schedule)}</span>
          <span>{t.last_run_at ? `上次: ${fmt(t.last_run_at)}` : '尚未运行'}</span>
          {t.enabled && t.next_run_at && <span>下次: {fmt(t.next_run_at)}</span>}
          {projectLabel && <span>项目: {projectLabel}</span>}
        </div>
        <div style={{ display: 'flex', gap: 6, marginTop: 10, flexWrap: 'wrap' }}>
          {unassigned ? <span className="muted" style={{ fontSize: 12 }}>需管理员归属后可用</span> : (<>
            <button className="btn sm" style={mobile ? { minHeight: 44 } : undefined} onClick={() => { setBoardTask({id:t.id,identity:projectIdentity}); setBoardRunId(null) }}>打开成果白板</button>
            <button className="btn sm" style={mobile ? { minHeight: 44 } : undefined} onClick={() => runNow(t)} disabled={busy.startsWith('run-')}>运行</button>
            <button className="btn sm" style={mobile ? { minHeight: 44 } : undefined} onClick={() => toggleTask(t)}>{t.enabled ? '暂停' : '开启'}</button>
            <button className="btn sm" style={mobile ? { minHeight: 44 } : undefined} onClick={() => stopTask(t)}>停止</button>
            {isStuck(t) && <button className="btn sm" style={mobile ? { minHeight: 44 } : undefined} onClick={() => releaseStuck(t)}>{t.status === 'stopping' ? '解除卡住' : '解除疑似卡住'}</button>}
            <button className="btn sm" style={mobile ? { minHeight: 44 } : undefined} onClick={() => (editingId === t.id ? closeEditor() : openEdit(t))}>{editingId === t.id ? '收起' : '编辑'}</button>
            <button className="btn sm" style={mobile ? { minHeight: 44 } : undefined} onClick={() => delTask(t)}>删除</button>
          </>)}
        </div>
        {mobile && currentMobileRuns?.status === 'success' && tRuns.length === 0 && <div role="status" className="muted" style={{ fontSize: 12, marginTop: 8 }}>暂无运行记录</div>}
        {editingId === t.id && editor(true)}
        {/* 内嵌运行记录 */}
        {tRuns.length > 0 && (
          <details style={{ marginTop: 10, borderTop: '1px dashed var(--border-soft)', paddingTop: 6 }} open={openRuns === t.id} onToggle={(e) => { const expanded = (e.currentTarget as HTMLDetailsElement).open; setOpenRuns(current => expanded ? t.id : current === t.id ? null : current) }}>
            <summary style={{ fontSize: 12, color: 'var(--ink-3)', cursor: 'pointer', userSelect: 'none' }}>最近运行记录（{tasksRunCount(t.id)}条）</summary>
            <div style={{ marginTop: 6 }}>
              {tRuns.map((r) => { const rs = _runStatus(r); const href = taskConversationHref(r.output?.values?.conversation_url, typeof window === 'undefined' ? '' : window.location.origin); return (
                <div key={r.id} style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', padding: '4px 0', fontSize: 12, borderBottom: '1px solid var(--border-soft)' }}>
                  <span className={`badge ${rs.cls}`} style={{ fontSize: 12 }}>{rs.label}</span>
                  <span className="muted">{fmt(r.created_at)}</span>
                  <span className="muted">耗时：{taskRunDuration(r)}</span>
                  <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--ink-2)' }}>{taskRunSummary(r.output)}</span>
                  <ShareButton options={{title:t.name+" · 运行结果",body:typeof r.output?.answer === "string" ? r.output.answer : JSON.stringify(r.output || {})}} />
                  {href && <a href={href}>打开投递对话</a>}
                </div>
              )})}
              {tasksRunCount(t.id) > RUNS_PAGE && (
                <button className="btn sm" style={{ marginTop: 8, minHeight: mobile ? 44 : undefined }} onClick={() => setAllRunsOpen((prev) => ({ ...prev, [t.id]: !prev[t.id] }))}>
                  {allRunsOpen[t.id] ? `只看最近 ${RUNS_PAGE} 条` : `查看全部 ${tasksRunCount(t.id)} 条`}
                </button>
              )}
            </div>
          </details>
        )}
      </div>
    )
  }

  if (boardTask) {
    const task = boardTask.identity === projectIdentity ? findVisibleTask(tasks, boardTask.id) : null
    const taskRuns = task ? visibleRecords.filter(run => run.task_id === task.id).sort((a,b) => Date.parse(b.created_at) - Date.parse(a.created_at)) : []
    const latest = taskRuns[0]
    const lastSuccess = taskRuns.find(run => !run.output?.error && !['failed','incomplete','over_quota','stopped','running'].includes(run.status || ''))
    const chosen = taskRuns.find(run => run.id === boardRunId) || lastSuccess || latest
    const preserved = latest && lastSuccess && latest.id !== lastSuccess.id && chosen?.id === lastSuccess.id
    return <section className="view" style={{ flexDirection:'column', alignItems:'stretch', overflow:'auto' }}>
      <nav className="task-detail-nav">{onBack && <BackButton label={backLabel} onClick={() => guardDiscard(onBack)} marginBottom={0} />}<button className="btn" onClick={() => guardDiscard(() => { setBoardTask(null); setBoardRunId(null); setEditingId(null) })}>全部任务</button></nav>
      {!task ? <ErrorBanner>任务已不可用，请返回任务列表重新核对。</ErrorBanner> : <>
        <header className="task-detail-header">
          <div><h2 style={{ margin:0 }}>{task.name}</h2></div>
          <div className="task-detail-actions">
            <button className="btn" onClick={() => { void reload().catch(e => setError(`定时任务加载失败：${e}`)) }}>刷新成果</button>
            <button className="btn" onClick={() => editingId===task.id?closeEditor():openEdit(task)}>{editingId===task.id?'返回成果':'配置与试运行'}</button>
          </div>
        </header>
        <div className="task-detail-summary"><span>执行计划：{_schedText(task.schedule)}</span><span>当前状态：{_taskStatus(task).label}</span><span>{task.last_run_at?'最近运行：'+fmt(task.last_run_at):'尚未运行'}</span></div>
        {runsError && <ErrorBanner style={{ marginBottom: 14 }}>运行记录读取失败，{chosen ? '已保留上次读取的成果' : '当前无法确认是否已有成果'}：{runsError}</ErrorBanner>}
        {editingId===task.id?editor(true):<article className="card task-result-detail">
          <div className="task-result-toolbar">
            <span className={`badge ${chosen ? _runStatus(chosen).cls : 'pending'}`}>{chosen?.id === lastSuccess?.id ? '最近成功成果' : chosen ? _runStatus(chosen).label : runsError ? '成果暂不可读' : '暂无成果'}</span>
            {taskRuns.length>0 && <label style={{ marginLeft:'auto', display:'flex', alignItems:'center', gap:8 }}>成果日期 <select aria-label="成果日期" className="cfg-select" style={{ width:'auto' }} value={chosen?.id || ''} onChange={event => setBoardRunId(event.target.value)}>{taskRuns.map(run => <option key={run.id} value={run.id}>{fmt(run.created_at)} · {_runStatus(run).label}</option>)}</select></label>}
          </div>
          <details className="task-result-requirement"><summary>查看任务要求</summary><p>{task.refined_prompt || task.prompt || '未提供'}</p></details>
          {preserved && <p className="task-result-notice" role="status">最近一次运行：{_runStatus(latest).label}。当前保留上次成功成果，可切换日期查看记录。</p>}
          {chosen ? <><p className="muted">{fmt(chosen.created_at)} · {_runStatus(chosen).label} · 耗时：{taskRunDuration(chosen)}</p><TaskBoardOutput output={chosen.output} /></> : runsError ? <p>请刷新成果后再查看运行记录。</p> : <p>暂无运行成果；保存任务后可试运行或等待计划执行。</p>}
          <footer className="task-detail-footer"><span className="muted">{task.enabled?(task.next_run_at?'下次执行：'+fmt(task.next_run_at):'已开启调度，等待下一次计划执行'):'调度已暂停；已有成果仍可阅读'}</span><button className="btn" onClick={() => toggleTask(task)}>{task.enabled ? '暂停调度' : '开启调度'}</button></footer>
        </article>}
        {error&&<ErrorBanner>{error}</ErrorBanner>}
      </>}
    </section>
  }

  return (
    <section className="view task-workbench" style={{ flexDirection: 'column', alignItems: 'stretch', overflow: 'auto' }}>
      {onBack && <div style={{ marginBottom: 10 }}><BackButton label={backLabel} onClick={onBack} marginBottom={0} style={mobile ? { minHeight: 44 } : undefined} /></div>}
      <header className="task-page-heading"><div><h2>定时任务</h2><p className="muted">查看最新成果，需要时再调整执行安排。</p></div><button className="btn primary" onClick={openNew}>+ 新建任务</button></header>
      <div className="task-view-tabs" role="tablist" aria-label="定时任务视图">
        <button type="button" role="tab" aria-selected={listView==='results'} onClick={() => guardDiscard(() => { setListView('results'); setEditingId(null) })}>最近成果</button>
        <button type="button" role="tab" aria-selected={listView==='tasks'} onClick={() => guardDiscard(() => { setListView('tasks'); setEditingId(null) })}>全部任务</button>
      </div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: mobile ? 'stretch' : 'center', flexDirection: mobile ? 'column' : 'row', gap: 10, marginBottom: 14, flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', flexDirection: mobile ? 'column' : 'row', gap: 8, alignItems: mobile ? 'stretch' : 'center', flexWrap: 'wrap', minWidth: 0 }}>
          <input className="cfg-input" style={{ width: mobile ? '100%' : 200, boxSizing: 'border-box', ...(mobile ? { minHeight: 44 } : {}) }} placeholder="搜索任务..." value={searchQ} onChange={(e) => setSearchQ(e.target.value)} />
          {mobile && <label style={{ display: 'grid', gap: 6, fontSize: 12, minWidth: 0 }}>
            <span>按项目筛选</span>
            <select className="cfg-select" aria-label="按项目筛选" value={taskProjectFilter} disabled={projectsLoading} onChange={(e) => setTaskProjectFilter(e.target.value)} style={{ width: '100%', boxSizing: 'border-box', minHeight: 44 }}>
              <option value="all">全部项目</option>
              <option value="unassigned">未归属项目</option>
              {projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select>
          </label>}
        </div>
        <span className="muted" style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 8 }}>{taskLoading ? '正在读取定时任务…' : taskLoadFailed ? <>{mobile ? '' : '定时任务读取失败 '}<button className="btn sm" style={{ minHeight: mobile ? 44 : undefined }} onClick={() => { void reload().catch(e => setError(`定时任务加载失败：${e}`)) }}>重试</button></> : `共 ${mobile ? filteredTasks.length : tasks.length} 个任务 / 启用 ${mobile ? visibleEnabledCount : enabledCount}`}</span>
      </div>
      {mobile && projectsLoading && <div role="status" className="muted" style={{ fontSize: 12, marginBottom: 10 }}>正在读取项目…</div>}
      {mobile && projectsError && <div role="alert" style={{ color: 'var(--danger)', fontSize: 12, marginBottom: 10 }}>{projectsError} <button className="btn sm" style={{ minHeight: 44 }} onClick={() => { void loadProjects() }}>重试</button></div>}
      {mobile && currentMobileRuns?.status === 'loading' && <div role="status" className="muted" style={{ fontSize: 12, marginBottom: 10 }}>正在读取运行记录…</div>}
      {mobile && currentMobileRuns?.status === 'error' && <div role="alert" style={{ color: 'var(--danger)', fontSize: 12, marginBottom: 10 }}>运行记录读取失败：{currentMobileRuns.message} <button className="btn sm" style={{ minHeight: 44 }} onClick={() => { void loadMobileRuns() }}>重试运行记录</button></div>}
      {error && <ErrorBanner className="desc-banner" style={{ marginBottom: 10 }}>{error}</ErrorBanner>}
      {!mobile && runsError && <ErrorBanner>运行记录读取失败，已读取的成果仍保留：{runsError} <button className="btn sm" onClick={() => { void reload().catch(e => setError(String(e))) }}>重试</button></ErrorBanner>}
      {editingId === 'new' && editor(false)}
      {filteredTasks.length === 0 && editingId !== 'new' && !taskLoading && !taskLoadFailed && (
        <div style={{ textAlign: 'center', padding: '40px 16px' }}>
          <div style={{ fontSize: 36, marginBottom: 12, opacity: .4 }}>⚡</div>
          <h3 style={{ fontSize: 16, fontWeight: 600, marginBottom: 6 }}>{emptyMessage}</h3>
          <p className="muted" style={{ maxWidth: 360, margin: '0 auto 16px', lineHeight: 1.8 }}>{mobile ? '没有可查看的定时任务。' : <>点击下方「新建任务」，用一句话说明你想定期做什么、要什么结果，即可创建定时任务。</>}</p>
          {!searchQ && <button className="btn primary" style={mobile ? { minHeight: 44 } : undefined} onClick={openNew}>+ 新建第一个任务</button>}
        </div>
      )}
      {listView==='tasks' ? filteredTasks.map(taskRow) : <div className="task-result-feed">
        {[...filteredTasks].sort((a,b) => Date.parse(b.last_run_at||b.created_at)-Date.parse(a.last_run_at||a.created_at)).map(task => {
          const history=visibleRecords.filter(run=>run.task_id===task.id).sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at))
          const latest=history[0]
          const success=history.find(run=>!run.output?.error&&!['failed','incomplete','over_quota','stopped','running'].includes(run.status||''))
          const result=success||latest
          const readFailed=!!runsError||(mobile&&currentMobileRuns?.status==='error')
          return <article className="task-result-entry" key={task.id}>
            <div className="task-result-meta"><span>{result?fmt(result.created_at):'尚无成果'}</span><span>{_schedText(task.schedule)}</span><span>{_taskStatus(task).label}</span></div>
            <h3>{task.name}</h3>
            {latest&&success&&latest.id!==success.id&&<p className="task-result-notice">最近一次运行：{_runStatus(latest).label}，下方为上次成功成果。</p>}
            {result ? <p className="task-result-excerpt">{taskRunSummary(result.output)}</p> : <p className="muted">{readFailed?'成果暂不可读，请重试。':mobile&&currentMobileRuns?.status==='loading'?'正在读取成果…':'暂无运行成果，配置任务后可试运行或等待计划执行。'}</p>}
            <div className="task-result-links"><button className="task-result-open" disabled={isUnassigned(task)} onClick={()=>guardDiscard(()=>{setBoardTask({id:task.id,identity:projectIdentity});setBoardRunId(result?.id||null);setEditingId(null)})}>查看完整成果</button><span className="muted">{task.enabled&&task.next_run_at?'下次执行：'+fmt(task.next_run_at):task.enabled?'等待计划执行':'已暂停'}</span></div>
          </article>
        })}
      </div>}
    </section>
  )
}

