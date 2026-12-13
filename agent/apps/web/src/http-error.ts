/** Retain both platform detail and public SDK error envelopes. */
export function httpErrorMessage(body:any,status:number):string {
 if(body?.detail)return typeof body.detail==='string'?body.detail:body.detail.message||JSON.stringify(body.detail)
 if(typeof body?.error==='string'&&body.error)return body.error
 if(typeof body?.error?.code==='string'&&body.error.code)return body.error.code
 return `HTTP ${status}`
}
