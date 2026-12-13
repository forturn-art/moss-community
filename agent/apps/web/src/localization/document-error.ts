import {attachMessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs'
import {DOCUMENT_BASE} from './document.mjs'

/** Display metadata only; callers may retain a legacy transport message. */
export function documentError(key:string,params:Record<string,string|number>={},message=DOCUMENT_BASE[key]) {
 return attachMessageDescriptor(new Error(message),{message_descriptor:{namespace:'platform.document',key,params,fallback:DOCUMENT_BASE[key]}})
}
