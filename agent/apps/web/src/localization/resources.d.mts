import type {LocalizationClient} from './index.mjs';
export interface PublicationOptions {pluginId:string;ui:unknown;signal:AbortSignal;ensureCurrent:()=>void;revalidate:(options:{signal:AbortSignal})=>Promise<unknown>}
export interface ResourceLoader {getNamespaceGeneration(namespace:string):string|null;getNamespaceInstance(namespace:string):symbol|null;captureResourceInstances():ReadonlyMap<string,symbol>;start():()=>void;acquire(options:PublicationOptions):Promise<{destroy():void}>}
export function createLocaleResourceLoader(options:{client:LocalizationClient;fetch:typeof fetch;readIdentity:()=>string;eventTarget:EventTarget;document:Document;digest?:(bytes:Uint8Array)=>Promise<string>}):ResourceLoader;
