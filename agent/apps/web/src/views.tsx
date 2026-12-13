import { createCompletionWatch, mergeCompletionMessage, mergeCompletionHistory } from './conversation-completion'
import { takeReadingSelection } from './hosted-conversation-draft'
import {useMobileMessages} from './localization/useMobileMessages'
import {useUiMessages} from '../../../packages/dsh-ui/localization.tsx'
import {useShellMessages} from './localization/useShellMessages'
import {localizationHost} from './localization/browser'
import {useTrajectoryMessages} from './localization/useTrajectoryMessages'
import {useOutputMessages} from './localization/useOutputMessages'
import {useComposerScreenshot} from './composer-screenshot'
import {useComposerPrediction, ComposerPredictionOverlay} from './composer-prediction-ui'
import {shouldAcceptPrediction} from './composer-prediction'
import { CopyablePre } from './copyable-pre'
import { copyText } from './clipboard'
import { ConversationAnswer, ConversationSources } from './conversation-answer'
import { appendAnswerQuote, copyableAnswer, latestDeliveredFiles, reconcileConversationRetries, type AnswerQuote } from './conversation-delivery'
import {useVoiceAvailability, VOICE_DISABLED} from './voice-availability'
import { StatCard } from './stat-card'
import { StateDot } from './state-dot'
import { BRAND_NAME, BrandLogo } from './BrandLogo'
import { editableConfig, ConfigField, normalizeSchema, cfgStr } from './resource-config-field'
import {useExcelUploadChoice, uploadUrl} from './excel-upload-choice'
import {usePluginDisplay} from './plugin-display'
import { HistoryReadError, readConversationHistory, restoreLegacyNewsLinks, restoreNewsBlockBreaks, restoreLegacyAnalysisBody, historyTotalDurationMs, restoreUserAttachments } from './conversation-history'
import { conversationDraftEpoch, conversationDraftOwnerKey, readConversationDraft, readConversationDraftFiles, useConversationDraft, useConversationDraftFiles } from './conversation-draft'
import {DRAFT_RECOVERY_EVENT, preserveRejectedDraft, rejectedDrafts, takeRejectedDraft} from './conversation-draft-recovery'
import { conversationBusyMessage, createConversationControlToken, getConversationTerminalId, isConversationBusyForThisTab, clearOriginalTurnControl, clearOriginalTurnControls, conversationControlEpoch, persistOriginalTurnControl, readOriginalTurnControl, type ConversationTurnLock } from './conversation-terminal'
import { createNativeEventCursor } from './native-stream-events'
import {ConversationInteractions, ConversationRunPlan, readInteractions, reduceInteraction, type InteractionSnapshot} from './conversation-interactions'
import type { BuildUpdateDraftSnapshot } from './build-update'
import { applyVoiceCleanupDraft, insertVoiceText, isVoiceContextCurrent, isVoiceUploadWithinLimit, mobileInputModeTransition, replaceVoiceText, resolveVoiceCleanup, selectVoiceDraftVariant, updateVoiceDraftText, voiceDraftKey, voiceCleanupPreferenceKey, voiceVariantText, type MobileInputMode, type VoiceContext, type VoiceDraftRecord } from './mobile-input-state'
import { shouldSendOnEnter, useScopedUiPreference, writeUiPreference } from './ui-preferences'
import { FileTypeIcon } from './file-icon'
import { HostedPluginRenderer } from './hosted-plugin-renderer'
import { DocumentWorkspace, FileChip, useDocumentOpen } from './document-workspace'
import { professionalCommandLabel, professionalPlanReceiptKey, type ProfessionalDialogueBinding } from './professional-dialogue-ui'
import {CompletionFileAttachment, CompletionFileRegistration, useCompletionFiles} from './professional-completion-file'
import { AssetIcon, ErrorBanner, PageHeading, SegmentedControl, SegmentButton } from '../../../packages/dsh-ui/react'
import { CapabilityCenterHome, type CenterEntry } from './capability-center-home'
import { ConversationCenterHome } from './conversation-settings'
import { hasToolPage, isFrontAsset, preferenceKey, restoreSelection } from './asset-ui-model'
import { BackButton } from './asset-ui'
import { ToolFrontContent } from './tool-front-content'
import {DeclaredResourceSurface} from './declared-resource-surface'
import {HostedPluginSurface} from './hosted-plugin-surface'
import {conversationErrorCode, reportFrontendError} from './frontend-errors'
import {useResourcePicker} from './plugin-resource-picker'
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { ConversationQuickScroll } from './conversation-quick-scroll'
import ReactMarkdown from 'react-markdown'
import { markdownTableComponents } from './markdown-table'
import remarkGfm from 'remark-gfm'
import { useDialog } from './dialog'
import { fdeReplyFeedbackUrl, openFdeReplyDraft } from './remote-application-navigation'
// CapabilityEditor 已移至 admin.tsx，前台不再引用
import { getAccount, getToken, hasPermission } from './auth'
import { isShellOverlayPickBlocked, updateShellOverlayContext } from './shellOverlayContext'
import { CapabilityOutput, CapabilityRunHistory, type CapabilityHistoryItem } from './capability-output'
import { ConversationContextDetails, resolveConversationContext, ConversationFailureNotice, ConversationReceipt, ConversationUsage, hasConfirmedModelRouting, retainedConversationText } from './conversation-evidence'
import { ModelRoutingReceipt, TemporaryModelSelector, temporaryModelFields, useModelRequestScope } from './conversation-runtime-config'
import { ExecutionModeReceipt, useConversationExecutionMode, type ExecutionModeId } from './conversation-execution-modes'
import '@xyflow/react/dist/style.css'
import './chat-avatar.css'

// ---------- 类型（与后端 models.py 对齐） ----------
interface CapStep { id?: string; name?: string; desc?: string; resources?: { target: string; tag: string }[]; rules?: string[]; exception?: string; gate?: string; process_doc?: string; output_format?: string }
interface CapOutputField { name: string; type?: string; desc?: string; optional?: boolean }
interface AbilityRef { steps?: CapStep[]; skill?: string; description?: string }
interface Ref { kind: 'capability' | 'resource'; target: string; role: string }
interface CapabilitySpec { goal: string; inputs: string[]; ability: AbilityRef; outputs: (string | CapOutputField)[]; refs: Ref[] }
interface CapabilityVersion { version_no: number; minor_no?: number; spec: CapabilitySpec; status: string; created_at: string }
interface Capability { id: string; name: string; icon?: string; category?: string; sort_order?: number; active_version_no: number; active_minor_no?: number; archived?: boolean; mount?: string; versions: CapabilityVersion[] }

interface ResourceSpec { name: string; description: string; plugin: string; tag?: string; config: Record<string, unknown> }
interface ResourceVersion { version_no: number; spec: ResourceSpec; status: string; created_at: string }
interface Resource { id: string; name: string; plugin: string; icon?: string; category?: string; active_version_no: number; archived?: boolean; mount?: string; sort_order?: number; versions: ResourceVersion[] }
interface ResourceQueryRecord { id: string; resource_id: string; version_no: number; input: Record<string, unknown>; output: Record<string, unknown>; created_at: string }

const API = '/api/v1'
const activeConversationControlTokens = new Map<string, { token: string; accepted: boolean; runId?: string }>()
let activeConversationControlOwnerKey: string | null = null
let activeConversationControlEpoch = 0
const PLUGIN_LABEL: Record<string, string> = {
  'policy-library': '政策库',
  'rule-library': '规则库',
  'email': '邮件（SMTP）',
  'sms': '短信（阿里云）',
  'ocr': 'OCR 识别',
  'file': '文件读写',
  'database': '数据库对接',
  'smart-query': '数据执行安全（只读SQL）',
}

function splitList(s: string): string[] {
  return s.split(/[,，、\n]/).map((x) => x.trim()).filter(Boolean)
}

async function jfetch(url: string, init?: RequestInit) {
  const headers = new Headers(init?.headers || {})
  const token = getToken()
  if (token && !headers.has('Authorization')) headers.set('Authorization', 'Bearer ' + token)
  const res = await fetch(url, { ...init, headers })
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try { const b = await res.json(); if (b?.detail) msg = String(b.detail) } catch { /* ignore */ }
    throw new Error(msg)
  }
  return res.json()
}

function fmt(t?: string | null) { return t ? new Date(t).toLocaleString() : '—' }

function Markdown({ children, gfm = true }: { children: string; gfm?: boolean }) {
  return <div className="md"><ReactMarkdown components={markdownTableComponents} remarkPlugins={gfm ? [remarkGfm] : []}>{children}</ReactMarkdown></div>
}

function ConversationClarification({ answer, clarification, gfm, disabled, onChoose }: {
  answer?: string; clarification: { question?: string; options?: string[] }; gfm: boolean
  disabled: boolean; onChoose: (text: string) => void
}) {
  const question = clarification.question?.trim() || ''
  const options = (clarification.options || []).filter((value): value is string => typeof value === 'string' && !!value.trim())
  const plain = (text: string) => text.replace(/\*\*([^*]+)\*\*/g, '$1').replace(/\s+/g, ' ').trim()
  const lines = (answer || '').split(/\r?\n/).map(line => line.trim()).filter(Boolean)
  // The same question/options may be repeated in the streamed Markdown. Hide
  // only a complete, exact duplicate, never notes, links, or partial matches.
  const redundant = !!question && lines.length === options.length + 1 && plain(lines[0]) === plain(question)
    && options.every((option, i) => {
      const item = lines[i + 1].match(/^\d+[.、)]\s+(.*)$/)
      return !!item && plain(item[1]) === plain(option)
    })
  const title = question.replace(/\s*[（(]可回答编号[，,]\s*也可自由补充(?:[，,]\s*我按你选的来展开)?[。.]?[）)]$/, '') || '需要补充一点'
  return <>
    {answer && !redundant && <Markdown gfm={gfm}>{answer}</Markdown>}
    <div className="conversation-clarification" role="group" aria-label="补充与确认">
      <div className="conversation-clarification-title">{title}</div>
      {options.length > 0 && <div className="conversation-clarification-options">
        {options.map((option, i) => {
          const parts = /^([^：:\n]{1,24})[：:]\s*(\S[\s\S]*)$/.exec(option.trim())
          return <button key={i} type="button" className="conversation-clarification-option" disabled={disabled}
            onClick={() => onChoose(question ? `针对“${question}”，我选择：${option}` : option)}>
            <span className="conversation-clarification-index" aria-hidden="true">{i + 1}</span>
            <span className="conversation-clarification-text">
              <strong>{parts?.[1] || option}</strong>
              {parts && <span>{parts[2]}</span>}
            </span>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M9 18l6-6-6-6" /></svg>
          </button>
        })}
      </div>}
      <p className="conversation-clarification-hint">{options.length ? '点选填入输入框，也可直接回复。' : '直接在输入框补充即可。'}</p>
    </div>
  </>
}

function splitReasoning(md: string): { reasoning: string; conclusion: string } {
  const m = md.match(/##\s*思考过程[\s\S]*?(?=\n##\s|\s*$)/)
  if (!m) return { reasoning: '', conclusion: md }
  return { reasoning: m[0].trim(), conclusion: md.replace(m[0], '').trim() }
}

interface Trajectory { elapsed: number; steps: string[] }

// DSH 思考图标（IconThinkOutline14：对话气泡 + 中心点，精确 copy）
const THINK_DOT = 'M7.06431 5.93342C7.68763 5.93342 8.19307 6.43904 8.19322 7.06233C8.19322 7.68573 7.68772 8.19123 7.06431 8.19123C6.44099 8.19113 5.9354 7.68567 5.9354 7.06233C5.93555 6.43911 6.44108 5.93353 7.06431 5.93342Z'
const THINK_RING = 'M8.6815 0.963693C10.1169 0.447019 11.6266 0.374829 12.5633 1.31135C13.5 2.24805 13.4277 3.75776 12.911 5.19319C12.7126 5.74431 12.4386 6.31796 12.0965 6.89729C12.4969 7.54638 12.8141 8.19018 13.036 8.80647C13.5527 10.2419 13.6251 11.7516 12.6883 12.6883C11.7516 13.625 10.242 13.5527 8.8065 13.036C8.19022 12.8141 7.54641 12.4969 6.89732 12.0965C6.31797 12.4386 5.74435 12.7125 5.19322 12.911C3.75777 13.4276 2.2481 13.5 1.31138 12.5633C0.374859 11.6266 0.447049 10.1168 0.963724 8.68147C1.17185 8.10338 1.46321 7.50063 1.82896 6.8924C1.52182 6.35711 1.27235 5.82825 1.08872 5.31819C0.572068 3.88278 0.499714 2.37306 1.43638 1.43635C2.37308 0.499655 3.8828 0.572044 5.31822 1.08869C5.82828 1.27232 6.35715 1.5218 6.89243 1.82893C7.50066 1.46318 8.10341 1.17181 8.6815 0.963693ZM11.3573 8.01154C10.9083 8.62253 10.3901 9.22873 9.80943 9.8094C9.22877 10.3901 8.62255 10.9083 8.01158 11.3572C8.4257 11.5841 8.8287 11.7688 9.21275 11.9071C10.5456 12.3868 11.4246 12.2547 11.8397 11.8397C12.2548 11.4246 12.3869 10.5456 11.9071 9.21272C11.7688 8.82866 11.5841 8.42568 11.3573 8.01154ZM2.56529 8.02912C2.37344 8.39322 2.21495 8.74796 2.09263 9.08772C1.61291 10.4204 1.74512 11.2995 2.16001 11.7147C2.57505 12.1297 3.45415 12.2618 4.78697 11.7821C5.11057 11.6656 5.44786 11.5164 5.7938 11.3367C5.249 10.9223 4.70922 10.4533 4.19029 9.9344C3.57578 9.31987 3.03169 8.67633 2.56529 8.02912ZM6.90708 3.2469C6.24065 3.70479 5.5646 4.26321 4.91392 4.91389C4.26325 5.56456 3.70482 6.24063 3.24693 6.90705C3.72674 7.63325 4.32777 8.37459 5.03892 9.08576C5.64943 9.69627 6.28183 10.2265 6.90806 10.6678C7.59368 10.2025 8.2908 9.63076 8.96079 8.96076C9.6308 8.29075 10.2025 7.59366 10.6678 6.90803C10.2265 6.2818 9.69631 5.6494 9.08579 5.03889C8.37462 4.32773 7.63328 3.72672 6.90708 3.2469ZM11.7147 2.15998C11.2996 1.74509 10.4204 1.61288 9.08775 2.0926C8.74835 2.21479 8.39382 2.37271 8.03013 2.56428C8.67728 3.03065 9.31995 3.5758 9.93443 4.19026C10.4534 4.7092 10.9223 5.24896 11.3368 5.79377C11.5164 5.44785 11.6656 5.11052 11.7821 4.78694C12.2618 3.45416 12.1297 2.57502 11.7147 2.15998ZM4.91197 2.2176C3.57922 1.73788 2.70004 1.86995 2.28501 2.28498C1.87001 2.70003 1.73791 3.5792 2.21763 4.91194C2.31709 5.18822 2.44112 5.47427 2.58677 5.7674C3.01931 5.1887 3.51474 4.6158 4.06529 4.06526C4.61584 3.5147 5.18872 3.01928 5.76743 2.58674C5.47431 2.4411 5.18824 2.31706 4.91197 2.2176Z'

function firstLine(text: string) {
  const newline = text.indexOf('\n')
  return newline === -1 ? text : text.slice(0, newline)
}
function latestLine(text: string) {
  const visible = text.trimEnd()
  const newline = visible.lastIndexOf('\n')
  return newline === -1 ? visible : visible.slice(newline + 1)
}

// 会话累计运行时长格式化：ms → 「X 秒 / X 分 Y 秒」
function fmtDur(ms: number): string {
  const s = Math.round(ms / 1000)
  if (s < 60) return `${s} 秒`
  const m = Math.floor(s / 60)
  const rs = s % 60
  return rs ? `${m} 分 ${rs} 秒` : `${m} 分钟`
}

// DSH ReasoningRow：思考折叠行（流式显示末行 + 追尾滚动，定稿显示首行，running 时扫光）
// cfg 来自对话插件「思考展示」的后台配置（show / default_expanded）
function ReasoningRow({ text, running, cfg }: { text: string; running: boolean; cfg?: { show?: boolean; default_expanded?: boolean } }) {
  const show = cfg?.show !== false
  const [expanded, setExpanded] = useState(cfg?.default_expanded ?? false)
  const summaryRef = useRef<HTMLSpanElement>(null)
  const summary = running ? latestLine(text) : firstLine(text)
  useEffect(() => {
    const el = summaryRef.current
    if (el) el.scrollLeft = running ? el.scrollWidth - el.clientWidth : 0
  }, [running, summary])
  if (!show || !text) return null
  return (
    <div className="rr-root" data-state={running ? 'running' : 'ok'}>
      <div className="rr-row" onClick={() => setExpanded((v) => !v)}>
        <span className="rr-chevron">{expanded ? '▾' : '▸'}</span>
        <svg className="rr-leading" width="14" height="14" viewBox="0 0 14 14" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <path d={THINK_DOT} fill="currentColor" />
          <path d={THINK_RING} fillRule="evenodd" clipRule="evenodd" fill="currentColor" />
        </svg>
        <span className="rr-title">思考</span>
        {!expanded && (
          <>
            <span className="rr-separator" aria-hidden="true" />
            <span ref={summaryRef} className="rr-summary" data-follow-end={running || undefined}>{summary}</span>
          </>
        )}
      </div>
      {expanded && <div className="rr-body">{text}</div>}
    </div>
  )
}

function Err({ msg }: { msg: string }) { return msg ? <ErrorBanner className="desc-banner" style={{ margin: '8px 0' }}>{msg}</ErrorBanner> : null }

// ---------- 上下文用量圆环（复刻 DSH ContextMeter） ----------
function fmtTok(v: number): string {
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`
  return String(Math.round(v))
}

function ContextMeter({ usedTokens, contextWindow, systemTokens, toolsTokens, messageTokens }: {
  usedTokens: number
  contextWindow: number
  systemTokens?: number
  toolsTokens?: number
  messageTokens?: number
}) {
  const text = useShellMessages()
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLSpanElement | null>(null)
  const RADIUS = 5.5
  const CIRCUMFERENCE = 2 * Math.PI * RADIUS
  const percent = Math.min(100, Math.round((usedTokens / contextWindow) * 100))
  const reading = localizationHost.client.formatNumber(percent/100,{style:'percent'})
  const summary = text('chat.contextUsed',{value:reading})

  const sys = systemTokens || 0
  const tools = toolsTokens || 0
  const msgs = messageTokens || 0
  const total = sys + tools + msgs
  const segments = total === 0
    ? [{ key: 'total', cls: '', width: percent }]
    : [
        { key: 'sys', cls: 'sz-ctx-sys', width: percent * sys / total },
        { key: 'tools', cls: 'sz-ctx-tools', width: percent * tools / total },
        { key: 'msgs', cls: 'sz-ctx-msgs', width: percent * msgs / total },
      ].filter((s) => s.width > 0)

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => { if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false) }
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey) }
  }, [open])

  return (
    <span ref={rootRef} className="sz-ctx" title={open ? undefined : summary}>
      <button type="button" className="sz-ctx-trigger" aria-label={summary} aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}>
        <svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true">
          <circle className="sz-ctx-track" cx="7" cy="7" r={RADIUS} />
          <circle className="sz-ctx-fill" cx="7" cy="7" r={RADIUS} strokeDasharray={`${CIRCUMFERENCE * percent / 100} ${CIRCUMFERENCE}`} transform="rotate(-90 7 7)" />
        </svg>
        <span className="sz-ctx-label" aria-hidden="true">{text('chat.contextLabel')}</span>
      </button>
      {open && (
        <div className="sz-ctx-panel" role="dialog" aria-label={text('chat.contextTitle')}>
          <div className="sz-ctx-header">
            <span className="sz-ctx-headline">{text('chat.contextTitle')}</span>
            <span className="sz-ctx-percent">{reading}</span>
            <span className="sz-ctx-figures">~{fmtTok(usedTokens)} / {fmtTok(contextWindow)}</span>
          </div>
          <div className="sz-ctx-bar">
            {segments.map((s) => <div key={s.key} className={`sz-ctx-seg${s.cls ? ` ${s.cls}` : ''}`} style={{ width: `${s.width}%` }} />)}
          </div>
          <dl className="sz-ctx-rows">
            <div className="sz-ctx-row"><dt><span className="sz-ctx-swatch sz-ctx-sys" aria-hidden="true" />{text('chat.systemPrompt')}</dt><dd>~{fmtTok(sys)}</dd></div>
            <div className="sz-ctx-row"><dt><span className="sz-ctx-swatch sz-ctx-tools" aria-hidden="true" />{text('chat.contextTools')}</dt><dd>~{fmtTok(tools)}</dd></div>
            <div className="sz-ctx-row"><dt><span className="sz-ctx-swatch sz-ctx-msgs" aria-hidden="true" />{text('chat.contextMessages')}</dt><dd>~{fmtTok(msgs)}</dd></div>
          </dl>
        </div>
      )}
    </span>
  )
}

// ---------- 岗位与能力 ----------


export function CapabilityView() {
  const [caps, setCaps] = useState<Capability[]>([])
  const [tools, setTools] = useState<any[]>([])
  const [resources, setResources] = useState<Resource[]>([])
  const [selected, setSelected] = useState<Capability | null>(null)
  const [error, setError] = useState('')
  const [creating, setCreating] = useState(false)
  const [loading, setLoading] = useState(true)
  const [plugins, setPlugins] = useState<any[]>([])
  const [openResource, setOpenResource] = useState<Resource | null>(null)
  const [openTool, setOpenTool] = useState<string | null>(null)
  // 通知机制：后台版本升级后，能力上挂「红圈1」，点进去即已读
  const [owner] = useState(() => ({ account: getAccount(), token: getToken() }))
  const account = owner.account
  const checkOwner = () => {
    const current = getAccount()
    if ((current?.tenant_id || '') === (account?.tenant_id || '') &&
        (current?.id || '') === (account?.id || '') && getToken() === owner.token) return true
    setError('登录账号已变化，请重新进入能力中心。')
    return false
  }
  const SEEN_KEY = preferenceKey(account?.tenant_id || '', account?.id || '', 'seen-versions')
  const [seen, setSeen] = useState<Record<string, string>>(() => { try { return JSON.parse(localStorage.getItem(SEEN_KEY) || '{}') } catch { return {} } })
  const verKey = (c: Capability) => (c.active_version_no > 0 ? `${c.active_version_no}.${c.active_minor_no || 0}` : '')
  const isUpgraded = (c: Capability) => verKey(c) !== '' && seen[c.id] !== verKey(c)
  const markSeen = (c: Capability) => {
    if (!checkOwner()) return
    const k = verKey(c)
    if (!k || seen[c.id] === k) return
    setSeen((prev) => { const n = { ...prev, [c.id]: k }; try { localStorage.setItem(SEEN_KEY, JSON.stringify(n)) } catch { /* ignore */ } return n })
  }

  const [goal, setGoal] = useState('异地报销预处理与审核建议')
  const [inputs, setInputs] = useState('票据照片, 身份信息')
  const [skill, setSkill] = useState('reimburse-review')
  const [desc, setDesc] = useState('识别材料→查政策→判断规则→给审核建议')
  const [outputs, setOutputs] = useState('审核建议, 政策依据')
  const [refResource, setRefResource] = useState('')
  const [refRole, setRefRole] = useState('查询属地报销政策')

  // 详情页快捷操作：加到工作台 / 挂会话 / 删除（能力中心详情容器标题右侧）
  const [workbench, setWorkbench] = useState<Set<string>>(new Set())
  const [workbenchReady, setWorkbenchReady] = useState(false)
  const [workbenchPages, setWorkbenchPages] = useState<Set<string>>(new Set())
  const entryHasPage = (entry: CenterEntry) => hasToolPage(entry.frontKey, workbenchPages.has(entry.sourceId))
  const quickRequest = useRef(0)
  const [quickBusy, setQuickBusy] = useState<string | null>(null)
  const [quickNotice, setQuickNotice] = useState('')
  const [chatMounts, setChatMounts] = useState<Set<string>>(new Set())
  const [chatMountsReady, setChatMountsReady] = useState(false)
  const [chatAvailable, setChatAvailable] = useState<any[]>([])
  const [chatAvailableReady, setChatAvailableReady] = useState(false)

  const pickedKey = preferenceKey(account?.tenant_id || '', account?.id || '', 'picked-v1')
  const [picked, setPicked] = useState<Set<string> | null>(() => { try { const raw = localStorage.getItem(pickedKey); return raw === null ? null : new Set(JSON.parse(raw)) } catch { return null } })
  const togglePicked = (entry: CenterEntry) => {
    if (!checkOwner()) return
    try {
      const next = new Set(restoreSelection(localStorage.getItem(pickedKey), entries.map(x => x.id)))
      const removing = next.has(entry.id)
      if (removing) next.delete(entry.id); else next.add(entry.id)
      localStorage.setItem(pickedKey, JSON.stringify([...next])); setPicked(next)
      window.dispatchEvent(new Event('dsh:asset-selection-changed'))
      setQuickNotice(`${entry.name}已${removing ? '从我的能力移除' : '添加到我的能力'}`)
    } catch { setQuickNotice('浏览器未能保存选择，请重试。') }
  }
  const loadQuick = async () => {
    if (!checkOwner()) return
    const token = owner.token
    const request = ++quickRequest.current
    const current = () => checkOwner() && request === quickRequest.current
    setWorkbenchReady(false); setChatMountsReady(false); setWorkbenchPages(new Set())
    await Promise.allSettled([
      fetch('/api/v1/workbench?catalog=true', { headers: { Authorization: `Bearer ${token}` } }).then(r => r.ok ? r.json() : Promise.reject(new Error('工具目录读取失败'))).then((rows: any[]) => { if (!current()) return; if (!Array.isArray(rows)) throw new Error('工具目录响应异常'); setWorkbenchPages(new Set(rows.filter(row => row.front_available === true).map(row => row.id))) }).catch(() => { if (current()) { setWorkbenchPages(new Set()); setQuickNotice('工具目录加载失败，请重试。') } }),
      fetch('/api/v1/workbench', { headers: { Authorization: `Bearer ${token}` } }).then(r => r.ok ? r.json() : Promise.reject()).then((d: { id: string }[]) => { if (!current()) return; if (!Array.isArray(d)) throw new Error('工作台设置响应异常'); setWorkbench(new Set(d.map(x => x.id))); setWorkbenchReady(true) }).catch(() => { if (current()) { setWorkbenchReady(false); setQuickNotice('工作台设置加载失败，请重试。') } }),
      fetch('/api/v1/me/asset-mounts', { headers: { Authorization: `Bearer ${token}` } }).then(r => r.ok ? r.json() : Promise.reject(new Error('会话设置加载失败'))).then(d => {
        if (!current()) return
        if (!Array.isArray(d?.mounted)) throw new Error('会话设置响应异常')
        setChatMounts(new Set(d.mounted.map((m: any) => `${m.asset_type}:${m.asset_id}`))); setChatMountsReady(true)
      }).catch(e => { if (current()) { setChatMountsReady(false); setQuickNotice(String(e)) } }),

    ])
  }
  const toggleWorkbench = async (entry: CenterEntry) => {
    if (!checkOwner()) return
    if (!workbenchReady || entry.kind !== 'tool' || !entryHasPage(entry) || quickBusy) return
    const added = workbench.has(entry.sourceId)
    setQuickBusy(entry.id); setQuickNotice('')
    try {
      const token = owner.token
      const res = await fetch(`/api/v1/workbench${added ? `/${encodeURIComponent(entry.sourceId)}` : ''}`, { method: added ? 'DELETE' : 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }, ...(added ? {} : { body: JSON.stringify({ tool_id: entry.sourceId }) }) })
      if (!checkOwner()) return
      if (!res.ok) throw new Error(`保存失败 ${res.status}`)
      setWorkbench(prev => { const n = new Set(prev); if (added) n.delete(entry.sourceId); else n.add(entry.sourceId); return n })
      setQuickNotice(`${entry.name}已${added ? '移出' : '加入'}工作台`)
      window.dispatchEvent(new CustomEvent('dsh:workbench-changed', { detail: { source: 'usage' } }))
    } catch (e) { if (checkOwner()) setQuickNotice(String(e)) } finally { setQuickBusy(null) }
  }
  const toggleChat = async (entry: CenterEntry) => {
    if (!checkOwner()) return
    if (quickBusy || !chatMountsReady || !chatAvailableReady) return
    const added = chatMounts.has(entry.id)
    setQuickBusy(entry.id); setQuickNotice('')
    try {
      const res = await fetch('/api/v1/me/asset-mounts', { method: added ? 'DELETE' : 'POST', headers: { Authorization: `Bearer ${owner.token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ asset_type: entry.kind, asset_id: entry.sourceId }) })
      if (!checkOwner()) return
      if (!res.ok) { const d = await res.json().catch(() => null); throw new Error(d?.detail || '会话设置保存失败') }
      const readback = await fetch('/api/v1/me/asset-mounts', { headers: { Authorization: `Bearer ${owner.token}` } })
      if (!checkOwner()) return
      if (!readback.ok) { setChatMountsReady(false); throw new Error('会话设置保存状态未确认，请重读会话设置。') }
      const data = await readback.json().catch(() => null)
      if (!checkOwner()) return
      if (!Array.isArray(data?.mounted)) { setChatMountsReady(false); throw new Error('会话设置读回异常，请重读会话设置。') }
      const next = new Set<string>(data.mounted.map((m: { asset_type: string; asset_id: string }) => `${m.asset_type}:${m.asset_id}`))
      setChatMounts(next)
      if (next.has(entry.id) === added) throw new Error('会话设置未生效，请重试。')
      setQuickNotice(`${entry.name}已${added ? '从会话移除' : '挂载到会话'}`)
      window.dispatchEvent(new CustomEvent('conversation-shortcuts-changed', { detail: { source: 'usage' } }))
    } catch (e) { if (checkOwner()) setQuickNotice(String(e)) } finally { setQuickBusy(null) }
  }
  const removeFromCenter = (entry: CenterEntry) => {
    if (!checkOwner()) return
    try {
      const list = restoreSelection(localStorage.getItem(pickedKey), entries.map(x => x.id))
      const next = list.filter(id => id !== entry.id)
      localStorage.setItem(pickedKey, JSON.stringify(next)); setPicked(new Set(next))
      window.dispatchEvent(new Event('dsh:asset-selection-changed'))
    } catch {}
    setQuickNotice(`${entry.name}已从我的能力移除`)
  }
  const quickActions = (entry: CenterEntry) => (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexShrink: 0, flexWrap: 'wrap' }}>
      <button className="btn sm danger" onClick={() => removeFromCenter(entry)}>删除</button>
    </div>
  )

  const reload = async () => {
    if (!checkOwner()) return
    const data: Capability[] = await jfetch(`${API}/capabilities`, { headers: { Authorization: `Bearer ${owner.token}` } })
    if (!checkOwner()) return
    setCaps(data)
    setSelected((cur) => (cur ? (data.find((c) => c.id === cur.id) ?? null) : null))
  }
  const loadHome = async () => {
    if (!checkOwner()) return
    setLoading(true); setError(''); setChatAvailableReady(false); setChatAvailable([])
    const results = await Promise.allSettled([
      reload(),
      jfetch(`${API}/resources?scope=public`, { headers: { Authorization: `Bearer ${owner.token}` } }).then(d => { if (checkOwner()) setResources(d) }),
      jfetch(`${API}/tools`, { headers: { Authorization: `Bearer ${owner.token}` } }).then((d: any[]) => { if (checkOwner()) setTools(Array.isArray(d) ? d : []) }),
      jfetch(`${API}/plugins/discover`, { headers: { Authorization: `Bearer ${owner.token}` } }).then(d => { if (checkOwner()) setPlugins(d) }),
      jfetch(`${API}/me/chat-assets`, { headers: { Authorization: `Bearer ${owner.token}` } }).then((d: any) => { if (!checkOwner()) return; if (!Array.isArray(d?.available)) throw new Error('会话能力响应异常'); setChatAvailable(d.available); setChatAvailableReady(true) }).catch(e => { if (checkOwner()) setChatAvailableReady(false); throw e }),
    ])
    if (!checkOwner()) return
    const failures = results.flatMap((r, index) => r.status === 'rejected' ? [[ '能力', '资源', '工具', '插件说明', '可用能力'][index]] : [])
    if (failures.length) setError(`${failures.join('、')}加载失败，已保留成功加载的内容。请重试。`)
    setLoading(false)
  }
  useEffect(() => { loadHome(); void loadQuick() }, [])
  useEffect(() => {
    const refreshQuick = () => { void loadQuick() }
    const refreshPicked = () => { if (checkOwner()) { try { const raw = localStorage.getItem(pickedKey); setPicked(raw === null ? null : new Set(JSON.parse(raw))) } catch { setError('浏览器未能读取选择，请重试。') } } }
    const storage = (event: StorageEvent) => { if (event.key === pickedKey) refreshPicked() }
    window.addEventListener('conversation-shortcuts-changed', refreshQuick)
    window.addEventListener('dsh:workbench-changed', refreshQuick)
    window.addEventListener('dsh:asset-selection-changed', refreshPicked)
    window.addEventListener('storage', storage)
    return () => { window.removeEventListener('conversation-shortcuts-changed', refreshQuick); window.removeEventListener('dsh:workbench-changed', refreshQuick); window.removeEventListener('dsh:asset-selection-changed', refreshPicked); window.removeEventListener('storage', storage); ++quickRequest.current }
  }, [])
  // 决定账 #41/#52：能力中心「我的能力」= 组织分配的业务插件（能力+工具+资源），治理角色全通过
  // 能力/资源以服务端实时授权及治理状态为准；工具已由后端 /tools 按组织过滤。
  const availableKeys = new Set((chatAvailableReady ? chatAvailable : []).map(r => `${r.asset_type}:${r.asset_id}`))
  const visibleCaps: Capability[] = caps.filter(c => isFrontAsset(c) && availableKeys.has(`capability:${c.id}`))
  const visibleResources = resources.filter(r => isFrontAsset(r) && availableKeys.has(`resource:${r.id}`))


  const create = async () => {
    if (!checkOwner()) return
    setError('')
    const refs: Ref[] = refResource ? [{ kind: 'resource', target: refResource, role: refRole }] : []
    const steps: CapStep[] = skill ? [{ name: skill, desc }] : []
    const outs = splitList(outputs).map((name) => ({ name, type: 'text', optional: false }))
    const spec: CapabilitySpec = { goal, inputs: splitList(inputs), ability: { steps }, outputs: outs, refs }
    try { const cap = await jfetch(`${API}/capabilities`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${owner.token}` }, body: JSON.stringify({ spec }) }); if (!checkOwner()) return; setCreating(false); await reload(); if (checkOwner()) setSelected(cap) } catch (e) { if (checkOwner()) setError(String(e)) }
  }
  const entries: CenterEntry[] = [
    ...visibleCaps.filter(c => !c.archived).map(c => ({ id: `capability:${c.id}`, sourceId: c.id, kind: 'capability' as const, name: c.name, category: c.category, description: c.versions.find(v => v.status === 'formal' && v.version_no === c.active_version_no)?.spec.ability.steps?.[0]?.desc || '', version: c.active_version_no ? `v${c.active_version_no}.${c.active_minor_no || 0}` : undefined, upgraded: isUpgraded(c), pending: c.versions.some(v => v.status === 'pending'), mount: c.mount || 'none', icon: c.icon || 'box' })),
    ...tools.filter(t => !t.archived).map(t => ({ id: `tool:${t.id}`, sourceId: t.id, kind: 'tool' as const, name: t.name, description: t.description || '', category: t.category, icon: t.icon || 'file', frontKey: t.front_key })),
    ...visibleResources.map(r => ({ id: `resource:${r.id}`, sourceId: r.id, kind: 'resource' as const, name: r.name, mount: r.mount || 'none', description: r.versions.find(v => v.status === 'formal' && v.version_no === r.active_version_no)?.spec.description || '', category: r.category, icon: r.icon || 'database' })),
    ...chatAvailable.filter(r => r.asset_type === 'resource' && !resources.some(x => x.id === r.asset_id)).map(r => ({ id: `resource:${r.asset_id}`, sourceId: r.asset_id, kind: 'resource' as const, name: r.name, mount: r.mount, description: '', category: r.category || '通用资源', icon: 'search' })),
  ].filter(isFrontAsset)
  const effectivePicked = picked ?? new Set(restoreSelection(localStorage.getItem(pickedKey), entries.map(x => x.id)))
  const [detailEntry, setDetailEntry] = useState<CenterEntry | null>(null)
  const [usageEntry, setUsageEntry] = useState<CenterEntry | null>(null)
  const openEntry = (entry: CenterEntry) => { setUsageEntry(entry); setQuickNotice('') }
  const openContent = (entry: CenterEntry) => {
    setUsageEntry(null); setDetailEntry(entry)
    if (entry.kind === 'capability') { const cap = visibleCaps.find(c => c.id === entry.sourceId); if (cap) { setSelected(cap); markSeen(cap) } }
    if (entry.kind === 'resource') setOpenResource(resources.find(r => r.id === entry.sourceId) || null)
    if (entry.kind === 'tool') setOpenTool(entry.frontKey || '')
  }
  const inContent = !!usageEntry || !!selected || !!openResource || openTool !== null || creating
  return <section className="asset-page">
    {error && <div className="asset-notice asset-error" role="alert">{error} <button className="btn sm" onClick={loadHome}>重试</button></div>}
    <div hidden={inContent}><ConversationCenterHome assets={entries} home={() => <CapabilityCenterHome entries={entries} loading={loading} onOpen={openEntry} onDefine={() => setCreating(true)} onRetry={loadHome}/>}/></div>
    {creating && <BackButton label="返回添加能力" onClick={() => setCreating(false)} />}
        {creating && (
          <div className="card" style={{ marginBottom: 14 }}>
            <h3 style={{ marginBottom: 10 }}>定义能力（目标 / 输入 / 能力 / 输出）</h3>
            <div className="cfg-grid">
              <div><div className="cfg-label">目标</div><input className="cfg-input" value={goal} onChange={(e) => setGoal(e.target.value)} /></div>
              <div><div className="cfg-label">核心 skill</div><input className="cfg-input" value={skill} onChange={(e) => setSkill(e.target.value)} /></div>
              <div><div className="cfg-label">输入（逗号分隔）</div><input className="cfg-input" value={inputs} onChange={(e) => setInputs(e.target.value)} /></div>
              <div><div className="cfg-label">输出（逗号分隔）</div><input className="cfg-input" value={outputs} onChange={(e) => setOutputs(e.target.value)} /></div>
            </div>
            <div className="cfg-label">能力描述</div>
            <input className="cfg-input" value={desc} onChange={(e) => setDesc(e.target.value)} />
            <div className="cfg-label">引用资源（可选）</div>
            <select className="cfg-select" value={refResource} onChange={(e) => setRefResource(e.target.value)}>
              <option value="">— 不引用资源 —</option>
              {resources.map((r) => <option key={r.id} value={r.id}>{r.name}（{PLUGIN_LABEL[r.plugin] || r.plugin}）</option>)}
            </select>
            <div className="cfg-label">资源角色</div>
            <input className="cfg-input" value={refRole} onChange={(e) => setRefRole(e.target.value)} />
            <div style={{ marginTop: 12 }}><button className="btn primary" onClick={create} disabled={!goal}>保存为待发布</button></div>
          </div>
        )}

    {usageEntry && <div className="asset-page-inner">
      <BackButton label="返回能力中心" onClick={() => setUsageEntry(null)} />
      <header className="asset-detail-head">
        <AssetIcon name={usageEntry.icon}/>
        <div style={{ flex: 1, minWidth: 0 }}>
          <h2 style={{ margin: 0 }}>{usageEntry.name}</h2>
          <p style={{ margin: '8px 0 0', lineHeight: 1.8, whiteSpace: 'pre-line' }}>{usageEntry.description || '暂无描述'}</p>
        </div>
      </header>
      {quickNotice && <div className="asset-notice" role="status" style={{ marginBottom: 10 }}>{quickNotice}</div>}
      <div className="card" style={{ marginTop: 16 }}>
        <h3>我的使用设置</h3>
        <div style={{ padding: '14px 0', borderBottom: '1px solid var(--border-soft)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 20, flexWrap: 'wrap' }}>
          <div><b>我的能力</b><div className="muted" style={{ fontSize: 12, marginTop: 2 }}>显示在当前账号的常用能力列表中。</div></div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <button className="btn sm" onClick={() => togglePicked(usageEntry)}>{effectivePicked.has(usageEntry.id) ? '从我的能力移除' : '添加到我的能力'}</button>
          </div>
        </div>
        {usageEntry.kind === 'tool' && entryHasPage(usageEntry) ? <div style={{ padding: '14px 0', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 20, flexWrap: 'wrap' }}>
          <div><b>工作台入口</b><div className="muted" style={{ fontSize: 12, marginTop: 2 }}>提供独立页面，可直接打开办理。</div></div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <button className="btn sm" disabled={quickBusy !== null || !workbenchReady} onClick={() => toggleWorkbench(usageEntry)}>{quickBusy === usageEntry.id ? '保存中…' : workbench.has(usageEntry.sourceId) ? '从工作台移除' : '加入工作台'}</button>
          </div>
          {!workbenchReady && <button className="btn sm" onClick={() => void loadQuick()}>重试工作台设置</button>}
        </div> : <div className="notice" style={{ padding: '12px 0' }}><span>这个能力没有独立工作台入口，沿用当前界面与会话调用。</span></div>}
        {['capability', 'resource'].includes(usageEntry.kind) && <div style={{ padding: '14px 0', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 20, flexWrap: 'wrap' }}>
          <div><b>挂载到会话</b><div className="muted">选择后，AI可在会话中调用此能力；后台授权和启用状态仍须有效。</div></div>
          <label className="cfg-toggle"><input type="checkbox" aria-label="挂载到会话" checked={chatMounts.has(usageEntry.id)} disabled={quickBusy !== null || !chatMountsReady || !chatAvailableReady || (!chatMounts.has(usageEntry.id) && !['chat','both'].includes(usageEntry.mount || 'none'))} onChange={() => toggleChat(usageEntry)} />{quickBusy === usageEntry.id ? '保存中…' : '挂会话'}</label>
          {!chatMountsReady && <button className="btn sm" onClick={() => void loadQuick()}>重试会话设置</button>}
        </div>}
        <div style={{ marginTop: 20, textAlign: 'right' }}><button className="btn primary" onClick={() => openContent(usageEntry)}>打开内容</button></div>
      </div>
      <p className="muted" style={{ marginTop: 12, fontSize: 12 }}>个人选择不会修改插件分类、生命周期或平台权限。</p>
    </div>}
    {selected && <CapabilityDetail capId={selected.id} onBack={() => { setSelected(null); setDetailEntry(null) }} onChanged={reload} actions={detailEntry && detailEntry.kind === 'capability' ? quickActions(detailEntry) : undefined}/>}
    {openTool !== null && <div style={{ width: '100%' }}>
      {quickNotice && <div className="asset-notice" role="status" style={{ marginBottom: 10 }}>{quickNotice}</div>}
      <ToolFrontContent backLabel="返回能力中心" frontKey={openTool} onBack={() => { setOpenTool(null); setDetailEntry(null) }} onNewChat={() => window.dispatchEvent(new CustomEvent('dsh:open-chat'))}/>
    </div>}
    {openResource && <div className="asset-page-inner">
      <BackButton label="返回能力中心" onClick={() => { setOpenResource(null); setDetailEntry(null) }} />
      <PageHeading className="asset-heading" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <h2 style={{ margin: 0 }}>{openResource.name}</h2>
        {detailEntry && detailEntry.kind === 'resource' && quickActions(detailEntry)}
      </PageHeading>
      {quickNotice && <div className="asset-notice" role="status" style={{ marginBottom: 10 }}>{quickNotice}</div>}
      <ResourceFrontPanel resource={openResource} pluginMeta={plugins.find(p => p.plugin_type === openResource.plugin)} onSaved={async () => { const updated = await jfetch(`${API}/resources/${openResource.id}`); setOpenResource(updated) }}/>
    </div>}
  </section>
}

// ---------- CapSpecView 仅后台校准使用，前台 CapabilityDetail 已不再引用 ----------
export function CapSpecView({ spec }: { spec: any }) {
  const ui = useOutputMessages()
  const steps: any[] = spec?.ability?.steps || []
  const outs: any[] = spec?.outputs || []
  return (
    <div className="card" style={{ marginBottom: 14 }}>
      <div className="section-title" style={{ marginTop: 0 }}>{ui.t('spec.title')}</div>
      <KV label={ui.t('spec.goal')} value={<bdi>{spec?.goal || '—'}</bdi>} />
      <KV label={ui.t('spec.inputs')} value={<bdi>{(spec?.inputs || []).join('、') || '—'}</bdi>} />
      <div className="cfg-label" style={{ marginTop: 14 }}>{ui.t('spec.steps')}</div>
      {steps.length === 0 ? <div className="muted" style={{ fontSize: 12.5, marginTop: 4 }}>{ui.t('spec.noSteps')}</div> : steps.map((s: any, i: number) => (
        <div key={i} style={{ border: '1px solid var(--border-soft)', borderRadius: 8, padding: '10px 12px', marginTop: 8 }}>
          <div style={{ fontWeight: 600, fontSize: 13.5 }}><bdi>{ui.number(i + 1)}.</bdi> <bdi>{s.name}</bdi></div>
          {s.desc && <div dir="auto" style={{ fontSize: 13, marginTop: 5, color: 'var(--ink-2)', lineHeight: 1.6 }}>{s.desc}</div>}
        </div>
      ))}
      {outs.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <div className="cfg-label" style={{ marginTop: 0 }}>{ui.t('spec.outputs')}</div>
          {outs.map((o: any, i: number) => (
            <div key={i} style={{ fontSize: 12.5, padding: '2px 0' }}>· <bdi>{o.name}</bdi>（{ui.type(o.type)}）{o.desc && <> · <bdi>{o.desc}</bdi></>}</div>
          ))}
        </div>
      )}
    </div>
  )
}

// ---------- 能力详情：运行 / 版本 ----------

function RunPanel({ capId }: { capId: string }) {
  const [runs, setRuns] = useState<CapabilityHistoryItem[]>([])
  const [stats, setStats] = useState<{ runs: number; last_run_at?: string | null } | null>(null)
  const [query, setQuery] = useState('')
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const [selRun, setSelRun] = useState<string | null>(null)

  const load = () => {
    jfetch(`${API}/capabilities/${capId}/runs`).then(setRuns).catch(() => setRuns([]))
    jfetch(`${API}/capabilities/${capId}/stats`).then(setStats).catch(() => setStats(null))
  }
  useEffect(() => { load() }, [capId])

  const run = async () => {
    if (!query.trim()) return
    setRunning(true); setError('')
    try {
      await jfetch(`${API}/capabilities/${capId}/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ input: { query: query.trim() } }) })
      setQuery(''); setSelRun(null); load()
    } catch (e) { setError(String(e)) } finally { setRunning(false) }
  }

  return (
    <div>
      <div className="stat-grid" style={{ marginBottom: 14 }}>
        <StatCard label="累计运行" value={stats?.runs ?? 0} />
        <StatCard label="最近运行" value={stats?.last_run_at ? new Date(stats.last_run_at).toLocaleString() : '—'} />
      </div>
      <div className="card" style={{ marginBottom: 14 }}>
        <div className="cfg-label" style={{ marginTop: 0 }}>运行输入（问句 / 任务描述）</div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input className="cfg-input" style={{ flex: 1 }} value={query} onChange={(e) => setQuery(e.target.value)} placeholder="如：审阅这份票据 / 查生育津贴政策…" />
          <button className="btn primary" onClick={run} disabled={running || !query.trim()}>{running ? '运行中…' : '运行'}</button>
        </div>
        {error && <div className="muted" style={{ color: 'var(--danger)', marginTop: 8 }}>{error}</div>}
      </div>
      <div className="section-title">运行记录</div>
      <CapabilityRunHistory runs={runs} expandedId={selRun} onExpand={setSelRun} emptyText="暂无运行记录。" />
    </div>
  )
}

function VersionPanel({ capId, onChanged }: { capId: string; onChanged?: () => void }) {
  const [cap, setCap] = useState<Capability | null>(null)
  const [error, setError] = useState('')
  const load = () => jfetch(`${API}/capabilities/${capId}`).then(setCap).catch(() => setCap(null))
  useEffect(() => { load() }, [capId])
  const act = async (fn: () => Promise<unknown>) => { setError(''); try { await fn(); await load(); onChanged?.() } catch (e) { setError(String(e)) } }
  const hasPending = cap?.versions.some((v) => v.status === 'pending') || false

  return (
    <div>
      {error && <ErrorBanner className="desc-banner" style={{ marginBottom: 10 }}>{error}</ErrorBanner>}
      <div className="section-title">版本历史</div>
      {!cap ? <p className="muted">加载中…</p> : cap.versions.map((v, i) => (
        <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 0', borderBottom: '1px solid var(--border-soft)' }}>
          <span className={`badge ${v.status === 'formal' ? 'formal' : v.status === 'pending' ? 'pending' : 'personal'}`}>v{v.version_no}.{v.minor_no || 0}{v.status === 'formal' ? ' · 正式' : v.status === 'pending' ? ' · 待发布' : ' · 草稿'}</span>
          <span className="muted" style={{ fontSize: 12 }}>{v.created_at ? new Date(v.created_at).toLocaleString() : ''}</span>
        </div>
      ))}
      {cap && hasPending && (
        <div className="card" style={{ marginTop: 12 }}>
          <div className="muted" style={{ marginBottom: 10 }}>有改动待发布。发布后新版本才对新运行生效。</div>
          {hasPermission('publish') && <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn primary" onClick={() => act(() => jfetch(`${API}/capabilities/${capId}/publish?major=false`, { method: 'POST' }))}>小步发布（次版本 +1）</button>
            <button className="btn" onClick={() => act(() => jfetch(`${API}/capabilities/${capId}/publish?major=true`, { method: 'POST' }))}>重大发布（主版本 +1）</button>
            <button className="btn danger" onClick={() => act(() => jfetch(`${API}/capabilities/${capId}/reject`, { method: 'POST' }))}>驳回待发布</button>
          </div>}
        </div>
      )}
      {cap && !hasPending && (cap.active_version_no || 0) > 0 && (
        <div className="card" style={{ marginTop: 12 }}>
          <div className="muted" style={{ marginBottom: 10 }}>当前 v{cap.active_version_no}.{cap.active_minor_no || 0} 生效中。</div>
          {hasPermission('publish') && <button className="btn danger" onClick={() => act(() => jfetch(`${API}/capabilities/${capId}/rollback`, { method: 'POST' }))}>回退到上一正式版</button>}
        </div>
      )}
    </div>
  )
}

export function CapabilityDetail({ capId, onBack, onChanged, actions }: { capId: string; onBack: () => void; onChanged?: () => void; actions?: ReactNode }) {
  const [tab, setTab] = useState<'run' | 'ver'>('run')
  const [cap, setCap] = useState<Capability | null>(null)
  useEffect(() => { jfetch(`${API}/capabilities/${capId}`).then(setCap).catch(() => setCap(null)) }, [capId])

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <BackButton label="返回" onClick={onBack} />
          <h2 style={{ margin: 0, fontSize: 16, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{cap?.name || '能力'}</h2>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          {actions}
          <SegmentedControl className="seg">
            <SegmentButton className={tab === 'run' ? 'active' : ''} onClick={() => setTab('run')}>运行</SegmentButton>
            <SegmentButton className={tab === 'ver' ? 'active' : ''} onClick={() => setTab('ver')}>版本</SegmentButton>
          </SegmentedControl>
        </div>
      </div>
      {tab === 'run' && <RunPanel capId={capId} />}
      {tab === 'ver' && <VersionPanel capId={capId} onChanged={onChanged} />}
    </div>
  )
}

// ---------- 资源 ----------
export { StatCard } from './stat-card'

function KV({ label, value }: { label: string; value: any }) {
  return (
    <div style={{ display: 'flex', fontSize: 13, padding: '4px 0', borderBottom: '1px solid var(--border-soft)' }}>
      <span style={{ width: 88, flexShrink: 0, color: 'var(--ink-3)' }}>{label}</span>
      <span style={{ flex: 1, color: 'var(--ink-2)', wordBreak: 'break-all' }}>{value ?? '—'}</span>
    </div>
  )
}

// ---------- 动作插件表单（按插件类型给出结构化表单，替代裸 JSON） ----------
function ActionPanel({ plugin: _plugin }: { plugin: string; resourceId: string; config?: any }) {
  return <div className="muted">该动作型插件暂无专用表单，请在「接入 / 配置」里核对。</div>
}

function RunStats({ queries }: { queries: ResourceQueryRecord[] }) {
  if (!queries?.length) return <div className="muted">暂无运行数据。运行 / 检索后这里会累计统计。</div>
  const total = queries.length
  const hitCounts = queries.map((q) => Number((q.output as any)?.total ?? 0)).filter((n) => n > 0)
  const avgHit = hitCounts.length ? (hitCounts.reduce((s, n) => s + n, 0) / hitCounts.length).toFixed(1) : '—'
  const last = fmt(queries[0].created_at)
  return (
    <div className="stat-mini" style={{ flexWrap: 'wrap' }}>
      <div><div className="m">{total}</div><div className="l">运行次数</div></div>
      <div><div className="m">{avgHit}</div><div className="l">平均命中</div></div>
      <div><div className="m">{last.split(' ').slice(-2)[0] || last}</div><div className="l">最近运行</div></div>
    </div>
  )
}

// ---------- 资源前台视图（使用侧：快速检索/体验/找问题；前台资源页与后台「前台」选项卡复用） ----------
export function ResourceFrontPanel(props: { resource: any; pluginMeta: any; onSaved?: () => Promise<void> }) {
  const display=usePluginDisplay()
  if(!display.ready)return <p role="status">{display.error||"正在读取入口设置…"}</p>
  if(!display.visible(props.resource?.id,'front'))return <p role="status">该专业前台已由当前租户隐藏；能力和数据保留。</p>
  return <DeclaredResourceSurface pluginId={props.resource?.plugin||''} pluginMeta={props.pluginMeta} resourceId={props.resource?.id} view="front" request={jfetch}>{meta=><LegacyResourceFrontPanel {...props} pluginMeta={meta}/>}</DeclaredResourceSurface>
}

function LegacyResourceFrontPanel({ resource, pluginMeta, onSaved }: { resource: any; pluginMeta: any; onSaved?: () => Promise<void> }) {
  const [query, setQuery] = useState('')
  const [receipt, setReceipt] = useState<unknown>(undefined)
  const [historyError, setHistoryError] = useState('')
  const [searching, setSearching] = useState(false)
  const [queries, setQueries] = useState<ResourceQueryRecord[]>([])
  const [error, setError] = useState('')
  const [editingConfig, setEditingConfig] = useState(false)
  const [cfgEdit, setCfgEdit] = useState<Record<string, string>>({})
  const [tab, setTab] = useState<'search' | 'ingest' | 'status'>('search')
  const [page, setPage] = useState(1)
  const selected = resource

  const SEARCH_TOP_K = 8
  const PAGE_SIZE = 20

  const generation = useRef(0)
  const loadHistory = async (epoch = generation.current) => {
    try {
      const records = await jfetch(`${API}/resources/${selected.id}/queries`)
      if (epoch !== generation.current) return
      setQueries(records); setHistoryError('')
    } catch (e) { if (epoch === generation.current) setHistoryError(String(e)) }
  }
  useEffect(() => {
    const epoch = ++generation.current
    setQueries([]); setReceipt(undefined); setError(''); setHistoryError(''); setTab('search'); setPage(1); setSearching(false)
    if (selected) void loadHistory(epoch)
    return () => { generation.current++ }
  }, [selected?.id, selected?.active_version_no])

  const runQuery = async () => {
    const q = query.trim()
    if (!selected || !q || searching) return
    const epoch = generation.current
    setError(''); setSearching(true)
    try {
      const result = await jfetch(`${API}/resources/${selected.id}/query`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ input: { query: q, top_k: SEARCH_TOP_K } }),
      })
      if (epoch !== generation.current) return
      setReceipt(result); setPage(1)
      await loadHistory(epoch)
    } catch (e) { if (epoch === generation.current) setError(String(e)) } finally { if (epoch === generation.current) setSearching(false) }
  }

  const active = selected?.versions?.find((v: any) => v.status === 'formal' && v.version_no === selected.active_version_no)
  const activeSchema: any = pluginMeta?.config_schema || {}
  const isPureAction = pluginMeta?.kind === 'action'
  const selActions: string[] = pluginMeta?.actions || []
  const frontEditable = pluginMeta?.front_editable === true
  const hasIngest = !isPureAction && selActions.length > 0

  const saveConfig = async () => {
    if (!selected || !active) return
    setError('')
    try {
      await jfetch(`${API}/resources/${selected.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ spec: { name: active.spec.name, description: active.spec.description, plugin: selected.plugin, config: editableConfig(activeSchema, cfgEdit, active.spec.config) } }),
      })
      setEditingConfig(false)
      if (onSaved) await onSaved()
    } catch (e) { setError(String(e)) }
  }

  if (!selected) return null
  return (
    <>
      <Err msg={error} />
      {active && normalizeSchema(activeSchema).length > 0 && (
        frontEditable ? (
          <div className="card" style={{ margin: '12px 0', background: 'var(--bg)' }}>
            {editingConfig ? (
              <>
                <div className="cfg-label" style={{ marginTop: 0 }}>配置</div>
                {normalizeSchema(activeSchema).map((f) => (
                  <ConfigField key={f.key} f={f} value={cfgEdit[f.key] || ''} onChange={(v) => setCfgEdit({ ...cfgEdit, [f.key]: v })} />
                ))}
                <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
                  <button className="btn primary sm" onClick={saveConfig}>保存配置</button>
                  <button className="btn sm" onClick={() => setEditingConfig(false)}>取消</button>
                </div>
              </>
            ) : (
              <>
                <div className="cfg-label" style={{ marginTop: 0 }}>配置</div>
                {normalizeSchema(activeSchema).map((f) => {
                  const raw = (active.spec.config as any)?.[f.key]
                  const v = raw != null && raw !== '' ? raw : f.def
                  const shown = v == null || v === '' ? '（未填）' : (f.type === 'bool' ? (cfgStr(v) === 'true' ? '开启' : '关闭') : String(v))
                  return (
                    <div key={f.key} style={{ fontSize: 13, padding: '4px 0' }}>
                      <b style={{ color: 'var(--ink-2)', fontWeight: 500 }}>{f.label}</b>
                      <span style={{ marginLeft: 8 }}>{shown}</span>
                      {f.help && <div className="muted" style={{ fontSize: 12, marginTop: 1 }}>{f.help}</div>}
                    </div>
                  )
                })}
                <button className="btn sm" style={{ marginTop: 10 }} onClick={() => { setCfgEdit(Object.fromEntries(normalizeSchema(activeSchema).map((f) => [f.key, cfgStr((active.spec.config as any)?.[f.key] ?? f.def)]))); setEditingConfig(true) }}>编辑配置</button>
              </>
            )}
          </div>
        ) : null
      )}

      {isPureAction ? (
        <div className="card" style={{ margin: '12px 0' }}>
          <div className="section-title" style={{ marginTop: 0 }}>测试 / 试运行{selActions.length ? `（${selActions.join(' / ')}）` : ''}</div>
          <ActionPanel plugin={selected.plugin} resourceId={selected.id} config={(active?.spec.config as any) || {}} />
        </div>
      ) : (
      <>
      <SegmentedControl className="seg" style={{ margin: '4px 0 14px' }}>
        <SegmentButton className={tab === 'search' ? 'active' : ''} onClick={() => setTab('search')}>搜索</SegmentButton>
        {hasIngest && <SegmentButton className={tab === 'ingest' ? 'active' : ''} onClick={() => setTab('ingest')}>录入</SegmentButton>}
        <SegmentButton className={tab === 'status' ? 'active' : ''} onClick={() => setTab('status')}>现状</SegmentButton>
      </SegmentedControl>

      {tab === 'search' && (
      <>
      <div className="card" style={{ margin: '12px 0' }}>
        <div className="cfg-label" style={{ marginTop: 0 }}>检索</div>
        <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
          <input className="cfg-input" style={{ fontSize: 14, flex: 1 }} value={query} onChange={(e) => setQuery(e.target.value)} placeholder={pluginMeta?.query_hint || '输入查询词'} onKeyDown={(e) => e.key === 'Enter' && runQuery()} />
          <button className="btn primary" onClick={() => runQuery()} disabled={!selected.active_version_no || searching || !query.trim()}>检索</button>
        </div>
        <p className="muted">该插件未声明专业查询页面，请在「接入 / 配置」核对；这里展示完整查询回执和本人历史。</p>
        {searching && <div className="thinking"><span className="spinner" />检索中…</div>}
        {receipt !== undefined && <section aria-label="本次完整回执">
          <div className="section-title">已收到查询回执；执行结果见完整回执</div>
          {typeof receipt === 'string' && <Markdown>{receipt}</Markdown>}
          <pre style={{ maxWidth: '100%', overflow: 'auto', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify(receipt, null, 2)}</pre>
        </section>}
        <div className="section-title">本人查询历史（{queries.length}）</div>
        {historyError && <div role="alert">历史读取失败：{historyError} <button className="btn sm" onClick={() => void loadHistory()}>重试历史</button></div>}
        {queries.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).map((record, i) => <details key={record.id || i}>
          <summary>{fmt(record.created_at)} · v{record.version_no} · {record.id}</summary>
          {typeof record.output === 'string' && <Markdown>{record.output}</Markdown>}
          <pre style={{ maxWidth: '100%', overflow: 'auto', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify(record, null, 2)}</pre>
        </details>)}
        {queries.length > PAGE_SIZE && <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <button className="btn sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>
          <span>历史第 {page} / {Math.ceil(queries.length / PAGE_SIZE)} 页 · 共 {queries.length} 笔</span>
          <button className="btn sm" disabled={page >= Math.ceil(queries.length / PAGE_SIZE)} onClick={() => setPage(page + 1)}>下一页</button>
        </div>}
      </div>
      </>
      )}

      {tab === 'ingest' && hasIngest && (
        <div className="card" style={{ margin: '12px 0' }}>
          <div className="section-title" style={{ marginTop: 0 }}>录入 / 维护{selActions.length ? `（${selActions.join(' / ')}）` : ''}</div>
          <ActionPanel plugin={selected.plugin} resourceId={selected.id} config={(active?.spec.config as any) || {}} />
        </div>
      )}

      {tab === 'status' && (
        <div className="card" style={{ margin: '12px 0' }}>
          <div className="section-title" style={{ marginTop: 0 }}>现状 / 统计</div>
          <p className="muted" role="status">该插件未声明专业统计页面。</p>
          <div style={{ marginTop: 16 }}>
            <div className="section-title">运行统计</div>
            <RunStats queries={queries} />
          </div>
        </div>
      )}

      </>
      )}
    </>
  )
}

// ---------- 数据结构知识（表→字段→语义，供违规 SQL 翻译 + 问数，2026-09-23） ----------
// ---------- 口径面板（口径库专用前台视图：直接查看/治理口径，非通用检索） ----------
// 左下角添加材料按钮：最简单 + 号（Ben 定，日后不再改）
function PlusIcon({ className = '' }: { className?: string }) {
  return <svg className={className} width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
}

export function ResourceView() {
  const display=usePluginDisplay()
  const [resources, setResources] = useState<Resource[]>([])
  const [plugins, setPlugins] = useState<any[]>([])
  const [selected, setSelected] = useState<Resource | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')

  const reload = async () => {
    setLoading(true); setLoadError('')
    try {
      const data: Resource[] = await jfetch(`${API}/resources?scope=public`)
      setResources(data)
      setSelected((cur) => (cur ? data.find((r) => r.id === cur.id) ?? null : null))
    } catch (e) { setLoadError(String(e)) }
    finally { setLoading(false) }
  }
  useEffect(() => {
    reload().catch(() => {})
    jfetch(`${API}/plugins/discover`).then(setPlugins).catch(() => setPlugins([]))
  }, [])

  const selMeta = plugins.find((p) => p.plugin_type === selected?.plugin)

  // ---------- 一级列表页（卡片网格，与后台一致） ----------
  if (!selected) {
    return (
      <section className="view" style={{ justifyContent: 'center' }}>
        <div style={{ flex: 1, width: '100%' }}>
          <div>
            <div className="muted" style={{ fontSize: 12 }}>前台 / <b style={{ color: 'var(--ink-2)' }}>资源</b></div>
            <h2 style={{ fontSize: 17, fontWeight: 600, margin: '4px 0 2px' }}>资源</h2>
            <div className="muted" style={{ fontSize: 12.5 }}>公共供给资产；点卡片查看资源详情与用法。</div>
          </div>
          {display.error&&<p role="alert">{display.error}</p>}
          {(['专业资源', '通用资源', '未分类'] as const).map((cat) => {
            const items = resources.filter(r=>display.visible(r.id,'sidebar')&&display.visible(r.id,'front')).filter((r) => (r.category || '通用资源') === cat || (cat === '未分类' && !['专业资源', '通用资源'].includes(r.category || '')))
            if (items.length === 0) return null
            return (
              <div key={cat}>
                <div className="grp-title">{cat} <span className="muted" style={{ fontWeight: 400 }}>{items.length}</span></div>
                <div className="cap-grid">
                  {items.map((r) => {
                    const meta = plugins.find((p) => p.plugin_type === r.plugin)
                    return (
                      <div key={r.id} className="cap-card" onClick={() => setSelected(r)}>
                        <h3>{r.name}</h3>
                        <div className="desc">{meta?.description || ''}</div>
                        <div className="meta">
                          <span className="badge primary">{PLUGIN_LABEL[r.plugin] || r.plugin}</span>
                          <span className="badge formal">v{r.active_version_no || '·'}</span>
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            )
          })}
          {loadError ? <div className="resource-empty resource-load-error" role="alert"><b>资源加载失败</b><p>{loadError}</p><button className="btn sm" onClick={reload}>重新加载</button></div>
            : loading ? <div className="resource-empty" role="status">正在加载资源…</div>
            : resources.length === 0 && <div className="resource-empty"><span className="resource-empty-icon" aria-hidden="true"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v7c0 4 16 4 16 0V5M4 12v7c0 4 16 4 16 0v-7" /></svg></span><b>暂无可用资源</b><p>当前列表为空，资源就绪后会显示在这里。</p></div>}
        </div>
      </section>
    )
  }

  // ---------- 二级详情页 ----------
  return (
    <section className="view" style={{ justifyContent: 'center' }}>
      <div style={{ flex: 1, width: '100%' }}>
        <BackButton label="返回" onClick={() => setSelected(null)} />
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', margin: '12px 0' }}>
          <h2 style={{ margin: 0 }}>{selected.name}</h2>
          <div style={{ display: 'flex', gap: 8 }}><span className="badge primary">{PLUGIN_LABEL[selected.plugin] || selected.plugin}</span><span className="badge formal">正式 v{selected.active_version_no || '—'}</span></div>
        </div>
        {selMeta?.description && <div className="desc-banner" style={{ marginTop: 10 }}>{selMeta.description}</div>}
        <ResourceFrontPanel resource={selected} pluginMeta={selMeta} onSaved={reload} />
      </div>
    </section>
  )
}

// ---------- 对话 ----------
export { StateDot } from './state-dot'

// DSH 终态徽章（TurnErrorItem：运行失败 → 红 StateDot + 标题 + 错误信息，精确 copy 自 MessageItem.module.css）
function TurnErrorRow({ message }: { message: string }) {
  const stopped=/^本轮(已停止|被停止)/.test(message),timeout=message.includes('超时')
  return (
    <div className="turn-error-row" role="status">
      <StateDot state={stopped?'warning':'error'} className="turn-error-dot" />
      <div className="turn-error-copy">
        <span className="turn-error-title" style={stopped?{color:'var(--ink-2)'}:undefined}>{timeout?'服务响应超时':stopped?'本轮已停止':'执行异常'}</span>
        <span className="turn-error-message">{message}</span>
      </div>
    </div>
  )
}
interface Step { key: string; label: string; state: 'running' | 'done' | 'failed' | 'denied' | 'partial' | 'cancelled' | 'needs_input' | 'interrupted' | 'unknown'; detail?: string; elapsed?: number; full?: string; name?: string; args?: { request_id?: unknown } }
type Msg =
  | { role: 'user'; content: string; id?: string; createdAt?: string; attachments?: FileSel[] }
  | { role: 'assistant'; steps: Step[]; status: string; answer: string; reasoning: string; resources: any[]; trajectory?: Trajectory; error?: string; id?: string; sourceRunId?: string; interactions?: InteractionSnapshot; output?: Record<string, any>; summary?: string }
export function restoreConversationMessages(rawMessages: any[], tracesRaw: any[]): Msg[] {
      // 轨迹按用户消息原文建索引（一条用户消息对应其后续 assistant 回答的轨迹）
      const traceByMsg = new Map<string, any>()
      const traceByRun = new Map<string, any>()
      for (const t of (tracesRaw || [])) {
        if (t && t.message != null && Array.isArray(t.trajectory) && t.trajectory.length) {
          // 同一消息多次轨迹（罕见）取最后一条
          traceByMsg.set(t.message, t)
          if (t.detail?.run_id) traceByRun.set(t.detail.run_id, t)
        }
      }
      let pendingUserMsg: string | null = null
      const msgs: Msg[] = rawMessages.map((m: any) => {
        if (m.role === 'user') {
          pendingUserMsg = m.content
          return { role: 'user' as const, content: m.content, id: m.id, createdAt: m.created_at, attachments: restoreUserAttachments(m.meta) }
        }
        let sp = splitReasoning(m.content || '')
        let output: Record<string, any> | undefined
        let summary: string | undefined
        if (m.meta) { try {
          const meta = JSON.parse(m.meta)
          if (meta && meta.kind === 'summary') summary = m.content
          else {
            if (meta?.plugin_delivery === true) {
              if (!Object.prototype.hasOwnProperty.call(meta, 'answer')) meta.answer = restoreLegacyNewsLinks(m.content)
              if (typeof meta.answer === 'string') meta.answer = restoreNewsBlockBreaks(meta.answer)
              if (!Object.prototype.hasOwnProperty.call(meta, 'runtime') && typeof meta.duration_ms === 'number' && Number.isFinite(meta.duration_ms) && meta.duration_ms >= 0) {
                meta.runtime = {status: 'ok', elapsed: meta.duration_ms / 1000, steps: []}
              }
            }
            // Older execution messages saved the body separately from runtime metadata.
            if (meta?.runtime && typeof meta.runtime === 'object' && !Array.isArray(meta.runtime)
                && !Object.prototype.hasOwnProperty.call(meta, 'answer')
                && typeof m.content === 'string' && m.content.trim()) {
              meta.answer = m.content
            }
            output = meta
          }
        } catch { /* ignore */ } }
        sp = splitReasoning(restoreLegacyAnalysisBody(m.content || '', output))
        // 回取真实轨迹：有轨迹就用真实 steps + elapsed；无轨迹的旧消息才显示占位
        const tr = output?.run_id ? traceByRun.get(output.run_id) : pendingUserMsg != null ? traceByMsg.get(pendingUserMsg) : undefined
        const runtime = output?.runtime
        const steps = restoreRunSteps(Array.isArray(runtime?.steps) ? runtime.steps : tr?.trajectory || [], runtime?.status || (output?._stream_interrupted ? output.status : undefined))
        const elapsed = runtime ? runtime.elapsed : typeof tr?.duration_ms === 'number' ? tr.duration_ms / 1000 : undefined
        return {
          role: 'assistant' as const,
          steps,
          status: tr?.reason || '',
          trajectory: typeof elapsed === 'number' && Number.isFinite(elapsed) && elapsed >= 0 ? {elapsed, steps:[]} : undefined,
          answer: sp.conclusion.replace(/^##\s*结论\s*/i, '').trim(),
          reasoning: sp.reasoning.replace(/^##\s*思考过程\s*/i, '').trim(),
          resources: [],
          output,
          sourceRunId: typeof output?.run_id === 'string' ? output.run_id : undefined,
          interactions: readInteractions(output?.interactions, output?.run_id),
          summary,
          id: m.id,
        }
      })
  return msgs
}

type SendSel = { type: string; id: string; label: string }
type FileSel = { id: string; name: string; folder?: string }
type SendItem = { id: string; text: string; selection: SendSel | null; readingSelection?: ReturnType<typeof takeReadingSelection>; file_ids: string[]; fileSels: FileSel[]; requested_model?: string; execution_mode?: ExecutionModeId; execution_owner?: string; model_owner?: ReturnType<typeof useModelRequestScope>['owner'] }

const conversationToolLabels: Record<string, string> = {
  search_policy: '查政策库', search_rule: '查规则库', search_three: '查三目目录', search_caliber: '查正式口径',
  query_data: '查数据', read_document: '读来源条款', read_project_doc: '读项目文档',
  read_office: '读取办公文件', create_office: '生成办公成果', edit_office: '另存修改版本',
  correct_input: '核对输入', ask_user: '询问必要条件',
  read_memory: '查相关记忆', find_files: '查找文件', search_file: '检索文件片段', analyze_sheet: '统计工作表',
  update_analysis: '核对分析任务', find_business_tools: '查找业务工具', use_resource: '查询业务资源', use_capability: '执行业务能力', read_tool_result: '续读工具结果',
}

function projectNativeToolDisplay(evt: any, owner: {runId?: string; sourceToken: string; currentToken: string | null; sourceOwner: string; currentOwner: string; ownsController: boolean}): Record<string, any> | null {
  if (!owner.ownsController || !owner.sourceToken || owner.sourceToken !== owner.currentToken || owner.sourceOwner !== owner.currentOwner || !owner.runId || evt?.run_id !== owner.runId || evt.type !== 'trajectory_step' || !/^native:tool:[1-9][0-9]*$/.test(evt.key || '') || typeof evt.name !== 'string' || !evt.name.trim() || !['done', 'failed', 'denied', 'cancelled', 'interrupted'].includes(evt.state)) return null
  const record: Record<string, any> = {id: `${owner.runId}:${evt.key}`, name: evt.name}
  const cancelled = ['cancelled', 'interrupted'].includes(evt.state) || evt.error === 'cancelled'
  const failed = !cancelled && ['failed', 'denied'].includes(evt.state)
  const unavailable = (note: string) => {
    if (failed) record.ok = false
    if (failed && typeof evt.error === 'string' && evt.error.trim()) record.error = evt.error
    record.role = note
    return record
  }
  if (cancelled) return unavailable('调用已停止或中断，未确认完整结果；请查看步骤详情。')
  if (typeof evt.full !== 'string' || !evt.full.trim()) return unavailable('未取得结构化返回；请查看步骤详情。')
  if (evt.full.length > 65536 || new TextEncoder().encode(evt.full).byteLength > 65536) return unavailable('返回超出展示投影预算；完整证据请查看步骤详情。')
  let value: any
  try { value = JSON.parse(evt.full) } catch { return unavailable('返回不是结构化对象；请查看步骤详情。') }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return unavailable('返回不是结构化对象；请查看步骤详情。')
  if (typeof value.ok === 'boolean') record.ok = value.ok
  if (typeof value.error === 'string' && value.error.trim()) { record.error = value.error; record.ok = false }
  if (failed) { record.ok = false; if (!record.error && typeof evt.error === 'string' && evt.error.trim()) record.error = evt.error }
  if (Number.isSafeInteger(value.total) && value.total >= 0) record.total = value.total
  if (Array.isArray(value.items)) record.items = value.items
  if (typeof value.resource === 'string') record.resource = value.resource
  if (typeof value.role === 'string') record.role = value.role
  if (value.meta && typeof value.meta === 'object' && !Array.isArray(value.meta)) {
    const meta: Record<string, any> = {}
    if (typeof value.meta.masked === 'boolean') meta.masked = value.meta.masked
    for (const key of ['data_updated_at', 'sql']) if (typeof value.meta[key] === 'string') meta[key] = value.meta[key]
    if (Object.keys(meta).length) record.meta = meta
  }
  return record
}

function mergeNativeToolDisplay(records: any[], displayed: Record<string, any>): any[] {
  return records.some(row => row.id === displayed.id) ? records.map(row => row.id === displayed.id ? displayed : row) : [...records, displayed]
}

function restoreRunSteps(events: any[], status?: string): Step[] {
  const steps = [...new Map<string, Step>(events.map((s: any, i: number) => {
    const key = typeof s.key === 'string' && s.key ? s.key : `legacy-step:${i}`
    return [key, { ...s, key, label: s.label || '执行步骤', state: (['running', 'done', 'failed', 'denied', 'partial', 'cancelled', 'needs_input', 'interrupted'].includes(s.state) ? s.state : 'unknown') as Step['state'] }] as [string, Step]
  })).values()]
  if (status) {
    const state = (status === 'ok' ? 'done' : ['running', 'cancelled', 'needs_input', 'interrupted', 'partial'].includes(status) ? status : 'failed') as Step['state']
    const terminal: Step = {key:'run', label:'本轮执行', state}
    const index = steps.findIndex(s => s.key === 'run')
    if (index >= 0) steps[index] = {...steps[index], state}
    else steps.push(terminal)
    if (state !== 'running') return steps.map(s => s.state === 'running' ? {...s, state: state === 'done' ? 'partial' : state} : s)
  }
  return steps.length ? steps : [{key:'run',label:'执行状态待确认',state:'unknown'}]
}

export function TrajectoryStepRow({ s, output, resources = [], cfg }: { s: Step; output?:Record<string,any>; resources?:any[]; cfg?:any }) {
  const ui=useTrajectoryMessages()
  const [expanded, setExpanded] = useState(false)
  const hasMore = !!(resources.length || s.full || s.detail || (s.key === 'context' && (output?.context || output?.settings)))
  const recovered = output?.receipt?.recovered_calls?.some((item:any) => item.key && item.key === s.key)
  const context = s.key === 'context' ? resolveConversationContext(s.full,output) : {items:null,settings:undefined}
  const contextItems=context.items
  const detail = s.detail === 'failed' ? ui.t('row.oldReason') : s.detail
  const label=ui.label(s.label)
  const stateLabel=ui.state(s.state)
  const elapsed=s.elapsed==null?null:ui.duration(s.elapsed)
  return (
    <div className="traj-step">
      <button type="button" className="traj-step-toggle" disabled={!hasMore} aria-expanded={hasMore ? expanded : undefined} onClick={() => setExpanded(v => !v)}>
        <span className={`traj-mark ${s.state}`} role="img" aria-label={stateLabel} title={stateLabel}><svg color={s.state === 'done' ? '#2b9260' : s.state === 'needs_input' ? '#a47523' : s.state === 'failed' || s.state === 'denied' ? 'var(--danger)' : s.state === 'running' ? 'var(--accent)' : undefined} viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{s.state === 'done' ? <path d="m5 10 3 3 7-7"/> : s.state === 'needs_input' ? <path d="M4 4h12v9H9l-4 3v-3H4z"/> : s.state === 'failed' || s.state === 'denied' ? <path d="m6 6 8 8m0-8-8 8"/> : s.state === 'running' ? <path d="M10 4a6 6 0 1 1-6 6"/> : s.state === 'unknown' ? <path d="M6 10h8"/> : <path d="M7 6v8m6-8v8"/>}</svg></span>
        <span className="traj-label" title={s.label} dir="auto">{label}</span>
        <span className={`traj-state${['done','unknown','needs_input'].includes(s.state) || recovered ? ' quiet' : ''}`} aria-hidden="true">{recovered ? ui.t('row.recovered') : s.state === 'unknown' ? '' : stateLabel}</span>
        {elapsed && <time title={ui.durationTitle(s.elapsed)}>{elapsed}</time>}
        {hasMore && <span className="traj-row-chevron" aria-hidden="true">›</span>}
      </button>
      {expanded && hasMore && (contextItems ? <ConversationContextDetails items={contextItems} settings={context.settings} toolLabels={ui.tools(conversationToolLabels)}/> : resources.length ? <div style={{margin:'0 0 8px 32px',overflowWrap:'anywhere'}}><HostedPluginRenderer pluginId="tool_display" input={{resources,cfg,presentation:'inline'}} />{(detail || s.full) && <details><summary>{ui.t('row.receipt')}</summary><CopyablePre>{detail || ''}{detail && s.full ? '\n\n' : ''}{s.full || ''}</CopyablePre></details>}</div> : <CopyablePre className="traj-full">{detail || ''}{detail && s.full ? '\n\n' : ''}{s.full || ''}</CopyablePre>)}
    </div>
  )
}

export function TrajectorySteps({ steps, totalElapsed, isHistorical, output, resources = [], cfg, children }: { steps: Step[]; totalElapsed?: number; isHistorical?: boolean; output?:Record<string,any>; resources?:any[]; cfg?:any; children?:ReactNode }) {
  const ui=useTrajectoryMessages()
  if (!steps.length && !children) return null
  const allDone = steps.length > 0 && steps.every((s) => s.state === 'done')
  const running = steps.some((s) => s.state === 'running')
  const unconfirmed = (!steps.length && isHistorical !== false) || (isHistorical && running) || steps.some(s => s.state === 'unknown')
  const elapsedLabel=totalElapsed!=null?ui.duration(totalElapsed):isHistorical?ui.t('duration.missing'):null
  const terminal = steps.find(s => s.key === 'run')
  const recoveredKeys = new Set((output?.receipt?.recovered_calls || []).map((item:any) => item.key).filter(Boolean))
  const unresolved = steps.filter(s => ['failed','denied'].includes(s.state) && s.key !== 'run' && !recoveredKeys.has(s.key)).length
  const rowsFor = (step:Step) => resources.filter(row => typeof row.id === 'string' && row.id.endsWith(`:${step.key}`))
  const remaining = resources.filter(row => !steps.some(step => rowsFor(step).includes(row)))
  const needsInput = terminal?.state === 'needs_input' || steps.some(s => s.state === 'needs_input')
  const finalizing = isHistorical === false && ['done', 'failed', 'cancelled', 'interrupted', 'partial'].includes(terminal?.state || '')
  const completedLabel = recoveredKeys.size && !unresolved ? ui.t('state.done') : ui.t('summary.done')
  const label = finalizing ? ui.t('summary.finalizing') : terminal?.state === 'interrupted' ? ui.t('summary.interrupted') : terminal?.state === 'failed' ? ui.t('summary.failed') : terminal?.state === 'cancelled' ? ui.t('summary.cancelled') : terminal?.state === 'done' ? completedLabel : needsInput ? ui.t('summary.needsInput') : unconfirmed ? ui.t('summary.unconfirmed') : (running || isHistorical === false) ? ui.t('summary.running') : allDone ? ui.t('summary.done') : ui.t('summary.partial')
  const routing = output?.model_routing
  return (
    <details className="traj-panel">
      <summary>
        <span className="traj-summary-title"><svg className="traj-chevron" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg><span>{label}</span><span className="traj-summary-hint">{ui.t('summary.view')}</span></span>
        {elapsedLabel && <b className="run-duration" title={ui.durationTitle(totalElapsed)}>{elapsedLabel}</b>}
        {unresolved > 0 && <span className="traj-unresolved">{ui.t('summary.unresolved',{count:ui.number(unresolved)})}</span>}
      </summary>
      <div className="traj-steps">
        {steps.length > 0 && <div>{steps.map(s => <TrajectoryStepRow key={s.key} s={s} output={output} resources={rowsFor(s)} cfg={cfg} />)}</div>}
        {remaining.length > 0 && <details style={{margin:'0 0 8px 32px',overflowWrap:'anywhere'}}><summary>{ui.t('summary.results')}</summary><HostedPluginRenderer pluginId="tool_display" input={{resources:remaining,cfg,presentation:'inline'}} /></details>}
        {children}
        {hasConfirmedModelRouting(routing) && <details className="traj-model-receipt">
          <summary><span>{ui.t('summary.model')}</span>{typeof routing.resolved_model === 'string' && routing.resolved_model && <bdi>{routing.resolved_model}</bdi>}</summary>
          <ModelRoutingReceipt routing={routing}/>
        </details>}
      </div>
    </details>
  )
}

function ConversationTurnUsage({ usage }: { usage?: Parameters<typeof ConversationUsage>[0]['usage'] & { basis?: string } }) {
  const t=useShellMessages()
  if (usage?.basis === 'platform_attempt_ledger' && usage.calls === 0 && usage.unknown_calls === 0) {
    return <div className="muted conversation-usage">{t('chat.noModelCall')}</div>
  }
  return <ConversationUsage usage={usage} />
}

function ConversationIdCopy({id}: {id: string}) {
  const shell = useShellMessages()
  const text = useUiMessages()
  const [notice, setNotice] = useState<'copy.done' | 'copy.failedManual' | null>(null)
  const [copying, setCopying] = useState(false)
  const label = shell('chat.copyId')
  async function copy() {
    setCopying(true)
    try {
      setNotice(await copyText(id) ? 'copy.done' : 'copy.failedManual')
    } finally {
      setCopying(false)
    }
  }
  return <span>{shell('nav.chat')}{' '}
    <button type="button" className="conv-id" dir="ltr" title={label} aria-label={label} disabled={copying} onClick={() => void copy()}>{id.slice(0, 8)}</button>
    {notice && <span className="conv-id-notice" role="status">{text(notice)}</span>}
  </span>
}

function UserMessageActions({ content, createdAt }: { content: string; createdAt?: string }) {
  const text = useUiMessages()
  const [status, setStatus] = useState<{ key: 'copy.done' | 'copy.failedManual' }>()
  useEffect(() => {
    if (!status) return
    const timer = setTimeout(() => setStatus(undefined), 1800)
    return () => clearTimeout(timer)
  }, [status])
  const sentAt = createdAt && Number.isFinite(Date.parse(createdAt)) ? new Date(createdAt) : null
  if (!sentAt && !content) return null
  async function copy() {
    try {
      setStatus({ key: await copyText(content) ? 'copy.done' : 'copy.failedManual' })
    } catch {
      setStatus({ key: 'copy.failedManual' })
    }
  }
  return <div className="user-message-actions">
    <span role="status">{status && text(status.key)}</span>
    {sentAt && <time dateTime={createdAt} title={sentAt.toLocaleString()}>{sentAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })}</time>}
    {content && <button type="button" className="msg-action" title={text('copy.action')} aria-label={text('copy.action')} onClick={() => void copy()}><AssetIcon name="copy" variant="inline" /></button>}
  </div>
}

function MessageActions({ content, onFork, conversationId, messageId, children }: { children?: ReactNode; content: string; onFork: () => void; conversationId?: string | null; messageId?: string }) {
  const { prompt, confirm } = useDialog()
  const shell = useShellMessages()
  const text = useUiMessages()
  const replyFeedbackUrl = fdeReplyFeedbackUrl(conversationId, messageId)
  const [feedback, setFeedback] = useState<'up' | 'down' | null>(null)
  const [voteStatus, setVoteStatus] = useState<{
    key: 'message.feedbackMissing' | 'message.feedbackSaving' | 'message.feedbackSaved' | 'message.feedbackFailed'
    detail?: string
  } | null>(null)
  const [copyStatus, setCopyStatus] = useState<'copy.done' | 'copy.failedManual' | null>(null)
  const copyTimer = useRef<ReturnType<typeof setTimeout>>()
  useEffect(() => () => clearTimeout(copyTimer.current), [])
  const copy = async () => {
    clearTimeout(copyTimer.current)
    try {
      setCopyStatus(await copyText(content) ? 'copy.done' : 'copy.failedManual')
    } catch {
      setCopyStatus('copy.failedManual')
    }
    copyTimer.current = setTimeout(() => setCopyStatus(null), 1500)
  }
  const [voteComment, setVoteComment] = useState('')
  const [shareError, setShareError] = useState('')
  const share = async (kind: 'selection' | 'downvote', text: string, limit: number) => {
    setShareError('')
    const token = getToken()
    const accepted = await confirm({
      title: shell(kind==='selection'?'message.shareSelection':'message.shareDownvote'),
      message: shell('message.shareDetails',{excerpt:text.slice(0,limit)+(text.length>limit?shell('message.shareTruncated'):'')}),
      okText: shell('message.sendToFde'),
    })
    if (accepted && !openFdeReplyDraft(conversationId, messageId, { kind, text: text.slice(0, limit), truncated: text.length > limit }, () => Boolean(token) && token === getToken())) {
      setShareError('message.shareFailed')
    }
  }
  const shareSelection = (button: HTMLButtonElement) => {
    const picked = window.getSelection()
    const range = picked?.rangeCount === 1 && !picked.isCollapsed ? picked.getRangeAt(0) : null
    const reply = button.closest('[data-shell-overlay-message-id]')
    const start = range?.startContainer.parentElement?.closest('.md')
    const end = range?.endContainer.parentElement?.closest('.md')
    if (!range || !reply || !start || start !== end || !reply.contains(start)
        || isShellOverlayPickBlocked(range.startContainer) || isShellOverlayPickBlocked(range.endContainer)) {
      setShareError('message.sharePick')
      return
    }
    const reader = document.createTreeWalker(start, NodeFilter.SHOW_TEXT)
    let excerpt = ''
    for (let node = reader.nextNode(); node && excerpt.length <= 1000; node = reader.nextNode()) {
      if (!range.intersectsNode(node) || isShellOverlayPickBlocked(node)) continue
      excerpt += (node.nodeValue || '').slice(node === range.startContainer ? range.startOffset : 0,
        node === range.endContainer ? range.endOffset : undefined).slice(0, 1001 - excerpt.length)
    }
    if (excerpt.trim()) void share('selection', excerpt, 1000)
    else setShareError('message.sharePick')
  }
  const vote = async (v: 'up' | 'down') => {
    // 切换同一按钮 = 取消该投票；切换不同按钮 = 改投。
    const next = feedback === v ? null : v
    // 关键：先保存「投票前的状态」。点踩弹窗被取消时须恢复它，
    // 否则会把用户此前已点的「有用」一起清掉（体验缺陷）。
    const previous = feedback
    if (!next) { setFeedback(null); setVoteStatus(null); setVoteComment(''); return }
    if (!conversationId) { setVoteStatus({key:'message.feedbackMissing'}); return }
    // 点评属于当前对话；Bug 工单在独立 FDE 提交。
    let comment = ''
    if (next === 'down') {
      const d = await prompt({ title: shell('message.feedbackPrompt'), message: shell('message.feedbackHint'), value: '' })
      if (d === null) { setFeedback(previous); return }  // 取消点踩：保留原有投票状态
      comment = d.trim()
    }
    setVoteComment(next === 'down' ? comment : '')
    setFeedback(next)
    setVoteStatus({key:'message.feedbackSaving'})
    try {
      const result = await jfetch(`${API}/conversations/${conversationId}/feedback`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ vote: next, comment, message_id: messageId ?? '' }),
      })
      if (result?.ok === false) throw new Error(result.error?.message || result.error?.code || shell('message.feedbackRejected'))
      setVoteStatus({key:'message.feedbackSaved'})
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      setVoteStatus({key:'message.feedbackFailed',detail:message})
    }
  }
  return (
    <div className="msg-actions">
      <button className={`msg-action${copyStatus === 'copy.done' ? ' ok' : ''}`} title={text('copy.action')} aria-label={text('copy.action')} onClick={copy}>{copyStatus === 'copy.done' ? text('copy.done') : <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2" /><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" /></svg>}</button>
      <button className={`msg-action${feedback === 'up' ? ' active' : ''}`} title={shell('message.useful')} aria-label={shell('message.useful')} onClick={() => vote('up')}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M7 10v12" /><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" /></svg></button>
      <button className={`msg-action${feedback === 'down' ? ' active' : ''}`} title={shell('message.notUseful')} aria-label={shell('message.notUseful')} onClick={() => vote('down')}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 14V2" /><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" /></svg></button>
      {copyStatus === 'copy.failedManual' && <span role="status">{text(copyStatus)}</span>}
      {voteStatus && <span role="status" aria-live="polite" style={{ fontSize: 12, color: ['message.feedbackFailed', 'message.feedbackMissing'].includes(voteStatus.key) ? 'var(--danger,#b42318)' : 'var(--muted,#667085)' }}>{shell(voteStatus.key, voteStatus.detail == null ? undefined : {detail: voteStatus.detail})}</span>}
      <button className="msg-action" title={shell('message.fork')} aria-label={shell('message.fork')} onClick={onFork}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="6" y1="3" x2="6" y2="15" /><circle cx="18" cy="6" r="3" /><circle cx="6" cy="18" r="3" /><path d="M18 9a9 9 0 0 1-9 9" /></svg></button>
      {replyFeedbackUrl && <a className="msg-action" href={replyFeedbackUrl} target="_blank" rel="noopener noreferrer" aria-label={shell('message.report')} title={shell('message.reportToFde')}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 21V4m0 1c5-4 9 4 14 0v10c-5 4-9-4-14 0" /></svg></a>}
      {replyFeedbackUrl && <button type="button" className="msg-action" title={shell('message.shareSelection')} aria-label={shell('message.shareSelection')} onMouseDown={e => e.preventDefault()} onClick={e => shareSelection(e.currentTarget)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M4 8V4h4m8 0h4v4m0 8v4h-4M8 20H4v-4m4-4h8"/></svg></button>}
      {replyFeedbackUrl && voteComment && <button type="button" className="btn" onClick={() => void share('downvote', voteComment, 4000)}>{shell('message.shareDownvote')}</button>}
      {shareError && <span role="status" className="muted">{shell(shareError)}</span>}
      {children}
    </div>
  )
}

// ---------- 语音输入：录音 → 16k 单声道 WAV（供后端 ASR 一句话识别）----------
function _writeStr(view: DataView, off: number, s: string) { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)) }

function pcmToWavBlob(pcm: Int16Array, rate: number): Blob {
  const buf = new ArrayBuffer(44 + pcm.length * 2)
  const view = new DataView(buf)
  _writeStr(view, 0, 'RIFF')
  view.setUint32(4, 36 + pcm.length * 2, true)
  _writeStr(view, 8, 'WAVE')
  _writeStr(view, 12, 'fmt ')
  view.setUint32(16, 16, true) // fmt chunk 长度
  view.setUint16(20, 1, true) // PCM
  view.setUint16(22, 1, true) // 单声道
  view.setUint32(24, rate, true)
  view.setUint32(28, rate * 2, true) // 字节率
  view.setUint16(32, 2, true) // 块对齐
  view.setUint16(34, 16, true) // 16bit
  _writeStr(view, 36, 'data')
  view.setUint32(40, pcm.length * 2, true)
  for (let i = 0; i < pcm.length; i++) view.setInt16(44 + i * 2, pcm[i], true)
  return new Blob([buf], { type: 'audio/wav' })
}

// 把录音 blob（webm/opus 或 mp4/aac）解码并重采样成 16k 单声道 WAV，最稳的 ASR 输入格式
async function blobToWav16k(blob: Blob): Promise<Blob> {
  const AudioCtx = window.AudioContext || (window as any).webkitAudioContext
  const ctx = new AudioCtx()
  try {
    const ab = await blob.arrayBuffer()
    const decoded = await ctx.decodeAudioData(ab)
    const targetRate = 16000
    const src = decoded.getChannelData(0) // 单声道（多声道取第一道）
    // Browser timers can run late in a background tab; cap the encoded duration too.
    const length = Math.max(1, Math.min(targetRate * 60, Math.round(src.length * targetRate / decoded.sampleRate)))
    const pcm = new Int16Array(length)
    for (let i = 0; i < length; i++) {
      const idx = i * decoded.sampleRate / targetRate
      const i0 = Math.floor(idx)
      const i1 = Math.min(i0 + 1, src.length - 1)
      const frac = idx - i0
      const s = src[i0] * (1 - frac) + src[i1] * frac // 线性插值
      pcm[i] = Math.max(-1, Math.min(1, s)) * 0x7fff
    }
    return pcmToWavBlob(pcm, targetRate)
  } finally {
    void ctx.close()
  }
}

// 生成队列消息 id：crypto.randomUUID 在非安全上下文（如局域网 IP 访问）不可用，给兜底
function uid() { return (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : Math.random().toString(36).slice(2) + Date.now().toString(36) }
function voiceAccountKey() {
  const account = getAccount()
  return JSON.stringify([account?.tenant_id || '', account?.id || ''])
}
function voiceErrorName(error: unknown): string {
  if (!error || typeof error !== 'object') return ''
  const name = (error as { name?: unknown }).name
  return typeof name === 'string' && [
    'NotAllowedError', 'PermissionDeniedError', 'NotFoundError', 'DevicesNotFoundError',
    'NotReadableError', 'TrackStartError', 'NotSupportedError', 'InvalidStateError',
  ].includes(name) ? name : ''
}
function voiceCaptureErrorMessage(error: unknown): string {
  const name = voiceErrorName(error)
  const retained = '原有文字草稿已保留，请重试。'
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') return `麦克风权限被拒绝（${name}），请在浏览器站点设置中允许麦克风；${retained}`
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') return `未检测到可用麦克风（${name}）；${retained}`
  if (name === 'NotReadableError' || name === 'TrackStartError') return `麦克风正被其他应用占用或无法读取（${name}）；${retained}`
  if (name === 'NotSupportedError') return `当前浏览器不支持所需的录音格式（${name}）；${retained}`
  return `浏览器无法初始化或启动录音器；${retained}`
}

type VoiceDraftState = VoiceDraftRecord

type ActiveVoiceOperation = VoiceContext & {
  availabilityKey: string
  originalText: string
  selectionStart: number
  selectionEnd: number
  chunks: Blob[]
  stream: MediaStream | null
  recorder: MediaRecorder | null
  controller: AbortController | null
}
const VOICE_RECORD_LIMIT_MS = 60_000

type ComposerUploadState = {
  id: number
  accountKey: string
  token: string
  draftEpoch: number
  conversationId: string | null
  project: string | null
  context: string
  name: string
  percent: number
}
const activeComposerUploads = new Map<number, ComposerUploadState>()
let composerUploadSerial = 0
const COMPOSER_UPLOAD_ACTIVITY_EVENT = 'dsh:composer-upload-activity'
function publishComposerUpload(state: ComposerUploadState | null, id: number) {
  const previous = activeComposerUploads.get(id)
  if (state) activeComposerUploads.set(id, state)
  else activeComposerUploads.delete(id)
  const affected = state || previous
  if (typeof window === 'undefined' || !affected) return
  const matching = Array.from(activeComposerUploads.values()).filter(upload =>
    upload.accountKey === affected.accountKey && upload.token === affected.token && upload.draftEpoch === affected.draftEpoch)
  const conversationIds = matching.some(upload => !upload.conversationId)
    ? []
    : [...new Set(matching.map(upload => upload.conversationId!))]
  window.dispatchEvent(new CustomEvent(COMPOSER_UPLOAD_ACTIVITY_EVENT, {detail: {
    accountKey: affected.accountKey,
    token: affected.token,
    draftEpoch: affected.draftEpoch,
    uploading: matching.length > 0,
    conversationIds,
  }}))
}

export function ChatView(props: Parameters<typeof ChatContent>[0]) {
  const refreshProfessionalBinding = async () => {
    const id = props.conversationId, token = getToken()
    if (!id || !token) throw new Error('当前专业会话不可用')
    const value = await jfetch(`${API}/conversations/${encodeURIComponent(id)}?status_only=true`, {cache:'no-store',signal:new AbortController().signal})
    const conversation = value?.conversation
    const binding = conversation?.professional_profile
    if (token !== getToken() || conversation?.id !== id || !binding) throw new Error('当前对话的专业绑定尚未读回；请刷新后重试')
    return binding
  }
  return <DocumentWorkspace conversationId={props.conversationId} conversationTitle={props.conversations?.find(item=>item.id===props.conversationId)?.name} projectName={props.projectName} professionalProfile={props.conversationId ? props.professionalProfile : null} workLabel={props.displayProfile?.label} refreshProfessionalBinding={refreshProfessionalBinding}><ChatContent {...props}/></DocumentWorkspace>
}
function ChatContent({ conversationId, project, projectName, onNewInProject, onCreateProject, onConversation, onChanged, onStatus, onRead, conversations, projects, onRestoreConv, professionalProfile, displayProfile, professionalPlan, draftScope, projectDraftGate, onCreateProfessionalConversation, onBuildUpdateSnapshot, mobile = false }: {
  conversationId: string | null
  project?: string | null
  projectName?: string | null
  onNewInProject?: (projectId: string) => void
  onCreateProject?: () => void
  onConversation: (id: string) => void
  onChanged: () => void | Promise<Array<{ id: string; professional_profile?: ProfessionalDialogueBinding | null }>>
  onStatus?: (id: string, status: string) => void
  onRead?: (id: string) => void
  conversations?: { id: string; name: string; status: string; archived?: boolean; project?: string | null; updated_at?: string; created_at?: string }[]
  projects?: { id: string; name: string; description: string; created_at: string }[]
  onRestoreConv?: (id: string) => void
  onBuildUpdateSnapshot?: (snapshot: BuildUpdateDraftSnapshot) => void
  professionalProfile?: ProfessionalDialogueBinding | null
  displayProfile?: Pick<ProfessionalDialogueBinding, 'label' | 'title_prefix'> | null
  professionalPlan?: (refreshKey: string | undefined) => React.ReactNode
  draftScope?: string
  projectDraftGate?: { failed: boolean; retry: () => void }
  onCreateProfessionalConversation?: () => Promise<{id:string;project?:string|null;professional_profile?:ProfessionalDialogueBinding|null} | undefined>
  mobile?: boolean
}) {
  const chatText = useShellMessages()
  const mobileText = useMobileMessages()
  const [messages, setMessages] = useState<Msg[]>([])
  useEffect(() => {
    updateShellOverlayContext({
      source: conversationId ? { conversation_id: conversationId } : undefined,
      location: { route: 'conversation', title: '对话' },
    })
  }, [conversationId])
  const executionMode = useConversationExecutionMode(jfetch, conversationId)
  const modelScope = useModelRequestScope(jfetch)
  const [temporaryModel, saveConversationModel, modelPreferenceError] = useScopedUiPreference({...getAccount(),conversation_id:conversationId}, 'conversation_model')
  const rememberModel = (model: string) => {
    if (!modelScope.current()) return
    const saved = saveConversationModel(model)
    if (!saved.ok) { setError(saved.error); return }
    const preferred = writeUiPreference(getAccount(), 'conversation_model', model)
    if (!preferred.ok) setError(`当前会话选择已保存；新会话模型未保存：${preferred.error}`)
  }
  const [enterBehavior] = useScopedUiPreference(getAccount(), 'enter_behavior')
  const [predictionEnabled] = useScopedUiPreference(getAccount(), 'composer_prediction')
  const [predictionSource,setPredictionSource] = useState<{conversationId:string;runId:string;owner:string}|null>(null)
  const [composerComposing,setComposerComposing] = useState(false)
  const draftStorageScope = !conversationId && draftScope ? draftScope : project
  const [input, setInput, assignDraftConversationId, detachTextDraft, readBoundTextDraft] = useConversationDraft(getAccount(), conversationId, draftStorageScope)
  const [mobileInputMode, setMobileInputMode] = useState<MobileInputMode>('text')
  const inputRef = useRef(input)
  inputRef.current = input
  const setComposerInput = (next: string | ((current: string) => string)) => {
    const value = typeof next === 'function' ? next(inputRef.current) : next
    inputRef.current = value
    setInput(value)
  }
  // 输入框随内容自动增高：先重置回 auto 让 CSS min-height 决定默认高，再按内容撑高到上限。
  const composerRef = useRef<HTMLTextAreaElement>(null)
  const composerSelectionRef = useRef({ start: input.length, end: input.length })
  const rememberComposerSelection = (element: HTMLTextAreaElement) => {
    composerSelectionRef.current = { start: element.selectionStart, end: element.selectionEnd }
  }
  const pendingCursorRef = useRef<number | null>(null)
  const COMPOSER_MAX_H = 160
  useEffect(() => {
    const el = composerRef.current
    if (!el) return
    el.style.height = 'auto'
    if (!professionalProfile || el.value) {
      el.style.height = Math.min(el.scrollHeight, COMPOSER_MAX_H) + 'px'
    }
    if (mobile && mobileInputMode === 'text') {
      const { start, end } = composerSelectionRef.current
      el.setSelectionRange(Math.min(start, el.value.length), Math.min(end, el.value.length))
    }
    // R2-05：+ 入口触发符插入后恢复焦点与光标
    if (pendingCursorRef.current != null) {
      el.focus()
      const p = pendingCursorRef.current
      el.setSelectionRange(p, p)
      composerSelectionRef.current = { start: p, end: p }
      pendingCursorRef.current = null
    }
  }, [input, messages.length, mobile, mobileInputMode, !!professionalProfile])
  const [busy, setBusy] = useState(false)
  const [stopRequested, setStopRequested] = useState(false)
  const stopRequestedRef = useRef(false)
  const stopControlRunRef = useRef<string | null>(null)
  const stopIntentRef = useRef(false)
  // 插话排队：助手忙时继续发送 → 进队列，可编辑/删除/插话，当前回答完成后按序执行
  // 刷新恢复：按账号+会话隔离持久化到 localStorage，不自动重复发送
  // R9修复：conversationId 变化时先保存旧队列到旧key，再从新key加载，防止串会话
  const acctRef = useRef(getAccount())
  const makeQueueKey = (cid: string | null | undefined) => {
    const acct = acctRef.current
    return `dsh_queue_${acct?.tenant_id || ''}_${acct?.id || ''}_${cid || (draftScope ? '__new__:'+draftScope : '__new__')}`
  }
  const prevConvIdRef = useRef(conversationId)
  const [queue, setQueue] = useState<SendItem[]>(() => {
    try {
      const raw = localStorage.getItem(makeQueueKey(conversationId))
      if (!raw) return []
      const parsed = JSON.parse(raw)
      return Array.isArray(parsed) && parsed.every((x: any) => x && typeof x.id === 'string' && typeof x.text === 'string') ? parsed : []
    } catch { return [] }
  })
  const queueRef = useRef<SendItem[]>([])
  queueRef.current = queue
  // 切换会话时：保存旧队列→加载新队列；新会话获得真实ID时迁移队列
  useEffect(() => {
    const prevId = prevConvIdRef.current
    const curId = conversationId
    if (prevId === curId) return
    // 新会话获得真实ID：将 __new__ key 的队列迁移到真实 key
    if (!prevId && curId) {
      const oldKey = makeQueueKey(null)
      const newKey = makeQueueKey(curId)
      try {
        const raw = localStorage.getItem(oldKey)
        if (raw) {
          const parsed = JSON.parse(raw)
          if (Array.isArray(parsed) && parsed.length > 0) {
            localStorage.setItem(newKey, raw)
            queueRef.current = parsed
            setQueue(parsed)
          }
          localStorage.removeItem(oldKey)
        }
      } catch { /* ignore */ }
      prevConvIdRef.current = curId
      return
    }
    // 保存旧队列到旧key
    const oldKey = makeQueueKey(prevId)
    const oldQueue = queueRef.current
    try {
      if (oldQueue.length > 0) localStorage.setItem(oldKey, JSON.stringify(oldQueue))
      else localStorage.removeItem(oldKey)
    } catch { /* ignore */ }
    // 从新key加载
    const newKey = makeQueueKey(curId)
    let loaded: SendItem[] = []
    try {
      const raw = localStorage.getItem(newKey)
      if (raw) {
        const parsed = JSON.parse(raw)
        if (Array.isArray(parsed) && parsed.every((x: any) => x && typeof x.id === 'string' && typeof x.text === 'string')) {
          loaded = parsed
        }
      }
    } catch { /* corrupted data, start empty */ }
    queueRef.current = loaded
    setQueue(loaded)
    prevConvIdRef.current = curId
  }, [conversationId])
  // 持久化当前队列（仅写入当前会话的key）
  const currentKeyRef = useRef(makeQueueKey(conversationId))
  currentKeyRef.current = makeQueueKey(conversationId)
  useEffect(() => {
    try {
      const key = currentKeyRef.current
      if (queue.length > 0) localStorage.setItem(key, JSON.stringify(queue))
      else localStorage.removeItem(key)
    } catch { /* ignore quota errors */ }
  }, [queue])
  const pushQueue = (item: SendItem) => { const next = [...queueRef.current, item]; queueRef.current = next; setQueue(next) }
  const shiftQueue = () => { const [head, ...rest] = queueRef.current; queueRef.current = rest; setQueue(rest); return head }
  const removeQueue = (id: string) => { const next = queueRef.current.filter((x) => x.id !== id); queueRef.current = next; setQueue(next) }
  const [editingQueueId, setEditingQueueId] = useState<string | null>(null)
  const [editQueueText, setEditQueueText] = useState('')
  // 语音输入（方案 A：浏览器 Web Speech API，Chrome 不调用、直接提示用 Edge/Safari）
  const [listening, setListening] = useState(false)
  const [voiceProcessing, setVoiceProcessing] = useState(false)
  const [voiceFeedback, setVoiceFeedback] = useState('')
  const [voiceDraft, setVoiceDraft] = useState<VoiceDraftState | null>(null)
  const voiceDraftsRef = useRef(new Map<string, VoiceDraftState>())
  const voiceSerialRef = useRef(0)
  const voiceAvailability = useVoiceAvailability()
  const voiceStartRef = useRef<{id:number;identity:string}|null>(null)
  const voiceOperationRef = useRef<ActiveVoiceOperation | null>(null)
  const cancelVoiceRef = useRef<(message?: string) => void>(() => {})
  const voiceAccountKeyValue = voiceAccountKey()
  const voiceTokenValue = getToken()
  const voiceKey = voiceDraftKey(voiceAccountKeyValue, conversationId, project)
  const previousVoiceKeyRef = useRef(voiceKey)
  const currentVoiceContextRef = useRef({ accountKey: voiceAccountKeyValue, token: voiceTokenValue, conversationId, project: project || null })
  currentVoiceContextRef.current = { accountKey: voiceAccountKeyValue, token: voiceTokenValue, conversationId, project: project || null }
  // 录音（方案 B：MediaRecorder 录音 → 16k WAV → 后端阿里云 ASR）
  const recorderRef = useRef<MediaRecorder | null>(null)
  const voiceLimitTimerRef = useRef<number | null>(null)
  // 处理中状态持续展示；已结束的提示 6 秒后收起。
  useEffect(() => {
    if (!voiceFeedback || voiceProcessing) return
    const t = window.setTimeout(() => setVoiceFeedback(''), 6000)
    return () => window.clearTimeout(t)
  }, [voiceFeedback, voiceProcessing])
  const [error, setError] = useState('')
  const [historyLoading, setHistoryLoading] = useState(!!conversationId)
  const [historyRetry, setHistoryRetry] = useState(0)
  const [historyLoadFailed, setHistoryLoadFailed] = useState(false)
  const historyTargetRef = useRef<string | null>(null)
  const [loadedHistoryId, setLoadedHistoryId] = useState<string | null>(null)
  const [totalDurationMs, setTotalDurationMs] = useState(0)  // 当前会话累计运行时长
  const [runState, setRunState] = useState<{ status: string; elapsed: number } | null>(null)
  const timerRef = useRef<number | null>(null)
  const convIdRef = useRef(conversationId)
  convIdRef.current = conversationId
  const terminalIdRef = useRef(getConversationTerminalId())
  const accountControlKey = JSON.stringify([getAccount()?.tenant_id || '', getAccount()?.id || ''])
  const accountControlKeyRef = useRef(accountControlKey)
  accountControlKeyRef.current = accountControlKey
  if (activeConversationControlOwnerKey !== accountControlKey || activeConversationControlEpoch !== conversationControlEpoch()) {
    if(activeConversationControlOwnerKey && activeConversationControlOwnerKey!==accountControlKey)clearOriginalTurnControls()
    activeConversationControlEpoch=conversationControlEpoch()
    activeConversationControlTokens.clear()
    activeConversationControlOwnerKey = accountControlKey
  }
  const [turnLock, setTurnLock] = useState<ConversationTurnLock | null>(null)
  const [turnLockConversationId, setTurnLockConversationId] = useState<string | null>(conversationId)
  const [turnLockAccountKey, setTurnLockAccountKey] = useState(accountControlKey)
  const peerBusyTransitionRef = useRef<{ key: string; busy: boolean } | null>(null)
  const completionWatchRef = useRef(createCompletionWatch())
  const completionReadStateRef = useRef({historyLoading})
  completionReadStateRef.current = {historyLoading}
  const setTurnLockForConversation = (cid: string, next: ConversationTurnLock, source: 'history' | 'status' = 'history') => {
    if (convIdRef.current !== cid || accountControlKeyRef.current !== accountControlKey) return
    // An idle snapshot may have been sampled before this POST acquired its lock.
    // The connected local stream remains authoritative until it settles or detaches.
    if (!next.busy && streamingRef.current && runConversationRef.current === cid) return
    const tracked = activeConversationControlTokens.get(cid)
    if (!next.busy && tracked?.accepted) {
      activeConversationControlTokens.delete(cid)
      clearOriginalTurnControl(accountControlKey,terminalIdRef.current,cid)
    }
    const transitionKey = JSON.stringify([accountControlKey, cid])
    const wasPeerBusy = peerBusyTransitionRef.current?.key === transitionKey && peerBusyTransitionRef.current.busy
    const isPeerBusy = isConversationBusyForThisTab(next, terminalIdRef.current, hasAcceptedTurnControl(cid))
    peerBusyTransitionRef.current = { key: transitionKey, busy: isPeerBusy }
    setTurnLock(next)
    setTurnLockConversationId(cid)
    setTurnLockAccountKey(accountControlKey)
    if (source === 'status' && wasPeerBusy && !isPeerBusy && !(streamingRef.current && runConversationRef.current === cid)) {
      setHistoryRetry(value => value + 1)
    }
  }
  const hasAcceptedTurnControl = (cid: string | null | undefined) => !!(cid && activeConversationControlTokens.get(cid)?.accepted)
  const peerTurnBusy = turnLockAccountKey === accountControlKey && turnLockConversationId === conversationId && isConversationBusyForThisTab(turnLock, terminalIdRef.current, hasAcceptedTurnControl(conversationId))
  const peerTurnMessage = conversationBusyMessage(turnLock, terminalIdRef.current)
  const streamingRef = useRef(false)
  const detachRunDraftRef = useRef<(() => void) | null>(null)
  const localTurnRevisionRef = useRef(0)
  const abortRef = useRef<AbortController | null>(null)
  const interruptRef = useRef(false)
  const activeRunRef = useRef<string | null>(null)
  const runConversationRef = useRef<string | null | undefined>(undefined)
  useEffect(() => () => {
    // An accepted first send owns its captured callbacks, not a subsequent
    // draft opened in the same project while the server is assigning its ID.
    if (streamingRef.current) detachRunDraftRef.current?.()
    // Leaving this view detaches UI updates; it is not a request to stop the task.
    abortRef.current = null
    cancelVoiceRef.current('')
    if (timerRef.current) window.clearInterval(timerRef.current)
  }, [])
  const scrollRef = useRef<HTMLDivElement>(null)
  const scrollId = useId()
  const [showJumpBottom, setShowJumpBottom] = useState(false)
  // 消息变化（发消息 / 流式回复）时自动滚动到底部，最新消息始终可见
  useEffect(() => {
    const el = scrollRef.current
    if (el) {
      // 仅在用户未手动上滚时自动跟随；上滚后显示跳转按钮
      const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80
      if (atBottom || !showJumpBottom) el.scrollTop = el.scrollHeight
    }
  }, [messages])
  // 监听滚动：距底部 >120px 时显示跳转按钮
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const onScroll = () => {
      const dist = el.scrollHeight - el.scrollTop - el.clientHeight
      setShowJumpBottom(dist > 120)
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    return () => el.removeEventListener('scroll', onScroll)
  }, [])
  const jumpToBottom = () => {
    const el = scrollRef.current
    if (el) { el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' }); setShowJumpBottom(false) }
  }
  const [files, setFiles] = useState<any[]>([])
  const [dialogueCfg, setDialogueCfg] = useState<Record<string, any>>({})
  // 输入触发候选：@ 引用最近文件 / / 选择已发布能力或专业资源（对齐 DSH input-trigger）
  const [mention, setMention] = useState<{ q: string; idx: number; start: number; end: number } | null>(null)
  const [slash, setSlash] = useState<{ q: string; idx: number; start: number; end: number; scope?: 'assets' } | null>(null)
  const slashScopeRef = useRef<{ scope?: 'assets'; start: number } | null>(null)
  const [chatAssets, setChatAssets] = useState<any[]>([])
  const [chatShortcuts, setChatShortcuts] = useState<Set<string>>(new Set())
  const [folders, setFolders] = useState<any[]>([])
  const [fileLoad, setFileLoad] = useState<'loading' | 'ready' | 'error'>('loading')
  const [assetLoad, setAssetLoad] = useState<'loading' | 'ready' | 'error'>('loading')
  const loadComposerFiles = async () => {
    setFileLoad('loading')
    try {
      const [records, directories] = await Promise.all([jfetch(`${API}/files?filter=all`), jfetch(`${API}/folders`)])
      setFiles(records); setFolders(directories); setFileLoad('ready')
    } catch { setFileLoad('error') }
  }
  const loadComposerAssets = async () => {
    setAssetLoad('loading')
    setChatShortcuts(new Set())
    setChatAssets([])
    try {
      const [eligible, picked] = await Promise.all([jfetch(`${API}/me/chat-assets`), jfetch(`${API}/me/asset-mounts`)])
      if (!Array.isArray(eligible?.available) || !Array.isArray(picked?.mounted)) throw new Error('会话能力响应异常')
      setChatAssets(eligible.available)
      setChatShortcuts(new Set(picked.mounted.map((x: any) => `${x.asset_type}:${x.asset_id}`)))
      setAssetLoad('ready')
    } catch { setAssetLoad('error') }
  }
  // 显式选择（CC-01/02）：selection = 单个会话指令/能力/资源；fileSels = 文件（可多选按 ID 去重）
  const [selection, setSelection] = useState<{ type: string; id: string; label: string } | null>(null)
  const [fileSels, setFileSels, assignDraftFilesConversationId, detachFileDraft, readBoundFileDraft] = useConversationDraftFiles(getAccount(), conversationId, draftStorageScope)
  const [, refreshDraftRecovery] = useState(0)
  useEffect(() => {
    const refresh = () => refreshDraftRecovery(version => version + 1)
    window.addEventListener(DRAFT_RECOVERY_EVENT, refresh)
    return () => window.removeEventListener(DRAFT_RECOVERY_EVENT, refresh)
  }, [])
  const recoverableDrafts = !conversationId && draftStorageScope ? rejectedDrafts(getAccount(), draftStorageScope) : []
  const [plan, setPlan] = useState(false)
  const [goal, setGoal] = useState('')
  const [goalRunning, setGoalRunning] = useState(false)
  const applyNativeState = (state: any) => {
    if (!state || state.available === false) return
    setPlan(state.plan?.pending ?? state.plan?.active ?? false)
    setGoal(state.goal && state.goal.phase !== 'complete' ? state.goal.objective : '')
    setGoalRunning(state.goal?.phase === 'active' && state.goal?.activation === 'armed')
  }
  const [plusOpen, setPlusOpen] = useState(false)
  const plusBtnRef = useRef<HTMLButtonElement>(null)
  const plusMenuRef = useRef<HTMLDivElement>(null)
  const [plusPos, setPlusPos] = useState<{ left: number; top: number; up: boolean } | null>(null)
  useEffect(() => {
    if (!plusOpen) return
    const position = () => {
      const rect = plusBtnRef.current?.getBoundingClientRect()
      if (!rect) return
      const menuH = plusMenuRef.current?.offsetHeight || 320
      const menuW = plusMenuRef.current?.offsetWidth || 190
      const down = window.innerHeight - rect.bottom >= menuH + 12
      setPlusPos({ left: Math.max(8, Math.min(rect.left, window.innerWidth - menuW - 8)), top: Math.max(8, down ? rect.bottom + 6 : rect.top - menuH - 6), up: !down })
    }
    position()
    const frame = requestAnimationFrame(() => { position(); plusMenuRef.current?.querySelector<HTMLButtonElement>('button')?.focus() })
    window.addEventListener('resize', position)
    return () => { cancelAnimationFrame(frame); window.removeEventListener('resize', position) }
  }, [plusOpen])
  useEffect(() => { if (peerTurnBusy) setPlusOpen(false) }, [peerTurnBusy])
  // 点击外部关闭 plus-menu（排除 + 按钮和菜单内部，避免点击菜单项时先被移除导致项 onClick 不触发）
  useEffect(() => {
    if (!plusOpen) return
    const close = (e: MouseEvent) => {
      const t = e.target as Node
      if (plusBtnRef.current?.contains(t)) return
      const inPlusMenu = (t as Element).closest?.('.plus-menu')
      if (inPlusMenu) return
      setPlusOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [plusOpen])
  const folderName = (fid?: string) => {
    const names: string[] = [], seen = new Set<string>()
    while (fid && !seen.has(fid)) {
      seen.add(fid)
      const folder = folders.find(x => x.id === fid)
      if (!folder) break
      names.unshift(folder.name); fid = folder.parent_id
    }
    return names.join(' / ')
  }
  const [dragOver, setDragOver] = useState(false)
  const dragDepth = useRef(0)
  // 窄窗检测：用于内联样式避让汉堡按钮（index.css 只读）
  const [isNarrow, setIsNarrow] = useState(() => typeof window !== 'undefined' && window.innerWidth <= 760)
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 760px)')
    const handler = () => setIsNarrow(mq.matches)
    mq.addEventListener('change', handler)
    return () => mq.removeEventListener('change', handler)
  }, [])
  const attachInput = useRef<HTMLInputElement>(null)
  const cameraInput = useRef<HTMLInputElement>(null)  // 移动端拍照（capture 直接唤起相机）
  const photoInput = useRef<HTMLInputElement>(null)
  const buildUpdateAccountKey = conversationDraftOwnerKey(getAccount())
  const uploadContext = JSON.stringify([buildUpdateAccountKey, getToken(), conversationDraftEpoch(getAccount()), conversationId, project || null])
  const uploadContextRef = useRef(uploadContext); uploadContextRef.current = uploadContext
  const [uploadActivityRevision, setUploadActivityRevision] = useState(0)
  useEffect(() => {
    const refresh = () => setUploadActivityRevision(value => value + 1)
    window.addEventListener(COMPOSER_UPLOAD_ACTIVITY_EVENT, refresh)
    return () => window.removeEventListener(COMPOSER_UPLOAD_ACTIVITY_EVENT, refresh)
  }, [])
  const accountUploadStates = Array.from(activeComposerUploads.values()).filter(upload =>
    upload.accountKey === buildUpdateAccountKey && upload.token === getToken() && upload.draftEpoch === conversationDraftEpoch(getAccount()))
  const currentUploads = accountUploadStates.filter(upload => upload.context === uploadContext)
  const uploading = currentUploads[currentUploads.length - 1] || null
  const currentDraftHasActiveUpload = () => {
    const liveAccount = getAccount()
    const accountKey = conversationDraftOwnerKey(liveAccount)
    const token = getToken()
    const draftEpoch = conversationDraftEpoch(liveAccount)
    const context = JSON.stringify([accountKey, token, draftEpoch, conversationId, project || null])
    return Array.from(activeComposerUploads.values()).some(upload =>
      upload.accountKey === accountKey && upload.token === token && upload.draftEpoch === draftEpoch && upload.context === context)
  }
  useLayoutEffect(() => {
    onBuildUpdateSnapshot?.({
      accountKey: buildUpdateAccountKey,
      conversationId,
      project: project || null,
      text: input,
      fileRefs: fileSels.map(file => ({ id: file.id, name: file.name, ...(file.folder ? { folder: file.folder } : {}) })),
      activity: {
        recording: listening || voiceProcessing,
        uploading: accountUploadStates.length > 0,
        uploadingConversationIds: accountUploadStates.some(upload => !upload.conversationId)
          ? []
          : [...new Set(accountUploadStates.map(upload => upload.conversationId!))],
        sending: busy || stopRequested || !!activeRunRef.current,
        restoring: historyLoading,
        queued: queue.length > 0,
        pendingSelection: !!selection,
      },
    })
  }, [onBuildUpdateSnapshot, buildUpdateAccountKey, uploadContext, conversationId, project, input, fileSels, listening, voiceProcessing, uploadActivityRevision, busy, stopRequested, historyLoading, queue.length, selection])
  const addFileSel = (rec: any) => setFileSels((s) => (s.some((x) => x.id === rec.id) ? s : [...s, { id: rec.id, name: rec.name, folder: folderName(rec.folder_id) }]))
  const resourcePicker = useResourcePicker()
  const pickerRequest = useRef<AbortController | null>(null)
  useLayoutEffect(() => () => {
    pickerRequest.current?.abort()
    pickerRequest.current = null
  }, [uploadContext])
  const selectPersonalSpaceFile = async () => {
    if (peerTurnBusy || pickerRequest.current) return
    setPlusOpen(false)
    plusBtnRef.current?.focus({preventScroll: true})
    const controller = new AbortController()
    pickerRequest.current = controller
    const source = uploadContext
    const stillCurrent = () => !controller.signal.aborted && source === uploadContextRef.current &&
      source === JSON.stringify([conversationDraftOwnerKey(getAccount()), getToken(), conversationDraftEpoch(getAccount()), conversationId, project || null])
    try {
      const selected = await resourcePicker.open({provider: 'resource-library', mode: 'file'}, controller.signal)
      if (selected?.id && stillCurrent()) {
        addFileSel(selected)
        composerRef.current?.focus({preventScroll: true})
      }
    } catch (error) {
      if (stillCurrent()) setError(error instanceof Error ? error.message : '个人空间文件选择不可用，请重试。')
    } finally {
      if (pickerRequest.current === controller) pickerRequest.current = null
    }
  }
  const excelUpload=useExcelUploadChoice(uploadContext)
  const attachLocal = async (f: File) => {
    if (peerTurnBusy) { setError(peerTurnMessage); return false }
    if (/^video\//i.test(f.type) || /\.(mp4|m4v|mov|webm|mkv|avi|wmv|mpg|mpeg|mpe|3gp|3g2|flv|ogv|mts|m2ts|vob|mxf|asf|rm|rmvb)$/i.test(f.name)) {
      setError('不支持此模式'); return false
    }
    const context=uploadContextRef.current
    const sourceAccount = getAccount()
    const sourceAccountKey = conversationDraftOwnerKey(sourceAccount)
    const sourceToken = getToken()
    const sourceDraftEpoch = conversationDraftEpoch(sourceAccount)
    const sourceConversationId = conversationId
    const sourceProject = project || null
    const choice=await excelUpload.choose(f)
    if(!choice || context!==uploadContextRef.current || sourceAccountKey!==conversationDraftOwnerKey(getAccount()) || sourceToken!==getToken() || sourceDraftEpoch!==conversationDraftEpoch(getAccount())) return false
    // 用 XHR 上传以拿进度（fetch 不支持 upload.onprogress）；大文件（扫描 PDF 可达 10MB）慢网下需要可见进度
    return await new Promise<boolean>((resolve) => {
      const xhr = new XMLHttpRequest()
      const uploadId = ++composerUploadSerial
      xhr.open('POST', uploadUrl(API,choice))
      xhr.setRequestHeader('Authorization', 'Bearer ' + sourceToken)
      if (context === uploadContextRef.current) setError('')
      publishComposerUpload({id: uploadId, accountKey: sourceAccountKey, token: sourceToken, draftEpoch: sourceDraftEpoch, conversationId: sourceConversationId, project: sourceProject, context, name: f.name, percent: 0}, uploadId)
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && e.total > 0) {
          const active = activeComposerUploads.get(uploadId)
          if (active) publishComposerUpload({...active, percent: Math.min(99, Math.round((e.loaded / e.total) * 100))}, uploadId)
        }
      }
      xhr.onload = () => {
        try {
          const rec = JSON.parse(xhr.responseText)
          if (xhr.status >= 200 && xhr.status < 300) {
            const liveAccount = getAccount()
            if (sourceAccountKey !== conversationDraftOwnerKey(liveAccount) || sourceToken !== getToken() || sourceDraftEpoch !== conversationDraftEpoch(liveAccount)) { resolve(false); return }
            addFileSel(rec); onChanged()
            void loadComposerFiles()
            if (context === uploadContextRef.current) composerRef.current?.focus()
            resolve(true)
          } else {
            if (context === uploadContextRef.current && sourceAccountKey === conversationDraftOwnerKey(getAccount()) && sourceToken === getToken() && sourceDraftEpoch === conversationDraftEpoch(getAccount())) {
              setError(rec?.detail === peerTurnMessage ? peerTurnMessage : `「${f.name}」添加失败：${rec?.detail || `HTTP ${xhr.status}`}`)
            }
            resolve(false)
          }
        } catch {
          if (context === uploadContextRef.current && sourceAccountKey === conversationDraftOwnerKey(getAccount()) && sourceToken === getToken() && sourceDraftEpoch === conversationDraftEpoch(getAccount())) setError(`「${f.name}」添加失败：请重试`)
          resolve(false)
        } finally {
          // Keep the source conversation protected until its draft reference is queued.
          publishComposerUpload(null, uploadId)
        }
      }
      xhr.onerror = () => {
        publishComposerUpload(null, uploadId)
        if (context === uploadContextRef.current && sourceAccountKey === conversationDraftOwnerKey(getAccount()) && sourceToken === getToken() && sourceDraftEpoch === conversationDraftEpoch(getAccount())) setError(`「${f.name}」添加失败：网络错误，请重试`)
        resolve(false)
      }
      const fd = new FormData(); fd.append('file', f)
      if (conversationId) fd.append('conversation_id', conversationId)
      fd.append('terminal_id', terminalIdRef.current)
      xhr.send(fd)
    })
  }
  const screenshot=useComposerScreenshot({contextKey:uploadContext,onAttach:attachLocal,onError:setError,disabled:peerTurnBusy})
  // 拖拽添加：进入/离开用计数防子元素抖动；与文件选择共用格式检查，OCR 由后端 @引用 链路处理。
  const onComposerDragEnter = (e: React.DragEvent) => { e.preventDefault(); if (projectDraftGate) return; dragDepth.current += 1; setDragOver(true) }
  const onComposerDragLeave = (e: React.DragEvent) => { e.preventDefault(); dragDepth.current -= 1; if (dragDepth.current <= 0) { dragDepth.current = 0; setDragOver(false) } }
  const onComposerDragOver = (e: React.DragEvent) => { e.preventDefault() }
  const onComposerDrop = (e: React.DragEvent) => {
    e.preventDefault(); dragDepth.current = 0; setDragOver(false)
    if (projectDraftGate) return
    if (peerTurnBusy) { setError(peerTurnMessage); return }
    const list = e.dataTransfer?.files
    console.log('[拖拽] 文件数:', list?.length, '| dataTransfer 类型:', e.dataTransfer?.types)
    if (!list || !list.length) {
      setError('没有识别到拖入的文件，请直接拖拽文件本身（从文件夹拖，不是从网页里拖）')
      return
    }
    void (async()=>{for(const f of Array.from(list)){if(!await attachLocal(f))break}})()
  }
  // 打开文件预览：带鉴权 fetch 成 blob 再开新页（window.open 不带 Authorization，接口已按租户鉴权）
  const openDocument = useDocumentOpen()
  const answerScopeKey = JSON.stringify([accountControlKey, conversationId, draftStorageScope])
  const completionFiles = useCompletionFiles(JSON.stringify([accountControlKey,conversationId,professionalProfile?.profile_id,
    professionalProfile?.provider,professionalProfile?.platform_project_id]),professionalProfile?.provider,messages)
  const answerContext = useRef({ scopeKey: answerScopeKey, messages })
  answerContext.current = { scopeKey: answerScopeKey, messages }
  const quoteAnswer = (quote: AnswerQuote) => {
    const current = answerContext.current
    const source = current.messages.find(message => message.role === 'assistant' && message.id === quote.messageId)
    if (quote.scopeKey !== current.scopeKey || source?.role !== 'assistant'
      || ![source.answer, source.output?.answer, retainedConversationText(source.answer || '', source.output?.failure)].includes(quote.answer)) return
    setMobileInputMode('text')
    setComposerInput(draft => {
      const next = appendAnswerQuote(draft, quote)
      pendingCursorRef.current = next.length
      return next
    })
    composerRef.current?.focus()
  }
  const renderAnswer = (message: Extract<Msg, { role: 'assistant' }>, index: number, text = message.answer || '') => {
    const file = message.id && completionFiles.renderer && message.answer === text
      ? completionFiles.byMessage.get(message.id) : undefined
    const answer = <ConversationAnswer key={`${answerScopeKey}:${message.id || index}`} scopeKey={answerScopeKey} messageId={message.id}
      answer={file ? file.body : text} gfm={dialogueCfg.markdown?.gfm !== false} selectable={index < messages.length - 1 || (!busy && !peerTurnBusy)} onQuote={quoteAnswer}/>
    return file && completionFiles.renderer ? <>{answer}<CompletionFileAttachment key={file.messageId+file.fileRef} file={file} render={completionFiles.renderer}/></> : answer
  }
  const openFilePreview = async (fid: string) => {
    openDocument?.({id:fid,name:files.find((f:any)=>f.id===fid)?.name || '文件'})
  }
  // 用户消息渲染：@个人空间文件 → 可点开的文件 chip（点击打开预览）
  const renderUserText = (text: string) => {
    const parts = text.split(/(\[引用的回答\]\(#answer-[^)\s]+\)|@[^\s@]+)/g)
    return parts.map((p, i) => {
      const reference = /^\[引用的回答\]\(#answer-([^)\s]+)\)$/.exec(p)
      if (reference) {
        let messageId = ''
        try { messageId = decodeURIComponent(reference[1]) } catch { /* Keep malformed references as text. */ }
        if (messageId && messages.some(message => message.role === 'assistant' && message.id === messageId)) {
          return <button key={i} type="button" className="mention-chip" aria-label="查看引用的回答" onClick={() => {
            const target = document.getElementById(`answer-${encodeURIComponent(messageId)}`)
            if (!target) return
            target.scrollIntoView({ block: 'center', behavior: 'auto' })
            target.focus({ preventScroll: true })
          }}>引用的回答 ↗</button>
        }
      }
      if (!p.startsWith('@')) return <span key={i}>{p}</span>
      const name = p.slice(1)
      const f = files.find((x: any) => x.name === name)
      return f ? (
        <span key={i} className="mention-chip" title="点击打开文件" onClick={(e) => { e.stopPropagation(); void openFilePreview(f.id) }}>@{name}</span>
      ) : <span key={i} className="mention">{p}</span>
    })
  }
  // 拖拽文件到浏览器时，阻止浏览器默认「打开 PDF/图片」——否则 drop 事件被吃掉，拖拽上传不生效
  useEffect(() => {
    const prevent = (e: Event) => { e.preventDefault() }
    document.addEventListener('dragover', prevent)
    document.addEventListener('drop', prevent)
    return () => {
      document.removeEventListener('dragover', prevent)
      document.removeEventListener('drop', prevent)
    }
  }, [])
  useEffect(() => {
    void loadComposerFiles()
    void loadComposerAssets()
    const refresh = () => void loadComposerAssets()
    window.addEventListener('conversation-shortcuts-changed', refresh)
    // 对话插件配置（后台「插件配置」页维护），驱动工具树 / Markdown 渲染
    const configOwner = getToken()
    let activeConfigRead = true
    jfetch(`${API}/dialogue-plugins`).then((d: any[]) => {
      if (!activeConfigRead || getToken() !== configOwner) return
      if (!Array.isArray(d)) throw new Error('配置响应格式不正确')
      const map: Record<string, any> = {}
      d.forEach((p) => { map[p.plugin_type] = p.config })
      setDialogueCfg(map)
      // configuration_ready 是三态：true=就绪、false=确定未就绪、null=后端无观测。
      // null 时使用内置默认值是正常状态，不能当成失败提示用户。
      const inactive = d.filter(p => Object.prototype.hasOwnProperty.call(p, 'configuration_ready')
        ? p.configuration_ready === false
        : p.state && p.state !== 'ready')
      if (inactive.length) setError('部分对话配置尚未就绪，已使用内置默认值：' + inactive.map(p => p.label || p.plugin_type).join('、'))
    }).catch(e => {
      if (activeConfigRead && getToken() === configOwner) setError('对话显示配置读取失败，当前使用内置默认值：' + String(e))
    })
    return () => {
      activeConfigRead = false
      window.removeEventListener('conversation-shortcuts-changed', refresh)
    }
  }, [])

  useEffect(() => {
    const changingConversation = historyTargetRef.current !== conversationId
    historyTargetRef.current = conversationId
    // Track the assigned ID even when preserving the live first turn, so
    // deleting it later still counts as navigation back to an empty conversation.
    if (streamingRef.current && runConversationRef.current === conversationId) return
    setMention(null); setSlash(null); setPlusOpen(false); slashScopeRef.current = null
    if (changingConversation) {
      setSelection(null); setPlan(false); setGoal('')
      setMessages([]); setTotalDurationMs(0)
    }
    setHistoryLoading(!!conversationId); setHistoryLoadFailed(false)
    setError(''); setRunState(null)
    if (streamingRef.current) {
      detachRunDraftRef.current?.()
      abortRef.current = null; activeRunRef.current = null; streamingRef.current = false
      setBusy(false); setRunState(null); stopRequestedRef.current = false; setStopRequested(false)
      if (timerRef.current) { window.clearInterval(timerRef.current); timerRef.current = null }
    }
    activeRunRef.current = null; setBusy(false); stopRequestedRef.current = false; setStopRequested(false)
    if (timerRef.current) {window.clearInterval(timerRef.current);timerRef.current=null}
    if (!conversationId) return
    let cancelled = false
    const historyAbort = new AbortController()
    let pollTimer: ReturnType<typeof setTimeout> | undefined
    // 阶段3：刷新会话时回取真实轨迹（决定账 #42 前后台同源），不再统一构造「已完成」。
    // 新记录用 run_id 关联，避免重复问题串轨迹；旧记录仅回退文本匹配。
    const loadHistory = () => {
      if (cancelled || (streamingRef.current && runConversationRef.current === conversationId)) return
      const completionScope = JSON.stringify([accountControlKey, conversationId])
      const completionWatermark = completionWatchRef.current.watermark(completionScope)
      const loadRevision = ++localTurnRevisionRef.current
      const isCurrentLoad = () => !cancelled && localTurnRevisionRef.current === loadRevision
      return Promise.all([
      readConversationHistory(`${API}/conversations/${conversationId}`, historyAbort.signal),
      fetch(`${API}/chat/traces/${conversationId}`, {signal: historyAbort.signal}).then(async (r) => {
        if (!r.ok) return []
        const traces = await r.json()
        return Array.isArray(traces) ? traces : []
      }).catch(() => []),
    ]).then(([d, tracesRaw]) => {
      if (!isCurrentLoad() || (streamingRef.current && runConversationRef.current === conversationId)) return
      setError('')
      if (d.native_state) applyNativeState(d.native_state)
      else setPlan(!!(d.conversation?.plan))
      const restoredRun=d.active_run?.status==='running'?d.active_run.id:null
      if(restoredRun&&d.turn_lock?.busy&&d.turn_lock.terminal_id===terminalIdRef.current){
        const restored=readOriginalTurnControl(accountControlKey,terminalIdRef.current,conversationId,restoredRun)
        if(restored)activeConversationControlTokens.set(conversationId,restored)
        else {const tracked=activeConversationControlTokens.get(conversationId);if(tracked?.runId&&tracked.runId!==restoredRun)activeConversationControlTokens.delete(conversationId)}
      }else if(!d.turn_lock?.busy)clearOriginalTurnControl(accountControlKey,terminalIdRef.current,conversationId)
      if (d.turn_lock) setTurnLockForConversation(conversationId, d.turn_lock, 'history')
      const msgs = restoreConversationMessages(d.messages || [], tracesRaw)
      const active = d.active_run?.status === 'running' ? d.active_run : null
      if (active && !msgs.some(m => m.role === 'assistant' && m.output?.run_id === active.id)) {
        msgs.push({role:'assistant',steps:restoreRunSteps((active.events || []).filter((e: any) => e.type === 'trajectory_step'), 'running'),status:'',answer:'',reasoning:'',resources:[],sourceRunId:active.id,output:{_conversation_office:true,run_id:active.id},trajectory:{elapsed:active.elapsed,steps:[]}})
      }
      if (active) for (const m of msgs) {
        if (m.role === 'assistant' && m.sourceRunId === active.id) m.interactions = readInteractions(active.interactions, active.id) || m.interactions
      }
      activeRunRef.current = active?.id || null
      setBusy(!!active)
      if (active) {
        setRunState({status:active.interactions?.execution_wait?.state==='waiting_capacity'?'等待执行名额…':active.interactions?.requests?.some((r:any)=>r.status==='pending'&&r.kind==='questions')?'等待你补充…':'正在执行…',elapsed:Math.floor(active.elapsed || 0)})
        if (!timerRef.current) timerRef.current = window.setInterval(() => setRunState(s => s ? {...s,elapsed:s.elapsed+1} : s), 1000)
        pollTimer = setTimeout(() => { if (isCurrentLoad()) void loadHistory() }, 2000)
      } else {
        setRunState(null); stopRequestedRef.current = false; setStopRequested(false)
        if (timerRef.current) {window.clearInterval(timerRef.current);timerRef.current=null}
      }
      const completionIds = completionWatchRef.current.idsAfter(completionScope, completionWatermark)
      completionWatchRef.current.recordHistory(completionScope, [...msgs.map(message => message.id), ...completionIds])
      setMessages(current => mergeCompletionHistory(msgs, current, completionIds))
      setLoadedHistoryId(conversationId)
      setTotalDurationMs(historyTotalDurationMs(d.conversation?.total_duration_ms, d.messages || []))
      // Native modes have one authoritative same-session state, not the legacy GoalStore.
      if (!d.native_state) jfetch(`${API}/goals`).then((g: any[]) => {
        if (!isCurrentLoad()) return
        const active = (g || []).find((x: any) => x.status === 'active' && x.conversation_id === conversationId)
        setGoal(active?.objective || '')
      }).catch(() => { if (!isCurrentLoad()) return })
    }).catch((failure) => {
      if (!isCurrentLoad() || (streamingRef.current && runConversationRef.current === conversationId)) return
      if (activeRunRef.current) {
        setError('运行状态暂时无法更新，已保留记录并自动重试。')
        pollTimer = setTimeout(() => { if (isCurrentLoad()) void loadHistory() }, 2000)
      } else {
        setHistoryLoadFailed(true)
        setError(failure instanceof HistoryReadError ? failure.message : '会话记录处理失败，请重试。')
      }
    })
      .finally(() => { if (isCurrentLoad()) setHistoryLoading(false) })
    }
    void loadHistory()
    return () => { cancelled = true; historyAbort.abort(); clearTimeout(pollTimer); if (!streamingRef.current && timerRef.current) {window.clearInterval(timerRef.current);timerRef.current=null} }
  }, [conversationId, historyRetry, accountControlKey])

  useEffect(() => {
    if (!conversationId) { setTurnLock(null); setTurnLockConversationId(null); setTurnLockAccountKey(accountControlKey); return }
    const completionScope = JSON.stringify([accountControlKey, conversationId])
    completionWatchRef.current.activate(completionScope)

    let disposed = false
    let requestInFlight = false
    let requestSequence = 0
    const controller = new AbortController()
    const refresh = async () => {
      if (requestInFlight || document.visibilityState !== 'visible') return
      requestInFlight = true
      const sequence = ++requestSequence
      const localRevision = localTurnRevisionRef.current
      try {
        const status: any = await jfetch(`${API}/conversations/${encodeURIComponent(conversationId)}?status_only=true`, { signal: controller.signal })
        if (!disposed && sequence === requestSequence && localRevision === localTurnRevisionRef.current && convIdRef.current === conversationId && accountControlKeyRef.current === accountControlKey) {
          if (status?.turn_lock) setTurnLockForConversation(conversationId, status.turn_lock, 'status')
          const watch = completionWatchRef.current
          watch.observe(completionScope, status?.completion_message_id)
          if (watch.readNeeded(completionScope, !completionReadStateRef.current.historyLoading)) {
            const messageId = watch.requestedId(completionScope)
            try {
              const history = await readConversationHistory(`${API}/conversations/${encodeURIComponent(conversationId)}`, controller.signal)
              if (disposed || convIdRef.current !== conversationId || accountControlKeyRef.current !== accountControlKey) return
              const notices = restoreConversationMessages(history.messages || [], []).filter(message => {
                if (message.role !== 'assistant' || !message.id) return false
                const marker = message.output?.plugin_completion
                return marker && typeof marker === 'object' && !Array.isArray(marker)
              })
              if (!messageId || !notices.some(message => message.id === messageId)) { watch.finishHistory(completionScope, false); return }
              const unread = notices.filter(message => !!message.id && !watch.isKnown(completionScope, message.id))
              // Read all persisted notifications in this snapshot, not only the latest watermark.
              // Keep the live assistant at the tail: the stream still owns that slot.
              for (const notice of unread) watch.acknowledge(completionScope, notice.id!)
              setMessages(current => {
                if (disposed || convIdRef.current !== conversationId || accountControlKeyRef.current !== accountControlKey) return current
                let merged = current
                for (const notice of unread) merged = mergeCompletionMessage(merged, notice,
                  streamingRef.current && runConversationRef.current === conversationId)
                return merged
              })
              watch.finishHistory(completionScope, true)
            } catch { watch.finishHistory(completionScope, false) }
          }
        }
      } catch { /* A later poll or focus event retries without replacing the conversation view. */ }
      finally { requestInFlight = false }
    }
    void refresh()
    const timer = window.setInterval(() => { if (document.visibilityState === 'visible') void refresh() }, 1800)
    const onFocus = () => { void refresh() }
    const onVisibility = () => { if (document.visibilityState === 'visible') void refresh() }
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      disposed = true
      completionWatchRef.current.cancel(completionScope)
      controller.abort()
      window.clearInterval(timer)
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [conversationId, accountControlKey])

  const forkAt = async (mid: string) => {
    if (!conversationId) return
    try {
      const res = await fetch(`${API}/conversations/${conversationId}/fork-at/${mid}`, { method: 'POST' })
      if (!res.ok) return
      const conv = await res.json()
      onConversation(conv.id); onChanged()
    } catch { /* ignore */ }
  }

  const send = () => {
    if (!conversationId && !project && !onCreateProfessionalConversation) { setError('请先创建或选择项目，再新建会话。'); return }
    if (peerTurnBusy) { setError(peerTurnMessage); return }
    if (busy && selection?.type === 'command' && selection.id === 'goal-pause') {
      setSelection(null)
      void stopConversation()
      return
    }
    if (!busy && (executionMode.busy || !executionMode.selected)) return
    const text = input.trim()
    if (historyLoading || uploading || currentDraftHasActiveUpload() || (!text && !selection && fileSels.length === 0)) return
    // Clicking Send transfers focus to its button. Restore it now, not when an
    // asynchronous prediction arrives: the user may have moved focus by then.
    if (!mobile && predictionEnabled === '1') composerRef.current?.focus({preventScroll:true})
    prediction.sent(text)
    prediction.dismiss()
    if (voiceOperationRef.current || voiceStartRef.current) cancelVoice('')
    const item: SendItem = { id: uid(), text, selection, file_ids: fileSels.map((f) => f.id), fileSels, ...temporaryModelFields(temporaryModel), execution_mode: executionMode.selected, execution_owner: conversationDraftOwnerKey(getAccount()), model_owner: modelScope.owner }
    if (!conversationId) {
      const source = takeReadingSelection(getAccount(), draftStorageScope, text)
      if (!busy && !selection && !fileSels.length && !onCreateProfessionalConversation) item.readingSelection = source
    }
    setComposerInput(''); composerSelectionRef.current = { start: 0, end: 0 }; setSelection(null); setFileSels([]); setMention(null); setSlash(null); slashScopeRef.current = null
    voiceDraftsRef.current.delete(voiceKey)
    setVoiceDraft(null)
    if (busy) { pushQueue(item); return }
    void doSend(item)
  }
  const startEditQueue = (id: string, text: string) => { if (peerTurnBusy) return; setEditingQueueId(id); setEditQueueText(text) }
  const saveEditQueue = () => {
    if (peerTurnBusy) return
    if (editingQueueId) { const next = queueRef.current.map((x) => x.id === editingQueueId ? { ...x, text: editQueueText.trim() || x.text } : x); queueRef.current = next; setQueue(next) }
    setEditingQueueId(null)
  }
  const deleteQueue = (id: string) => { if (!peerTurnBusy) removeQueue(id) }
  // 插话：交给当前运行，在下一安全边界应用；确认接收后只移除该项。
  const interject = async (id: string) => {
    if (peerTurnBusy) { setError(peerTurnMessage); return }
    const item = queueRef.current.find((x) => x.id === id)
    if (!item) return
    const filtered = queueRef.current.filter((x) => x.id !== id)
    if (busy) {
      if (!activeRunRef.current || item.file_ids.length || item.selection) {
        setError('本轮暂不支持插话，或该条含附件/能力选择；已保留在队列。')
        return
      }
      try {
        const control = activeConversationControlTokens.get(conversationId || '')
        if (!control?.accepted) { setError(peerTurnMessage); return }
        const response = await fetch(`${API}/conversation-runs/${activeRunRef.current}/control`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'steer', text: item.text, terminal_id: terminalIdRef.current, control_token: control.token }) })
        if (!response.ok) {
          const failure: any = await response.json().catch(() => ({}))
          setError(failure?.detail === peerTurnMessage ? peerTurnMessage : '本轮未接收插话，已保留在队列，可稍后发送。')
          return
        }
        const remaining = queueRef.current.filter(x => x.id !== id)
        queueRef.current = remaining; setQueue(remaining)
      } catch { setError('插话未送达，已保留在队列。') }
    } else {
      // 空闲：直接发送
      queueRef.current = filtered
      setQueue(filtered)
      void doSend(item)
    }
  }
  const stopConversation = async (deferredRunId?: string) => {
    if (peerTurnBusy) { setError(peerTurnMessage); return }
    if (deferredRunId && activeRunRef.current !== deferredRunId) return
    if (stopRequestedRef.current && !deferredRunId) return
    stopIntentRef.current = true
    const stoppingRun = deferredRunId || activeRunRef.current
    if (!stoppingRun) {
      if (!streamingRef.current) return
      stopRequestedRef.current = true; setStopRequested(true)
      setRunState(value => value ? {...value,status:'已记录停止，等待执行连接…'} : value)
      return
    }
    const control = activeConversationControlTokens.get(runConversationRef.current || conversationId || '')
    if (!control?.accepted) { setError(peerTurnMessage); return }
    if (stopControlRunRef.current === stoppingRun) return
    stopControlRunRef.current = stoppingRun
    stopRequestedRef.current = true; setStopRequested(true)
    setRunState(value => value ? {...value,status:'正在请求停止…'} : value)
    try {
      const response = await fetch(`${API}/conversation-runs/${stoppingRun}/control`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'stop', terminal_id: terminalIdRef.current, control_token: control.token }) })
      if (activeRunRef.current !== stoppingRun) return
      if (response.ok) setRunState((value) => value ? { ...value, status: '已请求停止，等待当前调用收尾…' } : value)
      else {
        const failure: any = await response.json().catch(() => ({}))
        stopControlRunRef.current = null
        stopRequestedRef.current = false; setStopRequested(false)
        setError(failure?.detail === peerTurnMessage ? peerTurnMessage : '本轮已结束或未能停止，请查看执行状态。')
      }
    } catch { if (activeRunRef.current !== stoppingRun) return; stopControlRunRef.current = null; stopRequestedRef.current = false; setStopRequested(false); setError('停止请求未送达，请重试。') }
  }
  const voiceOperationIsCurrent = (operation: ActiveVoiceOperation) => {
    const account = getAccount()
    const current = {
      id: voiceSerialRef.current,
      accountKey: JSON.stringify([account?.tenant_id || '', account?.id || '']),
      token: getToken(),
      conversationId: convIdRef.current,
      project: currentVoiceContextRef.current.project,
    }
    return voiceAvailability.current.current && operation.availabilityKey===voiceAvailability.key.current && voiceOperationRef.current === operation && isVoiceContextCurrent(operation, current)
  }
  const finishVoiceOperation = (operation: ActiveVoiceOperation) => {
    if (!voiceOperationIsCurrent(operation)) return false
    if (voiceLimitTimerRef.current !== null) { window.clearTimeout(voiceLimitTimerRef.current); voiceLimitTimerRef.current = null }
    operation.stream?.getTracks().forEach((track) => track.stop())
    voiceOperationRef.current = null
    voiceSerialRef.current += 1
    if (recorderRef.current === operation.recorder) recorderRef.current = null
    setListening(false)
    setVoiceProcessing(false)
    return true
  }
  const cancelVoice = (message = '语音输入已取消，原草稿已保留。') => {
    voiceStartRef.current=null
    const operation = voiceOperationRef.current
    if (operation) {
      operation.cancelled = true
      operation.controller?.abort()
      operation.stream?.getTracks().forEach((track) => track.stop())
      const recorder = operation.recorder
      if (recorder && recorder.state !== 'inactive') {
        recorder.onstop = null
        recorder.onerror = null
        recorder.ondataavailable = null
        try { recorder.stop() } catch { /* The browser may already have stopped it. */ }
      }
    }
    voiceOperationRef.current = null
    voiceSerialRef.current += 1
    recorderRef.current = null
    if (voiceLimitTimerRef.current !== null) { window.clearTimeout(voiceLimitTimerRef.current); voiceLimitTimerRef.current = null }
    setListening(false)
    setVoiceProcessing(false)
    if (message) setVoiceFeedback(message)
  }
  cancelVoiceRef.current = cancelVoice
  useEffect(() => {
    const operation=voiceOperationRef.current
    if (operation && (!voiceAvailability.enabled || operation.availabilityKey!==voiceAvailability.binding)) cancelVoiceRef.current(VOICE_DISABLED)
  }, [voiceAvailability.enabled,voiceAvailability.binding])
  const saveVoiceDraft = (operation: ActiveVoiceOperation, draft: VoiceDraftState) => {
    const key = voiceDraftKey(operation.accountKey, operation.conversationId, operation.project)
    voiceDraftsRef.current.set(key, draft)
    if (key === voiceDraftKey(voiceAccountKey(), convIdRef.current, project)) setVoiceDraft(draft)
  }
  useEffect(() => {
    const previousKey = previousVoiceKeyRef.current
    if (previousKey !== voiceKey) {
      if (voiceDraft) {
        voiceDraftsRef.current.set(previousKey, voiceDraft)
      }
      previousVoiceKeyRef.current = voiceKey
    }
    const cachedDraft = voiceDraftsRef.current.get(voiceKey) || null
    setVoiceDraft(cachedDraft || null)
    if (previousKey !== voiceKey) setMobileInputMode('text')
    const operation = voiceOperationRef.current
    if ((previousKey !== voiceKey && voiceStartRef.current) || (operation && !voiceOperationIsCurrent(operation))) {
      cancelVoiceRef.current('账号、会话或项目已变化，语音输入已取消。')
      setMobileInputMode('text')
    }
  }, [voiceAccountKeyValue, voiceTokenValue, conversationId, project, voiceKey])
  useEffect(() => {
    const onStorage = () => {
      const operation = voiceOperationRef.current
      const start=voiceStartRef.current
      const identity=JSON.stringify([getAccount()?.tenant_id,getAccount()?.id,getToken(),convIdRef.current,currentVoiceContextRef.current.project])
      if ((start && start.identity!==identity) || (operation && !voiceOperationIsCurrent(operation))) {
        cancelVoiceRef.current('账号已变化，语音输入已取消。')
        setMobileInputMode('text')
      }
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [voiceAccountKeyValue, voiceTokenValue, conversationId, project])
  useEffect(() => {
    const cancelActiveVoice = (message: string) => {
      if (voiceOperationRef.current || voiceStartRef.current) cancelVoiceRef.current(message)
    }
    const onVisibilityChange = () => {
      if (document.visibilityState === 'hidden') cancelActiveVoice('切换到后台，录音已取消；已有文字草稿已保留。')
    }
    const onPageHide = () => cancelActiveVoice('页面即将离开，录音已取消；已有文字草稿已保留。')
    document.addEventListener('visibilitychange', onVisibilityChange)
    window.addEventListener('pagehide', onPageHide)
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityChange)
      window.removeEventListener('pagehide', onPageHide)
    }
  }, [])
  const selectVoiceVariant = (variant: 'raw' | 'cleaned', original = false) => {
    if (!voiceDraft) return
    const nextText = voiceVariantText(voiceDraft, variant, original)
    if (nextText === null) return
    const replacement = replaceVoiceText(inputRef.current, voiceDraft.start, voiceDraft.appliedText, nextText)
    if (!replacement.applied) {
      setVoiceFeedback('语音文字已被修改，原文和整理文仍保留；请复制候选内容后手动调整。')
      return
    }
    setComposerInput(replacement.text)
    composerSelectionRef.current = { start: replacement.end, end: replacement.end }
    const nextDraft = { ...selectVoiceDraftVariant(voiceDraft, variant, original), start: replacement.start, appliedText: nextText }
    voiceDraftsRef.current.set(voiceKey, nextDraft)
    setVoiceDraft(nextDraft)
  }
  const startVoice = async () => {
    if (peerTurnBusy) { setError(peerTurnMessage); return }
    if (listening || voiceProcessing) return
    setError('')
    const startSerial=++voiceSerialRef.current
    const startBinding=voiceAvailability.key.current
    const startIdentity=JSON.stringify([getAccount()?.tenant_id,getAccount()?.id,getToken(),convIdRef.current,currentVoiceContextRef.current.project])
    const start={id:startSerial,identity:startIdentity}
    voiceStartRef.current=start
    setVoiceProcessing(true)
    const available=await voiceAvailability.refresh()
    if (voiceStartRef.current!==start) return
    voiceStartRef.current=null
    setVoiceProcessing(false)
    if (startBinding!==voiceAvailability.key.current || startSerial!==voiceSerialRef.current || startIdentity!==JSON.stringify([getAccount()?.tenant_id,getAccount()?.id,getToken(),convIdRef.current,currentVoiceContextRef.current.project])) return
    if (!available) { setError(VOICE_DISABLED); return }
    const hostname = window.location.hostname.toLowerCase()
    const localLoopback = hostname === 'localhost' || hostname.endsWith('.localhost') ||
      /^127(?:\.\d{1,3}){3}$/.test(hostname) || hostname === '::1' || hostname === '[::1]'
    if (window.isSecureContext !== true && !localLoopback) {
      setError('当前页面不是安全连接，浏览器不允许访问麦克风。请通过 HTTPS 访问（localhost 和本机回环地址除外）。'); return
    }
    if (!navigator.mediaDevices) {
      setError('当前浏览器未提供麦克风媒体 API，请使用支持录音的新版浏览器。'); return
    }
    if (typeof navigator.mediaDevices.getUserMedia !== 'function') {
      setError('当前浏览器不支持麦克风录音接口，请使用支持录音的新版浏览器。'); return
    }
    if (typeof MediaRecorder === 'undefined') {
      setError('当前浏览器不支持 MediaRecorder 录音，请使用支持录音的新版浏览器。'); return
    }
    const account = getAccount()
    const operation: ActiveVoiceOperation = {
      id: startSerial,
      availabilityKey: voiceAvailability.key.current,
      accountKey: JSON.stringify([account?.tenant_id || '', account?.id || '']),
      token: getToken(),
      conversationId: convIdRef.current,
      project: project || null,
      originalText: input,
      selectionStart: composerRef.current?.selectionStart ?? composerSelectionRef.current.start,
      selectionEnd: composerRef.current?.selectionEnd ?? composerSelectionRef.current.end,
      chunks: [], stream: null, recorder: null, controller: null,
    }
    voiceOperationRef.current = operation
    setVoiceProcessing(true)
    setVoiceFeedback('正在请求麦克风权限…')
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (cause) {
      if (voiceOperationIsCurrent(operation)) {
        const message = voiceCaptureErrorMessage(cause)
        setError(message)
        setVoiceFeedback('麦克风无法启动，原有文字草稿已保留。')
        finishVoiceOperation(operation)
      }
      return
    }
    operation.stream = stream
    if (!voiceOperationIsCurrent(operation)) {
      stream.getTracks().forEach((track) => track.stop())
      return
    }
    try {
      const mime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4'].find((m) => MediaRecorder.isTypeSupported(m))
      const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined)
      operation.recorder = recorder
      recorderRef.current = recorder
      recorder.ondataavailable = (event) => { if (event.data && event.data.size > 0) operation.chunks.push(event.data) }
      recorder.onstop = async () => {
        if (voiceLimitTimerRef.current !== null) { window.clearTimeout(voiceLimitTimerRef.current); voiceLimitTimerRef.current = null }
        stream.getTracks().forEach((track) => track.stop())
        operation.stream = null
        if (!voiceOperationIsCurrent(operation)) return
        setListening(false)
        await processVoice(new Blob(operation.chunks, { type: recorder.mimeType || 'audio/webm' }), operation)
      }
      recorder.onerror = () => {
        if (!voiceOperationIsCurrent(operation)) return
        operation.stream?.getTracks().forEach((track) => track.stop())
        setError('录音过程中发生错误，原有文字草稿已保留，请重试。')
        setVoiceFeedback('录音失败，原草稿已保留，请重试。')
        finishVoiceOperation(operation)
      }
      recorder.start()
    } catch (cause) {
      if (voiceOperationIsCurrent(operation)) {
        const message = voiceCaptureErrorMessage(cause)
        setError(message)
        setVoiceFeedback('录音器无法启动，原有文字草稿已保留。')
        finishVoiceOperation(operation)
      } else {
        stream.getTracks().forEach((track) => track.stop())
      }
      return
    }
    setListening(true)
    setVoiceProcessing(false)
    setVoiceFeedback('正在录音…说完后点击停止')
    voiceLimitTimerRef.current = window.setTimeout(() => {
      voiceLimitTimerRef.current = null
      if (!voiceOperationIsCurrent(operation)) return
      setVoiceFeedback('录音达到60秒上限，正在识别…')
      if (operation.recorder?.state !== 'inactive') operation.recorder?.stop()
    }, VOICE_RECORD_LIMIT_MS)
  }
  // 录音 blob → 16k WAV → ASR → 可编辑草稿；发送始终由用户明确触发。
  const processVoice = async (blob: Blob, operation: ActiveVoiceOperation) => {
    if (peerTurnBusy) { setVoiceFeedback(peerTurnMessage); finishVoiceOperation(operation); return }
    if (!voiceOperationIsCurrent(operation)) return
    setVoiceProcessing(true)
    setVoiceFeedback('正在识别…')
    let processingStage: 'audio-conversion' | 'asr-request' | 'asr-response' = 'audio-conversion'
    try {
      if (!isVoiceUploadWithinLimit(blob.size)) {
        const message = '录音数据超过2MB，未上传 ASR；原有文字草稿已保留。'
        setError(message); setVoiceFeedback(message)
        finishVoiceOperation(operation)
        return
      }
      const wav = await blobToWav16k(blob)
      if (!voiceOperationIsCurrent(operation)) return
      if (!isVoiceUploadWithinLimit(wav.size)) {
        const message = '转换后的录音数据超过2MB，未上传 ASR；原有文字草稿已保留。'
        setError(message); setVoiceFeedback(message)
        finishVoiceOperation(operation)
        return
      }
      if (!await voiceAvailability.refresh()) { cancelVoiceRef.current(VOICE_DISABLED); return }
      if (!voiceOperationIsCurrent(operation)) return
      operation.controller = new AbortController()
      const voiceQuery = new URLSearchParams({ format: 'wav', sample_rate: '16000', ...(operation.conversationId ? { conversation_id: operation.conversationId } : {}), terminal_id: terminalIdRef.current })
      processingStage = 'asr-request'
      const res = await fetch(`${API}/asr/recognize?${voiceQuery.toString()}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream' },
        body: wav,
        signal: operation.controller.signal,
      })
      if (!res.ok) {
        const responseBody = await res.json().catch(() => ({}))
        const detail = typeof responseBody?.detail === 'string' ? responseBody.detail.trim().slice(0, 240) : ''
        if (voiceOperationIsCurrent(operation)) {
          const message = `语音识别服务返回 HTTP ${res.status}${detail ? `：${detail}` : ''}；原有文字草稿已保留，请重试。`
          setError(message); setVoiceFeedback('语音识别服务失败，原有文字草稿已保留。')
          finishVoiceOperation(operation)
        }
        return
      }
      processingStage = 'asr-response'
      const data = await res.json()
      if (!voiceOperationIsCurrent(operation)) return
      if (!await voiceAvailability.refresh()) { cancelVoiceRef.current(VOICE_DISABLED); return }
      if (!voiceOperationIsCurrent(operation)) return
      const rawText = typeof data.text === 'string' ? data.text.trim() : ''
      if (!rawText) {
        const message = '语音识别服务未返回可用文字；原有文字草稿已保留，请重试。'
        setError(message); setVoiceFeedback(message)
        finishVoiceOperation(operation)
        return
      }
      if (!voiceOperationIsCurrent(operation)) return
      const currentInput = inputRef.current
      const insertion = insertVoiceText(
        currentInput,
        operation.originalText,
        operation.selectionStart,
        operation.selectionEnd,
        rawText,
        composerRef.current?.selectionStart ?? currentInput.length,
        composerRef.current?.selectionEnd ?? currentInput.length,
      )
      setComposerInput(insertion.text)
      composerSelectionRef.current = { start: insertion.end, end: insertion.end }
      if (mobile) setMobileInputMode('text')
      let draft: VoiceDraftState = { rawText, rawEditedText: null, cleanedText: null, cleanedEditedText: null, selected: 'raw', selectedOriginal: false, start: insertion.start, appliedText: rawText, editRevision: 0 }
      saveVoiceDraft(operation, draft)
      let cleanupEnabled = true
      try { cleanupEnabled = localStorage.getItem(voiceCleanupPreferenceKey(operation.accountKey)) !== '0' } catch { /* Use the safe default. */ }
      if (!cleanupEnabled) {
        setVoiceFeedback('识别原文已放入可编辑草稿，请核对后发送。')
        finishVoiceOperation(operation)
        return
      }
      setVoiceFeedback('正在检查是否支持保真整理…')
      const cleanupRequestedRevision = draft.editRevision
      try {
        const response = await jfetch(`${API}/chat/condense`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: rawText, mode: 'faithful_cleanup', conversation_id: operation.conversationId || undefined, terminal_id: terminalIdRef.current }),
          signal: operation.controller?.signal,
        })
        if (!voiceOperationIsCurrent(operation)) return
        const cleanup = resolveVoiceCleanup(rawText, response)
        if (cleanup.cleanedText) {
          if (!voiceOperationIsCurrent(operation)) return
          const currentDraft = voiceDraftsRef.current.get(voiceDraftKey(operation.accountKey, operation.conversationId, operation.project)) || draft
          const candidate = applyVoiceCleanupDraft(currentDraft, cleanup.cleanedText, cleanupRequestedRevision)
          const replacement = candidate.applyToInput
            ? replaceVoiceText(inputRef.current, currentDraft.start, currentDraft.appliedText, cleanup.cleanedText)
            : null
          if (replacement?.applied) {
            setComposerInput(replacement.text)
            composerSelectionRef.current = { start: replacement.end, end: replacement.end }
          }
          draft = replacement?.applied
            ? { ...candidate.draft, start: replacement.start }
            : { ...currentDraft, cleanedText: cleanup.cleanedText }
          saveVoiceDraft(operation, draft)
          setVoiceFeedback(replacement?.applied
            ? '保真整理已放入可编辑草稿，请核对后发送。'
            : '整理文已备选；你已修改原文，当前编辑未被覆盖，可切换查看。')
        } else {
          draft = { ...(voiceDraftsRef.current.get(voiceDraftKey(operation.accountKey, operation.conversationId, operation.project)) || draft), reason: cleanup.reason }
          saveVoiceDraft(operation, draft)
          setVoiceFeedback(`${cleanup.reason || '整理暂不可用'} 原文已保留在可编辑草稿中。`)
        }
      } catch (error) {
        if (!voiceOperationIsCurrent(operation)) return
        const detail = error instanceof Error && error.name !== 'AbortError' ? error.message : '整理暂不可用'
        draft = { ...(voiceDraftsRef.current.get(voiceDraftKey(operation.accountKey, operation.conversationId, operation.project)) || draft), reason: `轻整理失败（${detail}），已保留识别原文。` }
        saveVoiceDraft(operation, draft)
        setVoiceFeedback(draft.reason || '轻整理失败，已保留识别原文。')
      }
      finishVoiceOperation(operation)
    } catch (error) {
      if (!voiceOperationIsCurrent(operation)) return
      const message = processingStage === 'audio-conversion'
        ? '录音音频转换失败，未发起 ASR 请求；原有文字草稿已保留，请重试。'
        : processingStage === 'asr-request'
          ? '语音识别请求未能完成，请检查网络后重试；原有文字草稿已保留。'
          : '语音识别响应无法读取，请重试；原有文字草稿已保留。'
      setError(message)
      setVoiceFeedback(message)
      finishVoiceOperation(operation)
    }
  }
  const toggleVoiceInput = () => {
    if (listening) {
      if (voiceLimitTimerRef.current !== null) { window.clearTimeout(voiceLimitTimerRef.current); voiceLimitTimerRef.current = null }
      recorderRef.current?.stop(); return
    }
    if (voiceProcessing) { cancelVoice(); return }
    void startVoice()
  }
  const doSend = async (item: SendItem) => {
    if (item.requested_model && (!modelScope.current() || item.model_owner !== modelScope.owner)) {
      setError('账号已改变，原账号的模型选择不能发送；请重新选择后发送。')
      return
    }
    if (item.execution_mode && (!executionMode.current() || item.execution_owner !== conversationDraftOwnerKey(getAccount()))) {
      setError('账号已改变，原账号的执行方式选择不能发送；请重新选择后发送。')
      return
    }
    const { text, selection: sel, fileSels: fs } = item
    const sourceAccount = getAccount()
    const sourceAccountKey = conversationDraftOwnerKey(sourceAccount)
    const sourceToken = getToken()
    const sourceDraftEpoch = conversationDraftEpoch(sourceAccount)
    const sourceConversationId = conversationId
    const sourceProject = draftStorageScope || null
    let explicitHttpRejection = false
    let turnControlToken: string
    try { turnControlToken = createConversationControlToken() }
    catch (cause) {
      const message = cause instanceof Error ? cause.message : '当前环境无法安全生成控制凭据，请重试。'
      setError(message)
      setComposerInput(text); setSelection(sel); setFileSels(fs)
      return
    }
    localTurnRevisionRef.current += 1
    setHistoryLoading(false); setHistoryLoadFailed(false)
    setError('')
    detachRunDraftRef.current = () => { detachTextDraft(); detachFileDraft() }
    streamingRef.current = true
    runConversationRef.current = convIdRef.current
    stopControlRunRef.current = null
    stopIntentRef.current = false
    stopRequestedRef.current = false; setStopRequested(false)
    const displayText = [sel ? sel.label : '', text].filter(Boolean).join('：')
    setMessages((m) => [...m, { role: 'user', content: displayText || (sel ? sel.label : '（附件）'), createdAt: new Date().toISOString(), attachments: fs.map(f => ({id:f.id,name:f.name})) }, { role: 'assistant', steps: [{ key: 'intent', label: '识别意图', state: 'running' }], status: '', answer: '', reasoning: '', resources: [] }])
    setBusy(true)
    // 侧栏实时状态：运行中的会话显示「执行中」矩阵
    let runCid = convIdRef.current
    if (runCid) {clearOriginalTurnControl(accountControlKey,terminalIdRef.current,runCid);activeConversationControlTokens.set(runCid, { token: turnControlToken, accepted: false })}
    if (runCid) onStatus?.(runCid, 'thinking')
    // 运行时状态栏：实时显示「在干什么 + 用时」
    const startedAt = Date.now()
    setRunState({ status: '等待响应…', elapsed: 0 })
    if (timerRef.current) window.clearInterval(timerRef.current)
    timerRef.current = window.setInterval(() => {
      setRunState((s) => (s ? { ...s, elapsed: Math.round((Date.now() - startedAt) / 1000) } : s))
    }, 1000)
    let failed = false
    let pauseQueue = false
    let streamDone = false // done是终态事件；仍须等正常EOF及服务端实际收尾。
    let trajectory: Trajectory | undefined
    let sourceRunId: string | undefined
    const eventCursor = createNativeEventCursor()
    activeRunRef.current = null
    const controller = new AbortController(); abortRef.current = controller
    let idleTimer: ReturnType<typeof setTimeout> | undefined
    let idleExpired = false
    let waitingForUser = false
    const touchStream = () => {
      clearTimeout(idleTimer)
      if(!waitingForUser)idleTimer = setTimeout(() => { idleExpired = true; controller.abort() }, 90000)
    }
    touchStream()
    try {
      let requestProject = project || undefined
      if (!runCid && onCreateProfessionalConversation) {
        // The user has submitted actual content; opening an empty draft never calls this.
        const created = await onCreateProfessionalConversation()
        if (!created?.id || !created.project) throw new Error('专业会话尚未确认创建，输入已保留，请核对会话列表后再试。')
        assignDraftConversationId(created.id); assignDraftFilesConversationId(created.id)
        runCid = created.id
        requestProject = created.project
        if (abortRef.current !== controller || getToken() !== sourceToken) return
        convIdRef.current = created.id; runConversationRef.current = created.id
        activeConversationControlTokens.set(created.id, {token:turnControlToken,accepted:false})
        onConversation(created.id); onStatus?.(created.id, 'thinking'); onChanged()
      }
      // A failed POST may already have been accepted; do not replay it implicitly.
      const res = await fetch(`${API}/chat/stream`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + sourceToken }, body: JSON.stringify({ message: text, conversation_id: runCid || undefined, project: requestProject, selection: sel || item.readingSelection || null, file_ids: item.file_ids, terminal_id: terminalIdRef.current, control_token: turnControlToken, client_device: mobile ? 'mobile' : 'desktop', ...temporaryModelFields(item.requested_model), ...(item.execution_mode ? {execution_mode:item.execution_mode} : {}) }), signal: controller.signal })
      if (!res.ok) {
        explicitHttpRejection = true
        const body: any = await res.json().catch(() => ({}))
        throw new Error(typeof body?.detail === 'string' ? body.detail : `HTTP ${res.status}`)
      }
      if (!res.body) throw new Error('服务已接受请求，但未返回可读取的响应流；请查看会话后再决定是否重试。')
      if (runCid) {
        const current = activeConversationControlTokens.get(runCid)
        if (current?.token === turnControlToken) activeConversationControlTokens.set(runCid, { ...current, accepted: true })
      }
      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buf = ''
      let status = ''
      let answer = ''
      let replyMessageId: string | undefined
      let reasoning = ''
      let errorText = ''
      let resources: any[] = []
      let output: Record<string, any> | undefined
      let summary = ''
      let interactions: InteractionSnapshot | undefined
      let steps: Step[] = [{ key: 'intent', label: '识别意图', state: 'running' }]
      let sawTrajectoryStep = false
      const patch = () => {
        if (abortRef.current !== controller) return
        setMessages((m) => {
          const copy = [...m]
          const last = copy[copy.length - 1]
          const prior = last?.role === 'assistant' ? last : undefined
          copy[copy.length - 1] = { role: 'assistant', id: replyMessageId, steps, status: stopRequestedRef.current ? '正在停止，等待当前调用收尾…' : status, answer: stopRequestedRef.current ? (prior?.answer || '') : answer, reasoning: stopRequestedRef.current ? (prior?.reasoning || '') : reasoning, resources, trajectory, error: errorText || undefined, sourceRunId, interactions, output, summary: summary || undefined }
          return copy
        })
      }
      while (true) {
        const { done, value } = await reader.read()
        if (done && !buf.trim()) break
        touchStream()
        buf += decoder.decode(value, { stream: !done })
        if (done) buf += '\n'
        const lines = buf.split('\n')
        buf = lines.pop() || ''
        for (const line of lines) {
          if (!line.trim()) continue
          let evt: any
          try { evt = JSON.parse(line) } catch { continue }
          if (!eventCursor.accept(evt)) continue
          if (evt.type === 'conversation' && typeof evt.id === 'string') {
            // Promote captured draft/upload callbacks even after the user opened
            // another draft. Only the owning view may consume the stream below.
            assignDraftConversationId(evt.id)
            assignDraftFilesConversationId(evt.id)
            runCid = evt.id
            activeConversationControlTokens.set(evt.id, { token: turnControlToken, accepted: true })
          }
          if (abortRef.current !== controller) continue
          if (sourceRunId) interactions = reduceInteraction(interactions, evt, sourceRunId)
          if(evt.type?.startsWith('interaction_')){waitingForUser=!!interactions?.requests.some(r=>r.kind==='questions'&&r.status==='pending'&&r.waiting_policy==='user'&&r.expires_at===null)||interactions?.execution_wait?.state==='waiting_capacity';touchStream()}
          if (evt.type === 'run_started') {
            activeRunRef.current = typeof evt.run_id === 'string' && evt.run_id ? evt.run_id : null
            sourceRunId = activeRunRef.current || undefined
            if(runCid&&sourceRunId&&getToken()===sourceToken){activeConversationControlTokens.set(runCid,{token:turnControlToken,accepted:true,runId:sourceRunId});persistOriginalTurnControl(accountControlKey,terminalIdRef.current,runCid,sourceRunId,turnControlToken)}
            if (sourceRunId && stopRequestedRef.current) void stopConversation(sourceRunId)
          }
          else if (evt.type === 'status') { status = evt.text; setRunState((s) => (s ? { ...s, status: stopRequestedRef.current ? s.status : evt.text } : s)); steps = steps.map((x) => (x.key === 'intent' && x.state === 'running' ? { ...x, state: 'done' } : x)) }
          else if (evt.type === 'chunk') { answer += evt.text; setRunState((s) => (s ? { ...s, status: stopRequestedRef.current ? s.status : '生成回答…' } : s)); if (!sawTrajectoryStep && !steps.some((x) => x.key === 'thinking')) steps = [...steps, { key: 'thinking', label: '思考执行', state: 'running' }] }
          else if (evt.type === 'answer') { answer = evt.text; if (evt.summary) summary = evt.summary; setRunState((s) => (s ? { ...s, status: stopRequestedRef.current ? s.status : '生成回答…' } : s)) }
          else if (evt.type === 'reasoning_delta') { reasoning += evt.text; setRunState((s) => (s ? { ...s, status: stopRequestedRef.current ? s.status : '深度求索中…' } : s)) }
          else if (evt.type === 'reasoning') { reasoning = evt.text }
          else if (evt.type === 'turn_error') { errorText = evt.text || '本轮运行失败'; failed = true; steps = steps.map((x) => x.state === 'running' ? { ...x, state: 'failed' as const } : x) }
          else if (evt.type === 'resources') { resources = evt.resources || []; if (!sawTrajectoryStep) { const hit = resources.filter((r: any) => r.ok).length; steps = [...steps, { key: 'resource', label: '调用资源', state: 'done', detail: `${hit} 项命中` }] } }
          else if (evt.type === 'trajectory_step') {
            const displayed = projectNativeToolDisplay(evt, {runId: sourceRunId, sourceToken, currentToken: getToken(), sourceOwner: accountControlKey, currentOwner: JSON.stringify([getAccount()?.tenant_id || '', getAccount()?.id || '']), ownsController: abortRef.current === controller})
            if (displayed) resources = mergeNativeToolDisplay(resources, displayed)
            sawTrajectoryStep = true
            const st: Step = { key: evt.key, label: evt.label, state: evt.state, elapsed: typeof evt.elapsed === 'number' ? evt.elapsed : undefined, detail: evt.detail || undefined, full: evt.full || undefined }
            if (typeof evt.name === 'string') st.name = evt.name
            if (typeof evt.args?.request_id === 'string') st.args = { request_id: evt.args.request_id }
            steps = steps.some((x) => x.key === evt.key) ? steps.map((x) => (x.key === evt.key ? { ...x, ...st } : x)) : [...steps, st] }
          else if (evt.type === 'run_state') { pauseQueue = evt.state !== 'ok' }
          else if (evt.type === 'output') {
            if (!activeRunRef.current && typeof evt.output?.run_id === 'string') activeRunRef.current = evt.output.run_id
            sourceRunId = typeof evt.output?.run_id === 'string' ? evt.output.run_id : activeRunRef.current || sourceRunId
            output = { ...(evt.output || {}), run_id: evt.output?.run_id || sourceRunId }
            interactions = readInteractions(output?.interactions, sourceRunId || '') || interactions
            for (const [i, text] of (evt.output?.unapplied_input || []).entries()) {
              const restoredId = `${evt.output.run_id}:unapplied:${i}`
              if (!queueRef.current.some((item) => item.id === restoredId)) pushQueue({id:restoredId,text,selection:null,file_ids:[],fileSels:[]})
            }
          }
          else if (evt.type === 'trajectory') { trajectory = { elapsed: evt.elapsed, steps: evt.steps || [] }; steps = steps.map((x) => (x.key === 'thinking' ? { ...x, state: 'done' as const, detail: `${evt.elapsed}s` } : x)) }
          else if (evt.type === 'conversation') { if (item.requested_model && modelScope.current() && item.model_owner === modelScope.owner) { const saved=writeUiPreference({...getAccount(),conversation_id:evt.id}, 'conversation_model', item.requested_model); if(!saved.ok)setError(saved.error) } convIdRef.current = evt.id; runConversationRef.current = evt.id; runCid = evt.id; if(sourceRunId&&getToken()===sourceToken){activeConversationControlTokens.set(evt.id,{token:turnControlToken,accepted:true,runId:sourceRunId});persistOriginalTurnControl(accountControlKey,terminalIdRef.current,evt.id,sourceRunId,turnControlToken)} onConversation(evt.id); onStatus?.(evt.id, 'thinking'); onChanged() }
          else if (evt.type === 'command') { if (evt.id === 'plan-on') setPlan(true); else if (evt.id === 'plan-off') setPlan(false); else if (evt.id === 'goal' && evt.objective) setGoal(evt.objective) }
          else if (evt.type === 'native_state') applyNativeState(evt)
          else if (evt.type === 'tool_open') { window.dispatchEvent(new CustomEvent('dsh:open-tool', { detail: evt.front_key })) }
          else if (evt.type === 'done') { streamDone = true; if (typeof evt.message_id === 'string') replyMessageId = evt.message_id; status = ''; steps = steps.map((x) => x.state === 'running' ? { ...x, state: 'partial' as const } : x) }
          patch()
        }
        if (done) break
      }
      if (!streamDone && sourceRunId && abortRef.current === controller) {
        // Read the accepted run once; never repeat the POST after an interrupted stream.
        try {
          const readback = await fetch(`${API}/conversation-runs/${encodeURIComponent(sourceRunId)}?after=${eventCursor.lastSeq()}`, { headers: { Authorization: 'Bearer ' + sourceToken } })
          if (readback.ok && abortRef.current === controller) {
            const record = await readback.json()
            for (const replay of Array.isArray(record.events) ? record.events : []) {
              if (!eventCursor.accept(replay)) continue
              interactions = reduceInteraction(interactions, replay, sourceRunId)
              if (replay.type === 'answer' && typeof replay.text === 'string') answer = replay.text
              if (replay.type === 'output' && replay.output && typeof replay.output === 'object') output = replay.output
              if (replay.type === 'turn_error' && typeof replay.text === 'string') errorText = replay.text
              if (replay.type === 'native_state') applyNativeState(replay)
              if (replay.type === 'done') {
                streamDone = true
                if (typeof replay.message_id === 'string') replyMessageId = replay.message_id
              }
            }
            interactions = readInteractions(record.interactions, sourceRunId) || interactions
            patch()
          }
        } catch { /* Keep the original partial answer and uncertain state. */ }
      }
      if (!streamDone && !waitingForUser) {
        errorText = errorText || '响应已中断，尚未确认本轮完成；请查看已完成步骤后重试。'
        failed = true
        steps = steps.map(x => x.state === 'running' ? {...x,state:'failed' as const} : x)
        patch()
      }
      const nativeOutcome = eventCursor.outcome()
      const failureCode = conversationErrorCode(nativeOutcome, output?.failure, streamDone, failed)
      if (failureCode && !stopRequestedRef.current && getToken() === sourceToken) {
        reportFrontendError({kind: 'conversation', area: 'conversation', code: failureCode,
          ...(sourceRunId && failureCode !== 'record_storage' ? {run_id: sourceRunId} : {})})
      }
      if (streamDone && nativeOutcome === 'ok') {
        steps = steps.map(x => x.state === 'running' || x.state === 'partial' ? { ...x, state: 'done' as const } : x)
        patch()
      }
      if (streamDone && nativeOutcome !== 'legacy' && nativeOutcome !== 'ok' && nativeOutcome !== 'needs_input') {
        failed = true
        pauseQueue = true
        errorText = nativeOutcome === 'cancelled'
          ? (stopRequestedRef.current ? '本轮已停止，已保留实际结果。' : '本轮被停止，原因尚未确认；已保留实际结果。')
          : nativeOutcome === 'failed' ? (errorText || '本轮运行失败，已保留实际结果。')
          : '本轮结果尚未确认，请回查会话。'
        steps = steps.map(x => x.state === 'running' ? {...x,state:nativeOutcome === 'cancelled' ? 'cancelled' as const : 'partial' as const} : x)
        patch()
      }
      if (!answer && !errorText) { answer = '（无输出）'; patch() }
    } catch (e) {
      if (explicitHttpRejection) failed = true
      if (abortRef.current === controller && ((e as any)?.name !== 'AbortError' || idleExpired)) {
        const em = e instanceof Error ? e.message : String(e)
        // 网络层错误（连接被重置/代理断开/服务短暂不可用）给友好提示，不把原始 TypeError 甩给用户
        const friendly = em === peerTurnMessage ? peerTurnMessage : idleExpired ? '连接长时间没有响应，已结束等待；请确认网络后重试。' : (em.includes('Failed to fetch') || em.includes('NetworkError') || em.includes('load failed'))
          ? '连接中断，请重试（可能是网络波动或服务暂时繁忙）'
          : em
        setError(friendly); failed = true
        setMessages(m => m.map((entry,i) => i===m.length-1 && entry.role==='assistant' ? {...entry,error:friendly,steps:entry.steps?.map(s=>s.state==='running'?{...s,state:'failed' as const}:s)} : entry))
      }
    } finally {
      clearTimeout(idleTimer)
      if (abortRef.current !== controller) {
        if (explicitHttpRejection) {
          const liveAccount = getAccount()
          if (sourceAccountKey === conversationDraftOwnerKey(liveAccount) && sourceToken === getToken() && sourceDraftEpoch === conversationDraftEpoch(liveAccount)) {
            const sourceText = readConversationDraft(sourceAccount, sourceConversationId, sourceProject)
            const sourceFiles = readConversationDraftFiles(sourceAccount, sourceConversationId, sourceProject)
            if (!sourceConversationId && sourceProject && !runCid) {
              const pendingText = readBoundTextDraft(), pendingFiles = readBoundFileDraft()
              preserveRejectedDraft(sourceAccount, sourceProject, text, fs)
              preserveRejectedDraft(sourceAccount, sourceProject, pendingText, pendingFiles)
              setInput(''); setFileSels([])
              onChanged(); return
            }
            const newerSourceTurn = sourceConversationId ? activeConversationControlTokens.get(sourceConversationId) : null
            if (!sourceText && sourceFiles.length === 0 && (!newerSourceTurn || newerSourceTurn.token === turnControlToken)) {
              // The failed request still belongs to its original draft; never restore into the current tab's conversation.
              setInput(text)
              setFileSels(fs)
              if (convIdRef.current === sourceConversationId && (draftStorageScope || null) === sourceProject) setSelection(sel)
            }
          }
        }
        onChanged(); return
      }
      const wasInterrupted = interruptRef.current
      interruptRef.current = false
      // 服务端 trajectory.elapsed（若已在 streaming 中收到）优先；客户端计时只在缺值时作为近似
      const _turnMs = Date.now() - startedAt
      const serverElapsed = trajectory?.elapsed
      const finalElapsed = serverElapsed != null ? serverElapsed : Math.round(_turnMs / 1000)
      setTotalDurationMs((t) => t + (serverElapsed != null ? serverElapsed * 1000 : _turnMs))
      const completedRunId = activeRunRef.current
      setMessages((m) => {
        const copy = [...m]
        const last = copy[copy.length - 1]
        if (last && last.role === 'assistant') {
          copy[copy.length - 1] = {
            ...last,
            sourceRunId: completedRunId || sourceRunId || last.sourceRunId,
            trajectory: { elapsed: finalElapsed, steps: (last.trajectory?.steps || []) },
          }
        }
        return copy
      })
      onChanged()
      if (!sourceConversationId && runCid && item.execution_mode && item.execution_owner === conversationDraftOwnerKey(getAccount())) {
        void executionMode.persistCreated(runCid, item.execution_mode, executionMode.owner)
      }
      if (wasInterrupted) {
        // 被「插话」中断：新 doSend 已接管 busy/runState/streamingRef/timer，这里只结算时长、不处理队列
        return
      }
      if (!streamDone && sourceRunId && runCid) {
        // EOF is a transport boundary, not completion. Reuse the accepted turn's
        // in-memory authority and the existing history poll; never POST chat again.
        streamingRef.current = false
        activeRunRef.current = sourceRunId
        setBusy(true)
        setRunState(s => ({status:'连接已中断，正在读取原运行…',elapsed:s?.elapsed || 0}))
        setHistoryRetry(value => value + 1)
        return
      }
      // 运行结束且仍在查看该会话 → 立即标记已读（后台完成的会话保持未读红点）
      if (runCid && convIdRef.current === runCid && document.visibilityState === 'visible' && getToken() === sourceToken) onRead?.(runCid)
      if (failed) {
        // 失败保留完整草稿，但不覆盖用户已输入的新内容/附件/选择
        const currentInput = composerRef.current?.value || ''
        const hasChips = !!document.querySelector('.composer-chips')
        if (!currentInput.trim() && !hasChips) {
          setComposerInput(text); setSelection(sel); setFileSels(fs)
        }
      }
      localTurnRevisionRef.current += 1
      if(runCid){clearOriginalTurnControl(accountControlKey,terminalIdRef.current,runCid);const tracked=activeConversationControlTokens.get(runCid);if(tracked?.token===turnControlToken)activeConversationControlTokens.delete(runCid)}
      activeRunRef.current = null
      setBusy(false); setRunState(null)
      const predictionActivity = prediction.activityRevision
      const stoppedByUser = stopIntentRef.current
      stopIntentRef.current = false
      stopControlRunRef.current = null
      stopRequestedRef.current = false; setStopRequested(false)
      streamingRef.current = false
      if (timerRef.current) { window.clearInterval(timerRef.current); timerRef.current = null }
      // EOF does not authorize a local unlock. Refresh the trusted lock now,
      // rather than retaining the previous busy snapshot until the next poll.
      const completedRevision = localTurnRevisionRef.current
      if (streamDone && runCid && accountControlKeyRef.current === sourceAccountKey && convIdRef.current === runCid && getToken() === sourceToken) {
        const lockAbort = new AbortController()
        const lockTimeout = setTimeout(() => lockAbort.abort(), 2500)
        void fetch(`${API}/conversations/${encodeURIComponent(runCid)}?status_only=true`, {
          headers: { Authorization: 'Bearer ' + sourceToken }, signal: lockAbort.signal,
        }).then(async response => {
          if (!response.ok) return
          const current = await response.json()
          if (completedRevision === localTurnRevisionRef.current && accountControlKeyRef.current === sourceAccountKey && convIdRef.current === runCid && getToken() === sourceToken && typeof current?.turn_lock?.busy === 'boolean') {
            setTurnLockForConversation(runCid!, current.turn_lock, 'status')
            if (!current.turn_lock.busy && !failed && eventCursor.outcome()==='ok' && sourceRunId && !waitingForUser && !stoppedByUser && !queueRef.current.length && prediction.activityRevision===predictionActivity) {
              setPredictionSource({conversationId:runCid!,runId:sourceRunId,owner:JSON.stringify([sourceAccountKey,sourceToken])})
            }
          }
        }).catch(() => { /* Keep the last lock; the existing poll can recover. */ })
          .finally(() => clearTimeout(lockTimeout))
      }
      // 只有传输结束且可信运行状态成功时，才消费下一条。
      // AbortError/EOF无done/网络错误/停止 → 保留队列等待用户操作
      if (streamDone && !failed && !pauseQueue && !stoppedByUser) {
        const next = shiftQueue()
        if (next) void doSend(next)
      }
    }
  }

  // Trigger ranges are caret-local; explicit menu scopes expire with that token.
  const updateComposerTrigger = (v: string, caret: number) => {
    const before = v.slice(0, caret)
    const at = before.match(/(?:^|[\s（(，,：:])@([^\s@]*)$/)
    if (at) {
      setMention({ q: at[1], idx: 0, start: (at.index || 0) + at[0].indexOf('@'), end: caret })
      setSlash(null); slashScopeRef.current = null; return
    }
    setMention(null)
    const sl = before.match(/(?:^|[\s（(，,：:])\/([^\s/]*)$/)
    if (sl && !/^https?:/i.test(sl[1])) {
      const start = (sl.index || 0) + sl[0].indexOf('/')
      if (slashScopeRef.current?.start !== start) slashScopeRef.current = null
      setSlash({ q: sl[1], idx: 0, start, end: caret, scope: slashScopeRef.current?.scope })
    } else { setSlash(null); slashScopeRef.current = null }
  }
  const handleComposerChange = (v: string) => {
    if (composerRef.current) rememberComposerSelection(composerRef.current)
    if (voiceDraft && v !== inputRef.current) {
      const updatedDraft = updateVoiceDraftText(inputRef.current, v, voiceDraft)
      voiceDraftsRef.current.set(voiceKey, updatedDraft)
      setVoiceDraft(updatedDraft)
    }
    setComposerInput(v); setPlusOpen(false)
    updateComposerTrigger(v, composerRef.current?.selectionStart ?? v.length)
  }
  const insertTrigger = (ch: '/', scope?: 'assets') => {
    const el = composerRef.current
    const pos = el?.selectionStart ?? input.length
    const end = el?.selectionEnd ?? pos
    const prefix = pos > 0 && !/\s/.test(input[pos - 1]) ? ' ' : ''
    const start = pos + prefix.length
    pendingCursorRef.current = start + 1
    slashScopeRef.current = { scope, start }
    setComposerInput(input.slice(0, pos) + prefix + ch + input.slice(end))
    setMention(null); setSlash({ q: '', idx: 0, start, end: start + 1, scope })
  }
  const mentionFiles = (mention && fileLoad === 'ready'
    ? files.slice().sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
      .filter(f => !mention.q || `${f.name} ${folderName(f.folder_id)}`.toLowerCase().includes(mention.q.toLowerCase()))
      .slice(0, 50)
    : [])
  const slashCommands = [
    { id: plan ? 'plan-off' : 'plan-on', label: plan ? '关闭计划模式' : '开启计划模式', alias: '计划 plan', hint: '本会话 · 发送后生效' },
    { id: 'goal', label: goal ? '修改目标' : '设定目标', alias: '目标 goal', hint: '填写要完成的事' },
    { id: 'compact', label: '整理上下文', alias: '压缩 compact', hint: '保留原始记录' },
    ...(goal ? [{ id: goalRunning ? 'goal-pause' : 'goal-resume', label: goalRunning ? '暂停目标' : '继续目标', alias: '目标', hint: '发送后生效' },
      { id: 'goal-clear', label: '清除当前目标', alias: '目标', hint: '历史记录保留' }] : []),
  ]
  const slashQ = (slash?.q || '').toLowerCase()
  const slashItems = slash ? [
    ...(!slash.scope ? slashCommands.map(c => ({ key: `cmd:${c.id}`, type: 'command', ...c })) : []),
    ...chatAssets.filter(r => chatShortcuts.has(`${r.asset_type}:${r.asset_id}`) && ['chat','both'].includes(r.mount)).map(r => ({ key: `${r.asset_type}:${r.asset_id}`, type: r.asset_type, id: r.asset_id, label: r.name, alias: '', hint: r.asset_type === 'capability' ? '能力' : '资源' })),
  ].filter(x => !slashQ || `${x.label} ${x.alias}`.toLowerCase().includes(slashQ)).slice(0, 50) : []
  const dismissTriggers = () => { setMention(null); setSlash(null); slashScopeRef.current = null }
  const pickMention = (f: any) => {
    addFileSel(f)
    if (mention) { pendingCursorRef.current = mention.start; setComposerInput(v => v.slice(0, mention.start) + v.slice(mention.end)) }
    dismissTriggers()
  }
  const pickSlash = (item: { type: string; id: string; label: string }) => {
    setSelection({ type: item.type, id: item.id, label: item.label })
    if (slash) { pendingCursorRef.current = slash.start; setComposerInput(v => v.slice(0, slash.start) + v.slice(slash.end)) }
    dismissTriggers()
    composerRef.current?.focus()
  }
  useEffect(() => {
    document.getElementById(mention ? `composer-file-${mention.idx}` : `composer-choice-${slash?.idx}`)?.scrollIntoView({ block: 'nearest' })
  }, [mention?.idx, slash?.idx])

  // 上下文用量估算：中英混排粗略按 1.5 字符 ≈ 1 token（仅作指示，非精确计费）；含当前正在输入的文本
  const CONTEXT_LIMIT = 128000
  const SYSTEM_OVERHEAD = 1500  // 系统提示词 + 能力上下文等固定开销的粗略估算
  const ctxChars = messages.reduce((s, m) => m.role === 'user' ? s + m.content.length : s + m.answer.length + m.reasoning.length, 0) + input.length
  const ctxTokens = Math.round(ctxChars / 1.5)

  const showWelcome = !peerTurnBusy && !historyLoading && !error && !busy && messages.length === 0
    && (!conversationId || loadedHistoryId === conversationId)
  const professionalMarker = professionalCommandLabel(displayProfile || professionalProfile)

  const predictionScope = {
    owner:JSON.stringify([accountControlKey,getToken()]),conversationId,
    contextKey:JSON.stringify([project,temporaryModel,executionMode.selected,selection,fileSels,listening,voiceProcessing,voiceDraft,mobileInputMode,getAccount()?.permissions,conversationDraftEpoch(getAccount())]),
    input,enabled:predictionEnabled==='1',
    blocked:busy || peerTurnBusy || historyLoading || !!uploading || !!queue.length || !!mention || !!slash || plusOpen || composerComposing || listening || voiceProcessing || !!voiceDraft || mobileInputMode==='voice',
  }
  const prediction=useComposerPrediction(predictionScope,predictionSource,jfetch,API)
  const predictionText=predictionScope.enabled && !predictionScope.blocked && input==='' ? prediction.candidate?.text : undefined
  const acceptPrediction=()=>{
    const text=prediction.accept({...predictionScope,owner:JSON.stringify([conversationDraftOwnerKey(getAccount()),getToken()]),input:composerRef.current?.value ?? inputRef.current})
    if (text === null) return false
    setComposerInput(text)
    composerRef.current?.focus()
    return true
  }
  const attachControl = <button ref={plusBtnRef} className={`attach-btn${mobile ? ' mobile-composer-plus' : ''}${plusOpen ? ' active' : ''}`} disabled={peerTurnBusy} onClick={() => { prediction.dismiss(); setPlusOpen((v) => !v); dismissTriggers() }} onKeyDown={e => { if (e.key === 'Escape' && plusOpen) { e.preventDefault(); setPlusOpen(false) } }} title={peerTurnBusy ? peerTurnMessage : chatText('chat.tools.open')} aria-label={chatText('chat.tools.open')} aria-expanded={plusOpen} aria-haspopup="menu">
    <PlusIcon />
  </button>
  const composerLeadingTools = professionalProfile ? <div className="composer-leading-tools">
    {attachControl}<div className="professional-profile-marker" aria-label="专业会话固定标识"><span>{professionalMarker || '专业会话'}</span></div>
  </div> : attachControl
  const composerTextarea = <textarea
    rows={mobile || professionalProfile ? 1 : undefined}
    ref={composerRef}
    className={`composer-input${mobile ? ' mobile-composer-input' : ''}`}
    disabled={peerTurnBusy}
    value={input}
    onChange={(e) => { prediction.dismiss(); rememberComposerSelection(e.currentTarget); handleComposerChange(e.target.value) }}
    onCompositionStart={()=>{prediction.dismiss();setComposerComposing(true)}}
    onCompositionEnd={()=>setComposerComposing(false)}
    onPaste={(e) => {
      prediction.dismiss()
      const clipboard = e.clipboardData
      const text = clipboard.getData('text/plain')
      const images = Array.from(clipboard.files).filter(file => file.type.startsWith('image/'))
      if (images.length) {
        if (!text) e.preventDefault()
        for (const image of images) void attachLocal(image)
        return
      }
      // Library references are plain text; bind only an exact, unambiguous accessible file.
      const reference = text.trim()
      if (clipboard.files.length || !reference.startsWith('@') || fileLoad !== 'ready') return
      const matches = files.filter(f => `@${f.name}` === reference)
      if (matches.length !== 1) return
      e.preventDefault()
      addFileSel(matches[0])
      dismissTriggers()
    }}
    aria-label={chatText('chat.message')}
    aria-autocomplete="list"
    aria-controls={mention ? 'composer-files' : slash ? 'composer-choices' : undefined}
    aria-expanded={!!(mention || slash)}
    aria-activedescendant={mention && mentionFiles[mention.idx] ? `composer-file-${mention.idx}` : slash && slashItems[slash.idx] ? `composer-choice-${slash.idx}` : undefined}
    onClick={(e) => { rememberComposerSelection(e.currentTarget); updateComposerTrigger(input, e.currentTarget.selectionStart) }}
    onSelect={(e) => rememberComposerSelection(e.currentTarget)}
    onKeyUp={(e) => { rememberComposerSelection(e.currentTarget); if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) updateComposerTrigger(input, e.currentTarget.selectionStart) }}
    onFocus={(e) => rememberComposerSelection(e.currentTarget)}
    onBlur={(e) => {
      delete e.currentTarget.dataset.predictionTab
      dismissTriggers()
    }}
    onKeyDown={(e) => {
      // 对齐 DSH registerComposerKeymap：IME 组合输入中（中文选字）不触发发送
      if (e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229) return
      if (e.key==='Escape') prediction.dismiss()
      if (shouldAcceptPrediction({...e.nativeEvent,key:e.key,shiftKey:e.shiftKey,ctrlKey:e.ctrlKey,altKey:e.altKey,metaKey:e.metaKey},!!predictionText,!!(mention||slash)) && acceptPrediction()) {
        e.preventDefault()
        e.currentTarget.dataset.predictionTab = ''
        return
      }
      // 正文开头 Backspace：移除最后一个框内标签（先文件、后选择）
      if (e.key === 'Backspace' && (selection || fileSels.length) && e.currentTarget.selectionStart === 0 && e.currentTarget.selectionEnd === 0) {
        e.preventDefault()
        if (fileSels.length) setFileSels((s) => s.slice(0, -1))
        else setSelection(null)
        return
      }
      // 候选面板打开时的键盘操作（上下循环高亮 / Enter 选中 / Escape 关闭）
      if (mention || slash) {
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          e.preventDefault()
          const items = mention ? mentionFiles : slashItems
          if (!items.length) return
          const delta = e.key === 'ArrowDown' ? 1 : -1
          const idx = (mention ? mention.idx : slash!.idx)
          const next = (idx + delta + items.length) % items.length
          if (mention) setMention({ ...mention, idx: next })
          else setSlash({ ...slash!, idx: next })
          return
        }
        if ((e.key === 'Enter' || e.key === 'Tab') && !e.shiftKey) {
          if (mention && mentionFiles[mention.idx]) { e.preventDefault(); pickMention(mentionFiles[mention.idx]); return }
          if (slash && slashItems[slash.idx]) { e.preventDefault(); pickSlash(slashItems[slash.idx]); return }
          if (e.key === 'Enter') e.preventDefault()
          else dismissTriggers()
          return
        }
        if (e.key === 'Escape') { e.preventDefault(); dismissTriggers(); return }
      }
      if (e.key === 'Enter') {
        // 回车键行为（个人设置）：send = 回车发送/Shift+Enter 换行；newline = 回车换行/Shift+Enter 发送
        if (shouldSendOnEnter(enterBehavior, e.shiftKey)) {
          e.preventDefault()
          send()
        }
      }
    }}
    placeholder={professionalProfile && !showWelcome && !predictionText ? chatText('chat.professionalPrompt') : undefined}
  />
  const toggleMobileInputMode = () => {
    const transition = mobileInputModeTransition(mobileInputMode)
    if (transition.mode === 'voice') {
      if (composerRef.current) rememberComposerSelection(composerRef.current)
      dismissTriggers()
      setMobileInputMode(transition.mode)
      if (transition.requestMicrophone) void startVoice()
      return
    }
    if (transition.cancelActiveVoice) cancelVoice('语音输入已取消，原草稿已保留。')
    setMobileInputMode(transition.mode)
    if (!transition.focusTextInput) return
    window.requestAnimationFrame(() => {
      const textarea = composerRef.current
      if (!textarea) return
      textarea.focus()
      const { start, end } = composerSelectionRef.current
      textarea.setSelectionRange(Math.min(start, textarea.value.length), Math.min(end, textarea.value.length))
      composerSelectionRef.current = { start: Math.min(start, textarea.value.length), end: Math.min(end, textarea.value.length) }
    })
  }
  const voiceControl = mobile ? <button type="button"
    className={`voice-btn mobile-voice-toggle${mobileInputMode === 'voice' ? ' is-voice-mode' : ''}${listening ? ' listening' : ''}`}
    disabled={peerTurnBusy || (!voiceAvailability.enabled && mobileInputMode !== 'voice')}
    onClick={toggleMobileInputMode}
    title={peerTurnBusy ? peerTurnMessage : mobileInputMode === 'voice' ? '切回文字输入并取消语音操作' : '切换到语音输入'}
    aria-label={peerTurnBusy ? peerTurnMessage : mobileInputMode === 'voice' ? '切回文字输入并取消语音操作' : '切换到语音输入'}>
    {mobileInputMode === 'voice'
      ? <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M7 9h1m3 0h1m3 0h1M7 12h1m3 0h1m3 0h1M8 16h8" /></svg>
      : <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3" /><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4M8 22h8" /></svg>}
  </button> : <button className={`voice-btn${listening ? ' listening' : ''}`} disabled={peerTurnBusy || (!voiceAvailability.enabled && !listening && !voiceProcessing)} onClick={toggleVoiceInput} title={peerTurnBusy ? peerTurnMessage : !voiceAvailability.enabled ? VOICE_DISABLED : '语音输入'} aria-label="语音输入"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="9" y="2" width="6" height="12" rx="3" /><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4M8 22h8" /></svg></button>
  const mobileVoicebar = <div className="mobile-voicebar" role="group" aria-label="语音输入">
    <button type="button" className={`mobile-voice-record${listening ? ' is-recording' : ''}`} disabled={peerTurnBusy || !voiceAvailability.enabled || (voiceProcessing && !listening)}
      title={!voiceAvailability.enabled ? VOICE_DISABLED : undefined}
      onClick={() => { if (listening) toggleVoiceInput(); else if (!voiceProcessing) void startVoice() }}
      aria-label={listening ? '完成录音并识别' : voiceProcessing ? '正在处理语音' : '点击说话'}>
      <span className={`mobile-voice-wave${listening ? ' is-recording' : ''}`} aria-hidden="true"><i /><i /><i /><i /><i /></span>
      <span>{listening ? '完成' : voiceProcessing ? '正在处理' : '点击说话'}</span>
    </button>
    <span className="mobile-voice-caption" role="status" aria-live="polite">
      {listening ? '录音最长60秒 · 点击完成结束' : voiceProcessing ? (voiceFeedback || '正在识别，完成后会回到可编辑草稿') : (voiceFeedback || '点击中间按钮开始录音')}
    </span>
    <span className="mobile-voice-help">识别结果只填入草稿，不会自动发送。</span>
  </div>
  const sendControl = <button className={`send-btn${mobile ? ' mobile-composer-send' : ''}`} onClick={busy ? () => void stopConversation() : send}
    disabled={(!busy && !conversationId && !project && !onCreateProfessionalConversation) || peerTurnBusy || (busy ? stopRequested : executionMode.busy || !executionMode.selected || historyLoading || !!uploading || currentDraftHasActiveUpload() || (!input.trim() && !selection && fileSels.length === 0))}
    title={peerTurnBusy ? peerTurnMessage : busy ? chatText(stopRequested ? 'chat.stoppingAfterStep' : activeRunRef.current ? 'chat.stop' : 'chat.stopWhenReady') : chatText('chat.send')}
    aria-label={chatText(busy ? stopRequested ? 'chat.stopping' : 'chat.stop' : 'chat.send')}>
    {busy ? <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
      : <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 19V5M5 12l7-7 7 7" /></svg>}
  </button>

  return (
    <section
      className={`view home-bg chat-view${showWelcome ? ' chat-welcome' : ''}${professionalProfile ? ' chat-professional' : ''}${dragOver ? ' drag-over' : ''}`}
      style={{ flexDirection: 'column', padding: 0 }}
      onDragEnter={onComposerDragEnter}
      onDragOver={onComposerDragOver}
      onDragLeave={onComposerDragLeave}
      onDrop={onComposerDrop}
    >
      <div ref={scrollRef} id={scrollId} className="chat-scroll" style={isNarrow ? { paddingTop: 52 } : undefined}>
        {historyLoading && <div className="muted" role="status">正在加载会话…</div>}
        {showWelcome &&
          <div className={`home-intro${mobile ? ' mobile-home-intro' : ''}`}>
            {mobile && <div className="mobile-home-brandglyph"><BrandLogo variant="icon" height={70} /></div>}
            <div className="eyebrow">你的工作助手</div>
            <h2>{professionalProfile
              ? professionalProfile.label || chatText('chat.professionalWork')
              : <>今天，先办好<span>哪件事</span>？</>}</h2>
            <p>说清需求，添加材料，让工作从这里开始。</p>
          </div>}
        {messages.length > 0 && conversationId && (() => {
          const curConv = conversations?.find((c) => c.id === conversationId)
          const curProject = curConv?.project && projects ? projects.find((p) => p.id === curConv.project) : null
          const forkSource = (curConv as any)?.fork_source || (curConv as any)?.forkSource
          return (
            <div className="conv-meta">
              <ConversationIdCopy key={conversationId} id={conversationId} />
              {curProject && <><span className="conv-meta-sep">·</span><span className="conv-meta-project">{curProject.name}</span></>}
              {curConv?.archived && <><span className="conv-meta-sep">·</span><span className="conv-meta-archived">{chatText('chat.archiveGroup')}{onRestoreConv && <button className="conv-meta-restore" onClick={() => onRestoreConv(conversationId)}>{mobileText('unarchive')}</button>}</span></>}
              {forkSource && <><span className="conv-meta-sep">·</span><span className="conv-meta-fork">{chatText('chat.forkSource', {id: "\u2068" + forkSource + "\u2069"})}</span></>}
              <span className="conv-meta-sep">·</span>
              <span>{chatText('chat.elapsedTotal')} <b className="conv-meta-num">{fmtDur(totalDurationMs + (busy ? (runState?.elapsed || 0) * 1000 : 0))}</b></span>
            </div>
          )
        })()}
        {messages.map((message, i) => {
          const m = message.role === 'assistant' ? { ...message, output: reconcileConversationRetries(message.steps, message.output) } : message
          const runId = m.role === 'assistant' ? m.sourceRunId || m.output?.run_id || '' : ''
          const interactions = m.role === 'assistant' ? m.interactions || readInteractions(m.output?.interactions, runId) : undefined
          const processPlan = professionalProfile && interactions?.plan?.items.length ? interactions.plan : null
          const activeTurn = (busy || (peerTurnBusy && turnLock?.terminal_id === terminalIdRef.current)) && i === messages.length - 1
          const retained = m.role === 'assistant' ? m.output?.public_partial_retained : null
          const retainedStream = retained?.source === 'public_stream' && retained.terminal_complete === false && retained.characters > 0
          let processText = ''
          if (professionalProfile && m.role === 'assistant' && m.answer && !m.summary) {
            if (m.output?.failure && retainedStream) processText = retainedConversationText(m.answer, m.output.failure)
            else if (activeTurn && !m.error && !m.output?.failure && !m.output?.clarification) processText = m.answer
          }
          return (
          <div
            key={i}
            className="chat-message"
            style={{ marginBottom: 25 }}
            data-shell-overlay-conversation-id={conversationId || undefined}
            data-shell-overlay-message-id={m.role === 'assistant' ? m.id || undefined : undefined}
            data-shell-overlay-run-id={m.role === 'assistant' ? m.sourceRunId || m.output?.run_id || undefined : undefined}
          >
            {m.role === 'user' ? (
              <div className="user-message">
                <div className="user-bubble">{renderUserText(m.content)}{m.attachments && m.attachments.length > 0 && <div className="cap-out-files">{m.attachments.map(file => <FileChip key={file.id} file={file}/>)}</div>}</div>
                <UserMessageActions key={`${answerScopeKey}:${m.id || i}`} content={m.content} createdAt={m.createdAt} />
              </div>
            ) : (
              <div>
                <div className="chat-signature">
                  <div className={`chat-assistant-avatar${busy && i === messages.length - 1 && !m.error ? ' chat-assistant-avatar--running' : ''}`} aria-hidden="true"><BrandLogo variant="icon" height={20} /></div>
                  <strong>{BRAND_NAME}</strong>
                  <span>{activeTurn && (!m.answer || processText) && !m.error ? '正在处理' : '本轮记录'}</span>
                </div>
                <TrajectorySteps steps={m.steps} output={m.output} resources={m.resources} cfg={dialogueCfg.tool_display} totalElapsed={busy && i === messages.length - 1 ? runState?.elapsed : m.trajectory?.elapsed} isHistorical={!activeTurn}>
                  {(processPlan || processText) ? <>
                    {processPlan && <ConversationRunPlan plan={processPlan} />}
                    {processText && <details><summary>未核验的过程记录</summary><CopyablePre className="traj-full">{processText}</CopyablePre></details>}
                  </> : null}
                </TrajectorySteps>
                <ConversationInteractions key={`${accountControlKey}:${conversationId}:${runId || i}`} runId={runId} snapshot={interactions} showPlan={!professionalProfile} control={busy && !stopRequested && !peerTurnBusy && activeRunRef.current === (m.sourceRunId || m.output?.run_id) && hasAcceptedTurnControl(conversationId) ? {terminal_id:terminalIdRef.current,control_token:activeConversationControlTokens.get(conversationId || '')!.token} : undefined} onCancel={()=>void stopConversation()} onSnapshot={value=>setMessages(current=>current.map((message,index)=>index===i && message.role==='assistant' ? {...message,interactions:value}:message))}/>
                {m.output?.execution_mode && <ExecutionModeReceipt value={m.output.execution_mode}/>}
                <ReasoningRow text={m.reasoning} running={busy && !m.answer && !m.error} cfg={dialogueCfg.reasoning} />
                {m.error && !m.output?.failure && <TurnErrorRow message={m.error} />}
                {m.summary ? <details className="summary-fold"><summary className="summary-toggle">查看摘要</summary><div className="summary-body"><Markdown gfm={dialogueCfg.markdown?.gfm !== false}>{m.summary}</Markdown></div></details> : (m.output?._conversation_office ? <>
                  {m.output.failure || m.answer === '本轮调用失败。' ? <>
                    {!processText && m.answer && m.answer !== '本轮调用失败。' && (m.steps?.some(step => step.key === 'recorded_conclusions' && step.state === 'partial') || retainedStream) && renderAnswer(m, i, retainedConversationText(m.answer,m.output.failure))}
                    <ConversationFailureNotice failure={m.output.failure} />
                  </> : m.output.clarification ? <ConversationClarification answer={m.answer} clarification={m.output.clarification}
                    gfm={dialogueCfg.markdown?.gfm !== false} disabled={busy || peerTurnBusy}
                    onChoose={text => { setComposerInput(text); composerRef.current?.focus() }} />
                    : !processText && m.answer && renderAnswer(m, i)}
                  {m.output.unapplied_input?.length > 0 && <div className="muted">有补充要求尚未应用，已保留：{m.output.unapplied_input.join("；")}</div>}
                  {m.output.interpretation && <details className="summary-fold"><summary className="summary-toggle">本次按以下意思理解</summary><div className="summary-body">{m.output.interpretation.interpreted}</div></details>}
                  <ConversationReceipt output={m.output} />
                  {latestDeliveredFiles(m.output.files).length > 0 && <><div className="cap-out-files">{latestDeliveredFiles(m.output.files).map(f => <FileChip key={f.id} file={f}/>)}</div><div className="muted">点击文件查看预览、版本与保存状态。{latestDeliveredFiles(m.output.files).some(f => /\.(xlsx?|csv)$/i.test(f.name) && f.formula_status === 'not_recalculated') ? ' 表格公式尚未重算。' : ''}</div></>}
                </> : m.output ? <CapabilityOutput output={m.output} renderAnswer={text => renderAnswer(m, i, text)}/> : (!processText && (m.answer ? renderAnswer(m, i) : (busy && !m.error ? <div className="turn-status" role="status" aria-live="polite"><StateDot state="ongoing" size={12} className="turn-status-dot" />{runState?.status || '深度求索中…'}{runState ? <span className="turn-status-clock" aria-hidden="true">{runState.elapsed}s</span> : null}</div> : (!m.error && <div className="muted">（无输出）</div>)))))}
                {m.output && <ConversationSources key={`${answerScopeKey}:${m.id || i}`} scopeKey={answerScopeKey} output={m.output} onOpenFile={openDocument || undefined}/>}
                {!processText && m.answer && <MessageActions key={`${conversationId}:${m.id || i}`} content={copyableAnswer(m.answer,m.output)} conversationId={conversationId} messageId={m.id} onFork={() => { if (m.id) forkAt(m.id) }}>{m.output?._conversation_office && <ConversationTurnUsage usage={m.output.usage} />}</MessageActions>}
                {(!m.answer || processText) && m.output?._conversation_office && m.output.usage && <ConversationTurnUsage usage={m.output.usage} />}
              </div>
            )}
          </div>
          )
        })}
        {!historyLoading && professionalPlan && <CompletionFileRegistration.Provider value={completionFiles.register}>
          {professionalPlan(busy || peerTurnBusy ? undefined : professionalPlanReceiptKey(messages))}
        </CompletionFileRegistration.Provider>}
      </div>
      {!showWelcome && <ConversationQuickScroll key={`${accountControlKey}:${conversationId || 'draft'}`} scrollRef={scrollRef} scrollId={scrollId} scopeKey={`${accountControlKey}:${conversationId || 'draft'}`} onNavigate={atBottom => setShowJumpBottom(!atBottom)} />}
      <div className="chat-compose-wrap">
        {showJumpBottom && (
          <button className="jump-bottom-btn" onClick={jumpToBottom} title="跳转到最新消息" aria-label="跳转到最下面">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m6 9 6 6 6-6"/></svg>
          </button>
        )}
      <div className="chat-compose-area">
        <div>
          {!conversationId && <label className="conversation-project-picker">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
            <select aria-label={chatText('chat.currentProject')} value={project || ''} disabled={busy || !onNewInProject || (!!professionalProfile && !projects?.length)}
              onChange={event => { if (event.target.value === '__new_project__') onCreateProject?.(); else if (event.target.value) onNewInProject?.(event.target.value) }}>
              {!project && <option value="" disabled>{chatText(professionalProfile?'chat.useDefaultProject':'chat.chooseProject')}</option>}
              {project && !(projects || []).some(row => row.id === project) && <option value={project}>{projectName || chatText('chat.currentProject')}</option>}
              {(projects || []).map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
              {!professionalProfile && onCreateProject && <option value="__new_project__">{chatText('chat.addProjectOption')}</option>}
            </select>
          </label>}
          <Err msg={error} />
          {historyLoadFailed && <button type="button" className="btn sm" onClick={() => setHistoryRetry(n => n + 1)}>重试加载</button>}
          {voiceFeedback && <div className="voice-feedback" role="status" aria-live="polite">{voiceFeedback}</div>}
      {queue.length > 0 && (
        <div className="queue-dock" role="status" aria-live="polite">
          <div className="queue-panel">
            {queue.length === 1 ? (
              (() => {
                const q = queue[0]
                return editingQueueId === q.id ? (
                  <div className="queue-row">
                    <textarea className="queue-editor" disabled={peerTurnBusy} value={editQueueText} onChange={(e) => setEditQueueText(e.target.value)} onKeyDown={(e) => { if (e.nativeEvent.isComposing) return; if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); saveEditQueue() } if (e.key === 'Escape') { e.preventDefault(); setEditingQueueId(null) } }} autoFocus />
                    <span className="queue-row-actions">
                      <button className="queue-action" aria-label="保存" title="保存" disabled={peerTurnBusy} onClick={saveEditQueue}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polyline points="20 6 9 17 4 12"/></svg></button>
                      <button className="queue-action" aria-label="取消" title="取消" disabled={peerTurnBusy} onClick={() => setEditingQueueId(null)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button>
                    </span>
                  </div>
                ) : (
                  <div className="queue-row">
                    <span className="queue-preview" title={q.text || q.selection?.label || q.fileSels.map(f => f.name).join("、")}>{q.text || q.selection?.label || q.fileSels.map(f => f.name).join("、") || "附件"}</span>
                    <span className="queue-row-actions">
                      <button className="queue-action" aria-label="编辑" title="编辑" disabled={peerTurnBusy} onClick={() => startEditQueue(q.id, q.text)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg></button>
                      <button className="queue-action" aria-label={busy ? "补充当前任务" : "立即发送"} title={busy && (q.file_ids.length > 0 || q.selection) ? "含附件或能力选择，保留排队发送" : busy ? "补充当前任务" : "立即发送"} disabled={peerTurnBusy || (busy && (!activeRunRef.current || q.file_ids.length > 0 || !!q.selection || stopRequested))} onClick={() => interject(q.id)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg></button>
                      <button className="queue-action" aria-label="删除" title="删除" disabled={peerTurnBusy} onClick={() => deleteQueue(q.id)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button>
                    </span>
                  </div>
                )
              })()
            ) : (
              <details>
                <summary className="queue-header">
                  <span className="queue-count">{queue.length} 条排队消息</span>
                  <span className="queue-chevron"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="m9 18 6-6-6-6"/></svg></span>
                </summary>
                <ol className="queue-list">
                  {queue.map((q) => (
                    <li key={q.id} className="queue-row">
                      {editingQueueId === q.id ? (
                        <textarea className="queue-editor" disabled={peerTurnBusy} value={editQueueText} onChange={(e) => setEditQueueText(e.target.value)} onKeyDown={(e) => { if (e.nativeEvent.isComposing) return; if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); saveEditQueue() } if (e.key === 'Escape') { e.preventDefault(); setEditingQueueId(null) } }} autoFocus />
                      ) : (
                        <span className="queue-preview" title={q.text || q.selection?.label || q.fileSels.map(f => f.name).join("、")}>{q.text || q.selection?.label || q.fileSels.map(f => f.name).join("、") || "附件"}</span>
                      )}
                      <span className="queue-row-actions">
                        {editingQueueId === q.id ? (
                          <>
                            <button className="queue-action" aria-label="保存" title="保存" disabled={peerTurnBusy} onClick={saveEditQueue}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polyline points="20 6 9 17 4 12"/></svg></button>
                            <button className="queue-action" aria-label="取消" title="取消" disabled={peerTurnBusy} onClick={() => setEditingQueueId(null)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button>
                          </>
                        ) : (
                          <>
                            <button className="queue-action" aria-label="编辑" title="编辑" disabled={peerTurnBusy} onClick={() => startEditQueue(q.id, q.text)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg></button>
                            <button className="queue-action" aria-label={busy ? "补充当前任务" : "立即发送"} title={busy && (q.file_ids.length > 0 || q.selection) ? "含附件或能力选择，保留排队发送" : busy ? "补充当前任务" : "立即发送"} disabled={peerTurnBusy || (busy && (!activeRunRef.current || q.file_ids.length > 0 || !!q.selection || stopRequested))} onClick={() => interject(q.id)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg></button>
                            <button className="queue-action" aria-label="删除" title="删除" disabled={peerTurnBusy} onClick={() => deleteQueue(q.id)}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button>
                          </>
                        )}
                      </span>
                    </li>
                  ))}
                </ol>
              </details>
            )}
          </div>
        </div>
      )}
      {(mobile || isNarrow) && executionMode.error && <p role="alert" className="execution-mode-error">{executionMode.error}</p>}
      {projectDraftGate ? <div className="composer">
        {projectDraftGate.failed
          ? <div role="alert">无法读取当前项目。 <button type="button" className="btn sm" onClick={projectDraftGate.retry}>重试</button></div>
          : <div role="status">正在确认对话项目…</div>}
      </div> : <div className={`composer${mobile ? ' mobile-composer' : ''}${mobile && mobileInputMode === 'text' && input.length > 0 ? ' mobile-composer--filled' : ''}${showWelcome ? ' composer-home' : ''}${dragOver ? ' drag-over' : ''}`}>
            {peerTurnBusy && <div className="conversation-busy-banner" role="status" aria-live="polite">{peerTurnMessage}</div>}
            {dragOver && <div className="composer-drop-hint">松开以添加文件</div>}
            {uploading && (
              <div className="composer-upload-progress" role="status" aria-live="polite">
                <span>正在上传「{uploading.name}」… {uploading.percent}%</span>
                <div className="upload-bar"><i style={{ width: `${uploading.percent}%` }} /></div>
              </div>
            )}
            {voiceDraft && (
              <div className="voice-draft-options" role="group" aria-label="语音原文和整理文">
                <span className="voice-draft-label">语音草稿</span>
                <button type="button" className="voice-draft-choice" aria-pressed={voiceDraft.selected === 'raw' && !voiceDraft.selectedOriginal} onClick={() => selectVoiceVariant('raw')}>{voiceDraft.rawEditedText === null ? '识别原文' : '识别原文（已编辑）'}</button>
                {voiceDraft.rawEditedText !== null && <button type="button" className="voice-draft-choice" aria-pressed={voiceDraft.selected === 'raw' && voiceDraft.selectedOriginal} onClick={() => selectVoiceVariant('raw', true)}>恢复原始转写</button>}
                {voiceDraft.cleanedText
                  ? <button type="button" className="voice-draft-choice" aria-pressed={voiceDraft.selected === 'cleaned' && !voiceDraft.selectedOriginal} onClick={() => selectVoiceVariant('cleaned')}>{voiceDraft.cleanedEditedText === null ? '保真轻整理' : '保真轻整理（已编辑）'}</button>
                  : <span className="voice-draft-status">{voiceDraft.reason || '保留识别原文'}</span>}
                {voiceDraft.cleanedText !== null && voiceDraft.cleanedEditedText !== null && <button type="button" className="voice-draft-choice" aria-pressed={voiceDraft.selected === 'cleaned' && voiceDraft.selectedOriginal} onClick={() => selectVoiceVariant('cleaned', true)}>恢复原始整理</button>}
              </div>
            )}
            {(selection || fileSels.length > 0) && (
              <div className="composer-chips">
                {selection && (
                  <span className="chip chip-sel" title={selection.type === 'command' ? '点发送后生效' : ''}>{selection.type === 'command' ? '待发送·' : ''}{selection.label}<button type="button" className="chip-x" disabled={peerTurnBusy} onClick={() => setSelection(null)} aria-label="移除选择">×</button></span>
                )}
                {fileSels.map((f) => (
                  <span key={f.id} className="chip chip-file"><button type="button" className="composer-file-open" disabled={peerTurnBusy} onClick={()=>openDocument?.({id:f.id,name:f.name})} title={"预览 "+f.name}><FileTypeIcon name={f.name}/>{f.name}{f.folder ? ` · ${f.folder}` : ''}</button><button type="button" className="chip-x" disabled={peerTurnBusy} onClick={() => setFileSels((s) => s.filter((x) => x.id !== f.id))} aria-label="移除文件">×</button></span>
                ))}
              </div>
            )}
            {mobile ? <div className={`mobile-composer-row${mobileInputMode === 'voice' ? ' mobile-composer-row--voice' : ''}${mobileInputMode === 'text' && input.length > 0 ? ' mobile-composer-row--filled' : ''}`}>
              {composerLeadingTools}
              {mobileInputMode === 'text' ? composerTextarea : mobileVoicebar}
              {predictionText && <ComposerPredictionOverlay textarea={composerRef} text={predictionText} mobile onAccept={acceptPrediction}/>}
              {voiceControl}
              {mobileInputMode === 'text' && sendControl}
            </div> : <>
              {composerLeadingTools}
              {composerTextarea}
              {predictionText && <ComposerPredictionOverlay textarea={composerRef} text={predictionText} mobile={false} onAccept={acceptPrediction}/>}
            </>}
            {mention && !peerTurnBusy && (
              <div id="composer-files" className="trigger-pop" role="listbox" aria-label="引用个人空间文件">
                {fileLoad !== 'ready' ? <div className="trigger-empty" role="status">{fileLoad === 'loading' ? '正在加载文件…' : <>文件加载失败 <button type="button" className="btn sm" onMouseDown={e => e.preventDefault()} onClick={() => void loadComposerFiles()}>重试</button></>}</div> : mentionFiles.length === 0
                  ? <div className="trigger-empty">{mention.q ? '没有匹配文件，试试文件名或文件夹' : '个人空间暂无文件，可用 + 上传'}</div>
                  : mentionFiles.map((f, i) => (
                      <div id={`composer-file-${i}`} key={f.id} className={`trigger-item${i === mention.idx ? ' active' : ''}`} role="option" aria-selected={i === mention.idx} onMouseDown={(e) => { e.preventDefault(); pickMention(f) }}>
                        <span className="ti-name"><FileTypeIcon name={f.name}/>{f.name}</span>
                        <span className="ti-hint" title={folderName(f.folder_id)}>{folderName(f.folder_id) || '未分组'}{fileSels.some(x => x.id === f.id) ? ' · 已选' : ''}</span>
                      </div>
                    ))}
              </div>
            )}
            {slash && !peerTurnBusy && (
              <div id="composer-choices" className="trigger-pop" role="listbox" aria-label={slash.scope ? '选择能力' : '选择指令或能力'}>
                {assetLoad !== 'ready' && <div className="trigger-empty" role="status">{assetLoad === 'loading' ? '正在加载能力和资源…' : <>能力或资源加载失败 <button type="button" className="btn sm" onMouseDown={e => e.preventDefault()} onClick={() => void loadComposerAssets()}>重试</button></>}</div>}
                {slashItems.length === 0
                  ? assetLoad === 'ready' && <div className="trigger-empty">{slash.q ? '没有匹配项；可到能力中心添加对话快捷能力' : '尚未添加对话快捷能力，请在能力中心添加'}</div>
                  : slashItems.map((x, i) => (
                      <div id={`composer-choice-${i}`} key={x.key} className={`trigger-item${i === slash.idx ? ' active' : ''}`} role="option" aria-selected={i === slash.idx} onMouseDown={(e) => { e.preventDefault(); pickSlash(x) }}>
                        <span className="ti-name">{x.label}</span>
                        <span className="ti-hint">{x.hint}</span>
                      </div>
                    ))}
              </div>
            )}
            {!mobile && !isNarrow && executionMode.error && <p role="alert" className="execution-mode-error">{executionMode.error}</p>}
            {modelPreferenceError&&<span role="alert">{modelPreferenceError}</span>}
            {/* Ben 2026-11-08：桌面端右侧控件统一收进右对齐容器，避免上下文/模型/语音/发送散落在中间。
                移动端沿用原 mobile-composer-row 栅格，不额外包一层，避免破坏 54px 空态与模型行断言。 */}
            {!mobile && <div className="composer-trailing">
              <ContextMeter usedTokens={ctxTokens + SYSTEM_OVERHEAD} contextWindow={CONTEXT_LIMIT} systemTokens={SYSTEM_OVERHEAD} toolsTokens={0} messageTokens={ctxTokens} />
              <TemporaryModelSelector valueScopedToAccount device="desktop" request={jfetch} value={temporaryModel} disabled={busy} onChange={rememberModel}/>
              {voiceControl}{sendControl}
            </div>}
            {plusOpen && (mobile || plusPos) && (
              <div ref={plusMenuRef} className="plus-menu" role="menu" aria-label={chatText('chat.tools.open')} onClick={(e) => e.stopPropagation()} onKeyDown={e => {
                if (e.key === 'Escape') { e.preventDefault(); setPlusOpen(false); plusBtnRef.current?.focus() }
                else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                  e.preventDefault()
                  const buttons = Array.from(e.currentTarget.querySelectorAll('button'))
                  const index = buttons.indexOf(document.activeElement as HTMLButtonElement)
                  buttons[(index + (e.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length]?.focus()
                } else if (e.key === 'Tab') setPlusOpen(false)
              }} style={{ position: 'fixed', left: plusPos?.left ?? 8, top: plusPos?.top ?? 8, visibility: plusPos ? 'visible' : 'hidden', borderColor: 'var(--border)', boxShadow: 'var(--shadow-sm)', maxHeight: 'calc(100dvh - 16px)', overflowY: 'auto' }}>
                {mobile ? <>
                  <button type="button" className="plus-item" disabled={peerTurnBusy} onClick={() => { setPlusOpen(false); cameraInput.current?.click() }}>{chatText('chat.tools.camera')}</button>
                  <button type="button" className="plus-item" disabled={peerTurnBusy} onClick={() => { setPlusOpen(false); photoInput.current?.click() }}>{chatText('chat.tools.photos')}</button>
                  <button type="button" className="plus-item" disabled={peerTurnBusy} onClick={() => { setPlusOpen(false); attachInput.current?.click() }}>{chatText('chat.tools.files')}</button>
                  <button type="button" className="plus-item" disabled title={chatText('chat.tools.mobileUnavailable')}>{chatText('chat.tools.moreUnavailable')}</button>
                </> : <>
                  <button type="button" className="plus-item" disabled={peerTurnBusy} onClick={() => { setPlusOpen(false); attachInput.current?.click() }}>{chatText('chat.tools.upload')}</button>
                  <button type="button" className="plus-item" disabled={peerTurnBusy||screenshot.busy} onClick={() => { setPlusOpen(false); void screenshot.start() }}>{chatText(screenshot.busy ? 'chat.tools.screenshotBusy' : 'chat.tools.screenshot')}</button>
                  <button type="button" className="plus-item" disabled={peerTurnBusy} onClick={() => { setPlusOpen(false); cameraInput.current?.click() }}>{chatText('chat.tools.image')}</button>
                  <button type="button" className="plus-item" disabled={peerTurnBusy} onClick={() => void selectPersonalSpaceFile()}>{chatText('chat.tools.personalFile')}</button>
                  <div className="plus-sep" style={{ background: 'var(--border)' }} />
                  <button type="button" className="plus-item" onClick={() => { setPlusOpen(false); composerRef.current?.focus(); setSelection({ type: 'command', id: plan ? 'plan-off' : 'plan-on', label: plan ? '关闭计划模式' : '开启计划模式' }) }}>{chatText(plan ? 'chat.tools.disablePlan' : 'chat.tools.enablePlan')}</button>
                  <button type="button" className="plus-item" onClick={() => { setPlusOpen(false); composerRef.current?.focus(); setSelection({ type: 'command', id: 'goal', label: goal ? '修改目标' : '设定目标' }) }}>{chatText(goal ? 'chat.tools.editGoal' : 'chat.tools.setGoal')}</button>
                  {goal && <button type="button" className="plus-item" onClick={() => { setPlusOpen(false); if (busy && goalRunning) { void stopConversation(); return }; composerRef.current?.focus(); setSelection({type:'command',id:goalRunning?'goal-pause':'goal-resume',label:goalRunning?'暂停目标':'继续目标'}) }}>{chatText(goalRunning?'chat.tools.pauseGoal':'chat.tools.resumeGoal')}</button>}
                  <button type="button" className="plus-item" onClick={() => { setPlusOpen(false); composerRef.current?.focus(); setSelection({type:'command',id:'compact',label:'整理上下文'}) }}>{chatText('chat.tools.compact')}</button>
                  <div className="plus-sep" style={{ background: 'var(--border)' }} />
                  <button type="button" className="plus-item" onClick={() => { setPlusOpen(false); insertTrigger('/', 'assets') }}>{chatText('chat.tools.useCapability')}</button>
                </>}
              </div>
            )}
            {screenshot.preview}
            {resourcePicker.render((provider, context, onChange, onUnavailable) =>
              <HostedPluginSurface pluginId={provider} view="front" embedded initialContext={context}
                onContextChange={onChange} onUnavailable={onUnavailable} draftScope="resource-picker" />)}
            {screenshot.busy&&<span className="muted" role="status">{chatText('chat.tools.screenshotPermission')}</span>}
            <input ref={attachInput} type="file" disabled={peerTurnBusy} style={{ display: 'none' }} onChange={(e) => { const f = e.target.files?.[0]; if (f) attachLocal(f); e.target.value = '' }} />
            <input ref={cameraInput} type="file" disabled={peerTurnBusy} accept="image/*" capture="environment" style={{ display: 'none' }} onChange={(e) => { const f = e.target.files?.[0]; if (f) attachLocal(f); e.target.value = '' }} />
            <input ref={photoInput} type="file" disabled={peerTurnBusy} accept="image/*" style={{ display: 'none' }} onChange={(e) => { const f = e.target.files?.[0]; if (f) attachLocal(f); e.target.value = '' }} />
          </div>}
          {mobile && <p className="mobile-composer-hint">{chatText('chat.aiNotice')}</p>}
          {recoverableDrafts.length > 0 && <button type="button" className="btn sm" onClick={() => {
            if (!draftStorageScope) return
            const restored = takeRejectedDraft(getAccount(), draftStorageScope, input, fileSels)
            if (restored) { setComposerInput(restored.text); setFileSels(restored.files) }
          }}>恢复未发送草稿（{recoverableDrafts.length}）</button>}
          <div className="composer-note">
            <span className="note-shortcuts">
              {plan && <span className="chip-state" title="计划模式已开启">计划模式</span>}
              {goal && <span className="chip-state" title={`目标：${goal}`} onClick={() => setSelection({ type: 'command', id: 'goal', label: '修改目标' })}>目标已设定</span>}
            </span>
            {busy && (input.trim() || selection || fileSels.length > 0) && <button type="button" className="btn sm queue-add-btn" disabled={peerTurnBusy || !!uploading} onClick={send}>加入队列</button>}

          </div>
        </div>
      </div>
      {excelUpload.dialog}
      </div>
      {dragOver && <div className="full-drop-hint">松开以添加文件</div>}
    </section>
  )
}
