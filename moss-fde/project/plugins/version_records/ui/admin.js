import {createTransientNotice} from './notice.js';

const stamp = value => value ? new Date(value).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai',hour12:false}) : '未登记';
const version = value => value ? `v${value}` : '未记录';
const sourceName = value => value === 'manual' ? '人工登记' : '磁盘声明快照';
const node = (tag, text='', cls='') => {const element=document.createElement(tag);element.textContent=text;element.className=cls;return element;};
function button(text, action, cls='btn') {const element=node('button',text,cls);element.type='button';element.onclick=action;return element;}

export function mountVersionRecords(element, options={}) {
  const root=node('section','','version-records dsh-professional-ui');
  for(const file of ['professional.css','admin.css']){const css=node('link');css.rel='stylesheet';css.href=new URL(`./${file}`,import.meta.url).href;root.append(css);}
  element.append(root);
  const current=()=>alive && (typeof options.isCurrent!=='function'||options.isCurrent());
  let alive=true, state=null, tab='overview', query='', category='全部', historyKind='全部', offset=0, history=[], busy=false, historySequence=0;
  let draft=null, pending=null, form=null, formTarget=null, formVersion=null, formSummary=null;
  const expanded=new Set(), combinations=new Map();
  const noticeElement=node('div','','vr-notice');root.append(noticeElement);
  const notice=createTransientNotice(noticeElement,{className:'vr-notice',errorClassName:'vr-notice vr-error',closeClassName:'vr-close'});
  if(!options.headingProvided){const heading=node('header','','vr-heading');heading.append(node('h2','版本记录'));root.append(heading);}
  const toolbar=node('div','','vr-toolbar'), tabs=node('nav','','vr-tabs');tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','版本记录页面');
  const tabItems=[['overview','概览'],['plugins','插件版本'],['history','更新记录']];
  for(const [id,label] of tabItems){const b=button(label,()=>switchTab(id),'vr-tab');b.setAttribute('role','tab');b.id=`vr-tab-${id}`;tabs.append(b);}
  toolbar.append(tabs,button('刷新',()=>run(reload)),button('登记版本',()=>openForm(),'btn primary'));root.append(toolbar);
  const editor=node('div'), content=node('div','','vr-content'), pageBody=node('div','','vr-page-body');content.setAttribute('role','tabpanel');pageBody.append(editor,content);root.append(pageBody);

  async function invoke(payload){
    if(!current())throw Error('页面已切换，请重新打开。');
    const value=await options.client.invoke(payload);
    if(!current())throw Error('页面已切换，请重新打开。');
    if(!value.ok)throw Object.assign(Error(typeof value.error==='string'?value.error:value.error?.message||'操作未完成。'),{code:value.error?.code});
    return value.result;
  }
  async function run(action){try{await action();}catch(error){if(current())notice.show(error.message,true);}}
  async function reload(){
    const result=await invoke({action:'status'});
    while(result.components.length<result.components_total){
      const page=await invoke({action:'components',offset:result.components.length,limit:50});
      if(page.revision!==result.revision)throw Error('记录已变化，请刷新后重试。');
      if(!page.components.length)throw Error('版本组件读取不完整，请刷新后重试。');
      result.components.push(...page.components);
    }
    state=result;
    if(tab==='history')await loadHistory();else render();
  }
  async function loadHistory(candidate=offset){
    const sequence=++historySequence;
    const result=await invoke({action:'list',offset:candidate,limit:20});
    if(sequence!==historySequence)return;
    offset=candidate;history=result.records;render();
  }
  function switchTab(value){tab=value;if(value==='history')run(loadHistory);else render();}
  function foot(parent){parent.append(node('p',`声明采集于 ${stamp(state.captured_at)}。登记信息与磁盘声明均不证明实际运行版本；运行状态：未核实。`,'vr-footnote'));}
  function badge(text){return node('span',text,'badge');}
  function componentMeta(parent,row){
    parent.append(node('p',`${sourceName(row.source)} · ${row.registered_at?stamp(row.registered_at):'未登记'}${row.actor?` · 操作者 ${row.actor}`:''}`,'vr-meta'));
  }
  function card(title){const box=node('article','','vr-card');box.append(node('h3',title));return box;}
  function summaryCard(row, large=false){
    const box=card(row.name);box.append(node('strong',version(row.version),large?'vr-main-version':'vr-sdk-version'));
    box.append(node('p',row.summary||'尚未登记改动说明。','vr-summary'));componentMeta(box,row);
    const detail=node('details');detail.append(node('summary','来源与运行核实'),node('p',`声明来源：${row.source_ref||'未记录'}`,'vr-meta'),node('p','运行版本：未核实','vr-meta'));box.append(detail);return box;
  }
  function overview(){
    const grid=node('div','','vr-overview');
    for(const kind of ['application','sdk']){const row=state.components.find(c=>c.kind===kind);if(row)grid.append(summaryCard(row,kind==='application'));}
    content.append(grid);
    const latest=card('最近登记'), records=state.records.slice(0,5);
    if(!records.length)latest.append(node('p','还没有人工登记。上方展示已采集的真实声明版本。','vr-meta'));
    for(const row of records){const item=node('div','','vr-latest');item.append(node('strong',`${row.name} ${version(row.version)}`),node('p',row.summary),node('p',stamp(row.registered_at),'vr-meta'));latest.append(item);}
    latest.append(button('查看全部更新记录 →',()=>switchTab('history'),'vr-link'));content.append(latest);foot(content);
  }
  function pluginList(){
    const filters=node('div','','vr-filters'), search=node('input');search.className='cfg-input';search.type='search';search.placeholder='搜索插件名称、版本或改动';search.setAttribute('aria-label','搜索插件');search.value=query;
    const select=node('select');select.className='cfg-select';select.setAttribute('aria-label','插件分类');
    const plugins=state.components.filter(c=>c.kind==='plugin');
    for(const value of ['全部',...new Set(plugins.map(c=>c.category||'未分类'))]){const option=node('option',value);option.value=value;select.append(option);}select.value=category;
    const list=node('div','','vr-plugin-list'), count=node('span','','vr-meta');
    const draw=()=>{
      list.replaceChildren();const q=query.trim().toLocaleLowerCase();
      const found=plugins.filter(row=>(category==='全部'||(row.category||'未分类')===category)&&[row.name,row.id,row.version,row.summary].join(' ').toLocaleLowerCase().includes(q));
      count.textContent=`${found.length} 个插件`;
      if(!found.length){list.append(node('div','没有找到匹配的插件，试试其他关键词或分类。','vr-empty'));return;}
      for(const row of found){
        const item=node('article','','vr-plugin'), head=node('div','','vr-plugin-head'), text=node('div');
        text.append(node('h3',row.name),node('p',row.summary||'尚未登记改动说明。','vr-summary'));
        const action=button(expanded.has(row.id)?'收起详情':'展开详情',()=>{expanded.has(row.id)?expanded.delete(row.id):expanded.add(row.id);draw();},'vr-link');action.setAttribute('aria-expanded',String(expanded.has(row.id)));
        head.append(text,badge(version(row.version)),action);item.append(head);componentMeta(item,row);
        if(expanded.has(row.id)){
          const detail=node('div','','vr-detail');detail.append(node('p',`分类：${row.category||'未分类'} · 标识：${row.id.replace(/^plugin:/,'')}`),node('p',`来源：${sourceName(row.source)} · ${row.source_ref||'未记录'}`),node('p','运行版本：未核实'));
          detail.append(button('查看更新记录 →',()=>{historyKind='plugin';switchTab('history');},'vr-link'));item.append(detail);
        }
        list.append(item);
      }
    };
    search.oninput=()=>{query=search.value;draw();};select.onchange=()=>{category=select.value;draw();};filters.append(search,select,count);content.append(filters,list);draw();foot(content);
  }
  function historyPage(){
    const filters=node('div','','vr-filters');
    for(const [kind,label] of [['全部','全部'],['application','主程序'],['sdk','SDK'],['plugin','插件']]){const b=button(label,()=>{historyKind=kind;render();},'btn sm');b.setAttribute('aria-pressed',String(historyKind===kind));filters.append(b);}
    content.append(filters);
    const rows=history.filter(row=>historyKind==='全部'||row.kind===historyKind);
    if(!rows.length)content.append(node('div',history.length?'本页没有此类记录，可切换分类或翻页查看。':'还没有更新记录。登记版本后，这里会保留当时的完整组合。','vr-empty'));
    for(const row of rows){
      const item=card(`${row.name} ${version(row.version)}`);item.append(node('p',row.summary,'vr-summary'));componentMeta(item,row);
      const detail=node('details'), title=node('summary','查看完整版本组合');detail.append(title);
      const target=node('div','','vr-combination');detail.append(target);
      function draw(){
        target.replaceChildren();const record=combinations.get(row.id);if(!record)return;
        target.append(node('p',`此组合固定于 ${stamp(record.registered_at)}，不随后续登记或声明变化而改变。`,'vr-meta'));
        for(const component of record.combination){const line=node('div','','vr-combination-row');line.append(node('span',component.name),node('span',version(component.version)),node('span',sourceName(component.source),'vr-meta'));target.append(line);}
        target.append(node('p','运行核实：未核实。','vr-footnote'));
      }
      detail.ontoggle=()=>{if(!detail.open)return;if(combinations.has(row.id)){draw();return;}target.textContent='正在读取组合…';run(async()=>{
        const record=await invoke({action:'history',id:row.id});
        while(record.combination.length<record.combination_total){
          const page=await invoke({action:'combination',id:row.id,offset:record.combination.length,limit:50});
          if(!page.components.length)throw Error('版本组合读取不完整，请重试。');
          record.combination.push(...page.components);
        }
        combinations.set(row.id,record);draw();
      });};
      item.append(detail);content.append(item);
    }
    const pager=node('div','','vr-pager');
    const previous=button('上一页',()=>run(()=>loadHistory(Math.max(0,offset-20))));previous.disabled=offset===0;
    const next=button('下一页',()=>run(()=>loadHistory(offset+20)));next.disabled=offset+history.length>=state.total;
    pager.append(previous,node('span',`第 ${Math.floor(offset/20)+1} 页 · 共 ${state.total} 条`,'vr-meta'),next);content.append(pager);foot(content);
  }
  function render(){
    if(!current())return;
    [...tabs.children].forEach((b,index)=>{const active=tabItems[index][0]===tab;b.setAttribute('aria-selected',String(active));b.tabIndex=active?0:-1;});
    content.setAttribute('aria-labelledby',`vr-tab-${tab}`);content.replaceChildren();
    if(!state){content.append(node('p','正在读取版本记录…','vr-meta'));return;}
    if(tab==='overview')overview();else if(tab==='plugins')pluginList();else historyPage();
  }
  tabs.onkeydown=event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();let at=tabItems.findIndex(([id])=>id===tab);at=event.key==='Home'?0:event.key==='End'?2:(at+(event.key==='ArrowRight'?1:2))%3;switchTab(tabItems[at][0]);tabs.children[at].focus();};
  function report(){options.onDirtyChange?.(!!draft);}
  function closeForm(){draft=null;pending=null;form=null;editor.replaceChildren();report();}
  function openForm(){
    if(!state)return;if(form){formVersion.focus();return;}
    draft={target:'application',version:'',summary:''};report();
    form=node('form','','vr-editor');form.append(node('h3','登记版本'),node('p','填写实际版本与简短改动，同时保存当前完整版本组合。登记不会修改源码或运行环境。','vr-meta'));
    const grid=node('div','','vr-form-grid');
    function field(label,input){const wrap=node('label',label,'vr-field');wrap.append(input);grid.append(wrap);return wrap;}
    formTarget=node('select');formTarget.className='cfg-select';for(const row of state.components){const option=node('option',row.name);option.value=row.id;formTarget.append(option);}formTarget.value=draft.target;
    formVersion=node('input');formVersion.className='cfg-input';formVersion.required=true;formVersion.maxLength=80;formVersion.placeholder='例如 0.6.14';
    formSummary=node('textarea');formSummary.className='cfg-input';formSummary.required=true;formSummary.maxLength=1000;formSummary.rows=3;formSummary.placeholder='用一两句话说明这次改了什么';
    field('登记对象',formTarget);field('版本号',formVersion);field('更新说明',formSummary).classList.add('vr-span');
    const update=()=>{draft={target:formTarget.value,version:formVersion.value,summary:formSummary.value};pending=null;report();};formTarget.onchange=update;formVersion.oninput=update;formSummary.oninput=update;
    const actions=node('div','','vr-form-actions'), cancel=button('取消',closeForm), save=node('button','保存记录','btn primary');save.type='submit';actions.append(cancel,save);form.append(grid,actions);editor.append(form);
    const inputs=[save,cancel,formTarget,formVersion,formSummary];
    form.onsubmit=event=>{event.preventDefault();if(busy)return;busy=true;inputs.forEach(input=>input.disabled=true);
      if(!pending)pending={action:'register',...draft,expected_revision:state.revision,request_id:crypto.randomUUID()};
      run(async()=>{
        try{await invoke(pending);await reload();closeForm();offset=0;tab='history';await loadHistory();notice.show('版本记录已保存并重新读回。');}
        catch(error){if(error.code==='revision_conflict'){pending=null;await reload();}throw error;}
        finally{busy=false;if(current())inputs.forEach(input=>input.disabled=false);}
      });
    };formVersion.focus();
  }
  render();run(reload);
  return {getDraft:()=>draft?{...draft}:null,beforeLeave:async()=>!draft||(typeof options.confirmDiscard==='function'?await options.confirmDiscard():false),destroy(){alive=false;notice.destroy();options.onDirtyChange?.(false);root.remove();}};
}
