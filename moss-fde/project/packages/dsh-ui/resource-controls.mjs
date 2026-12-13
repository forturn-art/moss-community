export {createPagination} from './pagination.js';

export function bindFileSharing({request,ensureCurrent,signal}){
 const endpoint='/resource-sharing';
 const node=(tag,text)=>{const el=document.createElement(tag);if(text)el.textContent=text;return el;};
 const button=(text,action)=>{const b=node('button',text);b.type='button';b.onclick=action;return b;};
 const option=(id,name)=>{const el=node('option',name);el.value=id;return el;};
 function modal(title,onClose,setup){
  ensureCurrent();
  return new Promise(resolve=>{
   const local=new AbortController(), current=AbortSignal.any([signal,local.signal]);
   const dialog=node('dialog'), header=node('header'), body=node('div'), feedback=node('p');
   dialog.className='fde-resource-sharing';dialog.setAttribute('aria-label',title);
   feedback.setAttribute('role','status');
   const close=()=>dialog.close();
   const cleanup=()=>{signal.removeEventListener('abort',close);local.abort();dialog.remove();resolve();
    requestAnimationFrame(()=>{if(!signal.aborted)onClose?.();});};
   dialog.addEventListener('close',cleanup,{once:true});signal.addEventListener('abort',close,{once:true});
   header.append(node('h2',title),button('关闭',close));dialog.append(header,body,feedback);
   document.body.append(dialog);dialog.showModal();
   const status=(text,error=false)=>{if(!current.aborted){feedback.setAttribute('role',error?'alert':'status');feedback.textContent=text;}};
   const call=async(path,data)=>{
    const response=await request(endpoint+path,{signal:current,redirect:'error',...(data?{
     method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{})});
    ensureCurrent();if(current.aborted)throw new DOMException('已关闭','AbortError');return response;
   };
   const run=async(control,work)=>{if(control?.disabled||current.aborted)return;
    if(control)control.disabled=true;status('');
    try{await work();}catch(error){status(error.message,true);}
    finally{if(control&&!current.aborted)control.disabled=false;}};
   setup({body,status,call,run});
  });
 }
 return {
  share:({title,resource,onClose})=>modal('分享文件',onClose,({body,status,call,run})=>{
   const search=node('input'), list=node('select'), choices=node('div');
   search.setAttribute('aria-label','搜索开发者');search.placeholder='输入账号或姓名';
   list.setAttribute('aria-label','选择接收人');
   let offset=0, nextOffset=null, lastQuery='', lookupVersion=0;
   const refresh=async(more=false)=>{
    const query=search.value.trim(), version=++lookupVersion;
    if(!more||query!==lastQuery){offset=0;lastQuery=query;}
    const found=await call('/recipients?'+new URLSearchParams({q:query,offset:String(offset)}));
    if(version!==lookupVersion)return;
    nextOffset=found.next_offset;
    const rows=found.items.map(row=>option(row.id,row.name));
    if(more)list.append(...rows);else list.replaceChildren(option('','请选择开发者'),...rows);
    next.hidden=nextOffset===null;
   };
   const searchButton=button('搜索',()=>run(searchButton,()=>refresh()));
   const next=button('加载更多',()=>run(next,async()=>{if(nextOffset!==null){offset=nextOffset;await refresh(true);}}));
   next.hidden=true;
   const keys=new Map();
   const send=button('确认分享',()=>run(send,async()=>{
    const recipient=list.value;
    if(!recipient)throw Error('请选择接收人。');
    if(!keys.has(recipient))keys.set(recipient,crypto.randomUUID());
    await call('/actions',{action:'share',resource,recipient_id:recipient,idempotency_key:keys.get(recipient)});
    status('已分享。对方可在「文件分享」中确认保存副本。');
   }));
   choices.append(search,searchButton,list,next);
   body.append(node('p',title),node('p','接收人确认后会保存自己的副本。撤销分享不会删除已保存的副本。'),choices,send);
   void run(null,()=>refresh());
  }),
  manageFileShares:({folders,onSaved,onClose})=>modal('文件分享',onClose,({body,status,call,run})=>{
   const toolbar=node('div'), records=node('ul'), details=node('section');
   let direction='inbox', offset=0, sequence=0;
   const keys=new Map();
   const render=async ()=>{
    const ticket=++sequence;details.replaceChildren();
    const page=await call('/'+direction+'?offset='+offset);if(ticket!==sequence)return;
    records.replaceChildren();
    if(!page.items.length)records.append(node('li',direction==='inbox'?'还没有收到文件。':'还没有发出分享。'));
    for(const row of page.items){
     const item=node('li'), active=row.state==='active';
     const state=row.state==='revoked'?'已撤销':row.state==='expired'?'已过期':row.copied?'已保存副本':'待接收';
     const label=node('div');
     label.append(node('strong',row.name),node('small',(direction==='inbox'?'来自：':'接收人：')+row.peer_name));
     item.append(label,node('span',state));
     if(active&&direction==='inbox'&&!row.copied){
      const receive=button('接收',()=>run(receive,async()=>{
       const actual=await call('/actions',{action:'describe',resource:row.resource});if(ticket!==sequence)return;
       const select=node('select');select.setAttribute('aria-label','保存到目录');
       select.append(option('','根目录'),...folders.map(folder=>option(folder.id,folder.name)));
       const save=button('确认保存副本',()=>run(save,async()=>{
        const target=select.value||null,key=row.resource.id+':'+(target||'');
        if(!keys.has(key))keys.set(key,crypto.randomUUID());
        await call('/actions',{action:'accept_copy',resource:row.resource,folder_id:target,idempotency_key:keys.get(key)});
        await render();status('已保存到所选目录。');void onSaved?.();
       }));
       details.replaceChildren(node('p','接收「'+actual.name+'」并保存到：'),select,save);
      }));item.append(receive);
     }else if(active&&direction==='outbox'){
      const revoke=button('撤销分享',()=>run(revoke,async()=>{
       if(!window.confirm('撤销后对方无法通过此分享接收文件。已保存的副本会保留。'))return;
       await call('/actions',{action:'revoke',resource:row.resource});await render();status('已撤销分享。');
      }));item.append(revoke);
     }
     records.append(item);
    }
    prev.hidden=offset===0;next.hidden=page.next_offset===null;
   };
   const change=async(value)=>{direction=value;offset=0;
    received.setAttribute('aria-pressed',String(value==='inbox'));sent.setAttribute('aria-pressed',String(value==='outbox'));
    await render();};
   const received=button('收到的',()=>run(received,()=>change('inbox')));
   const sent=button('发出的',()=>run(sent,()=>change('outbox')));
   const prev=button('上一页',()=>run(prev,async()=>{offset=Math.max(0,offset-50);await render();}));
   const next=button('下一页',()=>run(next,async()=>{offset+=50;await render();}));
   prev.hidden=next.hidden=true;toolbar.append(received,sent);body.append(toolbar,records,prev,next,details);
   void run(null,()=>change('inbox'));
  })
 };
}

// This host binds the public original viewer to its own authenticated request.
export function bindFilePreview({request,ensureCurrent,signal}){
 return (container,{fileId,fileName,signal:pageSignal,embedded=false})=>{
  if(typeof fileId!=='string'||!/^[A-Za-z0-9_-]{1,100}$/.test(fileId))throw Error('文件引用无效');
  const controller=new AbortController(), sources=[signal,pageSignal,controller.signal].filter(Boolean);
  const current=AbortSignal.any(sources), route='/files/'+encodeURIComponent(fileId);
  let view;
  const check=()=>{ensureCurrent();if(current.aborted||!container.isConnected)throw new DOMException('预览已关闭','AbortError');};
  const blob=()=>request(route+'/download',{responseType:'blob',redirect:'error',signal:current});
  const destroy=()=>{controller.abort();current.removeEventListener('abort',destroy);view?.destroy();};
  current.addEventListener('abort',destroy,{once:true});
  container.textContent='正在读取预览…';
  void (async()=>{
   try{
    const {openFilePreview}=await import('./preview/file-preview.js');check();
    container.replaceChildren();
    view=openFilePreview(container,{title:fileName,embedded,
     load:async({sheet,page=1}={})=>{
      const query=new URLSearchParams({page:String(page)});
      if(sheet)query.set('sheet',sheet);
      const data=await request(route+'/preview?'+query,{signal:current,redirect:'error'});check();
      if(data.preview_kind==='pdf')return {kind:'pdf',filename:data.name,representation:'原件'};
      if(data.preview_kind==='text')return {kind:'text',filename:data.name,text:data.text,truncated:data.truncated,representation:'内容预览'};
      if(data.preview_kind==='sheet')return {...data,kind:'sheet',filename:data.name,page,
       representation:'工作表原值',range:data.range+(data.truncated?'（部分内容已截断）':'')};
      if(data.preview_kind==='document')return {...data,kind:'document',filename:data.name,page,
       representation:'内容预览（非原排版）'};
      throw Error('预览服务返回不完整');
     },
     loadBytes:async cancelled=>{
      const value=await blob();check();
      if(cancelled())throw new DOMException('预览已关闭','AbortError');
      if(value.size>32*1024**2)throw Error('文件较大，请下载原件。');
      const bytes=new Uint8Array(await value.arrayBuffer());check();return bytes;
     },
     download:async()=>{
      try{
       const value=await blob();check();
       const url=URL.createObjectURL(value), link=document.createElement('a');
       link.href=url;link.download=fileName.replace(/[\u0000-\u001f/\\]/g,'_');
       document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
      }catch(e){if(!current.aborted){const error=document.createElement('p');error.setAttribute('role','alert');error.textContent=e.message;container.append(error);}}
     }});
   }catch(e){if(!current.aborted&&container.isConnected)container.textContent=e.message;}
  })();
  return {destroy};
 };
}

// Adapt the original host's outline icons to the standalone DOM host.
const paths={
 folder:'M3 7V5h7l2 3h9v12H3V7Z',plus:'M12 5v14M5 12h14',
 upload:'M12 16V3m-5 5 5-5 5 5M4 16v5h16v-5',download:'M12 3v13m-5-5 5 5 5-5M4 16v5h16v-5',
 'chevron-down':'m6 9 6 6 6-6','chevron-right':'m9 6 6 6-6 6',
 clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 6v6l4 2',
 star:'m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3l-5.6 2.9 1.1-6.2L3 9.6l6.2-.9L12 3Z',
 'layout-grid':'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
 list:'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01',
 'external-link':'M15 3h6v6m0-6L10 14M9 3H3v18h18v-6',
 'folder-input':'M3 7V5h7l2 3h9v12H3V7Zm6 7h8m-3-3 3 3-3 3',
 'trash-2':'M3 6h18M8 6V3h8v3M5 6l1 15h12l1-15M10 10v7M14 10v7',
 'file-text':'M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h6',
};

export function icon(name,{size=14}={}){
 const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');
 for(const [key,value] of Object.entries({viewBox:'0 0 24 24',width:size,height:size,fill:'none',stroke:'currentColor',
   'stroke-width':'1.65','stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'}))svg.setAttribute(key,String(value));
 path.setAttribute('d',Object.hasOwn(paths,name)?paths[name]:paths['file-text']);svg.append(path);return svg;
}
