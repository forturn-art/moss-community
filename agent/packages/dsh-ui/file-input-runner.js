/** Public file-input/result control. Execution and supported methods are supplied by its plugin. */
import {createTextBindings,parseMessageDescriptor,resolveMessage} from './messages.mjs';
import {UI_BASE_MESSAGES} from './localization-base.mjs';
const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function mountFileInputRunner(element,context,definition){
 const {client}=context;
 const ui=createTextBindings({namespace:'platform.common',messages:UI_BASE_MESSAGES,localization:context.ui?.localization,document:element.ownerDocument});
 const message=(key,params)=>ui.message('fileInput.'+key,params);
 const raw=value=>resolveMessage(undefined,value);
 const downloadTitle=raw(definition.title);
 // Only a fixed definition owns business JSON metadata; never infer it from returned fields.
 const resultNamespace=typeof definition.namespace==='string'?definition.namespace:null;
 const display=value=>()=>{try{return ui.resolve(value);}catch{return raw(value);}};
 // Provenance belongs to this producer, never to matching text restored from a draft.
 const ownedEngine=new WeakSet(),resultErrors=new WeakMap(),resultPresentations=new WeakMap(),resultTimes=new WeakMap();
 function resultTime(record,slot){
  if(results[slot]!==record){resultTimes.delete(record);return String(results[slot]?.time??'');}
  const original=String(record.time??''),proof=resultTimes.get(record);
  if(!proof)return original;
  if(record.time!==proof.original){resultTimes.delete(record);return original;}
  try{
   const formatted=context.ui?.localization?.formatDate?.(proof.timestamp,{year:'numeric',month:'numeric',day:'numeric',hour:'numeric',minute:'2-digit',second:'2-digit'});
   if(typeof formatted==='string'&&formatted.trim())return '\u2068'+formatted+'\u2069';
  }catch{/* Display failures preserve the original stored timestamp and result. */}
  return original;
 }
 // Capture at successful invocation birth, never from getDraft/initialDraft or matching text.
 function rememberResultText(record,response,result){
  try{
   if(response.ok!==true||typeof result.text!=='string'||resultNamespace===null)return;
   const descriptor=result.text_descriptor,canonical=parseMessageDescriptor(descriptor,{expectedNamespace:resultNamespace});
   if(canonical&&raw(canonical)===record.text)resultPresentations.set(record,{response,result,text:record.text,descriptor,canonical});
  }catch{/* Optional display metadata cannot fail a successful operation. */}
 }
 function resultText(record,slot){
  if(results[slot]!==record){resultPresentations.delete(record);return String(results[slot]?.text??'');}
  const original=String(record.text??''),proof=resultPresentations.get(record);
  if(!proof)return original;
  try{
   const current=parseMessageDescriptor(proof.result.text_descriptor,{expectedNamespace:resultNamespace}),saved=proof.canonical;
   if(record.text!==proof.text||record.response!==proof.response||proof.response.ok!==true||proof.response.result!==proof.result
    ||proof.result.text!==proof.text||proof.result.text_descriptor!==proof.descriptor||!current
    ||current.namespace!==saved.namespace||current.key!==saved.key||current.fallback!==saved.fallback
    ||Object.keys(current.params).length!==Object.keys(saved.params).length
    ||Object.keys(saved.params).some(name=>!Object.hasOwn(current.params,name)||!Object.is(current.params[name],saved.params[name]))){
    resultPresentations.delete(record);return original;
   }
  }catch{resultPresentations.delete(record);return original;}
  try{
   const translated=resolveMessage(context.ui?.localization,proof.canonical);
   return typeof translated==='string'?translated:original;
  }catch{return original;}
 }
 const ownError=(key,params)=>{const error=ui.error('fileInput.'+key,params);error.message=UI_BASE_MESSAGES['fileInput.'+key].replace(/{{\s*(\w+)\s*}}/g,(_,name)=>String(params?.[name]));return error;};
 const locale=()=>{try{const value=context.ui?.localization?.getLocale?.();return typeof value==='string'?{effective_locale:value}:value||{};}catch{return {};}};
 let slots=[];
 const text=value=>typeof value==='function'||parseMessageDescriptor(value?.message_descriptor??value)?`<span data-runner-text="${slots.push(value)-1}"></span>`:escape(raw(value));
 const attr=(name,value)=>`${name}="" data-runner-${name}="${slots.push(value)-1}"`;
 function bind(){for(const node of element.querySelectorAll('[data-runner-text]'))ui.text(node,display(slots[Number(node.dataset.runnerText)]));for(const name of ['aria-label','placeholder','alt'])for(const node of element.querySelectorAll('[data-runner-'+name+']'))ui.attribute(node,name,display(slots[Number(node.getAttribute('data-runner-'+name))]));const section=element.querySelector('.dsh-file-runner');ui.attribute(section,'lang',()=>locale().effective_locale||locale().ui_locale||'zh-Hans');ui.attribute(section,'dir',()=>locale().direction==='rtl'||locale().effective_locale==='ar'?'rtl':'ltr');}
 let method=context.methodId||null;
 let file=context.initialDraft?.file||null,results=context.initialDraft?.results||{},state=null,status=null,busy=false,alive=true,sequence=0,error='',notice='',controller=null,action=context.initialDraft?.action||definition.action,path=context.initialDraft?.path||'',content=context.initialDraft?.content||'',toFormat=context.initialDraft?.toFormat||'txt',preview='';
 if(file?.type?.startsWith('image/'))preview=URL.createObjectURL(file);
 const owner=[context.identity?.tenant_id,context.identity?.account_id].join(':');
 const editable=(context.identity?.permissions||[]).includes('platform:admin');
 const explicitMethod=editable&&Boolean(context.methodId);
 const invocationReady=()=>typeof status?.invocation_ready==='boolean'?status.invocation_ready:status?.state==='ready';
 const methodLabel=()=>{const label=definition.methods.find(m=>m.id===method)?.label;return label===0?0:label||method||message('defaultLoading');};
 const css=`.dsh-file-runner{font:inherit;color:var(--ink);min-width:0}.dsh-file-runner .runner-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px}.dsh-file-runner article{border:1px solid var(--border);border-radius:9px;padding:20px;background:var(--card);min-width:0}.dsh-file-runner h3{font-size:16px;font-weight:600;margin:0 0 8px}.dsh-file-runner p{font-size:12px;color:var(--ink-3);line-height:1.8}.dsh-file-runner .runner-picker{padding:18px;border:1px dashed var(--border);border-radius:8px;display:flex;align-items:center;gap:12px;margin:18px 0;flex-wrap:wrap}.dsh-file-runner .runner-picker span{overflow-wrap:anywhere}.dsh-file-runner .runner-actions{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}.dsh-file-runner pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.8 inherit;max-height:480px;overflow:auto;overflow-anchor:none;background:var(--bg);padding:14px;border-radius:7px}.dsh-file-runner summary{cursor:pointer}.dsh-file-runner .runner-error{color:var(--danger);padding:10px 0}@media(max-width:700px){.dsh-file-runner .runner-grid{grid-template-columns:1fr}}`;
 function render(){return typeof context.preserveView==='function'?context.preserveView(JSON.stringify([method,action]),renderContent):renderContent();}
 function renderContent(){
  if(!alive)return;slots=[];
  const unavailable=!state?'configLoading':state.available===false?'configUnavailable':!invocationReady()?'notReady':!state.config.enabled?'tenantDisabled':state.config[method+'_enabled']!==true?'methodDisabled':'';
  const slot=method,r=results[slot];
  element.innerHTML=`<style>${css}</style><section class="dsh-file-runner"><div class="runner-grid"><article>
   <h3>${text(message('heading',{title:definition.title,method:methodLabel}))}</h3><p>${text(message('governanceHint'))}</p>
   <p>${text(message('revisions',{version:()=>status?.version?String(status.version):ui.t('fileInput.unread'),revision:()=>state?'r'+state.revision:ui.t('fileInput.unread')}))}</p>
   ${error?`<div role="alert" class="runner-error">${text(error)}</div>`:''}${notice?`<p role="status">${text(notice)}</p>`:''}
   ${definition.actions?`<label>${text(message('action'))}<select ${attr('aria-label',message('action'))} data-field="action">${definition.actions.map(a=>`<option value="${escape(a.id)}" ${a.id===action?'selected':''} data-runner-text="${slots.push(a.label)-1}"></option>`).join('')}</select></label>`:''}
   <div class="runner-picker"><button class="btn" data-action="pick" ${busy?'disabled':''}>${text(message('pick'))}</button><span dir="auto">${text(file?.name||message('noFile'))}</span><input type="file" ${attr('aria-label',message('fileAria'))} hidden accept="${escape(definition.accept)}"/></div>
   ${file?`<button class="btn sm" data-action="remove">${text(message('remove'))}</button>`:''}
   ${preview?`<img ${attr('alt',message('preview'))} src="${escape(preview)}" style="max-width:100%;max-height:220px;object-fit:contain"/>`:''}
   <details ${action!==definition.action?'open':''}><summary>${text(message('advanced'))}</summary><label>${text(message('authorizedPath'))}<input dir="auto" data-field="path" ${attr('aria-label',message('path'))} value="${escape(path)}" ${attr('placeholder',message('pathPlaceholder'))}/></label>
   ${action==='write'?`<label>${text(message('content'))}<textarea dir="auto" ${attr('aria-label',message('content'))} data-field="content">${escape(content)}</textarea></label>`:''}
   ${action==='convert'?`<label>${text(message('format'))}<input dir="auto" ${attr('aria-label',message('format'))} data-field="toFormat" value="${escape(toFormat)}"/></label>`:''}
   <p>${text(message('permissionHint'))}</p></details>
   ${method!=='native'&&action!==definition.action?`<p role="status">${text(message('nativeOnly'))}</p>`:''}
   <p>${text(message('limits',{formats:definition.formats,maxMB:definition.maxMB}))}</p>
   <div class="runner-actions"><button class="btn primary" data-action="run" ${busy||(!file&&!path.trim())||unavailable||(method!=='native'&&action!==definition.action)||(file&&action!==definition.action)?'disabled':''}>${text(message(busy?'running':'run'))}</button>
   ${busy?`<button class="btn" data-action="cancel">${text(message('cancel'))}</button>`:''}<button class="btn" data-action="refresh" ${busy?'disabled':''}>${text(message('refresh'))}</button></div>
   ${file&&action!==definition.action?`<p role="status">${text(message('pathRequired'))}</p>`:''}<p role="status">${text(message(unavailable||'savedHint'))}</p>
  </article><article><h3>${text(message('results'))}</h3>
   ${r?`<p>${text(message('resultSummary',{filename:String(r.filename??''),engine:ownedEngine.has(r)?message('noEngine'):String(r.engine??''),elapsed:String(r.elapsed),time:()=>resultTime(r,slot)}))}</p>
   ${r.error?`<div role="alert" class="runner-error">${resultErrors.has(r)?text(resultErrors.get(r)):escape(r.error)}</div>`:''}<pre dir="auto">${r.text?text(()=>resultText(r,slot)):text(message('noText'))}</pre>
   <button class="btn" data-action="download">${text(message('download'))}</button><details><summary>${text(message('structure'))}</summary><pre dir="auto">${escape(JSON.stringify(r,null,2))}</pre></details>`:`<p>${text(message('emptyResults'))}</p>`}
  </article></div>${Object.entries(results).filter(([id])=>id!==method).map(([id,r])=>`<details><summary>${text(message('otherResults',{method:id}))}</summary><pre dir="auto">${escape(JSON.stringify(r,null,2))}</pre></details>`).join('')}</section>`;
  bind();
 }
 async function load(){const n=++sequence;error='';try{const [s,h]=await Promise.all([client.settings.get(),client.runtime.status()]);if(!alive||n!==sequence)return;state=s;status=h;method=context.methodId||s.config?.default_engine||definition.methods[0].id;render();}catch(e){if(alive&&n===sequence){error=e?.message?e:ownError('loadFailed');render();}}}
 async function run(){if((!file&&!path.trim())||busy||!state)return;const n=++sequence,source=file,selectedAction=action,inputPath=path;controller=new AbortController();busy=true;error='';notice='';render();const start=performance.now();try{const base64=source&&selectedAction===definition.action?await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=()=>reject(ownError('readFailed'));reader.readAsDataURL(source)}):null;if(!alive||n!==sequence)return;const value=await client.invoke({action:selectedAction,...(base64?{filename:source.name,base64}:{path:inputPath}),...(selectedAction==='write'?{content}:{}),...(selectedAction==='convert'?{to_format:toFormat}:{}),...(explicitMethod?{engine:method}:{})},{signal:controller.signal});if(!alive||n!==sequence)return;const result=value?.result||{};let completedAt;results[method]={filename:source?.name||inputPath,engine:value.meta?.engine||result.engine||'后端未提供方法回执',version:status?.version,config_revision:value.meta?.configuration_receipt?.revision??null,elapsed:Math.round(performance.now()-start),time:(completedAt=new Date()).toLocaleString(),response:value,error:value.ok===true?'':String(value.message||value.error||'处理失败'),text:typeof result.text==='string'?result.text:typeof result.content==='string'?result.content:typeof result==='string'?result:JSON.stringify(result,null,2)};resultTimes.set(results[method],{original:results[method].time,timestamp:completedAt.getTime()});rememberResultText(results[method],value,result);if(!value.meta?.engine&&!result.engine)ownedEngine.add(results[method]);if(value.ok!==true){const displayError=value.message||value.error,descriptor=resultNamespace===null?null:parseMessageDescriptor(value.message_descriptor,{expectedNamespace:resultNamespace});resultErrors.set(results[method],displayError?{message:results[method].error,...(descriptor?{message_descriptor:descriptor}:{})}:ownError('runFailed'));}}catch(e){if(alive&&n===sequence)error=e?.message?e:ownError('runFailed')}finally{if(alive&&n===sequence){busy=false;render();}}}
 const click=e=>{const button=e.target.closest('[data-action]');if(!button)return;switch(button.dataset.action){case'pick':element.querySelector('input[type=file]')?.click();break;case'remove':if(preview)URL.revokeObjectURL(preview);preview='';sequence++;controller?.abort();busy=false;file=null;results={};render();break;case'run':void run();break;case'cancel':sequence++;controller?.abort();busy=false;notice=message('cancelled');render();break;case'refresh':void load();break;case'download':{const blob=new Blob([JSON.stringify(results[method],null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=(file?.name||downloadTitle)+'.'+method+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),0);break;}}};
 const changed=e=>{if(e.target.type!=='file')return;const value=e.target.files?.[0];error='';if(preview)URL.revokeObjectURL(preview);preview='';file=null;path='';results={};if(value){const ext='.'+value.name.split('.').pop().toLowerCase();if(!definition.accept.split(',').includes(ext))error=ownError('unsupported');else if(value.size>definition.maxMB*1024*1024)error=ownError('tooLarge',{maxMB:definition.maxMB});else {file=value;if(value.type.startsWith('image/'))preview=URL.createObjectURL(value);}}render();};
 const input=e=>{const field=e.target.dataset.field;if(field==='path'){path=e.target.value;if(file){file=null;if(preview)URL.revokeObjectURL(preview);preview='';}}if(field==='content')content=e.target.value;if(field==='toFormat')toFormat=e.target.value;const runButton=element.querySelector('[data-action=run]');if(runButton)runButton.disabled=busy||(!file&&!path.trim())||!state||!invocationReady()||!state.config.enabled||state.config[method+'_enabled']!==true||(method!=='native'&&action!==definition.action)||(file&&action!==definition.action);};const select=e=>{if(e.target.dataset.field==='action'){action=e.target.value;error='';render();}};
 element.addEventListener('input',input);element.addEventListener('change',select);element.addEventListener('click',click);element.addEventListener('change',changed);render();void load();
 return {getDraft:()=>({owner,file,results,action,path,content,toFormat}),destroy(){alive=false;ui.destroy();sequence++;controller?.abort();if(preview)URL.revokeObjectURL(preview);element.removeEventListener('input',input);element.removeEventListener('change',select);element.removeEventListener('click',click);element.removeEventListener('change',changed);element.replaceChildren();}};
}
