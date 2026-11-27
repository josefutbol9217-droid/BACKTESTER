export async function getJSON(path) {
  const r = await fetch(path)
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`)
  return r.json()
}

// Señal de vida: si el programa se abrió en el navegador, el servidor se cierra
// cuando la pestaña deja de enviarla.
export function startHeartbeat() {
  const beat = () => fetch('/api/heartbeat', { method: 'POST' }).catch(() => {})
  beat()
  return setInterval(beat, 10000)
}
