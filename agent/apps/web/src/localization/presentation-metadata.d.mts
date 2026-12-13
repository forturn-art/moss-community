import type {LocalizationClient} from './index.mjs';
export interface PresentationContext {
 /** Trusted catalog plugin owner, never a descriptor's self-reported namespace. */
 owner:string;
 /** Identity captured by the authorized DTO fetch, never supplied from the next render. */
 identity:string;
 /** Explicit root publication generation when displaying a nested schema node. */
 generation?:unknown;
}
export interface PresentationMessages {
 text<T extends object,K extends keyof T & string>(dto:T,field:K,context:PresentationContext):T[K];
 texts<T extends object,K extends keyof T & string>(dto:T,field:K,context:PresentationContext):T[K];
 /** Display an existing enumLabels entry only; original values/defaults stay raw. */
 enumLabel(schema:unknown,value:unknown,context:PresentationContext):string;
}
export function createPresentationMessages(options:{client:Pick<LocalizationClient,'t'|'hasTranslation'>;getNamespaceGeneration:(namespace:string)=>string|null|undefined;readIdentity:()=>string}):PresentationMessages;
