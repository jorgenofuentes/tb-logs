"""Motor de backtest sencillo y honesto para los CSV de data/.

Principios:
  - Sin mirar al futuro: la señal se calcula al cierre de la barra N y se entra
    en la apertura de la barra N+1.
  - El spread se cobra de verdad, barra a barra, usando la columna `spread`
    del propio CSV. Nada de costes inventados.
  - Si en la misma barra se tocan stop y objetivo, se asume que saltó el stop.
    Es lo pesimista, y es lo que hay que asumir sin datos de tick.
  - Una posición a la vez. Sin piramidar, sin promediar.

Los CSV traen OHLC de BID. Comprar se hace a ask = bid + spread, vender a bid.
"""

import csv
import datetime as dt
import math
from dataclasses import dataclass


# Especificaciones por símbolo: tamaño del punto y valor monetario de 1 punto
# de índice por lote. Calibrado contra trades_*_v0.4.0.csv, donde un SL de
# 25.61 puntos con lote 1.0 daba un riesgo de 25.61 unidades de cuenta.
SPECS = {
    "US30_SB": {"point": 0.1, "value_per_index_point": 1.0},
    "US500_SB": {"point": 0.1, "value_per_index_point": 1.0},
    "NAS100_SB": {"point": 0.1, "value_per_index_point": 1.0},
    "XAUUSD_SB": {"point": 0.01, "value_per_index_point": 100.0},
    "USDJPY_SB": {"point": 0.001, "value_per_index_point": 1000.0},
}


@dataclass
class Bar:
    time: dt.datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    spread_pts: int


def load(path):
    """Lee un CSV de data/ y devuelve una lista de Bar ordenada por tiempo."""
    bars = []
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            bars.append(
                Bar(
                    time=dt.datetime.fromtimestamp(int(row["time"]), dt.timezone.utc),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=int(row["tick_volume"]),
                    spread_pts=int(row["spread"]),
                )
            )
    bars.sort(key=lambda b: b.time)
    return bars


def atr(bars, period=14):
    """ATR clásico de Wilder. atr[i] sólo usa barras hasta la i, nunca después."""
    out = [None] * len(bars)
    trs = []
    for i, b in enumerate(bars):
        if i == 0:
            trs.append(b.high - b.low)
            continue
        prev_close = bars[i - 1].close
        tr = max(b.high - b.low, abs(b.high - prev_close), abs(b.low - prev_close))
        trs.append(tr)
        if i == period:
            out[i] = sum(trs[1 : period + 1]) / period
        elif i > period:
            out[i] = (out[i - 1] * (period - 1) + tr) / period
    return out


@dataclass
class Trade:
    symbol: str
    direction: int          # +1 largo, -1 corto
    ts_open: dt.datetime
    ts_close: dt.datetime
    entry: float            # precio realmente pagado, spread incluido
    exit: float             # precio realmente recibido, spread incluido
    stop: float
    target: float
    risk_points: float      # distancia al stop en puntos de índice
    r_multiple: float       # resultado en múltiplos del riesgo, neto de spread
    spread_cost_points: float
    reason: str
    bars_held: int


def run(bars, signal_fn, symbol, atr_period=14, atr_mult=2.0, rr=2.0,
        start=None, end=None):
    """Recorre las barras aplicando signal_fn y devuelve la lista de Trade.

    signal_fn(bars, i) -> +1 (largo), -1 (corto) o 0 (nada), evaluado al cierre
    de la barra i. La entrada ocurre en la apertura de la barra i+1.
    """
    spec = SPECS[symbol]
    point = spec["point"]
    a = atr(bars, atr_period)

    trades = []
    pos = None

    for i in range(len(bars) - 1):
        b = bars[i]
        if start and b.time < start:
            continue
        if end and b.time > end:
            break

        # --- gestión de la posición abierta, sobre la barra actual ---
        if pos is not None:
            hit_stop = (b.low <= pos["stop"]) if pos["dir"] > 0 else (b.high >= pos["stop"])
            hit_tgt = (b.high >= pos["target"]) if pos["dir"] > 0 else (b.low <= pos["target"])

            exit_px = None
            reason = None
            if hit_stop:                      # pesimista: el stop manda
                exit_px, reason = pos["stop"], "stop"
            elif hit_tgt:
                exit_px, reason = pos["target"], "target"

            if exit_px is not None:
                # Cerrar un largo = vender a bid. Cerrar un corto = comprar a ask.
                spread_px = b.spread_pts * point
                if pos["dir"] < 0:
                    exit_px += spread_px
                gross = (exit_px - pos["entry"]) * pos["dir"]
                trades.append(
                    Trade(
                        symbol=symbol,
                        direction=pos["dir"],
                        ts_open=pos["ts"],
                        ts_close=b.time,
                        entry=pos["entry"],
                        exit=exit_px,
                        stop=pos["stop"],
                        target=pos["target"],
                        risk_points=pos["risk"],
                        r_multiple=gross / pos["risk"],
                        spread_cost_points=pos["spread_in"] + (spread_px if pos["dir"] < 0 else 0.0),
                        reason=reason,
                        bars_held=i - pos["i"],
                    )
                )
                pos = None

        # --- buscar entrada nueva ---
        if pos is None and a[i] is not None and a[i] > 0:
            sig = signal_fn(bars, i)
            if sig != 0:
                nxt = bars[i + 1]
                spread_px = nxt.spread_pts * point
                # Comprar a ask, vender a bid.
                entry = nxt.open + spread_px if sig > 0 else nxt.open
                risk = a[i] * atr_mult
                stop = entry - risk * sig
                target = entry + risk * rr * sig
                pos = {
                    "dir": sig, "ts": nxt.time, "i": i + 1, "entry": entry,
                    "stop": stop, "target": target, "risk": risk,
                    "spread_in": spread_px if sig > 0 else 0.0,
                }

    return trades


def stats(trades):
    """Métricas de un conjunto de operaciones. Todo en múltiplos de R."""
    if not trades:
        return {"n": 0}

    rs = [t.r_multiple for t in trades]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]

    equity, peak, max_dd = 0.0, 0.0, 0.0
    for r in rs:
        equity += r
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)

    gross_win = sum(wins)
    gross_loss = abs(sum(losses))

    # Cuánto se ha comido el spread, expresado en R
    cost_r = sum(t.spread_cost_points / t.risk_points for t in trades)

    # Significación: ¿la esperanza se distingue del cero, o es ruido?
    # t = esperanza / error estándar. Por debajo de |t|=2 no hay nada que mirar,
    # y aun con t>2 hay que descontar cuántas variantes se han probado.
    exp = sum(rs) / len(trades)
    if len(trades) > 1:
        var = sum((r - exp) ** 2 for r in rs) / (len(trades) - 1)
        se = math.sqrt(var / len(trades))
    else:
        se = float("nan")
    t_stat = exp / se if se else float("nan")

    return {
        "n": len(trades),
        "win_rate": 100.0 * len(wins) / len(trades),
        "total_r": sum(rs),
        "expectancy_r": exp,
        "se_r": se,
        "t": t_stat,
        "profit_factor": (gross_win / gross_loss) if gross_loss else math.inf,
        "max_dd_r": max_dd,
        "cost_r": cost_r,
        "avg_bars": sum(t.bars_held for t in trades) / len(trades),
    }


def fmt(name, s):
    if s.get("n", 0) == 0:
        return f"{name:<22} sin operaciones"
    veredicto = "ruido" if abs(s["t"]) < 2 else ("SEÑAL" if s["t"] > 0 else "neg.")
    return (
        f"{name:<22} n={s['n']:>5}  acierto={s['win_rate']:>5.1f}%  "
        f"R total={s['total_r']:>8.1f}  esperanza={s['expectancy_r']:>+6.3f}R  "
        f"t={s['t']:>+5.2f} {veredicto:<5}  PF={s['profit_factor']:>5.2f}  "
        f"maxDD={s['max_dd_r']:>6.1f}R  coste={s['cost_r']:>6.1f}R"
    )
