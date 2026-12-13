#!/usr/bin/env node
import { createReadStream } from 'node:fs';
import { createNativeRuntime } from '../src/native.mjs';
import { createBridgeServer, parseStartupCapacity } from '../src/server.mjs';
import { safeError, BridgeError } from '../src/errors.mjs';

let bridge, runtime, parentLifetime, shuttingDown = false;
async function shutdown(code) {
  if (shuttingDown) return;
  shuttingDown = true;
  parentLifetime?.destroy();
  const force = setTimeout(() => process.exit(code), 5000);
  try { await bridge?.close(); await runtime?.close(); } catch { code = 1; }
  clearTimeout(force);
  process.exit(code);
}
process.once('SIGTERM', () => { void shutdown(0); });
process.once('SIGINT', () => { void shutdown(0); });
process.once('uncaughtException', () => { process.stderr.write('{"event":"failed","code":"UNCAUGHT_FAILURE"}\n'); void shutdown(1); });
process.once('unhandledRejection', () => { process.stderr.write('{"event":"failed","code":"UNHANDLED_FAILURE"}\n'); void shutdown(1); });

const startup = setTimeout(() => { process.stderr.write('{"event":"failed","code":"STARTUP_TIMEOUT"}\n'); void shutdown(1); }, 20000);
try {
  const parentFd = process.env.DSH_OWNED_PARENT_FD;
  if (parentFd !== undefined) {
    if (!/^[0-9]{1,8}$/.test(parentFd) || Number(parentFd) < 3) throw new BridgeError(503, 'INVALID_PARENT_LIFETIME', 'Invalid owner channel.');
    parentLifetime = createReadStream(null, { fd: Number(parentFd), autoClose: true });
    parentLifetime.on('data', () => { void shutdown(1); });
    parentLifetime.once('end', () => { void shutdown(0); });
    parentLifetime.once('error', () => { void shutdown(1); });
  }
  if (process.argv.length !== 2) throw new BridgeError(503, 'INVALID_ARGUMENTS', 'Bridge accepts environment configuration only.');
  const port = Number(process.env.PLUGIN_MODEL_BRIDGE_PORT);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new BridgeError(503, 'INVALID_PORT', 'PLUGIN_MODEL_BRIDGE_PORT must be a valid TCP port.');
  // 平台目录由可信父进程经环境注入（JSON 数组，元素为 {id, provider, model}）；缺省空数组。
  const rawCatalog = process.env.PLUGIN_MODEL_BRIDGE_CATALOG;
  let catalog = [];
  if (rawCatalog !== undefined && rawCatalog !== '') {
    try { catalog = JSON.parse(rawCatalog); } catch { throw new BridgeError(503, 'INVALID_CATALOG', 'PLUGIN_MODEL_BRIDGE_CATALOG must be a JSON array.'); }
  }
  const startupCapacity = parseStartupCapacity(process.env.PLUGIN_MODEL_BRIDGE_CAPACITY);
  runtime = await createNativeRuntime({ productRoot: process.env.DSH_PRODUCT_ROOT, installationRoot:process.env.PLUGIN_MODEL_BRIDGE_INSTALLATION_ROOT });
  bridge = createBridgeServer({ runtime, token: process.env.PLUGIN_MODEL_BRIDGE_TOKEN, controlToken: process.env.PLUGIN_MODEL_BRIDGE_CONTROL_TOKEN, instanceId: process.env.PLUGIN_MODEL_BRIDGE_INSTANCE, catalog, ...startupCapacity });
  await bridge.listen(port);
  try {
    const metadata = await bridge.initialize();
    process.stdout.write(JSON.stringify({ event: 'ready', ready: true, main_model: metadata,native_installation:runtime.installation }) + '\n');
  } finally { clearTimeout(startup); }
} catch (e) {
  clearTimeout(startup);
  process.stderr.write(JSON.stringify({ event: 'failed', code: safeError(e).code }) + '\n');
  await shutdown(1);
}
