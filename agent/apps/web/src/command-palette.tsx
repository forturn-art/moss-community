import {useShellMessages} from './localization/useShellMessages'
import {useState} from 'react'

// ---------- 命令面板（DSH 式 / 或 Cmd+K） ----------
export default function CommandPalette({ open, onClose, onRun }: { open: boolean; onClose: () => void; onRun: (id: string) => void }) {
  const text=useShellMessages()
  const [q, setQ] = useState('')
  const commands = [
    { id: 'chat', label: text('nav.chat'), hint: text('cmd.hintChat') },
    { id: 'board', label: text('nav.workbench'), hint: text('cmd.hintWorkbench') },
    { id: 'cap', label: text('cmd.management'), hint: text('cmd.hintManagement') },
    { id: 'res', label: text('cmd.resources'), hint: text('cmd.hintResources') },
    { id: 'lib', label: text('cmd.personalSpace'), hint: text('cmd.hintFiles') },
    { id: 'kb', label: text('cmd.memory'), hint: text('cmd.hintMemory') },
    { id: 'set', label: text('nav.settings'), hint: text('cmd.hintSettings') },
    { id: 'new', label: text('cmd.new'), hint: text('cmd.hintNew') },
    { id: 'theme', label: text('cmd.theme'), hint: text('cmd.hintTheme') },
  ]
  const filtered = commands.filter((c) => !q || c.label.includes(q) || c.hint.includes(q))
  if (!open) return null
  return (
    <div className="cmd-backdrop" onClick={onClose}>
      <div className="cmd-palette" onClick={(e) => e.stopPropagation()}>
        <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} dir="auto" placeholder={text('cmd.placeholder')} aria-label={text('cmd.placeholder')} onKeyDown={(e) => { if (e.key === 'Enter' && filtered[0]) { onRun(filtered[0].id); onClose() } if (e.key === 'Escape') onClose() }} />
        <div className="cmd-list">
          {filtered.map((c) => (
            <div key={c.id} className="cmd-item" onClick={() => { onRun(c.id); onClose() }}>
              <span className="n">{c.label}</span><span className="muted">{c.hint}</span>
            </div>
          ))}
          {filtered.length === 0 && <div className="muted" style={{ padding: 10 }}>{text('cmd.noMatch')}</div>}
        </div>
      </div>
    </div>
  )
}
