// Local recovery uses the existing account/epoch-protected draft store.
import type {AuthAccount} from './auth'
import {readConversationDraft, readConversationDraftFiles, writeConversationDraftSnapshot, type ConversationDraftFile} from './conversation-draft'
export const DRAFT_RECOVERY_EVENT = 'dsh:draft-recovery'
let serial = 0
const indexId = (project: string) => 'failed-draft-index:' + project
export function rejectedDrafts(account: AuthAccount | null, project: string) {
  return readConversationDraftFiles(account, indexId(project))
}
function keep(account: AuthAccount | null, project: string, text: string, files: ConversationDraftFile[]) {
  const id = 'failed-draft:' + Date.now() + ':' + (++serial)
  writeConversationDraftSnapshot(account, id, null, text, files)
  const entries = rejectedDrafts(account, project)
  writeConversationDraftSnapshot(account, indexId(project), null, '', [...entries, {id, name:'未发送草稿'}])
}
export function preserveRejectedDraft(account: AuthAccount | null, project: string, text: string, files: ConversationDraftFile[]) {
  if (!text && !files.length) return
  const currentText = readConversationDraft(account, null, project)
  const currentFiles = readConversationDraftFiles(account, null, project)
  if (!currentText && !currentFiles.length) writeConversationDraftSnapshot(account, null, project, text, files)
  else if (currentText !== text || JSON.stringify(currentFiles) !== JSON.stringify(files)) keep(account, project, text, files)
  window.dispatchEvent(new Event(DRAFT_RECOVERY_EVENT))
}
export function takeRejectedDraft(account: AuthAccount | null, project: string, text: string, files: ConversationDraftFile[]) {
  const entries = rejectedDrafts(account, project), entry = entries.shift()
  if (!entry) return null
  const restored = {text:readConversationDraft(account, entry.id), files:readConversationDraftFiles(account, entry.id)}
  writeConversationDraftSnapshot(account, indexId(project), null, '', entries)
  writeConversationDraftSnapshot(account, entry.id, null, '', [])
  // Swapping keeps any newer work recoverable; never discard it on restore.
  if (text || files.length) keep(account, project, text, files)
  window.dispatchEvent(new Event(DRAFT_RECOVERY_EVENT))
  return restored
}
