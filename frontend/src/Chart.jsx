import { useEffect, useRef } from 'react'
import { createChart, CrosshairMode } from 'lightweight-charts'

const THEME = {
  layout: { background: { color: '#131722' }, textColor: '#d1d4dc', fontSize: 12 },
  grid: { vertLines: { color: '#1e222d' }, horzLines: { color: '#1e222d' } },
  crosshair: { mode: CrosshairMode.Normal },
  rightPriceScale: { borderColor: '#2a2e39' },
  timeScale: { borderColor: '#2a2e39', timeVisible: true, secondsVisible: false },
  localization: { locale: 'es-ES' },
}

export default function Chart({ data, ema }) {
  const box = useRef(null)

  useEffect(() => {
    if (!data) return
    const chart = createChart(box.current, { ...THEME, autoSize: true })
    const candles = chart.addCandlestickSeries({
      upColor: '#089981', downColor: '#f23645', borderVisible: false,
      wickUpColor: '#089981', wickDownColor: '#f23645',
      priceFormat: { type: 'price', precision: 5, minMove: 0.00001 },
    })
    candles.setData(data.time.map((t, i) => ({
      time: t, open: data.open[i], high: data.high[i], low: data.low[i], close: data.close[i],
    })))
    const vol = chart.addHistogramSeries({ priceFormat: { type: 'volume' }, priceScaleId: 'vol' })
    chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })
    vol.setData(data.time.map((t, i) => ({
      time: t, value: data.volume[i],
      color: data.close[i] >= data.open[i] ? 'rgba(8,153,129,0.45)' : 'rgba(242,54,69,0.45)',
    })))
    if (ema) {
      const line = chart.addLineSeries({ color: '#2962ff', lineWidth: 2, priceLineVisible: false })
      line.setData(data.time.map((t, i) => ({ time: t, value: ema[i] })))
    }
    chart.timeScale().setVisibleLogicalRange({ from: data.time.length - 200, to: data.time.length + 5 })
    return () => chart.remove()
  }, [data, ema])

  return <div ref={box} className="chart" />
}
