/** Common metadata and existing display truth; no plugin-specific execution. */
import {useContext,useEffect,useState,type ReactNode} from 'react'
import {getAccount,getToken,hasPermission} from './auth'
import {PLUGIN_DISPLAY_CHANGED,type DisplayFlag} from './plugin-display'
import {readWorkbenchUsage,WORKBENCH_USAGE_LABELS,type WorkbenchUsage} from './workbench-usage'
import type {GovernanceRequest} from './plugin-governance'
import {ManageActionsContext} from './plugin-governance'
import {PluginUseEntries} from './plugin-use-entries'
import {governanceCategoryValue} from './asset-ui-model'
import {governanceError,governanceFailure,type GovernanceDisplay} from './localization/governance.mjs'
import {useGovernanceMessages} from './localization/useGovernanceMessages'
type Props={plugin:any;metadataId:string;categories:string[];request:GovernanceRequest;onSaved:()=>Promise<unknown>;onDirtyChange?:(dirty:boolean)=>void;renderIcons:(value:string,save:(icon:string)=>void,disabled?:boolean)=>ReactNode;actions?:ReactNode;assetUsage?:ReactNode;assetVersions?:ReactNode;focus?:string}
export function PluginGovernanceManagement({plugin:p,metadataId,categories,request,onSaved,onDirtyChange,renderIcons,actions,assetUsage,assetVersions,focus}:Props){
 const setManageActions=useContext(ManageActionsContext);
 const {t,message,resolve}=useGovernanceMessages();
 const discardLabel=t('ui.discard.changes');
 const initial=()=>({name:p.name||'',category:p.category||'',tags:String((p.tags||[]).join('，')),description:p.description||'',icon:p.icon||'box'});
 const [saved,setSaved]=useState(initial),[draft,setDraft]=useState(initial),[busy,setBusy]=useState(false),[error,setError]=useState<{value:GovernanceDisplay;nameSaved?:boolean}|null>(null),[notice,setNotice]=useState<GovernanceDisplay>(''),[mount,setMount]=useState<boolean|null>(null);
 const saveBasicLabel=t(busy?'ui.saving':'manage.saveBasic');
 const [catalogResource,setCatalogResource]=useState<any>(null);
 const resourceId=catalogResource?.id||p.resource_id||(p.kind==='resource'?metadataId:'');
 const mountKind=resourceId?'resource':p.kind;
 const canRegister=hasPermission('platform:admin')&&(p.governance?.callable_by_session===true||(p.governance?.standalone===true&&p.governance?.has_front===true))&&!!(p.hosted_plugin_id||p.interface_mode)&&p.interface_mode!=='config_only';
 const canEditMeta=hasPermission('platform:admin');
 const [display,setDisplay]=useState<any>(null),[displayDraft,setDisplayDraft]=useState<Record<DisplayFlag,boolean>|null>(null);
 const [workbenchUsageDraft,setWorkbenchUsageDraft]=useState<WorkbenchUsage|null>(null);
 const displayDirty=!!display&&(JSON.stringify(displayDraft)!==JSON.stringify(display.flags)||workbenchUsageDraft!==readWorkbenchUsage(display.workbench_usage));
 const dirty=JSON.stringify(draft)!==JSON.stringify(saved),owner=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id]);
 useEffect(()=>{setSaved(initial());setDraft(initial())},[p.name,p.category,p.description,p.icon,JSON.stringify(p.tags)]);
 useEffect(()=>{onDirtyChange?.(dirty||displayDirty);return()=>onDirtyChange?.(false)},[dirty,displayDirty]);
 useEffect(()=>{setManageActions(canEditMeta?<div className="pg-actions"><button className="btn" disabled={!dirty||busy} onClick={()=>{setDraft({...saved});setNotice('');setError(null)}}>{discardLabel}</button><button className="btn primary" disabled={!dirty||busy} onClick={()=>void save()}>{saveBasicLabel}</button></div>:null);return()=>setManageActions(null)},[dirty,busy,saved,draft,setManageActions,canEditMeta,discardLabel,saveBasicLabel]);
 useEffect(()=>{const current=owner();let alive=true;setMount(null);setCatalogResource(null);setDisplay(null);setDisplayDraft(null);setWorkbenchUsageDraft(null);request('/api/v1/plugin-governance/assets/'+encodeURIComponent(metadataId)+'/display').then(v=>{if(alive&&current===owner()){setDisplay(v);setDisplayDraft({...v.flags});setWorkbenchUsageDraft(readWorkbenchUsage(v.workbench_usage))}}).catch(e=>{if(alive&&current===owner())setError({value:governanceFailure(e,'manage.displayReadFailed')})});if((p.kind==='capability'||(p.kind==='resource'&&!p.resource_id)))request('/api/v1/me/asset-mounts').then(v=>{if(alive&&current===owner())setMount(v.mounted.some((r:any)=>r.asset_id===metadataId&&r.asset_type===p.kind))}).catch(()=>{});const change=()=>{if(current!==owner()){alive=false;setMount(null);setCatalogResource(null);setDisplay(null);setDisplayDraft(null);setWorkbenchUsageDraft(null);setBusy(false);setDraft(initial());setNotice('');setError({value:message('manage.identityChanged')})}};window.addEventListener('storage',change);return()=>{alive=false;window.removeEventListener('storage',change)}},[metadataId,p.resource_id]);
 async function refreshDisplay(){const current=owner();try{const result=await request('/api/v1/plugin-governance/assets/'+encodeURIComponent(metadataId)+'/display');if(current===owner()){setDisplay(result);setDisplayDraft({...result.flags});setWorkbenchUsageDraft(readWorkbenchUsage(result.workbench_usage))}}catch(e:any){if(current===owner())setError({value:governanceFailure(e,'manage.displayReadFailed')})}}
 useEffect(()=>{if(focus)requestAnimationFrame(()=>document.getElementById('pg-manage-'+focus)?.focus())},[focus]);
 async function save(){if(busy||!dirty||!canEditMeta)return;const current=owner();setBusy(true);setError(null);setNotice('');let nameSaved=false;try{if(!draft.name.trim())throw governanceError('manage.nameRequired');if(draft.name.trim()!==saved.name){await request('/api/v1/plugins/'+encodeURIComponent(metadataId)+'/rename',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:draft.name.trim()})});nameSaved=true;}await request('/api/v1/plugins/'+encodeURIComponent(metadataId)+'/meta',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({category:draft.category,tags:draft.tags.split(/[,，]/).map((t:string)=>t.trim()).filter(Boolean),description:draft.description,icon:draft.icon})});if(current===owner()){setSaved({...draft,name:draft.name.trim()});setNotice(message('manage.basicSaved'));await onSaved();}}catch(e:any){if(current===owner())setError({value:governanceFailure(e,'ui.save.failed.your.input.is.preserved'),nameSaved})}finally{if(current===owner())setBusy(false)}}
 async function saveDisplay(){if(!display||!displayDraft||busy||!displayDirty)return;const current=owner(),flags={...displayDraft},usage=workbenchUsageDraft;setBusy(true);setError(null);setNotice('');try{const endpoint='/api/v1/plugin-governance/assets/'+encodeURIComponent(metadataId)+'/display';await request(endpoint,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({flags,...(usage?{workbench_usage:usage}:{}),expected_revision:display.revision})});if(current!==owner())return;const readback=await request(endpoint);if(current===owner()){if(Object.keys(flags).some(key=>readback.flags?.[key]!==flags[key as DisplayFlag])||(usage&&readback.workbench_usage!==usage))throw governanceError('manage.displayReadbackMismatch');setDisplay(readback);setDisplayDraft({...readback.flags});setWorkbenchUsageDraft(readWorkbenchUsage(readback.workbench_usage));setNotice(message('manage.displaySaved'));window.dispatchEvent(new Event(PLUGIN_DISPLAY_CHANGED))}}catch(e:any){if(current===owner())setError({value:governanceFailure(e,'manage.displaySaveFailed')})}finally{if(current===owner())setBusy(false)}}
 useEffect(()=>{if(!p.resource_id&&p.kind!=='resource')return;const current=owner();let alive=true;const id=p.resource_id||metadataId;request('/api/v1/resources/'+encodeURIComponent(id)).then(async value=>{if(!alive||current!==owner())return;setCatalogResource(value);if(value.active_version_no>0){const v=await request('/api/v1/me/asset-mounts');if(alive&&current===owner())setMount(v.mounted.some((r:any)=>r.asset_id===id&&r.asset_type==='resource'))}}).catch(e=>{if(alive&&current===owner())setError({value:governanceFailure(e,'manage.catalogReadFailed')})});return()=>{alive=false}},[metadataId,p.resource_id]);
 async function catalogAction(action:'register'|'publish'){if(busy||!canRegister||dirty||displayDirty)return;const current=owner();setBusy(true);setError(null);setNotice('');try{const value=action==='register'?await request('/api/v1/plugins/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({plugin_type:p.hosted_plugin_id||p.id})}):await request('/api/v1/resources/'+encodeURIComponent(resourceId)+'/publish',{method:'POST'});if(current!==owner())return;setCatalogResource(value);const readback=await request('/api/v1/resources/'+encodeURIComponent(value.id));if(current!==owner())return;setCatalogResource(readback);setMount(null);if(readback.active_version_no>0&&p.governance?.callable_by_session===true){const mounts=await request('/api/v1/me/asset-mounts');if(current!==owner())return;setMount(mounts.mounted.some((r:any)=>r.asset_id===value.id&&r.asset_type==='resource'))}setNotice(message(action==='register'?'manage.registeredNotice':'manage.publishedNotice'));await onSaved()}catch(e:any){if(current===owner())setError({value:governanceFailure(e,'manage.catalogActionFailed')})}finally{if(current===owner())setBusy(false)}}
 async function setMounted(value:boolean){if(mount===null||busy)return;const current=owner();setBusy(true);setError(null);try{await request('/api/v1/me/asset-mounts',{method:value?'POST':'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({asset_type:mountKind,asset_id:resourceId||metadataId})});const result=await request('/api/v1/me/asset-mounts');if(current===owner()){setMount(result.mounted.some((r:any)=>r.asset_id===(resourceId||metadataId)&&r.asset_type===mountKind));setNotice(message('manage.mountSaved'))}}catch(e:any){if(current===owner())setError({value:governanceFailure(e,'manage.mountFailed')})}finally{if(current===owner())setBusy(false)}}
 const usageSourceKey=display?.workbench_usage_source;
 const usageSource=t(usageSourceKey==='governance'||usageSourceKey==='declaration'||usageSourceKey==='kind_default'?'manage.usage.'+usageSourceKey:'ui.not.provided');
 return <>
  {error&&<div role="alert" className="asset-notice asset-error">{error.nameSaved&&t('manage.partialSave')}{resolve(error.value)}</div>}
  {notice&&<p role="status" className="pg-notice">{resolve(notice)}</p>}
  <article className="pg-panel">
   <h4>{t('manage.basic')}</h4>
   {!canEditMeta&&<p className="muted">{t('manage.metaPermission')}</p>}
   <div className="pg-form-grid">
    <label>{t('manage.name')}<input id="pg-manage-name" value={draft.name} maxLength={80} disabled={busy||!canEditMeta} onChange={e=>setDraft({...draft,name:e.target.value})}/></label>
    <label>{t('manage.category')}<select aria-label={t('manage.category')} id="pg-manage-group" value={governanceCategoryValue(draft.category)} disabled={busy||!canEditMeta} onChange={e=>setDraft({...draft,category:e.target.value})}><option value="">{t('assembly.layer.unclassified')}</option>{Array.from(new Set([...categories,governanceCategoryValue(draft.category)].filter(Boolean))).map(c=><option key={c}>{c}</option>)}</select></label>
    <label>{t('manage.tags')}<input value={draft.tags} placeholder={t('manage.tagsHint')} disabled={busy||!canEditMeta} onChange={e=>setDraft({...draft,tags:e.target.value})}/></label>
    <label>{t('manage.id')}<input value={p.hosted_plugin_id||p.id} readOnly/></label>
   </div>
   <label className="pg-form-label">{t('manage.description')}<textarea id="pg-manage-description" rows={3} value={draft.description} disabled={busy||!canEditMeta} onChange={e=>setDraft({...draft,description:e.target.value})}/></label>
   <div id="pg-manage-icon" tabIndex={-1}><p>{t('manage.icon')}</p>{renderIcons(draft.icon,icon=>setDraft({...draft,icon}),busy||!canEditMeta)}</div>
  </article>
  <article className="pg-panel" id="pg-manage-display" tabIndex={-1}>
   <h4>{t('manage.display')}</h4>
   {canRegister&&<div className="pg-actions"><p className="muted">{t(catalogResource?(catalogResource.active_version_no>0?'manage.catalogPublished':'manage.catalogDraft'):'manage.catalogUnregistered')}</p>
    {!resourceId&&<button className="btn" disabled={busy||dirty||displayDirty} onClick={()=>void catalogAction('register')}>{t('manage.register')}</button>}
    {resourceId&&catalogResource&&catalogResource.active_version_no===0&&<button className="btn primary" disabled={busy||dirty||displayDirty} onClick={()=>void catalogAction('publish')}>{t('manage.publish')}</button>}
   </div>}
   {mount!==null&&<label className="pg-switch-row"><span>{t('manage.mount')}<small>{t('manage.mountHint')}</small></span><input type="checkbox" role="switch" checked={mount} disabled={busy} onChange={e=>void setMounted(e.target.checked)}/></label>}
   <p className="muted">{t('manage.tenantScope')}</p>
   <PluginUseEntries assetId={metadataId} request={request} disabled={busy||displayDirty} refreshRevision={display?.revision} onChanged={()=>void refreshDisplay()}/>
   {displayDraft?(['sidebar','front','admin'] as DisplayFlag[]).map(key=><label key={key} className="pg-switch-row"><span>{t('manage.flag.'+key)}</span><input role="switch" type="checkbox" aria-label={t('manage.flag.'+key)} checked={displayDraft[key]} disabled={busy} onChange={e=>setDisplayDraft({...displayDraft,[key]:e.target.checked})}/></label>):<p>{t('manage.displayUnavailable')}</p>}
   {displayDraft&&<>
    <label className="pg-form-label">{t('manage.workbenchUsage')}<select aria-label={t('manage.workbenchUsage')} value={workbenchUsageDraft||''} disabled={busy||workbenchUsageDraft===null} onChange={e=>setWorkbenchUsageDraft(readWorkbenchUsage(e.target.value))}>{workbenchUsageDraft===null&&<option value="">{t('manage.usageUnavailable')}</option>}{(Object.keys(WORKBENCH_USAGE_LABELS) as WorkbenchUsage[]).map(usage=><option key={usage} value={usage}>{t('manage.usage.'+usage)}</option>)}</select></label>
    <p className="muted">{t('manage.usageHint',{source:usageSource})}</p>
   </>}
   <div className="pg-actions pg-display-actions"><button className="btn" disabled={!displayDirty||busy} onClick={()=>{setDisplayDraft({...display.flags});setWorkbenchUsageDraft(readWorkbenchUsage(display.workbench_usage))}}>{discardLabel}</button><button className="btn primary" disabled={!displayDirty||busy} onClick={()=>void saveDisplay()}>{t('manage.saveDisplay')}</button></div>
   <details className="pg-entry-declaration"><summary>{t('manage.declaredEntries')}</summary>{[['manage.declaredUser','show_to_user'],['manage.declaredConversation','callable_by_session'],['manage.flag.front','has_front'],['manage.flag.admin','has_admin']].map(([label,key])=><p key={key}>{t('manage.declarationStatus',{label:t(label),status:t(p.governance?.[key]?'manage.declared':'manage.notDeclared')})}</p>)}</details>
  </article>
  {assetUsage}
  <details className="pg-panel"><summary>{t('manage.versions')}</summary>{assetVersions}<p>{t('manage.versionsStatus',{registered:p.version||t('ui.not.provided'),loaded:p.loaded_version||t('ui.not.loaded')})}</p><p>{t('manage.releaseMode')}</p>{hasPermission('platform:admin')?<button className="btn" onClick={()=>window.dispatchEvent(new CustomEvent('dsh:open-publish'))}>{t('manage.openReleases')}</button>:<p className="muted">{t('manage.releasePermission')}</p>}</details>
  <details className="pg-panel" id="pg-manage-recovery" tabIndex={-1} open={focus==='recovery'}><summary>{t('manage.lifecycle')}</summary><p>{t('manage.lifecycleHint')}</p><div className="pg-actions">{actions}</div></details>
 </>
}
