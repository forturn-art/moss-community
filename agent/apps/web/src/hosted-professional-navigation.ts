export type CreateHostedProfessionalRequest = { pluginId: string; isCurrent: () => boolean }
type CreateHandler = (request: CreateHostedProfessionalRequest) => void
let createHandler: CreateHandler | null = null
export function registerHostedProfessionalCreateHandler(next: CreateHandler) {
  createHandler = next
  return () => { if (createHandler === next) createHandler = null }
}
export function createHostedProfessionalConversation(request: CreateHostedProfessionalRequest) {
  if (!request.isCurrent()) throw new Error('当前页面已变化，请重新进入后新建。')
  if (!createHandler) throw new Error('主程序尚未提供新建专业工作入口')
  createHandler(request)
}

/** Only server-owned default markers select an automatic project; names grant nothing. */
export function hostedProfessionalDefaultProject(
  profiles: Array<{ id: string; provider: string }>,
  projects: Array<{ id: string; professional_profiles?: Array<{ profile_id: string; provider: string; is_default?: boolean }> }>,
) {
  const matching = projects.filter(project => project.professional_profiles?.some(binding => binding.is_default === true
    && profiles.some(profile => profile.id === binding.profile_id && profile.provider === binding.provider)))
  return matching.length === 1 ? matching[0].id : null
}
