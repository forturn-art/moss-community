// Versioned native events are replayable. Keep one cursor per accepted stream.
export function createNativeEventCursor() {
  let runId = ''
  let lastSeq = -1
  let versioned = false
  let runState = ''
  let hasOutput = false
  return {
    runId: () => runId,
    lastSeq: () => lastSeq,
    accept(event: Record<string, unknown>): boolean {
      if (event.schema_version !== 1) return !versioned
      versioned = true
      const id = event.run_id
      const seq = event.seq
      if (typeof id !== 'string' || !id || typeof seq !== 'number' || !Number.isSafeInteger(seq) || seq < 0) return false
      if (runId && id !== runId) return false
      if (seq <= lastSeq) return false
      runId = id
      lastSeq = seq
      if (event.type === 'run_state' && typeof event.state === 'string') runState = event.state
      if (event.type === 'output' && event.output && typeof event.output === 'object') hasOutput = true
      return true
    },
    outcome(): 'legacy' | 'ok' | 'needs_input' | 'failed' | 'cancelled' | 'stopping' | 'unknown' {
      if (!versioned) return 'legacy'
      if (runState === 'cancelled' || runState === 'stopping') return runState
      if (runState === 'needs_input') return hasOutput ? 'needs_input' : 'unknown'
      if (runState && runState !== 'ok') return 'failed'
      return runState === 'ok' && hasOutput ? 'ok' : 'unknown'
    },
  }
}
