import { useEffect, useRef, useState } from 'react'
import { createChart, CrosshairMode, LineStyle } from 'lightweight-charts'
import { getJSON } from './api.js'
import { assetOf, priceFormat } from './symbols.jsx'

export const THEME = {
  layout: { background: { color: '#131722' }, textColor: '#d1d4dc', fontSize: 12 },
  grid: { vertLines: { color: '#1e222d' }, horzLines: { color: '#1e222d' } },
  crosshair: { mode: CrosshairMode.Normal },
  rightPriceScale: { borderColor: '#2a2e39' },
  timeScale: { borderColor: '#2a2e39', timeVisible: true, secondsVisible: false },
  localization: { locale: 'es-ES' },
}

const TFS = [['1m', 60], ['5m', 300], ['15m', 900], ['1h', 3600], ['4h', 14400], ['1D', 86400]]

function pickTf(seconds) {
  for (const [tf, s] of TFS) if (seconds / s <= 4000) return [tf, s]
  return TFS[TFS.length - 1]
}

// Precio del periodo probado con las líneas del grid, los topes y el precio de activación.
export function PriceWithGrid({ result }) {
  const box = useRef(null)
  const [candles, setCandles] = useState(null)
  const [tf, setTf] = useState(null)
  const s = result.summary
  const cfg = result.config

  useEffect(() => {
    const [t, sec] = pickTf(s.end_time - s.start_time)
    setTf(t)
    const limit = Math.min(20000, Math.ceil((s.end_time - s.start_time) / sec) + 3)
    getJSON(`/api/candles?tf=${t}&symbol=${cfg.symbol || 'DOGEUSDT'}&end=${s.end_time + sec}&limit=${limit}`).then(setCandles).catch(() => setCandles(null))
  }, [result])

  useEffect(() => {
    if (!candles?.available) return
    const chart = createChart(box.current, { ...THEME, autoSize: true })
    const series = chart.addCandlestickSeries({
      upColor: '#089981', downColor: '#f23645', borderVisible: false, wickUpColor: '#089981', wickDownColor: '#f23645',
      priceFormat: priceFormat(cfg.symbol),
    })
    series.setData(candles.time.map((t, i) => ({ time: t, open: candles.open[i], high: candles.high[i], low: candles.low[i], close: candles.close[i] })))
    const levels = result.levels
    const showAll = levels.length <= 101
    levels.forEach((p, i) => {
      const edge = i === 0 || i === levels.length - 1
      if (!showAll && !edge) return
      series.createPriceLine({ price: p, color: edge ? '#2962ff' : 'rgba(41,98,255,0.35)', lineWidth: 1,
        lineStyle: edge ? LineStyle.Solid : LineStyle.Dotted, axisLabelVisible: edge, title: edge ? (i === 0 ? 'inferior' : 'superior') : '' })
    })
    if (cfg.stop_low) series.createPriceLine({ price: cfg.stop_low, color: '#f23645', lineWidth: 1, title: 'tope inf.' })
    if (cfg.stop_high) series.createPriceLine({ price: cfg.stop_high, color: '#f23645', lineWidth: 1, title: 'tope sup.' })
    if (cfg.trigger_price) series.createPriceLine({ price: cfg.trigger_price, color: '#f0b90b', lineWidth: 1, title: 'activación' })
    if (s.liquidation_price) series.createPriceLine({ price: s.liquidation_price, color: '#f23645', lineWidth: 2, title: 'liquidación' })
    const marks = [{ time: s.start_time, position: 'belowBar', color: '#f0b90b', shape: 'arrowUp', text: 'inicio' }]
    if (s.stop_reason) marks.push({ time: s.end_time, position: 'aboveBar', color: '#f23645', shape: 'arrowDown', text: s.liquidated ? 'liquidado' : 'detenido' })
    const t0 = candles.time[0]
    series.setMarkers(marks.filter((m) => m.time >= t0).map((m) => {
      // el marcador va en la vela que contiene ese momento
      let j = candles.time.findIndex((t) => t > m.time)
      j = j === -1 ? candles.time.length - 1 : Math.max(0, j - 1)
      return { ...m, time: candles.time[j] }
    }))
    chart.timeScale().fitContent()
    return () => chart.remove()
  }, [candles])

  if (candles && !candles.available) return <p className="muted small">No hay velas para dibujar este periodo.</p>
  return (
    <div>
      <p className="muted small">Precio de {assetOf(result.config?.symbol)} en el periodo (velas de {tf}) con los niveles del grid{result.levels.length > 101 ? ' (solo los extremos: hay demasiados niveles para dibujarlos todos)' : ''}.</p>
      <div ref={box} className="chart-box" />
    </div>
  )
}

// Curva de capital y drawdown.
export function EquityCharts({ result }) {
  const box = useRef(null)
  const box2 = useRef(null)
  useEffect(() => {
    const e = result.equity
    if (!e.time.length) return
    const c1 = createChart(box.current, { ...THEME, autoSize: true })
    const eq = c1.addAreaSeries({ lineColor: '#2962ff', topColor: 'rgba(41,98,255,0.35)', bottomColor: 'rgba(41,98,255,0.02)', lineWidth: 2,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 } })
    eq.setData(e.time.map((t, i) => ({ time: t, value: e.equity[i] })))
    eq.createPriceLine({ price: result.summary.initial, color: '#787b86', lineStyle: LineStyle.Dashed, lineWidth: 1, title: 'inversión' })
    if (e.buy_hold) {
      const bh = c1.addLineSeries({ color: '#f0b90b', lineWidth: 1, lineStyle: LineStyle.Dotted, priceLineVisible: false,
        lastValueVisible: false, priceFormat: { type: 'price', precision: 2, minMove: 0.01 } })
      bh.setData(e.time.map((t, i) => ({ time: t, value: e.buy_hold[i] })))
    }
    c1.timeScale().fitContent()
    const c2 = createChart(box2.current, { ...THEME, autoSize: true })
    const dd = c2.addAreaSeries({ lineColor: '#f23645', topColor: 'rgba(242,54,69,0.02)', bottomColor: 'rgba(242,54,69,0.35)', lineWidth: 1,
      priceFormat: { type: 'percent', precision: 1, minMove: 0.1 } })
    dd.setData(e.time.map((t, i) => ({ time: t, value: e.drawdown_pct[i] })))
    c2.timeScale().fitContent()
    // los dos gráficos se mueven juntos
    const sync = (from, to) => (r) => r && to.timeScale().setVisibleLogicalRange(r)
    c1.timeScale().subscribeVisibleLogicalRangeChange(sync(c1, c2))
    c2.timeScale().subscribeVisibleLogicalRangeChange(sync(c2, c1))
    return () => { c1.remove(); c2.remove() }
  }, [result])
  return (
    <div>
      <p className="muted small">Capital (USDT): incluye la ganancia o pérdida de la posición abierta.{result.equity.buy_hold ? ` La línea amarilla punteada es «comprar y mantener» ${assetOf(result.config?.symbol)} sin apalancamiento.` : ''}</p>
      <div ref={box} className="chart-box" />
      <p className="muted small">Drawdown (% de caída desde el máximo anterior)</p>
      <div ref={box2} className="chart-box short" />
    </div>
  )
}

// Vista previa del grid mientras se arma el bot: el «box» (rango de precios × fechas) con sus niveles,
// los topes, el precio de activación y la liquidación estimada sobre las velas del periodo.
const dayStart = (iso) => Math.floor(Date.parse(`${iso}T00:00:00Z`) / 1000)
const MAX_LINES = 80

export function GridBoxChart({ cfg, levels, liq, startPrice }) {
  const box = useRef(null)
  const [candles, setCandles] = useState(null)
  const [tf, setTf] = useState(null)
  const s0 = dayStart(cfg.start)
  const s1 = dayStart(cfg.end) + 86400
  const span = Math.max(s1 - s0, 3600)
  const now = Math.floor(Date.now() / 1000)

  useEffect(() => {
    if (!isFinite(s0) || !isFinite(s1)) return
    const from = s0 - Math.round(span * 0.25)
    const to = Math.min(s1 + Math.round(span * 0.05), now)
    const [t, sec] = pickTf(Math.max(to - from, 3600))
    setTf(t)
    const limit = Math.min(20000, Math.ceil((to - from) / sec) + 3)
    const timer = setTimeout(() => {
      getJSON(`/api/candles?tf=${t}&symbol=${cfg.symbol || 'DOGEUSDT'}&end=${to}&limit=${limit}`).then(setCandles).catch(() => setCandles({ available: false }))
    }, 250)
    return () => clearTimeout(timer)
  }, [cfg.start, cfg.end, cfg.symbol])

  const key = JSON.stringify([levels?.length, levels?.[0], levels?.[levels.length - 1], cfg.stop_low, cfg.stop_high, cfg.trigger_price,
    liq?.down?.price, liq?.up?.price, startPrice])
  useEffect(() => {
    if (!candles?.available || !levels?.length) return
    const chart = createChart(box.current, { ...THEME, autoSize: true, timeScale: { ...THEME.timeScale, rightOffset: 12 } })
    const fmt = priceFormat(cfg.symbol)
    const series = chart.addCandlestickSeries({
      upColor: '#089981', downColor: '#f23645', borderVisible: false, wickUpColor: '#089981', wickDownColor: '#f23645', priceFormat: fmt,
    })
    const T = candles.time
    series.setData(T.map((t, i) => ({ time: t, open: candles.open[i], high: candles.high[i], low: candles.low[i], close: candles.close[i] })))
    const lo = levels[0]
    const hi = levels[levels.length - 1]
    // velas que caen dentro del periodo del bot
    const inside = T.filter((t) => t >= s0 && t < s1)
    const tA = inside[0]
    const tB = inside[inside.length - 1]
    const plain = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, priceFormat: fmt }
    if (inside.length >= 2) {
      // relleno del box: una serie base entre el nivel inferior y el superior, solo dentro de las fechas
      const fill = chart.addBaselineSeries({ ...plain, baseValue: { type: 'price', price: lo }, lineWidth: 1,
        topLineColor: '#2962ff', topFillColor1: 'rgba(41,98,255,0.10)', topFillColor2: 'rgba(41,98,255,0.10)',
        bottomLineColor: 'rgba(0,0,0,0)', bottomFillColor1: 'rgba(0,0,0,0)', bottomFillColor2: 'rgba(0,0,0,0)' })
      fill.setData(inside.map((t) => ({ time: t, value: hi })))
      const every = Math.max(1, Math.ceil(levels.length / MAX_LINES))
      levels.forEach((p, i) => {
        const edge = i === 0 || i === levels.length - 1
        if (!edge && i % every) return
        const ln = chart.addLineSeries({ ...plain, color: edge ? '#2962ff' : 'rgba(41,98,255,0.45)', lineWidth: edge ? 2 : 1,
          lineStyle: edge ? LineStyle.Solid : LineStyle.Dotted })
        ln.setData([{ time: tA, value: p }, { time: tB, value: p }])
      })
      // bordes verticales del box
      series.setMarkers([
        { time: tA, position: 'belowBar', color: '#f0b90b', shape: 'arrowUp', text: `inicio ${cfg.start}` },
        ...(s1 <= now ? [{ time: tB, position: 'aboveBar', color: '#f0b90b', shape: 'arrowDown', text: `fin ${cfg.end}` }] : []),
      ])
    } else {
      levels.forEach((p, i) => {
        const edge = i === 0 || i === levels.length - 1
        const every = Math.max(1, Math.ceil(levels.length / MAX_LINES))
        if (!edge && i % every) return
        series.createPriceLine({ price: p, color: edge ? '#2962ff' : 'rgba(41,98,255,0.35)', lineWidth: 1,
          lineStyle: edge ? LineStyle.Solid : LineStyle.Dotted, axisLabelVisible: edge, title: '' })
      })
    }
    series.createPriceLine({ price: lo, color: '#2962ff', lineWidth: 1, lineStyle: LineStyle.Dashed, title: 'inferior' })
    series.createPriceLine({ price: hi, color: '#2962ff', lineWidth: 1, lineStyle: LineStyle.Dashed, title: 'superior' })
    if (cfg.stop_low) series.createPriceLine({ price: cfg.stop_low, color: '#f23645', lineWidth: 1, title: 'tope inf.' })
    if (cfg.stop_high) series.createPriceLine({ price: cfg.stop_high, color: '#f23645', lineWidth: 1, title: 'tope sup.' })
    if (cfg.trigger_price) series.createPriceLine({ price: cfg.trigger_price, color: '#f0b90b', lineWidth: 1, title: 'activación' })
    else if (startPrice) series.createPriceLine({ price: startPrice, color: '#f0b90b', lineWidth: 1, lineStyle: LineStyle.Dotted, title: 'precio al inicio' })
    if (liq?.down?.price) series.createPriceLine({ price: liq.down.price, color: '#f23645', lineWidth: 2, lineStyle: LineStyle.Dashed, title: 'liquidación (peor caso)' })
    if (liq?.up?.price) series.createPriceLine({ price: liq.up.price, color: '#f23645', lineWidth: 2, lineStyle: LineStyle.Dashed, title: 'liquidación (peor caso)' })
    chart.timeScale().fitContent()
    return () => chart.remove()
  }, [candles, key])

  if (!levels?.length) return null
  const drawn = Math.min(levels.length, MAX_LINES)
  return (
    <div>
      <p className="muted small">
        Así queda el grid sobre el precio (velas de {tf ?? '…'}): el recuadro azul es el rango del bot entre sus fechas,
        con {levels.length - 1} grids{levels.length > MAX_LINES ? ` (se dibujan ${drawn} niveles de ${levels.length} para no saturar)` : ''}.
        {s1 > now && ' El bot termina en el futuro: el recuadro llega hasta hoy.'}
      </p>
      {candles && !candles.available
        ? <p className="warn small">No hay velas descargadas para esas fechas: descárgalas en «Datos» para ver el grid sobre el precio.</p>
        : <div ref={box} className="chart-box" />}
    </div>
  )
}
