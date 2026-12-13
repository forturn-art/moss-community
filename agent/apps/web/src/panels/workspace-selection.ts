export type WorkspaceSelection = { active: string; trail: string[] }

const panelPrefix = '@panel/'

export function panelItem(id: string) {
  return panelPrefix + id
}

export function panelId(item: string) {
  return item.startsWith(panelPrefix) ? item.slice(panelPrefix.length) : ''
}

export function activateWorkspaceItem(selection: WorkspaceSelection, active: string): WorkspaceSelection {
  return { active, trail: [...selection.trail.filter(item => item !== active), ...(active ? [active] : [])] }
}

export function closeWorkspaceItem(selection: WorkspaceSelection, item: string, fallback: string): WorkspaceSelection {
  const trail = selection.trail.filter(candidate => candidate !== item)
  if (selection.active !== item) return { active: selection.active, trail }
  return activateWorkspaceItem({ active: '', trail }, trail[trail.length - 1] || fallback)
}

export function replaceWorkspaceItem(selection: WorkspaceSelection, previous: string, next: string): WorkspaceSelection {
  if (previous === next) return selection
  return {
    active: selection.active === previous ? next : selection.active,
    trail: selection.trail.filter(item => item !== next).map(item => item === previous ? next : item),
  }
}

export function recoverWorkspaceSelection(
  active: string,
  storedTrail: unknown,
  legacyPanel: unknown,
  professional: boolean,
): WorkspaceSelection {
  const trail = Array.isArray(storedTrail)
    ? [...new Set(storedTrail.filter((item): item is string => typeof item === 'string' && !!item))]
    : []
  const base = activateWorkspaceItem({ active: '', trail }, active || (professional ? '@work' : ''))
  return typeof legacyPanel === 'string' && legacyPanel ? activateWorkspaceItem(base, panelItem(legacyPanel)) : base
}
