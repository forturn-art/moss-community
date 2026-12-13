/**
 * 前端 GET 请求去重与短缓存（性能优化，Ben 2026-11-09）
 *
 * 问题：多个组件（App / library-view / task-workbench）各自请求同一批接口
 * （/projects、/me/chat-assets、/dialogue-profiles 等），叠加 StrictMode 双挂载，
 * 同一 URL 在一次页面打开内被请求 3–4 次；浏览器并发有限，导致整体打开变慢。
 *
 * 做法：同一 URL 的在途请求共享一个 Promise；成功后按 TTL 复用结果。
 * 只作用于幂等的 GET；不改变任何后端契约与权限判断。
 */

import {attachMessageDescriptor,readErrorBody} from '../../../packages/dsh-ui/messages.mjs'
type Entry = { at: number; value: unknown } | { at: number; pending: Promise<unknown> }

const DEFAULT_TTL_MS = 5000
const cache = new Map<string, Entry>()

function keyOf(url: string, token: string): string {
  // token 参与 key，避免切账号后读到上一账号的缓存。
  return token ? token.slice(-12) + '|' + url : url
}

/**
 * 去重的 GET。命中新鲜缓存直接返回；有在途请求则复用；否则发起并记录。
 * `force` 为 true 时跳过缓存但仍合并并发请求。
 */
export async function dedupedGet(
  url: string,
  init: RequestInit,
  token: string,
  ttlMs = DEFAULT_TTL_MS,
): Promise<Response> {
  const key = keyOf(url, token)
  const now = Date.now()
  const hit = cache.get(key)
  if (hit && 'value' in hit && now - hit.at < ttlMs) {
    const value = hit.value
    // Response 只能读一次，缓存的是已解析的 JSON；这里重建一个 Response 供调用方沿用原写法。
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }
  if (hit && 'pending' in hit) {
    const value = await hit.pending
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }
  const pending = (async () => {
    const response = await fetch(url, init)
    if (!response.ok) {
      const failure=await readErrorBody(response,{signal:init.signal??undefined})
      throw attachMessageDescriptor(Object.assign(new Error('请求失败（' + response.status + '）'),{status:response.status,httpStatus:response.status}),failure)
    }
    const value = await response.json()
    return value
  })()
  cache.set(key, { at: now, pending })
  try {
    const value = await pending
    cache.set(key, { at: Date.now(), value })
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  } catch (error) {
    cache.delete(key)
    throw error
  }
}

/** 交互写入后清掉相关缓存，保证读到最新数据。 */
export function invalidateDeduped(prefix?: string): void {
  if (!prefix) { cache.clear(); return }
  for (const key of [...cache.keys()]) {
    if (key.includes(prefix)) cache.delete(key)
  }
}
