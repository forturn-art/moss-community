/** Narrow regression guard: only migrated consumers, not unrelated legacy/business UI. */
import {readFile} from 'node:fs/promises';
const root=new URL('../../',import.meta.url);
const consumers=['views.tsx','views2.tsx','admin.tsx','capability-center-home.tsx'];
for(const file of consumers){const s=await readFile(new URL('apps/web/src/'+file,root),'utf8');
 for(const [pattern,name] of [[/<div\s+className="seg"/,'分段选择'],[/<div\s+className="blank-state"/,'空状态'],[/<header\s+className="asset-heading"/,'资产页标题'],[/<div[^>]*className="desc-banner"[^>]*borderColor: 'var\(--danger-bd\)'/,'错误横幅']]){
  if(pattern.test(s))throw Error(`${file}重新复制了${name}，请引用packages/dsh-ui/react.tsx`);
 }
}
if(!process.argv.includes('--scope=web'))for(const file of ['index.js','library-ui.js']){const s=await readFile(new URL('plugins/rule_library/dist/'+file,root),'utf8');if(!s.includes('createTransientNotice')||/let (noticeTimer|statusTimer)/.test(s))throw Error(`${file}临时提示必须引用公共控件`);}
const bridge=await readFile(new URL('apps/web/src/asset-ui.tsx',root),'utf8');if(/export function (BackButton|AssetCard|AssetToolbar)/.test(bridge))throw Error('旧asset-ui入口只能保留兼容导出，不能复制实现');
console.log('PASS: migrated consumers use canonical controls; compatibility entry contains no copied UI');
