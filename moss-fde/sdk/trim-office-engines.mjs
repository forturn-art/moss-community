// The upstream wrapper also serves non-rendering operations. Keep its JS and
// dependencies, excluding the optional Office engines with bundled demo data.
import { readFileSync, writeFileSync } from 'node:fs';

const path = new URL('./package-lock.json', import.meta.url);
const lock = JSON.parse(readFileSync(path, 'utf8'));
const wrapper = '@deepseek-ai/libreoffice-kit';
const entry = lock.packages[`node_modules/${wrapper}`];
if (!entry) throw new Error('LibreOffice wrapper changed; review the SDK lock.');

const prefix = `${wrapper}-`;
for (const name of Object.keys(entry.optionalDependencies ?? {})) {
  if (name.startsWith(prefix)) delete entry.optionalDependencies[name];
}
if (entry.optionalDependencies && !Object.keys(entry.optionalDependencies).length) {
  delete entry.optionalDependencies;
}
for (const [name, pkg] of Object.entries(lock.packages)) {
  const dependencies = {...pkg.dependencies, ...pkg.optionalDependencies, ...pkg.peerDependencies};
  if (Object.keys(dependencies).some(dep => dep.startsWith(prefix))) {
    throw new Error(`Office engine required by ${name}; review before publishing.`);
  }
  if (name.split('node_modules/').at(-1).startsWith(prefix)) delete lock.packages[name];
}
writeFileSync(path, `${JSON.stringify(lock, null, 2)}\n`);
