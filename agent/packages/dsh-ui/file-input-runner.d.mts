import type {LocalizedText,MessageDescriptor} from './messages.mjs';
import type {PreviewLocalization} from './file-preview.mjs';
export type {LocalizedText} from './messages.mjs';
export interface FileInputDefinition {
 /** Fixed producer for business error and successful result text descriptors. Omit for legacy raw display. */
 namespace?:string;
 title:LocalizedText;action:string;methods:readonly {id:string;label:LocalizedText}[];
 accept:string;formats:LocalizedText;maxMB:number;actions?:readonly {id:string;label:LocalizedText}[];
}
/** Optional successful response shape understood for display; invoke still accepts legacy responses. */
export interface FileInputSuccessTextResponse {
 ok:true;
 result:{text:string;text_descriptor?:MessageDescriptor;[field:string]:unknown};
 [field:string]:unknown;
}
/** Original record: no display metadata is added here or to drafts/downloads. */
export interface FileInputResult {
 filename:string;engine:string;version?:string|null;config_revision:unknown;elapsed:number;time:string;
 response:unknown;error:string;text:string;
}
export interface FileInputDraft {
 owner?:string;file?:File|null;results?:Record<string,FileInputResult>;action?:string;path?:string;content?:string;toFormat?:string;
}
export interface FileInputContext {
 identity?:{tenant_id?:string;account_id?:string;permissions?:readonly string[]};
 ui?:{localization?:PreviewLocalization};methodId?:string;initialDraft?:FileInputDraft;
 preserveView?(key:string,render:()=>void):unknown;
 client:{settings:{get():Promise<{available?:boolean;revision:unknown;config:Record<string,unknown>}>};runtime:{status():Promise<{state?:string;version?:string|null;invocation_ready?:boolean}>};invoke(payload:Record<string,unknown>,options:{signal:AbortSignal}):Promise<any>};
}
export interface FileInputHandle {getDraft():Required<FileInputDraft>;destroy():void}
export function mountFileInputRunner(element:HTMLElement,context:FileInputContext,definition:FileInputDefinition):FileInputHandle;
