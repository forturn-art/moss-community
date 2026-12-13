export function StatCard({ label, value, onClick }: { label: string; value: string | number; onClick?: () => void }) {
  const content = <><div className="m">{value}</div><div className="l">{label}</div></>
  return onClick ? <button type="button" className="stat-card" style={{ textAlign: 'left', font: 'inherit', cursor: 'pointer' }} onClick={onClick}>{content}</button> : <div className="stat-card">{content}</div>
}
