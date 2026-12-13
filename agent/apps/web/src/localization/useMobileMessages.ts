import {usePlatformMessages} from './useLocalization'
import {MOBILE_BASE,registerMobile} from './mobile.mjs'

export const useMobileMessages=()=>usePlatformMessages('platform.mobile',MOBILE_BASE,registerMobile)
