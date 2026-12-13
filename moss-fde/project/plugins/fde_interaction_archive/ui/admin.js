const node = (tag, text = '', cls = '') => {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = text;
  return el;
};
const words = {
  content_served:'正文已送出',content_received:'正文已确认收到',
  main_chat:'主对话', main_dialogue:'主对话', main_conversation:'主对话', professional_chat:'专业对话',
  live:'有效', withdrawn:'已撤回', purged:'已清理', none:'无', up:'认可', down:'反馈问题',
  open:'待处理', completed:'已完成', partial:'部分完成', failed:'失败', refused:'未执行',
  timeout:'超时', cancelled:'已取消', delivery_unknown:'送达待核', needs_input:'待补资料',
  missing_input:'缺资料', unclaimed:'待领取', unreceived:'待确认收到', received:'已收待处理',
  processed:'已处理', report:'首次反馈', sample:'关键样例', method:'可复用方法', verification:'参与验证',
  pending:'待核实', proposed:'待复核', verified:'已验证', confirmed:'已核实', rejected:'已否决',
  corrected:'已更正', invalidated:'依据失效', needs_review:'待复核', reopened:'已复发', unknown:'未知',
  human:'真实使用者', robot:'机器人', test:'测试账号', low:'低', medium:'中', high:'高', critical:'严重',
  linked:'已关联任务', fixed:'已修复', released:'已发布', effective:'试用有效', manual:'手动复盘',
  scheduled:'定时复盘', before:'修前', after:'修后', trial:'试用', recurrence:'复发', passed:'通过',
  pending_validation:'待验证', unverified:'待验证', claimed:'领取', received_item:'确认收到',
  no_change:'无改进项', needs_evidence:'待补证', conclusion:'已提交结论', conclusion_saved:'保存结论',
  web:'网页', chat:'对话', bot:'Bot', external_bot:'外部 Bot', other:'其他',
  citation_check:'核对出处', repeated_steps:'重复操作', delivery_check:'核对送达',
  calculation_check:'核对计算', feedback_review:'复盘反馈', attach_source_link:'附上来源链接',
  show_evidence_location:'展示依据位置', compare_original:'对照原件', preserve_step_order:'保留步骤顺序',
  list_missing_steps:'列出缺少的步骤', merge_repeated_steps:'合并重复步骤',
  add_preview_confirmation:'加入预览确认', record_delivery_receipt:'记录送达回执',
  retry_unconfirmed_delivery:'补送未确认的记录', expose_delivery_status:'展示送达状态',
  recompute_expected:'重算期望结果', rerun_same_case:'以同一案例复测', observe_trial:'跟踪试用效果',
  followup_rounds:'追问轮数', manual_steps:'手工步骤数', missing_sources:'缺少出处数',
  delivery_failures:'未送达次数', wrong_results:'错误结果数',
  verify_source:'核查来源', compare_sources:'对照来源', missing:'缺少出处', untraceable:'无法定位',
  traceable:'可定位', mismatch:'不匹配', repeat_steps:'重复执行步骤', verify_steps:'核对步骤',
  manual_repeat:'需要手动重复', step_missing:'步骤缺失', order_wrong:'顺序有误', complete:'步骤完整',
  send_message:'发送消息', verify_delivery:'核对送达', delayed:'延迟送达', delivered:'已送达',
  copy_disposition:'外部副本处置', deleted:'已删除', retained:'仍持有', acquired:'已领取',
  not_started:'尚未开始', created:'初次保存', correction:'更正', observed:'已观察', unobserved:'尚无试用观察',
  wrong_result:'结果有误', missing_evidence:'缺少依据', delivery_failure:'送达异常',
  repeated_manual_work:'重复手工操作', workflow_improvement:'流程改进', incorrect_attribution:'归属有误',
  no_issue:'无改进项', investigate:'继续调查', add_regression:'加入回归', fix_calculation:'修正计算',
  show_evidence:'展示依据', simplify_workflow:'简化步骤', retry_delivery:'补送', monitor:'跟踪观察'
};
const sourceNames = {
  main_chat:'主对话', bot_web_private:'Bot 网页私聊', bot_web_group:'Bot 网页群聊', scheduled_bot:'定时 Bot',
  host_model:'模型调用', capability_run:'能力执行', resource_invoke:'资源调用', task_run:'任务执行',
  memory_learning:'记忆整理', background_task:'后台任务', plugin_continuation:'插件续办', other:'其他来源',
  'external_bot.wechat':'微信 Bot', 'external_bot.telegram':'Telegram Bot', 'external_bot.feishu':'飞书 Bot',
  'external_bot.dingtalk':'钉钉 Bot', 'external_bot.wecom':'企业微信 Bot', 'external_bot.qq':'QQ Bot',
  'external_bot.discord':'Discord Bot', 'external_bot.slack':'Slack Bot'
};
function value(v) {
  if (v == null || v === '') return '—';
  if (typeof v === 'boolean') return v ? '是' : '否';
  return words[v] || String(v);
}
function time(v) {
  return v ? new Date(Number(v) * 1000).toLocaleString('zh-CN', {hour12:false}) : '—';
}
function bytes(v) {
  if (!Number.isFinite(v)) return '—';
  return v < 1024 ? v + ' B' : (v / 1024).toFixed(1) + ' KiB';
}
function btn(label, click, cls = '') {
  const el = node('button', label, cls);
  el.type = 'button';
  el.onclick = click;
  return el;
}
function input(label, initial = '', placeholder = '') {
  const wrap = node('label', '', 'ia-field');
  const el = node('input');
  el.value = initial;
  el.placeholder = placeholder;
  wrap.append(node('span', label), el);
  return [wrap, el];
}
const DATE_OFFSETS = {since:0,until:1,verified_since:0,verified_until:1};
function filterField(key, label, initial, choices) {
  if (!Array.isArray(choices)) {
    const field = input(label, initial, choices || '');
    if (Object.hasOwn(DATE_OFFSETS,key)) {
      field[1].type='date'; field[1].min='1970-01-01'; field[1].max='9999-12-31';
    } else if (key === 'min_verified_items') {
      field[1].type='number'; field[1].min='0'; field[1].step='1';
    }
    return field;
  }
  const wrap = node('label', '', 'ia-field'), select = node('select');
  select.setAttribute('aria-label',label);
  for (const choice of ['', ...choices]) {
    const [id,caption] = Array.isArray(choice) ? choice : [choice,
      key === 'source_group' && choice === 'other' ? '其他来源' : value(choice)];
    const option = node('option', id ? caption : '全部');
    option.value = id; select.append(option);
  }
  select.value = initial;
  wrap.append(node('span', label), select);
  return [wrap, select];
}
function filterPayload(fields) {
  const payload = {};
  for (const [key,text] of Object.entries(fields)) {
    if (Object.hasOwn(DATE_OFFSETS,key)) {
      const [year,month,day] = text.split('-').map(Number);
      const boundary = new Date(year,month-1,day+DATE_OFFSETS[key]);
      const seconds = Math.max(0,boundary.getTime()/1000);
      if (seconds <= 253402300799) payload[key] = seconds;
    } else {
      payload[key] = key === 'min_verified_items' ? Number(text) : text;
    }
  }
  return payload;
}
function table(columns, rows, onOpen, onRead) {
  const frame = node('div', '', 'ia-table-frame');
  if (onRead) frame.classList.add('ia-records');
  const grid = node('table');
  const heading = grid.createTHead().insertRow();
  for (const col of columns) heading.append(node('th', col[0]));
  if (onOpen) heading.append(node('th', '操作'));
  const body = grid.createTBody();
  for (const [index,row] of rows.entries()) {
    const tr = body.insertRow();
    for (const [label, get] of columns) {
      const v = value(get(row)), cell = node('td', v);
      if (/^(?:[a-z]+_[a-f0-9]{32}|[RTCS]-[A-F0-9]{24})$/.test(v)) cell.className = 'ia-reference';
      if (onRead && label === '来源') cell.append(node('small',time(row.occurred_at),'ia-mobile-date'));
      tr.append(cell);
    }
    if (onOpen) {
      const controls = node('div','','ia-row-actions');
      if (onRead) {
        const read = btn('读正文',()=>onRead(index),'ia-read');
        read.dataset.readerRef=row.source_ref;
        controls.append(read);
      }
      controls.append(btn('查看详情',()=>onOpen(row),'ia-link'));
      tr.insertCell().append(controls);
    }
  }
  frame.append(grid);
  return frame;
}
const TAB = {
  records:{label:'档案', action:'records.list', filters:[['anonymous_id','匿名用户','U-…'],
    ['source_group','来源类别',['main_chat','bot','other']],['project_ref','项目编号','prj_…']],
    advanced:[['bot_ref','Bot 编号','bot_…'],['since','开始日期'],['until','结束日期']],
    cols:[['匿名用户',r=>r.anonymous_id],['来源',r=>sourceNames[r.source] || '其他来源'],['渠道',r=>r.channel],['反馈',r=>r.feedback],['运行结果',r=>r.status],
      ['发生时间',r=>time(r.occurred_at)],['版本',r=>r.version]]},
  batches:{label:'批次', action:'batch.list', filters:[['scope_id','复盘范围','sc_…']],
    cols:[['批次编号',r=>r.batch_id],['总数',r=>r.counts.total],['待确认收到',r=>r.counts.unreceived],
      ['已收待处理',r=>r.counts.received],['已处理',r=>r.counts.processed],['领取时间',r=>time(r.created_at)]]},
  findings:{label:'结论', action:'conclusion.list', filters:[['conclusion_id','结论编号','cn_…'],['source_ref','来源编号','ia_…']],
    cols:[['当前结论',r=>r.summary],['版本',r=>r.revision],['证据',r=>r.evidence_state],['事项数',r=>r.independent_events],
      ['涉及人数',r=>r.user_count],['更新时间',r=>time(r.updated_at)]]},
  contributions:{label:'贡献', action:'contribution.list',
    filters:[['anonymous_id','匿名用户','U-…'],['kind','贡献类型',['report','sample','method','verification']],
             ['state','核实状态',['pending','confirmed','rejected','needs_review']],['account_kind','用户类型',['human','robot','test','unknown']]],
    advanced:[['verified_since','核实开始日期'],['verified_until','核实结束日期'],['min_verified_items','至少已核实事项数']],
    cols:[['匿名用户',r=>r.anonymous_id],['贡献类型',r=>r.kind],['核实状态',r=>r.status || r.state],
      ['核实时间',r=>time(r.verified_at)],['已核实事项数',r=>r.verified_items],['入选依据',r=>r.reason],['关联结论',r=>r.conclusion_id]]},
  receipts:{label:'读取回执', action:'receipts.list', filters:[['anonymous_id','匿名用户','U-…'],['tool','工具编号','T-…']],
    cols:[['时间',r=>time(r.at)],['事件',r=>r.event],['读者编号',r=>r.reader_ref],['工具编号',r=>r.tool],
      ['对话引用',r=>r.conversation_ref],['来源版本',r=>r.version],['正文分片',r=>r.index==null?null:r.index+1]]},
  report:{label:'复盘进度', action:'review.report'},
  cleanup:{label:'容量清理', action:'cleanup.preview'}
};
const EXPORT_KIND = {records:'records', findings:'conclusions', contributions:'contributions', receipts:'receipts'};
const PAGE_SIZE = 20;

export function mountInteractionArchive(element, options = {}) {
  let alive = true, sequence = 0, tab = 'records', actions = new Set();
  let closePersonal=null;
  function clearPersonal() {
    if(closePersonal) {const close=closePersonal;closePersonal=null;close();}
  }
  function onVisibility() {if(document.hidden) clearPersonal();}
  document.addEventListener('visibilitychange',onVisibility);
  window.addEventListener('pagehide',clearPersonal);
  const state = new Map();
  const root = node('section', '', 'ia-workspace');
  const css = node('link');
  css.rel = 'stylesheet';
  css.href = new URL('./admin.css', import.meta.url).href;
  root.append(css);
  if (!options.headingProvided) root.append(node('h2', '交互档案台', 'ia-title'));
  const tabs = node('nav', '', 'ia-tabs');
  tabs.setAttribute('aria-label', '档案台功能');
  const status = node('p', '', 'ia-notice');
  status.setAttribute('role', 'status');
  const panel = node('div', '', 'ia-panel');
  root.append(tabs, status, panel);
  element.append(root);
  const current = token => alive && sequence === token && (typeof options.isCurrent !== 'function' || options.isCurrent());
  function notice(msg, error = false) {
    status.textContent = msg;
    status.classList.toggle('ia-error', error);
  }
  async function invoke(body) {
    const response = await options.client.invoke(body);
    if (response?.ok !== true) throw Error(response?.error?.message || '尚未取得确认，请刷新核对当前状态。');
    return response.result;
  }
  function task(run, token = sequence) {
    Promise.resolve().then(run).catch(error => {
      if (current(token)) notice(error.message || '连接中断，请刷新后重试。', true);
    });
  }
  function local() {
    if (!state.has(tab)) state.set(tab, {filters:{}, pages:[0]});
    return state.get(tab);
  }
  function nav() {
    tabs.replaceChildren();
    for (const [key, item] of Object.entries(TAB)) {
      if (!actions.has(item.action)) continue;
      const b = btn(item.label, () => {
        tab=key; task(load);
      }, 'ia-tab');
      if (tab === key) b.setAttribute('aria-current', 'page');
      tabs.append(b);
    }
  }
  function heading(title, action) {
    const bar = node('div', '', 'ia-heading');
    bar.append(node('h3', title), btn(action ? '返回列表' : '刷新', () => {
      task(action || load);
    }));
    panel.append(bar);
  }
  function contentReader(row, token, batchId, readNow = false) {
    const box=node('section','','ia-action-result');
    const open=btn('读取去名正文',()=>task(()=>show(0),token));
    let pageRequest=0;
    async function show(index) {
      if (!current(token) || !box.isConnected) return;
      const selected=++pageRequest;
      const visible=()=>current(token) && selected===pageRequest && box.isConnected;
      let item;
      try {
        item=await invoke({action:'records.content',source_ref:row.source_ref,version:row.version,index,
          ...(batchId?{batch_id:batchId}:{})});
      } catch (error) {
        if (visible()) box.replaceChildren(node('p',error.message || '正文暂时未能载入。'),
          btn('重新读取正文',()=>task(()=>show(index),token)));
        return;
      }
      if (!visible()) return;
      const labels={available:'去名问答与记忆',partial:'部分去名正文',pending:'正文尚未接齐',unavailable:'源端未留存可读正文',
        withdrawn:'来源已撤回',purged:'此版本已按后台保留规则清理',superseded:'此版本未接齐，来源已有更新'};
      box.replaceChildren(node('h4',labels[item.availability]||'正文状态未知'));
      if (item.text) box.append(node('p',item.text,'ia-shared-text'));
      if (item.total > 1) {
        const pages=node('div','','ia-pages');
        const prev=btn('上一片',()=>task(()=>show(item.index-1),token));
        const next=btn('下一片',()=>task(()=>show(item.index+1),token));
        prev.disabled=item.index===0; next.disabled=!item.has_more;
        pages.append(node('span','第 '+(item.index+1)+' / '+item.total+' 片'),prev,next);
        box.append(pages);
      } else if (item.availability==='pending') {
        box.append(btn('重新读取正文',()=>task(()=>show(0),token)));
      }
      if (item.read_receipt_id) {
        const confirm=async()=>{
          try {
            await invoke({action:'records.content.ack',receipt_id:item.read_receipt_id});
            if (visible()) retry.remove();
          } catch {
            if (visible() && !retry.isConnected) box.append(retry);
          }
        };
        const retry=btn('重试确认已收正文',()=>task(confirm,token));
        await confirm();
      }
    }
    if (readNow) {
      box.append(node('p','正在读取正文…'));
      task(()=>show(0),token);
    } else box.append(open);
    return box;
  }

  function readRecord(page, index) {
    clearPersonal();
    const token=++sequence, st=local(), row=page.items[index];
    const article=node('article','','ia-reader'), toolbar=node('nav','','ia-reader-nav');
    toolbar.setAttribute('aria-label','在筛选结果中阅读');
    const prev=btn('上一条',()=>task(()=>move(-1),token));
    const next=btn('下一条',()=>task(()=>move(1),token));
    function updateButtons() {
      prev.disabled=index===0 && st.pages.length===1;
      next.disabled=index===page.items.length-1 && !page.has_more;
    }
    async function move(direction) {
      if (!current(token)) return;
      const target=index+direction;
      if (target>=0 && target<page.items.length) {readRecord(page,target);return;}
      const after=direction>0 ? page.next_cursor : st.pages.at(-2);
      prev.disabled=next.disabled=true;
      try {
        const adjacent=await invoke({action:'records.list',filters:filterPayload(st.filters),after,limit:PAGE_SIZE});
        if (!current(token)) return;
        if (!adjacent.items.length) {
          notice('筛选结果已有变化，可返回列表查看。');
          return;
        }
        if (direction>0) st.pages.push(after); else st.pages.pop();
        readRecord(adjacent,direction>0?0:adjacent.items.length-1);
      } finally {if (current(token)) updateButtons();}
    }
    updateButtons();
    toolbar.append(btn('返回列表',()=>task(()=>load(row.source_ref),token),'ia-link'),
      node('span','结果第 '+st.pages.length+' 页 · 第 '+(index+1)+' 条','ia-reader-position'),prev,next);
    const title=node('h3',sourceNames[row.source] || '其他来源');
    title.tabIndex=-1;
    const meta=node('p',[time(row.occurred_at),row.anonymous_id || '匿名用户未知','版本 '+row.version]
      .filter(Boolean).join(' · '),'ia-reader-meta');
    article.append(toolbar,title,meta,contentReader(row,token,undefined,true));
    panel.replaceChildren(article); notice('');
    title.focus({preventScroll:true}); article.scrollIntoView({block:'start'});
  }
  function personalLookup(alias,token) {
    const box=node('section','','ia-action-result');
    let busy=false;
    const open=btn('查看实名',()=>task(startLookup,token));
    function hide() {closePersonal=null;box.replaceChildren(open);}
    async function startLookup() {
      if (busy) return;
      busy=true; open.disabled=true;
      try {
        const ticket=await invoke({action:'identity.request',anonymous_id:alias});
        if (!current(token)) return;
        const read=btn('读取查名结果',()=>task(async ()=>{
          read.disabled=true;
          try {
            const result=await invoke({action:'identity.get',ticket_id:ticket.ticket_id});
            if (!current(token)) return;
            if (result.status==='pending') {hint.textContent='配对源端尚未答复，可稍后再读。';return;}
            box.replaceChildren(node('h4','本次查名结果'),node('p',
              result.status==='found' ? result.registered_name : '源端未登记姓名。'),btn('收起姓名',hide));
            closePersonal=hide;
          } catch(error) {hide();throw error;} finally {read.disabled=false;}
        },token));
        const hint=node('p','已向配对源端查询登记姓名。');
        box.replaceChildren(hint,read);
      } finally {open.disabled=false;busy=false;}
    }
    hide();
    return box;
  }
  async function load(focusRef) {
    clearPersonal();
    const token = ++sequence;
    nav();
    panel.replaceChildren();
    heading(TAB[tab].label);
    notice('正在读取…');
    try {
      if (tab === 'cleanup') {
        cleanup(token); notice(''); return;
      }
      if (tab === 'report') {
        const saved = await invoke({action:'review.report'});
        if (current(token)) {report(saved); notice('');}
        return;
      }
      const view = TAB[tab], st = local();
      const filters = filterPayload(st.filters);
      const query = tab === 'records' ? {filters} : filters;
      const page = await invoke({action:view.action,...query,after:st.pages.at(-1),limit:PAGE_SIZE});
      let emptyMessage = '当前条件下没有记录。';
      if (tab === 'records' && !page.items.length && !Object.keys(filters).length &&
          actions.has('stations.list') && current(token)) {
        const connection = await invoke({action:'stations.list'});
        emptyMessage = connection.items.some(item => item.enabled)
          ? '当前 AAP 已启用供数，暂未收到档案。' : '当前 AAP 的档案供数尚未启用。';
      }
      if (!current(token)) return;
      const form = node('form', '', 'ia-filters'), fields = [];
      function addFields(definition, parent) {
        for (const [key, label, example] of definition) {
          const [wrap, field] = filterField(key, label, st.filters[key] || '', example);
          fields.push([key, field]); parent.append(wrap);
        }
      }
      addFields(view.filters,form);
      const search = node('button', '查询', 'ia-primary');
      search.type = 'submit';
      form.append(search);
      if (view.advanced) {
        const disclosure = node('details','','ia-more');
        const active = view.advanced.filter(([key])=>st.filters[key]).length;
        disclosure.open = st.advancedOpen || false;
        disclosure.ontoggle = () => {st.advancedOpen=disclosure.open;};
        const group = node('div','','ia-more-fields');
        addFields(view.advanced,group);
        disclosure.append(node('summary',active ? '更多筛选（已选 '+active+' 项）' : '更多筛选'),group);
        form.append(disclosure);
      }
      form.onsubmit = event => {
        event.preventDefault();
        const next = Object.fromEntries(fields.map(([k, f])=>[k,f.value.trim()]).filter(([,v])=>v));
        for (const [start,end] of [['since','until'],['verified_since','verified_until']]) {
          if (next[start] && next[end] && next[start] > next[end]) {
            notice('结束日期须与开始日期相同或更晚。',true); return;
          }
        }
        st.filters = next;
        st.pages = [0]; task(load);
      };
      panel.append(form);
      const rows = page.items;
      if (!rows.length) panel.append(node('p', emptyMessage, 'ia-empty'));
      else {
        const sourceRef = tab === 'findings' ? filters.source_ref : undefined;
        const show = ['records','batches','findings'].includes(tab) ? r=>task(()=>detail(r,undefined,sourceRef)) : null;
        const read = tab==='records' && actions.has('records.content') ? index=>readRecord(page,index) : null;
        panel.append(table(view.cols, rows, show, read));
      }
      const pages = node('div', '', 'ia-pages');
      const prev = btn('上一页', () => {st.pages.pop(); task(load);});
      const next = btn('下一页', () => {st.pages.push(page.next_cursor); task(load);});
      prev.disabled = st.pages.length === 1; next.disabled = !page.has_more;
      pages.append(node('span', '第 ' + st.pages.length + ' 页 · 本页 ' + rows.length + ' 项'), prev, next);
      if (rows.length && EXPORT_KIND[tab] && actions.has('archive.export')) {
        const kind = EXPORT_KIND[tab];
        pages.append(btn('导出本页', () => task(async () => {
          const saved = await invoke({action:'archive.export',kind,filters,after:st.pages.at(-1),limit:PAGE_SIZE});
          if (!current(token)) return;
          const href = URL.createObjectURL(new Blob([JSON.stringify(saved.items,null,2)],{type:'application/json'}));
          const link = node('a');
          link.href=href; link.download='匿名档案-'+kind+'-'+st.pages.length+'.json'; link.click();
          setTimeout(()=>URL.revokeObjectURL(href),1000);
        },token)));
      }
      panel.append(pages); notice('');
      if (focusRef && tab==='records') panel.querySelector('[data-reader-ref="'+CSS.escape(focusRef)+'"]')?.focus();
    } catch (error) {
      if (current(token)) notice(error.message || '无法读取，请刷新重试。', true);
    }
  }
  async function detail(row, revision, sourceRef) {
    clearPersonal();
    const token = ++sequence, key = tab;
    panel.replaceChildren(); heading(TAB[key].label + '详情', load); notice('正在读取…');
    const requests = {
      records:{action:'records.get', source_ref:row.source_ref, version:row.version},
      batches:{action:'batch.get', batch_id:row.batch_id},
      findings:{action:'conclusion.get', conclusion_id:row.conclusion_id,
        ...(revision ? {revision} : {}), ...(sourceRef ? {source_ref:sourceRef} : {})}
    };
    try {
      const item = await invoke(requests[key]);
      if (!current(token)) return;
      const fields = node('dl', '', 'ia-facts');
      for (const [label,get] of TAB[key].cols) {
        fields.append(node('dt',label),node('dd',value(get(item))));
      }
      panel.append(fields);
      if (key === 'records') {
        fields.append(node('dt','来源编号'), node('dd',item.source_ref));
        if (item.bot_ref) fields.append(node('dt','Bot 编号'),node('dd',item.bot_ref));
        if (actions.has('records.content')) panel.append(contentReader(item,token));
        if (item.state==='live' && item.anonymous_id && actions.has('identity.request') && actions.has('identity.get'))
          panel.append(personalLookup(item.anonymous_id,token));
        const sample = btn('读取获准样例', () => task(async () => {
          const next = await invoke({...requests.records,include_sample:true});
          if (!current(token)) return;
          sample.disabled = true;
          if (next.sample?.kind === 'business_case') {
            const facts=node('dl','','ia-facts ia-text-sample');
            for (const [field,label] of [['input','输入'],['actual','实际结果'],['expected','期望结果']])
              facts.append(node('dt',label),node('dd',next.sample[field],'ia-shared-text'));
            panel.append(node('h4','本人共享的业务样例'),facts);
          } else {
            panel.append(node('p', next.sample
              ? '输入 ' + value(next.sample.input) + '　实际 ' + value(next.sample.actual) + '　期望 ' + value(next.sample.expected)
              : '这一来源没有可共享的样例。', 'ia-empty'));
          }
        },token));
        panel.append(sample);
      } else if (key === 'batches') {
        const selected=node('div','','ia-batch-content');
        panel.append(table([['来源编号',r=>r.source_ref],['版本',r=>r.version],['匿名用户',r=>r.anonymous_id],
          ['处理状态',r=>r.processing_status]],item.items,actions.has('records.content')?r=>{
            selected.replaceChildren(node('h4','批次来源 '+r.source_ref),contentReader(r,token,item.batch_id));
          }:null),selected);
      } else {
        fields.append(node('dt','开发进度'),node('dd',value(item.development_state)));
        if (item.review_detail) panel.append(node('h4','结论说明'),node('p',item.review_detail,'ia-shared-text'));
        if (item.proposal) {
          const {when,steps,metric,target} = item.proposal;
          panel.append(node('h4','改进建议 · ' + value(when)));
          const list = node('ol');
          for (const step of steps) list.append(node('li',value(step)));
          panel.append(list,node('p','复测指标为' + value(metric) + (target == null ? '。' : '，目标 ' + target + '。')));
        }
        panel.append(node('h4','关联来源'),table([['来源编号',r=>r.source_ref],['版本',r=>r.version],['仍有效',r=>r.valid]],item.sources));
        const ownNotes=item.sources.filter(r=>r.valid && r.review_detail && r.review_detail!==item.review_detail);
        if (ownNotes.length) {
          panel.append(node('h4','各来源核准的说明'));
          const notes=node('dl','','ia-source-notes');
          for (const source of ownNotes) notes.append(node('dt',source.source_ref),node('dd',source.review_detail,'ia-shared-text'));
          panel.append(notes);
        }
        if (item.deliveries.length) panel.append(node('h4','回传记录'),table([['来源编号',r=>r.source_ref],
          ['版本',r=>r.revision],['送达状态',r=>r.delivery_state]],item.deliveries));
        if (item.revisions?.length > 1) panel.append(node('h4','修订记录'),table([
          ['版本',r=>r.revision],['修订时间',r=>time(r.at)],['发现',r=>r.finding],['建议动作',r=>r.action]
        ], item.revisions, r=>task(()=>detail(row,r.revision,sourceRef))));
      }
      notice('');
    } catch (error) {if (current(token)) notice(error.message, true);}
  }
  function report(data) {
    const facts = node('dl','','ia-facts');
    const counts = {records:'当前记录',users:'匿名用户',feedback:'含反馈记录',readers:'参与复盘的读者',
      received:'批次条目已确认收到',pages_served:'正文分片已送出',pages_received:'正文分片已确认收到',
      needs_evidence:'待补证',confirmed_contributions:'已核实贡献'};
    for (const [key,label] of Object.entries(counts)) facts.append(node('dt',label),node('dd',value(data.counts[key])));
    facts.append(node('dt','试用观察'),node('dd',value(data.observation_status)));
    panel.append(facts);
    for (const [label,rows] of [['高影响待复核',data.high_impact],['复发事项',data.recurrences]]) {
      panel.append(node('h4',label));
      if (rows.length) panel.append(table([['结论',r=>r.summary],['版本',r=>r.revision],['影响',r=>r.impact]],
        rows,r=>{tab='findings'; nav(); task(()=>detail(r));}));
      else panel.append(node('p','当前没有此类事项。','ia-empty'));
    }
    if (data.scopes.length) panel.append(node('h4','已保存的复盘范围'),table([
      ['范围编号',r=>r.scope_id],['周期（天）',r=>r.cadence_days],['已启用定时',r=>r.schedule_enabled],
      ['下次到期',r=>time(r.next_due_at)]
    ],data.scopes));
  }
  function cleanup(token) {
    const form = node('form', '', 'ia-filters');
    const [who, anon] = input('匿名用户', '', '全部用户');
    const [retention, days] = input('保留天数', '30');
    days.type = 'number'; days.min = '0'; days.max = '36500'; days.required = true;
    const preview = node('button','预览清理','ia-primary'); preview.type = 'submit';
    const result = node('div', '', 'ia-action-result');
    let change = 0;
    form.oninput = () => {change++; result.replaceChildren(); notice('');};
    form.onsubmit = event => {
      event.preventDefault();
      const revision = ++change;
      result.replaceChildren(); notice('正在预览…');
      task(async () => {
        const p = await invoke({action:'cleanup.preview', request_id:crypto.randomUUID(), filters:anon.value.trim()?{anonymous_id:anon.value.trim()}:{},
          retention_days:Number(days.value)});
        if (!current(token) || revision !== change) return;
        const requestId = crypto.randomUUID();
        result.append(node('p','到期可清理 ' + p.eligible_count + ' 项，预计释放 ' + bytes(p.estimated_bytes)
          + '。仍受保护 ' + p.protected_count + ' 项。'));
        if (p.eligible_count && actions.has('cleanup.execute')) {
          const apply = btn('确认清理这批资料', () => task(async () => {
            apply.disabled = true;
            try {
              const saved = await invoke({action:'cleanup.execute',preview_id:p.preview_id,request_id:requestId});
              if (current(token) && revision === change) {
                result.replaceChildren(node('p','已清理 ' + saved.removed_count + ' 项，实际释放归档内容 ' + bytes(saved.released_bytes) + '。'));
              }
            } finally {apply.disabled = false;}
          },token),'ia-danger');
          result.append(apply);
        }
        notice('');
      },token);
    };
    form.append(who,retention,preview); panel.append(form,result);
  }
  async function start() {
    const token = ++sequence;
    notice('正在核对当前会话权限…');
    try {
      const info = await invoke({action:'contract'});
      if (!current(token)) return;
      actions = new Set(info.actions);
      await load();
    } catch (error) {
      if (current(token)) {notice(error.message, true); panel.replaceChildren(btn('重新连接',()=>task(start)));}
    }
  }
  task(start);
  return () => {
    alive=false;sequence++;clearPersonal();
    document.removeEventListener('visibilitychange',onVisibility);
    window.removeEventListener('pagehide',clearPersonal);root.remove();
  };
}
