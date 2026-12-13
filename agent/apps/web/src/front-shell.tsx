import {useShellMessages} from './localization/useShellMessages'
import type { ReactNode } from 'react'
import { useEffect, useState } from 'react'
import { PLUGIN_MARKET } from './remote-application-navigation'
import { BrandLogo } from './BrandLogo'
import { FrontReleaseNotes } from './version'
import type { AuthAccount } from './auth'
import { AVATAR_CHANGE_EVENT } from './personal-settings-ui'
import { navigationRoute, workspaceModeEntries, type VisibleNavigationEntry } from './navigation-contract'
import './front-shell.css'
import './front-plugin-density.css'

const paths:Record<string,ReactNode>={
 chat:<path d="M21 14a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z"/>,
 work:<><rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12a22 22 0 0 0 18 0M12 12v3"/></>,
 space:<path d="M20 20H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h5l3 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2Z"/>,
 bot:<><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4H9M2 12v4M22 12v4M9 13v2M15 13v2"/></>,
 plugins:<path d="M9 5.5a2.5 2.5 0 0 1 5 0V6h3a1 1 0 0 1 1 1v3h.5a2.5 2.5 0 0 1 0 5H18v3a1 1 0 0 1-1 1h-3v-.5a2.5 2.5 0 0 0-5 0v.5H6a1 1 0 0 1-1-1v-3h.5a2.5 2.5 0 0 0 0-5H5V7a1 1 0 0 1 1-1h3z"/>,
 admin:<><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 9v11"/></>,
}
function Glyph({name}:{name:string}){return <svg width="18" height="18" viewBox="0 0 24 24" preserveAspectRatio="xMidYMid meet" aria-hidden="true">{paths[name]}</svg>}
/** Presentation only. All destinations come from the current authorized navigation snapshot. */
export function FrontPrimaryRail({entries,settingsEntry,activeId,account,onNavigate,onAdmin,notifications,onOpenSettings}:{entries:VisibleNavigationEntry[];settingsEntry?:VisibleNavigationEntry;activeId:string|null;account:AuthAccount|null;onNavigate:(entry:VisibleNavigationEntry)=>void;onAdmin?:()=>void;notifications:ReactNode;onOpenSettings?:()=>void}){
 const text=useShellMessages()
 const find=(view:string)=>entries.find(e=>e.id===view&&navigationRoute(e))||entries.find(e=>navigationRoute(e)?.view===view)
 const bot=workspaceModeEntries(entries).find(m=>m.kind==='plugin'&&!['board','lib'].includes(m.entry.id))?.entry
 const targets=[['chat',text('nav.chat'),find('chat')],['work',text('nav.workbench'),find('board')],['space',text('nav.space'),find('lib')],['bot',text('nav.bots'),bot]] as const
 const market=PLUGIN_MARKET.href ? new URL(PLUGIN_MARKET.href) : null
 if (market) market.hash=new URLSearchParams({host:window.location.origin}).toString()
 const marketLabel=text('nav.pluginMarket')
 const settings=settingsEntry
 // 显示名与缩写统一：昵称优先 → 用户名 → 用户；缩写取首字符，与移动端一致（Ben 2026-11-08）
 const name=account?.name?.trim()||account?.username?.trim()||text('user.fallback')
 const initials=Array.from(name)[0]?.toLocaleUpperCase()||'U'
 // 自定义头像存本地；无头像时显示昵称/用户名缩写
 const avatarKey=(()=>{const t=typeof account?.tenant_id==='string'?account.tenant_id.trim():'';const a=typeof account?.id==='string'?account.id.trim():'';return t&&a?`dsh_avatar:v1:${encodeURIComponent(JSON.stringify([t,a]))}`:null})()
 const [avatar,setAvatar]=useState<string>(()=>{try{const v=avatarKey?localStorage.getItem(avatarKey)||'':'';return /^data:image\/(png|jpeg|webp);base64,/.test(v)?v:''}catch{return ''}})
 useEffect(()=>{
   const sync=()=>{try{const v=avatarKey?localStorage.getItem(avatarKey)||'':'';setAvatar(/^data:image\/(png|jpeg|webp);base64,/.test(v)?v:'')}catch{setAvatar('')}}
   sync()
   window.addEventListener(AVATAR_CHANGE_EVENT,sync)
   window.addEventListener('storage',sync)
   return ()=>{window.removeEventListener(AVATAR_CHANGE_EVENT,sync);window.removeEventListener('storage',sync)}
 },[avatarKey])
 return <nav className="front-primary-rail" aria-label={text('nav.main')}>
  <div className="front-rail-brand"><BrandLogo variant="icon" height={27}/></div>
  <div className="front-rail-pages">{targets.map(([key,label,entry])=><button type="button" key={key} disabled={!entry} aria-current={entry?.id===activeId?'page':undefined} title={entry?label:text('nav.unavailable',{label})} onClick={()=>entry&&onNavigate(entry)}><Glyph name={key}/><span>{label}</span></button>)}{market && <a href={market.href} referrerPolicy="no-referrer" title={marketLabel} aria-label={marketLabel}><Glyph name="plugins"/><span>{text('nav.marketRail')}</span></a>}</div>
  <div className="front-rail-bottom">
   {notifications}
   {onAdmin&&<button type="button" title={text('nav.toAdmin')} aria-label={text('nav.toAdmin')} onClick={onAdmin}><Glyph name="admin"/></button>}
   <button type="button" className="front-rail-account" disabled={!settings} title={text('nav.personalSettings',{name})} aria-label={text('nav.personalSettings',{name})} onClick={()=>{if(onOpenSettings)onOpenSettings();else if(settings)onNavigate(settings)}}><span className="front-account-avatar" style={avatar?{backgroundImage:`url("${avatar}")`,backgroundSize:'cover',backgroundPosition:'center',color:'transparent'}:undefined}>{avatar?'':initials}</span></button>
  </div>
 </nav>
}
export function FrontContextVersion(){return <div className="front-context-version"><FrontReleaseNotes/></div>}
