import {localizationHost} from './localization/browser'
import {createPersonalSettingsCapability,type PersonalSettingsSlots} from './personal-settings-ui'
/** Generic native-host UI capabilities. Only host-owned request/auth closures enter here. */
// Public DOM package declarations are supplied by the current UI package.
import {createPagination} from '../../../packages/dsh-ui/pagination.mjs'
import {createTextBindings,attachMessageDescriptor} from '../../../packages/dsh-ui/messages.mjs'
import {UI_BASE_MESSAGES} from '../../../packages/dsh-ui/localization-base.mjs'
import type {FilePreviewOptions,FilePreviewHandle} from '../../../packages/dsh-ui/file-preview.mjs'
import {openPluginShare} from './plugin-share'
import {sharingMessage,sharingError} from './localization/sharing.mjs'
import {filePreviewAssetUrl, openSafeAttachmentPreview, safeDownloadFilename} from './readonly-attachment-preview'
import {createModelConfigurationCapability} from './model-configuration-ui'
import type {SdkErrorMessageGetter} from './localization/hosted-error.mjs'
import type {DevelopmentSourcePresentation} from './localization/development-source-presentation.mjs'

type DownloadClient = {downloadFile: (id: string) => Promise<Blob>}
type PlatformRequest = (path: string, options?: RequestInit & {responseType?: string}) => Promise<any>
type ResourceReference = {kind: string; provider: string; id: string; version?: string | number}
type PreviewHandle = {destroy: () => void; ready?: Promise<unknown>}
type PreviewModule = {openFilePreview: (container: HTMLElement, options: FilePreviewOptions) => FilePreviewHandle}
const previewError=(key:string)=>attachMessageDescriptor(new Error(UI_BASE_MESSAGES[key]),{message_descriptor:{namespace:'platform.common',key,params:{},fallback:UI_BASE_MESSAGES[key]}})
const missing = (name: string) => Error(`${name}尚未接通（service_not_ready）`)
const safeId = (id: unknown): string => {
  if (typeof id !== 'string' || !/^[A-Za-z0-9_-]{1,200}$/.test(id)) throw previewError('preview.invalidFileId')
  return id
}
// Same outline semantics as the host's Lucide-style catalogue, no React/private plugin dependency.
const paths: Record<string,string> = {
  folder:'M3 7V5h7l2 3h9v12H3V7Z',
  plus:'M12 5v14M5 12h14',
  upload:'M12 16V3m-5 5 5-5 5 5M4 16v5h16v-5',
  download:'M12 3v13m-5-5 5 5 5-5M4 16v5h16v-5',
  'chevron-down':'m6 9 6 6 6-6',
  'chevron-right':'m9 6 6 6-6 6',
  star:'m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3l-5.6 2.9 1.1-6.2L3 9.6l6.2-.9L12 3Z',
  'layout-grid':'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  list:'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01',
  'external-link':'M15 3h6v6m0-6L10 14M9 3H3v18h18v-6',
  'folder-input':'M3 7V5h7l2 3h9v12H3V7Zm6 7h8m-3-3 3 3-3 3',
  'trash-2':'M3 6h18M8 6V3h8v3M5 6l1 15h12l1-15M10 10v7M14 10v7',
  'file-text':'M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h6',
  workflow:'M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4',
}
export function createHostedUiCapabilities({request, client, signal, ensureCurrent, openStorageManagement, personalSettings, selectResource, openDocument, openUrl, presentation, getSdkErrorMessage}: {
  request: PlatformRequest; client: DownloadClient; signal: AbortSignal; ensureCurrent: () => void;
  openStorageManagement?: () => void | Promise<void>;
  personalSettings?: {mountSlot:PersonalSettingsSlots;openPersonalSpace?:()=>void}
  selectResource?: (options:unknown)=>Promise<unknown>
  openDocument?: (file:{id:string;name:string;lifecycle?:string;version?:number})=>void
  openUrl?: (url:string)=>void
  getSdkErrorMessage?: SdkErrorMessageGetter
  presentation?: Pick<DevelopmentSourcePresentation,'text'> & Partial<Pick<DevelopmentSourcePresentation,'prepare'>>
}) {
  let destroyed=false
  const handles = new Set<PreviewHandle>(), urls = new Set<string>()
  const check = () => {ensureCurrent(); if (signal.aborted) throw new DOMException('插件页面已离开','AbortError')}
  const cleanup = () => {destroyed=true;for (const handle of handles) handle.destroy(); handles.clear(); for (const url of urls) URL.revokeObjectURL(url); urls.clear()}
  signal.addEventListener('abort',cleanup,{once:true})
  const download = async (id: string, name: string) => {
    check(); const blob = await client.downloadFile(safeId(id)); check()
    if (!(blob instanceof Blob)) throw previewError('preview.downloadNoBytes')
    const url=URL.createObjectURL(blob);urls.add(url)
    const a=document.createElement('a');a.href=url;a.download=safeDownloadFilename(name);document.body.append(a);a.click();a.remove()
  }
  return {
    ui: {
      canOpenDocument:typeof openDocument==='function',
      ...(openUrl ? {openUrl(url:string){check();openUrl(url)}} : {}),
      async openDocument(file:{id:string}) {
        check();if(!openDocument)throw missing('文档侧栏')
        const id=safeId(file?.id)
        const saved=await request(`/files/${encodeURIComponent(id)}/status`,{signal});check()
        if(saved?.id!==id||typeof saved.name!=='string'||!saved.name||['trashed','expired'].includes(saved.lifecycle))throw Error('文件不存在或暂不可打开')
        openDocument({id,name:saved.name,lifecycle:saved.lifecycle,version:saved.version})
      },
      localization: localizationHost.capability(check,signal),
      ...(presentation?{presentation}:{}),
      ...(getSdkErrorMessage?{getSdkErrorMessage(error:unknown){
        try {if(destroyed)return null;check();return getSdkErrorMessage(error)}catch{return null}
      }}:{}),
      createTextBindings(options:{namespace:string;messages:Readonly<Record<string,string>>}) {
        check()
        const binding=createTextBindings({...options,document,localization:localizationHost.capability(check,signal)})
        const handle={...binding,destroy(){handles.delete(handle);binding.destroy()}}
        handles.add(handle)
        return handle
      },
      async selectResource(options:unknown) {check();if(!selectResource)throw missing('资源选择界面');const result=await selectResource(options);check();return result},
      /** A visible shell header already owns the declared global header slots. */
      hasGlobalHeader() {check();return !!document.getElementById('global-notifications')?.getClientRects().length},
      personalSettings: createPersonalSettingsCapability({request,ensureCurrent:check,...personalSettings}),
      modelConfiguration: createModelConfigurationCapability({request, signal, ensureCurrent:check}),
      createPagination,
      async renameFile(fileId: string, name: string) {
        check();const id=safeId(fileId)
        if(typeof name!=='string'||!name.trim()||name.length>240)throw previewError('preview.invalidFileName')
        const result=await request(`/files/${id}/name`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({name}),signal})
        check();return result
      },
      async deleteFile(fileId: string) {
        check();const result=await request(`/files/${safeId(fileId)}`,{method:'DELETE',signal})
        check();return result
      },
      icon(name: string, options: {size?: number} = {}) {
        check();const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
        svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('width',String(options.size||14));svg.setAttribute('height',String(options.size||14))
        svg.setAttribute('fill','none');svg.setAttribute('stroke','currentColor');svg.setAttribute('stroke-width','1.65');svg.setAttribute('stroke-linecap','round');svg.setAttribute('stroke-linejoin','round');svg.setAttribute('aria-hidden','true')
        if(name==='database'){
          const ellipse=document.createElementNS(svg.namespaceURI,'ellipse');ellipse.setAttribute('cx','12');ellipse.setAttribute('cy','5');ellipse.setAttribute('rx','7');ellipse.setAttribute('ry','3');svg.append(ellipse)
        }
        const path=document.createElementNS(svg.namespaceURI,'path');path.setAttribute('d',name==='database'?'M5 5v14c0 4 14 4 14 0V5M5 12c0 4 14 4 14 0':paths[name]||paths['file-text']);svg.append(path);return svg
      },
      mountFilePreview(container: HTMLElement, {fileId,fileName,signal:previewSignal,embedded=false}: {fileId: string; fileName: string; client?: DownloadClient; signal?: AbortSignal; embedded?: boolean}) {
        check();if(previewSignal?.aborted)throw new DOMException('预览已关闭','AbortError');const id=safeId(fileId);if(typeof fileName!=='string'||!fileName)throw previewError('preview.invalidFileName')
        const loadSignal=previewSignal?AbortSignal.any([signal,previewSignal]):signal
        let dead=false,active: PreviewHandle | undefined,opening=false
        const localization=localizationHost.capability(check,loadSignal)
        const texts=createTextBindings({namespace:'platform.common',messages:UI_BASE_MESSAGES,localization,document:container.ownerDocument})
        const hint=document.createElement('p'),button=document.createElement('button'),error=document.createElement('p')
        texts.text(hint,texts.message(embedded?'preview.loading':'preview.openHint'))
        button.type='button';texts.text(button,texts.message('preview.open'));button.hidden=embedded;error.setAttribute('role','alert')
        const showError=(value:unknown)=>{if(!dead)texts.text(error,()=>texts.resolve(value instanceof Error?value:String(value)))}
        container.replaceChildren(hint,button,error)
        const localCheck = () => {check();if(dead||previewSignal?.aborted||!container.isConnected)throw new DOMException('预览已关闭','AbortError')}
        const loadBytes = async (cancelled: () => boolean) => {
          localCheck();const route=/\.(doc|docx)$/i.test(fileName)?'/preview-pdf':'/download'
          const blob=await request(`/files/${encodeURIComponent(id)}${route}`,{responseType:'blob',signal:loadSignal});localCheck();if(!(blob instanceof Blob))throw previewError('preview.bytesFailed');if(cancelled())throw new DOMException('预览已关闭','AbortError')
          const bytes=new Uint8Array(await blob.arrayBuffer());localCheck();if(cancelled())throw new DOMException('预览已关闭','AbortError');return bytes
        }
        button.onclick=async()=>{
          if(opening||dead)return;opening=true;button.disabled=true;texts.text(error,'')
          try {
            localCheck()
            // Public artifact distributed by the existing prebuild; no platform private module.
            const moduleUrl=filePreviewAssetUrl(import.meta.url)
            const module = await import(/* @vite-ignore */ moduleUrl) as PreviewModule
            localCheck();active?.destroy();if(embedded)container.replaceChildren(error)
            if(/\.(png|jpe?g|gif|webp|bmp)$/i.test(fileName)){
              const blob=await request(`/files/${encodeURIComponent(id)}/open`,{signal:loadSignal,responseType:'blob'});localCheck()
              if(!(blob instanceof Blob))throw previewError('preview.noBytes')
              active=await openSafeAttachmentPreview(container,{blob,filename:fileName,localization,download:()=>{void download(id,fileName).catch(showError)},isCancelled:()=>dead||signal.aborted||previewSignal?.aborted===true});
              if(dead||signal.aborted||previewSignal?.aborted){active.destroy();localCheck()}
              localCheck();await active.ready;return
            }
            active=module.openFilePreview(container,{title:fileName,embedded,localization,
              load:async(options={})=>{
                localCheck()
                if(/\.(pdf|doc|docx)$/i.test(fileName))return{kind:'pdf',filename:fileName,representation:texts.message('preview.originalLabel')}
                if(/\.xlsx$/i.test(fileName)){
                  const sheet=typeof options.sheet==='string'?options.sheet:''
                  const value=await request(`/files/${encodeURIComponent(id)}/preview-sheet?sheet=${encodeURIComponent(sheet)}`,{signal:loadSignal})
                  localCheck();if(!Array.isArray(value?.cells)||!Array.isArray(value?.sheets))throw previewError('preview.sheetIncomplete')
                  return {...value,kind:'sheet',filename:fileName,page:Math.max(1,Math.min(4,Number(options.page)||1)),total_rows:Math.min(200,Number(value.total_rows)||0),range:texts.message('preview.rangeLimit',{range:'A1:AD200',rows:()=>localization.formatNumber(200)})}
                }
                const value=await request(`/files/${encodeURIComponent(id)}/preview`,{signal:loadSignal})
                localCheck();if(typeof value?.text!=='string')throw previewError('preview.responseIncomplete')
                return{kind:'text',filename:value.name||fileName,text:value.text,truncated:value.truncated===true,representation:texts.message('preview.contentPreview')}
              },loadBytes,download:()=>download(id,fileName)})
            await active.ready;localCheck()
          }catch(e){if(!dead&&!signal.aborted)showError(e)}
          finally{opening=false;if(!dead)button.disabled=false}
        }
        const handle={destroy(){if(dead)return;dead=true;texts.destroy();active?.destroy();button.onclick=null;previewSignal?.removeEventListener('abort',handle.destroy);handles.delete(handle)}}
        handles.add(handle);previewSignal?.addEventListener('abort',handle.destroy,{once:true});if(embedded)button.click();return handle
      },
      async share({title,resource,onClose}: {title: string; resource: ResourceReference; onClose?: () => void}) {
        check()
        if(!resource||typeof resource.provider!=='string'||!resource.provider.trim())throw sharingError('error.resourceReference')
        const id=safeId(resource.id)
        let options
        if(resource.kind==='file') options={title,attachments:[{file_id:id,name:title}]}
        else if(resource.kind==='library_file'){
          if(typeof resource.version!=='string'||!/^[0-9a-f]{64}$/.test(resource.version))throw sharingError('error.fileVersion')
          options={title,resource:{kind:'library_file',provider:resource.provider,id,version:resource.version},allowAttachments:false,
            description:sharingMessage('resource.fileDescription')}
        }else if(resource.kind==='dataset'||resource.kind==='library_dataset') {
          if(typeof resource.version!=='string'||!/^[0-9a-f]{64}$/.test(resource.version))throw sharingError('error.datasetVersion')
          options={title,resource:{kind:'library_dataset',provider:resource.provider,id,version:resource.version},allowAttachments:false,
            description:sharingMessage('resource.datasetDescription')}
        }else throw sharingError('error.unsupportedResource')
        let handle: PreviewHandle | undefined
        handle=await openPluginShare({...options,onClose:()=>{
          if(!handle||!handles.delete(handle))return
          try{check()}catch{return}
          onClose?.()
        }},signal)
        check();handles.add(handle);return handle
      },
    },
    async openStorageManagement() {
      check();if(!openStorageManagement)throw missing('空间管理入口')
      await openStorageManagement();check()
    },
    destroy(){signal.removeEventListener('abort',cleanup);cleanup()},
  }
}
