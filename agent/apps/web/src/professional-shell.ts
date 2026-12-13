import {registerHostedPluginFullViewHandler} from './hosted-plugin-navigation'
import {isBoundProfessionalConversation, type ProfessionalDialogueBinding, type ProfessionalDialogueProfile} from './professional-dialogue-ui'

type Conversation = {id: string; project?: string | null; professional_profile?: ProfessionalDialogueBinding | null}
type FullView = {pluginId: string; conversationId: string; professionalProfile: ProfessionalDialogueBinding}

/** Host-owned professional routing is loaded when the shell is ready. */
export function registerProfessionalFullView(context: {
  mode: string; view: string; currentConversationId: string | null
  conversations: {current: Conversation[]}; profiles: ProfessionalDialogueProfile[]
}, open: (view: FullView) => void) {
  return registerHostedPluginFullViewHandler(request => {
    const conversation = context.conversations.current.find(item => item.id === request.conversationId)
    const binding = conversation?.professional_profile
    const profile = binding && context.profiles.find(item => item.id === binding.profile_id && item.provider === binding.provider)
    const requested = request.professionalProfile
    const sameTrustedProfile = Boolean(binding && requested
      && binding.profile_id === requested.profile_id
      && binding.provider === requested.provider
      && binding.platform_project_id === requested.platform_project_id)
    if (context.mode !== 'front' || context.view !== 'chat' || context.currentConversationId !== request.conversationId
        || !conversation || !binding || !profile || !sameTrustedProfile
        || request.pluginId !== binding.provider
        || !isBoundProfessionalConversation(conversation, profile, binding.platform_project_id || '')) {
      throw new Error('当前账号已加载的专业会话与页面绑定不一致；原对话已保留，请刷新后重试。')
    }
    open({pluginId: binding.provider, conversationId: conversation.id, professionalProfile: binding})
  })
}

export function refreshedProfessionalBinding(rows: Conversation[], profiles: ProfessionalDialogueProfile[], conversationId: string, expected: ProfessionalDialogueBinding): ProfessionalDialogueBinding {
  const conversation = rows.find(item => item.id === conversationId)
  const binding = conversation?.professional_profile
  const profile = binding && profiles.find(item => item.id === binding.profile_id && item.provider === binding.provider)
  if (!conversation || !binding || !profile
      || binding.profile_id !== expected.profile_id
      || binding.provider !== expected.provider
      || binding.platform_project_id !== expected.platform_project_id
      || !isBoundProfessionalConversation(conversation, profile, binding.platform_project_id || '')) {
    throw new Error('当前账号未读回相同的专业会话绑定；原工作页面未更改，请重试。')
  }
  return binding
}
