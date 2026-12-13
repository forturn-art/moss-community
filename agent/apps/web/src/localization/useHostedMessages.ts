import {usePlatformMessages} from './useLocalization'
import {HOSTED_BASE,registerHosted} from './hosted.mjs'
import {localizationHost} from './browser'
import {resolveMessage} from '../../../../packages/dsh-ui/messages.mjs'

export function useHostedMessages() {
 const t=usePlatformMessages('platform.hosted',HOSTED_BASE,registerHosted)
 return {t,resolve:(value:unknown)=>resolveMessage(localizationHost.client,value)}
}
