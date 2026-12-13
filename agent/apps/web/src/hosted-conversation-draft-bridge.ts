import type {AuthAccount} from './auth'
import {resolveNewConversationProject} from './conversation-navigation'
import {prefillHostedConversationDraft, registerHostedConversationDraftHandler} from './hosted-conversation-draft'

type ShellContext = {
  account: AuthAccount | null; mode: string
  projects: {id: string; created_at?: string; updated_at?: string}[]
  conversations: {id: string; project?: string | null; created_at?: string; updated_at?: string}[]
  currentConvId: string | null; pendingProjectId: string | null; recentProjectKey: string
  isCurrent: () => boolean; onOpen: (projectId: string) => Promise<void>
}

/** Lazy shell adapter: use only the current account's loaded project catalog. */
export function registerConversationDraftShell(context: ShellContext) {
  return registerHostedConversationDraftHandler(request => {
    if (context.mode !== 'front' || !request.isCurrent() || !context.isCurrent()) throw new Error('登录或页面已变化，请重新进入后调整。')
    let recent: string | null = null
    try { recent = localStorage.getItem(context.recentProjectKey) } catch { /* unavailable preference */ }
    const pid = resolveNewConversationProject(undefined, context.conversations.find(c => c.id === context.currentConvId), context.pendingProjectId, context.projects, context.conversations, recent)
    if (!pid || !context.projects.some(project => project.id === pid)) throw new Error('请先选择有效项目，再在对话中调整。')
    const rollback = prefillHostedConversationDraft(context.account, pid, request.draftText, request.readingSource)
    const fail = () => {
      if (!context.isCurrent()) throw new Error('打开普通对话失败，登录状态已变化，请重新进入核对草稿。')
      const restored = rollback()
      throw new Error(restored ? '打开普通对话失败，原草稿已保留，请重试。' : '打开普通对话失败，当前草稿已有变化，已保留，请返回对话核对。')
    }
    try { return Promise.resolve(context.onOpen(pid)).catch(fail) }
    catch { return fail() }
  })
}

export default registerConversationDraftShell
