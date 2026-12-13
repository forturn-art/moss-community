import { useEffect, useRef, useState } from 'react'
import { getAccount, getToken } from './auth'
import { DocumentPreview } from './document-workspace'
import { READONLY_FILE_UUID_PATTERN as UUID_PATTERN, openSafeAttachmentPreview, safeDownloadFilename } from './readonly-attachment-preview'
export { filePreviewAssetUrl, safeDownloadFilename, readFileTarget, fileTargetUrl } from './readonly-attachment-preview'
export type { ReadFileTarget } from './readonly-attachment-preview'

type IdentitySnapshot = { ownerToken: string; principal: string }
type FileRecord = { id: string; name: string }
type FileAction = 'open' | 'download'

class HttpStatusError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
    this.name = 'HttpStatusError'
  }
}

function readIdentity(): IdentitySnapshot {
  const account = getAccount()
  const accountId = account?.id || ''
  return {
    ownerToken: getToken(),
    principal: JSON.stringify([account?.tenant_id || '', accountId]),
  }
}

function sameIdentity(first: IdentitySnapshot, second: IdentitySnapshot): boolean {
  return Boolean(first.ownerToken) && first.ownerToken === second.ownerToken && first.principal === second.principal
}

function messageForStatus(status: number): string {
  if (status === 401) return '登录状态已失效，请重新登录后再进入文件。'
  if (status === 403 || status === 404) return '文件不存在或您当前无权访问。'
  if (status === 410) return '文件已不可用，无法预览或下载。'
  return '文件请求失败（HTTP ' + status + '），请重试。'
}

function fileUrl(fileId: string, action: string): string {
  return '/api/v1/files/' + encodeURIComponent(fileId) + '/' + action
}

export function ReadonlyFilePage({ fileId, onBack, onSessionExpired }: { fileId: string; onBack: () => void; onSessionExpired?: () => void }) {
  const [owner] = useState(readIdentity)
  const [authRevision, setAuthRevision] = useState(0)
  const [record, setRecord] = useState<FileRecord | null>(null)
  const [statusError, setStatusError] = useState('')
  const [actionError, setActionError] = useState('')
  const [pdfText, setPdfText] = useState<{ text: string; truncated: boolean } | null>(null)
  const [pdfPreviewError, setPdfPreviewError] = useState('')
  const [pdfPreviewLoading, setPdfPreviewLoading] = useState(false)
  const [busy, setBusy] = useState<FileAction | null>(null)
  const [attempt, setAttempt] = useState(0)
  const actionRequest = useRef<AbortController | null>(null)
  const onSessionExpiredRef = useRef(onSessionExpired)
  onSessionExpiredRef.current = onSessionExpired
  const objectUrls = useRef(new Map<string, number>())
  const currentIdentity = readIdentity()
  const identityIsCurrent = sameIdentity(owner, currentIdentity)
  const currentIdentityKey = JSON.stringify([currentIdentity.ownerToken, currentIdentity.principal])

  useEffect(() => {
    const changed = (event: StorageEvent) => {
      if (!event.key || event.key === 'dsh_token' || event.key === 'dsh_account') {
        setAuthRevision(value => value + 1)
      }
    }
    window.addEventListener('storage', changed)
    return () => window.removeEventListener('storage', changed)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    setRecord(null)
    setStatusError('')
    setActionError('')
    setPdfText(null)
    setPdfPreviewError('')
    setPdfPreviewLoading(false)
    setBusy(null)
    actionRequest.current?.abort()

    if (!UUID_PATTERN.test(fileId)) {
      setStatusError('文件链接无效，请返回后重新进入。')
      return () => { active = false; controller.abort() }
    }
    if (!owner.ownerToken) {
      setStatusError('请先登录后访问该文件。')
      return () => { active = false; controller.abort() }
    }
    if (!sameIdentity(owner, readIdentity())) {
      setStatusError('登录身份已变化，请返回后重新进入文件。')
      return () => { active = false; controller.abort() }
    }

    const headers = new Headers({ Authorization: 'Bearer ' + owner.ownerToken })
    void fetch(fileUrl(fileId, 'status'), { headers, signal: controller.signal, cache: 'no-store' })
      .then(async response => {
        if (!response.ok) throw new HttpStatusError(response.status, messageForStatus(response.status))
        const body = await response.json() as { id?: unknown; name?: unknown }
        if (!active || controller.signal.aborted || !sameIdentity(owner, readIdentity())) return
        if (body.id !== fileId || typeof body.name !== 'string' || !body.name.trim()) {
          throw new Error('文件状态信息不完整，请重试。')
        }
        const loadedRecord = { id: fileId, name: body.name }
        setRecord(loadedRecord)
        if (/\.pdf$/i.test(loadedRecord.name)) {
          setPdfPreviewLoading(true)
          void fetch(fileUrl(fileId, 'preview'), { headers, signal: controller.signal, cache: 'no-store' })
            .then(async response => {
              if (!response.ok) throw new HttpStatusError(response.status, messageForStatus(response.status))
              const preview = await response.json() as { file_id?: unknown; text?: unknown; truncated?: unknown }
              if (!active || controller.signal.aborted || !sameIdentity(owner, readIdentity())) return
              if (preview.file_id !== fileId || typeof preview.text !== 'string') {
                throw new Error('PDF文本预览信息不完整，请重试。')
              }
              setPdfText({ text: preview.text, truncated: preview.truncated === true })
            })
            .catch(caught => {
              if (!active || controller.signal.aborted || !sameIdentity(owner, readIdentity())) return
              if (caught instanceof HttpStatusError && caught.status === 401) {
                setRecord(null)
                setStatusError(caught.message)
                actionRequest.current?.abort()
                controller.abort()
                onSessionExpiredRef.current?.()
              } else if (caught instanceof HttpStatusError && (caught.status === 403 || caught.status === 404)) {
                setRecord(null)
                setStatusError(messageForStatus(caught.status))
              } else {
                setPdfPreviewError(caught instanceof Error ? caught.message : 'PDF文本预览失败，请重试。')
              }
            })
            .finally(() => {
              if (active && !controller.signal.aborted && sameIdentity(owner, readIdentity())) setPdfPreviewLoading(false)
            })
        }
      })
      .catch(caught => {
        if (!active || controller.signal.aborted || !sameIdentity(owner, readIdentity())) return
        const message = caught instanceof Error ? caught.message : '文件状态读取失败，请重试。'
        setStatusError(message)
        if (caught instanceof HttpStatusError && caught.status === 401) {
          setRecord(null)
          actionRequest.current?.abort()
          controller.abort()
          onSessionExpiredRef.current?.()
        }
      })

    return () => {
      active = false
      controller.abort()
      actionRequest.current?.abort()
    }
  }, [fileId, attempt, currentIdentityKey, authRevision, owner])

  useEffect(() => () => {
    actionRequest.current?.abort()
    for (const [url, timer] of objectUrls.current) {
      window.clearTimeout(timer)
      URL.revokeObjectURL(url)
    }
    objectUrls.current.clear()
  }, [])

  const isOwnerCurrent = () => sameIdentity(owner, readIdentity())

  const performAction = async (action: FileAction) => {
    if (!record || busy) return
    if (!isOwnerCurrent()) {
      setStatusError('登录身份已变化，请返回后重新进入文件。')
      return
    }

    let opened: Window | null = null
    if (action === 'open') {
      opened = window.open('about:blank', '_blank')
      if (!opened) {
        setActionError('浏览器未能打开预览窗口，请允许弹窗后重试。')
        return
      }
      opened.opener = null
    }

    actionRequest.current?.abort()
    const controller = new AbortController()
    actionRequest.current = controller
    setBusy(action)
    setActionError('')
    try {
      const response = await fetch(fileUrl(fileId, action), {
        headers: new Headers({ Authorization: 'Bearer ' + owner.ownerToken }),
        signal: controller.signal,
        cache: 'no-store',
      })
      if (!response.ok) throw new HttpStatusError(response.status, messageForStatus(response.status))
      const blob = await response.blob()
      if (controller.signal.aborted || !isOwnerCurrent()) {
        if (opened && !opened.closed) opened.close()
        return
      }
      if (action === 'open') {
        if (!opened || opened.closed) return
        opened.document.documentElement.style.cssText = 'width:100%;height:100%;margin:0'
        opened.document.body.style.cssText = 'width:100%;height:100%;margin:0'
        const preview = await openSafeAttachmentPreview(opened.document.body, {
          blob,
          filename: record.name,
          download: () => { void performAction('download') },
          isCancelled: () => controller.signal.aborted || !isOwnerCurrent() || opened.closed,
          localization:localizationHost.capability(()=>{if(!isOwnerCurrent()||opened.closed)throw new DOMException('Preview identity changed','AbortError')},controller.signal),
        })
        if (controller.signal.aborted || !isOwnerCurrent() || opened.closed) {
          preview.destroy()
          if (!opened.closed) opened.close()
          return
        }
        const dispose = () => preview.destroy()
        opened.addEventListener('pagehide', dispose, { once: true })
        controller.signal.addEventListener('abort', () => {
          dispose()
          if (!opened.closed) opened.close()
        }, { once: true })
        preview.dialog?.addEventListener('close', () => {
          dispose()
          if (!opened.closed) opened.close()
        }, { once: true })
        await preview.ready
        return
      }

      const objectUrl = URL.createObjectURL(blob)
      const timer = window.setTimeout(() => {
        URL.revokeObjectURL(objectUrl)
        objectUrls.current.delete(objectUrl)
      }, 60_000)
      objectUrls.current.set(objectUrl, timer)
      if (action === 'download') {
        const link = document.createElement('a')
        link.href = objectUrl
        link.download = safeDownloadFilename(record.name)
        link.hidden = true
        document.body.appendChild(link)
        link.click()
        link.remove()
      }
    } catch (caught) {
      if (!controller.signal.aborted && isOwnerCurrent()) {
        if (caught instanceof HttpStatusError && caught.status === 401) {
          setRecord(null)
          setStatusError(caught.message)
          setActionError('')
          setBusy(null)
          controller.abort()
          onSessionExpiredRef.current?.()
        } else {
          setActionError(caught instanceof Error ? caught.message : '文件操作失败，请重试。')
        }
      }
      if (opened && !opened.closed) opened.close()
    } finally {
      if (!controller.signal.aborted && isOwnerCurrent()) setBusy(null)
    }
  }

  const visibleRecord = identityIsCurrent && record?.id === fileId ? record : null
  const visibleStatusError = identityIsCurrent ? statusError : '登录身份已变化，请返回后重新进入文件。'

  return <section className="readonly-share-page" aria-label="只读文件">
    <header>
      <div>
        <h2>{visibleRecord?.name || '文件预览'}</h2>
        <p>只读预览；打开或下载需要由您主动点击。</p>
      </div>
      <button type="button" className="btn" onClick={onBack}>返回</button>
    </header>
    {!identityIsCurrent ? <div role="alert" className="conversation-list-error">{visibleStatusError}</div>
      : visibleStatusError ? <div role="alert" className="conversation-list-error">
        <span>{visibleStatusError}</span>
        <button type="button" className="btn sm" onClick={() => setAttempt(value => value + 1)}>重试</button>
      </div>
      : !visibleRecord ? <p role="status">正在验证文件权限并读取文件信息…</p>
        : <>
          {actionError && <div role="alert" className="conversation-list-error">
            <span>{actionError}</span>
            <button type="button" className="btn sm" onClick={() => setAttempt(value => value + 1)}>重试</button>
          </div>}
          <section className="readonly-share-attachments" aria-label="文件操作">
            <ul><li>
              <span>{visibleRecord.name}</span>
              <span className="readonly-share-file-actions">
                <button type="button" className="btn sm" disabled={Boolean(busy)} onClick={() => void performAction('open')}>
                  {busy === 'open' ? '正在打开…' : '打开'}
                </button>
                <button type="button" className="btn sm" disabled={Boolean(busy)} onClick={() => void performAction('download')}>
                  {busy === 'download' ? '正在下载…' : '下载'}
                </button>
              </span>
            </li></ul>
          </section>
          <div className="document-body">
            {/\.pdf$/i.test(visibleRecord.name) ? <>
              {pdfPreviewLoading && <p role="status">正在读取PDF文本预览…</p>}
              {pdfPreviewError && <div role="alert" className="conversation-list-error">
                <span>{pdfPreviewError}</span>
                <button type="button" className="btn sm" onClick={() => setAttempt(value => value + 1)}>重试</button>
              </div>}
              {pdfText && <div className="document-text-view">
                <div className="document-preview-kind">PDF文本预览{pdfText.truncated ? ' · 已截取前 200000 字符' : ''}</div>
                {pdfText.text
                  ? <article className="paper-preview"><pre>{pdfText.text}</pre></article>
                  : <p role="status">未提取到PDF文字；可点击“打开”进行安全预览，或下载原件。</p>}
              </div>}
            </> : <DocumentPreview fileId={fileId} fileName={visibleRecord.name} />}
          </div>
        </>}
  </section>
}
import {localizationHost} from './localization/browser'
