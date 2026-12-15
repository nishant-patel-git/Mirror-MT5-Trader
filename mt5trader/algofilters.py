"""The Algo's entry filters: is this stretch WORTH trading?

Ported from the stat-arb system's algo (its edge filter, its OU
probability filter, its regime check and its half-life band), with the
arithmetic moved onto this system's spread (`B - beta x A`), its candles
and its one money multiplier `k`. Pure: it is handed numbers and returns
numbers and reasons. It never reads a price or a broker, and a test
keeps it that way.

All money is for the Algo's own size: `k` is `spread_units` (money per
1.00 of spread, per one spread) and `qty` is the Algo qty in spreads.

- **Round-trip cost** — what one trade costs, all in: the bid-ask of
  the spread crossed once each way (entering on one touch, leaving on
  the other is one full width), commission on both legs both ways, and
  the slippage budget.
- **Edge** — the stat-arb rule "only take a trade I know can be
  profitable after ALL costs": the expected capture, `capture_frac x |z|
  x sigma`, in money, must be at least `multiple x` the round-trip cost.
  Capture is a FRACTION of the full reversion (0.5 by default) because a
  trade rarely gets all of it.
- **Probability / EV** — the Ornstein-Uhlenbeck gambler's ruin: from
  `|z|`, the chance the spread reverts to the exit before it runs to the
  stop, `P = 1 - erfi(|z|/sqrt2) / erfi(z_stop/sqrt2)`; and the expected
  value after costs. Below break-even z, below the minimum P, or a
  negative EV is no entry.
- **Regime** — a TRENDING spread is not mean-reverting, and a band on a
  trend is a band the price walks through. Kaufman's efficiency ratio
  (net move over path) high AND few crossings of the mean = TRENDING.
- **Half-life** — AR(1) on the candles: how long a stretch takes to
  halve. Too fast is noise; too slow will not revert inside a hold.

**Unmeasured is not zero.** Anything that cannot be computed is None,
and a filter that cannot be evaluated BLOCKS an entry, saying why — an
edge nobody could price is not an edge.
"""

import math


def round_trip_cost(width, k, qty, commission=None, slippage=None):
    """{crossing, commission, slippage, total} in money, or total None.

    `width` is the spread's own bid-ask (long_spread - short_spread);
    `commission` is the round turn for `qty` spreads, both legs;
    `slippage` the budget for `qty` spreads. None is unknown: the total
    is then unknown too, never the sum of what happened to be known.
    """
    body = {'crossing': None, 'commission': commission,
            'slippage': slippage, 'total': None}
    if width is None or not k or not qty:
        return body
    body['crossing'] = float(width) * float(k) * float(qty)
    if commission is None:
        return body
    body['total'] = (body['crossing'] + float(commission)
                     + float(slippage or 0.0))
    return body


def edge(z, sigma, k, qty, cost, capture_frac=0.5, multiple=1.5):
    """Expected capture against the round-trip cost.

    {capture, cost, ratio, required, ok}. `ok` is None when it cannot be
    priced — which the caller treats as a block.
    """
    body = {'capture': None, 'cost': cost, 'ratio': None,
            'required': multiple, 'ok': None}
    if z is None or not sigma or not k or not qty:
        return body
    capture = (float(capture_frac) * abs(float(z)) * float(sigma)
               * float(k) * float(qty))
    body['capture'] = capture
    if cost is None:
        return body
    if cost <= 0:
        body['ok'] = True
        return body
    body['ratio'] = capture / float(cost)
    body['ok'] = body['ratio'] >= float(multiple)
    return body


def erfi(x):
    """The imaginary error function, erfi(x) = -i erf(ix).

    A series below 4, the asymptotic form above — the same fallback the
    stat-arb system uses when scipy is not there.
    """
    x = abs(float(x))
    if x == 0:
        return 0.0
    if x > 4.0:
        return math.exp(min(x * x, 700.0)) / (math.sqrt(math.pi) * x)
    result, term, n = x, x, 0
    x2 = x * x
    while n < 200:
        n += 1
        term *= x2 / n
        step = term / (2 * n + 1)
        result += step
        if abs(step) < 1e-14 * abs(result):
            break
    return 2.0 / math.sqrt(math.pi) * result


def win_probability(z, stop_z):
    """P(the spread reverts to 0 before it runs to `stop_z`), from |z|."""
    z = abs(float(z))
    stop_z = abs(float(stop_z))
    if z >= stop_z:
        return 0.0
    denominator = erfi(stop_z / math.sqrt(2.0))
    if denominator <= 0:
        return None
    return max(0.0, min(1.0, 1.0 - erfi(z / math.sqrt(2.0)) / denominator))


def probability(z, sigma, k, qty, cost, stop_z=4.0, exit_z=0.0,
                min_win=0.60, min_ev=0.0):
    """{breakeven_z, win, ev, ok, reason} — the OU / EV gate.

    `ok` None when it cannot be evaluated (no sigma or no cost), which
    blocks.
    """
    body = {'breakeven_z': None, 'win': None, 'ev': None, 'ok': None,
            'reason': None, 'min_win': min_win, 'min_ev': min_ev}
    if z is None or not sigma or not k or not qty or cost is None:
        body['reason'] = 'not priced yet'
        return body
    scale = float(sigma) * float(k) * float(qty)        # money per 1 z
    z = abs(float(z))
    body['breakeven_z'] = float(cost) / scale if scale > 0 else None
    win = win_probability(z, stop_z)
    body['win'] = win
    if win is None or body['breakeven_z'] is None:
        body['reason'] = 'not priced yet'
        return body
    profit = max(0.0, (z - float(exit_z)) * scale)
    loss = max(0.0, (float(stop_z) - z) * scale)
    body['ev'] = win * profit - (1.0 - win) * loss - float(cost)
    if z < body['breakeven_z']:
        body['ok'] = False
        body['reason'] = (f'|z| {z:.2f} is under break-even z '
                          f'{body["breakeven_z"]:.2f}')
    elif win < float(min_win):
        body['ok'] = False
        body['reason'] = (f'win chance {win:.0%} under '
                          f'{float(min_win):.0%}')
    elif body['ev'] < float(min_ev):
        body['ok'] = False
        body['reason'] = f'expected value {body["ev"]:,.2f} after costs'
    else:
        body['ok'] = True
    return body


def half_life(closes):
    """Mean-reversion half-life in CANDLES, by AR(1); None if the series
    is not reverting (phi outside 0..1) or too short to say."""
    values = [float(v) for v in closes or () if v is not None]
    if len(values) < 10:
        return None
    mean = sum(values) / len(values)
    y = [v - mean for v in values]
    lagged, ahead = y[:-1], y[1:]
    denominator = sum(a * a for a in lagged)
    if denominator <= 0:
        return None
    phi = sum(a * b for a, b in zip(ahead, lagged)) / denominator
    if phi <= 0 or phi >= 1:
        return None
    return math.log(2.0) / -math.log(phi)


def regime(closes, er_max=0.6, min_crossings=4):
    """{state, efficiency_ratio, crossings, slope} over `closes`.

    TRENDING when the efficiency ratio is at least `er_max` AND the
    series crossed its own mean `min_crossings` times or fewer; RANGE
    otherwise; COLLECTING while there are too few closes to say.
    """
    values = [float(v) for v in closes or () if v is not None]
    body = {'state': 'COLLECTING', 'efficiency_ratio': None,
            'crossings': None, 'slope': None}
    if len(values) < 10:
        return body
    path = sum(abs(b - a) for a, b in zip(values, values[1:]))
    net = values[-1] - values[0]
    er = abs(net) / path if path > 1e-12 else 0.0
    mean = sum(values) / len(values)
    signs = [(v > mean) - (v < mean) for v in values]
    crossings = sum(1 for a, b in zip(signs, signs[1:]) if a * b < 0)
    body.update(efficiency_ratio=er, crossings=crossings, slope=net,
                state=('TRENDING' if er >= float(er_max)
                       and crossings <= int(min_crossings) else 'RANGE'))
    return body


def atr(closes, period=14):
    """The average true range of the SPREAD, close to close, Wilder's
    smoothing - in spread points, or None with too few candles.

    A spread candle keeps its close only: the two legs make their highs
    and lows at different moments, so a spread high/low built from them
    is a price that never traded. The true range of a close-only series
    is the size of each move from one close to the next, and that is
    what is averaged here: period + 1 closes give the first value.
    """
    period = int(period)
    values = [float(c) for c in closes or () if c is not None]
    if period < 2 or len(values) < period + 1:
        return None
    moves = [abs(b - a) for a, b in zip(values, values[1:])]
    value = sum(moves[:period]) / period
    for move in moves[period:]:
        value = (value * (period - 1) + move) / period
    return value


# -- the legs' own history: calm, cointegration, correlation ---------------------
#
# Each of these is handed MT5 bars of BOTH legs as `broker.rates` gives
# them - {'time', 'close', 'spread', 'point'}, oldest first, the bar
# still forming last, `time` on the BROKER's wall clock. MT5 prices a bar
# on the BID; this system's prices are the mid, so each close is moved
# half the bar's own recorded spread up (as `bands.spread_bars` does).
# Each leg is moved to UTC by its own broker's offset - two brokers are
# two clocks - and an unmeasured offset is never guessed.


def _mid_close(bar):
    """A bar's close moved to the mid, or None for a bar with no price."""
    close = bar.get('close') if isinstance(bar, dict) else None
    if close is None or bar.get('time') is None:
        return None
    try:
        close = float(close)
    except (TypeError, ValueError):
        return None
    if close <= 0:
        return None
    half = (float(bar.get('spread') or 0.0)
            * float(bar.get('point') or 0.0) / 2.0)
    return close + half


def _by_step(bars, offset, step, closed_only=False):
    """{UTC start of the `step`-second bucket: mid close}."""
    rows = list(bars or ())
    if closed_only:
        rows = rows[:-1]                 # the last one is still forming
    out = {}
    for bar in rows:
        mid = _mid_close(bar)
        if mid is None:
            continue
        at = int((float(bar['time']) - float(offset)) // step) * step
        out[at] = mid
    return out


#: The calm filter reads 1-hour bars of each leg.
CALM_BAR_MIN = 60


def calm_move(bars_a, bars_b, days, offset_a=0.0, offset_b=0.0):
    """How far the two legs' price ratio (A / B) has moved over the last
    `days`, in % (100 x ln of now over then: up and down the same size).

    Matched on the hour both legs' bars fall in. NOW is the latest hour
    both legs have; THEN is the latest common hour at least `days`
    before it. Returns {'moved_pct', 'then_at', 'now_at'}, or None when
    the two legs do not reach back that far - unmeasured is not calm.
    """
    if offset_a is None or offset_b is None:
        return None
    a = _by_step(bars_a, offset_a, 3600)
    b = _by_step(bars_b, offset_b, 3600)
    common = sorted(set(a) & set(b))
    if not common:
        return None
    now = common[-1]
    target = now - float(days) * 86400.0
    earlier = [h for h in common if h <= target]
    if not earlier:
        return None
    then = earlier[-1]
    if target - then > 6 * 3600:
        return None                      # a gap: no bar near `days` ago
    moved = 100.0 * math.log((a[now] / b[now]) / (a[then] / b[then]))
    return {'moved_pct': moved, 'then_at': then, 'now_at': now}


#: The cointegration gate reads 15-minute bars of each leg.
COINT_BAR_MIN = 15


def coint_test(bars_a, bars_b, beta, days, offset_a=0.0, offset_b=0.0,
               bar_min=COINT_BAR_MIN):
    """Is the spread (B - beta x A) mean-reverting over the last `days`?

    An ADF test with a constant and no lags on the CLOSED bars both legs
    have: the change in the spread regressed on its last level,
    ds = a + b x s(prev). `t` is b over its standard error - the more
    negative, the stronger the pull back to the mean (-2.86 is 95 %
    confidence it is real). `half_life_h` is how long the spread takes
    to close half a gap, -ln 2 / ln(1 + b) bars, in hours; None when it
    is not pulled back at all.

    Returns {'t', 'half_life_h', 'bars', 'then_at', 'now_at'}, or None
    when the two legs do not reach back `days` - unmeasured is not a
    pass.
    """
    if offset_a is None or offset_b is None or not beta:
        return None
    step = int(bar_min) * 60
    a = _by_step(bars_a, offset_a, step, closed_only=True)
    b = _by_step(bars_b, offset_b, step, closed_only=True)
    common = sorted(set(a) & set(b))
    if len(common) < 3:
        return None
    now = common[-1]
    start = now - float(days) * 86400.0
    if common[0] > start + 6 * 3600:
        return None                     # the history does not reach back
    times = [t for t in common if t >= start]
    s = [b[t] - float(beta) * a[t] for t in times]
    n = len(s) - 1
    if n < 20:
        return None
    x, y = s[:-1], [s[i + 1] - s[i] for i in range(n)]
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((v - mx) ** 2 for v in x)
    if sxx <= 0:
        return None
    slope = sum((xv - mx) * (yv - my) for xv, yv in zip(x, y)) / sxx
    resid = sum((yv - my - slope * (xv - mx)) ** 2 for xv, yv in zip(x, y))
    se = math.sqrt(resid / (n - 2) / sxx) if n > 2 else 0.0
    t = slope / se if se > 0 else None
    half_life = (-math.log(2.0) / math.log(1.0 + slope) * step / 3600.0
                 if -1.0 < slope < 0.0 else None)
    return {'t': t, 'half_life_h': half_life, 'bars': len(s),
            'then_at': times[0], 'now_at': now}


#: The correlation-break filter reads daily bars of each leg: this many
#: of them make the pair's own "normal".
CORR_WINDOW_DAYS = 60
#: Fewest common daily moves the long-run correlation is believed on.
MIN_CORR_DAYS = 20
#: Fewest daily moves the recent correlation is read over.
MIN_RECENT_DAYS = 5
DAY = 86400


def leg_moves(bars_a, bars_b):
    """[(day, change of A, change of B)] on consecutive common days.

    MT5's daily bars are stamped at the broker's own midnight: each is
    matched on its own TRADING DATE, not moved to UTC - a D1 bar moved
    back two hours would land on the day before, and two brokers on
    different offsets would never meet."""
    def by_day(bars):
        out = {}
        for bar in bars or ():
            mid = _mid_close(bar)
            if mid is not None:
                out[int(float(bar['time']) // DAY)] = mid
        return out
    a, b = by_day(bars_a), by_day(bars_b)
    days = sorted(set(a) & set(b))
    return [(d, a[d] - a[p], b[d] - b[p]) for p, d in zip(days, days[1:])]


def _pearson(pairs):
    n = len(pairs)
    if n < 3:
        return None
    mx = sum(x for x, _ in pairs) / n
    my = sum(y for _, y in pairs) / n
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    syy = sum((y - my) ** 2 for _, y in pairs)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def leg_correlation(moves, recent_days):
    """How the two legs' daily moves correlate over the whole window
    ('long') and the last `recent_days` ('recent'). None, with a note,
    where there are too few days to say."""
    moves = list(moves or ())
    recent_days = max(MIN_RECENT_DAYS, int(recent_days or 0))
    out = {'long': None, 'recent': None, 'days': len(moves),
           'recent_days': recent_days, 'note': None}
    need = max(MIN_CORR_DAYS, recent_days + 5)
    if len(moves) < need:
        out['note'] = (f'{len(moves)} days of both legs\' daily closes - '
                       f'{need} are needed')
        return out
    out['long'] = _pearson([(x, y) for _d, x, y in moves])
    out['recent'] = _pearson([(x, y) for _d, x, y in moves[-recent_days:]])
    if out['long'] is None or out['recent'] is None:
        out['note'] = 'a leg did not move on these days'
    return out


def corr_break(reading, floor, max_drop):
    """Why the legs' relationship counts as BROKEN - in words - or None.

    Broken when the recent correlation is under `floor`, or has fallen
    more than `max_drop` below the pair's own whole-window figure.
    Unmeasured is not 'holding': it is said, and it pauses."""
    reading = reading or {}
    recent, long_run = reading.get('recent'), reading.get('long')
    if recent is None or long_run is None:
        return ('correlation of the legs not measured - '
                + (reading.get('note') or 'daily bars not read yet'))
    n = reading.get('recent_days')
    if floor is not None and recent < float(floor):
        return (f'the legs\' correlation broke: {recent:.2f} over the last '
                f'{n} days, under the {float(floor):g} floor (normally '
                f'{long_run:.2f})')
    if max_drop and long_run - recent > float(max_drop):
        return (f'the legs\' correlation broke: {recent:.2f} over the last '
                f'{n} days against {long_run:.2f} normally - down '
                f'{long_run - recent:.2f}, more than {float(max_drop):g}')
    return None


# -- VOL levels: the spread's DAILY sigma ---------------------------------------

#: The daily closes a VOL stop's sigma is read over (each leg's MT5 D1
#: bars, matched on their trading date).
VOL_WINDOW_DAYS = 60
#: Fewest daily changes a sigma is believed on.
VOL_MIN_DAYS = 10
#: RiskMetrics' daily decay.
VOL_EWMA_LAMBDA = 0.94


def _ewma_sigma(xs, lam=VOL_EWMA_LAMBDA):
    """RiskMetrics: var = lam x var + (1 - lam) x change^2, seeded with
    the first ten changes' mean square."""
    if len(xs) < VOL_MIN_DAYS:
        return None
    seed = xs[:10]
    var = sum(x * x for x in seed) / len(seed)
    for x in xs[10:]:
        var = lam * var + (1.0 - lam) * x * x
    return math.sqrt(var)


def _sample_sd(xs):
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def spread_daily_sigma(bars_a, bars_b, beta):
    """The spread's DAILY move, in spread points: {'sigma',
    'sigma_ewma', 'sigma_window', 'days', 'note'}.

    The spread is `B - beta x A` on each leg's daily MID close, on the
    trading dates both legs have (as `leg_moves` matches them). `sigma`
    is the LARGER of the recent figure (EWMA) and the plain one over the
    whole window, so a quiet week never shrinks a stop below what the
    spread has shown. None, with a note, until VOL_MIN_DAYS changes are
    in - unmeasured is not zero."""
    def by_day(bars):
        out = {}
        for bar in bars or ():
            mid = _mid_close(bar)
            if mid is not None:
                out[int(float(bar['time']) // DAY)] = mid
        return out
    a, b = by_day(bars_a), by_day(bars_b)
    beta = float(beta or 1.0)
    days = sorted(set(a) & set(b))[-(VOL_WINDOW_DAYS + 1):]
    series = [b[d] - beta * a[d] for d in days]
    xs = [s1 - s0 for s0, s1 in zip(series, series[1:])]
    out = {'sigma': None, 'sigma_ewma': None, 'sigma_window': None,
           'days': len(xs), 'note': None}
    if len(xs) < VOL_MIN_DAYS:
        out['note'] = (f'{len(xs)} daily changes of the spread - '
                       f'{VOL_MIN_DAYS} are needed to measure its daily '
                       f'move')
        return out
    out['sigma_ewma'] = _ewma_sigma(xs)
    out['sigma_window'] = _sample_sd(xs)
    found = [x for x in (out['sigma_ewma'], out['sigma_window']) if x]
    out['sigma'] = max(found) if found else None
    if out['sigma'] is None:
        out['note'] = 'the spread did not move on these days'
    return out
