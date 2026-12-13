/** A status watermark is only a reason to read persisted history, never a synthetic message. */
export function createCompletionWatch(clock: () => number = Date.now) {
  let scope = '', latest: string | null = null, pending: string | null = null
  let seen = new Set<string>(), retryAt = 0, requestedAt = 0, sequence = 0
  let delivered = new Map<string, number>()
  const valid = (value: unknown): value is string => typeof value === 'string'
    && value.length > 0 && value.length <= 200 && value.trim() === value
  return {
    activate(next: string) {
      if (scope === next) return
      scope = next; latest = null; pending = null; seen = new Set(); retryAt = 0; sequence = 0; delivered = new Map()
    },
    observe(owner: string, id: unknown) { if (scope === owner && valid(id)) latest = id },
    recordHistory(owner: string, ids: Array<string | undefined>) {
      if (scope !== owner) return
      seen = new Set(ids.filter(valid))
      if (latest && seen.has(latest)) { pending = null; retryAt = 0 }
    },
    readNeeded(owner: string, canRead: boolean) {
      if (scope !== owner) return false
      // A concurrent initial history restore can satisfy this watermark first.
      if (!canRead) return false
      if (pending && clock() - requestedAt >= 30000) pending = null
      if (!latest || seen.has(latest) || pending || clock() < retryAt) return false
      pending = latest; requestedAt = clock(); return true
    },
    isKnown(owner: string, id: string) { return scope === owner && seen.has(id) },
    requestedId(owner: string) { return scope === owner ? pending : null },
    watermark(owner: string) { return scope === owner ? sequence : 0 },
    idsAfter(owner: string, watermark: number) {
      return new Set(scope === owner ? [...delivered].filter(([, version]) => version > watermark).map(([id]) => id) : [])
    },
    acknowledge(owner: string, id: string) {
      if (scope !== owner || !valid(id) || seen.has(id)) return
      seen.add(id); delivered.set(id, ++sequence); pending = null
    },
    finishHistory(owner: string, success: boolean) {
      if (scope !== owner) return
      pending = null
      retryAt = latest && !seen.has(latest) ? clock() + (success ? 5000 : 10000) : 0
    },
    cancel(owner: string) { if (scope === owner) {scope = ''; latest = null; pending = null; seen.clear(); delivered.clear()} },
  }
}

type MessageIdentity = {id?: string; role: string}
/** Do not move the live assistant: existing streaming reducers update that tail slot. */
export function mergeCompletionMessage<T extends MessageIdentity>(current: T[], notice: T, preserveLiveTail: boolean): T[] {
  if (!notice.id || notice.role !== 'assistant' || current.some(message => message.id === notice.id)) return current
  const tail = current[current.length - 1]
  if (preserveLiveTail && tail?.role === 'assistant') return [...current.slice(0, -1), notice, tail]
  return [...current, notice]
}

/** A history request started before delivery must not erase the newly merged notification. */
export function mergeCompletionHistory<T extends MessageIdentity>(snapshot: T[], current: T[], deliveredSinceRead: Set<string>): T[] {
  let merged = snapshot
  for (const message of current) {
    if (message.id && deliveredSinceRead.has(message.id)) {
      const tail = merged[merged.length - 1]
      merged = mergeCompletionMessage(merged, message, tail?.role === 'assistant' && !tail.id)
    }
  }
  return merged
}
