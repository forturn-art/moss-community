import {useCallback, useMemo, useState, type SetStateAction} from 'react'
import type {AuthAccount} from './auth'

// Tab-local drafts; memory fallback still survives page navigation if storage is blocked.
const drafts = new Map<string, string>()
let pendingDraftSerial = 0
export type ConversationDraftFile = { id: string; name: string; folder?: string }
type DraftStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem' | 'key' | 'length'>
type DraftEpochStorage = Pick<Storage, 'getItem' | 'setItem'>
export type ConversationDraftCleanupResult = 'cleared' | 'isolated' | 'unprotected'
const DRAFT_EPOCH_PREFIX = 'dsh_input_draft_epoch:'
const fileDrafts = new Map<string, ConversationDraftFile[]>()
const draftEpochs = new Map<string, number>()
const clearedDraftEpochs = new Map<string, number>()

export function conversationDraftOwnerKey(account: AuthAccount | null): string {
  return JSON.stringify([account?.tenant_id || '', account?.id || ''])
}

export function conversationDraftEpoch(account: AuthAccount | null): number {
  return currentDraftEpoch(account)
}

function draftEpochKey(account: AuthAccount | null): string {
  return DRAFT_EPOCH_PREFIX + conversationDraftOwnerKey(account)
}

function currentLocalStorage(): DraftEpochStorage | null {
  try { return typeof window === 'undefined' ? null : window.localStorage } catch { return null }
}

function currentDraftEpoch(account: AuthAccount | null): number {
  const owner = conversationDraftOwnerKey(account)
  try {
    const raw = currentLocalStorage()?.getItem(draftEpochKey(account))
    if (raw !== null && raw !== undefined) {
      const storedEpoch = Number(raw)
      if (Number.isSafeInteger(storedEpoch) && storedEpoch >= 0) {
        const epoch = Math.max(storedEpoch, draftEpochs.get(owner) || 0)
        draftEpochs.set(owner, epoch)
        return epoch
      }
    }
  } catch { /* The in-memory epoch still fences stale callbacks in this page. */ }
  return draftEpochs.get(owner) || 0
}

function persistDraftEpoch(account: AuthAccount | null, epoch: number, storage = currentLocalStorage()): boolean {
  draftEpochs.set(conversationDraftOwnerKey(account), epoch)
  if (!storage) return false
  try {
    const key = draftEpochKey(account)
    storage.setItem(key, String(epoch))
    return storage.getItem(key) === String(epoch)
  } catch { return false }
}

const draftIdentity = (account: AuthAccount | null, conversationId: string | null, project?: string | null) => {
  const identity = [account?.tenant_id || '', account?.id || '', conversationId, conversationId ? null : project || null]
  const epoch = currentDraftEpoch(account)
  return JSON.stringify(epoch > 0 ? [...identity, epoch] : identity)
}
const draftKey = (account: AuthAccount | null, conversationId: string | null, project?: string | null) =>
  'dsh_input_draft:' + draftIdentity(account, conversationId, project)
const fileDraftKey = (account: AuthAccount | null, conversationId: string | null, project?: string | null) =>
  'dsh_input_file_draft:' + draftIdentity(account, conversationId, project)

function keyEpoch(key: string, prefix: string, account: AuthAccount | null): number | null {
  if (!key.startsWith(prefix)) return null
  try {
    const identity = JSON.parse(key.slice(prefix.length))
    if (!Array.isArray(identity) || identity[0] !== (account?.tenant_id || '') || identity[1] !== (account?.id || '')) return null
    if (identity.length === 4) return 0
    return identity.length === 5 && Number.isSafeInteger(identity[4]) && identity[4] >= 0 ? identity[4] : null
  } catch { return null }
}

function isStaleDraftKey(key: string): boolean {
  const separator = key.indexOf(':') + 1
  const prefix = key.slice(0, separator)
  if (prefix !== 'dsh_input_draft:' && prefix !== 'dsh_input_file_draft:') return false
  try {
    const identity = JSON.parse(key.slice(separator))
    if (!Array.isArray(identity) || identity.length < 4) return false
    const epoch = identity.length === 5 && Number.isSafeInteger(identity[4]) ? identity[4] : 0
    return epoch < (draftEpochs.get(JSON.stringify([identity[0], identity[1]])) || 0)
  } catch { return false }
}

function clearDraftMemory(account: AuthAccount | null, beforeEpoch?: number) {
  for (const key of drafts.keys()) {
    const epoch = keyEpoch(key, 'dsh_input_draft:', account)
    if (epoch !== null && (beforeEpoch === undefined || epoch < beforeEpoch)) drafts.delete(key)
  }
  for (const key of fileDrafts.keys()) {
    const epoch = keyEpoch(key, 'dsh_input_file_draft:', account)
    if (epoch !== null && (beforeEpoch === undefined || epoch < beforeEpoch)) fileDrafts.delete(key)
  }
}

function removeStoredDrafts(account: AuthAccount | null, storage: DraftStorage | null, beforeEpoch?: number): boolean {
  if (!storage) return false
  const matches = (key: string) => {
    const epoch = keyEpoch(key, 'dsh_input_draft:', account) ?? keyEpoch(key, 'dsh_input_file_draft:', account)
    return epoch !== null && (beforeEpoch === undefined || epoch < beforeEpoch)
  }
  try {
    for (let index = storage.length - 1; index >= 0; index -= 1) {
      const key = storage.key(index)
      if (key && matches(key)) storage.removeItem(key)
    }
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index)
      if (key && matches(key)) return false
    }
    return true
  } catch { return false }
}

function clearStaleDraftsBeforeRead(account: AuthAccount | null, storage = currentSessionStorage()) {
  const owner = conversationDraftOwnerKey(account)
  const epoch = currentDraftEpoch(account)
  if (epoch <= 0) return
  clearDraftMemory(account, epoch)
  if (clearedDraftEpochs.get(owner) === epoch) return
  if (removeStoredDrafts(account, storage, epoch)) clearedDraftEpochs.set(owner, epoch)
}

export function clearConversationDrafts(
  account: AuthAccount | null,
  storage = currentSessionStorage(),
  epochStorage = currentLocalStorage(),
): ConversationDraftCleanupResult {
  const epoch = currentDraftEpoch(account) + 1
  const epochPersisted = persistDraftEpoch(account, epoch, epochStorage)
  clearDraftMemory(account)
  const sessionCleared = removeStoredDrafts(account, storage)
  if (sessionCleared) {
    clearedDraftEpochs.set(conversationDraftOwnerKey(account), epoch)
    return 'cleared'
  }
  clearedDraftEpochs.delete(conversationDraftOwnerKey(account))
  return epochPersisted ? 'isolated' : 'unprotected'
}

function currentSessionStorage(): DraftStorage | null {
  try { return typeof window === 'undefined' ? null : window.sessionStorage } catch { return null }
}

function normalizeFileDrafts(value: unknown): ConversationDraftFile[] | null {
  if (!Array.isArray(value)) return null
  const files: ConversationDraftFile[] = []
  const seen = new Set<string>()
  for (const item of value) {
    if (!item || typeof item !== 'object') return null
    const record = item as Record<string, unknown>
    if (typeof record.id !== 'string' || !record.id.trim()) return null
    if (seen.has(record.id)) continue
    seen.add(record.id)
    files.push({
      id: record.id,
      name: typeof record.name === 'string' ? record.name : record.id,
      ...(typeof record.folder === 'string' && record.folder ? { folder: record.folder } : {}),
    })
  }
  return files
}

function readFileDraft(key: string, storage = currentSessionStorage()): ConversationDraftFile[] {
  if (isStaleDraftKey(key)) return []
  if (fileDrafts.has(key)) return fileDrafts.get(key)!.map(file => ({ ...file }))
  if (!storage) return []
  try {
    const raw = storage.getItem(key)
    if (!raw) return []
    const normalized = normalizeFileDrafts(JSON.parse(raw))
    if (!normalized) return []
    fileDrafts.set(key, normalized)
    return normalized.map(file => ({ ...file }))
  } catch { return [] }
}

function writeFileDraft(key: string, files: ConversationDraftFile[]) {
  if (isStaleDraftKey(key)) return
  const normalized = normalizeFileDrafts(files)
  if (!normalized) return
  fileDrafts.set(key, normalized)
  try {
    if (normalized.length) sessionStorage.setItem(key, JSON.stringify(normalized))
    else sessionStorage.removeItem(key)
  } catch { /* Keep the reference list in memory; an explicit refresh must verify storage. */ }
}

function read(key: string): string {
  if (isStaleDraftKey(key)) return ''
  if (drafts.has(key)) return drafts.get(key)!
  try { return sessionStorage.getItem(key) || '' } catch { return '' }
}
function write(key: string, text: string) {
  if (isStaleDraftKey(key)) return
  drafts.set(key, text)
  try {
    if (text) sessionStorage.setItem(key, text)
    else sessionStorage.removeItem(key)
  } catch { /* Keep the in-memory draft when tab storage is unavailable. */ }
}

export function readConversationDraft(account: AuthAccount | null, conversationId: string | null, project?: string | null) {
  clearStaleDraftsBeforeRead(account)
  return read(draftKey(account, conversationId, project))
}

export function readConversationDraftFiles(account: AuthAccount | null, conversationId: string | null, project?: string | null): ConversationDraftFile[] {
  clearStaleDraftsBeforeRead(account)
  return readFileDraft(fileDraftKey(account, conversationId, project))
}

export function writeConversationDraftSnapshot(account: AuthAccount | null, conversationId: string | null, project: string | null | undefined, text: string, files: ConversationDraftFile[]) {
  clearStaleDraftsBeforeRead(account)
  write(draftKey(account, conversationId, project), text)
  writeFileDraft(fileDraftKey(account, conversationId, project), files)
}

export function persistConversationDraftForReload(
  account: AuthAccount | null,
  conversationId: string | null,
  project: string | null | undefined,
  text: string,
  files: ConversationDraftFile[],
  storage = currentSessionStorage(),
): boolean {
  clearStaleDraftsBeforeRead(account, storage)
  const normalized = normalizeFileDrafts(files)
  if (normalized === null || !storage) return false
  const textKey = draftKey(account, conversationId, project)
  const filesKey = fileDraftKey(account, conversationId, project)
  const filesJson = JSON.stringify(normalized)
  try {
    if (text) storage.setItem(textKey, text)
    else storage.removeItem(textKey)
    if (normalized.length) storage.setItem(filesKey, filesJson)
    else storage.removeItem(filesKey)
    if ((storage.getItem(textKey) || '') !== text) return false
    const savedFiles = storage.getItem(filesKey)
    if ((savedFiles || '[]') !== filesJson) return false
    drafts.set(textKey, text)
    fileDrafts.set(filesKey, normalized)
    return true
  } catch { return false }
}

export function useConversationDraft(account: AuthAccount | null, conversationId: string | null, project?: string | null) {
  clearStaleDraftsBeforeRead(account)
  const key = draftKey(account, conversationId, project)
  const [, render] = useState(0)
  // A callback belongs to its original draft even if a different conversation is now open.
  const binding = useMemo(() => ({key}), [key])
  const setInput = useCallback((value: SetStateAction<string>) => {
    write(binding.key, typeof value === 'function' ? value(read(binding.key)) : value)
    render(version => version + 1)
  }, [binding])
  const assignConversationId = useCallback((id: string) => {
    if (conversationId !== null || isStaleDraftKey(binding.key)) return
    const text = read(binding.key)
    write(binding.key, '')
    binding.key = draftKey(account, id)
    write(binding.key, text)
    render(version => version + 1)
  }, [account, binding, conversationId])
  const detachPendingDraft = useCallback(() => {
    if (binding.key !== draftKey(account, null, project) || isStaleDraftKey(binding.key)) return
    const text = read(binding.key)
    write(binding.key, '')
    binding.key = draftKey(account, 'pending:' + Date.now() + ':' + (++pendingDraftSerial))
    write(binding.key, text)
  }, [account, binding, project])
  return [read(key), setInput, assignConversationId, detachPendingDraft, () => read(binding.key)] as const
}

export function useConversationDraftFiles(account: AuthAccount | null, conversationId: string | null, project?: string | null) {
  clearStaleDraftsBeforeRead(account)
  const key = fileDraftKey(account, conversationId, project)
  const [, render] = useState(0)
  // A callback belongs to its original conversation, like the text draft setter.
  const binding = useMemo(() => ({ key }), [key])
  const setFiles = useCallback((value: SetStateAction<ConversationDraftFile[]>) => {
    const current = readFileDraft(binding.key)
    writeFileDraft(binding.key, typeof value === 'function' ? value(current) : value)
    render(version => version + 1)
  }, [binding])
  const assignConversationId = useCallback((id: string) => {
    if (conversationId !== null || isStaleDraftKey(binding.key)) return
    const files = readFileDraft(binding.key)
    writeFileDraft(binding.key, [])
    binding.key = fileDraftKey(account, id)
    writeFileDraft(binding.key, files)
    render(version => version + 1)
  }, [account, binding, conversationId])
  const detachPendingDraft = useCallback(() => {
    if (binding.key !== fileDraftKey(account, null, project) || isStaleDraftKey(binding.key)) return
    const files = readFileDraft(binding.key)
    writeFileDraft(binding.key, [])
    binding.key = fileDraftKey(account, 'pending:' + Date.now() + ':' + (++pendingDraftSerial))
    writeFileDraft(binding.key, files)
  }, [account, binding, project])
  return [readFileDraft(key), setFiles, assignConversationId, detachPendingDraft, () => readFileDraft(binding.key)] as const
}
