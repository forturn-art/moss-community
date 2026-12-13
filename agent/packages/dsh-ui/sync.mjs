/** Build-time distribution only: no runtime imports from another plugin's private files. */
import {readFile,writeFile} from 'node:fs/promises';
import {distributeFilePreview} from './build-file-preview.mjs';
import {distributeMessageHelpers} from './build-plugin.mjs';
const backupOnly=process.argv.includes('--scope=backup');
// The public runtime client is self-contained. This generated region has one maintained source.
const messageStart='// BEGIN GENERATED PUBLIC MESSAGE HELPERS\n';
const messageEnd='// END GENERATED PUBLIC MESSAGE HELPERS\n';
const clientPath=new URL('../../plugins/_runtime/src/dsh_plugin_runtime/ui/client.js',import.meta.url);
const clientSource=await readFile(clientPath,'utf8');
const helpers=messageStart+await readFile(new URL('./messages.mjs',import.meta.url),'utf8')+messageEnd;
const start=clientSource.indexOf(messageStart),end=clientSource.indexOf(messageEnd);
if((start<0)!==(end<0)||start>=0&&end<start)throw Error('Invalid generated public message region');
const nextClient=start<0?helpers+clientSource:clientSource.slice(0,start)+helpers+clientSource.slice(end+messageEnd.length);
if(process.argv.includes('--check')){if(clientSource!==nextClient)throw Error('Public message helpers are not synchronized');}
else if(clientSource!==nextClient)await writeFile(clientPath,nextClient);
// Main web owns its preview distribution via prepare-file-preview.mjs.
// Full public-control maintenance keeps validating all registered plugin consumers.
if(!process.argv.includes('--scope=web')&&!backupOnly) {
await distributeFilePreview(new URL('../../plugins/rule_library/dist/',import.meta.url),{check:process.argv.includes('--check'),banner:'Generated from packages/dsh-ui/file-preview. Do not edit; run node packages/dsh-ui/sync.mjs.'});
for (const name of ['pagination', 'notice']) {
 const source = new URL(`./${name}.mjs`,import.meta.url);
 const target = new URL(`../../plugins/rule_library/dist/${name}.js`,import.meta.url);
 const content = `// Generated from packages/dsh-ui/${name}.mjs. Do not edit; run node packages/dsh-ui/sync.mjs.\n` + await readFile(source,'utf8');
 if(process.argv.includes('--check')) {if(await readFile(target,'utf8')!==content)throw Error('控件构建产物未同步：'+target.pathname);}
 else await writeFile(target,content);
}
const taskPagination=new URL('../../plugins/fde_task_management/ui/pagination.js',import.meta.url);
const taskPaginationContent='// Generated from packages/dsh-ui/pagination.mjs. Do not edit; run node packages/dsh-ui/sync.mjs.\n'+await readFile(new URL('./pagination.mjs',import.meta.url),'utf8');
if(process.argv.includes('--check')) {if(await readFile(taskPagination,'utf8')!==taskPaginationContent)throw Error('Task pagination artifact not synchronized');}
else await writeFile(taskPagination,taskPaginationContent);
const themeSource=new URL('./theme.css',import.meta.url);
const themeTarget=new URL('../../plugins/_runtime/src/dsh_plugin_runtime/ui/theme.css',import.meta.url);
const theme=await readFile(themeSource,'utf8');
if(process.argv.includes('--check')) {if(await readFile(themeTarget,'utf8')!==theme)throw Error('Public theme artifact not synchronized');}
else await writeFile(themeTarget,theme);
}
if(!process.argv.includes('--scope=web')&&!process.argv.includes('--scope=rule-library'))await distributeMessageHelpers(new URL('../../plugins/backup/ui/message-runtime.js',import.meta.url),{check:process.argv.includes('--check')});
console.log(process.argv.includes('--scope=web')?'Web preview distribution is checked by prepare-file-preview.mjs':process.argv.includes('--check')?'UI artifacts match source':'UI artifacts generated');
