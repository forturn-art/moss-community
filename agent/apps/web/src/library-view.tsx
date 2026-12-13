import { useR8FileRun } from './r8-file-dialog'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { BackButton } from './asset-ui'
import { useDialog } from './dialog'
import { getAccount } from './auth'
import { HostedPluginSurface } from './hosted-plugin-surface'
import { personalDocumentMounts, type PersonalDocumentMount } from './personal-document-mounts'
import { API, jfetch } from './view-request'

/** Personal space composes the public library page and protected provider documents.
 * Catalog, folders, files, datasets, templates and capacity stay with the plugin.
 */
export function LibraryView({ onOpenStorageManagement }: { onOpenStorageManagement?: () => void | Promise<void> }) {
  const { confirm } = useDialog()
  const r8 = useR8FileRun()
  const permissions = getAccount()?.permissions || []
  const canProcess = permissions.includes('task:run') && permissions.includes('resource:query')
  const [providers, setProviders] = useState<unknown[]>([])
  const [projects, setProjects] = useState<unknown[]>([])
  const [directoryError, setDirectoryError] = useState('')
  const [protectedDocument, setProtectedDocument] = useState<PersonalDocumentMount | null>(null)
  const [documentDirty, setDocumentDirty] = useState(false)
  const discardDocument = useRef<(() => void) | undefined>()
  const documentListeners = useRef(new Set<() => void>())
  const readDocuments = useRef((folder:string|null) => personalDocumentMounts(providers, projects, folder, permissions, true))
  readDocuments.current = folder => personalDocumentMounts(providers, projects, folder, getAccount()?.permissions || [], true)
  // Stable public composition contract. The host owns declarations, permission
  // checks and provider navigation; the library receives display metadata only.
  const context = useMemo(() => {
    let width = 260, expanded: string[] = []
    try {
      width = Math.max(220, Math.min(420, Number(localStorage.getItem('dsh_lib_folder_width')) || 260))
      const saved = JSON.parse(localStorage.getItem('dsh_lib_expanded') || '[]')
      if (Array.isArray(saved)) expanded = saved.filter(value => typeof value === 'string')
    } catch { /* Public navigation still works without local preferences. */ }
    return { personalSpace: true, width, expanded, personalDocuments: {
      read: ({folder}:{folder:string|null}) => readDocuments.current(folder).map(({id,name,hidden}) => ({id,name,hidden})),
      open: (id:string, folder:string|null) => {
        const doc = readDocuments.current(folder).find(value => value.id === id)
        if (!doc) throw Error('文档已不可用，请刷新后重试。')
        setProtectedDocument(doc)
      },
      subscribe: (listener:() => void) => { documentListeners.current.add(listener); return () => documentListeners.current.delete(listener) },
    } }
  }, [])
  useEffect(() => { documentListeners.current.forEach(listener => listener()) }, [providers, projects])
  const loadDocuments = useCallback(async (signal?: AbortSignal) => {
    try {
      const [found, items] = await Promise.all([jfetch(`${API}/plugins/discover`, {signal}), jfetch(`${API}/projects`, {signal})])
      if (signal?.aborted) return
      setProviders(Array.isArray(found) ? found : []); setProjects(Array.isArray(items) ? items : []); setDirectoryError('')
    } catch {
      if (!signal?.aborted) { setProviders([]); setProjects([]); setDirectoryError('受保护文档入口暂时无法读取，请重试。') }
    }
  }, [])
  useEffect(() => { const controller = new AbortController(); void loadDocuments(controller.signal); return () => controller.abort() }, [loadDocuments])
  const closeProtected = async () => {
    if (documentDirty && !await confirm({title:'放弃修改', message:'有未保存的修改，确定放弃并返回？'})) return
    discardDocument.current?.(); setProtectedDocument(null); setDocumentDirty(false)
  }
  if (protectedDocument) return <section className="view library-v5">
    <BackButton label="返回个人空间" onClick={() => void closeProtected()}/>
    <div className="page-head"><div><h2>{protectedDocument.name}</h2><p>受保护文档</p></div></div>
    <HostedPluginSurface pluginId={protectedDocument.pluginId} view="front" embedded headingProvided initialContext={protectedDocument.context}
      draftScope={`personal-document:${protectedDocument.id}`} onDirtyChange={(dirty, discard) => { setDocumentDirty(dirty); discardDocument.current = discard }}/>
  </section>
  return <section className="view library-v5 personal-library" style={{padding:0}}>
    {r8.dialog}
    {directoryError && <p role="status">{directoryError}<button className="btn sm" onClick={() => void loadDocuments()}>重新读取文档入口</button></p>}
    <HostedPluginSurface pluginId="resource-library" view="front" embedded initialContext={context} draftScope="personal-space"
      onOpenStorageManagement={onOpenStorageManagement}
      onProcessFile={canProcess ? r8.open : undefined}/>
  </section>
}
