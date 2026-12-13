import {useEffect, useState} from 'react'
import {useAdminMessages} from './localization/useAdminMessages'
import {ADMIN_BASE} from './localization/admin.mjs'
import {attachMessageDescriptor} from '../../../packages/dsh-ui/messages.mjs'
import {assetGroupColor} from '../../../packages/dsh-ui/react'

export const CATEGORY_PALETTES = [
  {name: '沉静', colors: ['#8292a7', '#8996b9', '#7b9f9b', '#a192ad', '#959b9f']},
  {name: '清新', colors: ['#81a6a0', '#91a38d', '#8ba1bb', '#a8a5bf', '#a8af91']},
  {name: '暖调', colors: ['#b29a7a', '#b19185', '#a88790', '#a49b90', '#b0a47f']},
] as const

export function normalizeCategoryColor(value: unknown): string | null | undefined {
  if (value === null) return null
  return typeof value === 'string' && /^#[0-9a-fA-F]{6}$/.test(value) ? value.toLowerCase() : undefined
}

function colorError(key:string){return attachMessageDescriptor(new Error(ADMIN_BASE[key]),{message_descriptor:{namespace:'platform.admin',key,params:{},fallback:ADMIN_BASE[key]}})}

export async function saveCategoryColor(request: (url: string, init?: RequestInit) => Promise<any>, apiBase: string, name: string, color: unknown, ensureCurrent: () => void = () => {}) {
  ensureCurrent()
  const normalized = normalizeCategoryColor(color)
  if (normalized === undefined) throw colorError('category.color.error.invalid')
  await request(`${apiBase}/${encodeURIComponent(name)}`, {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name, color: normalized})})
  ensureCurrent()
  const rows = await request(apiBase)
  ensureCurrent()
  const saved = Array.isArray(rows) ? rows.find(row => row.name === name) : null
  if (!saved || normalizeCategoryColor(saved.color ?? null) !== normalized) {
    throw colorError('category.color.error.readback')
  }
  return rows
}

export function CategoryColorEditor({name, color, disabled, onSave}: {
  name: string; color: string | null; disabled: boolean; onSave: (color: string | null) => Promise<void>
}) {
  const ui=useAdminMessages(),{t,bidi}=ui
  const paletteKeys=['category.color.palette.calm','category.color.palette.fresh','category.color.palette.warm'] as const
  const [draft, setDraft] = useState(color)
  const [palette, setPalette] = useState(0)
  useEffect(() => { setDraft(color) }, [name, color])
  const current = draft ?? assetGroupColor(name)
  return <details style={{width: '100%'}}>
    <summary style={{cursor: 'pointer', color: 'var(--ink-2)', fontSize: 13}}>{t('category.color.title')}</summary>
    <div style={{display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8, padding: '12px 0 4px'}}>
      <label style={{display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 13}}>{t('category.color.custom')}<input type="color" aria-label={t('category.color.customAria',{categoryName:bidi(name)})} value={current} disabled={disabled} onChange={event => setDraft(event.target.value)} style={{width: 32, height: 28, padding: 2, border: '1px solid var(--border)', borderRadius: 6, background: 'var(--card)'}}/></label>
      <code style={{fontSize: 12, color: 'var(--ink-3)'}}>{current}</code>
      <button type="button" className="btn sm" disabled={disabled} onClick={() => setDraft(null)}>{t('category.color.restore')}</button>
      <button type="button" className="btn primary sm" disabled={disabled || draft === color} onClick={() => void onSave(draft)}>{t('category.color.save')}</button>
    </div>
    <div style={{display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8, padding: '8px 0'}}>
      <span className="muted">{t('category.color.recommended')}</span>
      {CATEGORY_PALETTES.map((item, index) => <button type="button" key={item.name} className={`btn sm${palette === index ? ' active' : ''}`} aria-pressed={palette === index} disabled={disabled} onClick={() => setPalette(index)}>{t(paletteKeys[index])}</button>)}
      <span role="group" aria-label={t('category.color.paletteAria',{categoryName:bidi(name),paletteName:t(paletteKeys[palette])})} style={{display: 'inline-flex', gap: 6}}>{CATEGORY_PALETTES[palette].colors.map(value => <button type="button" key={value} title={value} aria-label={t('category.color.chooseAria',{color:value})} aria-pressed={draft === value} disabled={disabled} onClick={() => setDraft(value)} style={{width: 24, height: 24, padding: 0, borderRadius: 6, background: value, border: draft === value ? '2px solid var(--ink)' : '1px solid var(--border)'}}/>)}</span>
    </div>
  </details>
}
