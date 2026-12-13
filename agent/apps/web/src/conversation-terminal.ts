export interface ConversationTurnLock {
  busy: boolean
  terminal_id: string | null
}

const TERMINAL_STORAGE_KEY = 'dsh.conversation-terminal.v1'

function secureRandomHex(bytes: number): string | null {
  const values = new Uint8Array(bytes)
  if (!globalThis.crypto?.getRandomValues) return null
  globalThis.crypto.getRandomValues(values)
  return Array.from(values, value => value.toString(16).padStart(2, '0')).join('')
}

/** The same answer ID is kept until its receipt is known, including on LAN HTTP. */
export function createConversationAnswerId(): string {
  if (typeof globalThis.crypto?.randomUUID === 'function') return globalThis.crypto.randomUUID()
  const hex = secureRandomHex(16)
  if (!hex) throw new Error('无法生成答复编号')
  // RFC 4122 version 4 and variant bits, from the same secure bytes on HTTP.
  const variant = ((parseInt(hex[16], 16) & 3) | 8).toString(16)
  return [hex.slice(0, 8), hex.slice(8, 12), '4' + hex.slice(13, 16),
    variant + hex.slice(17, 20), hex.slice(20)].join('-')
}

function nonSecretRandomHex(bytes: number): string {
  const secure = secureRandomHex(bytes)
  if (secure) return secure
  const values = new Uint8Array(bytes)
  for (let index = 0; index < values.length; index += 1) values[index] = Math.floor(Math.random() * 256)
  return Array.from(values, value => value.toString(16).padStart(2, '0')).join('')
}

let inMemoryTerminalId: string | null = null

/** A tab-local marker for showing which browser tab started a turn. It is not identity or authorization. */
export function getConversationTerminalId(): string {
  if (typeof window === 'undefined') return 'server-render'
  if (inMemoryTerminalId) return inMemoryTerminalId
  try {
    const navigation=window.performance?.getEntriesByType('navigation')[0] as PerformanceNavigationTiming|undefined
    if(navigation&&navigation.type!=='reload'){clearOriginalTurnControls();window.sessionStorage.removeItem(TERMINAL_STORAGE_KEY)}
    const saved = window.sessionStorage.getItem(TERMINAL_STORAGE_KEY)
    if (saved && /^[a-f0-9]{32}$/.test(saved)) { inMemoryTerminalId = saved; return saved }
    const created = nonSecretRandomHex(16)
    inMemoryTerminalId = created
    window.sessionStorage.setItem(TERMINAL_STORAGE_KEY, created)
    return created
  } catch {
    inMemoryTerminalId = nonSecretRandomHex(16)
    return inMemoryTerminalId
  }
}

/** Per-turn secret; recovery is restricted to the original tab and exact authenticated run. */
export function createConversationControlToken(): string {
  const token = secureRandomHex(32)
  if (!token) throw new Error('当前环境无法安全生成控制凭据，请使用支持安全随机数的浏览器后重试。')
  return token
}

export function isConversationBusyForThisTab(
  lock: ConversationTurnLock | null | undefined,
  terminalId: string,
  hasCurrentControlToken: boolean,
): boolean {
  return Boolean(lock?.busy && !(hasCurrentControlToken && lock.terminal_id === terminalId))
}

/** A busy turn proves active processing, not how many devices are logged in. */
export function conversationBusyMessage(lock: ConversationTurnLock | null | undefined, terminalId: string): string {
  if (lock?.terminal_id === terminalId) return '当前页面发起的请求仍在处理，请等待处理结束后再发送。'
  if (lock?.terminal_id) return '另一个页面或终端正在处理此对话，请等待处理结束后再操作。'
  return '此对话仍有请求正在处理，暂时无法操作。'
}

const CONTROL_PREFIX='dsh.original-turn-control.v1:'
let controlEpoch=0
export const conversationControlEpoch=()=>controlEpoch
const controlKey=(owner:string,terminal:string,cid:string)=>CONTROL_PREFIX+JSON.stringify([owner,terminal,cid])
export function persistOriginalTurnControl(owner:string,terminal:string,cid:string,runId:string,token:string) {
  if(!owner||!terminal||!cid||!runId||!/^[a-f0-9]{64}$/.test(token))return
  try { window.sessionStorage.setItem(controlKey(owner,terminal,cid),JSON.stringify({runId,token})) } catch {/* Memory control remains valid if browser storage is unavailable. */}
}
export function readOriginalTurnControl(owner:string,terminal:string,cid:string,runId:string):{token:string;accepted:true;runId:string}|null {
  try {
    // New/duplicated documents may inherit sessionStorage; they cannot acquire the original tab's turn.
    const navigation=window.performance?.getEntriesByType('navigation')[0] as PerformanceNavigationTiming|undefined
    if(navigation?.type!=='reload')return null
    const saved=JSON.parse(window.sessionStorage.getItem(controlKey(owner,terminal,cid))||'null')
    return saved?.runId===runId&&/^[a-f0-9]{64}$/.test(saved.token)?{token:saved.token,accepted:true,runId}:null
  }catch{return null}
}
export function clearOriginalTurnControl(owner:string,terminal:string,cid:string) {
  try {window.sessionStorage.removeItem(controlKey(owner,terminal,cid))} catch {}
}
export function clearOriginalTurnControls() {
  controlEpoch++
  try {const storage=window.sessionStorage;for(let i=storage.length-1;i>=0;i--){const key=storage.key(i);if(key&&(key.startsWith(CONTROL_PREFIX)||key.startsWith('dsh_interaction_draft:')))storage.removeItem(key)}}catch{}
}
