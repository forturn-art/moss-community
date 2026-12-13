/** approved UI. Public client only; no private HTTP or identity payloads. */
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const LIST_PAGE_SIZE = 20;
const userError = error => ({source_delete_required:'删除由来源业务插件控制，请在来源业务中处理。',folder_has_children:'此文件夹中还有子文件夹，请先移动或删除子文件夹。',folder_has_datasets:'此文件夹中还有数据集，请先移动数据集。',folder_has_templates:'此文件夹中还有套表模板，请先处理模板。',configuration_required:'整理服务尚未配置，请联系管理员；资料未被移动或删除。',forbidden:'没有执行此操作的权限。',not_found:'文件或文件夹已不存在，或你没有访问权限。'}[error] || error);
const labels = {file:'文件',dataset:'数据集',template:'套表模板'};
const unavailable = name => new Error(`${name}尚未接通公开服务（service_not_ready），未执行操作。`);
const bytes = (value, base = 1024) => {
  if (!Number.isFinite(value) || value < 0) return '—';
  const units = ['B','KB','MB','GB','TB']; let index = 0;
  while (value >= base && index < units.length - 1) {value /= base; index++;}
  return `${Number(value.toFixed(index ? 1 : 0))} ${units[index]}`;
};
const capacityBytes = value => bytes(value,1000);
const date = value => {if(!value||Number.isNaN(Date.parse(value)))return '—';const d=new Date(value);return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;};
function unwrap(response) {
  if (response?.ok !== true || !Object.hasOwn(response, 'result')) throw new Error(response?.error || '公开服务返回无效');
  return response.result;
}
function fileType(f) {
  const declared=f.raw.type;
  if(typeof declared==='string'&&declared&&!declared.includes('/'))return declared;
  return f.name.includes('.')?f.name.split('.').at(-1).toUpperCase():'文件';
}
function item(kind, raw) {
  const id = kind === 'file' ? raw.id : kind === 'dataset' ? raw.dataset_ref : raw.template_ref;
  if (typeof id !== 'string' || !id) throw Error('资料列表返回无效引用');
  return {kind,id,key:`${kind}:${id}`,raw,name:kind === 'dataset' ? raw.save_plan?.name || id : raw.name || id,
    size:kind === 'file' ? raw.size || bytes(raw.size_bytes) : kind === 'dataset' ? bytes(raw.save_plan?.estimated_bytes) : bytes(raw.size_bytes),
    created:date(raw.created_at),folder:raw.folder_id || null,
    favorite:kind === 'file' && !!raw.favorite,version:raw.version || raw.digest || raw.content_hash};
}

function sourceRange(value) {
  const text=value.trim().toUpperCase();
  const match=/^([A-Z]{1,3})([1-9]\d{0,6}):([A-Z]{1,3})([1-9]\d{0,6})$/.exec(text);
  const col=s=>[...s].reduce((n,c)=>n*26+c.charCodeAt(0)-64,0);
  if(!match)throw Error('请输入范围，例如 A1:D50；第一行用作列名。');
  const [,a,t,b,z]=match, left=col(a),top=Number(t),right=col(b),bottom=Number(z);
  if(right>16384||bottom>1048576||left>right||top>=bottom||right-left>=50||
    (right-left+1)*(bottom-top+1)>10000)throw Error('请选择含表头和数据的范围，最多 50 列、10,000 个单元格。');
  return {text,col,left,top,right,bottom};
}

function buildDatasetRows(range,cells) {
  const table=new Map();
  for(const cell of cells){
    const match=/^([A-Z]{1,3})([1-9]\d*)$/.exec(cell.cell||'');
    if(!match)throw Error('原件返回的单元格位置无效。');
    const x=range.col(match[1]),y=Number(match[2]);
    if(x<range.left||x>range.right||y<range.top||y>range.bottom)throw Error('原件返回了所选范围以外的数据。');
    if(cell.type==='f'||cell.xml_type==='formula'||cell.formula!=null||cell.type==='e')
      throw Error('范围含公式或错误值。请在原件核对后选取纯值区域。');
    const row=table.get(y)||new Map();
    if(row.has(x))throw Error('原件返回了重复单元格。');
    // Preserve source strings and the exact original numeric literal rather than JS float formatting.
    const value=cell.xml_type==='n'&&cell.raw_value!=null?cell.raw_value:cell.value;
    row.set(x,value==null?'':String(value));table.set(y,row);
  }
  const head=table.get(range.top);
  const schema=Array.from({length:range.right-range.left+1},(_,i)=>({
    key:'c'+(i+1),name:head?.get(range.left+i)?.trim()||'',type:'text'}));
  if(schema.some(c=>!c.name||c.name.length>120)||new Set(schema.map(c=>c.name)).size!==schema.length)
    throw Error('范围首行必须是完整且不重名的列名。');
  const last=Math.max(range.top,...table.keys());
  if(last===range.top)throw Error('所选范围没有数据。');
  const rows=Array.from({length:last-range.top},(_,i)=>Object.fromEntries(schema.map((c,j)=>[
    c.key,table.get(range.top+i+1)?.get(range.left+j)??''])));
  return {schema,rows};
}

/** Native host signature: mountResourceLibrary(element, context).
 * Also accepts {element,client,...}. Public helpers are injected by the host;
 * missing helpers produce explicit errors, never private fallbacks.
 */
export function mountCandidateResourceLibrary(element, context) {
  const files = context.client.files;
  return mountResourceLibrary(element, {...context, candidateCatalogOnly:true,
    ui:{...context.ui, renameFile:files.rename, deleteFile:files.remove}});
}

export function mountResourceLibrary(element, context) {
  if (!context) {context = element; element = context?.element;}
  if (!element || !context?.client?.query || !context.client.invoke) throw Error('个人空间公开客户端未提供');
  const api = context.client, doc = element.ownerDocument, win = doc.defaultView;
  const catalogOnly = context.candidateCatalogOnly === true;
  const administrative = !catalogOnly && context.view === 'admin';
  const uploadId = catalogOnly ? 'fde-upload-'+win.crypto.randomUUID() : '';
  const uploadInput = catalogOnly ? doc.createElement('input') : null;
  if(uploadInput){uploadInput.type='file';uploadInput.id=uploadId;uploadInput.dataset.upload='';
    uploadInput.className='fde-upload-input';element.append(uploadInput);}
  const stylesheet=doc.createElement('link');stylesheet.rel='stylesheet';stylesheet.href=new URL('./style.css',import.meta.url).href;element.append(stylesheet);
  const owner = JSON.stringify([context.identity?.tenant_id,context.identity?.account_id]);
  const draft = context.initialDraft?.owner === owner ? context.initialDraft : {};
  const supplied = context.initialContext || {};
  const selection = !administrative && supplied.selection?.v===1 && ['file','folder'].includes(supplied.selection.mode)
    && typeof supplied.selection.request_id==='string' && supplied.selection.request_id.trim() && supplied.selection.request_id.length<=200
    && typeof context.onContextChange==='function' ? supplied.selection : null;
  let selectionSettled=false;
  // 默认图标模式。旧草稿里的 layout 会被忽略，否则历史选择（列表）会把新默认值覆盖掉；
  // 其余草稿字段（文件夹、搜索、密度等）照常恢复。
  const {layout:_draftLayout, ...draftRest} = draft;
  let state = {folder:null,tab:'all',kind:'all',layout:'grid',density:'comfortable',page:1,q:'',width:220,expanded:[],...(supplied.personalSpace ? {width:supplied.width,expanded:supplied.expanded} : {}),...draftRest};
  if(selection){
    state={...state,folder:Object.hasOwn(selection,'folder')?selection.folder:null,tab:'all',kind:'all',page:1,q:''};
  }
  state.width = Math.max(220,Math.min(420,Number(state.width)||220));
  state.page = Math.max(1,Math.trunc(Number(state.page)||1));
  const expanded = new Set(state.expanded || []);
  let alive = true, sequence = 0, detailSequence = 0, busy = false, loading = true;
  let pageSize = LIST_PAGE_SIZE, layoutFrame = 0;
  let folders = [], files = [], datasets = [], templates = [], errors = [], error = '', notice = '', selected = null;
  let capacitySequence = 0, capacityLoading = true, capacityError = '';
  let usage = null, policy = null, editor = null, preview = null, previewError = '', previewHandle = null;
  let importSettings = null, importRows = '', importSettingsError = '';
  let draggedFile = null, menuPosition = null, menuTrigger = null;
  const checked = new Set();
  let drag = null, urls = [], copyFailed = false;
  const current = () => alive && context.isCurrent?.() !== false;
  const controller = new AbortController();
  const q = selector => element.querySelector(selector);
  const remember = () => context.onDirtyChange?.(false);
  const request = async (payload, mutation = false) => {
    if(selection&&mutation)throw Error('选择模式不修改资料');
    const value = await api[mutation ? 'invoke' : 'query'](payload,{signal:controller.signal});
    if (!current()) throw new DOMException('页面已离开','AbortError');
    return unwrap(value);
  };
  const datasetRequest = (payload, mutation = false) => request({action:'dataset',request:payload},mutation);
  const sourceRequest = payload => request({action:'source',request:payload});
  const canImport = f => !selection&&catalogOnly&&f?.kind==='file'&&/\.(csv|xlsx)$/i.test(f.name)&&typeof api.datasets?.confirm==='function';
  async function readSource(f, options={}, consume) {
    const opened=await sourceRequest({action:'tabular.open',source_ref:{kind:'library_file',fid:f.id},...options});
    try { return await consume(opened); }
    finally {await sourceRequest({action:'tabular.close',reader_ref:opened.reader_ref}).catch(()=>{});}
  }
  async function startImport(f) {
    if(!canImport(f))throw unavailable('整理为数据集');
    await readSource(f,{mode:'preview',range:'A1:A1'},opened=>{
      const sheets=opened.metadata?.sheets;
      if(!Array.isArray(sheets)||!sheets.length)throw Error('无法读取原件工作表。');
      editor={mode:'dataset-import',file:f,sheets,sheet:sheets.length===1?sheets[0]:'',range:'',
        name:f.name.replace(/\.[^.]+$/,'').slice(0,200),sha:opened.source_sha256,
        version:opened.version,prepared:null,preview:null};
    });
  }
  async function prepareImport(e) {
    if(!e.sheet||!e.sheets.includes(e.sheet))throw Error('请选择要整理的工作表。');
    if(!e.name.trim())throw Error('请输入数据集名称。');
    const range=sourceRange(e.range);
    const tabular=await readSource(e.file,{mode:'scan',sheet:e.sheet,range:range.text,
      expected_source_sha256:e.sha,expected_version:e.version},async opened=>{
      const cells=[];
      for(let pageIndex=0;pageIndex<40;pageIndex++){
        const page=await sourceRequest({action:'tabular.page',reader_ref:opened.reader_ref,page_index:pageIndex});
        if(page.source_sha256!==e.sha||page.version!==e.version||page.page_index!==pageIndex||
          !Array.isArray(page.cells))throw Error('原件或读取范围已变化，请重新打开。');
        cells.push(...page.cells);
        if(cells.length>10000)throw Error('读取范围超过限制，请缩小范围。');
        if(page.eof===true){
          if(page.metadata?.selection_complete!==true)throw Error('所选范围未完整读取，未生成数据集。');
          return buildDatasetRows(range,cells);
        }
      }
      throw Error('读取范围超过限制，请缩小范围。');
    });
    const payload={action:'prepare',source_ref:{kind:'library_file',fid:e.file.id},source_sha256:e.sha,
      ...tabular,plan:{complete:true,name:e.name.trim(),sheet:e.sheet,range:range.text,folder_id:e.file.folder},
      idempotency_key:win.crypto.randomUUID()};
    if(new TextEncoder().encode(JSON.stringify(payload)).length>512*1024)
      throw Error('整理结果超过 512 KiB，请缩小本次范围。');
    e.prepared=await datasetRequest(payload,true);
    e.preview=await datasetRequest({action:'preview',transaction_ref:e.prepared.transaction_ref,
      expected_digest:e.prepared.digest,limit:20,max_bytes:128*1024},true);
    if(!e.preview?.preview_only||!Array.isArray(e.preview.rows))throw Error('无法核对保存前预览。');
  }
  async function cancelImport(e) {
    if(e.prepared)await datasetRequest({action:'cancel',transaction_ref:e.prepared.transaction_ref},true);
    editor=null;
  }
  async function saveImport(e) {
    if(!e.preview||!e.prepared)throw Error('请先核对预览。');
    const {transaction_ref:ref,digest}=e.prepared;
    const receipt=await api.datasets.confirm(ref,digest,{signal:controller.signal});
    const saved=await datasetRequest({action:'commit',transaction_ref:ref,confirmation_ref:receipt.confirmation_ref},true);
    if(saved.state!=='committed'||!saved.dataset_ref)throw Error('保存回执不完整，请刷新核对。');
    const readback=await datasetRequest({action:'read',dataset_ref:saved.dataset_ref,limit:1});
    if(readback.version!==digest||readback.total_rows!==e.prepared.row_count)throw Error('未能核实保存结果，请重新打开数据集核对。');
    editor=null;state.tab='all';state.kind='dataset';state.q='';state.page=1;
    await load();
    const entry=datasets.find(d=>d.id===saved.dataset_ref);
    if(entry)await open(entry);
    notice='数据集已保存，原件未修改。';
  }
  const showCollections = () => !selection && state.tab === 'all';
  const report = e => {if (current() && e?.name !== 'AbortError') {error = userError(e.message || String(e)); render();}};
  async function act(fn) {
    if (!current() || busy) return;
    busy = true; error = ''; notice = ''; render();
    try {await fn();} catch (e) {report(e);} finally {if (current()) {busy = false; render();}}
  }
  const path = id => {
    const result = [], seen = new Set();
    while (id && !seen.has(id)) {seen.add(id); const found = folders.find(f => f.id === id); if (!found) break; result.unshift(found); id = found.parent_id;}
    return result;
  };
  function visibleItems() {
    // All catalog files were filtered by the provider, before pagination.
    // Received datasets carry the provider's persisted destination folder.
    // Recent/favorite flags remain file-only until their provider supports them.
    const extra = state.tab === 'all' ? [...datasets,...templates].filter(f=>f.folder===state.folder) : [];
    const children=state.tab==='all'&&state.kind==='all'?folders.filter(f=>(f.parent_id||null)===state.folder).map(f=>({...f,kind:'folder',key:'folder:'+f.id,raw:f,folder:f.parent_id||null,size:'文件夹',created:date(f.created_at)})):[];
    const items=[...children,...files,...extra].filter(f => (state.kind === 'all' || f.kind === state.kind) && f.name.toLocaleLowerCase().includes(state.q.trim().toLocaleLowerCase()));
    if(state.tab==='all')items.sort((a,b)=>(b.kind==='folder')-(a.kind==='folder')||(Date.parse(b.raw.created_at)||0)-(Date.parse(a.raw.created_at)||0));
    return items;
  }
  async function loadCapacity() {
    const stamp = ++capacitySequence;
    capacityLoading = true; capacityError = ''; usage = null; policy = null; render();
    try {
      const [nextUsage,nextPolicy] = await Promise.all([request({action:'usage'}),request({action:'policy'})]);
      if (!current() || stamp !== capacitySequence) return;
      const used = nextUsage?.usage?.size_bytes, limit = nextPolicy?.policy?.size_limit_bytes;
      if (!Number.isSafeInteger(used) || used < 0 || !nextPolicy?.policy ||
          !(limit === null || Number.isSafeInteger(limit) && limit > 0) ||
          nextUsage.policy_version && nextPolicy.policy_version && nextUsage.policy_version !== nextPolicy.policy_version)
        throw Error('容量数据未核实');
      usage = nextUsage; policy = nextPolicy;
    } catch (e) {
      if (!current() || stamp !== capacitySequence) return;
      capacityError = e.message || '容量读取失败';
    } finally {
      if (current() && stamp === capacitySequence) {capacityLoading = false; render();}
    }
  }
  async function loadImportSettings() {
    try {
      const value = await request({action:'preprocess_settings'});
      const rows = value?.config?.preprocess_part_rows;
      if (!Number.isInteger(rows) || rows < 1000 || rows > 5000 || !Number.isInteger(value.revision)) throw Error('未读到有效分段配置');
      importSettings = value; importRows = String(rows); importSettingsError = '';
    } catch (e) {if(current())importSettingsError = e.message || '配置读取失败';}
    if(current())render();
  }
  async function saveImportSettings() {
    if (!/^[0-9]+$/.test(importRows) || Number(importRows)<1000 || Number(importRows)>5000) throw Error('请输入1000～5000的整数');
    const wanted = Number(importRows);
    await request({action:'preprocess_settings',part_rows:wanted,expected_revision:importSettings.revision},true);
    const value = await request({action:'preprocess_settings'});
    if(value?.config?.preprocess_part_rows!==wanted || !Number.isInteger(value.revision)) throw Error('保存后的配置未核实，请重新读取');
    importSettings=value;importRows=String(wanted);notice='已保存：新建导入批次最多每段 '+wanted+' 行。已有批次和续跑保持原设置。';context.onDirtyChange?.(false);
  }
  async function load({keepItems=false}={}) {
    if(administrative && !importSettings)void loadImportSettings();
    const stamp = ++sequence, filter = {folder_id:state.folder,filter:state.tab,q:state.q,...(state.folder ? {include_intake:true} : {})};
    loading = !keepItems || loading; errors = []; render(); if(!catalogOnly)void loadCapacity();
    const operations = [
      ['目录',() => request({action:'list_folders'}),value => {if (!Array.isArray(value)) throw Error('目录返回无效'); folders = value;}],
      ['文件',() => request({action:'list_files',...filter}),value => {if (!Array.isArray(value)) throw Error('文件返回无效'); files = value.map(f => item('file',f));}],
      ['数据集',() => datasetRequest({action:'list'}),value => {if (!Array.isArray(value?.items)) throw Error('数据集返回无效'); datasets = value.items.map(f => item('dataset',f));}],
      ['套表模板',() => datasetRequest({action:'template_list'}),value => {if (!Array.isArray(value?.items)) throw Error('模板返回无效'); templates = value.items.map(f => item('template',f));}],
    ].filter(([name])=>!administrative&&(showCollections()||['目录','文件'].includes(name)));
    const results = await Promise.allSettled(operations.map(async ([,read]) => read()));
    if (!current() || stamp !== sequence) return;
    folders = []; files = []; datasets = []; templates = [];
    results.forEach((result,index) => {
      try {if (result.status === 'rejected') throw result.reason; operations[index][2](result.value);}
      catch (e) {errors.push(`${operations[index][0]}：${userError(e.message || String(e))}`);}
    });
    if (typeof context.ui?.icon !== 'function') errors.push('公共图标组件尚未接通。');
    if (typeof context.ui?.createPagination !== 'function') errors.push('公共分页组件尚未接通。');
    loading = false; context.onContextChange?.({folder:state.folder}); render();
  }
  function button(text, attrs = '', cls = '') {
    const unavailableHere=catalogOnly && (/data-action="(?:share-folder|reference)"/.test(attrs)
      || (attrs.includes('data-action="share"') && (selected?.kind!=='file'||typeof context.ui?.share!=='function'))
      || (attrs.includes('data-action="open-preview"') && typeof context.ui?.mountFilePreview!=='function'));
    if(unavailableHere)attrs+=' disabled title="此功能尚未接入独立候选"';
    if(!showCollections()&&/data-kind="(?:dataset|template)"/.test(attrs))attrs+=' disabled';
    return `<button type="button" class="${cls}" ${attrs} ${busy ? 'disabled' : ''}>${text}</button>`;}
  const icon = name => `<span data-icon="${name}" aria-hidden="true"></span>`;
  const deletionBlocked = f => f?.raw?.can_delete === false || f?.raw?.delete_control === 'source';
  const deletionReason = f => userError(f?.raw?.delete_denied_reason) || '删除由来源业务插件控制，请在来源业务中处理。';
  const protectionLabel = f => `${f.raw.source_label ? '来源：'+f.raw.source_label+'；' : ''}${deletionReason(f)}`;
  const lock = f => deletionBlocked(f) ? `<span class="source-lock" tabindex="0" role="img" aria-label="${esc(protectionLabel(f))}" title="${esc(protectionLabel(f))}"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/></svg><span class="source-tooltip" role="tooltip">${esc(protectionLabel(f))}</span></span>` : '';
  function glyph(f) {
    const ext=f.name.split('.').at(-1).toLowerCase();
    const type=f.kind==='folder'?'folder':f.kind==='dataset'?'sheet':f.kind==='template'?'template':ext==='pdf'?'pdf':/^(png|jpg|jpeg|gif|webp|svg|bmp|heic)$/.test(ext)?'image':/^(doc|docx|odt|rtf)$/.test(ext)?'word':/^(xls|xlsx|csv|ods)$/.test(ext)?'sheet':/^(ppt|pptx)$/.test(ext)?'slides':/^(zip|rar|7z|gz)$/.test(ext)?'archive':'text';
    const badge={pdf:'PDF',word:'W',sheet:'X',slides:'P',archive:'ZIP',template:'模',text:ext.length<=4?ext.toUpperCase():'TXT'}[type];
    const artwork=type==='folder'?'<path fill="#eab452" d="M3 12a4 4 0 0 1 4-4h12l5 5h17a4 4 0 0 1 4 4v20a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4Z"/><path fill="#f5ca72" d="M3 20a4 4 0 0 1 4-4h34a4 4 0 0 1 4 4v17a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4Z"/>':type==='image'?'<rect x="5" y="6" width="38" height="36" rx="5" fill="currentColor" fill-opacity=".08" stroke="currentColor" stroke-width="1.6"/><circle cx="16" cy="17" r="4" fill="currentColor" fill-opacity=".5"/><path d="m7 36 10-11 8 8 7-13 10 16" fill="none" stroke="currentColor" stroke-width="2"/>':`<path d="M10 4h19l10 10v28a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z" fill="currentColor" fill-opacity=".06" stroke="currentColor" stroke-width="1.6"/><path d="M29 4v10h10" fill="none" stroke="currentColor" stroke-width="1.6"/><text x="24" y="33" text-anchor="middle" fill="currentColor" font-family="system-ui,sans-serif" font-size="${badge?.length>2?10:16}" font-weight="650">${esc(badge)}</text>`;
    return `<span class="file-icon" data-file-type="${type}"><svg class="file-artwork" viewBox="0 0 48 48" aria-hidden="true">${artwork}</svg>${lock(f)}</span>`;
  }

  const favorite = f => f.kind!=='file'?'':button(icon('star'),`data-fav="${esc(f.key)}" aria-label="${f.favorite?'取消收藏':'收藏'} ${esc(f.name)}"`,f.favorite?'fav-on':'');
  function tree(parent = null, depth = 0, seen = new Set()) {
    return folders.filter(f => parent === null ? !f.parent_id || !folders.some(x => x.id === f.parent_id) : f.parent_id === parent).map(f => {
      if (seen.has(f.id)) return ''; const next = new Set([...seen,f.id]);
      const has = folders.some(x => x.parent_id === f.id), open = expanded.has(f.id);
      return `<div class="folder-row" data-drop-folder="${esc(f.id)}" style="--depth:${depth}">${button(has?icon(open?'chevron-down':'chevron-right'):'',`data-expand="${esc(f.id)}" aria-label="${open?'收起':'展开'}${esc(f.name)}" aria-expanded="${open}" ${has?'':'disabled'}`)}${button(`${icon('folder')}${lock({raw:f})}<span>${esc(f.name)}</span>`,`data-folder="${esc(f.id)}" title="${esc(path(f.id).map(x=>x.name).join(' / '))}"`,'folder-name'+(state.folder === f.id?' active':''))}${f.can_write===false?'':button('⋯',`data-folder-menu="${esc(f.id)}" aria-label="${esc(f.name)}的文件夹操作"`)}</div>${has && open ? tree(f.id,depth+1,next) : ''}`;
    }).join('');
  }
  const canProcess=f=>f?.kind==='file'&&/\.(csv|txt)$/i.test(f.name)&&context.canProcessFiles===true&&typeof context.onProcessFile==='function';
  const processButton=f=>canProcess(f)?button('隔离处理',`data-process="${esc(f.key)}" aria-label="隔离处理 ${esc(f.name)}"`):'';
  function rowTools(f) {
    if(f.kind==='folder')return f.can_write===false?'':button('⋯',`data-folder-menu="${esc(f.id)}" aria-label="${esc(f.name)}的图标操作"`);
    if(catalogOnly&&f.kind!=='file')return '';
    if(state.layout==='grid')return button('⋯',`data-file-menu="${esc(f.key)}" aria-label="${esc(f.name)}的操作"`,'file-more');
    return `<div class="row-tools">${canProcess(f)?button(icon('workflow'),`data-process="${esc(f.key)}" aria-label="隔离处理 ${esc(f.name)}" title="隔离处理"`):''}${[['open','external-link','打开'],['move','folder-input','移动'],['download','download','下载'],['delete','trash-2','删除']].map(([action,name,label]) => button(icon(name),`data-${action}="${esc(f.key)}" aria-label="${label} ${esc(f.name)}" title="${esc(action==='delete'&&deletionBlocked(f)?deletionReason(f):label)}" ${action==='delete'&&deletionBlocked(f)?'disabled':''}`)).join('')}</div>`;
  }
  function rows(shown) {
    if (loading) return '<div class="empty" role="status">正在读取资料…</div>';
    if (!shown.length) return `<div class="empty"><strong>${errors.length ? '部分资料未能读取' : state.q ? '没有找到匹配资料' : state.tab === 'favorites' ? '还没有收藏资料' : '这里还没有资料'}</strong><p>${errors.length ? '请查看错误并重试。' : state.q ? '试试其他名称，或清空搜索。' : '可以上传文件，或返回全部文件。'}</p>${state.q?button('清空搜索','data-action="clear-search"'):''}</div>`;
    const pick=f=>['file','folder'].includes(f.kind)?`<input type="checkbox" data-pick="${esc(f.key)}" aria-label="选择 ${esc(f.name)}" ${checked.has(f.key)?'checked':''} ${busy||f.raw.can_write===false?'disabled':''}>`:'';
    const attrs=f=>['file','folder'].includes(f.kind)?`draggable="${f.raw.can_write!==false}" data-drag-file="${esc(f.key)}" ${f.kind==='folder'?`data-drop-folder="${esc(f.id)}"`:''}`:'';
    const title = f => `<div class="file-cell">${pick(f)}${glyph(f)}<div>${button(esc(f.name),f.kind==='folder'?`data-folder="${esc(f.id)}" title="${esc(f.name)}" aria-label="打开文件夹 ${esc(f.name)}"`:`data-open="${esc(f.key)}" title="${esc(f.name)}"`,'file-link')}${state.layout!=='grid'&&!['file','folder'].includes(f.kind) ? `<small class="muted" style="display:block">${labels[f.kind]}${f.raw.expires_at?' · 到期 '+esc(date(f.raw.expires_at)):''}</small>` : ''}</div></div>`;
    if (state.layout === 'grid') return `<div class="grid-view">${shown.map(f=>`<article class="doc-card ${f.kind==='folder'?'folder-card':''}" ${attrs(f)}>${title(f)}<small class="item-meta" title="${esc([labels[f.kind],f.raw.expires_at?'到期 '+date(f.raw.expires_at):'',f.kind==='folder'?'':f.size].filter(Boolean).join(' · '))}">${esc(f.kind==='folder'?'':['dataset','template'].includes(f.kind)?labels[f.kind]+' · '+f.size:f.size)}</small>${f.favorite?'<span class="grid-favorite" title="已收藏">'+icon('star')+'</span>':''}${rowTools(f)}</article>`).join('')}</div>`;
    return `<div class="table-scroll"><table><thead><tr>${['名称','大小','类型','加入时间','收藏','操作'].map(t=>`<th>${t}</th>`).join('')}</tr></thead><tbody>${shown.map(f=>`<tr ${attrs(f)}><td>${title(f)}</td><td>${esc(f.size)}</td><td>${esc(f.kind === 'file' ? fileType(f) : f.kind === 'dataset' ? '表' : f.kind==='folder'?'文件夹':'模')}</td><td>${esc(f.created)}</td><td>${favorite(f)}</td><td>${rowTools(f)}</td></tr>`).join('')}</tbody></table></div>`;
  }
  const visibleFolder = id => {const f=folders.find(x=>x.id===id);return f?{...f,kind:'folder',key:'folder:'+id,raw:f}:null;};
  function editorHtml() {
    if (!editor) return '';
    const cancel=button('取消','data-action="close-editor"');
    if(editor.mode==='dataset-import'){
      const {file,sheets,sheet,range,name,prepared,preview:p}=editor;
      const options=sheets.map(s=>`<option value="${esc(s)}" ${sheet===s?'selected':''}>${esc(s)}</option>`).join('');
      const form=`<label>工作表 <select data-intake-field="sheet" aria-label="工作表"><option value="">请选择</option>${options}</select></label><label>单元格范围 <input data-intake-field="range" aria-label="单元格范围" value="${esc(range)}" placeholder="如 A1:D50"></label><label>数据集名称 <input data-intake-field="name" aria-label="数据集名称" value="${esc(name)}" maxlength="200"></label>`;
      const result=p?`<p>尚未保存 · ${esc(sheet)} / ${esc(range)} · 共 ${esc(prepared.row_count)} 条 · 保留 ${esc(prepared.save_plan?.retention_days)} 天</p><div class="table-scroll dataset-table"><table><thead><tr>${(p.schema||[]).map(c=>`<th>${esc(c.name)}</th>`).join('')}</tr></thead><tbody>${p.rows.map(r=>`<tr>${(p.schema||[]).map(c=>`<td>${esc(r[c.key])}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="muted">预览 ${p.rows.length} 条；保存写入选定范围，原件不变。</p>`:'';
      return `<div class="rl-dialog-shell" role="dialog" aria-modal="true" aria-label="整理为数据集"><section class="inline-editor rl-dialog"><h3>整理为数据集</h3><p class="muted">${esc(file.name)} · 首行作为列名，原件不会修改。</p>${error?`<p role="alert">${esc(error)}</p>`:''}${p?result:form}<div class="actions">${p?button('确认保存','data-action="intake-save"','primary'):button('预览结果','data-action="intake-preview"','primary')}${cancel}</div></section></div>`;
    }
    if(editor.mode==='menu'&&editor.object==='background')return `<div class="rl-folder-menu" role="menu" aria-label="当前目录操作" style="left:${menuPosition.left}px;top:${menuPosition.top}px">${button(icon('folder')+'新建文件夹','data-action="new-child" role="menuitem"')}${button(icon('upload')+'上传文件','data-action="upload" role="menuitem"')}</div>`;
    if(editor.mode==='menu') {
      const f=editor.object==='folder'?visibleFolder(editor.id):find(editor.key);
      const choices=editor.object==='folder'?[['child','folder','新建子文件夹'],['rename-folder','rename','改名'],['move-folder','folder-input','移动'],['share-folder','share','分享'],['delete-folder','trash-2','删除']]:[['open','external-link','打开'],['rename-menu-file','rename','改名'],['move','folder-input','移动'],['download','download','下载'],['fav','star',f?.favorite?'取消收藏':'收藏'],...(canProcess(f)?[['process','workflow','隔离处理']]:[]),['delete','trash-2','删除']];
      return `<div class="rl-folder-menu" role="menu" aria-label="${editor.object==='folder'?'文件夹':'资料'}操作" style="left:${menuPosition?.left||12}px;top:${menuPosition?.top||12}px">${choices.map(([a,i,t])=>button((i==='rename'?'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m16 3 5 5-13 13H3v-5L16 3Zm-2 2 5 5M3 21h18"/></svg>':i==='share'?'<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m9 10 6-4M9 14l6 4"/></svg>':icon(i))+`<span>${t}</span>`,`${editor.object==='folder'||a==='rename-menu-file'?`data-action="${a}"`:`data-${a}="${esc(f.key)}"`} role="menuitem" ${a.startsWith('delete')&&deletionBlocked(f)?'disabled':''}`,a.startsWith('delete')?'danger':'')).join('')}${deletionBlocked(f)?`<p class="source-explanation">${esc(protectionLabel(f))}</p>`:''}</div>`;
    }
    if (editor.mode === 'recommend') return `<div class="rl-dialog-shell" role="dialog" aria-modal="true" aria-label="整理建议"><section class="inline-editor rl-dialog" data-recommendations><h3>整理建议</h3><p class="muted">仅供参考，不会自动移动或删除资料。</p><p>${esc(editor.message || (editor.items.length?'请核对以下建议，再通过文件操作自行整理。':'当前目录没有需要调整的建议。'))}</p><ul>${editor.items.map(r=>`<li><strong>${esc(r.file)}</strong>：${esc({keep:'保持原位',move:'建议移动',new_folder:'建议新建目录',delete_duplicate:'建议删除重复件'}[r.action]||r.action)}${r.target?' · '+esc(r.target):''}${r.reason?' · '+esc(r.reason):''}</li>`).join('')}</ul>${button('关闭','data-action="close-editor"')}</section></div>`;
    return `<div class="rl-dialog-shell" role="dialog" aria-modal="true" aria-label="${esc(editor.title)}操作"><form class="inline-editor rl-dialog" data-editor><h3>${esc(editor.title)}</h3>${error?`<p class="error" role="alert">${esc(error)}</p>`:''}${editor.mode === 'move' ? `<select data-editor-target aria-label="移入目录"><option value="">根目录</option>${folders.filter(f=>f.id!==editor.id&&f.can_write!==false).map(f=>`<option value="${esc(f.id)}" ${editor.value===f.id?'selected':''}>${esc(path(f.id).map(x=>x.name).join(' / '))}</option>`).join('')}</select>` : `<input data-editor-name aria-label="名称" value="${esc(editor.value)}" required maxlength="200">`}<div class="actions">${button('保存','data-action="save-editor"','primary')}${cancel}</div></form></div>`;
  }
  function detailHtml() {
    const f = selected;
    const previewHtml = previewError ? `<div class="error" role="alert">${esc(previewError)}</div>` : preview === null ? '<p role="status">正在读取预览…</p>' : f.kind === 'template' ? `<pre>${esc(JSON.stringify(preview.definition,null,2))}</pre>` : f.kind === 'dataset' ? `<div class="table-scroll dataset-table"><table><thead><tr>${(preview.schema || []).map(c=>`<th>${esc(c.name || c.key)}</th>`).join('')}</tr></thead><tbody>${(preview.rows || []).map(r=>`<tr>${(preview.schema || []).map(c=>`<td>${esc(typeof r[c.key || c.name] === 'object' ? JSON.stringify(r[c.key || c.name]) : r[c.key || c.name])}</td>`).join('')}</tr>`).join('')}</tbody></table><p class="muted">本页 ${preview.rows?.length||0} 条 / 共 ${esc(preview.total_rows)} 条</p></div>` : '';
    const actions=catalogOnly&&f.kind!=='file'
      ? f.kind==='dataset'?button('导出 Excel',`data-download="${esc(f.key)}" ${previewError||!preview?'disabled':''}`,'primary')
        +button('删除数据集',`data-delete="${esc(f.key)}" ${deletionBlocked(f)||!f.version?'disabled':''}`,'danger'):''
      : button('打开','data-action="open-preview"','primary')+button('下载',`data-download="${esc(f.key)}"`)+processButton(f)+favorite(f)
        +(canImport(f)?button('整理为数据集','data-action="intake-open"'):'')
        +button('复制 @引用','data-action="reference"')+button('改名','data-action="rename-file"')+button('移入目录',`data-move="${esc(f.key)}"`)
        +button('分享','data-action="share"')+(f.kind==='dataset'?button('长期另存','data-action="save-long"'):'')
        +button('删除',`data-delete="${esc(f.key)}" ${deletionBlocked(f)?'disabled':''}`,'danger');
    return `<section class="detail"><div class="detail-head">${button('←','data-action="back" aria-label="返回个人空间" title="返回个人空间"','detail-back')}${glyph(f)}<div><h2>${esc(f.name)}</h2><p class="muted">${esc(f.size)} · 加入 ${esc(f.created)}${f.raw.source?' · '+esc(f.raw.source):''}</p></div></div><div class="facts"><span>类型：${esc(labels[f.kind])}</span><span>位置：${esc(path(f.folder).map(x=>x.name).join(' / ') || '根目录')}</span><span>保留：${f.raw.expires_at?esc(date(f.raw.expires_at))+' 到期':f.raw.lifecycle==='saved'?'已保存':f.kind==='template'?'无原值套表方法':'未核实'}</span><span>可见：仅自己</span></div>${actions?`<div class="actions">${actions}</div>`:''}${deletionBlocked(f)?`<p class="source-explanation">${esc(protectionLabel(f))}</p>`:''}${copyFailed?`<input readonly aria-label="手动复制引用" value="${esc('@'+f.name)}">`:''}<div class="preview" data-preview>${previewHtml}</div></section>`;
  }
  function adminHtml() {
    const cfg=policy?.policy;
    const intake = `<section class="admin-surface" aria-label="数据导入分段设置"><h3>数据导入</h3><p class="muted">仅对新建批次生效；已有批次和续跑保持原设置。数据较大时会提前分段。</p>${importSettingsError?`<p role="alert">${esc(importSettingsError)}</p>`:''}<label>每段最多行数 <input data-import-rows aria-label="每段最多行数" type="number" min="1000" max="5000" step="1" required value="${esc(importRows)}" ${!importSettings||busy?'disabled':''}></label><p class="muted">请输入1000～5000的整数，默认1000。</p>${button('保存分段设置',`data-action="save-import-settings" ${!importSettings?'disabled':''}`,'primary')}${button('重新读取设置','data-action="reload-import-settings"')}</section>`;
    return intake + `<div class="pagehead"><div><h2>个人空间容量管理</h2><p>沿用系统存储控制；只展示当前权限取得的有效策略和用量。</p></div>${button('管理存储配置','data-action="space"','primary')}</div><section class="admin-surface"><h3>有效策略与本人占用</h3><div class="facts" style="margin-top:16px"><span>已用：${capacityBytes(usage?.usage?.size_bytes)}</span><span>临时占用：${capacityBytes(usage?.usage?.temporary_bytes)}</span><span>资料数量：${esc(usage?.usage?.count??'—')}</span></div><div class="admin-grid"><p>空间上限：${capacityBytes(cfg?.size_limit_bytes)}</p><p>资料数量上限：${esc(cfg?.count_limit??'—')}</p><p>数据集保留：${cfg?esc(cfg.dataset_retention_days)+' 天':'—'}</p><p>临时数据集上限：${capacityBytes(cfg?.dataset_temp_limit_bytes)}</p></div><p class="muted">账户、租户和服务器管理仅通过已有获权入口；此页面不读取其他用户的私人资料。</p></section>`;
  }
  function capacityBreakdown() {
    const groups=usage?.ledger_breakdown;
    if(!Array.isArray(groups))return {file:null,dataset:null,template:null,unclassified:null};
    const values={file:0,dataset:0,template:0};
    for(const group of groups){
      if(!group||!Number.isSafeInteger(group.size_bytes)||group.size_bytes<0)return {file:null,dataset:null,template:null,unclassified:null};
      if(group.provider_id!=='resource-library')continue;
      const kind=['library-asset','library-upload'].includes(group.purpose)?'file':group.purpose==='dataset-template'?'template':['dataset','dataset-scan'].includes(group.purpose)?'dataset':null;
      if(kind)values[kind]+=group.size_bytes;
    }
    const classified=values.file+values.dataset+values.template,total=usage?.usage?.size_bytes;
    if(!Number.isSafeInteger(total)||total<classified)return {file:null,dataset:null,template:null,unclassified:null};
    return {...values,unclassified:total-classified};
  }
  function capacityHtml() {
    const head = '<div class="storage-head"><strong>空间用量</strong><span class="muted">仅本人</span></div>';
    if (capacityLoading) return `<section class="capacity" aria-label="个人空间用量">${head}<p role="status">正在读取空间用量…</p></section>`;
    if (capacityError) return `<section class="capacity" aria-label="个人空间用量">${head}<p role="status">容量读取失败</p><p class="muted">用量暂未核实，请重试。</p>${button('重新读取用量','data-action="reload-capacity"')}</section>`;
    const limit = policy.policy.size_limit_bytes, used = usage.usage.size_bytes, parts = capacityBreakdown();
    const percent = limit === null ? null : Math.min(100,Math.round(used / limit * 100));
    return `<section class="capacity" aria-label="个人空间用量">${head}<div class="storage-amount"><b>${capacityBytes(used)}</b><span> / ${limit === null ? '不限' : capacityBytes(limit)}</span></div>${percent === null ? '' : `<div class="bar" role="meter" aria-label="本人空间使用比例" aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100"><span style="width:${percent}%"></span></div>`}<div class="storage-meta"><span>${limit === null ? '未设置个人额度限制' : '还可用 '+capacityBytes(Math.max(0,limit-used))}</span><span>${percent === null ? '' : percent+'%'}</span></div>${limit !== null && used >= limit ? '<p class="storage-warning">空间已满，新上传可能受限；已有资料保留。</p>' : ''}<details class="storage-details" ${state.capacityExpanded ? 'open' : ''}><summary>用量明细</summary><div class="capacity-parts">${[['file','原文件'],['dataset','导入数据'],['template','套表模板']].map(([key,label])=>`<span>${label}<b>${parts[key]===null?'未核实':capacityBytes(parts[key])}</b></span>`).join('')}</div>${parts.unclassified ? `<div class="capacity-parts"><span>其他与历史<b>${capacityBytes(parts.unclassified)}</b></span></div>` : ''}<p class="muted">本人全部目录 · 共享引用不重复计量</p></details>${context.canOpenStorageManagement ? button('管理空间','data-action="space"','quiet') : ''}</section>`;
  }
  // Size icon pages from the actual grid, keeping the artwork at its fixed size.
  function fitIconPage() {
    if (layoutFrame || !current()) return;
    layoutFrame = win.requestAnimationFrame(() => {
      layoutFrame = 0;
      if (!current() || selected || administrative || loading) return;
      let next = LIST_PAGE_SIZE;
      const grid = q('.grid-view'), card = grid?.querySelector('.doc-card');
      if (state.layout === 'grid' && card) {
        const style = win.getComputedStyle(grid), columns = style.gridTemplateColumns.split(/\s+/).length;
        const gap = parseFloat(style.rowGap) || 0, height = card.getBoundingClientRect().height;
        const rootTop = element.getBoundingClientRect().top;
        const top = grid.getBoundingClientRect().top - rootTop;
        const available = win.innerHeight - Math.max(0,rootTop) - top - 96;
        const rows = Math.max(1,Math.floor((available + gap) / (height + gap)));
        next = Math.max(LIST_PAGE_SIZE,Math.min(200,columns * rows));
      }
      if (next !== pageSize) {
        const first = (state.page - 1) * pageSize;
        pageSize = next; state.page = Math.floor(first / pageSize) + 1;
        render();
      }
    });
  }
  function render() {
    if(uploadInput)uploadInput.disabled=busy||loading;
    if (!current()) return;
    const paint = () => {
      previewHandle?.destroy?.(); previewHandle = null;
      const all = visibleItems(), count = Math.max(1,Math.ceil(all.length/pageSize)); if (!loading) state.page = Math.min(count,state.page);
      const title = state.folder ? folders.find(f=>f.id===state.folder)?.name || '文件夹' : '全部文件';
      const content=doc.createElement('template');
      content.innerHTML = `<section class="resource-library-ui${supplied.personalSpace?' personal-space-workspace':''}" data-density="${esc(state.density)}"><div class="viewbar"><label class="muted density-control">密度 <select data-density aria-label="显示密度"><option value="comfortable" ${state.density==='comfortable'?'selected':''}>舒展（推荐）</option><option value="compact" ${state.density==='compact'?'selected':''}>紧凑</option></select></label></div><main class="body">${[...(editor&&editor.mode!=='menu'&&editor.mode!=='recommend'?[]:[error]),...errors].filter(Boolean).map(e=>`<div class="error" role="alert">${esc(e)}</div>`).join('')}${notice?`<p class="notice" role="status">${esc(notice)}</p>`:''}${administrative ? adminHtml() : selected ? detailHtml() : `<div class="manager" style="grid-template-columns:${state.width}px minmax(0,1fr)">${button(icon('folder')+'目录与空间',`data-action="toggle-folders" aria-expanded="${!!state.treeOpen}"`,'mobile-folders')}<aside class="folders ${state.treeOpen?'tree-open':''}" aria-label="资料目录"><header class="space-nav-heading"><strong>个人空间</strong><span>文件、数据与文档</span></header>${button(icon('folder')+'全部文件','data-folder="" data-drop-folder=""',state.folder===null&&state.tab==='all'?'active':'')}${[['recent','最近使用'],['favorites','收藏']].map(([id,text])=>button(icon(id==='recent'?'clock':'star')+text,`data-tab="${id}"`,state.tab===id?'active':'')).join('')}<div class="folder-label">文件夹</div>${tree()}<div class="folder-label">管理</div>${button(icon('plus')+'新建文件夹','data-action="new-folder"')}${catalogOnly?'':capacityHtml()}</aside><button type="button" class="resize" style="left:${state.width}px" role="separator" tabindex="0" aria-label="调整文件夹栏宽度" aria-orientation="vertical" aria-valuemin="220" aria-valuemax="420" aria-valuenow="${state.width}"></button><section class="files"><div class="pagehead"><div><h2>${esc(state.tab==='recent'?'最近使用':state.tab==='favorites'?'收藏':title)}</h2><p>${catalogOnly?'在本人空间上传、归档和下载文件，也可向指定开发者分享。':'整理个人材料，在对话中引用文件。'}</p></div>${catalogOnly?`<label class="fde-upload primary" for="${uploadId}">${icon('upload')}上传文件</label>`:`${button(icon('upload')+'上传文件','data-action="upload"','primary')}<input type="file" data-upload hidden>`}</div><nav class="breadcrumb" aria-label="当前文件夹路径" ${state.folder?'':'hidden'}>${button('全部文件','data-folder="" data-drop-folder=""')}${path(state.folder).map(f=>'<span>/</span>'+button(esc(f.name),`data-folder="${esc(f.id)}" data-drop-folder="${esc(f.id)}"`)).join('')}</nav><div class="toolbar file-title"><h3>${esc(title)}</h3><span class="muted">${all.length} 个资料</span>${button(state.folder?'新建子文件夹':'新建文件夹',`data-action="new-child" ${folders.find(f=>f.id===state.folder)?.can_write===false?'disabled':''}`)}${button('推荐整理','data-action="recommend"')}</div><div class="toolbar"><input data-search aria-label="搜索资料" placeholder="搜索文件…" value="${esc(state.q)}"><label class="muted density-control">密度 <select data-density aria-label="显示密度"><option value="comfortable" ${state.density==='comfortable'?'selected':''}>舒展</option><option value="compact" ${state.density==='compact'?'selected':''}>紧凑</option></select></label><div class="seg-icons">${[['grid','layout-grid','图标'],['list','list','列表']].map(([id,name,text])=>button(icon(name)+text,`data-layout="${id}" aria-pressed="${state.layout===id}"`)).join('')}</div></div><div class="categories" aria-label="资料分类"><span class="muted">分类</span>${[['all','全部'],['file','文件'],['dataset','数据集'],['template','套表模板']].map(([id,text])=>button(text,`data-kind="${id}" aria-pressed="${state.kind===id}"`)).join('')}${supplied.personalSpace?'<div data-personal-documents></div>':''}</div>${state.tab!=='all'?'<p class="muted">数据集和套表模板的最近使用、收藏尚未接通。</p>':''}${selectionHtml(all)}${rows(all.slice((state.page-1)*pageSize,state.page*pageSize))}${all.length>pageSize?'<div data-pagination="bottom"></div>':''}<div class="foot">默认只有你能查看；分享后，指定用户才可使用。</div></section></div>`}${editorHtml()}</main></section>`;
      const previous=element.querySelector(':scope > .resource-library-ui');
      if(previous)previous.replaceWith(content.content);else element.append(content.content);
      if(selection){
        const bar=doc.createElement('div');bar.className='toolbar';bar.setAttribute('aria-label','个人空间资源选择');
        bar.innerHTML=`<strong>${selection.mode==='folder'?'选择保存目录':'选择文件'}</strong><span class="muted">${selection.mode==='folder'?'进入目标文件夹后确认':'点击文件名称选择'}</span>${selection.mode==='folder'?`<button data-action="select-current-folder" ${loading||selectionSettled?'disabled':''}>使用此文件夹</button>`:''}<button data-action="cancel-resource-selection" ${selectionSettled?'disabled':''}>取消选择</button>`;
        element.querySelector('.resource-library-ui')?.prepend(bar);
        element.querySelectorAll('[data-action="upload"],[data-action="new-folder"],[data-action="new-child"],[data-action="recommend"],[data-action="space"],[data-process],[data-fav],[data-file-menu],[data-folder-menu],[data-move],[data-delete],[data-download],[data-pick],[data-pick-all],[data-upload]').forEach(control=>{control.disabled=true;});
        element.querySelectorAll('[data-drag-file]').forEach(control=>{control.draggable=false;});
      }
      const place=q('[data-personal-documents]');
      if(place && supplied.documentsElement?.ownerDocument===doc)place.append(supplied.documentsElement);
      hydrate(all.length);
      fitIconPage();
    };
    return context.preserveView ? context.preserveView(selected?selected.key:'resource-library-list',paint) : paint();
  }
  function hydrate(total) {
    for(const badge of element.querySelectorAll('.source-lock')){const position=()=>{const rect=badge.getBoundingClientRect(),tip=badge.querySelector('.source-tooltip');tip.style.left=Math.max(8,Math.min(rect.left,win.innerWidth-248))+'px';tip.style.top=Math.max(8,Math.min(rect.bottom+8,win.innerHeight-90))+'px';};badge.onmouseenter=position;badge.onfocus=position;}
    const input=q('[data-import-rows]');
    if(input)input.oninput=()=>{importRows=input.value;context.onDirtyChange?.(true);};
    for (const place of element.querySelectorAll('[data-icon]')) {
      if (typeof context.ui?.icon === 'function') place.append(context.ui.icon(place.dataset.icon,{size:14}));
    }
    for (const place of element.querySelectorAll('[data-pagination]')) {
      if (typeof context.ui?.createPagination === 'function') place.append(context.ui.createPagination({total,page:state.page,pageSize:pageSize,position:place.dataset.pagination,onPage:next=>{state.page=next;render();},onError:report}));
      else {place.textContent=`第 ${state.page} / ${Math.max(1,Math.ceil(total/pageSize))} 页 · 共 ${total} 条`; if(total>pageSize) place.append(doc.createTextNode(' · 公共分页控件尚未接通'));}
    }
    if(catalogOnly && typeof context.ui?.manageFileShares==='function'){
      const head=q('.files .pagehead');
      if(head){const control=doc.createElement('button');control.type='button';control.dataset.action='file-shares';
        control.textContent='文件分享';head.append(control);}
    }
    if (selected?.kind === 'file' && preview !== null && !previewError) {
      try {
        if (typeof context.ui?.mountFilePreview !== 'function') throw unavailable('文件预览');
        previewHandle = context.ui.mountFilePreview(q('[data-preview]'),{fileId:selected.id,fileName:selected.name,client:api,signal:controller.signal,embedded:true});
      } catch (e) {q('[data-preview]').textContent=e.message;}
    }
  }
  async function open(f) {
    if (!f) return;
    if(selection){if(selection.mode==='file'&&f.kind==='file')await act(()=>selectResource(f));return;}
    selected = f; preview = null; previewError = ''; copyFailed = false; editor = null;
    const stamp = ++detailSequence; render();
    try {
      let value;
      if (f.kind === 'file') {value = await request({action:'get_file',file_id:f.id}); await request({action:'touch_file',file_id:f.id},true);}
      else value = await datasetRequest(f.kind === 'dataset' ? {action:'read',dataset_ref:f.id,offset:0,limit:20,max_bytes:1048576} : {action:'template_get',template_ref:f.id});
      if (!current() || stamp!==detailSequence || selected?.key!==f.key) return;
      preview = value; if (f.kind==='file') selected = item('file',value); render();
    } catch (e) {if(current()&&stamp===detailSequence&&selected?.key===f.key){previewError=e.message;render();}}
  }
  const find = key => [...files,...datasets,...templates,...folders.map(f=>({...f,kind:'folder',key:'folder:'+f.id,raw:f,folder:f.parent_id||null,size:'文件夹',created:date(f.created_at)}))].find(f=>f.key===key) || (selected?.key===key ? selected : null);
  function settleSelection(status,resource){
    if(!selection||selectionSettled||!current())return;
    selectionSettled=true;
    context.onContextChange({selection:{v:1,request_id:selection.request_id,status,...(resource?{resource}:{})}});
    render();
  }
  async function selectResource(f){
    if(!selection||selectionSettled||!current())return;
    if(selection.mode==='folder'){
      const folderId=state.folder;
      const fresh=await request({action:'list_folders'});
      if(!current()||selectionSettled)return;
      if(!Array.isArray(fresh))throw Error('目录返回无效');
      const folder=folderId?fresh.find(x=>x.id===folderId):null;
      if(folderId&&(!folder||typeof folder.name!=='string'||!folder.name))throw Error('文件夹已不可用，请重新选择');
      settleSelection('selected',{kind:'folder',id:folder?.id||null,name:folder?.name||'个人空间'});
    }else{
      const raw=await request({action:'get_file',file_id:f.id});
      if(!current()||selectionSettled)return;
      if(!raw||raw.id!==f.id||typeof raw.name!=='string'||!raw.name)throw Error('文件已不可用，请重新选择');
      const extensions=Array.isArray(selection.extensions)?selection.extensions.map(x=>String(x).toLowerCase().replace(/^\./,'')):[];
      if(extensions.length&&!extensions.includes(raw.name.split('.').at(-1).toLowerCase()))throw Error('请选择支持的文件类型');
      const version=raw.version||raw.digest||raw.content_hash;
      settleSelection('selected',{kind:'file',id:raw.id,name:raw.name,folder_id:raw.folder_id||null,...(version?{version}:{})});
    }
  }
  async function download(f) {
    if (!f||selection) return;
    if (typeof api.downloadFile!=='function') throw unavailable('下载');
    if (f.kind==='template') throw unavailable('模板下载');
    let id=f.id,name=f.name;
    if (f.kind==='dataset') {
      if(!api.datasets?.export)throw unavailable('数据集导出');
      const exported = unwrap(await api.datasets.export(f.id,{signal:controller.signal}));
      if(!exported?.file_id)throw Error('导出未返回文件引用');
      id=exported.file_id;name=exported.name||name;
    }
    const blob=await api.downloadFile(id);
    if(!current())return;
    if(!(blob instanceof win.Blob))throw Error('下载未返回文件字节');
    const url=win.URL.createObjectURL(blob);urls.push(url);const a=doc.createElement('a');a.href=url;a.download=name;doc.body.append(a);a.click();a.remove();
  }
  function selectionHtml(all) {
    const selectable=all.slice((state.page-1)*pageSize,state.page*pageSize).filter(f=>['file','folder'].includes(f.kind)&&f.raw.can_write!==false);
    const protectedCount=[...checked].map(find).filter(deletionBlocked).length;
    return `<div class="selection-toolbar"><label><input type="checkbox" data-pick-all aria-label="全选当前页" ${selectable.length&&selectable.every(f=>checked.has(f.key))?'checked':''} ${!selectable.length?'disabled':''}>全选当前页</label><span>已选 ${checked.size} 项${checked.size?` · 普通 ${checked.size-protectedCount} · 受保护 ${protectedCount}`:''}</span>${checked.size?button('批量移动','data-action="bulk-move"')+button('批量删除','data-action="bulk-delete"','danger')+button('取消选择','data-action="clear-selection"'):''}</div>`;
  }
  async function batch(action,keys,destination=null) {
    const items=keys.map(find).filter(Boolean),chosenFolders=new Set(items.filter(f=>f.kind==='folder').map(f=>f.id));
    const protectedItems=action==='delete'?items.filter(deletionBlocked):[];
    const targets=action==='move'?items.filter(f=>!path(f.folder).some(p=>chosenFolders.has(p.id))):items.filter(f=>!deletionBlocked(f));
    if(action==='move'){
      const folder=destination&&folders.find(f=>f.id===destination);
      if(destination&&(!folder||folder.can_write===false))throw Error('目标文件夹不可写，未执行移动。');
      if(targets.some(f=>f.kind==='folder'&&(f.id===destination||path(destination).some(p=>p.id===f.id))))throw Error('不能将文件夹移入自身或子文件夹。');
    }else{
      if(!targets.length){notice=`所选 ${protectedItems.length} 项均受保护，删除由来源业务管理；保留选中。`;return;}
      if(typeof context.confirm!=='function')throw unavailable('删除确认');
      if(!await context.confirm({title:'批量删除',message:`确认删除 ${targets.length} 项普通内容？${protectedItems.length?`另有 ${protectedItems.length} 项受保护内容将保留，不提交删除。`:''}文件将从磁盘删除；非空文件夹按原保护规则处理，不递归删除。`,danger:true,okText:'删除选中项'}))return;
    }
    let succeeded=0;const failures=[];
    for(const f of [...targets].sort((a,b)=>path(b.folder).length-path(a.folder).length)){
      try{
        if(f.raw.can_write===false)throw Error('没有写入权限');
        if(action==='move'){
          if(f.folder!==destination)await request(f.kind==='folder'?{action:'move_folder',folder_id:f.id,parent_id:destination}:{action:'move_file',file_id:f.id,folder_id:destination},true);
        }else if(f.kind==='folder'){
          if(folders.some(x=>x.parent_id===f.id&&!items.some(i=>i.kind==='folder'&&i.id===x.id)))throw Error('还有子文件夹，请先处理');
          await request({action:'delete_folder',folder_id:f.id},true);
        }else {if(typeof context.ui?.deleteFile!=='function')throw unavailable('文件删除');await context.ui.deleteFile(f.id);}
        succeeded++;checked.delete(f.key);
      }catch(e){failures.push(f.name+'：'+userError(e.message||String(e)));checked.add(f.key);}
    }
    if(action==='move')for(const f of items)if(!targets.includes(f)&&!failures.length)checked.delete(f.key);
    if(action==='delete'&&targets.some(f=>f.kind==='folder'&&f.id===state.folder&&!checked.has(f.key)))state.folder=null;
    await load({keepItems:true});notice=`${action==='move'?'移动':'删除'}：成功 ${succeeded} 项，失败 ${failures.length} 项。${protectedItems.length?`受保护 ${protectedItems.length} 项保留选中。`:''}`;error=failures.join('；');
  }
  async function saveEditor() {
    const e=editor;if(!e)return;
    if(e.mode==='move'){
      const destination=e.value||null;
      if(e.object==='batch'){editor=null;await batch('move',e.keys,destination);return;}
      await request(e.object==='folder'?{action:'move_folder',folder_id:e.id,parent_id:destination}:{action:'move_file',file_id:e.id,folder_id:destination},true);
    }else{
      const name=e.value.trim();if(!name)throw Error('请输入名称');
      if(e.object==='file'){
        if(typeof context.ui?.renameFile!=='function')throw unavailable('文件改名');
        await context.ui.renameFile(e.id,name);
      }else await request(e.object==='new'?{action:'create_folder',name,parent_id:e.parent}:{action:'rename_folder',folder_id:e.id,name},true);
    }
    if(e.object==='new'&&e.parent)expanded.add(e.parent);
    editor=null;selected=null;detailSequence++;await load();
  }
  async function remove(f) {
    if(deletionBlocked(f))throw Error(deletionReason(f));
    if(catalogOnly&&f.kind==='dataset'){
      if(typeof context.confirm!=='function'||typeof api.datasets?.remove!=='function'||!f.version)throw unavailable('数据集删除');
      if(!await context.confirm({title:'删除数据集',message:`删除「${f.name}」？已经导出的文件仍会保留。`,danger:true,okText:'删除数据集'}))return;
      await api.datasets.remove(f.id,f.version,{signal:controller.signal});
      if(current()){selected=null;detailSequence++;await load();}
      return;
    }
    if(f.kind!=='file')throw unavailable('资料删除');
    if(typeof context.confirm!=='function')throw unavailable('删除确认');
    if(!await context.confirm({title:'删除文件',message:`从个人空间和磁盘删除「${f.name}」？`,danger:true,okText:'删除文件'}))return;
    if(typeof context.ui?.deleteFile!=='function')throw unavailable('文件删除');
    await context.ui.deleteFile(f.id);selected=null;detailSequence++;await load();
  }
  function showItemMenu(f,left,top,trigger=null) {
    if(!f)return;
    menuTrigger=trigger;menuPosition={left:Math.max(8,Math.min(left,win.innerWidth-232)),top:Math.max(8,Math.min(top,win.innerHeight-360))};
    editor={mode:'menu',object:f.kind,key:f.key,id:f.id,value:f.name,title:f.name};error='';render();q('[role=menuitem]')?.focus();
  }
  const contextMenu = event => {
    if(selection)return;
    if(busy||selected||administrative||event.target.closest('input,textarea,select,[contenteditable=true],[role=menu]'))return;
    const row=event.target.closest('.doc-card,.table-scroll tbody tr,.folder-row');
    const key=row?.dataset.dragFile||row?.querySelector('[data-open]')?.dataset.open;
    const folder=row?.dataset.dropFolder||row?.querySelector('[data-folder]')?.dataset.folder;
    const f=key?find(key):folder?visibleFolder(folder):null;
    if(f){event.preventDefault();event.stopPropagation();showItemMenu(f,event.clientX,event.clientY);}
    else if(event.target.closest('.files')){event.preventDefault();event.stopPropagation();menuTrigger=null;menuPosition={left:Math.max(8,Math.min(event.clientX,win.innerWidth-232)),top:Math.max(8,Math.min(event.clientY,win.innerHeight-120))};editor={mode:'menu',object:'background'};render();q('[role=menuitem]')?.focus();}
  };
  function onClick(event) {
    const b=event.target.closest('button');if(!b||!element.contains(b)||b.disabled)return;
    if(b.dataset.action==='select-current-folder'){void act(()=>selectResource());return;}
    if(b.dataset.action==='cancel-resource-selection'){settleSelection('cancelled');return;}
    if(b.dataset.action==='save-import-settings'){void act(saveImportSettings);return;}
    if(b.dataset.action==='reload-import-settings'){void act(loadImportSettings);return;}
    if(b.hasAttribute('data-folder')){checked.clear();state.tab='all';state.folder=b.dataset.folder||null;state.treeOpen=false;state.page=1;selected=null;detailSequence++;editor=null;load();return;}
    if(b.dataset.expand){expanded.has(b.dataset.expand)?expanded.delete(b.dataset.expand):expanded.add(b.dataset.expand);render();return;}
    if(b.dataset.fileMenu){const f=find(b.dataset.fileMenu),rect=b.getBoundingClientRect();showItemMenu(f,rect.right-224,rect.bottom+4,{attr:'data-file-menu',value:f.key});return;}
    if(b.dataset.action==='rename-menu-file'){const f=find(editor.key);if(f.kind!=='file'){report(unavailable('资料改名'));return;}editor={mode:'name',object:'file',id:f.id,value:f.name,title:'文件改名'};render();return;}
    if(b.dataset.folderMenu){const f=visibleFolder(b.dataset.folderMenu),rect=b.getBoundingClientRect();showItemMenu(f,rect.right,rect.top,{attr:'data-folder-menu',value:f.id});return;}
    if(b.dataset.tab){checked.clear();state.tab=b.dataset.tab;if(!showCollections()&&['dataset','template'].includes(state.kind))state.kind='all';state.page=1;load();return;}
    if(b.dataset.kind){checked.clear();state.kind=b.dataset.kind;state.page=1;render();return;}
    if(b.dataset.layout){state.layout=b.dataset.layout;render();return;}
    if(b.dataset.open){open(find(b.dataset.open));return;}
    if(b.dataset.fav){const f=find(b.dataset.fav);editor=null;act(async()=>{if(f.kind!=='file')throw unavailable('收藏');const raw=await request({action:'set_favorite',file_id:f.id,on:!f.favorite},true);if(selected?.key===f.key)selected=item('file',raw);await load();});return;}
    if(b.dataset.process){const f=find(b.dataset.process);editor=null;act(async()=>{if(!canProcess(f))throw unavailable('隔离处理');await context.onProcessFile(f.id);if(current())await load();});return;}
    if(b.dataset.download){editor=null;act(()=>download(find(b.dataset.download)));return;}
    if(b.dataset.delete){editor=null;act(()=>remove(find(b.dataset.delete)));return;}
    if(b.dataset.move){const f=find(b.dataset.move);if(f.kind!=='file'){report(unavailable('资料移动'));return;}editor={mode:'move',object:'file',id:f.id,value:f.folder,title:'移入目录'};render();return;}
    const action=b.dataset.action;
    if(action==='toggle-folders'){state.treeOpen=!state.treeOpen;render();return;}
    if(action==='file-shares'){
      void context.ui.manageFileShares({folders:folders.filter(f=>f.can_write!==false),
        onSaved:()=>load({keepItems:true}),onClose:()=>q('[data-action="file-shares"]')?.focus({preventScroll:true})});return;
    }
    if(action==='clear-selection'){checked.clear();render();return;}
    if(action==='bulk-delete'){act(()=>batch('delete',[...checked]));return;}
    if(action==='bulk-move'){editor={mode:'move',object:'batch',keys:[...checked],value:state.folder,title:'批量移动'};render();return;}
    if(action==='upload'){q('[data-upload]').click();return;}
    if(action==='reload'){load();return;}
    if(action==='reload-capacity'){void loadCapacity();return;}
    if(action==='back'){selected=null;detailSequence++;preview=null;editor=null;error='';render();return;}
    if(action==='intake-open'){void act(()=>startImport(selected));return;}
    if(action==='intake-preview'&&editor?.mode==='dataset-import'){void act(async()=>{if(editor.prepared)await datasetRequest({action:'cancel',transaction_ref:editor.prepared.transaction_ref},true);editor.prepared=null;await prepareImport(editor);});return;}
    if(action==='intake-save'&&editor?.mode==='dataset-import'){void act(()=>saveImport(editor));return;}
    if(action==='close-editor'){if(editor?.mode==='dataset-import'){void act(()=>cancelImport(editor));return;}editor=null;error='';render();return;}
    if(action==='new-folder'||action==='new-child'||action==='child'){error='';editor={mode:'name',object:'new',parent:action==='child'?editor.id:action==='new-child'?state.folder:null,value:'',title:action==='child'||action==='new-child'&&state.folder?'新建子文件夹':'新建文件夹'};render();q('[data-editor-name]')?.focus();return;}
    if(action==='rename-folder'){editor={...editor,mode:'name',title:'文件夹改名'};render();return;}
    if(action==='move-folder'){editor={...editor,mode:'move',title:'移动文件夹'};render();return;}
    if(action==='rename-file'){if(selected.kind!=='file'){report(unavailable('资料改名'));return;}editor={mode:'name',object:'file',id:selected.id,value:selected.name,title:'文件改名'};render();return;}
    if(action==='save-editor'){act(saveEditor);return;}
    if(action==='delete-folder'){const e=editor;act(async()=>{const f=visibleFolder(e.id);if(deletionBlocked(f))throw Error(deletionReason(f));if(folders.some(f=>f.parent_id===e.id))throw Error('此文件夹中还有子文件夹，请先移动或删除子文件夹。');if(typeof context.confirm!=='function')throw unavailable('删除确认');if(!await context.confirm({title:'删除文件夹',message:'本层文件会回到根目录；有子文件夹时需先处理子文件夹。',danger:true,okText:'删除文件夹'}))return;await request({action:'delete_folder',folder_id:e.id},true);if(state.folder===e.id)state.folder=null;editor=null;await load();});return;}
    if(action==='clear-search'){state.q='';state.page=1;load();return;}
    if(action==='reference'){act(async()=>{try{await win.navigator.clipboard.writeText('@'+selected.name);notice='引用已复制，可以粘贴到对话。';copyFailed=false;}catch{copyFailed=true;throw Error('浏览器未允许复制，请手动复制下方引用。');}});return;}
    if(action==='share'){const shareKey=selected?.key;act(async()=>{if(typeof context.ui?.share!=='function')throw unavailable('分享');let resource={kind:selected.kind,provider:'resource-library',id:selected.id,...(selected.version?{version:selected.version}:{})};if(selected.kind==='file'){const info=await request({action:'file',request:{action:'describe',file_ref:selected.id}});if(info?.resource?.kind!=='library_file'||info.resource.id!==selected.id||typeof info.resource.version!=='string')throw Error('文件分享引用无效');resource=info.resource;}await context.ui.share({title:selected.name,resource,onClose:()=>{if(current()&&selected?.key===shareKey&&element.isConnected)q('[data-action="share"]')?.focus({preventScroll:true});}});});return;}
    if(action==='space'){act(async()=>{if(typeof context.openStorageManagement!=='function')throw unavailable('空间管理');await context.openStorageManagement();});return;}
    if(action==='open-preview'){q('[data-preview]').scrollIntoView({behavior:'smooth'});return;}
    if(action==='recommend'){act(async()=>{const folder=state.folder;const value=await request({action:'recommend',folder_id:folder});if(folder!==state.folder)return;if(!Array.isArray(value?.recommendations))throw Error('整理建议返回无效');editor={mode:'recommend',items:value.recommendations,message:value.message||''};});return;}
    if(action==='share-folder'){const folder=folders.find(f=>f.id===editor?.id);act(async()=>{if(!folder||folder.can_write===false)throw Error('此目录只可查看');if(typeof context.confirm!=='function'||typeof context.request!=='function')throw unavailable('文件夹分享');const shared=!folder.shared;if(!await context.confirm({title:shared?'分享目录':'取消目录分享',message:'仅让本租户成员看见此目录，内部文件仍分别授权；不复制整个目录。',okText:shared?'分享目录':'取消分享'}))return;await context.request(`/folders/${encodeURIComponent(folder.id)}/share`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({shared})});editor=null;await load();});return;}
    if(action==='save-long')report(unavailable('长期另存'));
  }
  function onInput(event) {
    const field=event.target;
    if(field.hasAttribute('data-search')){checked.clear();state.q=field.value;state.page=1;load();}
    if(field.hasAttribute('data-intake-field')&&editor?.mode==='dataset-import'&&['sheet','range','name'].includes(field.dataset.intakeField)){editor[field.dataset.intakeField]=field.value;}
    if(field.hasAttribute('data-editor-name')){editor.value=field.value;}
  }
  function onChange(event) {
    const field=event.target;
    if(selection&&field.hasAttribute('data-upload'))return;
    if(field.hasAttribute('data-pick')){field.checked?checked.add(field.dataset.pick):checked.delete(field.dataset.pick);render();return;}
    if(field.hasAttribute('data-pick-all')){for(const f of visibleItems().slice((state.page-1)*pageSize,state.page*pageSize).filter(f=>['file','folder'].includes(f.kind)&&f.raw.can_write!==false)){field.checked?checked.add(f.key):checked.delete(f.key);}render();return;}
    if(field.hasAttribute('data-editor-target')){editor.value=field.value;}
    if(field.hasAttribute('data-density')){state.density=field.value;render();}
    if(field.hasAttribute('data-upload')){const file=field.files?.[0];if(!file)return;field.value='';act(async()=>{if(!api.files?.upload)throw unavailable('上传');const value=await api.files.upload(file,{signal:controller.signal});if(value?.ok===false)throw Error(value.error||'上传失败');state.folder=null;state.tab='all';state.q='';state.page=1;await load();});}
  }
  const resize = width => {state.width=Math.max(220,Math.min(420,width));const manager=q('.manager'),separator=q('.resize');if(manager)manager.style.gridTemplateColumns=`${state.width}px minmax(0,1fr)`;if(separator){separator.style.left=`${state.width}px`;separator.setAttribute('aria-valuenow',String(state.width));}fitIconPage();};
  const pointerDown = event => {if(event.target.closest('.resize')){event.preventDefault();drag={x:event.clientX,width:state.width};}};
  const pointerMove = event => {if(drag&&current())resize(drag.width+event.clientX-drag.x);};
  const pointerUp = () => {drag=null;};
  const keyDown = event => {if(editor?.mode==='menu'&&['ArrowDown','ArrowUp','Home','End'].includes(event.key)){event.preventDefault();const items=[...element.querySelectorAll('[role=menuitem]:not(:disabled)')],index=items.indexOf(doc.activeElement);const next=event.key==='Home'?0:event.key==='End'?items.length-1:(index+(event.key==='ArrowDown'?1:-1)+items.length)%items.length;items[next]?.focus();return;}if(event.key==='Escape'&&editor){event.preventDefault();editor=null;error='';render();if(menuTrigger)element.querySelectorAll(`[${menuTrigger.attr}]`).forEach(el=>{if(el.getAttribute(menuTrigger.attr)===menuTrigger.value)el.focus();});return;}if(event.target.closest('.resize')&&['ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();resize(state.width+(event.key==='ArrowRight'?20:-20));}};
  const abortIntakeOnEscape = event => {
    if(event.key!=='Escape'||editor?.mode!=='dataset-import')return;
    event.preventDefault();event.stopImmediatePropagation();
    if(!busy)void act(()=>cancelImport(editor));
  };
  const submit = event => {if(event.target.matches('[data-editor]')){event.preventDefault();act(saveEditor);}};
  const dragStart = event => {
    const source=event.target.closest('[data-drag-file]'),f=find(source?.dataset.dragFile);
    if(selection||!f||f.raw.can_write===false||busy){event.preventDefault();return;}
    draggedFile=checked.has(f.key)?[...checked]:[f.key];event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('application/x-dsh-library-file',f.key);
  };
  const dropTarget = event => event.target.closest('[data-drop-folder]');
  const clearDrop = () => element.querySelectorAll('.drop-target').forEach(n=>n.classList.remove('drop-target'));
  const dragLeave = event => {const target=dropTarget(event);if(target&&!target.contains(event.relatedTarget))target.classList.remove('drop-target');};
  const dragOver = event => {const target=dropTarget(event);if(!draggedFile||!target)return;const id=target.dataset.dropFolder;if(id&&folders.find(f=>f.id===id)?.can_write===false)return;if(draggedFile.map(find).some(f=>f?.kind==='folder'&&(f.id===id||path(id).some(p=>p.id===f.id))))return;clearDrop();target.classList.add('drop-target');event.preventDefault();event.stopPropagation();event.dataTransfer.dropEffect='move';};
  const drop = event => {
    const target=dropTarget(event),keys=draggedFile;draggedFile=null;clearDrop();
    if(!keys||!target||!element.contains(target))return;event.preventDefault();event.stopPropagation();
    act(()=>batch('move',keys,target.dataset.dropFolder||null));
  };
  const dragEnd = () => {draggedFile=null;clearDrop();};
  const closeMenu = event => {if(editor?.mode==='menu'&&!event.target.closest('[role=menu]')&&!event.target.closest('[data-folder-menu]')&&!event.target.closest('[data-file-menu]')){editor=null;render();}};
  doc.addEventListener('click',closeMenu,true);
  element.addEventListener('contextmenu',contextMenu);
  for(const [name,handler] of [['dragstart',dragStart],['dragover',dragOver],['dragleave',dragLeave],['drop',drop],['dragend',dragEnd]])element.addEventListener(name,handler);
  const onCapacityRefresh = event => {
    if (catalogOnly || !current() || event.type === 'storage' && event.key !== 'dsh:storage-policy-changed' || event.type === 'visibilitychange' && doc.visibilityState !== 'visible') return;
    void loadCapacity();
  };
  win.addEventListener('dsh:storage-policy-changed',onCapacityRefresh);
  win.addEventListener('storage',onCapacityRefresh);
  win.addEventListener('focus',onCapacityRefresh);
  doc.addEventListener('visibilitychange',onCapacityRefresh);
  const onCapacityToggle = event => {if(event.target.matches?.('.storage-details')) state.capacityExpanded = event.target.open;};
  element.addEventListener('toggle',onCapacityToggle,true);
  element.addEventListener('click',onClick);element.addEventListener('input',onInput);element.addEventListener('change',onChange);element.addEventListener('submit',submit);element.addEventListener('pointerdown',pointerDown);element.addEventListener('keydown',abortIntakeOnEscape,true);element.addEventListener('keydown',keyDown);
  win.addEventListener('pointermove',pointerMove);win.addEventListener('pointerup',pointerUp);
  const layoutObserver = typeof win.ResizeObserver === 'function' ? new win.ResizeObserver(fitIconPage) : null;
  layoutObserver?.observe(element);
  win.addEventListener('resize',fitIconPage);
  stylesheet.addEventListener('load',fitIconPage);
  remember();load();
  return {getDraft:()=>({...state,owner,expanded:[...expanded]}),destroy(){element.removeEventListener('contextmenu',contextMenu);layoutObserver?.disconnect();win.cancelAnimationFrame(layoutFrame);win.removeEventListener('resize',fitIconPage);stylesheet.removeEventListener('load',fitIconPage);doc.removeEventListener('click',closeMenu,true);for(const [name,handler] of [['dragstart',dragStart],['dragover',dragOver],['dragleave',dragLeave],['drop',drop],['dragend',dragEnd]])element.removeEventListener(name,handler);win.removeEventListener('dsh:storage-policy-changed',onCapacityRefresh);win.removeEventListener('storage',onCapacityRefresh);win.removeEventListener('focus',onCapacityRefresh);doc.removeEventListener('visibilitychange',onCapacityRefresh);alive=false;sequence++;detailSequence++;controller.abort();previewHandle?.destroy?.();urls.forEach(url=>win.URL.revokeObjectURL(url));element.removeEventListener('toggle',onCapacityToggle,true);element.removeEventListener('click',onClick);element.removeEventListener('input',onInput);element.removeEventListener('change',onChange);element.removeEventListener('submit',submit);element.removeEventListener('pointerdown',pointerDown);element.removeEventListener('keydown',abortIntakeOnEscape,true);element.removeEventListener('keydown',keyDown);win.removeEventListener('pointermove',pointerMove);win.removeEventListener('pointerup',pointerUp);element.replaceChildren();}};
}
