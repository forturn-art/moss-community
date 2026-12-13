export type VoiceCleanupResult = {
  rawText: string
  cleanedText: string | null
  status: 'cleaned' | 'raw_fallback'
  reason?: string
}

export type VoiceContext = {
  id: number
  accountKey: string
  token: string
  conversationId: string | null
  project: string | null
  cancelled?: boolean
}

export type MobileInputMode = 'text' | 'voice'

export function mobileInputModeTransition(mode: MobileInputMode): {
  mode: MobileInputMode
  requestMicrophone: boolean
  cancelActiveVoice: boolean
  focusTextInput: boolean
} {
  return mode === 'text'
    ? { mode: 'voice', requestMicrophone: true, cancelActiveVoice: false, focusTextInput: false }
    : { mode: 'text', requestMicrophone: false, cancelActiveVoice: true, focusTextInput: true }
}

export type VoiceDraftRecord = {
  rawText: string
  rawEditedText: string | null
  cleanedText: string | null
  cleanedEditedText: string | null
  selected: 'raw' | 'cleaned'
  selectedOriginal: boolean
  start: number
  appliedText: string
  editRevision: number
  reason?: string
}

export const VOICE_UPLOAD_LIMIT_BYTES = 2 * 1024 * 1024

export function isVoiceUploadWithinLimit(byteLength: number): boolean {
  return Number.isSafeInteger(byteLength) && byteLength >= 0 && byteLength <= VOICE_UPLOAD_LIMIT_BYTES
}

export function voiceDraftKey(accountKey: string, conversationId: string | null, project?: string | null): string {
  return JSON.stringify([accountKey, conversationId || '__new__', conversationId ? null : project || null])
}

export function voiceCleanupPreferenceKey(accountKey: string): string {
  return `dsh_voice_cleanup:${accountKey}`
}

export function isVoiceContextCurrent(expected: VoiceContext, current: VoiceContext): boolean {
  return !expected.cancelled && expected.id === current.id && expected.accountKey === current.accountKey &&
    expected.token === current.token && expected.conversationId === current.conversationId && expected.project === current.project
}

export function insertVoiceText(
  currentText: string,
  originalText: string,
  originalStart: number,
  originalEnd: number,
  insertedText: string,
  currentStart?: number,
  currentEnd?: number,
): { text: string; start: number; end: number } {
  const clamp = (value: number, limit: number) => Math.max(0, Math.min(limit, Number.isFinite(value) ? value : limit))
  const start = currentText === originalText
    ? clamp(originalStart, currentText.length)
    : clamp(currentStart ?? currentText.length, currentText.length)
  const end = currentText === originalText
    ? clamp(Math.max(originalStart, originalEnd), currentText.length)
    : clamp(Math.max(start, currentEnd ?? start), currentText.length)
  return {
    text: currentText.slice(0, start) + insertedText + currentText.slice(end),
    start,
    end: start + insertedText.length,
  }
}

export function replaceVoiceText(
  currentText: string,
  startHint: number,
  previousText: string,
  nextText: string,
): { text: string; start: number; end: number; applied: boolean } {
  if (!previousText) {
    const start = Math.max(0, Math.min(currentText.length, startHint))
    return { text: currentText.slice(0, start) + nextText + currentText.slice(start), start, end: start + nextText.length, applied: true }
  }
  let start = startHint
  if (currentText.slice(start, start + previousText.length) !== previousText) {
    start = currentText.indexOf(previousText)
    if (start < 0 || currentText.indexOf(previousText, start + previousText.length) >= 0) {
      return { text: currentText, start: startHint, end: startHint + previousText.length, applied: false }
    }
  }
  return {
    text: currentText.slice(0, start) + nextText + currentText.slice(start + previousText.length),
    start,
    end: start + nextText.length,
    applied: true,
  }
}

export function trackVoiceTextEdit(
  previousText: string,
  nextText: string,
  draft: { start: number; appliedText: string },
): { start: number; appliedText: string } {
  if (previousText === nextText) return draft
  let prefix = 0
  while (prefix < previousText.length && prefix < nextText.length && previousText[prefix] === nextText[prefix]) prefix += 1
  let suffix = 0
  while (
    suffix < previousText.length - prefix && suffix < nextText.length - prefix &&
    previousText[previousText.length - 1 - suffix] === nextText[nextText.length - 1 - suffix]
  ) suffix += 1

  const previousEnd = previousText.length - suffix
  const nextEnd = nextText.length - suffix
  const voiceEnd = draft.start + draft.appliedText.length
  const delta = nextEnd - previousEnd
  if (!draft.appliedText && prefix === draft.start) return { start: draft.start, appliedText: nextText.slice(prefix, nextEnd) }
  if (previousEnd <= draft.start) return { ...draft, start: draft.start + delta }
  if (prefix >= voiceEnd) return draft

  const start = Math.min(draft.start, prefix)
  const end = voiceEnd <= previousEnd ? nextEnd : voiceEnd + delta
  return { start, appliedText: nextText.slice(start, Math.max(start, end)) }
}

export function updateVoiceDraftText(previousText: string, nextText: string, draft: VoiceDraftRecord): VoiceDraftRecord {
  const range = trackVoiceTextEdit(previousText, nextText, draft)
  if (range.appliedText === draft.appliedText) return { ...draft, ...range }
  return {
    ...draft,
    ...range,
    rawEditedText: draft.selected === 'raw' ? range.appliedText : draft.rawEditedText,
    cleanedEditedText: draft.selected === 'cleaned' ? range.appliedText : draft.cleanedEditedText,
    selectedOriginal: false,
    editRevision: draft.editRevision + 1,
  }
}

export function voiceVariantText(draft: VoiceDraftRecord, variant: 'raw' | 'cleaned', original = false): string | null {
  if (variant === 'raw') return original ? draft.rawText : draft.rawEditedText ?? draft.rawText
  return original ? draft.cleanedText : draft.cleanedEditedText ?? draft.cleanedText
}

export function selectVoiceDraftVariant(draft: VoiceDraftRecord, variant: 'raw' | 'cleaned', original = false): VoiceDraftRecord {
  const changed = draft.selected !== variant || draft.selectedOriginal !== original
  return {
    ...draft,
    selected: variant,
    selectedOriginal: original,
    editRevision: draft.editRevision + (changed ? 1 : 0),
  }
}

export function applyVoiceCleanupDraft(
  draft: VoiceDraftRecord,
  cleanedText: string,
  requestedRevision: number,
): { draft: VoiceDraftRecord; applyToInput: boolean } {
  const applyToInput = draft.editRevision === requestedRevision
  return {
    draft: {
      ...draft,
      cleanedText,
      selected: applyToInput ? 'cleaned' : draft.selected,
      selectedOriginal: applyToInput ? false : draft.selectedOriginal,
      appliedText: applyToInput ? cleanedText : draft.appliedText,
      reason: undefined,
    },
    applyToInput,
  }
}

export function resolveVoiceCleanup(rawText: string, response: unknown): VoiceCleanupResult {
  const raw = rawText.trim()
  if (!raw) return { rawText, cleanedText: null, status: 'raw_fallback', reason: '没有可用的识别文本。' }
  const body = response && typeof response === 'object' ? response as Record<string, unknown> : {}
  const reason = typeof body.reason === 'string' && body.reason.trim() ? body.reason.trim() : undefined
  const explicitMode = body.mode === 'faithful_cleanup'
  const exactRawText = body.raw_text === rawText

  if (explicitMode && exactRawText && body.status === 'cleaned' && typeof body.text === 'string' && body.text.trim()) {
    return { rawText, cleanedText: body.text.trim(), status: 'cleaned' }
  }
  if (explicitMode && exactRawText && body.status === 'raw_fallback') {
    return { rawText, cleanedText: null, status: 'raw_fallback', reason: reason || '整理暂不可用，已保留原文。' }
  }
  return {
    rawText,
    cleanedText: null,
    status: 'raw_fallback',
    reason: '当前后台未确认保真整理，已保留识别原文。',
  }
}
