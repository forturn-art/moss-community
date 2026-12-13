import { createHash } from 'node:crypto'
import { lstatSync, readFileSync, realpathSync } from 'node:fs'
import { basename, dirname, resolve } from 'node:path'

const digest = bytes => createHash('sha256').update(bytes).digest('hex')
const sha256 = /^[a-f0-9]{64}$/
const id = /^[a-z][a-z0-9_-]{0,63}$/
const js = /^[\w-][\w.-]*\.js$/
const css = /^[\w-][\w.-]*\.css$/

function checkedFile(path, limit) {
  if (resolve(path) !== realpathSync(path)) throw new Error('development UI input must be a regular file')
  const stat = lstatSync(path)
  if (!stat.isFile() || stat.size > limit) throw new Error('development UI input size or type invalid')
  return readFileSync(path)
}

// Build-only input. The browser cannot select files or invent an override.
export function buildDevelopmentPluginUi(receipt = process.env.DSH_SOURCE_DEV_UI_RECEIPT) {
  const replacements = {}
  const files = new Map()
  if (!receipt) return { replacements, files }
  const directory = dirname(resolve(receipt))
  const spec = JSON.parse(checkedFile(resolve(receipt), 65536))
  if (spec.schema !== 'dsh-source-development-ui/v1' || !Array.isArray(spec.entries) || spec.entries.length > 8) {
    throw new Error('development UI manifest invalid')
  }
  for (const entry of spec.entries) {
    const { plugin, revision, view, mount, module, method = "", assets } = entry
    if (typeof plugin !== 'string' || typeof mount !== 'string' || !id.test(plugin) || !sha256.test(revision) || !['front', 'admin'].includes(view)
      || (method !== '' && (typeof method !== 'string' || !id.test(method)))
      || !/^[a-zA-Z_$][\w$]{0,79}$/.test(mount) || !js.test(module) || module.includes('..')
      || !Array.isArray(assets) || assets.length > 8) {
      throw new Error('development UI entry invalid')
    }
    const members = new Map()
    for (const { name, sha, source } of assets) {
      if (!(name === module || css.test(name)) || name.includes('..') || members.has(name)
        || !sha256.test(sha) || !/^[a-zA-Z0-9_-]+\/[a-zA-Z0-9_.-]+$/.test(source)
        || basename(source) !== name) {
        throw new Error('development UI asset declaration invalid')
      }
      const bytes = checkedFile(resolve(directory, source), 4 * 1024 * 1024)
      if (digest(bytes) !== sha) throw new Error('development UI asset digest changed')
      members.set(name, { sha, bytes })
    }
    if (!members.has(module)) throw new Error('development UI module absent')
    const key = [plugin, revision, view, method, mount, module].join('/')
    if (Object.hasOwn(replacements, key)) throw new Error('development UI entry repeated')
    const bundle = digest(JSON.stringify([key, [...members].sort().map(([name, asset]) => [name, asset.sha])]))
    for (const [name, asset] of members) {
      files.set(`assets/development-plugin-ui/${bundle}/${name}`, asset.bytes)
    }
    replacements[key] = `assets/development-plugin-ui/${bundle}/${module}`
  }
  return { replacements, files }
}
