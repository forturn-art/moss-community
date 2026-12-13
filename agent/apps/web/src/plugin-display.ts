/** Shared tenant entry visibility; permission and execution remain server-owned. */
import {useEffect,useRef,useState} from 'react'
import {getToken,getAccount} from './auth'
export type DisplayFlag='sidebar'|'conversation'|'workbench'|'front'|'admin'
export const PLUGIN_DISPLAY_CHANGED='dsh:plugin-display-changed'
export function usePluginDisplay(){
 const [data,setData]=useState<Record<string,Record<DisplayFlag,boolean>>>({}),[error,setError]=useState(''),[ready,setReady]=useState(false);
 const serial=useRef(0),owner=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id]);
 useEffect(()=>{let alive=true;let controller:AbortController|null=null;const identity=owner();const load=async()=>{const n=++serial.current;controller?.abort();controller=new AbortController();if(owner()!==identity){setData({});setReady(false);setError('账号已变化，请重新进入');return}try{const response=await fetch('/api/v1/me/plugin-display',{headers:{Authorization:'Bearer '+getToken()},signal:controller.signal,cache:'no-store'});if(!response.ok)throw Error('入口显示配置读取失败，请刷新重试');const value=await response.json();if(alive&&n===serial.current&&owner()===identity){setData(value.flags||{});setReady(true);setError('')}}catch(e:any){if(alive&&n===serial.current&&e.name!=='AbortError'){setData({});setReady(false);setError(e.message)}}};void load();window.addEventListener(PLUGIN_DISPLAY_CHANGED,load);window.addEventListener('focus',load);window.addEventListener('storage',load);return()=>{alive=false;serial.current++;controller?.abort();window.removeEventListener(PLUGIN_DISPLAY_CHANGED,load);window.removeEventListener('focus',load);window.removeEventListener('storage',load)}},[]);
 return {ready,error,visible:(id:string,flag:DisplayFlag)=>ready&&data[id]?.[flag]!==false};
}
