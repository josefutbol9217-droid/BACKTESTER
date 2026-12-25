import { useCallback, useEffect, useRef, useState } from 'react'
import { getJSON, sendJSON } from './api.js'
import { fmtBytes, fmtDay, fmtDur, fmtMs, fmtNum, todayIso } from './format.js'
import { useSymbols } from './symbols.jsx'

const ACTIVE = ['preparando', 'descargando', 'pausado', 'importando']

function Progress({ job, onAction }) {
  if (!job) return null
  const active = ACTIVE.includes(job.state)
  const pct = job.total_bytes ? Math.min(100, (100 * job.done_bytes) / job.total_bytes)
    : job.total_files ? (100 * job.done_files) / job.total_files : 0
  const per = Object.entries(job.per_dataset || {})
  return (
    <section className="card">
      <div className="row space">
        <h3>{job.kind_of_job === 'import' ? 'Importación de paquetes' : <>Descarga {job.symbol ? `${job.symbol} · ` : ''}{fmtDay(job.start)} → {fmtDay(job.end)}</>} <span className={`badge ${job.state}`}>{job.state}</span>{job.phase && <span className="muted small"> · {job.phase}</span>}</h3>
        <div className="row gap">
          {job.state === 'descargando' && <button className="btn" onClick={() => onAction('pause')}>⏸ Pausar</button>}
          {job.state === 'pausado' && <button className="btn" onClick={() => onAction('resume')}>▶ Continuar</button>}
          {active && <button className="btn danger" onClick={() => onAction('cancel')}>✕ Cancelar</button>}
        </div>
      </div>
      <div className="bar"><div style={{ width: `${pct}%` }} className={job.state === 'pausado' ? 'paused' : ''} /></div>
      <div className="stats">
        <span>{pct.toFixed(1)} %</span>
        <span>{fmtBytes(job.done_bytes)} de {fmtBytes(job.total_bytes)}</span>
        <span>Archivos {job.done_files}/{job.total_files}</span>
        {active && job.kind_of_job !== 'import' && <span>Velocidad {fmtBytes(job.speed_bps)}/s</span>}
        {active && job.kind_of_job !== 'import' && <span>Faltan ≈ {fmtDur(job.eta_s)}</span>}
        <span>Tiempo {fmtDur(job.elapsed_s)}</span>
        {job.missing_files > 0 && <span className="muted">{job.missing_files} no existen en Binance</span>}
      </div>
      {job.message && <p className={job.failed_files ? 'warn' : 'muted'}>{job.message}</p>}
      {job.current.length > 0 && <p className="muted small">Ahora: {job.current.join(', ')}</p>}
      {job.errors.length > 0 && (
        <details open><summary className="warn">Errores ({job.errors.length})</summary>
          <ul className="small">{job.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>
        </details>
      )}
      {per.length > 0 && (
        <table className="tbl small">
          <thead><tr><th>Tipo</th><th>Archivos</th><th>Descargado</th><th>Descarga</th><th>Conversión</th><th>Filas</th><th>En disco</th></tr></thead>
          <tbody>{per.map(([k, s]) => (
            <tr key={k}><td>{k}</td><td>{s.files}</td><td>{fmtBytes(s.bytes)}</td><td>{fmtDur(s.download_s)}</td>
              <td>{fmtDur(s.convert_s)}</td><td>{fmtNum(s.rows)}</td><td>{fmtBytes(s.disk_bytes)}</td></tr>
          ))}</tbody>
        </table>
      )}
    </section>
  )
}

function Packs({ busy, onImport, version }) {
  const [info, setInfo] = useState(null)
  const [err, setErr] = useState(null)
  const load = useCallback(() => getJSON('/api/data/packs').then(setInfo).catch((e) => setErr(e.message)), [])
  useEffect(() => { load() }, [load, version])
  const pending = info?.packs.filter((p) => !p.error && !p.imported) || []
  const bad = info?.packs.filter((p) => p.error) || []
  const done = info?.packs.filter((p) => p.imported) || []
  const openFolder = async () => {
    const r = await sendJSON('/api/data/packs/open-folder')
    if (!r.ok) setErr(`Abre a mano: ${r.path}`)
  }
  return (
    <section className="card">
      <div className="row space">
        <h3>Paquetes preparados en la nube</h3>
        <button className="btn small" onClick={load}>↻ Buscar de nuevo</button>
      </div>
      <p className="muted small">
        Para no descargar las velas de 1 s en tu PC: se preparan en la nube (GitHub) ya convertidas y comprimidas
        (≈ 13–25 MB por mes en vez de 115–220 MB). Descarga los archivos <b>.btpack.zip</b> desde la publicación
        «Datos: …» de GitHub, déjalos en tu carpeta <b>Descargas</b> (o en la carpeta de importación) y pulsa <b>Importar</b>.
      </p>
      <p className="muted small">Se buscan en: {info?.dirs.join('  ·  ')} <button className="link" onClick={openFolder}>abrir carpeta de importación</button></p>
      {info && (
        <p>
          {pending.length > 0
            ? <>Encontré <b>{pending.length}</b> paquete(s) nuevo(s) ({fmtBytes(pending.reduce((a, p) => a + p.size, 0))}): {pending.map((p) => `${p.kind} ${p.month}`).join(', ')}</>
            : <span className="muted">No hay paquetes nuevos.</span>}
          {done.length > 0 && <span className="muted small"> · {done.length} ya importado(s)</span>}
        </p>
      )}
      {bad.length > 0 && <ul className="warn small">{bad.map((p) => <li key={p.file}>{p.error}</li>)}</ul>}
      <button className="btn primary" disabled={busy || !pending.length} onClick={onImport}>⇪ Importar paquetes</button>
      {err && <p className="warn">{err}</p>}
    </section>
  )
}

// Resumen de todas las monedas: qué hay descargado de velas 1m y funding.
function Coins({ current, onPick, version }) {
  const list = useSymbols()
  const [inv, setInv] = useState({})
  useEffect(() => {
    let ok = true
    Promise.all(list.map((s) => getJSON(`/api/data/inventory?symbol=${s.symbol}`).then((r) => [s.symbol, r]).catch(() => [s.symbol, null])))
      .then((rows) => ok && setInv(Object.fromEntries(rows)))
    return () => { ok = false }
  }, [list, version])
  const rng = (r, kind) => {
    const d = r?.datasets.find((x) => x.kind === kind)
    if (!d?.ranges.length) return <span className="muted">—</span>
    return `${fmtDay(d.ranges[0][0])} – ${fmtDay(d.ranges[d.ranges.length - 1][1])}`
  }
  return (
    <section className="card">
      <h3>Monedas</h3>
      <p className="muted small">Todas son <b>futuros perpetuos USDⓈ-M</b> de Binance (nada de spot). Se eligieron porque cotizan en futuros
        desde 2020 (más de 5 años de historia, con las subidas y caídas de 2021-2022), tienen mucho volumen (de 46 a más de 11 000 millones de USDT al día
        en 2026) y no son monedas estables. Elige una para ver y descargar sus datos; la moneda elegida se usa también en el gráfico.</p>
      <table className="tbl">
        <thead><tr><th>Moneda</th><th>En futuros desde</th><th>Velas 1m descargadas</th><th>Funding</th><th>Orden mínima</th><th></th></tr></thead>
        <tbody>
          {list.map((s) => (
            <tr key={s.symbol} className={s.symbol === current ? 'sel' : ''}>
              <td><b>{s.symbol}</b> <span className="muted small">{s.name}</span></td>
              <td>{s.since}</td>
              <td>{rng(inv[s.symbol], 'klines_1m')}</td>
              <td>{rng(inv[s.symbol], 'funding')}</td>
              <td>{s.min_notional} USDT</td>
              <td>{s.symbol === current ? <b>elegida</b> : <button className="btn small" onClick={() => onPick(s.symbol)}>Elegir</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

function Ranges({ ranges }) {
  if (!ranges.length) return <span className="muted">Nada descargado</span>
  return <span>{ranges.map(([a, b]) => `${fmtDay(a)} – ${fmtDay(b)}`).join(' · ')}</span>
}

function DatasetRow({ SYMBOL, d, busy, onVerify, onDelete, onDownload }) {
  const [gapList, setGapList] = useState(null)
  const [verify, setVerify] = useState(null)
  const showGaps = async () => {
    if (gapList) return setGapList(null)
    setGapList(await getJSON(`/api/data/gaps?kind=${d.kind}&symbol=${SYMBOL}`))
  }
  return (
    <>
      <tr>
        <td><b>{d.label}</b><div className="muted small">Futuros USDⓈ-M</div></td>
        <td><Ranges ranges={d.ranges} />
          {d.missing_days > 0 && <div className="muted small">{d.missing_days} días no existen en Binance (antes del listado)</div>}
          {d.api_days > 0 && <div className="muted small">{d.api_days} días tomados de la API (recientes)</div>}
        </td>
        <td>{d.gaps == null ? '—' : d.gaps === 0 ? <span className="ok">0</span>
          : <a href="#" onClick={(e) => { e.preventDefault(); showGaps() }} className="warn">{d.gaps} ({fmtNum(d.gap_bars)} velas)</a>}</td>
        <td>{d.dups ? <span className="warn">{fmtNum(d.dups)}</span> : '0'}</td>
        <td>{fmtNum(d.rows)}</td>
        <td>{fmtBytes(d.bytes)}</td>
        <td className="actions">
          <button className="btn small" disabled={busy} onClick={() => onDownload(d.kind)} title="Descargar lo que falta en el rango elegido arriba">⬇ Lo que falta</button>
          <button className="btn small" disabled={!d.rows} onClick={async () => setVerify(await onVerify(d.kind))}>✔ Verificar</button>
          <button className="btn small danger" disabled={busy || !d.rows} onClick={() => onDelete(d)}>🗑 Borrar</button>
        </td>
      </tr>
      {verify && (
        <tr className="sub"><td colSpan={7}>
          {verify.ok ? <span className="ok">Verificado: {verify.months} mes(es) sin problemas.</span>
            : <span className="warn">Problemas: {verify.problems.join(' · ')}</span>}
          <button className="link" onClick={() => setVerify(null)}>cerrar</button>
        </td></tr>
      )}
      {gapList && (
        <tr className="sub"><td colSpan={7}>
          <b>Huecos</b> (Binance no tiene velas en estos intervalos):
          <ul className="small">{gapList.map((g, i) => <li key={i}>{fmtMs(g.start_ms)} → {fmtMs(g.end_ms)} ({g.bars} velas)</li>)}</ul>
        </td></tr>
      )}
      {d.derived && d.rows > 0 && (
        <tr className="sub"><td colSpan={7} className="small muted">
          Temporalidades precalculadas desde 1m: {d.derived.map((x) => `${x.tf} (${fmtNum(x.rows)} velas, ${fmtBytes(x.bytes)})`).join(' · ')}
        </td></tr>
      )}
    </>
  )
}

export default function DataView({ symbol: SYMBOL, onPick, onDataChanged }) {
  const [inv, setInv] = useState(null)
  const [meta, setMeta] = useState(null)
  const [job, setJob] = useState(null)
  const [err, setErr] = useState(null)
  const [start, setStart] = useState('2024-01-01')
  const [end, setEnd] = useState(todayIso())
  const [sel, setSel] = useState({ klines_1m: true, funding: true })
  const lastState = useRef(null)

  const refresh = useCallback(async () => {
    try { setInv(await getJSON(`/api/data/inventory?symbol=${SYMBOL}`)) } catch (e) { setErr(e.message) }
  }, [SYMBOL])

  useEffect(() => {
    getJSON('/api/data/datasets').then(setMeta).catch((e) => setErr(e.message))
    getJSON('/api/data/job').then(setJob).catch(() => {})
    refresh()
  }, [refresh])

  const busy = job && ACTIVE.includes(job.state)
  useEffect(() => {
    if (!busy) return
    const id = setInterval(async () => {
      try {
        const j = await getJSON('/api/data/job')
        setJob(j)
        if (j && !ACTIVE.includes(j.state)) { refresh(); onDataChanged?.() }
      } catch { /* reintenta */ }
    }, 700)
    return () => clearInterval(id)
  }, [busy, refresh, onDataChanged])

  useEffect(() => {
    if (job && lastState.current && ACTIVE.includes(lastState.current) && !ACTIVE.includes(job.state)) refresh()
    lastState.current = job?.state
  }, [job, refresh])

  const startSync = async (kinds) => {
    setErr(null)
    try { setJob(await sendJSON('/api/data/sync', 'POST', { symbol: SYMBOL, start, end, kinds })) } catch (ex) { setErr(ex.message) }
  }
  const action = async (a) => { try { setJob(await sendJSON(`/api/data/job/${a}`)) } catch (ex) { setErr(ex.message) } }
  const importPacks = async () => {
    setErr(null)
    try { setJob(await sendJSON('/api/data/packs/import')) } catch (ex) { setErr(ex.message) }
  }
  const verify = (kind) => sendJSON('/api/data/verify', 'POST', { symbol: SYMBOL, kind })
  const del = async (d) => {
    if (!window.confirm(`¿Borrar todos los datos de «${d.label}»? Se pueden volver a descargar.`)) return
    try { await sendJSON('/api/data/delete', 'POST', { symbol: SYMBOL, kind: d.kind }); refresh(); onDataChanged?.() } catch (ex) { setErr(ex.message) }
  }

  const options = meta ? [
    { kind: 'klines_1m', label: 'Velas 1m de futuros (base de todas las temporalidades)' },
    { kind: 'funding', label: 'Funding rate de futuros' },
    { kind: 'trades_1s', label: 'Velas 1s de futuros (exactas, desde aggTrades) — pesadas: ~100-200 MB por mes de descarga' },
    { kind: 'mark_1m', label: 'Precio de marca 1m de futuros (opcional, para estimar liquidaciones)' },
  ] : []
  const chosen = Object.keys(sel).filter((k) => sel[k] && options.some((o) => o.kind === k))


  return (
    <div className="page">
      <section className="card">
        <h3>Descargar / actualizar datos — {SYMBOL}</h3>
        {SYMBOL !== 'DOGEUSDT' && <p className="small">Para tener toda la historia de esta moneda, pon «Desde» en <button className="link" onClick={() => setStart('2020-01-01')}>2020-01-01</button>: lo que no existe en Binance (antes de que se listara) se salta solo.</p>}
        <p className="muted small">El programa revisa lo que ya tienes y baja <b>solo lo que falta</b>, todo del mercado de <b>futuros</b>. Usa solo datos públicos de Binance: no necesita tu cuenta ni claves de API. Todo queda guardado en tu PC y se puede usar sin internet.</p>
        <p className="muted small">Primero baja los meses completos que ya están <b>preparados en la nube</b> (mucho más rápido, sobre todo las velas de 1 s) y después lo más reciente directo desde Binance. Se puede desactivar en «Configuración».</p>
        <div className="row gap wrap">
          <label>Desde <input type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} /></label>
          <label>Hasta <input type="date" value={end} min={start} max={todayIso()} onChange={(e) => setEnd(e.target.value)} /></label>
        </div>
        <div className="checks">
          {options.map((o) => (
            <label key={o.kind}><input type="checkbox" checked={!!sel[o.kind]} onChange={(e) => setSel({ ...sel, [o.kind]: e.target.checked })} /> {o.label}</label>
          ))}
        </div>
        <button className="btn primary" disabled={busy || !chosen.length} onClick={() => startSync(chosen)}>⬇ Descargar / actualizar datos</button>
        {err && <p className="warn">{err}</p>}
      </section>

      <Progress job={job} onAction={action} />

      <Coins current={SYMBOL} onPick={onPick} version={job?.state} />

      <Packs busy={busy} onImport={importPacks} version={job?.state} />

      <section className="card">
        <div className="row space">
          <h3>Lo que tienes descargado</h3>
          <div className="row gap">
            <span className="muted small">Total en disco: {fmtBytes(inv?.total_bytes)}</span>
            <button className="btn small" onClick={refresh}>↻ Actualizar</button>
          </div>
        </div>
        <p className="muted small">Carpeta: {inv?.data_dir}</p>
        <table className="tbl">
          <thead><tr><th>Datos</th><th>Rangos descargados</th><th>Huecos</th><th>Duplicados</th><th>Filas</th><th>Tamaño</th><th></th></tr></thead>
          <tbody>
            {inv?.datasets.filter((d) => d.market !== 'spot').map((d) => (
              <DatasetRow key={`${SYMBOL}-${d.kind}`} SYMBOL={SYMBOL} d={d} busy={busy} onVerify={verify} onDelete={del} onDownload={(k) => startSync([k])} />
            ))}
          </tbody>
        </table>
      </section>

    </div>
  )
}
