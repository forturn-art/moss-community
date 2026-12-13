import {usePlatformMessages} from './useLocalization';
import {OVERLAY_BASE,registerOverlay,resolveOverlayText,type OverlayText} from './overlay.mjs';
export function useOverlayMessages(){const t=usePlatformMessages('platform.overlay',OVERLAY_BASE,registerOverlay);return {t,text:(value:OverlayText)=>resolveOverlayText(value,t)}}
