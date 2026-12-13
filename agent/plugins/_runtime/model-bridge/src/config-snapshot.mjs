import {realpathSync} from 'node:fs';
import {constants} from 'node:fs';
import {createRequire,registerHooks} from 'node:module';
import {pathToFileURL,fileURLToPath} from 'node:url';
import {readFile,realpath,open} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import path from 'node:path';
import {BridgeError} from './errors.mjs';
const fail=(code,message)=>{throw new BridgeError(503,code,message);};
const contains=(root,file)=>file===root||file.startsWith(root+path.sep);
const hash=text=>createHash('sha256').update(text).digest('hex');
const approvedVersion = '0.2.2-rc.5';
/** Code installation is separate from product config and cannot fall back to Desktop. */
export async function resolveInstallation({productRoot,installationRoot}){
 if(typeof productRoot!=='string'||!path.isAbsolute(productRoot))fail('INVALID_PRODUCT_ROOT','Product root must be absolute.');
 if(installationRoot!==undefined&&(typeof installationRoot!=='string'||!path.isAbsolute(installationRoot)))fail('INVALID_NATIVE_INSTALLATION','Trusted installation root must be absolute.');
 const product=await realpath(productRoot);let root;
 try{root=await realpath(installationRoot??path.join(product,'sandbox/dsh-standalone',approvedVersion));}catch(e){if(e.code==='ENOENT')fail('MISSING_NATIVE_INSTALLATION','Installed standalone DSH is unavailable.');throw e;}
 if(installationRoot===undefined&&!contains(product,root))fail('EXTERNAL_INSTALLATION','Native installation must belong to the product directory.');
 const anchor=path.join(root,'package.json');const manifest=JSON.parse(await readFile(anchor,'utf8'));
 const version = manifest.dependencies?.['@deepseek-ai/dsh'];
 if (version !== approvedVersion) fail('INVALID_NATIVE_INSTALLATION','Expected the approved standalone DSH installation.');
 const require=createRequire(anchor);
 async function resolve(name){
  let entry;try{entry=await realpath(require.resolve(name));}catch(e){
   if(e.code==='ERR_PACKAGE_PATH_NOT_EXPORTED'){
    // Import-only public subpaths cannot be resolved by CommonJS require.resolve.
    // Consult only the installed package's declared import/default export map.
    const parts=name.split('/'),pkgName=name.startsWith('@')?parts.slice(0,2).join('/'):parts[0];
    const subpath='.'+name.slice(pkgName.length);const pkgDir=await realpath(path.join(root,'node_modules',pkgName));
    if(!contains(root,pkgDir))fail('EXTERNAL_NATIVE_PACKAGE','A native package resolves outside the standalone root.');
    const pkg=JSON.parse(await readFile(path.join(pkgDir,'package.json'),'utf8'));let target=pkg.exports?.[subpath],wildcard;
    if(target===undefined)for(const [key,value]of Object.entries(pkg.exports??{}))if(key.includes('*')){
     const [prefix,suffix]=key.split('*');if(subpath.startsWith(prefix)&&subpath.endsWith(suffix)){target=value;wildcard=subpath.slice(prefix.length,subpath.length-suffix.length);break;}
    }
    while(target&&typeof target==='object'&&!Array.isArray(target))target=target.import??target.node??target.default;
    if(typeof target!=='string'||!target.startsWith('./'))fail('MISSING_NATIVE_PACKAGE','Required public native export is unavailable.');
    entry=await realpath(path.resolve(pkgDir,wildcard===undefined?target:target.replace('*',wildcard)));
    if(!contains(pkgDir,entry))fail('EXTERNAL_NATIVE_PACKAGE','Native export resolves outside its package.');
   }else if(e.code==='MODULE_NOT_FOUND')fail('MISSING_NATIVE_PACKAGE','A required standalone native package is unavailable.');else throw e;
  }
  if(!contains(root,entry))fail('EXTERNAL_NATIVE_PACKAGE','A native dependency resolves outside the installed standalone root.');return entry;
 }
 return Object.freeze({root,anchor,version,resolve,async load(name){return import(pathToFileURL(await resolve(name)).href);},async metadata(name){
  const entry=await resolve(name);const parts=name.split('/'),pkgName=name.startsWith('@')?parts.slice(0,2).join('/'):parts[0];
  const pkgDir=await realpath(path.join(root,'node_modules',pkgName));if(!contains(root,pkgDir))fail('EXTERNAL_NATIVE_PACKAGE','Native package is outside the standalone root.');const pkg=JSON.parse(await readFile(path.join(pkgDir,'package.json'),'utf8'));
  return Object.freeze({name,version:pkg.version,entry,sha256:hash(await readFile(entry))});
 }});
}
/** Read one owner-only credential document; never instantiate the file-backed writer. */
export async function readCredentialSnapshot({filename,home,launchEnvironment,CredentialProvider,parseCredentialsDocument,renderFlatLayoutMigration,credentialRefs=[]}){
 if(filename===null){
  return credentialProvider({refs:new Map(),records:new Map()},launchEnvironment,CredentialProvider,credentialRefs);
 }
 const canonicalHome=await realpath(home);let file;
 try{file=await realpath(filename);}catch(e){if(e.code!=='ENOENT')throw e;file=path.resolve(filename);const parent=await realpath(path.dirname(file));if(!contains(canonicalHome,parent))fail('EXTERNAL_CONFIG','Credentials must belong to the product home.');}
 if(!contains(canonicalHome,file))fail('EXTERNAL_CONFIG','Credentials must belong to the product home.');
 let text,descriptor;
 try{
  descriptor=await open(file,constants.O_RDONLY|constants.O_NOFOLLOW);const info=await descriptor.stat();if(!info.isFile())fail('INVALID_CREDENTIALS','Credentials must be a regular file.');
  if(process.platform!=='win32'&&(info.mode&0o077)!==0)fail('CREDENTIAL_PERMISSIONS','Credential file is readable beyond its owner.');
  // File descriptor pins the bytes through atomic rotations; no second path read.
  text=await descriptor.readFile('utf8');
 }catch(e){if(e.code!=='ENOENT')throw e;}finally{await descriptor?.close();}
 let document;
 try{if(text!==undefined&&renderFlatLayoutMigration(text)!==undefined)fail('CREDENTIAL_MIGRATION_REQUIRED','Credential document requires explicit migration before read-only use.');document=parseCredentialsDocument(text??'',file);}catch(e){
  if(e.code==='CREDENTIAL_MIGRATION_REQUIRED')throw e;
  fail('INVALID_CREDENTIALS','Credential document is invalid.');
 }
 return credentialProvider(document,launchEnvironment,CredentialProvider,credentialRefs);
}

function credentialProvider(document,launchEnvironment,CredentialProvider,credentialRefs){
 const values=new Map();const refs=new Set([...document.refs.keys(),...credentialRefs]);
 for(const ref of refs){
  if(typeof ref!=='string'||! /^[A-Za-z_][A-Za-z0-9_]*$/.test(ref))fail('INVALID_CREDENTIAL_REFERENCE','Credential reference is invalid.');
  const process=launchEnvironment.getFrom(ref,['process']);const stored=document.refs.get(ref);const fallback=launchEnvironment.getFrom(ref,['project-env','user-env']);
  const selected=process?.value?{value:process.value,source:'env'}:stored?{value:stored,source:'file'}:fallback?.value?{value:fallback.value,source:fallback.source}:undefined;
  if(selected)values.set(ref,Object.freeze(selected));
 }
 const records=new Map([...document.records].map(([key,value])=>[key,structuredClone(value)]));
 const readonly=async()=>fail('READ_ONLY_CREDENTIALS','Credential snapshots are read-only.');
 return class SnapshotCredentials extends CredentialProvider{
  async resolve(ref){const value=values.get(ref);return value&&{...value};}
  async describe(ref){const value=values.get(ref);return {configured:!!value,...(value?{source:value.source}:{}),writable:false};}
  async readRecord(key){const value=records.get(key);return value===undefined?undefined:structuredClone(value);}
  async describeRecord(key){const value=records.get(key);return {configured:!!value,...(value?{kind:value.kind}:{}),writable:false};}
  async listRecords(){return [...records].map(([key,value])=>({key,kind:value.kind}));}
  set=readonly;unset=readonly;modifyRecord=readonly;deleteRecord=readonly;
 };
}

/** Preserve the old settings layering: plain objects recurse; arrays replace wholesale. */
export function mergeConfigLayers(base,overlay){
 const plain=value=>value!==null&&typeof value==='object'&&!Array.isArray(value)&&Object.getPrototypeOf(value)===Object.prototype;
 function detach(value){
  if(value===null||typeof value==='string'||typeof value==='boolean'||typeof value==='number'&&Number.isFinite(value))return value;
  if(Array.isArray(value))return Object.freeze(value.map(detach));
  if(plain(value))return Object.freeze(Object.fromEntries(Object.entries(value).map(([key,child])=>{
   if(['__proto__','constructor','prototype','__jsExpr'].includes(key))fail('INVALID_SETTINGS','Unsupported dynamic or unsafe model configuration.');return [key,detach(child)];
  })));
  fail('INVALID_SETTINGS','Model configuration must be plain JSON-shaped data.');
 }
 function merge(under,over){
  if(over===undefined)return detach(under);
  if(!plain(under)||!plain(over))return detach(over);
  const keys=new Set([...Object.keys(under),...Object.keys(over)]);
  return Object.freeze(Object.fromEntries([...keys].map(key=>{
   if(['__proto__','constructor','prototype','__jsExpr'].includes(key))fail('INVALID_SETTINGS','Unsupported dynamic or unsafe model configuration.');
   return [key,merge(under[key],over[key])];
  })));
 }
 return merge(base,overlay);
}

/** Enforce the installed root for both entry imports and every transitive dependency. */
export function protectNativeImports(root){
 root=realpathSync(root);
 const checked=new Set();let active=true;
 const hooks=registerHooks({resolve(specifier,context,nextResolve){
  const result=nextResolve(specifier,context);
  if(result.url.startsWith('file:')){
   const target=fileURLToPath(result.url),parent=context.parentURL?.startsWith('file:')?fileURLToPath(context.parentURL):undefined;
   if(contains(root,target)||(parent&&contains(root,parent))){
    const actual=realpathSync(target);if(!contains(root,actual))fail('EXTERNAL_NATIVE_PACKAGE','Native dependency resolves outside the approved installation.');checked.add(actual);
   }
  }
  return result;
 }});
 return {dispose(){if(active){active=false;hooks.deregister();}},provenance(){return {source_fence:'node-resolve-realpath-v1',checked_modules:checked.size};}};
}
