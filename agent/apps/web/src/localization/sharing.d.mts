import type {LocalizationClient} from './index.mjs';
import type {MessageDescriptor,DisplayError,LocalizedText} from '../../../../packages/dsh-ui/messages.mjs';
export const SHARING_BASE:Readonly<Record<string,string>>;
export const registerSharing:import('./dictionary.mjs').RegisterPlatformMessages;
export function sharingMessage(key:string,params?:Record<string,string|number>):MessageDescriptor;
export function sharingError(key:string,params?:Record<string,string|number>,message?:string):DisplayError;
export function withSharingMessage<T extends Error>(error:T,key:string,params?:Record<string,string|number>):T&DisplayError;
export function sharingFailure(value:unknown,key:string):unknown;
export function resolveSharingMessage(localization:Pick<LocalizationClient,'t'>,value:unknown):string;
