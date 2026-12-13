/** Private platform dictionary loader; caller supplies fixed trusted module imports. */
export function createPlatformDictionary({namespace,generation,base,loaders}){
const clients=new WeakMap();
/** Chinese is synchronous; only the requested fixed data chunk is imported. */
return async function register(client,locale='zh-Hans'){
 client.getLocale();
 let state=clients.get(client);
 if(!state){
  state={pending:new Map()};clients.set(client,state);
  client.setNamespaceGeneration(namespace,generation);
  client.registerBundle(namespace,generation,{schema_version:1,namespace,locale:'zh-Hans',resource_version:generation,messages:base});
 }
 if(locale==='zh-Hans')return;
 if(!Object.prototype.hasOwnProperty.call(loaders,locale))throw Error('unsupported_platform_locale');
 if(!state.pending.has(locale)){
  const pending=loaders[locale]().then(bundle=>{client.getLocale();client.registerBundle(namespace,generation,bundle);});
  state.pending.set(locale,pending);
  pending.catch(()=>{if(state.pending.get(locale)===pending)state.pending.delete(locale);});
 }
 await state.pending.get(locale);
}
;
}
