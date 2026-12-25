# Cómo simula el programa un bot de grid de futuros

Este documento explica, regla por regla, qué hace el motor (`backend/backtester/engine/`). Sirve para saber qué tan cerca está el resultado de lo que haría Binance.

## 1. Qué precio usa cada cosa

| Qué pasa | Precio | Datos |
|---|---|---|
| Se llena una orden del grid (límite) | **Último precio** (operaciones reales) | Velas de 1 s hechas con aggTrades. En los días sin 1 s, velas de 1 m |
| Liquidación | **Precio de marca** | Velas de marca de 1 m. Si faltan, el último precio y la etiqueta «estimación» |
| Pago de funding | Posición × **precio de marca** × tasa | Tasa de funding + vela de marca de ese minuto |
| Topes «detener si baja / sube a» | Tú eliges: último precio o precio de marca | — |

## 2. El grid

- **Niveles:** de *inferior* a *superior*, con *N* grids, se crean *N + 1* niveles. Con espaciado aritmético todos están a la misma distancia en precio; con geométrico, al mismo porcentaje. Cada nivel se redondea al tick (0,00001 en DOGE).
- **Cantidad por orden:** como Binance: coeficiente × inversión × apalancamiento ÷ suma de los precios de todos los niveles. Se redondea hacia abajo a 1 DOGE. Todas las órdenes tienen la misma cantidad.
  - Con coeficiente 0,8 coincide con la app de Binance. Ejemplo: neutral, 0,04–0,05, 2 grids geométrico, 0,35 USDT, 75x → 155 DOGE.
  - En «Avanzado» se puede escribir la cantidad exacta que muestra Binance.
- **Casillas:** entre cada par de niveles hay una casilla con una sola orden. Puede ser una compra en el nivel de abajo o una venta en el nivel de arriba. Cuando se llena la compra, se pone la venta un nivel arriba, y al revés.
- **Al arrancar:** como Binance, el nivel **más cercano** al precio queda sin orden. Los de abajo tienen compras y los de arriba, ventas.
- **Dirección:**
  - **Neutral:** empieza sin posición.
  - **Long / short sin posición inicial** (por defecto; es como se usa con Binance): el bot arranca sin posición.
    - En long pone solo las compras de abajo. Cuando se llena una, pone su venta un nivel arriba.
    - Si el precio sube por encima del precio inicial, el hueco (el nivel sin orden) sube con él y cada nivel que queda debajo del precio recibe su compra. Así esos niveles también operan. Comprobado con un bot real de Binance (15-oct-2026: 72 ciclos y +0,79 USDT en Binance; 72 ciclos y +0,81 USDT en el programa). Hasta la v0.9.0 esos niveles quedaban apagados y el programa contaba menos ciclos.
    - En short es al revés.
  - **Long / short con posición inicial** (opción «Abrir posición inicial a mercado»): long compra a mercado (taker) lo que corresponde a las ventas de arriba; short vende a mercado lo que corresponde a las compras de abajo.

## 3. Cuándo se llena una orden

- **Conservador (por defecto):** el precio tiene que pasar el nivel al menos 1 tick. Tocarlo justo no basta, porque en la realidad puede haber otras órdenes antes que la tuya en la fila.
- **Optimista:** basta con tocar el nivel.
- La orden se llena **al precio del nivel** y paga **comisión maker**. Aunque el precio salte por encima del nivel, una orden límite que ya estaba en el libro se ejecuta a su propio precio.

## 4. Recorrido del precio dentro de cada vela

Una vela solo dice apertura, máximo, mínimo y cierre, no el orden en que ocurrieron. El motor recorre:

cierre anterior → apertura → el extremo más cercano a la apertura → el otro extremo → cierre

Es la misma regla que usa TradingView. El tramo «cierre anterior → apertura» importa: si entre dos velas el precio saltó, las órdenes que estaban en medio se llenan.

Con **velas de 1 s** la duda del orden casi desaparece. Con velas de 1 m puede haber diferencias en minutos muy movidos, y por eso el resultado avisa cuántos días se simularon con 1 m.

La simulación se comprobó contra una versión «a la fuerza bruta» que maneja cada orden por separado: dan exactamente las mismas operaciones (`backend/tests/test_grid.py`).

## 5. Topes, activación y final

- **Precio de activación:** el bot no hace nada hasta que el precio toca ese valor. Arranca ahí.
- **Detener si baja a / sube a:** cierra toda la posición a mercado (comisión taker y deslizamiento) y el bot se detiene. Si el precio saltó más allá del tope, se cierra al precio del salto.
- **Final de la prueba:** por defecto la posición se cierra a mercado. También puede dejarse abierta y contarse como no realizada.

## 6. Liquidación (estimada)

En cada vela se calcula el capital con el peor precio de marca de ese minuto: el mínimo si estás en long, el máximo si estás en short.

- **Capital** = inversión + PnL realizado − comisiones + funding + PnL no realizado.
- Si ese capital queda por debajo del margen de mantenimiento (0,65 % del valor de la posición por defecto; comprobado con la app de Binance para DOGE), el bot se liquida y **se pierde toda la inversión**.

**Ojo: no es la liquidación de una orden normal.**
- En un bot de grid, el margen es **toda la inversión**, y la posición no está completa al arrancar: crece a medida que el precio va en contra y se llenan las órdenes.
- Por eso, con el mismo apalancamiento, el bot se liquida mucho más lejos. Ejemplo: grid long con 20x, 10 grids de 0,09 a 0,11, arrancando en 0,10 → liquidación estimada a −7,2 %. Una orden normal con 20x se liquida a −4,5 % aproximadamente.
- Al armar el bot, el programa muestra la **liquidación estimada** como lo hace Binance: camina el precio en contra, nivel por nivel, sin rebotes y sin contar comisiones. Con el ejemplo de arriba da 0,03799 (long) y 0,05192 (short), igual que la app (`test_matches_binance_screen`). Esa estimación da exactamente el mismo precio que la simulación cuando el precio cae sin rebotar (`test_estimated_liquidation_matches_backtest`).

**Cómo calcula Binance el «Precio de Liq. estimado» al crear el bot** (comprobado con tres capturas de la app, ver `test_matches_binance_screen*`):
- Supone que se llenan **todas las órdenes en contra**, cada una a su precio: en long, todas las compras de abajo; en short, todas las ventas de arriba; en neutral, los dos lados.
- **No cuenta** la posición que el bot abre al arrancar.
- Si con eso no alcanza a perder el margen, muestra **0**.

| Captura | Binance | Programa |
|---|---|---|
| Neutral, 0,04–0,05, 2 grids, 0,35 USDT, 75x | 0,03799 / 0,05192 | 0,03799 / 0,05192 |
| Long, 0,04–0,06, 10 grids, 50,5 USDT, 2x | 0 | 0 |
| Long, 0,03449–0,06, 20 grids, 50,5 USDT, 5x | 0,02240 | 0,02241 |

Sin posición inicial (el modo por defecto), ese número es el riesgo real si el precio va en contra sin rebotar. Si activas la posición inicial, **puede quedar más lejos que la liquidación real**, porque no la cuenta. Por eso el programa también muestra el **peor caso**: posición inicial más todas las órdenes en contra, siguiendo el precio nivel por nivel. La simulación no usa ninguna de las dos estimaciones: revisa en cada vela la posición real de ese momento.

Binance usa niveles de margen de mantenimiento según el tamaño de la posición. Para posiciones grandes, ajusta el porcentaje en «Avanzado».

## 7. Funding

En cada hora de funding (normalmente cada 8 h) se aplica:

pago = − posición × precio de marca × tasa

Con tasa positiva, los long pagan y los short cobran.

## 8. Resultados

- **Ganancia del grid:** cantidad × distancia entre niveles por cada ciclo completo de una casilla (compra y venta, o venta y compra). Es bruta: las comisiones se muestran aparte.
- **PnL realizado:** se calcula con precio medio, como lo muestra Binance.
- **Drawdown:** caída desde el máximo de capital anterior. El peor momento de cada vela se mide con el **precio de marca**, igual que Binance calcula el PnL no realizado y la liquidación. Así, una mecha del último precio que no liquida no infla el drawdown. Si no hay precio de marca, se usa el último precio.
- **Curva de capital:** un punto por hora (o menos, si la prueba es muy larga).

## 9. Lo que no se simula

- La posición en la fila del libro de órdenes, más allá de la regla de «pasar 1 tick».
- Las órdenes rechazadas por Binance (por ejemplo, por debajo del mínimo de 5 USDT). El programa avisa si tus órdenes son más chicas.
- Los cambios de niveles de margen o de comisiones a lo largo del tiempo.
