/** Public plugin document declarations; no content, identity or filesystem path is copied here. */
export type PersonalDocumentMount = {id:string; name:string; pluginId:string; protected:true; hidden:boolean; context:Record<string,unknown>}
const record=(value:unknown):value is Record<string,any>=>!!value&&typeof value==='object'&&!Array.isArray(value)
const safeId=(value:unknown):value is string=>typeof value==='string'&&/^[a-zA-Z0-9_-]{1,100}$/.test(value)
export function personalDocumentMounts(plugins:unknown, projects:unknown, folder:string|null, permissions:string[], showHidden:boolean):PersonalDocumentMount[]{
  if(!Array.isArray(plugins)||!Array.isArray(projects))return []
  const result:PersonalDocumentMount[]=[],seen=new Set<string>()
  for(const plugin of plugins){
    if(!record(plugin)||!safeId(plugin.plugin_type)||!Array.isArray(plugin.hosting?.personal_documents))continue
    for(const doc of plugin.hosting.personal_documents){
      if(!record(doc)||!safeId(doc.id)||typeof doc.name!=='string'||!doc.name.endsWith('.md')||doc.name.length>100||/[\\/\u0000-\u001f]/.test(doc.name)||doc.name.startsWith('.'))continue
      if(!['root','project'].includes(doc.scope)||doc.hidden===true&&!showHidden||!record(doc.context))continue
      if(!Array.isArray(doc.required_permissions)||!doc.required_permissions.every((p:unknown)=>typeof p==='string'&&!!p&&p.trim()===p&&permissions.includes(p)))continue
      if(Object.entries(doc.context).some(([key,value])=>['tenant_id','account_id','permissions','project_id','url','__proto__','constructor'].includes(key)||typeof value!=='string'||value.length>100))continue
      const targets=doc.scope==='root'?(folder===null?[null]:[]):projects.filter(p=>record(p)&&typeof p.id==='string'&&p.folder_id&&p.folder_id===folder)
      for(const project of targets){
        const id=`${plugin.plugin_type}:${doc.id}:${project?.id??'root'}`
        if(seen.has(id))continue
        seen.add(id);result.push({id,name:doc.name,pluginId:plugin.plugin_type,protected:true,hidden:doc.hidden===true,context:{...doc.context,...(project?{project_id:project.id}:{})}})
      }
    }
  }
  return result
}
