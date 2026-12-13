import type {LocalizationClient} from './index.mjs';
export interface SlotPresentation {text(dto:unknown,field:'title'):string}
export function createAuthorizedSlotPresentation(options:{client:Pick<LocalizationClient,'t'|'hasTranslation'>;readIdentity:()=>string;getNamespaceGeneration:(owner:string)=>string|null|undefined;getNamespaceInstance:(owner:string)=>symbol|null;captureResourceInstances:()=>ReadonlyMap<string,symbol>;accountId:string;tenantId:string;ensureCurrent:()=>void;signal:AbortSignal}):{readonly facade:SlotPresentation;begin():object|null;observe(body:unknown,ticket:object|null):void};
export function observeSlotResponses<T extends {request(path:string,options?:any):Promise<any>}>(http:T,presentation:ReturnType<typeof createAuthorizedSlotPresentation>):T;
