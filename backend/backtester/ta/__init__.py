"""Indicadores técnicos con las fórmulas de TradingView (Pine Script v5).

Los usan el gráfico, el modo manual y (más adelante) el modo código, para que todos den
exactamente lo mismo. Todas las funciones reciben y devuelven arreglos float64 del mismo largo;
los primeros valores, mientras el indicador «se calienta», son NaN (como `na` en Pine).

Equivalencias con Pine:
  sma   = ta.sma          ema  = ta.ema (semilla = SMA de las primeras `length` velas)
  rma   = ta.rma          rsi  = ta.rsi (suavizado de Wilder)
  stdev = ta.stdev (población, como Bollinger de TradingView)
  bb    = ta.bb           macd = ta.macd       stoch = %K y %D del «Stochastic» de TradingView
  wma   = ta.wma          vwma = ta.vwma
  atr   = ta.atr (RMA)    adx  = ta.dmi        vwap  = ta.vwap (reinicia cada día UTC)
"""

from .core import (  # noqa: F401
    SOURCES,
    adx,
    atr,
    bb,
    crossover,
    crossunder,
    ema,
    macd,
    rma,
    rsi,
    rsi_divergences,
    sma,
    source,
    stdev,
    stoch,
    true_range,
    vwap,
    vwma,
    wma,
)
