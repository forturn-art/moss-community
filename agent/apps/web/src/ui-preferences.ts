import { useCallback, useEffect, useState } from 'react'
import { voiceCleanupPreferenceKey } from './mobile-input-state'

export const UI_PREFERENCE_DEFAULTS = {
  theme: 'light',
  font_size: 'standard',
  chat_color: 'blue',
  notification_popup: '1',
  notification_sound: '0',
  enter_behavior: 'send',
  composer_prediction: '1',
  voice_cleanup: '1',
  conversation_execution_mode: '',
  conversation_model: '',
} as const

const UI_PREFERENCE_VALUES = {
  theme: ['light', 'dark'],
  font_size: ['standard', 'larger', 'large'],
  chat_color: ['blue', 'green', 'purple', 'neutral'],
  notification_popup: ['1', '0'],
  notification_sound: ['1', '0'],
  enter_behavior: ['send', 'newline'],
  composer_prediction: ['1', '0'],
  voice_cleanup: ['1', '0'],
  conversation_execution_mode: ['', 'general', 'workflow', 'expert', 'dsh_native'],
  conversation_model: [] as string[],
} as const

export type UiPreferenceName = keyof typeof UI_PREFERENCE_DEFAULTS
export type UiPreferenceValue<K extends UiPreferenceName> = typeof UI_PREFERENCE_VALUES[K][number]
export type UiPreferenceScope = { tenant_id?: unknown; id?: unknown; conversation_id?: string | null } | null | undefined
export type UiPreferenceStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>
export type UiPreferenceWriteResult = { ok: true } | { ok: false; error: string }

const CHANGE_EVENT = 'dsh:ui-preference-change'

function browserStorage(): UiPreferenceStorage | null {
  try { return typeof window === 'undefined' ? null : window.localStorage } catch { return null }
}

function browserEvents(): EventTarget | null {
  return typeof window === 'undefined' ? null : window
}

export function uiPreferenceKey(scope: UiPreferenceScope, name: UiPreferenceName): string | null {
  const tenantId = typeof scope?.tenant_id === 'string' ? scope.tenant_id.trim() : ''
  const accountId = typeof scope?.id === 'string' ? scope.id.trim() : ''
  if (!tenantId || !accountId) return null
  const identity = JSON.stringify([tenantId, accountId])
  if (name === 'voice_cleanup') return voiceCleanupPreferenceKey(identity)
  const suffix = name === 'conversation_model' && scope?.conversation_id ? `:${encodeURIComponent(scope.conversation_id)}` : ''
  return `dsh_ui_preferences:v1:${encodeURIComponent(identity)}:${name}${suffix}`
}

function validPreference(name: UiPreferenceName, value: string): boolean {
  return name === 'conversation_model'
    ? value.length <= 256 && !/[\x00-\x20\x7f]/.test(value)
    : (UI_PREFERENCE_VALUES[name] as readonly string[]).includes(value)
}

export function readUiPreference<K extends UiPreferenceName>(
  scope: UiPreferenceScope,
  name: K,
  storage?: UiPreferenceStorage | null,
): UiPreferenceValue<K> {
  const key = uiPreferenceKey(scope, name)
  if (!key) return UI_PREFERENCE_DEFAULTS[name] as UiPreferenceValue<K>
  const source = storage === undefined ? browserStorage() : storage
  if (!source) return UI_PREFERENCE_DEFAULTS[name] as UiPreferenceValue<K>
  try {
    const value = source.getItem(key)
    // An explicit per-conversation choice (including follow-system '') wins.
    // Only a missing choice inherits this account's personal default.
    if (value === null && name === 'conversation_model' && scope?.conversation_id) {
      return readUiPreference({...scope, conversation_id: null}, name, source)
    }
    return validPreference(name, value || '')
      ? (value || '') as UiPreferenceValue<K>
      : UI_PREFERENCE_DEFAULTS[name] as UiPreferenceValue<K>
  } catch {
    return UI_PREFERENCE_DEFAULTS[name] as UiPreferenceValue<K>
  }
}

function emitChange(target: EventTarget | null, key: string): void {
  if (!target) return
  const event = new Event(CHANGE_EVENT)
  Object.defineProperty(event, 'detail', { value: { key } })
  target.dispatchEvent(event)
}

export function writeUiPreference<K extends UiPreferenceName>(
  scope: UiPreferenceScope,
  name: K,
  value: UiPreferenceValue<K>,
  storage?: UiPreferenceStorage | null,
  eventTarget: EventTarget | null = browserEvents(),
): UiPreferenceWriteResult {
  const key = uiPreferenceKey(scope, name)
  if (!key) return { ok: false, error: '账号身份尚未就绪，设置未保存。' }
  if (!validPreference(name, value)) {
    return { ok: false, error: '设置值无效，未保存。' }
  }
  const target = storage === undefined ? browserStorage() : storage
  if (!target) return { ok: false, error: '浏览器存储不可用，设置未保存。' }

  let previous: string | null
  try {
    previous = target.getItem(key)
  } catch {
    return { ok: false, error: '浏览器未能读取设置，原值未更改。请重试。' }
  }

  const restorePrevious = () => {
    try {
      if (previous === null) target.removeItem(key)
      else target.setItem(key, previous)
    } catch { /* Keep the in-memory preference unchanged and report the failed save. */ }
  }

  try {
    target.setItem(key, value)
    if (target.getItem(key) !== value) {
      restorePrevious()
      return { ok: false, error: '浏览器未能确认设置保存，页面保留原值。请重试。' }
    }
  } catch {
    restorePrevious()
    return { ok: false, error: '浏览器未能保存设置，页面保留原值。请检查浏览器存储后重试。' }
  }

  emitChange(eventTarget, key)
  return { ok: true }
}

export function subscribeUiPreference<K extends UiPreferenceName>(
  scope: UiPreferenceScope,
  name: K,
  listener: (value: UiPreferenceValue<K>) => void,
  eventTarget: EventTarget | null = browserEvents(),
): () => void {
  const key = uiPreferenceKey(scope, name)
  if (!key || !eventTarget) return () => {}
  const parentKey = name === 'conversation_model' && scope?.conversation_id ? uiPreferenceKey({...scope, conversation_id: null}, name) : null
  const update = () => listener(readUiPreference(scope, name))
  const onStorage: EventListener = event => {
    const changedKey = (event as StorageEvent).key
    if (changedKey === key || changedKey === parentKey || changedKey === null) update()
  }
  const onLocalChange: EventListener = event => {
    const changedKey = (event as CustomEvent<{ key?: string }>).detail?.key
    if (changedKey === key || (parentKey && changedKey === parentKey)) update()
  }
  eventTarget.addEventListener('storage', onStorage)
  eventTarget.addEventListener(CHANGE_EVENT, onLocalChange)
  return () => {
    eventTarget.removeEventListener('storage', onStorage)
    eventTarget.removeEventListener(CHANGE_EVENT, onLocalChange)
  }
}

export function useScopedUiPreference<K extends UiPreferenceName>(
  scope: UiPreferenceScope,
  name: K,
): readonly [UiPreferenceValue<K>, (value: UiPreferenceValue<K>) => UiPreferenceWriteResult, string] {
  const key = uiPreferenceKey(scope, name)
  const [snapshot, setSnapshot] = useState<{ key: string | null; value: UiPreferenceValue<K> }>(() => ({
    key,
    value: readUiPreference(scope, name),
  }))
  const [writeError, setWriteError] = useState<{ key: string | null; message: string } | null>(null)
  const value = snapshot.key === key ? snapshot.value : readUiPreference(scope, name)
  const error = writeError?.key === key ? writeError.message : ''

  useEffect(() => {
    setSnapshot({ key, value: readUiPreference(scope, name) })
    setWriteError(null)
    return subscribeUiPreference(scope, name, next => setSnapshot({ key, value: next }))
  }, [key, name])

  const save = useCallback((next: UiPreferenceValue<K>) => {
    const result = writeUiPreference(scope, name, next)
    if (result.ok) {
      setSnapshot({ key, value: next })
      setWriteError(null)
    } else {
      setWriteError({ key, message: result.error })
    }
    return result
  }, [key, name])

  return [value, save, error] as const
}

export function applyUiTheme(root: Pick<HTMLElement, 'setAttribute'>, theme: UiPreferenceValue<'theme'>): void {
  root.setAttribute('data-theme', theme)
}

export function shouldSendOnEnter(behavior: UiPreferenceValue<'enter_behavior'>, shiftKey: boolean): boolean {
  return behavior === 'send' ? !shiftKey : shiftKey
}

export function applyReadingPreferences(root: Pick<HTMLElement, 'setAttribute'>, size: UiPreferenceValue<'font_size'>, color: UiPreferenceValue<'chat_color'>): void {
  root.setAttribute('data-font-size', size)
  root.setAttribute('data-chat-color', color)
}
