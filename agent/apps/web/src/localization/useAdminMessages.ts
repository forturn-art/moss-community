import {usePlatformMessages} from './useLocalization'
import {ADMIN_BASE,registerAdmin} from './admin.mjs'
import {localizationHost} from './browser'
import {permissionMessageKey} from '../perms'
import {attachMessageDescriptor,resolveMessage,type LocalizedText} from '../../../../packages/dsh-ui/messages.mjs'
import {useUiMessages} from '../../../../packages/dsh-ui/localization.tsx'

/** One platform dictionary; business values remain owned by each administration page. */
export function useAdminMessages() {
  const t = usePlatformMessages('platform.admin',ADMIN_BASE,registerAdmin)
  const common = useUiMessages()
  return {
    t,
    common,
    message: (key: string, params: Record<string,string|number> = {}) => () => t(key,params),
    error: (key: string, params: Record<string,string|number> = {}) => attachMessageDescriptor(new Error(ADMIN_BASE[key]),
      {message_descriptor:{namespace:'platform.admin',key,params,fallback:ADMIN_BASE[key]}}),
    resolve: (value: LocalizedText) => resolveMessage(localizationHost.client,value),
    failure: (value: unknown) => value instanceof Error ? value : String(value),
    bidi: (value: string) => '\u2068' + value + '\u2069',
    number: (value: number, options?: Intl.NumberFormatOptions) => localizationHost.client.formatNumber(value,options),
    timestamp: (value?: string | null) => {
      if (!value) return '—'
      const timestamp = Date.parse(value)
      return Number.isFinite(timestamp) ? localizationHost.client.formatDate(timestamp,{dateStyle:'medium',timeStyle:'short'}) : value
    },
    permission: (key: string, fallback = key) => {
      const messageKey = permissionMessageKey(key)
      return Object.prototype.hasOwnProperty.call(ADMIN_BASE,messageKey) ? t(messageKey) : fallback
    },
    date: (value: string | null | undefined) => {
      if (!value) return t('tenant.status.noExpiry')
      const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value)
      const timestamp = Date.parse(dateOnly ? value + 'T00:00:00Z' : value)
      return Number.isFinite(timestamp) ? localizationHost.client.formatDate(timestamp,
        {dateStyle:'medium',...(dateOnly ? {timeZone:'UTC'} : {})}) : value
    },
  }
}
