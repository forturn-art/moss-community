import {createContext, useCallback, useLayoutEffect, useMemo, useRef, useState} from 'react'

export type CompletionFileTarget = {messageId: string; runId: string; fileRef: string}
type NoticeFile = CompletionFileTarget & {body: string; label: string}
type SourceMessage = {role: string; id?: string; answer?: string; output?: Record<string, any>}
type FileMount = {destroy: () => void}
type FileRenderer = (element: HTMLElement, target: CompletionFileTarget, available: (ready: boolean) => void) => FileMount
export type RegisterCompletionFileRenderer = (render: FileRenderer) => {
  release: () => void
  hasNotice: (runId: string, fileRef: string) => boolean
}
export const CompletionFileRegistration = createContext<RegisterCompletionFileRenderer | null>(null)

// This suffix is emitted by the host only after checking the published file.
// Ordinary Markdown and model/tool output never authorize a completion-file slot.
const noticeId = /^plugin-completion-[0-9a-f]{32}$/
const fileSuffix = /\r?\n\r?\n\[(打开或下载结果文件)\]\(\?file=([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\)\s*$/

function readNoticeFile(message: SourceMessage, provider?: string): NoticeFile | null {
  const marker = message.output?.plugin_completion
  if (!provider || message.role !== 'assistant' || !message.id || !noticeId.test(message.id)
      || marker?.plugin_id !== provider || marker.outcome !== 'success'
      || typeof marker.run_id !== 'string' || !/^[A-Za-z0-9_.:-]{1,128}$/.test(marker.run_id)) return null
  const answer = message.answer
  const tail = typeof answer === 'string' && fileSuffix.exec(answer)
  if (!tail || typeof answer !== 'string') return null
  return {messageId:message.id, runId:marker.run_id, fileRef:tail[2], label:tail[1], body:answer.slice(0,tail.index)}
}

export function useCompletionFiles(scope: string, provider: string | undefined, messages: readonly SourceMessage[]) {
  const byMessage = useMemo(() => {
    const files = new Map<string, NoticeFile>()
    if (provider) for (const message of messages) {
      const file = readNoticeFile(message,provider)
      if (file) files.set(file.messageId,file)
    }
    return files
  }, [messages,provider])
  const latest = useRef({scope,byMessage})
  latest.current = {scope,byMessage}
  type Registration = {scope: string; render: FileRenderer}
  const [active,setActive] = useState<Registration | null>(null)
  const register = useCallback<RegisterCompletionFileRenderer>(render => {
    const entry = {scope,render}
    let released = false
    setActive(entry)
    return {
      hasNotice(runId,fileRef) {
        if (released || latest.current.scope !== scope) return false
        for (const file of latest.current.byMessage.values()) {
          if (file.runId === runId && file.fileRef === fileRef) return true
        }
        return false
      },
      release() {
        released = true
        setActive(previous => previous === entry ? null : previous)
      },
    }
  }, [scope])
  return {byMessage, register, renderer:active?.scope === scope ? active.render : null}
}

export function CompletionFileAttachment({file, render}: {file: NoticeFile; render: FileRenderer}) {
  const root = useRef<HTMLDivElement>(null)
  const [ready,setReady] = useState(false)
  const {messageId,runId,fileRef} = file
  useLayoutEffect(() => {
    const element = root.current
    if (!element) return
    let current = true
    let mount: FileMount | undefined
    setReady(false)
    try {
      mount = render(element,{messageId,runId,fileRef},available => {
        if (current) setReady(available === true)
      })
    } catch {
      element.replaceChildren()
    }
    return () => {
      current = false
      try { mount?.destroy() } finally { element.replaceChildren() }
    }
  }, [render,messageId,runId,fileRef])
  return <div>
    <div ref={root} hidden={!ready} />
    {!ready && <a href={'?file='+fileRef}>{file.label}</a>}
  </div>
}
