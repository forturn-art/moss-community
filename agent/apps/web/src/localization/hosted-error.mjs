import {attachMessageDescriptor,parseMessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs'
import {HOSTED_BASE} from './hosted.mjs'
const hostErrorMessages=new WeakMap()
const sdkRestricted=md=>md?.namespace==='platform.hosted'&&(md.key?.startsWith('sdk.')||['error.streamInvalid','error.streamFailed'].includes(md.key))

export function hostedMessage(key,params={}) {
 if(!Object.hasOwn(HOSTED_BASE,key))throw Error('unknown_hosted_message')
 return {namespace:'platform.hosted',key,params,fallback:HOSTED_BASE[key]}
}
/** Metadata never replaces transport message/code/status or a verified provider descriptor. */
export function withHostedMessage(error,key,params={}) {
 try{
  const before=error.message_descriptor
  const result=attachMessageDescriptor(error,{message_descriptor:hostedMessage(key,params)})
  if(before===undefined&&result.message_descriptor)hostErrorMessages.set(result,{message:result.message,descriptor:result.message_descriptor})
 }catch{/* Optional display metadata must preserve the original failure. */}
 return error
}
export function hostedError(key,params={},message=HOSTED_BASE[key]) {
 return withHostedMessage(new Error(message),key,params)
}
export function identityFailure(status,body,runtime,pluginId) {
 const statusKeys={400:'identity.method',401:'identity.login',403:'identity.denied',404:'identity.missing'}
 const states=['starting','stopped','quarantined','failed','ready','degraded']
 const key=statusKeys[status]||(status===503?(states.includes(runtime?.state)?'runtime.'+runtime.state:'identity.unavailable'):'identity.failed')
 const error=withHostedMessage(attachMessageDescriptor(Object.assign(new Error(HOSTED_BASE[key]),{httpStatus:status}),body,{expectedNamespace:pluginId}),key)
 const code=body?.error?.code||(typeof body?.detail==='string'?body.detail:'')
 error.hostedTech=[hostedMessage('tech.identity',{status}),...(code?[hostedMessage('tech.code',{value:String(code).slice(0,500)})]:[]),
  ...(runtime?.state?[hostedMessage('tech.state',{value:runtime.state})]:[]),...(runtime?.version?[hostedMessage('tech.version',{value:runtime.version})]:[])]
 return error
}
/** No language-based ownership guesses: unknown third-party text remains original. */
export function describeHostedError(value,options={}) {
 const {getSdkErrorMessage,expectedNamespace}=options
 const error=value instanceof Error||value&&typeof value==='object'?value:new Error(String(value??''))
 const raw=String(error.message??value??'')
 const tech=Array.isArray(error.hostedTech)?error.hostedTech:raw?[hostedMessage('tech.original',{value:raw})]:[]
 let proof
 try{proof=getSdkErrorMessage?.(error)}catch{return {user:raw,tech}}
 if(proof===null)return {user:raw,tech}
 if(proof!==undefined)return {user:proof,tech}
 let md,descriptor
 try{descriptor=error.message_descriptor;md=parseMessageDescriptor(descriptor)}catch{return {user:raw,tech}}
 if(descriptor!==undefined&&!md)return {user:raw,tech}
 if(sdkRestricted(md)){
  const own=hostErrorMessages.get(error)
  const hostProof=own&&own.message===raw&&own.descriptor===error.message_descriptor&&!md.key.startsWith('sdk.')
  return {user:hostProof?error:raw,tech}
 }
 if(md&&Object.prototype.hasOwnProperty.call(options,'expectedNamespace')&&md.namespace!==expectedNamespace){
  const own=hostErrorMessages.get(error)
  if(!own||own.message!==raw||own.descriptor!==error.message_descriptor)return {user:raw,tech}
 }
 return {user:error,tech}
}
