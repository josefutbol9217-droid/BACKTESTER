import { useEffect, useState } from 'react'
import { getJSON } from './api.js'

// Monedas de futuros USDⓈ-M con las que trabaja el programa (lista y reglas en el servidor).
const FALLBACK = [{ symbol: 'DOGEUSDT', asset: 'DOGE', name: 'Dogecoin', since: '2020-07', tick: 0.00001, qty_step: 1, min_notional: 5, mmr_pct: 0.65 }]
let cache = null

export function loadSymbols() {
  if (!cache) cache = getJSON('/api/symbols').then((r) => r.symbols).catch(() => { cache = null; return FALLBACK })
  return cache
}

export function useSymbols() {
  const [list, setList] = useState(FALLBACK)
  useEffect(() => { let ok = true; loadSymbols().then((l) => ok && setList(l)); return () => { ok = false } }, [])
  return list
}

export const assetOf = (symbol) => (symbol || 'DOGEUSDT').replace(/USDT$/, '')

// Al cambiar la moneda de un bot o estrategia se ponen las reglas de Binance de esa moneda.
export function withSymbol(cfg, symbol, list) {
  const sp = list.find((s) => s.symbol === symbol)
  if (!sp) return { ...cfg, symbol }
  return { ...cfg, symbol, tick: sp.tick, qty_step: sp.qty_step, mmr_pct: sp.mmr_pct, min_notional: sp.min_notional }
}

export function SymbolSelect({ value, onChange, className }) {
  const list = useSymbols()
  const known = list.some((s) => s.symbol === value)
  return (
    <select className={className} value={value} onChange={(e) => onChange(e.target.value, list)} title="Moneda (futuros perpetuos USDⓈ-M)">
      {!known && <option value={value}>{value}</option>}
      {list.map((s) => <option key={s.symbol} value={s.symbol}>{s.symbol} — {s.name}</option>)}
    </select>
  )
}

// Decimales del precio según el tick de la moneda (DOGE 5, BTC 1…). Se llena al cargar la lista.
const decimals = { DOGEUSDT: 5 }
loadSymbols().then((l) => l.forEach((s) => { decimals[s.symbol] = Math.max(0, Math.round(-Math.log10(s.tick))) }))
export const priceDecimals = (symbol) => decimals[symbol || 'DOGEUSDT'] ?? 5
export const priceFormat = (symbol) => {
  const d = priceDecimals(symbol)
  return { type: 'price', precision: d, minMove: Number((10 ** -d).toFixed(d)) }
}
