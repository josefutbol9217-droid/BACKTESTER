import { useEffect, useMemo, useRef, useState } from 'react'
import { createChart, CrosshairMode, LineStyle, LineType } from 'lightweight-charts'
import DrawingLayer, { DrawToolbar } from './Drawings.jsx'
import { priceDecimals, priceFormat } from './symbols.jsx'

const THEME = {
  layout: { background: { color: '#131722' }, textColor: '#d1d4dc', fontSize: 12 },
  grid: { vertLines: { color: '#1e222d' }, horzLines: { color: '#1e222d' } },
  crosshair: { mode: CrosshairMode.Normal },
  rightPriceScale: { borderColor: '#2a2e39', minimumWidth: 80 },
  timeScale: { borderColor: '#2a2e39', timeVisible: true, secondsVisible: false, fixLeftEdge: true },
  localization: { locale: 'es-ES' },
}

// Indicadores que van sobre el precio; el resto va en su propio panel debajo.
export const OVERLAY = new Set(['ema', 'sma', 'bb', 'vwap', 'volumen'])
const PALETTE = ['#2962ff', '#f0b90b', '#e040fb', '#00bcd4', '#ff9800', '#8bc34a', '#f06292', '#9575cd', '#26a69a', '#ef5350']
const LINE_DEFAULTS = {
  rsi: { valor: '#7e57c2', media: '#f7c600', bb_superior: '#4caf50', bb_inferior: '#4caf50' },
  divergencia: { valor: '#7e57c2', media: '#f7c600', tendencia: '#26a69a', div_alcista: '#26a69a', div_bajista: '#ef5350' },
  bb: { media: '#ff6d00', superior: '#2962ff', inferior: '#2962ff' },
  macd: { macd: '#2962ff', senal: '#ff6d00', histograma: '#26a69a' },
  stoch: { k: '#2962ff', d: '#ff6d00' },
  adx: { adx: '#ff5252', di_mas: '#2962ff', di_menos: '#ff9800' },
  volumen: { valor: '#26a69a', media: '#2962ff' },
}
// color propio de cada temporalidad en la vista de varias temporalidades
export const TF_COLORS = { '1m': '#ef5350', '3m': '#f06292', '5m': '#ff9800', '15m': '#f0b90b', '30m': '#8bc34a', '1h': '#26a69a', '2h': '#00bcd4', '4h': '#2962ff', '1D': '#e040fb' }
const LEVEL_DEFAULTS = { rsi: [70, 50, 30], divergencia: [70, 50, 30], stoch: [80, 20], adx: [25] }
const FILL_DEFAULTS = {
  rsi: { bg: true, bgColor: '#7e57c2', upper: 70, lower: 30, grad: true, upColor: '#26a69a', downColor: '#ef5350' },
  divergencia: { bg: true, bgColor: '#7e57c2', upper: 70, lower: 30, grad: false, upColor: '#26a69a', downColor: '#ef5350' },
  stoch: { bg: true, bgColor: '#2962ff', upper: 80, lower: 20, grad: false, upColor: '#26a69a', downColor: '#ef5350' },
}
const HISTOGRAM = { macd: 'histograma', volumen: 'valor' }
const DASH = { solida: LineStyle.Solid, guiones: LineStyle.Dashed, puntos: LineStyle.Dotted }

const baseKey = (key) => key.split('@')[0]
const keyTf = (key) => key.split('@')[1]

export function hexA(hex, a) {
  let h = (hex || '#787b86').replace('#', '')
  if (h.length === 3) h = h.split('').map((c) => c + c).join('')
  const n = parseInt(h, 16)
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`
}

export function levelsOf(ind) {
  return ind.style?.levels ?? (LEVEL_DEFAULTS[ind.type] ?? []).map((v) => ({ value: v, color: '#787b86', visible: true, dash: v === 50 ? 'puntos' : 'guiones' }))
}

export function fillOf(ind) {
  return FILL_DEFAULTS[ind.type] ? { ...FILL_DEFAULTS[ind.type], ...ind.style?.fill } : null
}

// el RSI sin suavizado no dibuja la media; con «SMA + Bandas de Bollinger» dibuja también las bandas
function skipParam(type, key, params) {
  if (type !== 'rsi') return false
  const mt = params?.ma_type ?? 'sma'
  return (mt === 'ninguna' && ['ma_type', 'ma_length', 'bb_mult'].includes(key)) || (key === 'bb_mult' && mt !== 'sma_bb')
}

export function activeLines(type, params, spec) {
  if (type !== 'rsi') return spec.lines
  const mt = params?.ma_type ?? 'sma'
  return spec.lines.filter(([k]) => k === 'valor' || (k === 'media' && mt !== 'ninguna') || (k.startsWith('bb_') && mt === 'sma_bb'))
}

// líneas (clave y nombre) que dibuja el indicador, una por temporalidad si tiene varias
export function styleLines(ind, spec) {
  const lines = activeLines(ind.type, ind.params, spec)
  if (!ind.tfs?.length) return lines
  return ind.tfs.flatMap((tf) => lines.map(([k, lab]) => [`${k}@${tf}`, `${lab} ${tf}`]))
}

export function lineColor(ind, key, index) {
  const own = ind.style?.colors?.[key]
  if (own) return own
  if (keyTf(key)) return TF_COLORS[keyTf(key)] ?? PALETTE[index % PALETTE.length]
  return LINE_DEFAULTS[ind.type]?.[key] ?? PALETTE[index % PALETTE.length]
}

// con varias temporalidades se muestra solo la línea principal de cada una (las demás se pueden activar)
export function lineHidden(ind, key, firstKey) {
  const h = ind.style?.hiddenLines?.[key]
  if (h != null) return h
  if (ind.type === 'divergencia' && !['valor', 'media'].includes(baseKey(key))) return true // 1/−1: para las reglas
  return Boolean(keyTf(key)) && baseKey(key) !== firstKey
}

// Indicador nuevo con sus valores por defecto; las líneas únicas toman un color distinto cada vez.
export function newIndicator(type, catalog, existing) {
  const spec = catalog.indicators[type]
  let k = 1
  while (existing.some((x) => x.id === `${type}${k}`)) k++
  const params = Object.fromEntries(spec.params.map((p) => [p.key, p.default]))
  const style = spec.lines.length === 1 ? { colors: { [spec.lines[0][0]]: PALETTE[existing.length % PALETTE.length] } } : {}
  return { id: `${type}${k}`, type, params, style }
}

export function indTitle(ind, catalog) {
  const spec = catalog?.indicators[ind.type]
  const short = { ema: 'EMA', sma: 'SMA', rsi: 'RSI', bb: 'BB', macd: 'MACD', stoch: 'Estocástico', atr: 'ATR', vwap: 'VWAP', adx: 'ADX', volumen: 'Volumen', divergencia: 'Divergencias RSI' }[ind.type] ?? spec?.label
  const vals = spec ? spec.params.filter((p) => !skipParam(ind.type, p.key, ind.params)).map((p) => {
    const v = ind.params?.[p.key] ?? p.default
    return p.kind === 'select' ? (p.options.find((o) => o[0] === v)?.[1].replace(' + Bandas de Bollinger', '+BB').replace(' (RMA)', '') ?? v) : v
  }) : []
  const tfs = ind.tfs?.length ? ` · ${ind.tfs.join(' ')}` : ''
  return `${short} ${vals.join(' ')}`.trim() + tfs
}

const fmt = (v) => (v == null ? '—' : Math.abs(v) >= 1000 ? v.toLocaleString('es-ES', { maximumFractionDigits: 0 }) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toPrecision(4))

function Legend({ items, hover, onToggle, onEdit, onRemove, ohlc, maxId, onMax }) {
  return (
    <div className="legend">
      {ohlc}
      {items.map(({ ind, title, lines, color }) => (
        <div key={ind.id} className={`legend-row ${ind.style?.hidden ? 'hidden' : ''}`}>
          <span className="legend-title" style={{ color }} onDoubleClick={() => onEdit(ind)}>{title}</span>
          {!ind.style?.hidden && lines.filter((l) => !l.hidden).map((l) => <span key={l.key} style={{ color: l.color }}>{l.tf ? `${l.tf} ` : ''}{fmt(l.values[hover] ?? null)}</span>)}
          <span className="legend-btns">
            <button title={ind.style?.hidden ? 'Mostrar' : 'Ocultar'} onClick={() => onToggle(ind)}>{ind.style?.hidden ? '◌' : '◉'}</button>
            <button title="Configuración" onClick={() => onEdit(ind)}>⚙</button>
            {onMax && !OVERLAY.has(ind.type) && (
              <button title={maxId === ind.id ? 'Volver al gráfico (Esc)' : 'Ver solo este indicador en pantalla completa'} onClick={() => onMax(maxId === ind.id ? null : ind.id)}>{maxId === ind.id ? '🗗' : '⛶'}</button>
            )}
            <button title="Quitar" onClick={() => onRemove(ind)}>✕</button>
          </span>
        </div>
      ))}
    </div>
  )
}

export default function Chart({ data, layout, catalog, onChange, onEdit, onNeedMore, onDrawings }) {
  const needMore = useRef(onNeedMore)
  needMore.current = onNeedMore
  const mainBox = useRef(null)
  const paneBoxes = useRef({})
  const range = useRef(null) // posición visible, contada desde la última vela
  const [hover, setHover] = useState(null)
  const [maxId, setMaxId] = useState(null) // indicador en pantalla completa
  const [api, setApi] = useState(null) // gráfico principal y serie de velas (para los dibujos)
  const [tool, setTool] = useState('cursor')
  const [magnet, setMagnet] = useState(() => { try { return localStorage.getItem('iman') !== '0' } catch { return true } })
  const setMag = (v) => { setMagnet(v); try { localStorage.setItem('iman', v ? '1' : '0') } catch { /* sin almacenamiento */ } }
  useEffect(() => {
    if (!maxId) return
    const onKey = (e) => e.key === 'Escape' && setMaxId(null)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [maxId])

  const inds = layout?.indicators ?? []
  // valores por indicador (vienen del servidor alineados con las velas)
  const valuesById = useMemo(() => {
    const m = {}
    for (const x of data?.indicators ?? []) m[x.id] = x
    return m
  }, [data])
  const items = inds.map((ind) => {
    const got = valuesById[ind.id]
    const firstKey = catalog?.indicators[ind.type]?.lines[0][0]
    const lines = (got?.lines ?? []).map((l, j) => ({ ...l, color: lineColor(ind, l.key, j), hidden: lineHidden(ind, l.key, firstKey) }))
    const color = lines.find((l) => !l.hidden)?.color ?? '#d1d4dc'
    return { ind, title: indTitle(ind, catalog), lines, color: (ind.tfs?.length ? '#d1d4dc' : color), overlay: OVERLAY.has(ind.type) }
  })
  const panes = items.filter((x) => !x.overlay)
  const maxPane = panes.find((p) => p.ind.id === maxId) ? maxId : null
  const styleKey = JSON.stringify(inds.map((x) => [x.id, x.style])) + panes.map((p) => p.ind.id).join() + (maxPane ?? '')

  useEffect(() => {
    if (!data?.time?.length) return
    const T = data.time
    const n = T.length
    const charts = []
    const firstSeries = []
    const firstValues = [] // valores de la primera serie de cada panel (para mover la cruz)
    const mk = (el, opts = {}) => {
      const c = createChart(el, { ...THEME, autoSize: true, ...opts })
      charts.push(c)
      return c
    }
    const lineData = (vals) => T.map((t, i) => (vals[i] == null ? { time: t } : { time: t, value: vals[i] }))
    // temporalidad mayor en diagonal: un punto en cada cierre de su vela y una línea recta inclinada hasta el siguiente
    const diagonalData = (vals) => {
      const pts = []
      for (let i = 0; i < n; i++) if (vals[i] != null && (i === 0 || vals[i] !== vals[i - 1])) pts.push(i)
      const out = T.map((t) => ({ time: t }))
      for (let k = 0; k < pts.length; k++) {
        const a = pts[k]
        const b = k + 1 < pts.length ? pts[k + 1] : null
        if (b == null) { for (let i = a; i < n && vals[i] != null; i++) out[i] = { time: T[i], value: vals[a] }; break }
        for (let i = a; i < b; i++) out[i] = { time: T[i], value: vals[a] + (vals[b] - vals[a]) * (i - a) / (b - a) }
      }
      return out
    }
    const addLines = (chart, it, priceScaleId) => {
      const st = it.ind.style ?? {}
      const type = it.ind.type
      const out = []
      const mtf = Boolean(it.ind.tfs?.length)
      const fill = it.overlay ? null : fillOf(it.ind)
      const levels = it.overlay ? [] : levelsOf(it.ind).filter((l) => l.visible !== false && Number.isFinite(Number(l.value)))
      const bounds = [...levels.map((l) => Number(l.value)), ...(fill && (fill.bg || fill.grad) ? [Number(fill.upper), Number(fill.lower)] : [])]
      const hidden = (l) => l.hidden
      // rellenos primero, para que las líneas queden por encima
      if (fill) {
        const up = Number(fill.upper)
        const lo = Number(fill.lower)
        const flat = { priceScaleId, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, lineWidth: 1,
          topLineColor: 'rgba(0,0,0,0)', bottomLineColor: 'rgba(0,0,0,0)', autoscaleInfoProvider: () => null }
        if (fill.bg) {
          const b = chart.addBaselineSeries({ ...flat, baseValue: { type: 'price', price: Math.min(up, lo) },
            topFillColor1: hexA(fill.bgColor, 0.1), topFillColor2: hexA(fill.bgColor, 0.1), bottomFillColor1: 'rgba(0,0,0,0)', bottomFillColor2: 'rgba(0,0,0,0)' })
          b.setData(T.map((t) => ({ time: t, value: Math.max(up, lo) })))
        }
        const main = it.lines.find((l) => l.key === it.lines[0]?.key && !hidden(l))
        if (fill.grad && !mtf && main) {
          const g1 = chart.addBaselineSeries({ ...flat, baseValue: { type: 'price', price: up },
            topFillColor1: hexA(fill.upColor, 0.55), topFillColor2: hexA(fill.upColor, 0.0), bottomFillColor1: 'rgba(0,0,0,0)', bottomFillColor2: 'rgba(0,0,0,0)' })
          g1.setData(T.map((t, i) => (main.values[i] == null ? { time: t } : { time: t, value: Math.max(main.values[i], up) })))
          const g2 = chart.addBaselineSeries({ ...flat, baseValue: { type: 'price', price: lo },
            topFillColor1: 'rgba(0,0,0,0)', topFillColor2: 'rgba(0,0,0,0)', bottomFillColor1: hexA(fill.downColor, 0.0), bottomFillColor2: hexA(fill.downColor, 0.55) })
          g2.setData(T.map((t, i) => (main.values[i] == null ? { time: t } : { time: t, value: Math.min(main.values[i], lo) })))
        }
      }
      // la escala siempre deja ver los niveles (como 70/30 en el RSI)
      const autoscale = bounds.length ? (orig) => {
        const r = orig()
        if (!r || !r.priceRange) return r
        return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, ...bounds), maxValue: Math.max(r.priceRange.maxValue, ...bounds) } }
      } : undefined
      it.lines.forEach((l) => {
        if (hidden(l)) return
        const base = baseKey(l.key)
        const extra = autoscale && !out.length ? { autoscaleInfoProvider: autoscale } : {}
        if (HISTOGRAM[type] === base) {
          const s = chart.addHistogramSeries({ priceScaleId, priceLineVisible: false, lastValueVisible: false, ...extra,
            priceFormat: type === 'volumen' ? { type: 'volume' } : { type: 'price', precision: 6, minMove: 0.000001 } })
          s.setData(T.map((t, i) => {
            const v = l.values[i]
            if (v == null) return { time: t }
            const up = type === 'volumen' ? data.close[i] >= data.open[i] : v >= 0
            const c = type === 'volumen' ? (up ? 'rgba(8,153,129,0.45)' : 'rgba(242,54,69,0.45)') : (up ? '#26a69a' : '#ef5350')
            return { time: t, value: v, color: c }
          }))
          out.push(s)
          return
        }
        const tf = keyTf(l.key)
        const secondary = tf && base !== it.lines[0]?.key.split('@')[0]
        const s = chart.addLineSeries({ color: l.color, lineWidth: st.width ?? (type === 'volumen' ? 1 : 2), priceScaleId, ...extra,
          lineType: tf && tf !== data.tf && st.mtfDraw === 'escalones' ? LineType.WithSteps : LineType.Simple, lineStyle: secondary ? LineStyle.Dashed : LineStyle.Solid,
          priceLineVisible: false, lastValueVisible: type !== 'volumen', crosshairMarkerVisible: false, title: tf && !it.overlay ? tf : '',
          priceFormat: type === 'volumen' ? { type: 'volume' } : (it.overlay ? priceFormat(data.symbol)
            : ['macd', 'atr'].includes(type) ? { type: 'price', precision: 6, minMove: 0.000001 } : { type: 'price', precision: 2, minMove: 0.01 }) })
        s.setData(tf && tf !== data.tf && st.mtfDraw !== 'escalones' ? diagonalData(l.values) : lineData(l.values))
        // un punto en cada cierre de la temporalidad mayor (donde empieza cada tramo)
        if (tf && tf !== data.tf && st.mtfPoints !== false) {
          const marks = []
          for (let i = 1; i < n; i++) {
            if (l.values[i] != null && l.values[i] !== l.values[i - 1]) marks.push({ time: T[i], position: 'inBar', shape: 'circle', color: l.color, size: 0.6 })
          }
          s.setMarkers(marks)
        }
        out.push(s)
      })
      if (out[0]) {
        levels.forEach((lv) => out[0].createPriceLine({ price: Number(lv.value), color: lv.color || '#787b86', lineStyle: DASH[lv.dash] ?? LineStyle.Dashed,
          lineWidth: 1, axisLabelVisible: false }))
      }
      return out
    }

    // panel principal: velas + indicadores sobre el precio
    const main = mk(mainBox.current, { timeScale: { ...THEME.timeScale, visible: panes.length === 0 && !maxPane } })
    const candles = main.addCandlestickSeries({
      upColor: '#089981', downColor: '#f23645', borderVisible: false, wickUpColor: '#089981', wickDownColor: '#f23645',
      priceFormat: priceFormat(data.symbol),
    })
    candles.setData(T.map((t, i) => ({ time: t, open: data.open[i], high: data.high[i], low: data.low[i], close: data.close[i] })))
    firstSeries.push(candles)
    firstValues.push(data.close)
    setApi({ chart: main, series: candles })
    for (const it of items) {
      if (!it.overlay || it.ind.style?.hidden) continue
      if (it.ind.type === 'volumen') {
        addLines(main, it, 'vol')
        main.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })
      } else addLines(main, it, 'right')
    }
    // divergencias: una línea entre los dos picos (en el RSI y en el precio) y una marca en cada cambio de tendencia
    const marks = []
    const segment = (chart, a, b, va, vb, color, scale) => {
      if (a < 0 || b >= n || a >= b) return
      const s = chart.addLineSeries({ color, lineWidth: 2, priceScaleId: scale, priceLineVisible: false, lastValueVisible: false,
        crosshairMarkerVisible: false, autoscaleInfoProvider: () => null })
      s.setData([{ time: T[a], value: va }, { time: T[b], value: vb }])
    }
    const divColor = (side) => (side === 'alcista' ? '#26a69a' : '#ef5350')
    for (const it of items) {
      const ev = valuesById[it.ind.id]?.events
      if (!ev || it.ind.style?.hidden) continue
      if (it.ind.style?.divPrice !== false) for (const d of ev.divergences) segment(main, d.a, d.b, d.pa, d.pb, divColor(d.side), 'right')
      if (it.ind.style?.divMarks !== false) {
        for (const d of ev.divergences) if (d.at >= 0 && d.at < n) marks.push({ time: T[d.at], position: d.side === 'alcista' ? 'belowBar' : 'aboveBar', color: divColor(d.side), shape: 'circle', size: 0.6, text: 'Div.' })
        for (const tr of ev.trends) if (tr.at >= 0 && tr.at < n) {
          if (tr.side === 'fin') marks.push({ time: T[tr.at], position: 'aboveBar', color: '#9598a1', shape: 'square', size: 1, text: 'Fin de tendencia' })
          else marks.push({ time: T[tr.at], position: tr.side === 'alcista' ? 'belowBar' : 'aboveBar', color: divColor(tr.side), shape: tr.side === 'alcista' ? 'arrowUp' : 'arrowDown', size: 2, text: tr.side === 'alcista' ? 'Tendencia alcista' : 'Tendencia bajista' })
        }
      }
    }
    if (marks.length) candles.setMarkers(marks.sort((x, y) => x.time - y.time))
    // un panel por oscilador
    panes.forEach((it, k) => {
      const el = paneBoxes.current[it.ind.id]
      if (!el) return
      const c = mk(el, { timeScale: { ...THEME.timeScale, visible: maxPane ? it.ind.id === maxPane : k === panes.length - 1 } })
      const s = it.ind.style?.hidden ? [] : addLines(c, it, 'right')
      const ev = valuesById[it.ind.id]?.events
      if (ev && !it.ind.style?.hidden) for (const d of ev.divergences) segment(c, d.a, d.b, d.ra, d.rb, divColor(d.side), 'right')
      const shown = it.ind.style?.hidden ? [] : it.lines.filter((l) => !l.hidden)
      if (!s.length) { const w = c.addLineSeries({ visible: false }); w.setData(T.map((t) => ({ time: t }))); s.push(w) }
      firstSeries.push(s[0])
      firstValues.push(shown[0]?.values ?? [])
    })

    // todos los paneles se mueven juntos y comparten la cruz
    let syncing = false
    charts.forEach((c, i) => {
      c.timeScale().subscribeVisibleLogicalRangeChange((r) => {
        if (!r || syncing) return
        syncing = true
        charts.forEach((o, j) => j !== i && o.timeScale().setVisibleLogicalRange(r))
        syncing = false
        range.current = { from: n - r.from, to: n - r.to, tf: data.tf }
        if (r.from < 30) needMore.current?.()
      })
      c.subscribeCrosshairMove((p) => {
        const idx = p?.logical == null ? null : Math.max(0, Math.min(n - 1, Math.round(p.logical)))
        setHover(idx)
        charts.forEach((o, j) => {
          if (j === i || !o.setCrosshairPosition) return
          const v = idx == null ? null : firstValues[j][idx]
          if (!o.chartElement().clientWidth) return // panel oculto (otro indicador en pantalla completa)
          if (v == null || !p.time) o.clearCrosshairPosition()
          else o.setCrosshairPosition(v, p.time, firstSeries[j])
        })
      })
    })
    const r = range.current
    const start = r && r.tf === data.tf ? { from: n - r.from, to: n - r.to } : { from: n - 200, to: n + 5 }
    charts.forEach((c) => c.timeScale().setVisibleLogicalRange(start))
    return () => { setApi(null); charts.forEach((c) => c.remove()) }
  }, [data, styleKey])

  const n = data?.time?.length ?? 0
  const hi = hover ?? n - 1
  const dec = priceDecimals(data?.symbol)
  const ohlc = n ? (
    <div className="legend-row ohlc">
      <b>{data.symbol || 'DOGEUSDT'} · {data.tf}</b>
      {['A', 'M', 'm', 'C'].map((lab, j) => <span key={lab}>{lab} <span className={data.close[hi] >= data.open[hi] ? 'ok' : 'neg'}>{[data.open, data.high, data.low, data.close][j][hi]?.toFixed(dec)}</span></span>)}
      {(() => {
        // como TradingView: cambio de la vela respecto al cierre anterior (en la primera, respecto a su apertura)
        const ref = hi > 0 ? data.close[hi - 1] : data.open[hi]
        const ch = data.close[hi] - ref
        const pct = ref ? (ch / ref) * 100 : 0
        const cls = ch >= 0 ? 'ok' : 'neg'
        const sg = ch >= 0 ? '+' : '−'
        return <span className={cls} title="Cambio respecto al cierre de la vela anterior">{sg}{Math.abs(ch).toFixed(dec)} ({sg}{Math.abs(pct).toFixed(2).replace('.', ',')} %)</span>
      })()}
      <span className="muted" title="Rango de la vela: del mínimo al máximo">rango {((data.high[hi] / data.low[hi] - 1) * 100).toFixed(2).replace('.', ',')} %</span>
    </div>
  ) : null
  const toggle = (ind) => onChange(inds.map((x) => (x.id === ind.id ? { ...x, style: { ...x.style, hidden: !x.style?.hidden } } : x)))
  const remove = (ind) => onChange(inds.filter((x) => x.id !== ind.id))
  const legendProps = { hover: hi, onToggle: toggle, onEdit, onRemove: remove, maxId: maxPane, onMax: setMaxId }

  return (
    <div className="chart-wrap">
      <div className={`pane main ${maxPane ? 'collapsed' : ''}`}>
        <div ref={mainBox} className="pane-chart" />
        {onDrawings && !maxPane && api && (
          <DrawingLayer chart={api.chart} series={api.series} data={data} drawings={layout?.drawings} onChange={onDrawings}
            tool={tool} setTool={setTool} magnet={magnet} />
        )}
        {onDrawings && !maxPane && (
          <DrawToolbar tool={tool} setTool={setTool} magnet={magnet} setMagnet={setMag} count={layout?.drawings?.length ?? 0}
            onClear={() => onDrawings([])} />
        )}
        <Legend items={items.filter((x) => x.overlay)} ohlc={ohlc} {...legendProps} />
      </div>
      {panes.map((it) => (
        <div key={it.ind.id} className={`pane sub ${it.ind.tfs?.length ? 'tall' : ''} ${maxPane ? (it.ind.id === maxPane ? 'max' : 'collapsed') : ''}`}>
          <div ref={(el) => { paneBoxes.current[it.ind.id] = el }} className="pane-chart" />
          <Legend items={[it]} {...legendProps} />
        </div>
      ))}
    </div>
  )
}

// --- ventanas para agregar y configurar indicadores ------------------------------------------------
export function IndicatorPicker({ catalog, onPick, onClose }) {
  const [q, setQ] = useState('')
  const list = Object.entries(catalog.indicators).filter(([k, v]) => `${k} ${v.label}`.toLowerCase().includes(q.toLowerCase()))
  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal">
        <div className="row space"><h3>Indicadores</h3><button className="link" onClick={onClose}>✕</button></div>
        <input type="text" autoFocus placeholder="Buscar…" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="pick-list">
          {list.map(([k, v]) => (
            <button key={k} className="pick-item" onClick={() => onPick(k)}>
              <span>{v.label}</span><small className="muted">{OVERLAY.has(k) ? 'sobre el precio' : 'panel aparte'}</small>
            </button>
          ))}
        </div>
        <p className="muted small">Fórmulas iguales a las de TradingView. Puedes agregar el mismo indicador varias veces con otros valores.</p>
      </div>
    </div>
  )
}

function LevelsEditor({ levels, onChange }) {
  const set = (k, v) => onChange(levels.map((l, j) => (j === k ? { ...l, ...v } : l)))
  return (
    <div className="levels">
      {levels.map((l, k) => (
        <div key={k} className="level-row">
          <input type="checkbox" title="Mostrar" checked={l.visible !== false} onChange={(e) => set(k, { visible: e.target.checked })} />
          <input type="number" step="any" value={l.value} onChange={(e) => set(k, { value: e.target.value === '' ? '' : Number(e.target.value) })} />
          <input type="color" value={l.color || '#787b86'} onChange={(e) => set(k, { color: e.target.value })} />
          <select value={l.dash ?? 'guiones'} onChange={(e) => set(k, { dash: e.target.value })}>
            <option value="solida">línea</option><option value="guiones">guiones</option><option value="puntos">puntos</option>
          </select>
          <button className="link" title="Quitar nivel" onClick={() => onChange(levels.filter((_, j) => j !== k))}>✕</button>
        </div>
      ))}
      <button className="btn small" onClick={() => onChange([...levels, { value: 50, color: '#787b86', visible: true, dash: 'guiones' }])}>+ Agregar nivel</button>
    </div>
  )
}

export function IndicatorSettings({ ind, catalog, timeframes = [], chartTf, onSave, onClose }) {
  const spec = catalog.indicators[ind.type]
  const overlay = OVERLAY.has(ind.type)
  const [tab, setTab] = useState('params')
  const [params, setParams] = useState(() => Object.fromEntries(spec.params.map((p) => [p.key, ind.params?.[p.key] ?? p.default])))
  const [style, setStyle] = useState(ind.style ?? {})
  const [tfs, setTfs] = useState(ind.tfs ?? [])
  const reset = () => { setParams(Object.fromEntries(spec.params.map((p) => [p.key, p.default]))); setStyle({}); setTfs([]) }
  const draft = { ...ind, params, style, tfs }
  const lines = styleLines(draft, spec)
  const firstKey = spec.lines[0][0]
  const fill = overlay ? null : fillOf(draft)
  const setFill = (v) => setStyle({ ...style, fill: { ...fill, ...v } })
  const chartIdx = timeframes.indexOf(chartTf)
  const tabs = [['params', 'Parámetros'], ['style', 'Estilo'], ...(ind.type === 'volumen' ? [] : [['tfs', 'Temporalidades']])]
  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal">
        <div className="row space"><h3>{spec.label}</h3><button className="link" onClick={onClose}>✕</button></div>
        <div className="modal-tabs">
          {tabs.map(([k, lab]) => <button key={k} className={tab === k ? 'active' : ''} onClick={() => setTab(k)}>{lab}</button>)}
        </div>
        {tab === 'params' && (
          <div className="modal-body">
            {spec.params.map((p) => (
              <label key={p.key} className={`modal-field ${skipParam(ind.type, p.key, params) && p.key !== 'ma_type' ? 'off' : ''}`}>
                <span>{p.label}</span>
                {p.kind === 'source' ? (
                  <select value={params[p.key]} onChange={(e) => setParams({ ...params, [p.key]: e.target.value })}>
                    {catalog.sources.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                ) : p.kind === 'select' ? (
                  <select value={params[p.key]} onChange={(e) => setParams({ ...params, [p.key]: e.target.value })}>
                    {p.options.map(([k, lab]) => <option key={k} value={k}>{lab}</option>)}
                  </select>
                ) : (
                  <input type="number" step={p.kind === 'int' ? 1 : 'any'} min={p.min} max={p.max} value={params[p.key]}
                    disabled={skipParam(ind.type, p.key, params)}
                    onChange={(e) => setParams({ ...params, [p.key]: e.target.value === '' ? '' : Number(e.target.value) })} />
                )}
              </label>
            ))}
          </div>
        )}
        {tab === 'style' && (
          <div className="modal-body">
            <div className="modal-sub">Líneas</div>
            {lines.map(([key, label], j) => (
              <label key={key} className="modal-field">
                <span><input type="checkbox" checked={!lineHidden(draft, key, firstKey)}
                  onChange={(e) => setStyle({ ...style, hiddenLines: { ...style.hiddenLines, [key]: !e.target.checked } })} /> {label}</span>
                {HISTOGRAM[ind.type] === baseKey(key) ? <small className="muted">barras (verde/rojo)</small> : (
                  <input type="color" value={lineColor(draft, key, j)}
                    onChange={(e) => setStyle({ ...style, colors: { ...style.colors, [key]: e.target.value } })} />
                )}
              </label>
            ))}
            <label className="modal-field">
              <span>Grosor de línea</span>
              <select value={style.width ?? 2} onChange={(e) => setStyle({ ...style, width: Number(e.target.value) })}>
                {[1, 2, 3, 4].map((w) => <option key={w} value={w}>{w}</option>)}
              </select>
            </label>
            {ind.type === 'divergencia' && (
              <>
                <div className="modal-sub">Divergencias</div>
                <label className="modal-field">
                  <span><input type="checkbox" checked={style.divPrice !== false} onChange={(e) => setStyle({ ...style, divPrice: e.target.checked })} /> Dibujar cada divergencia también sobre el precio</span>
                </label>
                <label className="modal-field">
                  <span><input type="checkbox" checked={style.divMarks !== false} onChange={(e) => setStyle({ ...style, divMarks: e.target.checked })} /> Marcar las divergencias («Div.») y los cambios de tendencia (flechas)</span>
                </label>
                <p className="muted small">Verde: alcista (el precio hace un mínimo más bajo y el RSI uno más alto). Rojo: bajista. La flecha de tendencia aparece cuando, después de la divergencia, el RSI cruza su EMA en la misma dirección.</p>
              </>
            )}
            {!overlay && (
              <>
                <div className="modal-sub">Niveles (bandas horizontales)</div>
                <LevelsEditor levels={levelsOf(draft)} onChange={(levels) => setStyle({ ...style, levels })} />
              </>
            )}
            {fill && (
              <>
                <div className="modal-sub">Rellenos</div>
                <label className="modal-field">
                  <span><input type="checkbox" checked={fill.bg} onChange={(e) => setFill({ bg: e.target.checked })} /> Fondo entre las bandas</span>
                  <input type="color" value={fill.bgColor} onChange={(e) => setFill({ bgColor: e.target.value })} />
                </label>
                <label className="modal-field">
                  <span>Banda superior / inferior del relleno</span>
                  <span className="row gap">
                    <input type="number" step="any" className="num-sm" value={fill.upper} onChange={(e) => setFill({ upper: e.target.value === '' ? '' : Number(e.target.value) })} />
                    <input type="number" step="any" className="num-sm" value={fill.lower} onChange={(e) => setFill({ lower: e.target.value === '' ? '' : Number(e.target.value) })} />
                  </span>
                </label>
                <label className="modal-field">
                  <span><input type="checkbox" checked={fill.grad} onChange={(e) => setFill({ grad: e.target.checked })} /> Relleno de sobrecompra / sobreventa (degradado)</span>
                  <span className="row gap">
                    <input type="color" title="Sobrecompra" value={fill.upColor} onChange={(e) => setFill({ upColor: e.target.value })} />
                    <input type="color" title="Sobreventa" value={fill.downColor} onChange={(e) => setFill({ downColor: e.target.value })} />
                  </span>
                </label>
                {tfs.length > 0 && <p className="muted small">Con varias temporalidades se dibuja el fondo, pero no el degradado.</p>}
              </>
            )}
          </div>
        )}
        {tab === 'tfs' && (
          <div className="modal-body">
            <p className="muted small">
              Marca las temporalidades en las que quieres ver este indicador al mismo tiempo, cada una con su color.
              Sin ninguna marcada se usa la del gráfico. Una temporalidad mayor solo cambia cuando cierra su vela
              (el de 1 h se mueve una vez por hora), igual que en TradingView. Las menores que la del gráfico no se pueden dibujar.
            </p>
            <div className="tf-checks">
              {timeframes.map((tf, k) => (
                <label key={tf} className={k < chartIdx ? 'off' : ''} title={k < chartIdx ? 'Menor que la temporalidad del gráfico' : ''}>
                  <input type="checkbox" checked={tfs.includes(tf)}
                    onChange={(e) => setTfs(timeframes.filter((x) => (x === tf ? e.target.checked : tfs.includes(x))))} />
                  <span className="tf-dot" style={{ background: style.colors?.[`${firstKey}@${tf}`] ?? TF_COLORS[tf] }} /> {tf}
                </label>
              ))}
            </div>
            <label className="modal-field">
              <span>Dibujo de las temporalidades mayores</span>
              <select value={style.mtfDraw ?? 'diagonal'} onChange={(e) => setStyle({ ...style, mtfDraw: e.target.value })}>
                <option value="diagonal">Diagonal (une los cierres)</option>
                <option value="escalones">Escalones</option>
              </select>
            </label>
            <label className="modal-field">
              <span><input type="checkbox" checked={style.mtfPoints !== false} onChange={(e) => setStyle({ ...style, mtfPoints: e.target.checked })} /> Marcar con un punto cada cierre de las temporalidades mayores</span>
            </label>
            <p className="muted small">Diagonal: une con una línea inclinada el valor de cada cierre (por ejemplo de 18:00 a 19:00 en 1 h) y las temporalidades menores se mueven dentro. Escalones: el valor se queda fijo hasta que cierra la siguiente vela.</p>
            {tfs.length > 0 && <button className="btn small" onClick={() => setTfs([])}>Quitar todas (usar la del gráfico)</button>}
          </div>
        )}
        <div className="row space">
          <button className="btn small" onClick={reset}>Restablecer</button>
          <div className="row gap">
            <button className="btn small" onClick={onClose}>Cancelar</button>
            <button className="btn primary small" onClick={() => onSave({ ...ind, params, style, tfs })}>Aceptar</button>
          </div>
        </div>
      </div>
    </div>
  )
}
