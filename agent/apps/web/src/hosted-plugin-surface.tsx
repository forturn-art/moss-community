import {localizationHost} from './localization/browser'
import {useHostedMessages} from './localization/useHostedMessages'
import {hostedError,hostedMessage,withHostedMessage,identityFailure,describeHostedError,type SdkErrorMessageGetter} from './localization/hosted-error.mjs'
import {attachMessageDescriptor,readErrorBody} from '../../../packages/dsh-ui/messages.mjs'
/**
 * 唯一前台壳：能力中心 / 工作台 / 治理「前台」共用。
 * 与 /api/v1/hosted-plugins/{id}/page 加载同一 dist（page 仅研发旁路）。
 *
 * U1：未嵌入已有页面容器时，有 onBack 则统一渲染唯一壳返回，
 * 插件侧在收到 onBack 后不得再画 mc-back。
 */
import { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import {CompletionFileRegistration, type RegisterCompletionFileRenderer} from './professional-completion-file'
import {useDocumentActions} from './document-open-context'
import { getToken, getAccount } from './auth'
import { pluginErrorCode, reportFrontendError } from './frontend-errors'
import { useDraftReport } from './plugin-draft'
import { BackButton } from './asset-ui'
import { useDialog } from './dialog'
import { useResourcePicker } from './plugin-resource-picker'
import { professionalInvokeTarget, type ProfessionalDialogueBinding } from './professional-dialogue-ui'

import { loadHostedIdentity } from './hosted-plugin-identity'
import { hostedPluginViewModuleUrl } from './hosted-plugin-module-url'
import { openHostedPluginFullView, applyHostedPluginContext } from './hosted-plugin-navigation'
import { createHostedProfessionalConversation } from './hosted-professional-navigation'
import { openHostedConversationDraft } from './hosted-conversation-draft'

const API = '/api/v1'
// Volatile drafts only; identity changes erase all plugin drafts. Never store credentials.
const professionalDrafts=new Map<string,unknown>()
let draftOwner=''

export { registerHostedPluginFullViewHandler } from './hosted-plugin-navigation'
export type { OpenHostedPluginFullViewRequest } from './hosted-plugin-navigation'

type Props = {
  resourceId?: string
  /** Mount selected from the authorized panel catalogue and checked against the loaded UI. */
  panelMount?: string
  pluginId: string
  /** Optional named export from the plugin's declared front UI module. */
  conversationPlan?: boolean
  conversationPlanRefreshKey?: string
  /** Declared public method; omitted retains the shared view. */
  methodId?: string
  /** Public exact catalog target, interpreted by the destination plugin. */
  initialInterface?: {id:string;revision?:string}
  /** Opaque navigation context; interpreted only by the destination plugin. */
  initialContext?: Record<string,unknown>
  /** Optional host composition for the embedded personal settings surface. */
  personalSettings?: {mountSlot:import('./personal-settings-ui').PersonalSettingsSlots;openPersonalSpace?:()=>void}
  /** Plugin-owned navigation context only; never overrides trusted identity. */
  onContextChange?: (context: Record<string,unknown>) => void
  /** Public location binding, consumed only after this surface revalidates its identity lease. */
  publicContextChange?: Parameters<typeof applyHostedPluginContext>[1]
  /** Separate volatile drafts for independent documents on the same declared plugin page. */
  draftScope?: string
  /** front | admin */
  view?: 'front' | 'admin'
  backLabel?: string
  onBack?: () => void
  titleHint?: string
  /** 外层已提供页面标题及唯一返回；插件只渲染内容。 */
  embedded?: boolean
  /** Host may retain an essential account/settings entry when mounting fails. */
  onUnavailable?: () => void
  /** Whether the enclosing page actually shows this page heading. */
  headingProvided?: boolean
  onDirtyChange?: (dirty: boolean, discard?: () => void) => void
  /** Bound, server-owned professional dialogue profile; omitted for ordinary plugin surfaces. */
  conversationId?: string | null
  professionalProfile?: ProfessionalDialogueBinding | null
  /** Refreshes the current conversation list and returns its server-owned binding. */
  refreshProfessionalBinding?: () => Promise<ProfessionalDialogueBinding | null>
  /** App supplies its existing permission-checked storage management route. */
  onOpenStorageManagement?: () => void | Promise<void>
  /** App-owned action for one public file reference; never identity/path/config. */
  onProcessFile?: (fileRef: string) => void | Promise<void>
  /** Host-owned navigation to the same plugin professional front. */
  onOpenWorkbench?: () => void | Promise<void>
}


export function HostedPluginSurface({
  pluginId,
  conversationPlan = false,
  conversationPlanRefreshKey,
  resourceId,
  panelMount,
  methodId,
  initialInterface,
  initialContext,
  personalSettings,
  onContextChange,
  publicContextChange,
  draftScope,
  view = 'front',
  backLabel,
  onBack,
  titleHint,
  embedded = false,
  onUnavailable,
  headingProvided: explicitHeadingProvided,
  onDirtyChange,
  conversationId,
  professionalProfile,
  refreshProfessionalBinding,
  onOpenStorageManagement,
  onProcessFile,
  onOpenWorkbench,
}: Props) {
  const {t,resolve}=useHostedMessages()
  const backLabelRef=useRef(backLabel);backLabelRef.current=backLabel
  const documentActions=useDocumentActions()
  const registerCompletionFile = useContext(CompletionFileRegistration)
  const documentActionsRef=useRef(documentActions);documentActionsRef.current=documentActions
  const openWorkbenchRef=useRef(onOpenWorkbench);openWorkbenchRef.current=onOpenWorkbench||documentActions?.openWorkbench
  const contextChangeRef=useRef(onContextChange); contextChangeRef.current=onContextChange
  const publicContextRef=useRef(publicContextChange); publicContextRef.current=publicContextChange
  const unavailableRef=useRef(onUnavailable); unavailableRef.current=onUnavailable
  const {confirm} = useDialog()
  const resourcePicker=useResourcePicker()
  const confirmRef = useRef(confirm); confirmRef.current = confirm
  const ref = useRef<HTMLDivElement>(null)
  const refreshProfessionalBindingRef = useRef(refreshProfessionalBinding)
  refreshProfessionalBindingRef.current = refreshProfessionalBinding
  const processFileRef=useRef(onProcessFile);processFileRef.current=onProcessFile
  const storageManagementRef=useRef(onOpenStorageManagement)
  storageManagementRef.current=onOpenStorageManagement
  const sdkErrorGetterRef=useRef<SdkErrorMessageGetter|undefined>(undefined)
  const [error, setError] = useState<unknown>(null)
  const [loading, setLoading] = useState(true)
  const [planAvailable, setPlanAvailable] = useState(false)
  const refreshPlanRef = useRef<(() => void) | undefined>(undefined)
  const pendingPlanRefreshKey = useRef(conversationPlanRefreshKey)
  pendingPlanRefreshKey.current = conversationPlanRefreshKey
  const lastPlanRefreshKey = useRef<string | undefined>(undefined)
  useLayoutEffect(() => {
    refreshPlanRef.current?.()
  }, [conversationPlanRefreshKey])
  const [attempt, setAttempt] = useState(0)
  const [dirty, setDirty] = useState(false)
  const backRef = useRef(onBack); backRef.current = onBack
  const discardDraftRef=useRef<(()=>void)|undefined>(undefined)
  const reportDiscardDraft=useCallback(()=>discardDraftRef.current?.(),[])
  useDraftReport(dirty, onDirtyChange, reportDiscardDraft)
  const beforeLeaveRef=useRef<(()=>boolean|Promise<boolean>)|undefined>(undefined)
  const hasBack = !!onBack
  const headingProvided = explicitHeadingProvided ?? (embedded && hasBack)

  // Work IDs are resolved by the server after profile creation; that readback must not remount
  // the work surface and disturb its scroll position or open file/work tabs.
  useEffect(() => {
    const el = ref.current
    if (!el) return
    let destroyed: { destroy?: () => void; getDraft?: () => unknown; refresh?: () => void; setConversationBusy?: (busy:boolean) => void; beforeLeave?:()=>boolean|Promise<boolean>; ready?:Promise<boolean>; getInterfaceTargetResult?:()=>unknown } | null = null
    let viewState: {render: (key: string, paint: () => unknown) => unknown; destroy: () => void} | undefined
    let uiCapabilities: ReturnType<typeof import('./plugin-ui-capabilities').createHostedUiCapabilities> | undefined
    let localeResources: {destroy():void} | undefined
    let cancelled = false
    let completionFileRegistration: ReturnType<RegisterCompletionFileRenderer> | undefined
    let discardRequested = false
    let pluginReportedDirty = false
    const controller = new AbortController()
    const token = getToken() || ''
    const account = getAccount()
    const owner = JSON.stringify([account?.id, account?.tenant_id])
    if(draftOwner!==owner){professionalDrafts.clear();draftOwner=owner}
    const draftKey=JSON.stringify([owner,pluginId,resourceId,methodId||'shared',view,professionalProfile ? conversationId || '' : '',...(conversationPlan?['conversation-plan',professionalProfile?.profile_id]:[]),...(draftScope?[draftScope]:[])])
    const sameOwner = () => token === (getToken() || '') && owner === JSON.stringify([getAccount()?.id, getAccount()?.tenant_id])
    const current = () => !cancelled && !controller.signal.aborted && sameOwner()
    const discardCurrentDraft = () => {
      if (!current()) return
      discardRequested = true
      professionalDrafts.delete(draftKey)
      setDirty(false)
    }
    discardDraftRef.current=discardCurrentDraft
    const reportPluginDirty = (value: boolean) => {
      if (!current() || discardRequested) return
      const nextDirty=value===true
      if (nextDirty) pluginReportedDirty=true
      else if (pluginReportedDirty) {
        // A live dirty-to-clean transition means the editor saved or explicitly
        // discarded its business draft. Do not restore an older cached version.
        professionalDrafts.delete(draftKey)
        pluginReportedDirty=false
      }
      setDirty(nextDirty)
    }
    const ensureCurrent = () => { if (!current()) throw hostedError('error.stale') }
    const changed = () => { if (!sameOwner()) { controller.abort(); viewState?.destroy(); professionalDrafts.clear(); destroyed?.destroy?.(); el.replaceChildren(); setDirty(false); setPlanAvailable(false); setError(hostedError('error.accountChanged')) } }
    const pageHidden = () => controller.abort()
    window.addEventListener('pagehide', pageHidden)
    window.addEventListener('storage', changed)
    setDirty(false)
    ;(async () => {
      setLoading(true)
      setError(null)
      try {
        if (conversationPlan && (!token || !account?.id || !account.tenant_id || view !== 'front'
          || !conversationId || professionalProfile?.provider !== pluginId || !professionalProfile.profile_id)) return
        const identityPath=methodId?`methods/${encodeURIComponent(methodId)}/views/${view}/identity`:'identity'
        const {response: idRes, failureBody, runtime} = await loadHostedIdentity(
          `${API}/hosted-plugins/${encodeURIComponent(pluginId)}/${identityPath}`,
          `${API}/hosted-plugins/${encodeURIComponent(pluginId)}/context`,
          {signal: controller.signal, ensureCurrent, request: (path, signal) => fetch(path, {
            headers: {Authorization: 'Bearer ' + token}, signal,
          })},
        )
        if (!idRes.ok) {
          throw identityFailure(idRes.status,failureBody,runtime,pluginId)
        }
        let identityBody:any
        try {identityBody=await idRes.json()} catch(error) {ensureCurrent();throw withHostedMessage(error as Error,'identity.failed')}
        ensureCurrent()
        const ui = identityBody?.ui || {}
        if (panelMount && (view !== 'front' || ui.front !== panelMount)) throw hostedError('error.manifest')
        if (conversationPlan && !ui.front) return
        const mountName = conversationPlan ? 'mountConversationPlan' : ui[view]
        if (!mountName) throw hostedError(view === 'front' ? 'error.front' : 'error.admin')
        if (typeof ui.module !== 'string' || !/^assets\/[\w.-]+\.js$/.test(ui.module)) throw hostedError('error.manifest')
        localeResources=await localizationHost.acquireResources({pluginId,ui,signal:controller.signal,ensureCurrent,
          revalidate:async({signal})=>{
            ensureCurrent()
            const response=await fetch(`${API}/hosted-plugins/${encodeURIComponent(pluginId)}/${identityPath}`,{
              headers:{Authorization:'Bearer '+token},signal,cache:'no-store',redirect:'error',
            })
            ensureCurrent();if(!response.ok)throw Error('locale_publication_unavailable')
            const currentIdentity=await response.json();ensureCurrent();return currentIdentity?.ui
          },
        }).catch(error=>{if(error?.name!=='AbortError')console.warn('locale_resource_unavailable',pluginId);return undefined})
        ensureCurrent()
        const methodMatches = !methodId || (identityBody.method_id === methodId && identityBody.view === view)
        const allowDevelopmentUi = methodMatches && !panelMount && !conversationPlan && !resourceId
        let moduleUrl:string
        try {moduleUrl=hostedPluginViewModuleUrl(pluginId,ui,view,mountName,methodId,allowDevelopmentUi)} catch(error) {throw withHostedMessage(error as Error,Object.prototype.hasOwnProperty.call(ui,'asset_revision')?'error.moduleVersion':'error.manifest')}
        const mod: any = await import(/* @vite-ignore */ moduleUrl)
        if (!current()) return
        const mount = mod[mountName]
        if (conversationPlan && typeof mount !== 'function') return
        if (typeof mount !== 'function') throw hostedError('error.mount')
        if (conversationPlan) setPlanAvailable(true)
        const call = async (operation: string, payload: any, options?: {signal?: AbortSignal, requestId?: string, usageKind?: 'business'|'test', readOnly?: boolean, onEvent?: (event: any) => void}) => {
          ensureCurrent()
          const signal = options?.readOnly === true ? options.signal : options?.signal ? AbortSignal.any([controller.signal, options.signal]) : controller.signal
          const professionalTarget = professionalInvokeTarget(
            professionalProfile,
            conversationId,
            pluginId,
            operation,
            payload && typeof payload === 'object' && !Array.isArray(payload) ? payload : {},
          )
          const response = await fetch(professionalTarget
            ? `${API}${professionalTarget.path}`
            : `${API}/hosted-plugins/${encodeURIComponent(pluginId)}/${operation}`, {
            method: 'POST', signal,
            headers: {'Content-Type':'application/json', Authorization:'Bearer '+token,
              ...(typeof options?.onEvent === 'function' ? {Accept:'application/x-ndjson'} : {}),
              ...(!professionalTarget && options?.requestId ? {'X-DSH-Request-ID':options.requestId} : {}),
              ...(!professionalTarget && options?.usageKind === 'test' ? {'X-DSH-Usage-Kind':'test'} : {})},
            body: JSON.stringify(professionalTarget?.body ?? payload),
          }).catch(error=>{throw withHostedMessage(error,'error.transport')})
          ensureCurrent()
          // This public call requires a JSON receipt; never expose a proxy/login HTML body.
          const responseError = (message: string, key:string) => withHostedMessage(Object.assign(new Error(message), {
            code: 'HOSTED_TRANSPORT_ERROR', httpStatus: response.status,
          }),key,{status:response.status})
          const reportPluginReceipt = (code?: string) => {
            if (code) reportFrontendError({kind: 'plugin', code, area: 'hosted_plugin'})
          }
          if (!response.ok) {
            const failure=await readErrorBody(response,{ensureCurrent,signal})
            const action = response.status === 401 ? '登录已失效，请重新登录后核对当前记录'
              : response.status === 403 ? '当前账号无权执行，请联系管理员核对权限'
              : '服务未能完成请求，请稍后核对当前记录状态；不要重复提交'
            const failureError=attachMessageDescriptor(Object.assign(new Error(`${action}（HTTP ${response.status}）`),{code:'HOSTED_TRANSPORT_ERROR',httpStatus:response.status}),failure,{expectedNamespace:pluginId})
            throw withHostedMessage(failureError,response.status===401?'error.callLogin':response.status===403?'error.callDenied':'error.callFailed',{status:response.status})
          }
          if (typeof options?.onEvent === 'function') {
            try {
              const body = await readCallResponse(response, {onEvent:options.onEvent, ensureCurrent, signal, expectedNamespace:pluginId})
              reportPluginReceipt(pluginErrorCode(body))
              return body
            }
            catch (cause) {
              ensureCurrent()
              if ((cause as Error)?.name === 'AbortError') throw cause
              reportPluginReceipt('plugin_receipt_invalid')
              const failure=cause && typeof cause==='object' && 'message' in cause?cause as Error:new Error(String(cause))
              throw failure
            }
          }
          const contentType = (response.headers.get('content-type') || '').split(';')[0].trim().toLowerCase()
          if (response.status === 204 || !(contentType === 'application/json' || contentType.endsWith('+json'))) {
            reportPluginReceipt('plugin_receipt_invalid')
            throw responseError(`服务未返回有效回执，请联系管理员核对接口；未确认操作成功（HTTP ${response.status}）`,'error.receiptMissing')
          }
          let body: any
          try { body = await response.json() } catch {
            ensureCurrent()
            reportPluginReceipt('plugin_receipt_invalid')
            throw responseError(`服务响应格式异常，未确认操作成功，请核对当前记录状态（HTTP ${response.status}）`,'error.receiptFormat')
          }
          ensureCurrent()
          if (!body || typeof body !== 'object' || Array.isArray(body)) {
            reportPluginReceipt('plugin_receipt_invalid')
            throw responseError(`服务未返回有效回执，未确认操作成功（HTTP ${response.status}）`,'error.receiptInvalid')
          }
          reportPluginReceipt(pluginErrorCode(body))
          return body
        }
        const platformRequest=async(path:string,options:RequestInit&{responseType?:string,readOnly?:boolean,onUploadProgress?:(p:{loaded:number,total:number})=>void}={})=>{
          ensureCurrent();const {responseType,readOnly,onUploadProgress,...init}=options;const headers=new Headers(init.headers);headers.set('Authorization','Bearer '+token);
          const response=await (onUploadProgress?uploadRequest:fetch)(API+path,{...init,...(onUploadProgress?{onUploadProgress}:{}),headers,signal:readOnly===true?init.signal:init.signal?AbortSignal.any([controller.signal,init.signal]):controller.signal}).catch((error:unknown)=>{throw withHostedMessage(error instanceof Error?error:new Error(String(error)),'error.transport')});
          if(!response.ok){
            const failure=await readErrorBody(response,{ensureCurrent,signal:init.signal??undefined});ensureCurrent()
            const detail=failure?.detail
            const message=typeof detail==='string'?detail:typeof detail?.message==='string'?detail.message:'请求失败（HTTP '+response.status+'）'
            const rawCode=typeof detail==='string'?detail:detail?.code
            const code=typeof rawCode==='string'&&/^[a-z][a-z0-9_]{0,79}$/.test(rawCode)?rawCode:'platform_request_failed'
            // Preserve safe public error semantics for CAS and unknown-result recovery.
            const failureError=attachMessageDescriptor(Object.assign(new Error(message),{httpStatus:response.status,status:response.status,code,detail:message}),failure)
            throw typeof detail==='string'||typeof detail?.message==='string'?failureError:withHostedMessage(failureError,'error.request',{status:response.status})
          }
          const body=responseType==='blob'?await response.blob():await response.json();ensureCurrent();return body;
        }
        const {createProfessionalClient,uploadRequest,createDeclaredUiHttp,readCallResponse,getSdkErrorMessage}=await import(/* @vite-ignore */ `${API}/hosted-plugins/_api-client.js`);ensureCurrent()
        sdkErrorGetterRef.current=getSdkErrorMessage
        viewState=createProfessionalClient.ui?.createViewState(el)
        const {createAuthorizedSlotPresentation,observeSlotResponses}=await import('./localization/authorized-slot-presentation.mjs');ensureCurrent()
        const slotPresentation=createAuthorizedSlotPresentation({client:localizationHost.client,
          readIdentity:()=>JSON.stringify([getToken(),getAccount()?.tenant_id,getAccount()?.id]),
          getNamespaceGeneration:localizationHost.getNamespaceGeneration,getNamespaceInstance:localizationHost.getNamespaceInstance,
          captureResourceInstances:localizationHost.captureResourceInstances,accountId:account?.id||'',tenantId:account?.tenant_id||'',ensureCurrent,signal:controller.signal})
        const {createDevelopmentSourcePresentation,combinePresentations}=await import('./localization/development-source-presentation.mjs');ensureCurrent()
        const sourcePresentation=createDevelopmentSourcePresentation({request:platformRequest,localization:localizationHost.client,
          readIdentity:()=>{const account=getAccount();return JSON.stringify([getToken(),account?.tenant_id,account?.id,account?.permissions])},ensureCurrent,signal:controller.signal})
        const presentation=combinePresentations(slotPresentation.facade,sourcePresentation)
        const http=observeSlotResponses(createDeclaredUiHttp({routes:ui.http_routes,signal:controller.signal,ensureCurrent,fetchResponse:(path:string,init:RequestInit)=>{
          ensureCurrent();const headers=new Headers(init.headers);headers.set('Authorization','Bearer '+token);
          return fetch(API+path,{...init,headers,redirect:'error'})
        }}),slotPresentation)
        const client = createProfessionalClient({pluginId,resourceId,identity:identityBody.identity||identityBody,request:platformRequest,call,httpTransport:http,fileBlob:async(fileId:string,options:{kind:"open"|"download";signal?:AbortSignal})=>{
          ensureCurrent();return platformRequest(`/files/${encodeURIComponent(fileId)}/${options.kind}`,{signal:options.signal,responseType:"blob",redirect:"error"})
        },lifecycleSignal:controller.signal,
          cancelCall: professionalProfile ? undefined : (requestId:string) => fetch(`${API}/hosted-plugins/${encodeURIComponent(pluginId)}/cancel`, {
            method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+token},
            body:JSON.stringify({request_id:requestId}),signal:AbortSignal.timeout(3000),keepalive:true,
          }),
          authorization: async (action: 'list' | 'approve' | 'revoke' | 'invitation' | 'delete' | 'cleanup' | 'rename', payload?: {id?: string, code?: string, account_id?: string, name?: string}) => {
            ensureCurrent()
            const path = `${API}/client-access/${encodeURIComponent(pluginId)}${action === 'list' ? '' : '/' + action}`
            const response = await fetch(path, {method: action === 'list' ? 'GET' : 'POST', signal: controller.signal,
              headers: {'Content-Type':'application/json', Authorization:'Bearer '+token},
              ...(action === 'list' ? {} : {body: JSON.stringify(payload)})}).catch(error=>{throw withHostedMessage(error,'error.transport')})
            const body = await response.json(); ensureCurrent()
            if (!response.ok) {
              const failure=attachMessageDescriptor(new Error(typeof body?.detail === 'string' ? body.detail : '客户端授权未保存'),body)
              throw typeof body?.detail==='string'?failure:withHostedMessage(failure,'error.authorization')
            }
            return body
          },
          downloadFile: async (fileId: string) => {
            ensureCurrent()
            if (!fileId || typeof fileId !== 'string') throw hostedError('error.fileMissing')
            const response = await fetch(`${API}/files/${encodeURIComponent(fileId)}/download`, {
              headers: {Authorization:'Bearer '+token}, signal:controller.signal,
            }).catch(error=>{throw withHostedMessage(error,'error.transport')})
            if (!response.ok) throw hostedError(response.status === 404 ? 'error.fileDenied' : 'error.download')
            const blob = await response.blob(); ensureCurrent(); return blob
          },
        })
        const {createHostedUiCapabilities}=await import('./plugin-ui-capabilities');ensureCurrent()
        uiCapabilities=createHostedUiCapabilities({request:platformRequest,client,signal:controller.signal,ensureCurrent,getSdkErrorMessage,presentation,
          openUrl: documentActionsRef.current?.openUrl ? url=>{ensureCurrent();documentActionsRef.current?.openUrl?.(url)} : undefined,
          openDocument:documentActionsRef.current?file=>{ensureCurrent();documentActionsRef.current?.open(file)}:undefined,
          selectResource:options=>{ensureCurrent();return resourcePicker.open(options,controller.signal)},
          personalSettings:embedded&&view==='front'&&personalSettings?{
            ...personalSettings,
            mountSlot(slot,container){
              ensureCurrent()
              if(!(container instanceof HTMLElement)||container===el||!el.contains(container))throw hostedError('error.container')
              const dispose=personalSettings.mountSlot(slot,container)
              let closed=false
              const close=()=>{if(closed)return;closed=true;controller.signal.removeEventListener('abort',close);dispose()}
              controller.signal.addEventListener('abort',close,{once:true})
              return close
            },
          }:undefined,openStorageManagement:()=>{
          const open=storageManagementRef.current
          if(!open)throw hostedError('error.storage')
          return open()
        }})
        const clientActions=view==='front' && ui.client_actions && account?.tenant_id && account.id
          ? (await import('./client-action')).hostedClientActions(pluginId,ui.client_actions,{tenantId:account.tenant_id,accountId:account.id},ensureCurrent)
          : undefined
        ensureCurrent()
        destroyed = mount(el, {
          client,
          registerCompletionFileRenderer:conversationPlan && registerCompletionFile ? ((render) => {
            ensureCurrent()
            completionFileRegistration?.release()
            completionFileRegistration=registerCompletionFile((element,target,available) => {
              ensureCurrent()
              return render(element,target,available)
            })
            return completionFileRegistration
          }) satisfies RegisterCompletionFileRenderer : undefined,
          clientActions,
          http,
          files:client.files,
          onOpenWorkbench:typeof openWorkbenchRef.current==='function'?async()=>{ensureCurrent();await openWorkbenchRef.current?.();ensureCurrent()}:undefined,
          ui:uiCapabilities.ui,
          openStorageManagement:uiCapabilities.openStorageManagement,
          canOpenStorageManagement:typeof storageManagementRef.current==='function',
          canProcessFiles:typeof processFileRef.current==='function',
          onProcessFile:async(fileRef:string)=>{
            ensureCurrent()
            const open=processFileRef.current
            if(!open||typeof fileRef!=='string'||!fileRef||fileRef.length>200)throw hostedError('error.processing')
            await open(fileRef);ensureCurrent()
          },
          initialInterface,
          initialContext,
          onContextChange:(value:Record<string,unknown>)=>{ if(current() && value && typeof value==='object' && !Array.isArray(value)){if(publicContextRef.current)applyHostedPluginContext(value,publicContextRef.current);contextChangeRef.current?.(value)} },
          preserveView: viewState?.render,
          resource: resourceId ? {id: resourceId} : undefined,
          isCurrent:current,
          confirm:async(options:any)=>{ensureCurrent();const accepted=await confirmRef.current(options);ensureCurrent();return accepted},
          identity: identityBody.identity || identityBody,
          view,
          methodId: identityBody.method_id || methodId,
          conversationId,
          professionalProfile,
          refreshProfessionalBinding: async () => {
            const refresh = refreshProfessionalBindingRef.current
            if (!refresh) throw hostedError('error.binding')
            return refresh()
          },
          initialDraft: professionalDrafts.get(draftKey),
          onBack: hasBack ? () => {ensureCurrent();backRef.current?.()} : undefined,
          onDirtyChange: reportPluginDirty,
          confirmDiscard: () => confirmRef.current({title:hostedMessage('confirm.title'),message:hostedMessage('confirm.message'),danger:true,okText:hostedMessage('confirm.action')}),
          get backLabel(){return backLabelRef.current??localizationHost.client.t('platform.hosted','ui.back',{},'返回能力中心')},
          embedded,
          headingProvided,
          openConversationDraft: (draftText: string, preparation?: {submission_ref?: string}) => {
            ensureCurrent()
            const ref = preparation?.submission_ref
            const readingSource = view === 'front' && resourceId && typeof ref === 'string' && /^[a-f0-9]{32}$/.test(ref)
              ? {resourceId, submissionRef: ref} : undefined
            return openHostedConversationDraft({draftText, isCurrent: current, readingSource})
          },
          createProfessionalConversation: () => {
            ensureCurrent()
            createHostedProfessionalConversation({ pluginId, isCurrent: current })
          },
          openFullView: embedded && conversationId && professionalProfile ? async () => {
            ensureCurrent()
            await openHostedPluginFullView({ pluginId, conversationId, professionalProfile })
          } : undefined,
        })
        if (typeof destroyed === 'function') destroyed = {destroy:destroyed}
        if (conversationPlan) {
          let lastBusy: boolean | undefined
          refreshPlanRef.current = () => {
            const key = pendingPlanRefreshKey.current
            if (!current()) return
            const busy = key === undefined
            if (destroyed?.setConversationBusy && busy !== lastBusy) {
              lastBusy = busy
              if (busy) lastPlanRefreshKey.current = undefined
              destroyed.setConversationBusy(busy)
            }
            if (!key || key === lastPlanRefreshKey.current) return
            lastPlanRefreshKey.current = key
            void destroyed?.refresh?.()
          }
          refreshPlanRef.current()
        }
        if(initialInterface)await (await import('./development-interface-target'))
          .confirmCurrentDevelopmentInterfaceMount(destroyed,initialInterface,current,()=>el.replaceChildren())
        beforeLeaveRef.current=destroyed?.beforeLeave
      } catch (e: any) {
        if (current()) { setError(e); unavailableRef.current?.() }
      } finally {
        if (current()) setLoading(false)
      }
    })()
    return () => {
      beforeLeaveRef.current=undefined
      completionFileRegistration?.release()
      refreshPlanRef.current=undefined
      lastPlanRefreshKey.current=undefined
      cancelled = true
      viewState?.destroy()
      controller.abort()
      uiCapabilities?.destroy()
      localeResources?.destroy()
      window.removeEventListener('pagehide', pageHidden)
      window.removeEventListener('storage', changed)
      try {
        if(token===(getToken()||'')&&owner===JSON.stringify([getAccount()?.id,getAccount()?.tenant_id])&&destroyed?.getDraft){
          if (discardRequested) professionalDrafts.delete(draftKey)
          else {
            const draft=destroyed.getDraft()
            if(draft!==undefined)professionalDrafts.set(draftKey,draft)
            else professionalDrafts.delete(draftKey)
          }
        }
      destroyed?.destroy?.()
      } catch {
        /* ignore */
      }
      if(discardDraftRef.current===discardCurrentDraft)discardDraftRef.current=undefined
    }
  }, [pluginId, panelMount, conversationPlan, registerCompletionFile, resourceId, methodId, initialInterface?.id, initialInterface?.revision, initialContext, personalSettings, draftScope, view, hasBack, embedded, headingProvided, attempt, conversationId, professionalProfile?.profile_id, professionalProfile?.provider, professionalProfile?.platform_project_id])

  const failure=error?describeHostedError(error,{getSdkErrorMessage:sdkErrorGetterRef.current}):null
  const showPendingHeading = view === 'admin' && embedded && !headingProvided && !!titleHint && (loading || !!error)
  return (
    <div className={embedded ? 'hosted-plugin-surface embedded' : `hosted-plugin-surface${onBack ? ' full-view' : ''}`} style={{ width: '100%', minWidth: 0, ...(embedded ? {height:'100%', minHeight:0, display:'flex', flexDirection:'column'} : {}), ...(showPendingHeading ? {padding:'clamp(16px, 3vw, 24px)', boxSizing:'border-box'} : {}), ...(conversationPlan && !planAvailable ? {display:'none'} : {}) }}>
      {/* U1：外层已有返回时不叠加；否则 loading/error/已挂载共用返回 */}
      {onBack && !embedded && (
        <BackButton label={backLabel??t('ui.back')} onClick={async()=>{if(!beforeLeaveRef.current||await beforeLeaveRef.current())backRef.current?.()}} marginBottom={8} />
      )}
      {titleHint && !embedded && (
        <div className="muted" style={{ fontSize: 12, marginBottom: 6 }}>
          {titleHint}
        </div>
      )}
      {showPendingHeading && <header style={{marginBottom:24}}><h2 style={{fontSize:22,fontWeight:600,lineHeight:1.4,margin:0}}>{titleHint}</h2></header>}
      {loading && <div className="muted" role="status" aria-live="polite" style={{display:'flex',alignItems:'center',justifyContent:'center',gap:8,minHeight:'min(240px, 45vh)',flex:1}}><span className="spinner" aria-hidden="true"/>{t('ui.loading')}</div>}
      {failure && (
        <div
          className="desc-banner"
          role="alert"
          style={{
            borderColor: 'var(--danger-bd)',
            background: 'var(--danger-bg)',
            color: 'var(--danger)',
          }}
        >
          <div>{resolve(failure.user)}</div>
          <button className="btn sm" disabled={loading} onClick={() => setAttempt(value => value + 1)} style={{ marginTop: 12 }}>
            {t('ui.reload')}
          </button>
          {failure.tech.length ? (
            <details style={{ marginTop: 8, color: 'var(--ink)', fontSize: 12 }}>
              <summary>{t('ui.technical')}</summary>
              <pre dir="auto" style={{ overflowWrap:'anywhere', whiteSpace: 'pre-wrap', margin: '6px 0 0' }}>{failure.tech.map(value=>resolve(value)).join('\n')}</pre>
            </details>
          ) : null}
        </div>
      )}
      <div ref={ref} style={{ width: '100%', minWidth: 0, minHeight: embedded || conversationPlan ? 0 : '60vh', ...(embedded ? {height:'100%', flex:1} : {}) }} />
      {resourcePicker.render((provider,pickerContext,onChange,onUnavailable)=><HostedPluginSurface pluginId={provider} view="front" embedded initialContext={pickerContext} onContextChange={onChange} onUnavailable={onUnavailable} draftScope="resource-picker" />)}
    </div>
  )
}

export default HostedPluginSurface
