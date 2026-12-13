export interface MessageDescriptor {readonly namespace:string;readonly key:string;readonly params:Readonly<Record<string,string|number>>;readonly fallback:string}
export interface DisplayError extends Error {code?:string;serverCode?:string;message_descriptor?:MessageDescriptor}
export function parseMessageDescriptor(value:unknown,options?:{expectedNamespace?:string}):MessageDescriptor|null
export function attachMessageDescriptor<T extends Error>(error:T,envelope:unknown,options?:{expectedNamespace?:string}):T&DisplayError
export function resolveMessage(localization:{t:(namespace:string,key:string,params?:Record<string,string|number>,fallback?:string)=>string}|undefined,value:unknown,fallback?:string):string
export function readErrorBody(response:Response,options?:{ensureCurrent?:()=>void;signal?:AbortSignal;limit?:number}):Promise<Record<string,any>|null>
export type LocalizedText=string|number|MessageDescriptor|Error|null|undefined|(()=>LocalizedText)
export interface TextBindings {
 t(key:string,params?:Record<string,LocalizedText>):string
 resolve(value:LocalizedText):string
 message(key:string,params?:Record<string,LocalizedText>):()=>string
 descriptor(key:string,params?:Record<string,LocalizedText>):MessageDescriptor
 error(key:string,params?:Record<string,LocalizedText>):DisplayError
 text<T extends Node>(node:T,value:LocalizedText):T
 attribute<T extends Element>(node:T,name:string,value:LocalizedText):T
 destroy():void
}
export function createTextBindings(options:{namespace:string;messages:Readonly<Record<string,string>>;localization?:{t:(namespace:string,key:string,params?:Record<string,string|number>,fallback?:string)=>string;subscribeLocale:(listener:()=>void)=>()=>void};document?:Pick<Document,'createTextNode'>}):TextBindings
