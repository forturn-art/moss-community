import {TRAJECTORY_BASE} from './trajectory.mjs';
import {attachMessageDescriptor,resolveMessage} from '../../../../packages/dsh-ui/messages.mjs';

// Existing display aliases only. Unknown business labels remain verbatim.
const ALIASES=Object.freeze({'上下文与可用工具':'context','原生会话分析与核对':'analysis','原生模型与工具处理':'model',ask_user:'ask_user',search_policy:'search_policy',search_rule:'search_rule',create_office:'create_office',read_office:'read_office',edit_office:'edit_office'});
export function createTrajectoryPresentation(client,text=(key,params={})=>client.t('platform.trajectory',key,params,TRAJECTORY_BASE[key])) {
 const t=text;
 return {
  t,
  number:value=>client.formatNumber(value),
  duration:(value,precision=1)=>client.formatNumber(value,{style:'unit',unit:'second',unitDisplay:'short',minimumFractionDigits:value===0?0:precision,maximumFractionDigits:value===0?0:precision}),
  durationTitle:value=>value==null?t('duration.missing'):t('duration.original',{value:client.formatNumber(value,{style:'unit',unit:'second',unitDisplay:'short',maximumFractionDigits:20})}),
  label:value=>Object.hasOwn(ALIASES,value)?t('label.'+ALIASES[value]):value,
  state:value=>Object.hasOwn(TRAJECTORY_BASE,'state.'+value)?t('state.'+value):value||t('pane.unknown'),
  tools:legacy=>Object.fromEntries(Object.entries(legacy).map(([key,value])=>[key,Object.hasOwn(TRAJECTORY_BASE,'tool.'+key)?t('tool.'+key):value])),
  error:(key,params={},original)=>attachMessageDescriptor(original instanceof Error?original:new Error(TRAJECTORY_BASE[key]),{message_descriptor:{namespace:'platform.trajectory',key,params,fallback:TRAJECTORY_BASE[key]}}),
  resolve:value=>resolveMessage(client,value),
 };
}
