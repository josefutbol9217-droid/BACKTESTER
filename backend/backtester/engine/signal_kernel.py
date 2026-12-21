"""Núcleo (Numba) del motor de estrategias por señales: una posición a la vez, long o short.

Reglas (ver docs/MOTOR_ESTRATEGIAS.md):
  * Las señales se calculan al CIERRE de la vela i y se ejecutan en la APERTURA de la vela i+1,
    a precio de mercado (comisión taker + deslizamiento). Nunca se usa información futura.
  * El stop loss, el take profit, el trailing stop y la liquidación se revisan DENTRO de cada vela
    recorriendo las velas finas: 1 s donde hay datos de 1 s, si no 1 m (y si tampoco hay, la propia vela).
    Cada vela fina se recorre apertura → extremo más cercano → el otro extremo → cierre.
  * Si una vela fina que no es de 1 s toca a la vez el stop y el take profit, se asume que tocó
    primero el stop (regla conservadora) y la operación queda marcada.
  * Liquidación (margen aislado): con el precio de marca de 1 m, al final de cada minuto.
  * Funding: posición × precio de marca × tasa, en cada hora de funding con la posición abierta.
"""

from __future__ import annotations

import os

import numpy as np
from numba import njit

_CACHE = os.path.exists(__file__)

# --- estado -----------------------------------------------------------------------------------
S_SIDE = 0      # 0 sin posición, 1 long, -1 short
S_QTY = 1
S_ENTRY = 2     # precio de entrada (con deslizamiento)
S_MARGIN = 3    # margen aislado de la posición
S_CASH = 4      # capital sin contar la ganancia no realizada
S_SL = 5        # precio del stop loss fijo (nan = sin stop)
S_TP = 6        # precio del take profit (nan = sin TP)
S_TRD = 7       # distancia del trailing (puntos o ATR); 0 = sin trailing
S_TRSTOP = 8    # precio actual del trailing (nan = sin trailing)
S_EXT = 9       # mejor precio desde la entrada (para el trailing)
S_LIQ = 10      # precio de liquidación (0 = no se liquida)
S_TFEES = 11    # comisiones de la operación abierta
S_TFUND = 12    # funding de la operación abierta
S_ENT_T = 13
S_ENT_I = 14
S_FLAGS = 15
S_BEST = 16     # precio más favorable durante la operación
S_WORST = 17    # precio más adverso durante la operación
S_FP = 18       # puntero de funding
S_MP = 19       # puntero de precio de marca
S_NT = 20       # operaciones registradas
S_PEND = 21     # hay una orden pendiente para la próxima apertura
S_PTGT = 22     # lado buscado por esa orden (-1, 0, 1)
S_SKIP = 23     # entradas omitidas (tamaño menor al mínimo o sin capital)
S_LASTC = 24
S_MOVED = 25    # el trailing se movió dentro de la vela fina actual
S_FEES = 26
S_FUND = 27
S_AMBIG = 28    # salidas resueltas con la regla conservadora
S_NOMARK = 29   # minutos en posición sin precio de marca
S_EQLOW = 30
S_LIQS = 31
S_BETRIG = 32   # precio que activa el stop a break-even (nan = sin activar o ya activado)
S_BEON = 33     # el stop fijo ya está en break-even
S_BEPX = 34     # precio del stop a break-even
S_NADD = 35     # recompras hechas en la operación abierta
S_BASEM = 36    # margen de la entrada inicial (base del tamaño de las recompras)
S_LASTF = 37    # precio de la última compra/venta de la posición (entrada o recompra)
S_EP0 = 38      # precio de la entrada inicial
S_PADD = 39     # hay una recompra pendiente para la próxima apertura
S_ADDS = 40     # recompras totales
S_ADDSKIP = 41  # recompras que no se pudieron hacer (por debajo del mínimo de Binance)
S_ADDCUT = 42   # recompras hechas con menos margen del pedido (no alcanzaba el capital libre)
S_NOROOM = 43   # en esta operación ya no queda capital para recomprar
S_ATR0 = 44     # ATR al abrir (para recalcular SL/TP con las recompras límite)
S_EQ0 = 45      # capital al abrir la operación (base de las recompras en % del capital)
S_SIZE = 46

# --- parámetros -------------------------------------------------------------------------------
P_MAKER = 0
P_TAKER = 1
P_SLIP = 2
P_LEV = 3
P_MMR = 4
P_SMODE = 5     # 0 % del capital, 1 USDT de margen, 2 DOGE
P_SVAL = 6
P_QSTEP = 7
P_SLM = 8       # 0 no, 1 %, 2 puntos, 3 ATR
P_SLV = 9
P_TPM = 10
P_TPV = 11
P_TRM = 12
P_TRV = 13
P_TPMAKER = 14  # 1: el TP es orden límite (maker, sin deslizamiento)
P_CROSS = 15    # el TP límite necesita pasar el precio por este margen (0 = basta tocar)
P_ALONG = 16
P_ASHORT = 17
P_START = 18
P_END = 19
P_MINNOT = 20
P_FUND = 21
P_TFMS = 22
P_BEM = 23      # stop a break-even: 0 no, 1 %, 2 puntos, 3 ATR (distancia a favor que lo activa)
P_BEV = 24
P_DCAN = 25     # recompras: máximo por operación (0 = sin recompras)
P_DCAS = 26     # margen de la primera recompra, como fracción del margen de la entrada
P_DCAM = 27     # multiplicador del margen de cada recompra siguiente
P_DCAD = 28     # distancia mínima en contra desde la última compra (fracción del precio)
P_DCAMODE = 29  # 0: recompras por multiplicador (P_DCAS/P_DCAM/P_DCAD); 1: tabla de recompras
DCA_STEPS = 20  # recompras como máximo en la tabla
P_STEPM = 30    # margen (USDT) de cada recompra de la tabla: P_STEPM .. P_STEPM+19
P_STEPD = 50    # distancia (fracción) desde la entrada inicial de cada recompra: P_STEPD .. P_STEPD+19
P_DCAORD = 70   # recompras de la tabla: 0 al cierre de la vela (a mercado); 1 órdenes límite puestas
P_DCAPCT = 71   # 1: el margen de la tabla es una fracción del capital al abrir (en vez de USDT)
P_SIZE = 72

# --- operaciones ------------------------------------------------------------------------------
T_SIDE = 0
T_QTY = 1
T_ET = 2
T_EP = 3
T_XT = 4
T_XP = 5
T_PNL = 6
T_FEES = 7
T_FUND = 8
T_REASON = 9
T_FLAGS = 10
T_BEST = 11
T_WORST = 12
T_EI = 13
T_XI = 14
T_MARGIN = 15
T_ADDS = 16     # recompras de la operación
T_EP0 = 17      # precio de la entrada inicial (T_EP es el precio promedio)
T_NCOL = 18

R_SIGNAL = 0
R_SL = 1
R_TP = 2
R_TRAIL = 3
R_LIQ = 4
R_END = 5
R_REVERSE = 6
R_BE = 7

FLAG_AMBIG = 1      # SL y TP en la misma vela sin datos de 1 s: se asumió el SL primero
FLAG_PATH = 2       # salida por trailing que depende del recorrido supuesto dentro de una vela de 1 m
FLAG_MARK_EST = 4   # liquidación sin precio de marca (se usó el último precio)


def new_state(capital: float) -> np.ndarray:
    st = np.zeros(S_SIZE)
    st[S_CASH] = capital
    st[S_SL] = np.nan
    st[S_TP] = np.nan
    st[S_TRSTOP] = np.nan
    st[S_LASTC] = np.nan
    st[S_BETRIG] = np.nan
    return st


@njit(cache=_CACHE)
def equity(st, p):
    if st[S_SIDE] == 0:
        return st[S_CASH]
    # margen aislado: la pérdida abierta no pasa del margen de la posición
    return st[S_CASH] + max(st[S_SIDE] * st[S_QTY] * (p - st[S_ENTRY]), -st[S_MARGIN])


@njit(cache=_CACHE)
def _trail_price(st, prm, ext):
    side = st[S_SIDE]
    if prm[P_TRM] == 1:
        return ext * (1.0 - side * prm[P_TRV])
    return ext - side * st[S_TRD]


@njit(cache=_CACHE)
def _stop(st):
    """Stop efectivo (el más ajustado entre el SL fijo y el trailing) y su motivo."""
    sl = st[S_SL]
    tr = st[S_TRSTOP]
    side = st[S_SIDE]
    rs = R_BE if st[S_BEON] != 0 else R_SL
    if tr != tr:
        return sl, rs
    if sl != sl:
        return tr, R_TRAIL
    if side > 0:
        return (tr, R_TRAIL) if tr > sl else (sl, rs)
    return (tr, R_TRAIL) if tr < sl else (sl, rs)


@njit(cache=_CACHE)
def _liquidate(st, prm, t, i, flags, trades):
    """Margen aislado: se pierde todo el margen de la posición (el resto lo toma el fondo de seguro)."""
    side = st[S_SIDE]
    q = st[S_QTY]
    lp = st[S_LIQ]
    loss = st[S_MARGIN]
    st[S_CASH] -= loss
    k = int(st[S_NT])
    if k < trades.shape[0]:
        trades[k, T_SIDE] = side
        trades[k, T_QTY] = q
        trades[k, T_ET] = st[S_ENT_T]
        trades[k, T_EP] = st[S_ENTRY]
        trades[k, T_XT] = t
        trades[k, T_XP] = lp
        trades[k, T_PNL] = -loss - st[S_TFEES] + st[S_TFUND]
        trades[k, T_FEES] = st[S_TFEES]
        trades[k, T_FUND] = st[S_TFUND]
        trades[k, T_REASON] = R_LIQ
        trades[k, T_FLAGS] = int(st[S_FLAGS]) | flags
        trades[k, T_BEST] = st[S_BEST]
        trades[k, T_WORST] = lp
        trades[k, T_EI] = st[S_ENT_I]
        trades[k, T_XI] = i
        trades[k, T_MARGIN] = st[S_MARGIN]
        trades[k, T_ADDS] = st[S_NADD]
        trades[k, T_EP0] = st[S_EP0]
        st[S_NT] = k + 1
    st[S_LIQS] += 1
    st[S_SIDE] = 0
    st[S_QTY] = 0.0
    st[S_SL] = np.nan
    st[S_TP] = np.nan
    st[S_TRSTOP] = np.nan
    st[S_FLAGS] = 0
    st[S_BETRIG] = np.nan
    st[S_BEON] = 0
    st[S_PADD] = 0


@njit(cache=_CACHE)
def _close(st, prm, px, fee_rate, t, i, reason, flags, trades):
    side = st[S_SIDE]
    lp = st[S_LIQ]
    if lp > 0 and ((side > 0 and px < lp) or (side < 0 and px > lp)):
        # el precio de salida queda más allá de la liquidación (p. ej. un stop más lejos que ella):
        # en margen aislado la posición se liquida antes, y no se pierde más que el margen
        _liquidate(st, prm, t, i, flags, trades)
        return
    q = st[S_QTY]
    gross = side * q * (px - st[S_ENTRY])
    fee = q * px * fee_rate
    st[S_CASH] += gross - fee
    st[S_FEES] += fee
    k = int(st[S_NT])
    if k < trades.shape[0]:
        trades[k, T_SIDE] = side
        trades[k, T_QTY] = q
        trades[k, T_ET] = st[S_ENT_T]
        trades[k, T_EP] = st[S_ENTRY]
        trades[k, T_XT] = t
        trades[k, T_XP] = px
        trades[k, T_PNL] = gross - st[S_TFEES] - fee + st[S_TFUND]
        trades[k, T_FEES] = st[S_TFEES] + fee
        trades[k, T_FUND] = st[S_TFUND]
        trades[k, T_REASON] = reason
        trades[k, T_FLAGS] = int(st[S_FLAGS]) | flags
        best = st[S_BEST]
        worst = st[S_WORST]
        if side > 0:
            best = max(best, px)
            worst = min(worst, px)
        else:
            best = min(best, px)
            worst = max(worst, px)
        trades[k, T_BEST] = best
        trades[k, T_WORST] = worst
        trades[k, T_EI] = st[S_ENT_I]
        trades[k, T_XI] = i
        trades[k, T_MARGIN] = st[S_MARGIN]
        trades[k, T_ADDS] = st[S_NADD]
        trades[k, T_EP0] = st[S_EP0]
        st[S_NT] = k + 1
    st[S_SIDE] = 0
    st[S_QTY] = 0.0
    st[S_SL] = np.nan
    st[S_TP] = np.nan
    st[S_TRSTOP] = np.nan
    st[S_FLAGS] = 0
    st[S_BETRIG] = np.nan
    st[S_BEON] = 0
    st[S_PADD] = 0


@njit(cache=_CACHE)
def _distance(mode, val, price, atr):
    if mode == 1:
        return price * val
    if mode == 2:
        return val
    if mode == 3:
        return val * atr if atr == atr else np.nan
    return np.nan


@njit(cache=_CACHE)
def _open(st, prm, side, raw_price, t, i, atr):
    px = raw_price * (1.0 + side * prm[P_SLIP])
    lev = prm[P_LEV]
    cash = st[S_CASH]
    if cash <= 0:
        st[S_SKIP] += 1
        return
    step = prm[P_QSTEP]
    if prm[P_SMODE] == 2:
        q = prm[P_SVAL]
    else:
        margin = cash * prm[P_SVAL] if prm[P_SMODE] == 0 else prm[P_SVAL]
        # como en Binance, el margen más la comisión de apertura tienen que caber en el saldo
        margin = min(margin, cash / (1.0 + lev * prm[P_TAKER]))
        q = margin * lev / px
    if step > 0:
        q = np.floor(q / step + 1e-9) * step
    margin = q * px / lev
    if q <= 0 or q * px < prm[P_MINNOT] or margin + q * px * prm[P_TAKER] > cash * (1.0 + 1e-9):
        st[S_SKIP] += 1
        return
    st[S_EQ0] = cash
    st[S_ATR0] = atr
    fee = q * px * prm[P_TAKER]
    st[S_CASH] -= fee
    st[S_FEES] += fee
    st[S_SIDE] = side
    st[S_QTY] = q
    st[S_ENTRY] = px
    st[S_MARGIN] = margin
    st[S_TFEES] = fee
    st[S_TFUND] = 0.0
    st[S_ENT_T] = t
    st[S_ENT_I] = i
    st[S_FLAGS] = 0
    st[S_BEST] = px
    st[S_WORST] = px
    st[S_NADD] = 0
    st[S_NOROOM] = 0
    st[S_BASEM] = margin
    st[S_LASTF] = px
    st[S_EP0] = px
    st[S_PADD] = 0
    _set_exits(st, prm, side, px, atr)
    st[S_TRSTOP] = np.nan
    st[S_TRD] = 0.0
    if prm[P_TRM] != 0:
        d = _distance(prm[P_TRM], prm[P_TRV], px, atr)
        if d == d:
            st[S_TRD] = d
            st[S_EXT] = px
            st[S_TRSTOP] = _trail_price(st, prm, px)
    _set_liq(st, prm)


@njit(cache=_CACHE)
def _set_exits(st, prm, side, px, atr):
    """SL, TP y break-even calculados desde el precio (promedio) de entrada."""
    d = _distance(prm[P_SLM], prm[P_SLV], px, atr)
    st[S_SL] = px - side * d if d == d else np.nan
    d = _distance(prm[P_TPM], prm[P_TPV], px, atr)
    st[S_TP] = px + side * d if d == d else np.nan
    if st[S_BEON] != 0:
        return
    st[S_BETRIG] = np.nan
    if prm[P_BEM] != 0:
        d = _distance(prm[P_BEM], prm[P_BEV], px, atr)
        if d == d and d > 0:
            st[S_BETRIG] = px + side * d
            st[S_BEPX] = px * (1.0 + side * (2.0 * prm[P_TAKER] + prm[P_SLIP]))


@njit(cache=_CACHE)
def _set_liq(st, prm):
    side = st[S_SIDE]
    q = st[S_QTY]
    px = st[S_ENTRY]
    margin = st[S_MARGIN]
    mmr = prm[P_MMR]
    if side > 0:
        lp = (q * px - margin) / (q * (1.0 - mmr))
        st[S_LIQ] = lp if lp > 0 else 0.0
    else:
        st[S_LIQ] = (margin + q * px) / (q * (1.0 + mmr))


@njit(cache=_CACHE)
def _add(st, prm, raw_price, atr, is_limit):
    """Recompra: suma a la posición abierta; el precio de entrada pasa a ser el promedio.
    Con `is_limit` es una orden límite que ya estaba puesta: se llena a su precio, con comisión maker."""
    side = st[S_SIDE]
    px = raw_price if is_limit else raw_price * (1.0 + side * prm[P_SLIP])
    fee_rate = prm[P_MAKER] if is_limit else prm[P_TAKER]
    lev = prm[P_LEV]
    if prm[P_DCAMODE] == 1:
        margin = prm[P_STEPM + int(st[S_NADD])]
        if prm[P_DCAPCT] != 0:
            margin *= st[S_EQ0]
    else:
        margin = st[S_BASEM] * prm[P_DCAS] * prm[P_DCAM] ** st[S_NADD]
    q = margin * lev / px
    step = prm[P_QSTEP]
    if step > 0:
        q = np.floor(q / step + 1e-9) * step
    margin = q * px / lev
    # si no alcanza el capital libre, se recompra con lo que queda (dejando para la comisión)
    # margen aislado: la pérdida abierta la absorbe el margen de la posición, no el saldo disponible
    free = st[S_CASH] - st[S_MARGIN]
    room = free / (1.0 + lev * fee_rate) * 0.999
    if margin > room:
        q = room * lev / px
        if step > 0:
            q = np.floor(q / step + 1e-9) * step
        margin = q * px / lev
        if q > 0 and q * px >= prm[P_MINNOT]:
            st[S_ADDCUT] += 1
    if q <= 0 or q * px < prm[P_MINNOT]:
        st[S_ADDSKIP] += 1
        st[S_PADD] = 0
        st[S_NOROOM] = 1  # sin capital: no se sigue intentando en esta operación
        return
    fee = q * px * fee_rate
    st[S_CASH] -= fee
    st[S_FEES] += fee
    st[S_TFEES] += fee
    q0 = st[S_QTY]
    avg = (q0 * st[S_ENTRY] + q * px) / (q0 + q)
    st[S_QTY] = q0 + q
    st[S_ENTRY] = avg
    st[S_MARGIN] += margin
    st[S_NADD] += 1
    st[S_ADDS] += 1
    st[S_LASTF] = px
    _set_exits(st, prm, side, avg, atr)
    _set_liq(st, prm)


@njit(cache=_CACHE)
def _funding(st, prm, frt, frr, frm, t, last_px):
    """Aplica los funding con hora <= t (solo si hay posición abierta)."""
    k = int(st[S_FP])
    n = frt.shape[0]
    while k < n and frt[k] <= t:
        if st[S_SIDE] != 0 and prm[P_FUND] != 0:
            m = frm[k]
            if m != m:
                m = last_px
            amt = -st[S_SIDE] * st[S_QTY] * m * frr[k]
            st[S_CASH] += amt
            st[S_TFUND] += amt
            st[S_FUND] += amt
        k += 1
    st[S_FP] = k


@njit(cache=_CACHE)
def _touch(st, p):
    side = st[S_SIDE]
    if side > 0:
        if p > st[S_BEST]:
            st[S_BEST] = p
        if p < st[S_WORST]:
            st[S_WORST] = p
    else:
        if p < st[S_BEST]:
            st[S_BEST] = p
        if p > st[S_WORST]:
            st[S_WORST] = p
    e = equity(st, p)
    if e < st[S_EQLOW]:
        st[S_EQLOW] = e
    trig = st[S_BETRIG]
    if trig == trig and side * (p - trig) >= 0:
        # stop a break-even: entrada + comisiones de ida y vuelta (y el deslizamiento de la salida)
        be = st[S_BEPX]
        sl = st[S_SL]
        if sl != sl or side * (be - sl) > 0:
            st[S_SL] = be
            st[S_BEON] = 1
        st[S_BETRIG] = np.nan


@njit(cache=_CACHE)
def _exit_stop(st, prm, px, reason, is1s, t, i, trades):
    flags = 0
    if reason == R_TRAIL and st[S_MOVED] != 0 and not is1s:
        flags = FLAG_PATH
    _touch(st, px)
    _close(st, prm, px * (1.0 - st[S_SIDE] * prm[P_SLIP]), prm[P_TAKER], t, i, reason, flags, trades)


@njit(cache=_CACHE)
def _exit_tp(st, prm, px, t, i, trades):
    _touch(st, px)
    if prm[P_TPMAKER] != 0:
        _close(st, prm, px, prm[P_MAKER], t, i, R_TP, 0, trades)
    else:
        _close(st, prm, px * (1.0 - st[S_SIDE] * prm[P_SLIP]), prm[P_TAKER], t, i, R_TP, 0, trades)


@njit(cache=_CACHE)
def _limit_level(st, prm):
    """Precio de la próxima recompra límite de la tabla (nan = no hay)."""
    if prm[P_DCAORD] == 0 or prm[P_DCAMODE] != 1 or st[S_SIDE] == 0 or st[S_NOROOM] != 0:
        return np.nan
    n = int(st[S_NADD])
    if n >= prm[P_DCAN]:
        return np.nan
    return st[S_EP0] * (1.0 - st[S_SIDE] * prm[P_STEPD + n])


@njit(cache=_CACHE)
def _fill_limits(st, prm, a, b):
    """Llena las recompras límite que alcanza el precio yendo de a hasta b (en contra de la posición),
    siempre que el stop o la liquidación no lleguen antes. Devuelve el precio de la última compra (o a)."""
    side = st[S_SIDE]
    last = a
    while True:
        lvl = _limit_level(st, prm)
        if lvl != lvl or side * (lvl - b) < prm[P_CROSS]:
            return last
        stop, rs = _stop(st)
        if stop == stop and side * (stop - lvl) >= 0:
            return last  # el stop está antes que la recompra
        lp = st[S_LIQ]
        if lp > 0 and side * (lp - lvl) >= 0:
            return last  # la liquidación llega antes que la recompra
        fill = lvl if side * (last - lvl) > 0 else last  # si el precio ya saltó más allá, se llena ahí
        n0 = st[S_NADD]
        _touch(st, fill)
        _add(st, prm, fill, st[S_ATR0], True)
        if st[S_NADD] == n0:
            return last
        last = fill


@njit(cache=_CACHE)
def _point(st, prm, p, is1s, t, i, trades):
    """Salto a un precio (apertura de la vela fina): si ya pasó el stop o el TP, se ejecuta ahí."""
    side = st[S_SIDE]
    _fill_limits(st, prm, p, p)
    stop, reason = _stop(st)
    tp = st[S_TP]
    if stop == stop and side * (p - stop) <= 0:
        _exit_stop(st, prm, p, reason, is1s, t, i, trades)
        return True
    if tp == tp and side * (p - tp) >= prm[P_CROSS]:
        _exit_tp(st, prm, p, t, i, trades)
        return True
    _touch(st, p)
    return False


@njit(cache=_CACHE)
def _segment(st, prm, a, b, is1s, t, i, trades):
    """Tramo monótono de a hasta b."""
    side = st[S_SIDE]
    if side * (b - a) < 0:  # en contra de la posición
        a2 = _fill_limits(st, prm, a, b)
        stop, reason = _stop(st)
        if stop == stop and side * (a2 - stop) <= 0:
            # con la recompra el stop (desde el nuevo promedio) quedó por encima del precio: sale ahí
            _exit_stop(st, prm, a2, reason, is1s, t, i, trades)
            return True
        if stop == stop and side * (b - stop) <= 0:
            _exit_stop(st, prm, stop, reason, is1s, t, i, trades)
            return True
        _touch(st, b)
        return False
    if b == a:
        return False
    tp = st[S_TP]
    if tp == tp and side * (b - tp) >= prm[P_CROSS]:
        _exit_tp(st, prm, tp, t, i, trades)
        return True
    _touch(st, b)
    if st[S_TRD] != 0 or (prm[P_TRM] == 1 and st[S_TRSTOP] == st[S_TRSTOP]):
        if side * (b - st[S_EXT]) > 0:
            st[S_EXT] = b
            nt = _trail_price(st, prm, b)
            if side * (nt - st[S_TRSTOP]) > 0:
                st[S_TRSTOP] = nt
                st[S_MOVED] = 1
    return False


@njit(cache=_CACHE)
def _walk(st, prm, o, h, lo, c, is1s, t, i, trades):
    """Recorre una vela fina con la posición abierta. Devuelve True si la posición se cerró."""
    st[S_MOVED] = 0
    side = st[S_SIDE]
    if not is1s:
        stop, reason = _stop(st)
        tp = st[S_TP]
        if stop == stop and tp == tp:
            hit_stop = (lo <= stop) if side > 0 else (h >= stop)
            hit_tp = (h - tp >= prm[P_CROSS]) if side > 0 else (tp - lo >= prm[P_CROSS])
            if hit_stop and hit_tp:
                st[S_AMBIG] += 1
                px = o if side * (o - stop) <= 0 else stop
                _touch(st, px)
                _close(st, prm, px * (1.0 - side * prm[P_SLIP]), prm[P_TAKER], t, i, reason, FLAG_AMBIG, trades)
                return True
    if _point(st, prm, o, is1s, t, i, trades):
        return True
    if (h - o) < (o - lo):
        e1, e2 = h, lo
    else:
        e1, e2 = lo, h
    if _segment(st, prm, o, e1, is1s, t, i, trades):
        return True
    if _segment(st, prm, e1, e2, is1s, t, i, trades):
        return True
    if _segment(st, prm, e2, c, is1s, t, i, trades):
        return True
    return False


@njit(cache=_CACHE)
def _liq_check(st, prm, mt, mh, ml, t0, span, last_lo, last_hi, t, i, trades):
    """Revisa la liquidación con el peor precio de marca entre t0 y t0+span."""
    if st[S_SIDE] == 0 or st[S_LIQ] <= 0:
        return False
    k = int(st[S_MP])
    n = mt.shape[0]
    while k < n and mt[k] < t0:
        k += 1
    st[S_MP] = k
    worst_lo = np.inf
    worst_hi = -np.inf
    found = False
    while k < n and mt[k] < t0 + span:
        found = True
        if ml[k] < worst_lo:
            worst_lo = ml[k]
        if mh[k] > worst_hi:
            worst_hi = mh[k]
        k += 1
    flags = 0
    if not found:
        worst_lo = last_lo
        worst_hi = last_hi
        st[S_NOMARK] += 1
        flags = FLAG_MARK_EST
    lp = st[S_LIQ]
    if (st[S_SIDE] > 0 and worst_lo <= lp) or (st[S_SIDE] < 0 and worst_hi >= lp):
        _liquidate(st, prm, t, i, flags, trades)
        return True
    return False


@njit(cache=_CACHE)
def run_bars(tt, to, th, tl, tc, sig, atrv, fi0, fi1, ft, fo, fh, fl, fc, f1s,
             mt, mh, ml, frt, frr, frm, prm, st, trades, eq_close, eq_low, eq_side, i0, i1):
    """Procesa las velas de la temporalidad elegida i0..i1-1 (con sus velas finas de este tramo).

    sig[i]: bits de las señales al cierre de la vela i (1 entrada long, 2 salida long, 4 entrada short,
    8 salida short). El estado `st` se conserva entre llamadas.
    """
    n_all = tt.shape[0]
    tf_ms = prm[P_TFMS]
    along = prm[P_ALONG] != 0
    ashort = prm[P_ASHORT] != 0
    for i in range(i0, i1):
        t = tt[i]
        in_win = t >= prm[P_START] and t < prm[P_END]
        _funding(st, prm, frt, frr, frm, t, to[i])
        if st[S_PEND] != 0:
            st[S_PEND] = 0
            tgt = st[S_PTGT]
            if in_win:
                side = st[S_SIDE]
                if side != 0 and tgt != side:
                    reason = R_REVERSE if tgt != 0 else R_SIGNAL
                    px = to[i] * (1.0 - side * prm[P_SLIP])
                    _touch(st, to[i])
                    _close(st, prm, px, prm[P_TAKER], t, i, reason, 0, trades)
                if tgt != 0 and st[S_SIDE] == 0:
                    _open(st, prm, tgt, to[i], t, i, atrv[i - 1] if i > 0 else np.nan)
        if st[S_PADD] != 0:
            st[S_PADD] = 0
            if in_win and st[S_SIDE] != 0:
                _add(st, prm, to[i], atrv[i - 1] if i > 0 else np.nan, False)
        st[S_EQLOW] = equity(st, to[i])
        if st[S_SIDE] != 0:
            a0 = fi0[i]
            a1 = fi1[i]
            if a1 > a0:
                mlo = np.inf
                mhi = -np.inf
                for j in range(a0, a1):
                    _funding(st, prm, frt, frr, frm, ft[j], fo[j])
                    if fl[j] < mlo:
                        mlo = fl[j]
                    if fh[j] > mhi:
                        mhi = fh[j]
                    if _walk(st, prm, fo[j], fh[j], fl[j], fc[j], f1s[j] != 0, ft[j], i, trades):
                        break
                    minute = (ft[j] // 60_000) * 60_000
                    if j == a1 - 1 or (ft[j + 1] // 60_000) * 60_000 != minute:
                        if _liq_check(st, prm, mt, mh, ml, minute, 60_000, mlo, mhi, ft[j], i, trades):
                            break
                        mlo = np.inf
                        mhi = -np.inf
            else:
                if not _walk(st, prm, to[i], th[i], tl[i], tc[i], False, t, i, trades):
                    _liq_check(st, prm, mt, mh, ml, t, tf_ms, tl[i], th[i], t, i, trades)
        e = equity(st, tc[i])
        eq_close[i] = e
        eq_low[i] = min(st[S_EQLOW], e)
        eq_side[i] = st[S_SIDE]
        st[S_LASTC] = tc[i]
        # señales al cierre -> orden para la próxima apertura
        if in_win and i + 1 < n_all:
            s = sig[i]
            side = st[S_SIDE]
            tgt = side
            if side > 0:
                if (s & 4) and ashort:
                    tgt = -1
                elif s & 2:
                    tgt = 0
            elif side < 0:
                if (s & 1) and along:
                    tgt = 1
                elif s & 8:
                    tgt = 0
            else:
                el = (s & 1) != 0 and along
                es = (s & 4) != 0 and ashort
                if el and not es:
                    tgt = 1
                elif es and not el:
                    tgt = -1
            if tgt != side:
                st[S_PEND] = 1
                st[S_PTGT] = tgt
            elif side != 0 and st[S_NADD] < prm[P_DCAN] and st[S_NOROOM] == 0 and not (
                    prm[P_DCAMODE] == 1 and prm[P_DCAORD] != 0):
                addbit = 16 if side > 0 else 32
                if prm[P_DCAMODE] == 1:
                    # tabla: la recompra n se activa con el precio a su distancia de la ENTRADA INICIAL
                    far = side * (st[S_EP0] - tc[i]) >= st[S_EP0] * prm[P_STEPD + int(st[S_NADD])]
                else:
                    far = side * (st[S_LASTF] - tc[i]) >= st[S_LASTF] * prm[P_DCAD]
                if (s & addbit) and far:
                    st[S_PADD] = 1
    return 0


@njit(cache=_CACHE)
def close_at_end(st, prm, price, t, i, trades):
    if st[S_SIDE] != 0:
        _touch(st, price)
        _close(st, prm, price * (1.0 - st[S_SIDE] * prm[P_SLIP]), prm[P_TAKER], t, i, R_END, 0, trades)
