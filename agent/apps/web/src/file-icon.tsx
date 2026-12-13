export function FileTypeIcon({ name }: { name: string }) {
  const ext = name.split('.').pop()?.toLowerCase() || ''
  const label = /^(doc|docx)$/.test(ext) ? 'W' : /^(xls|xlsx|csv)$/.test(ext) ? 'X' : ext === 'pdf' ? 'PDF' : /^(png|jpe?g|gif|webp)$/.test(ext) ? 'IMG' : 'TXT'
  return <svg className="file-type-icon" style={{width:24,height:28,minWidth:24,maxWidth:24,flex:"0 0 24px",padding:0,color:"var(--accent)"}} data-format={label} width="28" height="32" viewBox="0 0 28 32" fill="none" aria-hidden="true"><path d="M5 2h12l6 6v22H5zM17 2v7h6" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /><text x="14" y="23" textAnchor="middle" fill="currentColor" fontSize={label.length > 1 ? 7 : 11} fontFamily="sans-serif" fontWeight="600">{label}</text></svg>
}
