import { useCallback, useEffect, useRef, useState } from 'react'
import Chart, { IndicatorPicker, IndicatorSettings, newIndicator } from './Chart.jsx'
import BotsView from './BotsView.jsx'
import StrategiesView from './StrategiesView.jsx'
import DataView from './DataView.jsx'
import SettingsView from './SettingsView.jsx'
import DemoView from './DemoView.jsx'
import { getJSON, sendJSON, startHeartbeat } from './api.js'
import { SymbolSelect } from './symbols.jsx'

const TIMEFRAMES = ['1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '1D']
const TABS = [['chart', 'Gráfico'], ['bots', 'Bots de grid'], ['strategies', 'Estrategias'], ['demo', 'Cuenta demo'], ['data', 'Datos'], ['settings', 'Configuración']]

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

function ChartView({ symbol, tf, version, goData, picker, setPicker }) {
  const [res, setRes] = useState(null)
  const [error, setError] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [layout, setLayout] = useState(null)
  const [editing, setEditing] = useState(null)
  const saveTimer = useRef(null)

  useEffect(() => {
    getJSON('/api/strategies/catalog').then(setCatalog).catch(() => {})
    getJSON('/api/chart/layout').then(setLayout).catch(() => setLayout({ indicators: [] }))
  }, [])

  // solo los parámetros cambian los datos; los colores no
  const calcKey = layout ? JSON.stringify(layout.indicators.map((x) => [x.id, x.type, x.params, x.tfs ?? []])) : null
  useEffect(() => {
    if (!layout) return
    let cancel = false
    setError(null)
    setRes(null)
    const body = { symbol, tf, limit: 5000, indicators: layout.indicators.map(({ id, type, params, tfs }) => ({ id, type, params, tfs: tfs ?? [] })) }
    sendJSON('/api/chart/data', 'POST', body)
      .then((r) => (r.available && r.time.length ? r : sendJSON('/api/chart/data', 'POST', { ...body, demo: true })))
      .then((r) => { if (!cancel) setRes(r) })
      .catch((e) => !cancel && setError(e.message))
    return () => { cancel = true }
  }, [symbol, tf, version, calcKey])

  // al llegar al borde izquierdo se cargan velas más antiguas (como TradingView)
  const loading = useRef(false)
  const loadMore = useCallback(async () => {
    if (loading.current || !res?.time?.length || res.demo || res.noMore || res.time.length >= 60000) return
    loading.current = true
    try {
      const body = { symbol, tf: res.tf, end: res.time[0], limit: 5000, indicators: layout.indicators.map(({ id, type, params, tfs }) => ({ id, type, params, tfs: tfs ?? [] })) }
      const old = await sendJSON('/api/chart/data', 'POST', body)
      setRes((cur) => {
        if (cur !== res) return cur
        if (!old.available || !old.time.length) return { ...cur, noMore: true }
        const merged = { ...cur }
        for (const k of ['time', 'open', 'high', 'low', 'close', 'volume']) merged[k] = old[k].concat(cur[k])
        const byId = Object.fromEntries(old.indicators.map((x) => [x.id, x]))
        merged.indicators = cur.indicators.map((x) => {
          const o = byId[x.id]
          if (!o) return x
          const prev = Object.fromEntries(o.lines.map((l) => [l.key, l.values]))
          return { ...x, lines: x.lines.map((l) => ({ ...l, values: (prev[l.key] ?? old.time.map(() => null)).concat(l.values) })) }
        })
        return merged
      })
    } catch { /* se reintenta al volver a mover el gráfico */ }
    loading.current = false
  }, [res, layout, symbol])

  const save = (lay) => {
    setLayout(lay)
    clearTimeout(saveTimer.current)
    saveTimer.current = setTimeout(() => sendJSON('/api/chart/layout', 'PUT', { layout: lay }).catch((e) => setError(e.message)), 400)
  }
  const change = (indicators) => save({ ...layout, indicators })
  // los dibujos se guardan por moneda (los de DOGE en «drawings», como antes)
  const isDoge = symbol === 'DOGEUSDT'
  const shownLayout = layout && (isDoge ? layout : { ...layout, drawings: layout.drawings_by?.[symbol] ?? [] })
  const changeDrawings = (drawings) => save(isDoge ? { ...layout, drawings } : { ...layout, drawings_by: { ...(layout.drawings_by ?? {}), [symbol]: drawings } })
  const add = (type) => {
    if (layout.indicators.length >= 12) { setError('Como mucho 12 indicadores en el gráfico'); return }
    const ind = newIndicator(type, catalog, layout.indicators)
    change([...layout.indicators, ind])
    setPicker(false)
  }
  return (
    <>
      <Chart key={symbol} data={res} layout={shownLayout} catalog={catalog} onChange={change} onEdit={setEditing} onNeedMore={loadMore} onDrawings={changeDrawings} />
      {picker && catalog && <IndicatorPicker catalog={catalog} onPick={add} onClose={() => setPicker(false)} />}
      {editing && catalog && (
        <IndicatorSettings ind={editing} catalog={catalog} timeframes={TIMEFRAMES} chartTf={tf} onClose={() => setEditing(null)}
          onSave={(v) => { change(layout.indicators.map((x) => (x.id === v.id ? v : x))); setEditing(null) }} />
      )}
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
  const [symbol, setSymbolState] = useState(() => localStorage.getItem('moneda') || 'DOGEUSDT')
  const setSymbol = (s) => { setSymbolState(s); localStorage.setItem('moneda', s) }
  const [tf, setTf] = useState('5m')
  const [diag, setDiag] = useState(null)
  const [showDiag, setShowDiag] = useState(false)
  const [picker, setPicker] = useState(false)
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
        <span className="symbol">
          {['chart', 'data'].includes(tab) ? <SymbolSelect className="symbol-select" value={symbol} onChange={setSymbol} /> : <span>Futuros USDⓈ-M</span>}
          <small>Futuros perp.</small>
        </span>
        <nav className="tabs">
          {TABS.map(([k, label]) => <button key={k} className={tab === k ? 'active' : ''} onClick={() => setTab(k)}>{label}</button>)}
        </nav>
        {tab === 'chart' && (
          <div className="tfs">
            {TIMEFRAMES.map((t) => <button key={t} className={t === tf ? 'active' : ''} onClick={() => setTf(t)}>{t}</button>)}
            <span className="sep" />
            <button className="ind-btn" onClick={() => setPicker(true)} title="Agregar indicadores">ƒx Indicadores</button>
          </div>
        )}
        <div className="spacer" />
        <button onClick={() => setShowDiag((s) => !s)} title="Comprobación del sistema">ⓘ</button>
        <span className="ver">v{diag?.app_version ?? ''}</span>
      </header>
      <main className="main">
        {tab === 'chart' && <ChartView symbol={symbol} tf={tf} version={version} goData={() => setTab('data')} picker={picker} setPicker={setPicker} />}
        {tab === 'bots' && <BotsView symbol={symbol} />}
        {tab === 'strategies' && <StrategiesView symbol={symbol} />}
        {tab === 'demo' && <DemoView />}
        {tab === 'data' && <DataView symbol={symbol} onPick={setSymbol} onDataChanged={bump} />}
        {tab === 'settings' && <SettingsView diag={diag} onSaved={bump} />}
        {showDiag && <Diagnostics diag={diag} onClose={() => setShowDiag(false)} />}
      </main>
    </div>
  )
}
