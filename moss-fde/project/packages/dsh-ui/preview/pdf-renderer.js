// Generated public @dsh/ui-dom file-preview
import {getDocument,GlobalWorkerOptions} from './pdf.core.js';
GlobalWorkerOptions.workerSrc=new URL('./pdf.worker.js',import.meta.url).href;
/** One PDF page at a time; caller owns authentication and cancellation. */
export async function renderPdf(body,bytes,{isCancelled=()=>false,signal}={}) {
 const loading=getDocument({data:bytes,useSystemFonts:true,isEvalSupported:false});let pdf,page,paint,dead=false,number=1,sequence=0;
 const destroy=()=>{if(dead)return;dead=true;signal?.removeEventListener('abort',destroy);sequence++;paint?.cancel();page?.cleanup();void loading.destroy().catch(()=>{});};
 signal?.addEventListener('abort',destroy,{once:true});if(signal?.aborted)destroy();
 try {
  pdf=await loading.promise;if(isCancelled()){destroy();return {destroy};}
  const tools=document.createElement('div');tools.className='dsh-original-tools';
  const label=document.createElement('span'),canvas=document.createElement('canvas'),error=document.createElement('p');error.setAttribute('role','alert');canvas.style.cssText='display:block;max-width:100%;height:auto;margin:auto';
  const previous=document.createElement('button'),next=document.createElement('button'),retry=document.createElement('button');retry.type='button';retry.textContent='重试本页';retry.hidden=true;retry.onclick=()=>{void draw(number).catch(()=>{})};previous.type=next.type='button';previous.textContent='上一页';next.textContent='下一页';tools.append(previous,label,next);body.append(tools,error,retry,canvas);
  const draw=async target=>{
   const ticket=++sequence;number=target;paint?.cancel();page?.cleanup();previous.disabled=next.disabled=true;error.textContent='';retry.hidden=true;label.textContent='正在读取第 '+target+' 页…';
   try {
    const current=await pdf.getPage(target);if(dead||isCancelled()||ticket!==sequence){current.cleanup();return;}
    page=current;number=target;const base=page.getViewport({scale:1}),width=Math.max(240,body.clientWidth-40||680),scale=Math.min(2,width/base.width),viewport=page.getViewport({scale});
    canvas.width=Math.ceil(viewport.width);canvas.height=Math.ceil(viewport.height);canvas.setAttribute('aria-label','PDF第 '+number+' 页，共 '+pdf.numPages+' 页');
    paint=page.render({canvasContext:canvas.getContext('2d'),viewport});await paint.promise;
    if(dead||isCancelled()||ticket!==sequence)return;label.textContent=number+' / '+pdf.numPages;previous.disabled=number<=1;next.disabled=number>=pdf.numPages;
   }catch(e){if(dead||isCancelled()||ticket!==sequence)return;error.textContent='PDF页面读取失败，请重试。';retry.hidden=false;label.textContent=target+' / '+pdf.numPages;previous.disabled=target<=1;next.disabled=target>=pdf.numPages;throw e;}
  };
  previous.onclick=()=>{void draw(number-1).catch(()=>{})};next.onclick=()=>{void draw(number+1).catch(()=>{})};
  await draw(1);return {destroy};
 }catch(e){destroy();throw e;}
}
