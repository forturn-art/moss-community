import { useEffect, useRef, type CSSProperties, type ReactNode, type HTMLAttributes, type ButtonHTMLAttributes } from 'react'
import './assets.css'
import {useUiMessages} from './localization.tsx'

export type AssetLayout = 'cards' | 'list'
export function AssetNavToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  const t=useUiMessages()
  return <button className="asset-nav-toggle" aria-label={t(open?'asset.navClose':'asset.navOpen')} aria-expanded={open} onClick={onToggle}><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">{open ? <path d="m6 6 12 12M6 18 18 6"/> : <path d="M4 6h16M4 12h16M4 18h16"/>}</svg></button>
}
/** Public icon catalogue: persistent keys, one visual style for all consumers. */
export const ASSET_ICON_GROUPS = [
  { label: '通用', icons: [{ id: 'box', label: '能力' }, { id: 'layers', label: '分层' }, { id: 'sparkle', label: '智能' }, { id: 'user', label: '用户' }, { id: 'briefcase', label: '工作' }, { id: 'calendar', label: '日期' }, { id: 'bell', label: '提醒' }, { id: 'check-circle', label: '完成' }, { id: 'flag', label: '标记' }, { id: 'users', label: '团队' }, { id: 'building', label: '机构' }, { id: 'clock', label: '时限' }, { id: 'list-checks', label: '待办' }, { id: 'tag', label: '标签' }, { id: 'pin', label: '置顶' }, { id: 'bookmark', label: '收藏' }, { id: 'history', label: '历史' }] },
  { label: '资料与数据', icons: [{ id: 'file', label: '文档' }, { id: 'folder', label: '资料' }, { id: 'archive', label: '归档' }, { id: 'book', label: '知识' }, { id: 'search', label: '检索' }, { id: 'database', label: '数据' }, { id: 'chart', label: '统计' }, { id: 'table', label: '数据表' }, { id: 'import', label: '数据导入' }, { id: 'compare', label: '数据比对' }, { id: 'document-check', label: '文书核对' }, { id: 'export', label: '数据导出' }, { id: 'filter', label: '筛选' }, { id: 'broom', label: '数据清洗' }, { id: 'copy', label: '查重' }, { id: 'data-check', label: '数据校验' }, { id: 'merge', label: '数据合并' }, { id: 'file-text', label: '文本提取' }, { id: 'pie-chart', label: '占比分析' }] },
  { label: '行业与办公', icons: [{ id: 'hospital', label: '医疗机构' }, { id: 'medicine', label: '药品' }, { id: 'stethoscope', label: '诊疗' }, { id: 'heart', label: '健康' }, { id: 'scale', label: '法规' }, { id: 'clipboard', label: '清单' }, { id: 'receipt', label: '费用' }, { id: 'calculator', label: '计算' }, { id: 'map', label: '地区' }, { id: 'scan', label: '识别' }, { id: 'insurance', label: '保障' }, { id: 'medical-transfer', label: '转移' }, { id: 'settlement', label: '结算' }, { id: 'gavel', label: '裁决' }, { id: 'review', label: '人工复核' }, { id: 'issue', label: '疑点标记' }, { id: 'id-card', label: '身份核验' }, { id: 'certificate', label: '证照' }] },
  { label: '沟通与自动化', icons: [{ id: 'message', label: '对话' }, { id: 'send', label: '发送' }, { id: 'mic', label: '语音' }, { id: 'bot', label: '机器人' }, { id: 'zap', label: '自动化' }, { id: 'workflow', label: '接线' }, { id: 'plug', label: '插件' }, { id: 'globe', label: '网站' }, { id: 'link', label: '链接' }, { id: 'mail', label: '邮件' }, { id: 'paperclip', label: '附件' }, { id: 'webhook', label: '事件触发' }, { id: 'repeat', label: '定时循环' }, { id: 'route', label: '分支流转' }, { id: 'languages', label: '翻译' }, { id: 'headphones', label: '人工客服' }] },
  { label: '开发与运维', icons: [{ id: 'settings', label: '配置' }, { id: 'code', label: '开发' }, { id: 'terminal', label: '诊断' }, { id: 'flask', label: '测试' }, { id: 'shield', label: '保障' }, { id: 'wrench', label: '维护' }, { id: 'server', label: '服务' }, { id: 'backup', label: '备份' }, { id: 'audit', label: '审计' }, { id: 'release', label: '发布' }, { id: 'key', label: '权限凭据' }, { id: 'activity', label: '运行监测' }, { id: 'restore', label: '恢复' }, { id: 'rollback', label: '回滚' }, { id: 'alert', label: '告警' }, { id: 'log', label: '运行日志' }, { id: 'lock', label: '访问锁定' }, { id: 'bug', label: '缺陷' }, { id: 'cloud', label: '云端' }, { id: 'network', label: '网络拓扑' }] },
] as const
export const ASSET_ICON_OPTIONS = ASSET_ICON_GROUPS.flatMap(({ icons }) => [...icons] as ReadonlyArray<{ id: string; label: string }>)
const ASSET_ICON_PATHS: Record<string, ReactNode> = {
    database: <><ellipse cx="12" cy="5" rx="7" ry="3"/><path d="M5 5v14c0 4 14 4 14 0V5M5 12c0 4 14 4 14 0"/></>,
    layers: <><path d="m3 7 9-4 9 4-9 4-9-4Zm0 5 9 4 9-4M3 17l9 4 9-4"/></>,
    file: <><path d="M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h6"/></>,
    zap: <path d="m13 2-9 12h7l-1 8 10-13h-8l1-7Z"/>,
    mic: (<><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4M8 22h8"/></>),
    shield: <><path d="m12 3 8 3v5c0 5-4 8-8 10-4-2-8-5-8-10V6z"/><path d="m8 12 3 3 5-6"/></>,
    message: <path d="M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 3V6a2 2 0 0 1 2-2Z"/>,
    sparkle: <><path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Z"/></>,
    user: <><circle cx="12" cy="8" r="4"/><path d="M4 21v-2c0-7 16-7 16 0v2"/></>,
    book: <><path d="M12 5C8 2 5 3 3 4v15c3-1 6-1 9 1 3-2 6-2 9-1V4c-2-1-5-2-9 1ZM12 5v15"/></>,
    search: <><circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6"/></>,
    send: <><path d="m3 3 18 9-18 9 4-9-4-9ZM7 12h14"/></>,
    hospital: <><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M12 6v6M9 9h6M9 21v-5h6v5"/></>,
    medicine: <><rect x="4" y="7" width="16" height="10" rx="5" transform="rotate(-45 12 12)"/><path d="m8.5 8.5 7 7"/></>,
    stethoscope: <><path d="M5 3v5a5 5 0 0 0 10 0V3M5 4H3M15 4h2M10 13v3a5 5 0 0 0 10 0v-2"/><circle cx="20" cy="11" r="2"/></>,
    scale: <><path d="M12 3v18M5 21h14M4 7h16M6 7l-3 7h6L6 7Zm12 0-3 7h6l-3-7Z"/></>,
    clipboard: <><rect x="5" y="5" width="14" height="16" rx="2"/><rect x="9" y="3" width="6" height="4" rx="1"/><path d="M9 12h6M9 16h4"/></>,
    chart: <><path d="M4 3v17h17M8 16v-5M12 16V7M16 16V4"/></>,
    workflow: <><rect x="9" y="3" width="6" height="5" rx="1"/><rect x="3" y="16" width="6" height="5" rx="1"/><rect x="15" y="16" width="6" height="5" rx="1"/><path d="M12 8v4M6 16v-4h12v4"/></>,
    bot: <><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4M10 4h2M2 12v4M22 12v4M9 16h6"/><path d="M9 12h.01M15 12h.01"/></>,
    plug: <><path d="M8 3v5M16 3v5M6 8h12v3a6 6 0 0 1-12 0V8ZM12 17v4"/></>,
    settings: <><path d="M4 7h5m5 0h6M4 17h10m5 0h1"/><circle cx="11.5" cy="7" r="2.5"/><circle cx="16.5" cy="17" r="2.5"/></>,
    globe: <><circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/></>,
    folder: <path d="M3 7V5h7l2 3h9v12H3V7Z"/>,
    archive: <><rect x="3" y="3" width="18" height="5" rx="1"/><path d="M5 8v13h14V8M9 12h6"/></>,
    calendar: <><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18M7 14h2M15 14h2M7 17h2"/></>,
    calculator: <><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 7h8M8 11h1M15 11h1M8 15h1M15 15h1M8 18h1M15 18h1"/></>,
    bell: <><path d="M6 10a6 6 0 0 1 12 0v5l3 3H3l3-3v-5M10 21h4M12 2v2"/></>,
    scan: <><path d="M3 8V3h5M16 3h5v5M21 16v5h-5M8 21H3v-5M7 9h10M7 12h10M7 15h6"/></>,
    briefcase: <><rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V3h8v4M3 12h18M10 12v3h4v-3"/></>,
    receipt: <><path d="M5 3h14v18l-3-2-4 2-4-2-3 2V3ZM8 7h8M8 11h8M8 15h5"/></>,
    map: <><path d="m3 5 6-2 6 2 6-2v16l-6 2-6-2-6 2V5ZM9 3v16M15 5v16"/></>,
    code: <><path d="m8 6-6 6 6 6M16 6l6 6-6 6M14 3l-4 18"/></>,
    terminal: <><rect x="3" y="4" width="18" height="16" rx="2"/><path d="m6 8 4 4-4 4M13 16h5"/></>,
    flask: <><path d="M9 3h6M10 3v7l-6 9a1.3 1.3 0 0 0 1 2h14a1.3 1.3 0 0 0 1-2l-6-9V3M7 15h10"/></>,
    heart: <path d="M12 21 4 13a5.7 5.7 0 0 1 8-8 5.7 5.7 0 0 1 8 8l-8 8Z"/>,
    'check-circle': <><circle cx="12" cy="12" r="9"/><path d="m8 12 2.5 2.5 5-5"/></>,
    flag: <path d="M5 21V4m0 1c5-5 9 4 14 0v10c-5 4-9-5-14 0"/>,
    table: <><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M3 14.5h18M10 9v11"/></>,
    import: <path d="M12 3v11m-4-4 4 4 4-4M4 13v7h16v-7"/>,
    compare: <path d="M4 7h15m-4-4 4 4-4 4m5 6H5m4-4-4 4 4 4"/>,
    'document-check': <path d="M6 3h8l4 4v14H6zM14 3v5h4M9 14l2 2 4-4"/>,
    wrench: <path d="M21 7a5 5 0 0 1-6.6 4.7l-8.3 8.4a2 2 0 0 1-2.8-2.8l8.4-8.3A5 5 0 0 1 17 2.3l-3 3 1 3 3 1 3-3z"/>,
    server: <><rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.1M7 16.5h.1M11 7.5h6M11 16.5h6"/></>,
    backup: <><ellipse cx="10" cy="5.5" rx="6.5" ry="2.5"/><path d="M3.5 5.5V16c0 1.6 3 2.5 6.5 2.5m-6.5-7c0 1.5 3 2.5 6.5 2.5m6.5-8.5v4M17 21v-8m-3 3 3-3 3 3"/></>,
    audit: <><path d="M6 3h8l4 4v4M14 3v5h4M6 3v18h5M9 10h4M9 14h2"/><circle cx="16" cy="16" r="3.5"/><path d="m18.5 18.5 2.5 2.5"/></>,
    release: <><path d="M3 14h4l2 3h6l2-3h4v6H3zM12 12V3m-4 4 4-4 4 4"/></>,
    key: <><circle cx="8" cy="9" r="4"/><path d="m11 12 8 8m-4-4 2-2m0 4 2-2"/></>,
    activity: <path d="M3 12h4l2.5-6 4 12 2.5-6h5"/>,
    users: <><circle cx="9" cy="7" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2m1-16a3 3 0 0 1 0 6m1 3a5 5 0 0 1 4 5v2"/></>,
    building: <path d="M4 21h16M6 21V4h12v17m-9-13h1m4 0h1m-6 4h1m4 0h1m-5 9v-5h4v5"/>,
    clock: <><circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/></>,
    'list-checks': <path d="m3 6 2 2 3-4m-5 8 2 2 3-4m-5 8 2 2 3-4M11 7h10m-10 6h10m-10 6h10"/>,
    tag: <><path d="M3 4h8l10 10-7 7L3 10Z"/><circle cx="7" cy="8" r="1"/></>,
    pin: <path d="m13 3 8 8-4 1-3 5-7-7 5-3 1-4ZM10 14l-7 7"/>,
    bookmark: <path d="M6 4h12v17l-6-4-6 4V4Z"/>,
    history: <path d="M4 11a8.5 8.5 0 1 1 2 7M4 5v6h6m2-4v5l3 2"/>,
    export: <path d="M12 15V3m-4 4 4-4 4 4M4 13v7h16v-7"/>,
    filter: <path d="M3 4h18l-7 8v6l-4 2v-8Z"/>,
    broom: <path d="m14 10 6-7m-9 7 4 4-5 7H3l4-9 4-2Zm-5 7 4 4m-2-6 4 3"/>,
    copy: <><rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 5V4a1 1 0 0 0-1-1H5a2 2 0 0 0-2 2v10a1 1 0 0 0 1 1h1"/></>,
    'data-check': <><ellipse cx="9" cy="5" rx="6" ry="2.5"/><path d="M3 5v13c0 1.4 2.7 2.5 6 2.5m-6-9c0 1.4 2.7 2.5 6 2.5m6-9v5m-3 7 3 3 6-7"/></>,
    merge: <path d="M3 5h4l9 7h5m-4-4 4 4-4 4M3 19h4l9-7"/>,
    'file-text': <path d="M3 5h18v14H3zM6 8h12M6 11h12M6 14h7M6 17h9"/>,
    'pie-chart': <path d="M11 3a9 9 0 1 0 10 10H11V3Zm3 0v7h7a9 9 0 0 0-7-7Z"/>,
    insurance: <><path d="m12 3 8 3v5c0 5-4 8-8 10-4-2-8-5-8-10V6zM12 8v8m-4-4h8"/></>,
    'medical-transfer': <><path d="M9 3H3v6m0-6 5 5m7 13h6v-6m0 6-5-5"/><path d="M12 8v8m-4-4h8"/></>,
    settlement: <><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 9h18m-9 5 2 2 4-4M6 15h2"/></>,
    gavel: <path d="m8 5 3-3 7 7-3 3-7-7Zm2 2-5 5 3 3 5-5m1 2 6 6M3 21h12"/>,
    review: <><path d="M10 14H4l-2 2V4h14v5m-10-1h6m-6 3h3"/><circle cx="16.5" cy="14.5" r="3.5"/><path d="M11 22c0-5 11-5 11 0"/></>,
    issue: <path d="M12 3 2 12l10 9 10-9-10-9Zm0 5v5m0 3h.01"/>,
    'id-card': <><rect x="2.5" y="5" width="19" height="14" rx="2"/><circle cx="8" cy="10" r="2"/><path d="M4.5 16c0-3 7-3 7 0M14 10h4m-4 4h4"/></>,
    certificate: <><path d="M11 18H3V4h18v8M7 8h10m-10 4h4m4 5v5l2-1.5 2 1.5v-5"/><circle cx="17" cy="15" r="3"/></>,
    link: <path d="m10 8 3-3a4 4 0 0 1 6 6l-3 3m-2 2-3 3a4 4 0 0 1-6-6l3-3m1 5 6-6"/>,
    mail: <><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></>,
    paperclip: <path d="m9 14 6-6a2.2 2.2 0 0 1 3 3l-8 8a4.2 4.2 0 0 1-6-6l9-9a5 5 0 0 1 7 7l-9 9"/>,
    webhook: <><circle cx="12" cy="4" r="2"/><circle cx="5" cy="18" r="2"/><circle cx="19" cy="18" r="2"/><path d="M10 6a5 5 0 0 0-3 7m9-6a5 5 0 0 1 2 5M7 19a5 5 0 0 0 8 0M11 10l-4 7m6-7 4 7"/></>,
    repeat: <path d="M5 9h14l-3-3m3 3-3 3m3 3H5l3 3m-3-3 3-3M4 9v3m16 3v-3"/>,
    route: <path d="M3 12h5l5-6h8m-3-3 3 3-3 3M8 12l5 6h8m-3-3 3 3-3 3"/>,
    languages: <path d="M3 6h10M8 3v3m3 0c0 6-4 8-8 10m2-7c1 3 3 5 6 6m2 6 4-10 4 10m-6.5-3h5"/>,
    headphones: <><path d="M4 13v-1a8 8 0 0 1 16 0v1m0 4v1a3 3 0 0 1-3 3h-3"/><rect x="3" y="12" width="4" height="6" rx="2"/><rect x="17" y="12" width="4" height="6" rx="2"/></>,
    restore: <><ellipse cx="10" cy="5" rx="6" ry="2.5"/><path d="M4 5v13c0 1.4 2.7 2.5 6 2.5m-6-9c0 1.4 2.7 2.5 6 2.5m6-9v5m2 2v8m-3-3 3 3 3-3"/></>,
    rollback: <path d="M9 5 4 10l5 5m-5-5h10a6 6 0 0 1 6 6v3"/>,
    alert: <path d="m12 3 10 17H2L12 3Zm0 6v5m0 3h.01"/>,
    log: <path d="M5 4h14v16H5zM8 8h.01M11 8h5m-8 4h.01m3 0h5m-8 4h.01m3 0h5"/>,
    lock: <><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/></>,
    bug: <><rect x="7" y="6" width="10" height="15" rx="5"/><path d="m10 6-2-3m6 3 2-3M3 9l4 2m-4 3h4m-3 5 4-2m13-8-4 2m4 3h-4m3 5-4-2m-4-6v9"/></>,
    cloud: <path d="M6 18a4 4 0 0 1-.5-8 6.5 6.5 0 0 1 12.4 1.5A3.3 3.3 0 1 1 19 18H6Z"/>,
    network: <><circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="18" r="2.5"/><circle cx="19" cy="18" r="2.5"/><path d="m11 7-5 8m7-8 5 8m-10 3h8"/></>,
    box: <><rect x="4" y="4" width="16" height="16" rx="4"/><path d="M8 9h8M8 13h5M8 17h3"/></>,
}
export function AssetIcon({ name = 'box', variant = 'card' }: { name?: string; variant?: 'card' | 'inline' }) {
  const glyph = <svg className={variant === 'inline' ? 'ic' : undefined} aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">{Object.prototype.hasOwnProperty.call(ASSET_ICON_PATHS, name) ? ASSET_ICON_PATHS[name] : ASSET_ICON_PATHS.box}</svg>
  return variant === 'inline' ? glyph : <span className="asset-icon" aria-hidden="true">{glyph}</span>
}
const ASSET_GROUP_COLORS = ['#8292a7','#8996b9','#7b9f9b','#8ba1bb','#b29a7a','#91a38d','#a192ad','#a49b90','#959b9f','#a88790','#8fa6a0','#9b9fb2'] as const
const ASSET_GROUP_TONES: Record<string, number> = {'系统插件':0,'对话插件':1,'对话插件共享底层工具':2,'专业能力':3,'业务工具':4,'业务资源':5,'FDE开发工具':6,'运维工具':7,'未分类':8,'主程序':9,'平台公共服务':10,'专业小工具集':4,'专业能力插件':3,'对话及插件共享底层工具':2,'FDE工具':6}
export function assetGroupColor(name: string, color?: string | null): string {
  if (typeof color === 'string' && /^#[0-9a-fA-F]{6}$/.test(color)) return color.toLowerCase()
  let hash = 0
  for (const char of name) hash = (hash * 31 + char.codePointAt(0)!) >>> 0
  return ASSET_GROUP_COLORS[ASSET_GROUP_TONES[name] ?? hash % ASSET_GROUP_COLORS.length]
}
export function AssetGroupSwatch({name,color}: {name: string; color?: string | null}) {
  return <span className="asset-group-swatch" aria-hidden="true" style={{'--asset-group-color':assetGroupColor(name,color)} as CSSProperties}/>
}
export function AssetGroupBadge({name,color}: {name: string; color?: string | null}) {
  return <span className="asset-group-badge" style={{'--asset-group-color':assetGroupColor(name,color)} as CSSProperties}><AssetGroupSwatch name={name} color={color}/>{name}</span>
}

export function useAssetIconOptions(){const t=useUiMessages();return ASSET_ICON_OPTIONS.map(item=>({...item,label:t('icon.'+item.id)}))}
export function AssetToolbar({ query, onQuery, layout, onLayout, children, searchLabel }: { query: string; onQuery: (q: string) => void; layout: AssetLayout; onLayout: (l: AssetLayout) => void; children?: ReactNode; searchLabel?: string }) {
  const t=useUiMessages()
  return <div className="asset-toolbar"><label className="asset-search"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/></svg><input type="search" aria-label={searchLabel??t('asset.search')} placeholder={t('asset.placeholder')} value={query} onChange={e => onQuery(e.target.value)}/></label><div className="asset-toolbar-end"><SegmentedControl className="seg" aria-label={t('asset.layout')}><SegmentButton aria-pressed={layout === 'cards'} className={layout === 'cards' ? 'active' : ''} onClick={() => onLayout('cards')}>{t('asset.cards')}</SegmentButton><SegmentButton aria-pressed={layout === 'list'} className={layout === 'list' ? 'active' : ''} onClick={() => onLayout('list')}>{t('asset.list')}</SegmentButton></SegmentedControl>{children}</div></div>
}
export function AssetCard({ name, description, icon, meta, actions, onOpen }: { name: string; description?: string; icon?: string; meta?: ReactNode; actions?: ReactNode; onOpen: () => void }) {
  const t=useUiMessages()
  return <article className="asset-card"><button className="asset-card-main" onClick={onOpen}><span className="asset-card-title"><AssetIcon name={icon}/><strong><bdi>{name}</bdi></strong></span><span className="asset-description" dir="auto">{description || t('asset.description')}</span></button><div className="asset-card-footer"><div className="asset-card-meta">{meta}</div>{actions}</div></article>
}
export function AssetEmpty({ children }: { children: ReactNode }) {
  return <EmptyState className="asset-empty">{children}</EmptyState>
}
export function AssetModal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const t=useUiMessages()
  const ref = useRef<HTMLElement>(null)
  const close = useRef(onClose)
  close.current = onClose
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    const panel = ref.current
    panel?.querySelector<HTMLButtonElement>('button')?.focus()
    const keydown = (e: KeyboardEvent) => {
      // A confirmation/prompt can be layered above this form. Only the top dialog handles keys.
      const originModal = e.target instanceof Element ? e.target.closest('.modal') : null
      if ((originModal && originModal !== panel?.parentElement) || document.querySelector('.modal:not(.asset-modal-mask)')) return
      if (e.key === 'Escape') { e.preventDefault(); close.current(); return }
      if (e.key !== 'Tab' || !panel) return
      const nodes = [...panel.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),select:not(:disabled),[tabindex="0"]')]
      if (!nodes.length) return
      if (e.shiftKey && document.activeElement === nodes[0]) { e.preventDefault(); nodes[nodes.length - 1].focus() }
      if (!e.shiftKey && document.activeElement === nodes[nodes.length - 1]) { e.preventDefault(); nodes[0].focus() }
    }
    document.addEventListener('keydown', keydown)
    return () => { document.removeEventListener('keydown', keydown); previous?.focus() }
  }, [])
  return <div className="modal asset-modal-mask" onClick={onClose}><section ref={ref} className="asset-modal" role="dialog" aria-modal="true" aria-label={title} onClick={e => e.stopPropagation()}><div className="asset-modal-header"><h3>{title}</h3><button className="btn sm" onClick={onClose}>{t('action.close')}</button></div>{children}</section></div>
}

/** 统一返回按钮：全站返回只用这一个，样式/图标/间距一致，仅文字不同。 */
export function BackButton({ label, onClick, marginBottom = 18, disabled = false, style }: { label: string; onClick: () => void; marginBottom?: number; disabled?: boolean; style?: CSSProperties }) {
  return (
    <button type="button" className="asset-back" onClick={onClick} disabled={disabled} style={{ marginBottom, ...style }}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m12 19-7-7 7-7" /><path d="M19 12H5" /></svg>
      {label}
    </button>
  )
}

/** Keep layout and content with the consumer; group semantics are shared. */
export function SegmentedControl({ children, className = 'seg', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div role="group" className={className} {...props}>{children}</div>
}
export function SegmentButton({ selected, className = '', type = 'button', ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { selected?: boolean }) {
  return <button type={type} aria-pressed={selected ?? className.split(/\s+/).includes('active')} className={className} {...props} />
}
/** Error color contract lives here; consumers may set outer layout only. */
export function ErrorBanner({ children, style, className = 'desc-banner', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div role="alert" className={className} {...props} style={{ borderColor: 'var(--danger-bd)', background: 'var(--danger-bg)', color: 'var(--danger)', ...style }}>{children}</div>
}
export function EmptyState({ children, className = 'blank-state', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={className} {...props}>{children}</div>
}
export function PageHeading({ children, className = 'asset-heading', variant = 'default', ...props }: HTMLAttributes<HTMLElement> & { variant?: 'default' | 'admin' }) {
  return <header className={variant === 'admin' ? `${className} admin-heading` : className} {...props}>{children}</header>
}
