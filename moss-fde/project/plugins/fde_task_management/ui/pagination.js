// Generated from packages/dsh-ui/pagination.mjs. Do not edit; run node packages/dsh-ui/sync.mjs.
/** DSH public DOM pagination. Canonical source; see UI规范 §6.9. */
export function pageWindow(page,totalPages){
 const count=Math.max(1,Math.trunc(Number(totalPages)||1)),current=Math.min(count,Math.max(1,Math.trunc(Number(page)||1)));
 const start=Math.max(1,Math.min(current-3,count-6)),end=Math.min(count,start+6);
 const selected=[...new Set([1,...Array.from({length:end-start+1},(_,i)=>start+i),count])].sort((a,b)=>a-b),out=[];
 for(const n of selected){const last=out.at(-1);if(last&&n-last===2)out.push(last+1);else if(last&&n-last>2)out.push('…');out.push(n);}return out;
}
const css=`.dsh-pagination{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin:16px 0;font-family:inherit;font-size:12px;line-height:1.6;color:var(--ink-3,#68758a)}.dsh-pagination *{box-sizing:border-box}.dsh-pagination .dsh-page-controls,.dsh-pagination .dsh-page-numbers,.dsh-pagination .dsh-page-jump{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.dsh-pagination .dsh-page-controls{gap:16px}.dsh-pagination button{font:inherit;min-width:32px;height:32px;padding:4px 8px;border:1px solid var(--border,#e6eaf0);border-radius:7px;background:var(--card,#fff);color:var(--ink,#202b3d);cursor:pointer}.dsh-pagination button:disabled{opacity:.45;cursor:default}.dsh-pagination button[aria-current=page]{background:var(--accent,#4176e6);border-color:var(--accent,#4176e6);color:white;opacity:1}.dsh-pagination .dsh-page-input{font:inherit;width:54px;min-width:0;height:32px;padding:4px 6px;text-align:center;background:var(--card,#fff);color:var(--ink,#202b3d);border:1px solid var(--border,#e6eaf0);border-radius:7px;appearance:textfield}.dsh-page-input::-webkit-inner-spin-button{appearance:none}.dsh-pagination .dsh-page-jump{flex-wrap:nowrap}.dsh-pagination :focus-visible{outline:2px solid var(--accent,#4176e6);outline-offset:2px}.dsh-pagination .dsh-page-gap{padding:0 2px}.dsh-pagination .dsh-page-error{width:100%;color:var(--danger,#bf423b)}.dsh-pagination .dsh-page-error:empty{display:none}@media(max-width:650px){.dsh-pagination .dsh-page-controls{width:100%;gap:8px}.dsh-pagination .dsh-page-numbers{gap:4px}.dsh-pagination .dsh-page-jump{margin-left:auto}}`;
export function createPagination({total=0,page=1,pageSize=20,onPage,onError,position='bottom'}={}){
 const count=Math.max(1,Math.ceil(Math.max(0,Number(total)||0)/Math.max(1,Number(pageSize)||20)));page=Math.min(count,Math.max(1,Math.trunc(Number(page)||1)));
 const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
 const root=el('nav',undefined,'dsh-pagination'),top=position==='top',suffix=top?'（顶部）':'';root.setAttribute('aria-label',top?'结果顶部翻页':'结果底部翻页');
 root.append(el('style',css),el('span',top?`第 ${page} / ${count} 页 · 共 ${total} 条`:`共 ${total} 条 · 第 ${page} / ${count} 页`));
 const controls=el('div',undefined,'dsh-page-controls'),numbers=el('div',undefined,'dsh-page-numbers'),jump=el('div',undefined,'dsh-page-jump'),error=el('div',undefined,'dsh-page-error');error.setAttribute('role','alert');
 const report=e=>{if(onError)onError(e);else error.textContent=e.message||String(e);};let busy=false;
 const go=async n=>{if(busy||n===page)return;busy=true;error.textContent='';const buttons=[...root.querySelectorAll('button')],states=buttons.map(b=>b.disabled);buttons.forEach(b=>b.disabled=true);root.setAttribute('aria-busy','true');try{await onPage(n);}catch(e){report(e);}finally{busy=false;root.removeAttribute('aria-busy');buttons.forEach((b,i)=>b.disabled=states[i]);}};
 const button=(text,label,fn,disabled=false)=>{const b=el('button',text);b.type='button';b.setAttribute('aria-label',label+suffix);b.disabled=disabled;b.onclick=fn;return b;};
 numbers.append(button('‹','上一页',()=>go(page-1),page<=1));
 for(const n of pageWindow(page,count)){if(n==='…'){const gap=el('span','…','dsh-page-gap');gap.setAttribute('aria-hidden','true');numbers.append(gap);}else{const b=button(String(n),`第 ${n} 页`,()=>go(n),n===page);if(n===page)b.setAttribute('aria-current','page');numbers.append(b);}}
 numbers.append(button('›','下一页',()=>go(page+1),page>=count));
 const input=el('input',undefined,'dsh-page-input');input.type='number';input.value=String(page);input.min='1';input.max=String(count);input.step='1';input.setAttribute('aria-label','跳转页码'+suffix);
 const submit=()=>{const n=Number(input.value);if(!input.value||!Number.isInteger(n)||n<1||n>count){report(Error(`请输入 1–${count} 之间的整数页码`));return;}return go(n);};
 input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();submit();}};jump.append(el('span','前往'),input,el('span','页'),button('跳转','跳转',submit));controls.append(numbers,jump);root.append(controls,error);return root;
}
