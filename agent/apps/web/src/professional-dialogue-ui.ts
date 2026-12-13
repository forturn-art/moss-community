export type ProfessionalDialogueBinding = {
  provider?: string
  profile_id?: string
  label?: string
  title_prefix?: string
  type?: string
  platform_project_id?: string | null
  work_id?: string | null
}

export type ProfessionalDialogueProfile = {
  id: string
  label: string
  title_prefix?: string
  provider: string
  default_project_name?: string
  project_marker?: string
}

/** A saved answer can change a receipt without adding a chat message. */
export function professionalPlanReceiptKey(messages: ReadonlyArray<{
  id?: string
  role: string
  interactions?: {requests?: ReadonlyArray<{request_id: string; status: string; answer_seq?: number}>}
}>) {
  const last = messages[messages.length - 1]
  const receipts = last?.role === 'assistant' ? last.interactions?.requests : undefined
  return JSON.stringify([messages.length, last?.id || '',
    receipts?.map(item => [item.request_id, item.status, item.answer_seq])])
}

/** Only the current server-listed binding may supply a chat plan surface. */
export function professionalConversationPlanTarget(
  conversation: {id: string; project?: string | null; professional_profile?: ProfessionalDialogueBinding | null} | null | undefined,
  ownerKey: string,
) {
  const binding = conversation?.professional_profile
  if (!ownerKey || !conversation?.id.trim() || !conversation.project || !binding?.provider?.trim()
    || !binding.profile_id?.trim() || binding.platform_project_id !== conversation.project) return null
  return {
    key: JSON.stringify([ownerKey, conversation.id, conversation.project, binding.provider, binding.profile_id]),
    conversationId: conversation.id,
    pluginId: binding.provider,
    professionalProfile: binding,
  }
}

/** The live profile supplies display text only. All actions still use the saved binding. */
export function professionalDisplayProfile(
  binding: ProfessionalDialogueBinding | null | undefined,
  profiles: readonly ProfessionalDialogueProfile[],
): Pick<ProfessionalDialogueBinding, 'label' | 'title_prefix'> | null {
  if (!binding) return null
  return profiles.find(profile => profile.provider === binding.provider && profile.id === binding.profile_id) || binding
}

/** Display the fixed professional command without changing its trusted binding. */
export function professionalCommandLabel(binding: ProfessionalDialogueBinding | null | undefined): string {
  const label = binding?.title_prefix?.trim() || binding?.label?.trim() || ''
  return label ? `/${label.replace(/^\/+/, '')}` : ''
}

export type WorkspaceState = {
  tabs: { id: string; name: string; lifecycle?: string; version?: number }[]
  active: string
  width: number
  visible: boolean
}

/** Resolve the generic trusted host route for a professional plugin UI action. */
export function professionalInvokeTarget(
  binding: ProfessionalDialogueBinding | null | undefined,
  conversationId: string | null | undefined,
  expectedProvider: string,
  operation: string,
  request: Record<string, unknown>,
) {
  if (!binding) return null
  if (operation !== 'invoke') throw new Error('professional dialogue UI supports only invoke')
  if (!conversationId || typeof binding.provider !== 'string' || !binding.provider
      || binding.provider !== expectedProvider
      || typeof binding.profile_id !== 'string' || !binding.profile_id) {
    throw new Error('professional dialogue binding is unavailable')
  }
  const action = request?.action
  if (typeof action !== 'string' || !action.trim()) throw new Error('professional dialogue action is required')
  const payload = { ...request }
  delete payload.action
  const limit = payload.model_request_limit
  delete payload.model_request_limit
  if (limit !== undefined && (typeof limit !== 'number' || !Number.isInteger(limit) || limit < 1 || limit > 3)) {
    throw new Error('model_request_limit must be an integer from 1 to 3')
  }
  return {
    path: `/conversations/${encodeURIComponent(conversationId)}/professional-invoke`,
    body: { action, payload, ...(limit === undefined ? {} : { model_request_limit: limit }) },
  }
}

export function initialWorkspaceState(
  professional: boolean,
  stored: Partial<WorkspaceState> | null | undefined,
): WorkspaceState {
  if (stored && Array.isArray(stored.tabs)) {
    const tabs = stored.tabs.filter((file): file is WorkspaceState['tabs'][number] =>
      Boolean(file && typeof file.id === 'string' && typeof file.name === 'string'))
      .slice(-20)
    return {
      tabs,
      active: typeof stored.active === 'string' ? stored.active : (professional ? '@work' : ''),
      width: Math.max(320, Math.min(900, Number(stored.width) || (professional ? 380 : 520))),
      visible: typeof stored.visible === 'boolean' ? stored.visible : professional,
    }
  }
  return professional
    ? { tabs: [], active: '@work', width: 380, visible: true }
    : { tabs: [], active: '', width: 520, visible: false }
}

export function professionalConversationPayload(profile: ProfessionalDialogueProfile, projectId: string) {
  if (!profile || typeof profile.id !== 'string' || !profile.id.trim()
      || typeof profile.label !== 'string' || !profile.label.trim()
      || typeof projectId !== 'string') {
    throw new Error('professional dialogue profile and project are required')
  }
  return { name: '新对话', project: projectId.trim() || null, dialogue_profile_id: profile.id }
}

export function isBoundProfessionalConversation(
  conversation: { project?: string | null; professional_profile?: ProfessionalDialogueBinding | null } | null | undefined,
  profile: ProfessionalDialogueProfile,
  projectId: string,
) {
  const binding = conversation?.professional_profile
  return Boolean(conversation && typeof conversation.project === 'string' && conversation.project
    && (!projectId || conversation.project === projectId) && binding
    && binding.profile_id === profile.id && binding.provider === profile.provider
    && binding.platform_project_id === conversation.project)
}

/**
 * Prefer the owned server navigation mapping; legacy projects may still use an
 * accessible immutable conversation binding. Names and declarations alone do not
 * identify a professional project.
 */
export function professionalProfileForProject(
  projectId: string | null | undefined,
  conversations: Array<{ project?: string | null; professional_profile?: ProfessionalDialogueBinding | null }>,
  profiles: ProfessionalDialogueProfile[],
  projects: Array<{id: string; professional_profiles?: Array<{profile_id: string; provider: string; marker?: string}>}> = [],
): ProfessionalDialogueProfile | null {
  if (!projectId) return null
  const project = projects.find(item => item.id === projectId)
  if (Array.isArray(project?.professional_profiles) && project.professional_profiles.length > 0) {
    const matching = profiles.filter(profile => project.professional_profiles?.some(item =>
      item.profile_id === profile.id && item.provider === profile.provider))
    return matching.length === 1 ? matching[0] : null
  }
  for (const conversation of conversations) {
    const binding = conversation?.professional_profile
    if (conversation?.project !== projectId || binding?.platform_project_id !== projectId
        || typeof binding.profile_id !== 'string' || typeof binding.provider !== 'string') continue
    const profile = profiles.find(item => item.id === binding.profile_id && item.provider === binding.provider)
    if (profile) return profile
  }
  return null
}
