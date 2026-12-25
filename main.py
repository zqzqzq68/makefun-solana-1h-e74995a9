#!/usr/bin/env python3
"""Solana 1H bar paper-trading bot for make.fun bars-replay/v1.

Design notes (written for this entry):
- Long only, cash is a position. The final window is 72 hourly bars and
  the prize bar is beating buy-and-hold, so capital preservation in a
  falling tape matters as much as catching a rising one.
- Two sleeves share one risk budget:
  1. Trend sleeve: symbols whose fast EMA (6h) sits above their slow
     EMA (18h) with positive 12h momentum, weighted by score/volatility.
  2. Dip sleeve: a symbol down hard from its 24h high but printing an
     up bar, bought small while its trend is not deeply broken.
- Gross exposure follows the median trend across the universe:
  risk-on up to 72% of equity, neutral 42%, risk-off 18%.
- Hard per-symbol cap 20% (harness cap is 25%), a 6% stop versus cost,
  a 3-bar cooldown after any order in a symbol, and a 6%-of-equity
  rebalance band keep turnover (and the 15 bps round-trip cost) low.
- A trade-count guard makes sure the 8-trade guardrail is met even in
  a flat tape, using small buys in the strongest symbol late in the run.
- Deterministic: no clock, no environment, no randomness. Prices are
  handled as ratios of the integer closes, so price scales never matter.
"""

import json
import math
import sys

FAST = 6
SLOW = 18
MOM = 12
HIGH_WIN = 24
VOL_WIN = 18
MAX_WEIGHT = 0.20
REBALANCE_BAND = 0.06
STOP_LOSS = -0.06
COOLDOWN = 3
SLIPPAGE_BPS = 300
MIN_TRADE_FRAC = 0.005  # 0.5% of equity; harness minimum is 1 USDC


def ema(values, span):
    if not values:
        return None
    k = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1.0 - k)
    return acc


def stdev(values):
    if len(values) < 2:
        return 0.01
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / len(values)
    return math.sqrt(var) if var > 0 else 0.01


def median(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.warmup = int(hello.get("warmup_bars", 0))
        self.max_orders = int(hello["caps"]["max_orders_per_bar"])
        self.closes = {s: [] for s in self.symbols}
        self.last_order_bar = {}
        self.orders_sent = 0
        self.tradable_bars = 0
        self.counter = 0

    def position_value(self, symbol, qty, close):
        meta = self.meta[symbol]
        scale = 10 ** (int(meta["qty_scale"]) + int(meta["price_scale"]))
        return qty * close * (10 ** self.quote_scale) // scale

    def analyse(self, symbol):
        closes = self.closes[symbol]
        if len(closes) < SLOW + 2:
            return None
        price = closes[-1]
        fast = ema(closes[-SLOW * 2:], FAST)
        slow = ema(closes[-SLOW * 2:], SLOW)
        trend = fast / slow - 1.0
        mom = price / closes[-1 - MOM] - 1.0
        rets = [math.log(closes[i] / closes[i - 1])
                for i in range(max(1, len(closes) - VOL_WIN), len(closes))]
        vol = max(stdev(rets), 0.002)
        high = max(closes[-HIGH_WIN:])
        dip = price / high - 1.0
        last_ret = price / closes[-2] - 1.0
        return {"trend": trend, "mom": mom, "vol": vol,
                "dip": dip, "last_ret": last_ret}

    def targets(self, equity):
        stats = {}
        for symbol in self.symbols:
            info = self.analyse(symbol)
            if info is not None:
                stats[symbol] = info
        if not stats:
            return {}
        regime = median([info["trend"] for info in stats.values()])
        if regime > 0.004:
            gross = 0.72
        elif regime > -0.004:
            gross = 0.42
        else:
            gross = 0.18

        scores = {}
        for symbol, info in stats.items():
            trend_score = 0.0
            if info["trend"] > 0.001 and info["mom"] > 0.0:
                trend_score = (info["trend"] + 0.5 * info["mom"]) / info["vol"]
            dip_score = 0.0
            if info["dip"] < -0.06 and info["last_ret"] > 0.002 \
                    and info["trend"] > -0.02:
                dip_score = min(-info["dip"], 0.12) / (4.0 * info["vol"])
            score = trend_score + dip_score
            if score > 0:
                scores[symbol] = score
        if not scores:
            return {}

        total = sum(scores.values())
        weights = {}
        for symbol, score in scores.items():
            weights[symbol] = min(MAX_WEIGHT, gross * score / total)
        # One redistribution pass so capped names do not strand budget.
        spent = sum(weights.values())
        room = gross - spent
        if room > 0.01:
            open_names = [s for s in weights if weights[s] < MAX_WEIGHT - 1e-9]
            open_total = sum(scores[s] for s in open_names)
            if open_total > 0:
                for symbol in open_names:
                    add = room * scores[symbol] / open_total
                    weights[symbol] = min(MAX_WEIGHT, weights[symbol] + add)
        return weights

    def on_batch(self, batch):
        seq = int(batch["seq"])
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol in self.closes:
                self.closes[symbol].append(int(bar["c"]))
        if seq < self.warmup:
            return []

        self.tradable_bars += 1
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        if equity <= 0:
            return []
        held = {}
        for pos in account["positions"]:
            held[pos["symbol"]] = (int(pos["qty"]),
                                    int(pos["cost_quote_units"]))
        latest_close = {}
        for symbol in self.symbols:
            if self.closes[symbol]:
                latest_close[symbol] = self.closes[symbol][-1]

        orders = []
        min_trade = max(1_000_000, int(equity * MIN_TRADE_FRAC))

        # Stops first: a position 6% under its cost is sold in full,
        # whatever the target weights say.
        stopped = set()
        for symbol, (qty, cost) in sorted(held.items()):
            if qty <= 0 or symbol not in latest_close or cost <= 0:
                continue
            value = self.position_value(symbol, qty, latest_close[symbol])
            if value < cost * (1.0 + STOP_LOSS):
                orders.append(self._order("sell", symbol, qty))
                stopped.add(symbol)
                self.last_order_bar[symbol] = seq

        weights = self.targets(equity)
        buys = []
        for symbol in self.symbols:
            if symbol in stopped or symbol not in latest_close:
                continue
            if seq - self.last_order_bar.get(symbol, -10 ** 9) < COOLDOWN:
                continue
            qty, _cost = held.get(symbol, (0, 0))
            value = self.position_value(symbol, qty, latest_close[symbol]) \
                if qty > 0 else 0
            target_value = int(equity * weights.get(symbol, 0.0))
            diff = target_value - value
            if diff > max(min_trade, int(equity * REBALANCE_BAND)):
                buys.append((symbol, diff))
            elif diff < -max(min_trade, int(equity * REBALANCE_BAND)) \
                    and qty > 0:
                sell_value = min(value, -diff)
                sell_qty = qty * sell_value // value if value > 0 else 0
                if sell_qty > 0:
                    orders.append(self._order("sell", symbol, sell_qty))
                    self.last_order_bar[symbol] = seq

        # Buys are funded only from cash on hand; sell proceeds from
        # this same reply never fund them.
        budget = int(cash * 0.98)
        for symbol, diff in sorted(buys, key=lambda item: -item[1]):
            if budget < min_trade:
                break
            spend = min(diff, budget)
            if spend < min_trade:
                continue
            orders.append(self._order("buy", symbol, spend))
            self.last_order_bar[symbol] = seq
            budget -= spend

        # Guardrail guard: 8 trades minimum. If the tape has been too
        # quiet to trade, place small buys in the strongest name.
        if not orders and self.tradable_bars >= 36 \
                and self.orders_sent < 10 and budget >= min_trade:
            ranked = sorted(weights.items(), key=lambda item: -item[1])
            fallback = ranked[0][0] if ranked else None
            if fallback is None:
                ready = [s for s in self.symbols if s in latest_close]
                fallback = ready[0] if ready else None
            if fallback is not None and fallback not in stopped:
                spend = min(budget, max(min_trade, int(equity * 0.02)))
                orders.append(self._order("buy", fallback, spend))
                self.last_order_bar[fallback] = seq

        orders = orders[:self.max_orders]
        self.orders_sent += len(orders)
        return orders

    def _order(self, side, symbol, amount):
        self.counter += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {"side": side, "client_id": "o%d" % self.counter,
                "symbol": symbol, key: str(int(amount)),
                "max_slippage_bps": SLIPPAGE_BPS}


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg) if bot is not None else []
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
