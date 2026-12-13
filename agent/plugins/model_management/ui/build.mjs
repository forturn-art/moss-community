/** Independent UI build; dependency directory contains public packages only. No host source is imported. */
import {createRequire} from 'node:module';import {fileURLToPath,pathToFileURL} from 'node:url';import path from 'node:path';import{mkdtemp,mkdir,rm,readFile}from'node:fs/promises';import os from'node:os';import{execFileSync}from'node:child_process';
const here=fileURLToPath(new URL('.',import.meta.url)),dependencyRoot=process.env.MODEL_UI_DEPENDENCIES||here,require=createRequire(path.join(dependencyRoot,'package.json'));
let compilerPath;try{compilerPath=require.resolve('esbuild')}catch{compilerPath=require.resolve('esbuild',{paths:[require.resolve('vite')]})}
const {build}=require(compilerPath),compilerVersion=JSON.parse(await readFile(path.join(path.dirname(path.dirname(compilerPath)),'package.json'),'utf8')).version;
if(compilerVersion!=='0.21.5')throw Error('Expected fixed esbuild 0.21.5');
for(const name of['react','react-dom'])if(require(name+'/package.json').version!=='18.3.1')throw Error('Expected fixed '+name+' 18.3.1');
const publicPackage=path.resolve(here,'../../../packages/dsh-ui');
 const {buildPluginUi}=await import(pathToFileURL(path.join(publicPackage,'build-plugin.mjs')).href);
 await buildPluginUi({entry:path.join(here,'index.source.tsx'),outfile:path.join(here,'../assets/admin.js'),compiler:{build:options=>build({...options,jsx:'automatic',minify:true,nodePaths:[path.join(dependencyRoot,'node_modules')],alias:{'@dsh/ui-dom/model-routing-receipt':path.join(publicPackage,'model-routing-receipt.tsx'),'@dsh/ui-dom/pagination':path.join(publicPackage,'pagination.mjs'),'@dsh/ui-dom':publicPackage},loader:{'.css':'text'},define:{'process.env.NODE_ENV':'"production"'}})}});
 console.log('Built independent model-management UI with React18.3.1 / esbuild0.21.5 / public UI1.0.4');
