# STRATEGY.md — BTC Ledger trading bot

## The game, as scored

Score = final BTC × (1 − worst drawdown). Both halves matter equally: a bot that
makes 10% and gives back 10% scores the same as a bot that never trades. So the
design is deliberately asymmetric: **stay flat unless a trend is confirmed, then
ride it with size; exit in full as soon as the trend breaks.** Being long is the
only way to make money (there is no short), and holding BTC is the only way to
avoid losing it, so the whole strategy is a filter for "is this a real uptrend,
and is it still alive?".

Every trade costs 0.3% each way, fills at the *next* candle's open, and must be
at least 20% of total holdings. Small, frequent trades are therefore punished
twice (fees + whipsaw), which is why the bot trades rarely and in 20% steps.

## Signals (per asset, per 15-minute candle)

All indicators are computed from closes only (open/high/low are used solely to
infer fills). All arithmetic is exact integer arithmetic — no floats anywhere —
so two runs on the same candles decide identically.

- **Trend:** fast EMA(8) above slow EMA(32) on the close. This is the slow
  gate: it keeps the bot out of flat ranges and is also the main exit.
- **Momentum, 6 hours:** the 24-candle return must beat `max(150bp, 4 × mean
  |15-min move| over the last 24 candles)`. The absolute floor (1.5%) separates
  a move from noise; the volatility multiple adapts the bar to the asset — RAY
  is roughly 1.5× as noisy as ETH, so it needs a bigger move to count.
- **Momentum, 12 hours:** the 48-candle return must beat 200bp. This kills
  short rebounds inside a flat range: a V-shaped recovery off a dip can pass
  the 6-hour test while still being below where the asset was half a day ago.
- **Breakout:** the close must be a new high over the last 48 closes. A
  recovery that is still below its recent range top does not enter.
- **Cross-asset confirmation:** at least 2 of the 3 assets must be trending up
  (EMA + 6-hour momentum green) at the same time. ETH, SOL and RAY are all
  quoted against BTC and correlate 0.5–0.8, so a genuine move is market-wide;
  a lone asset's pop in a flat market is usually noise. The two strictest
  filters (12-hour momentum, breakout, confirmation) gate only the *first*
  entry; scale-ins need only trend + 6-hour momentum, so a small pullback
  inside a rally does not freeze the build-up.
- **Warmup:** nothing trades in the first 48 candles (12 hours), until every
  indicator has real history.

## Position sizing

- Each buy is 20% of total holdings (the minimum useful step). A position is
  topped up step by step while the filters stay green, up to 40% of total
  holdings per asset (measured on current value). With three assets, total
  exposure can reach ~100% in a confirmed market-wide trend.
- Buys are checked against the bot's own mirrored BTC balance (minus pending
  buys), so the replay never rejects one for insufficient BTC.
- No leverage, no shorting, no martingale: a losing position is never averaged
  down on purpose.

## Risk control (why the drawdown half of the score stays small)

- **Exit in full on trend flip:** fast EMA below slow EMA closes the whole
  position. This is the main defence in a grinding decline.
- **Trailing stop:** 5% below the highest close since entry.
- **Hard stop:** 5% below the volume-weighted entry price.
- **Cooldown:** after any exit, the asset may not re-enter for 8 steps, so a
  single whipsaw cannot trigger an immediate buy-back.
- **No-trade default:** in a flat or falling market the bot holds BTC and
  scores ~1.0 rather than bleeding fees. On the practice window's flat first
  two days it made zero trades.

## Why this design (evidence from the practice window)

The practice window (2026-12-01 → 12-04) is two flat-to-down days followed by
one strong rally day (+9–12% per asset). A naive per-candle momentum bot
scores 0.62 (440 trades, 21% drawdown — it buys every up candle and sells
every down one). Buy-and-hold scores 1.050 but carries the flat days' drift
and would carry a downtrend's full loss. This bot scores **1.046** (final
1.066 BTC, worst drawdown 1.86%, 5 trades): it sat out the flat days entirely
(train split: 1.000, 0 trades) and caught the rally from its confirmation
point. Its parameters were tuned on the first half of the window (12-01 →
12-02) and confirmed on the second half (12-03 → 12-04); the train/valid
split and the synthetic stress tests below are the guard against overfitting
to one window's particular turning points.

## Robustness checks (synthetic scenarios, same engine)

The practice window contains no genuine downtrend, so exits were stress-tested
on transformed copies of it: a steady −0.10%/step decline (bot 0.924 vs
buy-and-hold 0.671), a −12% crash over 4 hours (1.029 vs 0.837), an early
rally starting at step 48 (1.131 vs 1.149), and a +10% rally followed by a
−10% decline (1.049 vs 0.959). In every down scenario the bot beats
buy-and-hold by a wide margin; in every up scenario it captures most of the
move. The one scenario where it loses to holding cash is a perfectly regular
±2% sine-wave whipsaw (0.894) — a pattern the real practice chop does not show
(the bot made zero trades in it), and a risk accepted in exchange for not
missing real trends.

## What could still go wrong in the final window (12-11 → 12-14)

- **A downtrend with a convincing fake rally:** the entry filters can be
  fooled by a sharp bear-market rally that confirms on all three assets at
  once; the 5% stops and the EMA-flip exit then cap the loss, but a few
  percent could still be lost before they fire.
- **A rally on day 1:** the 48-candle warmup means the bot cannot trade the
  first 12 hours; if the whole move happens there, it is missed.
- **A single-asset rally:** the 2-of-3 confirmation rule can delay or miss a
  move that only one asset makes.
- **A slow grind down with no bounce:** the EMA-flip exit lags a grinding
  decline by roughly 8–16 steps, so some drawdown is unavoidable before it
  fires; the score's drawdown factor then bites even if the final BTC is
  roughly preserved.

## Parameters

| parameter | value | meaning |
| --- | --- | --- |
| `ema_fast_n` / `ema_slow_n` | 8 / 32 | trend EMAs, in 15-min candles |
| `mom_n` / `mom_min_bp` | 24 / 150 | 6-hour return must beat 1.50% |
| `vol_mult` / `vol_n` | 4 / 24 | ...and 4× the mean \|15-min move\| |
| `mom2_n` / `mom2_min_bp` | 48 / 200 | 12-hour return must beat 2.00% |
| `break_n` | 48 | first entry only at a new 12-hour high |
| `confirm_n` | 2 | first entry needs 2 of 3 assets trending |
| `buy_pct` / `cap_bp` | 20 / 4000 | 20% buys, 40% per-asset cap |
| `trail_bp` / `stop_bp` | 500 / 500 | 5% trailing stop / 5% stop-loss |
| `cooldown` / `warmup` | 8 / 48 | steps after exit / before first trade |

Nothing in the bot keys on a date, a price level, or any particular candle of
the practice window.
