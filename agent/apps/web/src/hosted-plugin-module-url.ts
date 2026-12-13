/** Content-versioned namespaces also version relative ESM imports and assets. */
export function hostedPluginModuleUrl(pluginId:string,ui:{module?:unknown;asset_revision?:unknown}):string {
 if(typeof pluginId!=='string'||!/^[a-z][a-z0-9_-]{0,63}$/.test(pluginId)||typeof ui?.module!=='string'||!/^assets\/[\w.-]+\.js$/.test(ui.module)||ui.module.includes('..'))throw Error('插件页面声明无效')
 const prefix=`/api/v1/hosted-plugins/${encodeURIComponent(pluginId)}`
 if(Object.prototype.hasOwnProperty.call(ui,'asset_revision')){
  if(typeof ui.asset_revision!=='string'||!/^[a-f0-9]{64}$/.test(ui.asset_revision))throw Error('插件页面版本无效，请刷新后重试')
  return `${prefix}/asset-bundles/${ui.asset_revision}/${ui.module.slice('assets/'.length)}`
 }
 return `${prefix}/${ui.module}`
}


// Only the full hosted view can opt in, after it has validated its live identity.
declare const __DSH_SOURCE_DEV_UI__: Readonly<Record<string, string>>

export function hostedPluginViewModuleUrl(
  pluginId: string,
  ui: {module?: unknown; asset_revision?: unknown},
  view: string,
  mountName: string,
  methodId: string | undefined,
  eligible: boolean,
): string {
  const published = hostedPluginModuleUrl(pluginId, ui)
  if (!eligible || typeof __DSH_SOURCE_DEV_UI__ === 'undefined') return published
  const file = (ui.module as string).slice('assets/'.length)
  const key = [pluginId, ui.asset_revision, view, methodId || '', mountName, file].join('/')
  const replacement = __DSH_SOURCE_DEV_UI__[key]
  return replacement ? import.meta.env.BASE_URL + replacement : published
}
