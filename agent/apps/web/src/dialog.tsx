// 全局统一弹窗（替换 window.prompt / window.confirm）：浏览器居中、走设计系统
import { createContext, useContext, useEffect, useId, useState, type ReactNode } from 'react'
import {useUiMessages,useUiText} from '../../../packages/dsh-ui/localization.tsx'
import type {LocalizedText} from '../../../packages/dsh-ui/messages.mjs'

interface PromptOpts { title: LocalizedText; message?: LocalizedText; value?: string }
export interface ConfirmOpts { title: LocalizedText; message: LocalizedText; danger?: boolean; okText?: LocalizedText; cancelText?: LocalizedText; object?: LocalizedText; variant?: 'file-delete' }

interface DialogCtx {
  prompt: (o: PromptOpts) => Promise<string | null>
  confirm: (o: ConfirmOpts) => Promise<boolean>
}

const Ctx = createContext<DialogCtx | null>(null)

export function useDialog(): DialogCtx {
  const c = useContext(Ctx)
  if (!c) throw new Error('useDialog 必须在 <DialogProvider> 内使用')
  return c
}

interface Req {
  kind: 'prompt' | 'confirm'
  title: LocalizedText
  message: LocalizedText
  value: string
  danger?: boolean
  okText?: LocalizedText
  cancelText?: LocalizedText
  object?: LocalizedText
  variant?: 'file-delete'
  resolve: (v: any) => void
}

export function DialogProvider({ children }: { children: ReactNode }) {
  const t=useUiMessages()
  const text=useUiText()
  const dialogTitleId = useId()
  const [req, setReq] = useState<Req | null>(null)

  const prompt = (o: PromptOpts) =>
    new Promise<string | null>((resolve) => setReq({ kind: 'prompt', title: o.title, message: o.message || '', value: o.value || '', resolve }))
  const confirm = (o: ConfirmOpts) =>
    new Promise<boolean>((resolve) => setReq({ kind: 'confirm', ...o, value: '', resolve }))

  const close = (v: string | null | boolean) => { req?.resolve(v); setReq(null) }

  // Escape 关闭（取消优先，§14）
  useEffect(() => {
    if (!req) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close(req.kind === 'confirm' ? false : null) }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [req])

  return (
    <Ctx.Provider value={{ prompt, confirm }}>
      {children}
      {req && (
        <div className="modal" onClick={() => close(req.kind === 'confirm' ? false : null)}>
          <div role="dialog" aria-labelledby={dialogTitleId} className={`modal-box${req.variant === 'file-delete' ? ' file-delete-dialog' : ''}`} style={{ width: req.kind === 'prompt' ? 400 : 420 }} onClick={(e) => e.stopPropagation()}>
            <div className="dlg-head">
              <h3 id={dialogTitleId}>{text(req.title)}</h3>
              <button className="dlg-x" aria-label={t('action.close')} onClick={() => close(req.kind === 'confirm' ? false : null)}>✕</button>
            </div>
            {req.kind === 'prompt' ? (
              <PromptBody req={req} onOk={(v) => close(v)} onCancel={() => close(null)} />
            ) : (
              <>
                {req.object && <div className="dlg-object"><bdi>{text(req.object)}</bdi></div>}
                <p className="dlg-msg" style={{ whiteSpace: 'pre-line', overflowWrap: 'anywhere' }}>{text(req.message)}</p>
                <div className="btns">
                  <button className="btn" autoFocus onClick={() => close(false)}>{req.cancelText?text(req.cancelText):t('action.cancel')}</button>
                  <button className={`btn ${req.danger ? 'danger' : 'primary'}`} onClick={() => close(true)}>{req.okText?text(req.okText):t(req.danger?'action.delete':'action.confirm')}</button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </Ctx.Provider>
  )
}

function PromptBody({ req, onOk, onCancel }: { req: Req; onOk: (v: string) => void; onCancel: () => void }) {
  const t=useUiMessages()
  const text=useUiText()
  const [v, setV] = useState(req.value)
  return (
    <>
      {req.message && <label className="dlg-label">{text(req.message)}</label>}
      <input
        className="cfg-input"
        dir="auto"
        style={{ width: '100%', marginBottom: 14 }}
        value={v}
        autoFocus
        onChange={(e) => setV(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') onOk(v)
          if (e.key === 'Escape') onCancel()
        }}
      />
      <div className="btns">
        <button className="btn" onClick={onCancel}>{t('action.cancel')}</button>
        <button className="btn primary" onClick={() => onOk(v)}>{t('action.confirm')}</button>
      </div>
    </>
  )
}
