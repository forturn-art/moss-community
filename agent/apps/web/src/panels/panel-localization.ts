import {createTextBindings,type TextBindings} from '../../../../packages/dsh-ui/messages.mjs'
import {localizationHost} from '../localization/browser'

/** Only presentation methods cross this boundary; the host retains auth and IO. */
export function createPanelLocalization(ensureCurrent:()=>void,signal:AbortSignal) {
  const capability=localizationHost.capability(ensureCurrent,signal)
  const localization=Object.freeze({version:1 as const,
    getLocale:capability.getLocale,getDirection:capability.getDirection,t:capability.t,
    formatNumber:capability.formatNumber,formatDate:capability.formatDate,
    subscribeLocale:capability.subscribeLocale,
  })
  const bindings=new Set<TextBindings>()
  signal.addEventListener('abort',()=>{for(const binding of bindings)binding.destroy();bindings.clear()},{once:true})
  return Object.freeze({localization,
    createTextBindings(options:{namespace:string;messages:Readonly<Record<string,string>>}) {
      ensureCurrent()
      if(signal.aborted)throw new DOMException('Panel has unmounted','AbortError')
      const binding=createTextBindings({...options,document,localization})
      let closed=false
      const handle={...binding,destroy(){if(closed)return;closed=true;binding.destroy();bindings.delete(handle)}}
      bindings.add(handle)
      return handle
    },
  })
}
