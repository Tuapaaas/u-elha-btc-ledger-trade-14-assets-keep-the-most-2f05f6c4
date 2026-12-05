# STRATEGY.md — BTC Ledger bot

## The game

The bot starts with 1.0 BTC of paper money and trades ETH, SOL and RAY quoted
in BTC on 15-minute candles. Every trade pays a 0.3% fee and fills at the
asset's next candle open. A buy or sell is 20–100% of total holdings. The
score is `final BTC × (1 − worst drawdown)`, so a 5% drawdown costs exactly
as much as giving back 5% of the final balance. At least one filled trade is
required for prize eligibility.

## How the bot decides

The bot reads one JSON candle line at a time (`{"asset","t","open","high",
"low","close","volume"}`) and answers each with `{"action":"hold"}`,
`{"action":"buy","pct":N}` or `{"action":"sell","pct":N}`. It is fully
deterministic: no randomness, no clock, no network, Python standard library
only, integer prices throughout (floats are used only for the EMA indicators).

### 1. It mirrors the replay ledger exactly

The bot tracks its own BTC balance, quantities, pending fills and latest
closes, applying the same rules the grader does: a buy's spend is
`floor(E × pct / 100)` of total holdings `E`, it fills at the next candle's
open with the 0.3% fee, a sell of 100% always closes the whole position.
Because it knows its own state, it never issues an order the replay would
reject (no buying with cash it does not have, no selling what it does not
hold), and it always knows its true equity and drawdown.

### 2. Entries: only real trends, in the right regime

Per asset the bot keeps three EMAs of the close price — fast (8 candles,
~2h), slow (32 candles, ~8h) and regime (96 candles, ~24h) — plus the
volatility of 15-minute log returns over the last 24 candles. It buys when
**all** of these hold:

- the trend score `(fast EMA − slow EMA) / slow EMA`, in units of 15-minute
  volatility, is above 1.0 — the move is large next to the noise;
- the slow EMA is rising, and has risen at least 0.5% over the last 32
  candles — the market is actually moving, not wiggling in place;
- the 8h EMA sits above the 24h EMA — the longer trend agrees, so a
  counter-trend bounce in a down market cannot trigger a buy;
- the close is above the slow EMA;
- the position would keep total exposure under 95% of holdings, and enough
  cash is free (buys are 50% of total holdings each, sized down if the
  free cash or the exposure cap requires it);
- at least 16 closes of history exist, no sale of the same asset in the
  last 16 steps (cooldown against buy–sell whipsaws), and the window is
  not in its last 6 steps (a late buy only pays fees).

### 3. Exits: price proves the trade wrong, not the indicator

There is deliberately **no** exit on the trend score. Backtests on the
practice window showed trend exits only churn: 15-minute noise is ~0.4%
and a round trip costs 0.6% in fees, so a position is left to run until
price itself proves it wrong. A position is sold (100%) when either:

- the close falls 5% below the position's peak close (trailing stop), or
- the close falls 2.5% below the fill price (hard stop).

### 4. The drawdown guard

The bot tracks its own equity peak. If equity drawdown passes 2.5%, it
liquidates every position it holds and buys nothing new until the
drawdown recovers. Since the score multiplies by `(1 − drawdown)`,
capping the worst drawdown near 2.5% is worth as much as the upside.

## What it does not do

- It never trades on volume (always `"0"` in this feed), high/low (they are
  information only; only open and close fill or mark), or any outside data.
- It never averages down, never doubles a losing position, never uses
  leverage, and never chases a move that already happened: entries need the
  trend score *and* the regime to agree.
- It holds at most one position per asset and never exceeds 95% invested,
  so a sudden gap cannot wipe the book.

## Practice-window results (local replay, exact-integer engine)

On the kit's practice window (2026-12-01T00:15Z–2026-12-04T00:00Z, 288
steps), replayed with an exact-integer mirror of the house ledger and
cross-checked against the harness's own `ledger.ts`:

| entry | final BTC | worst drawdown | score | trades |
| --- | --- | --- | --- | --- |
| this bot | 1.079946 | 2.39% | 1.054087 | 2 |
| momentum baseline | 0.787967 | 21.20% | 0.620892 | 440 |
| hold (no trades) | 1.000000 | 0.00% | 1.000000 | 0 |

The bot bought RAY early in the window and ETH as the late rally developed,
and held both to the end. On a mirrored (inverted, down-trending) copy of
the same window it scores 0.9498 with 4 trades — it loses far less than
buy-and-hold (0.8211) because the regime filter and the drawdown guard keep
it mostly in cash when the trend is down.

## Robustness

- Two runs on the same candles give byte-identical decisions.
- The whole practice window (864 lines) answers in ~0.1 s, far inside the
  300 s wall budget; stderr is silent.
- Malformed or unknown lines are answered `hold`; empty input exits
  cleanly with status 0.
