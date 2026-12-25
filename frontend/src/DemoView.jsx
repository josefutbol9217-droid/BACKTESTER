import { useEffect, useState } from 'react'
import { Field, NumInput, Stat } from './BotsView.jsx'
import { getJSON, sendJSON } from './api.js'
import { priceDecimals } from './symbols.jsx'

const n2 = (v) => (v == null ? '—' : Number(v).toLocaleString('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: 2 }))
const STATE = { corriendo: 'Corriendo', reintentando: 'Reintentando conexión', detenido: 'Detenido' }

function Keys({ cfg, onSaved }) {
  const [key, setKey] = useState('')
  const [secret, setSecret] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [msg, setMsg] = useState(null)
  const save = async () => {
    setBusy(true); setErr(null); setMsg(null)
    try {
      const r = await sendJSON('/api/demo/config', 'PUT', { api_key: key, api_secret: secret })
      setKey(''); setSecret('')
      setMsg(`Conectado ✔ — saldo de prueba: ${n2(r.account.available)} USDT disponibles`)
      onSaved()
    } catch (e) { setErr(e.message) }
    setBusy(false)
  }
  const del = async () => { await sendJSON('/api/demo/config', 'DELETE'); onSaved() }
  return (
    <div className="card">
      <h3>1. Claves de la cuenta DEMO de Binance</h3>
      <p className="muted small">
        Solo funciona con la cuenta <b>Demo Trading</b> de Binance (dinero de prueba). El programa habla únicamente
        con <code>{cfg?.server}</code>; las claves de tu cuenta real no sirven ahí, así que <b>no puede tocar dinero real</b>.
        Las claves se guardan solo en esta PC.
      </p>
      <ol className="muted small">
        <li>Entra a <b>demo.binance.com</b> con tu usuario de Binance y abre <b>Futuros</b>.</li>
        <li>En tu perfil → <b>Gestión de API</b> (dentro del modo demo) crea una clave nueva.</li>
        <li>Copia aquí la <b>API Key</b> y la <b>Secret Key</b>.</li>
      </ol>
      {cfg?.has_keys ? (
        <div className="row gap"><span className="ok">✔ Claves guardadas (termina en {cfg.key_hint})</span>
          <button className="btn small" onClick={del}>Borrar claves</button></div>
      ) : null}
      <div className="form-grid">
        <Field label="API Key (demo)"><input type="text" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off" /></Field>
        <Field label="Secret Key (demo)"><input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} autoComplete="off" /></Field>
      </div>
      <div className="row gap" style={{ marginTop: 8 }}>
        <button className="btn primary small" disabled={busy || !key || !secret} onClick={save}>{busy ? 'Probando…' : cfg?.has_keys ? 'Reemplazar claves' : 'Guardar y probar conexión'}</button>
        {msg && <span className="ok small">{msg}</span>}
        {err && <span className="neg small">{err}</span>}
      </div>
    </div>
  )
}

export default function DemoView() {
  const [cfg, setCfg] = useState(null)
  const [list, setList] = useState([])
  const [sid, setSid] = useState('')
  const [margin, setMargin] = useState(1)
  const [lev, setLev] = useState(10)
  const [mode, setMode] = useState('estrategia') // «estrategia»: capital asignado; «fijo»: margen fijo por operación
  const [capital, setCapital] = useState(100)
  const [scfg, setScfg] = useState(null)
  const [st, setSt] = useState(null)
  const [acct, setAcct] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)

  const loadCfg = () => getJSON('/api/demo/config').then(setCfg).catch(() => {})
  // moneda: la de la estrategia que corre, o la de la estrategia elegida
  const sym = (st && st.state !== 'detenido' && st.symbol) || scfg?.symbol || 'DOGEUSDT'
  const n5 = (v) => (v == null ? '—' : Number(v).toFixed(priceDecimals(sym)))
  const loadAcct = () => getJSON(`/api/demo/account?symbol=${sym}`).then(setAcct).catch((e) => setAcct({ error: e.message }))
  useEffect(() => {
    loadCfg()
    getJSON('/api/strategies').then((l) => { setList(l); if (l[0]) setSid((s) => s || l[0].id) }).catch(() => {})
  }, [])
  useEffect(() => { if (cfg?.has_keys) loadAcct() }, [cfg, sym])
  // al elegir la estrategia se toman su capital y su apalancamiento (Binance solo acepta enteros)
  useEffect(() => {
    if (!sid) return
    getJSON(`/api/strategies/${sid}`).then((s) => {
      const c = s.config ?? s
      setScfg(c)
      if (c.capital) setCapital(c.capital)
      if (c.leverage) setLev(Math.max(1, Math.round(c.leverage)))
    }).catch(() => setScfg(null))
  }, [sid])
  useEffect(() => {
    let alive = true
    const poll = () => getJSON('/api/demo/status').then((s) => alive && setSt(s)).catch(() => {})
    poll()
    const id = setInterval(poll, 3000)
    return () => { alive = false; clearInterval(id) }
  }, [])

  const running = st && st.state !== 'detenido'
  const act = async (fn) => {
    setBusy(true); setErr(null)
    try { setSt(await fn()); loadAcct() } catch (e) { setErr(e.message) }
    setBusy(false)
  }
  const start = () => act(() => sendJSON('/api/demo/start', 'POST',
    { strategy_id: sid, margin, leverage: lev, capital: mode === 'estrategia' ? capital : null }))
  const sizeTxt = scfg ? (scfg.size_mode === 'pct' ? `${scfg.size_value} % del capital` : scfg.size_mode === 'usdt' ? `${scfg.size_value} USDT de margen` : `${scfg.size_value} ${sym.replace(/USDT$/, '')}`) : '—'
  const entryM = scfg ? (scfg.size_mode === 'pct' ? capital * scfg.size_value / 100 : scfg.size_mode === 'usdt' ? scfg.size_value : null) : null
  const nSteps = scfg?.dca_steps?.length ?? 0
  const levNotInt = scfg && Math.round(scfg.leverage) !== Number(scfg.leverage)
  const stop = (close) => {
    if (close && !window.confirm('¿Detener y cerrar la posición abierta a mercado en la cuenta demo?')) return
    act(() => sendJSON('/api/demo/stop', 'POST', { close }))
  }
  const closePos = () => {
    if (!window.confirm(`¿Cerrar a mercado la posición de ${sym} en la cuenta demo?`)) return
    act(() => sendJSON(`/api/demo/close-position?symbol=${sym}`, 'POST'))
  }

  const pos = st?.position
  const trades = st?.trades ?? st?.history?.trades ?? []
  const events = st?.events ?? st?.history?.events ?? []
  const pnl = trades.reduce((a, t) => a + t.pnl, 0)
  const wins = trades.filter((t) => t.pnl > 0).length

  return (
    <div className="page">
      <div className="card demo-banner">
        <b>Prueba en vivo con dinero de PRUEBA (Binance Demo Trading)</b>
        <span className="muted small">La estrategia opera sola en la cuenta demo con las mismas reglas del backtest: revisa las señales al cierre de cada vela y manda órdenes a mercado. Funciona mientras el programa esté abierto y la PC encendida (sin suspender).</span>
      </div>
      <Keys cfg={cfg} onSaved={loadCfg} />

      <div className="card">
        <h3>2. Estrategia a probar</h3>
        <div className="form-grid">
          <Field label="Estrategia">
            <select value={sid} disabled={running} onChange={(e) => setSid(e.target.value)}>
              {list.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </Field>
          <Field label="Tamaño de cada operación">
            <select value={mode} disabled={running} onChange={(e) => setMode(e.target.value)}>
              <option value="estrategia">Como en la estrategia (capital asignado)</option>
              <option value="fijo">Margen fijo por operación</option>
            </select>
          </Field>
          {mode === 'estrategia' ? (
            <Field label="Capital asignado (USDT de prueba)" hint="Crece o baja con lo que gane o pierda el bot">
              <NumInput value={capital} onChange={setCapital} />
            </Field>
          ) : (
            <Field label="Margen por operación (USDT de prueba)" hint="El dinero que pones en cada operación">
              <NumInput value={margin} onChange={setMargin} />
            </Field>
          )}
          <Field label="Apalancamiento" hint="Margen aislado · Binance solo acepta números enteros">
            <NumInput value={lev} step={1} onChange={(v) => setLev(Math.max(1, Math.round(Number(v) || 1)))} />
          </Field>
          <Field label="Tamaño de la entrada">
            <b style={{ padding: '6px 0' }}>{mode === 'estrategia'
              ? (entryM == null ? sizeTxt : `${n2(entryM)} USDT × ${lev} = ${n2(entryM * lev)} USDT`)
              : `${n2((Number(margin) || 0) * (Number(lev) || 0))} USDT`}</b>
          </Field>
        </div>
        {mode === 'estrategia' && scfg && (
          <p className="muted small">Entrada: {sizeTxt}. {nSteps > 0
            ? <>Recompras: {nSteps} de la tabla ({scfg.dca_margin_mode === 'pct' ? '% del capital' : 'USDT'}), {(scfg.dca_order ?? 'limite') === 'limite'
              ? 'se compran en cuanto el precio llega a su distancia (el programa revisa el precio cada 5 segundos)'
              : 'se revisan al cierre de cada vela'}.</>
            : 'Sin recompras.'}</p>
        )}
        {levNotInt && <p className="warn small">La estrategia usa ×{scfg.leverage} y Binance solo acepta apalancamientos enteros: aquí se usará ×{lev}.</p>}
        <p className="muted small">Binance exige un mínimo de posición (margen × apalancamiento): 5 USDT en casi todas las monedas, 20 en ETH y 100 en BTC. El stop loss, take profit y trailing de la estrategia los vigila el programa cada 5 segundos y cierran a mercado.</p>
        <div className="row gap">
          {!running ? (
            <button className="btn primary" disabled={busy || !cfg?.has_keys || !sid} onClick={start}>▶ Arrancar en la cuenta demo</button>
          ) : (
            <>
              <button className="btn" disabled={busy} onClick={() => stop(false)}>■ Detener (deja la posición abierta)</button>
              <button className="btn" disabled={busy} onClick={() => stop(true)}>■ Detener y cerrar posición</button>
            </>
          )}
          <button className="btn small" disabled={busy || !cfg?.has_keys} onClick={closePos}>Cerrar posición ahora</button>
          {err && <span className="neg small">{err}</span>}
        </div>
      </div>

      <div className="card">
        <div className="row space">
          <h3>3. Estado <span className={`badge ${running ? 'terminado' : ''}`}>{STATE[st?.state] ?? '—'}</span></h3>
          <button className="link" onClick={loadAcct}>actualizar cuenta</button>
        </div>
        {st?.message && <p className="neg small">{st.message}</p>}
        <div className="stats-grid">
          <Stat label="Saldo demo (USDT)" value={acct?.account ? n2(acct.account.balance) : '—'} sub={acct?.account ? `disponible ${n2(acct.account.available)}` : acct?.error} />
           <Stat label={`Precio ${sym}`} value={n5(st?.price ?? acct?.price)} />
          <Stat label="Posición" value={pos?.side ? `${pos.side > 0 ? 'LONG' : 'SHORT'} ${pos.qty}` : (acct?.position?.qty ? `${acct.position.qty} (sin bot)` : 'Sin posición')}
            cls={pos?.side > 0 ? 'ok' : pos?.side < 0 ? 'neg' : ''} sub={pos?.entry ? `entrada ${n5(pos.entry)}` : null} />
          <Stat label="Ganancia sin realizar" value={st?.account?.upnl != null ? `${n2(st.account.upnl)} USDT` : '—'} cls={st?.account?.upnl >= 0 ? 'ok' : 'neg'}
            sub={st?.account?.liq ? `liquidación ≈ ${n5(st.account.liq)}` : null} />
          <Stat label="Stops" value={pos?.side ? [pos.sl && `SL ${n5(pos.sl)}`, pos.tp && `TP ${n5(pos.tp)}`, pos.trail && `Trail ${n5(pos.trail)}`].filter(Boolean).join(' · ') || 'sin SL/TP' : '—'} />
          <Stat label="Última vela revisada" value={st?.last_signal?.bar ?? st?.last_bar ?? '—'} sub={st?.last_signal ? (st.last_signal.signals.length ? `señal: ${st.last_signal.signals.join(', ')}` : 'sin señal') : null} />
          <Stat label="Próxima revisión (UTC)" value={running ? st?.next_check ?? '—' : '—'} />
          {st?.capital != null && <Stat label="Capital del bot" value={`${n2(st.capital_now)} USDT`} sub={`asignado ${n2(st.capital)}`} cls={st.capital_now >= st.capital ? 'ok' : 'neg'} />}
          <Stat label="Operaciones cerradas" value={trades.length} sub={trades.length ? `${wins} ganadoras · resultado ${n2(pnl)} USDT` : null} cls={pnl >= 0 ? 'ok' : 'neg'} />
        </div>
        {acct?.hedge_mode && <p className="warn small">La cuenta demo está en modo cobertura (Hedge): cámbiala a «unidireccional» (One-way) en las preferencias de futuros de Binance Demo.</p>}
      </div>

      {trades.length > 0 && (
        <div className="card">
          <h3>Operaciones en la cuenta demo</h3>
          <table className="tbl small">
            <thead><tr><th>Lado</th><th>Cantidad</th><th>Entrada</th><th>Salida</th><th>Abierta (UTC)</th><th>Cerrada (UTC)</th><th>Resultado</th><th>Motivo</th></tr></thead>
            <tbody>
              {[...trades].reverse().map((t, i) => (
                <tr key={i}>
                  <td className={t.side === 'long' ? 'ok' : 'neg'}>{t.side}{t.adds ? ` (+${t.adds} rec.)` : ''}</td><td>{t.qty}</td><td>{n5(t.entry)}</td><td>{n5(t.exit)}</td>
                  <td>{t.opened ?? '—'}</td><td>{t.closed}</td>
                  <td className={t.pnl >= 0 ? 'ok' : 'neg'}>{n2(t.pnl)} USDT ({t.pnl_pct} %)</td><td>{t.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">Resultado aproximado (sin comisiones ni funding). El saldo de arriba es el real de la cuenta demo.</p>
        </div>
      )}

      <div className="card">
        <h3>Registro</h3>
        <div className="demo-log">
          {events.length === 0 && <span className="muted small">Todavía no hay eventos.</span>}
          {[...events].reverse().map((e, i) => (
            <div key={i} className={`small ${e.level === 'error' ? 'neg' : e.level === 'orden' ? 'ok' : e.level === 'aviso' ? 'warn' : ''}`}>
              <span className="muted">{e.t}</span> {e.text}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
