export function installUiInteraction(document?: Document): {destroy(): void};
export function createProfessionalClient(options: Record<string, unknown>): unknown;
export namespace createProfessionalClient {
 const ui: {
  createViewState(root: HTMLElement): {render<T>(key: string, paint: () => T): T | undefined; destroy(): void};
  installUiInteraction: typeof installUiInteraction;
 };
}

/** Trusted host supplies routing, authentication, identity and lifecycle. Plugins receive no credential. */
export type DeclaredUiHttpRoute = {path: string; methods: Array<'GET'|'POST'|'PUT'|'PATCH'|'DELETE'>; response: 'json'|'stream'};
export interface ProfessionalHttpTransport {
 request(path: string, options?: RequestInit): Promise<unknown>;
 response(path: string, options?: RequestInit): Promise<Response>;
}
export interface ProfessionalFileTransport {
 upload(file: File, options?: {signal?: AbortSignal; onUploadProgress?: (progress:{loaded:number;total:number})=>void}): Promise<unknown>;
 blob(fileId: string, options: {kind:'open'|'download';signal?:AbortSignal}): Promise<Blob>;
}
export interface ProfessionalUiContext {
 /** Optional read-only host bridge. null rejects a stale/tampered SDK carrier; undefined means never SDK-owned. Old hosts omit it. */
 ui?: {readonly getSdkErrorMessage?: typeof getSdkErrorMessage;
  readonly presentation?: Readonly<{prepare?(records:readonly unknown[]):Promise<boolean>;text(dto:unknown,field:'title'|'name'|'summary'|'details.provider'|'details.input'|'details.output'|'details.permissions'|'details.example'|'details.failure'):string}>;
 };
 identity: Readonly<{tenant_id:string;account_id:string;permissions:readonly string[]}>;
 isCurrent(): boolean;
 http: ProfessionalHttpTransport;
 files: ProfessionalFileTransport;
 confirm(options: Record<string,unknown>): Promise<boolean>;
 onDirtyChange?(dirty:boolean): void;
 onBack?(): void;
 onOpenWorkbench?(): void|Promise<void>;
}

export function createDeclaredUiHttp(options:{routes?:unknown;fetchResponse:(path:string,init:RequestInit)=>Promise<Response>;signal:AbortSignal;ensureCurrent:()=>void}): ProfessionalHttpTransport;

/** Opt-in transient activity; no report body or credential. JSON callers remain unchanged. */
export type CallActivity={type:'activity';sequence:number;data:{operation:'planning'|'searching'|'reading'|'source_found'|'writing'|'checking'|'saving';label:string;urls:string[]}};
export interface CallOptions {signal?:AbortSignal;onEvent?:(event:CallActivity|Record<string,unknown>)=>void;readOnly?:boolean;usageKind?:'business'|'test'}
export function readCallResponse(response:Response,options?:{onEvent?:(event:CallActivity|Record<string,unknown>)=>void;ensureCurrent?:()=>void;signal?:AbortSignal;expectedNamespace?:string}):Promise<unknown>;

/** Returns only unchanged, canonical frozen display metadata born in this SDK module. null rejects an SDK carrier with no usable current proof; undefined means never SDK-owned. */
export function getSdkErrorMessage(error:unknown):Readonly<{namespace:string;key:string;params:Readonly<Record<string,string|number>>;fallback:string}>|null|undefined;
