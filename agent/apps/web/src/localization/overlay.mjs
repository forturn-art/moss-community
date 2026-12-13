import {createPlatformDictionary} from './dictionary.mjs';
export const OVERLAY_BASE=Object.freeze({
  "purposeAmbiguous": "多个挂载项声明支持“{{purpose}}”，请选择一个。",
  "purposeMissing": "没有已启用插件声明支持“{{purpose}}”用途，未打开其他插件。",
  "tokenMissing": "未读到登录令牌。请退出后重新登录前台再试。",
  "noOverlay": "插件发现列表里没有声明 overlay 的托管插件。",
  "noExport": "无 overlay 导出名",
  "identityFailed": "identity 失败",
  "unavailable": "入口暂不可用：",
  "awaiting": "尚未取得可用状态",
  "discoverFailed": "发现失败",
  "mountFailed": "挂载失败",
  "identityChanged": "账号或登录状态已变化，请重新打开入口。",
  "discoverHttp": "发现请求失败（HTTP {{status}}）",
  "identityHttp": "身份请求失败（HTTP {{status}}）",
  "exportMissing": "插件未导出 {{name}}（可用: {{exports}}）",
  "none": "无",
  "maxMarks": "最多添加20处注释，请先删除一处。",
  "truncated": "仅保留前1000字。",
  "positionLimited": "偏移超限，未记录位置。",
  "textOnly": "请拖选同一段落；不能选择控件或隐藏内容。",
  "visibleOnly": "请选择可见正文；不能点选控件或隐藏内容，原操作已拦截。",
  "replyOnly": "请选择一条对话回复。",
  "cancelled": "已取消；注释保留。",
  "dragHint": "拖选区域；Esc取消。",
  "finished": "已结束选择。",
  "location": "选择注释位置",
  "region": "框选区域",
  "text": "拖选文字",
  "reply": "引用回复",
  "continuousRegions": "可连续框选多处",
  "chooseReply": "点选需要引用的回复",
  "continuousText": "可连续拖选多段文字",
  "viewIssues": "查看问题（{{count}}）",
  "viewIssue": "查看问题{{count}}",
  "feedback": "问题反馈",
  "close": "关闭",
  "noProvider": "未发现可挂载的反馈插件。",
  "rediscover": "重新发现",
  "unifiedFeedback": "统一反馈",
  "continueSelect": "继续选择",
  "startSelect": "开始选择",
  "issueCount": "问题 {{count}}",
  "chooseMount": "请选择声明支持该用途的挂载项。",
  "viewSelected": "查看已选问题",
  "continuePosition": "继续选择反馈位置",
  "startPosition": "开始选择反馈位置（可拖拽）",
  "fab": "评",
  "availability.notRegistered": "尚未接入当前运行环境",
  "availability.stopped": "插件已停用或尚未启动",
  "availability.failed": "插件启动失败",
  "availability.unobserved": "尚未取得插件当前可用状态",
  "availability.notReady": "插件未启用或未就绪"
});
export const registerOverlay=createPlatformDictionary({namespace:'platform.overlay',generation:'overlay-v1',base:OVERLAY_BASE,loaders:{
"en":()=>import('./overlay-locales/en.json').then(module=>module.default),"zh-Hant":()=>import('./overlay-locales/zh-Hant.json').then(module=>module.default),"es":()=>import('./overlay-locales/es.json').then(module=>module.default),"fr":()=>import('./overlay-locales/fr.json').then(module=>module.default),"de":()=>import('./overlay-locales/de.json').then(module=>module.default),"pt-BR":()=>import('./overlay-locales/pt-BR.json').then(module=>module.default),"ja":()=>import('./overlay-locales/ja.json').then(module=>module.default),"ru":()=>import('./overlay-locales/ru.json').then(module=>module.default),"ar":()=>import('./overlay-locales/ar.json').then(module=>module.default),"ko":()=>import('./overlay-locales/ko.json').then(module=>module.default)}});
// Only explicit source calls create these display values. Serialized/foreign objects have no origin.
const texts=new WeakMap(),errors=new WeakMap();
export function overlayText(key,params={}){if(!Object.hasOwn(OVERLAY_BASE,key))throw Error('unknown_overlay_key');const value=Object.freeze({});texts.set(value,{key,params:{...params}});return value}
export function overlayConcat(values,separator=''){const value=Object.freeze({});texts.set(value,{values:[...values],separator});return value}
export function overlayError(key,params={}){const value=overlayText(key,params),error=Error(OVERLAY_BASE[key]);errors.set(error,value);return error}
export function overlayFailure(error,fallback){return errors.get(error)||(typeof error==='string'&&error?error:typeof error?.message==='string'&&error.message?error.message:overlayText(fallback))}
export function overlayDescriptor(key){if(!Object.hasOwn(OVERLAY_BASE,key))throw Error('unknown_overlay_key');return Object.freeze({namespace:'platform.overlay',key,params:Object.freeze({}),fallback:OVERLAY_BASE[key]})}
export function resolveOverlayText(value,t){
 if(typeof value==='string')return value;
 const source=texts.get(value);if(!source)return '';
 if(source.values)return source.values.map(item=>resolveOverlayText(item,t)).join(source.separator);
 const params=Object.fromEntries(Object.entries(source.params).map(([key,item])=>[key,typeof item==='string'||typeof item==='number'?item:resolveOverlayText(item,t)]));
 return t(source.key,params);
}
