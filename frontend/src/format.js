export function fmtBytes(b) {
  if (b == null) return '—'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = b
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${u[i]}`
}

export function fmtDur(s) {
  if (s == null || !isFinite(s)) return '—'
  s = Math.round(s)
  if (s < 60) return `${s} s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m} min ${s % 60} s`
  return `${Math.floor(m / 60)} h ${m % 60} min`
}

export function fmtNum(n) {
  return n == null ? '—' : n.toLocaleString('es-ES')
}

export function fmtDay(iso) {
  if (!iso) return '—'
  const [y, m, d] = iso.split('-')
  return `${d}/${m}/${y}`
}

export function fmtMs(ms) {
  return new Date(ms).toISOString().replace('T', ' ').slice(0, 16) + ' UTC'
}

export function todayIso() {
  return new Date().toISOString().slice(0, 10)
}
