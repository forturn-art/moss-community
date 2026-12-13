import {assetStatus} from '../asset-ui-model'
import {usePlatformMessages} from './useLocalization'
import {ASSET_BASE,registerAssets} from './assets.mjs'
/** Text only; CSS, permissions and readiness keep their original paths. */
export function useAssetMessages(){
 const t=usePlatformMessages('platform.assets',ASSET_BASE,registerAssets)
 return {t,status:(asset:Parameters<typeof assetStatus>[0])=>assetStatus(asset,key=>t(key))}
}
