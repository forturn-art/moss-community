export type ConversationNavigationTarget =
  | { kind: 'default' }
  | { kind: 'open'; conversationId: string }
  | { kind: 'missing'; conversationId: string }
  | { kind: 'invalid' }

/** Resolve an explicit host navigation request only against conversations visible to this account. */
export function resolveConversationNavigationTarget(
  requested: unknown,
  conversations: readonly { id: string }[],
): ConversationNavigationTarget {
  if (requested === undefined || requested === null) return { kind: 'default' }
  if (typeof requested !== 'string' || !requested || requested.trim() !== requested
      || requested.length > 256 || requested.startsWith('unbound:')) return { kind: 'invalid' }
  return conversations.some(conversation => conversation.id === requested)
    ? { kind: 'open', conversationId: requested }
    : { kind: 'missing', conversationId: requested }
}

/** Only visible projects are eligible; an empty context never means ungrouped creation. */
export function resolveNewConversationProject(
  requested: string | null | undefined,
  current: { project?: string | null } | undefined,
  pending: string | null,
  projects: readonly { id: string; created_at?: string; updated_at?: string }[] = [],
  conversations: readonly { project?: string | null; created_at?: string; updated_at?: string }[] = [],
  recent?: string | null,
): string | null {
  const valid = (id: string | null | undefined): id is string => !!id && projects.some(project => project.id === id)
  if (requested) return valid(requested) ? requested : null
  for (const id of [current?.project, pending, recent]) if (valid(id)) return id
  const time = (row: {created_at?: string; updated_at?: string}) => Date.parse(row.updated_at || row.created_at || '') || 0
  const latest = [...conversations].filter(row => valid(row.project)).sort((a,b) => time(b)-time(a))[0]
  if (latest?.project) return latest.project
  return [...projects].sort((a,b) => time(b)-time(a))[0]?.id || null
}
