/** One optional draft suggestion; this controller never sends a chat message. */
export type PredictionScope = {owner:string; conversationId:string|null; contextKey:string; input:string; blocked:boolean; enabled:boolean}
export type PredictionReply = {kind:'suggestion'|'none';text?:string;conversation_id?:string;source_run_id?:string;result_revision?:string;composer_revision?:number}
type Candidate = PredictionReply & {kind:'suggestion';text:string;source_run_id:string;result_revision:string}
type Request = (body:{source_run_id:string;composer_revision:number;enabled:true},signal:AbortSignal)=>Promise<PredictionReply>
const key = (scope:PredictionScope) => JSON.stringify([scope.owner,scope.conversationId,scope.contextKey])
const eligible = (scope:PredictionScope) => !!scope.owner && !!scope.conversationId && scope.enabled && !scope.blocked && scope.input === ''

export class ComposerPredictionController {
  candidate:Candidate|null = null
  activityRevision = 0
  private scope:PredictionScope|null = null
  private version = 0
  private seen = new Set<string>()
  private pending:AbortController|null = null
  private accepted:{scope:PredictionScope;candidate:Candidate}|null = null
  private request:Request
  private changed:()=>void
  private event:(scope:PredictionScope,run:string,event:string)=>void
  constructor(request:Request,changed:()=>void,event:(scope:PredictionScope,run:string,event:string)=>void=()=>{}) {
    this.request=request;this.changed=changed;this.event=event
  }
  update(scope:PredictionScope) {
    const prior=this.scope
    if(prior && JSON.stringify(prior)!==JSON.stringify(scope)) {
      if(key(prior)!==key(scope) || prior.input!==scope.input || prior.enabled!==scope.enabled)this.activityRevision++
      this.dismiss(false)
      if(prior.owner!==scope.owner || prior.conversationId!==scope.conversationId)this.accepted=null
    }
    this.scope={...scope}
  }
  dismiss(userActivity=true) {
    if(userActivity)this.activityRevision++
    if(this.candidate && this.scope)this.event(this.scope,this.candidate.source_run_id,'discarded')
    this.version++;this.pending?.abort();this.pending=null;this.candidate=null;this.changed()
  }
  async finish(run:string) {
    const scope=this.scope
    if(!scope)return
    const identity=JSON.stringify([scope.owner,scope.conversationId,run])
    if(this.seen.has(identity))return
    this.seen.add(identity)
    if(!eligible(scope))return
    const version=this.version,controller=new AbortController()
    this.pending=controller
    const timer=setTimeout(()=>controller.abort(),16_000)
    try {
      const value=await this.request({source_run_id:run,composer_revision:version,enabled:true},controller.signal)
      if(controller.signal.aborted || this.pending!==controller || version!==this.version || !this.scope
        || key(this.scope)!==key(scope) || !eligible(this.scope) || value.kind!=='suggestion'
        || value.conversation_id!==scope.conversationId || value.source_run_id!==run || value.composer_revision!==version
        || typeof value.result_revision!=='string' || !value.result_revision || typeof value.text!=='string'
        || !value.text.trim() || value.text.length>160)return
      this.candidate=value as Candidate;this.event(scope,run,'displayed');this.changed()
    } catch { /* Optional assistance never blocks typing or exposes a chat error. */ }
    finally {clearTimeout(timer);if(this.pending===controller)this.pending=null}
  }
  accept(current:PredictionScope):string|null {
    if(!this.scope || key(current)!==key(this.scope) || !eligible(current) || !this.candidate)return null
    const candidate=this.candidate
    this.accepted={scope:{...current},candidate};this.candidate=null
    this.event(current,candidate.source_run_id,'accepted');this.version++;this.changed()
    return candidate.text
  }
  sent(text:string) {
    if(!this.accepted || !this.scope || key(this.scope)!==key(this.accepted.scope))return
    const {scope,candidate}=this.accepted
    this.event(scope,candidate.source_run_id,text===candidate.text?'sent':'modified_sent');this.accepted=null
  }
}

export function shouldAcceptPrediction(event:{key:string;shiftKey?:boolean;ctrlKey?:boolean;altKey?:boolean;metaKey?:boolean;isComposing?:boolean;keyCode?:number},hasCandidate:boolean,hasMenu:boolean) {
  return hasCandidate && !hasMenu && event.key==='Tab' && !event.shiftKey && !event.ctrlKey && !event.altKey
    && !event.metaKey && !event.isComposing && event.keyCode!==229
}
