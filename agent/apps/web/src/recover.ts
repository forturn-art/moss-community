import { getToken, getAccount } from './auth'
import { conversationDraftOwnerKey } from './conversation-draft'
import { recoverProfessionalWork } from './professional-work-recovery'

/** Host-only bridge; arbitrary details cannot become recovery requests. */
export default function listenProfessionalWorkRecovery(refresh: () => Promise<readonly { id: string }[]>,
  open: (id: string) => void | Promise<void>, generationRef: { current: number }, mode: string) {
  if (!['front', 'admin'].includes(mode) || !getAccount() || !getToken()) return () => {}
  const handler = (event: Event) => {
    const detail = (event as CustomEvent).detail
    if (!detail || typeof detail.profileId !== 'string' || !detail.profileId || detail.profileId.length > 256
        || typeof detail.workId !== 'string' || !detail.workId || detail.workId.length > 256
        || !Number.isInteger(detail.expectedRevision) || detail.expectedRevision < 1
        || typeof detail.resolve !== 'function' || typeof detail.reject !== 'function') return
    event.preventDefault()
    const token = getToken(), owner = conversationDraftOwnerKey(getAccount()), generation = generationRef.current
    void recoverProfessionalWork(detail, token, refresh,
      () => getToken() === token && conversationDraftOwnerKey(getAccount()) === owner && generationRef.current === generation,
      open).then(detail.resolve, error => detail.reject(error instanceof Error ? error : new Error('原工作恢复失败')))
  }
  window.addEventListener('dsh:recover-professional-work', handler)
  return () => window.removeEventListener('dsh:recover-professional-work', handler)
}
