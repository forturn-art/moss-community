import {table,pill,tabs} from './common.js';

const token=localStorage.getItem('dsh_token');
const $=id=>document.getElementById(id);
const status=$('status'), list=$('clients'), invitation=$('invitation'), instruction=$('instruction');
const root='/api/v1/platform-access';
let draft=null, latest=[];
function login(){window.top.location.replace('/login?return_to=/workspace/access');}
function note(message,error=false){status.setAttribute('role',error?'alert':'status');status.textContent=message;}
function el(tag,text){const n=document.createElement(tag);if(text)n.textContent=text;return n;}
function action(label,run){
 const b=el('button',label);b.type='button';
 b.onclick=async()=>{b.disabled=true;try{await run();}catch(e){note(e.message,true);}finally{b.disabled=false;}};
 return b;
}
async function call(url,body){
 if(!token){login();throw Error('请登录');}
 let r;
 try{r=await fetch(url,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(10000)});}
 catch{throw Error('暂未收到平台结果，请先刷新接入状态。');}
 if(r.status===401){login();throw Error('请登录');}
 const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'请求未完成');return data;
}
function inviteState(){
 if(!draft)return;
 const client=latest.find(x=>x.kind==='client'&&x.state==='approved'&&x.created>=draft.created-2&&
   x.client===draft.device&&x.tool.toLowerCase()===draft.tool.toLowerCase());
 const state=$('invitation-state'), finished=client||Date.now()/1000>=draft.expires;
 state.textContent=client?(latest.some(x=>x.kind==='conversation'&&x.parent_id===client.id&&x.state==='approved')?
   '工具已接入，对话已登记。':'工具已接入；等待工具登记对话。'):
   finished?'邀请已过期。若工具尚未接入，请重新生成。':'等待工具接入。邀请有效期十分钟，可刷新确认。';
 if(finished){instruction.value='';instruction.hidden=true;$('copy').hidden=true;$('instruction-label')?.setAttribute('hidden','');}
}
function revoke(item,parent){
 return action(parent?'撤销客户端':'撤销此对话',async()=>{
  const affected=latest.filter(x=>x.kind==='conversation'&&x.parent_id===item.id&&x.state==='approved').length;
  if(!window.confirm(parent?'撤销此客户端会影响 '+affected+' 个已登记对话；历史与任务保留。继续？':'仅撤销此对话，设备及其他对话仍可用。继续？'))return;
  await call(root+'/revoke',{id:item.id});await refresh();note('撤销已确认，历史记录保留。');
 });
}
let selectedId=null;
function renderClients(){
 const clients=latest.filter(x=>x.kind==='client');
 const term=$('search').value.toLowerCase();
 const shown=clients.filter(x=>($('show-history').checked||x.state==='approved')&&[x.display_name,x.tool].join(' ').toLowerCase().includes(term));
 if(!shown.length){selectedId=null;renderDetail();list.replaceChildren(el('p',clients.length?'没有符合筛选的设备。':'尚未接入设备。点击“接入开发工具”开始。'));return;}
 list.replaceChildren(table(['设备 / 工具','状态','登记对话','操作'],shown.map(item=>{
  const name=el('div');name.append(el('strong',item.display_name),el('small',item.tool));
  const dialogs=latest.filter(x=>x.kind==='conversation'&&x.parent_id===item.id&&x.state==='approved');
  return [name,pill(item.state==='approved'?'已接入':item.state==='revoked'?'已撤销':'已失效',item.state==='approved'?'good':''),dialogs.length,action('查看详情',async()=>{selectedId=item.id;renderDetail();})];
 })));
 if(!selectedId||!shown.some(x=>x.id===selectedId))selectedId=shown[0].id;
 renderDetail();
}
function renderDetail(){
 const pane=$('client-detail'),item=latest.find(x=>x.id===selectedId);if(!item){pane.replaceChildren(el('p','选择设备查看登记对话。'));return;}
 pane.replaceChildren(el('h2',item.display_name),el('p',item.tool+' · '+(item.state==='approved'?'已接入':'已失效')));
 if(item.state==='approved'){
  const label=el('label','显示名称'),input=el('input');input.value=item.display_name;input.maxLength=120;label.append(input);
  pane.append(label,action('保存名称',async()=>{const name=input.value.trim();if(!name)throw Error('名称不能为空');await call(root+'/rename',{id:item.id,name});await refresh();if(latest.find(x=>x.id===item.id)?.display_name!==name)throw Error('保存结果待核对，请刷新。');note('名称已保存并读回。');}));
 }
 const dialogs=latest.filter(x=>x.kind==='conversation'&&x.parent_id===item.id);
 pane.append(el('h3','登记对话'));
 if(!dialogs.length)pane.append(el('p','在该设备的工具里登记真实对话后会显示在这里。'));
 for(const child of dialogs){const row=el('div');row.className='mg-conversation';row.append(el('strong',child.conversation||child.client),el('p',child.state==='approved'?'已登记':'已撤销或失效'));if(child.state==='approved')row.append(revoke(child,false));pane.append(row);}
 pane.append(el('p','只有一个对话返回 401 时，先核对该对话凭据；其他正常对话无需重新接入。'));
 if(item.state==='approved')pane.append(revoke(item,true));
}
async function refresh(){
 const data=await call(root);latest=data.items;
 $('access-owner').textContent='当前账号：'+(data.username||'未取得')+' · 设备和对话分别显示实际登记状态。';
 const space=$('space-devices');space.hidden=data.can_view_space_devices!==true;
 if(!space.hidden&&space.open)void loadSpaceDevices();
 renderClients();inviteState();
}
$('search').oninput=renderClients;$('show-history').onchange=renderClients;
$('add-device').onclick=()=>{$('new-device').hidden=false;$('device').focus();};
$('cancel-device').onclick=()=>{$('new-device').hidden=true;};
const select=$('tool'), custom=$('custom');
async function loadSpaceDevices(){
 const target=$('space-device-list');target.replaceChildren(el('li','正在读取本空间设备…'));
 try{
  const data=await call(root+'/space-devices');
  const rows=data.items.filter(row=>row.state==='approved');
  target.replaceChildren(...(rows.length?rows.map(row=>el('li',row.display_name+' · '+row.tool+' · '+(row.owner||'账号不可用'))):[el('li','本空间没有已接入设备。')]));
 }catch(e){target.replaceChildren(el('li',e.message));}
}
$('space-devices').ontoggle=()=>{if($('space-devices').open)void loadSpaceDevices();};
select.onchange=()=>{$('custom-label').hidden=select.value!=='其他工具';custom.required=!$('custom-label').hidden;};
$('bind').onsubmit=async event=>{
 event.preventDefault();
 const device=$('device').value.trim(), tool=custom.required?custom.value.trim():select.value;
 if(!device||!tool){note('请填写实际工具和设备名称。',true);return;}
 $('invite').disabled=true;
 try{
  const guide=await call(root+'/guide'), data=await call(root+'/invitation',{});
  draft={expires:data.expires,created:data.expires-guide.expires_in_seconds,tool,device};
  instruction.value=['请将本设备的开发工具接入 Moss FDE，使用我的独立账号。',
    '服务地址：'+guide.origin,'先从运行本工具的设备访问接入说明（无需邀请或凭据）：'+guide.origin+root+'/guide',
    '若接入说明不可达，先核对该设备到本站的网络、DNS 和 HTTPS 证书。','接入标识：'+guide.scope,
    '工具：'+tool,'设备：'+device,'一次性邀请：'+data.invitation,
    '先生成本机 0600 客户端凭据文件，再用说明中的 begin 登记工具，并以 register 登记真实对话。每条对话单独保存 0600 凭据。超时先用同一客户端凭据查询；不要打印或复用旧平台凭据。'].join('\n');
  invitation.hidden=false;instruction.hidden=false;$('instruction-label').hidden=false;$('copy').hidden=false;inviteState();
 }catch(e){note(e.message,true);}finally{$('invite').disabled=false;}
};
$('copy').onclick=async()=>{
 if(!instruction.value)return;
 try{await navigator.clipboard.writeText(instruction.value);note('接入指引已复制。');}
 catch{instruction.focus();instruction.select();note('已选中接入指引，可手动复制。');}
};
$('refresh').onclick=async()=>{try{await refresh();note('接入状态已刷新。');}catch(e){note(e.message,true);}};
window.setInterval(inviteState,1000);
refresh().catch(e=>note(e.message,true));

tabs($('access-tabs'),[{id:'devices',label:'设备与对话',panel:$('device-panel')},{id:'instructions',label:'接入说明',panel:$('guide-panel')}]);
