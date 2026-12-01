import { useEffect, useState } from 'react'
import { getJSON, sendJSON } from './api.js'

export default function SettingsView({ diag, onSaved }) {
  const [cfg, setCfg] = useState(null)
  const [dir, setDir] = useState('')
  const [msg, setMsg] = useState(null)

  useEffect(() => {
    getJSON('/api/config').then((c) => { setCfg(c); setDir(c.data_dir) }).catch((e) => setMsg({ err: e.message }))
  }, [])

  const save = async (patch) => {
    setMsg(null)
    try {
      const c = await sendJSON('/api/config', 'PUT', patch)
      setCfg(c); setDir(c.data_dir)
      setMsg({ ok: 'Guardado.' })
      onSaved?.()
    } catch (e) { setMsg({ err: e.message }) }
  }

  if (!cfg) return <div className="page"><p className="muted">Cargando…</p></div>
  return (
    <div className="page">
      <section className="card">
        <h3>Carpeta de datos</h3>
        <p className="muted small">Donde se guardan las velas descargadas. Si la cambias, el programa usará la nueva carpeta (los datos de la anterior no se mueven).</p>
        <div className="row gap">
          <input className="grow" value={dir} onChange={(e) => setDir(e.target.value)} />
          <button className="btn primary" disabled={dir === cfg.data_dir} onClick={() => save({ data_dir: dir })}>Guardar</button>
        </div>
      </section>
      {msg?.ok && <p className="ok">{msg.ok}</p>}
      {msg?.err && <p className="warn">{msg.err}</p>}
      {diag && (
        <section className="card small muted">
          <h3>Sistema</h3>
          Versión {diag.app_version} · {diag.os} · Python {diag.python} · Configuración y registros en {diag.config_dir}
        </section>
      )}
    </div>
  )
}
