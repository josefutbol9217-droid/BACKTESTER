import { useEffect, useMemo, useState } from 'react'
import Chart from './Chart.jsx'
import { getJSON, startHeartbeat } from './api.js'

const TIMEFRAMES = ['1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '1D']

function emaOf(values, n) {
  const a = 2 / (n + 1)
  const out = new Array(values.length)
  out[0] = values[0]
  for (let i = 1; i < values.length; i++) out[i] = a * values[i] + (1 - a) * out[i - 1]
  return out
}

function chromeVersion() {
  const m = navigator.userAgent.match(/Chrom(?:e|ium)\/([\d.]+)/)
  return m ? m[1] : 'desconocido'
}

function Diagnostics({ diag, error }) {
  if (error) return <div className="diag error">Error al conectar con el programa: {error}</div>
  if (!diag) return <div className="diag">Comprobando el sistema…</div>
  const nb = diag.numba
  const rows = [
    ['Modo', diag.mode === 'ventana' ? 'Ventana propia ✔' : `${diag.mode}${diag.mode_reason ? ' — ' + diag.mode_reason : ''}`],
    ['Sistema', diag.os],
    ['Python', `${diag.python} (${diag.python_bits} bits)`],
    ['NumPy', diag.numpy],
    ['Numba', nb.ok ? `${nb.version} ✔ — compilación ${nb.compile_s} s, EMA de 1 000 000 filas en ${nb.ema_1m_rows_ms} ms` : `ERROR: ${nb.error}`],
    ['Motor web', `Chromium ${chromeVersion()}`],
    ['WebView2 instalado', diag.webview2 || 'no detectado'],
    ['Carpeta de datos', diag.data_dir],
    ['Velas de 1 s', diag.second_source === 'futures_aggtrades' ? 'Futuros (desde aggTrades, exactas)' : 'Spot'],
  ]
  return (
    <div className="diag">
      <h3>Comprobación del sistema</h3>
      <table><tbody>
        {rows.map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}
      </tbody></table>
      <p className="hint">Las velas son de prueba (generadas al azar). Los datos reales llegan en la Fase 1.</p>
    </div>
  )
}

export default function App() {
  const [tf, setTf] = useState('5m')
  const [data, setData] = useState(null)
  const [diag, setDiag] = useState(null)
  const [error, setError] = useState(null)
  const [showDiag, setShowDiag] = useState(true)

  useEffect(() => {
    const hb = startHeartbeat()
    getJSON('/api/demo/candles?n=3000').then(setData).catch((e) => setError(e.message))
    getJSON('/api/diagnostics').then(setDiag).catch((e) => setError(e.message))
    return () => clearInterval(hb)
  }, [])

  const ema = useMemo(() => (data ? emaOf(data.close, 50) : null), [data])

  return (
    <div className="app">
      <header className="topbar">
        <span className="symbol">DOGEUSDT <small>Futuros perp.</small></span>
        <div className="tfs">
          {TIMEFRAMES.map((t) => (
            <button key={t} className={t === tf ? 'active' : ''} onClick={() => setTf(t)}
              title="Las temporalidades funcionarán con datos reales en la Fase 2">{t}</button>
          ))}
        </div>
        <span className="legend"><i style={{ background: '#2962ff' }} /> EMA 50</span>
        <div className="spacer" />
        <button onClick={() => setShowDiag((s) => !s)}>{showDiag ? 'Ocultar' : 'Ver'} comprobación</button>
        <span className="ver">v{diag?.app_version ?? ''}</span>
      </header>
      <main className="main">
        <Chart data={data} ema={ema} />
        {showDiag && <Diagnostics diag={diag} error={error} />}
      </main>
    </div>
  )
}
