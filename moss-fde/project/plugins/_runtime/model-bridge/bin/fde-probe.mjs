// Private one-shot stdin adapter for the standalone developer model connection.
import { request } from 'node:https';
import { isIP } from 'node:net';
import { pathToFileURL } from 'node:url';
import { compatibleSnapshot } from '../src/compatible.mjs';

export function pinnedRequest(address) {
  const family = isIP(address);
  if (!family) throw Error('invalid pinned address');
  return (url, init) => new Promise((resolve, reject) => {
    const endpoint = new URL(url);
    if (endpoint.protocol!=='https:' || endpoint.port && endpoint.port!=='443'
        || endpoint.username || endpoint.password || init.redirect!=='error') return reject(Error('invalid endpoint'));
    const lookup = (_host, options, done) => options.all
      ? done(null,[{address,family}]) : done(null,address,family);
    const call = request(endpoint,{method:init.method,headers:init.headers,signal:init.signal,
      lookup,agent:false}, async response => {
      try {
        const status = response.statusCode;
        if (status<200 || status>=300) {
          response.destroy();
          return resolve(new Response(null,{status}));
        }
        let size=0;
        const chunks=[];
        for await (const chunk of response) {
          if ((size+=chunk.length)>131072) throw Error('response too large');
          chunks.push(chunk);
        }
        resolve(new Response(status===204 || status===205 ? null : Buffer.concat(chunks),{status}));
      } catch (error) { response.destroy();reject(error); }
    });
    call.once('error',reject);
    call.end(init.body);
  });
}

function failureState(error) {
  return ({TimeoutError:'timeout', AbortError:'timeout'})[error.name] ??
    ({UPSTREAM_HTTP_401:'invalid_credential',UPSTREAM_HTTP_403:'invalid_credential',
      UPSTREAM_HTTP_429:'rate_limited',UPSTREAM_HTTP_404:'model_unavailable',
      INVALID_MODEL_OUTPUT:'invalid_response',INVALID_CONNECTION:'invalid_endpoint'})[error.code] ??
    'provider_failed';
}

export async function probe({base,model,key,address}, {transport, timeout=8000}={}) {
  try {
    const signal = AbortSignal.timeout(timeout);
    const snapshot=compatibleSnapshot({id:'fde-model-probe',provider:'openai-compatible',model},
      {api_base:base,api_key:key},{request:transport ?? pinnedRequest(address)});
    try {
      const output=await snapshot.complete({model:'fde-model-probe',messages:[{role:'user',content:'Reply with OK.'}],
        max_tokens:12},signal);
      return {state:'connected',reported_model:output.provider_reported_model ?? null};
    } finally {snapshot.close();}
  } catch(error) {
    return {state:failureState(error),reported_model:null};
  }
}

const textFailure = state => ({state,reported_model:null,output:'',usage:null});

export async function completeText({base,model,key,address,messages}, {transport,timeout=8000}={}) {
  try {
    const signal=AbortSignal.timeout(timeout);
    const id='fde-managed-text';
    const snapshot=compatibleSnapshot({id,provider:'openai-compatible',model},
      {api_base:base,api_key:key},{request:transport ?? pinnedRequest(address)});
    try {
      const response=await snapshot.complete({model:id,messages,max_tokens:2048},signal);
      const choice=response.choices[0];
      if(choice.finish_reason!=='stop')return textFailure('incomplete_output');
      const output=choice.message.content;
      if(typeof output!=='string' || !output.trim() || Buffer.byteLength(output)>32768
          || choice.message.tool_calls) return textFailure('invalid_response');
      const counts=response.usage;
      const usage=counts ? {input_tokens:counts.prompt_tokens,output_tokens:counts.completion_tokens,
        total_tokens:counts.total_tokens} : null;
      return {state:'completed',reported_model:response.provider_reported_model ?? null,output,usage};
    } finally {snapshot.close();}
  } catch(error) {return textFailure(failureState(error));}
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  let size=0;const chunks=[];
  try {
    for await (const part of process.stdin) {
      if ((size+=part.length)>262144) throw Error('input too large');
      chunks.push(part);
    }
    const input=JSON.parse(Buffer.concat(chunks).toString('utf8'));
    if(input.operation==='complete' && Number.isInteger(input.timeout_ms)
        && input.timeout_ms>=1 && input.timeout_ms<=90000)
      process.stdout.write(JSON.stringify(await completeText(input,{timeout:input.timeout_ms})));
    else if(input.operation===undefined && size<=8192) process.stdout.write(JSON.stringify(await probe(input)));
    else throw Error('invalid operation');
  } catch { process.stdout.write('{"state":"provider_failed","reported_model":null}'); }
}
