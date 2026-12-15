"""The calm-market filter.

A pair that has re-rated on news is not mean-reverting, and the Algo's
band, fitted to the last hours, keeps fading it. The calm filter holds
back NEW entries, on either side, while the two legs' price ratio has
moved `calm_pct` % or more over the last `calm_days` days. Measured off
MT5's 1-hour bars of both legs (moved to the mid, each placed by its own
broker's clock); unmeasured blocks, as every filter does.

Every test that shows it holding an entry back has a CONTROL beside it.
"""

import math

from mt5trader import algo, backtest
from mt5trader.algodesk import CALM_BAR_MIN, calm_move, judge_filters
from mt5trader.coordinator import Coordinator

from test_algo_warmup import engine, stretch
from test_algo_desk import give_history

HOUR = 3600.0


def bars(prices, start=1_000_000 * HOUR, spread=0, point=0.01):
    """Hourly bars, oldest first, as `broker.rates` gives them."""
    return [{'time': start + i * HOUR, 'close': p, 'spread': spread,
             'point': point} for i, p in enumerate(prices)]


def week(a_then, a_now, b_then, b_now, hours=7 * 24 + 4):
    """Two legs moving in a straight line from `then` to `now`."""
    def line(x0, x1):
        return [x0 + (x1 - x0) * i / (hours - 1) for i in range(hours)]
    return bars(line(a_then, a_now)), bars(line(b_then, b_now))


# -- the measurement ------------------------------------------------------------


def test_the_move_is_the_log_change_of_the_ratio_over_the_days():
    a, b = week(100.0, 100.0, 50.0, 49.0)          # B fell 2 %: A/B rose
    reading = calm_move(a, b, 7)
    hours = 7 * 24 + 4
    then_b = 50.0 + (49.0 - 50.0) * 3 / (hours - 1)  # the bar 7 days back
    want = 100 * math.log((100 / 49.0) / (100 / then_b))
    assert abs(reading['moved_pct'] - want) < 1e-9
    assert reading['now_at'] - reading['then_at'] == 7 * 86400


def test_up_and_down_are_the_same_size():
    up = calm_move(*week(100, 103, 50, 50), 7)['moved_pct']
    down = calm_move(*week(103, 100, 50, 50), 7)['moved_pct']
    assert up > 0 > down


def test_the_bid_priced_bar_is_moved_to_the_mid():
    """MT5 prices a bar on the BID; the ratio is of the mids. A leg
    whose recorded spread widened is not a leg that moved."""
    a, b = week(100.0, 100.0, 50.0, 50.0)
    flat = calm_move(a, b, 7)['moved_pct']
    assert abs(flat) < 1e-12
    # The last bar of A carries a 20-point spread: its mid is 0.10 up.
    a[-1]['spread'] = 20
    moved = calm_move(a, b, 7)['moved_pct']
    assert abs(moved - 100 * math.log(100.10 / 100.0)) < 1e-9


def test_history_short_of_the_lookback_is_not_measured():
    a, b = week(100, 101, 50, 50, hours=5 * 24)
    assert calm_move(a, b, 7) is None
    assert calm_move([], [], 7) is None
    assert calm_move(None, None, 7) is None     # MT5 would not answer


def test_an_unmeasured_clock_is_not_guessed():
    a, b = week(100, 101, 50, 50)
    assert calm_move(a, b, 7, None, 0.0) is None


def test_each_leg_is_placed_by_its_own_clock():
    """Leg A's broker runs 2 h ahead: its bars line up with B's once
    moved back to UTC."""
    a, b = week(100, 100, 50, 49)
    shifted = [dict(x, time=x['time'] + 2 * HOUR) for x in a]
    assert abs(calm_move(shifted, b, 7, 2 * HOUR, 0.0)['moved_pct']
               - calm_move(a, b, 7)['moved_pct']) < 1e-9


# -- the filter -----------------------------------------------------------------


PARAMS = algo.clean_params({'calm_on': True, 'calm_pct': 2.0,
                            'calm_days': 7, 'trend_on': False,
                            'edge_on': False, 'regime_on': False})
STATS = {'ready': True, 'mean': None, 'sigma': 0.1}


def test_off_by_default_so_nothing_changes_until_a_trader_turns_it_on():
    assert algo.DEFAULT_PARAMS['calm_on'] is False
    assert algo.DEFAULT_PARAMS['calm_pct'] == 2.0
    assert algo.DEFAULT_PARAMS['calm_days'] == 7.0


def test_a_moving_pair_holds_back_both_sides():
    filters, check = judge_filters(PARAMS, None, STATS, [], {},
                                   {'moved_pct': -2.4})
    assert filters['calm']['state'] == 'MOVING'
    assert 'calm filter' in check('SELL', 1.6)
    assert 'calm filter' in check('BUY', -1.6)
    assert '-2.4%' in check('SELL', 1.6)


def test_the_CONTROL_a_calm_pair_is_let_through():
    filters, check = judge_filters(PARAMS, None, STATS, [], {},
                                   {'moved_pct': 1.2})
    assert filters['calm']['state'] == 'CALM'
    assert check('SELL', 1.6) is None and check('BUY', -1.6) is None


def test_unmeasured_blocks_with_its_reason():
    filters, check = judge_filters(PARAMS, None, STATS, [], {},
                                   {'moved_pct': None, 'note': 'no leg'})
    assert filters['calm']['state'] is None
    assert filters['calm']['note'] == 'no leg'
    assert 'not measured' in check('SELL', 1.6)
    assert 'no leg' in check('SELL', 1.6)
    _f, check = judge_filters(PARAMS, None, STATS, [], {})
    assert 'not measured' in check('BUY', -1.6)


def test_the_CONTROL_off_it_holds_nothing_back_whatever_the_move():
    off = dict(PARAMS, calm_on=False)
    for reading in ({'moved_pct': 9.0}, None):
        filters, check = judge_filters(off, None, STATS, [], {}, reading)
        assert filters['calm']['on'] is False
        assert check('SELL', 1.6) is None and check('BUY', -1.6) is None


def test_the_settings_are_checked_and_kept_in_range():
    assert algo.check_params({'calm_pct': 0})
    assert algo.check_params({'calm_days': 0})
    assert algo.check_params({'calm_days': 45})
    assert algo.check_params({'calm_on': True, 'calm_pct': 2,
                              'calm_days': 7}) == []
    assert algo.clean_params({'calm_days': 90})['calm_days'] == \
        algo.CALM_DAYS_MAX
    assert algo.clean_params({'calm_pct': -1})['calm_pct'] == 2.0


def test_the_spread_replay_says_it_did_not_replay_the_calm_filter():
    rows = [(i * 900.0, 10.0 + 0.01 * ((i % 7) - 3)) for i in range(200)]
    on = backtest.run(rows, {'calm_on': True}, 0.02, {}, {})
    off = backtest.run(rows, {'calm_on': False}, 0.02, {}, {})
    assert backtest.CALM_CAVEAT in on['caveats']
    assert backtest.CALM_CAVEAT not in off['caveats']
    assert len(on['trades']) == len(off['trades'])


# -- the engine reads the legs, and not on every poll ----------------------------


class _Leg:
    def __init__(self, series):
        self.series = series
        self.calls = []

    def rates(self, symbol, timeframe_min, count):
        self.calls.append((symbol, timeframe_min, count))
        return self.series


class _Pair:
    key = 'P'
    name = 'P'
    account_a, account_b = 'A', 'B'
    symbol_a, symbol_b = 'XAUUSD_', 'GC1226'
    hedge_ratio = 1.0

    def __init__(self, params):
        self.algo_params = params


def _desk(a, b, now):
    desk = Coordinator.__new__(Coordinator)
    desk.config = {'FILTER_HISTORY_SYNC': True}
    desk.legs = {'A': _Leg(a), 'B': _Leg(b)}
    desk.clock = lambda: now[0]
    desk._offset_of = lambda account: 0.0
    return desk


def test_the_engine_reads_hourly_bars_and_keeps_the_reading_a_while():
    a, b = week(100, 100, 50, 48.5)
    now = [1000.0]
    desk = _desk(a, b, now)
    pair = _Pair({'calm_on': True, 'calm_pct': 2, 'calm_days': 7})
    first = desk._calm_gate(pair)
    assert first['moved_pct'] > 2.0 and first['note'] is None
    leg = desk.legs['A']
    assert leg.calls == [('XAUUSD_', CALM_BAR_MIN, 7 * 24 + 8)]
    now[0] += 60
    assert desk._calm_gate(pair) is first           # kept
    assert len(leg.calls) == 1
    now[0] += Coordinator.CALM_REFRESH_SEC
    desk._calm_gate(pair)
    assert len(leg.calls) == 2                      # read again


def test_a_new_lookback_is_read_at_once():
    now = [0.0]
    desk = _desk(*week(100, 100, 50, 48.5), now)
    pair = _Pair({'calm_on': True, 'calm_days': 7})
    desk._calm_gate(pair)
    pair.algo_params = {'calm_on': True, 'calm_days': 5}
    desk._calm_gate(pair)
    assert len(desk.legs['A'].calls) == 2


def test_off_the_engine_fetches_nothing():
    desk = _desk([], [], [0.0])
    assert desk._calm_gate(_Pair({'calm_on': False})) is None
    assert desk.legs['A'].calls == []


def test_a_short_history_is_retried_sooner_and_explained():
    now = [0.0]
    desk = _desk(bars([100] * 10), bars([50] * 10), now)
    pair = _Pair({'calm_on': True})
    reading = desk._calm_gate(pair)
    assert reading['moved_pct'] is None and '7 days' in reading['note']
    now[0] += Coordinator.CALM_RETRY_SEC
    desk._calm_gate(pair)
    assert len(desk.legs['A'].calls) == 2


def test_no_bars_from_the_terminal_is_said_with_the_leg():
    desk = _desk(None, bars([50] * 10), [0.0])
    reading = desk._calm_gate(_Pair({'calm_on': True}))
    assert reading['moved_pct'] is None
    assert 'MT5 returned no 60-minute bars for leg A' in reading['note']


def test_an_unmeasured_broker_clock_is_not_a_guess():
    desk = _desk(*week(100, 100, 50, 48.5), [0.0])
    desk._offset_of = lambda account: None
    reading = desk._calm_gate(_Pair({'calm_on': True}))
    assert reading['moved_pct'] is None and 'clock' in reading['note']


# -- the running Algo -------------------------------------------------------------


def test_the_live_algo_takes_no_entry_while_the_move_is_unmeasured(
        config, pair, legs):
    """The fake terminals hold ten hours of bars: a 7-day move cannot be
    measured, and the stretch that would have been entered is not."""
    config.settings['FILTER_HISTORY_SYNC'] = True
    give_history(legs)
    coordinator, pair, _clock = engine(config, legs, {'calm_on': True})
    body = stretch(coordinator, legs, pair)
    assert coordinator.book.positions(pair.key) == []
    assert 'calm filter' in (body['blocked'] or '')
    assert body['filters']['calm']['on'] is True
    assert body['filters']['calm']['moved_pct'] is None


def test_the_CONTROL_with_the_filter_off_the_same_stretch_is_entered(
        config, pair, legs):
    config.settings['FILTER_HISTORY_SYNC'] = True
    give_history(legs)
    coordinator, pair, _clock = engine(config, legs, {'calm_on': False})
    body = stretch(coordinator, legs, pair)
    assert len(coordinator.book.positions(pair.key)) == 1
    assert body['filters']['calm']['on'] is False
