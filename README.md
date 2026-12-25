# Backtester de futuros USDⓈ-M (DOGEUSDT, BTCUSDT, XRPUSDT, TRXUSDT…)

Programa de escritorio para Windows (compatible con Windows 8/8.1 de 64 bits) para ver velas de los futuros perpetuos de Binance y probar estrategias al estilo del «Probador de estrategias» de TradingView.

El plan completo está en [`PLAN.md`](PLAN.md) y los requisitos originales en [`PROMPT_backtester.md`](PROMPT_backtester.md).

## Instalar (usuario)

1. Ve a **Releases** en este repositorio y descarga `Instalador_Backtester.exe` de la versión más reciente.
2. Ábrelo. Si Windows SmartScreen avisa, pulsa **Más información → Ejecutar de todas formas**. El programa no está firmado digitalmente.
3. El instalador crea accesos directos en el escritorio y en el menú Inicio. Si a tu PC le falta **Microsoft Edge WebView2** o **.NET Framework 4.8**, también los instala (para eso necesita internet).
4. Abre **Backtester** desde el acceso directo.

Si la ventana propia no se puede abrir, el programa se abre en tu navegador predeterminado y se cierra solo cuando cierras esa pestaña.

**Dónde guarda las cosas:**
- Datos de mercado: `Documentos\Backtester\data` (se puede cambiar en «Configuración»).
- Configuración y registros: `%APPDATA%\Backtester\` (los registros están en `logs\backtester.log`; envíamelos si algo falla).

## Uso: datos

En la pestaña **Datos**:
1. Elige las fechas **Desde** y **Hasta** y marca qué quieres descargar. Las velas de 1m de futuros son la base: todas las demás temporalidades se calculan a partir de ellas.
2. Pulsa **Descargar / actualizar datos**. El programa baja **solo lo que falta**, verifica cada archivo con su CHECKSUM y lo convierte a formato binario. Puedes pausar o cancelar; al volver, retoma donde quedó.
3. La tabla **Lo que tienes descargado** muestra los rangos, huecos, duplicados y tamaño en disco, con botones para descargar lo que falta, verificar o borrar.

### Monedas

Arriba a la izquierda (en «Gráfico» y «Datos») eliges la moneda. Cada bot y cada estrategia tiene además su campo **Moneda**. Al cambiarla se ponen solos el tick, el paso de cantidad, la orden mínima y el margen de mantenimiento de esa moneda (se pueden cambiar en «Avanzado»). Los dibujos del gráfico se guardan por moneda.

Hay 12 monedas, todas **futuros perpetuos USDⓈ-M** (nada de spot): DOGE, BTC, ETH, SOL, XRP, BNB, ADA, LINK, AVAX, LTC, BCH y TRX. Se eligieron el 25-dic-2026 de los 935 pares USDT de futuros de Binance con estos criterios:
- **Historia:** cotizan en futuros desde 2020, así que tienen más de 5 años de datos, incluidas las subidas de 2021 y las caídas de 2022 (86 pares cumplen).
- **Siguen activas** en noviembre de 2026 (75 pares).
- **Volumen alto:** de 46 a más de 11 000 millones de USDT por día de media entre junio y noviembre de 2026. Mucho volumen significa poco deslizamiento y que las órdenes límite se llenan como en el backtest.
- **No son monedas estables** y no cambiaron de nombre, porque un cambio de nombre corta la historia.

Se dejaron fuera monedas con mucho volumen pero poco recomendables para empezar: ZEC (rango diario del 9,8 %, muy explosiva) y NEAR, UNI o AAVE (menos volumen que las elegidas). Se pueden agregar más adelante.

Orden mínima de Binance: 5 USDT, salvo BTC (100 USDT) y ETH (20 USDT). Si tu PC puede leer la información pública de Binance, el programa actualiza solo el tick, el paso y la orden mínima. No usa claves para eso.

Todo es del mercado de **futuros USDⓈ-M**. El programa usa solo datos públicos de Binance: no necesita tu cuenta ni claves de API, y no puede operar. En **Configuración** eliges la carpeta de datos.

### Datos preparados en la nube

Las velas de 1 s pesan mucho (100-220 MB por mes de descarga desde Binance). Por eso una tarea de GitHub Actions (`.github/workflows/datos-nube.yml`) descarga, convierte y comprime en la nube las velas de 1 m, el funding y las velas de 1 s desde 2020 (13-25 MB por mes en el caso de 1 s). Las publica en Releases como **«Datos: DOGEUSDT …»**, y tu PC puede estar apagada mientras tanto.

**Automático:** el botón **Descargar / actualizar datos** hace dos pasos:
1. Baja primero de la nube los meses completos que te falten.
2. Baja lo más reciente directo desde Binance.

Cada paquete se verifica (SHA-256) antes de importarlo. Para eso el repositorio debe ser **público**. Si no lo es, todo se baja desde Binance. Se puede desactivar en **Configuración → Paquetes de la nube**.

**Manual:** también puedes descargar los `.btpack.zip` de Releases, dejarlos en tu carpeta **Descargas** y pulsar **Datos → Importar paquetes**.

Para pedir otro rango, cambia `datos/solicitud.json` (o ejecuta el workflow a mano desde **Actions**).

## Uso: gráfico con indicadores

En la pestaña **Gráfico**:
- Elige la temporalidad arriba (1m a 1D). Al arrastrar el gráfico hacia la izquierda se cargan velas más antiguas.
- **ƒx Indicadores** agrega indicadores (EMA, SMA, Bollinger, VWAP y Volumen van sobre el precio; RSI, MACD, Estocástico, ATR y ADX van en un panel aparte). Se puede repetir el mismo indicador con otros valores, hasta 12.
- Pasa el mouse sobre el nombre de un indicador (arriba a la izquierda) para **ocultarlo (◉)**, **configurarlo (⚙)** o **quitarlo (✕)**. En la configuración se cambian los parámetros, el color y el grosor de cada línea. Doble clic en el nombre también abre la configuración.
- **RSI como en TradingView**: en Parámetros eliges el suavizado (Ninguno, SMA, SMA + Bandas de Bollinger, EMA, SMMA (RMA), WMA, VWMA), su longitud y la desviación de las bandas. En Estilo cambias los colores, los **niveles** (70/50/30 por defecto; puedes agregar 80, 20 u otros, cada uno con su color, tipo de línea y casilla para mostrarlo), el fondo entre bandas y el relleno degradado de sobrecompra/sobreventa. Los osciladores (Estocástico, ADX, MACD, ATR) también aceptan niveles.
- **Pantalla completa de un indicador**: el botón **⛶** junto al nombre de un indicador de panel (RSI, MACD…) lo muestra solo, ocupando todo el gráfico; **🗗** o la tecla Esc vuelven al gráfico normal.
- **Varias temporalidades a la vez**: en la pestaña **Temporalidades** de cualquier indicador marcas, por ejemplo, 5m, 1h y 4h, y se dibujan juntas en el mismo panel, cada una con su color, para ver dónde se cruzan o se alinean. Por defecto cada temporalidad mayor se dibuja en **diagonal**: une con una línea inclinada el valor de cada cierre (por ejemplo de 18:00 a 19:00 en 1 h) y las menores se mueven dentro. Cada cierre se marca con un punto (se puede quitar) y también se puede elegir «Escalones». El valor real de 1 h solo se conoce al cerrar la hora (como `request.security` de TradingView); la diagonal es solo el dibujo.
- Los indicadores usan las mismas fórmulas que TradingView y la misma disposición se recuerda al volver a abrir el programa.

## Uso: bots de grid

En la pestaña **Bots de grid**:
1. Pulsa **＋ Nuevo bot de grid** y define:
   - las fechas;
   - el rango (precio inferior y superior), la cantidad de grids y el espaciado;
   - la dirección (neutral, long o short);
   - la inversión y el apalancamiento.
2. Opcional: precio de activación y topes para detenerse. En **Avanzado** están las comisiones, la regla de llenado y el margen de mantenimiento.
3. Pulsa **▶ Guardar y probar**. Verás:
   - el resumen (rentable o no, ganancia del grid, comisiones, funding, drawdown, liquidación);
   - la curva de capital y la de drawdown;
   - el precio con los niveles del grid;
   - la lista de todas las operaciones, exportable a CSV.

Los bots se guardan en `%APPDATA%\Backtester\bots` y se pueden editar, duplicar y volver a probar. Las reglas exactas de la simulación están en [`docs/MOTOR_GRID.md`](docs/MOTOR_GRID.md).

## Uso: estrategias (modo manual)

En la pestaña **Estrategias**:
1. Pulsa **＋ Nueva estrategia** y elige las fechas, la temporalidad de las señales y si opera long, short o ambos.
2. Agrega hasta 5 indicadores (EMA, SMA, RSI, Bollinger, MACD, Estocástico, ATR, VWAP, ADX/DMI, Volumen); se puede repetir el mismo tipo con otros periodos.
3. Arma las reglas en los 4 grupos (entrada/salida long y short) con condiciones Y/O: «es mayor que», «es menor que», «cruza hacia arriba», «cruza hacia abajo» y «está entre», comparando contra un número, el precio u otro indicador.
4. Define el capital, el apalancamiento, el tamaño de cada operación y, si quieres, stop loss, take profit y trailing stop (en %, puntos o veces el ATR).
5. Pulsa **▶ Correr estrategia**. Verás el resumen al estilo de TradingView (beneficio neto, factor de beneficio, aciertos, drawdown, Sharpe, comparación con comprar y mantener), el desglose long/short, la curva de capital, el gráfico con los indicadores y la lista de operaciones (clic para verla en el gráfico, exportable a CSV).

Las estrategias se guardan por nombre en `%APPDATA%\Backtester\estrategias`. Las reglas exactas (señal al cierre y ejecución en la apertura siguiente, SL/TP con velas de 1 s, liquidación, funding) están en [`docs/MOTOR_ESTRATEGIAS.md`](docs/MOTOR_ESTRATEGIAS.md).

La validación del resampling y la medición de las velas de 1 s están en [`docs/VALIDACION_DATOS.md`](docs/VALIDACION_DATOS.md).

### Exportar análisis completo

En la lista de operaciones, **⇩ Exportar análisis completo** guarda en *Descargas* un `.zip` con la estrategia,
el resultado, la curva de capital, cada operación con su máximo a favor / en contra (precio, % y momento), el valor
de los indicadores en la entrada, en el máximo y en la salida, las velas de cada operación con sus indicadores, la
última optimización y una simulación aproximada de salidas alternativas (take profit fijo, break-even y trailing).

### Stop a break-even

Cuando la operación va ganando la distancia indicada (%, puntos o ATR), el stop pasa al precio de entrada más las
comisiones. La salida aparece como «break-even». También se puede optimizar.

### Recompras (DCA)

En el editor de la estrategia, **Recompras (DCA)** es una tabla: cada fila es una recompra con su margen en USDT y
la distancia (%) desde el precio de la primera entrada a la que se activa. Van en orden. Al lado se calcula el
margen total, el precio promedio y la liquidación después de cada compra, y se marca en rojo si la posición se
liquidaría antes de llegar a la recompra siguiente. La regla «Recompra long/short» es opcional: vacía, se recompra
solo por distancia. SL, TP y break-even se recalculan desde el precio promedio. Funciona igual en la cuenta demo y
cada margen y distancia se puede optimizar.

- **Tipo de orden.** *Orden límite* (por defecto): al abrir la operación quedan puestas las órdenes de compra a
  cada distancia y se llenan dentro de la vela, a su precio y con comisión maker, aunque el precio pase muy
  rápido. *A mercado al cierre*: la distancia se revisa al cierre y se compra en la apertura siguiente (solo en
  este modo se usa la regla «Recompra long/short»).
- **Margen en USDT o en % del capital** que había al abrir la operación (así las recompras crecen con las
  ganancias, igual que la entrada en %).
- La tabla y el resultado muestran **hasta qué caída aguanta** la posición con todas las recompras hechas.
- Margen aislado: la pérdida abierta de la posición no resta del saldo libre para recomprar.

### Divergencias del RSI y tendencia

Indicador **«Divergencias del RSI (tendencia)»** (en el gráfico y en las estrategias):

- **Divergencia alcista** (verde): el precio hace un mínimo más bajo y el RSI un mínimo más alto. **Bajista** (roja): el precio hace un máximo más alto y el RSI un máximo más bajo. Se comparan dos picos del RSI unidos por una línea que el RSI no atraviesa entre ellos (como se dibuja a mano). Un pico se confirma 5 velas después (no mira el futuro).
- **Cambio de tendencia** (flecha): después de una divergencia, cuando el RSI cruza su EMA (200 por defecto) en la misma dirección.
- Valores por defecto: RSI 28, EMA 200, 5 velas a cada lado del pico, hasta 60 velas entre picos y hasta 60 velas para cruzar la EMA.
- En las reglas: `tendencia` vale 1 (alcista), −1 (bajista) o 0; `div_alcista` / `div_bajista` valen 1 en la vela en que se confirma la divergencia.
- **Precio de la divergencia:** por defecto compara los **cierres** de las velas (desde la v0.9.2); las mechas dan divergencias falsas. La opción «Mechas (mínimo / máximo)» deja el cálculo anterior.
- **Fin de la tendencia:** por defecto dura hasta la señal contraria. Con «Neutral si el cierre rompe el mínimo/máximo de la divergencia», la tendencia pasa a 0 cuando una vela cierra por debajo del mínimo de la divergencia alcista (o por encima del máximo de la bajista): el patrón quedó invalidado. Es la opción que mejor resultado dio en DOGE. También hay dos variantes por cruce de la EMA en contra (dieron peor resultado).

**Temporalidad propia de un indicador:** en una estrategia, cada indicador puede usar una temporalidad mayor que la de la estrategia. Ejemplo: estrategia en 1m que solo compra si la tendencia del diario es alcista. Cada vela ve el valor de la última vela mayor ya cerrada. También funciona en la cuenta demo.

### Dibujos en el gráfico

A la izquierda del gráfico hay una barra como la de TradingView: línea de tendencia, rayo, línea extendida,
horizontal, vertical, canal paralelo, rectángulo y **medir** (precio, % y velas entre dos puntos). Con el
**imán** (🧲) cada punto se pega a la apertura, máximo, mínimo o cierre de la vela. Con el cursor se elige un
dibujo para moverlo, cambiarle el color o el grosor, o borrarlo (Supr). Los dibujos se guardan y se ven en
todas las temporalidades. La leyenda muestra además el cambio de cada vela respecto al cierre anterior (en
precio y en %) y su rango.

### Cuenta demo

La pestaña **Cuenta demo** corre una estrategia guardada en Binance Demo Trading (dinero de prueba): con
«Como en la estrategia» usa su tamaño y sus recompras sobre el capital que le asignes. Solo usa las claves
de la cuenta demo; no puede operar con dinero real.

### Grid en el gráfico

Al crear o editar un bot de grid, «Ver el grid en el gráfico» dibuja el recuadro del rango (entre las fechas del
bot) con sus niveles, los topes, el precio de activación y la liquidación estimada sobre las velas.

### Optimizador

Debajo del editor de cada estrategia guardada está el **Optimizador**:

1. Marca los valores que quieres variar (periodos de indicadores, números de las reglas, apalancamiento,
   stop loss, take profit…) y pon *desde*, *hasta* y *paso*. Como máximo 3000 combinaciones y 6 valores.
2. Elige qué buscar (por defecto *ganancia ÷ drawdown*), el mínimo de operaciones y si se descartan las
   combinaciones que se liquidan.
3. El periodo se parte en dos (70 % / 30 % por defecto): con la primera parte se ordenan las combinaciones y
   las 20 mejores se comprueban en la segunda, con datos que el optimizador no vio.
4. «Usar» guarda una copia *(optimizada)* con esos valores; córrela normal para verla con velas de 1 s.

El optimizador usa velas de 1 minuto dentro de cada vela para ir más rápido.

## Desarrollo

Requisitos: Python 3.11 y Node.js 20.

```bash
python -m venv .venv
```

```bash
.venv/bin/pip install -r requirements-dev.txt
```

En Windows, la ruta es `.venv\Scripts\pip`.

```bash
python dev.py
```

`dev.py` arranca la API en `http://127.0.0.1:8765` y la interfaz con recarga en caliente en `http://localhost:5173`.

Pruebas:

```bash
python -m pytest -q
```

Para ejecutar el programa como lo hace el instalador (después de `npm run build` en `frontend/`):

```bash
python backend/run.py
```

Agrega `--browser` para forzar que se abra en el navegador.

## Generar de nuevo el instalador

El instalador lo compila GitHub Actions en una máquina Windows (`.github/workflows/release.yml`):

- **Versión publicada (automática):** sube la versión en `backend/backtester/__init__.py` y haz push a una rama `claude/**`. Si esa versión todavía no tiene Release, el workflow la publica.
- **Versión publicada (con tag):** también puedes crear un tag a mano:

  ```bash
  git tag v0.0.2
  ```

  ```bash
  git push origin v0.0.2
  ```

  El workflow publica `Instalador_Backtester.exe` en **Releases**.
- **Prueba sin publicar:** cada push a una rama `claude/**`, o una ejecución manual desde la pestaña **Actions**, genera el instalador como artefacto descargable de esa ejecución.

El proceso:
1. Compila la interfaz con Vite para Chromium 109.
2. Instala Python 3.11 y ejecuta las pruebas.
3. Empaqueta con PyInstaller y ejecuta una prueba de humo del `.exe`: la API responde, Numba funciona y hace una descarga real de un mes de datos.
4. Crea el instalador con Inno Setup, incluyendo el Universal CRT y los instaladores web de WebView2 y .NET 4.8 para Windows 8.1.

## Estructura

```
backend/backtester/        paquete Python: API, lanzador
backend/backtester/engine/ motor de backtest (bot de grid y estrategias por señales)
backend/backtester/ta/     indicadores con las fórmulas de TradingView
backend/backtester/data/   gestor de datos: descarga, verificación, almacenamiento binario, índice, resampling
backend/backtester/tools/  herramientas (validación del resampling)
backend/tests/        pruebas automáticas (pytest)
frontend/             interfaz React + Vite + Lightweight Charts
packaging/            PyInstaller (.spec), Inno Setup (.iss), ícono
.github/workflows/    pruebas e instalador
```
