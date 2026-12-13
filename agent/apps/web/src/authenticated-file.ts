import {attachMessageDescriptor,readErrorBody} from '../../../packages/dsh-ui/messages.mjs'
import {documentError} from './localization/document-error'

export type FileIdentitySnapshot = {
  token: string
  accountId: string
  tenantId: string
}

type FileAccount = { id?: string; tenant_id?: string } | null | undefined
type FileAction = 'open' | 'download'
type CurrentIdentity = () => FileIdentitySnapshot | null

export function captureFileIdentity(token: string, account: FileAccount): FileIdentitySnapshot | null {
  if (!token || !account?.id || !account.tenant_id) return null
  return { token, accountId: account.id, tenantId: account.tenant_id }
}

export function assertFileIdentityCurrent(expected: FileIdentitySnapshot | null, current: CurrentIdentity): void {
  if (!expected) throw documentError('error.loginExpired',{},'登录已失效，请重新登录后打开文件')
  const actual = current()
  if (!actual || actual.token !== expected.token || actual.accountId !== expected.accountId || actual.tenantId !== expected.tenantId) {
    throw documentError('error.identityChanged')
  }
}

export async function fetchAuthenticatedFileUrl(
  fileId: string,
  action: FileAction,
  expected: FileIdentitySnapshot | null,
  current: CurrentIdentity,
  options: { signal?: AbortSignal; fetcher?: typeof fetch } = {},
): Promise<{ url: string; release: () => void }> {
  if (!expected) throw documentError('error.loginExpired',{},'登录已失效，请重新登录后打开文件')
  if (!fileId) throw documentError('error.fileIdMissing')
  assertFileIdentityCurrent(expected, current)

  const response = await (options.fetcher || fetch)(
    `/api/v1/files/${encodeURIComponent(fileId)}/${action}`,
    {
      headers: { Authorization: `Bearer ${expected.token}` },
      signal: options.signal,
      cache: 'no-store',
    },
  )
  assertFileIdentityCurrent(expected, current)
  if (!response.ok) {
    const body = await readErrorBody(response,{signal:options.signal,ensureCurrent:()=>assertFileIdentityCurrent(expected,current)})
    assertFileIdentityCurrent(expected, current)
    const detail = typeof body?.detail === 'string' ? body.detail : ''
    const error=attachMessageDescriptor(new Error(detail || (response.status===404?'文件不存在或无权访问':`文件读取失败（HTTP ${response.status}）`)),body)
    if(!detail)attachMessageDescriptor(error,documentError(response.status===404?'error.notFound':'error.readHttp',response.status===404?{}:{status:response.status}))
    throw Object.assign(error,{status:response.status,httpStatus:response.status})
  }

  const blob = await response.blob()
  assertFileIdentityCurrent(expected, current)
  const url = URL.createObjectURL(blob)
  let released = false
  return {
    url,
    release: () => {
      if (released) return
      released = true
      URL.revokeObjectURL(url)
    },
  }
}
