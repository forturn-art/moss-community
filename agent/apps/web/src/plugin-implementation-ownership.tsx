/** Manifest-owned source facts, not permissions, runtime bindings or an execution path. */
const kinds:Record<string,string>={plugin_specific:'插件专用实现',platform_foundation:'合理平台职责',compatibility_bridge:'兼容桥',repository_coupling:'仓库路径耦合',historical_reference:'历史引用'}
const statuses:Record<string,string>={pending_migration:'登记待迁出',pending_decision:'待决策',retained:'继续保留',unconnected:'尚未接入',removed:'已退出',migrated:'已迁入插件'}
type Item={id:string;label:string;owner:string;locations:string[];kind:string;status:string;exit_condition:string}
type Catalog={schema_version:1;coverage:'partial'|'complete';reviewed_at:string;items:Item[]}

export function PluginImplementationOwnership({catalog}:{catalog?:Catalog}){
 return <article className="pg-panel">
  <div className="pg-heading"><div><h3>遗留实现</h3></div></div>
  {!catalog?<p>未登记实现归属，尚不能判断遗留范围。</p>:<>
   <p>{catalog.coverage==='partial'?'部分源码核对；未列出的实现仍需核验。':'已声明全范围核对；仍需对应实际运行与独立验收。'}</p>
   {catalog.items.length===0?<p>本次未列出条目，不据此认定已解耦。</p>:<>
    <div className="pg-table-scroll"><table aria-label="实现归属清单"><thead><tr>{['内容','归属','维护位置','性质','状态'].map(label=><th key={label} style={{padding:'9px 12px'}}>{label}</th>)}</tr></thead><tbody>
     {catalog.items.map(item=><tr key={item.id}><td>{item.label}</td><td>{item.owner}</td><td>{item.locations.map(location=><div key={location}>{location}</div>)}</td><td>{kinds[item.kind]||'未识别性质'}</td><td><span className={`pg-tag ${['pending_migration','pending_decision','unconnected'].includes(item.status)?'warn':''}`}>{statuses[item.status]||'未核验'}</span></td></tr>)}
    </tbody></table></div>
    <details style={{marginTop:16}}><summary>迁移与保留条件</summary>{catalog.items.map(item=><div key={item.id} style={{marginTop:12}}><strong>{item.label}</strong><p>{item.exit_condition}</p></div>)}</details>
   </>}
   <p className="muted">源码核对时间：{new Date(catalog.reviewed_at).toLocaleString('zh-CN',{hour12:false})}。位置仅用于定位，不读取或执行文件。</p>
  </>}
 </article>
}
