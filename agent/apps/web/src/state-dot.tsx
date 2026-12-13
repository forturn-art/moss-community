// DSH StateDot（精确 copy 自 dsh-client-ui-primitives/lib/index.js + StateDot.module.css）
// 思考态 = 8 格像素绕圈追灯 SVG（viewBox 0 0 10 10，2×2 rect，坐标 0/4/8，中空），相位 = (index-8)*125ms
const MATRIX_CELLS: [number, number][] = [[0, 0], [4, 0], [8, 0], [8, 4], [8, 8], [4, 8], [0, 8], [0, 4]]
export function StateDot({ state, size = 10, className }: { state: 'ongoing' | 'done' | 'warning' | 'error'; size?: number; className?: string }) {
  if (state === 'ongoing') return (
    <svg className={className ? `matrix ${className}` : 'matrix'} data-state="ongoing" width={size} height={size} viewBox="0 0 10 10" shapeRendering="crispEdges" aria-hidden="true">
      {MATRIX_CELLS.map(([x, y], index) => (
        <rect key={`${x}-${y}`} className="cell" x={x} y={y} width="2" height="2" style={{ animationDelay: `${(index - MATRIX_CELLS.length) * 125}ms` }} />
      ))}
    </svg>
  )
  return <span className={className ? `dot ${className}` : 'dot'} data-state={state} style={{ width: size, height: size }} aria-hidden="true" />
}

