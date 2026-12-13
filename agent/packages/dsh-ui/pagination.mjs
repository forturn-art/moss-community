/** DSH public DOM pagination. Canonical source; see UI规范 §6.9. */
export function pageWindow(page,totalPages){
 const count=Math.max(1,Math.trunc(Number(totalPages)||1)),current=Math.min(count,Math.max(1,Math.trunc(Number(page)||1)));
 const start=Math.max(1,Math.min(current-3,count-6)),end=Math.min(count,start+6);
 const selected=[...new Set([1,...Array.from({length:end-start+1},(_,i)=>start+i),count])].sort((a,b)=>a-b),out=[];
 for(const n of selected){const last=out.at(-1);if(last&&n-last===2)out.push(last+1);else if(last&&n-last>2)out.push('…');out.push(n);}return out;
}
const css=`.dsh-pagination{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin:16px 0;font-family:inherit;font-size:12px;line-height:1.6;color:var(--ink-3,#68758a)}.dsh-pagination *{box-sizing:border-box}.dsh-pagination .dsh-page-controls,.dsh-pagination .dsh-page-numbers,.dsh-pagination .dsh-page-jump{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.dsh-pagination .dsh-page-controls{gap:16px}.dsh-pagination button{font:inherit;min-width:32px;height:32px;padding:4px 8px;border:1px solid var(--border,#e6eaf0);border-radius:7px;background:var(--card,#fff);color:var(--ink,#202b3d);cursor:pointer}.dsh-pagination button:disabled{opacity:.45;cursor:default}.dsh-pagination button[aria-current=page]{background:var(--accent,#4176e6);border-color:var(--accent,#4176e6);color:white;opacity:1}.dsh-pagination .dsh-page-input{font:inherit;width:54px;min-width:0;height:32px;padding:4px 6px;text-align:center;background:var(--card,#fff);color:var(--ink,#202b3d);border:1px solid var(--border,#e6eaf0);border-radius:7px;appearance:textfield}.dsh-page-input::-webkit-inner-spin-button{appearance:none}.dsh-pagination .dsh-page-jump{flex-wrap:nowrap}.dsh-pagination :focus-visible{outline:2px solid var(--accent,#4176e6);outline-offset:2px}.dsh-pagination .dsh-page-gap{padding:0 2px}.dsh-pagination .dsh-page-error{width:100%;color:var(--danger,#bf423b)}.dsh-pagination .dsh-page-error:empty{display:none}@media(max-width:650px){.dsh-pagination .dsh-page-controls{width:100%;gap:8px}.dsh-pagination .dsh-page-numbers{gap:4px}.dsh-pagination .dsh-page-jump{margin-left:auto}}`;
export const PAGINATION_MESSAGES=Object.freeze({
 'pagination.navTop':'结果顶部翻页','pagination.navBottom':'结果底部翻页',
 'pagination.summaryTop':'第 {{page}} / {{pages}} 页 · 共 {{total}} 条',
 'pagination.summaryBottom':'共 {{total}} 条 · 第 {{page}} / {{pages}} 页',
 'pagination.previous':'上一页','pagination.next':'下一页','pagination.page':'第 {{page}} 页',
 'pagination.labelTop':'{{label}}（顶部）','pagination.jumpLabel':'跳转页码',
 'pagination.jump':'前往{{input}}页','pagination.go':'跳转',
 'pagination.invalid':'请输入 1–{{count}} 之间的整数页码',
});
export function createPagination({total=0,page=1,pageSize=20,onPage,onError,position='bottom',localization}={}){
 const count=Math.max(1,Math.ceil(Math.max(0,Number(total)||0)/Math.max(1,Number(pageSize)||20)));page=Math.min(count,Math.max(1,Math.trunc(Number(page)||1)));
 const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
 const fallback=(key,params={})=>PAGINATION_MESSAGES[key].replace(/{{\s*(\w+)\s*}}/g,(_,name)=>String(params[name]));
 const t=(key,params={})=>{try{const value=localization?.t?.('platform.common',key,params,PAGINATION_MESSAGES[key]);if(typeof value==='string')return value;}catch{/* teardown uses local text */}return fallback(key,params);};
 const number=value=>{try{return localization?.formatNumber?.(value)??String(value);}catch{return String(value);}};
 const root=el('nav',undefined,'dsh-pagination'),top=position==='top',summary=el('span');
 const controls=el('div',undefined,'dsh-page-controls'),numbers=el('div',undefined,'dsh-page-numbers'),jump=el('div',undefined,'dsh-page-jump'),error=el('div',undefined,'dsh-page-error');error.setAttribute('role','alert');
 let busy=false,destroyed=false,errorText=null;const slots=[];
 const bind=callback=>{slots.push(callback);callback();};
 const label=(key,params)=>{const value=t(key,params);return top?t('pagination.labelTop',{label:value}):value;};
 bind(()=>root.setAttribute('aria-label',t(top?'pagination.navTop':'pagination.navBottom')));
 bind(()=>{summary.textContent=t(top?'pagination.summaryTop':'pagination.summaryBottom',{page:number(page),pages:number(count),total:number(total)});});
 root.append(el('style',css),summary);
 const report=(e,owned)=>{if(destroyed)return;if(onError)onError(e);else{errorText=owned||(()=>e?.message||String(e));error.textContent=errorText();}};
 const go=async n=>{if(destroyed||busy||n===page)return;busy=true;errorText=null;error.textContent='';const buttons=[...root.querySelectorAll('button')],states=buttons.map(b=>b.disabled);buttons.forEach(b=>b.disabled=true);root.setAttribute('aria-busy','true');try{await onPage(n);}catch(e){report(e);}finally{busy=false;if(!destroyed){root.removeAttribute('aria-busy');buttons.forEach((b,i)=>b.disabled=states[i]);}}};
 const button=(text,key,params,fn,disabled=false)=>{const b=el('button',text);b.type='button';bind(()=>b.setAttribute('aria-label',label(key,params?.())));b.disabled=disabled;b.onclick=fn;return b;};
 numbers.append(button('‹','pagination.previous',null,()=>go(page-1),page<=1));
 for(const n of pageWindow(page,count)){if(n==='…'){const gap=el('span','…','dsh-page-gap');gap.setAttribute('aria-hidden','true');numbers.append(gap);}else{const b=button('', 'pagination.page',()=>({page:number(n)}),()=>go(n),n===page);bind(()=>{b.textContent=number(n);});if(n===page)b.setAttribute('aria-current','page');numbers.append(b);}}
 numbers.append(button('›','pagination.next',null,()=>go(page+1),page>=count));
 const input=el('input',undefined,'dsh-page-input');input.type='number';input.value=String(page);input.min='1';input.max=String(count);input.step='1';input.dir='ltr';bind(()=>input.setAttribute('aria-label',label('pagination.jumpLabel')));
 const submit=()=>{if(destroyed)return;const n=Number(input.value);if(!input.value||!Number.isInteger(n)||n<1||n>count){const e=Error(fallback('pagination.invalid',{count}));e.message_descriptor={namespace:'platform.common',key:'pagination.invalid',params:{count},fallback:PAGINATION_MESSAGES['pagination.invalid']};report(e,()=>t('pagination.invalid',{count:number(count)}));return;}return go(n);};
 input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();submit();}};
 const before=el('span'),after=el('span'),marker='__DSH_PAGE_INPUT__';
 bind(()=>{let parts=t('pagination.jump',{input:marker}).split(marker);if(parts.length!==2)parts=fallback('pagination.jump',{input:marker}).split(marker);before.textContent=parts[0];after.textContent=parts[1];});
 const jumpButton=button('','pagination.go',null,submit);bind(()=>{jumpButton.textContent=t('pagination.go');});
 jump.append(before,input,after,jumpButton);controls.append(numbers,jump);root.append(controls,error);
 const unsubscribe=localization?.subscribeLocale?.(()=>{if(destroyed)return;for(const update of slots)update();if(errorText)error.textContent=errorText();});
 root.destroy=()=>{if(destroyed)return;destroyed=true;unsubscribe?.();slots.length=0;input.onkeydown=null;for(const b of root.querySelectorAll('button'))b.onclick=null;};
 return root;
}
