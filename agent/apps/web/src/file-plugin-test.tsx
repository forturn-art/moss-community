import {useEffect, useRef, useState} from 'react'
import {getAccount} from './auth'
import {PluginMethods, MethodSwitch, downloadMethodResult} from '../../../packages/dsh-ui/plugin-methods'
const FILE_ENGINES = {native: '原生文件（file）', markitdown: '文件转换（MarkItDown）'}
const OCR_ENGINES = {native: '原生识别（Vision / Tesseract）', paddleocr: 'PaddleOCR（本地实验）'}
type Engine = 'native' | 'markitdown' | 'paddleocr'
type Props = {request: (url: string, options?: RequestInit) => Promise<any>; initialPluginId?: string; onDirtyChange?: (dirty: boolean) => void}
type Run = {engine: Engine; version: string; filename: string; sha256: string; elapsed: number; response: any; error: string; time: string}
const ownerKey = () => {const a = getAccount(); return JSON.stringify([a?.id, a?.tenant_id])}
const errorText = (e: any) => typeof e === 'string' ? e : String(e?.message || e?.code || '文件处理失败')
export function FilePluginTest(props: Props) {return <DualEnginePluginTest {...props} pluginId="file"/>}
export function OcrPluginTest(props: Props) {return <DualEnginePluginTest {...props} pluginId="ocr"/>}
function DualEnginePluginTest({request, initialPluginId, pluginId, onDirtyChange}: Props & {pluginId: 'file' | 'ocr'}) {
  const isOcr=pluginId==='ocr', engines:Record<string,string>=isOcr?OCR_ENGINES:FILE_ENGINES
  const formats=isOcr?'图片或 PDF':'Word / Excel / PowerPoint / PDF', maxMB=isOcr?30:50
  const [engine,setEngine] = useState<Engine>(initialPluginId === 'file_markitdown' ? 'markitdown' : 'native')
  const [file,setFile] = useState<File|null>(null), [inventory,setInventory] = useState<Record<string,any>>({}), [results,setResults] = useState<Partial<Record<Engine,Run>>>({})
  const [settings,setSettings] = useState<any>(null), [draft,setDraft] = useState<any>(null), [saving,setSaving] = useState(false)
  const [busy,setBusy] = useState(false), [loading,setLoading] = useState(true), [error,setError] = useState(''), [notice,setNotice] = useState(''), [valid,setValid] = useState(true)
  const owner=useRef(ownerKey()), mounted=useRef(true), serial=useRef(0), loadSerial=useRef(0), input=useRef<HTMLInputElement>(null), pending=useRef<AbortController|null>(null)
  const dirty=!!settings&&!!draft&&JSON.stringify(settings.config)!==JSON.stringify(draft)
  const notify=useRef(onDirtyChange);notify.current=onDirtyChange
  useEffect(()=>{notify.current?.(dirty);return()=>notify.current?.(false)},[dirty])
  useEffect(()=>{const warn=(event:BeforeUnloadEvent)=>{if(dirty){event.preventDefault();event.returnValue=''}};window.addEventListener('beforeunload',warn);return()=>window.removeEventListener('beforeunload',warn)},[dirty])
  const sameOwner=()=>{if(owner.current===ownerKey())return true;serial.current++;loadSerial.current++;pending.current?.abort();if(mounted.current){setFile(null);setResults({});setSettings(null);setDraft(null);setBusy(false);setValid(false);setError('账号已变化，请重新进入测试。');if(input.current)input.current.value=''}return false}
  const load=async()=>{
    if(!sameOwner())return
    const generation=++loadSerial.current;setLoading(true);setError('')
    try{const [data,state]=await Promise.all([request(`/api/v1/hosted-plugins/${pluginId}/context`),request(`/api/v1/plugins/${pluginId}/settings`)]);if(mounted.current&&generation===loadSerial.current&&sameOwner()){if(!state?.config)throw Error('配置读取失败，请重试');setInventory({[pluginId]:data.runtime||{}});setSettings(state);setDraft({...state.config})}}
    catch(e){if(mounted.current&&generation===loadSerial.current&&sameOwner())setError(errorText(e))}
    finally{if(mounted.current&&generation===loadSerial.current)setLoading(false)}
  }
  useEffect(()=>{mounted.current=true;void load();const changed=()=>{sameOwner()};window.addEventListener('storage',changed);return()=>{mounted.current=false;serial.current++;loadSerial.current++;pending.current?.abort();window.removeEventListener('storage',changed)}},[])
  const selectFile=(value:File|null)=>{if(!sameOwner())return;setResults({});setError('');setNotice('');setFile(null);if(!value)return;if(!(isOcr?/\.(png|jpe?g|webp|bmp|tiff?|pdf)$/i:/\.(docx|xlsx|pptx|pdf)$/i).test(value.name)){setError(`请选择${formats}文件。`);return}if(value.size>maxMB*1024*1024){setError(`测试文件不能超过${maxMB}MB。`);return}setFile(value)}
  const unavailable=(selected:Engine)=>{
    if(loading)return '正在读取状态'
    if(!settings)return '配置尚未读取'
    const state=inventory[pluginId]?.state
    if(!(typeof inventory[pluginId]?.invocation_ready==='boolean'?inventory[pluginId].invocation_ready:state==='ready'))return inventory[pluginId]?.error||`插件实例${state==='stopped'?'已停用':'尚未就绪'}`
    if(!settings.config.enabled)return '当前租户未启用此能力'
    if(!settings.config[selected+'_enabled'])return '此方法已停用'
    return ''
  }
  const run=async()=>{
    if(!file||busy||dirty||!sameOwner()||unavailable(engine))return
    const selected=engine,source=file,runId=++serial.current,controller=new AbortController();pending.current=controller;setBusy(true);setError('');setNotice('');const started=performance.now();let digest='',response:any=null,failure=''
    try{
      // The checksum is diagnostic metadata; LAN HTTP browsers may not expose WebCrypto.
      if(globalThis.crypto?.subtle){const bytes=await source.arrayBuffer();digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('')}
      const encoded=await new Promise<string>((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=()=>reject(Error('无法读取测试文件'));reader.readAsDataURL(source)})
      if(!mounted.current||runId!==serial.current||!sameOwner())return
      response=await request(`/api/v1/hosted-plugins/${pluginId}/invoke`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:isOcr?'recognize':'parse',engine:selected,filename:source.name,base64:encoded}),signal:controller.signal})
      if(!response||response.ok!==true)failure=errorText(response?.message||response?.error)
    }catch(e){failure=errorText(e)}finally{if(mounted.current&&runId===serial.current&&sameOwner()){setResults(previous=>({...previous,[selected]:{engine:selected,version:inventory[pluginId]?.version||'未知',filename:source.name,sha256:digest,elapsed:Math.round(performance.now()-started),response,error:failure,time:new Date().toLocaleString()}}));setBusy(false);pending.current=null}}
  }
  const cancel=()=>{serial.current++;pending.current?.abort();pending.current=null;setBusy(false);setNotice('已取消本次测试')}
  const save=async()=>{
    if(!draft||saving||!dirty||!sameOwner())return
    setSaving(true);setError('');setNotice('')
    try{const value=await request(`/api/v1/plugins/${pluginId}/settings`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({config:draft,expected_revision:settings.revision})});if(mounted.current&&sameOwner()){if(!value?.config)throw Error('保存未返回有效配置，请重新读取核对');setSettings(value);setDraft({...value.config});setNotice('设置已保存')}}
    catch(e){if(mounted.current&&sameOwner())setError(errorText(e))}finally{if(mounted.current)setSaving(false)}
  }
  const edit=(key:string,value:unknown)=>{setDraft({...draft,[key]:value});setNotice('')}
  const blocked=unavailable(engine), disableEdit=busy||saving||!valid||loading
  const renderResult=(result:Run)=>{const processing=result.response?.result?.meta?.processing||{},content=result.response?.result?.markdown??result.response?.result?.text;return <div className="plugin-method-result">
    <h3>{engines[result.engine]} · {result.error?'失败':'成功'}</h3><p className="muted">{result.filename} · {result.elapsed} ms · {result.time}</p>
    {result.error&&<p role="alert">{result.error}</p>}{typeof content==='string'&&<pre>{content}</pre>}
    <details><summary>依据、版本与完整结构</summary><p>版本 {result.version} · SHA256 {result.sha256||'未计算'}</p><p>轮次 {processing.rounds??'未提供'} · 重试 {processing.retries??'未提供'} · 截断 {processing.truncated===undefined?'未提供':processing.truncated?'是':'否'}</p><pre>{JSON.stringify(result.response,null,2)}</pre></details>
    <button className="btn" style={{marginTop:12}} onClick={()=>{if(sameOwner())downloadMethodResult(result,`${result.filename}.${result.engine}.json`)}}>下载完整结果</button>
  </div>}
  return <PluginMethods methods={Object.entries(engines).map(([id,label])=>({id,label,description:id==='native'?'日常原生处理':isOcr?'本地识别备选方法':'本地文档转换方法',status:settings?.config?.[id+'_enabled']?'已启用':'未启用'}))} selected={engine} onSelect={id=>{setEngine(id as Engine);setError('');setNotice('')}} disabled={busy||saving||!valid} summary={<span className="muted">配置作用于当前租户 · 保存后生效</span>}>
    <h3>{engines[engine]}</h3>
    <div className="plugin-method-states"><span className="badge">实例：{inventory[pluginId]?.state==='ready'?'运行中':inventory[pluginId]?.state||'读取中'}</span><span className="badge">租户：{settings?.config?.enabled?'已启用':'未启用'}</span><span className="badge">方法：{settings?.config?.[engine+'_enabled']?'已启用':'未启用'}</span></div>
    <p className="muted">{blocked||'允许发起测试；依赖和实际处理结果以本次返回为准。'}</p>
    {error&&<div role="alert" className="asset-notice asset-error">{error}</div>}{notice&&<div role="status" className="asset-notice">{notice}</div>}
    {draft&&<section className="plugin-method-section"><div className="plugin-method-fields">
      <MethodSwitch label="本租户启用" checked={draft.enabled===true} disabled={disableEdit} onChange={value=>edit('enabled',value)}/>
      <MethodSwitch label={engines[engine]} checked={draft[engine+'_enabled']===true} disabled={disableEdit} onChange={value=>edit(engine+'_enabled',value)}/>
      <label>日常默认方法<select className="cfg-input" aria-label="默认引擎" value={draft.default_engine} disabled={disableEdit} onChange={e=>edit('default_engine',e.target.value)}>{Object.entries(engines).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
    </div><div className="plugin-method-actions"><button className="btn primary" disabled={disableEdit||!dirty} onClick={save}>{saving?'保存中…':'保存设置'}</button><button className="btn" disabled={disableEdit||!dirty} onClick={()=>{setDraft({...settings.config});setError('');setNotice('')}}>放弃修改</button><span className="muted">{dirty?'有未保存修改':'已保存设置'}</span></div></section>}
    <section className="plugin-method-section"><h3>单次测试</h3><p className="muted">运行当前方法，使用已保存设置；切换方法不会改变日常默认。测试文件不保存到个人空间。</p>
      <div className="plugin-method-file"><input ref={input} type="file" aria-label="测试文件" hidden accept={isOcr?'.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff,.pdf':'.docx,.xlsx,.pptx,.pdf'} disabled={busy||!valid} onChange={e=>selectFile(e.target.files?.[0]||null)}/><button className="btn" disabled={busy||!valid} onClick={()=>input.current?.click()}>选择测试文件</button><span>{file?file.name:'尚未选择文件'}</span></div>
      <p className="muted">{formats}，最大 {maxMB} MB；每个方法保留当前文件最近一次结果。</p>
      <div className="plugin-method-actions"><button className="btn primary" disabled={!file||busy||loading||!!blocked||dirty||!valid} onClick={run}>运行测试</button>{busy&&<button className="btn" onClick={cancel}>取消测试</button>}<button className="btn" disabled={busy||loading||dirty||saving||!valid} onClick={load}>刷新状态</button></div>
      {blocked&&<p role="status">{blocked}。请确认插件与引擎开关已启用并保存；测试不会自动切换方法。</p>}{busy&&<p role="status">正在处理…</p>}
    </section>
    {results[engine]&&<section className="plugin-method-section">{renderResult(results[engine]!)}</section>}
    {Object.values(results).filter(result=>result.engine!==engine).map(result=><details className="plugin-method-section" key={result.engine}><summary>比较结果 · {engines[result.engine]}</summary>{renderResult(result)}</details>)}
  </PluginMethods>
}
