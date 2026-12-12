import { useEffect, useMemo, useRef, useState } from 'react'
import { createChart, CrosshairMode, LineStyle } from 'lightweight-charts'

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
  bb: { media: '#ff6d00', superior: '#2962ff', inferior: '#2962ff' },
  macd: { macd: '#2962ff', senal: '#ff6d00', histograma: '#26a69a' },
  stoch: { k: '#2962ff', d: '#ff6d00' },
  adx: { adx: '#ff5252', di_mas: '#2962ff', di_menos: '#ff9800' },
  volumen: { valor: '#26a69a', media: '#2962ff' },
}
const BANDS = { rsi: [70, 30], stoch: [80, 20], adx: [25] }
const HISTOGRAM = { macd: 'histograma', volumen: 'valor' }

export function lineColor(ind, key, index) {
  return ind.style?.colors?.[key] ?? LINE_DEFAULTS[ind.type]?.[key] ?? PALETTE[index % PALETTE.length]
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
  const short = { ema: 'EMA', sma: 'SMA', rsi: 'RSI', bb: 'BB', macd: 'MACD', stoch: 'Estocástico', atr: 'ATR', vwap: 'VWAP', adx: 'ADX', volumen: 'Volumen' }[ind.type] ?? spec?.label
  const vals = spec ? spec.params.map((p) => ind.params?.[p.key] ?? p.default) : []
  return `${short} ${vals.join(' ')}`.trim()
}

const fmt = (v) => (v == null ? '—' : Math.abs(v) >= 1000 ? v.toLocaleString('es-ES', { maximumFractionDigits: 0 }) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toPrecision(4))

function Legend({ items, hover, onToggle, onEdit, onRemove, ohlc }) {
  return (
    <div className="legend">
      {ohlc}
      {items.map(({ ind, title, lines, color }) => (
        <div key={ind.id} className={`legend-row ${ind.style?.hidden ? 'hidden' : ''}`}>
          <span className="legend-title" style={{ color }} onDoubleClick={() => onEdit(ind)}>{title}</span>
          {!ind.style?.hidden && lines.map((l) => <span key={l.key} style={{ color: l.color }}>{fmt(l.values[hover] ?? null)}</span>)}
          <span className="legend-btns">
            <button title={ind.style?.hidden ? 'Mostrar' : 'Ocultar'} onClick={() => onToggle(ind)}>{ind.style?.hidden ? '◌' : '◉'}</button>
            <button title="Configuración" onClick={() => onEdit(ind)}>⚙</button>
            <button title="Quitar" onClick={() => onRemove(ind)}>✕</button>
          </span>
        </div>
      ))}
    </div>
  )
}

export default function Chart({ data, layout, catalog, onChange, onEdit, onNeedMore }) {
  const needMore = useRef(onNeedMore)
  needMore.current = onNeedMore
  const mainBox = useRef(null)
  const paneBoxes = useRef({})
  const range = useRef(null) // posición visible, contada desde la última vela
  const [hover, setHover] = useState(null)

  const inds = layout?.indicators ?? []
  // valores por indicador (vienen del servidor alineados con las velas)
  const valuesById = useMemo(() => {
    const m = {}
    for (const x of data?.indicators ?? []) m[x.id] = x
    return m
  }, [data])
  const items = inds.map((ind) => {
    const got = valuesById[ind.id]
    const lines = (got?.lines ?? []).map((l, j) => ({ ...l, color: lineColor(ind, l.key, j) }))
    return { ind, title: indTitle(ind, catalog), lines, color: lines[0]?.color ?? '#d1d4dc', overlay: OVERLAY.has(ind.type) }
  })
  const panes = items.filter((x) => !x.overlay)
  const styleKey = JSON.stringify(inds.map((x) => [x.id, x.style])) + panes.map((p) => p.ind.id).join()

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
    const addLines = (chart, it, priceScaleId) => {
      const st = it.ind.style ?? {}
      const out = []
      it.lines.forEach((l) => {
        if (st.hiddenLines?.[l.key]) return
        if (HISTOGRAM[it.ind.type] === l.key) {
          const s = chart.addHistogramSeries({ priceScaleId, priceLineVisible: false, lastValueVisible: false,
            priceFormat: it.ind.type === 'volumen' ? { type: 'volume' } : { type: 'price', precision: 6, minMove: 0.000001 } })
          s.setData(T.map((t, i) => {
            const v = l.values[i]
            if (v == null) return { time: t }
            const up = it.ind.type === 'volumen' ? data.close[i] >= data.open[i] : v >= 0
            const c = it.ind.type === 'volumen' ? (up ? 'rgba(8,153,129,0.45)' : 'rgba(242,54,69,0.45)') : (up ? '#26a69a' : '#ef5350')
            return { time: t, value: v, color: c }
          }))
          out.push(s)
          return
        }
        const s = chart.addLineSeries({ color: l.color, lineWidth: st.width ?? (it.ind.type === 'volumen' ? 1 : 2), priceScaleId,
          priceLineVisible: false, lastValueVisible: it.ind.type !== 'volumen', crosshairMarkerVisible: false,
          priceFormat: it.ind.type === 'volumen' ? { type: 'volume' } : (it.overlay ? { type: 'price', precision: 5, minMove: 0.00001 }
            : ['macd', 'atr'].includes(it.ind.type) ? { type: 'price', precision: 6, minMove: 0.000001 } : { type: 'price', precision: 2, minMove: 0.01 }) })
        s.setData(lineData(l.values))
        out.push(s)
      })
      if (BANDS[it.ind.type] && out[0]) {
        BANDS[it.ind.type].forEach((b) => out[0].createPriceLine({ price: b, color: '#787b86', lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false }))
      }
      return out
    }

    // panel principal: velas + indicadores sobre el precio
    const main = mk(mainBox.current, { timeScale: { ...THEME.timeScale, visible: panes.length === 0 } })
    const candles = main.addCandlestickSeries({
      upColor: '#089981', downColor: '#f23645', borderVisible: false, wickUpColor: '#089981', wickDownColor: '#f23645',
      priceFormat: { type: 'price', precision: 5, minMove: 0.00001 },
    })
    candles.setData(T.map((t, i) => ({ time: t, open: data.open[i], high: data.high[i], low: data.low[i], close: data.close[i] })))
    firstSeries.push(candles)
    firstValues.push(data.close)
    for (const it of items) {
      if (!it.overlay || it.ind.style?.hidden) continue
      if (it.ind.type === 'volumen') {
        addLines(main, it, 'vol')
        main.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })
      } else addLines(main, it, 'right')
    }
    // un panel por oscilador
    panes.forEach((it, k) => {
      const el = paneBoxes.current[it.ind.id]
      if (!el) return
      const c = mk(el, { timeScale: { ...THEME.timeScale, visible: k === panes.length - 1 } })
      const s = it.ind.style?.hidden ? [] : addLines(c, it, 'right')
      const shown = it.ind.style?.hidden ? [] : it.lines.filter((l) => !it.ind.style?.hiddenLines?.[l.key])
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
          if (v == null || !p.time) o.clearCrosshairPosition()
          else o.setCrosshairPosition(v, p.time, firstSeries[j])
        })
      })
    })
    const r = range.current
    if (r && r.tf === data.tf) main.timeScale().setVisibleLogicalRange({ from: n - r.from, to: n - r.to })
    else main.timeScale().setVisibleLogicalRange({ from: n - 200, to: n + 5 })
    return () => charts.forEach((c) => c.remove())
  }, [data, styleKey])

  const n = data?.time?.length ?? 0
  const hi = hover ?? n - 1
  const ohlc = n ? (
    <div className="legend-row ohlc">
      <b>DOGEUSDT · {data.tf}</b>
      {['A', 'M', 'm', 'C'].map((lab, j) => <span key={lab}>{lab} <span className={data.close[hi] >= data.open[hi] ? 'ok' : 'neg'}>{[data.open, data.high, data.low, data.close][j][hi]?.toFixed(5)}</span></span>)}
    </div>
  ) : null
  const toggle = (ind) => onChange(inds.map((x) => (x.id === ind.id ? { ...x, style: { ...x.style, hidden: !x.style?.hidden } } : x)))
  const remove = (ind) => onChange(inds.filter((x) => x.id !== ind.id))
  const legendProps = { hover: hi, onToggle: toggle, onEdit, onRemove: remove }

  return (
    <div className="chart-wrap">
      <div className="pane main">
        <div ref={mainBox} className="pane-chart" />
        <Legend items={items.filter((x) => x.overlay)} ohlc={ohlc} {...legendProps} />
      </div>
      {panes.map((it) => (
        <div key={it.ind.id} className="pane sub">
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

export function IndicatorSettings({ ind, catalog, onSave, onClose }) {
  const spec = catalog.indicators[ind.type]
  const [tab, setTab] = useState('params')
  const [params, setParams] = useState(() => Object.fromEntries(spec.params.map((p) => [p.key, ind.params?.[p.key] ?? p.default])))
  const [style, setStyle] = useState(ind.style ?? {})
  const reset = () => { setParams(Object.fromEntries(spec.params.map((p) => [p.key, p.default]))); setStyle({}) }
  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal">
        <div className="row space"><h3>{spec.label}</h3><button className="link" onClick={onClose}>✕</button></div>
        <div className="modal-tabs">
          <button className={tab === 'params' ? 'active' : ''} onClick={() => setTab('params')}>Parámetros</button>
          <button className={tab === 'style' ? 'active' : ''} onClick={() => setTab('style')}>Estilo</button>
        </div>
        {tab === 'params' ? (
          <div className="modal-body">
            {spec.params.map((p) => (
              <label key={p.key} className="modal-field">
                <span>{p.label}</span>
                {p.kind === 'source' ? (
                  <select value={params[p.key]} onChange={(e) => setParams({ ...params, [p.key]: e.target.value })}>
                    {catalog.sources.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                ) : (
                  <input type="number" step={p.kind === 'int' ? 1 : 'any'} min={p.min} max={p.max} value={params[p.key]}
                    onChange={(e) => setParams({ ...params, [p.key]: e.target.value === '' ? '' : Number(e.target.value) })} />
                )}
              </label>
            ))}
          </div>
        ) : (
          <div className="modal-body">
            {spec.lines.map(([key, label], j) => (
              <label key={key} className="modal-field">
                <span><input type="checkbox" checked={!style.hiddenLines?.[key]}
                  onChange={(e) => setStyle({ ...style, hiddenLines: { ...style.hiddenLines, [key]: !e.target.checked } })} /> {label}</span>
                {HISTOGRAM[ind.type] === key ? <small className="muted">barras (verde/rojo)</small> : (
                  <input type="color" value={lineColor({ ...ind, style }, key, j)}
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
          </div>
        )}
        <div className="row space">
          <button className="btn small" onClick={reset}>Restablecer</button>
          <div className="row gap">
            <button className="btn small" onClick={onClose}>Cancelar</button>
            <button className="btn primary small" onClick={() => onSave({ ...ind, params, style })}>Aceptar</button>
          </div>
        </div>
      </div>
    </div>
  )
}
