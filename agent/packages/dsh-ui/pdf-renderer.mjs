import {getDocument,GlobalWorkerOptions} from 'pdfjs-dist/legacy/build/pdf.mjs';
import {createTextBindings} from './messages.mjs';
import {UI_BASE_MESSAGES} from './localization-base.mjs';
GlobalWorkerOptions.workerSrc=new URL('./pdf.worker.js',import.meta.url).href;
/** One PDF page at a time; caller owns authentication and cancellation. */
export async function renderPdf(body,bytes,{isCancelled=()=>false,signal,initialPage=1,onPageChange,localization}={}) {
 const doc=body.ownerDocument||globalThis.document,binding=createTextBindings({namespace:'platform.common',messages:UI_BASE_MESSAGES,localization,document:doc}),msg=(key,params={})=>binding.message(key,params),formatted=value=>localization?.formatNumber?.(value)??String(value);
 let loading;try{loading=getDocument({data:bytes,useSystemFonts:true,isEvalSupported:false});}catch(error){binding.destroy();throw error;}let pdf,page,paint,dead=false,number=1,sequence=0;
 const destroy=()=>{if(dead)return;dead=true;binding.destroy();signal?.removeEventListener('abort',destroy);sequence++;paint?.cancel();page?.cleanup();void loading.destroy().catch(()=>{});};
 signal?.addEventListener('abort',destroy,{once:true});if(signal?.aborted)destroy();
 try {
  pdf=await loading.promise;if(dead||isCancelled()){destroy();return {destroy};}
  const tools=doc.createElement('div');tools.className='dsh-original-tools';binding.attribute(tools,'dir',()=>{const locale=localization?.getLocale?.();return locale?.direction??(String(locale?.effective_locale??locale?.ui_locale??locale??'').split('-')[0]==='ar'?'rtl':'ltr');});
  const label=doc.createElement('span'),canvas=doc.createElement('canvas'),error=doc.createElement('p');error.setAttribute('role','alert');canvas.style.cssText='display:block;max-width:100%;height:auto;margin:auto';
  const previous=doc.createElement('button'),next=doc.createElement('button'),retry=doc.createElement('button');retry.type='button';binding.text(retry,msg('preview.pdfRetry'));retry.hidden=true;retry.onclick=()=>{void draw(number).catch(()=>{})};previous.type=next.type='button';binding.text(previous,msg('preview.previousPage'));binding.text(next,msg('preview.nextPage'));tools.append(previous,label,next);body.append(tools,error,retry,canvas);
  const draw=async target=>{
   const ticket=++sequence;number=target;paint?.cancel();page?.cleanup();previous.disabled=next.disabled=true;error.textContent='';binding.text(error,'');retry.hidden=true;label.dir='auto';binding.text(label,msg('preview.pageLoading',{number:()=>formatted(target)}));
   try {
    const current=await pdf.getPage(target);if(dead||isCancelled()||ticket!==sequence){current.cleanup();return;}
    page=current;number=target;const base=page.getViewport({scale:1}),width=Math.max(240,body.clientWidth-40||680),scale=Math.min(2,width/base.width),viewport=page.getViewport({scale});
    canvas.width=Math.ceil(viewport.width);canvas.height=Math.ceil(viewport.height);binding.attribute(canvas,'aria-label',msg('preview.pageAria',{number:()=>formatted(target),total:()=>formatted(pdf.numPages)}));
    paint=page.render({canvasContext:canvas.getContext('2d'),viewport});await paint.promise;
    if(dead||isCancelled()||ticket!==sequence)return;label.dir='ltr';binding.text(label,msg('preview.pageCounter',{number:()=>formatted(number),total:()=>formatted(pdf.numPages)}));previous.disabled=number<=1;next.disabled=number>=pdf.numPages;
    onPageChange?.(number);
   }catch(e){if(dead||isCancelled()||ticket!==sequence)return;error.textContent='';if(e?.message_descriptor)binding.text(error,e);else if(typeof e==='string'||e?.message)error.textContent=String(typeof e==='string'?e:e.message);else binding.text(error,msg('preview.pdfFailed'));retry.hidden=false;label.dir='ltr';binding.text(label,msg('preview.pageCounter',{number:()=>formatted(target),total:()=>formatted(pdf.numPages)}));previous.disabled=target<=1;next.disabled=target>=pdf.numPages;throw e;}
  };
  previous.onclick=()=>{void draw(number-1).catch(()=>{})};next.onclick=()=>{void draw(number+1).catch(()=>{})};
  await draw(Number.isSafeInteger(initialPage)?Math.max(1,Math.min(pdf.numPages,initialPage)):1);return {destroy};
 }catch(e){destroy();throw e;}
}
