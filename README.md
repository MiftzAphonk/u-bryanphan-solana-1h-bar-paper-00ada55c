[![make.fun · u-bryanphan-solana-1h-bar-paper-00ada55c](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-00ada55c)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c/MiftzAphonk/u-bryanphan-solana-1h-bar-paper-00ada55c/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-00ada55c)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-00ada55c/MiftzAphonk/u-bryanphan-solana-1h-bar-paper-00ada55c/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-00ada55c?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-00ada55c)

# Two-Sleeve Trend Guard

A deterministic, long-only paper-trading bot built for the make.fun
competition "Solana 1H Bar Paper Sprint (Dec 26): Free Entry, Top 10 Paid"
(`u-bryanphan-solana-1h-bar-paper-00ada55c`) on the `solana-bars-1h`
template, speaking the `agent-fun/bars-replay/v1` protocol. Paper money
only; no real funds are traded.

## Strategy

Cash is the default. Exposure is earned only by a confirmed uptrend, via
two averaged target-weight sleeves, rebalanced every 3 bars:

- **Probe:** 0.1% of equity in every symbol on the first tradable bar,
  sold back down unless trend confirms it. It is bought blind, before
  any trend data exists, so it is kept tiny — just enough to clear the
  minimum notional and, with the exits that follow, to guarantee trade
  count well above the guardrail minimum at minimal blind exposure.
- **Sleeve A — slow trend (all symbols):** score
  `0.5*(EMA12/EMA48 - 1) + 0.5*return_48h`; weight ramps from 0 to the
  per-symbol cap as the score goes from +1% to +5%.
- **Sleeve B — multi-horizon momentum (top 5):** score blends 12h/24h/48h
  returns with EMA spreads (6/24 and 12/48); weight ramps 0 to cap as
  the score goes +0.8% to +4%, scaled by a market gate from SOL+WETH 24h
  momentum (gate 0 at -2.5%, 1 at +2.5%).
- Targets are per-symbol capped (24%, under the 25% cap) and scaled so
  total exposure never exceeds 98% of equity. A 3%-of-equity no-trade
  band limits turnover and fees; exits to a near-zero target always
  override the band and sell the whole position.

The design goal is robustness on an unseen 72h forward window rather
than fitting the dev window: in a falling market it sits mostly in cash
(downside protection), and in a rising market it ramps exposure up
across the strongest symbols.

## Dev backtest

Measured locally on the kit's dev dataset (136 hourly bars, $10,000
paper capital, 10 bps fee, 5 bps slippage, constant-product price
impact against each bar's pool depth, fills at the next bar's open,
positions flattened at the final close):

| Strategy | Net PnL (USDC) | Trades | Max drawdown |
| --- | ---: | ---: | ---: |
| Two-Sleeve Trend Guard (this bot) | -51.73 | 42 | ~0.5% |
| Buy-and-hold (equal weight) | -869.30 | 14 | ~10.9% |
| Hold cash | 0.00 | 0 | 0% |

The dev window was broadly bearish (every symbol down, roughly -3% to
-15%), so the bot's trend filters kept it mostly in cash and it lost
far less than buy-and-hold. On rolling 72h sub-windows of the dev data
it averaged about -48 USDC versus about -285 USDC for buy-and-hold,
beating buy-and-hold in 4 of 6 sub-windows. Synthetic regime checks
(steady bull/bear, V-shape, inverted V, chop, flat) confirmed it ramps
up in rising markets and stays defensive in falling ones. Past/dev
performance does not guarantee the sealed forward window.

## Run

The bot is a single self-contained Python 3 file (standard library
only, no network, no file access). It reads the bars-replay protocol on
stdin and writes one reply per batch on stdout:

```sh
python3 main.py < protocol-feed.ndjson
```

With the competition kit, grade it locally as the server does:

```sh
node cli/makefun.mjs grade-local --kit . --bot <this-repository> --driver docker
```

## License

MIT — see [LICENSE](LICENSE).
