import type {AuthAccount} from './auth'
import {conversationDraftEpoch, readConversationDraft, readConversationDraftFiles, writeConversationDraftSnapshot} from './conversation-draft'

type ReadingSource = {resourceId: string; submissionRef: string}
type DraftRequest = {draftText: string; isCurrent: () => boolean; readingSource?: ReadingSource}
type DraftHandler = (request: DraftRequest) => void | Promise<void>
let handler: DraftHandler | null = null
// Only the modal that actually opened the draft can supply a source. Dropping the
// volatile binding on reload leaves the text and normal sending behavior intact.
let prepared: {key: string; epoch: number; text: string; source: ReadingSource} | undefined

function draftScope(account: AuthAccount, project: string) {
  return JSON.stringify([account.tenant_id, account.id, project])
}

export function takeReadingSelection(account: AuthAccount | null, project: string | null | undefined, text: string) {
  if (!prepared || !account || !project || prepared.key !== draftScope(account, project)) return undefined
  const candidate = prepared
  prepared = undefined
  if (candidate.epoch !== conversationDraftEpoch(account) || candidate.text !== text) return undefined
  return {type: 'reading_resource', id: candidate.source.resourceId, submission_ref: candidate.source.submissionRef}
}

export function registerHostedConversationDraftHandler(next: DraftHandler) {
  handler = next
  return () => { if (handler === next) handler = null }
}

function validateText(text: string) {
  if (typeof text !== 'string' || !text.trim() || text.length > 24000) throw new Error('对话草稿须为非空文字且不超过24000字。')
}

/** Identity, resource and destination belong to the shell. */
export function openHostedConversationDraft(request: DraftRequest) {
  if (!request.isCurrent()) throw new Error('当前页面已变化，请重新进入后调整。')
  validateText(request.draftText)
  if (!handler) throw new Error('主程序尚未提供普通对话草稿入口。')
  return handler({draftText: request.draftText, isCurrent: request.isCurrent,
    ...(request.readingSource ? {readingSource: request.readingSource} : {})})
}

/** Shell-only adapter; account and project must come from the trusted shell. */
export function prefillHostedConversationDraft(account: AuthAccount | null, projectId: string, text: string, source?: ReadingSource) {
  if (!account?.id || !account.tenant_id) throw new Error('登录状态已变化，请重新登录。')
  if (!projectId) throw new Error('请先选择有效项目。')
  validateText(text)
  const epoch = conversationDraftEpoch(account)
  const previous = readConversationDraft(account, null, projectId)
  const files = readConversationDraftFiles(account, null, projectId)
  const next = previous ? previous + '\n\n' + text : text
  writeConversationDraftSnapshot(account, null, projectId, next, files)
  const binding = !previous && !files.length && source && /^[a-f0-9]{32}$/.test(source.submissionRef)
    ? {key: draftScope(account, projectId), epoch, text: text.trim(), source} : undefined
  prepared = binding
  return () => {
    if (prepared === binding) prepared = undefined
    if (conversationDraftEpoch(account) !== epoch || readConversationDraft(account, null, projectId) !== next
        || JSON.stringify(readConversationDraftFiles(account, null, projectId)) !== JSON.stringify(files)) return false
    writeConversationDraftSnapshot(account, null, projectId, previous, files)
    return true
  }
}
