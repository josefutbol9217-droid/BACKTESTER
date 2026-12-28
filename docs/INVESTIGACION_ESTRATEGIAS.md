# Investigación de estrategias — DOGEUSDT futuros (USDⓈ-M)

Bitácora de lo que se ha probado con datos reales, qué funciona y qué no. Se va completando con cada prueba.
Última actualización: 25 de diciembre de 2026 (stop loss y RSI de 5 min).

## 1. Objetivo y reglas del juego

- **Meta:** una estrategia que opere a diario o semanal, siempre a favor de la tendencia, y dé un porcentaje
  estable sobre el capital invertido.
- **Solo futuros** (nada de spot). Margen **aislado**, apalancamiento **entero** (Binance no acepta decimales).
- **Seguridad:** el programa nunca necesita la cuenta real. Las pruebas en vivo son en la **cuenta demo**
  (demo-fapi.binance.com). Dinero real solo cuando se decida, con claves sin permiso de retiro, IP restringida,
  límites por estrategia, pérdida máxima diaria y botón de parada.
- No se usa margen cruzado.

## 2. Datos y cómo se valida una estrategia

- Velas de 1 minuto de DOGEUSDT perpetuo desde julio de 2020 + funding (data.binance.vision).
- Comisiones reales: maker 0,02 %, taker 0,05 %, deslizamiento 0,02 %, funding cobrado/pagado.
- Las señales se calculan al cierre de la vela y se ejecutan en la apertura siguiente (sin mirar el futuro).
- **Cómo se valida algo:**
  1. **Búsqueda / comprobación:** se optimiza en el periodo viejo (≈70 %) y se comprueba en el nuevo (≈30 %).
     Si pierde en la comprobación, se descarta.
  2. **Valores vecinos:** si solo gana con un número exacto (RSI 17 sí, 16 y 18 no), es casualidad.
  3. **Sin las mejores operaciones:** si al quitar las 1–3 mejores operaciones pasa a perder, depende de la suerte.
  4. **Peor caída (drawdown)** y si se habría liquidado.

## 3. Lo que FUNCIONA

### 3.1 Tendencia del diario: divergencia + cruce de la EMA del RSI (el patrón principal)

Regla (indicador «Divergencias del RSI (tendencia)» del programa, desde la v0.8.0):

1. **Divergencia** en el diario. Alcista: el precio hace un mínimo más bajo y el RSI un mínimo más alto.
   Bajista: el precio hace un máximo más alto y el RSI uno más bajo. Picos de 5 velas a cada lado, hasta 60 velas
   entre picos, unidos por una línea que el RSI no atraviesa.
2. **Confirmación:** el RSI cruza su **EMA 200** en la misma dirección (como mucho 60 velas después).
3. La tendencia se mantiene hasta la señal contraria.

| Prueba (diario, desde 2021) | Resultado |
|---|---|
| RSI 28 + EMA 200 | 13 cambios de tendencia, **9 de 12 aciertos**, capital ×14 sin apalancamiento (comprar y mantener: ×0,85) |
| RSI 21 / 24 / 28 con EMA 100 / 150 / 200 / 250 | Todas entre **×12 y ×24**, 9–12 aciertos de 12–15 → no es casualidad |
| Solo desde 2024 (RSI 21–28) | ×30 a ×33, 9–10 aciertos de 11–12 |
| Solo el cruce RSI/EMA, **sin** divergencia | Pierde (×0,33 con RSI 28) → la divergencia es lo que hace funcionar el patrón |
| Mismo patrón en **4 horas** | No sirve: acierta la mitad, demasiadas señales falsas |

Cambios de tendencia detectados (RSI 28, EMA 200): bajista 12-may-2021 · alcista 05-oct-2021 · bajista 03-abr-2024 ·
alcista 23-ago-2024 · bajista 17-dic-2024 · alcista 22-abr-2025 · bajista 30-may-2025 · alcista 07-sep-2025 ·
bajista 22-sep-2025 · alcista 02-ene-2026 · bajista 26-may-2026 · alcista 11-ago-2026 · bajista 08-oct-2026.

**Cuidado:** son pocos casos (13 en 5 años). Algunas tendencias aguantaron caídas en contra del 40–80 % antes de
acertar (el long de octubre 2021 duró hasta abril 2024 con −80 %). Sirve para saber **la dirección**, no para entrar
con todo apalancado.

**Período del RSI según la moneda** (observación en TradingView, falta comprobar con datos): DOGE funciona con
**28**, BTC con **42**. Cada moneda necesita su propio periodo.

### 3.2 Bots de grid guiados por la tendencia del diario

Cada tramo de tendencia: un bot nuevo de 100 USDT, rango centrado en el precio de arranque, 40 niveles,
**con posición inicial**, cerrado al cambiar la tendencia (13 tramos, mayo 2021 → nov 2026).

| Bot | Total (13 tramos × 100 USDT) |
|---|---|
| **A favor de la tendencia, ±50 %, ×2, sin stop** | **+273 USDT**, 11 de 13 tramos ganadores, ninguno liquidado |
| A favor, ±30 %, ×2, sin stop | +247 |
| A favor, ±30 %, ×3, con stop | +146 |
| A favor, ±30 %, ×2, con stop | +97 |
| A favor **sin posición inicial** | +174 (±50 %) / +57 (±30 % con stop) — antes ≈ 0 por el error del motor corregido en v0.9.1 |
| Neutral siempre | −78 (×2) / −118 (×3) |
| En contra de la tendencia | −256 (×2) / −384 (×3) |

- Grid short en tendencia bajista: ganó los 7 tramos. Grid long en alcista: 4 de 6 ganadores.
- Desde diciembre 2024: +129 USDT en 9 tramos.
- **La posición inicial ayuda mucho** (+357 con ella vs +174 sin ella, ±50 % ×2, salida por invalidación del precio).
- Riesgo: el tramo alcista 2021–2024 tuvo −80 % en contra; con ×3 o rango estrecho se habría liquidado.

### 3.3 Operar la tendencia del diario directamente (swing)

Long al cambiar a alcista, short al cambiar a bajista, todo el capital:

| | 2021–2024 | 2025–2026 | Total | Peor caída |
|---|---|---|---|---|
| ×1 sin stop | +268 % | +183 % | **+918 %** (13 op.) | 90 % |
| ×1 stop 30 % | +213 % | +136 % | +623 % | 84 % |
| ×2 o ×3 | se liquida en 2021–2022 | | | |

Gana en los dos periodos, pero solo sin apalancamiento. El problema es la salida (se espera a la señal contraria).

### 3.4 RSI de 1 minuto para comprar pánicos (solo long)

| Versión | Resultado |
|---|---|
| RSI 14 <10 / >80, SL 5 %, 1 USDT ×10, capital 20 | +28 USDT 2020–2026, ~49 operaciones/año (1 por semana), todos los años positivos; +7 sin las 3 mejores |
| RSI 19 <10 / >80, SL 5 %, igual | +30,9 USDT, 99 operaciones |
| Cascada 1m → 3m (si no hay señal en 1m, mirar 3m) | Algo mejor: +20,5 / +11,2 vs +17,6 / +10,7 (búsqueda / comprobación), 13 % más operaciones |
| RSI 14 <10 / >80, SL 4 %, 100 % del capital ×4 (optimizada en la app) | +6177 % (2020–2026) pero **drawdown 84,7 %**, pérdida promedio mayor que la ganancia promedio |

Depende de pocos picos (el 10-oct-2025 dio +11,92 de los +28). Gana porque compra los pánicos.

### 3.5 Retrocesos del RSI dentro de la tendencia del diario (1h y 4h) — probado el 23-dic-2026

Long cuando el RSI (1h o 4h) baja de un nivel **y** la tendencia del diario es alcista; sale cuando el RSI sube de
otro nivel **o** la tendencia cambia. Short al revés (RSI > 100 − nivel con tendencia bajista). 100 USDT, 100 % del
capital ×1. Se probaron RSI 7/14/21, entrada 25/30/35/40, salida 55/65/75, SL no/5/10 en 1h y 4h (432 combinaciones).

| | Ganan en búsqueda (2021–2024) y comprobación (2025–2026) |
|---|---|
| **Sin** filtro de tendencia | **0 de 216** (mediana −95 % / −70 %) |
| **Con** filtro de tendencia | **58 de 216** (35 en 1h, 23 en 4h) |

- Zona más sólida: **1h, RSI 21, entrada 35–40** (8 y 6 de 9 variantes vecinas ganan). Salida 75 > 65 > 55. Sin SL o SL 10 %.
- Mejores candidatos (2021-03 → 2026-11, capital 100 compuesto):

| Versión (1h) | Total | Op./semana | Aciertos | Peor caída | Sin las 3 mejores | Años |
|---|---|---|---|---|---|---|
| RSI 7 <30 / >75, sin SL | **+517 %** | 1,7 | 67 % | 71 % | +354 % | 2021 −14 · 2022 −32 · 2023 +87 · 2024 +197 · 2025 +237 · 2026 +43 |
| RSI 21 <40 / >55, sin SL | +126 % | 1,4 | 69 % | 58 % | +69 % | 2022 −45, resto positivo |
| RSI 21 <35 / >55, SL 10 % | +105 % | 1,0 | 67 % | 51 % | +16 % | 2022 −46 |

- **El año 2022 pierde en todas:** el diario marcaba tendencia alcista (oct-2021 → abr-2024) mientras DOGE caía un 80 %.
  Cuando la tendencia del diario se equivoca, comprar retrocesos pierde. Mejorar la salida de la tendencia (idea 7.2)
  es lo que más puede mejorar esta estrategia.
- Las caídas siguen siendo grandes (50–70 %) con todo el capital ×1: hay que usar una parte del capital.

### 3.6 Fin de la tendencia por invalidación del precio (mejora todo) — probado el 23-dic-2026

La tendencia pasa a **neutral** si una vela diaria **cierra por debajo del mínimo de la divergencia alcista** (o por
encima del máximo de la bajista): el patrón quedó invalidado. Vuelve solo con una divergencia nueva + cruce.
En el programa: indicador «Divergencias del RSI», opción «Fin de la tendencia» → «Neutral si el cierre rompe…» (v0.9.0).

| Estrategia (DOGE) | Salida actual | **Invalidación por precio** |
|---|---|---|
| Swing diario ×1 (2021-03 → 2026-11) | +918 %, DD 90 % | **+2319 %**, DD 78 % (búsq +469 %, compr +334 %, DD compr 29 %) |
| Retrocesos 1h RSI 7 <30/>75 | +517 %, DD 71 % | **+1262 %**, DD 65 % (compr +269 %, DD 33 %) |
| Retrocesos 1h RSI 21 <40/>55 | +126 %, DD 58 % | **+272 %**, DD 46 % (2022: −14 en vez de −45) |
| Retrocesos 1h RSI 21 <35/>55 SL 10 | +105 %, DD 51 % | +101 %, DD 52 % (igual) |
| Grid a favor ±50 % ×2 sin stop | +273 USDT | **+356 USDT** |
| Grid a favor ±30 % ×2 con stop | +97 | **+164** |
| Grid a favor ±30 % ×3 con stop | +146 | **+246** |

- **Valores vecinos:** swing ×1 con RSI 21/24/28/32 y EMA 150/200/250 → mejora en las **12 de 12** combinaciones;
  con RSI 21–28 todas entre +1866 % y +3074 %, positivas en búsqueda y comprobación. RSI 32 es el límite.
- Corta el long equivocado de 2021-2022 el 4-dic-2021 (y los siguientes intentos alcistas de 2022 en pocas semanas).
- El grid long 2022-10 → 2024-04 pasó a +113 USDT con DD 15 % (antes +0,07 con DD 80 %).
- ×2 en el swing sigue liquidándose: el short de mayo-2021 (0,3907) tuvo una subida en contra del +49 % (0,58).
- **Lo que NO sirvió:** pasar a neutral cuando el RSI cruza su EMA en contra (swing −47 %; el RSI 28 cruza su EMA
  muy seguido: 47 cambios) y la variante que vuelve al cruzar a favor (179 cambios, +90 %).

### 3.7 Grid estrecho de un día con apalancamiento alto (el bot real del 15-oct-2026) — probado el 25-dic-2026

Bot real del usuario: long, 0,07631–0,08113 (rango 6 %), 24 grids geométricos, 11 USDT ×15, sin posición inicial,
08:54 → 17:00 UTC (hora del celular: UTC−5) → **+0,79 USDT (+7,3 %)**, 72 trades coincidentes.

**Corrección del motor (v0.9.1):** el programa daba 59 ciclos. Comparando operación por operación con los datos de
Binance (aggTrades) se encontró la causa: sin posición inicial, el motor dejaba apagados los niveles por encima del
precio de inicio, y Binance los usa (el hueco sube con el precio). Corregido: **72 ciclos y +0,81 USDT**, igual que
Binance. Los datos de 1 segundo no pierden nada frente a las operaciones una por una; las velas de 1 minuto pierden
≈7 % de los ciclos en este tipo de grid estrecho.

**El mismo bot, arrancado cada día** (motor corregido; 100 USDT, 24 grids geométricos, 24 h, sin posición inicial;
2021–24 con velas de 1 min, 2025–26 con datos de 1 s):

| Bot | Media por día (2021–24 / 2025–26) | Días ≥ +5 % | Días ≤ −10 % | Liquidado (de 2100 días) |
|---|---|---|---|---|
| Rango 6 %, ×15, long siempre (como el real) | −4,4 % / −3,8 % | 28–36 % | 19–21 % | 80 |
| Rango 6 %, ×15, a favor de la tendencia | −3,1 % / −2,1 % | 28–37 % | 16–18 % | 55 |
| Rango 12 %, ×15, a favor de la tendencia | −0,9 % / −0,6 % | 18–29 % | 8–12 % | 31 |
| Rango 12 %, ×5, a favor de la tendencia | −0,3 % / −0,1 % | 1–7 % | 3–5 % | 3 |

- La **mediana es positiva** (+2 a +3 % por día a ×15): más de la mitad de los días gana, y 1 de cada 3–4 saca +5 %.
  Pero los días en que el precio se va del rango (1 de cada 5–8) se pierde mucho más, y a ×15 hay liquidaciones.
- Un stop a 1 % fuera del rango no lo arregla (la media sigue negativa; peor día −40 %).
- A favor de la tendencia del diario siempre es mejor que neutral o siempre long.
- **Filtro posible (falta confirmar):** arrancar solo si el día anterior se movió < 1,8 %, a favor de la tendencia,
  rango 12 % ×5 → +0,14 %/día (2021–24) y +0,18 %/día (2025–26), sin liquidaciones, peor día −22 %.
  Con ×15: +0,30 / +0,26 %/día pero con liquidaciones.
- **Conclusión:** +7–10 % en un día con un grid ×15 pasa seguido, pero en promedio no gana: el problema son los días
  de ruptura. Hace falta una regla para no arrancar (o salir) en esos días.

### 3.8 Divergencia con el precio de cierre en vez de las mechas — probado el 25-dic-2026

Observación del usuario: comparar las mechas (mínimo / máximo) genera divergencias falsas. Desde la v0.9.2 el
indicador compara los **cierres** (opción «Precio de la divergencia»; «Mechas» deja el cálculo anterior).

- Diario, RSI 28 + EMA 200: 11 cambios de tendencia en vez de 13. Desaparecen dos falsos de 2025 (bajista del
  30-may y alcista del 7-sep); el primer bajista llega antes (23-mar-2021 en vez del 12-may).
- Swing diario ×1, fin «solo con la señal contraria»: **mejora en las 9 de 9 combinaciones** RSI 21/24/28 × EMA
  150/200/250 (RSI 28/EMA 200: +918 % → **+1343 %**, aciertos 77 % → 82 %; comprobación 2025-26 +183 % → +294 %).
- Con fin por invalidación del precio: mejora en 8 de 9 (RSI 28/EMA 200: +2319 % → **+2630 %**, comprobación
  +334 % → +404 %; RSI 21/EMA 200: +3646 %).
- Situación a 21-dic-2026: tendencia bajista (desde 8-oct). Con cierres aparece una **divergencia alcista nueva**
  (cierres del 5-dic y 16-dic, confirmada el 21-dic) además de la del 14→20-nov; falta que el RSI 28 (39,4) cruce
  su EMA 200 (42,7) hacia arriba.

### 3.9 Grid que sigue la tendencia todo el tiempo, reabriendo en el borde — probado el 25-dic-2026

Idea del usuario: en cada tramo de tendencia del diario (RSI 28 + EMA 200, cierres, fin por invalidación del precio)
un grid en la dirección de la tendencia; cuando el precio llega a un borde, el bot se detiene y se vuelve a abrir
centrado en el precio; al cambiar la tendencia se cierra y se abre el contrario. Capital compuesto desde 100 USDT,
mayo-2021 → nov-2026, con posición inicial, ≈1 % entre niveles, motor corregido (v0.9.1).

| Versión | Capital final | 2021–24 / 2025–26 | Bots ganadores | Caída máx. |
|---|---|---|---|---|
| **±10 %, ×1, se detiene solo en el borde a favor** | **919 USDT (+819 %)** | +237 % / +173 % | **84 %** (de 101) | ≈59 % |
| ±5 %, ×1, borde a favor | 614 (+514 %) | +193 % / +110 % | **90 %** (de 173) | ≈50 % |
| ±15 %, ×1, borde a favor | 896 (+796 %) | +197 % / +201 % | 81 % | ≈72 % |
| ±20 %, ×1, borde a favor | 725 (+625 %) | +228 % / +121 % | 75 % | ≈69 % |
| ±10 %, ×2, borde a favor | 5145 (+5045 %) | +716 % / +530 % | 84 % | ≈93 % |
| ±15 % o ±20 %, ×2, borde a favor | **liquidado** en mayo-2021 | | | |
| Se detiene en los **dos** bordes (±10–50 %, ×1) | +92 % a +249 % | | 57–67 % | |
| Swing ×1 con la misma señal (referencia, 3.8) | 2730 (+2630 %) | | 55 % de las operaciones | ≈75 % |

- **«Borde a favor»:** en long el bot se detiene y reabre solo cuando el precio sale por arriba (ganancia hecha);
  si sale por abajo, sigue con su posición hasta que vuelva o cambie la tendencia. En short, al revés.
  Detenerse también en el borde en contra pierde: en tendencias con vaivenes (2021) cierra pérdidas una y otra vez.
- Con ×1 gana en **todas** las anchuras de rango y en los dos periodos, y **8–9 de cada 10 bots ganan** (meta del 80 %).
- Gana menos que el swing ×1 (+819 % vs +2630 %) porque en la tendencia va vendiendo por el camino, pero con menos
  caída y muchos más aciertos por operación.
- **×2 no es seguro:** ±10 % sobrevive pero ±15 % y ±20 % se liquidan en el short de mayo-2021 (el precio subió
  +49 % en contra). El resultado de ×2 depende de la suerte.
- Los tramos perdedores son los alcistas falsos de 2021-22 (−3 % a −13 % cada uno con ×1).

### 3.10 Stop loss para usar apalancamiento — probado el 25-dic-2026

**Grid que sigue la tendencia** (3.9) con stop por fuera del borde en contra (2/5/10/20 %) y reapertura centrada:
empeora todo. ×2 da entre −54 % y +209 % (sin stop ×1: +819 %); ×3, ×5 y ×10 terminan casi en 0 en todas las
combinaciones. El stop corta el bot en cada vaivén y reabre más arriba / abajo: acumula pérdidas.

**Swing diario** (RSI 28 + EMA 200, cierres, fin por invalidación) con stop loss y reentrada al día siguiente:

| | Total | 2021–24 / 2025–26 | Caída máx. |
|---|---|---|---|
| **×1 sin stop** | **+2630 %** | +454 % / +404 % | 75 % |
| ×1 SL 5–30 % | +1354 % a +1950 % | | 75–77 % |
| ×2 sin stop | liquidado (mayo-2021) | | |
| ×2 SL 5 % | +3695 % | +204 % / +1219 % | **94 %** |
| ×3 SL 5 % | +2804 % | +20 % / +2518 % | 99 % |
| ×5 y ×10 con cualquier SL | ≈ −99 / −100 % | (2025–26 sí multiplica) | 100 % |

- El stop permite usar ×2 sin liquidarse, pero con caídas del 94 %: casi igual que perderlo todo.
- Con ×3 o más, 2021–2024 se come todo el capital. Lo de 2025–26 (+2500 % a +5300 %) es un periodo favorable.
- Conclusión: con esta señal, lo sano es ×1 (o ×2 con una parte pequeña del capital).

### 3.11 RSI de 5 min en extremos, filtrado por los RSI mayores — probado el 25-dic-2026

Patrón observado por el usuario: cuando el RSI de 5 min llega a 30 rebota, y a 70 baja; cuando no pasa es porque
mandan los RSI de 30 min / 1 h. Prueba: long si RSI 5m < 25/30 y el filtro mayor es alcista; sale con RSI > 50/70;
short al revés. RSI 14 y 28, SL no / 2 %, 100 % del capital ×1, comisiones reales (144 combinaciones).

| Filtro | Ganan en los dos periodos | Mediana 2021–24 / 2025–26 |
|---|---|---|
| Ninguno | 0 de 16 | −92 % / −83 % |
| RSI 30m > 50 | 0 de 16 | −12 % / −11 % |
| RSI 30m y 1h > 50 | 0 de 16 | −3 % / −15 % |
| RSI 30m sobre su EMA 200 | 2 de 16 (+31 % / +3 %, 0,1 op/semana) | −25 % / −15 % |
| RSI 1h / 4h, tendencia de divergencias 30m / 1h | 0 de 16 | −20 a −62 % / −31 a −57 % |

- **La intuición se confirma en parte:** filtrar por el RSI mayor reduce mucho las pérdidas (−92 % → −3 / −15 %).
  Pero no alcanza para ganar: los rebotes del RSI de 5 min son pequeños y las comisiones se los comen.
- Aciertos ≈ 60 % en todas las versiones: el rebote ocurre seguido, pero los fallos pierden más que los aciertos.
- Muchas versiones ganan en 2021–24 y pierden en 2025–26: DOGE cambió de comportamiento.
- Falta probar: usar estos momentos para **arrancar un grid** (no una orden única), con salida en el borde a favor.

### 3.12 Rechazo en la EMA 100 del diario (27-dic-2026, prometedor, pocos casos)

Idea del usuario: en tendencia bajista, el precio sube, toca la EMA 100 diaria y se regresa; se confirma con
velas rojas. Lo mismo al revés en tendencia alcista. Estudio en velas diarias de las 12 monedas, 2020 → dic-2026.
Toque = los 5 cierres anteriores del mismo lado de la EMA 100 y la mecha la toca. «Se regresó» = el precio se
alejó 10 % de la EMA antes de que haya 2 cierres seguidos del otro lado.

| Caso | Bajista (toca desde abajo) | Alcista (toca desde arriba) |
|---|---|---|
| Todos los toques | 365 veces, se regresó 28,5 % | 446, 38,3 % |
| La vela del toque cierra a favor de la tendencia (rechazo) | 51, **58,8 %** | 64, **60,9 %** |
| La vela del toque cierra al otro lado | 314, 23,6 % | 382, 34,6 % |
| Rechazo + otra vela igual (2 rojas / 2 verdes) | 20, **70 %** | 29, **72,4 %** |

- Lo que más importa es **cómo cierra la vela que toca**. Si cierra al otro lado de la EMA, casi siempre la rompe.
- La divergencia del RSI no ayuda aquí: casi nunca está formada todavía (4 de 20 y 6 de 29 casos), y no mejora el resultado.
- Como operación (entrada al cierre de la 2.ª vela, objetivo 10 %, salida con 2 cierres al otro lado de la EMA):
  short +3,0 % de media (20 veces, gana el 60 %), long +2,7 % (29 veces, gana el 62 %). Positivo en 2020-22 y en
  2023-26. Peor caso −13 % (short) y −26 % (long): solo sirve sin apalancamiento o con ×2 como mucho.
- **Pocos casos** (49 en 6 años y 12 monedas). Hay que confirmarlo con más monedas antes de usarlo.

### 3.13 Divergencia del diario + cruce de la EMA 100 como confirmación (27-dic-2026)

Idea del usuario: primero se forma la divergencia del diario (RSI 28 + EMA 200) y después el precio cruza la
EMA 100 en la misma dirección; las dos juntas confirman la tendencia. DOGE diario ×1, mayo-2021 → dic-2026:

| Regla | Fin de la tendencia | Ops | Ganan | Total | Caída máx. |
|---|---|---|---|---|---|
| Solo divergencia | señal contraria | 12 | 75 % | +2043 % | 82 % |
| Divergencia **y** precio del lado de la EMA 100 | señal contraria | 11 | **82 %** | +1078 % | 83 % |
| Solo divergencia | invalidación del precio | 21 | 52 % | +3423 % | 67 % |
| Divergencia **y** EMA 100 | invalidación del precio | 13 | **77 %** | +1874 % | 70 % |

- La EMA 100 **sube el porcentaje de aciertos** y quita entradas malas, pero entra más tarde y se pierde el inicio
  de los movimientos: gana menos en total y la caída máxima no baja.
- **No confirma más rápido:** casi siempre el RSI cruza su EMA 200 antes de que el precio cruce la EMA 100. Entrar
  con el primero de los dos cruces da casi lo mismo que solo la divergencia.
- La operación que más pierde (long oct-2021 → abr-2024, −30 %) no la quita ninguna de las dos reglas.
- Con los ajustes de DOGE, en BTC, XRP, SOL, BNB, BCH y TRX la estrategia se liquida en algún short de ×1. Cada
  moneda necesita sus propios periodos (como dijo el usuario: BTC con RSI 42).

### 3.14 Fuerza de la divergencia y órdenes únicas dentro del tramo (28-dic-2026)

**Fuerza:** una divergencia del diario es «fuerte» si aparece con muchos periodos de RSI (probados 14, 21, 28, 35,
42, 50, 60, 70, 80 y 100). En DOGE, las fuertes (7-10 periodos, 22 casos) tuvieron en 90 días una mediana de
12,6 % en contra; las de 4-6 periodos, 25,4 %; las de 1-3, 29 %. Tramos de la estrategia de swing según la fuerza de
la divergencia que los abrió: fuertes 5 de 5 ganan (+35 %, +55 %, +35 %, +41 %, +17 %); débiles: −30,5 %
(oct-2021 → abr-2024), −28,9 % (ene-2026) y +249 % (ago-2024). Pocos casos, pero apunta a filtrar las débiles.
La divergencia alcista del 21-dic-2026 aparece con los 10 periodos.

**Tramo bajista 17-dic-2024 → 22-abr-2025** (el que marcó el usuario): 24 rebotes de 8 % o más en 4h, de +10 % a
+45 %. Los rebotes grandes (+30 a +45 %) llegaron con RSI28 de 4h ≥ 60 y el precio 15-21 % sobre la EMA 100 de 4h;
los chicos se frenaron cerca de esa EMA (±6 %).

**Órdenes únicas a favor de la tendencia del diario** (short en tramo bajista, long en alcista; objetivo 8 %, stop
sobre el último máximo de 10 velas, ×1, comisiones incluidas):

| Regla | En el tramo marcado | Todos los tramos 2021-26 | 2021-23 | 2024-26 |
|---|---|---|---|---|
| Rechazo en la EMA 100 de 4h | 9 ops, 67 %, +4,3 % media | 178 ops, 48 %, +0,64 % | −0,21 % | +1,51 % |
| Rechazo en la EMA 100 de 1h | 32 ops, 47 %, +1,9 % | 480 ops, 36 %, +0,22 % | −0,37 % | +0,74 % |
| RSI28 de 4h vuelve a cruzar su EMA 200 | 19 ops, 47 %, +0,55 % | 236, 47 %, +0,30 % | −0,59 % | +1,17 % |
| RSI28 de 4h llega a 60/40 y gira | 7 ops, 57 %, +2,9 % | 115, 39 %, −0,30 % | −1,50 % | +1,55 % |

Todas pierden en 2021-23 por el tramo long de oct-2021 → abr-2024, que nació de una divergencia débil (4 de 10). La
mejor es el rechazo en la EMA 100 de 4h. Siguiente paso: repetirla solo en tramos de divergencias fuertes.

### 3.15 RSI 28 de 30m contra la tendencia del diario, con recompras (28-dic-2026, el más prometedor hasta ahora)

Idea del usuario: dentro de la tendencia del diario, cuando el RSI 28 de 30m sube contra la tendencia y se
rechaza, el precio cae fuerte; los rebotes por divergencias de 30m son cada vez más débiles. Se opera solo a
favor de la tendencia, y todo se cierra cuando el diario cambia. DOGE 2021-2026, 12 tramos, ×1, comisiones.

- Short cuando el RSI 28 de 30m pasa de 65 y vuelve a bajar de 65; long cuando baja de 35 y vuelve a subir.
- Recompras: 3 entradas de 1/3 del capital, a 0 %, +5 % y +10 % en contra de la primera. Objetivo: 3 % desde el
  precio medio. Sin stop: si no llega, se cierra al cambiar la tendencia del diario.
- Resultado: 125 operaciones, ganan el 94 %, +0,81 % de media; positivo en 2021-23 (+0,78) y 2024-26 (+0,82).
  Peor: −26,7 % (long nov-2021) y −24,1 % (long ene-2026), los dos en tramos de divergencias débiles (4 y 3 de 10).
- Solo en tramos de divergencias fuertes (7-10 de 10): 90 operaciones, 94 %, +1,23 % de media, peor −5,3 %.
- Sin recompras y con objetivos más largos se gana más por operación (+2 a +3,5 %), pero hay pérdidas de −79 %
  (short de marzo-2021, antes de la subida de DOGE ×10): una sola pérdida borra 25-30 ganancias.
- Ojo: el filtro de fuerza se eligió viendo los mismos 12 tramos. Hay que confirmarlo en otras monedas.

## 4. Lo que NO funciona (no volver a probar igual)

| Idea | Por qué no |
|---|---|
| Indicadores con entradas diarias (RSI <30, estocástico, Bollinger, MACD, cruce EMA 9/21, VWAP) en 1m/5m/15m | Ninguno gana en los dos periodos. Con 1 USDT ×10 cada operación a mercado cuesta ≈1,4 % del margen |
| Inversa en short (RSI >90 entra, <20 sale) | Pierde: DOGE sube en picos violentos y el short entra en medio de la subida |
| Entrada con orden límite (−0,3 % / −1 %) | Se llenan las malas señales; las buenas rebotan antes |
| Filtrar la RSI de 1m con la tendencia del diario | **Empeora** (+8,9 vs +23,0): los pánicos que compra la RSI de 1m ocurren justamente en tendencias bajistas |
| Short a favor de la tendencia bajista con RSI 1m >90 | ≈ 0 / pierde |
| Grid neutral fijo | Pierde: DOGE se mueve en tendencias largas |
| Apalancamiento ×2 o más en posiciones largas en el tiempo | El desplome del 10-oct-2025 (−61,7 %, entrada 0,2190 → mínimo 0,08385) liquida ×2 y más |
| 1 USDT con todo el capital ×10 | Pierde en todas las variantes; ×5 queda bajo el mínimo de 5 USDT por orden |
| Stoch RSI 42 42 3 3 en 1m: el rebote al tocar 15 (o 10, 5) y 85 (o 90, 95) | Estudio del 27-dic-2026, DOGE jul-2020 → dic-2026, unas 90 000 veces por lado. Después de tocar 15, el precio sube 0,3 % antes de bajar 0,3 % el **49 %** de las veces; en un minuto cualquiera, el 48,7 %. Arriba de 85 baja primero el 52 %; al azar, el 51 %. Pasa lo mismo con 0,1 % a 2 % y en todos los años. El estocástico siempre se da la vuelta porque va de 0 a 100, pero el precio no |
| Entrar y salir rápido en long con RSI 14 de 1m (baja de 30 y vuelve a subir) dentro de la tendencia alcista del diario, sin recompras | 28-dic-2026, DOGE 2021-26, ×10. Con objetivo y stop de 0,3 a 2 %, saliendo con el RSI en 50/70 o a los 30-60 minutos: gana el 43-78 % de las veces, pero **todas pierden de 0,8 a 1,2 % del margen por operación**, justo lo que cuestan las comisiones. Sin ventaja: el precio se reparte a favor y en contra por igual. Lo único positivo fue objetivo 3 % con stop 9 % (+0,5 %), que ya no es rápido (30 horas) |
| Salidas rápidas (1-3 % de objetivo, stop 1-5 %, RSI 30m en 50/65, 4-12 h) con el rechazo del RSI 28 de 30m de la sección 3.15, sin recompras, ×10 | 28-dic-2026. 40 variantes, long y short: casi todas pierden de 0,2 a 5 % del margen por operación; las pocas positivas solo lo son en 2024-26. La ventaja de 3.15 sale de **aguantar hasta que se cumple la tendencia** (con recompras y sin stop), no del rebote inmediato |
| Long ×10 sin stop en tendencia alcista del diario, entrando cuando el RSI 14 o 28 de 1m baja de 30/20/10 y vuelve, objetivo 1-5 % | 28-dic-2026. Llega al objetivo el 64-92 % de las veces; en contra antes del objetivo: mediana 1-2 %, el 90 % de los casos hasta 4-8 %. Pero **el 8-35 % de las entradas pasa del −9,5 % y se liquida**. Una cuenta de 1 USDT con todo ×10 se liquida en las primeras 2 a 25 operaciones (oct-2021 a dic-2022). Solo RSI 28 < 10 con objetivo 1 % sobrevive (21 operaciones en 5 años, muy pocas). Los retrocesos normales dentro de una tendencia (10-45 %) no caben en ×10 |
| Lo mismo filtrado con RSI28 de 30m/1h (≤45/40/35 y ≥55/60/65) o con divergencia de 1m (normal u oculta) entre dos toques seguidos | 27-dic-2026. Ningún filtro pasa de ±1,5 puntos sobre el azar en 0,5 % y 1 %. Lo único: zona alta con RSI 30m ≥65 baja 0,2 % primero el 56,6 % de las veces (azar 51,7 %), pero en 1 % **sube** primero (47,4 %): cuando el RSI mayor está fuerte, el precio hace un retroceso chico y sigue subiendo. Con comisiones, 0,2 % al 56 % no deja ganancia. La divergencia oculta en 1m sale peor que el azar (falta probarla en 1h) |

## 5. Reglas de riesgo aprendidas

- **Liquidación (aislado):** precio promedio × (1 − 1/apalancamiento). Cubrir una caída del 80 % exige un
  apalancamiento efectivo de ≈ ×1,25.
- **Recompras con orden límite:** ×1,25 con 70 % de entrada + 9 % a −15 % + 21 % a −60 % cubre 85 % de caída
  (+992 % en el periodo). Con ×1 y la misma tabla: +602 %, DD 50 %.
- El stop loss tiene que estar antes que la liquidación (el programa avisa).
- Operar más no da más ganancia: las comisiones se comen las señales de poca calidad.

## 6. Situación actual (diario, RSI 28 + EMA 200)

- Tendencia **bajista** desde el 8-oct-2026 (short abierto a 0,0840, +43 % a 21-dic).
- Divergencia **alcista** confirmada el 25-nov-2026 (mínimos 14-nov → 20-nov); el 5-dic hizo un nuevo mínimo
  (0,04153) y el 16-dic un doble suelo (0,04257, RSI más alto).
- **Falta la confirmación:** que el RSI 28 (38,4) cruce su EMA 200 (42,7) hacia arriba → cierre diario
  ≈ **0,051** (≈ 0,049–0,050 con RSI 21–24). La divergencia vale para el cruce hasta finales de enero de 2027.

## 7. Próximas ideas a probar

1. ~~Compras en retrocesos dentro de la tendencia~~ → probado (sección 3.5): funciona en 1h con el filtro, pero 2022
   pierde por el error de la tendencia.
2. ~~Salida más rápida de la tendencia~~ → probado (sección 3.6): el cruce de la EMA en contra no sirve; la
   **invalidación por precio** mejora todo. Falta un stop para el swing que permita ×2.
3. **Modo de grid «según la tendencia del diario»** en el programa: cambia solo entre long y short.
4. **Periodo del RSI por moneda:** comprobar BTC con 42 y buscar el de cada moneda. Desde v0.10.0 el programa
   descarga 12 monedas de futuros (DOGE, BTC, ETH, SOL, XRP, BNB, ADA, LINK, AVAX, LTC, BCH, TRX), todas con datos
   desde 2020. Criterios de elección en el README («Monedas»). Siguiente paso: repetir en cada una las pruebas de
   las secciones 3.1, 3.3 y 3.9 (tendencia diaria, swing y grid a favor de la tendencia). Una estrategia que solo
   funciona en DOGE probablemente está sobreajustada.
5. Combinar: grid a favor de la tendencia + RSI de 1m para los pánicos (son independientes).
