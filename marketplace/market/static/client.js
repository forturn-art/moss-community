import {readHostMarket} from './install-state.js';
export {uid} from './install-state.js';

let customerHost = '';
export function setCustomerHost(origin){
 customerHost=origin||'';
}

export const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const stateLabels={draft:'草稿',checking:'检查中',pending:'待审核',published:'已发布',returned:'已退回',withdrawn:'已撤回'};
export const checkLabels={not_checked:'未检查',checking:'检查中',passed:'通过',failed:'失败',incomplete:'未能完成',first_check:'首检有效',running:'复测进行中',interrupted:'复测中断',cancelled:'复测已取消',check_required:'需重新检查',stale:'证据已失效'};
export const csrf=()=>decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith('csrftoken='))?.split('=').slice(1).join('=')||'');
export async function api(path,method='GET',value){
 const headers={};let body;if(value instanceof FormData)body=value;else if(value!==undefined){headers['Content-Type']='application/json';body=JSON.stringify(value)}
 if(method!=='GET')headers['X-CSRFToken']=csrf();
 if(method==='GET' && /^(catalog(?:\?|$)|items\/)/.test(path) && customerHost){
  const context=await readHostMarket(customerHost,{customerScope:'browse'});
  if(context.states?.proof)headers['X-App-Market-Customer']=context.states.proof;
 }
 let response;try{response=await fetch('/api/v1/'+path,{method,headers,body,credentials:'same-origin'})}catch{throw Object.assign(new Error('连接未能完成，请保留输入并读取当前状态后重试。'),{network:true})}
 let data;try{data=await response.json()}catch{throw new Error(response.status===403?'会话或安全校验已失效，请刷新页面后登录；当前输入仍保留。':'服务暂未返回有效结果，请保留输入并刷新状态。')}
 if(!response.ok||data.ok!==true)throw Object.assign(new Error(data.error?.message||'操作未完成'),{fields:data.error?.fields||{},code:data.error?.code,status:response.status,detail:data.error});return data.result;
}
export function notify(message,error=false){const el=document.querySelector('#notice');el.textContent=message;el.hidden=false;el.className=error?'error':'';clearTimeout(notify.timer);notify.timer=setTimeout(()=>el.hidden=true,6000)}
export function fieldErrors(error){
 document.querySelectorAll('[data-error]').forEach(e=>e.textContent='');
 document.querySelectorAll('[aria-invalid]').forEach(e=>e.removeAttribute('aria-invalid'));
 for(const [field,message] of Object.entries(error.fields||{})){const selector=field==='id'?'item_id':field.replace(/^role\./,'');const input=document.querySelector(`[name="${CSS.escape(selector)}"]`);if(input){input.setAttribute('aria-invalid','true');const el=input.closest('label')?.querySelector('[data-error]');if(el)el.textContent=message}}
 document.querySelector('[aria-invalid="true"]')?.focus();notify(error.message,true);
}
// Clear only the edited control; keep other server validation messages visible.
document.addEventListener('input',event=>{const input=event.target;if(!(input instanceof HTMLElement)||!input.hasAttribute('aria-invalid'))return;input.removeAttribute('aria-invalid');const error=input.closest('label')?.querySelector('[data-error]');if(error)error.textContent=''});
export const lines=v=>String(v||'').split(/[,，\n]/).map(x=>x.trim()).filter(Boolean);
export const date=v=>new Date(v).toLocaleString('zh-CN',{hour12:false});
export const tag=v=>`<span class="tag">${esc(v)}</span>`;
export const empty=t=>`<div class="empty"><p>${esc(t)}</p></div>`;
export function busy(button,operation){if(button.disabled)return;button.disabled=true;button.setAttribute('aria-busy','true');return operation().catch(fieldErrors).finally(()=>{button.disabled=false;button.removeAttribute('aria-busy')})}

