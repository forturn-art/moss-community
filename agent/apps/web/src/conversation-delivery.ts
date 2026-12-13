export type AnswerQuote = {
  text: string
  messageId: string
  scopeKey: string
  answer: string
  intent: 'ask' | 'revise'
}

/** The existing composer owns persistence and sending; this only adds an editable draft. */
export function appendAnswerQuote(draft: string, quote: AnswerQuote): string {
  if (!quote.text.trim() || !quote.messageId) return draft
  const reference = `[引用的回答](#answer-${encodeURIComponent(quote.messageId)})`
  const excerpt = quote.text.trim().split('\n').map(line => `> ${line}`).join('\n')
  const instruction = quote.intent === 'revise' ? '请修改上面这段，其他内容保持不变。具体要求：' : '关于上面这段，我想进一步了解：'
  return `${draft}${draft ? '\n\n' : ''}${reference}\n\n${excerpt}\n\n${instruction}`
}

export function safeSourceUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null
  try {
    const url = new URL(value)
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return null
    return url.href
  } catch { return null }
}

type DeliveredFile = { id: string; name: string; artifact_id?: string; version?: number; [key: string]: unknown }
const unavailable = new Set(['pending', 'generating', 'running', 'failed', 'error', 'cancelled', 'canceled', 'deleted', 'trashed'])
/** A public file reference is already delivered. Explicitly unfinished references are not. */
export function latestDeliveredFiles(value: unknown): DeliveredFile[] {
  if (!Array.isArray(value)) return []
  const rows = value.filter((file): file is DeliveredFile => Boolean(file && typeof file === 'object'
    && typeof file.id === 'string' && file.id && typeof file.name === 'string' && file.name
    && !unavailable.has(file.status) && !unavailable.has(file.lifecycle)))
  const grouped = new Map<string, DeliveredFile>()
  for (const file of rows) {
    const versioned = typeof file.artifact_id === 'string' && file.artifact_id
      && Number.isInteger(file.version) && (file.version as number) > 0
    // Unknown versions remain separate; array order cannot prove which version is current.
    const key = versioned ? `artifact:${file.artifact_id}` : `file:${file.id}`
    const prior = grouped.get(key)
    if (!prior || (versioned && (file.version as number) > (prior.version as number))) grouped.set(key, file)
  }
  return [...new Map([...grouped.values()].map(file => [file.id, file])).values()]
}

type ToolAttempt = { key: string; label: string; state: string; name?: string; args?: { request_id?: unknown }; full?: string }

/** Reconcile public receipts from live and stored turns without altering the execution history. */
export function reconcileConversationRetries(steps: readonly ToolAttempt[], output?: Record<string, any>): Record<string, any> | undefined {
  const receipt = output?.receipt
  if (!receipt || output?.terminal_complete !== true || steps.find(step => step.key === 'run')?.state !== 'done') return output

  const recorded = Array.isArray(receipt.recovered_calls) ? receipt.recovered_calls : []
  const recoveredKeys = new Set(recorded.map((call: { key?: string }) => call?.key))
  const successfulRequests = new Set<string>()
  const recoveredCalls: { key: string; name: string }[] = []
  const resolvedLabels = new Set<string>()
  for (const step of [...steps].reverse()) {
    const request = step.args?.request_id
    if (!step.name || !/^native:tool:[1-9][0-9]*$/.test(step.key) || typeof request !== 'string' || !request.trim()) continue
    const identity = JSON.stringify([step.name, request])
    if (step.state === 'done' && step.full && step.full.length <= 65536) {
      try {
        const result = JSON.parse(step.full)
        if (result?.ok === true && !result.error && typeof result.evidence_ref === 'string' && result.evidence_ref.trim()) {
          successfulRequests.add(identity)
        }
      } catch { /* An incomplete or malformed result cannot confirm a retry. */ }
    } else if (step.state === 'failed' && successfulRequests.has(identity) && !recoveredKeys.has(step.key)) {
      recoveredKeys.add(step.key)
      recoveredCalls.push({ key: step.key, name: step.name })
      resolvedLabels.add(step.label || step.name)
    }
  }
  if (!recoveredCalls.length) return output

  for (const step of steps) {
    if ((step.state === 'failed' || step.state === 'denied') && !recoveredKeys.has(step.key)) {
      resolvedLabels.delete(step.label || step.name || '')
    }
  }
  const clearedGaps = new Set([...resolvedLabels].map(label => `${label}调用未成功`))
  const gaps = Array.isArray(receipt.gaps) ? receipt.gaps.filter((gap: string) => !clearedGaps.has(gap)) : receipt.gaps
  return { ...output, receipt: { ...receipt, gaps, recovered_calls: [...recorded, ...recoveredCalls.reverse()] } }
}

export function deliveryGaps(output?: Record<string, any>): string[] {
  return Array.isArray(output?.receipt?.gaps)
    ? [...new Set<string>(output.receipt.gaps.filter((gap: unknown): gap is string => typeof gap === 'string' && Boolean(gap.trim())).map((gap: string) => gap.trim()))]
    : []
}

export function copyableAnswer(answer: string, output?: Record<string, any>): string {
  const missing = deliveryGaps(output).filter(gap => !answer.includes(gap))
  return answer + (missing.length ? `\n\n范围与待核对项：\n${missing.map(gap => `- ${gap}`).join('\n')}` : '')
}
