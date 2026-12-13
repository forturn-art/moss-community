/** Public host capability for personal settings; credentials stay in host closures. */
import {createNotificationFeedback} from './notification-feedback'
import {isKnownPermission, permissionMessageKey, permLabel} from './perms'
import type {MessageDescriptor} from '../../../packages/dsh-ui/messages.mjs'
import {getAccount, getToken, setAuth, revokeSessionAndClearAuth} from './auth'
import {readUiPreference, writeUiPreference, applyUiTheme, type UiPreferenceName} from './ui-preferences'

type Request = (path: string, options?: RequestInit & {responseType?: string}) => Promise<any>
export type PersonalSettingsSlot = 'settings'|'memory'|'history'
export const MOBILE_LAYOUT_CHANGE_EVENT = 'dsh:mobile-layout-change'
export type PersonalSettingsSlots = (slot:PersonalSettingsSlot, container:HTMLElement)=>()=>void
export type PersonalSettingsTarget = {tab:'settings'|'memory';layer?:'writing_style'|'custom_instructions'|'auto'|'project_context';project_id?:string}
/** 自定义头像存浏览器本地，按账号隔离；存 base64 data URL，不新增服务端字段（Ben 2026-11-08）。 */
export const AVATAR_CHANGE_EVENT = 'dsh:avatar-change'
const AVATAR_MAX_BYTES = 512 * 1024
function avatarStorageKey(account:ReturnType<typeof getAccount>):string|null {
  const tenantId = typeof account?.tenant_id === 'string' ? account.tenant_id.trim() : ''
  const accountId = typeof account?.id === 'string' ? account.id.trim() : ''
  return tenantId && accountId ? `dsh_avatar:v1:${encodeURIComponent(JSON.stringify([tenantId, accountId]))}` : null
}
function readAvatar(account:ReturnType<typeof getAccount>):string {
  const key = avatarStorageKey(account)
  if (!key) return ''
  try {
    const value = localStorage.getItem(key) || ''
    return /^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/.test(value) ? value : ''
  } catch { return '' }
}
function writeAvatar(account:ReturnType<typeof getAccount>, value:string):{ok:true}|{ok:false;error:string} {
  const key = avatarStorageKey(account)
  if (!key) return {ok:false,error:'账号身份尚未就绪，头像未保存。'}
  try {
    if (value) {
      if (!/^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/.test(value)) return {ok:false,error:'图片格式不支持，仅支持 JPG / PNG / WebP。'}
      if (value.length > AVATAR_MAX_BYTES * 1.4) return {ok:false,error:'图片过大，请选择小于 500 KB 的图片。'}
      localStorage.setItem(key, value)
    } else localStorage.removeItem(key)
    try { window.dispatchEvent(new Event(AVATAR_CHANGE_EVENT)) } catch { /* best effort */ }
    return {ok:true}
  } catch { return {ok:false,error:'浏览器存储不可用，头像未保存。'} }
}
export function personalSettingsTarget(value:unknown):PersonalSettingsTarget|null {
  if(!value||typeof value!=='object')return null
  const {tab,layer,project_id}=value as Record<string,unknown>
  if(tab!=='settings'&&tab!=='memory'&&layer!=='writing_style'&&layer!=='custom_instructions'&&layer!=='auto'&&layer!=='project_context')return null
  if(layer==='writing_style')return {tab:'settings',layer}
  if(layer==='auto'||layer==='custom_instructions')return {tab:'memory',layer}
  if(layer==='project_context')return {tab:'memory',layer,...(typeof project_id==='string'&&/^[a-zA-Z0-9_-]{1,100}$/.test(project_id)?{project_id}:{})}
  return {tab:tab==='settings'?'settings':'memory'}
}
const bytes=(value:unknown):value is number=>typeof value==='number'&&Number.isSafeInteger(value)&&value>=0
export function createPersonalSettingsCapability({request,ensureCurrent,mountSlot,openPersonalSpace}: {request:Request;ensureCurrent:()=>void;mountSlot?:PersonalSettingsSlots;openPersonalSpace?:()=>void}) {
  const account=getAccount(),token=getToken()
  const permissionSignature=JSON.stringify(account?.permissions||[])
  const check=()=>{ensureCurrent();const live=getAccount();if(token!==getToken()||live?.id!==account?.id||live?.tenant_id!==account?.tenant_id)throw Error('账号已变化，请重新进入设置');if(JSON.stringify(live?.permissions||[])!==permissionSignature)throw Error('权限已变化，请重新进入设置')}
  const modelSnapshot=async()=>{
    check();if(JSON.stringify(getAccount()?.permissions||[])!==permissionSignature)throw Error('权限已变化，请重新进入设置')
    const snapshot=await request('/settings/model/available');check()
    if(JSON.stringify(getAccount()?.permissions||[])!==permissionSignature)throw Error('权限已变化，请重新进入设置')
    if(!Array.isArray(snapshot?.catalog))throw Error('模型目录返回不完整')
    return {...snapshot,catalog:snapshot.catalog.filter((item:any)=>typeof item?.id==='string'&&item.enabled!==false&&(!item.capabilities||item.capabilities.includes('chat'))),selected:readUiPreference(account,'conversation_model')}
  }
  const notify=createNotificationFeedback(account,check)
  const json=(method:string,value:unknown)=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(value)})
  return {
    version:1,
    async profile(){
      check();const result=await request('/auth/me');check()
      const permissions:string[]=result.permissions||[]
      const descriptors:MessageDescriptor[]=permissions.filter(isKnownPermission).map(key=>({
        namespace:'platform.admin',key:permissionMessageKey(key),params:{},fallback:permLabel(key),
      }))
      return {...result,permission_labels:descriptors.map(item=>item.fallback),permission_label_descriptors:descriptors}
    },
    /** 头像：本地读取与保存，不写入服务端资料。 */
    avatar(){check();return readAvatar(account)},
    saveAvatar(value:string){
      check()
      const result=writeAvatar(account,value)
      if(!result.ok)throw Error(result.error)
      return true
    },
    async saveProfile(value:{name:string;phone:string;email:string}){
      check();await request('/me/profile',json('PATCH',value));check()
      const me=await request('/auth/me');check()
      if((me.account_id||me.id)!==account?.id||me.tenant_id!==account?.tenant_id)throw Error('账号返回不一致')
      setAuth(token,{...me,id:me.account_id||me.id});return me
    },
    async changePassword(old_password:string,new_password:string){check();await request('/auth/change-password',json('POST',{old_password,new_password}));check();await revokeSessionAndClearAuth();window.location.reload()},
    async logout(){check();await revokeSessionAndClearAuth();window.location.reload()},
    preferences(){check();return {...Object.fromEntries(['font_size','chat_color','notification_popup','notification_sound'].map(name=>[name,readUiPreference(account,name as UiPreferenceName)])),theme:readUiPreference(account,'theme'),enter_behavior:readUiPreference(account,'enter_behavior'),composer_prediction:readUiPreference(account,'composer_prediction'),voice_cleanup:readUiPreference(account,'voice_cleanup'),mobile_off:localStorage.getItem('dsh_mobile_off')==='1'}},
    setPreference(name:string,value:string){
      check()
      if(name==='mobile_off'){
        if(value!=='0'&&value!=='1')throw Error('设置值无效')
        if(value==='1')localStorage.setItem('dsh_mobile_off','1');else localStorage.removeItem('dsh_mobile_off')
        window.dispatchEvent(new Event(MOBILE_LAYOUT_CHANGE_EVENT));return
      }
      if(!['theme','enter_behavior','voice_cleanup','composer_prediction','font_size','chat_color','notification_popup','notification_sound'].includes(name))throw Error('不支持该设置')
      const result=writeUiPreference(account,name as UiPreferenceName,value)
      if(!result.ok)throw Error(result.error)
      if(name==='theme')applyUiTheme(document.documentElement,value as 'light'|'dark')
    },
    clearNotifications(){notify.clear()},
    testNotification(){check();return notify({id:`preview:${Date.now()}`,title:'这是一条测试提醒，不会发送消息或更改未读状态。'})},
    async models(){return modelSnapshot()},
    async selectModel(id:string){
      if(typeof id!=='string')throw Error('模型选择无效')
      const snapshot=await modelSnapshot()
      if(snapshot.model_selection_supported!==true)throw Error('当前运行环境尚不支持模型选择')
      if(id&&!snapshot.catalog.some((item:any)=>item.id===id))throw Error('所选模型不可用，请刷新后重试')
      check();const saved=writeUiPreference(account,'conversation_model',id)
      if(!saved.ok)throw Error(saved.error)
      return readUiPreference(account,'conversation_model')
    },
    async usage(){check();const result=await request('/me/compute-usage');check();return result},
    ...(mountSlot ? {
      mountSlot(slot:PersonalSettingsSlot,container:HTMLElement){
        check()
        if(slot!=='settings'&&slot!=='memory'&&slot!=='history')throw Error('不支持的个人设置页面')
        return mountSlot(slot,container)
      },
      async storageCapacity(){
        check()
        const read=async(action:'usage'|'policy')=>{
          const response=await request('/hosted-plugins/resource-library/query',json('POST',{action}))
          check();if(response?.ok!==true)throw Error('容量读取失败')
          return response.result
        }
        const [usage,policy]=await Promise.all([read('usage'),read('policy')])
        check()
        const usedBytes=usage?.usage?.size_bytes,limitBytes=policy?.policy?.size_limit_bytes
        if(!bytes(usedBytes)||!(limitBytes===null||bytes(limitBytes)&&limitBytes>0)||
          (usage?.policy_version||policy?.policy_version)&&usage?.policy_version!==policy?.policy_version)throw Error('容量数据未核实')
        const groups=usage.ledger_breakdown
        const breakdown=Array.isArray(groups)&&groups.every(group=>bytes(group?.size_bytes)&&typeof group.provider_id==='string'&&typeof group.purpose==='string')
          ?groups.map(({provider_id,purpose,size_bytes})=>({provider_id,purpose,size_bytes})):null
        // 临时占用随台账返回；缺失时保持 null，不填 0（Ben 2026-11-08）
        const temporaryBytes=bytes(usage?.usage?.temporary_bytes)?usage.usage.temporary_bytes:null
        // 真实磁盘剩余：与平台配额分开，避免把配额当可用空间（Ben 2026-11-08）
        let disk=null
        try{const value=await request('/me/disk-capacity');check();disk=value&&typeof value.totalBytes==='number'?value:null}catch{disk=null}
        return {usedBytes,limitBytes,availableBytes:limitBytes===null?null:Math.max(0,limitBytes-usedBytes),breakdown,temporaryBytes,disk}
      },
    }:{}),
    ...(openPersonalSpace ? {openPersonalSpace(){check();openPersonalSpace()}}:{}),
    async updates(){check();const result=await request('/me/release-notes');check();return result},
    openNotifications(){check();const target=document.getElementById('global-notifications');if(!target)throw Error('全局通知入口暂不可用');const detail={handled:false};window.dispatchEvent(new CustomEvent('dsh:notifications:open',{detail}));if(!detail.handled)throw Error('通知正在加载，请稍后重试')},
    async conversationUsage(){
      check()
      const result=await request('/conversations/page?management=true&category=all&limit=1')
      check()
      const summary=result&&result.summary
      if(!summary||typeof summary.count!=='number'||typeof summary.size_bytes!=='number')throw Error('会话记录用量读取失败')
      return {count:summary.count,sizeBytes:summary.size_bytes}
    },
    openConversationSettings(){check();window.dispatchEvent(new CustomEvent('dsh:dialogue-management',{detail:{tab:'settings'}}))},
  }
}
