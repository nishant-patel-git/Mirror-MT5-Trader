"""The Analysis tab: what the closed trades say, in numbers.

Ported from arrow-statarb's Analysis page and fitted to this desk —
money in the account currency, positions by ticket, a spread of
`Leg B - beta x Leg A`. Seven readings:

- **Summary**: trades, closed, net P&L, win rate.
- **Drawdown**: the equity curve's worst fall, and each trade's MAE
  (worst point against it) and MFE (best point for it).
- **Take / hold calibration**: where trades PEAKED, so the take-profit
  is set from measured peaks rather than opinion.
- **What-if-held shadow**: after an exit that was not a clean target,
  the position is marked on its own entry for an hour more — did the
  spread come back to break-even, or to the target? Often it did, and
  the exit was premature; or it did not, and the exit was right.
- **Z-score excursions**: how often the spread touches +-2 and +-3
  sigma on the Algo's own band, and how often a 2-sigma stretch comes
  all the way back to the mean.
- **Trade journal**: every round trip, entry to exit.
- (The backtest is the Algo's own, run from here.)

NOTHING HERE CAN REACH AN ORDER. It takes numbers and returns numbers;
a test keeps its imports to the standard library.

Unmeasured is not zero: a trade whose P&L or peak was never measured is
left out of the figure it would distort, and an empty set reads as a
dash, never 0.
"""

import math

#: How long a shadow keeps marking a closed position.
SHADOW_WINDOW_SEC = 3600.0


# -- while a position is open: its best and worst point ----------------------

def observe_extremes(position, net_pnl, now):
    """Fold this poll's net P&L into the position's peak and trough.

    Returns True when either moved. Minutes are from the position's own
    open. A poll with no measurable P&L changes nothing.
    """
    if net_pnl is None:
        return False
    opened = getattr(position, 'opened_at', None)
    if opened is None:
        opened = now
    minutes = round(max(0.0, now - opened) / 60.0, 1)
    changed = False
    peak = getattr(position, 'peak_pnl', None)
    if peak is None or net_pnl > peak:
        position.peak_pnl = round(float(net_pnl), 2)
        position.peak_min = minutes
        changed = True
    trough = getattr(position, 'trough_pnl', None)
    if trough is None or net_pnl < trough:
        position.trough_pnl = round(float(net_pnl), 2)
        position.trough_min = minutes
        changed = True
    return changed


# -- after a position closes: the what-if-held shadow ------------------------

def is_clean_target(close_reason):
    """A take-profit that banked: nothing for a shadow to learn."""
    return 'profit target' in str(close_reason or '').lower()


def arm_shadow(position, fees, target_net, now, window_sec=SHADOW_WINDOW_SEC):
    """A watch on a just-closed position, or None when there is nothing
    to watch: a clean target, or a position that cannot be marked."""
    if is_clean_target(getattr(position, 'close_reason', None)):
        return None
    if position.entry_spread is None or not position.spread_units:
        return None
    return {
        'position_id': position.position_id,
        'pair_key': position.pair_key,
        'side': position.side.value,
        'entry_spread': float(position.entry_spread),
        # WHOLE-position k: dollars per 1.00 of spread for all of it.
        'units': float(position.spread_units),
        'fees': float(fees or 0.0),
        'target_net': (None if not target_net else float(target_net)),
        'exit_reason': position.close_reason,
        'exit_pnl': position.realized_pnl,
        'armed_at': float(now),
        'window_sec': float(window_sec),
        'peak_net': None, 'peak_min': None,
        'reverted_be': False, 'be_min': None,
        'reverted_target': False, 'target_min': None,
        'done': False,
    }


def shadow_net(watch, closing_spread):
    """What the closed position WOULD be making now, net of commission."""
    move = float(closing_spread) - watch['entry_spread']
    if watch['side'] == 'SELL':
        move = -move
    return move * watch['units'] - watch['fees']


def update_shadow(watch, closing_spread, now):
    """Mark one watch against the price it would close at. Returns True
    when it changed. Finished at the end of its window — downtime
    included, so a restart does not leave one lingering."""
    if watch.get('done'):
        return False
    changed = False
    minutes = round(max(0.0, now - watch['armed_at']) / 60.0, 1)
    if closing_spread is not None:
        net = shadow_net(watch, closing_spread)
        if watch['peak_net'] is None or net > watch['peak_net']:
            watch['peak_net'] = round(net, 2)
            watch['peak_min'] = minutes
            changed = True
        if net >= 0 and not watch['reverted_be']:
            watch['reverted_be'] = True
            watch['be_min'] = minutes
            changed = True
        if watch['target_net'] and net >= watch['target_net'] \
                and not watch['reverted_target']:
            watch['reverted_target'] = True
            watch['target_min'] = minutes
            changed = True
    if now - watch['armed_at'] >= watch['window_sec']:
        watch['done'] = True
        changed = True
    return changed


def shadow_summary(watches):
    watches = list(watches or ())
    active = [w for w in watches if not w.get('done')]
    done = [w for w in watches if w.get('done')]
    be = [w for w in done if w.get('reverted_be')]
    target = [w for w in done if w.get('reverted_target')]
    be_mins = [w['be_min'] for w in be if w.get('be_min') is not None]
    return {
        'active': len(active), 'completed': len(done),
        'reverted_be': len(be), 'reverted_target': len(target),
        'revert_be_rate': _rate(len(be), len(done)),
        'revert_target_rate': _rate(len(target), len(done)),
        'avg_revert_min': (round(sum(be_mins) / len(be_mins), 1)
                           if be_mins else None),
        'watches': sorted(watches, key=lambda w: -w.get('armed_at', 0))[:50],
    }


# -- the Algo's band: z-score excursions -------------------------------------

class ZExcursions:
    """Touches of +-2 and +-3 sigma, and returns to the mean.

    A touch is counted on the OUTWARD crossing of its band, then not
    again until z is back inside +-1 (so a spread sitting on the band
    is one touch, not a hundred). A reversion is a 2-sigma stretch
    that crosses back through 0.
    """

    MAX_EVENTS = 200

    def __init__(self, data=None, now=0.0):
        data = dict(data or {})
        self.counts = dict({'touch_2_up': 0, 'touch_2_down': 0,
                            'touch_3_up': 0, 'touch_3_down': 0,
                            'reversions': 0},
                           **(data.get('counts') or {}))
        self.max_z = data.get('max_z')
        self.min_z = data.get('min_z')
        self.since = data.get('since') or now
        self.events = list(data.get('events') or [])
        #: WHERE IT HAD GOT TO, restored - not reset.
        #:
        #: These four used to live only in memory. Every restart
        #: therefore re-armed all four bands, and a spread parked
        #: beyond +2 sigma logged a fresh touch on the first poll
        #: after it: six restarts, six touches, one stretch. The
        #: counts were saved and the reason they were safe to add to
        #: was not.
        self._prev = data.get('prev')
        self._arm = dict({'2u': True, '3u': True, '2d': True, '3d': True},
                         **(data.get('arm') or {}))
        self._open_up = bool(data.get('open_up'))
        self._open_down = bool(data.get('open_down'))

    def to_dict(self):
        return {'counts': dict(self.counts), 'max_z': self.max_z,
                'min_z': self.min_z, 'since': self.since,
                'events': self.events[-self.MAX_EVENTS:],
                'prev': self._prev, 'arm': dict(self._arm),
                'open_up': self._open_up, 'open_down': self._open_down}

    def _event(self, kind, z, at):
        self.counts[kind] += 1
        self.events.append({'at': at, 'type': kind, 'z': round(z, 2)})
        del self.events[:-self.MAX_EVENTS]

    def tally(self, z, at):
        """Fold one z in. Returns 'event' when a touch or reversion was
        counted, 'extreme' when only the max/min moved, else None."""
        if z is None or not math.isfinite(z):
            return None
        what = None
        if self.max_z is None or z > self.max_z:
            self.max_z = round(z, 3)
            what = 'extreme'
        if self.min_z is None or z < self.min_z:
            self.min_z = round(z, 3)
            what = 'extreme'
        if z >= 2.0 and self._arm['2u']:
            self._event('touch_2_up', z, at)
            self._arm['2u'] = False
            self._open_up = True
            what = 'event'
        if z >= 3.0 and self._arm['3u']:
            self._event('touch_3_up', z, at)
            self._arm['3u'] = False
            what = 'event'
        if z < 1.0:
            self._arm['2u'] = self._arm['3u'] = True
        if z <= -2.0 and self._arm['2d']:
            self._event('touch_2_down', z, at)
            self._arm['2d'] = False
            self._open_down = True
            what = 'event'
        if z <= -3.0 and self._arm['3d']:
            self._event('touch_3_down', z, at)
            self._arm['3d'] = False
            what = 'event'
        if z > -1.0:
            self._arm['2d'] = self._arm['3d'] = True
        if self._prev is not None:
            if self._open_up and self._prev > 0 >= z:
                self._event('reversions', z, at)
                self._open_up = False
                what = 'event'
            elif self._open_down and self._prev < 0 <= z:
                self._event('reversions', z, at)
                self._open_down = False
                what = 'event'
        self._prev = z
        return what


def excursions_view(data, now):
    data = dict(data or {})
    counts = dict(data.get('counts') or {})
    for name in ('touch_2_up', 'touch_2_down', 'touch_3_up', 'touch_3_down',
                 'reversions'):
        counts.setdefault(name, 0)
    since = data.get('since')
    return dict(counts,
                touch_2_total=counts['touch_2_up'] + counts['touch_2_down'],
                touch_3_total=counts['touch_3_up'] + counts['touch_3_down'],
                max_z=data.get('max_z'), min_z=data.get('min_z'),
                since=since,
                since_sec=(None if since is None else max(0.0, now - since)),
                events=list(reversed(data.get('events') or []))[:100])


# -- over closed trades ------------------------------------------------------

def _rate(part, whole):
    return round(100.0 * part / whole, 1) if whole else None


def _pnl(row):
    value = row.get('realized_pnl')
    return None if value is None else float(value)


def _gross(row):
    """Closed: (exit - entry) x k, signed for the side. None if any part
    of it was not measured."""
    try:
        entry = float(row['entry_spread'])
        exit_ = float(row['exit_spread'])
        units = float(row['spread_units'])
    except (KeyError, TypeError, ValueError):
        return None
    sign = 1.0 if row.get('side') == 'BUY' else -1.0
    return (exit_ - entry) * sign * units


def returns(row, pnl):
    """Net P&L as a share of the margin BOTH legs tied up at entry -
    the base the TP % and SL % are set on - and of the notional (both
    legs' face value). Each None when its base was not measured."""
    margin = row.get('entry_margin')
    quantity = row.get('quantity')
    margin = (float(margin) * float(quantity or 1.0)) if margin else None
    notional = 0.0
    for leg in ('a', 'b'):
        fill = row.get('leg_' + leg) or {}
        try:
            notional += (float(fill['volume']) * float(fill['contract_size'])
                         * float(fill['price']))
        except (KeyError, TypeError, ValueError):
            notional = None
            break
    return {'margin': None if margin is None else round(margin, 2),
            'margin_estimated': row.get('entry_margin_source') == 'leverage',
            'pct_margin': (None if pnl is None or not margin
                           else round(pnl / margin * 100.0, 4)),
            'notional': None if not notional else round(notional, 2),
            'pct_notional': (None if pnl is None or not notional
                             else round(pnl / notional * 100.0, 6))}


def on_capital(pnl, margin, notional, capital):
    """One trade against the CAPITAL the trader manages: its net as a
    share of it (return on capital), the margin it tied up as a share of
    it (capital used), and its two legs' face value over it (exposure,
    x). Each None while the capital is not set or its base was not
    measured."""
    capital = float(capital or 0.0)
    if capital <= 0:
        return {'pct_capital': None, 'pct_capital_used': None,
                'exposure': None}
    return {'pct_capital': (None if pnl is None
                            else round(pnl / capital * 100.0, 4)),
            'pct_capital_used': (None if not margin
                                 else round(margin / capital * 100.0, 2)),
            'exposure': (None if not notional
                         else round(notional / capital, 3))}


def summary(positions, capital=0.0):
    """Trades opened in the window, the closed ones' net and win rate."""
    rows = list(positions or ())
    closed = [r for r in rows if r.get('closed_at') is not None
              and _pnl(r) is not None]
    wins = [r for r in closed if _pnl(r) > 0]
    # RETURN ON MARGIN over the trades whose margin WAS measured: their
    # net over the margin they used. A trade with no margin is left out
    # of both sides, never counted as using none.
    based = [(r, returns(r, _pnl(r))['margin']) for r in closed]
    based = [(r, m) for r, m in based if m]
    used = sum(m for _r, m in based)
    # ON CAPITAL: the window's net over the capital managed, and how
    # much of it the trades tied up - on average and at most, each trade
    # by its own margin.
    capital = float(capital or 0.0)
    shares = ([m / capital * 100.0 for _r, m in based] if capital > 0
              else [])
    net = sum(_pnl(r) for r in closed) if closed else None
    return {'capital': capital or None,
            'return_on_capital': (round(net / capital * 100.0, 4)
                                  if capital > 0 and net is not None
                                  else None),
            'capital_used_avg': (round(sum(shares) / len(shares), 2)
                                 if shares else None),
            'capital_used_max': round(max(shares), 2) if shares else None,
            'count': len(rows), 'closed': len(closed),
            'open': sum(1 for r in rows if r.get('closed_at') is None),
            'net_pnl': (round(sum(_pnl(r) for r in closed), 2)
                        if closed else None),
            'wins': len(wins), 'losses': len(closed) - len(wins),
            'win_rate': _rate(len(wins), len(closed)),
            'return_on_margin': (round(sum(_pnl(r) for r, _m in based)
                                       / used * 100.0, 4) if used else None),
            'margin_trades': len(based)}


def drawdown(positions, capital=0.0):
    """The equity curve over closed trades, oldest first: its peak, its
    worst fall from a peak, and how far below the peak it is now.

    And the DEEPEST OPEN DRAWDOWN: the same curve, but each trade taken
    at its worst point while it was still open (its MAE, `trough_pnl`)
    rather than where it closed - the low the account actually went
    through. A trade that dipped to -$233 and closed at -$91 was a $233
    fall, not a $91 one. Each trade is counted from the closed P&L
    before it; trades open at the same time are counted one at a time,
    so it is the deepest any ONE trade took the account. Against
    `capital` (the capital managed) as a %, where it is set."""
    closed = sorted((r for r in positions or ()
                     if r.get('closed_at') is not None
                     and _pnl(r) is not None),
                    key=lambda r: r['closed_at'])
    if not closed:
        return {'trades': 0, 'max': None, 'max_pct': None, 'current': None,
                'peak_equity': None, 'worst_trade': None, 'best_trade': None,
                'max_pct_capital': None, 'open_max': None,
                'open_max_pct_capital': None, 'open_max_trade': None}
    peak = running = worst = 0.0
    deepest, deepest_row = None, None
    for row in closed:
        trough = row.get('trough_pnl')
        if trough is not None and float(trough) < 0:
            fall = peak - (running + float(trough))
            if deepest is None or fall > deepest:
                deepest, deepest_row = fall, row
        running += _pnl(row)
        peak = max(peak, running)
        worst = max(worst, peak - running)
    current = max(0.0, peak - running)
    capital = float(capital or 0.0)

    def on_capital(money):
        return (round(100.0 * money / capital, 2)
                if capital > 0 and money is not None else None)
    deepest = None if deepest is None else round(max(deepest, worst), 2)
    return {'trades': len(closed), 'max': round(worst, 2),
            'max_pct_capital': on_capital(worst),
            'open_max': deepest,
            'open_max_pct_capital': on_capital(deepest),
            'open_max_trade': None if deepest_row is None else {
                'position_id': deepest_row.get('position_id'),
                'pair_key': deepest_row.get('pair_key'),
                'side': deepest_row.get('side'),
                'closed_at': deepest_row.get('closed_at'),
                'trough_pnl': round(float(deepest_row['trough_pnl']), 2),
                'pnl': round(_pnl(deepest_row), 2)},
            'max_pct': (round(100.0 * worst / peak, 1) if peak else None),
            'current': round(current, 2), 'peak_equity': round(peak, 2),
            'equity': round(running, 2),
            'worst_trade': round(min(_pnl(r) for r in closed), 2),
            'best_trade': round(max(_pnl(r) for r in closed), 2)}


def _num(value, places=4):
    """A spread price as the screen prints it, or None.

    Trailing zeros are trimmed back to two decimals: an oil spread is
    quoted in cents and `71.4000` reads as four digits of precision
    this system does not have, while an FX spread genuinely needs them.
    """
    if value is None:
        return None
    try:
        text = f'{float(value):,.{places}f}'
    except (TypeError, ValueError):
        return None
    if '.' not in text:
        return text
    whole, _, decimals = text.partition('.')
    decimals = decimals.rstrip('0')
    while len(decimals) < 2:
        decimals += '0'
    return f'{whole}.{decimals}'


def _lots(leg):
    """One leg's volume, or None. `leg` is the stored JSON dict."""
    if not isinstance(leg, dict):
        return None
    volume = leg.get('volume')
    return None if volume is None else float(volume)


#: The exit reasons the Algo itself signals, and which level each one
#: was measured against. Anything else - a cutoff, a kill, a close by
#: hand, a force-clear - is not a level being touched and is left in
#: its own words.
_LEVEL_OF_EXIT = (('stop loss', 'sl'), ('profit target', 'tp'))


def exit_columns(row):
    """WHY this trade ended, as COLUMNS rather than a sentence.

    'Algo: stop loss' on its own does not say what the stop was, how it
    was arrived at, or how far past it the close went - which is the
    difference between a stop that was hit and a stop that was set in
    the wrong place. These were written as one prose line under each
    row first; a journal is a table, and numbers that matter belong in
    columns where they line up down the page and can be compared at a
    glance.

    The levels are the ones the position was last judged against. A
    trade closed before they were kept has none and says so, rather
    than guessing a level from today's settings.
    """
    levels = row.get('exit_levels') or {}
    reason = (row.get('close_reason') or '').lower()
    side = row.get('side')
    sign = 1.0 if side == 'BUY' else -1.0
    which = None
    for words, name in _LEVEL_OF_EXIT:
        if words in reason:
            which = name
    out = {'break_even': levels.get('break_even'),
           'tp': levels.get('tp'), 'sl': levels.get('sl'),
           # Which level this exit was measured against, so the screen
           # can mark that one cell rather than all three.
           'on_level': which,
           'sized_by': _how_the_level_was_set(which, levels)
           if which else None,
           'level_money': (levels.get('sl_money') if which == 'sl' else
                           levels.get('tp_money') if which == 'tp' else None),
           'gap': None, 'gap_word': None, 'note': None}
    level = levels.get(which) if which else None
    exit_spread = row.get('exit_spread')
    if which and level is None:
        out['note'] = ('the level it was measured against was not '
                       'recorded \u2014 kept from this version on')
    elif which and exit_spread is not None:
        past = sign * (float(exit_spread) - float(level))
        past = past if which == 'tp' else -past
        out['gap'] = round(abs(past), 6)
        out['gap_word'] = 'past' if past >= 0 else 'short of'
    return out


def _how_the_level_was_set(which, levels):
    """The SETTING behind a stop or a target, in its own numbers."""
    mode = levels.get('stop_mode' if which == 'sl' else 'target_mode')
    if mode == 'ATR':
        mult = levels.get('atr_stop_mult' if which == 'sl'
                          else 'atr_target_mult')
        atr = levels.get('entry_atr')
        if mult is not None and atr is not None:
            return f'{mult:g} \u00d7 ATR {_num(atr)}'
        return 'ATR at entry, not measured'
    pct = levels.get('stop_loss_pct' if which == 'sl' else 'tp_pct')
    margin = levels.get('entry_margin')
    if pct is None:
        return None
    said = f'{float(pct):g}% of margin'
    if margin is not None:
        said += f' ({margin:,.2f}/spread)'
    return said


def excursion_row(row):
    """One closed trade: how bad it got, how good it got, and how much
    of its best it kept (utilisation)."""
    pnl = _pnl(row)
    peak = row.get('peak_pnl')
    trough = row.get('trough_pnl')
    mfe = None if peak is None else max(float(peak), 0.0)
    mae = None if trough is None else abs(min(float(trough), 0.0))
    return {'position_id': row.get('position_id'),
            'pair_key': row.get('pair_key'), 'side': row.get('side'),
            'source': row.get('source') or 'MANUAL',
            'closed_at': row.get('closed_at'),
            'exit_reason': row.get('close_reason'),
            # Entry, exit and the size are NOT repeated here: the
            # trade journal below carries them for the same trades, and
            # one page saying the same thing twice is one page nobody
            # reads twice. This table is about the EXTREMES.
            'entry_spread': row.get('entry_spread'),
            'exit_spread': row.get('exit_spread'),
            'lots_a': _lots(row.get('leg_a')),
            'lots_b': _lots(row.get('leg_b')),
            'mae': None if mae is None else round(mae, 2),
            'mfe': None if mfe is None else round(mfe, 2),
            'pnl': None if pnl is None else round(pnl, 2),
            # Only for a winner: "kept -266% of its best" says nothing.
            'utilisation_pct': (round(100.0 * pnl / mfe, 0)
                                if mfe and pnl is not None and pnl > 0
                                else None),
            'peak_min': row.get('peak_min'),
            'trough_min': row.get('trough_min'),
            # The margin BOTH legs tied up at entry: the worst and best
            # points read on it, as the TP % and SL % are set on it.
            'margin': returns(row, pnl)['margin']}


def excursion_rows(positions):
    """Closed trades that carry their extremes, newest first. Trades
    from before the extremes were tracked have none, and are left out
    rather than shown as 0."""
    rows = [excursion_row(r) for r in positions or ()
            if r.get('closed_at') is not None
            and (r.get('peak_pnl') is not None
                 or r.get('trough_pnl') is not None)]
    return sorted(rows, key=lambda r: -(r['closed_at'] or 0))


#: The stops the winners' worst points are tried against, in % of the
#: margin both legs tied up (the base the desk's SL % is set on).
STOP_STUDY_PCTS = (0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.5, 10.0)


def stop_study(positions, capital=0.0, levels=STOP_STUDY_PCTS):
    """WHERE A STOP WOULD HAVE COST LEAST, from the trades themselves.

    Every closed trade with its worst point (MAE) and its margin: how far
    it went against, as a % of its margin and in spread points. Then,
    for each stop level, what it would have done to THESE trades: a
    trade that went that far against would have been stopped there -
    net -(level x its margin) - instead of closing where it did. That
    cuts the winners that dipped that far and caps the losers.

    The stop is assumed filled AT its level and nothing after it is
    changed: a real stop in a spike fills worse, so the savings are a
    best case and the cost of cutting winners is exact.
    """
    capital = float(capital or 0.0)
    trades = []
    for row in positions or ():
        pnl = _pnl(row)
        trough = row.get('trough_pnl')
        margin = returns(row, pnl)['margin'] if pnl is not None else None
        if row.get('closed_at') is None or pnl is None or trough is None \
                or not margin:
            continue
        mae = max(0.0, -float(trough))
        units = row.get('spread_units')
        trades.append({'pnl': pnl, 'margin': float(margin), 'mae': mae,
                       'mae_pct': 100.0 * mae / float(margin),
                       'mae_points': (mae / float(units) if units else None)})
    winners = [t for t in trades if t['pnl'] > 0]
    losers = [t for t in trades if t['pnl'] <= 0]

    def spread_of(values):
        values = sorted(values)
        if not values:
            return None
        return {'median': round(percentile(values, 50), 2),
                'p75': round(percentile(values, 75), 2),
                'p90': round(percentile(values, 90), 2),
                'max': round(values[-1], 2)}
    rows = []
    for level in levels:
        hit = [t for t in trades if t['mae_pct'] >= level]
        change = sum(-level / 100.0 * t['margin'] - t['pnl'] for t in hit)
        rows.append({
            'pct_margin': level,
            'winners_cut': sum(1 for t in hit if t['pnl'] > 0),
            'losers_stopped': sum(1 for t in hit if t['pnl'] <= 0),
            'net_change': round(change, 2),
            'net_change_pct_capital': (round(100.0 * change / capital, 2)
                                       if capital > 0 else None)})
    return {'trades': len(trades), 'winners': len(winners),
            'losers': len(losers),
            'winners_mae_pct': spread_of([t['mae_pct'] for t in winners]),
            'winners_mae_points': spread_of(
                [t['mae_points'] for t in winners
                 if t['mae_points'] is not None]),
            'losers_mae_pct': spread_of([t['mae_pct'] for t in losers]),
            'levels': rows}


def percentile(values, pct):
    """Linear-interpolated percentile of a sorted list, or None."""
    if not values:
        return None
    if len(values) == 1:
        return float(values[0])
    rank = (len(values) - 1) * pct / 100.0
    low = int(math.floor(rank))
    high = min(low + 1, len(values) - 1)
    return float(values[low] + (values[high] - values[low]) * (rank - low))


def calibration(positions):
    """Where closed trades peaked: the distribution of their best net
    P&L, a take-profit near its 65th percentile ("about two in three
    trades got at least this far"), and a max-hold at the median minute
    the WINNERS peaked."""
    closed = [r for r in positions or () if r.get('closed_at') is not None
              and r.get('peak_pnl') is not None]
    peaks = sorted(float(r['peak_pnl']) for r in closed)
    winners = [r for r in closed if (_pnl(r) or 0) > 0]
    win_minutes = sorted(float(r['peak_min']) for r in winners
                         if r.get('peak_min') is not None)

    def at(pct):
        value = percentile(peaks, pct)
        return None if value is None else round(value, 2)
    hold = percentile(win_minutes, 50)
    return {'n': len(closed), 'winners': len(winners),
            'peak_pctile': {str(p): at(p) for p in (50, 70, 90)},
            'suggested_take': at(65),
            'suggested_max_hold_min': (None if hold is None
                                       else round(hold, 1))}


def journal(positions, entry_z=None, exit_z=None, capital=0.0):
    """Every closed round trip, newest first, with a running total in
    the order they closed. `entry_z` / `exit_z` map position id to the
    Algo's z at that end (manual trades have none)."""
    entry_z = entry_z or {}
    exit_z = exit_z or {}
    closed = sorted((r for r in positions or ()
                     if r.get('closed_at') is not None),
                    key=lambda r: r['closed_at'])
    # None, not 0.0, until something has actually been priced - the
    # same rule the rest of this file follows. A first trade whose P&L
    # could not be read used to print a running total of $0.00, which
    # reads as 'it broke even' rather than as 'nobody measured it'.
    running = None
    out = []
    for row in closed:
        pnl = _pnl(row)
        if pnl is not None:
            running = pnl + (running or 0.0)
        legs = {}
        for leg in ('a', 'b'):
            fill = row.get('leg_' + leg) or {}
            legs[leg] = {'side': fill.get('side'),
                         'volume': fill.get('volume'),
                         'entry': fill.get('price'),
                         'exit': fill.get('exit_price'),
                         'symbol': fill.get('symbol')}
        opened = row.get('opened_at')
        gross = _gross(row)
        based = returns(row, pnl)
        out.append({
            'position_id': row.get('position_id'),
            'pair_key': row.get('pair_key'), 'side': row.get('side'),
            'quantity': row.get('quantity'),
            'source': row.get('source') or 'MANUAL',
            'opened_at': opened, 'closed_at': row.get('closed_at'),
            'held_sec': (None if opened is None
                         else row['closed_at'] - opened),
            'entry_spread': row.get('entry_spread'),
            'exit_spread': row.get('exit_spread'),
            'entry_z': entry_z.get(row.get('position_id')),
            'exit_z': exit_z.get(row.get('position_id')),
            'leg_a': legs['a'], 'leg_b': legs['b'],
            'exit_reason': row.get('close_reason'),
            # ...and the NUMBERS behind that reason, as their own
            # columns: the three levels, which one it came off on, the
            # setting that put it there, and how far past it the close
            # went. 'Algo: stop loss' alone cannot tell a stop that was
            # hit from a stop that was in the wrong place.
            'exit': exit_columns(row),
            'pnl': None if pnl is None else round(pnl, 2),
            **based,
            **on_capital(pnl, based['margin'], based['notional'], capital),
            # The spread's move times k, before commission; the fees
            # are what lies between that and the net. Either is None
            # when a side of it was not measured.
            'gross_pnl': None if gross is None else round(gross, 2),
            'fees': (None if gross is None or pnl is None
                     else round(gross - pnl, 2)),
            'cum_pnl': None if running is None else round(running, 2)})
    out.reverse()
    return out


def trade_numbers(positions):
    """TRADE NO: every closed trade on the desk's record, numbered in the
    order it closed - #1 the first ever. Taken over the WHOLE record, so a
    trade keeps its number whatever window or ladder the tab is showing.
    {position id: number}."""
    closed = sorted((r for r in positions or ()
                     if r.get('closed_at') is not None),
                    key=lambda r: (r['closed_at'], str(r.get('position_id'))))
    return {r.get('position_id'): i for i, r in enumerate(closed, 1)}


def number_journal(journal, numbers):
    """Each journal row's Trade no, from `trade_numbers`."""
    for row in journal or ():
        row['trade_no'] = numbers.get(row.get('position_id'))
    return journal


def number_trades(body, numbers):
    """The same Trade no on every table of trades: the journal and the
    worst / best points."""
    for key in ('journal', 'excursion'):
        number_journal(body.get(key), numbers)
    return body


def _cost(values):
    """MT5 books a charge as a NEGATIVE amount on the deal; a cost here
    is positive. None when no deal carried the field at all."""
    seen = [float(v) for v in values if v is not None]
    # `+ 0.0`: a charge of nothing is 0.00, never '-0.00'.
    return None if not seen else -sum(seen) + 0.0


def attach_costs(journal, positions, fills):
    """WHAT EACH ROUND TRIP COST, beside its P&L - for MT5, where there
    is no maker / taker: the BID-ASK the trade paid, and the commission,
    swap and any fee MT5 itself booked on the trade's deals.

    - Bid-ask: the round turn of both legs' bid-ask frozen when the
      position was first priced (`entry_width`), times its k
      (`spread_units`, the whole size). It is ALREADY INSIDE the gross
      P&L - the fills were at the bid and the offer - so it is shown as
      what the market took, never subtracted again. None for a trade
      priced before it was recorded.
    - Commission, swap, fee: summed over the deals whose position ticket
      is one of the trade's legs' tickets, each deal counted once. A
      trade whose deals are not in the journal keeps the desk's own
      commission estimate (gross less net), said as one ('estimate'),
      and its swap is unmeasured - never 0.

    Then the totals over the window. Returns the tally."""
    by_ticket = {}
    for f in fills or ():
        ticket = f.get('position_ticket')
        if ticket not in (None, ''):
            by_ticket.setdefault(str(ticket), []).append(f)
    of = {p.get('position_id'): p for p in positions or ()}
    tally = {'bid_ask': 0.0, 'bid_ask_trades': 0, 'commission': 0.0,
             'swap': 0.0, 'fee': 0.0, 'measured': 0, 'estimated': 0,
             'trades': 0, 'deals': 0, 'gross': 0.0, 'costs_on_gross': 0.0,
             'gross_trades': 0}
    for row in journal or ():
        position = of.get(row.get('position_id')) or {}
        width = position.get('entry_width')
        units = position.get('spread_units')
        row['bid_ask_points'] = None if width is None else float(width)
        row['bid_ask'] = (None if width is None or not units
                          else round(float(width) * float(units), 2))
        seen, deals = set(), []
        for leg in ('a', 'b'):
            for t in ((position.get('leg_' + leg) or {})
                      .get('position_tickets') or ()):
                for f in by_ticket.get(str(t), ()):
                    key = (f.get('account'), f.get('deal_id'))
                    if key not in seen:
                        seen.add(key)
                        deals.append(f)
        row['deals'] = len(deals)
        if deals:
            commission = _cost(f.get('commission') for f in deals)
            row['commission'] = round(commission or 0.0, 2)
            swap = _cost(f.get('swap') for f in deals)
            row['swap'] = None if swap is None else round(swap, 2)
            fee = _cost(f.get('fee') for f in deals)
            row['fee'] = None if fee is None else round(fee, 2)
            row['costs_source'] = 'MT5'
        else:
            row['commission'] = row.get('fees')
            row['swap'] = row['fee'] = None
            row['costs_source'] = (None if row['commission'] is None
                                   else 'estimate')
        charges = [row['commission'], row['swap'], row['fee']]
        row['charges'] = (None if row['commission'] is None else
                          round(sum(c for c in charges if c is not None), 2))
        row['round_trip'] = (None if row['bid_ask'] is None
                             or row['charges'] is None
                             else round(row['bid_ask'] + row['charges'], 2))
        # COSTS AS A SHARE OF THE GROSS: what the charges MT5 booked
        # (commission, swap, fee) took out of what the spread move made.
        # Only for a move that made money - a share of a loss says
        # nothing - and only where both were measured. The bid-ask is
        # not in it: it is already inside the gross.
        gross = row.get('gross_pnl')
        row['costs_pct_gross'] = (
            round(100.0 * row['charges'] / gross, 2)
            if row['charges'] is not None and gross and gross > 0
            else None)
        if row['charges'] is not None and gross is not None:
            tally['gross'] += gross
            tally['costs_on_gross'] += row['charges']
            tally['gross_trades'] += 1
        if row['bid_ask'] is not None:
            tally['bid_ask'] += row['bid_ask']
            tally['bid_ask_trades'] += 1
        if row['costs_source'] is not None:
            tally['trades'] += 1
            tally['commission'] += row['commission']
            if row['costs_source'] == 'MT5':
                tally['measured'] += 1
                tally['deals'] += len(deals)
                tally['swap'] += row['swap'] or 0.0
                tally['fee'] += row['fee'] or 0.0
            else:
                tally['estimated'] += 1
    for key in ('bid_ask', 'commission', 'swap', 'fee'):
        tally[key] = round(tally[key], 2)
    tally['charges'] = round(tally['commission'] + tally['swap'] +
                             tally['fee'], 2)
    tally['round_trip'] = round(tally['bid_ask'] + tally['charges'], 2)
    # Over the window: every measured trade's charges over their summed
    # gross - None (a dash) when nothing was measured or the moves lost
    # in all, never a negative share.
    gross = tally['gross']
    tally['gross'] = (round(gross, 2) if tally['gross_trades'] else None)
    tally['costs_pct_gross'] = (
        round(100.0 * tally.pop('costs_on_gross') / gross, 2)
        if tally['gross_trades'] and gross > 0 else None)
    tally.pop('costs_on_gross', None)
    return tally

def algo_z(events):
    """(entry_z, exit_z) by position id, from the Algo's own audit trail.

    An EXIT signal names its position. An ENTER signal does not — the
    position has no id until it fills — so its z is matched to the
    position the next `algo_order` ENTER for the same ladder names,
    within a minute.
    """
    entry, exit_ = {}, {}
    ordered = sorted(events or (), key=lambda e: e.get('at') or 0)
    pending = {}
    for event in ordered:
        detail = event.get('detail') or {}
        pair = event.get('pair_key')
        if event.get('kind') == 'algo_signal':
            if detail.get('action') == 'ENTER':
                pending[pair] = (event.get('at') or 0, detail.get('z'))
            elif detail.get('action') == 'EXIT' and detail.get('position_id'):
                exit_.setdefault(detail['position_id'], detail.get('z'))
        elif event.get('kind') == 'algo_order' and \
                detail.get('action') == 'ENTER' and detail.get('ok') and \
                detail.get('position_id') and pair in pending:
            at, z = pending.pop(pair)
            if (event.get('at') or 0) - at <= 60.0:
                entry[detail['position_id']] = z
    return entry, exit_


def report(positions, events=(), shadows=(), excursions=None, now=0.0,
           capital=0.0, start_equity=None, period_start=None):
    """Everything the tab shows, from what is recorded. `capital`: what
    the trader manages (CAPITAL_MANAGED), 0 when not set. `start_equity`:
    the equity when the period began, which the time-weighted return is
    chained from (the capital when not given); `period_start`: when the
    period began, so its quiet first days count as days."""
    positions = list(positions or ())
    entry_z, exit_z = algo_z(events)
    trips = journal(positions, entry_z, exit_z, capital)
    base = start_equity if start_equity else capital
    return {'summary': summary(positions, capital),
            'risk': risk_ratios(trips),
            'performance': performance(trips, base, now or None,
                                       period_start),
            'who': who_split(trips),
            'period_start': period_start, 'start_equity': base or None,
            'drawdown': drawdown(positions, capital),
            'stop_study': stop_study(positions, capital),
            'excursion': excursion_rows(positions),
            'calibration': calibration(positions),
            'shadow': shadow_summary(shadows),
            'z_excursions': {key: excursions_view(data, now)
                             for key, data in (excursions or {}).items()},
            'journal': trips}


# -- the statistics an allocator reads (from Stat_Arb_W3) ---------------------

def _ratios(returns, scale=1.0):
    """(Sharpe, Sortino) of a list of returns: the mean over the
    standard deviation, and over the DOWNSIDE deviation (the losses
    only, against zero), times `scale`. None where there are too few or
    no spread."""
    n = len(returns)
    if n < 2:
        return None, None
    mean = sum(returns) / n
    var = sum((r - mean) ** 2 for r in returns) / (n - 1)
    down = (sum(min(r, 0.0) ** 2 for r in returns) / n) ** 0.5
    sharpe = mean / var ** 0.5 * scale if var > 0 else None
    sortino = mean / down * scale if down > 0 else None
    return (None if sharpe is None else round(sharpe, 2),
            None if sortino is None else round(sortino, 2))


def risk_ratios(trips):
    """SHARPE AND SORTINO PER TRADE, on margin: each trade's net over
    the margin it tied up, not annualised - the like-for-like reading
    across ladders and sizes. Risk-free 0; None with fewer than two."""
    on_margin = [t['pct_margin'] / 100.0 for t in trips or ()
                 if t.get('pnl') is not None
                 and t.get('pct_margin') is not None]
    out = {'trades': len(on_margin), 'trade_sharpe': None,
           'trade_sortino': None, 'avg_on_margin': None}
    if on_margin:
        out['avg_on_margin'] = round(100.0 * sum(on_margin) /
                                     len(on_margin), 3)
        out['trade_sharpe'], out['trade_sortino'] = _ratios(on_margin)
    return out


def _median(values):
    values = sorted(v for v in values if v is not None)
    n = len(values)
    if not n:
        return None
    mid = n // 2
    return values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2.0


def daily_returns(trips, start_equity, first_day=None, last_day=None,
                  gross=False):
    """[(UTC day, P&L, return)] from the first day to the last, each
    day's closed net over the EQUITY at the start of that day (the
    starting equity plus everything closed before it) - the returns a
    time-weighted return is chained from. A day with no trade is a
    return of 0: the capital was still there. `gross`: the day's result
    before commission and swap, on the same equity (which still moves by
    the net).

    MT5's deposits and withdrawals are not on this desk's record, so a
    transfer is not taken out: the equity runs from `start_equity` on
    the trades alone."""
    closed = [t for t in trips or () if t.get('pnl') is not None
              and t.get('closed_at') is not None]
    if not closed or not start_equity or start_equity <= 0:
        return []
    by_day, made = {}, {}
    for t in closed:
        day = int(t['closed_at'] // 86400)
        made[day] = made.get(day, 0.0) + t['pnl']
        value = t.get('gross_pnl') if gross else t['pnl']
        by_day[day] = by_day.get(day, 0.0) + float(value or 0.0)
    first = min(made) if first_day is None else min(first_day, min(made))
    last = max(made) if last_day is None else max(last_day, max(made))
    equity, out = float(start_equity), []
    for day in range(first, last + 1):
        pnl = by_day.get(day, 0.0)
        out.append((day, pnl, pnl / equity if equity > 0 else 0.0))
        equity += made.get(day, 0.0)
    return out


def sharpe_annual(returns, per_year=365.0):
    """(Sharpe, Sortino, standard error of the Sharpe), annualised from
    daily returns, risk-free 0. Calendar days, weekends included at a
    return of 0, so the scale is sqrt(365) - the same reading as 252
    trading days with the quiet days left out. The standard error is
    Lo's (2002): sqrt((1 + SR^2 / 2) / n) per day, annualised - with a
    few weeks of days it is as large as the Sharpe itself."""
    n = len(returns)
    sharpe, sortino = _ratios(returns, math.sqrt(per_year))
    if sharpe is None:
        return None, sortino, None
    daily = sharpe / math.sqrt(per_year)
    se = math.sqrt((1.0 + daily * daily / 2.0) / n) * math.sqrt(per_year)
    return sharpe, sortino, round(se, 2)


#: Days in an average month (365.25 / 12).
MONTH_DAYS = 30.4375


def scaled_returns(return_pct, days):
    """(monthly %, annualised %) from a return over `days`, compounded:
    (1 + r) ** (30.44 / days) - 1 and (1 + r) ** (365 / days) - 1. A
    PROJECTION of the period's pace, not a forecast; None under a day."""
    if return_pct is None or not days or days < 1:
        return None, None
    growth = 1.0 + return_pct / 100.0
    if growth <= 0:
        return -100.0, -100.0
    try:
        return (round((growth ** (MONTH_DAYS / days) - 1.0) * 100.0, 2),
                round((growth ** (365.0 / days) - 1.0) * 100.0, 2))
    except OverflowError:
        return (round((growth ** (MONTH_DAYS / days) - 1.0) * 100.0, 2),
                float('inf'))


def performance(trips, start_equity, now=None, period_start=None):
    """THE STATISTICS AN ALLOCATOR READS, on the trades given:

    - RETURNS, TIME-WEIGHTED: each day's net over the equity at the
      start of that day, chained. Annualised only over a year (a
      part-year return is never annualised); under it, the pace
      compounded to a month and a year, said as a projection.
    - RISK: volatility and Sharpe / Sortino from those daily returns,
      annualised, risk-free 0, with the Sharpe's standard error; the
      deepest fall of the equity from a peak, trade by trade, as a % of
      that peak; best and worst day; the share of trading days that
      made money.
    - TRADES: win rate, profit factor, expectancy and the MEDIAN trade,
      the payoff ratio, and the return on margin WEIGHTED by the margin
      each trade used.

    Without a starting equity (no capital set, no balance read) the
    returns and the ratios on them are None - unmeasured, not zero."""
    closed = sorted((t for t in trips or () if t.get('pnl') is not None
                     and t.get('closed_at') is not None),
                    key=lambda t: t['closed_at'])
    out = {'trades': len(closed), 'start_equity': start_equity or None}
    if not closed:
        return out
    first_day = int(period_start // 86400) if period_start else None
    last_day = int(now // 86400) if now else None
    days = daily_returns(closed, start_equity, first_day, last_day)
    rets = [r for _d, _p, r in days]
    if rets:
        growth = 1.0
        for r in rets:
            growth *= 1.0 + r
        out['days'] = len(rets)
        out['twr'] = round((growth - 1.0) * 100.0, 3)
        gross_days = daily_returns(closed, start_equity, first_day,
                                   last_day, gross=True)
        gross_growth = 1.0
        for _d, _p, r in gross_days:
            gross_growth *= 1.0 + r
        # Only where every trade's gross was measured: a missing one
        # would be read as a gross of 0.
        out['twr_gross'] = (round((gross_growth - 1.0) * 100.0, 3)
                            if all(t.get('gross_pnl') is not None
                                   for t in closed) else None)
        out['daily'] = [(d, round(p, 2), r) for d, p, r in days]
        out['annualised'] = (round((growth ** (365.0 / len(rets)) - 1.0)
                                   * 100.0, 2) if len(rets) >= 365
                             else None)
        out['monthly'], out['annual_pace'] = scaled_returns(
            (growth - 1.0) * 100.0, len(rets))
        if out['annual_pace'] == float('inf'):
            out['annual_pace'] = 1e12
        if len(rets) >= 2:
            mean = sum(rets) / len(rets)
            var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
            out['volatility'] = round(math.sqrt(var) * math.sqrt(365.0)
                                      * 100.0, 2)
        out['sharpe'], out['sortino'], out['sharpe_se'] = \
            sharpe_annual(rets)
        traded = [p for _d, p, _r in days if p]
        out['traded_days'] = len(traded)
        out['positive_days'] = (round(100.0 * sum(1 for p in traded
                                                  if p > 0) / len(traded), 1)
                                if traded else None)
        out['best_day'] = round(max(rets) * 100.0, 3)
        out['worst_day'] = round(min(rets) * 100.0, 3)
        out['end_equity'] = round(start_equity + sum(
            t['pnl'] for t in closed), 2)
        # Max drawdown on the EQUITY, trade by trade, as a % of its peak.
        equity = peak = float(start_equity)
        worst = 0.0
        for t in closed:
            equity += t['pnl']
            peak = max(peak, equity)
            worst = max(worst, (peak - equity) / peak if peak > 0 else 0.0)
        out['max_dd_pct'] = round(worst * 100.0, 3)
        out['return_over_dd'] = (round(out['twr'] / (worst * 100.0), 2)
                                 if worst > 0 else None)
    pnls = [t['pnl'] for t in closed]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    out['win_rate'] = round(100.0 * len(wins) / len(pnls), 1)
    out['profit_factor'] = (round(sum(wins) / -sum(losses), 2)
                            if losses and sum(losses) < 0 else None)
    out['expectancy'] = round(sum(pnls) / len(pnls), 2)
    out['median_trade'] = round(_median(pnls), 2)
    out['payoff'] = (round((sum(wins) / len(wins)) /
                           -(sum(losses) / len(losses)), 2)
                     if wins and losses and sum(losses) < 0 else None)
    based = [t for t in closed if t.get('margin')]
    used = sum(float(t['margin']) for t in based)
    out['margin_weighted'] = (round(sum(t['pnl'] for t in based) / used
                                    * 100.0, 3) if used else None)
    out['median_on_margin'] = (None if not based else round(_median(
        [t.get('pct_margin') for t in based]), 3))
    out['median_held'] = _median(t.get('held_sec') for t in closed
                                 if t.get('held_sec'))
    return out


def who_split(trips):
    """THE ALGO AGAINST THE TRADER: the closed trades split by who put
    them on - trades, won, net, gross, the commission and swap between
    them, and the return on the margin each side used. Each side is its
    own book. A side with no measured trade reads None, not 0."""
    out = {}
    for source in ('ALGO', 'MANUAL'):
        rows = [t for t in trips or ()
                if (t.get('source') or 'MANUAL') == source]
        priced = [t for t in rows if t.get('pnl') is not None]
        based = [t for t in priced if t.get('margin')]
        used = sum(float(t['margin']) for t in based)
        grosses = [t['gross_pnl'] for t in priced
                   if t.get('gross_pnl') is not None]
        out[source] = {
            'count': len(rows), 'closed': len(priced),
            'won': sum(1 for t in priced if t['pnl'] > 0),
            'win_rate': _rate(sum(1 for t in priced if t['pnl'] > 0),
                              len(priced)),
            'net': (round(sum(t['pnl'] for t in priced), 2)
                    if priced else None),
            'gross': round(sum(grosses), 2) if grosses else None,
            'on_margin': (round(sum(t['pnl'] for t in based) / used
                                * 100.0, 3) if used else None),
            'median_trade': (None if not priced else
                             round(_median(t['pnl'] for t in priced), 2))}
    return out


#: The windows the volume is counted over: the broker's own TODAY, and
#: the last 7 and 30 days rolling.
NOTIONAL_PERIODS = (('today', 'Today'), ('7d', 'Last 7 days'),
                    ('30d', 'Last 30 days'))


def contract_sizes(pairs=None, positions=()):
    """{(account, symbol): contract size} - what one LOT is, per leg.

    The ladders' own sizes first (MT5's, or the trader's override, as
    the engine publishes them); then the size frozen on each recorded
    position's legs, so a ladder deleted since still prices its fills.
    """
    sizes = {}
    for row in positions or ():
        for leg in (row.get('leg_a'), row.get('leg_b')):
            leg = leg or {}
            size = leg.get('contract_size')
            if size and leg.get('account') and leg.get('symbol'):
                sizes[(leg['account'], leg['symbol'])] = float(size)
    for pair in (pairs or {}).values():
        for side in ('a', 'b'):
            size = pair.get(f'contract_size_{side}')
            account, symbol = pair.get(f'account_{side}'), \
                pair.get(f'symbol_{side}')
            if size and account and symbol:
                sizes[(account, symbol)] = float(size)
    return sizes


def notional_traded(fills, sizes, now, date=None, date_ms=None):
    """Notional volume traded - lots x contract size x price, per deal -
    today, over the last 7 days and over the last 30, and over a picked
    range of the broker's days (`date` its label): per ladder, per
    account, and in all, from the BROKER's own deals.

    Each deal is placed in time on the broker's stamp less that
    broker's offset from UTC; "today" and a picked date are the broker's
    own days, as its terminal shows them. A deal whose contract size is
    not known is COUNTED, not priced: unmeasured is not zero, and the
    screen says how many there were rather than leaving them out of a
    total.

    `date_ms` is the picked range, (start, end) with the end exclusive,
    on the broker's clock as its stamps are written (the caller reads it
    off the two picked days).
    """
    offset = None
    for fill in fills:
        if fill.get('server_offset_s') is not None:
            offset = float(fill['server_offset_s'])
            break
    offset = offset or 0.0
    broker_now = now + offset
    day_start = broker_now - broker_now % 86400.0 - offset
    since = {'today': day_start, '7d': now - 7 * 86400.0,
             '30d': now - 30 * 86400.0}
    periods = list(NOTIONAL_PERIODS)
    if date:
        periods.append(('date', date))

    def in_period(period, at, stamp):
        if period == 'date':
            return date_ms is not None and \
                date_ms[0] <= stamp < date_ms[1]
        return at >= since[period]

    def cell():
        # `open` / `close`: the same, the deals that OPENED a position
        # apart from those that CLOSED one (MT5's own DEAL_ENTRY_IN /
        # OUT) - 1 lot bought and sold to close is 2 lots traded.
        return {'notional': 0.0, 'lots': 0.0, 'fills': 0, 'unpriced': 0,
                'a': 0.0, 'b': 0.0,
                'open': {'notional': 0.0, 'lots': 0.0, 'fills': 0,
                         'unpriced': 0},
                'close': {'notional': 0.0, 'lots': 0.0, 'fills': 0,
                          'unpriced': 0}}

    def cells():
        return {k: cell() for k, _ in periods}

    by_pair, by_account, total = {}, {}, cells()
    for fill in fills:
        stamp = fill.get('broker_time_ms')
        if stamp is None:
            continue
        at = stamp / 1000.0 - float(fill.get('server_offset_s') or 0)
        volume = abs(float(fill.get('volume') or 0.0))
        price = fill.get('price')
        size = sizes.get((fill.get('account'), fill.get('symbol')))
        notional = (volume * size * abs(float(price))
                    if size and price is not None else None)
        pair = by_pair.setdefault(fill.get('pair_key') or '(no ladder)',
                                  cells())
        account = by_account.setdefault(fill.get('account') or '?', cells())
        leg = (fill.get('leg') or '').lower()
        end = 'close' if str(fill.get('entry') or '').lower() in (
            'close', 'out', 'out_by') else 'open'
        for period, _label in periods:
            if not in_period(period, at, stamp):
                continue
            for target in (pair[period], account[period], total[period]):
                target['fills'] += 1
                target['lots'] += volume
                side = target[end]
                side['fills'] += 1
                side['lots'] += volume
                if notional is None:
                    target['unpriced'] += 1
                    side['unpriced'] += 1
                    continue
                side['notional'] += notional
                target['notional'] += notional
                if leg in ('a', 'b'):
                    target[leg] += notional
    groups = list(by_pair.values()) + list(by_account.values()) + [total]
    for group in groups:
        for c in group.values():
            for name in ('notional', 'lots', 'a', 'b'):
                c[name] = round(c[name], 2)
            for side in (c['open'], c['close']):
                side['notional'] = round(side['notional'], 2)
                side['lots'] = round(side['lots'], 4)

    def listed(rows, key):
        return [dict(c, **{key: name}) for name, c in sorted(rows.items())
                if any(c[p]['fills'] for p, _ in periods)]

    return {'periods': [{'key': k, 'label': label} for k, label in periods],
            'date': date,
            'rows': listed(by_pair, 'pair_key'),
            'accounts': listed(by_account, 'account'),
            'total': total}
