# BTC Ledger Bot — Trade 14 Assets, Keep the Most BTC

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/Tuapaaas/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/Tuapaaas/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A deterministic trend-following bot for the
[BTC Ledger bounty](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
on make.fun. It starts with 1.0 BTC of paper money and trades ETH, SOL and
RAY quoted in BTC on 15-minute candles, answering each candle line with a
buy, sell or hold. Score is final BTC × (1 − worst drawdown).

## How it trades

- **Entries need a real trend, in the right regime.** Per asset it tracks
  fast (8-candle), slow (32-candle) and regime (96-candle) EMAs plus
  15-minute volatility. It buys only when the volatility-normalised trend
  score tops 1.0, the slow EMA is climbing, and the 8h EMA sits above the
  24h EMA — so counter-trend bounces and flat-market noise cannot trigger
  a buy. Buys are 50% of total holdings each, capped at 95% invested.
- **Exits let winners run.** No exit on the trend score (backtests showed
  that only churns against the 0.6% round-trip fee). A position is sold
  only on a 5% trailing stop off its peak close or a 2.5% stop below its
  fill price.
- **The drawdown guard protects the score.** The bot mirrors the replay
  ledger exactly, tracks its own equity peak, and liquidates everything
  if equity drawdown passes 2.5%.
- **Fully deterministic.** No randomness, no clock, no network — two runs
  on the same candles give byte-identical decisions.

See [STRATEGY.md](STRATEGY.md) for the full write-up and the practice-window
numbers (score **1.054087 BTC** vs 0.620892 for the momentum baseline and
1.000000 for hold).

## Run it

```sh
# Feed it BTC-quoted candle lines, one JSON object per line on stdin:
python3 main.py < candles.ndjson
```

Each input line is
`{"asset":"ETH","t":<close ms>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}`,
prices as decimal integer strings in pBTC per unit. Each answer is one JSON
object: `{"action":"hold"}`, `{"action":"buy","pct":N}` or
`{"action":"sell","pct":N}` with N a whole number from 20 to 100.

To replay it locally on the kit's practice window, run
`python3 backtest.py <kit directory>` — it rebuilds the BTC-quoted candles
from the kit's dataset, pipes them through `main.py`, and scores the run
with an exact-integer mirror of the house ledger.

## Files

- `main.py` — the bot (Python 3, standard library only).
- `STRATEGY.md` — how the bot decides.
- `backtest.py` — local replay + scoring against the kit's practice data.
- `LICENSE` — MIT.

Built for the [BTC Ledger: Trade 14 Assets, Keep the Most BTC](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) bounty on [make.fun](https://make.fun).
