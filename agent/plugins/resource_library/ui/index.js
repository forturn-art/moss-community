/** maintenance approved UI. Public client only; no private HTTP or identity payloads. */
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
/** Full-page Space copy. Other library mounts retain their legacy defaults. */
const messages = {
  file: ["文件", "File"],
  files: ["文件", "Files"],
  folder: ["文件夹", "Folder"],
  dataset: ["数据集", "Dataset"],
  datasets: ["数据集", "Datasets"],
  template: ["套表模板", "Template"],
  templates: ["套表模板", "Templates"],
  folderSource: ["目录", "Folders"],
  uploadSource: ["上传文件", "Uploaded file"],
  savedSource: ["已保存资料", "Saved item"],
  loadingSpace: ["正在打开个人空间…", "Opening Space…"],
  styleError: ["空间样式未能加载，请刷新后重试。", "Space could not load its styles. Refresh the page to try again."],
  loading: ["正在读取资料…", "Loading items…"],
  partial: ["部分资料未能读取", "Some items could not be loaded"],
  noSearch: ["没有找到匹配资料", "No matching items"],
  noFavorites: ["还没有收藏资料", "No favorites yet"],
  empty: ["这里还没有资料", "This folder is empty"],
  retryError: ["请查看错误并重试。", "Review the error and try again."],
  searchHint: ["试试其他名称，或清空搜索。", "Try another name or clear the search."],
  emptyHint: ["可以上传文件，或返回全部文件。", "Upload a file or return to All files."],
  searchClear: ["清空搜索", "Clear search"],
  searchLabel: ["搜索资料", "Search items"],
  searchPlaceholder: ["搜索文件…", "Search files…"],
  fileName: ["名称", "Name"],
  size: ["大小", "Size"],
  type: ["类型", "Type"],
  added: ["加入时间", "Date added"],
  favorites: ["收藏", "Favorites"],
  favorite: ["收藏", "Add to favorites"],
  unfavorite: ["取消收藏", "Remove from favorites"],
  favorited: ["已收藏", "In favorites"],
  actions: ["操作", "Actions"],
  sheet: ["表", "Sheet"],
  templateBadge: ["模", "T"],
  folderActions: ["文件夹操作", "Folder actions"],
  itemActions: ["资料操作", "Item actions"],
  currentFolderActions: ["当前目录操作", "Current folder actions"],
  open: ["打开", "Open"],
  move: ["移动", "Move"],
  download: ["下载", "Download"],
  delete: ["删除", "Delete"],
  cancel: ["取消", "Cancel"],
  close: ["关闭", "Close"],
  save: ["保存", "Save"],
  rename: ["改名", "Rename"],
  share: ["分享", "Share"],
  process: ["隔离处理", "Isolated processing"],
  newFolder: ["新建文件夹", "New folder"],
  newChild: ["新建子文件夹", "New subfolder"],
  upload: ["上传文件", "Upload files"],
  uploadAction: ["上传", "Upload"],
  foldersAndStorage: ["目录与空间", "Folders and storage"],
  folderTree: ["资料目录", "Folder tree"],
  allFiles: ["全部文件", "All files"],
  recent: ["最近使用", "Recent"],
  resize: ["调整文件夹栏宽度", "Resize the folders pane"],
  workspaceHint: ["整理个人材料，在对话中引用文件。", "Organize your files and reference them in conversations."],
  folderPath: ["当前文件夹路径", "Current folder path"],
  syncBound: ["已绑定电脑", "Linked to a computer"],
  syncBoundPaused: ["同步已暂停", "Sync paused"],
  syncTreeBound: ["同步", "Sync"],
  syncTreePaused: ["暂停", "Paused"],
  syncHint: ["已与 {{devices}} 绑定。本机删除已同步文件后，云端对应文件也会移入回收站。", "Linked to {{devices}}. Deleting synced files on the computer also moves the cloud copies to Trash."],
  syncPausedHint: ["已与 {{devices}} 绑定，文件同步已暂停。", "Linked to {{devices}}. File sync is paused."],
  syncDevice: ["本机", "this computer"],
  syncDeviceCount: ["{{count}} 台电脑", "{{count}} computers"],
  hiddenFiles: ["隐藏文件", "Hidden files"],
  hideHidden: ["收起隐藏文件", "Hide hidden files"],
  showHidden: ["显示当前目录的隐藏文件", "Show hidden files in this folder"],
  icons: ["图标", "Icons"],
  list: ["列表", "List"],
  categoriesLabel: ["资料分类", "Item categories"],
  categories: ["分类", "Categories"],
  all: ["全部", "All"],
  filterLimit: ["数据集和套表模板的最近使用、收藏尚未接通。", "Recent and Favorites are available for files only."],
  viewFile: ["查看文件", "View file"],
  privacy: ["默认只有你能查看；分享后，指定用户才可使用。", "Only you can see items by default. Sharing gives access to the people you select."],
  selectPage: ["全选当前页", "Select all on this page"],
  bulkMove: ["批量移动", "Move selected items"],
  bulkDelete: ["批量删除", "Delete selected items"],
  cancelSelection: ["取消选择", "Clear selection"],
  selectionHint: ["勾选或拖框多选 · 双击打开", "Select items or drag to select multiple · Double-click to open"],
  loadingPreview: ["正在读取预览…", "Loading preview…"],
  back: ["返回个人空间", "Back to Space"],
  root: ["根目录", "Root folder"],
  moveTo: ["移入目录", "Move to folder"],
  copyReference: ["复制 @引用", "Copy @reference"],
  copyManually: ["手动复制引用", "Copy reference manually"],
  saveLongTerm: ["长期另存", "Save a long-term copy"],
  saved: ["已保存", "Saved"],
  noRawValues: ["无原值套表方法", "Template with no source values"],
  unverified: ["未核实", "Unverified"],
  private: ["可见：仅自己", "Visibility: Only you"],
  readOnlyProtected: ["受保护", "Protected"],
  hiddenProtected: ["隐藏 · 受保护", "Hidden · Protected"],
  protectedDocument: ["此文档由来源管理，仅支持查看，请使用原编辑入口。", "This document is managed by its source and is read-only here. Open it in its original editor to make changes."],
  capacity: ["个人空间用量", "Personal storage usage"],
  capacityShort: ["空间用量", "Storage usage"],
  onlyMe: ["仅本人", "Your account"],
  loadingCapacity: ["正在读取空间用量…", "Loading storage usage…"],
  capacityError: ["容量读取失败", "Could not load storage usage"],
  capacityUnverified: ["用量暂未核实，请重试。", "Storage usage could not be verified. Please try again."],
  reloadCapacity: ["重新读取用量", "Reload usage"],
  capacityRatio: ["本人空间使用比例", "Storage used by your account"],
  capacityUnlimited: ["不限", "Unlimited"],
  noCapacityLimit: ["未设置个人额度限制", "No personal quota set"],
  capacityFull: ["空间已满，新上传可能受限；已有资料保留。", "Storage is full. New uploads may be restricted. Existing items are kept."],
  usageDetails: ["用量明细", "Usage details"],
  originalFiles: ["原文件", "Original files"],
  importedData: ["导入数据", "Imported data"],
  capacityOther: ["其他与历史", "Other and historical usage"],
  capacityScope: ["本人全部目录 · 共享引用不重复计量", "All your folders · Shared references are counted once"],
  manageCapacity: ["管理空间", "Manage storage"],
  recommendations: ["整理建议", "Organization suggestions"],
  recommendationsHint: ["仅供参考，不会自动移动或删除资料。", "Suggestions only. Items are never moved or deleted automatically."],
  reviewRecommendations: ["请核对以下建议，再通过文件操作自行整理。", "Review the suggestions below, then use the file controls to organize your items."],
  noRecommendations: ["当前目录没有需要调整的建议。", "There are no suggested changes for this folder."],
  keep: ["保持原位", "Keep in place"],
  suggestMove: ["建议移动", "Consider moving"],
  suggestFolder: ["建议新建目录", "Consider creating a folder"],
  suggestDuplicate: ["建议删除重复件", "Consider deleting the duplicate"],
  movePending: ["正在准备移动…", "Preparing to move items…"],
  deletePending: ["等待确认删除…", "Waiting for deletion confirmation…"],
  deleteSelected: ["删除选中项", "Delete selected items"],
  deleteCancelled: ["已取消删除，所选内容未改变。", "Deletion canceled. Your selection is unchanged."],
  renameFile: ["文件改名", "Rename file"],
  renameFolder: ["文件夹改名", "Rename folder"],
  moveFolder: ["移动文件夹", "Move folder"],
  deleteFolder: ["删除文件夹", "Delete folder"],
  deleteFile: ["删除文件", "Delete file"],
  deleteTemplate: ["删除套表模板", "Delete template"],
  confirmTemplate: ["删除模板", "Delete template"],
  deleteFolderHint: ["本层文件会回到根目录；有子文件夹时需先处理子文件夹。", "Files in this folder will return to the root folder. Move or delete any subfolders first."],
  referenceCopied: ["引用已复制，可以粘贴到对话。", "Reference copied. You can paste it into a conversation."],
  copyFailed: ["浏览器未允许复制，请手动复制下方引用。", "The browser blocked copying. Copy the reference below manually."],
  shareFolder: ["分享目录", "Share folder"],
  unshareFolder: ["取消目录分享", "Stop sharing folder"],
  unshare: ["取消分享", "Stop sharing"],
  shareFolderHint: ["仅让本租户成员看见此目录，内部文件仍分别授权；不复制整个目录。", "Only members of this tenant can see the shared folder. Files keep their individual permissions. No copy of the folder is made."],
  operationFailed: ["操作未完成：{{reason}}", "Action could not be completed: {{reason}}"],
  uploadFailed: ["上传未完成，请查看错误后重试。", "Upload failed. Review the error and try again."],
  invalidResult: ["公开服务返回无效", "The service returned an invalid response."],
  invalidItem: ["资料列表返回无效引用", "The item list returned an invalid reference."],
  invalidFolders: ["目录返回无效", "The folder list could not be read."],
  invalidFiles: ["文件返回无效", "The file list could not be read."],
  invalidDatasets: ["数据集返回无效", "The dataset list could not be read."],
  invalidTemplates: ["模板返回无效", "The template list could not be read."],
  iconsUnavailable: ["公共图标组件尚未接通。", "Icons are unavailable."],
  paginationUnavailable: ["公共分页组件尚未接通。", "Pagination is unavailable."],
  sourceOwned: ["删除由来源业务插件控制，请在来源业务中处理。", "This item can only be deleted from its source application."],
  fileChanged: ["文件信息已变化，请刷新后重试；未删除文件。", "The file changed. Refresh and try again. The file was not deleted."],
  fileMissing: ["文件已不可用，可能已删除或访问权限已变化；请刷新后重试。", "The file is no longer available. It may have been deleted or your access may have changed. Refresh and try again."],
  fileRecordMissing: ["文件管理记录未找到，请刷新后重试。", "The file record was not found. Refresh and try again."],
  ownerRequired: ["只有文件所有者可以执行此操作。", "Only the file owner can perform this action."],
  folderHasChildren: ["此文件夹中还有子文件夹，请先移动或删除子文件夹。", "This folder has subfolders. Move or delete them first."],
  folderHasDatasets: ["此文件夹中还有数据集，请先移动数据集。", "This folder contains datasets. Move them first."],
  folderHasTemplates: ["此文件夹中还有套表模板，请先处理模板。", "This folder contains templates. Move or delete them first."],
  organizingUnconfigured: ["整理服务尚未配置，请联系管理员；资料未被移动或删除。", "Organization is not configured. Contact an administrator. No items were moved or deleted."],
  forbidden: ["没有执行此操作的权限。", "You do not have permission to perform this action."],
  notFound: ["文件或文件夹已不存在，或你没有访问权限。", "The file or folder no longer exists, or you do not have access to it."],
  readonlyDestination: ["目标文件夹不可写，未执行移动。", "You do not have write access to the destination folder. Nothing moved."],
  recursiveMove: ["不能将文件夹移入自身或子文件夹。", "You cannot move a folder into itself or one of its subfolders."],
  writeForbidden: ["没有写入权限", "You do not have write access."],
  remainingChildren: ["还有子文件夹，请先处理", "Move or delete the subfolders first."],
  enterName: ["请输入名称", "Enter a name."],
  templateChanged: ["模板已变化，请刷新后重新确认删除。", "The template changed. Refresh and confirm deletion again."],
  templateUnconfirmed: ["未收到模板删除回执，请刷新后核对。", "Template deletion was not confirmed. Refresh to check its status."],
  invalidShare: ["文件分享引用无效", "The file sharing reference is invalid."],
  invalidRecommendations: ["整理建议返回无效", "The organization suggestions could not be read."],
  readonlyFolder: ["此目录只可查看", "This folder is read-only."],
  noUploadReceipt: ["未收到上传回执，请在全部文件核对后再试。", "Upload was not confirmed. Check All files before trying again."],
  uploadUnconfirmed: ["已收到上传回执，文件仍待核实，请刷新后查看。", "The upload was acknowledged, but the file has not been verified. Refresh to check its status."],
  invalidExport: ["导出未返回文件引用", "The export returned no file reference."],
  missingDownload: ["下载未返回文件字节", "The download did not return a file."],
  filePreview: ["文件预览", "File preview"],
  folderShareFeature: ["文件夹分享", "Folder sharing"],
  fileDeleteFeature: ["文件删除", "File deletion"],
  confirmDeleteFeature: ["删除确认", "Deletion confirmation"],
  itemDeleteFeature: ["资料删除", "Item deletion"],
  itemRenameFeature: ["资料改名", "Item renaming"],
  itemMoveFeature: ["资料移动", "Moving items"],
  templateDownloadFeature: ["模板下载", "Template download"],
  datasetExportFeature: ["数据集导出", "Dataset export"],
  storageFeature: ["空间管理", "Storage management"],
  retrySave: ["保存失败，请重试。", "Could not save. Please try again."],
  serviceNotReady: ["服务未就绪，请稍后重试。", "The service is not ready. Try again later."],
  protectedDocumentMissing: ["文档已不可用，请刷新后重试。", "The document is no longer available. Refresh and try again."],
  serviceMissing: ["{{name}}尚未接通公开服务（service_not_ready），未执行操作。", "{{name}} is unavailable. No action was taken (service_not_ready)."],
  labeledError: ["{{area}}：{{reason}}", "{{area}}: {{reason}}"],
  protectionSource: ["来源：{{source}}；{{reason}}", "Source: {{source}}. {{reason}}"],
  favorNamed: ["收藏 {{name}}", "Add {{name}} to favorites"],
  unfavorNamed: ["取消收藏 {{name}}", "Remove {{name}} from favorites"],
  collapseNamed: ["收起{{name}}", "Collapse {{name}}"],
  expandNamed: ["展开{{name}}", "Expand {{name}}"],
  folderMenuNamed: ["{{name}}的文件夹操作", "Folder actions for {{name}}"],
  folderCardMenuNamed: ["{{name}}的图标操作", "Actions for {{name}}"],
  itemMenuNamed: ["{{name}}的操作", "Actions for {{name}}"],
  processNamed: ["隔离处理 {{name}}", "Process {{name}} in isolation"],
  openNamed: ["打开 {{name}}", "Open {{name}}"],
  selectNamed: ["选择 {{name}}", "Select {{name}}"],
  openFolder: ["打开文件夹 {{name}}", "Open folder {{name}}"],
  rowAction: ["{{action}} {{name}}", "{{action}} {{name}}"],
  expires: ["到期 {{date}}", "Expires {{date}}"],
  expiresFact: ["{{date}} 到期", "Expires {{date}}"],
  dialogTitle: ["{{title}}操作", "{{title}}"],
  previewCount: ["本页 {{shown}} 条 / 共 {{total}} 条", "{{shown}} of {{total}} rows shown"],
  addedFact: ["加入 {{date}}", "Added {{date}}"],
  typeFact: ["类型：{{kind}}", "Type: {{kind}}"],
  locationFact: ["位置：{{location}}", "Location: {{location}}"],
  retentionFact: ["保留：{{retention}}", "Retention: {{retention}}"],
  remainingCapacity: ["还可用 {{usage}}", "{{usage}} available"],
  itemCount: ["{{count}} 个资料", "Items: {{count}}"],
  pageSummary: ["第 {{page}} / {{pages}} 页 · 共 {{total}} 条", "Page {{page}} of {{pages}} · {{total}} total"],
  selectedCount: ["已选 {{count}} 项", "Selected: {{count}}"],
  selectedBreakdown: [" · 普通 {{regular}} · 受保护 {{protected}}", " · Regular: {{regular}} · Protected: {{protected}}"],
  retainedCount: ["{{count}} 项保留原因", "Why items were kept ({{count}})"],
  allProtected: ["所选 {{count}} 项均受保护，未删除；保留选中。", "All {{count}} selected items are protected. They were kept and remain selected."],
  confirmBatchDelete: ["确认删除 {{count}} 项普通内容？{{kept}}文件将从磁盘删除；非空文件夹按原保护规则处理，不递归删除。", "Delete {{count}} unprotected items? {{kept}}Files are deleted from disk. Non-empty folders keep their existing protections and will not be deleted recursively."],
  batchDeleteKept: ["另有 {{count}} 项受保护内容将保留，不提交删除。", "Protected items kept: {{count}}. "],
  movingProgress: ["正在移动 {{index}} / {{total}}：{{name}}", "Moving {{index}} of {{total}}: {{name}}"],
  deletingProgress: ["正在删除 {{index}} / {{total}}：{{name}}", "Deleting {{index}} of {{total}}: {{name}}"],
  moveOutcome: ["移动：成功 {{succeeded}} 项，失败 {{failed}} 项。{{kept}}", "Move complete. Succeeded: {{succeeded}}. Failed: {{failed}}.{{kept}}"],
  deleteOutcome: ["删除：成功 {{succeeded}} 项，失败 {{failed}} 项。{{kept}}", "Deletion complete. Succeeded: {{succeeded}}. Failed: {{failed}}.{{kept}}"],
  protectedRemain: ["受保护 {{count}} 项保留选中。", " Protected items still selected: {{count}}."],
  confirmTemplateDelete: ["删除「{{name}}」？只删除套表规则，原文件和已生成的数据集会保留。", "Delete “{{name}}”? This removes the template rules only. The original files and saved datasets will be kept."],
  templateDeleted: ["已删除模板「{{name}}」。", "Deleted template “{{name}}”."],
  confirmFileDelete: ["从个人空间和磁盘删除「{{name}}」？", "Delete “{{name}}” from Space and from disk?"],
  uploading: ["正在上传 {{name}}…{{progress}}", "Uploading {{name}}…{{progress}}"],
  uploadRoot: ["{{name}} 已上传到根目录，移入当前文件夹失败。", "{{name}} was uploaded to the root folder but could not be moved into this folder."],
  uploadMoveFailed: ["已上传到根目录，未能移动到当前文件夹：{{reason}}", "Uploaded to the root folder but could not move it into this folder: {{reason}}"],
  uploaded: ["已上传 {{name}}", "Uploaded {{name}}"],
  organizeBatch: ["当前目录资料较多，请分批整理。", "There are too many items in this folder. Organize them in smaller groups."],
  organizeEmpty: ["当前文件夹下暂无文件，无需整理。", "This folder has no files to organize."],
  organizeEmptyNamed: ["「{{name}}」下暂无文件，无需整理。", "“{{name}}” has no files to organize."],
  organizeNoAI: ["AI 未能给出建议，请稍后重试。", "The service could not suggest changes. Try again later."],
  organizeInvalidAI: ["AI 未能给出有效建议，请稍后重试。", "The service returned no valid suggestions. Try again later."],
  organizeKeepCopy: ["内容重复组至少保留这一份", "Keep at least this copy of the duplicate content."],
  templateType: ["模", "Template"],
};
const LIST_PAGE_SIZE = 20;
const errorKeys = {file_changed:'fileChanged',file_version_changed:'fileChanged',file_not_found:'fileMissing',asset_not_found:'fileRecordMissing',owner_required:'ownerRequired',source_delete_required:'sourceOwned',folder_has_children:'folderHasChildren',folder_has_datasets:'folderHasDatasets',folder_has_templates:'folderHasTemplates',configuration_required:'organizingUnconfigured',forbidden:'forbidden',not_found:'notFound'};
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
function fileType(f, fallback) {
  const declared=f.raw.type;
  if(typeof declared==='string'&&declared&&!declared.includes('/'))return declared;
  return f.name.includes('.')?f.name.split('.').at(-1).toUpperCase():fallback;
}
function item(kind, raw) {
  const id = kind === 'file' ? raw.id : kind === 'dataset' ? raw.dataset_ref : raw.template_ref;
  if (typeof id !== 'string' || !id) throw Error('资料列表返回无效引用');
  return {kind,id,key:`${kind}:${id}`,raw,name:kind === 'dataset' ? raw.save_plan?.name || id : raw.name || id,
    size:kind === 'file' ? raw.size || bytes(raw.size_bytes) : kind === 'dataset' ? bytes(raw.save_plan?.estimated_bytes) : bytes(raw.size_bytes),
    created:date(raw.created_at),folder:raw.folder_id || null,
    favorite:kind === 'file' && !!raw.favorite,version:raw.version || raw.digest || raw.content_hash};
}

/** Native host signature: mountResourceLibrary(element, context).
 * Also accepts {element,client,...}. Public helpers are injected by the host;
 * missing helpers produce explicit errors, never private fallbacks.
 */
export function mountResourceLibrary(element, context) {
  if (!context) {context = element; element = context?.element;}
  if (!element || !context?.client?.query || !context.client.invoke) throw Error('个人空间公开客户端未提供');
  const api = context.client, doc = element.ownerDocument, win = doc.defaultView;
  const administrative = context.view === 'admin';
  const owner = JSON.stringify([context.identity?.tenant_id,context.identity?.account_id]);
  const draft = context.initialDraft?.owner === owner ? context.initialDraft : {};
  const supplied = context.initialContext || {};
  const selection = !administrative && supplied.selection?.v===1 && ['file','folder'].includes(supplied.selection.mode)
    && typeof supplied.selection.request_id==='string' && supplied.selection.request_id.trim() && supplied.selection.request_id.length<=200
    && typeof context.onContextChange==='function' ? supplied.selection : null;
  const localization = context.ui?.localization;
  const usesLocale = supplied.personalSpace && !administrative && !selection;
  const readsEnglish = () => usesLocale && /^en(?:-|$)/i.test(localization?.getLocale?.()?.effective_locale || '');
  let english = readsEnglish();
  const copy = (key, params={}) => messages[key][english?1:0].replace(/{{(\w+)}}/g, (_, name) => String(params[name] ?? ''));
  const html = (key, params) => esc(copy(key,params));
  const renderText = value => typeof value==='function' ? value() : value;
  const copyError = (key, params) => Object.assign(Error(copy(key,params)),{spaceCopy:{key,params}});
  const labelFor = kind => ['file','dataset','template'].includes(kind) ? copy(kind) : undefined;
  const sourceLabel = value => value === 'public_service:library_uploads' ? copy('uploadSource') : value === 'public_service:library_assets' ? copy('savedSource') : String(value || '').startsWith('public_service:') ? '' : value;
  const userError = error => {
    const key=Object.hasOwn(errorKeys,error) ? errorKeys[error] : undefined;
    if(key)return copy(key);
    if(!english)return error;
    if(error==='save_failed')return copy('retrySave');
    if(error==='service_not_ready')return copy('serviceNotReady');
    if(error==='公开服务返回无效')return copy('invalidResult');
    if(error==='资料列表返回无效引用')return copy('invalidItem');
    if(error==='文档已不可用，请刷新后重试。')return copy('protectedDocumentMissing');
    return error;
  };
  const unavailable = name => copyError('serviceMissing',{name});
  let styleFailed=false;
  const stylesheet=doc.createElement('link');stylesheet.rel='stylesheet';stylesheet.href=new URL('./style.css',import.meta.url).href;
  const styleStatus=doc.createElement('p');styleStatus.setAttribute('role','status');styleStatus.textContent=copy('loadingSpace');
  let styleReady=false;
  stylesheet.addEventListener('load',()=>{styleReady=true;styleStatus.remove();render();},{once:true});
  stylesheet.addEventListener('error',()=>{styleFailed=true;styleStatus.setAttribute('role','alert');styleStatus.textContent=copy('styleError');},{once:true});
  element.append(stylesheet,styleStatus);
  // Keep the native picker mounted while background reads repaint the library.
  const uploadInput = doc.createElement('input'); uploadInput.type = 'file'; uploadInput.hidden = true;
  uploadInput.setAttribute('data-upload',''); element.append(uploadInput);
  const compactPersonalHeader = supplied.personalSpace && !selection && !administrative;
  const personalDocuments = compactPersonalHeader ? supplied.personalDocuments : null;
  let selectionSettled=false;
  // 默认图标模式。旧草稿里的 layout 会被忽略，否则历史选择（列表）会把新默认值覆盖掉；
  // 其余草稿字段（文件夹、搜索、密度等）照常恢复。
  const {layout:_draftLayout, ...draftRest} = draft;
  let state = {folder:null,tab:'all',kind:'all',layout:'grid',page:1,q:'',width:220,expanded:[],...(supplied.personalSpace ? {width:supplied.width,expanded:supplied.expanded} : {}),...draftRest};
  delete state.density;
  const hiddenKey = `dsh-space-hidden:${owner}`;
  let showHidden = false;
  try { showHidden=win.sessionStorage.getItem(hiddenKey)==='true'; } catch {}
  const locationKey = supplied.personalSpace && !selection && context.identity?.account_id && context.identity?.tenant_id ? `dsh-space-location:${owner}` : null;
  const searchKey = compactPersonalHeader && locationKey ? `dsh-space-search:${owner}` : null;
  const rememberSearch=()=>{
    if(!searchKey)return;
    try{if(state.q)win.sessionStorage.setItem(searchKey,state.q);else win.sessionStorage.removeItem(searchKey);}catch{}
  };
  const pageHref=()=>win.location.pathname+win.location.search+win.location.hash;
  const spaceHref=()=>new URLSearchParams(win.location.search).get('dsh_view')==='lib';
  const readLocation=()=>{
    const entry=win.history.state?.dshSpaceLocation;
    return locationKey&&spaceHref()&&entry?.version===1&&entry.owner===owner&&entry.href===pageHref()?entry:null;
  };
  const setLocation=value=>{
    state.tab=['recent','favorites'].includes(value.tab)?value.tab:'all';
    state.folder=state.tab==='all'&&typeof value.folder==='string'?value.folder:null;
  };
  const writeLocation=method=>{
    if(!locationKey||!spaceHref())return;
    const entry={version:1,owner,href:pageHref(),folder:state.folder,tab:state.tab};
    const previous=readLocation();
    if(previous?.folder===entry.folder&&previous?.tab===entry.tab)return;
    try{win.history[method]({...win.history.state,dshSpaceLocation:entry},'');}catch{}
  };
  if(locationKey){try{const saved=readLocation()||JSON.parse(win.sessionStorage.getItem(locationKey)||'null');if(saved)setLocation(saved);}catch{}}
  if(searchKey){try{const saved=win.sessionStorage.getItem(searchKey);if(saved!==null)state.q=saved;}catch{}}
  if(selection){
    state={...state,folder:Object.hasOwn(selection,'folder')?selection.folder:null,tab:'all',kind:'all',page:1,q:''};
  }
  state.width = Math.max(220,Math.min(420,Number(state.width)||220));
  state.page = Math.max(1,Math.trunc(Number(state.page)||1));
  const expanded = new Set(state.expanded || []);
  let alive = true, sequence = 0, detailSequence = 0, busy = false, loading = true;
  let pageSize = LIST_PAGE_SIZE, layoutFrame = 0;
  let folders = [], files = [], datasets = [], templates = [], errors = [], error = '', notice = '', selected = null;
  let syncLinks = new Map(), syncLinksLoading = false;
  let capacitySequence = 0, capacityLoading = true, capacityError = '';
  let usage = null, policy = null, editor = null, preview = null, previewError = '', previewHandle = null;
  let importSettings = null, importRows = '', importSettingsError = '';
  let draggedFile = null, menuPosition = null, menuTrigger = null;
  const checked = new Set();
  let anchor = null, marquee = null, marqueeFrame = 0, suppressClick = false, touchClick = false;
  let batchFailures = [], batchNotice = ''; 
  let uploadInProgress = false, uploadStatus = '', lastUpload = null, searchTimer = 0, composing = false;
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
  async function folderDatasets(folder, stamp) {
    const items = [];
    let cursor;
    do {
      const page = await datasetRequest({action:'list',projection:'folder',folder_id:folder,...(cursor ? {cursor} : {})});
      if (stamp !== sequence) return items;
      if (!Array.isArray(page?.items)) throw copyError('invalidDatasets');
      items.push(...page.items);
      const next = page.next_cursor;
      if (next == null) break;
      if (typeof next !== 'string' || !/^[0-9a-f]{32}$/.test(next) || (cursor && next <= cursor)) throw copyError('invalidDatasets');
      cursor = next;
    } while (true);
    return items;
  }
  const displayError = e => {
    if(e.spaceCopy)return copy(e.spaceCopy.key,e.spaceCopy.params);
    const descriptor = english ? context.ui?.getSdkErrorMessage?.(e) : null;
    return descriptor && descriptor.namespace && descriptor.key && localization?.t
      ? localization.t(descriptor.namespace,descriptor.key,descriptor.params,descriptor.fallback)
      : userError(e.message || String(e));
  };
  const report = e => {
    if (!current() || e?.name === 'AbortError') return;
    error = () => displayError(e);
    if(batchNotice){batchNotice=()=>copy('operationFailed',{reason:displayError(e)});error='';}
    if(uploadInProgress)uploadStatus=()=>copy('uploadFailed');
    render();
  };
  async function act(fn) {
    if (!current() || busy) return;
    busy = true; error = ''; notice = ''; batchNotice = ''; batchFailures=[];render();
    try {await fn();} catch (e) {report(e);} finally {if (current()) {busy = false; render();}}
  }
  const path = id => {
    const result = [], seen = new Set();
    while (id && !seen.has(id)) {seen.add(id); const found = folders.find(f => f.id === id); if (!found) break; result.unshift(found); id = found.parent_id;}
    return result;
  };
  async function loadSyncLinks() {
    if (!compactPersonalHeader || typeof api.http?.request !== 'function' || syncLinksLoading) return;
    syncLinksLoading = true;
    const links = new Map();
    try {
      const value = await api.http.request('/hosted-plugins/local-folder-sync/invoke', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:'{"action":"list"}', signal:controller.signal,
      });
      for (const binding of Array.isArray(value?.result?.bindings) && value.ok === true ? value.result.bindings : []) {
        if (!binding || binding.paired !== true || binding.revoked !== false ||
            (binding.folder_id !== null && typeof binding.folder_id !== 'string')) continue;
        const rows = links.get(binding.folder_id) || [];
        rows.push({label:typeof binding.device_label === 'string' ? binding.device_label.replace(/[\p{Cc}\p{Cf}]/gu,'').trim().slice(0,100) : '', paused:binding.paused === true});
        links.set(binding.folder_id,rows);
      }
    } catch { /* A missing or unauthorized sync plugin leaves the file view usable. */ }
    finally { syncLinksLoading = false; }
    if (!current()) return;
    if (JSON.stringify([...syncLinks]) !== JSON.stringify([...links])) {
      syncLinks = links;
      render(true);
    }
  }
  const syncBadge = (id, compact=false) => {
    const rows = syncLinks.get(id);
    if (!rows?.length) return '';
    const paused = rows.every(row=>row.paused);
    const label = html(paused?'syncBoundPaused':'syncBound');
    return `<span class="sync-badge" title="${label}">${compact?html(paused?'syncTreePaused':'syncTreeBound'):label}</span>`;
  };
  function syncNotice() {
    if (state.tab !== 'all') return '';
    const rows = [null, ...path(state.folder).map(folder=>folder.id)].flatMap(id=>syncLinks.get(id) || []);
    if (!rows.length) return '';
    const active = rows.filter(row=>!row.paused);
    const displayed = active.length ? active : rows;
    const devices = displayed.length === 1 ? displayed[0].label || copy('syncDevice') : copy('syncDeviceCount',{count:displayed.length});
    return `<p class="sync-notice" role="status">${html(active.length?'syncHint':'syncPausedHint',{devices})}</p>`;
  }
  function visibleItems() {
    // All catalog files were filtered by the provider, before pagination.
    // Received datasets carry the provider's persisted destination folder.
    // Recent/favorite flags remain file-only until their provider supports them.
    const extra = state.tab === 'all' ? [...datasets,...templates].filter(f=>f.folder===state.folder) : [];
    const children=state.tab==='all'&&state.kind==='all'?folders.filter(f=>(f.parent_id||null)===state.folder).map(f=>({...f,kind:'folder',key:'folder:'+f.id,raw:f,folder:f.parent_id||null,size:copy('folder'),created:date(f.created_at)})):[];
    const items=[...children,...files,...extra,...documentItems().filter(f=>showHidden||!f.raw.hidden)].filter(f => (state.kind === 'all' || f.kind === state.kind || state.kind==='file'&&f.kind==='document') && f.name.toLocaleLowerCase().includes(state.q.trim().toLocaleLowerCase()));
    if(state.tab==='all')items.sort((a,b)=>(b.kind==='folder')-(a.kind==='folder')||(Date.parse(b.raw.created_at)||0)-(Date.parse(a.raw.created_at)||0));
    return items;
  }
  function documentItems() {
    if(state.tab!=='all'||typeof personalDocuments?.read!=='function')return [];
    return personalDocuments.read({folder:state.folder}).filter(f=>typeof f.id==='string'&&typeof f.name==='string').map(f=>({kind:'document',id:f.id,key:'document:'+f.id,name:f.name,folder:state.folder,size:f.hidden?copy('hiddenProtected'):copy('readOnlyProtected'),created:'—',raw:{...f,can_write:false,can_delete:false,delete_denied_reason:copy('protectedDocument')}}));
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
      capacityError = e.message || copy('capacityError');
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
    loading = !keepItems || loading; errors = []; render(); void loadCapacity();
    const operations = [
      ['folderSource',() => request({action:'list_folders'}),value => {if (!Array.isArray(value)) throw copyError('invalidFolders'); folders = value;}],
      ['file',() => request({action:'list_files',...filter}),value => {if (!Array.isArray(value)) throw copyError('invalidFiles'); files = value.map(f => item('file',f));}],
      ['dataset',() => folderDatasets(state.folder,stamp),rows => {datasets = rows.map(f => item('dataset',f));}],
      ['template',() => datasetRequest({action:'template_list'}),value => {if (!Array.isArray(value?.items)) throw copyError('invalidTemplates'); templates = value.items.map(f => item('template',f));}],
    ].filter(()=>!administrative);
    const results = await Promise.allSettled(operations.map(async ([,read]) => read()));
    if (!current() || stamp !== sequence) return;
    folders = []; files = []; datasets = []; templates = [];
    results.forEach((result,index) => {
      try {if (result.status === 'rejected') throw result.reason; operations[index][2](result.value);}
      catch (e) {errors.push(()=>copy('labeledError',{area:copy(operations[index][0]),reason:displayError(e)}));}
    });
    if (typeof context.ui?.icon !== 'function') errors.push(()=>copy('iconsUnavailable'));
    if (typeof context.ui?.createPagination !== 'function') errors.push(()=>copy('paginationUnavailable'));
    if(locationKey && state.folder && results[0]?.status==='fulfilled' && !folders.some(row=>row.id===state.folder)){
      state.folder=null;state.tab='all';void load();return;
    }
    if(locationKey){try{win.sessionStorage.setItem(locationKey,JSON.stringify({folder:state.folder,tab:state.tab}));}catch{}writeLocation('replaceState');}
    loading = false; context.onContextChange?.({folder:state.folder}); render();
  }
  function button(text, attrs = '', cls = '') {return `<button type="button" class="${cls}" ${attrs} ${busy ? 'disabled' : ''}>${text}</button>`;}
  const icon = name => `<span data-icon="${name}" aria-hidden="true"></span>`;
  const deletionBlocked = f => f?.raw?.can_delete === false || f?.raw?.delete_control === 'source';
  const deletionReason = f => userError(f?.raw?.delete_denied_reason) || copy('sourceOwned');
  const protectionLabel = f => f.raw.source_label ? copy('protectionSource', {source:f.raw.source_label,reason:deletionReason(f)}) : deletionReason(f);
  const lock = f => deletionBlocked(f) ? `<span class="source-lock" tabindex="0" role="img" aria-label="${esc(protectionLabel(f))}" title="${esc(protectionLabel(f))}"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/></svg><span class="source-tooltip" role="tooltip">${esc(protectionLabel(f))}</span></span>` : '';
  function glyph(f) {
    const ext=f.name.split('.').at(-1).toLowerCase();
    const type=f.kind==='folder'?'folder':f.kind==='dataset'?'sheet':f.kind==='template'?'template':ext==='pdf'?'pdf':/^(png|jpg|jpeg|gif|webp|svg|bmp|heic)$/.test(ext)?'image':/^(doc|docx|odt|rtf)$/.test(ext)?'word':/^(xls|xlsx|csv|ods)$/.test(ext)?'sheet':/^(ppt|pptx)$/.test(ext)?'slides':/^(zip|rar|7z|gz)$/.test(ext)?'archive':'text';
    const badge={pdf:'PDF',word:'W',sheet:'X',slides:'P',archive:'ZIP',template:copy('templateBadge'),text:ext.length<=4?ext.toUpperCase():'TXT'}[type];
    const artwork=type==='folder'?'<path fill="#eab452" d="M3 12a4 4 0 0 1 4-4h12l5 5h17a4 4 0 0 1 4 4v20a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4Z"/><path fill="#f5ca72" d="M3 20a4 4 0 0 1 4-4h34a4 4 0 0 1 4 4v17a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4Z"/>':type==='image'?'<rect x="5" y="6" width="38" height="36" rx="5" fill="currentColor" fill-opacity=".08" stroke="currentColor" stroke-width="1.6"/><circle cx="16" cy="17" r="4" fill="currentColor" fill-opacity=".5"/><path d="m7 36 10-11 8 8 7-13 10 16" fill="none" stroke="currentColor" stroke-width="2"/>':`<path d="M10 4h19l10 10v28a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z" fill="currentColor" fill-opacity=".06" stroke="currentColor" stroke-width="1.6"/><path d="M29 4v10h10" fill="none" stroke="currentColor" stroke-width="1.6"/><text x="24" y="33" text-anchor="middle" fill="currentColor" font-family="system-ui,sans-serif" font-size="${badge?.length>2?10:16}" font-weight="650">${esc(badge)}</text>`;
    return `<span class="file-icon" data-file-type="${type}"><svg class="file-artwork" viewBox="0 0 48 48" aria-hidden="true">${artwork}</svg>${lock(f)}</span>`;
  }

  const favorite = f => ['folder','document'].includes(f.kind)?'':button(icon('star'),`data-fav="${esc(f.key)}" aria-label="${html(f.favorite?'unfavorNamed':'favorNamed',{name:f.name})}"`,f.favorite?'fav-on':'');
  function tree(parent = null, depth = 0, seen = new Set()) {
    return folders.filter(f => parent === null ? !f.parent_id || !folders.some(x => x.id === f.parent_id) : f.parent_id === parent).map(f => {
      if (seen.has(f.id)) return ''; const next = new Set([...seen,f.id]);
      const has = folders.some(x => x.parent_id === f.id), open = expanded.has(f.id);
      return `<div class="folder-row" data-drop-folder="${esc(f.id)}" style="--depth:${depth}">${button(has?icon(open?'chevron-down':'chevron-right'):'',`data-expand="${esc(f.id)}" aria-label="${html(open?'collapseNamed':'expandNamed',{name:f.name})}" aria-expanded="${open}" ${has?'':'disabled'}`)}${button(`${icon('folder')}${lock({raw:f})}<span>${esc(f.name)}</span>${syncBadge(f.id,true)}`,`data-folder="${esc(f.id)}" title="${esc(path(f.id).map(x=>x.name).join(' / '))}"`,'folder-name'+(state.folder === f.id?' active':''))}${f.can_write===false?'':button('⋯',`data-folder-menu="${esc(f.id)}" aria-label="${html('folderMenuNamed', {name:f.name})}"`)}</div>${has && open ? tree(f.id,depth+1,next) : ''}`;
    }).join('');
  }
  const canProcess=f=>f?.kind==='file'&&/\.(csv|txt)$/i.test(f.name)&&context.canProcessFiles===true&&typeof context.onProcessFile==='function';
  const processButton=f=>canProcess(f)?button(copy('process'),`data-process="${esc(f.key)}" aria-label="${html('processNamed', {name:f.name})}"`):'';
  function rowTools(f) {
    if(f.kind==='document')return state.layout==='grid'?'':button(icon('external-link'),`data-open="${esc(f.key)}" aria-label="${html('openNamed', {name:f.name})}"`);
    if(f.kind==='folder')return f.can_write===false?'':button('⋯',`data-folder-menu="${esc(f.id)}" aria-label="${html('folderCardMenuNamed', {name:f.name})}"`);
    if(state.layout==='grid')return button('⋯',`data-file-menu="${esc(f.key)}" aria-label="${html('itemMenuNamed', {name:f.name})}"`,'file-more');
    return `<div class="row-tools">${canProcess(f)?button(icon('workflow'),`data-process="${esc(f.key)}" aria-label="${html('processNamed', {name:f.name})}" title="${html('process')}"`):''}${[['open','external-link',copy('open')],['move','folder-input',copy('move')],['download','download',copy('download')],['delete','trash-2',copy('delete')]].map(([action,name,label]) => button(icon(name),`data-${action}="${esc(f.key)}" aria-label="${html('rowAction', {action:label,name:f.name})}" title="${esc(action==='delete'&&deletionBlocked(f)?deletionReason(f):label)}" ${action==='delete'&&deletionBlocked(f)?'disabled':''}`)).join('')}</div>`;
  }
  function rows(shown) {
    if (loading) return `<div class="empty" role="status">${html('loading')}</div>`;
    if (!shown.length) return `<div class="empty"><strong>${errors.length ? copy('partial') : state.q ? copy('noSearch') : state.tab === 'favorites' ? copy('noFavorites') : copy('empty')}</strong><p>${errors.length ? copy('retryError') : state.q ? copy('searchHint') : copy('emptyHint')}</p>${state.q?button(copy('searchClear'),'data-action="clear-search"'):''}</div>`;
    const pick=f=>isSelectable(f)?`<input type="checkbox" data-pick="${esc(f.key)}" aria-label="${html('selectNamed', {name:f.name})}" ${checked.has(f.key)?'checked':''} ${busy?'disabled':''}>`:'';
    const attrs=f=>`data-item-key="${esc(f.key)}" tabindex="0" ${checked.has(f.key)?'data-selected="true"':''} ${f.raw.hidden?'data-hidden="true"':''} ${['file','folder'].includes(f.kind)?`draggable="${f.raw.can_write!==false}" data-drag-file="${esc(f.key)}" ${f.kind==='folder'?`data-drop-folder="${esc(f.id)}"`:''}`:''}`;
    const title = f => `<div class="file-cell">${pick(f)}${glyph(f)}<div>${button(esc(f.name),f.kind==='folder'?`data-folder="${esc(f.id)}" title="${esc(f.name)}" aria-label="${html('openFolder', {name:f.name})}"`:`data-open="${esc(f.key)}" title="${esc(f.name)}"`,'file-link')}${f.kind==='folder'?syncBadge(f.id):''}${state.layout!=='grid'&&!['file','folder'].includes(f.kind) ? `<small class="muted" style="display:block">${labelFor(f.kind)}${f.raw.expires_at?' · '+html('expires',{date:date(f.raw.expires_at)}):''}</small>` : ''}</div></div>`;
    if (state.layout === 'grid') return `<div class="grid-view">${shown.map(f=>`<article class="doc-card ${f.kind==='folder'?'folder-card':''}" ${attrs(f)}>${title(f)}<small class="item-meta" title="${esc([labelFor(f.kind),f.raw.expires_at?copy('expires', {date:date(f.raw.expires_at)}):'',f.kind==='folder'?'':f.size].filter(Boolean).join(' · '))}">${esc(f.kind==='folder'?'':['dataset','template'].includes(f.kind)?labelFor(f.kind)+' · '+f.size:f.size)}</small>${f.favorite?`<span class="grid-favorite" title="${html('favorited')}">${icon('star')}</span>`:''}${rowTools(f)}</article>`).join('')}</div>`;
    return `<div class="table-scroll"><table><thead><tr>${[copy('fileName'),copy('size'),copy('type'),copy('added'),copy('favorites'),copy('actions')].map(t=>`<th>${t}</th>`).join('')}</tr></thead><tbody>${shown.map(f=>`<tr ${attrs(f)}><td>${title(f)}</td><td>${esc(f.size)}</td><td>${esc(f.kind === 'file' ? fileType(f,copy('file')) : f.kind === 'dataset' ? copy('sheet') : f.kind==='folder'?copy('folder'):copy('templateType'))}</td><td>${esc(f.created)}</td><td>${favorite(f)}</td><td>${rowTools(f)}</td></tr>`).join('')}</tbody></table></div>`;
  }
  const visibleFolder = id => {const f=folders.find(x=>x.id===id);return f?{...f,kind:'folder',key:'folder:'+id,raw:f}:null;};
  function recommendationCopy(text) {
    if(!english)return text;
    switch(text){
      case '当前目录资料较多，请分批整理。': return copy('organizeBatch');
      case '当前文件夹下暂无文件，无需整理。':
      case '当前目录无需整理。': return copy('organizeEmpty');
      case 'AI 未能给出建议，请稍后重试。': return copy('organizeNoAI');
      case 'AI 未能给出有效建议，请稍后重试。': return copy('organizeInvalidAI');
      case '内容重复组至少保留这一份': return copy('organizeKeepCopy');
      default: {
        const match = /^「(.*)」下暂无文件，无需整理。$/s.exec(text);
        return match ? copy('organizeEmptyNamed',{name:match[1]}) : text;
      }
    }
  }
  function editorHtml() {
    if (!editor) return '';
    const cancel=button(copy('cancel'),'data-action="close-editor"');
    if(editor.mode==='menu'&&editor.object==='background')return `<div class="rl-folder-menu" role="menu" aria-label="${html('currentFolderActions')}" style="left:${menuPosition.left}px;top:${menuPosition.top}px">${button(icon('folder')+copy('newFolder'),'data-action="new-child" role="menuitem"')}${button(icon('upload')+copy('upload'),'data-action="upload" role="menuitem"')}</div>`;
    if(editor.mode==='menu') {
      const f=editor.object==='folder'?visibleFolder(editor.id):find(editor.key);
      const choices=f?.kind==='document'?[['open','external-link',copy('open')]]:editor.object==='folder'?[['child','folder',copy('newChild')],['rename-folder','rename',copy('rename')],['move-folder','folder-input',copy('move')],['share-folder','share',copy('share')],['delete-folder','trash-2',copy('delete')]]:[['open','external-link',copy('open')],['rename-menu-file','rename',copy('rename')],['move','folder-input',copy('move')],['download','download',copy('download')],['fav','star',f?.favorite?copy('unfavorite'):copy('favorites')],...(canProcess(f)?[['process','workflow',copy('process')]]:[]),['delete','trash-2',copy('delete')]];
      return `<div class="rl-folder-menu" role="menu" aria-label="${html(editor.object==='folder'?'folderActions':'itemActions')}" style="left:${menuPosition?.left||12}px;top:${menuPosition?.top||12}px">${choices.map(([a,i,t])=>button((i==='rename'?'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m16 3 5 5-13 13H3v-5L16 3Zm-2 2 5 5M3 21h18"/></svg>':i==='share'?'<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m9 10 6-4M9 14l6 4"/></svg>':icon(i))+`<span>${t}</span>`,`${editor.object==='folder'||a==='rename-menu-file'?`data-action="${a}"`:`data-${a}="${esc(f.key)}"`} role="menuitem" ${a.startsWith('delete')&&deletionBlocked(f)?'disabled':''}`,a.startsWith('delete')?'danger':'')).join('')}${deletionBlocked(f)?`<p class="source-explanation">${esc(protectionLabel(f))}</p>`:''}</div>`;
    }
    if (editor.mode === 'recommend') return `<div class="rl-dialog-shell" role="dialog" aria-modal="true" aria-label="${html('recommendations')}"><section class="inline-editor rl-dialog" data-recommendations><h3>${html('recommendations')}</h3><p class="muted">${html('recommendationsHint')}</p><p>${esc(recommendationCopy(editor.message) || (editor.items.length?copy('reviewRecommendations'):copy('noRecommendations')))}</p><ul>${editor.items.map(r=>`<li><strong>${esc(r.file)}</strong>${english?': ':'：'}${esc({keep:copy('keep'),move:copy('suggestMove'),new_folder:copy('suggestFolder'),delete_duplicate:copy('suggestDuplicate')}[r.action]||r.action)}${r.target?' · '+esc(r.target):''}${r.reason?' · '+esc(recommendationCopy(r.reason)):''}</li>`).join('')}</ul>${button(copy('close'),'data-action="close-editor"')}</section></div>`;
    return `<div class="rl-dialog-shell" role="dialog" aria-modal="true" aria-label="${html('dialogTitle',{title:copy(editor.title)})}"><form class="inline-editor rl-dialog" data-editor><h3>${html(editor.title)}</h3>${error?`<p class="error" role="alert">${esc(renderText(error))}</p>`:''}${editor.mode === 'move' ? `<select data-editor-target aria-label="${html('moveTo')}"><option value="">${html('root')}</option>${folders.filter(f=>f.id!==editor.id&&f.can_write!==false).map(f=>`<option value="${esc(f.id)}" ${editor.value===f.id?'selected':''}>${esc(path(f.id).map(x=>x.name).join(' / '))}</option>`).join('')}</select>` : `<input data-editor-name aria-label="${html('fileName')}" value="${esc(editor.value)}" required maxlength="200">`}<div class="actions">${button(copy('save'),'data-action="save-editor"','primary')}${cancel}</div></form></div>`;
  }
  function detailHtml() {
    const f = selected;
    const previewHtml = previewError ? `<div class="error" role="alert">${esc(renderText(previewError))}</div>` : preview === null ? `<p role="status">${html('loadingPreview')}</p>` : f.kind === 'template' ? `<pre>${esc(JSON.stringify(preview.definition,null,2))}</pre>` : f.kind === 'dataset' ? `<div class="table-scroll"><table><thead><tr>${(preview.schema || []).map(c=>`<th>${esc(c.name || c.key)}</th>`).join('')}</tr></thead><tbody>${(preview.rows || []).map(r=>`<tr>${(preview.schema || []).map(c=>`<td>${esc(typeof r[c.key || c.name] === 'object' ? JSON.stringify(r[c.key || c.name]) : r[c.key || c.name])}</td>`).join('')}</tr>`).join('')}</tbody></table><p class="muted">${html('previewCount', {shown:preview.rows?.length||0,total:preview.total_rows})}</p></div>` : '';
    return `<section class="detail"><div class="detail-head">${button('←',`data-action="back" aria-label="${html('back')}" title="${html('back')}"`,'detail-back')}${glyph(f)}<div><h2>${esc(f.name)}</h2><p class="muted">${esc(f.size)} · ${html('addedFact', {date:f.created})}${sourceLabel(f.raw.source)?' · '+esc(sourceLabel(f.raw.source)):''}</p></div></div><div class="facts"><span>${html('typeFact', {kind:labelFor(f.kind)})}</span><span>${html('locationFact', {location:path(f.folder).map(x=>x.name).join(' / ') || copy('root')})}</span><span>${html('retentionFact', {retention:f.raw.expires_at?copy('expiresFact',{date:date(f.raw.expires_at)}):f.raw.lifecycle==='saved'?copy('saved'):f.kind==='template'?copy('noRawValues'):copy('unverified')})}</span><span>${html('private')}</span></div><div class="actions">${button(copy('open'),'data-action="open-preview"','primary')}${button(copy('download'),`data-download="${esc(f.key)}"`)}${processButton(f)}${favorite(f)}${button(copy('copyReference'),'data-action="reference"')}${button(copy('rename'),'data-action="rename-file"')}${button(copy('moveTo'),`data-move="${esc(f.key)}"`)}${button(copy('share'),'data-action="share"')}${f.kind==='dataset'?button(copy('saveLongTerm'),'data-action="save-long"'):''}${button(copy('delete'),`data-delete="${esc(f.key)}" ${deletionBlocked(f)?'disabled':''}`,'danger')}</div>${deletionBlocked(f)?`<p class="source-explanation">${esc(protectionLabel(f))}</p>`:''}${copyFailed?`<input readonly aria-label="${html('copyManually')}" value="${esc('@'+f.name)}">`:''}<div class="preview" data-preview>${previewHtml}</div></section>`;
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
    const head = `<div class="storage-head"><strong>${html('capacityShort')}</strong><span class="muted">${html('onlyMe')}</span></div>`;
    if (capacityLoading) return `<section class="capacity" aria-label="${html('capacity')}">${head}<p role="status">${html('loadingCapacity')}</p></section>`;
    if (capacityError) return `<section class="capacity" aria-label="${html('capacity')}">${head}<p role="status">${html('capacityError')}</p><p class="muted">${html('capacityUnverified')}</p>${button(copy('reloadCapacity'),'data-action="reload-capacity"')}</section>`;
    const limit = policy.policy.size_limit_bytes, used = usage.usage.size_bytes, parts = capacityBreakdown();
    const percent = limit === null ? null : Math.min(100,Math.round(used / limit * 100));
    return `<section class="capacity" aria-label="${html('capacity')}">${head}<div class="storage-amount"><b>${capacityBytes(used)}</b><span> / ${limit === null ? copy('capacityUnlimited') : capacityBytes(limit)}</span></div>${percent === null ? '' : `<div class="bar" role="meter" aria-label="${html('capacityRatio')}" aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100"><span style="width:${percent}%"></span></div>`}<div class="storage-meta"><span>${limit === null ? copy('noCapacityLimit') : copy('remainingCapacity', {usage:capacityBytes(Math.max(0,limit-used))})}</span><span>${percent === null ? '' : percent+'%'}</span></div>${limit !== null && used >= limit ? `<p class="storage-warning">${html('capacityFull')}</p>` : ''}<details class="storage-details" ${state.capacityExpanded ? 'open' : ''}><summary>${html('usageDetails')}</summary><div class="capacity-parts">${[['file',copy('originalFiles')],['dataset',copy('importedData')],['template',copy('template')]].map(([key,label])=>`<span>${label}<b>${parts[key]===null?copy('unverified'):capacityBytes(parts[key])}</b></span>`).join('')}</div>${parts.unclassified ? `<div class="capacity-parts"><span>${html('capacityOther')}<b>${capacityBytes(parts.unclassified)}</b></span></div>` : ''}<p class="muted">${html('capacityScope')}</p></details>${context.canOpenStorageManagement ? button(copy('manageCapacity'),'data-action="space"','quiet') : ''}</section>`;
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
  function render(preservePreview=false) {
    if (!current() || !styleReady) return;
    const paint = () => {
      const existingPreview=preservePreview&&previewHandle?q('[data-preview]'):null;
      if(!existingPreview){previewHandle?.destroy?.(); previewHandle = null;}
      const all = visibleItems(), count = Math.max(1,Math.ceil(all.length/pageSize)); if (!loading) state.page = Math.min(count,state.page);
      const title = state.folder ? folders.find(f=>f.id===state.folder)?.name || copy('folder') : copy('allFiles');
      const searchControl=`<input data-search aria-label="${html('searchLabel')}" placeholder="${html('searchPlaceholder')}" value="${esc(state.q)}">`;
      const uploadControl=button(icon('upload')+copy('upload'),'data-action="upload"','primary');
      const content=doc.createElement('template');
      content.innerHTML = `<section class="resource-library-ui${supplied.personalSpace?' personal-space-workspace':''}" ><main class="body">${[...(editor&&editor.mode!=='menu'&&editor.mode!=='recommend'?[]:[error]),...errors].filter(Boolean).map(e=>`<div class="error" role="alert">${esc(renderText(e))}</div>`).join('')}${notice?`<p class="notice" role="status">${esc(renderText(notice))}</p>`:''}${administrative ? adminHtml() : selected ? detailHtml() : `<div class="manager" style="grid-template-columns:${state.width}px minmax(0,1fr)">${button(icon('folder')+copy('foldersAndStorage'),`data-action="toggle-folders" aria-expanded="${!!state.treeOpen}"`,'mobile-folders')}<aside class="folders ${state.treeOpen?'tree-open':''}" aria-label="${html('folderTree')}">${button(icon('folder')+copy('allFiles'),'data-folder="" data-drop-folder=""',state.folder===null&&state.tab==='all'?'active':'')}${[['recent',copy('recent')],['favorites',copy('favorites')]].map(([id,text])=>button(icon(id==='recent'?'clock':'star')+text,`data-tab="${id}"`,state.tab===id?'active':'')).join('')}<div class="folder-label">${html('folder')}</div>${tree()}${capacityHtml()}</aside><button type="button" class="resize" style="left:${state.width}px" role="separator" tabindex="0" aria-label="${html('resize')}" aria-orientation="vertical" aria-valuemin="220" aria-valuemax="420" aria-valuenow="${state.width}"></button><section class="files">${compactPersonalHeader?'':`<div class="pagehead"><div><h2>${esc(state.tab==='recent'?copy('recent'):state.tab==='favorites'?copy('favorites'):title)}</h2><p>${html('workspaceHint')}</p></div></div>`}<nav class="breadcrumb" aria-label="${html('folderPath')}" ${state.folder?'':'hidden'}>${button(copy('allFiles'),'data-folder="" data-drop-folder=""')}${path(state.folder).map(f=>'<span>/</span>'+button(esc(f.name),`data-folder="${esc(f.id)}" data-drop-folder="${esc(f.id)}"`)).join('')}</nav><div class="toolbar ${compactPersonalHeader?'personal-file-tools':'file-title'}">${compactPersonalHeader?searchControl+uploadControl:''}${compactPersonalHeader?'':`<h3>${esc(title)}</h3>`}<span class="${compactPersonalHeader?'personal-file-count':'muted'}">${loading?copy('loading'):copy('itemCount', {count:all.length})}</span>${compactPersonalHeader?'':uploadControl}${button(state.folder?copy('newChild'):copy('newFolder'),`data-action="new-child" ${folders.find(f=>f.id===state.folder)?.can_write===false?'disabled':''}`)}${compactPersonalHeader?'':'</div><div class="toolbar">'}${compactPersonalHeader?'':searchControl}${compactPersonalHeader?button(copy('hiddenFiles'),`data-action="toggle-hidden" aria-pressed="${showHidden}" title="${showHidden?copy('hideHidden'):copy('showHidden')}"`,'hidden-toggle'):''}<div class="seg-icons">${[['grid','layout-grid',copy('icons')],['list','list',copy('list')]].map(([id,name,text])=>button(icon(name)+text,`data-layout="${id}" aria-pressed="${state.layout===id}"`)).join('')}</div></div><div class="categories" aria-label="${html('categoriesLabel')}"><span class="muted">${html('categories')}</span>${[['all',copy('all')],['file',copy('files')],['dataset',copy('datasets')],['template',copy('templates')]].map(([id,text])=>button(text,`data-kind="${id}" aria-pressed="${state.kind===id}"`)).join('')}</div>${state.tab!=='all'?`<p class="muted">${html('filterLimit')}</p>`:''}<div class="upload-feedback" role="status"><span data-upload-status>${esc(renderText(uploadStatus))}</span>${lastUpload?button(copy('viewFile'),'data-action="locate-upload"'):''}</div>${selectionHtml(all)}${batchFeedbackHtml()}<div data-items-region>${rows(all.slice((state.page-1)*pageSize,state.page*pageSize))}</div>${all.length>pageSize?'<div data-pagination="bottom"></div>':''}<div class="foot">${html('privacy')}</div></section></div>`}${editorHtml()}</main></section>`;
      const previous=element.querySelector(':scope > .resource-library-ui');
      if(compactPersonalHeader){
        content.content.querySelector('.folders [data-folder=""]')?.insertAdjacentHTML('beforeend',syncBadge(null,true));
        content.content.querySelector('.files > .toolbar')?.insertAdjacentHTML('beforebegin',syncNotice());
      }
      if(previous)previous.replaceWith(content.content);else element.append(content.content);
      if(existingPreview)q('[data-preview]')?.replaceWith(existingPreview);
      if(selection){
        const bar=doc.createElement('div');bar.className='toolbar';bar.setAttribute('aria-label','个人空间资源选择');
        bar.innerHTML=`<strong>${selection.mode==='folder'?'选择保存目录':'选择文件'}</strong><span class="muted">${selection.mode==='folder'?'进入目标文件夹后确认':'点击文件名称选择'}</span>${selection.mode==='folder'?`<button data-action="select-current-folder" ${loading||selectionSettled?'disabled':''}>使用此文件夹</button>`:''}<button data-action="cancel-resource-selection" ${selectionSettled?'disabled':''}>取消选择</button>`;
        element.querySelector('.resource-library-ui')?.prepend(bar);
        element.querySelectorAll('[data-action="upload"],[data-action="new-folder"],[data-action="new-child"],[data-action="recommend"],[data-action="space"],[data-process],[data-fav],[data-file-menu],[data-folder-menu],[data-move],[data-delete],[data-download],[data-pick],[data-pick-all],[data-upload]').forEach(control=>{control.disabled=true;});
        element.querySelectorAll('[data-drag-file]').forEach(control=>{control.draggable=false;});
      }
      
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
      if (typeof context.ui?.createPagination === 'function') place.append(context.ui.createPagination({total,page:state.page,pageSize:pageSize,position:place.dataset.pagination,...(english?{localization:{t:localization.t,formatNumber:localization.formatNumber}}:{}),onPage:next=>{state.page=next;render();},onError:report}));
      else {place.textContent=copy('pageSummary', {page:state.page,pages:Math.max(1,Math.ceil(total/pageSize)),total}); if(total>pageSize) place.append(doc.createTextNode(english?' · Pagination is unavailable.':' · 公共分页控件尚未接通'));}
    }
    if (!previewHandle && selected?.kind === 'file' && preview !== null && !previewError) {
      try {
        if (typeof context.ui?.mountFilePreview !== 'function') throw unavailable(copy('filePreview'));
        previewHandle = context.ui.mountFilePreview(q('[data-preview]'),{fileId:selected.id,fileName:selected.name,client:api,signal:controller.signal,embedded:true});
      } catch (e) {q('[data-preview]').textContent=displayError(e);}
    }
  }
  async function open(f) {
    if (!f) return;
    if(f.kind==='document'){try{await personalDocuments.open(f.id,f.folder);}catch(e){report(e);}return;}
    if(selection){if(selection.mode==='file'&&f.kind==='file')await act(()=>selectResource(f));return;}
    selected = f; preview = null; previewError = ''; copyFailed = false; editor = null;
    const stamp = ++detailSequence; render();
    try {
      let value;
      if (f.kind === 'file') {value = await request({action:'get_file',file_id:f.id}); await request({action:'touch_file',file_id:f.id},true);}
      else value = await datasetRequest(f.kind === 'dataset' ? {action:'read',dataset_ref:f.id,offset:0,limit:20,max_bytes:1048576} : {action:'template_get',template_ref:f.id});
      if (!current() || stamp!==detailSequence || selected?.key!==f.key) return;
      preview = value; if (f.kind==='file') selected = item('file',value); render();
    } catch (e) {if(current()&&stamp===detailSequence&&selected?.key===f.key){previewError=()=>displayError(e);render();}}
  }
  const find = key => [...files,...datasets,...templates,...documentItems(),...folders.map(f=>({...f,kind:'folder',key:'folder:'+f.id,raw:f,folder:f.parent_id||null,size:copy('folder'),created:date(f.created_at)}))].find(f=>f.key===key) || (selected?.key===key ? selected : null);
  const isSelectable = f => ['file','folder','document'].includes(f?.kind);
  function syncSelection() {
    for(const el of element.querySelectorAll('[data-item-key]'))el.toggleAttribute('data-selected',checked.has(el.dataset.itemKey));
    for(const el of element.querySelectorAll('[data-pick]'))el.checked=checked.has(el.dataset.pick);
    const bar=q('.selection-toolbar');
    if(bar){const html=doc.createElement('template');html.innerHTML=selectionHtml(visibleItems());bar.replaceWith(html.content);}
  }
  function choose(f,event={}) {
    if(!isSelectable(f))return;
    if(event.shiftKey&&anchor){const keys=visibleItems().map(f=>f.key),a=keys.indexOf(anchor),b=keys.indexOf(f.key);if(a>=0&&b>=0)for(const key of keys.slice(Math.min(a,b),Math.max(a,b)+1))if(isSelectable(find(key)))checked.add(key);}
    else if(event.metaKey||event.ctrlKey){checked.has(f.key)?checked.delete(f.key):checked.add(f.key);anchor=f.key;}
    else{checked.clear();checked.add(f.key);anchor=f.key;}
    syncSelection();
  }
  function openItem(f){if(f?.kind==='folder')navigateLocation({tab:'all',folder:f.id});else void open(f);}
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
    if (typeof api.downloadFile!=='function') throw unavailable(copy('download'));
    if (f.kind==='template') throw unavailable(copy('templateDownloadFeature'));
    let id=f.id,name=f.name;
    if (f.kind==='dataset') {
      if(!api.datasets?.export)throw unavailable(copy('datasetExportFeature'));
      const exported = unwrap(await api.datasets.export(f.id,{signal:controller.signal}));
      if(!exported?.file_id)throw copyError('invalidExport');
      id=exported.file_id;name=exported.name||name;
    }
    const blob=await api.downloadFile(id);
    if(!current())return;
    if(!(blob instanceof win.Blob))throw copyError('missingDownload');
    const url=win.URL.createObjectURL(blob);urls.push(url);const a=doc.createElement('a');a.href=url;a.download=name;doc.body.append(a);a.click();a.remove();
  }
  function selectionHtml(all) {
    const selectable=all.slice((state.page-1)*pageSize,state.page*pageSize).filter(isSelectable);
    const protectedCount=[...checked].map(find).filter(deletionBlocked).length;
    return `<div class="selection-toolbar"><label><input type="checkbox" data-pick-all aria-label="${html('selectPage')}" ${selectable.length&&selectable.every(f=>checked.has(f.key))?'checked':''} ${!selectable.length?'disabled':''}>${html('selectPage')}</label><span class="selection-count">${html('selectedCount', {count:checked.size})}${protectedCount?html('selectedBreakdown',{regular:checked.size-protectedCount,protected:protectedCount}):''}</span><span class="selection-actions" ${checked.size?'':'hidden'}>${button(copy('bulkMove'),'data-action="bulk-move"')+button(copy('bulkDelete'),'data-action="bulk-delete"','danger')+button(copy('cancelSelection'),'data-action="clear-selection"')}</span>${compactPersonalHeader&&!checked.size?`<span class="interaction-hint">${html('selectionHint')}</span>`:''}</div>`;
  }
  function batchFeedbackHtml() {
    if(!batchNotice)return '';
    return `<div class="batch-feedback"><p class="notice" role="status">${esc(renderText(batchNotice))}</p>${batchFailures.length?`<details class="batch-failures" open><summary>${html('retainedCount', {count:batchFailures.length})}</summary><ul>${batchFailures.map(reason=>`<li>${esc(renderText(reason))}</li>`).join('')}</ul></details>`:''}</div>`;
  }
  function showBatchFeedback(message,reasons=[],reveal=false) {
    batchNotice=message;batchFailures=reasons;render();
    if(reveal)win.requestAnimationFrame(()=>{if(current())q('.batch-feedback')?.scrollIntoView({block:'nearest'});});
  }
  async function batch(action,keys,destination=null) {
    const items=keys.map(find).filter(Boolean),chosenFolders=new Set(items.filter(f=>f.kind==='folder').map(f=>f.id));
    const protectedItems=action==='delete'?items.filter(deletionBlocked):[];
    const targets=action==='move'?items.filter(f=>!path(f.folder).some(p=>chosenFolders.has(p.id))):items.filter(f=>!deletionBlocked(f));
    const retained=protectedItems.map(f=>()=>copy('labeledError',{area:f.name,reason:userError(f.raw.delete_denied_reason||'source_delete_required')}));
    showBatchFeedback(()=>copy(action==='move'?'movePending':'deletePending'),retained);
    if(action==='move'){
      const folder=destination&&folders.find(f=>f.id===destination);
      if(destination&&(!folder||folder.can_write===false))throw copyError('readonlyDestination');
      if(targets.some(f=>f.kind==='folder'&&(f.id===destination||path(destination).some(p=>p.id===f.id))))throw copyError('recursiveMove');
    }else{
      if(!targets.length){showBatchFeedback(()=>copy('allProtected',{count:protectedItems.length}),retained,true);return;}
      if(typeof context.confirm!=='function')throw unavailable(copy('confirmDeleteFeature'));
      if(!await context.confirm({title:copy('bulkDelete'),message:copy('confirmBatchDelete', {count:targets.length,kept:protectedItems.length?copy('batchDeleteKept',{count:protectedItems.length}):''}),danger:true,okText:copy('deleteSelected')})){showBatchFeedback(()=>copy('deleteCancelled'),[],true);return;}
    }
    let succeeded=0;const failures=[];
    let processed=0;
    for(const f of [...targets].sort((a,b)=>path(b.folder).length-path(a.folder).length)){
      const index=++processed;
      showBatchFeedback(()=>copy(action==='move'?'movingProgress':'deletingProgress',{index,total:targets.length,name:f.name}),retained);
      try{
        if(f.raw.can_write===false)throw copyError('writeForbidden');
        if(action==='move'){
          if(f.folder!==destination)await request(f.kind==='folder'?{action:'move_folder',folder_id:f.id,parent_id:destination}:{action:'move_file',file_id:f.id,folder_id:destination},true);
        }else if(f.kind==='folder'){
          if(folders.some(x=>x.parent_id===f.id&&!items.some(i=>i.kind==='folder'&&i.id===x.id)))throw copyError('remainingChildren');
          await request({action:'delete_folder',folder_id:f.id},true);
        }else {if(typeof context.ui?.deleteFile!=='function')throw unavailable(copy('fileDeleteFeature'));await context.ui.deleteFile(f.id);}
        succeeded++;checked.delete(f.key);
      }catch(e){failures.push(()=>copy('labeledError',{area:f.name,reason:displayError(e)}));checked.add(f.key);}
    }
    if(action==='move')for(const f of items)if(!targets.includes(f)&&!failures.length)checked.delete(f.key);
    if(action==='delete'&&targets.some(f=>f.kind==='folder'&&f.id===state.folder&&!checked.has(f.key)))state.folder=null;
    await load({keepItems:true});error='';showBatchFeedback(()=>copy(action==='move'?'moveOutcome':'deleteOutcome',{succeeded,failed:failures.length,kept:protectedItems.length?copy('protectedRemain',{count:protectedItems.length}):''}),[...failures,...retained],true);
  }
  async function saveEditor() {
    const e=editor;if(!e)return;
    if(e.mode==='move'){
      const destination=e.value||null;
      if(e.object==='batch'){editor=null;await batch('move',e.keys,destination);return;}
      await request(e.object==='folder'?{action:'move_folder',folder_id:e.id,parent_id:destination}:{action:'move_file',file_id:e.id,folder_id:destination},true);
    }else{
      const name=e.value.trim();if(!name)throw copyError('enterName');
      if(e.object==='file'){
        if(typeof context.ui?.renameFile!=='function')throw unavailable(copy('renameFile'));
        await context.ui.renameFile(e.id,name);
      }else await request(e.object==='new'?{action:'create_folder',name,parent_id:e.parent}:{action:'rename_folder',folder_id:e.id,name},true);
    }
    if(e.object==='new'&&e.parent)expanded.add(e.parent);
    editor=null;selected=null;detailSequence++;await load();
  }
  async function remove(f) {
    if(deletionBlocked(f))throw Error(deletionReason(f));
    if(f.kind==='template'){
      if(typeof context.confirm!=='function')throw unavailable(copy('confirmDeleteFeature'));
      if(!await context.confirm({title:copy('deleteTemplate'),message:copy('confirmTemplateDelete', {name:f.name}),danger:true,okText:copy('confirmTemplate')}))return;
      let result;
      try{result=await datasetRequest({action:'template_delete',template_ref:f.id,expected_version:f.raw.version},true);}
      catch(e){if(e.message==='template_changed')throw copyError('templateChanged');throw e;}
      if(result?.deleted!==true||result?.template_ref!==f.id)throw copyError('templateUnconfirmed');
      selected=null;detailSequence++;editor=null;checked.delete(f.key);await load();notice=()=>copy('templateDeleted',{name:f.name});return;
    }
    if(f.kind!=='file')throw unavailable(copy('itemDeleteFeature'));
    if(typeof context.confirm!=='function')throw unavailable(copy('confirmDeleteFeature'));
    if(!await context.confirm({title:copy('deleteFile'),message:copy('confirmFileDelete', {name:f.name}),danger:true,okText:copy('deleteFile')}))return;
    if(typeof context.ui?.deleteFile!=='function')throw unavailable(copy('fileDeleteFeature'));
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
  function navigateLocation(value, fromHistory=false) {
    if(!fromHistory)writeLocation('replaceState');
    endMarquee(true);checked.clear();anchor=null;setLocation(value);state.treeOpen=false;state.page=1;selected=null;detailSequence++;editor=null;
    if(!fromHistory)writeLocation('pushState');
    return load();
  }
  async function locateUpload() {
    const target=lastUpload;if(!target)return;
    state.q='';rememberSearch();state.kind='all';
    await navigateLocation({tab:'all',folder:target.folder});
    if(!current()||lastUpload!==target)return;
    const position=visibleItems().findIndex(f=>f.id===target.id);
    if(position>=0){state.page=Math.floor(position/pageSize)+1;checked.add('file:'+target.id);render();}
  }
  const restoreLocation=()=>{const entry=readLocation();if(entry)navigateLocation(entry,true);};
  function onClick(event) {
    if(suppressClick){event.preventDefault();return;}
    const card=event.target.closest('[data-item-key]');
    if(compactPersonalHeader&&!busy&&card&&!event.target.closest('input,[data-file-menu],[data-folder-menu],.row-tools,[data-fav]')){
      const name=event.target.closest('.file-link'),control=event.target.closest('button');
      if(!control||name){const f=find(card.dataset.itemKey);if(touchClick&&name){touchClick=false;openItem(f);}else if(f)choose(f,event);return;}
    }
    if(compactPersonalHeader&&event.target.closest('[data-items-region]')&&!card&&!event.target.closest('button,input,thead')){checked.clear();anchor=null;syncSelection();}
    const b=event.target.closest('button');if(!b||!element.contains(b)||b.disabled)return;
    if(b.dataset.action==='select-current-folder'){void act(()=>selectResource());return;}
    if(b.dataset.action==='cancel-resource-selection'){settleSelection('cancelled');return;}
    if(b.dataset.action==='save-import-settings'){void act(saveImportSettings);return;}
    if(b.dataset.action==='reload-import-settings'){void act(loadImportSettings);return;}
    if(b.hasAttribute('data-folder')){navigateLocation({tab:'all',folder:b.dataset.folder||null});return;}
    if(b.dataset.expand){expanded.has(b.dataset.expand)?expanded.delete(b.dataset.expand):expanded.add(b.dataset.expand);render();return;}
    if(b.dataset.fileMenu){const f=find(b.dataset.fileMenu),rect=b.getBoundingClientRect();showItemMenu(f,rect.right-224,rect.bottom+4,{attr:'data-file-menu',value:f.key});return;}
    if(b.dataset.action==='rename-menu-file'){const f=find(editor.key);if(f.kind!=='file'){report(unavailable(copy('itemRenameFeature')));return;}editor={mode:'name',object:'file',id:f.id,value:f.name,title:'renameFile'};render();return;}
    if(b.dataset.folderMenu){const f=visibleFolder(b.dataset.folderMenu),rect=b.getBoundingClientRect();showItemMenu(f,rect.right,rect.top,{attr:'data-folder-menu',value:f.id});return;}
    if(b.dataset.tab){navigateLocation({tab:b.dataset.tab});return;}
    if(b.dataset.kind){checked.clear();state.kind=b.dataset.kind;state.page=1;render();return;}
    if(b.dataset.layout){state.layout=b.dataset.layout;render();return;}
    if(b.dataset.open){open(find(b.dataset.open));return;}
    if(b.dataset.fav){const f=find(b.dataset.fav);editor=null;act(async()=>{if(f.kind!=='file')throw unavailable(copy('favorite'));const raw=await request({action:'set_favorite',file_id:f.id,on:!f.favorite},true);if(selected?.key===f.key)selected=item('file',raw);await load();});return;}
    if(b.dataset.process){const f=find(b.dataset.process);editor=null;act(async()=>{if(!canProcess(f))throw unavailable(copy('process'));await context.onProcessFile(f.id);if(current())await load();});return;}
    if(b.dataset.download){editor=null;act(()=>download(find(b.dataset.download)));return;}
    if(b.dataset.delete){editor=null;act(()=>remove(find(b.dataset.delete)));return;}
    if(b.dataset.move){const f=find(b.dataset.move);if(f.kind!=='file'){report(unavailable(copy('itemMoveFeature')));return;}editor={mode:'move',object:'file',id:f.id,value:f.folder,title:'moveTo'};render();return;}
    const action=b.dataset.action;
    if(action==='toggle-folders'){state.treeOpen=!state.treeOpen;render();return;}
    if(action==='clear-selection'){checked.clear();anchor=null;syncSelection();return;}
    if(action==='toggle-hidden'){showHidden=!showHidden;try{win.sessionStorage.setItem(hiddenKey,String(showHidden));}catch{}if(!showHidden)for(const key of checked)if(find(key)?.raw.hidden)checked.delete(key);render();return;}
    if(action==='locate-upload'&&lastUpload){void locateUpload().catch(report);return;}
    if(action==='bulk-delete'){act(()=>batch('delete',[...checked]));return;}
    if(action==='bulk-move'){editor={mode:'move',object:'batch',keys:[...checked],value:state.folder,title:'bulkMove'};render();return;}
    if(action==='upload'){q('[data-upload]').click();return;}
    if(action==='reload'){load();return;}
    if(action==='reload-capacity'){void loadCapacity();return;}
    if(action==='back'){selected=null;detailSequence++;preview=null;editor=null;error='';render();return;}
    if(action==='close-editor'){editor=null;error='';render();return;}
    if(action==='new-folder'||action==='new-child'||action==='child'){error='';editor={mode:'name',object:'new',parent:action==='child'?editor.id:action==='new-child'?state.folder:null,value:'',title:action==='child'||action==='new-child'&&state.folder?'newChild':'newFolder'};render();q('[data-editor-name]')?.focus();return;}
    if(action==='rename-folder'){editor={...editor,mode:'name',title:'renameFolder'};render();return;}
    if(action==='move-folder'){editor={...editor,mode:'move',title:'moveFolder'};render();return;}
    if(action==='rename-file'){if(selected.kind!=='file'){report(unavailable(copy('itemRenameFeature')));return;}editor={mode:'name',object:'file',id:selected.id,value:selected.name,title:'renameFile'};render();return;}
    if(action==='save-editor'){act(saveEditor);return;}
    if(action==='delete-folder'){const e=editor;act(async()=>{const f=visibleFolder(e.id);if(deletionBlocked(f))throw Error(deletionReason(f));if(folders.some(f=>f.parent_id===e.id))throw copyError('folderHasChildren');if(typeof context.confirm!=='function')throw unavailable(copy('confirmDeleteFeature'));if(!await context.confirm({title:copy('deleteFolder'),message:copy('deleteFolderHint'),danger:true,okText:copy('deleteFolder')}))return;await request({action:'delete_folder',folder_id:e.id},true);if(state.folder===e.id)state.folder=null;editor=null;await load();});return;}
    if(action==='clear-search'){state.q='';rememberSearch();state.page=1;load();return;}
    if(action==='reference'){act(async()=>{try{await win.navigator.clipboard.writeText('@'+selected.name);notice=()=>copy('referenceCopied');copyFailed=false;}catch{copyFailed=true;throw copyError('copyFailed');}});return;}
    if(action==='share'){const shareKey=selected?.key;act(async()=>{if(typeof context.ui?.share!=='function')throw unavailable(copy('share'));let resource={kind:selected.kind,provider:'resource-library',id:selected.id,...(selected.version?{version:selected.version}:{})};if(selected.kind==='file'){const info=await request({action:'file',request:{action:'describe',file_ref:selected.id}});if(info?.resource?.kind!=='library_file'||info.resource.id!==selected.id||typeof info.resource.version!=='string')throw copyError('invalidShare');resource=info.resource;}await context.ui.share({title:selected.name,resource,onClose:()=>{if(current()&&selected?.key===shareKey&&element.isConnected)q('[data-action="share"]')?.focus({preventScroll:true});}});});return;}
    if(action==='space'){act(async()=>{if(typeof context.openStorageManagement!=='function')throw unavailable(copy('storageFeature'));await context.openStorageManagement();});return;}
    if(action==='open-preview'){q('[data-preview]').scrollIntoView({behavior:'smooth'});return;}
    if(action==='recommend'){act(async()=>{const folder=state.folder;const value=await request({action:'recommend',folder_id:folder});if(folder!==state.folder)return;if(!Array.isArray(value?.recommendations))throw copyError('invalidRecommendations');editor={mode:'recommend',items:value.recommendations,message:value.message||''};});return;}
    if(action==='share-folder'){const folder=folders.find(f=>f.id===editor?.id);act(async()=>{if(!folder||folder.can_write===false)throw copyError('readonlyFolder');if(typeof context.confirm!=='function'||typeof context.request!=='function')throw unavailable(copy('folderShareFeature'));const shared=!folder.shared;if(!await context.confirm({title:shared?copy('shareFolder'):copy('unshareFolder'),message:copy('shareFolderHint'),okText:shared?copy('shareFolder'):copy('unshare')}))return;await context.request(`/folders/${encodeURIComponent(folder.id)}/share`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({shared})});editor=null;await load();});return;}
    if(action==='save-long')report(unavailable(copy('saveLongTerm')));
  }
  function onInput(event) {
    const field=event.target;
    if(field.hasAttribute('data-search')){state.q=field.value;rememberSearch();win.clearTimeout(searchTimer);if(composing||event.isComposing)return;checked.clear();state.page=1;searchTimer=win.setTimeout(()=>{if(current())load();},180);}
    if(field.hasAttribute('data-editor-name')){editor.value=field.value;}
  }
  function onChange(event) {
    const field=event.target;
    if(selection&&field.hasAttribute('data-upload'))return;
    if(field.hasAttribute('data-pick')){field.checked?checked.add(field.dataset.pick):checked.delete(field.dataset.pick);anchor=field.dataset.pick;syncSelection();return;}
    if(field.hasAttribute('data-pick-all')){for(const f of visibleItems().slice((state.page-1)*pageSize,state.page*pageSize).filter(isSelectable)){field.checked?checked.add(f.key):checked.delete(f.key);}syncSelection();return;}
    if(field.hasAttribute('data-editor-target')){editor.value=field.value;}
    if(field.hasAttribute('data-density')){state.density=field.value;render();}
    if(field===uploadInput){
      const file=field.files?.[0]; field.value=''; if(!file)return;
      const destination=state.folder;
      act(async()=>{
        if(!api.files?.upload)throw unavailable(copy('uploadAction'));
        uploadInProgress=true;uploadStatus=()=>copy('uploading',{name:file.name});lastUpload=null;render();
        try {
        const value=await api.files.upload(file,{signal:controller.signal,onUploadProgress:progress=>{if(!current())return;const percent=progress.total>0?Math.min(100,Math.round(progress.loaded/progress.total*100)):null;uploadStatus=()=>copy('uploading',{name:file.name,progress:percent===null?'':' '+percent+'%'});const status=q('[data-upload-status]');if(status)status.textContent=uploadStatus();}});
        if(!current())return;
        if(typeof value?.id!=='string'||!value.id)throw copyError('noUploadReceipt');
        if(destination){
          try{await request({action:'move_file',file_id:value.id,folder_id:destination},true);}
          catch(e){if(e?.name==='AbortError')throw e;lastUpload={id:value.id,folder:null};uploadInProgress=false;uploadStatus=()=>copy('uploadRoot',{name:file.name});throw copyError('uploadMoveFailed',{reason:english?displayError(e):e.message||String(e)});}
        }
        const saved=await request({action:'get_file',file_id:value.id});
        if(saved?.id!==value.id)throw copyError('uploadUnconfirmed');
        lastUpload={id:value.id,folder:saved.folder_id||null};
        state.folder=lastUpload.folder;state.tab='all';state.kind='all';state.q='';rememberSearch();state.page=1;
        checked.clear();checked.add('file:'+value.id);
        uploadInProgress=false;uploadStatus=()=>copy('uploaded',{name:file.name});
        await load({keepItems:true});
        const position=visibleItems().findIndex(f=>f.id===value.id);if(position>=0)state.page=Math.floor(position/pageSize)+1;
        } catch(e) { report(e); } finally { uploadInProgress=false; }
      });
    }
  }
  const resize = width => {state.width=Math.max(220,Math.min(420,width));const manager=q('.manager'),separator=q('.resize');if(manager)manager.style.gridTemplateColumns=`${state.width}px minmax(0,1fr)`;if(separator){separator.style.left=`${state.width}px`;separator.setAttribute('aria-valuenow',String(state.width));}fitIconPage();};
  const pointerDown = event => {
    touchClick=event.pointerType==='touch';
    if(event.target.closest('.resize')){event.preventDefault();drag={x:event.clientX,width:state.width};return;}
    const region=event.target.closest('[data-items-region]');
    if(!compactPersonalHeader||busy||event.button!==0||touchClick||!region||event.target.closest('[data-item-key],button,input,thead'))return;
    const scroller=q('.files');
    region.tabIndex=-1;region.focus({preventScroll:true});
    marquee={x:event.clientX,y:event.clientY,nowX:event.clientX,nowY:event.clientY,scroll:scroller.scrollTop,scroller,region,start:new Set(checked),active:false};
    event.preventDefault();
  };
  function paintMarquee(){
    if(!marquee?.active)return;
    const b=marquee,r=b.region.getBoundingClientRect(),s=b.scroller.getBoundingClientRect();
    const sy=b.y-(b.scroller.scrollTop-b.scroll),top=Math.min(sy,b.nowY),bottom=Math.max(sy,b.nowY);
    const left=Math.max(r.left,Math.min(b.x,b.nowX)),right=Math.min(r.right,Math.max(b.x,b.nowX));
    if(!b.marker){b.marker=doc.createElement('div');b.marker.className='rl-marquee';element.append(b.marker);}
    Object.assign(b.marker.style,{left:left+'px',top:Math.max(s.top,top)+'px',width:Math.max(0,right-left)+'px',height:Math.max(0,Math.min(s.bottom,bottom)-Math.max(s.top,top))+'px'});
    checked.clear();for(const key of b.start)checked.add(key);
    for(const row of b.region.querySelectorAll('[data-item-key]')){const p=row.getBoundingClientRect();if(p.right>left&&p.left<right&&p.bottom>top&&p.top<bottom&&isSelectable(find(row.dataset.itemKey)))checked.add(row.dataset.itemKey);}
    syncSelection();
  }
  function scrollMarquee(){
    if(!marquee?.active)return;
    const b=marquee,s=b.scroller.getBoundingClientRect(),delta=b.nowY>s.bottom-32?12:b.nowY<s.top+32?-12:0;
    if(delta){b.scroller.scrollTop+=delta;paintMarquee();}
    marqueeFrame=win.requestAnimationFrame(scrollMarquee);
  }
  function endMarquee(cancel=false){
    if(!marquee)return;
    const b=marquee;marquee=null;win.cancelAnimationFrame(marqueeFrame);b.marker?.remove();
    if(cancel){checked.clear();for(const key of b.start)checked.add(key);syncSelection();}
    if(b.active){suppressClick=true;win.setTimeout(()=>suppressClick=false,0);}
  }
  const doubleClick=event=>{const row=event.target.closest('[data-item-key]');if(!compactPersonalHeader||busy||!row||event.target.closest('input,[data-file-menu],[data-folder-menu],.row-tools,[data-fav]'))return;event.preventDefault();openItem(find(row.dataset.itemKey));};
  const pointerMove = event => {
    if(drag&&current())resize(drag.width+event.clientX-drag.x);
    if(!marquee)return;
    marquee.nowX=event.clientX;marquee.nowY=event.clientY;
    if(!marquee.active&&Math.hypot(event.clientX-marquee.x,event.clientY-marquee.y)>5){marquee.active=true;scrollMarquee();}
    paintMarquee();
  };
  const pointerUp = () => {drag=null;endMarquee();};
  const keyDown = event => {
    if(event.key==='Escape'&&marquee){event.preventDefault();endMarquee(true);return;}
    if(compactPersonalHeader&&!editor&&!event.target.closest('input,textarea,select')){
      const row=event.target.closest('[data-item-key]'),f=find(row?.dataset.itemKey);
      if(event.key==='Escape'){checked.clear();anchor=null;syncSelection();return;}
      if(f&&(event.key===' '||event.key==='Enter')){event.preventDefault();if(event.key==='Enter')openItem(f);else choose(f,{ctrlKey:true});return;}
    }
if(editor?.mode==='menu'&&['ArrowDown','ArrowUp','Home','End'].includes(event.key)){event.preventDefault();const items=[...element.querySelectorAll('[role=menuitem]:not(:disabled)')],index=items.indexOf(doc.activeElement);const next=event.key==='Home'?0:event.key==='End'?items.length-1:(index+(event.key==='ArrowDown'?1:-1)+items.length)%items.length;items[next]?.focus();return;}if(event.key==='Escape'&&editor){event.preventDefault();editor=null;error='';render();if(menuTrigger)element.querySelectorAll(`[${menuTrigger.attr}]`).forEach(el=>{if(el.getAttribute(menuTrigger.attr)===menuTrigger.value)el.focus();});return;}if(event.target.closest('.resize')&&['ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();resize(state.width+(event.key==='ArrowRight'?20:-20));}};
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
  const closeMenu = event => {
    if(editor?.mode!=='menu'||event.target.closest('[role=menu],[data-folder-menu],[data-file-menu]'))return;
    editor=null;menuTrigger=null;
    // The capture listener runs before the clicked control sees the event.
    // Detaching the whole view here would also detach that control.
    q('.rl-folder-menu')?.remove();
  };
  doc.addEventListener('click',closeMenu,true);
  element.addEventListener('contextmenu',contextMenu);
  for(const [name,handler] of [['dragstart',dragStart],['dragover',dragOver],['dragleave',dragLeave],['drop',drop],['dragend',dragEnd]])element.addEventListener(name,handler);
  const onCapacityRefresh = event => {
    if (!current() || event.type === 'storage' && event.key !== 'dsh:storage-policy-changed' || event.type === 'visibilitychange' && doc.visibilityState !== 'visible') return;
    void loadCapacity();
    if(event.type==='focus'||event.type==='visibilitychange')void loadSyncLinks();
  };
  win.addEventListener('dsh:storage-policy-changed',onCapacityRefresh);
  win.addEventListener('storage',onCapacityRefresh);
  win.addEventListener('focus',onCapacityRefresh);
  doc.addEventListener('visibilitychange',onCapacityRefresh);
  const onCapacityToggle = event => {if(event.target.matches?.('.storage-details')) state.capacityExpanded = event.target.open;};
  element.addEventListener('toggle',onCapacityToggle,true);
  element.addEventListener('click',onClick);element.addEventListener('input',onInput);element.addEventListener('change',onChange);element.addEventListener('submit',submit);element.addEventListener('pointerdown',pointerDown);element.addEventListener('keydown',keyDown);
  win.addEventListener('pointermove',pointerMove);win.addEventListener('pointerup',pointerUp);
  const layoutObserver = typeof win.ResizeObserver === 'function' ? new win.ResizeObserver(fitIconPage) : null;
  layoutObserver?.observe(element);
  win.addEventListener('resize',fitIconPage);
  if(locationKey)win.addEventListener('popstate',restoreLocation);
  stylesheet.addEventListener('load',fitIconPage);
  const unsubscribeLocale=usesLocale ? localization?.subscribeLocale?.(()=>{
    if(!current())return;
    const next=readsEnglish();
    if(next===english)return;
    english=next;
    styleStatus.textContent=copy(styleFailed?'styleError':'loadingSpace');
    render(true);
  }) : null;
  const unsubscribeDocuments=personalDocuments?.subscribe?.(()=>{if(current())render();});
  const compositionStart=event=>{if(event.target.hasAttribute('data-search'))composing=true;};
  const compositionEnd=event=>{if(event.target.hasAttribute('data-search')){composing=false;onInput(event);}};
  element.addEventListener('compositionstart',compositionStart);element.addEventListener('compositionend',compositionEnd);
  element.addEventListener('dblclick',doubleClick);
  remember();load();void loadSyncLinks();
  return {getDraft:()=>({...state,owner,expanded:[...expanded]}),destroy(){win.clearTimeout(searchTimer);element.removeEventListener('compositionstart',compositionStart);element.removeEventListener('compositionend',compositionEnd);unsubscribeLocale?.();unsubscribeDocuments?.();endMarquee();element.removeEventListener('dblclick',doubleClick);element.removeEventListener('contextmenu',contextMenu);layoutObserver?.disconnect();win.cancelAnimationFrame(layoutFrame);win.removeEventListener('resize',fitIconPage);win.removeEventListener('popstate',restoreLocation);stylesheet.removeEventListener('load',fitIconPage);doc.removeEventListener('click',closeMenu,true);for(const [name,handler] of [['dragstart',dragStart],['dragover',dragOver],['dragleave',dragLeave],['drop',drop],['dragend',dragEnd]])element.removeEventListener(name,handler);win.removeEventListener('dsh:storage-policy-changed',onCapacityRefresh);win.removeEventListener('storage',onCapacityRefresh);win.removeEventListener('focus',onCapacityRefresh);doc.removeEventListener('visibilitychange',onCapacityRefresh);alive=false;sequence++;detailSequence++;controller.abort();previewHandle?.destroy?.();urls.forEach(url=>win.URL.revokeObjectURL(url));element.removeEventListener('toggle',onCapacityToggle,true);element.removeEventListener('click',onClick);element.removeEventListener('input',onInput);element.removeEventListener('change',onChange);element.removeEventListener('submit',submit);element.removeEventListener('pointerdown',pointerDown);element.removeEventListener('keydown',keyDown);win.removeEventListener('pointermove',pointerMove);win.removeEventListener('pointerup',pointerUp);element.replaceChildren();}};
}
