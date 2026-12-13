import {readFile,writeFile,mkdir} from 'node:fs/promises';
/** Distribute fixed public controls and vendored PDF.js; no CDN or private runtime imports. */
export async function distributeFilePreview(target,{check=false,banner='Generated public @dsh/ui-dom file-preview'}={}) {
 const fixed=new URL('./node_modules/pdfjs-dist/legacy/build/',import.meta.url);
 const rewrite=source=>source.replace("'./messages.mjs'","'./preview-messages.js'").replace("'./localization-base.mjs'","'./preview-localization-base.js'");
 const items=[['preview-messages.js',await readFile(new URL('./messages.mjs',import.meta.url),'utf8'),null],['preview-localization-base.js',await readFile(new URL('./localization-base.mjs',import.meta.url),'utf8'),null],['pdf.LICENSE.txt',await readFile(new URL('../../LICENSE',fixed)),null],['file-preview.js',rewrite(await readFile(new URL('./file-preview.mjs',import.meta.url),'utf8')).replace("import('./pdf-renderer.mjs')","import('./pdf-renderer.js')"),'// '+banner+'\n'],['pdf-renderer.js',rewrite(await readFile(new URL('./pdf-renderer.mjs',import.meta.url),'utf8')).replace("'pdfjs-dist/legacy/build/pdf.mjs'","'./pdf.core.js'"),'// '+banner+'\n'],['pdf.core.js',await readFile(new URL('pdf.mjs',fixed)),null],['pdf.worker.js',await readFile(new URL('pdf.worker.mjs',fixed)),null]];
 if(!check)await mkdir(target,{recursive:true});
 for(const [name,source,header] of items){const content=header?header+source:source,path=new URL(name,target);if(check){const current=await readFile(path);if(!current.equals(Buffer.from(content)))throw Error('Public preview artifact stale: '+name);}else await writeFile(path,content);}
}
