import type {ReactNode} from 'react'
import './plugin-methods.css'

export type PluginMethod = {id: string; label: string; description?: string; status?: string}
/** Controlled presentation only. Configuration, authorization and execution belong to the consumer. */
export function PluginMethods({methods, selected, onSelect, disabled = false, children, summary}: {
  methods: PluginMethod[]; selected: string; onSelect: (id: string) => void; disabled?: boolean; children: ReactNode; summary?: ReactNode
}) {
  if (!methods.length) return null
  return <section className="plugin-methods" aria-label="方法与测试">
    <header className="plugin-methods-heading"><h3>方法与测试</h3>{summary}</header>
    <div className={`plugin-methods-layout${methods.length === 1 ? ' single-method' : ''}`}>
      {methods.length > 1 && <nav className="plugin-method-list" aria-label="选择方法">{methods.map(method => <button type="button" key={method.id} aria-label={method.label} aria-pressed={method.id === selected} disabled={disabled} onClick={() => onSelect(method.id)}>
        <strong>{method.label}</strong>{method.description && <span>{method.description}</span>}{method.status && <small>{method.status}</small>}
      </button>)}</nav>}
      <div className="plugin-method-detail">{children}</div>
    </div>
  </section>
}
export function MethodSwitch({label, checked, disabled, onChange}: {label:string;checked:boolean;disabled?:boolean;onChange:(value:boolean)=>void}) {
  return <label className="plugin-method-switch"><span>{label}</span><span className="switch"><input type="checkbox" checked={checked} disabled={disabled} onChange={e=>onChange(e.target.checked)}/><span/></span></label>
}
/** The caller supplies an already authorized, non-secret result. No persistence or network side effects. */
export function downloadMethodResult(value: unknown, filename: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: 'application/json'}))
  const link = document.createElement('a'); link.href = url; link.download = filename; link.hidden = true
  document.body.appendChild(link)
  try { link.click() } finally { link.remove(); setTimeout(() => URL.revokeObjectURL(url), 30000) }
}
