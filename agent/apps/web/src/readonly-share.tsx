import './conversation-list.css'
import {localizationHost} from './localization/browser'
import { useEffect, useRef, useState } from 'react'
import { getToken,getAccount } from './auth'
import {sharingMessage,sharingError,sharingFailure,withSharingMessage} from './localization/sharing.mjs'
import {useSharingMessages} from './localization/useSharingMessages'
import { conversationShareUrl, fetchConversationShare, sharedAttachmentUrl, shareConversation } from './conversation-api'
import { openPluginShare } from './plugin-share'
import { openSafeAttachmentPreview, safeDownloadFilename } from './readonly-attachment-preview'

type SharedMessage = { id?: string; role?: string; content?: string; created_at?: string; attachments?: unknown[] }
type SharedAttachment = { file_id?: unknown; id?: unknown; name?: unknown; open_url?: unknown; download_url?: unknown }

const shareIdentity=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id])

function authenticatedRequest(input: RequestInfo | URL, init?: RequestInit) {
  const token = getToken()
  const headers = new Headers(init?.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  return fetch(input, { ...init, headers })
}

function authenticatedRequestForToken(token: string, input: RequestInfo | URL, init?: RequestInit, ownerIdentity?:string) {
  if (!token || getToken() !== token || (ownerIdentity!==undefined&&ownerIdentity!==shareIdentity())) return Promise.reject(sharingError('error.identity'))
  const headers = new Headers(init?.headers)
  headers.set('Authorization', `Bearer ${token}`)
  return fetch(input, { ...init, headers })
}

function safeShareError(error: unknown,permissionKey='error.permission'): Error {
  const value=error instanceof Error?error:new Error(String(error??''))
  const status=(error as {status?:unknown}|null)?.status
  return withSharingMessage(value,status===401||status===403||status===404?permissionKey:'error.unconfirmed')
}

export function ConversationShareDialog({ conversationId, onClose }: { conversationId: string; onClose: () => void }) {
  const {t,resolve}=useSharingMessages()
  const [error, setError] = useState<unknown>('')
  const onCloseRef = useRef(onClose)
  const ownerRef=useRef(shareIdentity())
  const [attempt, setAttempt] = useState(0)
  onCloseRef.current = onClose
  useEffect(() => {
    const controller = new AbortController()
    const ownerToken = getToken()
    const ownerIdentity=shareIdentity()
    ownerRef.current=ownerIdentity
    let active = true
    void openPluginShare({
      heading: sharingMessage('dialog.heading'),
      description: sharingMessage('dialog.description'),
      noteLabel: sharingMessage('dialog.note'),
      submitLabel: sharingMessage('dialog.submit'),
      allowAttachments: false,
      onSubmit: async payload => {
        if (!active || controller.signal.aborted || !ownerToken || shareIdentity()!==ownerIdentity) return { ok: false, error: sharingError('error.identity') }
        try {
          const result = await shareConversation(authenticatedRequest, conversationId, {
            recipients: payload.recipients,
            request_id: payload.request_id,
            ...(payload.note.trim() ? { note: payload.note.trim() } : {}),
          })
          if (!active || controller.signal.aborted || shareIdentity()!==ownerIdentity) return { ok: false, error: sharingError('error.identity') }
          return {
            ok: true,
            message: sharingMessage(result.duplicate?'result.duplicate':'result.sent'),
            href: conversationShareUrl(result.share_id),
            linkLabel: sharingMessage('result.link'),
          }
        } catch (caught) {
          if (!active || controller.signal.aborted || shareIdentity()!==ownerIdentity) return { ok: false, error: sharingError('error.identity') }
          return { ok: false, error: safeShareError(caught) }
        }
      },
      onClose: () => { if (active&&ownerIdentity===shareIdentity()) onCloseRef.current() },
    }, controller.signal).catch(caught => {
      if (active && !controller.signal.aborted && (caught as {name?:string})?.name!=='AbortError') setError(safeShareError(caught))
    })
    return () => { active = false; controller.abort() }
  }, [conversationId, attempt])

  if (!error||ownerRef.current!==shareIdentity()) return null
  return <div className="modal conversation-share-error-layer" role="presentation">
    <section className="modal-box" role="alertdialog" aria-modal="true" aria-labelledby="conversation-share-error-title">
      <h3 id="conversation-share-error-title">{t('error.openTitle')}</h3>
      <p>{resolve(error)}</p>
      <div className="btns"><button type="button" className="btn" onClick={onClose}>{t('action.close')}</button><button type="button" className="btn primary" onClick={() => { setError(''); setAttempt(value => value + 1) }}>{t('action.retry')}</button></div>
    </section>
  </div>
}

export function ReadonlyConversationSharePage({ shareId, onBack }: { shareId: string; onBack: () => void }) {
  const [share, setShare] = useState<Record<string, unknown> | null>(null)
  const {t,resolve,timestamp}=useSharingMessages()
  const [error, setError] = useState<unknown>('')
  const [fileError, setFileError] = useState<unknown>('')
  const [busyFile, setBusyFile] = useState<string | null>(null)
  const [retry, setRetry] = useState(0)
  const [snapshotIdentity, setSnapshotIdentity] = useState(shareIdentity)
  const currentIdentity=shareIdentity()
  const fileRequest = useRef<AbortController | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    const ownerToken = getToken()
    const ownerIdentity=shareIdentity()
    setSnapshotIdentity(ownerIdentity)
    setShare(null); setError(''); setFileError(''); setBusyFile(null)
    const request = (input: RequestInfo | URL, init?: RequestInit) => authenticatedRequestForToken(ownerToken, input, init, ownerIdentity)
    fetchConversationShare(request, shareId, controller.signal)
      .then(value => { if (!controller.signal.aborted && ownerIdentity===shareIdentity()) { setShare(value); setError('') } })
      .catch(caught => { if (!controller.signal.aborted && ownerIdentity===shareIdentity()) setError((caught as {status?:number})?.status===401||(caught as {status?:number})?.status===403||(caught as {status?:number})?.status===404?safeShareError(caught,'error.shareUnavailable'):sharingFailure(caught,'error.read')) })
    return () => { controller.abort(); fileRequest.current?.abort(); fileRequest.current = null }
  }, [shareId, retry, currentIdentity])

  const useAttachment = async (fileId: string, name: string, action: 'open' | 'download', openedWindow?: Window | null) => {
    const ownerToken = getToken()
    const ownerIdentity=shareIdentity()
    if (!ownerToken || ownerIdentity !== snapshotIdentity) { if (openedWindow && !openedWindow.closed) openedWindow.close(); return }
    fileRequest.current?.abort()
    const controller = new AbortController(); fileRequest.current = controller
    setBusyFile(`${fileId}:${action}`); setFileError('')
    try {
      const response = await authenticatedRequestForToken(ownerToken, sharedAttachmentUrl(fileId, action), { signal: controller.signal }, ownerIdentity)
      if (!response.ok) throw Object.assign(sharingError(response.status===403||response.status===404?'error.attachmentPermission':'error.attachmentHttp',response.status===403||response.status===404?{}:{status:response.status}),{status:response.status})
      const blob = await response.blob()
      if (controller.signal.aborted || ownerIdentity!==shareIdentity() || (action === 'open' && (!openedWindow || openedWindow.closed))) {
        if (openedWindow && !openedWindow.closed) openedWindow.close()
        return
      }
      if (action === 'open') {
        const previewWindow = openedWindow!
        previewWindow.document.documentElement.style.cssText = 'width:100%;height:100%;margin:0'
        previewWindow.document.body.style.cssText = 'width:100%;height:100%;margin:0'
        const preview = await openSafeAttachmentPreview(previewWindow.document.body, {
          blob,
          filename: name,
          download: () => { void useAttachment(fileId, name, 'download') },
          isCancelled: () => controller.signal.aborted || ownerIdentity!==shareIdentity() || previewWindow.closed,
          localization:localizationHost.capability(()=>{if(ownerIdentity!==shareIdentity()||previewWindow.closed)throw new DOMException('Preview identity changed','AbortError')},controller.signal),
        })
        if (controller.signal.aborted || ownerIdentity!==shareIdentity() || previewWindow.closed) {
          preview.destroy()
          if (!previewWindow.closed) previewWindow.close()
          return
        }
        const dispose = () => preview.destroy()
        previewWindow.addEventListener('pagehide', dispose, { once: true })
        controller.signal.addEventListener('abort', () => {
          dispose()
          if (!previewWindow.closed) previewWindow.close()
        }, { once: true })
        preview.dialog?.addEventListener('close', () => {
          dispose()
          if (!previewWindow.closed) previewWindow.close()
        }, { once: true })
        await preview.ready
      } else {
        const objectUrl = URL.createObjectURL(blob)
        const link = document.createElement('a')
        link.href = objectUrl
        link.download = safeDownloadFilename(name, '分享附件')
        link.hidden = true
        document.body.appendChild(link)
        link.click()
        link.remove()
        window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000)
      }
    } catch (caught) {
      if (!controller.signal.aborted && ownerIdentity===shareIdentity()) setFileError(sharingFailure(caught,'error.attachmentAction'))
      if (openedWindow && !openedWindow.closed) openedWindow.close()
    } finally { if (!controller.signal.aborted && ownerIdentity===shareIdentity()) setBusyFile(null) }
  }

  const visibleShare = snapshotIdentity===currentIdentity ? share : null
  const visibleError = snapshotIdentity===currentIdentity ? error : ''
  const messages = Array.isArray(visibleShare?.messages) ? visibleShare.messages as SharedMessage[] : []
  const attachments = (Array.isArray(visibleShare?.attachments) ? visibleShare.attachments as SharedAttachment[] : []).filter(attachment => {
    const fileId = typeof attachment.file_id === 'string' ? attachment.file_id : typeof attachment.id === 'string' ? attachment.id : ''
    return Boolean(fileId && attachment.open_url === sharedAttachmentUrl(fileId, 'open') && attachment.download_url === sharedAttachmentUrl(fileId, 'download'))
  })
  return <section className="readonly-share-page" aria-label={t('page.title')}>
    <header><div><h2 dir="auto">{typeof visibleShare?.source_title === 'string' ? visibleShare.source_title : t('page.title')}</h2><p>{t('page.description')}</p></div><button type="button" className="btn" onClick={onBack}>{t('action.back')}</button></header>
    {Boolean(visibleError) ? <div role="alert" className="conversation-list-error"><span>{resolve(visibleError)}</span><button type="button" className="btn sm" onClick={() => setRetry(value => value + 1)}>{t('action.retry')}</button></div> : !visibleShare ? <p role="status">{t('page.loading')}</p> : <>
      {typeof visibleShare.note === 'string' && visibleShare.note && <p className="readonly-share-note" dir="auto">{visibleShare.note}</p>}
      {Boolean(fileError) && <p className="conversation-list-error" role="alert">{resolve(fileError)}</p>}
      {attachments.length > 0 && <section className="readonly-share-attachments" aria-label={t('attachments.authorized')}><h3>{t('attachments.title')}</h3><ul>{attachments.map((attachment) => {
        const fileId = typeof attachment.file_id === 'string' ? attachment.file_id : typeof attachment.id === 'string' ? attachment.id : ''
        const name = typeof attachment.name === 'string' ? attachment.name : '分享附件'
        const opening = busyFile === `${fileId}:open`, downloading = busyFile === `${fileId}:download`
        return <li key={fileId}><span><bdi>{typeof attachment.name==='string'?name:t('attachments.fallback')}</bdi></span><span className="readonly-share-file-actions">
          <button type="button" className="btn sm" disabled={Boolean(busyFile)} onClick={() => { const opened = window.open('about:blank', '_blank'); if (!opened) { setFileError(sharingError('error.popup')); return } opened.opener = null; void useAttachment(fileId, name, 'open', opened) }}>{t(opening?'action.opening':'action.open')}</button>
          <button type="button" className="btn sm" disabled={Boolean(busyFile)} onClick={() => void useAttachment(fileId, name, 'download')}>{t(downloading?'action.downloading':'action.download')}</button>
        </span></li>
      })}</ul></section>}
      <div className="readonly-share-messages">{messages.map((message, index) => <article key={message.id || index} className="readonly-share-message">
        <div className="readonly-share-role">{t(message.role==='assistant'?'role.assistant':message.role==='user'?'role.user':'role.message')}</div>
        <div className="readonly-share-content" dir="auto">{typeof message.content === 'string' ? message.content : ''}</div>
      </article>)}</div>
      {typeof visibleShare.created_at === 'string' && <time dateTime={visibleShare.created_at}>{t('time.shared',{time:timestamp(visibleShare.created_at)})}</time>}
    </>}
  </section>
}
