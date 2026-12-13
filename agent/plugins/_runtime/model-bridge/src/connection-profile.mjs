/** Host-owned, versioned transport settings. No arbitrary headers or scripts. */
import {BridgeError} from './errors.mjs';
import http from 'node:http';
import https from 'node:https';
import {Readable} from 'node:stream';
const invalid=()=>{throw new BridgeError(400,'INVALID_CONNECTION','Invalid model connection options.');};
export function connectionProfile(value,provider){
 if(value===undefined||value===null)return undefined;
 if(provider!=='openai-compatible'||typeof value!=='object'||Array.isArray(value)||Object.keys(value).some(k=>!['profile','auth','host','allow_private_http','thinking'].includes(k)))invalid();
 const result={profile:'standard',auth:'bearer',host:'',allow_private_http:false,thinking:'inherit',...value};
 if(!['standard','gateway-v1'].includes(result.profile)||!['bearer','raw'].includes(result.auth)||!['inherit','omit','enabled','disabled'].includes(result.thinking)||typeof result.allow_private_http!=='boolean'||typeof result.host!=='string')invalid();
 if(result.host){let host;try{host=new URL('http://'+result.host);}catch{invalid();}
  if(!/^[A-Za-z0-9.\-\[\]:]+$/.test(result.host)||!host.hostname||host.username||host.password||host.pathname!=='/'||host.search||host.hash||host.port==='0')invalid();
 }
 return Object.freeze(result);
}
export function connectionEndpoint(base,profile){
 let url;try{url=new URL(base);}catch{invalid();}
 const parts=url.hostname.split('.');
 const privateIp=parts.length===4&&parts.every(p=>/^\d+$/.test(p)&&+p<=255)&&(parts[0]==='10'||parts[0]==='172'&&+parts[1]>=16&&+parts[1]<=31||parts[0]==='192'&&parts[1]==='168');
 if(typeof base!=='string'||/\s/.test(base)||!['https:','http:'].includes(url.protocol)||url.username||url.password||url.search||url.hash||url.protocol==='http:'&&!['localhost','127.0.0.1','[::1]'].includes(url.hostname)&&!(profile?.allow_private_http&&privateIp))invalid();
 return url;
}
export function connectionHeaders(key,profile){
 return {'content-type':'application/json',authorization:profile?.auth==='raw'?key:`Bearer ${key}`,...profile?.host?{host:profile.host}:{}};
}
export function connectionFetch(url,options,profile){
 if(!profile?.host)return fetch(url,options);
 // Node fetch can discard a user-supplied Host. Native HTTP preserves the
 // explicit virtual host while the URL remains the actual TCP/TLS destination.
 return new Promise((resolve,reject)=>{
  const protocol=new URL(url).protocol==='https:'?https:http;
  const request=protocol.request(url,{method:options.method,headers:options.headers,signal:options.signal},response=>{
   const headers=new Headers();for(const [name,value]of Object.entries(response.headers))if(value!==undefined)headers.set(name,Array.isArray(value)?value.join(', '):value);
   try{
    const empty=[204,205,304].includes(response.statusCode);
    if(empty)response.resume();
    resolve(new Response(empty?null:Readable.toWeb(response),{status:response.statusCode,headers}));
   }catch(error){response.destroy();reject(error);}
  });
  request.once('error',reject);request.end(options.body);
 });
}
export function connectionRequest(body,profile){
 if(!profile)return body;
 const value={...body};
 if(profile.thinking==='omit'){
  if(value.reasoning_effort!==undefined)throw new BridgeError(400,'UNSUPPORTED_OPTION','The selected connection does not send thinking parameters.','reasoning_effort');
  return value;
 }
 // Explicit request policy wins over a connection default.
 const mode=value.reasoning_effort!==undefined?(['off','none'].includes(value.reasoning_effort)?'disabled':'enabled'):profile.thinking;
 if(mode==='enabled'||mode==='disabled')value.thinking={type:mode};
 if(mode==='disabled')delete value.reasoning_effort;
 return value;
}
