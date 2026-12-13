import {useShellMessages} from './localization/useShellMessages'
import {useAdminMessages} from './localization/useAdminMessages'
import {LocalePreferences} from './localization/LocalePreferences'
import {HostedPluginSurface} from './hosted-plugin-surface'
import { SegmentedControl, SegmentButton } from '../../../packages/dsh-ui/react'
import React, { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { getAccount, getToken, revokeSessionAndClearAuth, setAuth } from './auth'
import { FrontReleaseNotes } from './version'
import { BRAND_NAME } from './BrandLogo'
import { isKnownPermission, permLabel } from './perms'
import { API, jfetch } from './view-request'
import { useDialog } from './dialog'

import { applyUiTheme, useScopedUiPreference } from './ui-preferences'
import {MemoryPersonalPage,type DialogueTarget} from './conversation-settings'
import type {PersonalSettingsSlot,PersonalSettingsSlots,PersonalSettingsTarget} from './personal-settings-ui'

const ConversationManagement = lazy(() => import('./conversation-management'))

// ---------- 设置 ----------
const SETTINGS: { id: string; label: string; desc: string }[] = [
  { id: 'general', label: '基本设置', desc: '输入 · 对话偏好' },
  { id: 'account', label: '账户管理', desc: '个人资料 · 安全' },
  { id: 'conversations', label: '会话管理', desc: '归档 · 记录容量' },
  { id: 'theme', label: '主题外观', desc: '明暗 · 主题色' },
  { id: 'help', label: '帮助', desc: '使用指南 · 反馈' },
  { id: 'mobile', label: '手机助理版', desc: '移动端 · 扫码' },
]

function SettingSection({ title, children }: { title: string; children: React.ReactNode }) {
  return <div style={{ marginBottom: 18 }}><h3 style={{ fontSize: 13, fontWeight: 600, color: 'var(--ink)', paddingBottom: 10, marginBottom: 0 }}>{title}</h3>{children}</div>
}

function SettingRow({ label, desc, children, mobile = false }: { label: string; desc?: string; children: React.ReactNode; mobile?: boolean }) {
  return <div style={{ display: 'flex', flexDirection: mobile ? 'column' : 'row', alignItems: mobile ? 'stretch' : 'center', justifyContent: 'space-between', gap: mobile ? 8 : 20, padding: '13px 0', borderBottom: '1px solid var(--border)' }}><div style={{ flex: 1 }}><b style={{ display: 'block', fontSize: 13, fontWeight: 500 }}>{label}</b>{desc && <small style={{ display: 'block', marginTop: 4, color: 'var(--ink-3)', fontSize: 12 }}>{desc}</small>}</div><div style={{ flexShrink: 0, width: mobile ? '100%' : undefined }}>{children}</div></div>
}

function SettingSwitch({ ariaLabel, checked, onChange, disabled = false }: { ariaLabel: string; checked: boolean; onChange?: (checked: boolean) => void; disabled?: boolean }) {
  return <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, color: disabled ? 'var(--ink-3)' : 'var(--ink-2)', cursor: disabled ? 'not-allowed' : 'pointer' }}>
    <span className="switch"><input type="checkbox" role="switch" aria-label={ariaLabel} aria-checked={checked} checked={checked} disabled={disabled} onChange={(event) => onChange?.(event.target.checked)} /><span /></span>
    <span>{disabled ? '未接入' : checked ? '开启' : '关闭'}</span>
  </label>
}

type MobileSettingId = 'appearance' | 'input' | 'conversation' | 'notifications' | 'phone' | 'account' | 'data' | 'about'

function MobileSettingIcon({ id }: { id: MobileSettingId }) {
  const glyphs: Record<MobileSettingId, React.ReactNode> = {
    appearance: <><path d="M4 7h8m4 0h4M4 17h3m4 0h9" /><circle cx="14" cy="7" r="2" /><circle cx="9" cy="17" r="2" /></>,
    input: <><rect x="9" y="3" width="6" height="12" rx="3" /><path d="M5 11v1a7 7 0 0 0 14 0v-1M12 19v3m-4 0h8" /></>,
    conversation: <><path d="M5 5.5h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-8l-5 3v-5a2 2 0 0 1-3-2v-6a2 2 0 0 1 2-2Z" /></>,
    notifications: <><path d="M18 9a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9m-8 12h4" /></>,
    phone: <><rect x="4" y="4" width="6" height="6" rx="1" /><rect x="14" y="4" width="6" height="6" rx="1" /><rect x="4" y="14" width="6" height="6" rx="1" /><rect x="14" y="14" width="6" height="6" rx="1" /></>,
    account: <><path d="M12 3 20 6v5c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6l8-3Z" /><path d="m9 12 2 2 4-4" /></>,
    data: <><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" /></>,
    about: <><path d="M6 3h8l5 5v13H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z" /><path d="M14 3v5h5M8 13h8m-8 4h8" /></>,
  }
  return <span className="mobile-setting-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">{glyphs[id]}</svg></span>
}

// ---------- 账户设置（决定账 #59 阶段3：个人中心改资料 + 改密验旧密） ----------
function AccountSettings({ mobile = false, onLogout, authGenerationRef }: { mobile?: boolean; onLogout?: () => void; authGenerationRef?: { current: number } }) {
  const {permission}=useAdminMessages()
  const acct = getAccount()
  const identity = { token: getToken(), accountKey: JSON.stringify([acct?.tenant_id || '', acct?.id || '']), generation: authGenerationRef?.current ?? 0 }
  const identityRef = useRef(identity)
  identityRef.current = identity
  const isCurrentIdentity = (expected: typeof identity) => {
    const liveAccount = getAccount()
    return identityRef.current.token === expected.token && identityRef.current.accountKey === expected.accountKey &&
      identityRef.current.generation === expected.generation && getToken() === expected.token &&
      (authGenerationRef?.current ?? 0) === expected.generation &&
      JSON.stringify([liveAccount?.tenant_id || '', liveAccount?.id || '']) === expected.accountKey
  }
  const [name, setName] = useState(acct?.name || '')
  const [phone, setPhone] = useState(acct?.phone || '')
  const [email, setEmail] = useState(acct?.email || '')
  const [phoneConfirmed, setPhoneConfirmed] = useState(false)
  const [emailConfirmed, setEmailConfirmed] = useState(false)
  const [smsOn, setSmsOn] = useState(false)
  const [emailOn, setEmailOn] = useState(false)
  const [oldPwd, setOldPwd] = useState('')
  const [newPwd, setNewPwd] = useState('')
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const expected = identityRef.current
    let cancelled = false
    const headers = { Authorization: `Bearer ${expected.token}` }
    jfetch(`${API}/auth/me`, { headers }).then((d: any) => {
      if (cancelled || !isCurrentIdentity(expected)) return
      setName(d.name || ''); setPhone(d.phone || ''); setEmail(d.email || ''); setPhoneConfirmed(!!d.phone_confirmed); setEmailConfirmed(!!d.email_confirmed)
    }).catch(() => {})
    // 短信/邮件插件生效时才显示「确认为发送用」开关（已登记 + 未归档 + 未停用/失败）
    jfetch(`${API}/plugins/unified`, { headers }).then((list: any[]) => {
      if (cancelled || !isCurrentIdentity(expected)) return
      const on = (plugin: string) => list.some((p: any) => p.plugin === plugin && !p.archived && !['stopped', 'failed', 'quarantined'].includes(p.state))
      setSmsOn(on('sms')); setEmailOn(on('email'))
    }).catch(() => {})
    return () => { cancelled = true }
  }, [identity.accountKey, identity.token, identity.generation])
  const saveProfile = async () => {
    const expected = identityRef.current
    if (!isCurrentIdentity(expected)) { setErr('账号已变化，请重新进入设置。'); return }
    setBusy(true); setErr(''); setMsg('')
    try {
      await jfetch(`${API}/me/profile`, { method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${expected.token}` }, body: JSON.stringify({ name, phone, email, phone_confirmed: phoneConfirmed, email_confirmed: emailConfirmed }) })
      if (!isCurrentIdentity(expected)) return
      const me = await jfetch(`${API}/auth/me`, { headers: { Authorization: `Bearer ${expected.token}` } })
      if (!isCurrentIdentity(expected)) return
      const meKey = JSON.stringify([me?.tenant_id || '', me?.account_id || me?.id || ''])
      if (meKey !== expected.accountKey) return
      setAuth(expected.token, { ...me, id: me?.account_id || me?.id || '' })
      setMsg('已保存')
    } catch (e) { if (isCurrentIdentity(expected)) setErr(String(e)) } finally { if (isCurrentIdentity(expected)) setBusy(false) }
  }
  const changePwd = async () => {
    if (!oldPwd || !newPwd) { setErr('请填写旧密码和新密码'); return }
    const expected = identityRef.current
    if (!isCurrentIdentity(expected)) { setErr('账号已变化，请重新进入设置。'); return }
    setBusy(true); setErr(''); setMsg('')
    try {
      await jfetch(`${API}/auth/change-password`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${expected.token}` }, body: JSON.stringify({ old_password: oldPwd, new_password: newPwd }) })
      if (!isCurrentIdentity(expected)) return
      setMsg('密码已修改，请重新登录'); setOldPwd(''); setNewPwd('')
    } catch (e) { if (isCurrentIdentity(expected)) setErr(String(e)) } finally { if (isCurrentIdentity(expected)) setBusy(false) }
  }
  return (
    <>
      <SettingSection title="账户信息">
        <SettingRow mobile={mobile} label="姓名"><input className="cfg-input" style={{ width: mobile ? '100%' : 240, maxWidth: 320 }} value={name} onChange={(e) => setName(e.target.value)} /></SettingRow>
        <SettingRow mobile={mobile} label="电话">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, alignItems: 'flex-end' }}>
            <input className="cfg-input" style={{ width: mobile ? '100%' : 240, maxWidth: 320 }} value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="手机号" />
            {smsOn && <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12, color: 'var(--ink-2)', cursor: 'pointer' }}><span className="switch"><input type="checkbox" role="switch" aria-label="确认为短信发送手机号" aria-checked={phoneConfirmed} checked={phoneConfirmed} onChange={(e) => setPhoneConfirmed(e.target.checked)} /><span /></span>确认为短信发送手机号</label>}
          </div>
        </SettingRow>
        <SettingRow mobile={mobile} label="邮箱">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, alignItems: 'flex-end' }}>
            <input className="cfg-input" style={{ width: mobile ? '100%' : 240, maxWidth: 320 }} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="邮箱地址" />
            {emailOn && <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12, color: 'var(--ink-2)', cursor: 'pointer' }}><span className="switch"><input type="checkbox" role="switch" aria-label="确认为邮件发送地址" aria-checked={emailConfirmed} checked={emailConfirmed} onChange={(e) => setEmailConfirmed(e.target.checked)} /><span /></span>确认为邮件发送地址</label>}
          </div>
        </SettingRow>
        <SettingRow mobile={mobile} label="账号"><span style={{ fontSize: 13 }}>{acct?.username || '—'}</span></SettingRow>
        <div style={{ padding: '13px 0', borderBottom: '1px solid var(--border)' }}>
          <b style={{ display: 'block', fontSize: 13, fontWeight: 500, marginBottom: 10 }}>权限</b>
          {acct?.permissions?.length ? (
            <div style={{ display: 'grid', gridTemplateColumns: `repeat(${mobile ? 2 : 5}, minmax(0, 1fr))`, gap: 8 }}>
              {acct.permissions.map(p => {
                const label=isKnownPermission(p) ? permission(p,permLabel(p)) : p
                return <span key={p} title={label} style={{
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  minHeight: 32, padding: '6px 8px', borderRadius: 8, fontSize: 12,
                  lineHeight: 1.3, textAlign: 'center', overflowWrap: 'break-word',
                  background: 'var(--card)', color: 'var(--ink-2)', border: '1px solid var(--border-soft)',
                }}>{label}</span>
              })}
            </div>
          ) : <span className="muted" style={{ fontSize: 12 }}>—</span>}
        </div>
      </SettingSection>
      <div style={{ marginTop: 12, display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', justifyContent: 'flex-end' }}>
        <button className="btn primary sm" onClick={saveProfile} disabled={busy}>保存资料</button>
        {msg && <span className="asset-notice" role="status">{msg}</span>}
        {err && <span style={{ color: 'var(--danger)', fontSize: 12 }}>{err}</span>}
      </div>
      <SettingSection title="安全">
        <SettingRow mobile={mobile} label="修改密码" desc="验证旧密码后修改，改后需重新登录。">
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <input className="cfg-input" type="password" style={{ width: 140 }} placeholder="旧密码" value={oldPwd} onChange={(e) => setOldPwd(e.target.value)} />
            <input className="cfg-input" type="password" style={{ width: 140 }} placeholder="新密码" value={newPwd} onChange={(e) => setNewPwd(e.target.value)} />
            <button className="btn sm primary" onClick={changePwd} disabled={busy}>确认修改</button>
          </div>
        </SettingRow>
      </SettingSection>
      <div style={{ marginTop: 12 }}><button className="btn danger sm" onClick={() => { if (onLogout) onLogout(); else { void revokeSessionAndClearAuth(); location.reload() } }}>退出登录</button></div>
    </>
  )
}

function LegacySettingsView({ mobile = false, onLogout, authGenerationRef, dialogueTarget }: { mobile?: boolean; onLogout?: () => void; authGenerationRef?: { current: number }; dialogueTarget?:DialogueTarget|null }) {
  const text = useShellMessages()
  const [cur, setCur] = useState('general')
  const voiceAccount = getAccount()
  const [enterBehavior, saveEnterBehavior, enterBehaviorError] = useScopedUiPreference(voiceAccount, 'enter_behavior')
  const [theme, saveTheme, themeError] = useScopedUiPreference(voiceAccount, 'theme')
  const [voiceCleanupValue, saveVoiceCleanup, voiceCleanupError] = useScopedUiPreference(voiceAccount, 'voice_cleanup')
  const uiPreferenceError = enterBehaviorError || themeError || voiceCleanupError
  const voiceCleanup = voiceCleanupValue === '1'
  const [mobileSection, setMobileSection] = useState<MobileSettingId | null>(null)
  const [personalSection,setPersonalSection]=useState<'settings'|'memory'>('settings')
  useEffect(()=>{if(mobile&&dialogueTarget){setMobileSection('conversation');setPersonalSection(dialogueTarget.tab)}},[mobile,dialogueTarget])
  const setTheme2 = (v: 'light' | 'dark') => {
    const result = saveTheme(v)
    if (result.ok) applyUiTheme(document.documentElement, v)
  }
  const [mobileOff, setMobileOff] = useState(() => localStorage.getItem('dsh_mobile_off') === '1')
  const setMobileOff2 = (v: boolean) => { setMobileOff(v); if (v) localStorage.setItem('dsh_mobile_off', '1'); else localStorage.removeItem('dsh_mobile_off'); location.reload() }
  const mobileAccountName = voiceAccount?.name?.trim() || voiceAccount?.username?.trim() || '当前账号'
  const mobileAccountInitial = Array.from(mobileAccountName)[0]?.toLocaleUpperCase() || 'A'
  const mobileSections: { id: MobileSettingId; group: '偏好与使用' | '账号与支持'; title: string; desc: string }[] = [
    { id: 'appearance', group: '偏好与使用', title: text('settings.appearance'), desc: text('settings.appearanceSummary') },
    { id: 'input', group: '偏好与使用', title: '输入与语音', desc: '输入方式、轻整理' },
    { id: 'conversation', group: '偏好与使用', title: '对话偏好', desc: '表达风格、个人指令' },
    { id: 'notifications', group: '偏好与使用', title: '全局通知', desc: '查看当前账号的消息' },
    { id: 'account', group: '账号与支持', title: '账号与安全', desc: '个人资料、退出' },
    { id: 'data', group: '账号与支持', title: '数据与记录', desc: '归档、导出与隐私说明' },
    { id: 'about', group: '账号与支持', title: '关于与帮助', desc: '使用说明、反馈' },
  ]
  if (mobile && !mobileSection) return (
    <section className="view mobile-settings" style={{ flexDirection: 'column', alignItems: 'stretch', overflow: 'auto' }}>
      <div className="mobile-settings-home">
        <div className="mobile-settings-profile">
          <span className="mobile-settings-avatar" aria-hidden="true">{mobileAccountInitial}</span>
          <span className="mobile-settings-profile-copy"><b>{mobileAccountName}</b><small>个人空间</small></span>
        </div>
        {uiPreferenceError && <div role="alert" style={{ color: 'var(--danger)', fontSize: 12, marginBottom: 12 }}>{uiPreferenceError}</div>}
        {(['偏好与使用', '账号与支持'] as const).map(group => <section key={group} className="mobile-settings-group" aria-label={group}>
          <h3 className="mobile-settings-group-title">{group}</h3>
          <div className="mobile-settings-list">
            {mobileSections.filter(section => section.group === group).map(section => <button key={section.id} type="button" className="mobile-settings-row" onClick={() => setMobileSection(section.id)} aria-label={`${section.title}，${section.desc}`}>
              <MobileSettingIcon id={section.id} />
              <span className="mobile-settings-row-copy"><b>{section.title}</b><small>{section.desc}</small></span>
              <span className="mobile-settings-chevron" aria-hidden="true">›</span>
            </button>)}
          </div>
        </section>)}
      </div>
    </section>
  )
  if (mobile && mobileSection) return (
    <section className="view mobile-settings" style={{ flexDirection: 'column', alignItems: 'stretch', overflow: 'auto' }}>
      <div className="mobile-settings-detail">
        <button type="button" className="mobile-settings-back" onClick={() => setMobileSection(null)} aria-label={text('settings.backToPersonal')}>‹ {text('settings.backToPersonal')}</button>
        <h2 className="mobile-settings-detail-title">{mobileSections.find((section) => section.id === mobileSection)?.title}</h2>
        {uiPreferenceError && <div role="alert" style={{ color: 'var(--danger)', fontSize: 12, marginBottom: 12 }}>{uiPreferenceError}</div>}
        <div className="mobile-settings-panel">
          {mobileSection === 'input' && <div>
            <SettingRow mobile label="输入方式" desc="可在对话输入区切换文字与语音。"><span className="muted">文字 / 语音</span></SettingRow>
            <SettingRow mobile label="Enter 发送" desc="开：Enter 发送、Shift+Enter 换行；关：Enter 换行、Shift+Enter 发送。">
              <SettingSwitch ariaLabel="Enter 发送" checked={enterBehavior === 'send'} onChange={(checked) => { saveEnterBehavior(checked ? 'send' : 'newline') }} />
            </SettingRow>
            <SettingRow mobile label="语音轻整理" desc="整理口语、重复和标点，不改变原意；失败时保留识别原文。">
              <SettingSwitch ariaLabel="语音轻整理" checked={voiceCleanup} onChange={(checked) => { saveVoiceCleanup(checked ? '1' : '0') }} />
            </SettingRow>
          </div>}
          {mobileSection === 'appearance' && <div>
            <LocalePreferences/>
            <SettingRow mobile label={text('settings.themeMode')} desc={text('settings.themeHint')}>
              <select className="cfg-select" aria-label={text('settings.themeMode')} value={theme} onChange={(event) => setTheme2(event.target.value as 'light' | 'dark')}>
                <option value="light">{text('settings.lightMode')}</option><option value="dark">{text('settings.darkMode')}</option>
              </select>
            </SettingRow>
            <SettingRow mobile label={text('settings.fontSize')} desc={text('settings.mobileFontSizeUnavailable')}><span className="mobile-settings-unavailable" role="status">{text('settings.notAvailable')}</span></SettingRow>
          </div>}
          {mobileSection === 'conversation' && <div className="mobile-settings-memory">
            <div className="conversation-center-tabs" role="tablist" aria-label="个人对话设置"><button type="button" role="tab" aria-selected={personalSection==='settings'} onClick={()=>setPersonalSection('settings')}>对话设置</button><button type="button" role="tab" aria-selected={personalSection==='memory'} onClick={()=>setPersonalSection('memory')}>我的记忆</button></div>
            <div hidden={personalSection!=='settings'}><MemoryPersonalPage section="settings"/></div><div hidden={personalSection!=='memory'}><MemoryPersonalPage section="memory"/></div>
          </div>}
          {mobileSection === 'notifications' && <div>
            <p>通知已统一到全局通知入口，与工作台使用同一消息和已读状态。</p>
            <button type="button" className="cfg-btn" onClick={() => { window.dispatchEvent(new CustomEvent('dsh:notifications:open', {detail:{handled:false}})) }}>打开全局通知入口</button>
          </div>}
          {mobileSection === 'phone' && <div>
            <SettingRow mobile label="手机插件显隐" desc="当前没有接入手机端插件选择；此处不会改变后台授权或停用插件。"><span className="mobile-settings-unavailable" role="status">未接入</span></SettingRow>
            <SettingRow mobile label="界面布局" desc="强制桌面版只切换页面布局，不控制插件显隐。">
              <SettingSwitch ariaLabel="强制桌面版" checked={mobileOff} onChange={setMobileOff2} />
            </SettingRow>
          </div>}
          {mobileSection === 'account' && <AccountSettings mobile onLogout={onLogout} authGenerationRef={authGenerationRef} />}
          {mobileSection === 'data' && <div>
            <Suspense fallback={<p role="status">正在加载会话管理…</p>}><ConversationManagement authGenerationRef={authGenerationRef}/></Suspense>
            <SettingRow mobile label="导出与隐私说明" desc="手机设置中尚未接入导出和隐私说明入口。"><span className="mobile-settings-unavailable" role="status">未接入</span></SettingRow>
          </div>}
          {mobileSection === 'about' && <div>
            <SettingRow mobile label="当前版本"><FrontReleaseNotes /></SettingRow>
            <SettingRow mobile label="使用说明" desc="手机版帮助入口尚未接入。"><span className="mobile-settings-unavailable" role="status">未接入</span></SettingRow>
            <SettingRow mobile label="反馈建议" desc="可在对话中直接描述问题或提出反馈。"><span className="muted">在对话中反馈</span></SettingRow>
          </div>}
        </div>
      </div>
    </section>
  )
  return (
    <section className="view" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
      <div style={{ flex: 1, width: '100%', overflow: 'auto', padding: '22px 28px 40px' }}>
        <h2 style={{ fontSize: 22, fontWeight: 600, marginBottom: 4 }}>个人设置</h2>
        <p style={{ color: 'var(--ink-3)', fontSize: 13, marginBottom: 16 }}>只管理自己的偏好与账号。</p>
        {uiPreferenceError && <div role="alert" style={{ color: 'var(--danger)', fontSize: 12, marginBottom: 12 }}>{uiPreferenceError}</div>}
        <div style={{ display: 'flex', gap: 20, borderBottom: '1px solid var(--border)', marginBottom: 20, overflowX: 'auto' }}>
          {SETTINGS.map((s) => (
            <button key={s.id} onClick={() => setCur(s.id)} style={{ border: 0, background: 'transparent', padding: '10px 0', fontSize: 13, cursor: 'pointer', whiteSpace: 'nowrap', borderBottom: cur === s.id ? '2px solid var(--accent)' : '2px solid transparent', color: cur === s.id ? 'var(--accent)' : 'var(--ink-3)', fontWeight: cur === s.id ? 600 : 400 }}>{s.label}</button>
          ))}
        </div>
        <div style={{ border: '1px solid var(--border)', borderRadius: 10, background: 'var(--card)', padding: '20px 24px' }}>
        {cur === 'general' && (<>
          <LocalePreferences/>
          <SettingSection title="对话输入">
            <SettingRow label="回车键行为" desc="立即反映到对话输入提示。"><select className="cfg-select" style={{ width: 240 }} value={enterBehavior} onChange={(e) => { saveEnterBehavior(e.target.value as 'send' | 'newline') }}><option value="send">Enter 发送 · Shift+Enter 换行</option><option value="newline">Enter 换行 · Shift+Enter 发送</option></select></SettingRow>
          </SettingSection>
          <p style={{ color: 'var(--ink-3)', fontSize: 12, marginTop: 16 }}>偏好保存在本地浏览器，即时生效。</p>
        </>)}
        {cur === 'account' && <AccountSettings authGenerationRef={authGenerationRef} />}
        {cur === 'conversations' && <Suspense fallback={<p role="status">正在加载会话管理…</p>}><ConversationManagement authGenerationRef={authGenerationRef}/></Suspense>}
        {cur === 'theme' && (<>
          <SettingSection title="外观">
            <SettingRow label="模式"><SegmentedControl className="seg" style={{ display: 'inline-flex', gap: 2, border: '1px solid var(--border)', borderRadius: 8, padding: 3 }}><SegmentButton selected={theme === 'light'} style={{ border: 0, background: theme === 'light' ? 'var(--accent-soft)' : 'transparent', color: theme === 'light' ? 'var(--accent)' : 'var(--ink-3)', padding: '5px 12px', borderRadius: 5, fontSize: 12, cursor: 'pointer' }} onClick={() => setTheme2('light')}>浅色</SegmentButton><SegmentButton selected={theme === 'dark'} style={{ border: 0, background: theme === 'dark' ? 'var(--accent-soft)' : 'transparent', color: theme === 'dark' ? 'var(--accent)' : 'var(--ink-3)', padding: '5px 12px', borderRadius: 5, fontSize: 12, cursor: 'pointer' }} onClick={() => setTheme2('dark')}>深色</SegmentButton></SegmentedControl></SettingRow>
            <SettingRow label="主题色"><span style={{ display: 'flex', alignItems: 'center', gap: 8 }}><span style={{ width: 20, height: 20, borderRadius: 6, background: 'var(--accent)', display: 'inline-block' }} />#2563eb</span></SettingRow>
          </SettingSection>
        </>)}
        {cur === 'help' && (<>
          <SettingSection title="帮助">
            <SettingRow label="使用指南"><span className="muted">见工作区 docs/</span></SettingRow>
            <SettingRow label="反馈建议"><span className="muted">进「对话」直接向 {BRAND_NAME} 提问</span></SettingRow>
          </SettingSection>
          <p style={{ color: 'var(--ink-3)', fontSize: 12, marginTop: 14 }}>遇到问题可进「对话」直接向 {BRAND_NAME} 提问，或联系总部管理员。</p>
        </>)}
        {cur === 'mobile' && (<>
          <SettingSection title="移动端">
            <SettingRow label="移动端界面"><SegmentedControl className="seg" style={{ display: 'inline-flex', gap: 2, border: '1px solid var(--border)', borderRadius: 8, padding: 3 }}><SegmentButton selected={!mobileOff} style={{ border: 0, background: !mobileOff ? 'var(--accent-soft)' : 'transparent', color: !mobileOff ? 'var(--accent)' : 'var(--ink-3)', padding: '5px 12px', borderRadius: 5, fontSize: 12, cursor: 'pointer' }} onClick={() => setMobileOff2(false)}>自动适配</SegmentButton><SegmentButton selected={mobileOff} style={{ border: 0, background: mobileOff ? 'var(--accent-soft)' : 'transparent', color: mobileOff ? 'var(--accent)' : 'var(--ink-3)', padding: '5px 12px', borderRadius: 5, fontSize: 12, cursor: 'pointer' }} onClick={() => setMobileOff2(true)}>强制桌面版</SegmentButton></SegmentedControl></SettingRow>
          </SettingSection>
          <p className="muted" style={{ fontSize: 12 }}>手机 / 平板（触屏）浏览器自动使用移动端界面；选「强制桌面版」刷新后切回桌面布局，可随时切回。</p>
        </>)}
        </div>
      </div>
    </section>
  )
}


/** Native plugin availability is checked before switching; stop/absence preserves account access. */
export function SettingsView(props: {mobile?:boolean;onLogout?:()=>void;authGenerationRef?:{current:number};dialogueTarget?:PersonalSettingsTarget|null;onOpenPersonalSpace?:()=>void}) {
  const text=useShellMessages()
  useAdminMessages() // Register permission labels for the hosted account view.
  const {confirm}=useDialog()
  const initialContext=useMemo(()=>({mobile:!!props.mobile,section:props.dialogueTarget?.tab}),[props.mobile,props.dialogueTarget])
  const [availability,setAvailability]=useState<{identity:string;value:boolean}|null>(null)
  const [attempt,setAttempt]=useState(0)
  const [checking,setChecking]=useState(false)
  const fallbackEdited=useRef(false)
  const [slots,setSlots]=useState<Partial<Record<PersonalSettingsSlot,{identity:string;container:HTMLElement}>>>({})
  const owner=getToken()
  const account=getAccount()
  const identity=JSON.stringify([owner,account?.id,account?.tenant_id,account?.permissions,props.authGenerationRef?.current])
  const available=availability?.identity===identity?availability.value:null
  useEffect(()=>{fallbackEdited.current=false},[identity])
  const retrySettings=async()=>{
    if(fallbackEdited.current&&!await confirm({title:text('settings.reload'),message:text('settings.retainDraft'),okText:text('settings.continue')}))return
    if(getToken()!==owner)return
    setChecking(true)
    setAttempt(value=>value+1)
  }
  const space=useRef(props.onOpenPersonalSpace);space.current=props.onOpenPersonalSpace
  const canOpenSpace=!!props.onOpenPersonalSpace
  const personalSettings=useMemo(()=>{
    const mountSlot:PersonalSettingsSlots=(slot,container)=>{
      const lease={identity,container}
      setSlots(previous=>({...previous,[slot]:lease}))
      return ()=>setSlots(previous=>previous[slot]===lease?{...previous,[slot]:undefined}:previous)
    }
    return {mountSlot,...(canOpenSpace?{openPersonalSpace:()=>space.current?.()}:{})}
  },[identity,canOpenSpace])
  const documentContext=useMemo(()=>{
    const target=props.dialogueTarget
    return target?.layer?{section:target.tab,layer:target.layer,...(target.project_id?{project_id:target.project_id}:{})}:null
  },[props.dialogueTarget])
  const memoryPage=(section:'settings'|'memory')=>documentContext?.section===section
    ?<HostedPluginSurface pluginId="memory" view="front" embedded initialContext={documentContext} draftScope={section}/>
    :<MemoryPersonalPage section={section}/>
  useEffect(()=>{
    const controller=new AbortController()
    setChecking(true)
    fetch('/api/v1/hosted-plugins/personal-settings/identity',{headers:{Authorization:`Bearer ${owner}`},signal:controller.signal})
      .then(async response=>{if(!response.ok)return false;const body=await response.json();return !!body.identity&&body.ui?.front==='mountPersonalSettings'})
      .then(value=>{if(!controller.signal.aborted&&getToken()===owner)setAvailability({identity,value})})
      .catch(()=>{if(!controller.signal.aborted)setAvailability({identity,value:false})})
      .finally(()=>{if(!controller.signal.aborted)setChecking(false)})
    return()=>controller.abort()
  },[identity,attempt])
  if(available===null)return <section className="card" role="status">{text('settings.loading')}</section>
  if(!available)return <><div className="asset-notice" role="status"><span>{text('settings.unavailable')}</span><button type="button" className="btn sm" disabled={checking} onClick={()=>void retrySettings()} style={{marginLeft:12}}>{text('settings.reload')}</button></div>
    {props.dialogueTarget&&<section aria-label={text('settings.dialogue')}>{memoryPage(props.dialogueTarget.tab)}</section>}
    <div style={{display:'contents'}} onChangeCapture={event=>{if(event.target instanceof HTMLInputElement&&!['checkbox','radio'].includes(event.target.type))fallbackEdited.current=true}}><LegacySettingsView mobile={props.mobile} onLogout={props.onLogout} authGenerationRef={props.authGenerationRef}/></div></>
  return <section className="view" style={{flexDirection:'column',alignItems:'stretch',overflow:'auto'}}>
    <HostedPluginSurface key={identity} pluginId="personal-settings" view="front" embedded initialContext={initialContext} personalSettings={personalSettings} onUnavailable={()=>setAvailability({identity,value:false})}/>
    {(Object.entries(slots) as [PersonalSettingsSlot,NonNullable<typeof slots[PersonalSettingsSlot]>][]).map(([slot,lease])=>lease?.identity===identity
      ?createPortal(slot==='history'
        ?<Suspense fallback={<p role="status">{text('settings.historyLoading')}</p>}><ConversationManagement authGenerationRef={props.authGenerationRef}/></Suspense>
        :memoryPage(slot),lease.container,slot)
      :null)}
  </section>
}

/**
 * 个人设置浮层（Ben 2026-11-08）：覆盖在当前页面上，不切路由、不丢当前画面。
 * 支持点遮罩关闭与 Esc 关闭；内容复用 SettingsView。
 */
export function SettingsOverlayHost({onClose,initialTab,accountKey,authGenerationRef,onOpenPersonalSpace}:{onClose:()=>void;initialTab?:'settings'|'memory';accountKey?:string;authGenerationRef?:{current:number};onOpenPersonalSpace?:()=>void}) {
  const text=useShellMessages()
  const panelRef=useRef<HTMLDivElement|null>(null)
  const [size,setSize]=useState<{w:number;h:number}|null>(()=>{
    try{const raw=localStorage.getItem('dsh_settings_overlay_size:v1')
      if(!raw)return null
      const v=JSON.parse(raw)
      return v&&typeof v.w==='number'&&typeof v.h==='number'&&v.w>=520&&v.h>=380?v:null
    }catch{return null}
  })
  useEffect(()=>{
    const onKey=(event:KeyboardEvent)=>{if(event.key==='Escape'){event.stopPropagation();onClose()}}
    const onCloseRequest=()=>onClose()
    window.addEventListener('keydown',onKey)
    window.addEventListener('dsh:personal-settings-close',onCloseRequest)
    const previous=document.body.style.overflow
    document.body.style.overflow='hidden'
    return ()=>{
      window.removeEventListener('keydown',onKey)
      window.removeEventListener('dsh:personal-settings-close',onCloseRequest)
      document.body.style.overflow=previous
    }
  },[onClose])
  const clamp=(w:number,h:number)=>({
    w:Math.min(Math.max(520,w),window.innerWidth-(window.matchMedia('(max-width: 640px)').matches?16:32)),
    h:Math.min(Math.max(380,h),Math.max(380,window.innerHeight-40)),
  })
  const saveSize=(w:number,h:number)=>{try{localStorage.setItem('dsh_settings_overlay_size:v1',JSON.stringify({w:Math.round(w),h:Math.round(h)}))}catch{}}
  // 拖拽移动：按住面板顶部空白区
  const onDragStart=(event:React.PointerEvent<HTMLDivElement>)=>{
    const panel=panelRef.current
    if(!panel)return
    const target=event.target as HTMLElement
    if(target.closest('button,a,input,select,textarea,[role=tab]'))return
    const rect=panel.getBoundingClientRect()
    const start={x:event.clientX,y:event.clientY,left:rect.left,top:rect.top}
    panel.setPointerCapture(event.pointerId)
    const move=(moveEvent:PointerEvent)=>{
      const maxLeft=window.innerWidth-rect.width-8
      const maxTop=window.innerHeight-rect.height-8
      panel.style.position='absolute'
      panel.style.left=Math.min(Math.max(8,start.left+(moveEvent.clientX-start.x)),Math.max(8,maxLeft))+'px'
      panel.style.top=Math.min(Math.max(8,start.top+(moveEvent.clientY-start.y)),Math.max(8,maxTop))+'px'
      panel.style.transform='none'
      panel.style.margin='0'
    }
    const up=()=>{panel.removeEventListener('pointermove',move);panel.removeEventListener('pointerup',up);panel.removeEventListener('pointercancel',up)}
    panel.addEventListener('pointermove',move)
    panel.addEventListener('pointerup',up)
    panel.addEventListener('pointercancel',up)
  }
  // 拖拽缩放：右下角手柄（监听 window，避免 pointer capture 在某些环境不触发）
  const onResizeStart=(event:React.PointerEvent<HTMLDivElement>)=>{
    event.preventDefault();event.stopPropagation()
    const panel=panelRef.current
    if(!panel)return
    const rect=panel.getBoundingClientRect()
    const start={x:event.clientX,y:event.clientY,w:rect.width,h:rect.height}
    const move=(moveEvent:PointerEvent)=>{
      const next=clamp(start.w+(moveEvent.clientX-start.x),start.h+(moveEvent.clientY-start.y))
      // 直接写 DOM，避免 React 重渲染延迟导致拖动卡顿或尺寸不生效
      panel.style.width=next.w+'px'
      panel.style.height=next.h+'px'
      panel.style.maxHeight='none'
      setSize(next)
    }
    const up=()=>{
      window.removeEventListener('pointermove',move)
      window.removeEventListener('pointerup',up)
      window.removeEventListener('pointercancel',up)
      document.body.style.userSelect=''
      const after=panelRef.current?.getBoundingClientRect()
      if(after)saveSize(after.width,after.height)
    }
    document.body.style.userSelect='none'
    window.addEventListener('pointermove',move)
    window.addEventListener('pointerup',up)
    window.addEventListener('pointercancel',up)
  }
  return (
    <div className="settings-overlay" role="presentation" onClick={onClose}>
      <div
        ref={panelRef}
        className="settings-overlay-panel"
        role="dialog"
        aria-modal="true"
        aria-label={text('settings.title')}
        onClick={event=>event.stopPropagation()}
        style={size?({width:size.w+'px',height:size.h+'px',maxHeight:'none',flex:'0 0 auto'} as React.CSSProperties):undefined}
      >
        <div className="settings-overlay-grip" onPointerDown={onDragStart} aria-hidden="true"/>
        <SettingsView key={accountKey} authGenerationRef={authGenerationRef} dialogueTarget={initialTab==='memory'?{tab:'memory'}:null} onOpenPersonalSpace={onOpenPersonalSpace}/>
        <div
          className="settings-overlay-resizer"
          role="separator"
          aria-label={text('settings.resize')}
          tabIndex={0}
          onPointerDown={onResizeStart}
          onKeyDown={event=>{
            const step=event.shiftKey?40:16
            const rect=panelRef.current?.getBoundingClientRect()
            if(!rect)return
            let w=rect.width,h=rect.height
            if(event.key==='ArrowRight')w+=step
            else if(event.key==='ArrowLeft')w-=step
            else if(event.key==='ArrowDown')h+=step
            else if(event.key==='ArrowUp')h-=step
            else return
            event.preventDefault()
            const next=clamp(w,h);setSize(next);saveSize(next.w,next.h)
          }}
        />
      </div>
    </div>
  )
}
