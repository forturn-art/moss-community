import {createPlatformDictionary} from './dictionary.mjs';
import {parseMessageDescriptor,resolveMessage} from '../../../../packages/dsh-ui/messages.mjs';
export const SHARING_BASE=Object.freeze({
  "dialog.heading": "分享只读副本",
  "dialog.description": "从同租户用户目录选择接收人；只分享当前时点的副本，不授予原会话访问权。",
  "dialog.note": "附言（可选）",
  "dialog.submit": "发送只读副本",
  "result.sent": "只读副本已投递。",
  "result.duplicate": "已确认此前的投递，可打开同一只读副本。",
  "result.link": "打开站内只读副本",
  "error.identity": "登录身份已变化，请重新进入后重试。",
  "error.permission": "当前账号无权分享该会话，或会话已不可用。",
  "error.unconfirmed": "分享结果暂未确认。输入已保留，可按相同内容重试。",
  "error.openTitle": "暂时无法打开分享入口",
  "action.close": "关闭",
  "action.retry": "重试",
  "action.back": "返回",
  "page.title": "只读会话分享",
  "page.description": "这是分享时生成的只读副本，不会读取原会话的新内容。",
  "page.loading": "正在验证分享权限并读取副本…",
  "error.read": "分享内容读取失败",
  "attachments.authorized": "已授权分享附件",
  "attachments.title": "附件",
  "attachments.fallback": "分享附件",
  "action.open": "打开",
  "action.download": "下载",
  "action.opening": "正在打开…",
  "action.downloading": "正在下载…",
  "error.attachmentPermission": "当前分享无权打开此附件。",
  "error.attachmentHttp": "附件读取失败（HTTP {{status}}）",
  "error.attachmentAction": "附件操作失败",
  "error.popup": "浏览器未能打开预览窗口，请允许弹窗后重试。",
  "role.assistant": "Moss Agent",
  "role.user": "用户",
  "role.message": "消息",
  "time.shared": "分享时间：{{time}}",
  "resource.fileDescription": "接收者确认接收并选择目录后，保存为自己的独立文件副本。",
  "resource.datasetDescription": "接收者确认接收并选择目录后，保存为自己的独立数据集副本。",
  "error.resourceReference": "分享资源引用无效",
  "error.fileVersion": "文件版本无效",
  "error.datasetVersion": "数据集版本无效",
  "error.unsupportedResource": "此类型资料分享尚未接通（service_not_ready）",
  "error.receipt": "分享投递没有收到有效回执",
  "error.linkId": "分享链接标识无效",
  "error.linkFormat": "分享链接格式无效",
  "error.shareUnavailable": "分享内容不可用或无权查看",
  "error.sourceIds": "分享内容的源消息关联无效",
  "error.deliveryIds": "分享内容的投递消息关联无效",
  "error.requestId": "当前环境无法安全生成分享请求标识"
});
export const registerSharing=createPlatformDictionary({namespace:'platform.sharing',generation:'sharing-v1',base:SHARING_BASE,loaders:{
"zh-Hant":()=>import('./sharing-locales/zh-Hant.json',{with:{type:'json'}}).then(module=>module.default),
"en":()=>import('./sharing-locales/en.json',{with:{type:'json'}}).then(module=>module.default),
"es":()=>import('./sharing-locales/es.json',{with:{type:'json'}}).then(module=>module.default),
"fr":()=>import('./sharing-locales/fr.json',{with:{type:'json'}}).then(module=>module.default),
"de":()=>import('./sharing-locales/de.json',{with:{type:'json'}}).then(module=>module.default),
"pt-BR":()=>import('./sharing-locales/pt-BR.json',{with:{type:'json'}}).then(module=>module.default),
"ja":()=>import('./sharing-locales/ja.json',{with:{type:'json'}}).then(module=>module.default),
"ru":()=>import('./sharing-locales/ru.json',{with:{type:'json'}}).then(module=>module.default),
"ar":()=>import('./sharing-locales/ar.json',{with:{type:'json'}}).then(module=>module.default),
"ko":()=>import('./sharing-locales/ko.json',{with:{type:'json'}}).then(module=>module.default)}});
const errors=new WeakSet(),messages=new WeakSet();
export function sharingMessage(key,params={}){
 if(!Object.hasOwn(SHARING_BASE,key))throw Error('unknown_sharing_message');
 const descriptor=parseMessageDescriptor({namespace:'platform.sharing',key,params,fallback:SHARING_BASE[key]});
 if(!descriptor)throw Error('invalid_sharing_message');messages.add(descriptor);return descriptor;
}
export function withSharingMessage(error,key,params={}){
 error.message_descriptor=sharingMessage(key,params);if(error.code===undefined)error.code='sharing_'+key.replaceAll('.','_');errors.add(error);return error;
}
export function sharingError(key,params={},message){
 const original=message??SHARING_BASE[key]?.replace(/{{\s*(\w+)\s*}}/g,(_,name)=>String(params[name]));
 return withSharingMessage(Object.assign(new Error(original),{code:'sharing_'+key.replaceAll('.','_')}),key,params);
}
export function sharingFailure(value,key){
 return (typeof value==='string'&&value)||(value&&typeof value==='object'&&typeof value.message==='string'&&value.message)?value:sharingError(key);
}
export function resolveSharingMessage(localization,value){
 const original=typeof value==='string'?value:typeof value?.message==='string'?value.message:'';
 if(value===null||typeof value!=='object')return original;
 return errors.has(value)||messages.has(value)?resolveMessage(localization,value):original;
}
