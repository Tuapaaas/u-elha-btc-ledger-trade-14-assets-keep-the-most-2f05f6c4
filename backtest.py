#!/usr/bin/env python3
"""Local replay for the BTC Ledger bot.

Usage: python3 backtest.py <kit directory>

Rebuilds the BTC-quoted candle lines from the kit's practice dataset
(dataset/candles/*.ndjson.gz), pipes them through main.py exactly as the
harness does (one line in, one decision out), and scores the run with an
exact-integer mirror of the house ledger (fee 0.3%, fills at the next
candle's open, score = final BTC x (1 - worst drawdown)).

Needs nothing but the Python standard library.
"""

import gzip
import json
import os
import subprocess
import sys

UNIVERSE = ["ETH", "SOL", "RAY"]
PBTC = 10 ** 12
START = PBTC
QTY_PER_UNIT = 10 ** 12
FEE_NUM = 9970


def load_series(kit, asset):
    path = os.path.join(kit, "dataset", "candles", asset + ".ndjson.gz")
    out = {}
    with gzip.open(path, "rt") as fh:
        for line in fh:
            c = json.loads(line)
            out[c["t"]] = c
    return out


def btc_quoted(asset, a, btc):
    o = (int(a["o"]) * PBTC) // int(btc["o"])
    c = (int(a["c"]) * PBTC) // int(btc["c"])
    h = max(o, c, (int(a["h"]) * PBTC) // int(btc["l"]))
    l = min(o, c, (int(a["l"]) * PBTC) // int(btc["h"]))
    return {"asset": asset, "t": a["t"], "open": str(o), "high": str(h),
            "low": str(l), "close": str(c), "volume": "0"}


def value(qty, price):
    return (qty * price) // QTY_PER_UNIT


def after_fee(x):
    return (x * FEE_NUM) // 10000


def parse_decision(line):
    try:
        x = json.loads(line)
    except ValueError:
        return None
    if not isinstance(x, dict):
        return None
    if x.get("action") == "hold" and sorted(x) == ["action"]:
        return {"action": "hold"}
    if x.get("action") in ("buy", "sell") and sorted(x) == ["action", "pct"]:
        pct = x["pct"]
        if isinstance(pct, int) and 20 <= pct <= 100:
            return {"action": x["action"], "pct": pct}
    return None


def main():
    kit = sys.argv[1]
    btc = load_series(kit, "BTC")
    assets = {a: load_series(kit, a) for a in UNIVERSE}
    steps = []
    for t in sorted(btc):
        step = [btc_quoted(a, assets[a][t], btc[t]) for a in UNIVERSE
                if t in assets[a]]
        steps.append(step)
    lines = [json.dumps(cd, separators=(",", ":")) for s in steps for cd in s]

    here = os.path.dirname(os.path.abspath(__file__))
    proc = subprocess.Popen([sys.executable, os.path.join(here, "main.py")],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, bufsize=1)
    decisions = []
    for line in lines:
        proc.stdin.write(line + "\n")
        proc.stdin.flush()
        decisions.append(proc.stdout.readline().rstrip("\n"))
    proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        print("bot exited with status", rc, file=sys.stderr)
        sys.exit(1)

    # Exact-integer replay of the house ledger over the bot's decisions.
    balance = START
    qty = {a: 0 for a in UNIVERSE}
    latest = {}
    pending = []
    curve = [START]
    trades = 0
    it = iter(decisions)
    last = len(steps) - 1
    for k, step in enumerate(steps):
        opens = {cd["asset"]: int(cd["open"]) for cd in step}
        for p in pending:
            o = opens.get(p["asset"])
            if o is None:
                continue
            if p["side"] == "buy":
                q = (after_fee(p["amount"]) * QTY_PER_UNIT) // o
                if q:
                    balance -= p["amount"]
                    qty[p["asset"]] += q
                    trades += 1
            else:
                balance += after_fee(value(p["amount"], o))
                qty[p["asset"]] -= p["amount"]
                trades += 1
        pending = []
        for cd in step:
            latest[cd["asset"]] = int(cd["close"])
            d = parse_decision(next(it))
            if d is None or d["action"] == "hold" or k == last:
                continue
            e = balance + sum(value(q, latest[a]) for a, q in qty.items() if q)
            want = (e * d["pct"]) // 100
            if d["action"] == "buy":
                waiting = sum(p["amount"] for p in pending if p["side"] == "buy")
                if want <= balance - waiting:
                    pending.append({"asset": cd["asset"], "side": "buy",
                                    "amount": want})
            else:
                selling = sum(p["amount"] for p in pending
                              if p["side"] == "sell" and p["asset"] == cd["asset"])
                left = qty[cd["asset"]] - selling
                if left > 0:
                    q = min((want * QTY_PER_UNIT) // int(cd["close"]), left)
                    if q:
                        pending.append({"asset": cd["asset"], "side": "sell",
                                        "amount": q})
        curve.append(balance + sum(value(q, latest[a])
                                   for a, q in qty.items() if q))
    for a in UNIVERSE:
        if qty[a]:
            balance += after_fee(value(qty[a], latest[a]))
            qty[a] = 0
    curve.append(balance)

    peak = curve[0]
    num, den = 1, 1
    for e in curve:
        peak = max(peak, e)
        if e * den < num * peak:
            num, den = e, peak
    score = (balance * num) // den
    print(f"lines: {len(lines)}  trades: {trades}")
    print(f"final BTC: {balance / PBTC:.6f}")
    print(f"worst drawdown: {((den - num) * 100 / den):.2f}%")
    print(f"score: {score / PBTC:.6f} BTC")


if __name__ == "__main__":
    main()
