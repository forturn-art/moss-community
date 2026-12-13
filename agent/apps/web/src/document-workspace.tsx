import { createContext, useContext, useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { AssetIcon } from '../../../packages/dsh-ui/react'
import { getAccount, getToken } from './auth'
import { assertFileIdentityCurrent, captureFileIdentity, fetchAuthenticatedFileUrl } from './authenticated-file'
import { FileTypeIcon } from './file-icon'
import { filePreviewAssetUrl } from './readonly-attachment-preview'
import { ConversationAnswer } from './conversation-answer'
import { HostedPluginSurface } from './hosted-plugin-surface'
import {DocumentActions, useDocumentOpen} from './document-open-context'
export {useDocumentOpen} from './document-open-context'
import { initialWorkspaceState, type ProfessionalDialogueBinding, type WorkspaceState } from './professional-dialogue-ui'
import { ConversationTrajectoryPane } from './conversation-trajectory'
// maintenance S1：右侧工作区壳改为经 PanelRegistry 解析面板类型；
// 壳不再直接按 @work / FileRef 写死两类 tab。注册见 panels/builtin-panels.ts。
import { getPanel, resolvePanel } from './panels/panel-registry'
import { installBuiltinPanels } from './panels/builtin-panels'
import { panelsOf, type DeclaredPanel } from './panels/declared-panels'
import { activateWorkspaceItem, closeWorkspaceItem, panelId, panelItem, recoverWorkspaceSelection, replaceWorkspaceItem } from './panels/workspace-selection'
import {usePanelMessages} from './localization/usePanelMessages'
import {useDocumentMessages} from './localization/useDocumentMessages'
import {usePluginTextResources} from './localization/usePluginTextResources'
import {documentError} from './localization/document-error'
import {localizationHost} from './localization/browser'
import {attachMessageDescriptor,readErrorBody} from '../../../packages/dsh-ui/messages.mjs'

// 内置面板在模块加载时安装一次；卸载由测试/热重载负责。
installBuiltinPanels()
import './document-workspace.css'

type ReadingPosition = { page?:number; zoom?:number; fitWidth?:boolean }
type FileRef = { id: string; name: string; lifecycle?: string; version?: number; reading?:ReadingPosition }
type Workspace = Omit<WorkspaceState,'tabs'> & { tabs:FileRef[]; trail:string[] }
type PdfReading = { page:number; changed:(page:number)=>void }
type PreviewProps = { fileId:string; fileName:string; zoom?:number; fitWidth?:boolean; reading?:PdfReading }
type ToolPanel = DeclaredPanel & { pluginId: string }
type ToolCatalog = { scope: string; panels: ToolPanel[]; state: 'loading' | 'ready' | 'failed' }

function toolOpeningHint(tool: ToolPanel,t:(key:string)=>string) {
  if (tool.capabilities?.includes('browser.embed')) return t('workspace.openUrlHint')
  if (tool.capabilities?.includes('file.read')) return t('workspace.openFileHint')
  return ''
}

function availableTools(rows: Record<string, unknown>[]): ToolPanel[] {
  const panels = new Map<string, ToolPanel>()
  const ambiguous = new Set<string>()
  for (const row of rows) {
    const pluginId = row.hosted_plugin_id || row.id
    if (typeof pluginId !== 'string' || !pluginId || row.effective_enabled === false || row.archived
      || ['offline', 'disabled', 'stopped', 'suspended', 'failed', 'quarantined'].includes(String(row.state || ''))) continue
    for (const panel of panelsOf(row)) {
      if (!panel.type || !panel.mount || panel.type === 'hosted-professional' || panel.capabilities?.includes('file.preview')) continue
      const prior = panels.get(panel.type)
      if (prior && (prior.pluginId !== pluginId || prior.mount !== panel.mount)) ambiguous.add(panel.type)
      else panels.set(panel.type, { ...panel, pluginId })
    }
  }
  return [...panels.values()].filter(panel => !ambiguous.has(panel.type))
}
const FileStates = createContext<Record<string,string>>({})
async function request(path: string, init?: RequestInit) {
  const result = await fetch('/api/v1'+path, { ...init, headers: {Authorization:'Bearer '+getToken(),...init?.headers} })
  if (!result.ok) {
    const body = await readErrorBody(result,{signal:init?.signal??undefined})
    const error=attachMessageDescriptor(new Error(body?.detail?String(body.detail):'文件暂时无法打开，请重试'),body)
    if(!body?.detail)attachMessageDescriptor(error,documentError('error.fileUnavailable'))
    throw Object.assign(error,{status:result.status,httpStatus:result.status})
  }
  return result
}
function currentFileIdentity() { return captureFileIdentity(getToken(), getAccount()) }
type PopupFilePreview = { controller: AbortController; popup: Window; release?: () => void; stopText?:()=>void; poll?: number; disposed: boolean }
function disposePopupPreview(previews: Set<PopupFilePreview>, preview: PopupFilePreview, closePopup: boolean) {
  if (preview.disposed) return
  preview.disposed = true
  preview.controller.abort()
  preview.stopText?.()
  if (preview.poll !== undefined) window.clearInterval(preview.poll)
  preview.release?.()
  if (closePopup && !preview.popup.closed) preview.popup.close()
  previews.delete(preview)
}
export function FileChip({ file }: {file: FileRef}) {
  const ui=useDocumentMessages()
  const open = useDocumentOpen()
  const status = useContext(FileStates)[file.id] || file.lifecycle
  const previews = useRef(new Set<PopupFilePreview>())
  const mounted = useRef(true)
  const [fallbackPending,setFallbackPending] = useState(false), [fallbackError,setFallbackError] = useState<unknown>('')
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      for (const preview of previews.current) disposePopupPreview(previews.current, preview, true)
    }
  }, [])
  const content = <><FileTypeIcon name={file.name}/><span className="file-chip-copy"><span dir="auto">{file.name}</span><small><bdi>{file.name.split('.').pop()?.toUpperCase()}</bdi> · {ui.state(status)} · {ui.t('file.previewHint')}</small></span></>
  const openFallback = async () => {
    setFallbackError('')
    const identity = currentFileIdentity()
    if (!identity) { setFallbackError(ui.error('error.loginExpired')); return }
    const popup = window.open('about:blank', '_blank')
    if (!popup) { setFallbackError(ui.error('error.popupBlocked')); return }
    popup.opener = null
    const renderPending=()=>{
      try { popup.document.title = ui.t('file.openingTitle'); popup.document.body.textContent = ui.t('file.reading'); popup.document.documentElement.dir=localizationHost.client.getLocale().effective_locale==='ar'?'rtl':'ltr' } catch { /* The browser may not expose the blank document. */ }
    }
    renderPending()
    const preview: PopupFilePreview = { controller: new AbortController(), popup, disposed: false }
    preview.stopText=localizationHost.client.subscribeLocale(renderPending)
    previews.current.add(preview)
    setFallbackPending(true)
    try {
      const fileUrl = await fetchAuthenticatedFileUrl(file.id, 'open', identity, currentFileIdentity, { signal: preview.controller.signal })
      if (preview.disposed || preview.controller.signal.aborted || popup.closed) {
        fileUrl.release()
        disposePopupPreview(previews.current, preview, true)
        return
      }
      preview.release = fileUrl.release
      preview.stopText?.();preview.stopText=undefined
      popup.location.replace(fileUrl.url)
      preview.poll = window.setInterval(() => {
        if (popup.closed) disposePopupPreview(previews.current, preview, false)
      }, 1000)
    } catch (error) {
      if (!preview.controller.signal.aborted && mounted.current) {
        setFallbackError(error instanceof Error ? error : ui.error('error.previewFailed'))
      }
      disposePopupPreview(previews.current, preview, true)
    } finally {
      if (mounted.current) setFallbackPending(false)
    }
  }
  const handleOpen = () => { if (open) open(file); else if (!fallbackPending) void openFallback() }
  return <><button type="button" aria-label={file.name} className="file-chip file-card" onClick={handleOpen} disabled={!open && fallbackPending} title={ui.t('file.openTitle',{name:ui.bidi(file.name)})}>{content}</button>{!!fallbackError&&<span className="file-chip-error" role="alert">{ui.resolve(fallbackError)}</span>}</>
}

export function DocumentPreview(props: PreviewProps) {
  // Key isolates state before effects run when switching files.
  return /\.xlsx$/i.test(props.fileName) ? <SheetPreview key={props.fileId} fileId={props.fileId} zoom={props.zoom}/> : <Preview key={props.fileId} {...props}/>
}
function Preview({ fileId, fileName, zoom=100, fitWidth=false, reading }: PreviewProps) {
  const ui=useDocumentMessages()
  const [data,setData] = useState<{url?:string;text?:string;image?:boolean;truncated?:boolean;pdf?:Blob} | null>(null)
  const [error,setError] = useState<unknown>(''), [attempt,setAttempt] = useState(0)
  const ext=fileName.split('.').pop()?.toLowerCase() || ''
  const office=/^(doc|docx|ppt|pptx|xls)$/.test(ext)
  const pagedWorkspace=Boolean(reading)
  useEffect(() => {
    const controller = new AbortController(); let disposed=false, objectUrl=''
    setData(null);setError('')
    const run = async () => {
      const base='/files/'+encodeURIComponent(fileId)
      const image=/^(png|jpe?g|gif|webp|bmp)$/.test(ext)
      if (image || ext==='pdf' || /^(doc|docx)$/.test(ext)) {
        try {
          const response=await request(base+(image || ext==='pdf'?'/open':'/preview-pdf'),{signal:controller.signal})
          const blob=await response.blob()
          if (!image && blob.type!=='application/pdf') throw documentError('error.layoutUnavailable')
          if (disposed) return
          if (!image && (pagedWorkspace || navigator.pdfViewerEnabled !== true)) {
            setData({pdf:blob})
            return
          }
          objectUrl=URL.createObjectURL(blob);setData({url:objectUrl,image});return
        } catch (e) { if (disposed || image || ext==='pdf') throw e }
      }
      const response=await request(base+'/preview',{signal:controller.signal}), body=await response.json()
      if (typeof body.text!=='string') throw documentError('error.previewIncomplete')
      if (!disposed) setData({text:body.text,truncated:body.truncated})
    }
    void run().catch(e=>{if(!disposed)setError(e)})
    return () => {disposed=true;controller.abort();if(objectUrl)URL.revokeObjectURL(objectUrl)}
  },[fileId,ext,attempt,pagedWorkspace])
  if(error) return <div className="blank-state"><b>{ui.t('preview.failed')}</b><p>{office?ui.t('preview.downloadOriginal'):ui.resolve(error)}</p><button className="btn sm" onClick={()=>setAttempt(x=>x+1)}>{ui.t('preview.retry')}</button></div>
  if(!data) return <div className="document-loading" role="status"><div className="document-skeleton" aria-hidden="true"><i/><i/><i/><i/><i/></div><p>{ui.t('preview.parsing',{name:ui.bidi(fileName)})}</p></div>
  if(data.pdf) return <EmbeddedPdfPreview blob={data.pdf} scale={fitWidth?1:zoom/100} fitWidth={fitWidth} reading={reading} retry={()=>setAttempt(x=>x+1)}/>
  if(data.url) return data.image ? <img className="document-image" style={{width:`${zoom}%`,maxWidth:"none"}} src={data.url} alt={fileName}/> : <iframe key={data.url+':'+(fitWidth?'page-width':zoom)} className="document-frame" src={data.url+'#toolbar=0&navpanes=0&zoom='+(fitWidth?'page-width':zoom)} title={fileName}/>
  if(!data.text) return <div className="blank-state"><b>{ui.t('preview.empty')}</b></div>
  const kind=office?'preview.contentFallback':ext==='html'||ext==='htm'?'preview.html':ext==='csv'||ext==='tsv'?'preview.table':'preview.text'
  return <div className="document-text-view"><div className="document-preview-kind">{ui.t(kind)}{data.truncated?' · '+ui.t('preview.truncated',{count:ui.number(200000)}):''}</div>
    <article className="paper-preview" style={{zoom:zoom/100}}>
      {ext==='md'||ext==='markdown'
        ? <ConversationAnswer answer={data.text} scopeKey={fileId} selectable={false}/>
        : <pre className="document-source-text" dir="auto">{data.text}</pre>}
    </article>
  </div>
}

function EmbeddedPdfPreview({blob, scale, fitWidth, reading, retry}: {blob:Blob; scale:number; fitWidth:boolean; reading?:PdfReading; retry:()=>void}) {
  const ui=useDocumentMessages()
  const region=useRef<HTMLDivElement>(null)
  const position=useRef(reading)
  position.current=reading
  const [state,setState]=useState<'loading'|'ready'|'failed'>('loading')
  const [native,setNative]=useState<{url:string;page:number;scale:number}|null>(null)
  useEffect(()=>()=>{if(native)URL.revokeObjectURL(native.url)},[native])

  useEffect(()=>{
    const container=region.current
    if(!container)return
    const controller=new AbortController()
    const signal=controller.signal
    const render=async()=>{
      const rendererUrl=new URL('pdf-renderer.js',filePreviewAssetUrl(import.meta.url)).href
      const {renderPdf}=await import(/* @vite-ignore */ rendererUrl) as {
        renderPdf:(target:HTMLElement,bytes:Uint8Array,options:{signal:AbortSignal;initialPage?:number;onPageChange:(page:number)=>void;localization:ReturnType<typeof localizationHost.capability>})=>Promise<unknown>
      }
      const bytes=new Uint8Array(await blob.arrayBuffer())
      if(signal.aborted)return
      await renderPdf(container,bytes,{
        signal, initialPage:position.current?.page,
        localization:localizationHost.capability(()=>{if(signal.aborted)throw new DOMException('Aborted','AbortError')},signal),
        onPageChange(page){
          if(!signal.aborted && position.current && position.current.page!==page) position.current.changed(page)
        },
      })
      if(!signal.aborted)setState('ready')
    }
    void render().catch(()=>{
      if(signal.aborted)return
      container.replaceChildren()
      setState('failed')
    })
    return ()=>{
      controller.abort()
      container.replaceChildren()
    }
  },[blob])

  const nativeAvailable=reading && navigator.pdfViewerEnabled===true
  return <div className="document-pdf-view" data-paged={!native}>
    {nativeAvailable&&<button className="document-reader-mode" type="button"
      title={ui.t(native?'preview.pdfResumeHint':'preview.pdfContinuousHint')}
      onClick={()=>setNative(native?null:{url:URL.createObjectURL(blob),page:reading.page,scale})}>
      {ui.t(native?'preview.pdfPaginated':'preview.pdfContinuous')}
    </button>}
    {!native&&state==='loading'&&<div className="blank-state" role="status">{ui.t('preview.pdfRendering')}</div>}
    {!native&&state==='failed'&&<div className="blank-state" role="alert"><b>{ui.t('preview.pdfFailed')}</b><p>{ui.t('preview.pdfFailedHint')}</p><button className="btn sm" type="button" onClick={retry}>{ui.t('preview.retry')}</button></div>}
    <div ref={region} hidden={Boolean(native)} className="document-pdf-reader" style={{zoom:scale,'--pdf-controls-zoom':1/scale} as CSSProperties} aria-busy={state==='loading'}/>
    {native&&<iframe className="document-frame" title={ui.t('preview.pdfContinuous')} src={native.url+'#'+(native.scale===scale?'page='+native.page+'&':'')+'navpanes=0&zoom='+(fitWidth?'page-width':Math.round(scale*100))}/>}
  </div>
}

export function DocumentWorkspace({ conversationId, conversationTitle, projectName, professionalProfile, workLabel, refreshProfessionalBinding, children }: {conversationId?: string | null;conversationTitle?:string|null;projectName?:string|null;professionalProfile?:ProfessionalDialogueBinding|null;workLabel?:string;refreshProfessionalBinding?:()=>Promise<ProfessionalDialogueBinding|null>;children:ReactNode}) {
  const account=getAccount()
  const scope=JSON.stringify([account?.tenant_id,account?.id,conversationId || 'new',professionalProfile?.profile_id || ''])
  // conversationTitle/projectName 保留在公开组件契约里（views.tsx 传入），右侧栏改整块面板后不再消费。
  void conversationTitle; void projectName
  return <WorkspaceBody scope={scope} conversationId={conversationId} professionalProfile={professionalProfile} workLabel={workLabel} refreshProfessionalBinding={refreshProfessionalBinding}>{children}</WorkspaceBody>
}
function WorkspaceBody({scope,conversationId,professionalProfile,workLabel,refreshProfessionalBinding,children}:{scope:string;conversationId?:string|null;professionalProfile?:ProfessionalDialogueBinding|null;workLabel?:string;refreshProfessionalBinding?:()=>Promise<ProfessionalDialogueBinding|null>;children:ReactNode}) {
  const ui=useDocumentMessages()
  const panelUi=usePanelMessages()
  const professional=!!professionalProfile
  const [statuses,setStatuses]=useState<Record<string,string>>({})
  const updated=(file:FileRef)=>setStatuses(s=>({...s,[file.id]:file.lifecycle || 'saved'}))
  const key='dsh-document-workspace:'+scope
  const read = ():Workspace => {
    try {
      const x=JSON.parse(localStorage.getItem(key)||'null')
      if(x && Array.isArray(x.tabs)){
        const base=initialWorkspaceState(professional,x)
        const selection=recoverWorkspaceSelection(base.active,x.trail,x.livePanel,professional)
        const valid=(item:string)=>item==='@work'?professional:!!panelId(item)||base.tabs.some(file=>file.id===item)
        const trail=selection.trail.filter(valid)
        return {...base,trail,active:valid(selection.active)?selection.active:trail[trail.length-1]||(professional?'@work':'')}
      }
    }catch{/* unavailable storage */}
    const base=initialWorkspaceState(professional,null)
    return {...base,...recoverWorkspaceSelection(base.active,[],undefined,professional)}
  }
  const [stored,setStored]=useState(()=>({scope,state:read()}))
  const state=stored.scope===scope?stored.state:read()
  const setState=(update:(s:Workspace)=>Workspace)=>setStored(current=>({scope,state:update(current.scope===scope?current.state:read())}))
  // Match the single-pane breakpoint in document-workspace.css.
  const layout=useRef<HTMLDivElement>(null)
  const [narrow,setNarrow]=useState(()=>window.innerWidth<760)
  const [narrowPaneScope,setNarrowPaneScope]=useState('')
  useEffect(()=>{
    const container=layout.current
    if(!container)return
    const update=()=>setNarrow(container.clientWidth<760)
    const observer=new ResizeObserver(update)
    update()
    observer.observe(container)
    return ()=>observer.disconnect()
  },[])
  useEffect(()=>setNarrowPaneScope(''),[scope])
  const paneVisible=narrow?narrowPaneScope===scope:state.visible
  const sidebarToggle=useRef<HTMLButtonElement>(null)
  const setPaneVisible=(visible:boolean)=>{
    if(narrow){
      setNarrowPaneScope(visible?scope:'')
      if(visible)requestAnimationFrame(()=>layout.current?.querySelector<HTMLButtonElement>('.workspace-return')?.focus({preventScroll:true}))
    }
    else setState(s=>({...s,visible}))
    if(!visible)requestAnimationFrame(()=>sidebarToggle.current?.focus({preventScroll:true}))
  }
  const [catalog,setCatalog]=useState<ToolCatalog | null>(null)
  const [catalogAttempt,setCatalogAttempt]=useState(0)
  useEffect(()=>{
    if(!paneVisible)return
    const token=getToken()
    if(!token)return
    const controller=new AbortController()
    const read=async()=>{
      try{
        const response=await fetch('/api/v1/plugins/unified',{headers:{Authorization:'Bearer '+token},signal:controller.signal})
        if(!response.ok)throw Error('工具清单暂不可用')
        const rows=await response.json()
        if(!Array.isArray(rows))throw Error('工具清单响应不完整')
        if(!controller.signal.aborted&&token===getToken())setCatalog({scope,panels:availableTools(rows),state:'ready'})
      }catch{
        if(!controller.signal.aborted&&token===getToken())setCatalog({scope,panels:[],state:'failed'})
      }
    }
    void read()
    window.addEventListener('focus',read)
    return ()=>{controller.abort();window.removeEventListener('focus',read)}
  },[scope,paneVisible,catalogAttempt])
  const tools=catalog?.scope===scope?catalog.panels:[]
  usePluginTextResources(tools.flatMap(tool=>tool.title_descriptor?.namespace===tool.pluginId?[tool.pluginId]:[]),paneVisible)
  const catalogState=catalog?.scope===scope?catalog.state:'loading'
  const [expandedScope,setExpandedScope]=useState('')
  const [launcherScope,setLauncherScope]=useState('')
  const launcherOpen=launcherScope===scope
  const showLauncher=!state.active||launcherOpen
  const launcherButton=useRef<HTMLButtonElement>(null)
  const launcherHeading=useRef<HTMLHeadingElement>(null)
  const tabList=useRef<HTMLDivElement>(null)
  const workspaceId=useId()
  const tabId=(item:string)=>workspaceId+'-tab-'+encodeURIComponent(item)
  const toggleLauncher=()=>{
    setLauncherScope(launcherOpen?'':scope)
    requestAnimationFrame(()=>{
      const target=launcherOpen?launcherButton.current:launcherHeading.current
      target?.focus({preventScroll:true})
    })
  }
  // Ben 2026-11-08：页头「对话 / 轨迹」视图切换；按会话作用域重置，避免跨会话串用。
  const [viewTab,setViewTab]=useState<'chat'|'trajectory'>('chat')
  // Ben 2026-11-08：对话/轨迹页签与右侧栏开关渲染到主程序页头（App main-head）的锚点里，
  // 避免出现 67px + 40px 双行页头。锚点不存在时（如窄屏抽屉）退回不渲染。
  const viewTabScope=useRef(scope)
  if(viewTabScope.current!==scope){viewTabScope.current=scope;if(viewTab!=='chat')setViewTab('chat')}
  const expanded=expandedScope===scope
  useEffect(()=>{if(stored.scope!==scope)return;try{localStorage.setItem(key,JSON.stringify(state))}catch{/* Private/full storage: workspace remains usable. */}},[key,state,stored.scope,scope])
  const open=(file:FileRef)=>{
    setLauncherScope('')
    setState(s=>({...s,...activateWorkspaceItem(s,file.id),tabs:s.tabs.some(f=>f.id===file.id)?s.tabs.map(f=>f.id===file.id?{...f,...file}:f):[...s.tabs,file]}))
    setPaneVisible(true)
  }
  const selectVersion=(previous:string,next:FileRef)=>{
    if(previous===next.id)return
    setState(s=>({
      ...s,
      ...replaceWorkspaceItem(s,previous,next.id),
      tabs:s.tabs.filter(file=>file.id!==next.id).map(file=>file.id===previous?next:file),
    }))
  }
  const selectItem=(item:string)=>{
    setLauncherScope('')
    setState(s=>({...s,...activateWorkspaceItem(s,item)}))
    if(panelId(item)||item==='@work')setExpandedScope('')
  }
  const openWorkbench=()=>{selectItem('@work');setPaneVisible(true)}
  const [webRequest,setWebRequest]=useState<{scope:string;url:string} | null>(null)
  const [webContext,setWebContext]=useState<{scope:string;initialContext:{url:string}} | null>(null)
  const [webUnavailable,setWebUnavailable]=useState(false)
  const browser=tools.find(tool=>tool.capabilities?.includes('browser.embed'))
  const openUrl=(url:string)=>{
    try{
      const target=new URL(url)
      if(!['http:','https:'].includes(target.protocol)||target.username||target.password)return
      setWebUnavailable(false)
      setWebRequest({scope,url:target.href})
      setPaneVisible(true)
    }catch{/* Unknown references remain in their original source view. */}
  }
  useEffect(()=>{
    if(!paneVisible||!webRequest||webRequest.scope!==scope||catalogState==='loading')return
    if(browser){
      setWebContext({scope,initialContext:{url:webRequest.url}})
      selectItem(panelItem(browser.type))
    }else setWebUnavailable(true)
    setWebRequest(null)
  },[paneVisible,webRequest,scope,catalogState,browser])
  const closeItem=(item:string)=>{
    setState(s=>({...s,...closeWorkspaceItem(s,item,professional?'@work':''),tabs:s.tabs.filter(f=>f.id!==item)}))
    if(browser && item===panelItem(browser.type))setWebContext(null)
    if(item===state.active)setExpandedScope('')
  }
  const rememberReading=(id:string,position:ReadingPosition)=>setState(s=>({...s,
    tabs:s.tabs.map(f=>f.id===id?{...f,reading:{...f.reading,...position}}:f),
  }))
  // state.active 为 '@work'（专业工作面板）时不回退到第一个文件，避免误显示文档面板。
  const active=state.tabs.find(f=>f.id===state.active)
  // Only mount previews that the user actually opened in this browser view.
  // The four most recent preserve the native reader, sheet and zoom controls.
  const [shownFiles,setShownFiles]=useState<{scope:string;ids:string[]} | null>(null)
  useEffect(()=>{
    if(!active?.id||!paneVisible)return
    setShownFiles(old=>({scope,ids:[...(old?.scope===scope?old.ids.filter(id=>id!==active.id):[]),active.id].slice(-4)}))
  },[scope,paneVisible,active?.id])
  const mountedFiles=state.tabs.filter(file=>file.id===active?.id||(shownFiles?.scope===scope&&shownFiles.ids.includes(file.id)))
  const selectedToolId=panelId(state.active)
  const toolUnavailable=!!selectedToolId&&catalogState==='ready'&&!tools.some(tool=>tool.type===selectedToolId)
  const openedTools=tools.filter(tool=>state.trail.includes(panelItem(tool.type)))
  const workTitle=workLabel||professionalProfile?.label||ui.t('workspace.professional')
  const toolTitle=(tool:ToolPanel)=>tool.title_descriptor?panelUi.resolve(tool.title_descriptor):tool.title
  const workspaceItems=new Map([
    ...(professional?[['@work',{title:workTitle,icon:'briefcase'}] as const]:[]),
    ...state.tabs.map(file=>[file.id,{title:file.name,icon:'file'}] as const),
    ...openedTools.map(tool=>[panelItem(tool.type),{title:toolTitle(tool),icon:tool.icon}] as const),
  ])
  if(selectedToolId&&!workspaceItems.has(state.active)){
    workspaceItems.set(state.active,{title:ui.t(catalogState==='loading'?'workspace.catalogLoading':'workspace.toolUnavailable'),icon:'grid'})
  }
  const tabItems=[...workspaceItems]
  const panelIdForTabs=workspaceId+'-content'
  const selectedTab=()=>tabList.current?.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')
  useEffect(()=>{
    if(paneVisible&&!showLauncher)selectedTab()?.scrollIntoView({block:'nearest',inline:'nearest'})
  },[paneVisible,showLauncher,state.active,catalogState])
  const newTools=tools.filter(tool=>!state.trail.includes(panelItem(tool.type)))
  const chooseItem=(item:string)=>{
    selectItem(item)
    requestAnimationFrame(()=>selectedTab()?.focus({preventScroll:true}))
  }
  // maintenance S1：面板查找统一经 PanelRegistry，壳不再硬编码 @work 语义。
  // PROFESSIONAL_TAB 沿用 '@work' 作为 tab key，保证旧 localStorage 数据可继续读取。
  // 面板定义与解析结果：未注册或 ref 非法都给出可读原因（A1 反例要求）。
  const workPanel=getPanel('hosted-professional')
  const workPanelMissing=professional&&!workPanel ? ui.t('workspace.unregistered',{type:ui.bidi('hosted-professional')}) : ''
  const filePanelResolution=active?resolvePanel('file-preview',{
    file_id:active.id, name:active.name,
    ...(active.version!==undefined?{version:active.version}:{}),
    ...(active.lifecycle!==undefined?{lifecycle:active.lifecycle}:{}),
  }):null
  const filePanelMissing=filePanelResolution&&!filePanelResolution.ok?panelUi.resolve(filePanelResolution):''
  const resize=(width:number)=>setState(s=>({...s,width:Math.max(320,Math.min(900,(layout.current?.clientWidth||1200)-420,width))}))
  const headExtras=<div className="conversation-head-extras-inner">
      <div className="conversation-view-tabs" role="group" aria-label={ui.t('workspace.viewSwitch')}><button type="button" aria-pressed={viewTab!=='trajectory'} onClick={()=>setViewTab('chat')}>{ui.t('workspace.chat')}</button><button type="button" aria-pressed={viewTab==='trajectory'} onClick={()=>setViewTab('trajectory')}>{ui.t('workspace.trajectory')}</button></div>
      <button ref={sidebarToggle} type="button" className="conversation-sidebar-toggle" aria-label={ui.t(paneVisible?'workspace.collapse':'workspace.open')} aria-expanded={paneVisible} onClick={()=>setPaneVisible(!paneVisible)}><svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M3 3h18v18H3ZM15 3v18" fill="none" stroke="currentColor" strokeWidth="1.6"/></svg></button>
    </div>
  return <FileStates.Provider value={statuses}><DocumentActions.Provider value={{open,openWorkbench,openUrl}}><div ref={layout} data-narrow={narrow} className={'chat-document-layout'+(paneVisible?' has-document':'')+(expanded&&paneVisible?' document-focused':'')}>
    <div className="chat-document-main">
    {/* Ben 2026-11-08：对话/轨迹页签与右侧栏开关通过 portal 渲染到主程序页头锚点，
        不再保留独立第二行页头（原 67px + 40px 双行过高）。 */}
    {/* Ben 2026-11-08：页签与右侧栏开关优先渲染进主程序页头锚点（桌面单行页头）；
        mobile 壳无该锚点时内联回退到对话区顶部，保持原 frame-header 能力不丢失。 */}
    {/* Ben 2026-11-09：页头整条去掉后，对话/轨迹与右侧栏开关改为对话区右上角的浮动控件；
        若宿主仍提供 #chat-head-extras 锚点则沿用 portal，否则内联悬浮。 */}
    {/* Ben 2026-11-09：页头已整条去掉，原 #chat-head-extras 锚点不可见，
        直接内联为对话区右上角浮动控件，不再走 portal。 */}
    <div className="conversation-float-extras">{headExtras}</div>
    <div className="conversation-chat-pane" hidden={viewTab==='trajectory'}>{children}</div>
    {viewTab==='trajectory' && <ConversationTrajectoryPane conversationId={conversationId ?? null} active/>}</div>

    {/* Ben 2026-11-09：右侧栏是完整独立区域；无文件时保持紧凑，有文件时显示工作/文档页签。
        关闭/展开等控制移到面板内部自身的轻量工具角，不再占用一条通栏头部。 */}
    {/* Ben 2026-11-09：右侧栏对普通对话同样可用（不是只有专业会话/有文件时才出现），
        展开后整块交给面板；工具栏按已注册面板提供切换。 */}
    {<aside className="document-pane" aria-label={ui.t(professional?'workspace.workAndDocuments':'workspace.documents')} style={{width:state.width}} hidden={!paneVisible}>
      <div className="document-resize" role="separator" aria-label={ui.t('workspace.resize')} aria-orientation="vertical" aria-valuemin={320} aria-valuemax={900} aria-valuenow={state.width} tabIndex={0}
        onKeyDown={e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();resize(state.width+(e.key==='ArrowLeft'?24:-24))}}}
        onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId)}} onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))resize((layout.current?.getBoundingClientRect().right||0)-e.clientX)}}/>
      <div className="workspace-corner">
        {narrow&&<button type="button" className="workspace-return" onClick={()=>setPaneVisible(false)}>{ui.t('file.backChat')}</button>}
        {tabItems.length>0&&<div ref={tabList} className="document-tabs" role="tablist" aria-label={ui.t('workspace.workAndDocuments')} onKeyDown={event=>{
          const tabs=Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]'))
          const index=tabs.indexOf(event.target as HTMLButtonElement)
          if(index<0||!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return
          event.preventDefault()
          const direction=getComputedStyle(event.currentTarget).direction==='rtl'?-1:1
          const next=event.key==='Home'?0:event.key==='End'?tabs.length-1
            :(index+(event.key==='ArrowRight'?direction:-direction)+tabs.length)%tabs.length
          chooseItem(tabItems[next][0])
        }}>
          {tabItems.map(([id,item])=>{
            const activeTab=!showLauncher&&id===state.active
            return <div key={id} className="document-tab" data-active={activeTab} role="presentation">
              <button type="button" id={tabId(id)} role="tab" aria-selected={activeTab} aria-controls={panelIdForTabs}
                tabIndex={activeTab||(showLauncher&&id===tabItems[0][0])?0:-1} title={item.title} onClick={()=>selectItem(id)}>
                <AssetIcon name={item.icon} variant="inline"/><span>{item.title}</span>
              </button>
              {id!=='@work'&&<button type="button" className="document-close" aria-label={ui.t('workspace.closeNamed',{name:ui.bidi(item.title)})}
                title={ui.t('workspace.closeCurrent')} onClick={()=>{
                  closeItem(id)
                  requestAnimationFrame(()=>(selectedTab()||launcherButton.current||launcherHeading.current)?.focus({preventScroll:true}))
                }}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 7 10 10m0-10L7 17"/></svg></button>}
            </div>
          })}
        </div>}
        <div className="workspace-switch">
          {state.active&&<button ref={launcherButton} type="button" className="workspace-launcher-toggle" aria-label={ui.t(launcherOpen?'workspace.returnCurrent':'workspace.chooseOther')} title={ui.t(launcherOpen?'workspace.returnCurrent':'workspace.chooseOther')} aria-expanded={launcherOpen} onClick={toggleLauncher}>
            {launcherOpen?<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m11 6-6 6 6 6m-6-6h14"/></svg>:<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>}
          </button>}
          {!narrow&&<button type="button" className="workspace-hide-tab document-pane-close" aria-label={ui.t('workspace.collapse')} title={ui.t('workspace.collapse')} onClick={()=>setPaneVisible(false)}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v14H4zM15 5v14"/></svg></button>}
        </div>
      </div>
      <div className="document-pane-content" id={panelIdForTabs} role={showLauncher?undefined:'tabpanel'} aria-labelledby={showLauncher?undefined:tabId(state.active)}>
      {!showLauncher&&active&&filePanelMissing&&<div className="workspace-document-panel" role="alert"><div className="blank-state"><b>{ui.t('workspace.documentUnavailable')}</b><p>{filePanelMissing}</p></div></div>}
      {!filePanelMissing&&mountedFiles.map(file=><div key={scope+file.id} className="workspace-document-panel" hidden={showLauncher||file.id!==active?.id}>
        <FilePanel visible={paneVisible&&!showLauncher&&file.id===active?.id} expanded={expanded} onExpand={()=>setExpandedScope(expanded?'':scope)} file={file} onReading={position=>rememberReading(file.id,position)} onVersion={next=>selectVersion(file.id,next)} updated={updated}/>
      </div>)}
      {!showLauncher&&state.active==='@work'&&professional&&workPanelMissing&&<section className="workspace-work-panel" role="alert"><div className="blank-state"><b>{ui.t('workspace.workUnavailable')}</b><p>{workPanelMissing}</p></div></section>}
      {professional&&!workPanelMissing&&<section key={scope} className="workspace-work-panel" aria-label={ui.t('workspace.professional')} hidden={showLauncher||state.active!=='@work'}><HostedPluginSurface pluginId={professionalProfile?.provider||''} view="front" embedded conversationId={conversationId} professionalProfile={professionalProfile} refreshProfessionalBinding={refreshProfessionalBinding} onBack={()=>setPaneVisible(false)}/></section>}
      {openedTools.map(tool=><section className="workspace-tool-panel" key={scope+tool.type} hidden={showLauncher||state.active!==panelItem(tool.type)}>
        <HostedPluginSurface pluginId={tool.pluginId} view="front" panelMount={tool.mount} embedded
          draftScope={scope+tool.type} initialContext={tool.type===browser?.type&&webContext?.scope===scope?webContext.initialContext:undefined}/>
      </section>)}
      {webUnavailable&&<div className="workspace-tool-notice" role="status">{ui.t('workspace.browserUnavailable')}<button type="button" className="btn sm" onClick={()=>setWebUnavailable(false)}>{ui.t('workspace.dismiss')}</button></div>}
      {!showLauncher&&toolUnavailable&&<div className="blank-state" role="status">{ui.t('workspace.toolUnavailable')}</div>}
      {!showLauncher&&catalogState==='failed'&&selectedToolId&&<div className="blank-state" role="alert">{ui.t('workspace.catalogUnavailable')}<button className="btn sm" type="button" onClick={()=>setCatalogAttempt(n=>n+1)}>{ui.t('common.retry')}</button></div>}
      {showLauncher&&<section className="workspace-launcher" aria-label={ui.t('workspace.chooseContent')} onKeyDown={event=>{
        if(event.key==='Escape'&&launcherOpen){event.preventDefault();toggleLauncher()}
      }}>
        <div className="workspace-launcher-inner">
          <h2 ref={launcherHeading} tabIndex={-1}>{ui.t('workspace.openContent')}</h2>
          {catalogState==='loading'&&<p role="status">{ui.t('workspace.catalogLoading')}</p>}
          {catalogState==='failed'&&<p role="alert">{ui.t('workspace.catalogUnavailable')}<button className="btn sm" type="button" onClick={()=>setCatalogAttempt(n=>n+1)}>{ui.t('common.retry')}</button></p>}
          {newTools.length>0&&<div className="workspace-launcher-grid">{newTools.map(tool=><button type="button" className="workspace-launcher-card" key={tool.type} onClick={()=>chooseItem(panelItem(tool.type))}>
            <AssetIcon name={tool.icon}/><strong>{toolTitle(tool)}</strong>
            {toolOpeningHint(tool,ui.t)&&<small>{toolOpeningHint(tool,ui.t)}</small>}
          </button>)}</div>}
          {catalogState==='ready'&&newTools.length===0&&<p>{ui.t(state.active?'workspace.returnAvailable':'workspace.hint')}</p>}
        </div>
      </section>}
      </div>
    </aside>}
  </div></DocumentActions.Provider></FileStates.Provider>
}
function FilePanel({file,onVersion,onReading,updated,visible,expanded,onExpand}:{visible:boolean;expanded:boolean;onExpand:()=>void;file:FileRef;onReading:(position:ReadingPosition)=>void;onVersion:(f:FileRef)=>void;updated:(f:FileRef)=>void}) {
  const ui=useDocumentMessages()
  const savedZoom=file.reading?.zoom, savedPage=file.reading?.page
  const zoom=typeof savedZoom==='number' && Number.isFinite(savedZoom)?Math.min(200,Math.max(50,savedZoom)):100
  const page=typeof savedPage==='number' && Number.isSafeInteger(savedPage) && savedPage>0?savedPage:1
  const defaultFit=/\.(docx?|pdf)$/i.test(file.name)
  const fitWidth=typeof file.reading?.fitWidth==='boolean'?file.reading.fitWidth:defaultFit
  const [info,setInfo]=useState<any>(null),[error,setError]=useState<unknown>(''),[pending,setPending]=useState(false),[attempt,setAttempt]=useState(0)
  const [downloading,setDownloading]=useState(false)
  const [checking,setChecking]=useState(true)
  const [focusCount,setFocusCount]=useState(0)
  const downloadController=useRef<AbortController|null>(null)
  useEffect(()=>()=>downloadController.current?.abort(),[])
  useEffect(()=>{
    if(!visible)return
    const refresh=()=>setFocusCount(n=>n+1)
    window.addEventListener('focus',refresh)
    return ()=>window.removeEventListener('focus',refresh)
  },[visible])
  useEffect(()=>{
    if(!visible)return
    const controller=new AbortController()
    const identity=currentFileIdentity()
    setError('');setChecking(true)
    void request('/files/'+encodeURIComponent(file.id)+'/status',{signal:controller.signal}).then(r=>r.json()).then(x=>{
      if(controller.signal.aborted)return
      assertFileIdentityCurrent(identity,currentFileIdentity)
      if(x.id!==file.id)throw documentError('error.statusUnavailable')
      setInfo(x);updated(x)
    }).catch(e=>{if(!controller.signal.aborted){setInfo(null);setError(e)}})
      .finally(()=>{if(!controller.signal.aborted)setChecking(false)})
    return()=>controller.abort()
  },[file.id,visible,attempt,focusCount])
  const action=async (name:string)=>{setPending(true);setError('');try{const r=await request('/files/'+encodeURIComponent(file.id)+'/'+name,{method:'POST'});const x=await r.json();setInfo((old:any)=>({...old,...x}));updated(x);window.dispatchEvent(new Event('dsh-library-changed'))}catch(e){setError((e as Error).message)}finally{setPending(false)}}
  const download=async()=>{
    setDownloading(true);setError('')
    const controller=new AbortController();downloadController.current?.abort();downloadController.current=controller
    let fileUrl:{url:string;release:()=>void}|null=null
    const identity=currentFileIdentity()
    try{
      fileUrl=await fetchAuthenticatedFileUrl(file.id,'download',identity,currentFileIdentity,{signal:controller.signal})
      assertFileIdentityCurrent(identity,currentFileIdentity)
      const link=document.createElement('a');link.href=fileUrl.url;link.download=info?.name||file.name;link.style.display='none';document.body.appendChild(link)
      try{assertFileIdentityCurrent(identity,currentFileIdentity);link.click()}finally{link.remove()}
      const release=fileUrl.release;fileUrl=null;window.setTimeout(release,1000)
    }catch(e){fileUrl?.release();if(!controller.signal.aborted)setError(e instanceof Error?e:documentError('error.downloadFailed'))}
    finally{if(downloadController.current===controller)downloadController.current=null;if(!controller.signal.aborted)setDownloading(false)}
  }
  const state=info?.lifecycle, unavailable=state==='expired'||state==='trashed'
  return <>
    <header className="document-heading">
      <div className="document-identity">
        <FileTypeIcon name={info?.name || file.name}/>
        <div><h3 dir="auto" title={info?.name || file.name}>{info?.name || file.name}</h3><div className="document-meta"><span>{/\.docx?$/i.test(file.name)?ui.t('file.word'):/\.xlsx?$/i.test(file.name)?ui.t('file.excel'):file.name.split('.').pop()?.toUpperCase()}</span>{info?.size&&<span>{info.size}</span>}<span className={'document-state state-'+state}>{ui.state(state,'file.state.loading')}</span></div></div>
        <button className="btn sm document-focus-button" type="button" aria-pressed={expanded} onClick={onExpand}>{ui.t(expanded?'file.sideBySide':'file.expandReading')}</button>
      </div>
      <div className="document-workspace-actions">
        <div className="document-zoom" role="group" aria-label={ui.t('file.zoom')}><button aria-label={ui.t('file.zoomOut')} disabled={!fitWidth&&zoom<=50} onClick={()=>onReading({fitWidth:false,zoom:Math.max(50,zoom-10)})}>−</button><button aria-label={ui.t('file.zoomReset')} onClick={()=>onReading({zoom:100,fitWidth:defaultFit})}>{fitWidth?ui.t('file.fitWidth'):ui.number(zoom/100,{style:'percent'})}</button><button aria-label={ui.t('file.zoomIn')} disabled={!fitWidth&&zoom>=200} onClick={()=>onReading({fitWidth:false,zoom:Math.min(200,zoom+10)})}>+</button></div>
        <div className="document-version">{info?.versions?.length>1?<select aria-label={ui.t('file.version')} value={file.id} onChange={e=>{const f=info.versions.find((x:FileRef)=>x.id===e.target.value);if(f)onVersion(f)}}>{info.versions.map((f:FileRef)=><option key={f.id} value={f.id}>{ui.t('file.versionNumber',{version:ui.number(f.version??0)})}{['saved','trashed','expired'].includes(f.lifecycle??'')?' · '+ui.state(f.lifecycle):''}</option>)}</select>:<span>{ui.t('file.preview')}</span>}</div>
        {info&&!unavailable&&<button type="button" className="btn sm" disabled={downloading} onClick={()=>void download()}><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v6h16v-6"/></svg>{ui.t(downloading?'file.preparingDownload':'file.download')}</button>}
        {state==='temporary'&&info.can_write!==false&&<button className="btn sm primary" disabled={pending} onClick={()=>void action('save')}>{ui.t(pending?'file.saving':'file.save')}</button>}
      </div>
    </header>
    {!!error&&<div className="document-error" role="alert">{ui.resolve(error)} <button className="btn sm" onClick={()=>setAttempt(n=>n+1)}>{ui.t('common.retry')}</button></div>}
    {state==='temporary'&&<p className="document-notice">{ui.t('file.temporaryNotice',{versions:ui.number(3),days:ui.number(15)})}</p>}
    <div className="document-body" style={{visibility:info&&checking?'hidden':undefined}}>{unavailable?<div className="blank-state"><b>{ui.t(state==='trashed'?'file.trashed':'file.expired')}</b><p>{state==='trashed'?ui.t('file.trashRetention',{days:ui.number(7)}):ui.t('file.regenerate')}</p>{state==='trashed'&&info.can_write!==false&&<button className="btn" disabled={pending} onClick={()=>void action('restore')}>{ui.t('file.restore')}</button>}</div>:info?<DocumentPreview fileId={file.id} fileName={info.name || file.name} zoom={zoom} fitWidth={fitWidth} reading={{page,changed:page=>onReading({page})}}/>:!error?<div className="blank-state">{ui.t('file.loading')}</div>:null}</div>
  </>
}

function SheetPreview({fileId,zoom=100}:{fileId:string;zoom?:number}) {
  const ui=useDocumentMessages()
  const [sheet,setSheet]=useState(''),[data,setData]=useState<any>(null),[error,setError]=useState<unknown>(''),[attempt,setAttempt]=useState(0)
  useEffect(()=>{const controller=new AbortController();setError('');setData(null);void request('/files/'+encodeURIComponent(fileId)+'/preview-sheet?sheet='+encodeURIComponent(sheet),{signal:controller.signal}).then(r=>r.json()).then(x=>{if(!controller.signal.aborted){if(!Array.isArray(x.cells))throw documentError('error.sheetIncomplete');setData(x)}}).catch(e=>{if(!controller.signal.aborted)setError(e)});return()=>controller.abort()},[fileId,sheet,attempt])
  if(error)return <div className="blank-state"><b>{ui.t('preview.failed')}</b><p>{ui.resolve(error)}</p><button className="btn sm" onClick={()=>setAttempt(x=>x+1)}>{ui.t('preview.retry')}</button></div>
  if(!data)return <div className="blank-state">{ui.t('sheet.reading')}</div>
  const cells=new Map<string,unknown>(data.cells.map((c:any)=>[c.cell,c.value]))
  // Bounded reads may have no worksheet dimension; returned cells remain usable.
  let observedRows=0,observedColumns=0
  for(const c of data.cells){
    const coordinate=/^([A-Z]+)([1-9][0-9]*)$/.exec(String(c.cell))
    if(!coordinate)continue
    const row=Number(coordinate[2]);let column=0
    for(const letter of coordinate[1])column=column*26+letter.charCodeAt(0)-64
    if(Number.isSafeInteger(row)&&Number.isSafeInteger(column)){
      observedRows=Math.max(observedRows,Math.min(200,row))
      observedColumns=Math.max(observedColumns,Math.min(30,column))
    }
  }
  const declaredRows=Number.isSafeInteger(data.total_rows)&&data.total_rows>=0?data.total_rows:0
  const declaredColumns=Number.isSafeInteger(data.total_columns)&&data.total_columns>=0?data.total_columns:0
  const rowCount=Math.min(200,Math.max(declaredRows,observedRows))
  const columnCount=Math.min(30,Math.max(declaredColumns,observedColumns))
  const totalKnown=data.total_rows_known===true&&Number.isSafeInteger(data.total_rows)&&Number.isSafeInteger(data.total_columns)&&declaredRows>=observedRows&&declaredColumns>=observedColumns
  const columns=Array.from({length:columnCount},(_,i)=>i<26?String.fromCharCode(65+i):'A'+String.fromCharCode(65+i-26))
  return <div className="sheet-preview"><div className="document-toolbar"><select aria-label={ui.t('sheet.label')} value={data.sheet} onChange={e=>setSheet(e.target.value)}>{data.sheets.map((name:string)=><option key={name}>{name}</option>)}</select><span className="muted">{ui.t(totalKnown?'sheet.summaryKnown':'sheet.summaryUnknown',{totalRows:ui.number(data.total_rows??0),totalColumns:ui.number(data.total_columns??0),rows:ui.number(200),columns:ui.number(30)})}</span></div><div className="sheet-grid">{rowCount&&columnCount?<table dir="ltr" style={{zoom:zoom/100}}><thead><tr><th></th>{columns.map(c=><th key={c}>{c}</th>)}</tr></thead><tbody>{Array.from({length:rowCount},(_,i)=><tr key={i}><th>{i+1}</th>{columns.map(c=><td key={c} dir="auto">{String(cells.get(c+(i+1))??'')}</td>)}</tr>)}</tbody></table>:<div className="blank-state">{ui.t('sheet.empty')}</div>}</div></div>
}
