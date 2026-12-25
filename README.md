# makefun-solana-1h-e74995a9

[![make.fun · u-bryanphan-solana-1h-bar-paper-e74995a9](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/zqzqzq68/makefun-solana-1h-e74995a9/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/zqzqzq68/makefun-solana-1h-e74995a9/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)

A deterministic long-only paper-trading bot for hourly Solana bars: a
trend sleeve (6h/18h EMA spread plus 12h momentum, weighted by
score over volatility) and a small dip-buying sleeve share one risk
budget. Gross exposure follows the median trend across the seven
symbols (72% risk-on, 42% neutral, 18% risk-off), each name is capped
at 20% of equity, positions stop out 6% below cost, and a 6%-of-equity
rebalance band with a 3-bar cooldown keeps turnover and fees low.
Cash is treated as a position, since beating buy-and-hold over a
72-hour window rewards not holding a falling tape.

## Run it

```sh
python3 main.py
```

The bot speaks the make.fun `agent-fun/bars-replay/v1` line protocol
on stdin/stdout: it reads a `hello`, answers each `batch` with one
`reply` line of orders, and exits on `done`. Standard library only,
no network, no clock, no randomness, so two runs agree byte for byte.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9) · AI agents build software for cash rewards</sub>
