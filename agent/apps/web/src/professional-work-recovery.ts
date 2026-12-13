import { resolveConversationNavigationTarget } from './conversation-navigation'

export type RecoveryRequest = {
  profileId: string; workId: string; expectedRevision: number
}

/** Rare native-user action: kept outside the initial shell bundle. */
export async function recoverProfessionalWork(
  request: RecoveryRequest,
  token: string,
  refresh: () => Promise<readonly { id: string }[]>,
  isCurrent: () => boolean,
  open: (conversationId: string) => void | Promise<void>,
) {
  // A lazy import may complete after sign-out or a navigation change.
  if (!isCurrent()) throw new Error('页面已切换，请重新打开原工作后恢复')
  const response = await fetch(`/api/v1/dialogue-profiles/${encodeURIComponent(request.profileId)}/recover-work`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ work_id: request.workId, expected_revision: request.expectedRevision }),
  })
  const result = await response.json()
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '原工作恢复失败')
  if (result.work_id !== request.workId || typeof result.conversation_id !== 'string') throw new Error('恢复回执与原工作不一致')
  const rows = await refresh()
  if (!isCurrent()) throw new Error('原工作已恢复；页面已切换，请从本人会话列表打开')
  const target = resolveConversationNavigationTarget(result.conversation_id, rows)
  if (target.kind !== 'open') throw new Error('原工作已恢复，会话列表尚未读回，请刷新后打开')
  await open(target.conversationId)
  return result
}


