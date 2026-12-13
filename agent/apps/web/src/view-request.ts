import { getToken } from './auth'
import { dedupedGet } from './request-dedupe'
import {attachMessageDescriptor,readErrorBody} from '../../../packages/dsh-ui/messages.mjs'
export const API = '/api/v1'
export async function jfetch(url: string, init?: RequestInit) {
  const headers = new Headers(init?.headers || {})
  const token = getToken()
  if (token && !headers.has('Authorization')) headers.set('Authorization', 'Bearer ' + token)
  // Ben 2026-11-09：幂等 GET 去重并短缓存，避免多组件重复请求拖慢打开速度。
  // 回归修复（2026-11-10）：带 AbortSignal 的请求必须保持各自独立的取消语义。
  // React StrictMode 双挂载会让第一次 effect 的 controller 被 abort，若与后续
  // 请求共享去重缓存，后续请求会 await 到被取消的 promise 而误报失败
  // （表现为个人空间「受保护文档入口暂时无法读取」常驻）。
  const method = String(init?.method || 'GET').toUpperCase()
  // A post-write refresh must bypass the five-second JSON cache as well as
  // the browser cache, including a read that started before the write.
  if (method === 'GET' && token && !init?.signal && init?.cache !== 'no-store' && init?.cache !== 'reload') {
    try {
      return await (await dedupedGet(url, { ...init, headers }, token)).json()
    } catch (e) {
      throw e instanceof Error ? e : new Error(String(e))
    }
  }
  const res = await fetch(url, { ...init, headers })
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    const failure=await readErrorBody(res,{signal:init?.signal??undefined})
    if(failure?.detail)msg=String(failure.detail)
    throw attachMessageDescriptor(Object.assign(new Error(msg),{status:res.status,httpStatus:res.status}),failure)
  }
  if (res.status === 204) return undefined
  return res.json()
}
// 文件预览/下载走 window.open / img / iframe src 无法带 Authorization 头 → 拼 ?token= 兜底
export function fileUrl(path: string) {
  const token = getToken()
  return `${API}${path}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`
}
export function fmt(t?: string | null) { return t ? new Date(t).toLocaleString() : '—' }
