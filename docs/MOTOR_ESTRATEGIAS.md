# Motor de estrategias por señales (modo manual)

Este documento explica cómo el programa simula una estrategia de la pestaña **Estrategias**. Las mismas reglas valen para el modo código (fase 5), que va a usar este mismo motor.

## 1. Datos

- **Velas de la estrategia:** son las de la temporalidad elegida (1m a 1D), armadas a partir de las velas de 1m de futuros USDⓈ-M de Binance. Sobre estas velas se calculan los indicadores y se revisan las reglas.
- **Calentamiento:** se cargan velas anteriores a la fecha de inicio (al menos 500, o 10 veces el periodo más largo). Así los indicadores ya tienen valor desde el primer día, como en TradingView. Si no hay datos antes del inicio, el programa lo avisa.
- **Velas finas:** sirven para ver qué pasó *dentro* de cada vela.
  - Se usan las velas de 1 s cuando existen; si no, las de 1m.
  - Si tampoco hay velas de 1m, se usa la propia vela de la estrategia.
  - La opción «Usar solo velas de 1 m» en **Avanzado** acelera la prueba, a costa de precisión.
- **Precio de marca (1m):** solo se usa para la liquidación.
- **Funding:** las tasas históricas de Binance.

## 2. Indicadores

Usan las fórmulas de TradingView (Pine Script v5):

| Indicador | Fórmula |
|---|---|
| EMA | `ta.ema`: alfa = 2/(n+1); el primer valor es la SMA de las primeras n velas |
| SMA | `ta.sma` |
| RSI | `ta.rsi`: suavizado de Wilder (RMA) de las subidas y bajadas |
| Bollinger | `ta.bb`: SMA ± k × desviación estándar **poblacional** |
| MACD | EMA rápida − EMA lenta; la señal es la EMA del MACD; el histograma es MACD − señal |
| Estocástico | %K = SMA(100 × (cierre − mínimo n)/(máximo n − mínimo n), suavizado); %D = SMA(%K) |
| ATR | `ta.atr`: RMA del rango verdadero (en la primera vela: máximo − mínimo) |
| ADX / DMI | `ta.dmi`: +DI, −DI y ADX con RMA |
| VWAP | `ta.vwap`: se reinicia cada día a las 00:00 UTC |
| Volumen | el volumen de la vela y su media simple |

Mientras un indicador «se calienta», no tiene valor. Cualquier condición que lo use es falsa en esas velas.

## 3. Reglas

- Hay cuatro grupos: entrada long, salida long, entrada short y salida short.
- Cada grupo tiene hasta 10 condiciones, unidas con **Y** (todas) u **O** (alguna).
- Un grupo vacío nunca se activa.
- Cada condición compara un indicador o un precio con un número, con un precio o con otro indicador.

| Operador | Se cumple cuando… |
|---|---|
| es mayor que / es menor que | en el cierre de la vela |
| cruza hacia arriba | A > B en esta vela y A ≤ B en la anterior (`ta.crossover`) |
| cruza hacia abajo | A < B en esta vela y A ≥ B en la anterior (`ta.crossunder`) |
| está entre | A queda entre los dos límites, incluidos, sin importar el orden en que se escriban |

## 4. Ejecución (sin mirar el futuro)

1. Las reglas se evalúan con el **cierre de la vela i**, usando solo datos hasta ese momento.
2. La orden se ejecuta a **mercado en la apertura de la vela i+1**:
   - el precio se mueve con el deslizamiento en contra;
   - se cobra la comisión taker.
3. Solo hay **una posición a la vez**.
   - Con un long abierto, una entrada short lo cierra y abre el short en el mismo precio (motivo «señal contraria»).
   - Si no hay entrada short, una salida long lo cierra (motivo «señal de salida»).
   - El short funciona igual, al revés.
4. Si en la misma vela se activan a la vez la entrada long y la entrada short sin posición abierta, no se hace nada.
5. **Operar solo long / solo short:** se ignoran las entradas del otro lado.
6. Hay una prueba automática que lo comprueba: si se cambian las velas desde un momento en adelante, ninguna operación que cerró antes de ese momento cambia.

## 5. Tamaño, apalancamiento y liquidación

- **Tamaño** (margen aislado):
  - % del capital: el margen es ese % del capital del momento.
  - USDT: el margen es fijo.
  - DOGE: la cantidad es fija.
- El tamaño de la posición es margen × apalancamiento. La cantidad se redondea hacia abajo al paso (1 DOGE).
- Si la orden vale menos de **5 USDT** (el mínimo de Binance) o no alcanza el capital, la entrada no se hace y el resultado lo avisa.
- **Precio de liquidación** (margen aislado, margen de mantenimiento m):
  - long: (cantidad × entrada − margen) ÷ (cantidad × (1 − m))
  - short: (margen + cantidad × entrada) ÷ (cantidad × (1 + m))
- Se revisa al final de cada minuto con el **peor precio de marca** de ese minuto.
  - Si falta el precio de marca, se usa el último precio y la operación queda marcada.
- Si hay liquidación, se pierde todo el margen de esa operación, más la comisión de entrada.

## 6. Stop loss, take profit y trailing stop

### Distancias

- **%:** porcentaje del precio de entrada.
- **Puntos:** USDT de precio.
- **× ATR:** múltiplos del ATR de la vela de la señal.

Todas se miden desde el precio de entrada (ya con deslizamiento).

### Tipos de orden

| Orden | Cómo se ejecuta | Comisión |
|---|---|---|
| Stop loss | orden stop a mercado: precio del stop con deslizamiento en contra | taker |
| Take profit, por defecto | orden límite al precio del TP, sin deslizamiento. Con «Conservador» el precio tiene que pasarlo 1 tick; con «Optimista» basta con tocarlo | maker |
| Take profit «a mercado» | como el stop loss | taker |
| Trailing stop | sigue al mejor precio desde la entrada a la distancia elegida; solo se mueve a favor | taker |

Si también hay un SL fijo, manda el más ajustado de los dos.

### Huecos

Si una vela fina abre más allá del stop o del TP (por ejemplo, después de un hueco), la orden se ejecuta en esa apertura.

### Recorrido dentro de la vela

- Cada vela fina se recorre así: apertura → el extremo más cercano → el otro extremo → cierre.
- Con velas de 1 s, el orden de los precios es prácticamente el real.

### Regla conservadora

- **Cuándo se aplica:** en una vela fina que **no es de 1 s** y que toca a la vez el stop y el take profit.
- **Qué se asume:** que primero tocó el stop.
- **Cómo se ve:** la operación queda marcada con ⚠ en la lista y el resumen dice cuántas fueron.

## 7. Funding

- **Cuándo:** se cobra o se paga solo si la posición está abierta en la hora exacta del funding.
- **Fórmula:** −lado × cantidad × precio de marca × tasa. El long paga cuando la tasa es positiva y el short la cobra.
- **Precio:** el de marca de ese minuto; si no hay, el último precio.
- **Desactivar:** se puede apagar en **Avanzado**.

## 8. Fin de la prueba

Por defecto, la posición que quede abierta se cierra a mercado en el cierre de la última vela (motivo «fin de la prueba»). Si se elige dejarla abierta, su resultado no realizado se muestra aparte.

## 9. Resultados

Se calculan como en el «Strategy Tester» de TradingView:

| Resultado | Cómo se calcula |
|---|---|
| Beneficio neto | capital final − capital inicial; incluye comisiones y funding |
| Factor de beneficio | ganancias brutas ÷ pérdidas brutas (las operaciones en 0 cuentan como pérdidas) |
| Porcentaje de aciertos, operación promedio, ganancia y pérdida promedio, mayor ganancia y mayor pérdida | sobre la lista de operaciones |
| Drawdown máximo | caída del capital desde su máximo anterior, medida con el **peor precio dentro de cada vela** mientras hay una posición abierta |
| Sharpe y Sortino | con los rendimientos **mensuales** del capital, sin tasa libre de riesgo |
| Comprar y mantener | cuánto habría ganado el capital comprando DOGE en la primera apertura y vendiendo en el último cierre, sin apalancamiento. La línea amarilla del gráfico de capital lo muestra |

- **Desglose:** todo lo anterior también se muestra por separado para los long y los short.
- **Columnas de la lista de operaciones:**
  - resultado en USDT y en % sobre el margen;
  - máximo a favor y en contra durante la operación;
  - velas que duró;
  - motivo de salida;
  - acumulado.
- Al hacer clic en una operación, el gráfico salta a ella y muestra los indicadores.
- La lista se exporta a CSV (separador «;» y coma decimal, para Excel en español).
