import type {MessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs';
export type HostedError = Error & {message_descriptor?:MessageDescriptor;httpStatus?:number;hostedTech?:MessageDescriptor[]};
export function hostedMessage(key:string,params?:Record<string,string|number>):MessageDescriptor;
export function withHostedMessage<T extends Error>(error:T,key:string,params?:Record<string,string|number>):T & HostedError;
export function hostedError(key:string,params?:Record<string,string|number>,message?:string):HostedError;
export function identityFailure(status:number,body:unknown,runtime?:{state?:string;version?:string},pluginId?:string):HostedError;
/** null means SDK-born without usable current proof; undefined means never SDK-owned. */
export type SdkErrorMessageGetter=(error:unknown)=>MessageDescriptor|null|undefined;
export interface HostedErrorPresentationOptions {getSdkErrorMessage?:SdkErrorMessageGetter;expectedNamespace?:string}
export function describeHostedError(value:unknown,options?:HostedErrorPresentationOptions):{user:Error|MessageDescriptor|string;tech:MessageDescriptor[]};
