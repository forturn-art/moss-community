/** Host-only fixed-source query. No namespace registration, snapshot certification or locale transport. */
import {parseMessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs';
const fields=new Set(['name','summary','details.provider','details.input','details.output','details.permissions','details.example','details.failure','details.limit']);
const locales=new Set(['zh-Hans','zh-Hant','en','es','fr','de','pt-BR','ja','ru','ar','ko']);
const data=(v,k)=>{try{if(!v||typeof v!=='object')return undefined;const d=Object.getOwnPropertyDescriptor(v,k);return d&&Object.hasOwn(d,'value')?d.value:undefined}catch{return undefined}};
const plain=v=>v!==null&&typeof v==='object'&&[Object.prototype,null].includes(Object.getPrototypeOf(v));
function safe(value,budget={n:0},depth=0){
 if(++budget.n>50000||depth>24)return false;
 if(value===null||typeof value==='string'||typeof value==='boolean'||typeof value==='number'&&Number.isFinite(value))return true;
 if((Array.isArray(value)?Object.getPrototypeOf(value)!==Array.prototype:!plain(value))||Object.getOwnPropertySymbols(value).length)return false;
 for(const d of Object.values(Object.getOwnPropertyDescriptors(value))){if(!Object.hasOwn(d,'value')||!safe(d.value,budget,depth+1))return false}return true;
}
const noteIndex=field=>{const match=/^details\.consumers\.(0|[1-9][0-9]?)\.note$/.exec(field);return match&&Number(match[1])<64?Number(match[1]):null};
const stepIndex=field=>field==='details.steps.0'?0:field==='details.steps.1'?1:null;
const raw=(dto,field)=>{
 const details=data(dto,'details'),step=stepIndex(field),index=noteIndex(field);let value;
 if(step!==null){const rows=data(details,'steps');value=Array.isArray(rows)?data(rows,String(step)):undefined}
 else if(index!==null){const rows=data(details,'consumers');value=Array.isArray(rows)?data(data(rows,String(index)),'note'):undefined}
 else value=field.startsWith('details.')?data(details,field.slice(8)):data(dto,field);
 return typeof value==='string'?value:'';
};
const id=v=>typeof v==='string'&&v.length<=256&&/^[a-z0-9][a-z0-9:._-]*$/.test(v);
function source(v){
 if(!plain(v))return null;
 const reference=data(v,'reference'),revision=data(v,'revision'),sha256=data(v,'sha256');
 if(typeof reference!=='string'||reference.length>512||reference.startsWith('/')||reference.includes('\\')||reference.split('/').some(p=>!p||p==='.'||p==='..')||reference.includes('\0')||typeof revision!=='string'||revision.length>256||typeof sha256!=='string'||!/^[a-f0-9]{64}$/.test(sha256))return null;
 return Object.freeze({reference,revision,sha256});
}
const same=(a,b)=>a&&b&&a.reference===b.reference&&a.revision===b.revision&&a.sha256===b.sha256;
const plaintext=v=>typeof v==='string'&&v.length<=1048576&&!/\u0000|[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(v);
const CATALOG='plugins/_runtime/src/dsh_plugin_runtime/development_catalog.py',SDK='plugins/_runtime/src/dsh_plugin_runtime/public_services.py';
const UI_DIR='packages/dsh-ui/source-presentation-compound',NOTE_DIR='plugins/_runtime/src/dsh_plugin_runtime/source_presentation_compound';
const NOTE='{{consumerName}} · hosting.public_interfaces.consumes源码声明；运行未核验';
const uiIds=new Set(['ui:pagination','ui:notice','ui:file-preview','ui:theme','ui:file-input-runner','ui:build-plugin','ui:react','ui:assets','ui:professional','ui:model-routing-receipt','ui:localization','ui:localization-dom','ui:messages']);
const aliases={'service:plugin-settings':'platform.plugin.settings.v1','service:files-access':'platform.files.access.v1','sdk:office-reader':'runtime.office.inspect.v1'};
const exact=(value,keys)=>plain(value)&&Object.keys(value).length===keys.length&&keys.every(k=>Object.hasOwn(value,k));
const reference=v=>typeof v==='string'&&v.length>0&&v.length<=512&&!v.startsWith('/')&&!v.includes('\\')&&!v.includes('\0')&&v.split('/').every(p=>p&&p!=='.'&&p!=='..');
const strictSource=v=>exact(v,['reference','revision','sha256'])?source(v):null;
const slots=s=>[...s.matchAll(/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g)].map(m=>m[1]);
const format=(s,p)=>s.replace(/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g,(_,name)=>String(p[name]));
function noteContext(dto,field){
 const index=noteIndex(field),details=data(dto,'details'),rows=data(details,'consumers');
 if(index===null||!Array.isArray(rows)||index>=rows.length)return null;
 const row=data(rows,String(index)),file=data(row,'file'),symbol=data(row,'symbol'),interfaceId=data(details,'interface'),rid=data(dto,'id'),origin=data(data(dto,'source'),'reference');
 if(!reference(file)||typeof symbol!=='string'||typeof interfaceId!=='string'||typeof rid!=='string')return null;
 if(origin===SDK){if(rid!=='platform-sdk:'+interfaceId&&aliases[rid]!==interfaceId)return null}
 else{const provider=data(details,'providerId');if(typeof provider!=='string'||origin!=='plugins/'+provider+'/plugin.json'||rid!=='plugin:'+provider+':'+interfaceId)return null}
 return {index,file,symbol,interface:interfaceId};
}
const sameContext=(a,b)=>a&&b&&['index','file','symbol','interface'].every(k=>a[k]===b[k]);
function compoundRows(response,batch,records){
 const fail=()=>{throw Error('invalid_compound_presentation')};
 if(!exact(response,['schema_version','fields','gaps','compound_format','dependencies','metrics'])||response.schema_version!==2||response.compound_format!=='dependency-table-v1')fail();
 if(!Array.isArray(response.dependencies)||!Array.isArray(response.gaps))fail();
 const table=response.dependencies,byReference=new Map();
 for(let index=0;index<table.length;index++){
  const item=table[index];if(!exact(item,['reference','sha256'])||!reference(item.reference)||typeof item.sha256!=='string'||!/^[a-f0-9]{64}$/.test(item.sha256)||byReference.has(item.reference))fail();
  byReference.set(item.reference,index);
 }
 const metrics=response.metrics;
 if(!exact(metrics,['files','bytes','projection_calls','fields','elapsed_ms','response_bytes'])||metrics.fields!==response.fields.length||metrics.projection_calls!==1)fail();
 for(const key of ['files','bytes','projection_calls','fields','response_bytes'])if(!Number.isSafeInteger(metrics[key])||metrics[key]<0)fail();
 if(typeof metrics.elapsed_ms!=='number'||!Number.isFinite(metrics.elapsed_ms)||metrics.elapsed_ms<0||metrics.response_bytes>1048576)fail();
 for(const gap of response.gaps){
  if(!plain(gap)||!Object.hasOwn(gap,'record_id')||!Object.hasOwn(gap,'reason')||Object.keys(gap).some(k=>!['record_id','field_path','reason','locales'].includes(k))||!batch.includes(gap.record_id)||!plaintext(gap.reason))fail();
  if(Object.hasOwn(gap,'field_path')&&!plaintext(gap.field_path)||Object.hasOwn(gap,'locales')&&(!Array.isArray(gap.locales)||gap.locales.some(l=>!locales.has(l))))fail();
 }
 const used=new Set(),result=[];
 for(const row of response.fields){
  const rid=data(row,'record_id'),field=data(row,'field_path'),dto=records.get(rid),index=typeof field==='string'?noteIndex(field):null,step=typeof field==='string'?stepIndex(field):null;
  const note=index!==null,kind=note?'note':step!==null?'step':'scalar';
  if(!dto||!batch.includes(rid)||!exact(row,['record_id','field_path','source','raw','declaration','dependency_refs','values',...(note?['context']:[])])||typeof field!=='string'||!fields.has(field)&&kind==='scalar')fail();
  const proof=strictSource(row.source),original=raw(dto,field),dtoSource=strictSource(data(dto,'source'));
  if(!proof||!same(proof,dtoSource)||typeof row.raw!=='string'||row.raw!==original||!plain(row.values))fail();
  const refs=row.dependency_refs;
  if(!Array.isArray(refs)||refs.some(i=>!Number.isSafeInteger(i)||i<0||i>=table.length)||new Set(refs).size!==refs.length)fail();
  const references=new Set(refs.map(i=>table[i].reference));for(const i of refs)used.add(i);
  if(!references.has(proof.reference)||table[byReference.get(proof.reference)]?.sha256!==proof.sha256)fail();
  const dec=row.declaration;
  if(!exact(dec,['reference','field_path','descriptor'])&&!exact(dec,['reference','field_path','descriptor','source_reference','source_point']))fail();
  if(!reference(dec.reference)||!references.has(dec.reference)||!plaintext(dec.field_path)||dec.field_path.length>1024)fail();
  if(Object.hasOwn(dec,'source_reference')&&(!reference(dec.source_reference)||!references.has(dec.source_reference)||!plaintext(dec.source_point)||dec.source_point.length>1024))fail();
  if(!exact(dec.descriptor,['namespace','key','params','fallback']))fail();
  const descriptor=parseMessageDescriptor(dec.descriptor);if(!descriptor||format(descriptor.fallback,descriptor.params)!==row.raw)fail();
  let context,stepExport;
  if(kind!=='scalar'){
   const directory=note?NOTE_DIR:UI_DIR,namespace=note?'dsh-runtime-catalog-compound':'dsh-ui-catalog-compound';
   if(descriptor.namespace!==namespace||dec.reference!==directory+'/bindings.json')fail();
   const mandatory=new Set([proof.reference,CATALOG,directory+'/bindings.json',...Array.from(locales,l=>directory+'/locales/'+l+'.json')]);
   if(note){
    context=noteContext(dto,field);
    if(!context||!exact(row.context,['index','file','symbol','interface'])||!sameContext(context,row.context)||descriptor.key!=='consumer.note'||descriptor.fallback!==NOTE||!exact(descriptor.params,['consumerName'])||typeof descriptor.params.consumerName!=='string'||dec.field_path!=='template'||dec.source_reference!==CATALOG||dec.source_point!=='_consumers_by_interface.note')fail();
    mandatory.add(context.file);
   }else{
    const details=data(dto,'details');stepExport=data(details,'export');const types=data(details,'typesReference'),names=slots(descriptor.fallback);
    if(!uiIds.has(rid)||typeof stepExport!=='string'||!stepExport.startsWith('./')||dec.source_reference!=='packages/dsh-ui/README.md'||dec.source_point!=='_ui_usage_documentation./'+stepExport.slice(2)+'.steps.'+step||dec.field_path!=='bindings.'+rid+'.'+field||names.length>8||new Set(names).size!==names.length||names.some((n,i)=>n!=='code'+i)||Object.keys(descriptor.params).length!==names.length||names.some(n=>typeof descriptor.params[n]!=='string'))fail();
    mandatory.add('packages/dsh-ui/README.md');mandatory.add('packages/dsh-ui/package.json');
    if(types!==undefined){if(!reference(types))fail();mandatory.add(types)}
   }
   if(references.size!==mandatory.size||Array.from(mandatory).some(ref=>!references.has(ref)))fail();
   if(Object.keys(row.values).length!==locales.size)fail();
  }
  const values={};for(const[locale,value]of Object.entries(row.values)){if(!locales.has(locale)||!plaintext(value))fail();values[locale]=value}
  if(typeof values['zh-Hans']!=='string')fail();
  result.push([rid+'\0'+field,Object.freeze({source:proof,raw:row.raw,values:Object.freeze(values),strict:true,context:context&&Object.freeze(context),stepExport})]);
 }
 if(used.size!==table.length)fail();
 return result;
}
export function createDevelopmentSourcePresentation({request,readIdentity,ensureCurrent,signal,localization}){
 let identity=readIdentity(),dead=false,sequence=0,active=null,saved=new Map();
 function revoke(){sequence++;saved.clear();active?.abort()}
 function invalidate(){dead=true;revoke()}
 signal.addEventListener('abort',invalidate,{once:true});if(signal.aborted)invalidate();
 function current(){try{ensureCurrent();if(dead||signal.aborted){invalidate();return false}if(!identity||readIdentity()!==identity){revoke();return false}return true}catch{invalidate();return false}}
 return Object.freeze({
  async prepare(records){
   const turn=++sequence;saved=new Map();active?.abort();const controller=new AbortController();active=controller;
   try{
    ensureCurrent();if(dead||signal.aborted)return false;identity=readIdentity();
    if(!current()||!Array.isArray(records)||records.length>256||!safe(records))return false;
    const ids=records.map(r=>data(r,'id'));
    if(ids.some(v=>!id(v))||new Set(ids).size!==ids.length||records.some(r=>!source(data(r,'source'))))return false;
    const next=new Map();
    for(let start=0;start<ids.length;start+=64){
     const batch=ids.slice(start,start+64),response=await request('/development-sources/presentation',{method:'POST',headers:{'Content-Type':'application/json','X-DSH-Presentation-Version':'2','X-DSH-Presentation-Features':'compound-v1'},body:JSON.stringify({record_ids:batch}),signal:controller.signal});
     if(!current()||turn!==sequence||controller.signal.aborted)return false;
     if(!safe(response)||![1,2].includes(data(response,'schema_version'))||!Array.isArray(data(response,'fields'))||response.fields.length>512||new TextEncoder().encode(JSON.stringify(response)).length>1048576)throw Error('invalid_source_presentation');
     const modern=Object.hasOwn(response,'compound_format')||Object.hasOwn(response,'dependencies')||response.fields.some(r=>Object.hasOwn(r,'dependency_refs')||Object.hasOwn(r,'context'));
     if(modern){for(const[key,row]of compoundRows(response,batch,new Map(records.map(r=>[data(r,'id'),r])))){if(next.has(key))throw Error('duplicate_source_presentation_field');next.set(key,row)}continue}
     for(const row of response.fields){
      const recordId=data(row,'record_id'),field=data(row,'field_path'),original=data(row,'raw'),proof=source(data(row,'source')),values=data(row,'values');
      if(!batch.includes(recordId)||!fields.has(field)||typeof original!=='string'||!proof||!plain(values))throw Error('invalid_source_presentation_field');
      const key=recordId+'\0'+field;if(next.has(key))throw Error('duplicate_source_presentation_field');
      const copy={};for(const [locale,value]of Object.entries(values)){if(!locales.has(locale)||!plaintext(value))throw Error('invalid_source_presentation_value');copy[locale]=value}
      if(typeof copy['zh-Hans']!=='string'||response.schema_version===1&&copy['zh-Hans']!==original)throw Error('invalid_source_presentation_fallback');
      next.set(key,Object.freeze({source:proof,raw:original,values:Object.freeze(copy)}));
     }
    }
    if(!current()||turn!==sequence)return false;saved=next;return true;
   }catch{if(turn===sequence)saved=new Map();return false}
  },
  text(dto,field){
   if(typeof field!=='string')return '';
   const original=raw(dto,field);
   try{
    if(!fields.has(field)&&stepIndex(field)===null&&noteIndex(field)===null||!current()||!safe(dto))return original;
    const row=saved.get(data(dto,'id')+'\0'+field);
    if(!row||row.raw!==original||!same(row.source,source(data(dto,'source'))))return original;
    if(row.strict&&(!strictSource(data(dto,'source'))||row.context&&!sameContext(row.context,noteContext(dto,field))||row.stepExport!==undefined&&row.stepExport!==data(data(dto,'details'),'export')))return original;
    const locale=localization?.getLocale?.()?.effective_locale;
    return row.values[locale]??original;
   }catch{return original}
  },
 });
}
export function combinePresentations(slot,development){return Object.freeze({prepare:development.prepare,text:(dto,field)=>field==='title'?(slot?.text(dto,'title')??raw(dto,'title')):development.text(dto,field)})}
