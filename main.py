#!/usr/bin/env python3
"""BTC Ledger trading bot: confirmed-trend momentum with drawdown control.

Protocol (agent-fun/btc-ledger/v1): one JSON candle line per asset on stdin, one JSON
decision line on stdout, in lockstep. Prices are integer strings in pBTC per unit.

Strategy (see STRATEGY.md for the full write-up):
  The bot is long-only and patient: it sits in BTC until a trend is confirmed on
  several independent checks, then scales in 20% of total holdings at a time up
  to 40% per asset, and exits in full when the trend flips or a stop is hit.
  A first entry needs all of: fast EMA above slow EMA, a 6-hour return above both
  an absolute floor and a multiple of the asset's own recent noise, a 12-hour
  return above its floor, a new 12-hour high, and at least two of the three
  assets trending up at once (a real move in this market is market-wide; a lone
  asset's rebound in a flat range is noise). Scale-ins need only trend + momentum.
  Exits: EMA trend flip, a 5% trailing stop from the peak close since entry, or
  a 5% stop-loss from the entry price; after an exit the asset rests 8 steps.

  The bot mirrors the replay's ledger in exact integer arithmetic (its BTC
  balance, positions, pending orders and fills) so it never issues a buy the
  replay would reject for insufficient BTC and never sells a position it does
  not hold. All arithmetic is exact Python integer arithmetic (no float
  anywhere), so two runs on the same candles give byte-identical decisions.
  Standard library only.
"""

import json
import sys

# ---------------------------------------------------------------- parameters
# Tuned on the practice window's first half (2026-12-01..02) and confirmed on
# its second half (2026-12-03..04); see STRATEGY.md. Nothing here keys on a
# specific date, price level or candle of the practice window.
P = {
    "ema_fast_n": 8,       # fast EMA length, in 15-min candles
    "ema_slow_n": 32,      # slow EMA length
    "mom_n": 24,           # momentum lookback (candles, 6 hours)
    "mom_min_bp": 150,     # min 24-candle return to enter (1.50%)
    "mom2_n": 48,          # second, slower momentum lookback (12 hours)
    "mom2_min_bp": 200,    # min 48-candle return to enter (2.00%)
    "break_n": 48,         # enter only at a new high over the last break_n closes
    "confirm_n": 2,        # first entry needs >= this many assets trending up
    "confirm_strong_bp": 0,  # ...unless this asset's own 24-candle return tops it (0 = off)
    "vol_mult": 4,         # ...and at least vol_mult x the mean |15-min move|
    "vol_n": 24,           # volatility window (candles)
    "buy_pct": 20,         # each scale-in buy, % of total holdings
    "cap_bp": 4000,        # per-asset position cap, 40% of total holdings
    "trail_bp": 500,       # trailing stop from the peak close since entry (5%)
    "stop_bp": 500,        # hard stop-loss from the entry price (5%)
    "cooldown": 8,         # steps to wait after an exit before re-entering
    "warmup": 48,          # candles before any signal is trusted
}

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
START_PBTC = PBTC
FEE_NUM = 9970
FEE_DEN = 10000


def after_fee(x):
    return (x * FEE_NUM) // FEE_DEN


def value(qty, price):
    return (qty * price) // PBTC


class AssetState:
    __slots__ = ("closes", "ema_f", "ema_s", "vol_sum", "qty", "entry",
                 "peak", "pending", "cooldown")

    def __init__(self):
        self.closes = []        # closes, newest last (pBTC ints)
        self.ema_f = None       # fast EMA, scaled x1000
        self.ema_s = None       # slow EMA, scaled x1000
        self.vol_sum = 0        # sum of last vol_n |move| in bp
        self.qty = 0            # units held, 1e-12 units
        self.entry = 0          # volume-weighted entry price (pBTC)
        self.peak = 0           # highest close since entry (pBTC)
        self.pending = None     # (side, amount, t) of the order decided last line
        self.cooldown = 0


class Bot:
    def __init__(self, params=None):
        self.p = dict(P)
        if params:
            self.p.update(params)
        self.btc = START_PBTC
        self.latest = {}        # asset -> latest close (pBTC)
        self.assets = {}        # asset -> AssetState

    # ------------------------------------------------------------ bookkeeping
    def equity(self):
        e = self.btc
        for a, st in self.assets.items():
            if st.qty > 0:
                e += value(st.qty, self.latest[a])
        return e

    def _apply_pending(self, asset, st, t, open_price):
        """A pending order decided on this asset's previous line fills at this
        candle's open when this is the very next step; otherwise it was rejected
        (no candle at the next step) and nothing changed."""
        if st.pending is None:
            return
        side, amount, pt = st.pending
        st.pending = None
        if t != pt + STEP_MS:
            return
        if side == "buy":
            q = (after_fee(amount) * PBTC) // open_price
            if q == 0:
                return
            if st.qty > 0:
                st.entry = (st.qty * st.entry + q * open_price) // (st.qty + q)
            else:
                st.entry = open_price
                st.peak = open_price
            self.btc -= amount
            st.qty += q
        else:  # sell
            q = amount
            gross = value(q, open_price)
            self.btc += after_fee(gross)
            st.qty -= q
            if st.qty == 0:
                st.entry = 0
                st.peak = 0

    def _update_indicators(self, st, close):
        p = self.p
        n = len(st.closes)
        if n >= 1:
            prev = st.closes[-1]
            move_bp = abs(close - prev) * 10000 // prev
            st.vol_sum += move_bp
            if n > p["vol_n"]:
                old_prev = st.closes[-p["vol_n"] - 1]
                old = st.closes[-p["vol_n"]]
                st.vol_sum -= abs(old - old_prev) * 10000 // old_prev
        st.closes.append(close)
        c1000 = close * 1000
        if st.ema_f is None:
            st.ema_f = c1000
            st.ema_s = c1000
        else:
            st.ema_f += (c1000 - st.ema_f) // p["ema_fast_n"]
            st.ema_s += (c1000 - st.ema_s) // p["ema_slow_n"]

    def _trend_up(self, st):
        """Whether one asset's own trend + momentum filters are green, using
        its latest close. Used for the cross-asset confirmation count."""
        p = self.p
        if len(st.closes) < p["warmup"] or st.ema_f is None:
            return False
        if st.ema_f <= st.ema_s:
            return False
        close = st.closes[-1]
        look = st.closes[-p["mom_n"] - 1]
        mom_bp = (close - look) * 10000 // look
        vol_bp = st.vol_sum // p["vol_n"]
        need_bp = p["mom_min_bp"]
        scaled = p["vol_mult"] * vol_bp
        if scaled > need_bp:
            need_bp = scaled
        return mom_bp >= need_bp

    # --------------------------------------------------------------- decision
    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return {"action": "hold"}
        if not isinstance(c, dict):
            return {"action": "hold"}
        asset = c.get("asset")
        t = c.get("t")
        open_s = c.get("open")
        close_s = c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return {"action": "hold"}
        if not (isinstance(open_s, str) and open_s.isascii() and open_s.isdigit()
                and isinstance(close_s, str) and close_s.isascii() and close_s.isdigit()):
            return {"action": "hold"}
        if len(open_s) > 20 or len(close_s) > 20:
            return {"action": "hold"}
        open_price = int(open_s)
        close = int(close_s)
        if open_price <= 0 or close <= 0:
            return {"action": "hold"}

        p = self.p
        st = self.assets.get(asset)
        if st is None:
            st = self.assets[asset] = AssetState()
        self.latest[asset] = close

        # Fill of the order decided on this asset's previous line (if any).
        self._apply_pending(asset, st, t, open_price)
        self._update_indicators(st, close)
        if st.cooldown > 0:
            st.cooldown -= 1

        n = len(st.closes)
        if n < p["warmup"]:
            return {"action": "hold"}

        # ---- exits first: a position is closed in full on trend flip or stop.
        if st.qty > 0:
            if close > st.peak:
                st.peak = close
            trend_down = st.ema_f < st.ema_s
            trail_hit = close * 10000 < st.peak * (10000 - p["trail_bp"])
            stop_hit = close * 10000 < st.entry * (10000 - p["stop_bp"])
            if trend_down or trail_hit or stop_hit:
                if st.pending is None:
                    st.pending = ("sell", st.qty, t)
                    st.cooldown = p["cooldown"]
                    return {"action": "sell", "pct": 100}
            # Otherwise fall through: a held position may still scale in while
            # the trend and momentum filters stay green and the cap allows it.

        # ---- entries: trend up, momentum confirmed well above the noise.
        # The momentum bar is the larger of an absolute floor and a multiple of
        # the asset's own recent per-candle noise, so a noisy asset (RAY) needs
        # a bigger move than a quiet one (ETH) to count as a trend.
        if st.pending is not None or st.cooldown > 0:
            return {"action": "hold"}
        if st.ema_f <= st.ema_s:
            return {"action": "hold"}
        look = st.closes[-p["mom_n"] - 1]
        mom_bp = (close - look) * 10000 // look
        vol_bp = st.vol_sum // p["vol_n"]
        need_bp = p["mom_min_bp"]
        scaled = p["vol_mult"] * vol_bp
        if scaled > need_bp:
            need_bp = scaled
        if mom_bp < need_bp:
            return {"action": "hold"}
        # The two strict filters below gate only the FIRST entry (qty == 0).
        # Once a position exists, scale-ins need only trend + momentum, so a
        # small pullback inside a rally does not freeze the build-up.
        if st.qty == 0:
            # Second timescale: the 12-hour return must agree, so a short
            # rebound inside a flat range (a noisy asset drifting up for a few
            # hours) does not count as a trend.
            if p["mom2_n"] > 0 and len(st.closes) > p["mom2_n"]:
                look2 = st.closes[-p["mom2_n"] - 1]
                mom2_bp = (close - look2) * 10000 // look2
                if mom2_bp < p["mom2_min_bp"]:
                    return {"action": "hold"}
            # Breakout: the close must be a new high over the last break_n
            # closes, so a recovery still below its recent range top is skipped.
            if p["break_n"] > 0 and len(st.closes) > p["break_n"]:
                if close < max(st.closes[-p["break_n"] - 1:-1]):
                    return {"action": "hold"}
            # Cross-asset confirmation: a real trend in this market moves ETH,
            # SOL and RAY together (they are all quoted against BTC), while a
            # lone asset's rebound in a flat range is usually noise. So a first
            # entry needs at least confirm_n assets trending up at once, unless
            # this asset's own move is exceptionally strong.
            if p["confirm_n"] > 1:
                strong = (p["confirm_strong_bp"] > 0 and mom_bp >= p["confirm_strong_bp"])
                if not strong:
                    n_up = 0
                    for other in self.assets.values():
                        if self._trend_up(other):
                            n_up += 1
                    if n_up < p["confirm_n"]:
                        return {"action": "hold"}

        e = self.equity()
        # The cap is on current value: a position may be topped up to 40% of
        # holdings while the trend and momentum filters stay green. (Checked
        # against value, not cost, so a winning position is not frozen out by
        # its own appreciation; the trade-off is that a dip can reopen room
        # for one more buy, which the trend filters must then justify.)
        pos_value = value(st.qty, close)
        if pos_value * 10000 >= p["cap_bp"] * e:
            return {"action": "hold"}
        spend = (e * p["buy_pct"]) // 100
        waiting_buys = 0
        for other in self.assets.values():
            if other.pending is not None and other.pending[0] == "buy":
                waiting_buys += other.pending[1]
        if spend > self.btc - waiting_buys:
            return {"action": "hold"}
        st.pending = ("buy", spend, t)
        return {"action": "buy", "pct": p["buy_pct"]}


def main():
    bot = Bot()
    out = sys.stdout
    src = sys.stdin.buffer
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
