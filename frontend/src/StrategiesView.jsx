import { useCallback, useEffect, useRef, useState } from 'react'
import { createChart, LineStyle } from 'lightweight-charts'
import { getJSON, sendJSON } from './api.js'
import { fmtDur, todayIso } from './format.js'
import { Field, NumInput, Stat } from './BotsView.jsx'
import { EquityCharts, THEME } from './ResultCharts.jsx'
import { SymbolSelect, assetOf, priceFormat, withSymbol } from './symbols.jsx'

const usd = (v, d = 2) => (v == null ? '—' : v.toLocaleString('es-ES', { minimumFractionDigits: d, maximumFractionDigits: d }))
const num = (v, d = 5) => (v == null ? '—' : v.toLocaleString('es-ES', { maximumFractionDigits: d }))
const pct = (v, d = 2) => (v == null ? '—' : `${v >= 0 ? '+' : ''}${v.toLocaleString('es-ES', { maximumFractionDigits: d })} %`)
const utc = (s) => new Date(s * 1000).toISOString().replace('T', ' ').slice(0, 16)
const signCls = (v) => (v > 0 ? 'ok' : v < 0 ? 'neg' : '')
const COLORS = ['#2962ff', '#f0b90b', '#e040fb', '#00bcd4', '#ff9800', '#8bc34a', '#f06292', '#9575cd']
const GROUP_HELP = {
  long_entry: 'Si se cumple al cierre de una vela, compra (long) en la apertura de la siguiente.',
  long_exit: 'Cierra el long en la apertura siguiente. Vacío: el long solo sale por SL/TP/trailing o por una entrada short.',
  short_entry: 'Si se cumple al cierre de una vela, vende (short) en la apertura de la siguiente.',
  short_exit: 'Cierra el short en la apertura siguiente. Vacío: solo sale por SL/TP/trailing o por una entrada long.',
  long_add: 'Con un long abierto: si se cumple al cierre, compra más en la apertura siguiente (precio promedio).',
  short_add: 'Con un short abierto: si se cumple al cierre, vende más en la apertura siguiente (precio promedio).',
}
const EMPTY_GROUP = { logic: 'y', conds: [] }
const ADD_GROUPS = ['long_add', 'short_add']
const DIST_LABEL = { no: 'No usar', pct: '%', puntos: 'Puntos', atr: '× ATR' }
const DIST_HINT = { pct: '% del precio de entrada.', puntos: 'Distancia en precio (USDT por moneda).', atr: 'Múltiplos del ATR de la vela de la señal.' }

// --- valores de una condición ----------------------------------------------------------------------
function operandKey(op) {
  if (!op) return 'num'
  if (op.kind === 'ind') return `ind:${op.ind}:${op.line}`
  if (op.kind === 'price') return `price:${op.field}`
  return 'num'
}

function OperandPicker({ value, onChange, cat, indicators, allowNum = true }) {
  const key = operandKey(value)
  const pick = (k) => {
    if (k === 'num') onChange({ kind: 'num', value: value?.kind === 'num' ? value.value : 0 })
    else if (k.startsWith('price:')) onChange({ kind: 'price', field: k.slice(6) })
    else { const [, ind, line] = k.split(':'); onChange({ kind: 'ind', ind, line }) }
  }
  return (
    <span className="operand">
      <select value={key} onChange={(e) => pick(e.target.value)}>
        {allowNum && <option value="num">Número…</option>}
        <optgroup label="Indicadores">
          {indicators.map((ind) => cat.indicators[ind.type].lines.map(([l, label]) => (
            <option key={`${ind.id}:${l}`} value={`ind:${ind.id}:${l}`}>{ind.id}{ind.tf ? ` (${ind.tf})` : ''} · {label}</option>
          )))}
        </optgroup>
        <optgroup label="Precio">
          {Object.entries(cat.price_fields).map(([k, label]) => <option key={k} value={`price:${k}`}>{label}</option>)}
        </optgroup>
      </select>
      {key === 'num' && <input type="number" step="any" className="num-in" value={value?.value ?? ''}
        onChange={(e) => onChange({ kind: 'num', value: e.target.value === '' ? '' : Number(e.target.value) })} />}
    </span>
  )
}

function RuleGroup({ name, grp, set, cat, indicators, disabled }) {
  const conds = grp.conds
  const setCond = (i, c) => set({ ...grp, conds: conds.map((x, j) => (j === i ? c : x)) })
  const firstInd = indicators[0]
  const blank = () => ({
    left: firstInd ? { kind: 'ind', ind: firstInd.id, line: cat.indicators[firstInd.type].lines[0][0] } : { kind: 'price', field: 'close' },
    op: 'mayor', right: { kind: 'num', value: 0 },
  })
  return (
    <div className={`rule-group ${disabled ? 'off' : ''}`}>
      <div className="row space wrap">
        <b>{cat.groups[name]}</b>
        {conds.length > 1 && (
          <select value={grp.logic} onChange={(e) => set({ ...grp, logic: e.target.value })}>
            <option value="y">Se cumplen TODAS (Y)</option>
            <option value="o">Se cumple ALGUNA (O)</option>
          </select>
        )}
      </div>
      <small className="muted">{disabled ? 'No se usa con la dirección elegida.' : GROUP_HELP[name]}</small>
      {conds.map((c, i) => (
        <div key={i} className="cond">
          {i > 0 && <span className="logic-tag">{grp.logic === 'y' ? 'Y' : 'O'}</span>}
          <OperandPicker value={c.left} onChange={(v) => setCond(i, { ...c, left: v })} cat={cat} indicators={indicators} allowNum={false} />
          <select value={c.op} onChange={(e) => setCond(i, { ...c, op: e.target.value, right2: e.target.value === 'entre' ? (c.right2 ?? { kind: 'num', value: 0 }) : undefined })}>
            {Object.entries(cat.operators).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
          <OperandPicker value={c.right} onChange={(v) => setCond(i, { ...c, right: v })} cat={cat} indicators={indicators} />
          {c.op === 'entre' && <><span className="muted">y</span><OperandPicker value={c.right2} onChange={(v) => setCond(i, { ...c, right2: v })} cat={cat} indicators={indicators} /></>}
          <button className="link neg" title="Quitar condición" onClick={() => set({ ...grp, conds: conds.filter((_, j) => j !== i) })}>✕</button>
        </div>
      ))}
      {conds.length < cat.max_conditions && <button className="btn small" onClick={() => set({ ...grp, conds: [...conds, blank()] })}>＋ Condición</button>}
    </div>
  )
}

function IndicatorCard({ ind, set, remove, cat, tf }) {
  const spec = cat.indicators[ind.type]
  const changeType = (type) => {
    const params = {}
    cat.indicators[type].params.forEach((p) => { params[p.key] = p.default })
    set({ ...ind, type, params })
  }
  return (
    <div className="ind-card">
      <div className="row space">
        <span className="ind-id">{ind.id}</span>
        <select value={ind.type} onChange={(e) => changeType(e.target.value)}>
          {Object.entries(cat.indicators).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
        </select>
        <button className="link neg" title="Quitar indicador" onClick={remove}>✕</button>
      </div>
      <div className="ind-params">
        <label className="small" title="Por ejemplo: estrategia en 1m que solo compra si la tendencia del diario es alcista. Cada vela ve el valor de la última vela mayor ya cerrada.">
          Temporalidad
          <select value={ind.tf ?? ''} onChange={(e) => { const v = { ...ind }; if (e.target.value) v.tf = e.target.value; else delete v.tf; set(v) }}>
            <option value="">La de la estrategia ({tf})</option>
            {cat.timeframes.slice(cat.timeframes.indexOf(tf) + 1).map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
        {spec.params.map((p) => (
          <label key={p.key} className="small">
            {p.label}
            {p.kind === 'source' ? (
              <select value={ind.params[p.key] ?? p.default} onChange={(e) => set({ ...ind, params: { ...ind.params, [p.key]: e.target.value } })}>
                {cat.sources.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            ) : p.kind === 'select' ? (
              <select value={ind.params[p.key] ?? p.default} onChange={(e) => set({ ...ind, params: { ...ind.params, [p.key]: e.target.value } })}>
                {p.options.map(([k, lab]) => <option key={k} value={k}>{lab}</option>)}
              </select>
            ) : (
              <input type="number" step={p.kind === 'int' ? 1 : 'any'} min={p.min} max={p.max} value={ind.params[p.key] ?? p.default}
                onChange={(e) => set({ ...ind, params: { ...ind.params, [p.key]: e.target.value === '' ? '' : Number(e.target.value) } })} />
            )}
          </label>
        ))}
      </div>
    </div>
  )
}

function DistField({ label, mode, value, onMode, onValue, hint }) {
  return (
    <Field label={label} hint={[hint, DIST_HINT[mode]].filter(Boolean).join(' ')}>
      <div className="row gap">
        <select value={mode} onChange={(e) => onMode(e.target.value)}>
          {Object.entries(DIST_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        {mode !== 'no' && <NumInput value={value} onChange={onValue} />}
      </div>
    </Field>
  )
}

// --- recompras: tabla ------------------------------------------------------------------------------
function entryMargin(cfg) {
  if (cfg.size_mode === 'usdt') return Number(cfg.size_value) || 0
  if (cfg.size_mode === 'pct') return (Number(cfg.capital) || 0) * (Number(cfg.size_value) || 0) / 100
  return null // cantidad fija de DOGE: depende del precio
}

// Precio promedio y liquidación (margen aislado, sin comisiones) después de cada compra, con el precio de
// entrada = 100 %: así se ve a qué % de la entrada queda cada cosa.
function dcaPlan(cfg, side) {
  const lev = Number(cfg.leverage) || 1
  const mmr = (Number(cfg.mmr_pct) || 0) / 100
  const m0 = entryMargin(cfg)
  if (m0 == null) return null
  const rows = []
  let M = 0, Q = 0
  const pctMode = cfg.dca_margin_mode === 'pct'
  const cap = Number(cfg.capital) || 0
  const buys = [{ margin: m0, dist_pct: 0 }, ...(cfg.dca_steps ?? [])]
  buys.forEach((b, k) => {
    const price = 1 - side * (Number(b.dist_pct) || 0) / 100
    const m = k > 0 && pctMode ? cap * (Number(b.margin) || 0) / 100 : Number(b.margin) || 0
    M += m
    Q += m * lev / price
    const avg = M * lev / Q
    const liq = side > 0 ? (Q * avg - M) / (Q * (1 - mmr)) : (M + Q * avg) / (Q * (1 + mmr))
    rows.push({ k, price, margin: m, total: M, avg, liq: side > 0 ? Math.max(liq, 0) : liq })
  })
  rows.forEach((r, k) => {
    const next = rows[k + 1]
    r.liqBeforeNext = next && (side > 0 ? r.liq >= next.price : r.liq <= next.price)
  })
  return rows
}

const pctOf = (x) => `${x >= 1 ? '+' : ''}${num((x - 1) * 100, 2)} %`

function DcaEditor({ cfg, set }) {
  const steps = cfg.dca_steps ?? []
  const legacy = !steps.length && (cfg.dca_max ?? 0) > 0
  const setSteps = (v) => set({ ...cfg, dca_steps: v, dca_max: 0 })
  const setStep = (k, key, v) => setSteps(steps.map((st, j) => (j === k ? { ...st, [key]: v } : st)))
  const m0 = entryMargin(cfg)
  const add = () => {
    const last = steps[steps.length - 1]
    const pct = cfg.dca_margin_mode === 'pct'
    const cap = (m) => (pct ? Math.min(100, m) : m)
    setSteps([...steps, last
      ? { margin: cap(Math.round(last.margin * 2 * 100) / 100), dist_pct: Math.min(95, Math.round((last.dist_pct + 5) * 100) / 100) }
      : { margin: pct ? 10 : m0 ?? 10, dist_pct: 5 }])
  }
  const fromLegacy = () => {
    const base = m0 ?? 10
    const out = []
    for (let k = 0; k < cfg.dca_max; k++) {
      out.push({ margin: Math.round(base * (cfg.dca_size_pct ?? 100) / 100 * (cfg.dca_mult ?? 1) ** k * 100) / 100,
        dist_pct: Math.round((1 - (1 - (cfg.dca_min_dist_pct || 1) / 100) ** (k + 1)) * 10000) / 100 })
    }
    setSteps(out)
  }
  const side = cfg.direction === 'short' ? -1 : 1
  const plan = dcaPlan(cfg, side)
  const total = plan ? plan[plan.length - 1].total : null
  const pctMode = cfg.dca_margin_mode === 'pct'
  const order = cfg.dca_order ?? 'limite'
  const last = plan?.[plan.length - 1]
  const cover = last ? (last.liq > 0 ? Math.abs(1 - last.liq) * 100 : null) : null
  const setMarginMode = (mode) => {
    if (mode === (cfg.dca_margin_mode ?? 'usdt')) return
    const cap = Number(cfg.capital) || 1
    const conv = (m) => Math.round((mode === 'pct' ? Math.min(100, m / cap * 100) : m * cap / 100) * 100) / 100
    set({ ...cfg, dca_margin_mode: mode, dca_steps: steps.map((st) => ({ ...st, margin: conv(Number(st.margin) || 0) })) })
  }
  return (
    <div className="dca">
      <p className="muted small">Cada fila es una recompra: cuánto <b>margen</b> pone y a qué <b>% por debajo del precio de la
        primera entrada</b> se activa{cfg.direction === 'short' ? ' (en short: por encima)' : ''}. Van en orden: la 2 solo después de la 1.
        Con cada recompra, el SL, el TP y el break-even pasan a calcularse desde el <b>precio promedio</b>.</p>
      {!legacy && (
        <div className="form-grid">
          <Field label="Tipo de orden de las recompras">
            <select value={order} onChange={(e) => set({ ...cfg, dca_order: e.target.value })}>
              <option value="limite">Orden límite (recomendado)</option>
              <option value="cierre">A mercado al cierre de la vela</option>
            </select>
          </Field>
          <Field label="Margen de cada recompra en">
            <select value={cfg.dca_margin_mode ?? 'usdt'} onChange={(e) => setMarginMode(e.target.value)}>
              <option value="usdt">USDT fijos</option>
              <option value="pct">% del capital</option>
            </select>
          </Field>
        </div>
      )}
      {!legacy && (
        <p className="muted small">{order === 'limite'
          ? <>Como en Binance: al abrir la operación quedan puestas las órdenes límite de compra a cada distancia. Se llenan <b>dentro de
            la vela</b>, justo a su precio y con comisión maker, aunque el precio pase muy rápido (por ejemplo, en un desplome).</>
          : <>La distancia se revisa al cierre de cada vela y se compra a mercado en la apertura de la siguiente. En una caída muy rápida
            la recompra puede llegar tarde.</>}
          {pctMode && <> El margen en % es del capital que tenías al abrir la operación.</>}</p>
      )}
      {legacy && (
        <p className="warn small">Esta estrategia usa el modo anterior de recompras (multiplicador y distancia desde la última compra).
          <button className="btn small" onClick={fromLegacy}>Pasar a la tabla</button></p>
      )}
      {(steps.length > 0 || !legacy) && (
        <table className="tbl dca-tbl">
          <thead>
            <tr><th>Compra</th><th>Margen ({pctMode ? '% del capital' : 'USDT'})</th><th>Se activa a</th><th>Margen total</th>
              <th>Precio promedio</th><th>Liquidación (×{num(Number(cfg.leverage) || 1, 2)})</th><th></th></tr>
          </thead>
          <tbody>
            <tr className="muted">
              <td>Entrada</td>
              <td>{m0 == null ? 'cantidad fija' : pctMode && cfg.size_mode === 'pct' ? `${num(Number(cfg.size_value) || 0, 2)} % (${usd(m0)})` : usd(m0)}</td>
              <td>0 % (precio de entrada)</td>
              <td>{plan ? usd(plan[0].total) : '—'}</td>
              <td>{plan ? pctOf(plan[0].avg) : '—'}</td>
              <td className={plan?.[0].liqBeforeNext ? 'neg' : ''}>{plan ? (plan[0].liq > 0 ? pctOf(plan[0].liq) : 'no se liquida') : '—'}</td>
              <td></td>
            </tr>
            {steps.map((st, k) => {
              const r = plan?.[k + 1]
              return (
                <tr key={k}>
                  <td>Recompra {k + 1}</td>
                  <td><NumInput value={st.margin} onChange={(v) => setStep(k, 'margin', v)} /></td>
                  <td><span className="row gap">{side > 0 ? '−' : '+'}<NumInput value={st.dist_pct} onChange={(v) => setStep(k, 'dist_pct', v)} />%</span></td>
                  <td>{r ? usd(r.total) : '—'}</td>
                  <td>{r ? pctOf(r.avg) : '—'}</td>
                  <td className={r?.liqBeforeNext ? 'neg' : ''}>{r ? (r.liq > 0 ? pctOf(r.liq) : 'no se liquida') : '—'}</td>
                  <td><button className="btn small danger" title="Quitar esta recompra" onClick={() => setSteps(steps.filter((_, j) => j !== k))}>✕</button></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      {!legacy && <button className="btn small" disabled={steps.length >= 20} onClick={add}>＋ Recompra</button>}
      {plan && steps.length > 0 && (
        <div className="small dca-notes">
          <p className={`dca-cover ${cover != null && cover < 80 ? 'warn' : ''}`}>
            {cover == null
              ? <>Con todas las recompras <b>no se liquida</b> aunque el precio caiga casi a cero.</>
              : <>Con todas las recompras hechas, aguanta {side > 0 ? 'una caída' : 'una subida'} de hasta <b>{num(cover, 1)} %</b> desde la
                primera entrada antes de liquidarse.{cover < 80 && <> El 10 de octubre de 2025 DOGE y otras monedas cayeron más del 60 % en minutos.</>}</>}
          </p>
          {plan.some((r) => r.liqBeforeNext) && (
            <p className="warn">⚠ En rojo: con ese apalancamiento la posición <b>se liquida antes de llegar a la recompra siguiente</b>.
              Baja el apalancamiento, acerca la recompra o ponle más margen a las anteriores.</p>
          )}
          {total > cfg.capital && <p className="warn">⚠ Con todas las recompras usarías {usd(total)} USDT de margen y el capital es {usd(cfg.capital)}:
            las últimas se harán con lo que quede libre.</p>}
          <p className="muted">Promedio y liquidación en % respecto al precio de la primera entrada, suponiendo que cada recompra se llena
            justo a su distancia (sin comisiones). Por ejemplo, con entrada a 0,10000: la recompra 1 se activaría a
            {' '}{num(0.1 * (1 - side * steps[0].dist_pct / 100), 5)}.</p>
        </div>
      )}
    </div>
  )
}

function Editor({ cfg, set, cat }) {
  const f = (k) => (v) => set({ ...cfg, [k]: v })
  const A = assetOf(cfg.symbol)
  const inds = cfg.indicators
  const nextId = () => { for (let i = 1; ; i++) if (!inds.some((x) => x.id === `i${i}`)) return `i${i}` }
  const addInd = () => set({ ...cfg, indicators: [...inds, { id: nextId(), type: 'rsi', params: { length: 14, source: 'close' } }] })
  const setInd = (i, v) => set({ ...cfg, indicators: inds.map((x, j) => (j === i ? v : x)) })
  const removeInd = (i) => {
    const id = inds[i].id
    const uses = (op) => op?.kind === 'ind' && op.ind === id
    const rules = {}
    for (const [g, grp] of Object.entries(cfg.rules)) rules[g] = { ...grp, conds: grp.conds.filter((c) => !uses(c.left) && !uses(c.right) && !uses(c.right2)) }
    set({ ...cfg, indicators: inds.filter((_, j) => j !== i), rules })
  }
  const setGroup = (g) => (v) => set({ ...cfg, rules: { ...cfg.rules, [g]: v } })
  const usesAtr = [cfg.sl_mode, cfg.tp_mode, cfg.trail_mode, cfg.be_mode].includes('atr')
  return (
    <div className="editor">
      <div className="form-grid">
        <Field label="Nombre de la estrategia"><input type="text" value={cfg.name} onChange={(e) => f('name')(e.target.value)} /></Field>
        <Field label="Moneda" hint="Al cambiarla se ponen el tick, el paso de cantidad, la orden mínima y el margen de mantenimiento de esa moneda.">
          <SymbolSelect value={cfg.symbol} onChange={(s, list) => set(withSymbol(cfg, s, list))} />
        </Field>
        <Field label="Desde (UTC)"><input type="date" value={cfg.start} max={todayIso()} onChange={(e) => f('start')(e.target.value)} /></Field>
        <Field label="Hasta (incluido)"><input type="date" value={cfg.end} max={todayIso()} onChange={(e) => f('end')(e.target.value)} /></Field>
        <Field label="Temporalidad de las señales">
          <select value={cfg.timeframe} onChange={(e) => { const v = e.target.value; const ix = cat.timeframes.indexOf(v); set({ ...cfg, timeframe: v, indicators: inds.map((x) => { if (!x.tf || cat.timeframes.indexOf(x.tf) > ix) return x; const { tf: _drop, ...rest } = x; return rest }) }) }}>
            {cat.timeframes.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </Field>
        <Field label="Operar">
          <select value={cfg.direction} onChange={(e) => f('direction')(e.target.value)}>
            <option value="ambos">Long y short</option>
            <option value="long">Solo long</option>
            <option value="short">Solo short</option>
          </select>
        </Field>
      </div>

      <h4>Indicadores ({inds.length} de {cat.max_indicators})</h4>
      <div className="ind-list">
        {inds.map((ind, i) => <IndicatorCard key={ind.id} ind={ind} cat={cat} tf={cfg.timeframe} set={(v) => setInd(i, v)} remove={() => removeInd(i)} />)}
        {inds.length < cat.max_indicators && <button className="btn small" onClick={addInd}>＋ Indicador</button>}
      </div>

      <h4>Reglas</h4>
      <p className="muted small">Las condiciones se revisan al cierre de cada vela y la orden se ejecuta en la apertura de la vela siguiente (a mercado).</p>
      <div className="rules-grid">
        {Object.keys(cat.groups).filter((g) => !ADD_GROUPS.includes(g)).map((g) => (
          <RuleGroup key={g} name={g} grp={cfg.rules[g] ?? EMPTY_GROUP} set={setGroup(g)} cat={cat} indicators={inds}
            disabled={(cfg.direction === 'long' && g.startsWith('short')) || (cfg.direction === 'short' && g.startsWith('long'))} />
        ))}
      </div>

      <h4>Recompras (DCA)</h4>
      <DcaEditor cfg={cfg} set={set} />
      {((cfg.dca_steps?.length > 0 && (cfg.dca_order ?? 'limite') === 'cierre') || (!(cfg.dca_steps?.length) && (cfg.dca_max ?? 0) > 0)) && (
        <>
          <p className="muted small">Regla extra para recomprar (opcional). Si la dejas vacía, la recompra se hace solo al llegar a su
            distancia. Si pones condiciones (por ejemplo «RSI es menor que 15»), además de la distancia se tiene que cumplir la regla.</p>
          <div className="rules-grid">
            {ADD_GROUPS.map((g) => (
              <RuleGroup key={g} name={g} grp={cfg.rules[g] ?? EMPTY_GROUP} set={setGroup(g)} cat={cat} indicators={inds}
                disabled={(cfg.direction === 'long' && g.startsWith('short')) || (cfg.direction === 'short' && g.startsWith('long'))} />
            ))}
          </div>
        </>
      )}

      <h4>Capital y riesgo</h4>
      <div className="form-grid">
        <Field label="Capital inicial (USDT)"><NumInput value={cfg.capital} onChange={f('capital')} /></Field>
        <Field label="Apalancamiento (x)" hint="Margen aislado: si se liquida, se pierde el margen de esa operación."><NumInput value={cfg.leverage} onChange={f('leverage')} /></Field>
        <Field label="Tamaño de cada operación" hint={{ pct: 'Margen = este % del capital del momento (× apalancamiento = tamaño).', usdt: 'Margen fijo en USDT por operación.', doge: `Cantidad fija de ${A} por operación.` }[cfg.size_mode]}>
          <div className="row gap">
            <select value={cfg.size_mode} onChange={(e) => f('size_mode')(e.target.value)}>
              <option value="pct">% capital</option>
              <option value="usdt">USDT</option>
              <option value="doge">{A}</option>
            </select>
            <NumInput value={cfg.size_value} onChange={f('size_value')} />
          </div>
        </Field>
        <DistField label="Stop loss" mode={cfg.sl_mode} value={cfg.sl_value} onMode={f('sl_mode')} onValue={f('sl_value')} hint="Orden stop a mercado (taker)." />
        <DistField label="Take profit" mode={cfg.tp_mode} value={cfg.tp_value} onMode={f('tp_mode')} onValue={f('tp_value')} />
        <DistField label="Trailing stop" mode={cfg.trail_mode} value={cfg.trail_value} onMode={f('trail_mode')} onValue={f('trail_value')} hint="Sigue al mejor precio desde la entrada a esta distancia." />
        <DistField label="Stop a break-even" mode={cfg.be_mode ?? 'no'} value={cfg.be_value ?? 1} onMode={f('be_mode')} onValue={f('be_value')}
          hint="Cuando la operación va ganando esta distancia, el stop pasa al precio de entrada + comisiones: ya no puede terminar en pérdida." />
        {usesAtr && <Field label="Periodo del ATR" hint="ATR de la vela de la señal."><NumInput value={cfg.atr_length} step="1" onChange={f('atr_length')} /></Field>}
      </div>

      <details className="advanced">
        <summary>Avanzado: comisiones, llenado y datos</summary>
        <div className="form-grid">
          <Field label="Comisión maker (%)" hint="Take profit como orden límite."><NumInput value={cfg.fee_maker_pct} onChange={f('fee_maker_pct')} /></Field>
          <Field label="Comisión taker (%)" hint="Entradas, salidas por señal, stops y liquidaciones."><NumInput value={cfg.fee_taker_pct} onChange={f('fee_taker_pct')} /></Field>
          <Field label="Deslizamiento a mercado (%)"><NumInput value={cfg.slippage_pct} onChange={f('slippage_pct')} /></Field>
          <Field label="Take profit como">
            <select value={cfg.tp_limit ? '1' : '0'} onChange={(e) => f('tp_limit')(e.target.value === '1')}>
              <option value="1">Orden límite (maker, sin deslizamiento)</option>
              <option value="0">Orden a mercado (taker)</option>
            </select>
          </Field>
          {cfg.tp_limit && (
            <Field label="El TP límite se llena">
              <select value={cfg.tp_fill} onChange={(e) => f('tp_fill')(e.target.value)}>
                <option value="cruce">Conservador: el precio lo pasa 1 tick</option>
                <option value="toque">Optimista: basta con tocarlo</option>
              </select>
            </Field>
          )}
          <Field label="Funding">
            <select value={cfg.funding ? '1' : '0'} onChange={(e) => f('funding')(e.target.value === '1')}>
              <option value="1">Cobrar/pagar funding</option>
              <option value="0">Ignorar el funding</option>
            </select>
          </Field>
          <Field label="Margen de mantenimiento (%)"><NumInput value={cfg.mmr_pct} onChange={f('mmr_pct')} /></Field>
          <Field label="Dentro de cada vela" hint="Con 1 s el SL/TP se resuelve con el orden real de los precios. Sin 1 s es más rápido pero menos preciso.">
            <select value={cfg.use_1s ? '1' : '0'} onChange={(e) => f('use_1s')(e.target.value === '1')}>
              <option value="1">Usar velas de 1 s cuando existan</option>
              <option value="0">Usar solo velas de 1 m</option>
            </select>
          </Field>
          <Field label="Al final de la prueba">
            <select value={cfg.close_at_end ? '1' : '0'} onChange={(e) => f('close_at_end')(e.target.value === '1')}>
              <option value="1">Cerrar la posición a mercado</option>
              <option value="0">Dejarla abierta (cuenta como no realizada)</option>
            </select>
          </Field>
          <Field label="Tick (mínimo cambio de precio)"><NumInput value={cfg.tick} onChange={f('tick')} /></Field>
          <Field label={`Paso de cantidad (${A})`}><NumInput value={cfg.qty_step} onChange={f('qty_step')} /></Field>
        </div>
      </details>
    </div>
  )
}

// --- resultados --------------------------------------------------------------------------------------
function Summary({ r }) {
  const s = r.summary
  const a = s.all
  const vs = s.pnl - s.buy_hold_pnl
  return (
    <>
      <div className={`verdict ${s.profitable ? 'good' : 'bad'}`}>
        {s.profitable ? '✔ Rentable' : '✖ No rentable'}
        <span> · {pct(s.pnl_pct)} ({usd(s.pnl)} USDT) en {num(s.days, 1)} días · {num(a.trades, 0)} operaciones</span>
      </div>
      <div className="stats-grid">
        <Stat label="Beneficio neto" value={`${usd(s.pnl)} USDT`} cls={signCls(s.pnl)} sub={pct(s.pnl_pct)} />
        <Stat label="Operaciones" value={num(a.trades, 0)} sub={`${num(a.wins, 0)} ganadoras · ${num(a.losses, 0)} perdedoras`} />
        <Stat label="Porcentaje de aciertos" value={a.win_rate == null ? '—' : `${num(a.win_rate, 1)} %`} />
        <Stat label="Factor de beneficio" value={a.profit_factor == null ? (a.gross_profit > 0 ? '∞' : '—') : num(a.profit_factor, 3)} sub="ganancias brutas ÷ pérdidas brutas" />
        <Stat label="Drawdown máximo" value={`${num(s.max_dd_pct, 2)} %`} cls="neg" sub={`${usd(s.max_dd)} USDT (dentro de la vela)`} />
        {s.worst_adverse_pct != null && (
          <Stat label="Peor caída en contra de una operación" value={`${num(s.worst_adverse_pct, 2)} %`} cls="neg"
            sub={`operación #${s.worst_adverse_trade} · aguanta sin liquidarse hasta ×${s.safe_leverage} de apalancamiento`} />
        )}
        {(s.rebuys > 0 || s.rebuys_skipped > 0) && (
          <Stat label="Recompras" value={`${num(s.rebuys, 0)} en ${num(s.trades_with_rebuys, 0)} operaciones`}
            sub={`máximo ${s.max_rebuys} en una operación · margen máximo usado ${usd(s.max_margin)} USDT`} />
        )}
        {s.dca_cover_pct != null && (
          <Stat label="Las recompras aguantan" value={s.dca_cover_pct >= 99.99 ? 'sin liquidación' : `−${num(s.dca_cover_pct, 1)} %`}
            cls={s.dca_cover_pct < 80 ? 'neg' : ''} sub="caída desde la primera entrada, con todas las recompras hechas" />
        )}
        <Stat label="Operación promedio" value={`${usd(a.avg_trade)} USDT`} cls={signCls(a.avg_trade)} />
        <Stat label="Ganancia prom. / pérdida prom." value={`${usd(a.avg_win)} / ${usd(a.avg_loss)}`} sub={a.win_loss_ratio == null ? null : `relación ${num(a.win_loss_ratio, 2)}`} />
        <Stat label="Mayor ganancia / mayor pérdida" value={`${usd(a.largest_win)} / ${usd(a.largest_loss)}`} />
        <Stat label="Ratio de Sharpe" value={num(s.sharpe, 3)} sub={`Sortino ${num(s.sortino, 3)} · mensual`} />
        <Stat label="Comprar y mantener" value={pct(s.buy_hold_pct)} cls={signCls(s.buy_hold_pct)}
          sub={`la estrategia ${vs >= 0 ? 'le gana' : 'pierde'} por ${usd(Math.abs(vs))} USDT`} />
        <Stat label="Capital final" value={`${usd(s.final)} USDT`} sub={`inicial ${usd(s.initial)}`} />
        <Stat label="Comisiones · funding" value={`−${usd(s.fees)} · ${usd(s.funding)}`} sub="USDT" />
        <Stat label="Tiempo en el mercado" value={`${num(s.time_in_market_pct, 1)} %`} sub={a.avg_bars == null ? null : `${num(a.avg_bars, 1)} velas por operación`} />
        <Stat label="Rendimiento anual (simple)" value={pct(s.apr_pct, 1)} cls={signCls(s.apr_pct)} />
        <Stat label="Datos usados" value={`${num(s.bars, 0)} velas de ${r.config.timeframe}`}
          sub={`dentro de la vela: ${num(s.days_1s, 0)} días en 1 s · ${num(s.days_1m, 0)} en 1 m · ${num(s.elapsed_s, 1)} s`} />
      </div>
      {Object.keys(s.exit_reasons).length > 0 && (
        <p className="small muted">Salidas: {Object.entries(s.exit_reasons).map(([k, v]) => `${k} ${v}`).join(' · ')}</p>
      )}
      {s.open_at_end && (
        <p className="small muted">Al final había un {s.open_at_end.side} abierto ({num(s.open_at_end.qty, 3)} {assetOf(r.config.symbol)}, no realizado {usd(s.open_at_end.unrealized)} USDT){s.closed_at_end ? ': se cerró a mercado.' : '.'}</p>
      )}
      {r.warnings.length > 0 && <ul className="warn small">{r.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
      <SideTable s={s} />
    </>
  )
}

function SideTable({ s }) {
  const rows = [
    ['Beneficio neto (USDT)', (x) => usd(x.net), (x) => signCls(x.net)],
    ['Operaciones', (x) => num(x.trades, 0)],
    ['Aciertos', (x) => (x.win_rate == null ? '—' : `${num(x.win_rate, 1)} %`)],
    ['Factor de beneficio', (x) => (x.profit_factor == null ? '—' : num(x.profit_factor, 3))],
    ['Ganancias brutas', (x) => usd(x.gross_profit)],
    ['Pérdidas brutas', (x) => usd(x.gross_loss)],
    ['Operación promedio', (x) => usd(x.avg_trade)],
    ['Ganancia promedio', (x) => usd(x.avg_win)],
    ['Pérdida promedio', (x) => usd(x.avg_loss)],
    ['Mayor ganancia', (x) => usd(x.largest_win)],
    ['Mayor pérdida', (x) => usd(x.largest_loss)],
    ['Velas por operación', (x) => num(x.avg_bars, 1)],
    ['Comisiones', (x) => usd(x.fees)],
    ['Funding', (x) => usd(x.funding)],
  ]
  return (
    <table className="tbl small side-tbl">
      <thead><tr><th></th><th>Todas</th><th>Long</th><th>Short</th></tr></thead>
      <tbody>
        {rows.map(([label, fn, cls]) => (
          <tr key={label}><td className="muted">{label}</td>
            {[s.all, s.long, s.short].map((x, i) => <td key={i} className={cls ? cls(x) : ''}>{fn(x)}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

// Velas de la estrategia con sus indicadores y operaciones; se centra en la operación elegida.
const TF_SEC = { '1m': 60, '3m': 180, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '2h': 7200, '4h': 14400, '1D': 86400 }

function TradeChart({ sid, focus, version, tf, symbol }) {
  const box = useRef(null)
  const box2 = useRef(null)
  const [data, setData] = useState(null)
  useEffect(() => {
    // la ventana cubre toda la operación (entrada y salida) con margen a los lados, hasta 5000 velas
    let q = '?limit=600'
    if (focus) {
      const sec = TF_SEC[tf] || 900
      const span = Math.ceil((focus.exit_time - focus.entry_time) / sec)
      const limit = Math.min(5000, Math.max(600, span + 200))
      const center = span + 200 <= 5000 ? Math.round((focus.entry_time + focus.exit_time) / 2) : focus.entry_time + Math.floor(2400 * sec)
      q = `?center=${center}&limit=${limit}`
    }
    getJSON(`/api/strategies/${sid}/chart${q}`).then(setData).catch(() => setData({ available: false }))
  }, [sid, focus?.n, version])

  const osc = data?.available ? data.lines.filter((l) => !l.overlay) : []
  useEffect(() => {
    if (!data?.available) return
    const chart = createChart(box.current, { ...THEME, autoSize: true })
    const series = chart.addCandlestickSeries({
      upColor: '#089981', downColor: '#f23645', borderVisible: false, wickUpColor: '#089981', wickDownColor: '#f23645',
      priceFormat: priceFormat(symbol),
    })
    const T = data.time
    series.setData(T.map((t, i) => ({ time: t, open: data.open[i], high: data.high[i], low: data.low[i], close: data.close[i] })))
    const lineData = (vals) => T.map((t, i) => (vals[i] == null ? { time: t } : { time: t, value: vals[i] }))
    data.lines.forEach((l, k) => {
      if (!l.overlay) return
      const s = chart.addLineSeries({ color: COLORS[k % COLORS.length], lineWidth: 1, priceLineVisible: false, lastValueVisible: false, title: l.label })
      s.setData(lineData(l.values))
    })
    const barOf = (t) => { let j = T.findIndex((x) => x > t); j = j === -1 ? T.length - 1 : Math.max(0, j - 1); return T[j] }
    const marks = []
    for (const tr of data.trades) {
      const sel = focus && tr.n === focus.n
      if (tr.entry_time >= T[0]) marks.push({ time: barOf(tr.entry_time), position: tr.side === 'long' ? 'belowBar' : 'aboveBar',
        color: tr.side === 'long' ? '#089981' : '#f23645', shape: tr.side === 'long' ? 'arrowUp' : 'arrowDown', text: sel ? `#${tr.n} ${tr.side}` : `${tr.n}` })
      if (tr.exit_time <= T[T.length - 1] + 1) marks.push({ time: barOf(tr.exit_time), position: tr.side === 'long' ? 'aboveBar' : 'belowBar',
        color: tr.pnl >= 0 ? '#26a69a' : '#ef5350', shape: 'circle', text: sel ? `${tr.reason} ${usd(tr.pnl)}` : '' })
    }
    marks.sort((a, b) => a.time - b.time)
    series.setMarkers(marks)
    if (focus) {
      series.createPriceLine({ price: focus.entry_price, color: '#2962ff', lineWidth: 1, lineStyle: LineStyle.Dashed, title: `entrada #${focus.n}` })
      series.createPriceLine({ price: focus.exit_price, color: focus.pnl >= 0 ? '#26a69a' : '#ef5350', lineWidth: 1, lineStyle: LineStyle.Dashed, title: 'salida' })
    }
    let c2 = null
    if (osc.length) {
      c2 = createChart(box2.current, { ...THEME, autoSize: true })
      osc.forEach((l) => {
        const k = data.lines.indexOf(l)
        const s = c2.addLineSeries({ color: COLORS[k % COLORS.length], lineWidth: 1, priceLineVisible: false, title: l.label })
        s.setData(lineData(l.values))
      })
      const sync = (to) => (r) => r && to.timeScale().setVisibleLogicalRange(r)
      chart.timeScale().subscribeVisibleLogicalRangeChange(sync(c2))
      c2.timeScale().subscribeVisibleLogicalRangeChange(sync(chart))
    }
    if (focus) {
      const i0 = Math.max(0, T.findIndex((t) => t >= focus.entry_time) - 40)
      let i1 = T.findIndex((t) => t > focus.exit_time)
      i1 = i1 === -1 ? T.length - 1 : Math.min(T.length - 1, i1 + 40)
      chart.timeScale().setVisibleLogicalRange({ from: i0, to: i1 })
    } else chart.timeScale().fitContent()
    return () => { chart.remove(); c2?.remove() }
  }, [data])

  if (data && !data.available) return <p className="muted small">No hay velas para dibujar este periodo.</p>
  return (
    <div>
      <p className="muted small">
        {focus ? `Operación #${focus.n}: ${focus.side} del ${utc(focus.entry_time)} al ${utc(focus.exit_time)} UTC (${focus.reason}).` : 'Últimas velas de la prueba.'}
        {' '}Haz clic en una operación de la lista para verla aquí. Velas de {data?.tf ?? '…'}.
      </p>
      <div ref={box} className="chart-box" />
      {osc.length > 0 && <div ref={box2} className="chart-box short" />}
    </div>
  )
}

function Trades({ sid, total, onPick, picked, symbol }) {
  const [page, setPage] = useState(0)
  const [side, setSide] = useState('')
  const [flagged, setFlagged] = useState(false)
  const [data, setData] = useState(null)
  const [exp, setExp] = useState(null)
  const PER = 100
  useEffect(() => {
    getJSON(`/api/strategies/${sid}/trades?offset=${page * PER}&limit=${PER}${side ? `&side=${side}` : ''}${flagged ? '&flagged=true' : ''}`).then(setData)
  }, [sid, page, side, flagged, total])
  const pages = data ? Math.max(1, Math.ceil(data.total / PER)) : 1
  const doExport = async (what = 'export') => {
    setExp({ busy: true })
    try { setExp({ ok: (await sendJSON(`/api/strategies/${sid}/${what}`)).path }) } catch (e) { setExp({ err: e.message }) }
  }
  return (
    <section className="card">
      <div className="row space wrap">
        <h3>Lista de operaciones ({num(data?.total ?? total, 0)})</h3>
        <div className="row gap">
          <select value={side} onChange={(e) => { setSide(e.target.value); setPage(0) }}>
            <option value="">Long y short</option><option value="long">Solo long</option><option value="short">Solo short</option>
          </select>
          <label className="small"><input type="checkbox" checked={flagged} onChange={(e) => { setFlagged(e.target.checked); setPage(0) }} /> solo marcadas ⚠</label>
          <button className="btn small" onClick={() => doExport()}>⇩ Exportar CSV</button>
          <button className="btn small primary" disabled={exp?.busy} onClick={() => doExport('export-analysis')}
            title="Un .zip con la estrategia, el resultado, la curva de capital, las operaciones con su máximo a favor y en contra, las velas con los indicadores de cada operación y la optimización">
            ⇩ Exportar análisis completo</button>
        </div>
      </div>
      {exp?.ok && <p className="ok small">Guardado en: {exp.ok} <button className="link" onClick={() => sendJSON(`/api/bots/${sid}/open-export-folder`)}>abrir carpeta</button></p>}
      {exp?.err && <p className="warn small">{exp.err}</p>}
      {exp?.busy && <p className="muted small">Preparando el archivo…</p>}
      <table className="tbl small clickable">
        <thead><tr><th>#</th><th>Lado</th><th>Entrada (UTC)</th><th>Precio</th><th>Salida (UTC)</th><th>Precio</th><th>{assetOf(symbol)}</th><th>Resultado</th><th>% margen</th><th>Máx. a favor / en contra</th><th>Velas</th><th>Motivo</th><th>Acumulado</th></tr></thead>
        <tbody>
          {data?.rows.map((r) => (
            <tr key={r.n} className={picked === r.n ? 'picked' : ''} onClick={() => onPick(r)} title={r.notes || 'Ver en el gráfico'}>
              <td className="muted">{r.n}{r.flagged && <span className="warn"> ⚠</span>}</td>
              <td className={r.side === 'long' ? 'ok' : 'neg'}>{r.side}</td>
              <td>{utc(r.entry_time)}</td><td>{num(r.entry_price, 6)}</td>
              <td>{utc(r.exit_time)}</td><td>{num(r.exit_price, 6)}</td>
              <td>{num(r.qty, 3)}</td>
              <td className={signCls(r.pnl)}>{usd(r.pnl)}</td>
              <td className={signCls(r.pnl)}>{pct(r.pnl_pct)}</td>
              <td><span className="ok">{usd(r.runup)}</span> / <span className="neg">{usd(r.drawdown)}</span></td>
              <td>{r.bars}</td><td>{r.reason}{r.adds > 0 && <small className="muted" title={`entrada inicial ${num(r.first_entry_price)}; el precio mostrado es el promedio`}> · {r.adds} recompra{r.adds > 1 ? 's' : ''}</small>}</td>
              <td className={signCls(r.cum_pnl)}>{usd(r.cum_pnl)}</td>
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

// --- pantalla ------------------------------------------------------------------------------------------
// --- optimizador -------------------------------------------------------------------------------------
const nice = (x) => {
  if (!x) return 0
  const p = Math.pow(10, Math.floor(Math.log10(Math.abs(x))) - 1)
  return Math.round(x / p) * p
}
function defaultRange(p) {
  const v = Number(p.value) || 0
  if (p.kind === 'int') {
    const step = Math.max(1, Math.round(v / 4))
    return { from: Math.max(p.min, v - 2 * step), to: Math.min(p.max, v + 2 * step), step }
  }
  if (p.path === 'risk:leverage') return { from: 1, to: Math.max(5, v), step: Math.max(1, Math.round(Math.max(5, v) / 5)) }
  if (!v) return { from: 0, to: 10, step: 5 }
  const step = Math.abs(nice(v / 4)) || 1
  return { from: Math.max(p.min, nice(v - 2 * step)), to: Math.min(p.max, nice(v + 2 * step)), step }
}
function countValues(r, kind) {
  const a = Number(r.from), b = Number(r.to), s = Number(r.step)
  if (!(s > 0) || !(b >= a) || !isFinite(a) || !isFinite(b)) return 0
  const n = Math.floor((b - a) / s + 1e-9) + 1
  if (kind !== 'int') return n
  const set = new Set()
  for (let k = 0; k < Math.min(n, 5000); k++) set.add(Math.round(a + k * s))
  return set.size
}
const fmtVal = (v) => (typeof v === 'number' ? num(v, 6) : String(v))

function Optimizer({ sid, cfg, dirty, job, running, onJob, onOpen, version }) {
  const [info, setInfo] = useState(null)
  const [pick, setPick] = useState({})
  const [objective, setObjective] = useState('ret_dd')
  const [minTrades, setMinTrades] = useState(10)
  const [noLiq, setNoLiq] = useState(true)
  const [split, setSplit] = useState(70)
  const [res, setRes] = useState(null)
  const [err, setErr] = useState(null)
  const [show, setShow] = useState(30)
  const [openForm, setOpenForm] = useState(false)

  useEffect(() => {
    setErr(null)
    getJSON(`/api/strategies/${sid}/optimize/params`).then(setInfo).catch((e) => setErr(e.message))
  }, [sid, version])
  useEffect(() => { setInfo(null); setPick({}); setOpenForm(false) }, [sid])
  useEffect(() => { setRes(null); setShow(30); getJSON(`/api/strategies/${sid}/optimize/result`).then(setRes).catch(() => {}) }, [sid, version])

  if (!info) return <section className="card"><h3>Optimizador</h3><p className="muted small">Cargando…{err && <span className="warn"> {err}</span>}</p></section>
  const chosen = info.params.filter((p) => pick[p.path])
  const counts = chosen.map((p) => countValues(pick[p.path], p.kind))
  const total = counts.length ? counts.reduce((a, b) => a * b, 1) : 0
  const days = Math.max(1, (new Date(cfg.end) - new Date(cfg.start)) / 86400000 + 1)
  const perCombo = 0.15 + days * 0.0003 * (cfg.timeframe === '1m' ? 1 : 0.6)
  const estimate = total * perCombo
  const tooMany = total > info.max_combos || chosen.length > info.max_params
  const toggle = (p) => setPick((s) => { const n = { ...s }; if (n[p.path]) delete n[p.path]; else n[p.path] = defaultRange(p); return n })
  const setR = (path, k, v) => setPick((s) => ({ ...s, [path]: { ...s[path], [k]: v } }))

  const start = async () => {
    setErr(null)
    const spec = {
      params: chosen.map((p) => ({ path: p.path, ...pick[p.path] })),
      objective, min_trades: minTrades, exclude_liquidated: noLiq, split_pct: split,
    }
    try { onJob(await sendJSON(`/api/strategies/${sid}/optimize`, 'POST', { spec })); setOpenForm(false) } catch (e) { setErr(e.message) }
  }
  const apply = async (row) => {
    setErr(null)
    try {
      const s = await sendJSON(`/api/strategies/${sid}/optimize/apply`, 'POST', { values: row.values, as_copy: true })
      onOpen(s.id)
    } catch (e) { setErr(e.message) }
  }
  const optRunning = running && job?.kind === 'optimizacion' && job?.bot_id === sid

  return (
    <section className="card">
      <div className="row space wrap">
        <h3>Optimizador <small className="muted">· prueba todas las combinaciones</small></h3>
        <button className="btn small" onClick={() => setOpenForm(!openForm)}>{openForm ? 'Ocultar' : (res ? 'Nueva optimización' : 'Configurar')}</button>
      </div>
      {openForm && (
        <>
          <p className="muted small">Marca los valores que quieres variar y pon desde / hasta / paso. Se corre la estrategia con cada combinación
            usando velas de 1 minuto dentro de la vela (más rápido que 1 s). El periodo se parte en dos: con la primera parte se buscan
            las mejores combinaciones y con la segunda (datos que el optimizador no vio) se comprueba si siguen funcionando.</p>
          {dirty && <p className="warn small">Tienes cambios sin guardar: el optimizador usa la versión guardada.</p>}
          <table className="tbl opt-params">
            <thead><tr><th></th><th>Valor</th><th>Actual</th><th>Desde</th><th>Hasta</th><th>Paso</th><th>Valores</th></tr></thead>
            <tbody>
              {info.params.map((p) => {
                const r = pick[p.path]
                return (
                  <tr key={p.path} className={r ? 'picked' : ''}>
                    <td><input type="checkbox" checked={!!r} onChange={() => toggle(p)} /></td>
                    <td>{p.label}</td>
                    <td>{fmtVal(p.value)}</td>
                    {r ? (
                      <>
                        {['from', 'to', 'step'].map((k) => (
                          <td key={k}><NumInput value={r[k]} step={p.kind === 'int' ? 1 : 'any'} onChange={(v) => setR(p.path, k, v)} /></td>
                        ))}
                        <td>{num(countValues(r, p.kind), 0)}</td>
                      </>
                    ) : <td colSpan={4} className="muted small">—</td>}
                  </tr>
                )
              })}
            </tbody>
          </table>
          <div className="form-grid opt-opts">
            <Field label="Qué buscar">
              <select value={objective} onChange={(e) => setObjective(e.target.value)}>
                {Object.entries(info.objectives).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
              </select>
            </Field>
            <Field label="Mínimo de operaciones" hint="Descarta combinaciones con muy pocas operaciones (pura suerte).">
              <NumInput value={minTrades} step={1} onChange={setMinTrades} />
            </Field>
            <Field label="Parte para buscar (%)" hint="El resto es la comprobación con datos no vistos. 0 = sin comprobación.">
              <NumInput value={split} step={5} onChange={setSplit} />
            </Field>
            <label className="field check"><span><input type="checkbox" checked={noLiq} onChange={(e) => setNoLiq(e.target.checked)} /> Descartar las que se liquidan alguna vez</span></label>
          </div>
          <div className="row gap actions-row wrap">
            <button className="btn primary" disabled={running || !total || tooMany} onClick={start}>⚙ Optimizar</button>
            <span className={tooMany ? 'warn' : 'muted'}>
              {chosen.length === 0 ? 'Marca al menos un valor.'
                : `${num(total, 0)} combinaciones${tooMany ? ` (máximo ${info.max_combos}, hasta ${info.max_params} valores)` : ` · tiempo aproximado ${fmtDur(estimate)}`}`}
            </span>
            {err && <span className="warn">{err}</span>}
          </div>
        </>
      )}
      {!openForm && err && <p className="warn">{err}</p>}
      {res && !optRunning && <OptResults res={res} show={show} setShow={setShow} apply={apply} />}
      {!res && !openForm && <p className="muted small">Todavía no has optimizado esta estrategia. Pulsa «Configurar».</p>}
    </section>
  )
}

function OptResults({ res, show, setShow, apply }) {
  const rows = res.rows.slice(0, show)
  const best = res.rows.find((r) => r.valid)
  return (
    <>
      <p className="small">
        <b>{num(res.combos, 0)}</b> combinaciones probadas en {fmtDur(res.elapsed_s)} · <b>{num(res.valid, 0)}</b> válidas ·
        ordenadas por «{res.objective_label}» · búsqueda {res.train.start} → {res.train.end}
        {res.test && <> · comprobación {res.test.start} → {res.test.end}</>}
      </p>
      {!best && <p className="warn small">Ninguna combinación cumplió las condiciones (mínimo {res.min_trades} operaciones{res.exclude_liquidated ? ', sin liquidaciones' : ''}).</p>}
      <div className="opt-scroll">
        <table className="tbl opt-res">
          <thead>
            <tr>
              <th rowSpan={2}>#</th>
              {res.params.map((p) => <th key={p.path} rowSpan={2}>{p.label}</th>)}
              <th colSpan={6} className="grp">Búsqueda</th>
              {res.test && <th colSpan={4} className="grp">Comprobación (no vista)</th>}
              <th rowSpan={2}></th>
            </tr>
            <tr>
              <th>Ganancia</th><th>Drawdown</th><th>Oper.</th><th>Aciertos</th><th>Peor caída</th><th>Apal. seguro</th>
              {res.test && <><th>Ganancia</th><th>Drawdown</th><th>Oper.</th><th>Aciertos</th></>}
            </tr>
          </thead>
          <tbody>
            <tr className="base-row">
              <td>actual</td>
              {res.base_values.map((v, i) => <td key={i}>{fmtVal(v)}</td>)}
              <td colSpan={6 + (res.test ? 4 : 0) + 1} className="muted small">valores con los que está guardada la estrategia</td>
            </tr>
            {rows.map((r, i) => (
              <tr key={i} className={r.valid ? '' : 'invalid'}>
                <td>{i + 1}</td>
                {r.values.map((v, k) => <td key={k}><b>{fmtVal(v)}</b></td>)}
                <td className={signCls(r.train.pnl_pct)}>{pct(r.train.pnl_pct, 1)}</td>
                <td className="neg">{num(r.train.max_dd_pct, 1)} %</td>
                <td>{num(r.train.trades, 0)}</td>
                <td>{r.train.win_rate == null ? '—' : `${num(r.train.win_rate, 0)} %`}</td>
                <td>{r.train.worst_adverse_pct == null ? '—' : `${num(r.train.worst_adverse_pct, 1)} %`}</td>
                <td>{r.train.safe_leverage == null ? '—' : `×${r.train.safe_leverage}`}{r.train.liquidations > 0 && <span className="neg" title="se liquidó"> ⚠{r.train.liquidations}</span>}</td>
                {res.test && (r.test ? (
                  <>
                    <td className={signCls(r.test.pnl_pct)}>{pct(r.test.pnl_pct, 1)}</td>
                    <td className="neg">{num(r.test.max_dd_pct, 1)} %</td>
                    <td>{num(r.test.trades, 0)}</td>
                    <td>{r.test.win_rate == null ? '—' : `${num(r.test.win_rate, 0)} %`}</td>
                  </>
                ) : <td colSpan={4} className="muted small">{r.valid ? '—' : 'no válida'}</td>)}
                <td className="actions"><button className="btn small" onClick={() => apply(r)} title="Guarda una copia de la estrategia con estos valores">Usar</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {res.rows.length > show && <button className="btn small" onClick={() => setShow(show + 50)}>Ver más ({res.rows.length - show} restantes)</button>}
      <p className="muted small">«Usar» guarda una copia «(optimizada)» con esos valores, sin tocar la original. Después pulsa «Correr estrategia»
        en la copia para verla completa con velas de 1 s. Desconfía de las que ganan mucho en la búsqueda pero pierden en la comprobación:
        eso es sobreajuste. Mira también «Peor caída» y «Apal. seguro» antes de subir el apalancamiento.</p>
    </>
  )
}

export default function StrategiesView({ symbol = 'DOGEUSDT' }) {
  const [cat, setCat] = useState(null)
  const [list, setList] = useState(null)
  const [sel, setSel] = useState(null)
  const [cfg, setCfg] = useState(null)
  const [saved, setSaved] = useState(null)
  const [job, setJob] = useState(null)
  const [result, setResult] = useState(null)
  const [focus, setFocus] = useState(null)
  const [err, setErr] = useState(null)
  const [check, setCheck] = useState(null)
  const [optVer, setOptVer] = useState(0)
  const chartRef = useRef(null)
  const timer = useRef(null)

  const loadList = useCallback(() => getJSON('/api/strategies').then(setList).catch((e) => setErr(e.message)), [])
  useEffect(() => {
    getJSON('/api/strategies/catalog').then(setCat).catch((e) => setErr(e.message))
    loadList()
    getJSON('/api/backtest/job').then((j) => j && setJob(j))
  }, [])

  const open = async (id) => {
    setErr(null); setResult(null); setFocus(null); setSel(id)
    if (id === 'nueva') {
      const d = await getJSON(`/api/strategies/defaults?symbol=${symbol}`)
      setCfg(d); setSaved(null)
      return
    }
    const s = await getJSON(`/api/strategies/${id}`)
    setCfg(s.config); setSaved(s.config)
    setResult(await getJSON(`/api/strategies/${id}/result`))
  }
  useEffect(() => { if (sel || !list || !cat) return; if (list.length) open(list[0].id); else open('nueva') }, [list, cat])

  // revisión en vivo de la configuración (errores antes de guardar)
  useEffect(() => {
    if (!cfg) return
    clearTimeout(timer.current)
    timer.current = setTimeout(() => {
      sendJSON('/api/strategies/validate', 'POST', { config: cfg }).then(() => setCheck(null)).catch((e) => setCheck(e.message))
    }, 300)
  }, [cfg])

  useEffect(() => {
    if (!job || job.state !== 'corriendo') return
    const iv = setInterval(async () => {
      const j = await getJSON('/api/backtest/job')
      setJob(j)
      if (j.state !== 'corriendo') {
        clearInterval(iv)
        loadList()
        if (j.bot_id === sel && j.state === 'terminado') {
          if (j.kind === 'optimizacion') setOptVer((v) => v + 1)
          else { setFocus(null); setResult(await getJSON(`/api/strategies/${sel}/result`)) }
        }
      }
    }, 300)
    return () => clearInterval(iv)
  }, [job?.id, job?.state, sel])

  const dirty = JSON.stringify(cfg) !== JSON.stringify(saved)
  const save = async () => {
    setErr(null)
    try {
      const s = sel === 'nueva'
        ? await sendJSON('/api/strategies', 'POST', { config: cfg })
        : await sendJSON(`/api/strategies/${sel}`, 'PUT', { config: cfg })
      setSel(s.id); setCfg(s.config); setSaved(s.config)
      loadList()
      return s.id
    } catch (e) { setErr(e.message); return null }
  }
  const saveAndRun = async () => {
    const id = dirty || sel === 'nueva' ? await save() : sel
    if (!id) return
    try { setJob(await sendJSON(`/api/strategies/${id}/run`)) } catch (e) { setErr(e.message) }
  }
  const duplicate = () => { setSel('nueva'); setSaved(null); setResult(null); setCfg({ ...cfg, name: `${cfg.name} (copia)` }) }
  const remove = async () => {
    if (!confirm(`¿Borrar la estrategia «${cfg.name}» y su resultado?`)) return
    try { await sendJSON(`/api/strategies/${sel}`, 'DELETE'); setSel(null); setCfg(null); setResult(null); loadList() } catch (e) { setErr(e.message) }
  }
  const pick = (r) => { setFocus(r); chartRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }

  const running = job?.state === 'corriendo'
  if (!cat) return <div className="page"><p className="muted">Cargando…{err && <span className="warn"> {err}</span>}</p></div>
  return (
    <div className="bots">
      <aside className="bot-list">
        <button className="btn primary" onClick={() => open('nueva')}>＋ Nueva estrategia</button>
        {(list ?? []).map((b) => (
          <button key={b.id} className={`bot-item ${sel === b.id ? 'active' : ''}`} onClick={() => open(b.id)}>
            <span>{b.name} <small className="muted">{b.symbol && b.symbol !== 'DOGEUSDT' ? `${assetOf(b.symbol)} · ` : ''}{b.timeframe}</small></span>
            {b.last && <small className={signCls(b.last.pnl_pct)}>{pct(b.last.pnl_pct, 1)}</small>}
          </button>
        ))}
        <p className="muted small">Modo manual: indicadores + reglas, sin programar. Las estrategias se guardan en tu PC por nombre.</p>
      </aside>
      <div className="page bot-main">
        {cfg && (
          <section className="card">
            <div className="row space wrap">
              <h3>{sel === 'nueva' ? 'Nueva estrategia' : cfg.name} {dirty && sel !== 'nueva' && <span className="badge pausado">sin guardar</span>}</h3>
              <div className="row gap">
                {sel !== 'nueva' && <button className="btn small" onClick={duplicate}>Duplicar</button>}
                {sel !== 'nueva' && <button className="btn small danger" onClick={remove}>Borrar</button>}
              </div>
            </div>
            <Editor cfg={cfg} set={setCfg} cat={cat} />
            {check && <p className="warn small">⚠ {check}</p>}
            <div className="row gap actions-row">
              <button className="btn" disabled={!dirty && sel !== 'nueva'} onClick={save}>Guardar</button>
              <button className="btn primary" disabled={running || !!check} onClick={saveAndRun}>▶ Correr estrategia</button>
              {err && <span className="warn">{err}</span>}
            </div>
          </section>
        )}
        {job && (job.state === 'corriendo' || (job.bot_id === sel && job.state !== 'terminado')) && (
          <section className="card">
            <div className="row space">
              <h3>{job.kind === 'optimizacion' ? 'Optimización' : 'Backtest'} <span className={`badge ${job.state}`}>{job.state}</span></h3>
              {running && <button className="btn danger small" onClick={async () => setJob(await sendJSON('/api/backtest/cancel'))}>✕ Cancelar</button>}
            </div>
            {running && <div className="bar"><div style={{ width: `${job.progress * 100}%` }} /></div>}
            <p className={job.state === 'error' ? 'warn' : 'muted'}>{job.message} · {fmtDur(job.elapsed_s)}</p>
          </section>
        )}
        {sel && sel !== 'nueva' && cfg && (
          <Optimizer sid={sel} cfg={saved ?? cfg} dirty={dirty} job={job} running={running} onJob={setJob}
            onOpen={(id) => { loadList(); open(id) }} version={`${optVer}:${JSON.stringify(saved)?.length}`} />
        )}
        {result && sel !== 'nueva' && (
          <>
            <section className="card">
              <div className="row space"><h3>Resultado</h3><span className="muted small">{utc(result.summary.start_time)} → {utc(result.summary.end_time)} UTC</span></div>
              {dirty && <p className="warn small">Cambiaste la configuración: este resultado es de la versión anterior. Pulsa «Correr estrategia».</p>}
              <Summary r={result} />
            </section>
            <section className="card"><EquityCharts result={result} /></section>
            <section className="card" ref={chartRef}><TradeChart sid={sel} focus={focus} version={result.saved} tf={result.config.timeframe} symbol={result.config.symbol} /></section>
            <Trades sid={sel} total={result.n_trades} onPick={pick} picked={focus?.n} symbol={result.config.symbol} />
          </>
        )}
      </div>
    </div>
  )
}
