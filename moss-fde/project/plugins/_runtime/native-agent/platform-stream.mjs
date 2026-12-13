/** Platform-owned provider in the complete SDK's existing llm registry. */
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {readFile} from 'node:fs/promises';

export async function installPlatformStream(ctx, {anchor, model, stream, resolveModel, imageRequestPricing}) {
  const require = createRequire(anchor);
  const packageInfo = JSON.parse(await readFile(require.resolve('@deepseek-ai/dsh-llm/package.json'), 'utf8'));
  if (packageInfo.version !== '0.2.1-alpha.2') throw new Error('UNSUPPORTED_NATIVE_VERSION');
  const {LlmAdapter, resolveRetryPolicy} = await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-llm')).href);
  if (!model || typeof model.id !== 'string' || typeof stream !== 'function') {
    throw new TypeError('trusted model metadata and streaming callback required');
  }
  const route = 'product-platform';
  const frozen = structuredClone({...model, provider: route});
  const retry = resolveRetryPolicy({mode: 'normal', maxRetries: 0}, 'product-platform');
  class PlatformAdapter extends LlmAdapter {
    providerInfo() { return {id: route, name: 'Platform model'}; }
    providerRetryPolicy() { return retry; }
    async listModels() { return [structuredClone(frozen)]; }
    async resolveModel(provider, id, signal) {
      signal?.throwIfAborted();
      if (provider !== route || id !== frozen.id) throw new Error('MODEL_ROUTE_NOT_ALLOWED');
      return structuredClone(resolveModel ? await resolveModel(provider, id, signal) : frozen);
    }
    imageRequestPricing(provider,id) { return imageRequestPricing?.(provider,id); }
    async *stream(options) {
      await this.resolveModel(options.provider, options.model, options.signal);
      const source = await stream(options);
      if (!source?.[Symbol.asyncIterator]) throw new TypeError('platform callback must return an async stream');
      for await (const chunk of source) {
        options.signal?.throwIfAborted();
        yield chunk;
      }
    }
  }
  return ctx.llm.registerAdapter([route], new PlatformAdapter());
}
