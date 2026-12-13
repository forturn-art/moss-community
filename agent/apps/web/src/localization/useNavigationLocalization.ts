import {usePluginTextResources} from './usePluginTextResources'
import {useSyncExternalStore} from 'react'
import type {NavigationSnapshot} from '../navigation-contract'
import {parseMessageDescriptor, resolveMessage} from '../../../../packages/dsh-ui/messages.mjs'
import {localizationHost} from './browser'

const subscribe = (listener: () => void) => localizationHost.client.subscribeLocale(listener)
const revision = () => localizationHost.client.getTextRevision()

export function navigationLabel(descriptor: unknown, fallback: string): string {
  const value = parseMessageDescriptor(descriptor)
  const client = localizationHost.client
  if (value?.namespace === 'platform.shell' && value.key.startsWith('nav.adminMenu.')
    && client.getLocale().effective_locale === 'zh-Hans') return fallback
  return value ? resolveMessage(client, value, fallback) : fallback
}

export function navigationChatLabel(
  chat: Record<string, unknown>,
  field: 'projectLabel' | 'recentLabel',
  fallback: string,
  {preferLocalDefault = false} = {},
) {
  const raw = typeof chat[field] === 'string' ? chat[field] as string : fallback
  if (chat[field + 'Source'] !== 'default') return raw
  const descriptor = parseMessageDescriptor(chat[field + 'Descriptor'])
  if (!preferLocalDefault) return navigationLabel(descriptor, raw)
  const client = localizationHost.client
  return descriptor && client.hasTranslation(descriptor.namespace, descriptor.key, descriptor.params)
    ? resolveMessage(client, descriptor)
    : fallback
}

/** Text-only leases share the page loader; no business UI is mounted for a menu. */
export function useNavigationLocalization(snapshot: NavigationSnapshot | null) {
  useSyncExternalStore(subscribe, revision, revision)
  const owners = new Set<string>()
  const add = (value: unknown) => {const descriptor = parseMessageDescriptor(value); if (descriptor) owners.add(descriptor.namespace)}
  if (snapshot) {
    for (const entry of snapshot.catalog) if (entry.ready && entry.enabled) add(entry.label_descriptor)
    for (const item of [...snapshot.config.menus, ...snapshot.config.groups]) if (item.label_source === 'default') add(item.label_descriptor)
    const chat = snapshot.config.chat || {}
    for (const field of ['projectLabel', 'recentLabel']) if (chat[field + 'Source'] === 'default') add(chat[field + 'Descriptor'])
  }
  usePluginTextResources(owners,!!snapshot)
}
