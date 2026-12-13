import {sharingError} from './localization/sharing.mjs'
export type ConversationCategory = 'recent' | 'unfiled' | 'archived' | 'unread' | 'pinned'

export interface ConversationRow {
  id: string
  name: string
  status: string
  archived?: boolean
  project?: string | null
  project_name?: string | null
  updated_at?: string
  created_at?: string
  unread?: boolean
  pinned?: boolean
  [key: string]: unknown
}

export interface ConversationPage {
  items: ConversationRow[]
  next_cursor: string | null
  has_more: boolean
}

export class ConversationListResponseError extends Error {
  constructor(readonly messageKey: 'error.invalidResponse' | 'error.invalidItems', message: string) {
    super(message)
  }
}

export type ConversationRequest = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>

export function isConversationShareId(value: unknown): value is string {
  return typeof value === 'string' && /^[0-9a-f]{32}$/i.test(value)
}

async function readResponse<T>(request: ConversationRequest, path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = body && typeof body === 'object' && typeof body.detail === 'string' ? body.detail : `HTTP ${response.status}`
    throw Object.assign(new Error(detail),{status:response.status})
  }
  return body as T
}

export async function fetchConversationPage(request: ConversationRequest, options: {
  category: ConversationCategory
  q?: string
  cursor?: string | null
  limit?: number
  signal?: AbortSignal
}): Promise<ConversationPage> {
  const requestedLimit = Number.isInteger(options.limit) ? options.limit as number : 50
  const query = new URLSearchParams({ category: options.category, limit: String(Math.max(1, Math.min(100, requestedLimit))) })
  if (options.q?.trim()) query.set('q', options.q.trim())
  if (options.cursor) query.set('cursor', options.cursor)
  const body = await readResponse<Partial<ConversationPage>>(request, `/api/v1/conversations/page?${query}`, { signal: options.signal })
  if (!body || !Array.isArray(body.items) || typeof body.has_more !== 'boolean' || !(typeof body.next_cursor === 'string' || body.next_cursor === null) || (body.has_more && !body.next_cursor)) throw new ConversationListResponseError('error.invalidResponse', '会话列表响应格式不正确')
  if (body.items.some(item => !item || typeof item.id !== 'string' || typeof item.name !== 'string')) throw new ConversationListResponseError('error.invalidItems', '会话列表包含无效条目')
  const seen = new Set<string>()
  const items = (body.items as ConversationRow[]).filter(item => {
    if (seen.has(item.id)) return false
    seen.add(item.id)
    return true
  })
  return { items, next_cursor: body.next_cursor, has_more: body.has_more }
}

export async function setConversationPinned(request: ConversationRequest, id: string, pinned: boolean): Promise<ConversationRow> {
  const result = await readResponse<ConversationRow>(request, `/api/v1/conversations/${encodeURIComponent(id)}/pin`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pinned }) })
  if (!result || result.id !== id || result.pinned !== pinned) throw new Error('置顶状态没有收到有效读回')
  return result
}

export async function setConversationUnread(request: ConversationRequest, id: string): Promise<void> {
  const result = await readResponse<{ ok?: boolean }>(request, `/api/v1/conversations/${encodeURIComponent(id)}/unread`, { method: 'POST' })
  if (result?.ok !== true) throw new Error('标记未读没有收到有效回执')
}

export class ProjectPurgeReceiptError extends Error {}

export async function purgeProject(request: ConversationRequest, id: string): Promise<{ ok: true; project_id: string; moved_conversations: number }> {
  const result = await readResponse<{ ok: boolean; project_id?: string; moved_conversations?: number }>(request, `/api/v1/projects/${encodeURIComponent(id)}/purge`, { method: 'POST' })
  if (result?.ok !== true || typeof result.project_id !== 'string' || result.project_id !== id || !Number.isInteger(result.moved_conversations) || (result.moved_conversations as number) < 0) throw new ProjectPurgeReceiptError('项目彻底删除没有收到有效回执')
  return { ok: true, project_id: result.project_id, moved_conversations: result.moved_conversations as number }
}

export interface ConversationShareResult {
  ok: true
  share_id: string
  snapshot_id: string
  source_message_ids: string[]
  delivery_message_ids: string[]
  duplicate: boolean
  delivery: 'sent'
}

export async function shareConversation(request: ConversationRequest, id: string, payload: { recipients: string[]; request_id: string; note?: string }): Promise<ConversationShareResult> {
  const result = await readResponse<{ ok: boolean; share_id?: string; snapshot_id?: string; source_message_ids?: unknown; message_ids?: unknown; delivery_message_ids?: unknown; duplicate?: boolean; delivery?: string }>(request, `/api/v1/conversations/${encodeURIComponent(id)}/share`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
  const sourceIds = Array.isArray(result?.source_message_ids) ? result.source_message_ids : result?.message_ids
  if (result?.ok !== true || typeof result.share_id !== 'string' || typeof result.snapshot_id !== 'string' || !Array.isArray(sourceIds) || (result.delivery_message_ids !== undefined && !Array.isArray(result.delivery_message_ids)) || typeof result.duplicate !== 'boolean' || result.delivery !== 'sent') throw sharingError('error.receipt')
  return {
    ok: true,
    share_id: result.share_id,
    snapshot_id: result.snapshot_id,
    source_message_ids: sourceIds.filter((value): value is string => typeof value === 'string'),
    delivery_message_ids: Array.isArray(result.delivery_message_ids) ? result.delivery_message_ids.filter((value): value is string => typeof value === 'string') : [],
    duplicate: result.duplicate,
    delivery: 'sent',
  }
}

export function conversationShareUrl(shareId: string, baseUrl = window.location.href): string {
  if (!isConversationShareId(shareId)) throw sharingError('error.linkId')
  const url = new URL(baseUrl)
  url.searchParams.set('share', shareId)
  url.hash = ''
  return url.toString()
}

export function sharedAttachmentUrl(fileId: string, action: 'open' | 'download' = 'open'): string {
  return `/api/v1/files/${encodeURIComponent(fileId)}/${action}`
}

export async function fetchConversationShare(request: ConversationRequest, shareId: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  if (!isConversationShareId(shareId)) throw sharingError('error.linkFormat')
  const result = await readResponse<Record<string, unknown>>(request, `/api/v1/conversation-shares/${encodeURIComponent(shareId)}`, { signal })
  if (!result || result.share_id !== shareId || !Array.isArray(result.messages)) throw sharingError('error.shareUnavailable')
  const sourceIds = Array.isArray(result.source_message_ids) ? result.source_message_ids : result.message_ids
  if (sourceIds !== undefined && !Array.isArray(sourceIds)) throw sharingError('error.sourceIds')
  if (result.delivery_message_ids !== undefined && !Array.isArray(result.delivery_message_ids)) throw sharingError('error.deliveryIds')
  const { message_ids: _legacyMessageIds, ...snapshot } = result
  return {
    ...snapshot,
    source_message_ids: Array.isArray(sourceIds) ? sourceIds.filter((value): value is string => typeof value === 'string') : [],
    delivery_message_ids: Array.isArray(result.delivery_message_ids) ? result.delivery_message_ids.filter((value): value is string => typeof value === 'string') : [],
  }
}

export function makeShareRequestId(randomUUID: () => string = () => crypto.randomUUID()): string {
  const value = randomUUID()
  if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value)) throw sharingError('error.requestId')
  return value
}
