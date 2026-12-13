/** Public build entry: esbuild is a build-time peer, never imported by browser controls. */
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
export async function distributeMessageHelpers(target,{check=false}={}){
 const content='// Generated from packages/dsh-ui/messages.mjs. Do not edit; run the plugin UI build.\n'+await readFile(new URL('./messages.mjs',import.meta.url),'utf8');
 if(check){if(await readFile(target,'utf8')!==content)throw Error('Public message helper artifact is not synchronized');}
 else{await mkdir(path.dirname(target instanceof URL?fileURLToPath(target):target),{recursive:true});await writeFile(target,content);}
}
export async function buildPluginUi({entry,outfile,compiler,aliases={}}){
 const {build}=compiler||await import('esbuild');
 return build({entryPoints:[entry],outfile,bundle:true,format:'esm',target:'es2022',minify:false,legalComments:'inline',alias:aliases});
}
