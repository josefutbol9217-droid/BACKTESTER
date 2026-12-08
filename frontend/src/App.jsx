import { useCallback, useEffect, useState } from 'react'
import Chart from './Chart.jsx'
import BotsView from './BotsView.jsx'
import StrategiesView from './StrategiesView.jsx'
import DataView from './DataView.jsx'
import SettingsView from './SettingsView.jsx'
import { getJSON, startHeartbeat } from './api.js'

const TIMEFRAMES = ['1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '1D']
const TABS = [['chart', 'Gráfico'], ['bots', 'Bots de grid'], ['strategies', 'Estrategias'], ['data', 'Datos'], ['settings', 'Configuración']]

function chromeVersion() {
  const m = navigator.userAgent.match(/Chrom(?:e|ium)\/([\d.]+)/)
  return m ? m[1] : 'desconocido'
}

function Diagnostics({ diag, onClose }) {
  if (!diag) return null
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
  ]
  return (
    <div className="diag">
      <div className="row space"><h3>Comprobación del sistema</h3><button className="link" onClick={onClose}>cerrar</button></div>
      <table><tbody>{rows.map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
    </div>
  )
}

function ChartView({ tf, version, goData }) {
  const [res, setRes] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    let cancel = false
    setError(null)
    getJSON(`/api/candles?tf=${tf}&limit=5000`)
      .then(async (r) => {
        if (r.available && r.time.length) return r
        const demo = await getJSON('/api/demo/candles?n=3000')
        return { ...demo, demo: true }
      })
      .then((r) => { if (!cancel) setRes(r) })
      .catch((e) => !cancel && setError(e.message))
    return () => { cancel = true }
  }, [tf, version])
  return (
    <>
      <Chart data={res} />
      {res?.demo && (
        <div className="banner">
          Todavía no tienes datos descargados: estas velas son <b>de prueba</b>.
          <button className="btn primary small" onClick={goData}>Ir a «Datos» para descargarlos</button>
        </div>
      )}
      {error && <div className="banner warn">Error: {error}</div>}
    </>
  )
}

export default function App() {
  const [tab, setTab] = useState('chart')
  const [tf, setTf] = useState('5m')
  const [diag, setDiag] = useState(null)
  const [showDiag, setShowDiag] = useState(false)
  const [version, setVersion] = useState(0)
  const bump = useCallback(() => setVersion((v) => v + 1), [])

  useEffect(() => {
    const hb = startHeartbeat()
    getJSON('/api/diagnostics').then(setDiag).catch(() => {})
    return () => clearInterval(hb)
  }, [])

  return (
    <div className="app">
      <header className="topbar">
        <span className="symbol">DOGEUSDT <small>Futuros perp.</small></span>
        <nav className="tabs">
          {TABS.map(([k, label]) => <button key={k} className={tab === k ? 'active' : ''} onClick={() => setTab(k)}>{label}</button>)}
        </nav>
        {tab === 'chart' && (
          <div className="tfs">
            {TIMEFRAMES.map((t) => <button key={t} className={t === tf ? 'active' : ''} onClick={() => setTf(t)}>{t}</button>)}
          </div>
        )}
        <div className="spacer" />
        <button onClick={() => setShowDiag((s) => !s)} title="Comprobación del sistema">ⓘ</button>
        <span className="ver">v{diag?.app_version ?? ''}</span>
      </header>
      <main className="main">
        {tab === 'chart' && <ChartView tf={tf} version={version} goData={() => setTab('data')} />}
        {tab === 'bots' && <BotsView />}
        {tab === 'strategies' && <StrategiesView />}
        {tab === 'data' && <DataView onDataChanged={bump} />}
        {tab === 'settings' && <SettingsView diag={diag} onSaved={bump} />}
        {showDiag && <Diagnostics diag={diag} onClose={() => setShowDiag(false)} />}
      </main>
    </div>
  )
}
