![make.fun](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)
[![Rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/dqh980720-byte/makefun-btc-ledger/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![Reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/dqh980720-byte/makefun-btc-ledger/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

# BTC Ledger trading bot

A trend-following bot for the [BTC Ledger](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
competition: it trades ETH, SOL and RAY against BTC on 15-minute candles,
starting from 1 BTC, scored on final BTC × (1 − worst drawdown).

## How it works

The bot is long-only and patient. It sits in BTC until a trend is confirmed on
several independent checks — EMA trend, 6-hour and 12-hour momentum above
volatility-scaled bars, a new 12-hour high, and at least two of the three
assets trending up at once — then scales in 20% of holdings at a time up to
40% per asset, and exits in full when the trend flips or a 5% trailing /
stop-loss is hit. See [STRATEGY.md](STRATEGY.md) for the full write-up,
including the evidence from the practice window and the synthetic stress tests.

## Practice window results (2026-12-01 → 12-04, 288 steps)

| | score | final BTC | worst drawdown | trades |
| --- | --- | --- | --- | --- |
| This bot | **1.046474** | 1.066299 | 1.86% | 5 |
| momentum baseline | 0.620892 | 0.787967 | 21.20% | 440 |
| buy-and-hold (30% × 3) | 1.049589 | 1.073513 | 2.23% | 3 |
| hold (no trades) | 1.000000 | 1.000000 | 0.00% | 0 |

The bot made zero trades in the flat first half of the window (train split:
score 1.000) and caught the rally day in the second half.

## Running it

```sh
python3 main.py   # Python 3.13, standard library only; reads candles on stdin,
                  # writes one JSON decision per line on stdout
```

It is fully deterministic (exact integer arithmetic, no floats, no randomness),
uses no network, and answers 864 decisions in well under a second.

## Files

- `main.py` — the bot (single file, standard library only)
- `STRATEGY.md` — decision logic, position rules, risk control, evidence
- `LICENSE` — MIT
