// Compatibility entry: account preferences remain in the host; presentation is public.
import { useState } from 'react'
import { getAccount } from './auth'
import { preferenceKey } from './asset-ui-model'
import type { AssetLayout } from '../../../packages/dsh-ui/react'
export * from '../../../packages/dsh-ui/react'

export function useAssetLayout(scope: string): [AssetLayout, (v: AssetLayout) => void] {
  const account = getAccount()
  const key = preferenceKey(account?.tenant_id || '', account?.id || '', `${scope}:layout`)
  const [layout, setLayout] = useState<AssetLayout>(() => { try { return localStorage.getItem(key) === 'list' ? 'list' : 'cards' } catch { return 'cards' } })
  return [layout, value => { setLayout(value); try { localStorage.setItem(key, value) } catch { /* display preference only */ } }]
}
