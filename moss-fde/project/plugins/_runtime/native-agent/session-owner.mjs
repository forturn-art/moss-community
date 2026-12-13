/**
 * Open an agent through the official registry; never recreate a persisted ID.
 * `restore` is chosen by the trusted product session binding, not by the model.
 * Callers own the returned handle and must await dispose before process teardown.
 */
export async function openAgent(ctx, {sessionId, restore = false, meta, seed, inheritedEventCount, agentOptions, setup, signal}) {
  if (typeof sessionId !== 'string' || !/^[A-Za-z0-9_-]{1,160}$/.test(sessionId)) {
    throw new TypeError('invalid product session id');
  }
  if (typeof restore !== 'boolean') throw new TypeError('restore must be explicit');
  if (restore && (seed !== undefined || inheritedEventCount !== undefined)) throw new TypeError('resume cannot replace history');
  const options = {agentOptions, setup, signal};
  return restore
    ? ctx.agents.resume({resumeSessionId: sessionId, ...options})
    : ctx.agents.create({sessionId, meta, seed, inheritedEventCount, ...options});
}
