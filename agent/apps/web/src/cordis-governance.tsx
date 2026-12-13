import {AssetModal} from '../../../packages/dsh-ui/react'
import {useEffect,useRef,useState,type CSSProperties} from 'react'
import {getAccount,getToken} from './auth'
import {PluginExplanation} from './plugin-governance'
import {MarketPackageInstall} from './market-package-install'
import {useGovernanceMessages,type GovernanceMessages} from './localization/useGovernanceMessages'
import {GOVERNANCE_BASE,governanceError} from './localization/governance.mjs'

type Request=(url:string,init?:RequestInit)=>Promise<any>
const fileUpdateFields = {
 catalog: 'assembly.file.catalog', plugin: 'assembly.file.plugin', base: 'assembly.file.base',
 path: 'assembly.file.path', before: 'assembly.file.before', after: 'assembly.file.after',
}
type FileUpdate = Record<keyof typeof fileUpdateFields,string>
const emptyFileUpdate: FileUpdate = {catalog:'',plugin:'',base:'',path:'',before:'',after:''}
const sha256 = /^[a-f0-9]{64}$/
function fileUpdateError(draft: FileUpdate) {
 if (![draft.catalog,draft.base,draft.before,draft.after].every(value=>sha256.test(value))) return 'assembly.file.invalidHash'
 if (!draft.plugin || draft.plugin.length>240) return 'assembly.file.invalidPlugin'
 if (!draft.path || draft.path.length>480 || draft.path.includes('\\') || draft.path.split('/').some(part=>!part || part==='.' || part==='..')) return 'assembly.file.invalidPath'
 if (draft.before===draft.after) return 'assembly.file.sameHash'
 return ''
}
type Observation={status:string;reason?:string}
type CordisNode={retired?:boolean;registration_id?:string|null;entry_id:string;parent_id:string|null;node_type:'group'|'plugin';module_name:string;label?:string;description?:string;technical_label?:string;label_source?:Record<string,unknown>;description_source?:Record<string,unknown>;explanation?:Parameters<typeof PluginExplanation>[0]['explanation'];explanation_source?:Record<string,unknown>;technical_layer?:string|null;assembly_role?:string|null;native_origin?:boolean;desired_enabled:boolean;effective_enabled:boolean;read_only_reason?:string|null;deployment?:{phase?:string;safe_code?:string|null;cleanup?:string};instance?:{instance_id:string;generation:number;state:string;raw_state:number;cordis_version:string}|null;observation:Observation;availability:{status:string;reason?:string;checked_at?:string|null};access:{status:string;mounted:boolean};dependencies:{service:string;required:boolean;provider_entry_id?:string|null;status:string;scope?:string}[];provides:{service:string;scope?:string}[];isolation:{service:string;scope:string}[]}
type Snapshot={schema_version:1;config_revision:string;runtime_id:string;observed_at:string;observation:Observation;nodes:CordisNode[];retirement_withdrawal_supported?:boolean}
type Preview={fileUpdate?:FileUpdate;target?:Pick<Submission,'entryId'|'instanceId'|'generation'>;preview_id:string;expected_revision:string;runtime_id:string;operation:string;changes:unknown;affected_consumers:unknown;reload:unknown;blocking_reasons:string[];expires_at:string;catalog?:{old_catalog_sha256:string;new_catalog_sha256:string;expires:number;staged_manifest_ids:string[];retained_disabled_unfixed_ids:string[]}}
type Submission={previewId:string;operation:string;runtimeId:string;revision:string;entryId?:string;instanceId?:string;generation?:number;catalogDigest?:string;submittedAt:string}
const submissionKey=(owner:string)=>'dsh:cordis-pending:'+owner
const pendingSubmission=(owner:string):Submission|undefined=>{
 try {
  const value=JSON.parse(localStorage.getItem(submissionKey(owner))||'null')
  if(value&&['previewId','operation','runtimeId','revision','submittedAt'].every(key=>typeof value[key]==='string'))return value
 } catch { /* Unavailable storage is handled before dispatch. */ }
}
const recordSubmission=(owner:string,value:Submission)=>{
 try{localStorage.setItem(submissionKey(owner),JSON.stringify(value));return true}catch{return false}
}
const finishSubmission=(owner:string,previewId:string)=>{
 if(pendingSubmission(owner)?.previewId!==previewId)return
 try{localStorage.removeItem(submissionKey(owner))}catch{}
}
export type CordisView={entryId?:string;layer:string;query:string;attention:boolean;nativeOnly?:boolean}
const base='/api/v1/plugin-governance/cordis'
const roles=[['assembly','assembly.role.assembly'],['models','assembly.role.models'],['session_data','assembly.role.session_data'],['tools','assembly.role.tools'],['security','assembly.role.security'],['coordination','assembly.role.coordination'],['entry_points','assembly.role.entry_points'],['professional_business','assembly.layer.professional_business'],['unclassified','assembly.layer.unclassified']] as const
const operationLabels:Record<string,string>={enable:'assembly.enable',disable:'assembly.disable',reload:'assembly.operation.reload',retire:'assembly.retirement',retire_and_withdraw:'assembly.operation.retireAndWithdraw',restore:'恢复退役',create:'assembly.newGroupName',move:'assembly.operation.move',isolate:'assembly.operation.isolate',remove:'assembly.operation.remove',catalog:'assembly.adopt'}
const usesProductSettings=(node:CordisNode)=>node.read_only_reason!=='official_profile_read_only'
const configurationLabel=(node:CordisNode)=>node.retired?'assembly.retired':!usesProductSettings(node)?'assembly.readOnly.official':node.desired_enabled===false?'assembly.fact.desiredOff':node.effective_enabled===false?'assembly.ineffective':'assembly.enable'
export const cordisNeedsAttention=(node:CordisNode)=>!node.retired&&(
 (usesProductSettings(node)&&node.desired_enabled===false)||node.effective_enabled===false||
 node.observation.status!=='fresh'||node.instance?.state!=='ACTIVE'||node.availability?.status==='unavailable'
)
const listContext=(node:CordisNode)=>{
 if(node.node_type==='group')return 'assembly.parentPath'
 if(node.retired)return 'assembly.retired'
 if(usesProductSettings(node)&&node.desired_enabled===false)return 'assembly.fact.desiredOff'
 if(node.effective_enabled===false)return 'assembly.ineffective'
 return node.availability?.status==='unavailable'?'assembly.fact.unavailable':''
}
const roleOf=(node:CordisNode)=>roles.find(([key])=>key===node.assembly_role)??roles[roles.length-1]
const isNative=(node:CordisNode)=>node.native_origin===true
const RoleTags=({node}:{node:CordisNode})=>{const [key,label]=roleOf(node);const {t}=useGovernanceMessages();return <span className="cordis-entry-tags"><span className={'cordis-role-tag role-'+key}>{t(label)}</span>{isNative(node)&&<span className="cordis-role-tag role-native_core" title={t('assembly.layer.native_core')} aria-label={t('assembly.layer.native_core')}>N</span>}</span>}
type Translate=GovernanceMessages['t']
const chinese:Translate=(key,params={})=>(GOVERNANCE_BASE[key]??key).replace(/{{\s*(\w+)\s*}}/g,(_,name)=>String(params[name]))
const stateNames:Record<string,string>={
 PENDING:'ui.waiting.for.dependencies',LOADING:'ui.loading',ACTIVE:'ui.loaded',FAILED:'ui.failed',
 UNLOADING:'ui.unloading',DISPOSED:'ui.unloaded',
}
const observationNames:Record<string,string>={
 no_instance:'ui.no.instance.yet',stale:'ui.observation.expired',disconnected:'ui.instance.disconnected',
}
function officialNameKey(node:CordisNode): string | null {
 if (node.registration_id || node.read_only_reason !== 'official_profile_read_only') return null
 const source = node.label_source
 if (!source) return null
 if (node.module_name === 'local-extension') {
  if (typeof source.source_sha256 !== 'string') return null
  if (node.entry_id === 'include:product-entry' && source.field === 'plugins/_runtime/native-agent/product-entry.mjs') return 'assembly.native.product-entry'
  if (node.entry_id === 'include:product-governance' && source.field === 'plugins/_runtime/cordis-bridge/governance.mjs') return 'assembly.native.product-governance'
  return null
 }
 if (source.field !== 'description' || typeof source.version !== 'string') return null
 if (node.module_name === 'cordis:include') {
  return source.package === '@deepseek-ai/cordis-plugin-include' ? 'assembly.native.cordis-include' : null
 }
 const match = /^(@deepseek-ai\/([a-z0-9-]+))(?:\/([a-z0-9-]+))?$/.exec(node.module_name)
 if (!match || source.package !== match[1] || (match[3] ? source.export !== './' + match[3] : source.export !== undefined)) return null
 return 'assembly.native.' + match[2] + (match[3] ? '.' + match[3] : '')
}

function nodeName(node:CordisNode,t:Translate=chinese): string {
 const key = officialNameKey(node)
 return key && Object.prototype.hasOwnProperty.call(GOVERNANCE_BASE, key) ? t(key) : node.label?.trim() || node.registration_id || node.technical_label || node.module_name || node.entry_id
}
export function cordisObservationLabel(observation?:Observation,instance?:CordisNode['instance'],t:Translate=chinese):string {
 if(observation?.status==='fresh'&&instance)return t(stateNames[instance.state]||'assembly.state.unknown')
 return t(observationNames[observation?.status||'']||'ui.runtime.status.unavailable')
}
export function cordisListLabel(node:CordisNode,t:Translate=chinese):string {
 return cordisObservationLabel(node.observation,node.instance,t)
}
export function filterCordisTree(nodes:CordisNode[],layer:string,query:string,attention=false,nativeOnly=false,t:Translate=chinese){
 const term=query.trim().toLocaleLowerCase(),byId=new Map(nodes.map(n=>[n.entry_id,n]))
 const matches=new Set(nodes.filter(n=>n.node_type==='plugin'&&(!attention||cordisNeedsAttention(n))&&(!nativeOnly||isNative(n))&&(layer==='all'||roleOf(n)[0]===layer)&&(!term||[nodeName(n,t),n.label,n.technical_label,n.module_name,n.entry_id,n.registration_id].filter(Boolean).join(' ').toLocaleLowerCase().includes(term))).map(n=>n.entry_id))
 if(!attention&&!nativeOnly&&layer==='all'&&!term)return {nodes,matches}
 const included=new Set(matches)
 for(const id of matches){let parent=byId.get(id)?.parent_id;const visited=new Set([id]);while(parent&&!visited.has(parent)){visited.add(parent);const node=byId.get(parent);if(!node)break;included.add(parent);parent=node.parent_id}}
 return {nodes:nodes.filter(n=>included.has(n.entry_id)),matches}
}
const stateTone=(node:CordisNode)=>node.observation.status!=='fresh'?'muted':node.instance?.state==='ACTIVE'?'ready':node.instance?.state==='FAILED'?'failed':['PENDING','LOADING','UNLOADING'].includes(node.instance?.state||'')?'pending':'muted'
const observationReason=(node:CordisNode,t:Translate)=>node.retired?t('assembly.observation.retired'):node.observation.status==='no_instance'
 ? !node.desired_enabled?t('assembly.observation.disabled'):!node.effective_enabled?t('assembly.observation.parentDisabled'):t('assembly.observation.notCreated')
 : node.observation.status==='stale'?t('assembly.observation.stale')
 : node.observation.status==='disconnected'?t('assembly.observation.disconnected'):t('assembly.observation.unavailable')
export function cordisNodeFacts(node:CordisNode,t:Translate=chinese):string[]{
 const desired=node.retired?t('assembly.fact.retired'):node.desired_enabled?t('assembly.fact.desiredOn'):t('assembly.fact.desiredOff')
 const instance=cordisObservationLabel(node.observation,node.instance,t)
 const availability=node.availability?.status==='available'?t('assembly.fact.available'):node.availability?.status==='unavailable'?t('assembly.fact.unavailable'):t('assembly.fact.unverified')
 const access=node.access?.status==='allowed'&&node.access.mounted?t('assembly.fact.mounted'):node.access?.status==='denied'?t('assembly.fact.denied'):t('assembly.fact.mountUnverified')
 return [desired,instance,availability,access]
}
const readOnlyReason=(reason:string,t:Translate)=>t(reason==='official_profile_read_only'?'assembly.readOnly.official':
 reason==='product_root_protected'?'assembly.readOnly.root':'assembly.readOnly.other')
const readable=(value:unknown)=>typeof value==='string'?value:JSON.stringify(value)??'—'
const errorText=(error:unknown)=>error instanceof Error?error.message:String(error)
const errorCodes=new Set([
 'catalog_revision_conflict',
 'approved_manifest_catalog_invalid',
 'catalog_unchanged',
 'catalog_preview_capacity',
 'trusted_catalog_binding_required',
 'plugin_retired',
 'plugin_not_retired',
 'retirement_requires_plugin_entry',
 'disabled_entry_cannot_reload',
 'reload_candidate_invalid',
 'configuration_revision_conflict',
 'runtime_changed_since_preview',
 'preview_missing_or_expired',
 'cordis_runtime_unavailable',
])
export const cordisErrorMessage=(error:unknown,t:Translate=chinese,resolve?:(value:unknown)=>string)=>{
 const message=errorText(error)
 const status=(error as {status?:number}|null)?.status
 if(status===401||status===403)return message
 const translated=resolve?.(error)
 if(translated&&translated!==message)return translated
 if(errorCodes.has(message)||Object.prototype.hasOwnProperty.call(GOVERNANCE_BASE,'assembly.error.'+message))return t('assembly.error.'+message)
 return message.includes('cordis_runtime_unavailable')||message==='Cordis运行时未连接'?
  t('assembly.error.cordis_runtime_unavailable'):message
}
export function CordisGovernance({request,initialRegistrationId,initialView,onViewChange,onBack,backLabel,productIds=[],onOpenPlugin,onOpenNetwork}:{request:Request;initialRegistrationId?:string;initialView?:CordisView;onViewChange?:(view:CordisView)=>void;onBack?:()=>void;backLabel?:string;productIds?:string[];onOpenPlugin?:(id:string)=>void;onOpenNetwork?:(id:string)=>void}){
 const {t,resolve,number,message}=useGovernanceMessages()
 const label=(key:string)=>t('assembly.label',{label:t(key)})
 const [snapshot,setSnapshot]=useState<Snapshot|null>(null),[snapshotOwner,setSnapshotOwner]=useState(''),[selected,setSelected]=useState<string|null>(initialView?.entryId??null),[preview,setPreview]=useState<Preview|null>(null),[previewOwner,setPreviewOwner]=useState('')
 const [groupName,setGroupName]=useState(''),[parentId,setParentId]=useState(''),[service,setService]=useState(''),[scope,setScope]=useState('')
 const [busy,setBusy]=useState(false),[error,setError]=useState<unknown>(''),[notice,setNotice]=useState(''),[uiOwner,setUiOwner]=useState(''),[refresh,setRefresh]=useState(0)
 const [layer,setLayer]=useState(initialView?.layer??'all'),[query,setQuery]=useState(initialView?.query??''),[attention,setAttention]=useState(initialView?.attention??false)
 const [nativeOnly,setNativeOnly]=useState(initialView?.nativeOnly??false)
 const [catalogBefore,setCatalogBefore]=useState(''),[catalogTarget,setCatalogTarget]=useState(''),[catalogSource,setCatalogSource]=useState('changed_workspace')
 const [fileUpdate,setFileUpdate]=useState<FileUpdate>(emptyFileUpdate)
 const identityNow=()=>`${getAccount()?.tenant_id||''}:${getAccount()?.id||''}:${getToken()}`
 const identity=identityNow()
 useEffect(()=>{setFileUpdate(emptyFileUpdate)},[identity])
 const account=getAccount()
 const submissionOwner=account?.tenant_id&&account.id?JSON.stringify([account.tenant_id,account.id]):''
 const [,bumpSubmission]=useState(0)
 useEffect(()=>{
  if(typeof window==='undefined'||!submissionOwner)return
  const changed=(event:StorageEvent)=>{if(event.key===submissionKey(submissionOwner)||event.key===null)bumpSubmission(v=>v+1)}
  window.addEventListener('storage',changed);return()=>window.removeEventListener('storage',changed)
 },[submissionOwner])
 const pending=submissionOwner?pendingSubmission(submissionOwner):undefined
 const mutationBlocked=busy||!submissionOwner||!!pending
 const visibleSnapshot=snapshotOwner===identity?snapshot:null
 const visiblePreview=previewOwner===identity?preview:null
 const visibleError=uiOwner===identity&&error?cordisErrorMessage(error,t,resolve):''
 const visibleNotice=uiOwner===identity&&notice?(Object.prototype.hasOwnProperty.call(GOVERNANCE_BASE,notice)?t(notice):notice):''
 const generation=useRef(0),operationAbort=useRef<AbortController|null>(null)
 const currentRequest=(owner:string,serial:number)=>owner===identityNow()&&generation.current===serial
 useEffect(()=>{
  const controller=new AbortController(),serial=++generation.current
  operationAbort.current?.abort()
  setSnapshot(null);setPreview(null);if(snapshotOwner!==identity){setError('');setNotice('')}setUiOwner(identity);setBusy(true)
  request(`${base}/snapshot`,{signal:controller.signal}).then(value=>{
   if(controller.signal.aborted||!currentRequest(identity,serial))return
   if(value?.schema_version!==1||!Array.isArray(value.nodes))throw governanceError('assembly.error.contract')
   setSnapshot(value);setSnapshotOwner(identity)
   setSelected(previous=>value.nodes.some((n:CordisNode)=>n.entry_id===previous)?previous:null)
  }).catch(e=>{if(!controller.signal.aborted&&currentRequest(identity,serial))setError(e)})
   .finally(()=>{if(!controller.signal.aborted&&currentRequest(identity,serial))setBusy(false)})
  return()=>{controller.abort();operationAbort.current?.abort();generation.current++}
 },[request,identity,refresh])
 const nodes=visibleSnapshot?.nodes||[]
 const visibleTree=filterCordisTree(nodes,layer,query,attention,nativeOnly,t)
 const located=initialRegistrationId?nodes.filter(node=>node.registration_id===initialRegistrationId):[]
 const registrationHandled=useRef('')
 useEffect(()=>{
  if(!visibleSnapshot||!initialRegistrationId)return
  const key=JSON.stringify([identity,initialRegistrationId])
  if(registrationHandled.current===key)return
  registrationHandled.current=key
  const matches=visibleSnapshot.nodes.filter(node=>node.registration_id===initialRegistrationId)
  setSelected(matches.some(node=>node.entry_id===initialView?.entryId)?initialView!.entryId!:matches.length===1?matches[0].entry_id:null);setPreview(null)
 },[visibleSnapshot,initialRegistrationId,identity])
 useEffect(()=>{if(visibleSnapshot)onViewChange?.({entryId:selected??undefined,query,layer,attention,nativeOnly})},[identity,visibleSnapshot,selected,query,layer,attention,nativeOnly])
 const treeRef=useRef<HTMLDivElement|null>(null)
 useEffect(()=>{const tree=treeRef.current;if(!tree||!selected)return;const locate=()=>{const button=Array.from(tree.querySelectorAll<HTMLButtonElement>('button')).find(item=>item.dataset.entryId===selected);if(button){tree.scrollTop=button.offsetTop-(tree.clientHeight-button.offsetHeight)/2;button.scrollIntoView({block:'nearest',inline:'nearest'})}};locate();if(typeof ResizeObserver==='undefined')return;const observer=new ResizeObserver(locate);observer.observe(tree);return()=>observer.disconnect()},[selected,visibleSnapshot,layer,query]);
 const current=visibleTree.nodes.find(node=>node.entry_id===selected)
 const providerReturn=useRef<{id:string;query:string;layer:string;attention:boolean;nativeOnly:boolean}|null>(null)
 const openProvider=(id:string)=>{
  if(!current||!nodes.some(node=>node.entry_id===id))return
  providerReturn.current??={id:current.entry_id,query,layer,attention,nativeOnly}
  setQuery('');setLayer('all');setAttention(false);setNativeOnly(false);setSelected(id);setPreview(null)
 }
 const backToConsumer=()=>{
  const from=providerReturn.current;providerReturn.current=null
  if(!from)return
  setQuery(from.query);setLayer(from.layer);setAttention(from.attention);setNativeOnly(from.nativeOnly);setSelected(nodes.some(node=>node.entry_id===from.id)?from.id:null);setPreview(null)
 }
 useEffect(()=>{providerReturn.current=null},[identity])

 const rootEntry=nodes.find(node=>node.node_type==='group'&&node.read_only_reason==='product_root_protected')
 const targetParent=parentId||rootEntry?.entry_id||''
 const reloadUnavailable=current&&(current.retired===true||current.desired_enabled!==true||current.effective_enabled!==true)
 const reloadReason=current?.retired===true?'assembly.reload.retired':current?.desired_enabled!==true?'assembly.reload.disabled':'assembly.reload.ineffective'
 const depth=(node:CordisNode)=>{let count=0,at=node,seen=new Set([node.entry_id]);while(at.parent_id){const parent=nodes.find(item=>item.entry_id===at.parent_id);if(!parent||seen.has(parent.entry_id))break;seen.add(parent.entry_id);count++;at=parent}return Math.min(count,6)}
 const requestPreview=async(operation:string,group=false,extra:Record<string,unknown>={})=>{
  if(!visibleSnapshot||mutationBlocked||pendingSubmission(submissionOwner)||(operation!=='create'&&!current))return
  if(operation==='reload'&&reloadUnavailable){setError(message(reloadReason));setUiOwner(identity);return}
  const owner=identity,serial=++generation.current,controller=new AbortController()
  operationAbort.current?.abort();operationAbort.current=controller
  setBusy(true);setError('');setNotice('');setPreview(null);setUiOwner(owner)
  try{
   const result=await request(`${base}/${group?'groups':'entries'}/preview`,{method:'POST',headers:{'Content-Type':'application/json'},signal:controller.signal,body:JSON.stringify({expected_revision:visibleSnapshot.config_revision,operation,...(operation==='create'?{}:{entry_id:current?.entry_id}),...extra})}) as Preview
   if(currentRequest(owner,serial)&&!controller.signal.aborted){setPreview({...result,target:operation==='create'?undefined:{entryId:current?.entry_id,instanceId:current?.instance?.instance_id,generation:current?.instance?.generation}});setPreviewOwner(owner)}
  }catch(e){if(currentRequest(owner,serial)&&!controller.signal.aborted)setError(e)}
  finally{if(currentRequest(owner,serial)&&!controller.signal.aborted)setBusy(false)}
 }
 const requestCatalogPreview=async(file?:FileUpdate)=>{
  if(!visibleSnapshot||mutationBlocked||pendingSubmission(submissionOwner))return
  const before=file?.catalog??catalogBefore.trim(),target=file?.catalog??catalogTarget.trim()
  const validation=file?fileUpdateError(file):
   !sha256.test(before)||!sha256.test(target)||before===target?'assembly.error.catalogDigest':''
  if(validation){setError(message(validation));setUiOwner(identity);return}
  const body={expected_catalog_sha256:before,target_catalog_sha256:target,existing_package_source:file?'current_fixed_ui':catalogSource,
   ...(file?{ui_updates:{[file.plugin]:{base_package_digest:file.base,files:{[file.path]:{before_sha256:file.before,sha256:file.after}}}}}:{})}
  const owner=identity,serial=++generation.current,controller=new AbortController()
  operationAbort.current?.abort();operationAbort.current=controller
  setBusy(true);setError('');setNotice('');setPreview(null);setUiOwner(owner)
  try{
   const result=await request(`${base}/catalog/preview`,{method:'POST',headers:{'Content-Type':'application/json'},signal:controller.signal,body:JSON.stringify(body)})
   if(!currentRequest(owner,serial)||controller.signal.aborted)return
   const ids=(value:unknown):value is string[]=>Array.isArray(value)&&value.every(id=>typeof id==='string')
   if(typeof result?.preview_id!=='string'||result.config_revision!==visibleSnapshot.config_revision||result.runtime_id!==visibleSnapshot.runtime_id||result.old_catalog_sha256!==before||result.new_catalog_sha256!==target||!Number.isFinite(result.expires)||!ids(result.changed)||!ids(result.affected)||!ids(result.staged_manifest_ids)||!ids(result.retained_disabled_unfixed_ids))throw governanceError('assembly.error.catalogResponse')
   if(file&&(result.changed.length!==1||result.changed[0]!==file.plugin))throw governanceError('assembly.error.fileMismatch')
   setPreview({preview_id:result.preview_id,expected_revision:result.config_revision,runtime_id:result.runtime_id,operation:'catalog',fileUpdate:file,changes:result.changed,affected_consumers:result.affected,reload:result.staged_manifest_ids,blocking_reasons:[],expires_at:new Date(result.expires).toLocaleString(),catalog:{old_catalog_sha256:before,new_catalog_sha256:target,expires:result.expires,staged_manifest_ids:result.staged_manifest_ids,retained_disabled_unfixed_ids:result.retained_disabled_unfixed_ids}});setPreviewOwner(owner)
  }catch(e){if(currentRequest(owner,serial)&&!controller.signal.aborted)setError(e)}
  finally{if(currentRequest(owner,serial)&&!controller.signal.aborted)setBusy(false)}
 }
 const resolveSubmission=async(withdraw=false)=>{
  const original=pendingSubmission(submissionOwner)
  if(busy||!original)return
  if(withdraw&&(!visibleSnapshot||visibleSnapshot.observation.status!=='fresh')){setError(message('assembly.error.refreshToWithdraw'));setUiOwner(identity);return}
  const owner=identity,serial=++generation.current,controller=new AbortController()
  operationAbort.current?.abort();operationAbort.current=controller
  setBusy(true);setError('');setNotice('');setUiOwner(owner)
  try{
   const body={preview_id:original.previewId,original_revision:original.revision,operation:original.operation,
    ...(original.entryId?{entry_id:original.entryId}:{}),...(original.catalogDigest?{catalog_sha256:original.catalogDigest}:{}),
    ...(withdraw?{expected_revision:visibleSnapshot!.config_revision,runtime_id:visibleSnapshot!.runtime_id}:{})}
   const result=await request(`${base}/submissions/${withdraw?'withdraw':'status'}`,{method:'POST',headers:{'Content-Type':'application/json'},signal:controller.signal,body:JSON.stringify(body)})
   if(!currentRequest(owner,serial)||controller.signal.aborted)return
   if(result?.schema_version!==1||typeof result.preview_id!=='string'||result.preview_id.replace(/-/g,'').toLowerCase()!==original.previewId.replace(/-/g,'').toLowerCase()||!['unknown','applied','withdrawn'].includes(result.status))throw governanceError('assembly.error.replyMismatch')
   if(result.status==='applied'||result.status==='withdrawn'){
    finishSubmission(submissionOwner,original.previewId);bumpSubmission(v=>v+1)
    setNotice(result.status==='applied'?'assembly.notice.originalApplied':'assembly.notice.originalWithdrawn')
    setRefresh(v=>v+1)
   }else setNotice('assembly.notice.originalStillUnknown')
  }catch(e){if(currentRequest(owner,serial)&&!controller.signal.aborted)setError(e)}
  finally{if(currentRequest(owner,serial)&&!controller.signal.aborted)setBusy(false)}
 }
 const apply=async()=>{
  if(!visiblePreview||mutationBlocked||pendingSubmission(submissionOwner)||visiblePreview.blocking_reasons?.length)return
  if(!visibleSnapshot||visiblePreview.expected_revision!==visibleSnapshot.config_revision||visiblePreview.runtime_id!==visibleSnapshot.runtime_id||(Number.isFinite(Date.parse(visiblePreview.expires_at))&&Date.parse(visiblePreview.expires_at)<=Date.now())){setPreview(null);setError(message('assembly.error.previewExpired'));setUiOwner(identity);return}
  if(!recordSubmission(submissionOwner,{previewId:visiblePreview.preview_id,operation:visiblePreview.operation,runtimeId:visiblePreview.runtime_id,revision:visiblePreview.expected_revision,...visiblePreview.target,catalogDigest:visiblePreview.catalog?.new_catalog_sha256,submittedAt:new Date().toISOString()})){setError(message('assembly.error.storage'));setUiOwner(identity);return}
  const owner=identity,serial=++generation.current,controller=new AbortController()
  operationAbort.current?.abort();operationAbort.current=controller
  setBusy(true);setError('');setNotice('');setUiOwner(owner)
  try{
   const target=visiblePreview.catalog?'catalog':['create','move','isolate','remove'].includes(visiblePreview.operation)?'groups':'entries'
   const result=await request(`${base}/${target}/apply`,{method:'POST',headers:{'Content-Type':'application/json'},signal:controller.signal,body:JSON.stringify({preview_id:visiblePreview.preview_id,expected_revision:visiblePreview.expected_revision})})
   const application=result?.application
   if(application==='applied'||application==='failed')finishSubmission(submissionOwner,visiblePreview.preview_id)
   if(!currentRequest(owner,serial)||controller.signal.aborted)return
   setPreview(null)
   setNotice(application==='applied'?(visiblePreview.fileUpdate?'assembly.notice.fileApplied':visiblePreview.catalog?'assembly.notice.catalogApplied':visiblePreview.operation==='reload'?'assembly.notice.reloadApplied':'assembly.notice.configApplied'):application==='failed'?result?.reason?cordisErrorMessage(new Error(result.reason),t,resolve):'assembly.notice.failed':'assembly.notice.checkOriginal')
   setRefresh(v=>v+1)
  }catch(e){if(visiblePreview.operation==='retire_and_withdraw'&&(e as {status?:number})?.status===409)finishSubmission(submissionOwner,visiblePreview.preview_id);if(currentRequest(owner,serial)&&!controller.signal.aborted){setError(e);setPreview(null);setRefresh(v=>v+1)}}
  finally{if(currentRequest(owner,serial)&&!controller.signal.aborted)setBusy(false)}
 }
 return <section className="pg-governance cordis-governance"><div className="pg-heading"><div>{onBack&&<button type="button" className="btn sm" onClick={onBack}>{backLabel||t('assembly.backToPlugin')}</button>}<h3>{initialRegistrationId?t('assembly.titleScoped'):t('assembly.title')}</h3><p>{initialRegistrationId?t('assembly.introScoped'):t('assembly.intro')}</p></div><div className="pg-actions"><button className="btn" disabled={busy} onClick={()=>{setError('');setNotice('');setRefresh(v=>v+1)}}>{t('assembly.refresh')}</button>{!initialRegistrationId&&account?.permissions?.includes('platform:admin')&&<MarketPackageInstall key={identity} owner={`${account.tenant_id||''}:${account.id||''}`} request={request} disabled={mutationBlocked} onInstalled={id=>{setQuery(id);setLayer('all');setAttention(false);setNativeOnly(false);setRefresh(v=>v+1)}}/>}</div></div>
 <p className="muted">{t('assembly.reloadGuide')}</p>
 {visibleError&&<p role="alert" className="asset-notice asset-error">{visibleError}</p>}{visibleNotice&&<p role="status" className="pg-notice">{visibleNotice}</p>}
 {pending&&<aside className="pg-panel" aria-label={t('assembly.pending.title')}><p role="status">{busy&&visiblePreview?t('assembly.pending.submitting'):t('assembly.pending.unresolved')}</p><details><summary>{t('assembly.pending.inspect')}</summary><p>{operationLabels[pending.operation]?t(operationLabels[pending.operation]):pending.operation} · {pending.entryId||pending.catalogDigest||t('assembly.pending.createGroup')} · {pending.submittedAt}</p><p>预览号：{pending.previewId} · 运行实例：{pending.runtimeId} · 配置修订：{pending.revision}</p>{pending.instanceId&&<p>插件实例：{pending.instanceId} · {label('assembly.generation')}{pending.generation??t('ui.not.provided')}</p>}</details><div className="pg-actions"><button className="btn" disabled={busy} onClick={()=>void resolveSubmission()}>{t('assembly.pending.readBack')}</button><button className="btn" disabled={busy||visibleSnapshot?.observation.status!=='fresh'} onClick={()=>void resolveSubmission(true)}>{t('assembly.pending.withdraw')}</button></div><p className="muted">{t('assembly.pending.withdrawHint')}</p></aside>}
 {!visibleSnapshot?<p role="status">{busy?t('assembly.loading'):t('assembly.unavailable')}</p>:<><details className="cordis-runtime-meta"><summary>{visibleSnapshot.observation.status==='fresh'?t('assembly.snapshot'):cordisObservationLabel(visibleSnapshot.observation,undefined,t)} · {t('assembly.runtimeAndConfig')}</summary><p>{t('assembly.runtime')} {visibleSnapshot.runtime_id}</p><p>{t('assembly.configuration')} r{visibleSnapshot.config_revision}</p><p>{t('assembly.observedTime')} {visibleSnapshot.observed_at} · {t('assembly.technicalReason')} {visibleSnapshot.observation.reason||t('assembly.none')}</p></details><div className="pg-columns"><div className="pg-panel">
 <div className="cordis-tree-tools"><label>{t('assembly.search')}<input className="cfg-input" value={query} onChange={e=>setQuery(e.target.value)} placeholder={t('assembly.searchHint')}/></label><button type="button" className="btn sm" aria-pressed={attention} onClick={()=>setAttention(value=>!value)}>{t('assembly.filterAttention')}</button> <button type="button" className="btn sm" aria-pressed={nativeOnly} onClick={()=>setNativeOnly(value=>!value)}>{t('assembly.filterNative')}</button><div className="cordis-role-filters" role="group" aria-label={t('assembly.roleFilter')}>{[['all','assembly.layer.all'],...roles].map(([key,label])=><button type="button" key={key} className={'cordis-role-tag role-'+key} aria-pressed={layer===key} onClick={()=>setLayer(key)}>{t(label)}</button>)}</div></div>
 <p className="muted">{t('assembly.matchCount',{count:number(visibleTree.matches.size)})}</p>{initialRegistrationId&&<p role="status">{located.length===1?t('assembly.located'):located.length>1?t('assembly.locatedMultiple',{count:number(located.length)}):t('assembly.locatedMissing')}</p>}
 <div className="cordis-tree" ref={treeRef}>{visibleTree.nodes.map(node=><button data-entry-id={node.entry_id} key={node.entry_id} className="btn cordis-tree-entry" style={{'--cordis-indent':`${12+depth(node)*18}px`} as CSSProperties} aria-pressed={selected===node.entry_id} disabled={busy} onClick={()=>{setSelected(node.entry_id);setPreview(null)}}><span className="cordis-entry-body"><span>{node.node_type==='group'?'▸ ':'◇ '}{nodeName(node,t)}</span><small className="cordis-entry-state"><span className={'cordis-state is-'+stateTone(node)}>{cordisListLabel(node,t)}</span>{listContext(node)&&<span>{t(listContext(node))}</span>}</small></span>{node.node_type==='plugin'&&<RoleTags node={node}/>}</button>)}</div>{!visibleTree.nodes.length&&<p>{nodes.length?t('assembly.noMatches'):t('assembly.empty')}</p>}
 </div><div className="pg-panel">{providerReturn.current&&<button type="button" className="btn sm" onClick={backToConsumer}>{t('assembly.backToConsumer')}</button>}{current?<><h4>{nodeName(current,t)}</h4><p className="muted">{current.description||(current.node_type==='group'?t('assembly.keepHierarchy'):t('assembly.noPurpose'))} · {current.node_type==='group'?t('assembly.runtimeGroup'):t('assembly.pluginEntry')}</p><div className="cordis-summary" role="status"><span className={'cordis-state is-'+stateTone(current)}>{cordisListLabel(current,t)}</span><p>{label('assembly.configuration')}{t(configurationLabel(current))}</p></div>{current.observation.status!=='fresh'&&<p role="status">{observationReason(current,t)}</p>}{current.read_only_reason&&<p role="status">{readOnlyReason(current.read_only_reason,t)}</p>}{current.registration_id&&onOpenPlugin&&productIds.includes(current.registration_id)&&<button className="btn" onClick={()=>onOpenPlugin(current.registration_id!)}>{t('assembly.openPlugin')}</button>}<>{onOpenNetwork&&<button className="btn" onClick={()=>onOpenNetwork(current.entry_id)}>{t('assembly.openWiring')}</button>}</><details className="cordis-governance-facts"><summary>{t('assembly.registryDetails')}</summary><p>{label('assembly.registration')}{current.registration_id||t('assembly.registrationMissing')}</p><p>{label('assembly.requirements')}{t('assembly.count',{count:number(current.dependencies.length)})} · {label('assembly.providedServices')}{t('assembly.count',{count:number(current.provides.length)})}。{t('assembly.catalogInPlugin')}</p><p>{label('assembly.retirement')}{typeof current.retired==='boolean'?(current.retired?t('assembly.retired'):t('assembly.notRetired')):t('assembly.retirementUnknown')}</p><p>{t('assembly.retirementDetails')}</p></details><PluginExplanation description={current.description} explanation={current.explanation}/><details className="cordis-runtime-meta"><summary>{t('assembly.technicalDetails')}</summary><p>{label('assembly.originalTechnicalName')}{current.technical_label||t('ui.not.provided')}</p><p>{label('assembly.nameSource')}{readable(current.label_source||current.description_source||t('ui.not.provided'))}</p><p>{label('assembly.descriptionSource')}{readable(current.explanation_source||t('ui.not.provided'))}</p><p>{label('assembly.entry')}{current.entry_id}</p><p>{label('assembly.module')}{current.module_name}</p><p>{label('assembly.readOnlyReason')}{current.read_only_reason||t('assembly.none')}</p><p>{label('assembly.observation')}{current.observation.status} · {current.observation.reason||t('assembly.none')}</p><p>{label('assembly.registrationId')}{current.registration_id||t('ui.not.provided')}</p><p>{label('ui.actual.configuration.effect')}{current.effective_enabled?t('assembly.true'):t('assembly.false')}</p><p>{label('assembly.availability')}{current.availability?.status==='available'?t('assembly.available'):current.availability?.status==='unavailable'?t('assembly.notAvailable'):t('assembly.notVerified')} · {label('assembly.personalAccess')}{current.access?.status==='allowed'?t('assembly.allowed'):current.access?.status==='denied'?t('assembly.denied'):t('assembly.notVerified')}</p><p>{label('assembly.instance')}{current.instance?.instance_id||t('assembly.instanceMissing')} · 代次 {current.instance?.generation??t('ui.not.provided')}</p><p>{label('assembly.rawState')}{current.instance?.raw_state??t('ui.not.provided')} · Cordis {current.instance?.cordis_version||t('assembly.versionMissing')}</p></details><details><summary>{t('assembly.wiring')}</summary>{current.dependencies.map(d=><p key={`${d.service}:${d.provider_entry_id||''}`}>{d.service} · {d.status} · {d.scope||t('assembly.scopeMissing')} · {d.provider_entry_id&&d.provider_entry_id!==current.entry_id&&nodes.some(node=>node.entry_id===d.provider_entry_id)?<button type="button" className="pg-link" onClick={()=>openProvider(d.provider_entry_id!)}>{t('assembly.openProvider')}</button>:d.provider_entry_id?t('assembly.providerMissing'):t('assembly.notBound')}</p>)}{current.provides.map(p=><p key={`provide:${p.service}`}>提供 {p.service} · {p.scope||t('assembly.scopeMissing')}</p>)}{current.isolation.map(i=><p key={`isolation:${i.service}`}>隔离 {i.service} · {i.scope}</p>)}</details><div className="pg-actions"><button className="btn" disabled={mutationBlocked||!!current.read_only_reason||current.retired===true} onClick={()=>void requestPreview(current.desired_enabled?'disable':'enable')}>{current.desired_enabled?t('assembly.disable'):t('assembly.enable')}</button><button className="btn" disabled={mutationBlocked||!!current.read_only_reason||!!reloadUnavailable} title={reloadUnavailable?t(reloadReason):undefined} onClick={()=>void requestPreview('reload')}>{t('assembly.operation.reload')}</button>{visibleSnapshot.retirement_withdrawal_supported&&current.node_type==='plugin'&&!!current.registration_id&&typeof current.retired==='boolean'&&<button className="btn" disabled={mutationBlocked||!!current.read_only_reason} onClick={()=>void requestPreview('retire_and_withdraw')}>{current.retired?t('assembly.operation.withdraw'):t('assembly.retirement')}</button>}{current.node_type==='plugin'&&current.retired===true&&<button className="btn" disabled={mutationBlocked||!!current.read_only_reason} onClick={()=>void requestPreview('restore')}>{t('assembly.operation.restore')}</button>}{current.node_type==='group'&&<button className="btn" disabled={mutationBlocked||!!current.read_only_reason} onClick={()=>void requestPreview('remove',true)}>{t('assembly.previewRemoveGroup')}</button>}</div>{reloadUnavailable&&<p role="status" className="muted">{t(reloadReason)}</p>}</>:<p>{t('assembly.pickEntry')}</p>}</div></div></>}
 {visibleSnapshot&&!initialRegistrationId&&<details className="pg-panel"><summary>{t('assembly.adopt')}</summary><p>{t('assembly.adoptGuide')}</p><label>{t('assembly.currentDigest')}<input className="cfg-input" value={catalogBefore} maxLength={64} disabled={busy} onChange={e=>{setCatalogBefore(e.target.value);setPreview(null)}}/></label><label>{t('assembly.targetDigest')}<input className="cfg-input" value={catalogTarget} maxLength={64} disabled={busy} onChange={e=>{setCatalogTarget(e.target.value);setPreview(null)}}/></label><label>{t('assembly.codeSource')}<select className="cfg-select" value={catalogSource} disabled={busy} onChange={e=>{setCatalogSource(e.target.value);setPreview(null)}}><option value="changed_workspace">{t('assembly.workspacePackage')}</option><option value="current_fixed">{t('assembly.currentPackage')}</option></select></label><p className="muted">{t('assembly.packageGuide')}</p><button className="btn" disabled={mutationBlocked||!catalogBefore.trim()||!catalogTarget.trim()} onClick={()=>void requestCatalogPreview()}>{t('assembly.previewAdopt')}</button></details>}
 {visibleSnapshot&&!initialRegistrationId&&<details className="pg-panel">
  <summary>{t('assembly.updateFile')}</summary>
  <p className="muted">{t('assembly.updateFileHint')}</p>
  {(Object.keys(fileUpdateFields) as (keyof FileUpdate)[]).map(key=><label key={key}>{t(fileUpdateFields[key])}
   <input className="cfg-input" value={fileUpdate[key]} disabled={busy} spellCheck={false}
    maxLength={key==='path'?480:key==='plugin'?240:64} placeholder={key==='path'?t('assembly.updateFilePlaceholder'):undefined}
    onChange={e=>{setFileUpdate({...fileUpdate,[key]:e.target.value.trim()});setPreview(null)}}/>
  </label>)}
  <button className="btn" disabled={mutationBlocked||Object.values(fileUpdate).some(value=>!value)} onClick={()=>void requestCatalogPreview(fileUpdate)}>{t('assembly.previewFile')}</button>
 </details>}
 {visibleSnapshot&&!initialRegistrationId&&<article className="pg-panel" aria-label={t('assembly.groupManagement')}><h4>{t('assembly.groupAdjustment')}</h4><p className="muted">{t('assembly.groupGuide')}</p><label>{t('assembly.newGroupName')}<input className="cfg-input" value={groupName} maxLength={80} onChange={e=>setGroupName(e.target.value)}/></label><label>{t('assembly.parentGroup')}<select className="cfg-select" value={parentId} onChange={e=>setParentId(e.target.value)}><option value="">{rootEntry?t('assembly.root'):t('assembly.pickParent')}</option>{nodes.filter(n=>n.node_type==='group'&&!n.read_only_reason).map(n=><option key={n.entry_id} value={n.entry_id}>{nodeName(n)}</option>)}</select></label><button className="btn" disabled={mutationBlocked||!groupName.trim()} onClick={()=>void requestPreview('create',true,{name:groupName.trim(),...(parentId?{parent_id:parentId}:{})})}>{t('assembly.previewCreateGroup')}</button>{current&&<><div className="pg-actions"><button className="btn" disabled={mutationBlocked||!!current.read_only_reason||!targetParent||targetParent===current.entry_id} onClick={()=>void requestPreview('move',true,{parent_id:targetParent})}>{t('assembly.previewMove')}</button></div><label>{t('assembly.isolatedService')}<input className="cfg-input" value={service} onChange={e=>setService(e.target.value)}/></label><label>{t('assembly.independentScope')}<input className="cfg-input" value={scope} onChange={e=>setScope(e.target.value)}/></label><button className="btn" disabled={mutationBlocked||!!current.read_only_reason||!service.trim()||!scope.trim()} onClick={()=>void requestPreview('isolate',true,{service:service.trim(),scope:scope.trim()})}>{t('assembly.previewIsolation')}</button></>}</article>}
 {visiblePreview&&<AssetModal title={visiblePreview.fileUpdate?t('assembly.confirmFile'):t('assembly.confirmOperation',{operation:t(operationLabels[visiblePreview.operation]||'assembly.operation.generic')})} onClose={()=>{if(!busy)setPreview(null)}}><div aria-label={t('assembly.preview')}>{visiblePreview.fileUpdate&&<div className="cordis-runtime-meta" style={{overflowWrap:'anywhere'}}>
   <p>{visiblePreview.fileUpdate.plugin} · {visiblePreview.fileUpdate.path}</p>
   <p>{t('assembly.file.before')} {visiblePreview.fileUpdate.before}</p><p>{t('assembly.file.after')} {visiblePreview.fileUpdate.after}</p>
  </div>}{visiblePreview.catalog&&<><p className="cordis-runtime-meta">当前目录 {visiblePreview.catalog.old_catalog_sha256}</p><p className="cordis-runtime-meta">目标目录 {visiblePreview.catalog.new_catalog_sha256}</p><p>{label('assembly.disabledUnfixed')}{readable(visiblePreview.catalog.retained_disabled_unfixed_ids)}</p></>}{['retire_and_withdraw','restore'].includes(visiblePreview.operation)&&<p>{visiblePreview.operation==='retire_and_withdraw'?t('assembly.withdrawImpact'):t('assembly.restoreImpact')}</p>}<p>运行实例 {visiblePreview.runtime_id} · 配置 r{visiblePreview.expected_revision} · 有效至 {visiblePreview.expires_at}</p><p>{label('assembly.changes')}{readable(visiblePreview.changes)}</p>{visiblePreview.operation==='retire_and_withdraw'?<div>仍有关联的调用方：{Array.isArray(visiblePreview.affected_consumers)&&visiblePreview.affected_consumers.length?<ul>{visiblePreview.affected_consumers.map(row=>{const node=nodes.find(item=>item.entry_id===row.entry_id);return <li key={row.entry_id}>{node?nodeName(node,t):row.label||row.registration_id||row.entry_id}</li>})}</ul>:t('assembly.none')}</div>:<p>{label('assembly.affectedCallers')}{readable(visiblePreview.affected_consumers)}</p>}<p>{label('assembly.reloadImpact')}{readable(visiblePreview.reload)}</p>{visiblePreview.blocking_reasons?.length>0&&<p role="alert">阻止原因：{visiblePreview.blocking_reasons.map(code=>cordisErrorMessage(new Error(code))).join('；')}</p>}<div className="pg-actions"><button className="btn" disabled={busy} onClick={()=>setPreview(null)}>{t('assembly.cancel')}</button><button className="btn primary" disabled={mutationBlocked||!!visiblePreview.blocking_reasons?.length} onClick={()=>void apply()}>{t('assembly.apply')}</button></div></div></AssetModal>}
 </section>
}
