import {readFileSync} from 'node:fs'
import {resolve,relative,dirname} from 'node:path'
import {gzipSync} from 'node:zlib'
import {fileURLToPath} from 'node:url'
const root=resolve(process.argv[2]||'dist')
// 预算来自棘轮文件：只能下调，收益一旦固化就不再回升。
const here=dirname(fileURLToPath(import.meta.url))
const budgetFile=JSON.parse(readFileSync(resolve(here,'bundle-budget.json'),'utf8'))
try {
 const manifest=JSON.parse(readFileSync(resolve(root,'.vite/manifest.json'),'utf8'))
 const entry=manifest['index.html'];if(!entry?.isEntry)throw Error('missing index.html entry')
 const seen=new Set(),files=new Set(),cssFiles=new Set()
 function visit(key){
  if(seen.has(key))return;seen.add(key)
  const item=manifest[key];if(!item?.file)throw Error('missing static dependency: '+key)
  files.add(item.file);for(const css of item.css||[])cssFiles.add(css);for(const dep of item.imports||[])visit(dep)
 }
 visit('index.html')
 const read=file=>{const path=resolve(root,file);if(relative(root,path).startsWith('..'))throw Error('invalid asset path');return readFileSync(path)}
 const initial={rawBytes:0,gzipBytes:0,cssRawBytes:0,cssGzipBytes:0,files:[...files]}
 for(const file of files){const data=read(file);initial.rawBytes+=data.length;initial.gzipBytes+=gzipSync(data,{level:6}).length}
 for(const file of cssFiles){const data=read(file);initial.cssRawBytes+=data.length;initial.cssGzipBytes+=gzipSync(data,{level:6}).length}
 const largeChunks=Object.values(manifest).filter(x=>x.file.endsWith('.js')).map(x=>({file:x.file,bytes:read(x.file).length})).filter(x=>x.bytes>500*1024)
 const pages=Object.entries(manifest).filter(([,item])=>item.isDynamicEntry).map(([key])=>{
  const visited=new Set(),assets=new Set();
  const collect=name=>{if(visited.has(name))return;visited.add(name);const item=manifest[name];if(!item?.file)throw Error('missing page dependency: '+name);assets.add(item.file);for(const child of item.imports||[])collect(child)}
  collect(key);let rawBytes=0,gzipBytes=0;
  for(const file of assets){const data=read(file);rawBytes+=data.length;gzipBytes+=gzipSync(data,{level:6}).length}
  return {page:key,rawBytes,gzipBytes}
 })
 const budget={rawBytes:budgetFile.rawBytes,gzipBytes:budgetFile.gzipBytes,
  cssRawBytes:budgetFile.cssRawBytes,cssGzipBytes:budgetFile.cssGzipBytes}
 const report={initial,pages,budget,largeChunks};console.log(JSON.stringify(report))
 const over=Object.entries({rawBytes:initial.rawBytes,gzipBytes:initial.gzipBytes,
  cssRawBytes:initial.cssRawBytes,cssGzipBytes:initial.cssGzipBytes})
  .filter(([k,v])=>v>budget[k])
  .map(([k,v])=>k+' '+v+' > '+budget[k]+' (+'+(v-budget[k])+'B)')
 if(over.length)throw Error('首页静态JS或CSS超过预算：'+over.join('; ')+'。将重依赖移到消费者页面；预算只能下调，禁止直接放宽')
 for(const chunk of largeChunks)console.error('dynamic chunk warning: '+chunk.file+' '+chunk.bytes)
} catch(e){console.error(e.message);process.exitCode=1}
