# PROYECTO: Backtester de escritorio estilo TradingView (DOGEUSDT, Futuros Binance)

Quiero que construyas un **programa de escritorio para Windows** que se **instale** en mi computadora (con instalador, acceso directo e ícono, y que se abra en su propia ventana como cualquier programa, sin tener que abrir una consola negra ni el navegador) para **ver velas y probar estrategias de trading** al estilo de TradingView y su "Probador de estrategias". **El programa debe descargar por sí mismo los datos históricos de internet** y guardarlos en mi computadora, para que yo no tenga que descargar nada a mano. Antes de escribir código, lee todo este documento y propónme un plan por fases. Hazme preguntas si algo no está claro.

---

## 0. Cómo trabajamos y compatibilidad (leer primero)

- **Trabajo contigo desde Claude Code en la web, conectado a este repositorio de GitHub.** No tengo Claude Code instalado en mi PC. Todo el código vive en este repositorio.
- **Mi computadora tiene Windows 8 / 8.1** (de 64 bits), que ya no recibe soporte. El programa **tiene que funcionar ahí**:
  - **Python 3.11** como máximo (Python 3.12+ ya no funciona en Windows 8.1). Fija versiones de NumPy, Numba, Polars, FastAPI, pywebview, etc. que tengan instaladores para Python 3.11, y anótalas en `requirements.txt`.
  - Si usas Polars, considera `polars-lts-cpu` (funciona en procesadores antiguos sin AVX2).
  - **Ventana del programa:** WebView2 de Edge solo llega hasta la **versión 109** en Windows 8/8.1. Incluye en el instalador el **WebView2 Runtime 109 en versión fija** (Fixed Version) o comprueba que esté instalado. Si no funciona, el programa debe abrirse en el navegador predeterminado como alternativa.
  - Compila la interfaz para que funcione en **Chromium 109** (configura el `target` de Vite en consecuencia).
- **Cómo construir el instalador sin una PC Windows a tu alcance:** tú trabajas en un entorno Linux. Crea un flujo de **GitHub Actions** con un runner de Windows que, en cada versión (tag `v*`) o cuando lo ejecute manualmente:
  1. Instale Python 3.11 y Node, compile la interfaz y empaquete con PyInstaller.
  2. Genere el instalador con Inno Setup.
  3. Publique `Instalador_Backtester.exe` en **GitHub Releases** para que yo lo descargue e instale.
- **Pruebas:** todo lo que no dependa de Windows (descarga de datos, resampling, indicadores, motor de backtest) debe tener pruebas automáticas que corran en GitHub Actions. Si en tu entorno no puedes acceder a `data.binance.vision`, usa archivos de muestra pequeños incluidos en el repositorio para las pruebas. La descarga real se hará en mi PC.
- Al terminar cada fase: **haz commit y push**, y dime qué descargar de Releases y qué probar.

---

## 1. Datos: el programa los descarga y los administra solo

- Activo principal: **DOGEUSDT**, mercado de **Futuros perpetuos USDⓈ-M de Binance**. Diseña todo para poder agregar otros pares después (el símbolo no debe estar fijo en el código).
- Fuente: el archivo público de Binance **https://data.binance.vision** (archivos ZIP diarios y mensuales con su `.CHECKSUM`), y la **API pública de Binance Futures** (`/fapi/v1/klines`, `/fapi/v1/fundingRate`, etc.) solo para los días más recientes que todavía no estén en el archivo. No hace falta cuenta ni API key.
- Son velas de **último precio negociado** (no de precio de marca). Eso es lo correcto para el backtest.

### 1.1 Cómo lo quiero usar
1. En la pantalla del programa elijo **fecha de inicio y fecha de fin** (por ejemplo, del 01/01/2023 al 31/12/2025) y pulso **«Descargar / actualizar datos»**.
2. El programa revisa **qué tiene ya guardado** y descarga **solo lo que falta**. Ejemplo: si ya tengo 2024-2026 y pido 2023-2026, solo descarga 2023. Nunca vuelve a descargar algo que ya está guardado y verificado.
3. Lo descargado queda guardado **para siempre** en una carpeta de datos del programa (configurable; por defecto en mis Documentos), y lo puedo usar sin internet.
4. Al elegir en el gráfico un rango o una temporalidad que no tengo, el programa me avisa y me ofrece descargarla.
5. Una pantalla **«Datos»** muestra qué tengo descargado: por mercado, tipo de dato y temporalidad, con los rangos de fechas cubiertos, los huecos, el tamaño en disco y botones para descargar lo que falta, verificar o borrar.

### 1.2 Qué datos descargar
- **Velas de futuros de 1m** (`futures/um/.../klines/DOGEUSDT/1m`): es la base. Todas las demás temporalidades de futuros (3m, 5m, 15m, 30m, 1h, 2h, 4h, 1D) **se generan a partir de 1m** por resampling (open = primero, high = máximo, low = mínimo, close = último, volume = suma). Valida al menos una vez que tu resampling coincide con las velas de 5m y 1h oficiales de Binance y repórtame las diferencias.
- **Velas de 1 segundo:** Binance **solo publica velas de 1s para el mercado spot**; para futuros no existen. Implementa las dos opciones y déjame elegir en la configuración:
  - **(a) 1s de spot** (`spot/.../klines/DOGEUSDT/1s`): descarga rápida, pero es otro mercado (el precio es muy parecido, no idéntico).
  - **(b) 1s de futuros construidas desde `aggTrades` de futuros**: exactas para futuros, pero son descargas mucho más pesadas. Agrupa los trades por segundo para formar velas OHLCV y no guardes los trades crudos (o guárdalos solo si lo pido).
  - Las velas de 1s se usan sobre todo para resolver el SL/TP dentro de una vela (ver punto 8). Mide y muéstrame cuánto pesa y cuánto tarda cada opción para 1 mes antes de bajar años enteros.
- **Funding rate** de DOGEUSDT (cada 8 h), para el backtest.
- Opcional: **velas de precio de marca** (`markPriceKlines` 1m) para estimar liquidaciones con más exactitud.

### 1.3 Reglas de la descarga
- Usa los **archivos mensuales** para los meses completos y los **diarios** para el mes en curso; luego la **API** para completar hasta hoy.
- **Verifica cada ZIP con su CHECKSUM** (SHA-256). Si falla, reintenta; si un archivo no existe (por ejemplo, días antes de que el par se listara), regístralo y sigue.
- **Cuidado con el formato de tiempo:** desde 2025 los archivos de **spot** usan marcas de tiempo en **microsegundos** en lugar de milisegundos. Detecta el formato por archivo y normaliza todo a una sola unidad.
- **Barra de progreso** con velocidad, tamaño, tiempo restante y botón de **pausar / cancelar**. Si se corta internet o cierro el programa, al volver **retoma** desde donde quedó, sin corromper lo ya guardado.
- Descargas en paralelo, pero respetando los límites de Binance (pocas conexiones simultáneas, reintentos con espera).
- Detecta **huecos y duplicados** en los datos y muéstralos en la pantalla «Datos».
- Lleva un **índice** (SQLite o JSON) de qué rangos están descargados y verificados, para saber al instante qué falta.

### 1.4 Almacenamiento rápido (muy importante)
- En una prueba anterior, leer los CSV desde Python era demasiado lento, así que convertí mis velas a **formato binario** y así cargaban rápido. Haz lo mismo: **nunca trabajes sobre CSV**. Cada archivo descargado se convierte una sola vez a un **formato binario columnar** (por ejemplo, arreglos NumPy con `memmap`, o Parquet/Arrow si lo justificas con una medición), particionado por mes, y se borra el ZIP después de convertir y verificar.
- Guarda las temporalidades derivadas ya **precalculadas** para que cambiar de 5m a 1h en el gráfico sea instantáneo. Cuando se agregan datos nuevos, recalcula solo los meses afectados.
- Son decenas de millones de filas de 1s: **la velocidad es prioritaria.** Nada de bucles en Python puro sobre las velas; usa operaciones vectorizadas (NumPy/Polars) y **Numba** en el motor de backtest. Mide y repórtame tiempos.

### 1.5 Mis datos ya descargados (opcional)
Ya tengo velas de 1s y de 5m de 2 años en formato binario, en `[RUTA, si quieres usarlos]`. Agrega una opción **«Importar datos existentes»**: si la uso, inspecciona su formato, pregúntame lo que no puedas deducir, impórtalos al almacenamiento del programa sin modificar los originales y márcalos en el índice para no volver a descargar esos rangos. Si no los uso, el programa debe funcionar igual descargándolo todo.

---

## 2. Stack sugerido (puedes proponer otro si justificas por qué)

- **Programa de escritorio:** ventana propia con **pywebview** (o Tauri/Electron si lo justificas), con el backend en Python arrancando en segundo plano de forma invisible.
- **Empaquetado:** **PyInstaller** + instalador **Inno Setup**, construidos con GitHub Actions (ver sección 0) → un `Instalador_Backtester.exe` que crea el acceso directo en el escritorio y en el menú Inicio. Yo solo hago doble clic en el ícono y se abre.
- **Backend:** Python + FastAPI (interno). Cálculos con NumPy/Polars/Numba.
- **Interfaz:** React + Vite + **TradingView Lightweight Charts** (librería gratuita y open source).
- Indicadores calculados en el backend para que los resultados del backtest y lo que veo en el gráfico sean exactamente lo mismo.
- En configuración del programa: elegir la carpeta de datos (para no tener rutas fijas en el código) y la fuente de las velas de 1s (spot o construidas desde aggTrades de futuros).
- Mientras desarrollamos, que también se pueda arrancar en modo desarrollo con un solo comando.

---

## 3. Pantalla principal (como TradingView)

- **Gráfico de velas** con zoom, desplazamiento, crosshair y escala de precios.
- **Barra superior de temporalidades:** 1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 1D. Al tocar una, el gráfico cambia y, si hay una estrategia activa, **se recalcula automáticamente** en esa temporalidad.
- **Selector de rango de fechas** para el backtest (por defecto: los 2 años completos).
- Carga por tramos: el gráfico no debe intentar dibujar millones de velas; carga lo visible y pide más al desplazarse.
- Indicadores superpuestos al precio (EMA, Bollinger, etc.) y en paneles debajo (RSI, MACD, etc.).
- **Marcadores en el gráfico** de cada entrada y salida (flechas compra/venta) y líneas de SL/TP.

---

## 4. Modo MANUAL (constructor de estrategias sin código)

- Puedo agregar **hasta 5 indicadores** a la vez (la misma familia se puede repetir, ej. 3 EMAs con periodos distintos).
- Al elegir un indicador aparece **su panel de configuración** (como en TradingView). Ej.: RSI → periodo, fuente, niveles de sobrecompra/sobreventa; EMA → periodo, fuente; Bollinger → periodo, desviación, fuente.
- Biblioteca inicial de indicadores: **EMA, SMA, RSI, Bandas de Bollinger, MACD, Estocástico, ATR, VWAP, ADX, Volumen**. Fácil de ampliar.
- **Constructor de reglas** con condiciones combinables con Y / O:
  - Ej.: `RSI(14) cruza hacia arriba 30` **Y** `close > EMA(200)` → **Entrada larga**
  - Operadores: mayor que, menor que, cruza hacia arriba, cruza hacia abajo, está entre.
  - Comparar indicador vs número, vs precio, o vs otro indicador.
  - Reglas separadas para: entrada larga, salida larga, entrada corta, salida corta.
- Gestión de la operación: Stop Loss y Take Profit (en %, en puntos o en múltiplos de ATR), trailing stop opcional, solo largos / solo cortos / ambos.
- **Botón "Correr estrategia"**. Cuando cambio cualquier parámetro y vuelvo a darle, se recalcula. Quiero que sea rápido (idealmente unos segundos en 5m sobre 2 años).
- Poder **guardar y cargar** configuraciones (JSON) con nombre.

---

## 5. Modo CÓDIGO (el equivalente a pegar un script Pine)

La idea: yo le pido a Claude (en el chat) una estrategia en lenguaje normal, él me da el código, **lo pego en un editor dentro de la app y la ejecuto**.

- Editor de código integrado (Monaco o CodeMirror) con resaltado de sintaxis.
- Las estrategias se escriben en **Python** siguiendo una **API sencilla y fija** que tú diseñes. Ejemplo de la forma que espero (ajústala si mejoras el diseño):

```python
class Estrategia(Strategy):
    nombre = "RSI + Bollinger + EMA"
    params = {"rsi_len": 14, "bb_len": 20, "bb_dev": 2.0, "ema_len": 200,
              "sl_pct": 1.0, "tp_pct": 2.0}

    def indicadores(self, df, p):
        df["rsi"] = ta.rsi(df.close, p.rsi_len)
        df["bb_up"], df["bb_mid"], df["bb_lo"] = ta.bollinger(df.close, p.bb_len, p.bb_dev)
        df["ema"] = ta.ema(df.close, p.ema_len)
        return df

    def senales(self, df, p):
        largo = (df.close < df.bb_lo) & (df.rsi < 30) & (df.close > df.ema)
        return Senales(entrada_larga=largo, sl_pct=p.sl_pct, tp_pct=p.tp_pct)

    def graficar(self):
        return [Linea("ema", panel="precio"), Linea("rsi", panel="nuevo")]
```

- Los `params` deben aparecer automáticamente como **campos editables** en la interfaz (como los "inputs" de Pine), para cambiarlos sin tocar el código.
- Usa un módulo propio `ta` con los indicadores comunes (el mismo que usa el modo manual, para que den idénticos resultados).
- Ejecuta el código pegado en un **proceso aparte con tiempo límite**, y si hay error, muéstrame el mensaje claro y la línea.
- Crea un archivo **`GUIA_ESTRATEGIAS.md`** que explique la API completa con ejemplos. Ese archivo es el que yo le voy a dar a Claude en el chat para que me genere estrategias compatibles. Debe incluir: estructura obligatoria, funciones disponibles en `ta`, cómo definir SL/TP, cómo graficar, y 3 ejemplos completos.

---

## 6. Indicadores personalizados

- Igual que las estrategias, pero solo calculan y dibujan (sin operar). Ej.: le pido a Claude "un indicador que marque cuando el RSI hace divergencia con el precio y me dé una señal" y lo pego.
- Una vez guardado, el indicador personalizado aparece en la lista del **modo manual** para usarlo en reglas.
- Incluye la API de indicadores en `GUIA_ESTRATEGIAS.md`.

---

## 7. Indicadores de otra temporalidad (multi-timeframe)

- Permitir que un indicador se calcule en una temporalidad mayor que la del gráfico (como `request.security` de Pine). Ej.: estoy en 5m y uso el RSI de 1h como filtro.
- **Sin mirar al futuro:** el valor de la vela de 1h solo se usa cuando esa vela ya cerró.
- Disponible tanto en modo manual como en modo código.

---

## 8. Motor de backtest (lo más importante: que sea realista)

- **Sin lookahead bias:** la señal se calcula al cierre de la vela y la orden se ejecuta en la **apertura de la siguiente vela**. Escribe tests que lo comprueben.
- **SL y TP dentro de la vela:** si en una misma vela se tocan el SL y el TP, usa los **datos de 1 segundo** para saber cuál se tocó primero (esta es una ventaja que tengo sobre TradingView, aprovéchala).
- Configurable: capital inicial, tamaño de posición (% del capital, cantidad fija en USDT o en DOGE), **apalancamiento**, **comisiones de futuros maker/taker** (editables; por defecto 0.02% maker / 0.05% taker, tratando las entradas a mercado como taker) y **slippage**.
- **Largos y cortos** (son futuros).
- **Funding rate:** descarga o importa el historial de funding de DOGEUSDT (cada 8 h) y aplícalo a las posiciones abiertas en esos momentos. Opción para activarlo/desactivarlo.
- **Liquidación (opcional):** con apalancamiento, avisar o cerrar la operación si se hubiera alcanzado el precio de liquidación aproximado. Binance calcula la liquidación con el **precio de marca**; si no tengo esas velas, usa el último precio como aproximación y deja claro que es una estimación.
- Una posición a la vez por defecto (opción de piramidar más adelante).

### Resultados (como el "Probador de estrategias" de TradingView)
- **Resumen:** beneficio neto ($ y %), total de operaciones, % de aciertos, factor de beneficio, máximo drawdown ($ y %), operación promedio, ganancia promedio vs pérdida promedio, mayor ganancia, mayor pérdida, ratio de Sharpe, comparación contra comprar y mantener.
- Indicador claro de **si la estrategia es rentable o no** (después de comisiones).
- **Curva de capital** y curva de drawdown.
- **Lista de operaciones** (fecha entrada/salida, dirección, precio, resultado, motivo de salida: señal/SL/TP). Al hacer clic en una operación, el gráfico salta a ella.
- Desglose separado largos / cortos.
- Exportar resultados y operaciones a CSV.

---

## 9. Lo que NO hay que hacer ahora (pero dejar la puerta abierta)

Más adelante quiero un **segundo módulo**: ver el mismo indicador en varias temporalidades a la vez en un solo panel (ej.: RSI de 5m, 15m, 30m, 1h y 4h como líneas juntas, para ver en qué punto está cada uno en un mismo momento), y lo mismo con EMAs y otros indicadores. **No lo construyas todavía**, pero diseña el cálculo de indicadores y el multi-timeframe (punto 7) como piezas reutilizables para que agregarlo después sea sencillo.

---

## 10. Forma de trabajo

1. Primero: inspecciona los datos y entrégame el **plan por fases** con la estructura de carpetas. Espera mi visto bueno.
2. Orden sugerido de fases:
   - **Fase 1:** gestor de datos: descarga desde Binance, verificación, almacenamiento binario, índice de rangos, descarga solo de lo que falta, pantalla «Datos», y resampling de temporalidades (+ validación).
   - **Fase 2:** gráfico de velas con barra de temporalidades e indicadores básicos.
   - **Fase 3:** motor de backtest + panel de resultados (con tests de no-lookahead).
   - **Fase 4:** modo manual (hasta 5 indicadores + constructor de reglas).
   - **Fase 5:** modo código + `GUIA_ESTRATEGIAS.md`.
   - **Fase 6:** indicadores personalizados y multi-timeframe.
3. Al terminar cada fase: deja algo que yo pueda abrir y probar, y dime exactamente cómo probarlo.
4. Verifica los indicadores contra valores conocidos (las fórmulas deben coincidir con las de TradingView: RSI con suavizado de Wilder, Bollinger con desviación estándar poblacional, etc.).
5. Escribe un `README.md` con cómo instalar y arrancar todo, y cómo generar de nuevo el instalador cuando haya cambios.
6. **Instalador desde el principio:** antes de la Fase 1, crea un programa mínimo (una ventana con un gráfico de prueba) y el flujo de GitHub Actions que genera el instalador. Así compruebo **en mi Windows 8** que la ventana, Python 3.11 y WebView2 funcionan antes de construir todo lo demás. Desde ahí, cada fase debe producir un instalador nuevo en Releases.
7. Interfaz en **español**, tema oscuro parecido a TradingView.
