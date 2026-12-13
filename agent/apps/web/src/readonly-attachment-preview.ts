export const READONLY_FILE_UUID_PATTERN = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i
const UNSUPPORTED_TARGET_PARAMS = new Set([
  'token', 'access_token', 'authorization', 'account', 'account_id', 'accountid', 'user', 'user_id',
  'tenant', 'tenant_id', 'tenantid', 'exec', 'execute', 'execution', 'command', 'action', 'url',
  'href', 'redirect', 'redirect_uri', 'target',
])

export type ReadFileTarget =
  | { kind: 'none' }
  | { kind: 'invalid'; reason: 'duplicate' | 'share_conflict' | 'invalid_uuid' | 'unsupported_parameter' }
  | { kind: 'valid'; fileId: string }

export function readFileTarget(search: string): ReadFileTarget {
  const params = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search)
  const values = params.getAll('file')
  if (!values.length) return { kind: 'none' }
  if (params.has('share')) return { kind: 'invalid', reason: 'share_conflict' }
  if (values.length !== 1) return { kind: 'invalid', reason: 'duplicate' }
  if ([...params.keys()].some(key => UNSUPPORTED_TARGET_PARAMS.has(key.toLowerCase()))) {
    return { kind: 'invalid', reason: 'unsupported_parameter' }
  }
  const fileId = values[0]
  if (!READONLY_FILE_UUID_PATTERN.test(fileId)) return { kind: 'invalid', reason: 'invalid_uuid' }
  return { kind: 'valid', fileId: fileId.toLowerCase() }
}

/** Produce a same-origin locator while keeping the current deployment path. */
export function fileTargetUrl(fileId: string, baseUrl?: string): string {
  if (!READONLY_FILE_UUID_PATTERN.test(fileId)) throw new Error('文件链接ID无效')
  const currentBase = typeof window !== 'undefined' ? window.location.href : 'https://dsh.invalid/'
  const current = new URL(baseUrl ?? currentBase, currentBase)
  return (current.pathname || '/') + '?file=' + encodeURIComponent(fileId.toLowerCase())
}

type SharedPdfPreviewModule = {
  openFilePreview: (container: HTMLElement, options: FilePreviewOptions) => FilePreviewHandle
}

export type SafeAttachmentPreview = {
  dialog?: HTMLDialogElement
  destroy: () => void
  ready: Promise<unknown>
}

export type SafeAttachmentPreviewOptions = {
  blob: Blob
  filename: string
  download: () => void
  isCancelled?: () => boolean
  localization?: PreviewLocalization
}

export function filePreviewAssetUrl(moduleUrl: string): string {
  return new URL('../shared-file-preview/file-preview.js', moduleUrl).href
}

export function safeDownloadFilename(name: string, fallback = '文件'): string {
  const safe = String(name || '')
    .normalize('NFC')
    .replace(/[\\/:*?%"<>|\u0000-\u001f\u007f]/g, '_')
    .replace(/[\u202a-\u202e\u2066-\u2069]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[. ]+$/g, '')
    .slice(0, 180)
  if (!safe || safe === '.' || safe === '..') return fallback
  return /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(safe) ? '_' + safe : safe
}

function cancelled(): never {
  throw new DOMException('Attachment preview was cancelled', 'AbortError')
}

/** Render trusted PDF bytes with the shared parser; keep every other format inside a strict sandbox. */
export async function openSafeAttachmentPreview(
  container: HTMLElement,
  options: SafeAttachmentPreviewOptions,
): Promise<SafeAttachmentPreview> {
  const { blob, filename, download, isCancelled = () => false, localization } = options
  const contentType = blob.type.split(';', 1)[0].trim().toLowerCase()
  const verifiedPdf = contentType === 'application/pdf' && await blob.slice(0, 5).text() === '%PDF-'
  if (isCancelled()) cancelled()

  if (verifiedPdf) {
    const previewModuleUrl = filePreviewAssetUrl(import.meta.url)
    const previewModule = await import(/* @vite-ignore */ previewModuleUrl) as unknown as SharedPdfPreviewModule
    if (isCancelled()) cancelled()
    const safeName = safeDownloadFilename(filename)
    return previewModule.openFilePreview(container, {
      title: safeName,
      localization,
      load: async () => ({ kind: 'pdf', filename: safeName, representation:{namespace:'platform.common',key:'preview.readOnlyPdf',params:{},fallback:UI_BASE_MESSAGES['preview.readOnlyPdf']} }),
      loadBytes: async isCancelled => isCancelled() ? new Uint8Array() : new Uint8Array(await blob.arrayBuffer()),
      download,
    })
  }

  if (isCancelled()) cancelled()
  const ownerDocument = container.ownerDocument
  const texts=createTextBindings({namespace:'platform.common',messages:UI_BASE_MESSAGES,localization,document:ownerDocument})
  const objectUrl = URL.createObjectURL(blob)
  const frame = ownerDocument.createElement('iframe')
  let disposed = false
  const destroy = () => {
    if (disposed) return
    disposed = true
    texts.destroy()
    frame.remove()
    URL.revokeObjectURL(objectUrl)
  }
  frame.setAttribute('sandbox', '')
  frame.setAttribute('referrerpolicy', 'no-referrer')
  texts.attribute(frame,'title',texts.message('preview.readOnlyFile'))
  frame.style.cssText = 'display:block;width:100%;height:100%;border:0'
  frame.src = objectUrl
  container.appendChild(frame)
  return { destroy, ready: Promise.resolve() }
}
import {createTextBindings} from '../../../packages/dsh-ui/messages.mjs'
import {UI_BASE_MESSAGES} from '../../../packages/dsh-ui/localization-base.mjs'
import type {FilePreviewOptions,FilePreviewHandle,PreviewLocalization} from '../../../packages/dsh-ui/file-preview.mjs'

