import { useState, type ReactNode } from 'react'
import { useDialog } from './dialog'
import { useShellMessages } from './localization/useShellMessages'
import { ContextActionMenu, isContextActionKey, type ContextActionItem } from './context-action-menu'

type Section = { id: string; name: string; conversations: string[] }
const SECTION_DRAG = 'application/x-dsh-conversation-section'
const SOURCE_DRAG = 'application/x-dsh-shortcut-source'

function readSections(key: string): Section[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) || '[]')
    if (!Array.isArray(value)) return []
    const ids = new Set<string>()
    return value.flatMap(item => {
      if (!item || typeof item.id !== 'string' || ids.has(item.id) || typeof item.name !== 'string' || !item.name.trim() || !Array.isArray(item.conversations)) return []
      ids.add(item.id)
      return [{ id: item.id, name: item.name.trim().slice(0, 40), conversations: [...new Set<string>(item.conversations.filter((id: unknown): id is string => typeof id === 'string'))] }]
    })
  } catch { return [] }
}

/** Local, account-scoped navigation references. Never changes project membership or chat data. */
export function useConversationShortcuts(storageKey: string) {
  const [stored, setStored] = useState(() => ({ key: storageKey, sections: readSections(storageKey), error: '' }))
  const error = stored.key === storageKey ? stored.error : ''
  const sections = stored.key === storageKey ? stored.sections : readSections(storageKey)
  const update = (change: (value: Section[]) => Section[]) => {
    setStored(current => {
      const next = change(current.key === storageKey ? current.sections : readSections(storageKey))
      let error = ''
      try { localStorage.setItem(storageKey, JSON.stringify(next)) }
      catch { error = '分区暂时无法保存到此浏览器，刷新后可能丢失。' }
      return { key: storageKey, sections: next, error }
    })
  }
  const add = (sectionId: string, conversationId: string, sourceId?: string) => update(value => value.map(section => {
    const ids = section.conversations.filter(id => id !== conversationId)
    if (section.id === sectionId) return { ...section, conversations: [...ids, conversationId] }
    return sourceId === section.id ? { ...section, conversations: ids } : section
  }))
  const remove = (sectionId: string, conversationId: string) => update(value => value.map(section => section.id === sectionId
    ? { ...section, conversations: section.conversations.filter(id => id !== conversationId) } : section))
  const rename = (sectionId: string, name: string) => update(value => value.map(section => section.id === sectionId
    ? { ...section, name: name.trim().slice(0, 40) } : section))
  const removeSection = (sectionId: string) => update(value => value.filter(section => section.id !== sectionId))
  const createSection = async (name: string, initialConversationId?: string) => {
    const id = globalThis.crypto?.randomUUID?.() || `section-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
    update(value => [...value, { id, name: name.trim().slice(0, 40), conversations: initialConversationId ? [initialConversationId] : [] }])
    return id
  }
  return { sections, error, update, add, remove, rename, removeSection, createSection }
}

/**
 * Section tree. Rows intentionally reuse the 会话项目 markup (nav-item project-item
 * + chevron + icon + label + count) so both lists look and behave the same, and
 * removing/renaming a section happens in the context menu — no standalone ×.
 */
export function ConversationShortcutSections({ shortcuts, conversationIds, renderConversation }: {
  shortcuts: ReturnType<typeof useConversationShortcuts>
  conversationIds: string[]
  renderConversation: (id: string) => ReactNode
}) {
  const dialog = useDialog()
  const text = useShellMessages()
  const [dropTarget, setDropTarget] = useState('')
  const [closed, setClosed] = useState<Set<string>>(() => new Set())
  const [menu, setMenu] = useState<{ id: string; x: number; y: number; returnFocus: HTMLElement | null } | null>(null)
  const { sections, update, add, removeSection, rename, createSection } = shortcuts
  // 空态：没有任何分区时整块不渲染，侧栏不再空出一段（Ben 2026-11-08）。
  if (!sections.length) return null
  const isOpen = (id: string) => !closed.has(id)
  const toggle = (id: string) => setClosed(previous => {
    const next = new Set(previous)
    if (next.has(id)) next.delete(id); else next.add(id)
    return next
  })
  const startRename = async (section: Section) => {
    const name = (await dialog.prompt({ title: () => text('chat.shortcutRename'), value: section.name }))?.trim().slice(0, 40)
    if (name) rename(section.id, name)
  }
  const sectionMenuItems = (section: Section): ContextActionItem[] => [
    { id: 'rename', label: text('chat.shortcutRename'), icon: <SectionIcon name="edit" />, onSelect: () => { void startRename(section) } },
    { id: 'new', label: text('chat.shortcutNew'), icon: <SectionIcon name="plus" />, onSelect: () => { void (async () => { const name = (await dialog.prompt({ title: () => text('chat.shortcutNew'), message: () => text('chat.shortcutDescription') }))?.trim(); if (name) void createSection(name) })() } },
    { id: 'delete', label: text('chat.shortcutRemove'), icon: <SectionIcon name="archive" />, danger: true, onSelect: () => removeSection(section.id) },
  ]
  return <section className="conversation-shortcuts" aria-label={text('chat.shortcutRegion')}>
    {sections.map(section => {
      const items = section.conversations.filter(id => conversationIds.includes(id))
      const open = isOpen(section.id)
      return <div key={section.id} className={'project-tree-item' + (dropTarget === section.id ? ' is-drop-target' : '')}
        onDragOver={event => { if (event.dataTransfer.types.includes('text/plain') || event.dataTransfer.types.includes(SECTION_DRAG)) { event.preventDefault(); setDropTarget(section.id) } }}
        onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDropTarget('') }}
        onDrop={event => {
          event.preventDefault(); event.stopPropagation(); setDropTarget('')
          const sourceSection = event.dataTransfer.getData(SECTION_DRAG)
          if (sourceSection) {
            if (sourceSection !== section.id) update(value => { const source = value.find(item => item.id === sourceSection); if (!source) return value; const rest = value.filter(item => item.id !== sourceSection); rest.splice(rest.findIndex(item => item.id === section.id), 0, source); return rest })
            return
          }
          const id = event.dataTransfer.getData('text/plain')
          if (conversationIds.includes(id)) add(section.id, id, event.dataTransfer.getData(SOURCE_DRAG))
        }}>
        <div className="nav-item project-item" role="button" tabIndex={0} aria-expanded={open} aria-haspopup="menu"
          onClick={() => toggle(section.id)}
          onContextMenu={event => { event.preventDefault(); setMenu({ id: section.id, x: event.clientX, y: event.clientY, returnFocus: event.currentTarget }) }}
          onKeyDown={event => {
            if (isContextActionKey(event.nativeEvent)) { event.preventDefault(); const rect = event.currentTarget.getBoundingClientRect(); setMenu({ id: section.id, x: rect.left, y: rect.bottom, returnFocus: event.currentTarget }) }
            else if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); toggle(section.id) }
          }}
          draggable
          onDragStart={event => { event.dataTransfer.setData(SECTION_DRAG, section.id); event.dataTransfer.effectAllowed = 'move' }}
          onDragEnd={() => setDropTarget('')}>
          <SectionIcon name="chevron" className={`ic chevron${open ? ' open' : ''}`} />
          <SectionIcon name="layers" className="ic" />
          <span className="nav-label" title={section.name}>{section.name}</span>
          {items.length > 0 && <span className="proj-count">{items.length}</span>}
        </div>
        {open && items.map(id => <div key={id} className="shortcut-conversation" onDragStartCapture={event => event.dataTransfer.setData(SOURCE_DRAG, section.id)}
          onDropCapture={event => {
            const source = event.dataTransfer.getData('text/plain')
            if (!conversationIds.includes(source)) return
            event.preventDefault(); event.stopPropagation(); setDropTarget('')
            if (source === id) return
            const rect = event.currentTarget.getBoundingClientRect()
            const after = event.clientY >= rect.top + rect.height / 2
            const sourceSection = event.dataTransfer.getData(SOURCE_DRAG)
            update(value => value.map(item => {
              if (item.id === section.id) {
                const refs = item.conversations.filter(ref => ref !== source)
                refs.splice(refs.indexOf(id) + (after ? 1 : 0), 0, source)
                return {...item, conversations: refs}
              }
              return item.id === sourceSection ? {...item, conversations:item.conversations.filter(ref => ref !== source)} : item
            }))
          }}>
          {renderConversation(id)}
        </div>)}
      </div>
    })}
    {menu && <ContextActionMenu x={menu.x} y={menu.y} items={sectionMenuItems(sections.find(item => item.id === menu.id) ?? sections[0])} returnFocus={menu.returnFocus} onClose={() => setMenu(null)} />}
    {shortcuts.error && <p role="status" className="muted">{shortcuts.error}</p>}
  </section>
}

/** Local icon set (the host Icon component is not exported from App). */
function SectionIcon({ name, className = '' }: { name: 'chevron' | 'layers' | 'edit' | 'plus' | 'archive'; className?: string }) {
  const paths: Record<string, ReactNode> = {
    chevron: <path d="m9 18 6-6-6-6" />,
    layers: (<><path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z" /><path d="m22 12.38-9.17 4.16a2 2 0 0 1-1.66 0L2 12.38" /><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65" /></>),
    edit: (<><path d="M12 20h9" /><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" /></>),
    plus: <path d="M12 5v14M5 12h14" />,
    archive: (<><rect x="2" y="3" width="20" height="5" rx="1" /><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8" /><path d="M10 12h4" /></>),
  }
  return <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
}
