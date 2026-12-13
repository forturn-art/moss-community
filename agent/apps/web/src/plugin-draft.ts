import {useCallback, useEffect, useRef} from 'react'
import type {ConfirmOpts} from './dialog'

export type DraftDiscard = () => void
type DraftChange = (dirty: boolean, discard?: DraftDiscard, options?: ConfirmOpts) => void

/** Report only; each editor remains responsible for its draft and save semantics. */
export function useDraftReport(dirty: boolean, onChange?: DraftChange, discard?: DraftDiscard, options?: ConfirmOpts) {
  const callback = useRef(onChange); callback.current = onChange
  const discardCallback = useRef(discard); discardCallback.current = discard
  useEffect(() => { callback.current?.(dirty, discardCallback.current, options); return () => callback.current?.(false) }, [dirty, options])
  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => { if (dirty) { event.preventDefault(); event.returnValue = '' } }
    window.addEventListener('beforeunload', beforeUnload)
    return () => window.removeEventListener('beforeunload', beforeUnload)
  }, [dirty])
}

/** Parent navigation waits for one shared confirmation, including compound navigation actions. */
export function usePluginLeaveGuard(confirm: (options: ConfirmOpts) => Promise<boolean>) {
  const dirty = useRef(false), ask = useRef(confirm), pending = useRef<Promise<boolean>|null>(null)
  const discardDraft = useRef<DraftDiscard | undefined>(undefined)
  const confirmation = useRef<ConfirmOpts | undefined>(undefined)
  ask.current = confirm
  const setDirty = useCallback<DraftChange>((value, discard, options) => {
    dirty.current = value
    discardDraft.current = value ? discard : undefined
    confirmation.current = value ? options : undefined
  }, [])
  const leave = useCallback(async (next: () => void) => {
    if (!dirty.current) { next(); return }
    if (!pending.current) pending.current = ask.current(confirmation.current ?? {title:'放弃修改',message:'当前插件有未保存的修改，确定离开？',danger:true,okText:'放弃并离开'}).finally(() => { pending.current = null })
    if (await pending.current) {
      dirty.current = false
      const discard = discardDraft.current
      discardDraft.current = undefined
      discard?.()
      next()
    }
  }, [])
  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => { if (dirty.current) { event.preventDefault(); event.returnValue = '' } }
    window.addEventListener('beforeunload', beforeUnload)
    return () => window.removeEventListener('beforeunload', beforeUnload)
  }, [])
  return {setDirty, leave}
}

export type DraftLeaveGuard = ReturnType<typeof usePluginLeaveGuard>
