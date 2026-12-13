import {PANELS_BASE} from './panels.mjs'
import {attachMessageDescriptor,parseMessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs'
export function panelMessage(key:string,params:Record<string,string|number>={}) {
 const descriptor=parseMessageDescriptor({namespace:'platform.panels',key,params,fallback:PANELS_BASE[key]})
 if(!descriptor)throw Error('invalid_platform_panel_message')
 return descriptor
}
export function panelError(key:string,params:Record<string,string|number>={},original=new Error(PANELS_BASE[key])) {
 return attachMessageDescriptor(original,{message_descriptor:panelMessage(key,params)})
}
export function panelFailure(reason:string,key:string,params:Record<string,string|number>={}) {
 return {ok:false as const,reason,message_descriptor:panelMessage(key,params)}
}
