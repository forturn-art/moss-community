/** Shared personal-file action. Human confirmation is a separate server request. */
import {useCallback,useEffect,useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {API,jfetch} from './view-request'
import {getToken} from './auth'
import './r8-file-dialog.css'

type Info={file_ref:string;name:string;version:number;sha256:string;total_bytes:number}
type Preview={review_digest:string;files:{name:string;size_bytes:number;preview:string}[]}
type Run={run_id?:string;state:string;error?:string;receipts?:unknown[]}
const BASE=API+'/user-space/runs'
const active=new Set(['preparing','running','cancelling','cleaning','confirming'])
const retained=new Set(['cleanup_pending','saved_cleanup_pending'])
const labels:Record<string,string>={loading:'正在读取所选文件',ready:'准备处理',unavailable:'隔离处理当前不可用',preparing:'正在准备隔离环境',running:'正在隔离处理',cancelling:'正在停止并清理',cleaning:'正在清理临时结果',confirming:'正在保存确认的结果',review:'请预览结果后确认保存',saved:'已保存到个人空间',partially_saved:'部分结果已保存',cancelled:'已取消',failed:'处理未完成',cleanup_pending:'清理尚未完成',saved_cleanup_pending:'结果已保存，清理尚未完成'}
function friendly(error:unknown){
 const code=error instanceof Error?error.message:String(error)
 if(code==='r8_environment_unavailable')return '当前部署未提供可用的隔离执行环境，个人空间与Office功能仍可正常使用。'
 if(/quota|capacity/.test(code))return '当前可用空间不足，或已有处理正在进行，请稍后重试。'
 if(/file_changed|preview_changed/.test(code))return '文件或预览已变化，请关闭后重新选择文件。'
 if(/access|permission|session|401|404/.test(code))return '登录或文件访问权限已变化，请重新登录或选择有权限的文件。'
 if(/timeout/.test(code))return '处理超过时间限制，已停止。请缩小处理范围后重试。'
 if(/invalid_input|too_large/.test(code))return '请选择8 MB以内的CSV或TXT文件。'
 return '操作暂未完成，请检查处理脚本后重试。'
}
export function canProcessFile(name:string,permissions:string[]){
 return /\.(csv|txt)$/i.test(name)&&['task:run','resource:query'].every(p=>permissions.includes(p))
}
export function useR8FileRun(onSaved?:()=>void){
 const [file,setFile]=useState<string|null>(null)
 const resolve=useRef<(()=>void)|null>(null),saved=useRef(onSaved);saved.current=onSaved
 const open=useCallback((ref:string)=>new Promise<void>((done,reject)=>{
  if(resolve.current){reject(new Error('请先完成当前文件处理'));return}
  if(typeof ref!=='string'||!ref||ref.length>200){reject(new Error('文件引用无效'));return}
  resolve.current=done;setFile(ref)
 }),[])
 const close=useCallback(()=>{setFile(null);resolve.current?.();resolve.current=null},[])
 useEffect(()=>()=>{resolve.current?.();resolve.current=null},[])
 return {open,dialog:file?<R8FileDialog key={file} fileRef={file} onClose={close} onSaved={()=>saved.current?.()}/>:null}
}
export function R8FileDialog({fileRef,onClose,onSaved}:{fileRef:string;onClose:()=>void;onSaved?:()=>void}){
 const [info,setInfo]=useState<Info|null>(null),[script,setScript]=useState('')
 const [phase,setPhase]=useState('loading'),[run,setRun]=useState<string|null>(null)
 const [preview,setPreview]=useState<Preview|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const cancelOriginal=useRef<((id:string)=>Promise<unknown>)|null>(null)
 const panel=useRef<HTMLDivElement>(null),alive=useRef(true),runRef=useRef<string|null>(null),terminal=useRef(false),notified=useRef(false)
 const apply=(value:Run)=>{if(alive.current){setPhase(value.state);terminal.current=!active.has(value.state)&&value.state!=='review'&&!retained.has(value.state)}}
 const notify=()=>{if(!notified.current){notified.current=true;onSaved?.()}}
 useEffect(()=>{
  alive.current=true
  const abort=new AbortController(),before=document.activeElement as HTMLElement|null
  panel.current?.focus()
  void jfetch(BASE,{signal:abort.signal}).then(status=>{
   if(status.available!==true)throw new Error('r8_environment_unavailable')
   return jfetch(API+'/user-space/files/'+encodeURIComponent(fileRef),{signal:abort.signal})
  }).then((value:Info)=>{
   if(!alive.current)return
   setInfo(value);setScript(`from pathlib import Path\n\nsource = Path('/input') / ${JSON.stringify(value.name)}\nlines = source.read_text(encoding='utf-8').splitlines()\nPath('/out/result.txt').write_text(f'共{len(lines)}行（含表头）', encoding='utf-8')\n`);setPhase('ready')
  }).catch(e=>{if(!abort.signal.aborted&&alive.current){setError(friendly(e));setPhase(e instanceof Error&&e.message==='r8_environment_unavailable'?'unavailable':'failed')}})
  return()=>{alive.current=false;abort.abort();before?.focus();if(runRef.current&&!terminal.current)void (cancelOriginal.current?.(runRef.current)||jfetch(BASE+'/'+runRef.current+'/cancel',{method:'POST',keepalive:true})).catch(()=>{})}
 },[fileRef])
 async function readPreview(id:string){const value=await jfetch(BASE+'/'+id+'/preview');if(alive.current)setPreview(value)}
 useEffect(()=>{
  if(!run)return
  let stopped=false,timer:ReturnType<typeof setTimeout>|undefined
  const abort=new AbortController()
  const poll=async()=>{
   try{
    const value:Run=await jfetch(BASE+'/'+run,{signal:abort.signal})
    if(stopped||!alive.current)return
    apply(value)
    if(value.state==='review'){await readPreview(run);return}
    if(!active.has(value.state))return
    timer=setTimeout(poll,700)
   }catch(e){if(!stopped&&alive.current)setError(friendly(e))}
  }
  void poll()
  return()=>{stopped=true;abort.abort();if(timer)clearTimeout(timer)}
 },[run])
 async function start(){
  if(!info||busy)return
  if(!script.trim()||new TextEncoder().encode(script).length>16384){setError('请输入16 KB以内的处理脚本。');return}
  setBusy(true);setError('')
  try{
   const authorization='Bearer '+getToken()
   const cleanup=(id:string)=>jfetch(BASE+'/'+id+'/cancel',{method:'POST',keepalive:true,headers:{Authorization:authorization}})
   const value=await jfetch(BASE,{method:'POST',headers:{'Content-Type':'application/json',Authorization:authorization},body:JSON.stringify({file_ref:info.file_ref,expected_version:info.version,expected_sha256:info.sha256,script})})
   cancelOriginal.current=cleanup;runRef.current=value.run_id;terminal.current=false
   if(!alive.current){void cleanup(value.run_id).catch(()=>{});return}
   setRun(value.run_id);setPhase('preparing')
  }catch(e){if(alive.current){setError(friendly(e));if(e instanceof Error&&e.message==='r8_environment_unavailable')setPhase('unavailable')}}finally{if(alive.current)setBusy(false)}
 }
 async function confirm(){
  if(!run||!preview||busy)return
  setBusy(true);setError('');setPhase('confirming')
  try{
   const value:Run=await jfetch(BASE+'/'+run+'/confirm',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({review_digest:preview.review_digest})})
   apply(value);if(value.receipts?.length)notify()
  }catch(e){
   if(alive.current){setError(friendly(e));try{const value=await jfetch(BASE+'/'+run);apply(value);if(value.receipts?.length)notify()}catch{setPhase('review')}}
  }finally{if(alive.current)setBusy(false)}
 }
 async function stop(close=false){
  if(busy)return
  if(!run||terminal.current){onClose();return}
  setBusy(true);setError('');setPhase('cancelling')
  try{
   let value:Run=await jfetch(BASE+'/'+run+'/cancel',{method:'POST'})
   const end=Date.now()+80000
   while(active.has(value.state)&&Date.now()<end){await new Promise(done=>setTimeout(done,500));value=await jfetch(BASE+'/'+run)}
   if(!alive.current)return
   apply(value)
   if(retained.has(value.state)||active.has(value.state))setError('清理尚未完成。可重试；关闭窗口会保留恢复记录。')
   else if(close)onClose()
  }catch(e){if(alive.current)setError(friendly(e))}finally{if(alive.current)setBusy(false)}
 }
 const close=()=>{if(!busy){if(run&&!terminal.current)void stop(true);else onClose()}}
 useEffect(()=>{
  const key=(event:KeyboardEvent)=>{
   if(event.key==='Escape'){event.preventDefault();close()}
   if(event.key==='Tab'){
    const nodes=panel.current?.querySelectorAll<HTMLElement>('button:not([disabled]),textarea:not([disabled]),[tabindex="0"]')
    if(!nodes?.length){event.preventDefault();return}
    const first=nodes[0],last=nodes[nodes.length-1]
    if(event.shiftKey&&(document.activeElement===first||document.activeElement===panel.current)){event.preventDefault();last.focus()}
    else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}
   }
  }
  document.addEventListener('keydown',key);return()=>document.removeEventListener('keydown',key)
 })
 return createPortal(<div className="modal" onClick={close}>
  <div className="modal-box r8-run-dialog" ref={panel} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby="r8-title" onClick={event=>event.stopPropagation()}>
   <div className="dlg-head"><h3 id="r8-title">隔离处理</h3><button className="dlg-x" aria-label="关闭隔离处理" disabled={busy} onClick={close}>✕</button></div>
   <div className="dlg-object">{info?.name||'所选文件'}</div>
   <p className="dlg-msg">只读取本次所选文件，最长运行60秒。结果预览后，由你确认保存。</p>
   {phase==='ready'&&<label>处理脚本 <span className="r8-hint">已填入统计文本行数的示例，可替换为自己的Python脚本。文件位于/input，结果写入/out。</span><textarea className="cfg-input" aria-label="处理脚本" spellCheck={false} value={script} onChange={event=>setScript(event.target.value)} disabled={busy}/></label>}
   <p role="status" className="r8-status">{labels[phase]||'正在处理'}</p>
   {error&&<p className="error-banner" role="alert">{error}</p>}
   {preview&&phase==='review'&&<div className="r8-results">{preview.files.map((file,index)=><section key={index}><h4>{file.name}<small>{file.size_bytes} B</small></h4><pre>{file.preview}</pre></section>)}<p className="r8-hint">以上为预览，尚未写入个人空间。</p></div>}
   <div className="btns r8-actions">
    {phase==='ready'&&<button className="btn primary" onClick={()=>void start()} disabled={!info||busy}>开始处理</button>}
    {phase==='review'&&preview&&<button className="btn primary" onClick={()=>void confirm()} disabled={busy}>确认保存到个人空间</button>}
    {phase==='review'&&!preview&&<button className="btn" onClick={()=>void readPreview(run!).catch(e=>setError(friendly(e)))}>重新读取预览</button>}
    {(active.has(phase)||retained.has(phase))&&<button className="btn" onClick={()=>void stop()} disabled={busy}>{retained.has(phase)?'重试清理':'停止处理'}</button>}
    {retained.has(phase)&&<button className="btn" disabled={busy} onClick={onClose}>关闭窗口</button>}
    {!active.has(phase)&&!retained.has(phase)&&<button className="btn" onClick={close} disabled={busy}>{phase==='saved'||phase==='partially_saved'?'完成':phase==='review'?'放弃结果':'关闭'}</button>}
   </div>
  </div>
 </div>,document.body)
}
