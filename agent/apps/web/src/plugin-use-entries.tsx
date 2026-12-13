import {useEffect,useRef,useState} from 'react'
import type {GovernanceRequest} from './plugin-governance'
import {PLUGIN_DISPLAY_CHANGED} from './plugin-display'

const endpoint='/api/v1/plugin-governance/use-entries'
const workbenchSurface='workbench'
const columns=[
  [workbenchSurface,'工作台'],['conversation','普通对话'],['bot','Bot 网页'],['wechat','IM 私聊'],
] as const
type Surface=(typeof columns)[number][0]
type EntryStatus='available'|'disabled'|'unavailable'|'unconnected'|'not_applicable'
type EntryCell={enabled:boolean|null;status:EntryStatus;reason:string}
type Entry={id:string;name:string;category:string;revision:number;surfaces:Record<Surface,EntryCell>}
const hasChineseName=(name:string)=>/\p{Script=Han}/u.test(name)
const displayName=(row:Entry)=>hasChineseName(row.name)?row.name:'待补中文名'
const displayCategory=(category:string)=>/^(系统插件|对话插件)(?:[（(]|$)/.test(category)?'':category
const statuses:Record<EntryStatus,string>={available:'已开放',disabled:'未开放',unavailable:'暂不可用',unconnected:'未接入',not_applicable:'不适用'}

export function PluginUseEntries({request,assetId,disabled=false,onChanged,refreshRevision}:{
  request:GovernanceRequest;assetId?:string;disabled?:boolean;onChanged?:()=>void;refreshRevision?:number;
}) {
  const [entries,setEntries]=useState<Entry[]>([])
  const [query,setQuery]=useState('')
  const [filter,setFilter]=useState<Surface|'all'>('all')
  const [loading,setLoading]=useState(true)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const [pending,setPending]=useState<Set<string>>(new Set())
  const busy=useRef(new Set<string>())
  const life=useRef(0)
  const url=(id:string)=>endpoint+'/'+encodeURIComponent(id)

  async function load(generation:number) {
    setLoading(true);setError('')
    try{
      const data=await request(assetId?url(assetId):endpoint)
      if(generation!==life.current)return
      setEntries(assetId?[data]:data.entries)
    }catch(e){
      if(generation===life.current)setError(e instanceof Error?e.message:'读取入口设置失败')
    }finally{if(generation===life.current)setLoading(false)}
  }
  useEffect(()=>{
    void load(++life.current)
    return ()=>{life.current++}
  },[assetId,request,refreshRevision])

  async function update(row:Entry,surface:Surface,enabled:boolean) {
    if(disabled||busy.current.has(row.id))return
    const generation=life.current
    busy.current.add(row.id);setPending(new Set(busy.current));setError('');setNotice('')
    const read=async()=>{
      const latest:Entry=await request(url(row.id))
      if(generation===life.current)setEntries(items=>items.map(next=>next.id===row.id?latest:next))
      return latest
    }
    try{
      await request(url(row.id),{method:'PATCH',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({surface,enabled,expected_revision:row.revision})})
      const latest=await read()
      if(generation!==life.current)return
      onChanged?.()
      window.dispatchEvent(new CustomEvent(PLUGIN_DISPLAY_CHANGED))
      if(latest.surfaces[surface].enabled!==enabled){
        setError('保存后入口设置又被修改，已显示最新值。')
      }else setNotice('已保存并核对 '+displayName(row)+' 的入口设置。')
    }catch(e){
      if(generation!==life.current)return
      let refreshed=false
      try{await read();refreshed=true;onChanged?.()}catch{/* Keep the last visible value until a successful read. */}
      if(generation!==life.current)return
      const conflict=(e as {status?:number})?.status===409
      setError(conflict&&refreshed?'入口设置已被其他操作修改，已显示最新值。':(e instanceof Error?e.message:'保存结果未确认')+(refreshed?' 已重新读取。':' 请刷新核对。'))
    }finally{
      busy.current.delete(row.id)
      if(generation===life.current)setPending(new Set(busy.current))
    }
  }

  function renderCell(row:Entry,surface:Surface,label:string) {
    const cell=row.surfaces[surface]
    if(cell.enabled===null)return <span className="muted" aria-label={statuses[cell.status]} title={cell.reason}>—</span>
    const control=<input type="checkbox" role="switch" className="pg-entry-switch"
      aria-label={displayName(row)+(hasChineseName(row.name)?'':'（'+row.id+'）')+' · '+label} checked={cell.enabled} disabled={disabled||pending.has(row.id)}
      onChange={event=>void update(row,surface,event.currentTarget.checked)}/>
    const setting=surface===workbenchSurface?(cell.enabled?'显示':'隐藏'):(cell.enabled?'已开放':'未开放')
    const caption=<span className="pg-entry-state" title={cell.reason}>{setting}
      {cell.status==='unavailable'&&<small title={cell.reason}>暂不可用</small>}
    </span>
    return <div className="pg-entry-cell">{control}{caption}</div>
  }

  const term=query.trim().toLocaleLowerCase()
  const editable=entries.filter(entry=>columns.some(([surface])=>entry.surfaces[surface].enabled!==null))
  const visible=editable.filter(entry=>(!term||[entry.name,entry.category,entry.id,displayName(entry)].some(value=>value.toLocaleLowerCase().includes(term)))&&
    (filter==='all'||entry.surfaces[filter].enabled!==null))
  return <section aria-label="使用入口" className={'pg-use-entries'+(assetId?' is-detail':'')}>
    {!assetId&&<>
      <h3>使用入口</h3>
      <p className="pg-entry-intro">管理本租户各插件的入口。用户仍须有对应权限；IM 私聊查询内部资料还需本人开启总开关。</p>
      <div className="pg-entry-toolbar">
        <label>搜索插件<input type="search" placeholder="按名称、分类或标识" value={query} onChange={e=>setQuery(e.currentTarget.value)}/></label>
        <label>按入口筛选<select value={filter} onChange={e=>setFilter(e.currentTarget.value as typeof filter)}>
          <option value="all">全部入口</option>{columns.map(([key,label])=><option key={key} value={key}>{label}</option>)}
        </select></label>
        <button className="btn" onClick={()=>void load(++life.current)} disabled={loading||pending.size>0}>刷新</button>
        {!loading&&!error&&<span className="pg-entry-count">{visible.length} 个插件</span>}
      </div>
    </>}
    {error&&<div className="asset-notice asset-error" role="alert">{error} {assetId&&<button className="btn sm" disabled={loading} onClick={()=>void load(++life.current)}>刷新</button>}</div>}
    {notice&&<p className="pg-notice" role="status">{notice}</p>}
    {loading&&<p className="muted" role="status">正在读取入口设置…</p>}
    {!loading&&visible.length>0&&<div className="pg-entry-table-scroll" tabIndex={0} aria-label="插件入口表">
      <table className="pg-entry-table" role="table"><thead role="rowgroup"><tr role="row">{!assetId&&<th role="columnheader" scope="col">插件</th>}
        {columns.map(([surface,label])=><th role="columnheader" scope="col" key={surface}>{label}</th>)}
      </tr></thead><tbody role="rowgroup">{visible.map(row=><tr role="row" key={row.id}>
        {!assetId&&<th role="rowheader" scope="row"><strong>{displayName(row)}</strong>{!hasChineseName(row.name)&&<details><summary>查看技术标识</summary><code>{row.id}</code></details>}{displayCategory(row.category)&&<small>{displayCategory(row.category)}</small>}</th>}
        {columns.map(([surface,label])=><td role="cell" key={surface}><span className="pg-entry-mobile-label" aria-hidden="true">{label}</span>{renderCell(row,surface,label)}</td>)}
      </tr>)}</tbody></table>
    </div>}
    {!loading&&!error&&visible.length===0&&<p className="muted">{editable.length?'没有匹配的插件。':'此处没有可管理的入口。'}</p>}
  </section>
}
