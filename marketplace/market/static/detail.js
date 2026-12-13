import {api,esc,tag,date,stateLabels,checkLabels,notify,fieldErrors,uid,busy} from './client.js';
import {assetIcon,robotAvatar} from './art.js';
import {avatarMap,roleSummary} from './role-editor.js';
import {installAction,readInstallStates} from './install-state.js';
import {renderToolOverview} from './product-guide.js';
export const iconFor=v=>(v.kind==='role'?robotAvatar(avatarMap[v.content?.role?.avatar||v.role?.avatar]||'lilac'):assetIcon({id:({chart:'data-analysis',search:'policy-search',document:'document-export'})[v.content.icon]||'document-export'}));
export async function renderDetail(root,slug,catalogUrl,user,lifecycle={save:async()=>{}}){
 const selected=new URLSearchParams(location.search).get('version');const v=await api('items/'+encodeURIComponent(slug)+(selected?'?version='+selected:''));const c=v.content,role=v.kind==='role',r=c.role,configuration=c.reference_case?.method==='config_only';
 const installed=role?null:await readInstallStates(user.host_app_origin,[v.item_id]);
 const images=c.images || [];
 const guide=null;
 const referenceCheck=guide?.verified && v.check_status==='passed'
  ?`<h3>本版验证</h3><p>${esc(guide.verified)}</p>`
  :`<h3>参考检查</h3><p>${esc(checkLabels[v.check_status])} · ${esc(v.check.message||'')}</p><p class="muted">${esc(v.check.reference?.environment?.runner||'')}</p>`;
 const unavailable=v.distribution_error==='artifact_mismatch'?'工件完整性异常，已暂停分发':'此版本已撤回';
 if(lifecycle.active?.()===false)return async()=>{};
 const previousKind=new URLSearchParams(catalogUrl.split('?')[1]).get('kind');
 const sameCatalog=(previousKind==='role')===role;
 const backUrl=sameCatalog?catalogUrl:role?'/?kind=role':'/';
 const installButton=(row,label)=>{
  if(!row.download_available)return `<button disabled>${esc(unavailable)}</button>`;
  if(!user.host_app_origin)return '<button disabled>尚未绑定主站</button>';
  const action=installAction(installed,v.item_id,row,label);
  if(action.disabled)return `<button class="button" disabled>${esc(action.label)}</button>`;
  const target=new URL('/',user.host_app_origin);
  target.search=new URLSearchParams({market_install:String(row.id),plugin:v.item_id,sha256:row.sha256});
  return `<a class="button primary" referrerpolicy="no-referrer" href="${esc(target.href)}">${esc(action.label)}</a>`;
 };
 const current=installed?.states?.[v.item_id];
 const installSummary=current?`<small>${esc('当前 v'+current.version+' · '+(current.enabled?'已启用':'未启用'))}</small>
  <small>来源：${current.source==='market'?'插件市场':'主站自带或单独部署'}</small>`:'';
 const adoptRole=()=>{
  if(!v.download_available)return `<button disabled>${esc(unavailable)}</button>`;
  if(!user.host_app_origin)return '<button disabled>尚未绑定主站</button>';
  const target=new URL('/',user.host_app_origin);
  target.search=new URLSearchParams({dsh_mode:'front',dsh_view:'plugin',dsh_entry:'plugin:ds-bot:front',dsh_plugin:'ds-bot',
   market_role:v.item_id,market_release:String(v.id),market_sha256:v.sha256});
  return `<a class="button primary" referrerpolicy="no-referrer" href="${esc(target.href)}">创建机器人</a>
   <details><summary>更多操作</summary><a class="button" href="/api/v1/versions/${v.id}/download">导出配置</a></details>`;
 };
 root.innerHTML=`<div class="detailpage ${role?'role-theme-'+esc(r?.avatar||'flow'):''}"><a class="back" href="${esc(backUrl)}" data-route>‹　${role?'返回角色目录':'返回插件目录'}</a><section class="${role?'role-intro-hero':'tool-intro-hero'}"><div class="detail-art ${role?'role-avatar':''}">${iconFor(v)}</div><div><span class="eyebrow">${esc(c.purpose)} / ${esc(c.industries.join(' / '))}</span><h1>${esc(c.name)}</h1><p class="muted">${esc(role?r.identity:guide?.summary||c.summary)}</p><div class="tags">${role?r.tags.map(tag).join(''):tag(configuration?'配置型插件':'工具插件')}${!role&&v.origin==='original'?tag('原厂插件'):''}${tag('作者 '+v.author)}${tag(v.version)}</div></div><div class="detail-action">${role?adoptRole():installButton(v,'安装')}${installSummary}
</div></section>
 ${role&&!v.download_available?`<div class="robot-copy-note">${esc(unavailable)}。已有私人草稿仍可使用。</div>`:role?`<div class="role-detail-columns" id="detail-overview"><section><h2>认识 ${esc(c.name)}</h2><p>${esc(r.responsibility)}</p><p class="preserve">${esc(c.description)}</p><div class="role-traits"><p><small>性格</small>${esc(r.personality)}</p><p><small>表达</small>${esc(r.conversation_style||'未指定')}</p><p><small>擅长</small>${esc(r.expertise||'未指定')}</p></div><h3>工作方式</h3><p class="preserve">${esc(r.instructions)}</p></section><section class="dialogue-example"><div><b>作者提供的对话示例</b><small>非实时生成</small></div><p>${esc(r.greeting)}</p><p class="preview-question">${esc(r.example_question)}</p><p>${esc(r.example_answer)}</p></section></div><section class="detail-section" id="detail-config"><h2>完整配置</h2>${publicRoleSummary(r)}<h3>待绑定清单</h3>${(v.bindings?.pending||[]).map(s=>`<div class="dependency-line"><b>${esc(s.id)}</b><span>${esc(s.reason)}</span></div>`).join('')||'<p class="muted">未声明技能；仍需在主站绑定模型和资料。</p>'}</section>`:`<section class="detail-section" id="detail-images"><h2>介绍图片</h2>${gallery(images)}<div class="two-columns" id="detail-overview">${renderToolOverview(c,guide)}<section class="requirements" id="detail-requirements"><h3>兼容与依赖</h3><p>${esc(guide?.compatibility||c.compatibility||'未声明')}</p>${c.dependencies.map(x=>`<p>${esc(x)}</p>`).join('')||'<p>未声明额外依赖</p>'}<h3>所需权限</h3>${c.permissions.map(x=>`<p>${esc(x)}</p>`).join('')||'<p>未声明额外权限</p>'}<h3>许可证</h3><p>${esc(c.license)}</p>${c.source_revision?`<h3>源码版本</h3><p class="hash">${esc(c.source_revision)}</p><p class="hash">${esc(c.source_url)}</p>`:''}${referenceCheck}</section></div></section>`}
 <section class="detail-section" id="detail-versions"><h2>${role?'配置版本':'插件版本'}</h2><div class="version-list">${v.versions.map(x=>`<div class="version-row"><div><a href="/items/${esc(slug)}?version=${x.id}" data-route><b>v${esc(x.version)}</b></a> ${tag(stateLabels[x.state])}<p>${esc(x.content.summary||'')}</p><small>${date(x.created)}</small></div><div>${!role?installButton(x,'安装此版本'):x.download_available?`<a class="button" href="/api/v1/versions/${x.id}/download">下载此版本</a>`:'<span class="muted">已停止分发</span>'}</div></div>`).join('')}</div><h3>本版变更</h3><p class="preserve">${esc(c.changes)}</p><details><summary>工件与检查记录</summary><dl class="metadata"><dt>摘要 SHA256</dt><dd class="hash">${esc(v.sha256)}</dd><dt>大小</dt><dd>${v.size} 字节</dd><dt>审核</dt><dd>${esc(v.reviewer||'未审核')} · ${esc(v.review_note)}</dd></dl><pre>${esc(JSON.stringify(v.check,null,2))}</pre></details></section>
 <section class="detail-section" id="detail-feedback"><h2>反馈与问题</h2><p class="muted">反馈绑定具体版本。请勿上传业务数据、账号密钥或客户文件。</p><div id="feedbackList">${v.feedback.map(f=>feedbackCard(f,user,v)).join('')||'<p class="muted">暂无反馈。</p>'}</div>${user.authenticated?`<form id="feedbackForm"><label class="form-field">反馈版本<select name="feedback_version">${v.versions.map(x=>`<option value="${x.id}" ${x.id===v.id?'selected':''}>v${esc(x.version)} · ${stateLabels[x.state]}</option>`).join('')}</select></label><label class="form-field">问题描述<textarea name="description" required></textarea><span data-error></span></label><label class="form-field">复现步骤<textarea name="steps"></textarea></label><div class="footeractions"><small id="feedbackSave">草稿按账号与版本保存在服务端</small><button class="primary">提交反馈</button></div></form>`:`<a class="button" href="/login?next=${encodeURIComponent(location.pathname+location.search)}" data-route>登录后反馈</a>`}</section></div>`;
 const page=root.querySelector('.detailpage');
 if(role){const media=document.createElement('section');media.className='detail-section';media.id='detail-images';media.innerHTML=`<h2>介绍图片</h2>${gallery(images)}<dl class="metadata"><dt>简介</dt><dd>${esc(c.summary)}</dd><dt>兼容范围</dt><dd>${esc(c.compatibility||'未声明')}</dd><dt>许可证</dt><dd>${esc(c.license)}</dd>${c.steps?`<dt>使用步骤</dt><dd class="preserve">${esc(c.steps)}</dd>`:''}${c.result?`<dt>输出结果</dt><dd class="preserve">${esc(c.result)}</dd>`:''}<dt>依赖与权限说明</dt><dd>${esc([...c.dependencies,...c.permissions].join('；')||'未声明额外要求')}</dd></dl>`;page.insertBefore(media,page.querySelector('#detail-versions'))}
 const layout=document.createElement('div');layout.className='detail-layout';const nav=document.createElement('nav');nav.className='detail-nav';nav.setAttribute('aria-label','详情章节');const topics=role?[['detail-overview','工作方式'],['detail-config','完整配置'],['detail-images','图片与信息'],['detail-versions','配置版本'],['detail-feedback','问题与反馈']]:[['detail-images','图片介绍'],['detail-overview','功能介绍'],['detail-requirements','使用要求'],['detail-versions','版本记录'],['detail-feedback','问题与反馈']];nav.innerHTML=topics.filter(([id])=>page.querySelector('#'+id)).map(([id,label],i)=>`<a href="#${id}" class="${i?'':'active'}">${label}</a>`).join('');const body=document.createElement('div');body.className='detail-content';let sibling=page.querySelector('.role-detail-columns,.detail-section');while(sibling){const next=sibling.nextElementSibling;body.append(sibling);sibling=next}layout.append(nav,body);page.append(layout);nav.querySelectorAll('a').forEach(a=>a.addEventListener('click',()=>{nav.querySelectorAll('a').forEach(x=>x.classList.toggle('active',x===a))}));
 bindGallery(root,images);
 let cleanup=async()=>{};
 if(user.authenticated){
  const form=root.querySelector('#feedbackForm');let versionId=v.id,revision=0,timer,dirty=false,key=uid(),saving=Promise.resolve(),editGeneration=0;
  const load=async()=>{const d=await api(`private/${versionId}/feedback`);revision=d.revision;form.elements.description.value=d.content.description||'';form.elements.steps.value=d.content.steps||'';dirty=false};await load();
  const save=()=>{clearTimeout(timer);saving=saving.catch(()=>{}).then(async()=>{if(!dirty)return;const captured=editGeneration,data={description:form.elements.description.value,steps:form.elements.steps.value};const d=await api(`private/${versionId}/feedback`,'PUT',{revision,content:data});revision=d.revision;if(captured===editGeneration)dirty=false;form.querySelector('#feedbackSave').textContent=dirty?'正在保存后续修改…':'草稿已保存到服务端'});return saving};
  form.addEventListener('input',()=>{dirty=true;editGeneration++;form.querySelector('#feedbackSave').textContent='正在保存草稿…';clearTimeout(timer);timer=setTimeout(()=>save().catch(fieldErrors),500)});
  form.elements.feedback_version.addEventListener('change',async()=>{try{await save();versionId=Number(form.elements.feedback_version.value);key=uid();await load()}catch(e){fieldErrors(e)}});
  let submittedDraft;
  form.addEventListener('submit',event=>{
   event.preventDefault();
   busy(event.submitter,async()=>{
    const controls=[form.elements.description,form.elements.steps,form.elements.feedback_version];
    controls.forEach(control=>control.disabled=true);
    try{
     await save();
     const data={version_id:versionId,draft_revision:revision,
      description:form.elements.description.value,steps:form.elements.steps.value};
     const payload=JSON.stringify(data);
     if(submittedDraft!==payload){key=uid();submittedDraft=payload}
     await api('feedback','POST',{...data,request_id:key});
     notify('反馈已提交');
     lifecycle.save=async()=>{};
     await renderDetail(root,slug,catalogUrl,user,lifecycle);
    }finally{controls.forEach(control=>control.disabled=false)}
   });
  });
  root.querySelectorAll('[data-reply]').forEach(form=>{
   bindFeedbackAction(form,async()=>{
    await save();
    await renderDetail(root,slug,catalogUrl,user,lifecycle);
   });
  });
  cleanup=save;
 }
 lifecycle.save=cleanup;return async()=>lifecycle.save();
}
function gallery(images=[]){if(!images.length)return '<div class="missing-images">作者尚未提供介绍图片</div>';return `<div class="gallery-main"><button type="button" id="openImage" aria-label="放大介绍图"><img src="${esc(images[0].data)}" alt="${esc(images[0].name)}"></button><p id="imageCaption">${esc(images[0].caption)}</p></div><div class="gallery-thumbs">${images.map((im,i)=>`<button type="button" data-image="${i}" aria-label="介绍图：${esc(im.name)}" aria-pressed="${i===0}"><img src="${esc(im.data)}" alt=""><span>${esc(im.name)}</span></button>`).join('')}</div>`}
function bindGallery(root,images){if(!images.length)return;let index=0;const zoom=document.querySelector('#zoom');const display=()=>{root.querySelector('.gallery-main img').src=images[index].data;root.querySelector('.gallery-main img').alt=images[index].name;root.querySelector('#imageCaption').textContent=images[index].caption;root.querySelectorAll('[data-image]').forEach(el=>el.setAttribute('aria-pressed',Number(el.dataset.image)===index));zoom.querySelector('img').src=images[index].data;zoom.querySelector('img').alt=images[index].name;const caption=zoom.querySelector('figcaption');caption.textContent=images[index].name+' · '+images[index].caption;if(images[index].original){const original=document.createElement('a');original.href=images[index].data;original.target='_blank';original.rel='noopener noreferrer';original.textContent='查看原图';caption.append('　',original)}};root.querySelectorAll('[data-image]').forEach(el=>el.addEventListener('click',()=>{index=Number(el.dataset.image);display()}));root.querySelector('#openImage').onclick=()=>{display();zoom.showModal()};document.querySelector('#closeZoom').onclick=()=>zoom.close();document.querySelector('#prevImage').onclick=()=>{index=(index+images.length-1)%images.length;display()};document.querySelector('#nextImage').onclick=()=>{index=(index+1)%images.length;display()};zoom.onkeydown=e=>{if(e.key==='ArrowRight'){e.preventDefault();document.querySelector('#nextImage').click()}if(e.key==='ArrowLeft'){e.preventDefault();document.querySelector('#prevImage').click()}};zoom.onclose=()=>root.querySelector('#openImage')?.focus()}
export function feedbackAction(f, options=[]){
 const explanation=f.state==='answered';
 const actions=f.state==='resolved'?[['open','重开反馈']]:[['answered','保存答复'],...(explanation?[['resolved','确认结案']]:[])];
 return `<form data-reply="${f.id}" data-revision="${f.revision}">
  <label class="form-field">${f.state==='resolved'?'重开理由':'答复或结案依据'}
   <textarea name="reply" required maxlength="10000"></textarea></label>
  ${explanation?`<div class="inline">
   <label>结案方式 <select name="resolution_kind"><option value="explanation">说明结案</option>
    ${options.length?'<option value="fixed_version">修复版本结案</option>':''}</select></label>
   ${options.length?`<label data-fix hidden>修复版本 <select name="fix_version_id"><option value="">请选择</option>
    ${options.map(row=>`<option value="${row.id}">v${esc(row.number)}</option>`).join('')}</select></label>`:''}
  </div>`:''}
  <div class="inline">${actions.map(([state,label])=>`<button name="transition" value="${state}">${label}</button>`).join('')}</div>
 </form>`;
}

export function bindFeedbackAction(form,onSaved){
 let key, previous;
 const kind=form.elements.resolution_kind;
 if(kind)kind.onchange=()=>{
  const fix=form.querySelector('[data-fix]');
  if(fix)fix.hidden=kind.value!=='fixed_version';
 };
 form.onsubmit=event=>{
  event.preventDefault();
  if(!event.submitter)return;
  const transition=event.submitter.value;
  const fields={transition,text:form.elements.reply.value,revision:Number(form.dataset.revision)};
  if(transition==='resolved'){
   fields.resolution_kind=kind.value;
   if(kind.value==='fixed_version')fields.fix_version_id=Number(form.elements.fix_version_id.value)||null;
  }
  const encoded=JSON.stringify(fields);
  if(encoded!==previous){previous=encoded;key=uid()}
  busy(event.submitter,async()=>{
   const response=await api(`feedback/${form.dataset.reply}/reply`,'POST',{...fields,request_id:key});
   notify('反馈处理已保存');
   await onSaved(response);
  });
 };
}

export function feedbackResolution(f){
 if(f.state!=='resolved')return '';
 if(f.resolution?.kind==='fixed_version')
  return `<p>修复版本 v${esc(f.resolution.version)} · 结案回复 #${f.resolution.reply_id}</p>`;
 return `<p>${f.resolution?.kind==='explanation'?'说明结案 · 回复 #'+f.resolution.reply_id:'历史结案记录'}</p>`;
}

function feedbackCard(f,user,version){
 const canReply=user.authenticated&&(user.reviewer||user.username===version.author_username);
 const options=version.versions.filter(row=>row.state==='published'&&row.id!==f.version_id)
  .map(row=>({id:row.id,number:row.version}));
 return `<article class="feedback-card"><div><b>${esc(f.author)}</b> ${tag('v'+f.version)}
  ${tag(({open:'待处理',answered:'已答复',resolved:'已解决'})[f.state])}<small>${date(f.created)}</small></div>
  <p class="preserve">${esc(f.description)}</p>${f.steps?`<p class="muted preserve">复现：${esc(f.steps)}</p>`:''}
  ${f.replies.map(r=>`<div class="reply"><b>${esc(r.author)}</b><p class="preserve">${esc(r.text)}</p>
   <small>${date(r.at)}</small></div>`).join('')}${feedbackResolution(f)}
  ${canReply?feedbackAction(f,options):''}</article>`;
}

function publicRoleSummary(role){
 return `<details class="complete-config"><summary>查看全部角色配置字段</summary>${roleSummary(role)}</details>`;
}
