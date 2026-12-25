"""Núcleo numérico (Numba) del bot de grid de futuros.

Modelo (igual que el grid de futuros de Binance):
  - Niveles L0 < L1 < … < LN  →  N «casillas». La casilla i está entre Li y Li+1.
  - Cada casilla tiene una sola orden límite: o una COMPRA en Li (estado 0) o una VENTA en Li+1 (estado 1).
    Cuando se llena la compra, se pone la venta un nivel arriba, y al revés.
  - Al arrancar, el nivel más cercano al precio queda sin orden (como Binance).
  - Las casillas por encima del precio siempre quedan en estado 1 y las de abajo en estado 0, así que
    el estado completo es un solo número: n1 = cuántas casillas (las de arriba) están en estado 1.
  - Posición = q·n1 − B. B = 0 en «long», q·n1_inicial en «neutral» y q·N en «short».

Las órdenes del grid se llenan al precio del nivel (comisión maker) cuando el ÚLTIMO PRECIO lo toca
(modo «toque») o lo pasa al menos un tick (modo «cruce», por defecto). Dentro de cada vela el precio
recorre: cierre anterior → apertura → extremo más cercano → el otro extremo → cierre (regla de TradingView).
Con velas de 1 s ese orden casi no importa.

La liquidación se revisa con el precio de MARCA (máximo/mínimo del minuto); si no hay velas de marca
para ese minuto se usa el último precio y se cuenta como «estimación».
"""

from __future__ import annotations

import os

import numpy as np
from numba import njit

_CACHE = os.path.exists(__file__)

# --- índices del vector de estado (float64) ---------------------------------------------
S_N1 = 0  # casillas en estado 1
S_POS = 1  # posición con signo (DOGE)
S_AVG = 2  # precio medio de entrada
S_REAL = 3  # PnL realizado (sin comisiones ni funding)
S_FEES = 4  # comisiones pagadas (positivo = costo)
S_FUND = 5  # funding recibido (positivo = ingreso)
S_GP = 6  # ganancia bruta de los ciclos completos del grid
S_CYCLES = 7  # ciclos completos (compra+venta en la misma casilla)
S_FILLS = 8  # órdenes del grid llenadas
S_STARTED = 9  # 1 si el bot ya arrancó
S_STOPPED = 10  # 0 activo; 1 tope inferior; 2 tope superior; 3 liquidado
S_PREVC = 11  # último precio visto (cierre de la vela anterior), NaN al inicio
S_FI = 12  # índice del próximo funding
S_MI = 13  # índice del minuto de marca actual
S_HOUR = 14  # hora (ms) del registro de capital en curso
S_HMIN = 15  # capital mínimo dentro de esa hora
S_HCLOSE = 16  # capital al cierre de la última vela de esa hora
S_HPRICE = 17  # último precio de esa hora
S_MARK_EST = 18  # velas en las que la liquidación se revisó sin precio de marca
S_START_T = 19  # momento de arranque (ms)
S_START_P = 20  # precio de arranque
S_STOP_T = 21  # momento en que se detuvo
S_N1_INIT = 22
S_B = 23
S_PEAK = 24  # capital máximo hasta ahora (para el drawdown)
S_MAXDD = 25  # drawdown máximo (USDT)
S_MAXDD_PCT = 26  # drawdown máximo (% del pico)
S_MAXPOS = 27  # mayor posición absoluta
S_HPOS = 28  # posición al cierre de la hora
S_LIQ_P = 29  # precio de liquidación (si ocurrió)
S_LAST_T = 30  # momento de la última vela procesada
S_SIZE = 31

# --- índices del vector de parámetros ------------------------------------------------------
P_Q = 0  # cantidad por casilla (DOGE)
P_MODE = 1  # 0 neutral, 1 long, 2 short
P_MAKER = 2  # comisión maker (fracción)
P_TAKER = 3
P_CROSS = 4  # 0 = «toque»; > 0 = el precio debe pasar el nivel en esta cantidad (un tick)
P_TRIGGER = 5  # precio de activación (NaN = arranca de inmediato)
P_STOP_LO = 6  # detener si el precio baja a … (NaN = no)
P_STOP_HI = 7  # detener si el precio sube a … (NaN = no)
P_SLIP = 8  # deslizamiento de las órdenes a mercado (fracción)
P_MMR = 9  # margen de mantenimiento (fracción)
P_MARGIN = 10  # inversión (margen inicial, USDT)
P_START_T = 11  # no arrancar antes de este momento (ms)
P_END_T = 12  # ignorar velas desde este momento (ms)
P_STOP_MARK = 13  # 1 = los topes se revisan con el precio de marca
P_OPEN_INIT = 14  # 1 = long/short abren su posición a mercado al arrancar
P_SIZE = 15

# Tipos de ejecución en la lista de operaciones
F_GRID = 0
F_OPEN = 1  # posición inicial a mercado
F_STOP = 2  # cierre por tope (stop loss / take profit)
F_LIQ = 3  # liquidación
F_END = 4  # cierre al final de la prueba

HOUR_MS = 3_600_000


@njit(cache=_CACHE)
def _trade(st, d, price, fee_rate):
    """Aplica una operación de d DOGE (con signo) al precio dado y devuelve el PnL realizado."""
    pos = st[S_POS]
    avg = st[S_AVG]
    st[S_FEES] += abs(d) * price * fee_rate
    realized = 0.0
    if pos == 0.0 or (pos > 0.0) == (d > 0.0):
        new = pos + d
        st[S_AVG] = (avg * abs(pos) + price * abs(d)) / abs(new)
        st[S_POS] = new
    else:
        closed = min(abs(d), abs(pos))
        sign = 1.0 if pos > 0.0 else -1.0
        realized = closed * (price - avg) * sign
        new = pos + d
        if abs(new) < 1e-12:
            new = 0.0
        if new == 0.0:
            st[S_AVG] = 0.0
        elif (new > 0.0) != (pos > 0.0):
            st[S_AVG] = price  # se dio vuelta: lo que sobra abre al precio actual
        st[S_POS] = new
    st[S_REAL] += realized
    if abs(st[S_POS]) > st[S_MAXPOS]:
        st[S_MAXPOS] = abs(st[S_POS])
    return realized


@njit(cache=_CACHE)
def _equity(st, prm, price):
    return prm[P_MARGIN] + st[S_REAL] - st[S_FEES] + st[S_FUND] + st[S_POS] * (price - st[S_AVG])


@njit(cache=_CACHE)
def _record(fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf, t, price, qty, kind, slot, realized):
    fills_t[nf] = t
    fills_p[nf] = price
    fills_q[nf] = qty
    fills_k[nf] = kind
    fills_s[nf] = slot
    fills_r[nf] = realized
    return nf + 1


@njit(cache=_CACHE)
def _close_all(st, prm, t, price, kind, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf):
    pos = st[S_POS]
    if pos != 0.0:
        slip = prm[P_SLIP]
        px = price * (1.0 - slip) if pos > 0.0 else price * (1.0 + slip)
        r = _trade(st, -pos, px, prm[P_TAKER])
        nf = _record(fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf, t, px, -pos, kind, -1, r)
    return nf


@njit(cache=_CACHE)
def _start(st, prm, levels, lastside, t, price, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf):
    n = levels.shape[0] - 1
    # Como Binance: el nivel más cercano al precio queda sin orden; abajo compras, arriba ventas.
    k = 0
    best = abs(levels[0] - price)
    for j in range(1, n + 1):
        d = abs(levels[j] - price)
        if d < best:
            best = d
            k = j
    n1 = n - k  # casillas k..N-1 empiezan con su venta
    mode = int(prm[P_MODE])
    q = prm[P_Q]
    if mode == 0:
        b = q * n1
    elif prm[P_OPEN_INIT] == 0.0:
        # Sin posición inicial: el bot arranca sin posición. En long, las «ventas» de arriba son virtuales
        # (no hay nada que vender): cuando el precio pasa por ellas no se opera, solo sube el hueco y la
        # compra queda puesta un nivel debajo del precio. Así lo hace Binance (comprobado con un bot real:
        # 72 ciclos, igual que Binance). En short, al revés. Ver _segment.
        b = q * n1
    elif mode == 1:
        b = 0.0
    else:
        b = q * n
    st[S_N1] = n1
    st[S_N1_INIT] = n1
    st[S_B] = b
    st[S_STARTED] = 1.0
    st[S_START_T] = t
    st[S_START_P] = price
    target = q * n1 - b
    if target != 0.0:
        slip = prm[P_SLIP]
        px = price * (1.0 + slip) if target > 0.0 else price * (1.0 - slip)
        r = _trade(st, target, px, prm[P_TAKER])
        nf = _record(fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf, t, px, target, F_OPEN, -1, r)
    for i in range(n):
        lastside[i] = 0
    return nf


@njit(cache=_CACHE)
def _segment(st, prm, levels, lastside, t, a, b, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf):
    """Recorre el precio de a hasta b: llena las órdenes del grid y revisa los topes."""
    if a == b or st[S_STOPPED] != 0.0:
        return nf
    n = levels.shape[0] - 1
    q = prm[P_Q]
    cross = prm[P_CROSS]
    use_last_stops = prm[P_STOP_MARK] == 0.0
    mode = int(prm[P_MODE])
    tiny = q * 1e-9
    if b > a:
        hi = prm[P_STOP_HI]
        while True:
            n1 = int(st[S_N1])
            s_lvl = levels[n - n1 + 1] if n1 > 0 else np.inf
            if use_last_stops and hi == hi and hi <= b and hi <= s_lvl:
                nf = _close_all(st, prm, t, max(hi, a), F_STOP, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
                st[S_STOPPED] = 2.0
                st[S_STOP_T] = t
                return nf
            if n1 > 0 and s_lvl <= b - cross and mode == 1 and st[S_POS] <= tiny:
                # long sin posición: venta virtual, el hueco sube con el precio
                st[S_N1] = n1 - 1
                st[S_B] -= q
                lastside[n - n1] = 0
            elif n1 > 0 and s_lvl <= b - cross:
                slot = n - n1
                r = _trade(st, -q, s_lvl, prm[P_MAKER])
                nf = _record(fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf, t, s_lvl, -q, F_GRID, slot, r)
                st[S_N1] = n1 - 1
                st[S_FILLS] += 1.0
                if lastside[slot] == 1:
                    st[S_GP] += q * (levels[slot + 1] - levels[slot])
                    st[S_CYCLES] += 1.0
                    lastside[slot] = 0
                else:
                    lastside[slot] = -1
            else:
                break
    else:
        lo = prm[P_STOP_LO]
        while True:
            n1 = int(st[S_N1])
            b_lvl = levels[n - n1 - 1] if n1 < n else -np.inf
            if use_last_stops and lo == lo and lo >= b and lo >= b_lvl:
                nf = _close_all(st, prm, t, min(lo, a), F_STOP, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
                st[S_STOPPED] = 1.0
                st[S_STOP_T] = t
                return nf
            if n1 < n and b_lvl >= b + cross and mode == 2 and st[S_POS] >= -tiny:
                # short sin posición: compra virtual, el hueco baja con el precio
                st[S_N1] = n1 + 1
                st[S_B] += q
                lastside[n - n1 - 1] = 0
            elif n1 < n and b_lvl >= b + cross:
                slot = n - n1 - 1
                r = _trade(st, q, b_lvl, prm[P_MAKER])
                nf = _record(fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf, t, b_lvl, q, F_GRID, slot, r)
                st[S_N1] = n1 + 1
                st[S_FILLS] += 1.0
                if lastside[slot] == -1:
                    st[S_GP] += q * (levels[slot + 1] - levels[slot])
                    st[S_CYCLES] += 1.0
                    lastside[slot] = 0
                else:
                    lastside[slot] = 1
            else:
                break
    return nf


@njit(cache=_CACHE)
def _flush_hour(st, eq_t, eq_c, eq_min, eq_pos, eq_px, ne):
    if st[S_HOUR] >= 0.0:
        eq_t[ne] = st[S_HOUR]
        eq_c[ne] = st[S_HCLOSE]
        eq_min[ne] = st[S_HMIN]
        eq_pos[ne] = st[S_HPOS]
        eq_px[ne] = st[S_HPRICE]
        ne += 1
    return ne


@njit(cache=_CACHE)
def run_chunk(
    t, o, h, lo_, c,  # velas (último precio)
    mt, mh, ml,  # velas de marca de 1 m (pueden estar vacías)
    ft, fr, fm,  # funding: momento, tasa y precio de marca en ese momento (NaN = usar el último)
    levels, prm, st, lastside,
    fills_t, fills_p, fills_q, fills_k, fills_s, fills_r,
    eq_t, eq_c, eq_min, eq_pos, eq_px,
    i0,
):
    """Procesa velas desde i0. Devuelve (índice donde paró, operaciones escritas, registros de capital escritos).

    Se detiene antes de tiempo si los búferes de salida se están llenando: Python los vacía y vuelve a llamar.
    """
    n_bars = t.shape[0]
    nlev = levels.shape[0]
    cap_f = fills_t.shape[0] - 2 * nlev - 8
    cap_e = eq_t.shape[0] - 2
    nf = 0
    ne = 0
    margin = prm[P_MARGIN]
    i = i0
    while i < n_bars:
        if nf >= cap_f or ne >= cap_e:
            break
        ti = t[i]
        if ti >= prm[P_END_T]:
            i = n_bars
            break
        if st[S_STOPPED] != 0.0:
            i = n_bars
            break
        oi = o[i]
        hi = h[i]
        li = lo_[i]
        ci = c[i]
        prev = st[S_PREVC]
        tf = float(ti)
        mid_start = False

        # --- arranque -----------------------------------------------------------------------
        if st[S_STARTED] == 0.0:
            if ti < prm[P_START_T]:
                st[S_PREVC] = ci
                i += 1
                continue
            trig = prm[P_TRIGGER]
            if trig != trig:
                nf = _start(st, prm, levels, lastside, tf, oi, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
                prev = oi
            else:
                p0 = oi if prev != prev else prev
                lo_b = min(p0, li)
                hi_b = max(p0, hi)
                if lo_b <= trig <= hi_b:
                    # arranca al precio de activación (o a la apertura si la vela abrió más allá)
                    px = trig
                    if (p0 < trig and oi > trig) or (p0 > trig and oi < trig):
                        px = oi
                    nf = _start(st, prm, levels, lastside, tf, px, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
                    prev = px
                    mid_start = px != oi
                else:
                    st[S_PREVC] = ci
                    i += 1
                    continue
            # el funding anterior al arranque no cuenta
            fi = int(st[S_FI])
            while fi < ft.shape[0] and ft[fi] <= ti:
                fi += 1
            st[S_FI] = fi

        # --- funding (se cobra/paga al comienzo de la vela que contiene la hora de funding) ---
        fi = int(st[S_FI])
        while fi < ft.shape[0] and ft[fi] <= ti:
            mp = fm[fi]
            if mp != mp:
                mp = oi
            st[S_FUND] -= st[S_POS] * mp * fr[fi]
            fi += 1
        st[S_FI] = fi

        # --- recorrido del precio dentro de la vela -----------------------------------------
        if prev != prev:
            prev = oi
        if mid_start:
            # arrancó a mitad de la vela: solo se recorre desde ahí hasta el cierre
            nf = _segment(st, prm, levels, lastside, tf, prev, ci, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
        elif hi - oi <= oi - li:
            nf = _segment(st, prm, levels, lastside, tf, prev, oi, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
            nf = _segment(st, prm, levels, lastside, tf, oi, hi, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
            nf = _segment(st, prm, levels, lastside, tf, hi, li, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
            nf = _segment(st, prm, levels, lastside, tf, li, ci, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
        else:
            nf = _segment(st, prm, levels, lastside, tf, prev, oi, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
            nf = _segment(st, prm, levels, lastside, tf, oi, li, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
            nf = _segment(st, prm, levels, lastside, tf, li, hi, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
            nf = _segment(st, prm, levels, lastside, tf, hi, ci, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
        st[S_PREVC] = ci
        st[S_LAST_T] = tf

        # --- precio de marca del minuto (para liquidación y topes con marca) -----------------
        mi = int(st[S_MI])
        while mi + 1 < mt.shape[0] and mt[mi + 1] <= ti:
            mi += 1
        st[S_MI] = mi
        has_mark = mt.shape[0] > 0 and mt[mi] <= ti < mt[mi] + 60_000
        if has_mark:
            mk_hi = mh[mi]
            mk_lo = ml[mi]
        else:
            mk_hi = hi
            mk_lo = li

        if st[S_STOPPED] == 0.0 and prm[P_STOP_MARK] != 0.0:
            slo = prm[P_STOP_LO]
            shi = prm[P_STOP_HI]
            if slo == slo and mk_lo <= slo:
                nf = _close_all(st, prm, tf, ci, F_STOP, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
                st[S_STOPPED] = 1.0
                st[S_STOP_T] = tf
            elif shi == shi and mk_hi >= shi:
                nf = _close_all(st, prm, tf, ci, F_STOP, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, nf)
                st[S_STOPPED] = 2.0
                st[S_STOP_T] = tf

        # --- liquidación ---------------------------------------------------------------------
        pos = st[S_POS]
        if st[S_STOPPED] == 0.0 and pos != 0.0:
            if not has_mark:
                st[S_MARK_EST] += 1.0
            worst = mk_lo if pos > 0.0 else mk_hi
            eq_w = _equity(st, prm, worst)
            if eq_w <= prm[P_MMR] * abs(pos) * worst:
                m = margin + st[S_REAL] - st[S_FEES] + st[S_FUND]
                avg = st[S_AVG]
                mmr = prm[P_MMR]
                if pos > 0.0:
                    lp = (pos * avg - m) / (pos * (1.0 - mmr))
                else:
                    s = -pos
                    lp = (m + s * avg) / (s * (1.0 + mmr))
                st[S_LIQ_P] = lp
                fills_t[nf] = tf
                fills_p[nf] = lp
                fills_q[nf] = -pos
                fills_k[nf] = F_LIQ
                fills_s[nf] = -1
                # se pierde todo el margen: el capital (margen + real − comisiones + funding) queda en 0
                new_real = st[S_FEES] - st[S_FUND] - margin
                fills_r[nf] = new_real - st[S_REAL]
                nf += 1
                st[S_REAL] = new_real
                st[S_POS] = 0.0
                st[S_AVG] = 0.0
                st[S_STOPPED] = 3.0
                st[S_STOP_T] = tf

        # --- registro de capital por hora y drawdown ---------------------------------------------
        if st[S_STARTED] != 0.0:
            pos = st[S_POS]
            eq_close = _equity(st, prm, ci)
            # el peor momento de la vela se mide con el precio de marca (como Binance muestra el PnL
            # no realizado y decide la liquidación); sin marca, con el último precio
            if pos > 0.0:
                eq_low = min(_equity(st, prm, mk_lo), eq_close)
            elif pos < 0.0:
                eq_low = min(_equity(st, prm, mk_hi), eq_close)
            else:
                eq_low = eq_close
            if st[S_STOPPED] == 3.0:
                eq_low = 0.0
                eq_close = 0.0
            hour = float((ti // HOUR_MS) * HOUR_MS)
            if hour != st[S_HOUR]:
                ne = _flush_hour(st, eq_t, eq_c, eq_min, eq_pos, eq_px, ne)
                st[S_HOUR] = hour
                st[S_HMIN] = eq_low
            elif eq_low < st[S_HMIN]:
                st[S_HMIN] = eq_low
            st[S_HCLOSE] = eq_close
            st[S_HPRICE] = ci
            st[S_HPOS] = st[S_POS]
            if eq_close > st[S_PEAK]:
                st[S_PEAK] = eq_close
            dd = st[S_PEAK] - eq_low
            if dd > st[S_MAXDD]:
                st[S_MAXDD] = dd
            if st[S_PEAK] > 0.0 and dd / st[S_PEAK] > st[S_MAXDD_PCT]:
                st[S_MAXDD_PCT] = dd / st[S_PEAK]
        i += 1
    return i, nf, ne


@njit(cache=_CACHE)
def close_at_end(st, prm, t, price, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r):
    return _close_all(st, prm, t, price, F_END, fills_t, fills_p, fills_q, fills_k, fills_s, fills_r, 0)


@njit(cache=_CACHE)
def flush_hour(st, eq_t, eq_c, eq_min, eq_pos, eq_px):
    return _flush_hour(st, eq_t, eq_c, eq_min, eq_pos, eq_px, 0)


def new_state() -> np.ndarray:
    st = np.zeros(S_SIZE, dtype=np.float64)
    st[S_PREVC] = np.nan
    st[S_HOUR] = -1.0
    st[S_STOP_T] = np.nan
    st[S_START_T] = np.nan
    st[S_START_P] = np.nan
    st[S_LIQ_P] = np.nan
    st[S_LAST_T] = np.nan
    return st
