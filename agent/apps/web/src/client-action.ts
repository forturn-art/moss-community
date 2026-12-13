import {getAccount, getToken} from './auth'

type Owner = {tenantId:string; accountId:string}
type Call = {requestId:string; signal?:AbortSignal}
export type ClientActionReceipt = {
  outcome:'completed'|'rejected'|'unavailable'|'unknown'
  observation?:Record<string, unknown>
  reason?:string
}
type Provider = {
  expiresAt:number
  status:()=>Promise<unknown>
  execute:(operation:Record<string, unknown>, call:Call)=>Promise<ClientActionReceipt>
  disconnect:()=>Promise<void>
}
type Binding = {provider:Provider; owner:Owner; token:string; timer:number; guard:AbortController; used:Set<string>}
const bindings = new Map<string,Binding>()
const pluginIdPattern = /^[a-z][a-z0-9_-]{0,63}$/
let listening = false

function sameLogin(binding:Binding) {
  const account = getAccount()
  return !!binding.token && binding.token === getToken() && account?.id === binding.owner.accountId
    && account.tenant_id === binding.owner.tenantId
}

function release(id:string, binding:Binding) {
  if (bindings.get(id) !== binding) return Promise.resolve()
  bindings.delete(id)
  window.clearTimeout(binding.timer)
  binding.guard.abort()
  try {return Promise.resolve(binding.provider.disconnect()).catch(()=>{})}
  catch {return Promise.resolve()}
}

function active(id:string) {
  const binding = bindings.get(id)
  if (binding && (binding.provider.expiresAt <= Date.now() || !sameLogin(binding))) {
    void release(id, binding)
    return undefined
  }
  return binding
}

function listen() {
  if (listening) return
  listening = true
  const check = () => { for (const id of bindings.keys()) active(id) }
  window.addEventListener('storage',check)
  window.addEventListener('dsh-auth-changed',check)
  window.addEventListener('pagehide',()=>{for (const [id,binding] of bindings) void release(id,binding)})
}

/** The ordinary chat calls this only after the origin run accepted its single claim. */
export async function executeClientAction(handler:string, operation:Record<string, unknown>, context:Owner & Call):Promise<ClientActionReceipt> {
  const binding = active(handler)
  if (!binding || context.tenantId !== binding.owner.tenantId || context.accountId !== binding.owner.accountId)
    return {outcome:'unavailable',reason:'original_device_not_connected'}
  if (context.signal?.aborted) return {outcome:'rejected',reason:'cancelled'}
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(context.requestId) || binding.used.size >= 4096)
    return {outcome:'unavailable',reason:'invalid_request'}
  if (binding.used.has(context.requestId)) return {outcome:'unknown',reason:'request_already_used'}
  binding.used.add(context.requestId)
  const signal = context.signal ? AbortSignal.any([binding.guard.signal,context.signal]) : binding.guard.signal
  try {
    const result = await binding.provider.execute(operation, {requestId:context.requestId,signal})
    if (signal.aborted || binding !== active(handler)) return {outcome:'unknown',reason:'connection_lost'}
    return result
  } catch {
    return {outcome:'unknown',reason:'connection_lost'}
  }
}

/** The loaded manifest scopes setup to the provider itself and use to named consumers. */
export function hostedClientActions(id:string, declaration:unknown, owner:Owner, ensureCurrent:()=>void) {
  if (!declaration || typeof declaration !== 'object' || Array.isArray(declaration) || !pluginIdPattern.test(id)) return undefined
  const config = declaration as {provides?:boolean; consumes?:unknown}
  const consumers = new Set(Array.isArray(config.consumes) ? config.consumes.filter((s):s is string=>typeof s==='string' && pluginIdPattern.test(s)) : [])
  const provides = config.provides === true
  if (!provides && !consumers.size) return undefined
  const own = () => { ensureCurrent(); return active(id) }
  const canUse = (handler:string) => { ensureCurrent(); return consumers.has(handler) }
  return Object.freeze({
    ...(provides ? {
      connect(provider:Provider) {
        ensureCurrent()
        if (!getToken() || getAccount()?.id!==owner.accountId || getAccount()?.tenant_id!==owner.tenantId
            || !Number.isFinite(provider?.expiresAt) || provider.expiresAt<=Date.now()
            || provider.expiresAt>Date.now()+900_000 || typeof provider.execute!=='function'
            || typeof provider.disconnect!=='function' || typeof provider.status!=='function') throw Error('invalid_client_connection')
        const previous=active(id)
        if (previous) throw Error('client_already_connected')
        const binding:Binding={provider,owner,token:getToken(),guard:new AbortController(),used:new Set(),timer:0}
        bindings.set(id,binding)
        binding.timer=window.setTimeout(()=>void release(id,binding),provider.expiresAt-Date.now())
        listen()
      },
      connected:()=>!!own(),
      expiresAt:()=>own()?.provider.expiresAt || 0,
      async status() {const binding=own();if (!binding) throw Error('original_device_not_connected');return binding.provider.status()},
      async disconnect() {const binding=own();if (binding) await release(id,binding)},
    } : {}),
    ...(consumers.size ? {
      available:(handler:string)=>canUse(handler) && !!active(handler),
      async execute(handler:string, operation:Record<string,unknown>, call:Call):Promise<ClientActionReceipt> {
        if (!canUse(handler)) return {outcome:'unavailable',reason:'client_action_not_granted'}
        return executeClientAction(handler,operation,{...owner,requestId:call.requestId,signal:call.signal})
      },
    } : {}),
  })
}
