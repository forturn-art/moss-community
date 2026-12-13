import {useUiMessages,useUiNumberFormatter} from './localization.tsx'
export type ModelRouting = {
  requested_model?: string | null; resolved_model?: string | null; provider_reported_model?: string | null
  configuration_revision?: number | null; connection_source?: string | null; source?: string | null
  runtime_confirmed?: boolean; request_parameters?: Record<string, unknown> | null; effective_parameters?: Record<string, unknown> | null
}
const sourceKeys:Record<string,string>={product:'product',tenant:'tenant',platform_defaults:'platformDefaults',explicit:'explicit',saved_configuration:'saved',default:'default'}
const effortKeys:Record<string,string>={off:'off',low:'low',high:'high',max:'max'}
/** Display server evidence only; missing actual values remain missing. */
export function ModelRoutingReceipt({ routing, elapsedMs }: { routing?: ModelRouting | null; elapsedMs?: number }) {
  const t=useUiMessages(),number=useUiNumberFormatter()
  const paramText=(params?:Record<string,unknown>|null)=>{
    if(!params||!Object.keys(params).length)return null
    const parts:string[]=[],max=params.max_tokens??params.max_completion_tokens
    if(typeof max==='number')parts.push(t('receipt.maxTokens',{count:number(max)}))
    if(typeof params.reasoning_effort==='string'){
      const key=Object.prototype.hasOwnProperty.call(effortKeys,params.reasoning_effort)?effortKeys[params.reasoning_effort]:undefined
      const value=key?t('receipt.effort.'+key):params.reasoning_effort
      parts.push(t('receipt.effort',{value:'\uFFFC'}).split('\uFFFC').join(value))
    }
    if(typeof params.temperature==='number')parts.push(t('receipt.temperature',{value:String(params.temperature)}))
    const rest=Object.keys(params).filter(k=>!['max_tokens','max_completion_tokens','reasoning_effort','temperature'].includes(k))
    if(rest.length)parts.push(t('receipt.extraCount',{count:number(rest.length)}))
    return parts.join(' · ')
  }
  if (!routing) return <p className="muted">{t('receipt.none')}</p>
  const requested=routing.requested_model||null,resolved=routing.resolved_model||null,providerModel=routing.provider_reported_model||null
  const sameModel=!!requested&&!!resolved&&requested===resolved
  // Canonical interpolation supplies an owned React slot; raw IDs are never scanned.
  const requestedParts=requested&&!sameModel?t('receipt.requested',{model:'\uFFFC'}).split('\uFFFC'):null
  // Preserve the original binary-float toFixed rounding before locale formatting.
  const elapsed=typeof elapsedMs==='number'&&Number.isFinite(elapsedMs)?t('receipt.seconds',{value:number(Number((elapsedMs/1000).toFixed(1)),{minimumFractionDigits:1,maximumFractionDigits:1})}):null
  const requestedText=paramText(routing.request_parameters),effectiveText=paramText(routing.effective_parameters)
  const sourceValue=routing.connection_source||routing.source||''
  const source=Object.prototype.hasOwnProperty.call(sourceKeys,sourceValue)?sourceKeys[sourceValue]:undefined
  return <div className="receipt">
    <div className="receipt-pairs">
      <div><small>{t('receipt.modelLabel')}</small><strong><bdi>{resolved||t('receipt.unresolved')}</bdi>{requestedParts&&<span>{requestedParts.map((part,index)=><span key={index}>{index>0&&<bdi>{requested}</bdi>}{part}</span>)}</span>}</strong></div>
      <div><small>{t('receipt.providerLabel')}</small><strong><bdi>{providerModel||t('receipt.providerMissing')}</bdi></strong></div>
      <div><small>{t('receipt.sourceLabel')}</small><strong>{source?t('receipt.source.'+source):t('receipt.unknown')}{typeof routing.configuration_revision==='number'?` · ${t('receipt.revision',{revision:String(routing.configuration_revision)})}`:''}</strong></div>
      <div><small>{t('receipt.confirmationLabel')}</small><strong>{t(routing.runtime_confirmed===true?'receipt.confirmed':'receipt.unconfirmed')}{elapsed?` · ${t('receipt.elapsed',{time:elapsed})}`:''}</strong></div>
    </div>
    {(requestedText||effectiveText)&&<div className="receipt-pairs">
      {requestedText&&<div><small>{t('receipt.requestLabel')}</small><strong>{requestedText}</strong></div>}
      {effectiveText&&<div><small>{t('receipt.effectiveLabel')}</small><strong>{effectiveText}</strong></div>}
    </div>}
  </div>
}
