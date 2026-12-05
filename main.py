#!/usr/bin/env python3
"""BTC Ledger bot: deterministic EMA trend-follower for ETH/SOL/RAY quoted in BTC.

Protocol (agent-fun/btc-ledger/v1): one JSON candle line in on stdin, exactly one
JSON decision out on stdout, per line, until EOF. Prices are decimal integer
strings in pBTC per whole unit. Start 1.0 BTC paper money; every trade pays a
0.3% fee and fills at the asset's next candle open; a buy/sell is 20-100% of
total holdings. Score = final BTC x (1 - worst drawdown).

Strategy, in brief:
  * Per asset keep an EMA trend (fast 8 vs slow 32 candles of 15m) plus a
    volatility-normalised trend score, so entries need a real move, not
    15-minute noise, and the 0.3% fee is only paid for a real edge. An
    entry also needs the slow EMA climbing and the 8h EMA above the 24h
    regime EMA, so counter-trend bounces in a down market cannot trigger
    a buy, and flat markets (where trend signals are just noise) are
    mostly sat out.
  * Mirror the replay ledger exactly (BTC balance, quantities, pending fills)
    so position sizes and the equity curve the bot acts on match the grader's.
  * Cap total exposure, cut a position on a 5% trailing stop off its peak
    close or a 2.5% stop below its fill price, and liquidate everything if
    the bot's own equity drawdown passes 2.5% -- the score multiplies by
    (1 - drawdown), so protecting the downside is worth as much as the
    upside. There is deliberately no exit on the trend score: backtests
    showed trend exits only churn, since 15-minute noise is ~0.4% and a
    round trip costs 0.6% in fees. A short cooldown after each sale stops
    buy-sell whipsaws.
  * Fully deterministic: no randomness, no time, no network, stdlib only.
"""

import json
import math
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
START_PBTC = PBTC
QTY_PER_UNIT = 10 ** 12
FEE_NUM = 9970
FEE_DEN = 10000

# Strategy parameters (tuned on the practice window; kept generic, not fitted
# to one asset or one day).
FAST_SPAN = 8          # fast EMA, in 15-minute candles (~2h)
SLOW_SPAN = 32         # slow EMA, in 15-minute candles (~8h)
TREND_SPAN = 96        # regime EMA, in 15-minute candles (~24h): entries need
                       # the 8h trend above the 24h trend, so counter-trend
                       # bounces in a down market cannot trigger a buy
VOL_WIN = 24           # candles over which 15-minute volatility is measured
WARMUP = 16            # closes per asset before any trade (EMAs need history)
ENTRY_Z = 1.0          # trend/vol score needed to open a position
SLOPE_MIN = 0.005        # slow EMA must have risen this much over 32 candles
                         # (kills entries in flat markets, where trend signals
                         # are just noise and round trips only pay fees)
BUY_PCT = 50           # percent of total holdings per new position
MAX_EXPOSURE = 0.95    # never invest more than this share of total holdings
STOP_LOSS = 0.025      # sell a position 2.5% below its fill price
TRAIL = 0.05           # trailing stop: sell 5% under the position's peak close
COOLDOWN = 16            # steps after a sale before the same asset may re-enter
DD_GUARD = 0.025       # liquidate everything past this equity drawdown
NO_BUY_AFTER_STEP = 282  # window is 288 steps; late buys pay fees, gain nothing

UNIVERSE = ("ETH", "SOL", "RAY")
HOLD = {"action": "hold"}


def value(qty, price):
    return (qty * price) // QTY_PER_UNIT


def after_fee(x):
    return (x * FEE_NUM) // FEE_DEN


class AssetState:
    """One asset's price history, EMAs, volatility and the bot's position."""

    __slots__ = ("closes", "ema_fast", "ema_slow", "ema_trend", "slow_hist",
                 "qty", "entry_price", "peak_close", "pending", "last_t",
                 "last_sell_step")

    def __init__(self):
        self.closes = []          # close prices (int pBTC), oldest first
        self.ema_fast = None      # float EMA of closes, FAST_SPAN
        self.ema_slow = None      # float EMA of closes, SLOW_SPAN
        self.ema_trend = None     # float EMA of closes, TREND_SPAN
        self.slow_hist = []       # slow EMA values, for the regime check
        self.qty = 0              # units held, in 1e-12 units
        self.entry_price = 0      # fill price of the current position (pBTC)
        self.peak_close = 0       # highest close since the fill (pBTC)
        self.pending = None       # (side, amount, t_decided) awaiting its fill
        self.last_t = None        # t of the last line seen for this asset
        self.last_sell_step = -10 ** 9  # step of the last sale, for cooldown

    def update(self, close):
        """Feed one close; update EMAs. Returns True once warmed up."""
        self.closes.append(close)
        c = float(close)
        if self.ema_fast is None:
            self.ema_fast = c
            self.ema_slow = c
            self.ema_trend = c
        else:
            af = 2.0 / (FAST_SPAN + 1)
            a_s = 2.0 / (SLOW_SPAN + 1)
            a_t = 2.0 / (TREND_SPAN + 1)
            self.ema_fast += af * (c - self.ema_fast)
            self.ema_slow += a_s * (c - self.ema_slow)
            self.ema_trend += a_t * (c - self.ema_trend)
        self.slow_hist.append(self.ema_slow)
        return len(self.closes) >= WARMUP

    def volatility(self):
        """Std dev of log returns over the last VOL_WIN closes (fraction)."""
        n = min(VOL_WIN, len(self.closes) - 1)
        if n < 8:
            return 0.0
        rets = []
        cs = self.closes[-n - 1:]
        for i in range(1, len(cs)):
            rets.append(math.log(cs[i] / cs[i - 1]))
        m = sum(rets) / len(rets)
        var = sum((r - m) ** 2 for r in rets) / len(rets)
        return math.sqrt(var)

    def trend_z(self):
        """(fast EMA - slow EMA) / slow EMA, in units of 15-minute volatility."""
        if self.ema_fast is None or self.ema_slow is None or self.ema_slow <= 0:
            return 0.0
        vol = self.volatility()
        if vol <= 0:
            return 0.0
        return ((self.ema_fast - self.ema_slow) / self.ema_slow) / vol

    def slow_rising(self):
        """True when the slow EMA is above where it was 8 candles ago."""
        if len(self.slow_hist) < 9:
            return False
        return self.slow_hist[-1] > self.slow_hist[-9]

    def regime_up(self):
        """True when the 8h EMA sits above the 24h EMA: the longer trend
        agrees with the shorter one, so this is not a counter-trend bounce."""
        if self.ema_slow is None or self.ema_trend is None:
            return False
        return self.ema_slow > self.ema_trend

    def slow_slope(self):
        """Fraction the slow EMA has risen over the last 32 candles."""
        if len(self.slow_hist) < 33:
            return 0.0
        old = self.slow_hist[-33]
        if old <= 0:
            return 0.0
        return self.slow_hist[-1] / old - 1.0
        """Fraction the slow EMA has risen over the last 32 candles."""
        if len(self.slow_hist) < 33:
            return 0.0
        old = self.slow_hist[-33]
        if old <= 0:
            return 0.0
        return self.slow_hist[-1] / old - 1.0


class Bot:
    """The whole bot: a mirrored ledger plus the trend rules."""

    def __init__(self):
        self.btc = START_PBTC
        self.assets = {a: AssetState() for a in UNIVERSE}
        self.latest = {}          # asset -> latest close (int pBTC)
        self.step = 0             # distinct closes seen (1 per 15-minute step)
        self.seen_t = set()
        self.equity_peak = START_PBTC

    def equity(self):
        e = self.btc
        for a, st in self.assets.items():
            if st.qty > 0:
                e += value(st.qty, self.latest[a])
        return e

    def invested_fraction(self):
        e = self.equity()
        if e <= 0:
            return 1.0
        inv = 0
        for a, st in self.assets.items():
            if st.qty > 0:
                inv += value(st.qty, self.latest[a])
        return inv / e

    def settle_pending(self, asset, t, open_):
        """Apply (or drop) this asset's pending order against this candle.

        The replay fills an order at its asset's next candle open, so when a
        line arrives exactly one step after the decision the order filled at
        this line's open; when it arrives later the order was rejected.
        """
        st = self.assets[asset]
        p = st.pending
        if p is None:
            return
        side, amount, t_dec = p
        if t == t_dec + STEP_MS:
            if side == "buy":
                q = (after_fee(amount) * QTY_PER_UNIT) // open_
                if q > 0:
                    self.btc -= amount
                    st.qty += q
                    st.entry_price = open_
                    st.peak_close = open_
            else:
                gross = value(amount, open_)
                self.btc += after_fee(gross)
                st.qty -= amount
                if st.qty == 0:
                    st.entry_price = 0
                    st.peak_close = 0
        # Any other gap means the replay rejected the order (no candle next
        # step); either way the pending order is gone now.
        st.pending = None

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset = c.get("asset")
        t = c.get("t")
        open_ = c.get("open")
        close = c.get("close")
        if asset not in self.assets or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isdigit()
                and isinstance(close, str) and close.isdigit()):
            return HOLD
        open_i, close_i = int(open_), int(close)
        if open_i <= 0 or close_i <= 0:
            return HOLD

        st = self.assets[asset]
        if t not in self.seen_t:
            self.seen_t.add(t)
            self.step += 1
        st.last_t = t

        # 1. Settle any pending fill for this asset, then mark the new close.
        self.settle_pending(asset, t, open_i)
        self.latest[asset] = close_i
        warmed = st.update(close_i)

        # 2. Equity and the drawdown guard.
        e = self.equity()
        if e > self.equity_peak:
            self.equity_peak = e
        drawdown = 1.0 - e / self.equity_peak if self.equity_peak > 0 else 0.0
        if drawdown > DD_GUARD:
            # Protect the score: liquidate everything, trade nothing new.
            if st.qty > 0 and st.pending is None:
                st.pending = ("sell", st.qty, t)
                return {"action": "sell", "pct": 100}
            return HOLD

        if not warmed:
            return HOLD

        z = st.trend_z()
        holding = st.qty > 0
        if holding and close_i > st.peak_close:
            st.peak_close = close_i

        # 3. Exits: a trailing stop off the position's peak, or the hard stop
        # below its fill price. Deliberately NO exit on the trend score:
        # backtests on the practice window showed trend exits only churn --
        # 15-minute noise is ~0.4% and a round trip costs 0.6% in fees, so
        # a position is left to run until price itself proves it wrong.
        # The equity drawdown guard above is the reversal protection.
        if holding and st.pending is None:
            stop_hit = (st.entry_price > 0
                        and close_i < st.entry_price * (1.0 - STOP_LOSS))
            trail_hit = (st.peak_close > 0
                         and close_i < st.peak_close * (1.0 - TRAIL))
            if stop_hit or trail_hit:
                st.pending = ("sell", st.qty, t)
                st.last_sell_step = self.step
                return {"action": "sell", "pct": 100}

        # 4. Entries: strong trend, a slow EMA that is actually climbing
        # (not just wiggling in a flat market), the 24h regime agreeing,
        # room in the book, and no fresh sale of this asset (cooldown stops
        # buy-sell whipsaws).
        if (not holding and st.pending is None
                and z > ENTRY_Z and st.slow_rising()
                and st.slow_slope() > SLOPE_MIN
                and st.regime_up()
                and close_i > st.ema_slow
                and self.step - st.last_sell_step > COOLDOWN
                and self.step <= NO_BUY_AFTER_STEP):
            pct = BUY_PCT
            # Never spend more cash than is free (minus pending buys).
            waiting = sum(s.pending[1] for s in self.assets.values()
                          if s.pending is not None and s.pending[0] == "buy")
            free_pct = (self.btc - waiting) * 100 // e if e > 0 else 0
            # Keep total exposure under the cap.
            room_pct = int((MAX_EXPOSURE - self.invested_fraction()) * 100)
            pct = min(pct, free_pct - 1, room_pct)
            if pct >= 20:
                spend = (e * pct) // 100
                st.pending = ("buy", spend, t)
                return {"action": "buy", "pct": pct}

        return HOLD


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
