import {api, busy, checkLabels, date, esc, fieldErrors, notify, stateLabels, tag, uid} from './client.js';
import {feedbackAction, bindFeedbackAction, feedbackResolution} from './detail.js';
import {renderDeveloper} from './developer.js';
import {renderReview} from './workspace.js';
import {readHostMarket} from './install-state.js';

const sections = [
  ['review', '待处理'], ['items', '商品与版本'], ['feedback', '反馈'], ['settings', '市场设置'],
];
const settingsSections=[['vocabulary','分类管理'],['program','市场程序'],['developer','开发者接入']];
const kinds = [['plugin', '工具插件'], ['role', '机器人角色']];
const versionStates = ['pending', 'returned', 'published', 'withdrawn'].map(key => [key, stateLabels[key]]);
const feedbackStates = [['active', '待结案'], ['open', '待处理'], ['answered', '已答复'], ['resolved', '已解决']];
const testResults = [['passed','通过'], ['failed','失败'], ['incomplete','未能完成'], ['running','进行中'], ['interrupted','中断'], ['cancelled','取消'], ['exceptional','异常结果']];
const testSources = [['checked','发布检查'], ['rechecked','审核复测']];
const labelFor = (options, value) => options.find(([key]) => key === value)?.[1] || '未记录';
const formatTime = value => value ? date(value) : '—';

function locationFor(parameters, changes = {}) {
  const query = new URLSearchParams(parameters);
  for (const [key, value] of Object.entries(changes)) {
    if (value === null || value === undefined || value === '') query.delete(key);
    else query.set(key, value);
  }
  return '/operations' + (query.size ? '?' + query : '');
}

function link(href, title, className = 'ops-link') {
  return `<a class="${className}" href="${esc(href)}" data-route>${esc(title)}</a>`;
}

function pill(text, state) {
  return `<span class="ops-pill" data-state="${esc(state)}">${esc(text)}</span>`;
}

function table(columns, records, row, message = '没有符合条件的记录。') {
  if (!records.length) return `<p class="ops-empty">${esc(message)}</p>`;
  return `<div class="ops-table-wrap" tabindex="0" role="region" aria-label="结果表格">
    <table class="ops-table">
      <thead><tr>${columns.map(title => `<th scope="col">${title}</th>`).join('')}</tr></thead>
      <tbody>${records.map(record => `<tr>${row(record).map(value => `<td>${value}</td>`).join('')}</tr>`).join('')}</tbody>
    </table></div>`;
}

function pager(data, params) {
  if (data.pages <= 1) return '';
  return `<nav class="ops-pager" aria-label="结果分页">
    ${data.page > 1 ? link(locationFor(params, {page:data.page - 1}), '上一页') : ''}
    <span>第 ${data.page} / ${data.pages} 页</span>
    ${data.page < data.pages ? link(locationFor(params, {page:data.page + 1}), '下一页') : ''}
  </nav>`;
}

function select(name, title, params, options) {
  return `<label>${title}<select name="${name}"><option value="">全部</option>
    ${options.map(([key, label]) => `<option value="${key}" ${params.get(name) === key ? 'selected' : ''}>${label}</option>`).join('')}
    </select></label>`;
}

function search(params, placeholder) {
  return `<label class="ops-search">搜索<input name="q" value="${esc(params.get('q'))}" placeholder="${placeholder}" maxlength="100"></label>`;
}

function filters(controls, reset) {
  return `<form id="opsFilter" class="ops-filter">
    ${controls}<div class="ops-filter-actions"><button class="primary">查询</button>${link(reset, '重置')}</div>
  </form>`;
}

function identity(name, id) {
  return `<strong>${esc(name || id)}</strong><span class="ops-secondary">${esc(id)}</span>`;
}

function viewVersion(row, params, title = '查看版本', submission = null) {
  return link(locationFor(params, {version:row.id, submission_id:submission}), title);
}

function itemList(data, params) {
  const base = {tab:'items'};
  return filters(search(params,'商品名称、ID 或作者') + select('kind','商品类型',params,kinds)
    + select('state','商品状态',params,[['published','有已发布版本'],['pending','有待审核版本']]),locationFor(base))
    + `<div class="ops-list-count">${data.total} 个商品</div>`
    + table(['商品','类型','作者','版本','待审核','更新时间','操作'],data.items,row=>[
      identity(row.name,row.id),labelFor(kinds,row.kind),esc(row.author),row.versions,row.pending,formatTime(row.updated),
      [
        row.versions && link(locationFor(params,{tab:'versions',item:row.id,origin_page:params.get('page'),
          origin_q:params.get('q'),origin_kind:params.get('kind'),origin_state:params.get('state'),
          page:null,q:null,kind:null,state:null}), '版本管理'),
        row.kind==='plugin' && link(locationFor(params,{audience:row.id}), '客户范围'),
      ].filter(Boolean).join(' '),
    ]) + pager(data,params);
}

async function customerAudience(panel, user, params, navigate, active) {
  const item = params.get('audience');
  const endpoint = 'operations/items/' + encodeURIComponent(item) + '/audience';
  const [current, context] = await Promise.all([
    api(endpoint), readHostMarket(user.host_app_origin,{customerScope:'directory'}),
  ]);
  if(!active()) return;
  const back = locationFor(params,{audience:null});
  const list = context.states?.customers || [];
  const known = new Set(list.map(customer=>customer.id));
  const options = [...list, ...current.customers.filter(id=>!known.has(id)).map(id=>({id,name:'已不在可选目录'}))];
  panel.innerHTML = `<p>${link(back,'返回商品清单')}</p>
    <form id="customerAudience" class="ops-audience">
      <h3>客户范围</h3>
      <label class="audience-mode">发布范围 <select name="mode">
        <option value="public" ${current.mode==='public'?'selected':''}>公开</option>
        <option value="customers" ${current.mode==='customers'?'selected':''}>客户专享</option>
      </select></label>
      <fieldset><legend>可见客户</legend><div class="audience-customers">${options.map(customer=>`<label>
        <input type="checkbox" name="customer" value="${esc(customer.id)}"
          ${current.customers.includes(customer.id)?'checked':''} ${!known.has(customer.id)?'disabled':''}>
        <span>${esc(customer.name)}${customer.code?' <small>'+esc(customer.code)+'</small>':''}</span></label>`).join('') || '<p>当前没有可选客户。</p>'}</div></fieldset>
      ${context.status==='ready'?'':'<p>请用主站平台管理员登录后重新打开此页。</p>'}
      <button class="button primary" type="submit" ${context.status==='ready'?'':'disabled'}>保存客户范围</button>
    </form>`;
  const form = panel.querySelector('form');
  const fieldset = form.querySelector('fieldset');
  const update = ()=>{fieldset.hidden=form.elements.mode.value!=='customers'};
  update();
  form.elements.mode.onchange=update;
  form.onsubmit=event=>{
    event.preventDefault();
    busy(event.submitter,async()=>{
      const mode=form.elements.mode.value;
      const customers=mode==='customers'?new FormData(form).getAll('customer'):[];
      const checked=customers.length?await readHostMarket(user.host_app_origin,{customerScope:'directory'}):null;
      await api(endpoint,'PUT',{revision:current.revision,mode,customers,directory:checked?.states?.proof});
      if(active()){
        notify('客户范围已保存');
        await navigate(back);
      }
    });
  };
}

function versionList(data, params, review) {
  const reset = {tab:review?'review':'versions',item:params.get('item'),
    origin_q:params.get('origin_q'),origin_kind:params.get('origin_kind'),
    origin_state:params.get('origin_state'),origin_page:params.get('origin_page')};
  const back = params.has('item') ? link(locationFor({tab:'items',kind:params.get('origin_kind') || '',
    q:params.get('origin_q') || '',state:params.get('origin_state') || '',page:params.get('origin_page') || ''}), '返回商品清单') : '';
  const note = params.has('item') ? `<p class="ops-context">${back}<span>${esc(params.get('item'))}</span></p>` : '';
  const controls=search(params,'名称、ID、版本或作者') + select('kind','商品类型',params,kinds)
    + (review?select('comparison','查重',params,[['suspected','疑似重复']]):select('state','发布状态',params,versionStates));
  return note + filters(controls,locationFor(reset))
    + `<div class="ops-list-count">${data.total} 个版本</div>`
    + table(['商品','类型','版本','状态','检查','作者','更新时间','操作'],data.items,row=>[
      identity(row.content.name,row.item_id),labelFor(kinds,row.kind),esc(row.version),
      pill(stateLabels[row.state],row.state),pill(checkLabels[row.check_status],row.check_status),
      esc(row.author),formatTime(row.updated),
      viewVersion(row,params,row.state==='pending'?'处理审核':'查看版本'),
    ]) + pager(data,params);
}

function testList(data, params) {
  const controls=search(params,'商品、版本或执行者')
    + select('result','测试结果',params,testResults) + select('source','检查来源',params,testSources);
  const scope=params.has('version_id')?`<p class="ops-context">版本记录 #${esc(params.get('version_id'))}
    ${link(locationFor({tab:'tests'}),'查看全部测试记录')}</p>`:'';
  return scope + filters(controls,locationFor({tab:'tests',version_id:params.get('version_id')}))
    + `<div class="ops-list-count">${data.total} 条记录 ${link(locationFor({tab:'versions',kind:'plugin'}),'选择版本复测')}</div>`
    + table(['插件与版本','来源','结果','执行人','时间','操作'],data.items,row=>[
      identity(row.name,row.item_id) + `<span class="ops-secondary">v${esc(row.version)}</span>`,
      labelFor(testSources,row.action),
      `${pill(checkLabels[row.detail.status] || '未记录',row.detail.status)}
       <details class="ops-evidence" ${row.detail.run_id?'data-run="'+row.detail.run_id+'"':''}><summary>测试证据</summary>
        <p>${esc(row.detail.message)}</p><pre>${esc(JSON.stringify(row.detail,null,2))}</pre></details>`,
      esc(row.actor),formatTime(row.at),viewVersion({...row,id:row.version_id},params,'查看版本',row.detail.submission_id),
    ]) + pager(data,params);
}

function feedbackList(data,params) {
  return filters(search(params,'商品、反馈内容或账号') + select('state','处理状态',params,feedbackStates),locationFor({tab:'feedback'}))
    + `<div class="ops-list-count">${data.total} 条反馈</div>`
    + table(['商品与版本','问题','提交人','状态','时间','操作'],data.items,row=>[
      identity(row.name,row.item_id) + `<span class="ops-secondary">v${esc(row.version)}</span>`,
      esc(row.description),esc(row.author),pill(labelFor(feedbackStates,row.state),row.state),formatTime(row.created),
      link(locationFor(params,{feedback_id:row.id}),'处理反馈'),
    ]) + pager(data,params);
}

function feedbackDetail(panel, row, params, active) {
  panel.innerHTML=`<p class="ops-context">${link(locationFor(params,{feedback_id:null}),'返回反馈清单')}</p>
    <section class="ops-card">
      <div class="ops-card-title"><h2>${esc(row.name)} · v${esc(row.version)}</h2>${pill(labelFor(feedbackStates,row.state),row.state)}</div>
      <small>${esc(row.author)} · ${formatTime(row.created)}</small>
      <p class="preserve">${esc(row.description)}</p>
      ${row.steps?`<h3>复现步骤</h3><p class="preserve">${esc(row.steps)}</p>`:''}
    </section>
    <section class="ops-card"><h2>回复记录</h2>
      ${row.replies.map(reply=>`<article class="ops-reply"><strong>${esc(reply.author)}</strong>
        <small>${formatTime(reply.at)}</small><p class="preserve">${esc(reply.text)}</p></article>`).join('') || '<p class="ops-empty">暂无回复。</p>'}
      ${feedbackResolution(row)}
      ${row.events?.length?`<details class="ops-evidence"><summary>处理记录</summary><ol class="ops-audit">
       ${row.events.map(event=>`<li>${esc(labelFor(feedbackStates,event.from))} → ${esc(labelFor(feedbackStates,event.to))}
       <span>${esc(event.actor)} · ${formatTime(event.at)}</span><p>${esc(event.reason)}</p></li>`).join('')}</ol></details>`:''}
      ${feedbackAction(row,row.fix_options)}
    </section>`;
  const form=panel.querySelector('[data-reply]');
  bindFeedbackAction(form,async()=>{
    const updated=await api('operations/feedback?feedback_id='+row.id);
    if(active())feedbackDetail(panel,updated,params,active);
  });
}

function vocabulary(panel,data,active) {
  panel.innerHTML=`<div class="ops-taxonomy">
    ${[['industry','行业',data.industries],['purpose','用途',data.purposes]].map(([kind,title,words])=>`
    <section class="ops-card"><h2>${title}</h2>
      <ul class="ops-terms">${words.map(word=>`<li>${esc(word)}</li>`).join('')}</ul>
      <form data-kind="${kind}" class="ops-filter">
        <label>新增${title}<input name="name" maxlength="60" required></label>
        <button class="primary">添加词条</button>
      </form>
    </section>`).join('')}</div>`;
  for(const form of panel.querySelectorAll('form[data-kind]'))form.onsubmit=event=>{
    event.preventDefault();
    busy(event.submitter,async()=>{
      await api('vocabulary','POST',{kind:form.dataset.kind,name:form.elements.name.value});
      const current=await api('vocabulary');
      if(active()){vocabulary(panel,current,active);notify('词条已保存');}
    });
  };
}

function programList(data) {
  const current=data.current;
  const fact=(name,value)=>`<div><dt>${name}</dt><dd>${value}</dd></div>`;
  const code=value=>`<code class="hash">${esc(value || '—')}</code>`;
  const metadata=`<dl class="ops-facts">
    ${fact('运行来源',current?'固定发行工件':'工作区源码')}
    ${fact('市场版本',esc(current?.version || data.workspace_version))}
    ${fact('实际源码指纹',code(current?.source_sha256 || data.workspace_sha256))}
    ${current?fact('运行工件摘要',code(current.artifact_sha256))+fact('数据库迁移指纹',code(current.migration_sha256)):''}
    ${fact('选定工件',data.selected?code(data.selected.artifact_sha256):'当前实例从源码启动')}
    ${data.operation?fact('本次切换',esc(({selected:'已选定',starting:'正在启动',started:'已启动，正在核验',failed:'读回或启动失败',active:'已核验生效'})[data.operation.stage]||data.operation.stage)):''}
    ${data.operation?.failure?fact('失败原因',esc(data.operation.failure)):''}
    ${data.last_confirmed?fact('最近实际生效',code(data.last_confirmed.digest)+' · '+formatTime(data.last_confirmed.at)):''}
    ${fact('回退目标',data.previous?esc(data.previous.version)+' · '+code(data.previous.artifact_sha256):'—')}
    ${fact('回退条件',data.rollback_available?'上一个实际生效工件与当前数据兼容':esc(data.rollback_reason))}
  </dl>`;
  const candidates=table(['版本','固定工件','验证','封存时间','验收证据'],data.candidates,row=>[
    esc(row.version),code(row.artifact_sha256),pill(row.validation?'已验证':'待验证',row.validation?'passed':'pending'),
    formatTime(row.sealed_at),row.validation?`<details class="ops-evidence"><summary>查看验证</summary>
      <p>${esc(row.validation.environment)} · ${formatTime(row.validation.at)}</p>
      <pre>${esc(JSON.stringify(row.validation,null,2))}</pre></details>`:'—',
  ],current?'当前受管实例没有其他候选工件。':'当前源码实例未关联受管发行登记。');
  const log=table(['动作','来源工件','目标工件','操作人','时间','证据'],data.history.slice().reverse(),row=>[
    ({rollback:'选定回退',adopt:'选定采用',starting:'开始启动',started:'启动已读回',active:'已核验生效',failed:'启动或验证失败'})[row.action]||row.action,code(row.from),code(row.to),esc(row.operator),formatTime(row.at),
    `<details class="ops-evidence"><summary>查看记录</summary><pre>${esc(JSON.stringify({
      action:row.action,from:row.from,to:row.to,at:row.at,operator:row.operator,operation_id:row.operation_id,failure:row.failure,readback:row.readback,
      backup_sha256:row.backup_sha256,database_schema_sha256:row.database_schema_sha256,
    },null,2))}</pre></details>`,
  ],'当前实例无采用或回退记录。');
  return `<section class="ops-card"><h2>本次实际运行</h2>${metadata}</section>
    <section class="ops-card"><h2>固定候选与验证</h2>${candidates}</section>
    <section class="ops-card"><h2>采用与回退记录</h2><p class="ops-secondary">由获准的本机维护人员通过现有发行维护入口执行。</p>${log}</section>`;
}

export async function renderOperations(root,user,parameters,navigate,active=()=>true) {
  if(!user.reviewer)throw new Error('运营后台需要市场审核员权限。');
  const params=new URLSearchParams(parameters);
  const requested=params.get('tab');
  const secondary=settingsSections.some(([key])=>key===requested);
  const tab=secondary||['versions','items','review','tests','feedback','settings'].includes(requested)?requested:'review';
  params.set('tab',tab);
  const work=tab==='review'||tab==='tests'||(tab==='versions'&&params.get('risk')==='failed')
    ||(tab==='feedback'&&params.get('state')==='active');
  const navigationTab=secondary?'settings':work?'review':tab==='versions'?'items':tab;
  const title=labelFor(sections,navigationTab);
  root.innerHTML=`<div class="ops-shell">
    <aside class="ops-sidebar"><div class="ops-rail">
      <h1>市场后台</h1>
      <nav aria-label="运营栏目">${sections.map(([key,name]) =>
        `<a href="${locationFor({tab:key})}" data-route ${key===navigationTab?'aria-current="page"':''}>${name}</a>`).join('')}</nav>
      ${link('/','返回市场','ops-return')}
    </div></aside>
    <div class="ops-main"><div class="ops-head"><h2>${title}</h2></div>
    <div class="ops-panel"><p class="ops-empty">正在读取数据…</p></div></div>
  </div>`;
  const panel=root.querySelector('.ops-panel');
  const shortcuts=work?[
    ['待审核',{tab:'review'}],['复测异常',{tab:'tests',result:'exceptional'}],
    ['已发布复测失败',{tab:'versions',risk:'failed'}],['待结案',{tab:'feedback',state:'active'}],
  ]:navigationTab==='settings'?settingsSections.map(([key,label])=>[label,{tab:key}]):[];
  if(shortcuts.length)panel.insertAdjacentHTML('beforebegin',`<nav class="ops-context" aria-label="${work?'待处理筛选':'设置分类'}">
    ${shortcuts.map(([label,route])=>link(locationFor(route),label)).join('')}</nav>`);
  if(params.has('version')) {
    const back=locationFor(params,{version:null,submission_id:null});
    await renderReview(panel,user,encodeURIComponent(params.get('version')),{back,navigate,active});
    return;
  }
  if(tab==='items'&&params.has('audience')){
    await customerAudience(panel,user,params,navigate,active);
    return;
  }
  if(tab==='developer'){
    await renderDeveloper(panel,user,active);
    return;
  }
  if(tab==='settings'){panel.replaceChildren();return;}

  const routes={items:'operations/items',versions:'operations/versions',
    review:'operations/versions',tests:'operations/tests',feedback:'operations/feedback',
    vocabulary:'vocabulary',program:'operations/program'};
  const query=new URLSearchParams(params);
  if(tab==='review')query.set('state','pending');
  const data=await api(routes[tab]+'?'+query);
  if(!active())return;
  if(tab==='vocabulary'){
    vocabulary(panel,data,active);
    return;
  }
  if(tab==='feedback'&&params.has('feedback_id')){
    feedbackDetail(panel,data,params,active);
    return;
  }
  const views={items:itemList,versions:versionList,review:versionList,tests:testList,feedback:feedbackList,program:programList};
  panel.innerHTML=views[tab](data,params,tab==='review');
  for(const event of panel.querySelectorAll('[data-run]'))event.addEventListener('toggle',async()=>{
    if(!event.open)return;
    try{
      const run=await api('operations/runs/'+event.dataset.run);
      if(active())event.querySelector('pre').textContent=JSON.stringify(run,null,2);
    }catch(error){fieldErrors(error)}
  });
  const form=panel.querySelector('#opsFilter');
  if(form)form.onsubmit=event=>{
    event.preventDefault();
    const changes={page:null};
    for(const [key,value] of new FormData(form))changes[key]=String(value).trim();
    navigate(locationFor(params,changes)).catch(fieldErrors);
  };
}
