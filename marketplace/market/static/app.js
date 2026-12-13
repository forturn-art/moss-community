import {api,esc,uid,notify,fieldErrors,busy,tag,date,empty,setCustomerHost} from './client.js';
import {renderDetail,iconFor} from './detail.js';
import {renderWorkspace,renderPublish,renderReview} from './workspace.js';
import {roleEditor,bindRoleEditor,readRole} from './role-editor.js';
import {renderDeveloper} from './developer.js';
import {renderTrial} from './trial.js';
import {renderOperations} from './market_ops.js';
import {readInstallStates} from './install-state.js';
const root=document.querySelector('#app');
const directoryHeader=document.querySelector('#directoryHeader');
const siteHeader=directoryHeader.parentElement;
const siteFooter=document.querySelector('.site-footer');
const marketBrand=siteHeader.querySelector('.brand');
const marketLinks=siteHeader.querySelector('.site-links');
const marketAccount=siteHeader.querySelector('#account');
const catalogUtility=document.createElement('div');
catalogUtility.className='catalog-utility';

function placeMarketNavigation(inCatalog) {
 if(inCatalog && !catalogUtility.isConnected){
  catalogUtility.append(marketBrand,marketLinks);
  directoryHeader.before(marketAccount);
  siteFooter.prepend(catalogUtility);
 }else if(!inCatalog && catalogUtility.isConnected){
  directoryHeader.before(marketBrand);
  siteHeader.append(marketLinks,marketAccount);
  catalogUtility.remove();
 }
}
placeMarketNavigation(location.pathname==='/');
marketBrand.addEventListener('click',event=>{
 if(catalogUtility.isConnected&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey&&!event.button)
  window.scrollTo({top:0,behavior:'instant'});
});
let user={authenticated:false},cleanup=async()=>{},catalogUrl=sessionStorage.getItem('market-catalog-url')||'/',catalogScroll=0,renderGeneration=0;
function loginUrl(){return '/login?next='+encodeURIComponent(location.pathname+location.search)}
function loginDestination(){
 const workspace=user.reviewer?'/operations':user.publisher?'/workspace':'/';
 const candidate=location.pathname==='/login'
  ? new URLSearchParams(location.search).get('next') : location.pathname+location.search;
 try{
  const target=new URL(candidate||'/',location.origin);
  if(target.origin===location.origin&&target.pathname!=='/login'){
   if(target.pathname==='/'&&workspace!=='/')return workspace;
   return target.pathname+target.search+target.hash;
  }
 }catch{}
 return workspace;
}
async function account(){user=await api('session');
 const incoming=new URLSearchParams(location.hash.slice(1)).get('host');
 const selected=incoming||sessionStorage.getItem('market-host-origin');
 if(selected && [user.host_app_origin,...(user.host_app_aliases||[])].includes(selected)){
  user.host_app_origin=selected;
  sessionStorage.setItem('market-host-origin',selected);
 }
 if(incoming)history.replaceState({},'',location.pathname+location.search);
 setCustomerHost(user.host_app_origin);
 document.querySelector('#account').innerHTML=user.authenticated?`<span>${esc(user.display_name)}</span><button id="logout">退出</button>`:`<a class="button" href="${esc(loginUrl())}" data-route>登录市场</a>`;document.querySelector('#trialNav').hidden=!user.authenticated;document.querySelector('#workspaceNav').hidden=!user.publisher;document.querySelector('#reviewNav').hidden=!user.reviewer;document.querySelector('#draftNav').hidden=!user.authenticated;document.querySelector('#logout')?.addEventListener('click',async()=>{try{++renderGeneration;await cleanup();cleanup=async()=>{};const result=await api('logout','POST',{});if(result.logout_url){window.location.assign(result.logout_url);return;}await account();await navigate('/')}catch(e){fieldErrors(e)}})}
async function navigate(url,replace=false){try{await cleanup();cleanup=async()=>{};if(location.pathname==='/')catalogScroll=scrollY;if(replace)history.replaceState({},'',url);else history.pushState({},'',url);await render();window.scrollTo(0,location.pathname==='/'?catalogScroll:0)}catch(e){fieldErrors(e)}}
document.addEventListener('click',e=>{const a=e.target.closest('a[data-route]');if(!a||e.ctrlKey||e.metaKey||e.shiftKey||e.button)return;e.preventDefault();navigate(a.getAttribute('href'))});
window.addEventListener('pageshow',event=>{if(event.persisted)void render().catch(fieldErrors)});
window.addEventListener('popstate',async()=>{if(location.pathname+location.search===root.dataset.route)return;try{await cleanup();cleanup=async()=>{};await render();window.scrollTo(0,location.pathname==='/'?catalogScroll:0)}catch(e){fieldErrors(e)}});
async function render(){root.dataset.route=location.pathname+location.search;const generation=++renderGeneration;const route=location.pathname+location.search;const active=()=>generation===renderGeneration&&route===location.pathname+location.search;if(location.pathname!=='/'){placeMarketNavigation(false);directoryHeader.hidden=true;directoryHeader.replaceChildren()}document.querySelectorAll('.site-links a').forEach(a=>a.classList.toggle('active',a.pathname===location.pathname));try{let path=location.pathname.split('/').filter(Boolean),params=new URLSearchParams(location.search);root.setAttribute('aria-busy','true');if(!user.authenticated)document.querySelector('#account a')?.setAttribute('href',loginUrl());if(!path.length){const dispose=await catalog(params,active);if(generation===renderGeneration)cleanup=dispose;else await dispose()}else if(path[0]==='items'){const dispose=await renderDetail(root,decodeURIComponent(path[1]),catalogUrl,user,{navigate,active});if(active())cleanup=dispose}else if(path[0]==='login')loginPage();else if(path[0]==='workspace')await renderWorkspace(root,user);else if(path[0]==='reviews')await renderOperations(root,user,new URLSearchParams({tab:'review'}),navigate,active);else if(path[0]==='publish')cleanup=await renderPublish(root,user,null,params);else if(path[0]==='edit')cleanup=await renderPublish(root,user,path[1],params);else if(path[0]==='review')await renderReview(root,user,path[1]);else if(path[0]==='developers')await renderDeveloper(root,user,active);else if(path[0]==='trial'){if(user.authenticated)await renderTrial(root,path[1],active);else loginPage()}else if(path[0]==='operations')await renderOperations(root,user,params,navigate,active);else if(path[0]==='copy')cleanup=await copyPage(path[1]);else if(path[0]==='drafts')await drafts();else root.innerHTML='<h1>页面不存在</h1><a href="/" data-route>返回目录</a>';}catch(e){if(!active())return;placeMarketNavigation(false);directoryHeader.hidden=true;directoryHeader.replaceChildren();root.innerHTML=`<div class="empty"><h2>暂时未能打开页面</h2><p>${esc(e.message)}</p><button id="retry">重试</button> <a class="button" href="/" data-route>返回市场</a></div>`;root.querySelector('#retry').onclick=render}finally{if(generation===renderGeneration)root.removeAttribute('aria-busy')}}
async function catalog(params, routeActive) {
 const vocab=await api('vocabulary');
 if(!routeActive())return async()=>{};

 const rememberUrl=()=>{
  catalogUrl='/'+(params.size?'?'+params:'');
  sessionStorage.setItem('market-catalog-url',catalogUrl);
 };
 rememberUrl();
 const industry=params.get('industry')||'全部行业';
 const roleOnly=params.get('kind')==='role';
 const kind=roleOnly?'role':'plugin';
 const sectionName=roleOnly?'机器人角色':'插件';
 const catalogLink=target=>{
  const next=new URLSearchParams(params);
  if(target==='role')next.set('kind','role');
  else next.delete('kind');
  next.delete('page');
  return '/'+(next.size?'?'+next:'');
 };
 const resetUrl=roleOnly?'/?kind=role':'/';
 const previousFilters=root.querySelector('.catalog-filter-menu[open]');
 const keepFiltersOpen=previousFilters?.dataset.kind===kind;
 const previousFocus=keepFiltersOpen&&previousFilters.contains(document.activeElement)
  ? document.activeElement : null;
 const filterButton=(key,value,label,selected)=>`<button type="button" data-${key}="${esc(value)}" class="${selected?'on':''}" aria-pressed="${selected}">${key==='industry' && value!=='全部行业' ? industryBadge(value) : esc(label)}</button>`;

 placeMarketNavigation(true);
 directoryHeader.innerHTML=`<nav class="catalog-tabs" aria-label="市场目录">
    <a href="${esc(catalogLink('plugin'))}" data-catalog-tab="plugin" ${roleOnly?'':'aria-current="page"'}>插件</a>
    <a href="${esc(catalogLink('role'))}" data-catalog-tab="role" ${roleOnly?'aria-current="page"':''}>机器人角色</a>
 </nav>`;
 directoryHeader.hidden=false;

 root.innerHTML=`<div class="catalog-home" data-catalog-kind="${kind}">
  <div class="catalog-tools">
   <form class="catalog-search" role="search">
    <span class="catalog-search-icon" aria-hidden="true"></span>
    <input class="search" id="query" aria-label="搜索${sectionName}" placeholder="搜索${sectionName}" value="${esc(params.get('q')||'')}">
    <button type="button" class="search-clear" aria-label="清空搜索" ${params.get('q')?'':'hidden'}>×</button>
   </form>
   <details class="catalog-filter-menu" data-kind="${kind}" ${keepFiltersOpen?'open':''}>
    <summary>筛选</summary>
    <div class="catalog-filters">
   <div class="catalog-industry">
    <span class="catalog-filter-label" id="catalogIndustryLabel">行业</span>
    <div class="industry-tabs" role="group" aria-labelledby="catalogIndustryLabel">${['全部行业',...vocab.industries].map(value=>filterButton('industry',value,value==='全部行业'?'全部':value,value===industry)).join('')}</div>
    ${industry!=='全部行业'&&industry!=='通用'?`<label class="catalog-general"><input id="general" type="checkbox" ${params.get('general')!=='false'?'checked':''}>包含通用</label>`:''}
   </div>
   <div class="filter-extra">
    <label>用途 <select id="purpose" aria-label="按用途筛选">${['全部',...vocab.purposes].map(value=>`<option ${value===(params.get('purpose')||'全部')?'selected':''}>${esc(value)}</option>`).join('')}</select></label>
    <label>排序 <select id="sort" aria-label="作品排序"><option value="recent">最近发布</option><option value="name" ${params.get('sort')==='name'?'selected':''}>名称</option></select></label>
    <button type="button" id="resetFilters" hidden>清除筛选</button>
   </div>
    </div>
   </details>
  </div>
  <div id="catalogFeatured"></div>
  <section id="catalogResults" aria-labelledby="catalogResultsTitle">
   <div class="resulthead"><h2 id="catalogResultsTitle">全部${sectionName}</h2><span id="catalogCount"></span></div>
   <div id="catalogEntries"><p class="muted">正在读取目录…</p></div>
  </section>
 </div>`;

 const home=root.querySelector('.catalog-home');
 const query=home.querySelector('#query');
 const clearSearch=home.querySelector('.search-clear');
 const filterMenu=home.querySelector('.catalog-filter-menu');
 const filterSummary=filterMenu.querySelector('summary');
 const closeFiltersOutside=event=>{
  if(filterMenu.open&&!filterMenu.contains(event.target))filterMenu.open=false;
 };
 const closeFiltersOnEscape=event=>{
  if(event.key!=='Escape'||!filterMenu.open)return;
  event.preventDefault();
  filterMenu.open=false;
  filterSummary.focus({preventScroll:true});
 };
 document.addEventListener('click',closeFiltersOutside);
 filterMenu.addEventListener('keydown',closeFiltersOnEscape);
 const reset=home.querySelector('#resetFilters');
 const purpose=home.querySelector('#purpose');
 const sort=home.querySelector('#sort');
 const feature=home.querySelector('#catalogFeatured');
 const count=home.querySelector('#catalogCount');
 const entries=home.querySelector('#catalogEntries');
 let timer,requestCount=0,mounted=true;

 const updateReset=()=>{
  const filtersActive=industry!=='全部行业'||purpose.value!=='全部'||sort.value!=='recent';
  reset.hidden=!(query.value.trim()||filtersActive);
  filterSummary.classList.toggle('has-filters',filtersActive);
  if(filtersActive)filterSummary.setAttribute('aria-label','筛选（已应用）');
  else filterSummary.removeAttribute('aria-label');
 };
 const draw=async()=>{
  const index=++requestCount;
  const current=()=>mounted&&home.isConnected&&index===requestCount;
  entries.setAttribute('aria-busy','true');
  try {
   const request=new URLSearchParams(params);
   request.set('kind',kind);
   const data=await api('catalog?'+request);
   if(!current())return;
   feature.innerHTML=data.recommended?.length?`
    <section class="catalog-featured" aria-label="推荐${sectionName}">
     <h2>推荐</h2>
     <div class="catalog-feature-grid">${data.recommended.map(featureCard).join('')}</div>
    </section>`:'';
   count.textContent=data.total+' 项';
   entries.innerHTML=data.items.length
    ? `<div class="${roleOnly?'roles-grid':'productgrid'}">${data.items.map(card).join('')}</div>`
    : '<div class="catalog-message"><h3>没有找到匹配的商品</h3><button class="button" id="resetEmpty">清除搜索与筛选</button></div>';
   if(data.pages>1){
    entries.insertAdjacentHTML('beforeend',`<div class="pagination" aria-label="目录分页">
     ${data.page>1?`<button data-page="${data.page-1}">上一页</button>`:''}
     <span>第 ${data.page} / ${data.pages} 页</span>
     ${data.page<data.pages?`<button data-page="${data.page+1}">下一页</button>`:''}
    </div>`);
   }
   entries.querySelector('#resetEmpty')?.addEventListener('click',()=>navigate(resetUrl));
   entries.querySelectorAll('[data-page]').forEach(button=>button.onclick=()=>change('page',button.dataset.page));
   if(!roleOnly){
    const byItem=[...data.items,...(data.recommended||[])];
    void readInstallStates(user.host_app_origin,byItem.map(item=>item.item_id)).then(readback=>{
     if(!current() || readback.status!=='ready')return;
     for(const label of home.querySelectorAll('[data-install-state]')){
      const status=readback.states?.[label.dataset.installState];
      if(status)label.textContent='已安装';
      label.hidden=!status;
     }
    });
   }
  } catch {
   if(!current())return;
   feature.replaceChildren();
   count.textContent='';
   entries.innerHTML='<div class="catalog-message"><h3>暂时无法读取目录</h3><button class="button" id="retryCatalog">重试</button></div>';
   entries.querySelector('#retryCatalog').onclick=draw;
  } finally {
   if(current())entries.removeAttribute('aria-busy');
  }
 };

 const setParam=(key,value)=>{
  if(value)params.set(key,value);
  else params.delete(key);
 };
 const rememberQuery=()=>setParam('q',query.value.trim());
 const change=(key,value)=>{
  clearTimeout(timer);
  if(key!=='page')params.delete('page');
  setParam(key,value);
  rememberQuery();
  rememberUrl();
  history.replaceState({},'',catalogUrl);
  root.dataset.route=location.pathname+location.search;
  if(!user.authenticated)document.querySelector('#account a')?.setAttribute('href',loginUrl());
  directoryHeader.querySelectorAll('[data-catalog-tab]').forEach(link=>link.href=catalogLink(link.dataset.catalogTab));
  updateReset();
  draw();
 };
 home.querySelectorAll('[data-industry]').forEach(button=>button.onclick=()=>{
  if(button.getAttribute('aria-pressed')==='true')return;
  clearTimeout(timer);
  setParam('industry',button.dataset.industry);
  rememberQuery();
  params.delete('page');
  navigate('/?'+params);
 });
 directoryHeader.querySelectorAll('[data-catalog-tab]').forEach(link=>link.onclick=event=>{
  if(event.metaKey||event.ctrlKey||event.shiftKey||event.altKey||event.button)return;
  event.preventDefault();
  if(link.dataset.catalogTab===kind)return;
  clearTimeout(timer);
  rememberQuery();
  const target=link.dataset.catalogTab;
  const switching=navigate(catalogLink(target));
  if(event.detail===0)switching.then(()=>{
   directoryHeader.querySelector(`[data-catalog-tab="${target}"][aria-current="page"]`)?.focus({preventScroll:true});
  });
 });
 home.querySelector('.catalog-search').onsubmit=event=>{
  event.preventDefault();
  change('q',query.value.trim());
 };
 query.oninput=()=>{
  clearSearch.hidden=!query.value;
  updateReset();
  clearTimeout(timer);
  timer=setTimeout(()=>change('q',query.value.trim()),200);
 };
 clearSearch.onclick=()=>{
  query.value='';
  clearSearch.hidden=true;
  change('q','');
  query.focus();
 };
 purpose.onchange=event=>change('purpose',event.target.value);
 sort.onchange=event=>change('sort',event.target.value);
 home.querySelector('#general')?.addEventListener('change',event=>change('general',String(event.target.checked)));
 reset.onclick=()=>navigate(resetUrl);
 updateReset();
 if(previousFocus){
  const currentIndustry=filterMenu.querySelector('[data-industry][aria-pressed="true"]');
  const focusTarget=previousFocus.matches('[data-industry]')?currentIndustry:filterSummary;
  focusTarget?.focus({preventScroll:true});
 }
 draw();
 return async()=>{
  mounted=false;
  clearTimeout(timer);
  document.removeEventListener('click',closeFiltersOutside);
 };
}
// The text supplies the accessible name; the symbol distinguishes sectors at a glance.
const industryMarks = new Map([
 ['通用', ['general', 'M3 3h5v5H3zM12 3h5v5h-5zM3 12h5v5H3zM12 12h5v5h-5z']],
]);
function industryBadge(name) {
 const [tone, path] = industryMarks.get(name) || ['general','M3 3h7l7.5 7.5-7 7L3 10zM6.5 6.5h.2'];
 return `<span class="industry-badge industry-${tone}"><svg aria-hidden="true" width="13" height="13" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg>${esc(name)}</span>`;
}
function industryTags(content) {
 return `<span class="industry-tags">${content.industries.map(industryBadge).join('')}</span>`;
}
function installedTag(item){
 return item.kind==='plugin'?` <small class="tag" data-install-state="${esc(item.item_id)}" hidden></small>`:'';
}
function featureCard(item) {
 return `<a class="catalog-feature" href="/items/${encodeURIComponent(item.item_id)}" data-route>
  <span class="catalog-feature-icon" aria-hidden="true">${iconFor(item)}</span>
  <span class="catalog-feature-copy">${industryTags(item.content)}<strong>${esc(item.content.name)}${installedTag(item)}</strong><span class="catalog-feature-summary">${esc(item.kind==='role' ? item.role.identity : item.content.summary)}</span></span>
  <span class="product-link" aria-hidden="true">›</span>
 </a>`;
}
function card(v){
 const c=v.content;
 if(v.kind==='role')return `<a href="/items/${encodeURIComponent(v.item_id)}" data-route class="role-product catalog-role-row" aria-label="查看${esc(c.name)}">
 <div class="product-icon" aria-hidden="true">${iconFor(v)}</div>
 <div class="catalog-role-copy">
  <h3>${esc(c.name)}</h3>
  ${industryTags(c)}
  <p>${esc(v.role.identity)}</p>
 </div>
 <span class="product-link" aria-hidden="true">›</span>
 </a>`;
 return `<a href="/items/${encodeURIComponent(v.item_id)}" data-route class="product" aria-label="查看${esc(c.name)}">
  <div class="product-icon" aria-hidden="true">${iconFor(v)}</div>
  <div><h3>${esc(c.name)}${installedTag(v)}</h3>${industryTags(c)}<p>${esc(c.summary)}</p></div>
  <span class="product-link" aria-hidden="true">›</span>
 </a>`;
}
function loginPage(){
 if(user.federated_login){window.location.assign(location.pathname==='/login'?location.href:loginUrl());return;}
 const next=new URLSearchParams(location.search).get('next')||'/';
 const appLogin='/oidc/login?next='+encodeURIComponent(next);
 root.innerHTML=`<div class="login-page"><h1>登录市场</h1>${user.federated_available?`<p><a class="button primary" href="${esc(appLogin)}">使用 Moss Agent 登录</a></p><p class="muted">尚未关联 Moss Agent 的账号可继续使用原市场账号。</p>`:'<p class="muted">市场使用独立账号。</p>'}<form id="loginForm">
  <label class="form-field">用户名<input name="username" autocomplete="username" required></label>
  <label class="form-field">密码<input name="password" type="password" autocomplete="current-password" required></label>
  <div id="marketVerification" hidden><label class="form-field">验证码<input name="answer" inputmode="numeric" maxlength="5" autocomplete="off"></label>
   <img width="180" height="52" alt="图形验证码，也可以用播放器听取数字">
   <audio controls preload="none" aria-label="听取验证码数字" style="max-width:100%"></audio></div>
  <p id="marketLoginError" role="alert" hidden></p><button class="primary" type="submit">登录</button>
 </form><p class="muted">使用市场账号登录；如需发布或审核权限，请联系市场管理员。</p></div>`;
 const form=root.querySelector('#loginForm'), button=form.querySelector('button');
 const verification=form.querySelector('#marketVerification'), error=form.querySelector('#marketLoginError');
 const username=form.elements.username, answer=form.elements.answer;
 let challenge=null, retryUntil=0, pending=false, timer=0;
 function message(text){error.hidden=!text;error.textContent=text}
 function showChallenge(value){
  challenge=value;verification.hidden=!value;answer.value='';
  for(const [selector,key] of [['img','image'],['audio','audio']]){
   const media=verification.querySelector(selector);
   if(value)media.src=value[key];else media.removeAttribute('src');
  }
  if(value)answer.focus();
 }
 function tick(){
  const seconds=Math.max(0,Math.ceil((retryUntil-Date.now())/1000));
  button.disabled=pending||!!seconds;
  button.textContent=pending?'登录中…':seconds?seconds+' 秒后重试':'登录';
  if(!seconds||!form.isConnected)clearInterval(timer);
 }
 username.addEventListener('input',()=>{showChallenge(null);retryUntil=0;message('');tick()});
 form.addEventListener('submit',async event=>{
  event.preventDefault();if(pending||retryUntil>Date.now())return;
  if(challenge&&!/^[0-9]{5}$/.test(answer.value)){message('请输入 5 位验证码。');answer.focus();return;}
  const submittedUsername=username.value;
  pending=true;message('');tick();
  try{
   await api('session','POST',{username:submittedUsername,password:form.elements.password.value,
    ...(challenge?{challenge_id:challenge.id,challenge_answer:answer.value}:{})});
   if(form.isConnected){
    await account();
    if(form.isConnected)await navigate(loginDestination());
   }
  }catch(reason){
   if(!form.isConnected||username.value!==submittedUsername)return;
   if(reason.code==='login_challenge_required')showChallenge(reason.detail.challenge);
   if(reason.code==='login_retry_later'){
    showChallenge(null);retryUntil=Date.now()+Math.min(reason.detail.retry_after,30)*1000;
    clearInterval(timer);timer=setInterval(tick,250);
   }
   message(reason.message||'登录未完成。');
  }finally{pending=false;tick();}
 });
}
async function copyPage(identifier){
 if(!user.authenticated){loginPage();return async()=>{}}const d=await api(`private/${identifier}/role`),tools=(await api('catalog?kind=plugin')).items;let revision=d.revision,timer,dirty=false,saving=Promise.resolve(),editGeneration=0;
 root.innerHTML=`<a class="back" href="/items/${encodeURIComponent(d.source.item_id)}" data-route>‹　返回机器人介绍</a><div class="pagehead"><div><h1>复制为我的角色配置</h1><p class="muted">保留来源和完整配置，编辑后的草稿只属于当前市场账号。主站创建后续接线。</p></div></div><form id="copyForm">${roleEditor(d.content,tools,true)}<div class="robot-copy-note">不会继承原作者的权限、密钥、私有资料、历史记忆或运行任务。下载后在自己的主站创建机器人并重新绑定。</div><div class="footeractions persistent-actions"><div><a href="/items/${encodeURIComponent(d.source.item_id)}" data-route class="button">取消</a><small>返回后保留服务端私人草稿</small></div><div class="inline"><button type="button" id="saveCopy">保存私人草稿</button><button class="primary">下载我的完整配置</button></div></div></form>`;
 const form=root.querySelector('#copyForm'),indicator=()=>root.querySelector('#saveState');
 const save=()=>{clearTimeout(timer);saving=saving.catch(()=>{}).then(async()=>{if(!dirty)return;while(dirty){const captured=editGeneration,content=readRole(form);const out=await api(`private/${identifier}/role`,'PUT',{revision,content});revision=out.revision;if(captured===editGeneration)dirty=false;if(indicator())indicator().textContent=dirty?'正在保存后续修改…':'私人草稿已保存'}});return saving};
 bindRoleEditor(form,()=>{dirty=true;editGeneration++;indicator().textContent='正在保存私人草稿…';clearTimeout(timer);timer=setTimeout(()=>save().catch(fieldErrors),500)});
 root.querySelector('#saveCopy').onclick=e=>busy(e.target,async()=>{await save();notify('私人草稿已保存')});
 form.addEventListener('submit',e=>{e.preventDefault();busy(form.querySelector('button.primary'),async()=>{await save();const response=await fetch(`/api/v1/private/${identifier}/role/export`,{credentials:'same-origin'});if(!response.ok){const x=await response.json();throw Object.assign(new Error(x.error.message),{fields:x.error.fields})}const blob=await response.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='private-robot-configuration.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);notify('完整配置已下载；主站尚未创建机器人')})});return save;
}
async function drafts(){if(!user.authenticated){loginPage();return}const d=await api('private');root.innerHTML=`<div class="pagehead"><div><h1>我的角色草稿</h1><p class="muted">仅当前账号可见；来源版本固定，市场更新不会自动覆盖你的副本。</p></div></div>${d.length?d.map(x=>`<article class="workspace-row"><div><h3>${esc(x.name)}</h3><p>${esc(x.item_id)} · 来源 v${esc(x.version)}</p><small>${date(x.updated)}</small></div><a class="button" href="/copy/${x.source_id}" data-route>继续编辑配置</a></article>`).join(''):empty('还没有保存私人草稿。打开角色详情后复制并编辑配置。')}`}
function keepFocusedFieldVisible(field){if(!field?.matches?.('input,textarea,select')||field.closest('.persistent-actions'))return;requestAnimationFrame(()=>{const bar=root.querySelector('.persistent-actions');if(!bar||document.activeElement!==field)return;const r=field.getBoundingClientRect(),b=bar.getBoundingClientRect();if(b.top<innerHeight&&(r.top<60||r.bottom>b.top-12))field.scrollIntoView({block:'center',behavior:'instant'})})}
document.addEventListener('focusin',event=>keepFocusedFieldVisible(event.target));
window.addEventListener('resize',()=>keepFocusedFieldVisible(document.activeElement));
async function start(){try{await account();await render()}catch(e){root.innerHTML=`<div class="empty"><h2>暂时未能连接市场</h2><p>${esc(e.message)}</p><button id="retryConnection">重试</button></div>`;root.querySelector('#retryConnection').onclick=start}}
await start();
