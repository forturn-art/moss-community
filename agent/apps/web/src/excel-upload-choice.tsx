import {useEffect, useId, useRef, useState} from 'react'
export type UploadChoice = {purpose: 'attachment' | 'excel-intake'; saveOriginal: boolean}
export function uploadUrl(api: string, choice: UploadChoice | null): string {
  return choice?.purpose === 'excel-intake'
    ? `${api}/files/upload?purpose=excel-intake&save_original=${choice.saveOriginal ? 'true' : 'false'}`
    : `${api}/files/upload`
}

type Request = {file: File; resolve: (value: UploadChoice | null) => void}
export function useExcelUploadChoice(sessionKey: string) {
  const [request,setRequest] = useState<Request | null>(null)
  const pending = useRef<Request | null>(null)
  const finish = (value: UploadChoice | null) => {
    const current=pending.current; pending.current=null; setRequest(null); current?.resolve(value)
  }
  useEffect(() => {
    setRequest(null)
    return () => {pending.current?.resolve(null); pending.current=null}
  },[sessionKey])
  const choose = (file: File): Promise<UploadChoice | null> => {
    if (!/\.xlsx$/i.test(file.name)) return Promise.resolve({purpose:'attachment',saveOriginal:false})
    if (pending.current) return Promise.resolve(null)
    return new Promise(resolve => {const next={file,resolve};pending.current=next;setRequest(next)})
  }
  return {choose, dialog:request ? <ExcelUploadChoice key={request.file.name} file={request.file} onFinish={finish}/> : null}
}

export function ExcelUploadChoice({file,onFinish}:{file:File;onFinish:(value:UploadChoice|null)=>void}) {
  const id=useId()
  const [purpose,setPurpose]=useState<UploadChoice['purpose']>('attachment')
  const [saveOriginal,setSaveOriginal]=useState(false)
  const scope=useRef<HTMLDivElement>(null)
  return <div className="modal" onClick={()=>onFinish(null)}>
    <div ref={scope} className="modal-box" role="dialog" aria-modal="true" aria-labelledby={id} style={{width:480,maxWidth:'calc(100vw - 32px)'}} onClick={e=>e.stopPropagation()} onKeyDown={e=>{
      if(e.key==='Escape'){e.preventDefault();onFinish(null)}
      if(e.key==='Tab'){
        const items=Array.from(scope.current?.querySelectorAll<HTMLElement>('button,input:not(:disabled)')||[])
        const first=items[0],last=items[items.length-1]
        if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus()}
        else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus()}
      }
    }}>
      <div className="dlg-head"><h3 id={id}>添加 Excel</h3><button type="button" className="dlg-x" aria-label="关闭" onClick={()=>onFinish(null)}>×</button></div>
      <div className="dlg-object" style={{overflowWrap:'anywhere'}}>{file.name}</div>
      <fieldset style={{border:0,padding:0,margin:'16px 0'}}><legend className="cfg-label">这份表如何使用</legend>
        <label style={{display:'flex',gap:8,alignItems:'flex-start',marginTop:10}}><input type="radio" name={id} checked={purpose==='attachment'} onChange={()=>setPurpose('attachment')}/><span>作为对话附件<small style={{display:'block',color:'var(--muted)',marginTop:3}}>沿用普通上传，可阅读和讨论。</small></span></label>
        <label style={{display:'flex',gap:8,alignItems:'flex-start',marginTop:14}}><input type="radio" name={id} checked={purpose==='excel-intake'} onChange={()=>setPurpose('excel-intake')}/><span>识别并整理入库<small style={{display:'block',color:'var(--muted)',marginTop:3}}>先核对结构和疑问，数据入库前还会展示简报并请你确认。</small></span></label>
      </fieldset>
      {purpose==='excel-intake'&&<div style={{padding:'12px 14px',border:'1px solid var(--border)',borderRadius:'var(--radius-sm)',marginBottom:16}}>
        <label style={{display:'flex',gap:8,alignItems:'center'}}><input type="checkbox" checked={saveOriginal} onChange={e=>setSaveOriginal(e.target.checked)}/>同时保存原 Excel</label>
        <p className="dlg-msg" style={{margin:'8px 0 0'}}>{saveOriginal?'明确保存原件，沿个人空间正式文件规则保留。':'本功能新上传的原件默认临时保留30天。已有或去重复用的原件沿原规则，不降级或续期。'}</p>
      </div>}
      <div className="btns"><button type="button" className="btn" autoFocus onClick={()=>onFinish(null)}>取消</button><button type="button" className="btn primary" onClick={()=>onFinish({purpose,saveOriginal:purpose==='excel-intake'&&saveOriginal})}>上传</button></div>
    </div>
  </div>
}
