# Plan por fases — Backtester DOGEUSDT (propuesta, pendiente de aprobación)

## 1. Stack y versiones (todo compatible con Windows 8.1 64 bits + Python 3.11)

| Pieza | Elección | Por qué |
|---|---|---|
| Python | 3.11.9 (último instalador oficial de 3.11 para Windows) | 3.12+ no funciona en Win 8.1 |
| Ventana | pywebview 5.x (motor EdgeChromium / WebView2) | Ventana nativa, backend Python en el mismo proceso |
| Respaldo | Navegador predeterminado (`webbrowser.open`) | Si WebView2 falla al iniciar |
| WebView2 | Runtime **Fixed Version 109** dentro del instalador; se indica con `WEBVIEW2_BROWSER_EXECUTABLE_FOLDER` | Es la última versión que funciona en Win 8/8.1 |
| Backend | FastAPI 0.115 + uvicorn en un hilo en segundo plano, en `127.0.0.1` con un puerto libre | API interna |
| Cálculo | NumPy 1.26.4 + Numba 0.60.0 | Tienen wheels para 3.11; Numba 0.60 admite NumPy 1.26 |
| Polars | **No lo uso de entrada** (con NumPy + Numba basta). Si en algún momento hace falta: `polars-lts-cpu` | Una dependencia pesada menos |
| Almacenamiento | Archivos `.npy` por columna y por mes, leídos con `memmap` | Carga casi instantánea, sin CSV |
| Índice | SQLite (`index.db`) | Rangos descargados/verificados, huecos y reanudación |
| Interfaz | React 18 + Vite 5 (`build.target = "chrome109"`) + Lightweight Charts 4.2 + CodeMirror 6 | Compatible con Chromium 109 |
| Empaquetado | PyInstaller 6 (`--onedir`) + Inno Setup 6 | Instalador con acceso directo e ícono |
| CI | GitHub Actions: `windows-2022` para el instalador; `ubuntu` para las pruebas | El instalador se publica en Releases cuando hay un tag `v*` o se lanza a mano |

## 2. Estructura de carpetas

```
BACKTESTER/
├─ backend/
│  ├─ backtester/
│  │  ├─ main.py            # arranque: uvicorn + pywebview (o navegador de respaldo)
│  │  ├─ api/               # rutas FastAPI: datos, velas, backtest, estrategias, config
│  │  ├─ config.py          # carpeta de datos, fuente de 1s, etc. (config.json del usuario)
│  │  ├─ data/
│  │  │  ├─ sources.py      # URLs de data.binance.vision y de la API fapi (símbolo y mercado como parámetros)
│  │  │  ├─ downloader.py   # cola, paralelismo limitado, reintentos, pausar/cancelar/reanudar
│  │  │  ├─ checksum.py     # verificación SHA-256
│  │  │  ├─ convert.py      # ZIP → .npy (detecta ms o µs), aggTrades → velas de 1s
│  │  │  ├─ store.py        # lectura con memmap, concatenación de meses, carga por tramos
│  │  │  ├─ index.py        # índice SQLite: rangos, huecos, duplicados
│  │  │  ├─ resample.py     # 1m → 3m…1D (vectorizado y con Numba)
│  │  │  └─ importer.py     # «Importar datos existentes»
│  │  ├─ ta/                # indicadores (los mismos para el gráfico, el modo manual y el modo código)
│  │  ├─ mtf.py             # multi-temporalidad sin mirar al futuro (reutilizable para el módulo futuro)
│  │  ├─ engine/            # motor de backtest con Numba: costos, funding, liquidación, SL/TP con 1s
│  │  ├─ metrics.py         # resumen al estilo del «Probador de estrategias»
│  │  ├─ rules/             # modo manual: reglas JSON → señales
│  │  └─ sandbox/           # modo código: proceso aparte con tiempo límite
│  ├─ tests/                # pytest, con datos de muestra pequeños en tests/fixtures/
│  └─ requirements.txt      # versiones fijas
├─ frontend/                # React + Vite
├─ packaging/
│  ├─ backtester.spec       # PyInstaller
│  ├─ installer.iss         # Inno Setup
│  └─ icon.ico
├─ .github/workflows/
│  ├─ tests.yml             # pytest + build del frontend en cada push
│  └─ release.yml           # Windows: build → PyInstaller → Inno Setup → Release
├─ GUIA_ESTRATEGIAS.md      # se crea en la Fase 5
├─ README.md
└─ dev.py                   # modo desarrollo: `python dev.py` levanta backend + Vite
```

Por defecto, los datos se guardan en `Documentos\Backtester\data\{mercado}\{símbolo}\{tipo}\{tf}\AAAA-MM\{open,high,low,close,volume,time}.npy`. La carpeta se puede cambiar en la configuración.

## 3. Fases

### Fase 0 — Programa mínimo + instalador (antes de todo lo demás)
- Una ventana pywebview con un gráfico de Lightweight Charts con datos de prueba y una barra que muestra la versión de Python, la versión de WebView2 y el puerto.
- Los workflows `release.yml` y `tests.yml`. Se publica `Instalador_Backtester.exe` en Releases (`v0.0.1`).
- **Qué pruebas tú:** instalar, abrir desde el acceso directo y confirmar que aparece la ventana con el gráfico. Si no aparece, debe abrirse en el navegador.

### Fase 1 — Gestor de datos
- Plan de descarga: meses completos → ZIP mensual; mes en curso → ZIP diarios; hasta hoy → API `/fapi/v1/klines`.
- Verificación del CHECKSUM, reintentos con espera, registro de archivos inexistentes (anteriores al listado del par).
- Conversión a `.npy` con tiempo en ms (detecta µs por archivo) y borrado del ZIP.
- Descarga solo de lo que falta según el índice. Reanudación segura: escritura en un archivo temporal + rename atómico.
- Datos que se descargan: futuros 1m, funding, 1s spot, 1s desde aggTrades de futuros y, opcionalmente, mark price 1m.
- Temporalidades derivadas precalculadas por mes; solo se recalculan los meses afectados.
- Pantalla «Datos»: rangos, huecos, duplicados, tamaño en disco y botones para descargar, verificar y borrar.
- **Validación:** el resampling de 5m y 1h contra las velas oficiales de Binance, con un informe de diferencias. Benchmark de 1 mes de 1s spot frente a 1s desde aggTrades (MB y tiempo).

### Fase 2 — Gráfico (indicadores, paneles y carga hacia atrás hechos en v0.3.1; faltan las marcas de operaciones en este gráfico)
- Barra de temporalidades, carga por tramos (lo visible + lo que se pide al desplazarse) y crosshair.
- Indicadores calculados en el backend: superpuestos al precio (EMA, SMA, BB, VWAP) y en paneles debajo (RSI, MACD, Estocástico, ATR, ADX, Volumen).
- Tests de los indicadores contra valores de referencia de TradingView (RSI con suavizado de Wilder, BB con desviación estándar poblacional, ATR/ADX con RMA, etc.).

### Fase 3 — Motor de backtest + resultados
- **Bot de grid de futuros (hecho en v0.2.0):** neutral/long/short, aritmético/geométrico, activación, topes, liquidación con precio de marca, funding, recorrido con velas de 1 s; constructor y resultados en la pestaña «Bots de grid». Reglas en `docs/MOTOR_GRID.md`. El modo manual (fase 4) y el de código (fase 5) también podrán crear bots de grid.
- **Estrategias por señales (hecho en v0.3.0, junto con la fase 4):** reglas en `docs/MOTOR_ESTRATEGIAS.md`.
- Señal al cierre de la vela y ejecución en la apertura de la siguiente. **Tests de no-lookahead:** modificar datos futuros no debe cambiar ninguna operación pasada.
- SL/TP dentro de la vela; si se tocan los dos, se resuelve con las velas de 1s. Si no hay 1s, se aplica la regla conservadora (SL primero) y se marca la operación.
- Comisiones maker/taker, slippage, apalancamiento, tamaño de posición (% / USDT / DOGE), funding cada 8 h y liquidación aproximada (con precio de marca si existe; si no, con el último precio y la etiqueta «estimación»).
- Panel de resultados: resumen, rentable sí/no, curva de capital, curva de drawdown, lista de operaciones (al hacer clic, el gráfico salta a la operación), desglose largos/cortos y exportación a CSV.

### Fase 4 — Modo manual (hecho en v0.3.0)
- Pestaña «Estrategias». Indicadores en `backend/backtester/ta/` (fórmulas de TradingView), reglas y motor en `engine/strategy.py` y `engine/signal_kernel.py`.
- Hasta 5 indicadores con su panel de configuración, constructor de reglas Y/O con 4 grupos (entrada/salida × largo/corto), SL/TP en % / puntos / ATR, trailing stop, y guardar/cargar en JSON.

### Fase 5 — Modo código + `GUIA_ESTRATEGIAS.md`
- Editor CodeMirror, API `Strategy` / `Senales` / `Linea` / `ta`, y `params` que aparecen como campos editables.
- Ejecución en un subproceso con tiempo límite; los errores se muestran con el mensaje y la línea.

### Fase 6 — Indicadores personalizados + multi-temporalidad
- Indicadores personalizados (solo calculan y dibujan) que, una vez guardados, aparecen en el modo manual.
- `ta.security(tf, ...)`: usa el valor de la vela mayor solo cuando ya cerró. Disponible en el modo manual y en el modo código.
- Queda preparado para el futuro módulo «un indicador en varias temporalidades».

## 4. Notas técnicas importantes
- **Volumen de 1s:** ~63 millones de filas en 2 años, unos 3 GB en float64 con 6 columnas. Se puede reducir a la mitad con precios en float32 (suficiente para DOGE, pero no para pares como BTC). Propongo float64 por exactitud; se puede discutir.
- **Bloqueo geográfico:** `fapi.binance.com` bloquea IPs de EE. UU. (los runners de GitHub). Las pruebas en CI usan muestras incluidas en el repositorio; la descarga real se hace en tu PC.
- **Seguridad del modo código:** el subproceso protege la app de cuelgues y errores, pero no es un aislamiento de seguridad. Solo debe usarse con código que tú mismo pegues.
