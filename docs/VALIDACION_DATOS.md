# Validación de datos (Fase 1)

Medido el 1 de diciembre de 2026 con datos reales de `data.binance.vision`.

## 1. Resampling 1m → otras temporalidades vs. velas oficiales de Binance

Herramienta: `python -m backtester.tools.validate_resample DOGEUSDT <meses…>`. Construye 5m, 15m, 1h, 4h y 1D a partir de las velas de 1m y las compara una por una con los archivos oficiales de Binance.

| Mes | 5m | 15m | 1h | 4h | 1D |
|---|---|---|---|---|---|
| 2023-02 | idéntico | idéntico | idéntico | idéntico | idéntico |
| 2024-01 | idéntico | idéntico | idéntico | idéntico | idéntico |
| 2025-04 | idéntico | idéntico | idéntico | idéntico | idéntico |
| 2026-10 | idéntico | idéntico | idéntico | idéntico | idéntico |
| 2021-05 | 1 vela con distinto volumen | ídem | ídem | ídem | ídem |
| 2020-08 | 228 velas con distinta apertura | 56 | … | … | … |

En todas las comparaciones, la cantidad de velas, las horas de inicio, el máximo, el mínimo y el cierre coinciden. Las diferencias son incoherencias de los propios archivos de Binance, no del programa:

- **2021-05-15 00:20 (5m):** la suma de los volúmenes de las 5 velas oficiales de 1m da 28 842 812, pero la vela oficial de 5m dice 30 831 058. Los precios coinciden.
- **2020-08 (primer mes del par):** en algunas velas oficiales de 5m la apertura es el cierre de la vela anterior y no la apertura de la primera vela de 1m, como pasa en los datos más recientes. La diferencia es de 1 a 2 ticks.

Desde 2023 la coincidencia es exacta.

## 2. Velas de 1 segundo: spot vs. futuros (desde aggTrades)

Un mes completo (octubre de 2025), descargado y convertido en este entorno de desarrollo:

| | Descarga | Tiempo de descarga | Tiempo de conversión | Velas | En disco |
|---|---|---|---|---|---|
| **1s de spot** | 55,8 MB | 3,8 s | 3,5 s | 2 678 400 | 128,6 MB |
| **1s de futuros (aggTrades)** | 216,9 MB | 11,9 s | 10,3 s | 2 377 046 | 114,1 MB |

- Octubre de 2025 fue un mes muy agitado. En un mes tranquilo como junio de 2024, el archivo de aggTrades pesa 115 MB.
- En tu PC el tiempo depende de tu conexión. Con 10 Mbit/s, un mes de aggTrades tarda unos 3 minutos y 2 años unas 1,5 a 2 horas. La descarga se puede pausar y retomar.
- El ZIP se borra después de convertirlo. Solo queda el formato binario (unos 110 a 130 MB por mes, entre 2,7 y 3 GB para 2 años).
- Las velas de 1s de futuros solo existen en los segundos con operaciones (unos 2,4 millones de 2,68 millones posibles). En spot hay una fila por cada segundo, aunque no haya operaciones.
- La memoria máxima al convertir un mes de aggTrades es de unos 450 MB: se lee por bloques de 1 millón de trades.

### ¿Qué tan exactas son?

Agrupé las velas de 1s en velas de 1m y las comparé con las velas oficiales de 1m de futuros del mismo mes (44 640 minutos):

| | Cierre igual | Apertura igual | Máximo/mínimo igual | Diferencia de volumen total |
|---|---|---|---|---|
| **1s de futuros (aggTrades)** | 100 % | 97 % | 99,8 % | 0,0002 % |
| **1s de spot** | 0,05 % | 0,06 % | 0,2 % | muy distinto |

Las pocas diferencias de las velas de futuros ocurren justo en el borde de cada minuto. Binance agrupa en un solo «aggTrade» varias ejecuciones de una misma orden y le asigna la hora de la primera. Si una orden se ejecuta en parte a las :59,999 y en parte a las :00,000, la vela oficial la reparte entre los dos minutos y la de aggTrades no. La diferencia es como mucho de 1 tick.

Con spot, el precio llegó a diferir hasta 0,057 USD durante el desplome del 10 de octubre de 2025. Por eso para futuros conviene usar las velas desde aggTrades (la opción por defecto).

## 3. Otros detalles encontrados en los datos reales

- Los archivos antiguos de futuros no traen la fila de encabezado y los nuevos sí. Se detecta en cada archivo.
- Spot usa microsegundos desde 2025. Se detecta por la magnitud del número y todo se guarda en milisegundos.
- El funding trae la hora con milisegundos de más (por ejemplo `…00013`). Se redondea al segundo.
- El funding solo se publica en archivos mensuales. El mes en curso se completa con la API.
- La API de futuros (`fapi.binance.com`) rechaza conexiones desde EE. UU.: aquí no funciona, pero en tu PC sí. Si estuviera bloqueada, el programa lo avisa con un mensaje claro y solo faltarían los últimos 1 o 2 días.
