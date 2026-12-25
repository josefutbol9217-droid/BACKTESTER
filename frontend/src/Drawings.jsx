import { useEffect, useRef, useState } from 'react'
import { priceDecimals } from './symbols.jsx'

// Herramientas de dibujo sobre el gráfico de velas (como en TradingView). Cada dibujo guarda sus puntos en
// tiempo (s, UTC) y precio, así se ve igual en cualquier temporalidad. El imán pega el punto al precio de
// apertura, máximo, mínimo o cierre más cercano de la vela.
export const TOOLS = [
  ['cursor', '↖', 'Cursor: mover el gráfico, elegir y mover dibujos'],
  ['tendencia', '╱', 'Línea de tendencia (2 clics)'],
  ['rayo', '↗', 'Rayo: línea que sigue hacia la derecha (2 clics)'],
  ['extendida', '⟷', 'Línea extendida hacia los dos lados (2 clics)'],
  ['horizontal', '─', 'Línea horizontal (1 clic)'],
  ['vertical', '│', 'Línea vertical (1 clic)'],
  ['canal', '▱', 'Canal paralelo (2 clics para la línea, 1 para el ancho)'],
  ['rectangulo', '▭', 'Rectángulo (2 clics)'],
  ['medir', '⇕', 'Medir: precio, % y velas entre dos puntos (2 clics)'],
]
const NPTS = { tendencia: 2, rayo: 2, extendida: 2, horizontal: 1, vertical: 1, canal: 3, rectangulo: 2, medir: 2 }
const COLORS = ['#2962ff', '#f0b90b', '#26a69a', '#ef5350', '#e040fb', '#ff9800', '#d1d4dc']
const HIT = 6 // píxeles para tocar una línea o un punto

const newId = () => Math.random().toString(36).slice(2, 10)
const pctTxt = (a, b) => `${b >= a ? '+' : ''}${((b / a - 1) * 100).toFixed(2).replace('.', ',')} %`

// distancia de un punto a un segmento
function distSeg(px, py, x1, y1, x2, y2) {
  const dx = x2 - x1
  const dy = y2 - y1
  const L = dx * dx + dy * dy
  const t = L ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / L)) : 0
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
}

// alarga el segmento a hasta los bordes (izquierda si back, derecha si fwd)
function extend(a, b, w, back, fwd) {
  const dx = b.x - a.x
  const dy = b.y - a.y
  if (Math.abs(dx) < 1e-9) return [{ x: a.x, y: back ? -1e4 : a.y }, { x: b.x, y: fwd ? 1e4 : b.y }]
  const m = dy / dx
  const at = (x) => ({ x, y: a.y + m * (x - a.x) })
  const lo = dx > 0 ? (back ? at(-10) : a) : (fwd ? at(-10) : b)
  const hi = dx > 0 ? (fwd ? at(w + 10) : b) : (back ? at(w + 10) : a)
  return dx > 0 ? [lo, hi] : [hi, lo]
}

export default function DrawingLayer({ chart, series, data, drawings, onChange, tool, setTool, magnet }) {
  const svgRef = useRef(null)
  const [, setFrame] = useState(0)
  const [draft, setDraft] = useState(null) // dibujo a medio hacer: {type, points, hover}
  const [sel, setSel] = useState(null)
  const drag = useRef(null)
  const list = drawings ?? []

  const T = data?.time ?? []
  const n = T.length
  const tfSec = n > 1 ? T[n - 1] - T[n - 2] : 60

  // --- conversión entre (tiempo, precio) y píxeles ---
  const logicalOf = (t) => {
    if (!n) return null
    if (t >= T[n - 1]) return n - 1 + (t - T[n - 1]) / tfSec
    if (t <= T[0]) return (t - T[0]) / tfSec
    let lo = 0
    let hi = n - 1
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (T[mid] <= t) lo = mid; else hi = mid }
    return lo + (t - T[lo]) / (T[hi] - T[lo])
  }
  const toXY = (p) => {
    if (!chart || !series) return null
    const lg = logicalOf(p.time)
    const x = lg == null ? null : chart.timeScale().logicalToCoordinate(lg)
    const y = series.priceToCoordinate(p.price)
    return x == null || y == null ? null : { x, y }
  }
  const fromXY = (x, y) => {
    if (!chart || !series || !n) return null
    const lg = chart.timeScale().coordinateToLogical(x)
    if (lg == null) return null
    const i = Math.round(lg)
    const time = i < 0 ? T[0] + i * tfSec : i >= n ? T[n - 1] + (i - n + 1) * tfSec : T[i]
    let price = series.coordinateToPrice(y)
    if (price == null) return null
    if (magnet && i >= 0 && i < n) {
      // imán: el precio de la vela (apertura, máximo, mínimo o cierre) más cercano al cursor
      let best = null
      for (const v of [data.open[i], data.high[i], data.low[i], data.close[i]]) {
        const yy = series.priceToCoordinate(v)
        if (yy != null && (best == null || Math.abs(yy - y) < best[0])) best = [Math.abs(yy - y), v]
      }
      if (best) price = best[1]
    }
    return { time, price }
  }

  // se vuelve a dibujar cuando el gráfico se mueve o cambia de escala
  useEffect(() => {
    if (!chart || !series) return
    let raf
    let last = ''
    const loop = () => {
      const r = chart.timeScale().getVisibleLogicalRange()
      const key = `${r?.from}|${r?.to}|${series.priceToCoordinate(1)}|${series.priceToCoordinate(0)}|${svgRef.current?.clientWidth}|${svgRef.current?.clientHeight}`
      if (key !== last) { last = key; setFrame((f) => f + 1) }
      raf = requestAnimationFrame(loop)
    }
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
  }, [chart, series])

  // teclado: Esc cancela, Supr borra el dibujo elegido
  useEffect(() => {
    const onKey = (e) => {
      if (e.target?.tagName === 'INPUT' || e.target?.tagName === 'TEXTAREA') return
      if (e.key === 'Escape') { setDraft(null); setSel(null); setTool('cursor') }
      if ((e.key === 'Delete' || e.key === 'Backspace') && sel) { onChange(list.filter((d) => d.id !== sel)); setSel(null) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [sel, list, onChange, setTool])
  useEffect(() => { setDraft(null) }, [tool])
  useEffect(() => {
    if (!chart) return
    const h = () => { if (!drag.current) setSel(null) }
    chart.subscribeClick(h)
    return () => chart.unsubscribeClick(h)
  }, [chart])

  const local = (e) => {
    const r = svgRef.current.getBoundingClientRect()
    return [e.clientX - r.left, e.clientY - r.top]
  }
  const showCross = (pt) => {
    if (!pt || !chart?.setCrosshairPosition) return
    const lg = logicalOf(pt.time)
    if (lg != null && lg >= 0 && lg < n) chart.setCrosshairPosition(pt.price, T[Math.round(lg)], series)
  }

  // --- dibujar con una herramienta ---
  const onDrawMove = (e) => {
    const pt = fromXY(...local(e))
    if (!pt) return
    showCross(pt)
    setDraft((d) => (d ? { ...d, hover: pt } : { type: tool, points: [], hover: pt }))
  }
  const onDrawClick = (e) => {
    const pt = fromXY(...local(e))
    if (!pt) return
    const pts = [...(draft?.points ?? []), pt]
    if (pts.length >= NPTS[tool]) {
      const d = { id: newId(), type: tool, points: pts, color: tool === 'medir' ? '#2962ff' : COLORS[0], width: 2 }
      onChange([...list, d])
      setDraft(null)
      setSel(d.id)
      setTool('cursor')
    } else setDraft({ type: tool, points: pts, hover: pt })
  }

  // --- mover dibujos (con el cursor) ---
  const startDrag = (e, id, k) => {
    e.stopPropagation()
    e.preventDefault()
    setSel(id)
    const d = list.find((x) => x.id === id)
    drag.current = { id, k, start: fromXY(...local(e)), orig: d.points }
    e.target.setPointerCapture?.(e.pointerId)
  }
  const onDragMove = (e) => {
    const g = drag.current
    if (!g) return
    const pt = fromXY(...local(e))
    if (!pt || !g.start) return
    onChange(list.map((d) => {
      if (d.id !== g.id) return d
      if (g.k == null) { // todo el dibujo
        const dt = pt.time - g.start.time
        const dp = pt.price - g.start.price
        return { ...d, points: g.orig.map((p) => ({ time: p.time + dt, price: p.price + dp })) }
      }
      return { ...d, points: d.points.map((p, j) => (j === g.k ? pt : p)) }
    }), true)
  }
  const endDrag = () => {
    if (drag.current) onChange(list, false)
    drag.current = null
  }

  // ancho del área de las velas (sin la escala de precios de la derecha)
  let W = svgRef.current?.clientWidth ?? 0
  try { W -= chart?.priceScale('right').width() ?? 0 } catch { /* sin escala */ }
  const H = svgRef.current?.clientHeight ?? 0

  // forma de cada dibujo en píxeles
  const shapes = (d, pts) => {
    const P = pts.map(toXY)
    if (P.some((p) => p == null)) return null
    const [a, b, c] = P
    const out = { lines: [], polys: [], labels: [] }
    switch (d.type) {
      case 'horizontal': out.lines.push([{ x: -10, y: a.y }, { x: W + 10, y: a.y }]); out.labels.push({ x: W - 4, y: a.y - 4, text: pts[0].price.toFixed(priceDecimals(data?.symbol)), anchor: 'end' }); break
      case 'vertical': out.lines.push([{ x: a.x, y: -10 }, { x: a.x, y: H + 10 }]); break
      case 'tendencia': if (b) out.lines.push([a, b]); break
      case 'rayo': if (b) out.lines.push(extend(a, b, W, false, true)); break
      case 'extendida': if (b) out.lines.push(extend(a, b, W, true, true)); break
      case 'canal': {
        if (!b) break
        out.lines.push([a, b])
        if (c) {
          // la paralela pasa por el tercer punto
          const m = b.x !== a.x ? (b.y - a.y) / (b.x - a.x) : 0
          const off = c.y - (a.y + m * (c.x - a.x))
          const a2 = { x: a.x, y: a.y + off }
          const b2 = { x: b.x, y: b.y + off }
          out.lines.push([a2, b2])
          out.lines.push([{ x: (a.x + a2.x) / 2, y: (a.y + a2.y) / 2 }, { x: (b.x + b2.x) / 2, y: (b.y + b2.y) / 2 }, 'mid'])
          out.polys.push([a, b, b2, a2])
        }
        break
      }
      case 'rectangulo':
      case 'medir': {
        if (!b) break
        const box = [a, { x: b.x, y: a.y }, b, { x: a.x, y: b.y }]
        out.polys.push(box)
        box.forEach((p, j) => out.lines.push([p, box[(j + 1) % 4], d.type === 'medir' ? 'thin' : null]))
        if (d.type === 'medir') {
          const p0 = pts[0].price
          const p1 = pts[1].price
          const bars = Math.round(logicalOf(pts[1].time) - logicalOf(pts[0].time))
          out.measure = { x: (a.x + b.x) / 2, y: Math.min(a.y, b.y) - 8, up: p1 >= p0,
            text: `${(p1 - p0 >= 0 ? '+' : '') + (p1 - p0).toFixed(priceDecimals(data?.symbol))} (${pctTxt(p0, p1)}) · ${bars} velas` }
          out.lines.push([{ x: (a.x + b.x) / 2, y: a.y }, { x: (a.x + b.x) / 2, y: b.y }, 'arrow'])
        }
        break
      }
      default:
    }
    return { P, ...out }
  }

  const renderOne = (d, pts, isDraft) => {
    const s = shapes(d, pts)
    if (!s) return null
    const selected = !isDraft && sel === d.id
    const measure = d.type === 'medir'
    const col = measure ? (s.measure?.up === false ? '#ef5350' : '#2962ff') : d.color
    return (
      <g key={d.id ?? 'draft'}>
        {s.polys.map((pl, j) => (
          <polygon key={`p${j}`} points={pl.map((p) => `${p.x},${p.y}`).join(' ')} fill={col} fillOpacity={0.12} stroke="none"
            style={{ pointerEvents: isDraft ? 'none' : 'auto', cursor: 'move' }}
            onPointerDown={isDraft || tool !== 'cursor' ? undefined : (e) => startDrag(e, d.id, null)} />
        ))}
        {s.lines.map(([p, q, kind], j) => (
          <g key={`l${j}`}>
            <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} stroke={col} strokeWidth={kind === 'thin' || kind === 'mid' ? 1 : d.width ?? 2}
              strokeDasharray={kind === 'mid' ? '4 4' : undefined} markerEnd={kind === 'arrow' ? 'url(#flecha)' : undefined} />
            {!isDraft && tool === 'cursor' && (
              <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} stroke="transparent" strokeWidth={HIT * 2} style={{ pointerEvents: 'stroke', cursor: 'move' }}
                onPointerDown={(e) => startDrag(e, d.id, null)} />
            )}
          </g>
        ))}
        {s.labels.map((l, j) => <text key={`t${j}`} x={l.x} y={l.y} fill={col} fontSize={11} textAnchor={l.anchor}>{l.text}</text>)}
        {s.measure && (
          <g>
            <rect x={s.measure.x - 95} y={s.measure.y - 16} width={190} height={20} rx={4} fill={col} />
            <text x={s.measure.x} y={s.measure.y - 2} fill="#fff" fontSize={12} textAnchor="middle">{s.measure.text}</text>
          </g>
        )}
        {(selected || isDraft) && s.P.map((p, k) => (
          <circle key={`h${k}`} cx={p.x} cy={p.y} r={5} fill="#131722" stroke={col} strokeWidth={2}
            style={{ pointerEvents: isDraft ? 'none' : 'auto', cursor: 'grab' }} onPointerDown={isDraft ? undefined : (e) => startDrag(e, d.id, k)} />
        ))}
      </g>
    )
  }

  const drawing = tool !== 'cursor'
  const selD = list.find((d) => d.id === sel)
  return (
    <>
      <svg ref={svgRef} className="draw-layer" style={{ pointerEvents: drawing ? 'auto' : 'none', cursor: drawing ? 'crosshair' : 'default' }}
        onPointerMove={drawing ? onDrawMove : onDragMove} onPointerUp={endDrag} onPointerLeave={() => drawing && setDraft((d) => (d && d.points.length ? d : null))}
        onClick={drawing ? onDrawClick : undefined}>
        <defs>
          <marker id="flecha" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#d1d4dc" />
          </marker>
        </defs>
        {list.map((d) => renderOne(d, d.points, false))}
        {draft && draft.points.length > 0 && renderOne({ ...draft, color: COLORS[0], width: 2 }, [...draft.points, draft.hover], true)}
        {draft && !draft.points.length && draft.hover && NPTS[tool] === 1 && renderOne({ ...draft, color: COLORS[0], width: 1 }, [draft.hover], true)}
      </svg>
      {selD && tool === 'cursor' && (
        <div className="draw-edit">
          {selD.type !== 'medir' && COLORS.map((c) => (
            <button key={c} className={`swatch ${selD.color === c ? 'on' : ''}`} style={{ background: c }} title="Color"
              onClick={() => onChange(list.map((d) => (d.id === sel ? { ...d, color: c } : d)))} />
          ))}
          {selD.type !== 'medir' && (
            <select value={selD.width ?? 2} title="Grosor" onChange={(e) => onChange(list.map((d) => (d.id === sel ? { ...d, width: Number(e.target.value) } : d)))}>
              {[1, 2, 3, 4].map((w) => <option key={w} value={w}>{w} px</option>)}
            </select>
          )}
          <button title="Borrar este dibujo (Supr)" onClick={() => { onChange(list.filter((d) => d.id !== sel)); setSel(null) }}>🗑</button>
        </div>
      )}
    </>
  )
}

export function DrawToolbar({ tool, setTool, magnet, setMagnet, count, onClear }) {
  return (
    <div className="draw-bar">
      {TOOLS.map(([k, icon, title]) => (
        <button key={k} className={tool === k ? 'on' : ''} title={title} onClick={() => setTool(k)}>{icon}</button>
      ))}
      <span className="draw-sep" />
      <button className={magnet ? 'on' : ''} title={magnet ? 'Imán activado: los puntos se pegan a la apertura, máximo, mínimo o cierre de la vela' : 'Imán desactivado'}
        onClick={() => setMagnet(!magnet)}>🧲</button>
      <button title="Borrar todos los dibujos" disabled={!count} onClick={() => window.confirm(`¿Borrar los ${count} dibujos del gráfico?`) && onClear()}>🗑</button>
    </div>
  )
}
