export class BridgeError extends Error {
  constructor(status, code, message, param) {
    super(message); this.status = status; this.code = code; this.param = param;
  }
}

export function safeError(error) {
  if (error instanceof BridgeError) return error;
  // SDK exceptions can carry private provider bodies. Read only an own data
  // classification, never message/cause/accessors or inherited properties.
  let code;
  try {
    const descriptor = error != null ? Object.getOwnPropertyDescriptor(error, 'code') : undefined;
    if (descriptor && Object.hasOwn(descriptor, 'value')) code = descriptor.value;
  } catch {}
  if (nativeCodes.has(code)) return upstreamError(code);
  return new BridgeError(502, 'NATIVE_FAILURE', 'Native model operation failed.');
}

const nativeCodes = new Set(['AUTH', 'MISSING_CREDENTIAL', 'INVALID_CREDENTIAL', 'NO_ADAPTER', 'RATE_LIMIT', 'QUOTA_EXCEEDED', 'CONTEXT_WINDOW_EXCEEDED', 'UNSUPPORTED_OPTION', 'UNSUPPORTED_CONTENT', 'UNSUPPORTED_REASONING_EFFORT', 'TIMEOUT', 'ABORTED', 'TRANSPORT',
  'INVALID_REQUEST', 'REQUEST_EXTENSION', 'EMPTY_RESPONSE', 'MALFORMED_RESPONSE', 'STREAM_CLOSED', 'SERVER']);

export function upstreamError(code) {
  const safe = nativeCodes.has(code) ? code : 'NATIVE_FAILURE';
  const status = safe === 'RATE_LIMIT' ? 429 : safe === 'TIMEOUT' ? 504 : ['INVALID_REQUEST', 'UNSUPPORTED_OPTION', 'UNSUPPORTED_CONTENT', 'UNSUPPORTED_REASONING_EFFORT', 'CONTEXT_WINDOW_EXCEEDED'].includes(safe) ? 400 : 502;
  return new BridgeError(status, safe, `Native model call failed (${safe}).`);
}
