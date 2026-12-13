import {useEffect,useMemo,useRef,useState} from 'react'
import {ReactFlow,Background,Handle,Position,ConnectionMode,useReactFlow,type NodeProps} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {getAccount,getToken} from './auth'
import {AssetGroupBadge,AssetIcon} from '../../../packages/dsh-ui/react'
import type {GovernanceRequest} from './plugin-governance'
import {SERVICE_REASON} from './plugin-public-services'
import {governanceCategoryLabel,governanceDisplayName} from './asset-ui-model'
import './plugin-governance.css'
import type {DevelopmentInterfaceSummary} from './development-interface-navigation'
import {fdeInterfaceUrl} from './remote-application-navigation'
export type GovernanceNetworkView={mode:'graph'|'list';variant:'star'|'engineering';query:string;filter:string;category?:string;selection:{id:string;kind:'node'|'entry'};focused:boolean;status:string;relations:string;neighbors:boolean;positions:Record<string,{x:number;y:number}>}
type Props={initialView?:GovernanceNetworkView;onViewChange?:(view:GovernanceNetworkView)=>void;onBack?:()=>void;backLabel?:string;request:GovernanceRequest;assets?:any[];consumers?:Record<string,any[]>;focusId?:string;initialMode?:'graph'|'list';initialSelected?:string;initialEntryId?:string;onSelectionChange?:(id:string)=>void;onOpenPlugin?:(id:string)=>void;onOpenInterface?:(summary:DevelopmentInterfaceSummary)=>void}
const statuses:Record<string,string>={archived:'已归档',active:'可用',observed:'有调用记录',ready:'运行中',degraded:'需关注',stopped:'已停用',failed:'失败',quarantined:'已隔离',unverified:'未核验',binding_only:'绑定信息',legacy:'兼容对象',bound:'已绑定',eligible:'可供选择',available:'依赖就绪',unavailable:'不可用',compatibility:'兼容接入',missing:'未登记',target_ready:'目标就绪，流程待验证',injected:'已装载上下文可见',startup_available:'启动可供给',optional_absent:'可选钩子未装配',not_injected:'未注入 / 启动过滤'};
const nativeStates:Record<string,string>={PENDING:'等待依赖',LOADING:'加载中',ACTIVE:'已加载',FAILED:'失败',UNLOADING:'卸载中',DISPOSED:'已卸载'};
export function networkNodeStatus(node:any){
 const observation=node.observation?.status;
 if(observation){
  if(observation!=='fresh')return ({disconnected:'实例失联',no_instance:'尚未创建实例',stale:'观测已过期',unknown:'尚未取得运行状态'} as Record<string,string>)[observation]||'尚未取得运行状态';
  return nativeStates[node.state]||'无实例';
 }
 return statuses[node.state]||'状态未确认';
}
export const networkNodeRunning=(node:any)=>node.kind==='plugin'&&(node.observation?node.observation.status==='fresh'&&node.state==='ACTIVE':['ready','degraded'].includes(node.state));
export const networkNodeVersion=(node:any)=>node.loaded_version||(node.kind==='group'?'不适用':node.observation?.status==='fresh'&&node.state==='ACTIVE'?'版本未提供':'未装载 / 不适用');
export const networkNodeNeedsAttention=(node:any)=>node.kind==='missing'||node.state==='FAILED'||['failed','quarantined','missing'].includes(node.state)||(node.observation&&['stale','disconnected','unknown'].includes(node.observation.status))||(node.desired_enabled===true&&(node.effective_enabled===false||node.observation?.status==='no_instance'))||node.execution_admission?.invocation_ready===false&&node.desired_enabled===true;
const networkNodeDisabled=(node:any)=>node.desired_enabled===false||['stopped','disabled'].includes(node.state);
const nodeKinds:Record<string,string>={plugin:'托管插件',group:'装配分组',legacy:'兼容对象',application:'主程序与调用入口',platform_service:'平台公共服务',compatibility_hook:'兼容钩子',missing:'缺失目标'};
const serviceLabels=new Map(Object.entries({
 productPythonExecutor:'插件执行服务',models:'模型服务',identity:'身份服务',audit:'审计服务',background_tasks:'后台任务服务',plugin_access:'插件访问服务',
 'product-entry':'插件执行服务','platform-audit':'审计与回执','platform-background-backup':'后台任务与备份','platform-embeddings':'向量嵌入服务','platform-model-runtime':'模型生成服务',
 'platform.audit.emit.v1':'提交审计事件','platform.audit.receipt.v2':'读取审计回执','platform.tasks.background.v1':'后台任务服务',
 'platform.models.embed.v1':'生成向量','platform.models.complete.v1':'生成模型回答','platform.plugins.invoke.v1':'调用插件',
 'runtime.sqlite.local.v1':'本地数据库','file.invoke.v1':'文件处理','attachment.invoke.v1':'附件处理',
}));
const technicalIds=(...values:unknown[])=>[...new Set(values.filter((value):value is string=>typeof value==='string'&&value.trim()!==''&&!/\p{Script=Han}/u.test(value)))];
const providedServices=(n:any):string[]=>Array.isArray(n.provides)?n.provides.map((item:any)=>item?.service).filter((key:unknown):key is string=>typeof key==='string'):[];
const networkFallbackName=(n:any)=>(!n.metadata_id?[n.label,...providedServices(n)].map(key=>serviceLabels.get(key)).find(Boolean):undefined)||(n.kind==='plugin'||n.kind==='legacy'?'未提供中文名的插件':nodeKinds[n.kind]||'未命名对象');
const relationshipGroups=[['declared','声明关系'],['binding','当前绑定'],['sample','实际调用样本'],['unknown','依据未确认']] as const;
export function networkRelationshipGroup(e:any){
 if(e.evidence==='runtime_observation')return 'sample';
 if(['binding','native_service_binding'].includes(e.evidence))return 'binding';
 if(['manifest_policy_only','compatibility_hook_declaration','platform_orchestration_declaration','resource_consumer_inventory','declared_dependency'].includes(e.evidence))return 'declared';
 return 'unknown';
}
const incident=(e:any,ids:Set<string>)=>ids.has(e.source)||ids.has(e.target);
export function filterGovernanceNetwork(network:any,{query='',kind='all',category='',status='all',relations='all',neighbors=false,target=''}:{query?:string;kind?:string;category?:string;status?:string;relations?:string;neighbors?:boolean;target?:string}={}){
 const candidates:any[]=network.nodes.filter((n:any)=>(!category||governanceCategoryLabel(n.category)===category)&&(kind==='all'||(kind==='legacy'?['legacy','compatibility_hook'].includes(n.kind):n.kind===kind))&&(status==='all'||(status==='attention'?networkNodeNeedsAttention(n):status==='disabled'?networkNodeDisabled(n):status==='running'?networkNodeRunning(n):status==='undeclared'?n.contract_status==='legacy_undeclared':!!n.observation&&n.observation.status!=='fresh')));
 const allowed=new Set(candidates.map(n=>n.id));
 const scope:Set<string>|null=target?new Set([target]):null;
 const eligible=network.edges.filter((e:any)=>allowed.has(e.source)&&allowed.has(e.target)&&(relations==='all'||networkRelationshipGroup(e)===relations)&&(!scope||incident(e,scope)));
 const focusedIds=scope&&new Set([target,...eligible.flatMap((e:any)=>[e.source,e.target])]);
 const term=query.trim().toLocaleLowerCase();
 const hit=(values:unknown[])=>values.join(' ').toLocaleLowerCase().includes(term);
 const interfaceHits=new Set(term?eligible.filter((e:any)=>hit([e.interface,e.hook_key,...(e.technical_ids||[])])).flatMap((e:any)=>[e.source,e.target]):[]);
 const matches=new Set(candidates.filter(n=>(!focusedIds||focusedIds.has(n.id))&&(!term||hit([n.id,n.label,n.metadata_id,n.entry_id,...(n.technical_ids||[])])||interfaceHits.has(n.id))).map(n=>n.id));
 const expanded=neighbors&&!!term;
 const ids=expanded?new Set([...matches,...eligible.filter((e:any)=>incident(e,matches)).flatMap((e:any)=>[e.source,e.target])]):matches;
 return {nodes:candidates.filter(n=>ids.has(n.id)),edges:eligible.filter((e:any)=>ids.has(e.source)&&ids.has(e.target)&&(!expanded||incident(e,matches))),matches};
}
export const isCompatibilityHook=(e:any)=>e.kind==='compatibility_hook'||['compatibility_initialization','optional_hook'].includes(e.kind);
const hookKinds:Record<string,string>={compatibility_initialization:'兼容初始化',optional_hook:'可选钩子'};
export function compatibilityHookDetails(e:any){return {kind:hookKinds[e.kind]||'兼容钩子',phase:({startup:'启动',utility:'工具使用',background:'后台处理'} as Record<string,string>)[e.phase]||'未说明',visibility:({loaded_context:'已核对运行实例上下文',startup_supply:'启动供给',unverified:'可见性未核验'} as Record<string,string>)[e.visibility]||'可见性未核验',execution:'执行未核验',optional:e.optional?'可选':'必需',usage:e.usage||'用途未说明',condition:e.condition||'条件未说明'};}
function HookDetails({edge}:{edge:any}){const info=compatibilityHookDetails(edge);return <><p>{info.kind} · {info.phase} · {info.optional}</p><p>用途：{info.usage}</p><p>条件：{info.condition}</p><p>{info.visibility} · {info.execution}</p></>}
const evidence=(e:any)=>e.kind==='native_model_call'?'原生调用位置（非公开 API）':e.evidence==='native_service_binding'?'原生服务绑定':e.evidence==='compatibility_hook_declaration'?'兼容钩子声明':e.evidence==='platform_orchestration_declaration'?'平台代为调用（兼容流程）':e.evidence==='runtime_observation'?'实际调用样本':e.evidence==='manifest_policy_only'?'对话可调用声明':e.evidence==='binding'?'接口绑定':e.evidence==='resource_consumer_inventory'?'资源消费者声明':e.evidence==='declared_dependency'?'插件依赖声明':'尚未核验';
const relationshipLabel=(e:any)=>{const name=serviceLabels.get(e.interface);return name&&networkRelationshipGroup(e)==='binding'?'绑定 · '+name:evidence(e);};
const nodeTypes={governance:({data}:NodeProps)=><div className={'pg-graph-node '+String(data.kind)+' '+String(data.variant)+' '+String(data.emphasis||'')} data-emphasis={String(data.emphasis||'')}>
 {Object.entries({top:Position.Top,right:Position.Right,bottom:Position.Bottom,left:Position.Left}).map(([id,position])=><Handle key={id} id={id} type="source" position={position} isConnectable={false}/>)}
 <div className="pg-node-heading"><AssetIcon name={String(data.icon||({application:'message',platform_service:'workflow',legacy:'layers',compatibility_hook:'layers',missing:'plug'} as Record<string,string>)[String(data.kind)]||'plug')}/><strong>{String(data.label)}</strong></div><AssetGroupBadge name={governanceCategoryLabel(String(data.category||''))}/><span className={'pg-node-status '+(networkNodeRunning(data)?'is-ready':data.state==='FAILED'||['failed','quarantined','missing'].includes(String(data.state))?'is-warning':'')}><i aria-hidden="true"/>{networkNodeStatus(data)}</span></div>};
export function resolveNetworkSelection(nodes:any[],id:string,kind:'node'|'entry'='node'){
 if(kind==='node')return nodes.some(n=>n.id===id)?id:'';
 const entries=nodes.filter(n=>n.entry_id===id);return entries.length===1?entries[0].id:'';
}
export function directNetworkSelection(nodes:any[],edges:any[],selected:string){
 const active=nodes.some(n=>n.id===selected),related=new Set<string>(active?[selected]:[])
 if(active)for(const edge of edges)if(edge.source===selected||edge.target===selected){related.add(edge.source);related.add(edge.target)}
 return {active,related}
}
export function networkEdgeHandles(source:{x:number;y:number},target:{x:number;y:number}){
 const dx=target.x-source.x,dy=target.y-source.y
 return Math.abs(dx)>=Math.abs(dy)?{sourceHandle:dx>=0?'right':'left',targetHandle:dx>=0?'left':'right'}:{sourceHandle:dy>=0?'bottom':'top',targetHandle:dy>=0?'top':'bottom'}
}

/** Deterministic spacing; retained drag positions are applied by the caller. */
export function networkNodePositions(nodes:any[],edges:any[],variant:'star'|'engineering',focus:string){
 const result:Record<string,{x:number,y:number}>={}
 const incoming=nodes.filter(n=>n.id!==focus&&edges.some(e=>e.source===n.id&&e.target===focus))
 const outgoing=nodes.filter(n=>n.id!==focus&&!incoming.some(a=>a.id===n.id))
 if(variant==='engineering'){
  nodes.forEach((n,i)=>{result[n.id]=!focus?{x:(i%5)*280,y:Math.floor(i/5)*180}:n.id===focus?{x:400,y:(Math.max(incoming.length,outgoing.length,1)-1)*180/2}:incoming.some(a=>a.id===n.id)?{x:0,y:incoming.findIndex(a=>a.id===n.id)*180}:{x:800,y:outgoing.findIndex(a=>a.id===n.id)*180}})
 }else{
  const center=nodes.find(n=>n.id===(focus||'dialogue'))?.id
  if(center)result[center]={x:0,y:0}
  const outer=nodes.filter(n=>n.id!==center).sort((a,b)=>String(a.category||a.kind||'').localeCompare(String(b.category||b.kind||''))||a.id.localeCompare(b.id))
  let offset=0,ring=0
  while(offset<outer.length){
   const radius=340+ring*320,capacity=Math.floor(2*Math.PI*radius/260),count=Math.min(capacity,outer.length-offset)
   for(let i=0;i<count;i++){const angle=2*Math.PI*i/count-Math.PI/2+(ring%2?Math.PI/count:0);result[outer[offset+i].id]={x:Math.cos(angle)*radius*1.12,y:Math.sin(angle)*radius}}
   offset+=count;ring++
  }
 }
 return result
}
function GraphControls(){const flow=useReactFlow();const duration=()=>window.matchMedia('(prefers-reduced-motion: reduce)').matches?0:180;return <div className="pg-graph-controls"><button aria-label="放大接线图" onClick={()=>void flow.zoomIn({duration:duration()})}>＋</button><button aria-label="缩小接线图" onClick={()=>void flow.zoomOut({duration:duration()})}>−</button><button aria-label="查看当前范围全图" onClick={()=>void flow.fitView({padding:.15,duration:duration()})}>全图</button></div>}
/** One projection feeds graph/list/detail; legacy projections are explicitly declarations. */
export function projectGovernanceNetwork(data:any,assets:any[]=[],consumers:Record<string,any[]>={}){
 const nodes=new Map<string,any>((data?.nodes||[]).map((n:any)=>[n.id,{...n,label:n.id==='professional_test'&&n.label==='professional_test'?'专业后台测试':n.label,technical_ids:technicalIds(n.label,n.id,n.entry_id,...providedServices(n))}]));const edges:any[]=[...(data?.edges||[])];
 const snapshotIds=new Set(nodes.keys());
 for(const p of assets){
  const id=p.hosted_plugin_id||p.id;
  const node=nodes.get(id)||{id,kind:'legacy',state:p.archived?'archived':p.state||p.status||'legacy',registered_version:p.version};
  nodes.set(id,{...node,label:governanceDisplayName([p.name,p.label,node.label],undefined,id),metadata_id:p.id,category:p.category??node.category,icon:p.icon??node.icon,description:p.description||node.description,technical_ids:technicalIds(...(node.technical_ids||[]),p.id,p.name,p.label,p.hosted_plugin_id,p.plugin,p.front_key)});
  const tools=p.hosting?.dialogue_tools;
  if(data&&snapshotIds.has(id)&&node.kind==='plugin'&&p.governance?.callable_by_session===true&&Array.isArray(tools)&&tools.some((tool:any)=>typeof tool?.name==='string')&&!edges.some(e=>e.source==='dialogue'&&e.target===id&&e.evidence==='manifest_policy_only')){
   if(!nodes.has('dialogue'))nodes.set('dialogue',{id:'dialogue',kind:'application',label:'对话主程序',state:'unverified',technical_ids:['dialogue']});
   edges.push({id:`dialogue:declaration:${id}`,source:'dialogue',target:id,kind:'eligible_consumer',evidence:'manifest_policy_only',status:'unverified',business_verified:false,usage:p.explanation?.problem||'',technical_ids:technicalIds(...tools.flatMap((tool:any)=>[tool?.name,tool?.action]))});
  }
 }
 for(const p of assets){const target=p.hosted_plugin_id||p.id;for(const c of consumers[p.plugin||p.plugin_type]||[]){
  const matches=c.id?assets.filter(a=>a.id===c.id||a.hosted_plugin_id===c.id):c.front_key?assets.filter(a=>a.front_key===c.front_key):assets.filter(a=>a.name===c.name);
  if(matches.length!==1)continue;
  const source=matches[0].hosted_plugin_id||matches[0].id;
  if(!edges.some(e=>e.source===source&&e.target===target&&['resource_consumer','dependency','interface','mediated_call'].includes(e.kind)))edges.push({id:source+':resource:'+target,source,target,kind:'resource_consumer',evidence:'resource_consumer_inventory',status:'unverified',business_verified:false,reason:c.usage});
 }}
 return {...data,nodes:[...nodes.values()].map(n=>({...n,label:governanceDisplayName([n.label],networkFallbackName(n),n.id)})),edges};
}
export function PluginGovernanceNetwork({request,assets=[],consumers={},focusId,initialMode='graph',initialSelected,initialEntryId,onSelectionChange,onOpenPlugin,onOpenInterface,initialView,onViewChange,onBack,backLabel='返回来源页面'}:Props){
 const [data,setData]=useState<any>(null),[error,setError]=useState(''),[attempt,setAttempt]=useState(0),[mode,setMode]=useState(initialView?.mode??initialMode),[query,setQuery]=useState(initialView?.query??''),[filter,setFilter]=useState(initialView?.filter??'all'),[selectionId,setSelectionId]=useState(initialView?.selection??{id:initialEntryId??initialSelected??focusId??'',kind:initialEntryId?'entry' as const:'node' as const}),[variant,setVariant]=useState<'star'|'engineering'>(initialView?.variant??'star');
 const selectNode=(id:string)=>{setSelectionId({id,kind:'node'});onSelectionChange?.(id)};
 const [focused,setFocused]=useState(initialView?.focused??false),[status,setStatus]=useState(initialView?.status??'all'),[relations,setRelations]=useState(initialView?.relations??'all'),[neighbors,setNeighbors]=useState(initialView?.neighbors??false);
 const [category,setCategory]=useState(initialView?.category??'');
 useEffect(()=>{if(initialView)return;setSelectionId({id:initialEntryId??initialSelected??focusId??'',kind:initialEntryId?'entry':'node'});setFocused(false)},[initialSelected,focusId,initialEntryId]);
 const identity=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id]);const owner=useRef(identity());
 useEffect(()=>{let active=true;const c=new AbortController();owner.current=identity();setData(null);setError('');const changed=()=>{if(owner.current!==identity()){active=false;c.abort();setData(null);setError('账号已变化，请重新进入治理。')}};window.addEventListener('storage',changed);request('/api/v1/plugin-governance/network',{signal:c.signal}).then(v=>{if(active&&identity()===owner.current)setData(v)}).catch(e=>{if(active&&e.name!=='AbortError')setError(e.message||'接线数据读取失败')});return()=>{active=false;c.abort();window.removeEventListener('storage',changed)}},[attempt,request]);
 const network=useMemo(()=>projectGovernanceNetwork(data,assets,consumers),[data,assets,consumers]);
 const categories=useMemo(()=>[...new Set<string>(network.nodes.map((n:any)=>governanceCategoryLabel(n.category)))].sort((a,b)=>a.localeCompare(b,'zh-CN')),[network]);
 const selected=resolveNetworkSelection(network.nodes,selectionId.id,selectionId.kind);
 const visible=useMemo(()=>filterGovernanceNetwork(network,{query,kind:filter,category,status,relations,neighbors,target:focusId||(focused?selected:'')}),[network,focusId,filter,category,status,relations,neighbors,query,focused,selected]);
 // Details follow the filtered inventory; hiding a node must also hide its inspector.
 const current=data?visible.nodes.find((n:any)=>n.id===selected):undefined,relationships=visible.edges.filter((e:any)=>e.source===selected||e.target===selected);
 const selection=useMemo(()=>directNetworkSelection(visible.nodes,visible.edges,selected),[visible,selected]);
 const [positions,setPositions]=useState<GovernanceNetworkView['positions']>(initialView?.positions??{});
 useEffect(()=>{onViewChange?.({mode,variant,query,filter,category,selection:selectionId,focused,status,relations,neighbors,positions})},[mode,variant,query,filter,category,selectionId,focused,status,relations,neighbors,positions]);
 const graphNodes=useMemo(()=>{const layout=networkNodePositions(visible.nodes,visible.edges,variant,focusId||(focused?selected:''));return visible.nodes.map((n:any)=>({id:n.id,type:'governance',data:{...n,variant,emphasis:!selection.active?'':n.id===selected?'is-focused':selection.related.has(n.id)?'is-related':'is-muted'},position:positions[variant+':'+n.id]||layout[n.id],selected:n.id===selected}))},[visible,variant,selected,positions,focused,focusId,selection]);
const graphEdges=visible.edges.map((e:any)=>{const group=networkRelationshipGroup(e),direct=selection.active&&(e.source===selected||e.target===selected),dim=selection.active&&!direct;const source=graphNodes.find(n=>n.id===e.source)!.position,target=graphNodes.find(n=>n.id===e.target)!.position;return {id:e.id,source:e.source,target:e.target,...networkEdgeHandles(source,target),type:variant==='engineering'?'smoothstep':'default',className:direct?'pg-edge-related':dim?'pg-edge-muted':'',label:relationshipLabel(e),markerEnd:{type:'arrowclosed' as const},zIndex:direct?2:0,style:{stroke:e.status==='stopped'||e.status==='unavailable'?'#ce775e':direct||group==='sample'?'var(--accent)':'#8797ad',strokeWidth:direct?2.2:group==='sample'?2:1,opacity:dim ? .16 : 1,strokeDasharray:group==='declared'?'6 6':group==='unknown'?'2 5':undefined},labelStyle:{fontSize:10,opacity:dim ? .2 : 1},labelBgStyle:{fill:'var(--card)',fillOpacity:dim ? .2 : 1},labelBgPadding:[5,3] as [number,number]}});

 const interfaceAction=(edge:{target:string;interface?:string})=>{
  if(!onOpenInterface||!edge.interface)return null
  const provider=network.nodes.find((node:any)=>node.id===edge.target)
  if(!provider||provider.kind==='compatibility_hook')return null
  const summary={interface:edge.interface,providerId:provider.id,providerKind:provider.kind,providerVersion:provider.loaded_version||provider.registered_version||undefined}
  if(!fdeInterfaceUrl(summary))return null
  return <button className="btn" onClick={()=>onOpenInterface(summary)}>查看同源接口详情</button>
 }

 return <div className="pg-network">
 {data&&selectionId.kind==='entry'&&selectionId.id&&!selected&&<p className="pg-notice" role="status">当前接线没有该装配条目的唯一对应节点，可返回原装配位置。</p>}{!focusId&&<><div className="pg-heading"><div>{onBack&&<button className="btn sm" onClick={onBack}>{backLabel}</button>}<h3>全局接口与接线</h3><p>同一数据展示插件、对话与公共服务；结构装配与真实调用分别核验。</p></div><button className="btn" onClick={()=>setAttempt(x=>x+1)}>刷新接线</button></div><div className="pg-metrics"><article><span>治理对象</span><strong>{visible.nodes.length}</strong><small>当前筛选范围 · 含分组与服务</small></article><article><span>接口与声明关系</span><strong>{visible.edges.length}</strong><small>不等于真实调用数量</small></article><article><span>运行中插件</span><strong>{visible.nodes.filter(networkNodeRunning).length}</strong><small>仅计实例运行；业务另核验</small></article><article><span>公开调用记录</span><strong>{network.call_tracing==='not_collected'?'未采集':'有限样本'}</strong><small>声明可调用不代表已经调用</small></article></div></>}
 <div className="pg-network-toolbar"><label>搜索对象<input aria-label="搜索接线对象" value={query} onChange={e=>setQuery(e.target.value)} placeholder="中文名称或英文标识"/></label><label>显示范围<select aria-label="接线显示范围" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部对象</option><option value="plugin">托管插件</option><option value="application">主程序与调用入口</option><option value="group">装配分组</option><option value="legacy">兼容对象与钩子</option><option value="missing">缺失目标</option><option value="platform_service">平台公共服务</option></select></label><label>业务分类<select aria-label="业务分类" value={category} onChange={e=>setCategory(e.target.value)}><option value="">全部分类</option>{categories.map(name=><option key={name} value={name}>{name}</option>)}</select></label><label>运行情况<select aria-label="接线运行情况" value={status} onChange={e=>setStatus(e.target.value)}><option value="all">全部情况</option><option value="running">运行中</option><option value="disabled">已停用</option><option value="attention">需要处理</option><option value="unknown">状态未知或过期</option><option value="undeclared">已核实声明缺口</option></select></label><label>关系依据<select aria-label="接线关系依据" value={relations} onChange={e=>setRelations(e.target.value)}><option value="all">全部关系</option>{relationshipGroups.map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label><label className="pg-neighbor-option"><input type="checkbox" checked={neighbors} onChange={e=>setNeighbors(e.target.checked)}/>搜索时显示一跳关联</label><div className="pg-actions">{focused&&<button className="btn" onClick={()=>setFocused(false)}>返回全部接线</button>}<button className={'btn '+(mode==='graph'?'primary':'')} aria-pressed={mode==='graph'} onClick={()=>setMode('graph')}>接线图</button><button className={'btn '+(mode==='list'?'primary':'')} aria-pressed={mode==='list'} onClick={()=>setMode('list')}>列表</button>{mode==='graph'&&<select aria-label="接线图样式" value={variant} onChange={e=>setVariant(e.target.value as any)}><option value="star">精密星图</option><option value="engineering">工程接线</option></select>}</div></div>
 <p className="muted">{visible.nodes.length} 个当前对象 · {visible.edges.length} 条当前关系{neighbors&&query.trim()?`（命中 ${visible.matches.size}，关联 ${visible.nodes.length-visible.matches.size}）`:null}；声明、绑定与调用分别核验。</p>
 {error?<div className="asset-notice asset-error" role="alert">{error}<button className="btn sm" onClick={()=>setAttempt(x=>x+1)}>重试</button></div>:!data?<p role="status">正在读取接线…</p>:!visible.nodes.length?<article className="pg-panel" role="status"><h4>没有匹配的接线对象</h4><p>请调整搜索词或显示范围；筛选不会改变插件状态或实际接线。</p></article>:mode==='graph'?<div className="pg-graph" aria-label="插件全局接线图"><ReactFlow key={JSON.stringify([variant,focusId,filter,category,status,relations,neighbors,query,focused?selected:'all'])} nodes={graphNodes} edges={graphEdges} nodeTypes={nodeTypes} fitView fitViewOptions={{padding:.2}} minZoom={.07} maxZoom={2} onNodeClick={(_,node)=>selectNode(node.id)} onNodeDragStop={(_,node)=>setPositions(p=>({...p,[variant+':'+node.id]:node.position}))} onPaneClick={()=>{selectNode('');setFocused(false)}} connectionMode={ConnectionMode.Loose} nodesDraggable nodesConnectable={false} deleteKeyCode={null}><Background gap={22} color="var(--border)"/><GraphControls/></ReactFlow></div>:<div className="pg-table-scroll pg-panel"><table><thead><tr><th>对象</th><th>状态</th><th>类型 / 分组</th><th>装载版本</th><th>关系数量</th></tr></thead><tbody>{visible.nodes.map((n:any)=><tr key={n.id}><td><button className="pg-link" onClick={()=>selectNode(n.id)}>{n.label}</button></td><td>{networkNodeStatus(n)}</td><td>{nodeKinds[n.kind]||'未识别类型'}<div><AssetGroupBadge name={governanceCategoryLabel(n.category)}/></div></td><td>{networkNodeVersion(n)}</td><td>{visible.edges.filter((e:any)=>e.source===n.id||e.target===n.id).length}</td></tr>)}</tbody></table><p className="muted">{visible.nodes.length} 个对象 · {visible.edges.length} 条当前范围关系</p></div>}
{mode==='graph'&&<div className="pg-connection-legend" aria-label="接线关系图例"><span><i className="is-declared"/>声明关系</span><span><i className="is-bound"/>当前绑定</span><span><i className="is-observed"/>实际调用样本</span><span><i className="is-dependency"/>依据未确认</span><small>箭头指向提供方 · 声明与绑定不代表实际调用</small></div>}
 <details className="pg-network-legend"><summary>对象类型说明</summary><p><b>托管插件</b>：由插件宿主装载并统一管理。<b>兼容对象</b>：沿原注册或装配接入，尚未完整迁出。<b>兼容钩子</b>：沿启动或可选装配保留，只描述用途和可见性，不是公开 API。<b>平台公共服务</b>：多个插件共用的接口提供方。对话主程序单独展示。</p><p>彩色标签表示业务分组；运行状态单独显示。点选仅突出直接关联对象与连线，点击图中空白恢复全图。</p></details>
 {current&&<article className="pg-panel pg-network-inspector"><div className="pg-heading"><div><h4>{current.label}</h4><p>{networkNodeStatus(current)} · {nodeKinds[current.kind]||'未识别类型'}</p></div><div className="pg-actions"><button className="btn" onClick={()=>{setFocused(true);setMode('graph')}}>只看相关接线</button>{current.metadata_id&&current.kind!=='platform_service'&&current.kind!=='application'&&current.kind!=='compatibility_hook'&&onOpenPlugin&&<button className="btn" onClick={()=>onOpenPlugin(current.metadata_id||current.id)}>进入插件治理</button>}</div></div>{current.description&&<p>{current.description}</p>}<details><summary>对象标识</summary>{technicalIds(current.id,current.metadata_id,current.entry_id,...(current.technical_ids||[])).map(id=><p key={id}><code>{id}</code></p>)}{current.instance?.instance_id&&<p>实例：{current.instance.instance_id}</p>}{current.scope&&<p>作用域：{current.scope}</p>}{current.provider_instance_id&&<p>提供实例：{current.provider_instance_id}</p>}</details>{current.observation&&<p>实例观测：{current.observation.status==='fresh'?'实时':networkNodeStatus(current)} · 业务{current.availability?.status==='available'?'可用':current.availability?.status==='unavailable'?'不可用':'未核验'} · 挂载{current.access?.status==='allowed'?'已许可':current.access?.status==='denied'?'已拒绝':'未核验'}</p>}{current.kind!=='compatibility_hook'&&current.contract_status==='legacy_undeclared'&&<p className="pg-notice">此旧插件尚未完整声明接口。没有接线不等于没有依赖，需要继续核对兼容调用链。</p>}{relationshipGroups.filter(([key])=>relations==='all'||relations===key).map(([key,title])=>{const rows=relationships.filter((e:any)=>networkRelationshipGroup(e)===key);if(key==='unknown'&&!rows.length)return null;return <section key={key}><h4>{title} · {rows.length}</h4>{rows.length?<div className="pg-table-scroll"><table><thead><tr><th>来源 → 提供方</th><th>用途与依据</th><th>状态</th><th>接口说明</th></tr></thead><tbody>{rows.map((e:any)=><tr key={e.id}><td>{visible.nodes.find((n:any)=>n.id===e.source)?.label||'来源未确认'} → {visible.nodes.find((n:any)=>n.id===e.target)?.label||'提供方未确认'}</td><td>{relationshipLabel(e)}{isCompatibilityHook(e)&&<p>{e.usage||'用途未说明'}</p>} {e.kind==='native_model_call'&&<><p>{e.usage}</p><p>适用：{e.condition}</p><p>原生 DSH 调用；不绑定公开模型 API，实际与业务均未验证</p></>}{e.kind==='mediated_call'&&<><p>{e.usage}</p><p>适用：{e.condition}</p></>}{e.evidence==='resource_consumer_inventory'&&<p>{e.reason||'调用用途尚未提供'}</p>}{e.evidence==='manifest_policy_only'&&<p>{(e.usage||'插件声明可供对话选择').replace(/[。；]+$/u,'')}；当前授权及是否实际调用须另行核对。</p>}</td><td>{statuses[e.status]||'状态未确认'}{isCompatibilityHook(e)&&<p>执行未核验</p>}{e.evidence==='runtime_observation'&&<p>{e.business_count!==undefined?<>业务 {e.business_count} 次 / {e.business_success_count} 成功 · 测试 {e.test_count} 次 · 重试 {e.retry_count} 次</>:<>{e.sample_count} 条样本 / {e.success_count} 成功</>}</p>}</td><td>{e.kind==='native_model_call'?<details><summary>原生位置</summary><p>{e.interface}</p>{e.location&&<p>代码定位：{e.location}</p>}{e.callsites&&<details><summary>{e.callsites.length} 个调用点</summary>{e.callsites.map((c:any)=><p key={c.source+':'+c.symbol}>{c.source}:{c.symbol} · {c.interface||''}</p>)}</details>}<p>原生 DSH 位置标识；不绑定公开 API 版本或参数契约，实际调用与业务均未验证。</p></details>:isCompatibilityHook(e)?<details><summary>钩子与定位</summary><p>技术标识：{e.hook_key}</p><HookDetails edge={e}/>{e.location&&<p>代码定位：{e.location}</p>}<p>仅核对装配可见性；不是公开接口，执行与业务尚未核验。</p></details>:<details><summary>契约与定位</summary><p>{e.interface||'尚未定位具体公共接口'}</p>{e.technical_ids?.length>0&&<p>工具标识：{e.technical_ids.join('、')}</p>}{interfaceAction(e)}{e.evidence==='native_service_binding'&&<p>原生绑定作用域：{e.scope||'未提供'} · 提供条目：{e.provider_entry_id||'未确认'} · 提供实例：{e.provider_instance_id||'未确认'} · 业务未核验</p>}<p>接口版本：{e.version||e.interface?.match(/\.v(\d+)$/)?.[1]||'未提供'}</p>{e.location&&<p>代码定位：{e.location}</p>}<p>{SERVICE_REASON[e.reason]||e.reason||'此项只证明当前关系依据，业务仍需核验。'}</p><p>传入与返回：{e.input_description&&e.output_description?e.input_description+' → '+e.output_description:'尚未登记参数契约，不从依赖关系猜测。'}</p></details>}</td></tr>)}</tbody></table></div>:<p>当前未登记这类关系，不表示插件故障。</p>}</section>})}<details><summary>开发契约与证据范围</summary><p>允许对话选择来自清单策略；接口装配是绑定快照；资源消费者是原有配置声明。平台代调来自插件维护的兼容流程声明，目标就绪不代表整条业务已验证。兼容初始化与可选钩子单独说明阶段、条件和装载可见性；启动供给不等于本次已经调用，缺可选钩子不是必需故障。各类关系分别保留，不能混成真实调用。</p><p>实际调用仅覆盖当前账号经过公开宿主的有限记录；未经过宿主的旧调用没有计入，零样本不等于从未使用。图中次数是返回样本内的计数，完整窗口统计在插件“调用与健康”查看；重试仅按明确的逻辑调用编号合并。</p><p>刷新时间：{data?.checked_at||'本次未提供'}</p></details></article>}
 {!current&&<p className="pg-network-hint">全图用于总览，可放大、搜索或点选后只看相关接线。虚线区分选择声明、平台代调与兼容钩子，并非调用记录。</p>}
 </div>
}
