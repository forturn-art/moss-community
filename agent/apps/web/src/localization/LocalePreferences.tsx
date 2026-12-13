import {useEffect,useRef} from 'react';
import {getAccount,getToken} from '../auth';
import {localizationHost} from './browser';
/** React consumer of the same mounted control exposed to plugin UIs. */
export function LocalePreferences(){
 const ref=useRef<HTMLDivElement>(null);
 useEffect(()=>{const node=ref.current;if(!node)return;const token=getToken(),account=getAccount(),controller=new AbortController();const check=()=>{const live=getAccount();if(token!==getToken()||live?.id!==account?.id||live?.tenant_id!==account?.tenant_id)throw Error('locale_identity_changed')};
  const handle=localizationHost.capability(check,controller.signal).mountPreferences(node);return()=>{controller.abort();handle.destroy()};
 },[]);
 return <div ref={ref}/>;
}
