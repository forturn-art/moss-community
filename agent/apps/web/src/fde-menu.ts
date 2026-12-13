/** Existing shipped declarations supply FDE professional pages; no business registry. */
export interface FdeMenu { id: string; label: string; icon: string }
export function fdeMenus(items: unknown, permissions: string[]): FdeMenu[] {
  if (!Array.isArray(items)) return []
  const result: FdeMenu[] = [], seen = new Set<string>()
  for (const p of items) {
    const h = p?.hosting, id = p?.plugin_type
    if (!p || p.deprecated || p.archived || p.category !== 'FDE工具' || typeof id !== 'string' || !/^[\w-]{1,100}$/.test(id) || seen.has(id)) continue
    if (h?.governance?.has_admin !== true || typeof h?.ui?.admin !== 'string' || typeof h?.ui?.module !== 'string') continue
    // Page visibility can differ from a narrowly authorized AI client's API scope.
    const pagePermissions = h.ui.required_permissions ?? h.required_permissions
    if (!Array.isArray(pagePermissions) || !pagePermissions.every((permission: string) => permissions.includes(permission))) continue
    seen.add(id); result.push({id, label: typeof p.name === 'string' ? p.name : id, icon: typeof p.icon === 'string' ? p.icon : 'box'})
  }
  return result
}
