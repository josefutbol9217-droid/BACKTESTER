async function handle(r, path) {
  if (!r.ok) {
    let msg = `HTTP ${r.status}`
    try { const j = await r.json(); if (j.detail) msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail) } catch { /* sin cuerpo */ }
    throw new Error(msg)
  }
  return r.json()
}

export async function getJSON(path) {
  return handle(await fetch(path), path)
}

export async function sendJSON(path, method = 'POST', body = undefined) {
  return handle(await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  }), path)
}

// Señal de vida: si el programa se abrió en el navegador, el servidor se cierra
// cuando la pestaña deja de enviarla.
export function startHeartbeat() {
  const beat = () => fetch('/api/heartbeat', { method: 'POST' }).catch(() => {})
  beat()
  return setInterval(beat, 10000)
}
