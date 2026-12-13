import './conversation-runtime-config.css'
import {useMobileMessages} from './localization/useMobileMessages'
import { useEffect, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from 'react'
import { hostedProfessionalDefaultProject } from './hosted-professional-navigation'
import type { ProfessionalDialogueProfile } from './professional-dialogue-ui'


/** Distinct glyph per professional profile so sibling choices never look identical.
    Provider drives the base family; label keywords refine within a provider. */
function professionalProfileGlyph(profile: ProfessionalDialogueProfile) {
  const label = (profile.label || '').toLowerCase()
  const provider = (profile.provider || '').toLowerCase()
  const text = label + ' ' + provider
  const stroke = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round' } as const
  const wrap = (children: ReactNode) => <svg width="18" height="18" viewBox="0 0 24 24" {...stroke}>{children}</svg>
  // research / 研究 → 放大镜
  if (/research|研究|调研|深度/.test(text)) return wrap(<><circle cx="11" cy="11" r="6.5"/><path d="m20 20-3.5-3.5"/></>)
  // supervision / 监管 / 审核 → 盾牌勾
  if (/supervis|监管|审核|合规|风控/.test(text)) return wrap(<><path d="M12 3.2 5 6v6c0 4.2 3 7.3 7 8.8 4-1.5 7-4.6 7-8.8V6z"/><path d="m9 12 2.2 2.2L15 10.4"/></>)
  // reimburse / 报销 / 费用 → 票据
  if (/reimburse|报销|费用|票据/.test(text)) return wrap(<><path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6"/></>)
  // coding / 代码 / 开发 → 尖括号
  if (/code|coding|代码|开发|工程/.test(text)) return wrap(<><path d="m9 8-4 4 4 4M15 8l4 4-4 4"/></>)
  // writing / 写作 / 文案 → 笔
  if (/writ|写作|文案|创作|编辑/.test(text)) return wrap(<><path d="M4 20h4L19.5 8.5a2.1 2.1 0 0 0-3-3L5 17z"/><path d="M14.5 6.5 18 10"/></>)
  // data / 数据 / 分析 → 柱状图
  if (/data|数据|分析|统计/.test(text)) return wrap(<><path d="M5 20V11M12 20V4M19 20v-6"/></>)
  // translation / 翻译 / 语言 → 文A
  if (/translat|翻译|语言|英文/.test(text)) return wrap(<><path d="M4 6h9M8.5 6c0 5-2 8-4.5 9.5"/><path d="M6 12c2 2 4 3.2 6 3.8"/><path d="M13.5 20 17 11l3.5 9M14.8 17h4.4"/></>)
  // fallback: 按 label 首字符生成不同图标（对话气泡 + 序号点）
  const seed = Array.from(profile.label || profile.id).reduce((n, ch) => n + ch.codePointAt(0)!, 0)
  const variant = seed % 3
  if (variant === 1) return wrap(<><path d="M20 12a7.5 7.5 0 0 1-11 6.7L4 20l1.3-4.2A7.5 7.5 0 1 1 20 12z"/></>)
  if (variant === 2) return wrap(<><rect x="4" y="5" width="16" height="14" rx="2.5"/><path d="M8 10h8M8 14h5"/></>)
  return wrap(<><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h4"/></>)
}

type Project = { id: string; name: string }

/** Shared, single-level new-chat choices for sidebar and mobile entry. */
export function NewConversationChoices({ profiles, onClose, onCreate, triggerRef }: {
  alwaysChooseProject?: boolean
  triggerRef?: RefObject<HTMLButtonElement>
  profiles: ProfessionalDialogueProfile[]
  projects: Project[]
  suggestedProjectId?: string | null
  onClose: () => void
  onCreate: (profileId: string, projectId: string) => Promise<void>
}) {
  const root = useRef<HTMLDivElement | null>(null)
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  useEffect(() => {
    // Desktop popup only; mobile already owns its sheet backdrop and cancel action.
    if (!triggerRef) return
    const outside = (event: PointerEvent) => {
      const target = event.target as Node
      const menu = root.current?.closest('[role="menu"]') || root.current
      if (!menu?.contains(target) && !triggerRef.current?.contains(target)) closeRef.current()
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        closeRef.current()
        triggerRef.current?.focus()
      }
    }
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', outside, true)
      document.removeEventListener('keydown', escape)
    }
  }, [triggerRef])
  const [error, setError] = useState('')
  const [creatingProfileId, setCreatingProfileId] = useState('')
  const [unknownSubmission, setUnknownSubmission] = useState(false)
  const busy = Boolean(creatingProfileId) || unknownSubmission
  const orderedProfiles = [...profiles].sort((a, b) => a.label.localeCompare(b.label, 'zh-CN'))
  const create = async (profile: ProfessionalDialogueProfile) => {
    if (busy || !profiles.includes(profile)) return
    setCreatingProfileId(profile.id)
    setError('')
    try {
      // The server resolves the trusted per-account/profile default, including first use.
      await onCreate(profile.id, '')
      onClose()
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : '专业对话创建失败'
      if (/fetch|network|连接|绑定回执|JSON|请求结果未知/i.test(message)) {
        setUnknownSubmission(true)
        setError('创建结果未知，请先检查会话列表；不要重复新建。')
      } else setError(message)
    } finally {
      setCreatingProfileId('')
    }
  }
  if (!profiles.length) return null
  return <div ref={root} className="new-conversation-choices">
    {orderedProfiles.map(profile => <button key={profile.id} type="button" role="menuitem" className="professional-type-choice" disabled={busy} onClick={() => create(profile)}>
      <span className="professional-type-icon" aria-hidden="true">{professionalProfileGlyph(profile)}</span>
      <span>{profile.label}</span>{creatingProfileId === profile.id && <small>正在创建…</small>}
    </button>)}
    {error && <div className="professional-new-chat-error" role="alert">{error}</div>}

  </div>
}

/** Shared direct entry; project identity is resolved by the server when none is explicit. */
export function ProfessionalConversationEntry({ profiles, projects, onCreate, onChoose, triggerRef, actionLabel, icon, collapsed=false, className='new-professional-chat', forceMenu=false }: {
  profiles: ProfessionalDialogueProfile[]
  projects: {id:string;name:string;professional_profiles?:{profile_id:string;provider:string;is_default?:boolean}[]}[]
  currentProjectId?: string|null
  onCreate:(profileId:string,projectId:string)=>Promise<void>
  onChoose?:(projectId:string|null)=>void
  triggerRef?:RefObject<HTMLButtonElement>
  actionLabel?:string
  forceMenu?:boolean
  icon?:ReactNode
  collapsed?:boolean
  className?:string
}) {
  const text=useMobileMessages()
  const busy=useRef(false)
  const ownTrigger=useRef<HTMLButtonElement>(null)
  const [picker,setPicker]=useState<{projectId:string|null;style?:CSSProperties}|null>(null)
  const [pending,setPending]=useState(false),[error,setError]=useState(''),[unknown,setUnknown]=useState(false)
  if(!profiles.length)return null
  const unique=!forceMenu&&profiles.length===1?profiles[0]:null
  const label=actionLabel||(unique?unique.label:text('professionalChat'))
  const create=async()=>{
    if(busy.current||unknown)return
    const projectId=unique?hostedProfessionalDefaultProject([unique],projects):null
    if(!unique){
      if(onChoose)onChoose(projectId||null)
      else {
        // Fixed positioning escapes the collapsed navigation's scroll clipping.
        const rect=forceMenu&&collapsed?(triggerRef||ownTrigger).current?.getBoundingClientRect():null
        setPicker(current=>current?null:{projectId:projectId||null,style:rect?{position:'fixed',left:rect.right+8,top:rect.top}:undefined})
      }
      return
    }
    busy.current=true;setPending(true);setError('')
    try{await onCreate(unique.id,projectId||'')}
    catch(cause){
      const message=cause instanceof Error?cause.message:'新建失败'
      if(/fetch|network|连接|绑定回执|JSON|请求结果未知/i.test(message)){setUnknown(true);setError('创建结果未知，请先检查会话列表；不要重复新建。')}
      else setError(message)
    }finally{busy.current=false;setPending(false)}
  }
  return <><button ref={triggerRef||ownTrigger} type="button" className={className} aria-label={label} title={label} aria-haspopup={!unique?'menu':undefined} aria-expanded={!unique?Boolean(picker):undefined} disabled={pending||unknown} onClick={()=>void create()}>{icon||<span aria-hidden="true" className="ic">＋</span>}{!collapsed&&<span>{pending?'正在新建…':label}</span>}{!unique&&<span aria-hidden="true" className="professional-caret"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="m6 9 6 6 6-6"/></svg></span>}</button>{picker&&<div className="professional-new-chat-menu" style={picker.style} role="menu" aria-label={label}><NewConversationChoices profiles={profiles} projects={projects} suggestedProjectId={picker.projectId} triggerRef={triggerRef||ownTrigger} onClose={()=>setPicker(null)} onCreate={onCreate}/></div>}{error&&<p className="professional-new-chat-error" role="alert">{error}</p>}</>
}
