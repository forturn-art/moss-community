const bridgePath='/api/v1/plugin-governance/cordis/market-packages/state-bridge';

export function uid(){
  if(crypto.randomUUID) return crypto.randomUUID();
  const bytes=crypto.getRandomValues(new Uint8Array(16));
  bytes[6]=(bytes[6]&15)|64;
  bytes[8]=(bytes[8]&63)|128;
  const hex=Array.from(bytes,byte=>byte.toString(16).padStart(2,'0')).join('');
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
}

export function readInstallStates(host, plugins) {
  if(!plugins.length) return Promise.resolve({status:'unavailable'});
  return readHostMarket(host,{plugins:[...new Set(plugins)]});
}

export function readHostMarket(host, payload) {
  if(!host) return Promise.resolve({status:'unavailable'});
  const origin=new URL(host).origin;
  return new Promise(resolve=>{
    const frame=document.createElement('iframe');
    frame.hidden=true;
    frame.title='主站插件装配状态';
    frame.referrerPolicy='no-referrer';
    const requestId=uid();
    const finish=result=>{
      clearTimeout(timer);
      window.removeEventListener('message',receive);
      frame.remove();
      resolve(result);
    };
    const receive=event=>{
      if(event.origin!==origin || event.source!==frame.contentWindow) return;
      if(event.data?.type==='market-install-state-ready'){
        frame.contentWindow.postMessage({type:'market-install-state',id:requestId,...payload},origin);
      }else if(event.data?.type==='market-install-state-result' && event.data.id===requestId){
        finish(event.data);
      }
    };
    const timer=setTimeout(()=>finish({status:'unavailable'}),2500);
    window.addEventListener('message',receive);
    frame.src=new URL(bridgePath,origin).href;
    document.body.append(frame);
  });
}

export function installAction(readback, plugin, release, defaultLabel) {
  if(readback.status==='sign_in') return {label:'登录主站查看'};
  if(readback.status==='forbidden') return {label:'需主站管理员操作',disabled:true};
  if(readback.status!=='ready') return {label:'前往主站查看'};
  const current=readback.states?.[plugin];
  if(!current) return {label:defaultLabel};
  if(current.source==='builtin'){
    if(current.transfer?.release_id===release.id && current.transfer.sha256===release.sha256)
      return {label:'转由市场管理'};
    return {label:'已安装',disabled:true};
  }
  if(current.sha256===release.sha256) return {label:'已安装',disabled:true};
  if(current.version===release.version) return {label:'已安装 · 工件不同',disabled:true};
  return {label:'查看版本切换'};
}
