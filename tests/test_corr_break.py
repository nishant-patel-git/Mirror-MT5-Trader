"""Entries pause when a pair's legs stop moving together - the
correlation of their daily moves over the recent days, against a floor
and against the pair's own normal. Read off MT5's daily bars of both
legs. Each pause with a CONTROL that lets the same entry through; exits
are never held back by it."""

import inspect
import random

import pytest

from mt5trader import algo, algodesk, backtest
from mt5trader.coordinator import Coordinator

from test_algo_warmup import engine, stretch
from test_algo_desk import give_history

DAY = 86400


def daily(n=70, broken_last=0, seed=11):
    """Two legs' daily bars that move together, the last `broken_last`
    days moving independently."""
    rng = random.Random(seed)
    a, b = 4000.0, 4060.0
    bars_a, bars_b = [], []
    for i in range(n):
        common = rng.gauss(0, 20)
        if i >= n - broken_last:
            da, db = rng.gauss(0, 20), rng.gauss(0, 20)
        else:
            da, db = common, common + rng.gauss(0, 3)
        a, b = a + da, b + db
        bars_a.append({'time': (20000 + i) * DAY, 'close': a, 'spread': 0,
                       'point': 0.01})
        bars_b.append({'time': (20000 + i) * DAY, 'close': b, 'spread': 0,
                       'point': 0.01})
    return bars_a, bars_b


def reading_of(bars, recent=15):
    return algodesk.leg_correlation(algodesk.leg_moves(*bars), recent)


def test_the_filter_ships_off_here():
    """The IBKR desk ships it ON. Here it is OFF until a trader turns it
    on: it blocks while unmeasured, and a ladder that has been running
    must not stop entering because a new filter arrived."""
    assert algo.CORR_ON_DEFAULT is False
    assert algo.DEFAULT_PARAMS['corr_on'] is False
    assert algo.DEFAULT_PARAMS['corr_min'] == 0.4
    assert algo.DEFAULT_PARAMS['corr_max_drop'] == 0.3
    assert algo.DEFAULT_PARAMS['corr_recent_days'] == 15


def test_holding_legs_hold_and_a_break_is_said_in_words():
    held = reading_of(daily())
    assert held['long'] > 0.9 and held['recent'] > 0.9
    assert algodesk.corr_break(held, 0.4, 0.3) is None
    broke = reading_of(daily(broken_last=15))
    why = algodesk.corr_break(broke, 0.4, 0.3)
    assert why and "the legs' correlation broke" in why
    assert f"{broke['recent']:.2f} over the last 15 days" in why
    # CONTROL: the floor at -1 and no drop limit - the same reading passes.
    assert algodesk.corr_break(broke, -1.0, 0) is None


def test_a_fall_from_the_pairs_own_normal_pauses_even_above_the_floor():
    reading = {'long': 0.95, 'recent': 0.55, 'recent_days': 15}
    why = algodesk.corr_break(reading, 0.4, 0.3)
    assert why and 'down 0.40, more than 0.3' in why
    # CONTROL: a pair whose normal is 0.75 - the same 0.55 is no break.
    assert algodesk.corr_break(dict(reading, long=0.75), 0.4, 0.3) is None


def test_too_few_days_is_unmeasured_and_pauses():
    few = reading_of(daily(n=12))
    assert few['recent'] is None and 'are needed' in few['note']
    assert 'not measured' in algodesk.corr_break(few, 0.4, 0.3)
    assert 'not measured' in algodesk.corr_break(None, 0.4, 0.3)


def test_each_daily_bar_is_matched_on_its_own_trading_date():
    """Two brokers' D1 bars are stamped at their OWN midnights: matched
    on the date, they meet, whatever each one's offset."""
    a, b = daily()
    shifted = [dict(x, time=x['time'] + 3 * 3600) for x in a]
    assert algodesk.leg_moves(shifted, b) == algodesk.leg_moves(a, b)


def test_the_settings_are_checked_and_kept_in_range():
    assert algo.check_params({'corr_min': 1.5})
    assert algo.check_params({'corr_max_drop': -0.1})
    assert algo.check_params({'corr_recent_days': 3})
    # A negative floor is a floor, not a negative number to refuse.
    assert algo.check_params({'corr_on': True, 'corr_min': -0.2,
                              'corr_max_drop': 0, 'corr_recent_days': 20}) \
        == []
    assert algo.clean_params({'corr_min': 3})['corr_min'] == 1.0
    assert algo.clean_params({'corr_recent_days': 99})['corr_recent_days'] \
        == 60


def _judge(params, corr):
    p = algo.clean_params(params)
    stats = {'ready': True, 'sigma': 1.0, 'mean': 0.0}
    closes = [0.0, 1.0] * 50
    return algodesk.judge_filters(p, None, stats, closes, {}, None, None,
                                  corr)


OFF = {'edge_on': False, 'regime_on': False, 'trend_on': False,
       'prob_on': False, 'calm_on': False}


def test_the_algo_withholds_entries_on_both_sides_while_broken():
    broke = reading_of(daily(broken_last=15))
    filters, check = _judge(dict(OFF, corr_on=True), broke)
    for side, z in (('SELL', 2.5), ('BUY', -2.5)):
        assert check(side, z).startswith('correlation break:')
    assert filters['corr']['state'] == 'BROKEN'
    # CONTROL: the filter off - the same entries go.
    filters, check = _judge(dict(OFF, corr_on=False), broke)
    assert check('SELL', 2.5) is None and check('BUY', -2.5) is None
    assert filters['corr']['state'] is None
    # CONTROL: legs that hold - the same entries go with it on.
    filters, check = _judge(dict(OFF, corr_on=True), reading_of(daily()))
    assert check('SELL', 2.5) is None
    assert filters['corr']['state'] == 'HOLDING'


def test_unmeasured_blocks_with_its_reason():
    filters, check = _judge(dict(OFF, corr_on=True), None)
    assert 'not measured' in check('SELL', 2.5)
    assert filters['corr']['state'] is None
    # CONTROL: off, unmeasured holds nothing back.
    _f, check = _judge(dict(OFF, corr_on=False), None)
    assert check('SELL', 2.5) is None


def test_the_entry_check_is_entries_only():
    """The filters' check is read by the entry gate alone: an exit is
    judged before it and never asks it."""
    source = inspect.getsource(algo.AlgoSignal)
    assert source.count("gates.get('entry_check')") == 1


def test_the_backtest_says_it_does_not_replay_the_pause():
    rows = [(i * 900.0, 10.0 + 0.01 * ((i % 7) - 3)) for i in range(200)]
    on = backtest.run(rows, {'corr_on': True}, 0.02, {}, {})
    off = backtest.run(rows, {'corr_on': False}, 0.02, {}, {})
    assert backtest.CORR_CAVEAT in on['caveats']
    assert backtest.CORR_CAVEAT not in off['caveats']
    assert len(on['trades']) == len(off['trades'])


# -- the engine reads MT5's daily bars ------------------------------------------


def daily_on(legs, bars):
    """The fake terminals answer DAILY bars with `bars`, and every other
    timeframe with what they hold already (the Algo's own history)."""
    for name, symbol, series in (('acct_a', 'XAUUSD_', bars[0]),
                                 ('acct_b', 'GC1226', bars[1])):
        broker = legs[name].broker
        plain = broker.rates

        def rates(sym, timeframe_min, count, plain=plain, series=series,
                  symbol=symbol, broker=broker):
            if timeframe_min == 1440 and sym == symbol:
                broker.rates_asked.append((sym, timeframe_min, count))
                return [dict(b) for b in series[-count:]]
            return plain(sym, timeframe_min, count)
        broker.rates = rates


@pytest.fixture
def sync(config):
    config.settings['FILTER_HISTORY_SYNC'] = True


def test_the_engine_reads_the_legs_and_pauses_the_pair(sync, config, pair,
                                                       legs):
    pair.algo_params = {'corr_on': True}
    daily_on(legs, daily(broken_last=15))
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    corr = coordinator._algo_gates(pair, None)['corr']
    assert corr['reason'] and 'broke' in corr['reason']
    assert coordinator._corr_state[pair.key] is True
    asked = [a for a in legs['acct_a'].broker.rates_asked if a[1] == 1440]
    assert asked == [('XAUUSD_', 1440, algodesk.CORR_WINDOW_DAYS + 5)]
    # CONTROL: the filter off - nothing is read for it, nothing paused.
    pair.algo_params = {'corr_on': False}
    assert coordinator._algo_gates(pair, None)['corr'] is None
    assert pair.key not in coordinator._corr_state


def test_a_pair_whose_legs_hold_is_not_paused(sync, config, pair, legs):
    pair.algo_params = {'corr_on': True}
    daily_on(legs, daily())
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    corr = coordinator._algo_gates(pair, None)['corr']
    assert corr['reason'] is None and corr['recent'] > 0.9


def test_no_daily_bars_is_unmeasured_and_said(sync, config, pair, legs):
    pair.algo_params = {'corr_on': True}
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    corr = coordinator._algo_gates(pair, None)['corr']
    assert corr['recent'] is None
    assert 'MT5 returned no daily bars for leg A' in corr['reason']


def test_the_live_algo_takes_no_entry_while_broken(sync, config, pair, legs):
    give_history(legs)
    daily_on(legs, daily(broken_last=15))
    coordinator, pair, _clock = engine(config, legs, {'corr_on': True})
    body = stretch(coordinator, legs, pair)
    assert coordinator.book.positions(pair.key) == []
    assert (body['blocked'] or '').startswith('correlation break:')
    assert body['filters']['corr']['state'] == 'BROKEN'


def test_the_CONTROL_legs_that_hold_the_same_stretch_is_entered(
        sync, config, pair, legs):
    give_history(legs)
    daily_on(legs, daily())
    coordinator, pair, _clock = engine(config, legs, {'corr_on': True})
    body = stretch(coordinator, legs, pair)
    assert len(coordinator.book.positions(pair.key)) == 1
    assert body['filters']['corr']['state'] == 'HOLDING'


def test_the_CONTROL_with_the_filter_off_a_broken_pair_is_entered(
        sync, config, pair, legs):
    give_history(legs)
    daily_on(legs, daily(broken_last=15))
    coordinator, pair, _clock = engine(config, legs, {'corr_on': False})
    stretch(coordinator, legs, pair)
    assert len(coordinator.book.positions(pair.key)) == 1


def test_a_pause_and_a_resume_are_each_logged_once(sync, config, pair, legs,
                                                   caplog):
    pair.algo_params = {'corr_on': True}
    daily_on(legs, daily())
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator._algo_gates(pair, None)
    daily_on(legs, daily(broken_last=15))
    coordinator._history_gates.clear()           # the next read is due
    with caplog.at_level('WARNING'):
        coordinator._algo_gates(pair, None)
        coordinator._algo_gates(pair, None)
    paused = [r for r in caplog.records if 'PAUSED' in r.getMessage()]
    assert len(paused) == 1
