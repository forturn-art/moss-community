import {useEffect, useRef, useState, type PointerEvent} from 'react'
import {createPortal} from 'react-dom'

type CaptureOptions = {
  mediaDevices?: Pick<MediaDevices, 'getDisplayMedia'> | null
  document?: Pick<Document, 'createElement'>
  timeoutMs?: number
  maxPixels?: number
}
type Point = {x: number; y: number}
type Selection = {start: Point; end: Point}
const clamp = (value: number) => Math.max(0, Math.min(1, value))

function selectionBounds({start, end}: Selection) {
  return {left: clamp(Math.min(start.x, end.x)), top: clamp(Math.min(start.y, end.y)),
    right: clamp(Math.max(start.x, end.x)), bottom: clamp(Math.max(start.y, end.y))}
}

/** Encode only pixels inside the rectangle from the already decoded local preview. */
export async function cropScreenshot(image: HTMLImageElement, selection: Selection, name: string,
  doc?: Pick<Document, 'createElement'>): Promise<File> {
  const {left, top, right, bottom} = selectionBounds(selection)
  const x = Math.ceil(left * image.naturalWidth), y = Math.ceil(top * image.naturalHeight)
  const width = Math.floor(right * image.naturalWidth) - x
  const height = Math.floor(bottom * image.naturalHeight) - y
  if (!(width >= 1 && height >= 1)) throw new Error('框选区域太小，请重新框选。')
  const canvas = (doc ?? image.ownerDocument).createElement('canvas')
  canvas.width = width; canvas.height = height
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('无法裁剪截图，请改用系统截图后粘贴。')
  ctx.drawImage(image, x, y, width, height, 0, 0, width, height)
  const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob(value => {
    if (value) resolve(value)
    else reject(new Error('截图裁剪失败，请重试。'))
  }, 'image/png'))
  return new File([blob], name, {type: 'image/png'})
}

const pasteTip = '可用系统截图复制到剪贴板，再粘贴到输入框。'

/** One explicitly authorized frame. No upload, persistence or recording. */
export async function captureScreenshot(options: CaptureOptions = {}): Promise<File> {
  const devices = options.mediaDevices === undefined
    ? (typeof navigator !== 'undefined' ? navigator.mediaDevices : null) : options.mediaDevices
  if (!devices?.getDisplayMedia) throw new Error('当前浏览器不支持截图。' + pasteTip)
  let stream: MediaStream | undefined
  let video: HTMLVideoElement | undefined
  const timed = <T,>(operation: Promise<T>) => new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('截图等待超时，请重新选择窗口。')), options.timeoutMs ?? 12000)
    operation.then(value => {clearTimeout(timer); resolve(value)}, error => {clearTimeout(timer); reject(error)})
  })
  try {
    // Invoke before any await so the browser sees the user's activation.
    stream = await devices.getDisplayMedia({video: {frameRate: 1}, audio: false})
    const doc = options.document ?? document
    video = doc.createElement('video') as HTMLVideoElement
    video.muted = true; video.playsInline = true; video.srcObject = stream
    await timed(video.play())
    if (video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
      await new Promise<void>((resolve, reject) => {
        const ready = () => { cleanup(); resolve() }
        const failed = () => { cleanup(); reject(new Error('没有取得截图画面，请重新选择窗口。')) }
        const cleanup = () => {
          clearTimeout(timer)
          video?.removeEventListener('loadeddata', ready)
          video?.removeEventListener('error', failed)
        }
        const timer = setTimeout(failed, options.timeoutMs ?? 12000)
        video!.addEventListener('loadeddata', ready, {once: true})
        video!.addEventListener('error', failed, {once: true})
      })
    }
    const width = video.videoWidth, height = video.videoHeight
    if (!width || !height) throw new Error('没有取得截图画面。')
    const scale = Math.min(1, Math.sqrt((options.maxPixels ?? 16000000) / (width * height)))
    const canvas = doc.createElement('canvas') as HTMLCanvasElement
    canvas.width = Math.max(1, Math.floor(width * scale)); canvas.height = Math.max(1, Math.floor(height * scale))
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error('当前浏览器无法生成截图。' + pasteTip)
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height)
    const blob = await timed(new Promise<Blob>((resolve, reject) => canvas.toBlob(value => {
      if (value) resolve(value)
      else reject(new Error('截图生成失败，请重试。'))
    }, 'image/png')))
    return new File([blob], `截图-${Date.now()}.png`, {type: 'image/png'})
  } catch (error) {
    if (error instanceof DOMException && ['NotAllowedError', 'AbortError'].includes(error.name)) {
      throw new Error('截图已取消或未获授权。' + pasteTip)
    }
    throw error
  } finally {
    stream?.getTracks().forEach(track => track.stop())
    if (video) { video.pause(); video.srcObject = null }
  }
}

function ScreenshotPreview({url, adding, disabled, close, attach}: {
  url: string; adding: boolean; disabled: boolean; close: () => void
  attach: (crop: {image: HTMLImageElement; selection: Selection} | null) => Promise<void>
}) {
  const image = useRef<HTMLImageElement>(null)
  const dialog = useRef<HTMLElement>(null)
  const activeDrag = useRef<{id: number; start: Point} | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [draft, setDraft] = useState<Selection | null>(null)
  const [selection, setSelection] = useState<Selection | null>(null)
  const [tooSmall, setTooSmall] = useState(false)
  useEffect(() => { dialog.current?.focus({preventScroll: true}) }, [])
  const point = (event: PointerEvent<HTMLDivElement>) => {
    const rect = image.current?.getBoundingClientRect()
    if (!rect?.width || !rect.height) return null
    return {at: {x: clamp((event.clientX - rect.left) / rect.width), y: clamp((event.clientY - rect.top) / rect.height)}, rect}
  }
  const finish = (event: PointerEvent<HTMLDivElement>) => {
    const drag = activeDrag.current
    if (drag?.id !== event.pointerId) return
    activeDrag.current = null
    setDraft(null)
    const target = point(event)
    if (!target) return
    const next = {start: drag.start, end: target.at}
    const {left, top, right, bottom} = selectionBounds(next)
    const valid = (right - left) * target.rect.width >= 4 && (bottom - top) * target.rect.height >= 4
    setSelection(valid ? next : null)
    setTooSmall(!valid)
  }
  const shown = draft || selection
  const bounds = shown && selectionBounds(shown)
  return <div className="modal" onClick={close}>
    <section ref={dialog} tabIndex={-1} className="modal-box" role="dialog" aria-modal="true" aria-label="截图预览"
      style={{width: 'min(960px, calc(100vw - 32px))', maxHeight: 'calc(100dvh - 32px)', overflow: 'auto'}}
      onClick={event => event.stopPropagation()}>
      <div className="dlg-head"><h3>截图预览</h3><button type="button" className="btn sm" disabled={adding} onClick={close}>关闭</button></div>
      <p className="muted">在图上拖动框选，可重新框选。确认只会添加所选区域。</p>
      <div style={{display: 'grid', placeItems: 'center', background: 'var(--bg)', borderRadius: 8}}>
        <div aria-label="截图框选区域" data-screenshot-crop-area style={{position: 'relative', maxWidth: '100%', width: 'fit-content', overflow: 'hidden',
          cursor: adding ? 'wait' : 'crosshair', touchAction: 'none', userSelect: 'none'}}
          onPointerDown={event => {
            if (!loaded || adding || disabled || event.button !== 0 || activeDrag.current) return
            const target = point(event)
            if (!target) return
            event.currentTarget.setPointerCapture(event.pointerId)
            activeDrag.current = {id: event.pointerId, start: target.at}
            setTooSmall(false)
            setDraft({start: target.at, end: target.at})
          }}
          onPointerMove={event => {
            const drag = activeDrag.current
            if (drag?.id !== event.pointerId) return
            const target = point(event)
            if (target) setDraft({start: drag.start, end: target.at})
          }}
          onPointerUp={finish}
          onLostPointerCapture={event => {
            if (activeDrag.current?.id !== event.pointerId) return
            activeDrag.current = null
            setDraft(null)
          }}>
          <img ref={image} src={url} alt="尚未上传的截图" draggable={false} onLoad={() => setLoaded(true)}
            style={{display: 'block', maxWidth: '100%', maxHeight: '54dvh', width: 'auto', height: 'auto', pointerEvents: 'none'}}/>
          {bounds && <span aria-hidden="true" style={{position: 'absolute', pointerEvents: 'none',
            left: `${bounds.left * 100}%`, top: `${bounds.top * 100}%`,
            width: `${(bounds.right - bounds.left) * 100}%`, height: `${(bounds.bottom - bounds.top) * 100}%`,
            border: '2px solid #4d9bff', boxShadow: '0 0 0 200vmax rgb(12 21 35 / .47)'}}/>}
        </div>
      </div>
      <p className="muted" role="status">{tooSmall ? '框选区域太小，请重新框选。' : selection ? '已选区域，可加入附件或重新框选。' : '仅在加入附件后上传，不会自动发送消息。'}</p>
      <div style={{display: 'flex', justifyContent: 'flex-end', gap: 8}}>
        <button type="button" className="btn" disabled={adding} onClick={close}>取消</button>
        <button type="button" className={selection ? 'btn primary' : 'btn'} disabled={!loaded || !!draft || adding || disabled} onClick={() => {
          if (selection) { if (image.current) void attach({image: image.current, selection}) }
          else void attach(null)
        }}>{adding ? '添加中…' : selection ? '加入附件' : '整张加入'}</button>
      </div>
    </section>
  </div>
}

export function useComposerScreenshot({contextKey, onAttach, onError, disabled}: {
  contextKey: string
  onAttach: (file: File) => Promise<boolean>
  onError: (message: string) => void
  disabled: boolean
}) {
  const live = useRef({contextKey, onAttach, onError, disabled})
  live.current = {contextKey, onAttach, onError, disabled}
  const generation = useRef(0), mounted = useRef(true), running = useRef(false)
  const [preview, setPreview] = useState<{file: File; url: string; context: string} | null>(null)
  const [busy, setBusy] = useState(false)
  const [adding, setAdding] = useState(false)
  const attaching = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false; generation.current++ }
  }, [])
  useEffect(() => {
    generation.current++; running.current = false
    attaching.current = false
    setPreview(null); setBusy(false); setAdding(false)
  }, [contextKey])
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview.url) }, [preview])
  const close = () => { if (!attaching.current) setPreview(null) }
  const start = async () => {
    if (live.current.disabled || running.current) return
    const source = live.current.contextKey, epoch = ++generation.current
    running.current = true; setBusy(true)
    const current = () => mounted.current && source === live.current.contextKey && epoch === generation.current
    try {
      const file = await captureScreenshot()
      if (current()) setPreview({file, url: URL.createObjectURL(file), context: source})
    } catch (error) {
      if (current()) live.current.onError(error instanceof Error ? error.message : '截图失败，请重试。')
    } finally {
      if (current()) { running.current = false; setBusy(false) }
    }
  }
  const attach = async (crop: {image: HTMLImageElement; selection: Selection} | null) => {
    if (!preview || attaching.current || live.current.disabled || preview.context !== live.current.contextKey) return
    const epoch = generation.current, source = preview.context
    const current = () => mounted.current && epoch === generation.current && source === live.current.contextKey
    attaching.current = true
    setAdding(true)
    try {
      const file = crop ? await cropScreenshot(crop.image, crop.selection, preview.file.name) : preview.file
      if (!current() || live.current.disabled) return
      if (await live.current.onAttach(file) && current()) setPreview(null)
    } catch (error) {
      if (current()) live.current.onError(error instanceof Error ? error.message : '添加截图失败，请重试。')
    } finally {
      if (current()) { attaching.current = false; setAdding(false) }
    }
  }
  useEffect(() => {
    if (!preview || adding) return
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape' && !attaching.current) { event.preventDefault(); setPreview(null) } }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [preview, adding])
  return {start, busy, preview: preview && preview.context === contextKey ? createPortal(
    <ScreenshotPreview key={preview.url} url={preview.url} adding={adding} disabled={disabled} close={close} attach={attach}/>,
    document.body) : null}
}
