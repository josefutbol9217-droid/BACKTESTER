import { useCallback, useEffect, useRef, useState } from 'react'
import { getJSON, sendJSON } from './api.js'
import { fmtDur, todayIso } from './format.js'
import { EquityCharts, GridBoxChart, PriceWithGrid } from './ResultCharts.jsx'
import { SymbolSelect, assetOf, priceDecimals, withSymbol } from './symbols.jsx'

const usd = (v, d = 2) => (v == null ? '—' : v.toLocaleString('es-ES', { minimumFractionDigits: d, maximumFractionDigits: d }))
const num = (v, d = 5) => (v == null ? '—' : v.toLocaleString('es-ES', { maximumFractionDigits: d }))
const pct = (v, d = 2) => (v == null ? '—' : `${v >= 0 ? '+' : ''}${v.toLocaleString('es-ES', { maximumFractionDigits: d })} %`)
const utc = (s) => new Date(s * 1000).toISOString().replace('T', ' ').slice(0, 19)
function liqText(l) {
  if (!l) return null
  const part = (x, word) => x ? `${word} a ${num(x.price)} (${pct(x.pct, 1)})` : null
  const parts = [part(l.down, 'si baja'), part(l.up, 'si sube')].filter(Boolean)
  return parts.length ? parts.join(' · ') : 'no se liquida aunque el precio cruce todo el rango'
}

// Lo que muestra Binance al crear el bot: en long/short, la liquidación de la posición inicial.
function binanceLiqText(l) {
  const b = l?.binance
  if (!b || (b.down == null && b.up == null)) return null
  const f = (v) => (v === 0 ? '0 (no alcanza a perder el margen)' : num(v))
  return [b.down != null && `abajo ${f(b.down)}`, b.up != null && `arriba ${f(b.up)}`].filter(Boolean).join(' · ')
}

const signCls = (v) => (v > 0 ? 'ok' : v < 0 ? 'neg' : '')

// --- campos del formulario ---------------------------------------------------------------------
export function Field({ label, hint, children }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small className="muted">{hint}</small>}
    </label>
  )
}

export function NumInput({ value, onChange, optional, step = 'any', placeholder }) {
  return (
    <input type="number" step={step} value={value ?? ''} placeholder={placeholder ?? (optional ? 'sin usar' : '')}
      onChange={(e) => onChange(e.target.value === '' ? (optional ? null : '') : Number(e.target.value))} />
  )
}

function Editor({ cfg, set, estimate }) {
  const f = (k) => (v) => set({ ...cfg, [k]: v })
  const A = assetOf(cfg.symbol)
  return (
    <div className="editor">
      <div className="form-grid">
        <Field label="Nombre del bot"><input type="text" value={cfg.name} onChange={(e) => f('name')(e.target.value)} /></Field>
        <Field label="Moneda" hint="Al cambiarla se ponen el tick, el paso de cantidad, la orden mínima y el margen de mantenimiento de esa moneda.">
          <SymbolSelect value={cfg.symbol} onChange={(s, list) => set(withSymbol(cfg, s, list))} />
        </Field>
        <Field label="Desde (UTC)"><input type="date" value={cfg.start} max={todayIso()} onChange={(e) => f('start')(e.target.value)} /></Field>
        <Field label="Hasta (incluido)"><input type="date" value={cfg.end} max={todayIso()} onChange={(e) => f('end')(e.target.value)} /></Field>
      </div>

      <h4>Grid</h4>
      <div className="form-grid">
        <Field label="Precio inferior"><NumInput value={cfg.lower} onChange={f('lower')} /></Field>
        <Field label="Precio superior"><NumInput value={cfg.upper} onChange={f('upper')} /></Field>
        <Field label="Cantidad de grids"><NumInput value={cfg.grids} step="1" onChange={f('grids')} /></Field>
        <Field label="Espaciado">
          <select value={cfg.spacing} onChange={(e) => f('spacing')(e.target.value)}>
            <option value="aritmetica">Aritmético (misma distancia en precio)</option>
            <option value="geometrica">Geométrico (mismo % entre niveles)</option>
          </select>
        </Field>
        <Field label="Dirección" hint={{ neutral: 'Empieza sin posición: compra abajo y vende arriba.', long: 'Solo compra abajo; cada compra se vende un nivel arriba.', short: 'Solo vende arriba; cada venta se recompra un nivel abajo.' }[cfg.direction]}>
          <select value={cfg.direction} onChange={(e) => f('direction')(e.target.value)}>
            <option value="neutral">Neutral</option>
            <option value="long">Long (alcista)</option>
            <option value="short">Short (bajista)</option>
          </select>
        </Field>
      </div>

      {cfg.direction !== 'neutral' && (
        <div className="form-grid" style={{ marginTop: 10 }}>
          <Field label="Al crear el bot" hint={cfg.open_initial ? 'Compra (o vende) a mercado la posición de los niveles del otro lado del precio.' : 'Arranca sin posición: los niveles del otro lado del precio esperan a que se llene una orden.'}>
            <select value={cfg.open_initial ? '1' : '0'} onChange={(e) => f('open_initial')(e.target.value === '1')}>
              <option value="0">No abrir posición al iniciar</option>
              <option value="1">Abrir posición inicial a mercado</option>
            </select>
          </Field>
        </div>
      )}

      <h4>Capital</h4>
      <div className="form-grid">
        <Field label="Inversión (USDT de margen)"><NumInput value={cfg.investment} onChange={f('investment')} /></Field>
        <Field label="Apalancamiento (x)"><NumInput value={cfg.leverage} onChange={f('leverage')} /></Field>
      </div>

      <h4>Opcional: activación y topes</h4>
      <div className="form-grid">
        <Field label="Precio de activación" hint="El bot espera a que el precio toque este valor para arrancar."><NumInput optional value={cfg.trigger_price} onChange={f('trigger_price')} /></Field>
        <Field label="Detener si baja a" hint="Cierra todo a mercado y se detiene (stop loss)."><NumInput optional value={cfg.stop_low} onChange={f('stop_low')} /></Field>
        <Field label="Detener si sube a" hint="Cierra todo a mercado y se detiene."><NumInput optional value={cfg.stop_high} onChange={f('stop_high')} /></Field>
        <Field label="Los topes se revisan con">
          <select value={cfg.stop_source} onChange={(e) => f('stop_source')(e.target.value)}>
            <option value="ultimo">Último precio</option>
            <option value="marca">Precio de marca (por minuto)</option>
          </select>
        </Field>
      </div>

      <details className="advanced">
        <summary>Avanzado: comisiones, llenado y liquidación</summary>
        <div className="form-grid">
          <Field label="Comisión maker (%)" hint="Órdenes del grid (límite)."><NumInput value={cfg.fee_maker_pct} onChange={f('fee_maker_pct')} /></Field>
          <Field label="Comisión taker (%)" hint="Órdenes a mercado: apertura, topes y cierre."><NumInput value={cfg.fee_taker_pct} onChange={f('fee_taker_pct')} /></Field>
          <Field label="Deslizamiento a mercado (%)"><NumInput value={cfg.slippage_pct} onChange={f('slippage_pct')} /></Field>
          <Field label="Cuándo se llena una orden del grid">
            <select value={cfg.fill_mode} onChange={(e) => f('fill_mode')(e.target.value)}>
              <option value="cruce">Conservador: el precio pasa el nivel al menos 1 tick</option>
              <option value="toque">Optimista: basta con tocar el nivel</option>
            </select>
          </Field>
          <Field label="Tick (mínimo cambio de precio)"><NumInput value={cfg.tick} onChange={f('tick')} /></Field>
          <Field label="Coeficiente de cantidad" hint="Binance: cantidad = coef × inversión × apalancamiento ÷ suma de los niveles. Con 0,8 coincide con la app."><NumInput value={cfg.qty_coef} onChange={f('qty_coef')} /></Field>
          <Field label={`Cantidad por orden fija (${A})`} hint="Opcional: escribe la «Cant./orden» que muestra Binance para usarla exacta."><NumInput optional value={cfg.qty_override} step="1" onChange={f('qty_override')} /></Field>
          <Field label="Margen de mantenimiento (%)" hint={`Primer nivel de Binance para ${A} (aprox.; 0,65 % comprobado en DOGE). Sube en posiciones grandes.`}><NumInput value={cfg.mmr_pct} onChange={f('mmr_pct')} /></Field>
          <Field label="Al final de la prueba">
            <select value={cfg.close_at_end ? '1' : '0'} onChange={(e) => f('close_at_end')(e.target.value === '1')}>
              <option value="1">Cerrar la posición a mercado</option>
              <option value="0">Dejarla abierta (se cuenta como no realizada)</option>
            </select>
          </Field>
        </div>
      </details>

      {estimate && (
        <div className="estimate small">
          {estimate.error ? <span className="warn">{estimate.error}</span> : (
            <>
              <span>Ganancia por grid (después de comisiones): <b>{estimate.profit_pct_min === estimate.profit_pct_max ? `${num(estimate.profit_pct_min, 2)} %` : `${num(estimate.profit_pct_min, 2)} % – ${num(estimate.profit_pct_max, 2)} %`}</b></span>
              <span>Cantidad por orden: <b>{num(estimate.qty_per_grid, 3)} {A}</b> (≈ {usd(estimate.notional_per_order)} USDT)</span>
              <span>Distancia entre niveles: <b>{num(estimate.step_min, 6)}{estimate.step_max - estimate.step_min > 1e-9 ? ` – ${num(estimate.step_max, 6)}` : ''}</b></span>
              {estimate.start_price ? <span>Precio al inicio de la prueba: <b>{num(estimate.start_price)}</b></span>
                : <span className="warn">No hay velas descargadas para la fecha de inicio (la cantidad se estimó con el precio medio del rango).</span>}
              {estimate.liquidation && <span>Liquidación como la muestra Binance al crear: <b className="neg">{binanceLiqText(estimate.liquidation)}</b></span>}
              {estimate.liquidation && <span>Peor caso (se llenan todas las órdenes en contra): <b className="neg">{liqText(estimate.liquidation)}</b></span>}
              {estimate.notional_per_order < (cfg.min_notional ?? 5) && <span className="warn">Binance exige órdenes de al menos {cfg.min_notional ?? 5} USDT en {cfg.symbol}: sube la inversión o el apalancamiento, o baja los grids.</span>}
            </>
          )}
        </div>
      )}
    </div>
  )
}

// --- resultados -------------------------------------------------------------------------------
export function Stat({ label, value, cls, sub }) {
  return (
    <div className="stat">
      <span className="muted small">{label}</span>
      <b className={cls}>{value}</b>
      {sub && <small className="muted">{sub}</small>}
    </div>
  )
}

function Summary({ r, symbol }) {
  const s = r.summary
  const A = assetOf(symbol)
  const px = (v) => num(v, priceDecimals(symbol))
  return (
    <>
      <div className={`verdict ${s.profitable ? 'good' : 'bad'}`}>
        {s.liquidated ? '✖ LIQUIDADO: se perdió toda la inversión' : s.profitable ? '✔ Rentable' : '✖ No rentable'}
        <span> · {pct(s.pnl_pct)} ({usd(s.pnl)} USDT) en {num(s.days, 1)} días</span>
      </div>
      <div className="stats-grid">
        <Stat label="Capital final" value={`${usd(s.final)} USDT`} sub={`inversión ${usd(s.initial)}`} />
        <Stat label="Resultado neto" value={`${usd(s.pnl)} USDT`} cls={signCls(s.pnl)} sub={pct(s.pnl_pct)} />
        <Stat label="Rendimiento anual (simple)" value={pct(s.apr_pct, 1)} cls={signCls(s.apr_pct)} />
        <Stat label="Drawdown máximo" value={`${num(s.max_dd_pct, 2)} %`} cls="neg" sub={`${usd(s.max_dd)} USDT`} />
        <Stat label="Ganancia del grid (bruta)" value={`${usd(s.grid_profit)} USDT`} cls="ok" sub={`${num(s.cycles, 0)} ciclos · ${num(s.cycles_per_day, 1)} por día`} />
        <Stat label="Órdenes del grid llenadas" value={num(s.grid_fills, 0)} sub={`${num(s.qty_per_grid, 3)} ${A} cada una`} />
        <Stat label="Comisiones" value={`−${usd(s.fees)} USDT`} cls="neg" />
        <Stat label="Funding" value={`${usd(s.funding)} USDT`} cls={signCls(s.funding)} sub={s.funding < 0 ? 'pagado' : 'cobrado'} />
        <Stat label={`Precio de ${A}`} value={`${px(s.start_price)} → ${px(s.end_price)}`} sub={pct(s.price_change_pct)} />
        <Stat label="Posición máxima" value={`${num(s.max_position, 3)} ${A}`} />
        <Stat label={s.closed_at_end ? 'Posición al final (se cerró)' : 'Posición al final (abierta)'} value={`${num(s.position_end, 3)} ${A}`}
          sub={s.position_end ? `precio medio ${num(s.avg_price_end)} · no realizado ${usd(s.unrealized_end)}` : null} />
        <Stat label="Liquidación, peor caso" value={liqText(s.est_liquidation) ?? '—'} sub={`si se llenan todas las órdenes en contra · Binance al crear: ${binanceLiqText(s.est_liquidation) ?? '—'}`} />
        <Stat label="Datos usados" value={`${num(s.days_1s, 0)} días en 1 s · ${num(s.days_1m, 0)} en 1 m`} sub={`${num(s.bars_1s + s.bars_1m, 0)} velas en ${num(s.elapsed_s, 1)} s`} />
      </div>
      {s.stop_reason && <p className={s.liquidated ? 'neg' : 'warn'}>{s.stop_reason} el {utc(s.end_time)} UTC{s.liquidation_price ? ` a ${num(s.liquidation_price)}` : ''}.</p>}
      {r.warnings.length > 0 && <ul className="warn small">{r.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
    </>
  )
}

const KIND_LABEL = { grid: 'Grid', apertura: 'Apertura', tope: 'Tope', liquidacion: 'Liquidación', cierre_final: 'Cierre final' }

function Fills({ botId, total }) {
  const [page, setPage] = useState(0)
  const [only, setOnly] = useState(false)
  const [data, setData] = useState(null)
  const [exp, setExp] = useState(null)
  const PER = 100
  useEffect(() => {
    getJSON(`/api/bots/${botId}/fills?offset=${page * PER}&limit=${PER}${only ? '&kind=especiales' : ''}`).then(setData)
  }, [botId, page, only, total])
  const pages = data ? Math.max(1, Math.ceil(data.total / PER)) : 1
  const doExport = async () => {
    setExp(null)
    try { setExp({ ok: (await sendJSON(`/api/bots/${botId}/export`)).path }) } catch (e) { setExp({ err: e.message }) }
  }
  return (
    <section className="card">
      <div className="row space wrap">
        <h3>Operaciones ({num(data?.total ?? total, 0)})</h3>
        <div className="row gap">
          <label className="small"><input type="checkbox" checked={only} onChange={(e) => { setOnly(e.target.checked); setPage(0) }} /> solo aperturas, topes y cierres</label>
          <button className="btn small" onClick={doExport}>⇩ Exportar CSV</button>
        </div>
      </div>
      {exp?.ok && <p className="ok small">Guardado en: {exp.ok} <button className="link" onClick={() => sendJSON(`/api/bots/${botId}/open-export-folder`)}>abrir carpeta</button></p>}
      {exp?.err && <p className="warn small">{exp.err}</p>}
      <table className="tbl small">
        <thead><tr><th>#</th><th>Fecha (UTC)</th><th>Tipo</th><th>Lado</th><th>Precio</th><th>Cantidad</th><th>Valor USDT</th><th>Grid</th><th>PnL realizado</th></tr></thead>
        <tbody>
          {data?.rows.map((r) => (
            <tr key={r.n}>
              <td className="muted">{r.n}</td><td>{utc(r.time)}</td><td>{KIND_LABEL[r.kind]}</td>
              <td className={r.side === 'compra' ? 'ok' : 'neg'}>{r.side}</td><td>{num(r.price, 6)}</td>
              <td>{num(r.qty, 0)}</td><td>{usd(r.value)}</td><td>{r.grid ?? ''}</td>
              <td className={signCls(r.realized)}>{r.realized ? usd(r.realized, 4) : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {pages > 1 && (
        <div className="row gap pager">
          <button className="btn small" disabled={page === 0} onClick={() => setPage(0)}>«</button>
          <button className="btn small" disabled={page === 0} onClick={() => setPage(page - 1)}>‹</button>
          <span className="small">Página {page + 1} de {pages}</span>
          <button className="btn small" disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>›</button>
          <button className="btn small" disabled={page >= pages - 1} onClick={() => setPage(pages - 1)}>»</button>
        </div>
      )}
    </section>
  )
}

// --- pantalla ---------------------------------------------------------------------------------
export default function BotsView({ symbol = 'DOGEUSDT' }) {
  const [bots, setBots] = useState([])
  const [sel, setSel] = useState(null) // id del bot elegido, o 'nuevo'
  const [cfg, setCfg] = useState(null)
  const [saved, setSaved] = useState(null) // config tal como está guardada
  const [estimate, setEstimate] = useState(null)
  const [job, setJob] = useState(null)
  const [result, setResult] = useState(null)
  const [err, setErr] = useState(null)
  const timer = useRef(null)

  const loadList = useCallback(() => getJSON('/api/bots').then(setBots).catch((e) => setErr(e.message)), [])
  useEffect(() => {
    loadList()
    getJSON('/api/backtest/job').then((j) => j && setJob(j))
  }, [])

  const openBot = async (id) => {
    setErr(null); setResult(null); setSel(id)
    if (id === 'nuevo') {
      const d = await getJSON(`/api/bots/defaults?symbol=${symbol}`)
      setCfg(d); setSaved(null)
      return
    }
    const b = await getJSON(`/api/bots/${id}`)
    setCfg(b.config); setSaved(b.config)
    setResult(await getJSON(`/api/bots/${id}/result`))
  }

  useEffect(() => { if (!sel && bots.length) openBot(bots[0].id); else if (!sel && !bots.length) openBot('nuevo') }, [bots])

  // estimación en vivo mientras se edita
  useEffect(() => {
    if (!cfg) return
    clearTimeout(timer.current)
    timer.current = setTimeout(() => {
      sendJSON('/api/grid/estimate', 'POST', { config: cfg }).then(setEstimate).catch((e) => setEstimate({ error: e.message }))
    }, 300)
  }, [cfg])

  // progreso del backtest
  useEffect(() => {
    if (!job || job.state !== 'corriendo') return
    const iv = setInterval(async () => {
      const j = await getJSON('/api/backtest/job')
      setJob(j)
      if (j.state !== 'corriendo') {
        clearInterval(iv)
        loadList()
        if (j.bot_id === sel && j.state === 'terminado') setResult(await getJSON(`/api/bots/${sel}/result`))
      }
    }, 400)
    return () => clearInterval(iv)
  }, [job?.id, job?.state, sel])

  const dirty = JSON.stringify(cfg) !== JSON.stringify(saved)
  const save = async () => {
    setErr(null)
    try {
      const b = sel === 'nuevo'
        ? await sendJSON('/api/bots', 'POST', { config: cfg })
        : await sendJSON(`/api/bots/${sel}`, 'PUT', { config: cfg })
      setSel(b.id); setCfg(b.config); setSaved(b.config)
      loadList()
      return b.id
    } catch (e) { setErr(e.message); return null }
  }
  const saveAndRun = async () => {
    const id = dirty || sel === 'nuevo' ? await save() : sel
    if (!id) return
    try { setJob(await sendJSON(`/api/bots/${id}/run`)) } catch (e) { setErr(e.message) }
  }
  const duplicate = () => { setSel('nuevo'); setSaved(null); setResult(null); setCfg({ ...cfg, name: `${cfg.name} (copia)` }) }
  const remove = async () => {
    if (!confirm(`¿Borrar el bot «${cfg.name}» y su resultado?`)) return
    try { await sendJSON(`/api/bots/${sel}`, 'DELETE'); setSel(null); setCfg(null); setResult(null); loadList() } catch (e) { setErr(e.message) }
  }

  const running = job?.state === 'corriendo'
  return (
    <div className="bots">
      <aside className="bot-list">
        <button className="btn primary" onClick={() => openBot('nuevo')}>＋ Nuevo bot de grid</button>
        {bots.map((b) => (
          <button key={b.id} className={`bot-item ${sel === b.id ? 'active' : ''}`} onClick={() => openBot(b.id)}>
            <span>{b.name} {b.symbol && b.symbol !== 'DOGEUSDT' && <small className="muted">{assetOf(b.symbol)}</small>}</span>
            {b.last && <small className={b.last.liquidated ? 'neg' : signCls(b.last.pnl_pct)}>{b.last.liquidated ? 'liquidado' : pct(b.last.pnl_pct, 1)}</small>}
          </button>
        ))}
        <p className="muted small">Los bots se guardan en tu PC. El modo por código llega en la fase 5 y usará este mismo motor.</p>
      </aside>
      <div className="page bot-main">
        {cfg && (
          <section className="card">
            <div className="row space wrap">
              <h3>{sel === 'nuevo' ? 'Nuevo bot de grid' : cfg.name} {dirty && sel !== 'nuevo' && <span className="badge pausado">sin guardar</span>}</h3>
              <div className="row gap">
                {sel !== 'nuevo' && <button className="btn small" onClick={duplicate}>Duplicar</button>}
                {sel !== 'nuevo' && <button className="btn small danger" onClick={remove}>Borrar</button>}
              </div>
            </div>
            <Editor cfg={cfg} set={setCfg} estimate={estimate} />
            {estimate && !estimate.error && (
              <details className="advanced grid-preview" open>
                <summary>Ver el grid en el gráfico</summary>
                <GridBoxChart cfg={cfg} levels={estimate.levels} liq={estimate.liquidation} startPrice={estimate.start_price} />
              </details>
            )}
            <div className="row gap actions-row">
              <button className="btn" disabled={!dirty && sel !== 'nuevo'} onClick={save}>Guardar</button>
              <button className="btn primary" disabled={running} onClick={saveAndRun}>▶ Guardar y probar</button>
              {err && <span className="warn">{err}</span>}
            </div>
          </section>
        )}
        {job && (job.state === 'corriendo' || (job.bot_id === sel && job.state !== 'terminado')) && (
          <section className="card">
            <div className="row space">
              <h3>Backtest <span className={`badge ${job.state}`}>{job.state}</span></h3>
              {running && <button className="btn danger small" onClick={async () => setJob(await sendJSON('/api/backtest/cancel'))}>✕ Cancelar</button>}
            </div>
            {running && <div className="bar"><div style={{ width: `${job.progress * 100}%` }} /></div>}
            <p className={job.state === 'error' ? 'warn' : 'muted'}>{job.message} · {fmtDur(job.elapsed_s)}</p>
          </section>
        )}
        {result && sel !== 'nuevo' && (
          <>
            <section className="card">
              <div className="row space"><h3>Resultado</h3><span className="muted small">{utc(result.summary.start_time)} → {utc(result.summary.end_time)} UTC</span></div>
              {dirty && <p className="warn small">Cambiaste la configuración: este resultado es de la versión anterior. Pulsa «Guardar y probar».</p>}
              <Summary r={result} symbol={cfg.symbol} />
            </section>
            <section className="card"><EquityCharts result={result} /></section>
            <section className="card"><PriceWithGrid result={result} /></section>
            <Fills botId={sel} total={result.n_fills} />
          </>
        )}
      </div>
    </div>
  )
}
