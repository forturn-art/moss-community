import { useEffect, useRef, useState } from 'react'
import { AssetModal } from '../../../packages/dsh-ui/react'
import { NewConversationChoices } from './professional-conversation-picker'
import { hostedProfessionalDefaultProject, registerHostedProfessionalCreateHandler, type CreateHostedProfessionalRequest } from './hosted-professional-navigation'
import type { ProfessionalDialogueProfile } from './professional-dialogue-ui'

/** Creation stays in the shell; plugins supply neither account nor target bindings. */
export function HostedProfessionalCreate({ profiles, projects, suggestedProjectId, onCreate, onClose }: {
  profiles: ProfessionalDialogueProfile[]
  projects: { id: string; name: string }[]
  suggestedProjectId?: string | null
  onCreate: (profileId: string, projectId: string) => Promise<void>
  onClose: () => void
}) {
  const pending = useRef(false)
  const [unknown, setUnknown] = useState(false)
  const close = () => { if (!pending.current) onClose() }
  return <AssetModal title="新建专业工作" onClose={close}>
      <p className="dlg-msg">复用已保存的项目；也可以选择其他本人项目。这里只新建工作，不发送消息或启动比对。</p>
      {unknown ? <p role="alert">创建结果尚未确认。请关闭后检查会话列表，找到已创建的工作再继续；不要重复新建。</p> : <NewConversationChoices profiles={profiles} projects={projects} suggestedProjectId={suggestedProjectId} alwaysChooseProject onClose={onClose} onCreate={async (profileId, projectId) => {
        if (pending.current) return
        pending.current = true
        try { await onCreate(profileId, projectId) }
        catch (error) {
          if (/fetch|network|连接|绑定回执|JSON|请求结果未知/i.test(String(error))) setUnknown(true)
          throw error
        } finally { pending.current = false }
      }} />}
  </AssetModal>
}

export function HostedProfessionalCreateBridge({ profiles, projects, onCreate }: {
  profiles: ProfessionalDialogueProfile[]
  projects: { id: string; name: string; professional_profiles?: { profile_id: string; provider: string; is_default?: boolean }[] }[]
  onCreate: (profileId: string, projectId: string, isCurrent: () => boolean) => Promise<void>
}) {
  const [request, setRequest] = useState<CreateHostedProfessionalRequest | null>(null)
  useEffect(() => registerHostedProfessionalCreateHandler(next => {
    if (!next.isCurrent()) throw new Error('当前页面已变化，请重新进入后新建。')
    if (!profiles.some(profile => profile.provider === next.pluginId)) throw new Error('暂未取得该插件可用的专业工作类型，请刷新重试；仍不可用时再核对插件状态与账号权限。')
    setRequest(current => current?.isCurrent() ? current : next)
  }), [profiles])
  if (!request) return null
  const available = profiles.filter(profile => profile.provider === request.pluginId)
  return <HostedProfessionalCreate profiles={available} projects={projects}
    suggestedProjectId={hostedProfessionalDefaultProject(available, projects)}
    onClose={() => setRequest(null)} onCreate={async (profileId, projectId) => {
      const selected = available.filter(profile => profile.id === profileId)
      const targetProjectId = projectId || hostedProfessionalDefaultProject(selected, projects) || ''
      if (!request.isCurrent() || !selected.length || (targetProjectId && !projects.some(project => project.id === targetProjectId))) throw new Error('页面或项目已变化，请重新进入后新建。')
      await onCreate(profileId, targetProjectId, request.isCurrent)
    }} />
}
