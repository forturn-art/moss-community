import {api,esc,uid,notify,fieldErrors,busy,stateLabels,checkLabels,tag,date,lines} from './client.js';
import {field,roleEditor,readRole,bindRoleEditor,roleSummary,roleDefaults} from './role-editor.js';
import {iconFor} from './detail.js';
const sorted=v=>Array.isArray(v)?v.map(sorted):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort().map(k=>[k,sorted(v[k])])):v;
export const equal=(a,b)=>JSON.stringify(sorted(a))===JSON.stringify(sorted(b));
export async function renderWorkspace(root,user,review=false){
 if(review?!user.reviewer:!user.publisher)throw new Error(review?'当前账号没有审核权限。':'当前账号没有发布权限。');
 const d=await api('workspace'),rows=review?[...d.pending,...d.reviewed]:d.versions;
 root.innerHTML=`<div class="pagehead"><div><h1>${review?'审核工作台':'我的发布'}</h1><p class="muted">${review?'核对具体版本的完整内容、权限与工件证据；发布者不能自审。':'草稿、检查、审核、发布分别记录；修改内容后需要重新检查。'}</p></div>${!review&&user.publisher?'<div class="inline"><a href="/developers" data-route class="button">开发者接入</a><a href="/publish?kind=plugin" data-route class="button">发布工具插件</a><a href="/publish?kind=role" data-route class="button primary">发布机器人角色</a></div>':''}</div><div class="workspace-list">${rows.map(v=>`<article class="workspace-row"><div class="small-art">${iconFor(v)}</div><div><h3>${esc(v.content.name||'未命名草稿')}</h3><p>${tag(v.kind==='role'?'机器人角色':'工具插件')} ${tag('v'+v.version)} ${tag(stateLabels[v.state])} ${tag('检查：'+checkLabels[v.check_status])}</p><small>${esc(v.author)} · ${date(v.updated)}</small></div><a class="button" data-route href="/${review?'review':'edit'}/${v.id}">${review?'查看审核':['draft','returned'].includes(v.state)?'继续编辑版本':'查看版本'}</a></article>`).join('')||'<div class="empty">暂无记录。</div>'}</div>${review?'<section class="detail-section"><h2>行业与用途词表</h2><form id="vocabularyForm" class="inline"><select name="kind" aria-label="词表类型"><option value="industry">行业</option><option value="purpose">用途</option></select><input name="name" aria-label="新增词条" placeholder="新增行业或用途" required><button>添加词条</button></form><p class="muted">目录使用此词表，不写死行业业务分支。</p></section>':''}`;
 root.querySelector('#vocabularyForm')?.addEventListener('submit',e=>{e.preventDefault();const f=e.target;busy(f.querySelector('button'),async()=>{await api('vocabulary','POST',{kind:f.elements.kind.value,name:f.elements.name.value});f.reset();notify('词条已保存')})});
}
function defaultContent(kind){return {name:'',summary:'',description:'',industries:['通用'],purpose:'办公工具',license:'AGPL-3.0-or-later',changes:'',compatibility:kind==='role'?'机器人配置schema 1':'dsh-plugin-sdk >=1.0.0,<2',dependencies:[],permissions:[],steps:'',result:'',images:[],icon:'document',...(kind==='plugin'?{reference_case:null}:{}),...(kind==='role'?{role:roleDefaults()}: {})}}
function checkedReport(v={}){
 v=v||{};return `<div class="check-panel"><h3>检查状态：${esc(checkLabels[v.check_status]||'未检查')}</h3><p>${esc(v.check?.message||'保存并运行检查后显示真实结果。')}</p>${v.check?.fields&&!Array.isArray(v.check.fields)?`<ul>${Object.entries(v.check.fields).map(([k,val])=>`<li><b>${esc(k)}</b>：${esc(val)}</li>`).join('')}</ul>`:''}<details><summary>展开检查环境与回执</summary><pre>${esc(JSON.stringify(v.check||{},null,2))}</pre></details></div>`}
export async function renderPublish(root,user,identifier,params){
 if(!user.publisher)throw new Error('当前账号没有发布权限，请使用获准的发布者账号。');
 let v=identifier?await api('versions/'+identifier):null;
 let content=v?.content;
 if(!v&&params.get('from')){const source=await api('versions/'+params.get('from'));content=structuredClone(source.content);v={item_id:source.item_id,kind:source.kind,version:'',content,revision:0,state:'draft'};}
 const kind=v?.kind||params.get('kind')||'plugin';content=content||defaultContent(kind);let images=structuredClone(content.images||[]),requestId=uid(),submitRequestId=uid(),dirty=false;
 const tools=(await api('catalog?kind=plugin')).items;const vocab=await api('vocabulary');
 const editable=!v?.id||['draft','returned'].includes(v.state);
 root.innerHTML=`<a class="back" href="/workspace" data-route>‹　返回我的发布</a><div class="pagehead"><div><h1>${kind==='role'?'发布机器人角色':'发布工具插件'}</h1><p class="muted">完整填写内容，保存后检查，再提交给另一位审核者。 <a href="/developers" data-route>开发者接入规范</a></p></div>${v?.id?tag(stateLabels[v.state]):''}</div>${v?.review_note?`<section class="detail-section" id="lastReview"><h2>最近审核意见</h2><p class="preserve">${esc(v.review_note)}</p><p class="muted">修正、保存和重新上传时保留，下一次审核后更新。</p></section>`:''}<form id="publishForm" novalidate><fieldset ${editable?'':'disabled'}><section class="detail-section"><h2>商品与版本</h2><div class="form-grid">${field('item_id','稳定商品ID',v?.item_id||'','text',true,v?.item_id?'readonly':'placeholder="例如 document-export"')}${field('version','发布版本',v?.version||'1.0.0','text',true,v?.id?'readonly':'placeholder="1.0.0"')}${kind==='plugin'?field('name','工具名称',content.name,'text',true):''}${field('summary','简介',content.summary,'textarea',true)}${field('industries','行业（逗号分隔）',content.industries.join('，'),'text',true,'list="industryTerms"')}${field('purpose','用途',content.purpose,'text',true,'list="purposeTerms"')}${field('license','许可证',content.license,'text',true)}${field('compatibility','兼容范围',content.compatibility,'text',kind==='plugin')}${field('changes','本版变更说明',content.changes,'textarea',true)}${kind==='plugin'?field('source_url','源码地址（HTTPS）',content.source_url||'')+field('source_revision','源码提交或发行 Tag',content.source_revision||''):''}</div><datalist id="industryTerms">${vocab.industries.map(x=>`<option value="${esc(x)}">`).join('')}</datalist><datalist id="purposeTerms">${vocab.purposes.map(x=>`<option value="${esc(x)}">`).join('')}</datalist>${field('description','完整介绍与适用场景',content.description,'textarea',true)}${field('steps','使用步骤',content.steps,'textarea')}${field('result','输出结果',content.result,'textarea')}<div class="form-grid">${field('dependencies','依赖说明（逗号分隔）',content.dependencies.join('，'),'textarea')}${field('permissions','所需权限说明（逗号分隔）',content.permissions.join('，'),'textarea')}</div></section>
 ${kind==='role'?roleEditor(content.role,tools):`<section class="detail-section"><h2>参考用例</h2><p class="muted">参考方法须与包内声明一致。配置型插件需要维护端提供同一工件的隔离 Moss Agent 回执。</p><label class="form-field">参考方法<select name="reference_method"><option value="invoke" ${!['query','config_only'].includes(content.reference_case?.method)?'selected':''}>invoke(payload)</option><option value="query" ${content.reference_case?.method==='query'?'selected':''}>query(payload)</option><option value="config_only" ${content.reference_case?.method==='config_only'?'selected':''}>配置验证（config_only）</option></select></label><label class="form-field">公开参数形式<select name="reference_arguments"><option value="payload">payload</option><option value="payload_principal" ${content.reference_case?.arguments==='payload_principal'?'selected':''}>payload, principal（隔离合成身份，无实际权限）</option></select></label>${field('reference_description','用例说明',content.reference_case?.description||'')}${field('reference_input','参考输入 JSON',content.reference_case?JSON.stringify(content.reference_case.input,null,2):'','textarea')}${field('reference_expected','预期业务结果 JSON',content.reference_case?JSON.stringify(content.reference_case.expected,null,2):'','textarea')}</section>`}
 <section class="detail-section" id="publishImages"><h2>介绍图片</h2>${kind==='plugin'?`<label class="form-field">功能图标<select name="icon">${[['chart','数据图表'],['search','资料查询'],['document','文档'],['shield','规则核对'],['plus','办理辅助'],['news','资讯'],['clock','时间'],['tool','通用工具']].map(([value,label])=>`<option value="${value}" ${content.icon===value?'selected':''}>${label}</option>`).join('')}</select></label>`: ""}<label class="form-field">上传真实介绍图片（PNG/JPEG/WebP，最多6张，每张3MiB）<input id="imageUpload" type="file" accept="image/png,image/jpeg,image/webp" multiple></label><div id="imageEditor"></div></section>
 </fieldset><div class="footeractions"><div><a href="/workspace" class="button" id="cancelPublish">取消</a><small>${v?.id?'已保存草稿可在我的发布继续编辑':'新内容请先保存草稿'}</small></div><div class="inline">${editable?'<button type="button" id="savePublish">保存草稿</button><button type="button" id="checkPublish">保存并运行检查</button><button type="button" class="primary" id="submitPublish">提交审核</button>':`<a class="button" data-route href="/publish?from=${v.id}">创建新版本</a>`}</div></div><p id="publishSave" class="muted"></p></form>
 ${kind==='plugin'&&editable?'<section class="detail-section"><h2>插件包</h2><p class="muted">tar.gz源码包包含公开plugin.json、pyproject.toml及实现，最大20MiB。选择包后上传，同时保存当前草稿；上传完成再检查。</p><form id="packageForm"><input type="file" name="package" aria-label="插件包" accept=".gz,.tgz" required><button>上传插件包</button></form><p id="packageInfo"></p></section>':''}<section class="detail-section" id="checkResult">${checkedReport(v||{})}${v?.state==='checking'?'<button type="button" id="recoverCheck">重新检查中断的请求</button><p class="muted">检查仍在进行时请等待；中断超过30秒可重试。</p>':''}</section>`;
 root.querySelector('#recoverCheck')?.addEventListener('click',e=>busy(e.target,async()=>{await api(`versions/${v.id}/check`,'POST',{revision:v.revision});location.reload()}));
 const form=root.querySelector('#publishForm');
 if(kind==='role'){const fields=form.querySelector('fieldset'),metadata=fields.firstElementChild;metadata.querySelector('h2').textContent='发布信息与版本';fields.insertBefore(metadata,fields.querySelector('#publishImages'))}
 const actions=form.querySelector('.footeractions');actions.classList.add('persistent-actions');root.append(actions);actions.append(root.querySelector('#publishSave'));
 const readImages=()=>images.map((im,i)=>({...im,name:form.elements.namedItem('image_name_'+i)?.value??im.name,caption:form.elements.namedItem('image_caption_'+i)?.value??im.caption}));
 function renderImages(){const wrap=root.querySelector('#imageEditor');if(!wrap)return;wrap.innerHTML=images.map((im,i)=>`<div class="image-edit-row"><img src="${esc(im.data)}" alt="${esc(im.name)}"><div>${field('image_name_'+i,'图片名称',im.name)}${field('image_caption_'+i,'图片说明',im.caption)}</div><button type="button" data-remove-image="${i}">移除</button></div>`).join('');wrap.querySelectorAll('[data-remove-image]').forEach(b=>b.onclick=()=>{images=readImages();images.splice(Number(b.dataset.removeImage),1);renderImages();markDirty()})}
 renderImages();
 const method=form.elements.reference_method;
 const configurationExpected={ok:true,result:{configuration_read:true,consumer_applied:true,disabled_fallback:true,restored:true}};
 function updateReferenceFields(){
   const configuration=method.value==='config_only';
   for(const name of ['reference_arguments','reference_input']){
     const input=form.elements[name];
     input.disabled=configuration;
     input.closest('label').hidden=configuration;
   }
   const expected=form.elements.reference_expected;
   expected.placeholder=configuration?JSON.stringify(configurationExpected,null,2):'';
 }
 if(method){updateReferenceFields();method.addEventListener('change',updateReferenceFields);}
 const readContent=()=>{const c={...content};for(const k of ['name','summary','description','purpose','license','changes','compatibility','steps','result','source_url','source_revision'])c[k]=form.elements.namedItem(k)?.value??c[k];for(const k of ['industries','dependencies','permissions'])c[k]=lines(form.elements.namedItem(k).value);c.images=readImages();c.icon=form.elements.namedItem('icon')?.value||content.icon;if(kind==='role'){c.role=readRole(form);c.name=c.role.name}else{const raw=form.elements.reference_input.value,expected=form.elements.reference_expected.value;const configuration=method.value==='config_only';const description=form.elements.reference_description.value;if(configuration?!description.trim()&&!expected.trim():!raw.trim()&&!expected.trim())c.reference_case=null;else{try{c.reference_case={description,method:method.value,arguments:configuration?'none':form.elements.reference_arguments.value,input:configuration?{}:JSON.parse(raw),expected:configuration&&!expected.trim()?configurationExpected:JSON.parse(expected)}}catch{throw Object.assign(new Error('参考输入与预期须是有效JSON'),{fields:{reference_input:'请检查JSON格式',reference_expected:'请检查JSON格式'}})}}}return c};
 const markDirty=()=>{dirty=true;root.querySelector('#publishSave').textContent='有尚未保存的修改';for(const id of ['savePublish','checkPublish','submitPublish'])root.querySelector('#'+id)?.classList.toggle('primary',id==='savePublish');root.querySelector('#submitPublish')?.setAttribute('disabled','')};form.addEventListener('input',markDirty);form.addEventListener('change',markDirty);if(kind==='role')bindRoleEditor(form,markDirty);
 const renderState=()=>{root.querySelector('#checkResult').innerHTML=checkedReport(v);const submit=root.querySelector('#submitPublish');if(submit)submit.disabled=!editable||v?.check_status!=='passed'||dirty;const checkButton=root.querySelector('#checkPublish');if(checkButton)checkButton.textContent=kind==='plugin'&&!v?.size?'上传插件包':'保存并运行检查';const primaryId=!v?.id||dirty?'savePublish':v?.check_status!=='passed'?'checkPublish':'submitPublish';for(const id of ['savePublish','checkPublish','submitPublish'])root.querySelector('#'+id)?.classList.toggle('primary',id===primaryId);root.querySelector('#packageInfo')&&(root.querySelector('#packageInfo').textContent=v?.size?`已保存 ${v.size} 字节 · SHA256 ${v.sha256}`:'尚未上传工件')};renderState();
 const save=async()=>{const next=readContent();if(!v?.id){v=await api('versions','POST',{id:form.elements.item_id.value,kind,version:form.elements.version.value,content:next,request_id:requestId});history.replaceState({},'',`/edit/${v.id}`);root.dataset.route=location.pathname+location.search;form.elements.item_id.readOnly=true;form.elements.version.readOnly=true;}else if(!equal(next,v.content)){v=await api('versions/'+v.id,'PUT',{revision:v.revision,content:next})}content=v.content;dirty=false;root.querySelector('#publishSave').textContent='草稿已保存到服务端 · '+date(v.updated);renderState();return v};
 form.addEventListener('submit',e=>e.preventDefault());root.querySelector('#savePublish')?.addEventListener('click',e=>busy(e.target,async()=>{await save();notify('草稿已保存')}));root.querySelector('#checkPublish')?.addEventListener('click',e=>busy(e.target,async()=>{await save();if(kind==='plugin'&&!v.size){root.querySelector('#packageForm').scrollIntoView({block:'center',behavior:'instant'});root.querySelector('#packageForm input').focus();notify('请先选择并上传插件包，上传后再运行检查');return;}root.querySelector('#checkResult').innerHTML='<p>正在检查；参考包在独立隔离进程中加载…</p>';v=await api(`versions/${v.id}/check`,'POST',{revision:v.revision});renderState();notify(v.check_status==='passed'?'检查通过，可提交审核':v.check.message,v.check_status!=='passed')}));root.querySelector('#submitPublish')?.addEventListener('click',e=>busy(e.target,async()=>{if(dirty)throw new Error('内容已修改，请保存并重新检查');v=await api(`versions/${v.id}/submit`,'POST',{revision:v.revision,check_id:v.check.at,request_id:submitRequestId});notify('已提交审核');location.assign('/workspace')}));
 root.querySelector('#cancelPublish').onclick=async e=>{e.preventDefault();try{if(v?.id&&dirty)await save();else if(dirty&&!confirm('新内容尚未保存，离开会丢失本次输入。是否离开？'))return;location.assign('/workspace')}catch(err){fieldErrors(err)}};
 root.querySelector('#packageForm')?.addEventListener('submit',e=>{e.preventDefault();busy(e.target.querySelector('button'),async()=>{await save();const f=e.target.elements.package.files[0];if(!f)throw new Error('请选择插件包');const data=new FormData();data.append('package',f);data.append('revision',v.revision);v=await api(`versions/${v.id}/upload`,'POST',data);renderState();notify('包已保存；请运行检查')})});
 root.querySelector('#imageUpload')?.addEventListener('change',async e=>{try{const files=[...e.target.files],added=[];if(images.length+files.length>6)throw new Error('最多6张图片');for(const f of files){if(f.size>3*1024*1024)throw new Error('图片超过3MiB');const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(f)});added.push({name:f.name.replace(/\.[^.]+$/,''),caption:'',data})}images=[...readImages(),...added];renderImages();markDirty()}catch(err){fieldErrors(err)}});
 return async()=>{if(v?.id&&dirty)await save();else if(dirty)throw new Error('请先保存新商品草稿，或使用取消按钮离开。')};
}
const auditLabels={created:'创建版本',saved:'保存草稿',uploaded:'上传工件',checked:'提交检查',
 submitted:'提交审核',rechecked:'审核复测',approve:'通过并发布',return:'退回修改',withdraw:'撤回分发',continue:'确认继续分发',retest_started:'发起复测',retest_late:'迟到结果已归档'};

export async function renderReview(root,user,identifier,context={}){
 if(!user.reviewer)throw new Error('当前账号没有审核权限');
 const params=new URLSearchParams(location.search);
 const requested=params.get('submission_id');
 const snapshotQuery=requested?'submission_id='+encodeURIComponent(requested):'';
 const [v,audit]=await Promise.all([
  api('versions/'+identifier+(requested?'?'+snapshotQuery:'')),
  api('versions/'+identifier+'/audit?limit=20'+(requested?'&'+snapshotQuery:'')),
 ]);
 if(context.active?.()===false)return;
 const c=v.content;
 const self=v.author_username===user.username;
 const back=context.back||'/operations?tab=review';
 const href=(submission)=>{
  const query=new URLSearchParams(params);
  if(submission)query.set('submission_id',submission);
  else query.delete('submission_id');
  return location.pathname+(query.size?'?'+query:'');
 };
 const history=v.submissions.length?`<div class="ops-context"><strong>送审轮次</strong>
  ${requested?`<a href="${esc(href(null))}" data-route>查看当前版本</a>`:''}
  ${v.submissions.map(row=>`<a href="${esc(href(row.id))}" data-route aria-current="${Number(requested)===row.id?'page':'false'}">#${row.id} · ${esc(stateLabels[row.state])} · ${date(row.created)}${row.reconstructed?' · 旧记录补建':''}</a>`).join('')}
 </div>`:'';
 const editable=!self&&!v.historical;
 const canRetest=editable&&v.kind==='plugin'&&['pending','published'].includes(v.state)&&
  !['running','failed','check_required'].includes(v.approval?.status)&&v.retest?.status!=='running';
 const testLink=`<a data-route href="/operations?tab=tests&version_id=${v.id}">测试记录</a>`;
 const snapshotArtifact=v.submission_id?'?submission_id='+v.submission_id:'';
 const comparison=v.comparison;
 const comparePanel=comparison?`<section class="detail-section" id="roleComparison"><h2>投稿查重</h2>
  <p>${comparison.matches.length?'发现可对照的角色，请核对职责与工作说明。':'未发现重复或近似角色。'}</p>
  ${comparison.matches.map(row=>`<details><summary>${esc(row.name)} · ${row.kind==='exact'?'完全相同':'可能重复'} · ${row.state==='published'?'已发布':'待审核'}</summary>
   <p>${esc(row.responsibility)}</p><p class="preserve">${esc(row.instructions)}</p></details>`).join('')}
  ${Object.entries(comparison.changes).map(([field,change])=>`<details><summary>${esc({name:'名称',responsibility:'职责',instructions:'工作说明'}[field])}变更</summary>
   <p>上一版 · ${esc(change.before)}</p><p>本版 · ${esc(change.after)}</p></details>`).join('')}
 </section>`:'';
 const reviewButtons=v.state==='pending'?`<button name="decision" value="return">退回修改</button>
  <button class="primary" name="decision" value="approve" ${v.approval?.approve&&!comparison?.exact_published?'':'disabled'}>通过并发布</button>`:
  v.state==='published'?`<button name="decision" value="withdraw">撤回本版分发</button>
   ${v.risk?'<button name="decision" value="continue">确认继续分发</button>':''}`:'';
 const fields={商品ID:v.item_id,简介:c.summary,完整介绍:c.description,行业:c.industries.join(' / '),
  用途:c.purpose,许可证:c.license,版本说明:c.changes,兼容范围:c.compatibility,源码地址:c.source_url,
  源码版本:c.source_revision,依赖:c.dependencies.join(' / '),所需权限:c.permissions.join(' / '),使用步骤:c.steps,输出结果:c.result};
 root.innerHTML=`<a class="back" href="${esc(back)}" data-route>‹　返回清单</a>
 <div class="pagehead"><div><h1>审核：${esc(c.name)}</h1><p>${tag(v.kind==='role'?'完整机器人配置':'工具插件')}
  ${tag('v'+v.version)} ${tag(stateLabels[v.state])} ${tag('作者 '+v.author)}</p></div><div class="small-art">${iconFor(v)}</div></div>
 ${history}
 <section class="detail-section" id="reviewEvidence"><h2>${v.submission_id?'送审快照 #'+v.submission_id:'确切工件与检查'}</h2>
  <p class="hash">SHA256 ${esc(v.sha256)} · ${v.size} 字节</p>
  <a class="button" href="/api/v1/versions/${v.id}/inspect-download${snapshotArtifact}">下载审核工件</a>
  ${v.kind==='plugin'?'<details><summary>查看本版参考用例</summary><pre>'+esc(JSON.stringify(c.reference_case||'未提供',null,2))+'</pre></details>':''}
  ${checkedReport(v)}
  ${v.approval?`<p role="status" class="ops-secondary">${esc(v.approval.message)}</p>`:''}
  ${v.retest?`<div class="ops-recheck"><p><span class="ops-pill" data-state="${esc(v.retest.status)}">
   ${esc(checkLabels[v.retest.status])}</span> 执行 #${v.retest.run_id} · ${esc(v.retest.message||'已登记执行')}</p>
   <details><summary>查看完整复测证据</summary><pre>${esc(JSON.stringify(v.retest,null,2))}</pre></details></div>`:''}
  ${v.kind==='plugin'?`<div class="inline">${canRetest?'<button type="button" id="recheck">重新运行参考测试</button>':''}
    ${v.retest?.status==='running'?'<button type="button" id="refreshRun">刷新复测状态</button>':''}${testLink}</div>`:''}
  ${editable&&v.retest?.status==='running'?`<form id="cancelRun" class="inline">
    <label>取消原因 <input name="reason" required maxlength="4000"></label><button>取消本次复测</button></form>`:''}
 </section>
 ${comparePanel}
 <form id="reviewForm" class="detail-section"><h2>审核决定</h2>
  <p class="muted">${esc(v.review_note||(v.historical?'当前打开的是历史送审快照。':self?'这是你自己的发布，不能自审。':'核对当前证据后填写审核意见。'))}</p>
  ${editable&&v.state==='published'?`<p class="muted">${v.fallback?'撤回后可分发 v'+esc(v.fallback.version):'撤回后没有可分发的旧版'}</p>`:''}
  ${v.risk?`<p class="ops-pill" data-state="failed">已发布复测失败 · 待处置</p><p>${esc(v.risk.message)}</p>`:''}
  ${editable&&reviewButtons?field('note','审核意见或撤回理由',context.note||'','textarea',true)
    +(comparison?.matches.length&&!comparison.exact_published?field('duplicate_reason','批准近似角色的理由','','textarea'):'' )
    +`<div class="inline">${reviewButtons}</div>`:''}
 </form>
 <section class="detail-section"><h2>商品与发布内容</h2><dl class="config-summary">${Object.entries(fields).map(([k,val])=>`<div><dt>${k}</dt><dd>${esc(val||'未提供')}</dd></div>`).join('')}</dl>
  <div class="review-images">${c.images.map(im=>`<figure><img src="${esc(im.data)}" alt="${esc(im.name)}"><figcaption>${esc(im.name)} · ${esc(im.caption)}</figcaption></figure>`).join('')||'<p class="muted">作者未提供介绍图片</p>'}</div></section>
 ${v.kind==='role'?`<section class="detail-section"><h2>全部角色配置</h2>${roleSummary(c.role)}</section>`:''}
 <section class="detail-section"><h2>版本操作记录</h2>
  ${audit.length?`<ol class="ops-audit">${audit.map(row=>`<li><strong>${esc(auditLabels[row.action]||row.action)}</strong>
  <span>${esc(row.actor)} · ${date(row.at)}</span>${row.detail?.reason?`<p class="preserve">${esc(row.detail.reason)}</p>`:''}</li>`).join('')}</ol>`:
  '<p class="muted">暂无记录。</p>'}</section>`;
 const form=root.querySelector('#reviewForm');
 const refresh=()=>{
  if(root.isConnected&&context.active?.()!==false)
   return renderReview(root,user,identifier,{...context,note:form.elements.note?.value});
 };
 const refreshRun=root.querySelector('#refreshRun');
 if(refreshRun)refreshRun.onclick=()=>busy(refreshRun,refresh);
 const recheck=root.querySelector('#recheck');
 if(recheck){
  const requestId=uid();
  recheck.onclick=()=>busy(recheck,async()=>{
   const approve=form.querySelector('[value="approve"]');
   if(approve)approve.disabled=true;
   try{
    const report=await api(`versions/${v.id}/recheck`,'POST',{revision:v.revision,submission_id:v.submission_id,request_id:requestId});
    notify(checkLabels[report.status]||'复测回执已保存');
    await refresh();
   }catch(error){if(error.status===409)await refresh();throw error}
  });
 }
 const cancel=root.querySelector('#cancelRun');
 if(cancel){
  const requestId=uid();
  cancel.onsubmit=event=>{event.preventDefault();busy(event.submitter,async()=>{
   await api(`operations/runs/${v.retest.run_id}/cancel`,'POST',{reason:cancel.elements.reason.value,request_id:requestId});
   await refresh();
  })};
 }
 let reviewKey, reviewPayload;
 form.onsubmit=event=>{
  event.preventDefault();
  if(!event.submitter)return;
  const decision=event.submitter.value;
  const input={revision:v.revision,submission_id:v.submission_id,decision,note:form.elements.note.value};
  if(decision==='approve'){
   input.evidence_id=v.approval.evidence_id;
   if(comparison){input.comparison_id=comparison.id;input.duplicate_reason=form.elements.duplicate_reason?.value||''}
  }
  if(decision==='withdraw')input.fallback_id=v.fallback?.id??null;
  if(decision==='continue')input.evidence_id=v.risk.evidence_id;
  const encoded=JSON.stringify(input);
  if(encoded!==reviewPayload){reviewPayload=encoded;reviewKey=uid()}
  busy(event.submitter,async()=>{
   try{await api(`versions/${v.id}/review`,'POST',{...input,request_id:reviewKey})}
   catch(error){if(error.status===409)await refresh();throw error}
   notify('审核决定已保存');
   if(context.navigate)await context.navigate(back);else location.assign(back);
  });
 };
}
