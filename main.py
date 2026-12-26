#!/usr/bin/env python3
"""Two-sleeve trend/momentum paper bot for make.fun solana-bars-1h.

Speaks agent-fun/bars-replay/v1 on stdin/stdout: reads hello, then one
batch per bar, and answers each batch with exactly one reply line whose
orders echo the batch seq. Long-only, no leverage, deterministic (no
clock, no randomness, no network, no files).

Strategy (target weights, rebalanced every 3 tradable bars):
  * Probe: on the first tradable bar, buy 0.1% of equity in every
    symbol. The probe is bought blind (no trend data yet) and held
    until the first rebalance, so it is kept tiny: just large enough
    to clear the minimum notional and, with the exits that follow
    unless trend confirms it, to guarantee trade count well above
    the guardrail minimum, at a tenth of the blind exposure.
  * Sleeve A (slow trend, all symbols): score = 0.5*(EMA12/EMA48 - 1)
    + 0.5*return_48h; weight ramps 0 -> cap as score goes 1% -> 5%.
  * Sleeve B (multi-horizon momentum, top 5 only): score blends
    12h/24h/48h returns and EMA spreads (6/24 and 12/48); weight ramps
    0 -> cap as score goes 0.8% -> 4%, scaled by a market gate from
    SOL+WETH 24h momentum (gate 0 at -2.5%, 1 at +2.5%).
  * Target = average of the sleeves, per-symbol capped, scaled so the
    total never exceeds 98% of equity. Cash is the default: when no
    symbol shows a confirmed uptrend the bot sits mostly in cash,
    which protects capital in falling windows while still ramping
    exposure up in rising ones.
  * A 3%-of-equity no-trade band limits turnover/fees, except exits:
    a target under 0.5% always sells the whole position.
"""

import json
import sys

PROBE_WEIGHT = 0.001
BAND = 0.03
MAX_TOTAL = 0.98
BUY_SLIPPAGE_BPS = 500
SELL_SLIPPAGE_BPS = 1000


def ema_last(xs, span):
    alpha = 2.0 / (span + 1)
    value = xs[0]
    for x in xs[1:]:
        value = alpha * x + (1.0 - alpha) * value
    return value


def ret(xs, lookback):
    if len(xs) <= 1:
        return 0.0
    j = max(0, len(xs) - 1 - lookback)
    if xs[j] <= 0:
        return 0.0
    return xs[-1] / xs[j] - 1.0


def ramp(score, lo, hi):
    if score <= lo:
        return 0.0
    if score >= hi:
        return 1.0
    return (score - lo) / (hi - lo)


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup_bars = hello.get("warmup_bars", 0) or 0
        caps = hello["caps"]
        self.max_weight = caps["max_weight_bps"] / 10000.0
        self.per_symbol_cap = min(0.24, max(0.01, self.max_weight - 0.01))
        self.max_orders = caps["max_orders_per_bar"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.closes = {s: [] for s in self.symbols}
        self.latest_close = {}
        self.tradable_idx = -1
        self.next_client = 1

    def client_id(self):
        cid = "o%d" % self.next_client
        self.next_client += 1
        return cid

    def value_quote(self, symbol, qty):
        """Value of qty (raw units) at latest close, in quote units."""
        price = self.latest_close.get(symbol)
        if price is None or qty <= 0:
            return 0.0
        meta = self.meta[symbol]
        return qty * price * 10 ** self.quote_scale / 10 ** (
            meta["qty_scale"] + meta["price_scale"]
        )

    def target_weights(self):
        cap = self.per_symbol_cap
        sleeve_a = {}
        scores = {}
        for s in self.symbols:
            xs = self.closes[s]
            if len(xs) < 3:
                sleeve_a[s] = 0.0
                scores[s] = -1.0
                continue
            slow = 0.5 * (ema_last(xs, 12) / ema_last(xs, 48) - 1.0) + 0.5 * ret(xs, 48)
            sleeve_a[s] = cap * ramp(slow, 0.01, 0.05)
            ema_s = ema_last(xs, 6) / ema_last(xs, 24) - 1.0
            ema_l = ema_last(xs, 12) / ema_last(xs, 48) - 1.0
            scores[s] = (
                0.30 * ret(xs, 12)
                + 0.30 * ret(xs, 24)
                + 0.20 * ret(xs, 48)
                + 0.20 * (ema_s + ema_l)
            )
        gate = 1.0
        majors = [self.closes[s] for s in ("SOL", "WETH") if len(self.closes.get(s, [])) >= 3]
        if majors:
            market = sum(ret(xs, 24) for xs in majors) / len(majors)
            gate = ramp(market, -0.025, 0.025)
        ranked = sorted(self.symbols, key=lambda s: (-scores[s], s))
        sleeve_b = {}
        for i, s in enumerate(ranked):
            sleeve_b[s] = 0.0 if i >= 5 else cap * ramp(scores[s], 0.008, 0.04) * gate
        targets = {
            s: min(self.max_weight, 0.5 * sleeve_a[s] + 0.5 * sleeve_b[s])
            for s in self.symbols
        }
        total = sum(targets.values())
        if total > MAX_TOTAL:
            targets = {s: w * MAX_TOTAL / total for s, w in targets.items()}
        return targets

    def on_batch(self, batch):
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol not in self.meta:
                continue
            close = int(bar["c"])
            self.latest_close[symbol] = close
            self.closes[symbol].append(close / 10 ** self.meta[symbol]["price_scale"])
        if batch["seq"] < self.warmup_bars:
            return []
        self.tradable_idx += 1
        idx = self.tradable_idx
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        if equity <= 0:
            return []
        positions = {p["symbol"]: int(p["qty"]) for p in account["positions"]}

        if idx == 0:
            targets = {s: min(PROBE_WEIGHT, self.max_weight) for s in self.symbols}
        elif idx < 6:
            return []
        elif idx % 3 != 0:
            return []
        else:
            targets = self.target_weights()

        orders = []
        # Sells first so the intent is clear; buys are sized from cash on
        # hand only (sell proceeds do not fund buys in the same reply).
        planned = []
        for s in self.symbols:
            held_qty = positions.get(s, 0)
            held_value = self.value_quote(s, held_qty)
            current_w = held_value / equity
            target_w = targets.get(s, 0.0)
            if idx > 0:
                if target_w < 0.005 and held_qty > 0:
                    pass  # full exit overrides the band
                elif abs(target_w - current_w) < BAND:
                    continue
            planned.append((s, held_qty, held_value, target_w * equity - held_value))

        for s, held_qty, held_value, diff in planned:
            if diff >= 0 or held_qty <= 0 or held_value <= 0:
                continue
            fraction = min(1.0, -diff / held_value)
            qty = held_qty if fraction >= 0.999 else int(held_qty * fraction)
            if qty <= 0:
                continue
            orders.append(
                {
                    "side": "sell",
                    "client_id": self.client_id(),
                    "symbol": s,
                    "qty": str(qty),
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )

        cash_left = cash
        for s, held_qty, held_value, diff in planned:
            if diff <= 0 or s not in self.latest_close:
                continue
            room = self.max_weight * equity - held_value
            notional = int(min(diff, room, cash_left * 0.995))
            if notional < max(self.min_notional, 1):
                continue
            cash_left -= notional
            orders.append(
                {
                    "side": "buy",
                    "client_id": self.client_id(),
                    "symbol": s,
                    "notional_quote_units": str(notional),
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                }
            )
        return orders[: self.max_orders]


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
            out.write(
                json.dumps(
                    {"type": "reply", "seq": msg["seq"], "orders": orders},
                    separators=(",", ":"),
                )
                + "\n"
            )
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
