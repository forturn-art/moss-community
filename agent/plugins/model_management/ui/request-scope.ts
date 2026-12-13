import {useEffect,useRef} from 'react'
import {currentRequest,type ModelRequest} from './request'
export type {ModelRequest} from './request'
export type ModelOwner=ModelRequest
export function useModelRequestScope(request: ModelRequest) {
  const owner = request
  const active = useRef<{owner: ModelOwner; request: ModelRequest; alive: boolean; generation: number; reads: Set<AbortController>} | null>(null)
  if (!active.current || active.current.owner !== owner || active.current.request !== request) {
    if (active.current) { active.current.alive = false; for (const read of active.current.reads) read.abort() }
    active.current = {owner, request, alive: true, generation: 0, reads: new Set()}
  }
  const scope = active.current
  const current = () => active.current === scope && scope.alive && currentRequest(request)
  useEffect(() => {
    scope.alive = true
    return () => { scope.alive = false; scope.generation++; for (const read of scope.reads) read.abort() }
  }, [scope])
  const begin = () => {
    const generation = ++scope.generation
    for (const read of scope.reads) read.abort()
    const isCurrent = () => current() && scope.generation === generation
    const guardedRequest: ModelRequest = async (url, init) => {
      if (!isCurrent()) throw new Error('配置请求归属已改变，旧结果不再采用。')
      const write = init?.method === 'PUT' || init?.method === 'POST'
      const read = write ? null : new AbortController()
      const cancelRead = () => read?.abort()
      if (read) { scope.reads.add(read); if (init?.signal?.aborted) read.abort(); init?.signal?.addEventListener('abort', cancelRead, {once: true}) }
      try {
        // Aborting a read never claims to revoke a submitted write.
        const value = await request(url, read ? { ...init, signal: read.signal } : init)
        if (!isCurrent()) throw new Error('配置请求归属已改变，旧结果不再采用。')
        return value
      } finally { if (read) { scope.reads.delete(read); init?.signal?.removeEventListener('abort', cancelRead) } }
    }
    return {current: isCurrent, request: guardedRequest}
  }
  return {owner, scope, current, begin}
}

