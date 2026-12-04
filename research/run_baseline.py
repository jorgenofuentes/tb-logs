"""Primera medición honesta: ruptura Donchian sobre US30 H1.

La regla más simple que se puede escribir:
  - Largo si el cierre supera el máximo de las N barras anteriores.
  - Corto si el cierre perfora el mínimo de las N barras anteriores.
  - Stop a k x ATR(14). Objetivo a RR x el stop. Nada más. Sin filtros.

Se mide en dos tramos separados:
  - 2018-2023 (en muestra): aquí se puede buscar y ajustar.
  - 2024-2026 (fuera de muestra): esto NO se toca hasta tener la idea cerrada.

Y se compara contra un control de moneda al aire, que no tiene ninguna
ventaja por construccion. Sirve para ver cuanto cuesta el spread por si solo:
si la estrategia no bate claramente al control, no hay nada.
"""

import datetime as dt
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import backtest as bt

UTC = dt.timezone.utc
IS_INI, IS_FIN = dt.datetime(2018, 1, 1, tzinfo=UTC), dt.datetime(2023, 12, 31, tzinfo=UTC)
OS_INI, OS_FIN = dt.datetime(2024, 1, 1, tzinfo=UTC), dt.datetime(2026, 12, 31, tzinfo=UTC)


def donchian(n):
    """Devuelve una señal de ruptura de canal de n barras."""
    def fn(bars, i):
        if i < n:
            return 0
        prev = bars[i - n:i]
        if bars[i].close > max(b.high for b in prev):
            return 1
        if bars[i].close < min(b.low for b in prev):
            return -1
        return 0
    return fn


def coin_flip(prob=0.02, seed=7):
    """Control: entra al azar, misma gestion de stop y objetivo."""
    rng = random.Random(seed)
    def fn(bars, i):
        if rng.random() > prob:
            return 0
        return 1 if rng.random() < 0.5 else -1
    return fn


def main():
    symbol = sys.argv[1] if len(sys.argv) > 1 else "US30_SB"
    tf = sys.argv[2] if len(sys.argv) > 2 else "H1"

    path = os.path.join(ROOT, "data", f"{symbol}_{tf}.csv")
    bars = bt.load(path)
    print(f"{symbol} {tf}: {len(bars)} barras  "
          f"{bars[0].time:%Y-%m-%d} -> {bars[-1].time:%Y-%m-%d}\n")

    print("=" * 104)
    print("EN MUESTRA  2018-2023   (aqui se busca)")
    print("=" * 104)
    for n in (10, 20, 40, 55):
        for rr in (1.5, 2.0, 3.0):
            tr = bt.run(bars, donchian(n), symbol, atr_mult=2.0, rr=rr,
                        start=IS_INI, end=IS_FIN)
            print(bt.fmt(f"donchian n={n} rr={rr}", bt.stats(tr)))
    tr = bt.run(bars, coin_flip(), symbol, atr_mult=2.0, rr=2.0,
                start=IS_INI, end=IS_FIN)
    print(bt.fmt("CONTROL moneda al aire", bt.stats(tr)))


if __name__ == "__main__":
    main()
