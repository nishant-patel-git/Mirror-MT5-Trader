"""Stops sized by the spread's DAILY volatility; no stop on a shut
market's frozen quote; and stops confirmed on N fresh quotes.

Ported from the IBKR desk (`291f333`, `2b12c0f`), for MT5:

- **VOL** sizes a stop (and a target) in daily sigmas of the spread,
  read off both legs' MT5 daily bars and FROZEN at entry. No entry until
  it is measured. The default stays % of margin.
- **A shut market**: a STOP is not taken while this ladder's own hours
  say it is shut AND a leg's quote has stopped moving - a frozen quote
  is not a price, and MT5 refuses the close there anyway (10018 Market
  closed). It is judged again on the first live quote. A ticking quote,
  or a ladder with no hours of its own, is never held.
- **Quote-confirmed stops**: `stop_confirm_quotes` fresh quotes in a row.
  The default is 1: the first quote, exactly as before.

Every hold-back has its CONTROL. A kill, a flatten and a manual close
are never held by any of it.
"""

from datetime import datetime

import pytest

from mt5trader import algo, algofilters, backtest
from mt5trader.commands import CommandRunner
from mt5trader.database import Store
from mt5trader.models import SpreadPosition, SpreadSide
from mt5trader.spread import QuoteAgeTracker

from test_algo_desk import Clock, QUIET, give_history
from test_algo_live import STRETCH, engine as live_engine, live, quote_b, \
    sent
from test_backtest import COST, LEVELS, PLAIN, ranging
from test_tp_sl_size import engine, opened


# -- the settings --------------------------------------------------------------


def test_the_settings():
    p = algo.clean_params({'stop_mode': 'vol', 'vol_stop_mult_buy': 3})
    assert p['stop_mode'] == 'VOL' and p['vol_stop_mult'] == 2.5
    assert p['vol_target_mult'] == 1.0
    assert algo.for_side(p, 'BUY')['vol_stop_mult'] == 3.0
    assert algo.for_side(p, 'SELL')['vol_stop_mult'] == 2.5
    assert algo.check_params({'vol_stop_mult': 0})
    assert algo.check_params({'stop_mode': 'VOL', 'vol_stop_mult': 2,
                              'vol_target_mult': 1}) == []
    assert algo.check_params({'stop_confirm_quotes': 0})
    assert algo.check_params({'stop_confirm_quotes': 21})
    assert algo.check_params({'stop_confirm_quotes': 3,
                              'stop_shut_hold': False}) == []
    assert algo.clean_params({'stop_confirm_quotes': 99})[
        'stop_confirm_quotes'] == algo.STOP_CONFIRM_MAX


def test_the_defaults_keep_todays_stops():
    p = algo.clean_params({})
    assert p['stop_mode'] == 'MARGIN' and p['target_mode'] == 'MARGIN'
    assert p['stop_confirm_quotes'] == 1          # the first quote
    assert p['stop_shut_hold'] is True            # see the engine tests


# -- the daily sigma ----------------------------------------------------------------


DAY = 86400


def daily_bars(moves, beta=1.0):
    """Leg A flat at 100, leg B 100 + the running sum of `moves`."""
    a, b, level = [], [], 100.0
    a.append({'time': 0, 'close': 100.0})
    b.append({'time': 0, 'close': level})
    for i, move in enumerate(moves, start=1):
        level += move
        a.append({'time': i * DAY, 'close': 100.0})
        b.append({'time': i * DAY, 'close': level})
    return a, b


def test_the_daily_sigma_is_the_larger_of_ewma_and_the_window():
    moves = [0.5, -0.5] * 10
    a, b = daily_bars(moves)
    reading = algofilters.spread_daily_sigma(a, b, 1.0)
    assert reading['days'] == 20
    assert reading['sigma'] == pytest.approx(
        max(reading['sigma_ewma'], reading['sigma_window']))
    assert reading['sigma_ewma'] == pytest.approx(0.5)


def test_too_few_days_is_no_sigma_not_zero():
    a, b = daily_bars([0.5, -0.5, 0.2])
    reading = algofilters.spread_daily_sigma(a, b, 1.0)
    assert reading['sigma'] is None and '3 daily changes' in reading['note']
    assert algofilters.spread_daily_sigma([], [], 1.0)['sigma'] is None


# -- VOL levels on an open position ------------------------------------------------


def vol_mode(pair, **extra):
    pair.algo_params = dict({'stop_mode': 'VOL', 'target_mode': 'VOL',
                             'vol_stop_mult': 2.5, 'vol_target_mult': 1.0},
                            **extra)


def daily(coordinator, sigma, note=None):
    coordinator._vol_reading = lambda pair: {'sigma': sigma, 'note': note}


def test_vol_levels_are_daily_sigmas_from_break_even(config, pair, legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    daily(coordinator, 0.40)
    position = opened(coordinator, pair, 1.0, side=SpreadSide.BUY)
    [row] = coordinator._algo_positions(pair, coordinator.market[pair.key])
    assert row['sl'] == pytest.approx(row['break_even'] - 1.00)
    assert row['tp'] == pytest.approx(row['break_even'] + 0.40)
    assert row['entry_sigma'] == pytest.approx(0.40)
    assert position.entry_sigma == pytest.approx(0.40)


def test_a_side_has_its_own_vol_multiple(config, pair, legs):
    coordinator = engine(config, legs)
    vol_mode(pair, vol_stop_mult_sell=1.0)
    daily(coordinator, 0.40)
    opened(coordinator, pair, 1.0, side=SpreadSide.SELL)
    [row] = coordinator._algo_positions(pair, coordinator.market[pair.key])
    assert row['sl'] == pytest.approx(row['break_even'] + 0.40)


def test_the_sigma_is_frozen_when_the_trade_opens(config, pair, legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    daily(coordinator, 0.40)
    opened(coordinator, pair, 1.0, side=SpreadSide.SELL)
    md = coordinator.market[pair.key]
    [before] = coordinator._algo_positions(pair, md)
    daily(coordinator, 1.60)                     # the market gets wilder
    [after] = coordinator._algo_positions(pair, md)
    assert (after['tp'], after['sl']) == (before['tp'], before['sl'])
    assert before['sl'] == pytest.approx(before['break_even'] + 1.00)


def test_unmeasured_sigma_is_no_stop_not_a_stop_at_break_even(config, pair,
                                                             legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    daily(coordinator, None)
    position = opened(coordinator, pair, 1.0, side=SpreadSide.BUY)
    [row] = coordinator._algo_positions(pair, coordinator.market[pair.key])
    assert row['sl'] is None and row['tp'] is None
    assert position.entry_sigma is None


def test_the_CONTROL_margin_mode_is_what_it_was(config, pair, legs):
    coordinator = engine(config, legs)
    pair.algo_params = {'stop_loss_pct': 5.0}
    daily(coordinator, 0.40)
    position = opened(coordinator, pair, 1.0, side=SpreadSide.BUY)
    [row] = coordinator._algo_positions(pair, coordinator.market[pair.key])
    money = (row['sl'] - row['break_even']) * position.spread_units
    assert money == pytest.approx(-0.05 * 500.0)          # 5% of margin
    assert position.entry_sigma is None                   # not needed


def test_the_sigma_is_saved_with_the_position(config, pair, legs, tmp_path):
    store = Store(str(tmp_path / 'trader.db'))
    coordinator = engine(config, legs, store=store)
    vol_mode(pair)
    daily(coordinator, 0.40)
    opened(coordinator, pair, 1.0)
    coordinator._algo_positions(pair, coordinator.market[pair.key])
    [row] = store.open_positions()
    assert SpreadPosition.from_dict(row).entry_sigma == pytest.approx(0.40)


def test_the_sigma_is_read_off_both_legs_daily_bars(config, pair, legs):
    config.settings['FILTER_HISTORY_SYNC'] = True
    coordinator = engine(config, legs)
    a, b = daily_bars([0.5, -0.5] * 10)
    legs['acct_a'].broker.bars[pair.symbol_a] = a
    legs['acct_b'].broker.bars[pair.symbol_b] = b
    pair.hedge_ratio = 1.0
    assert coordinator.daily_sigma(pair) == pytest.approx(
        algofilters.spread_daily_sigma(a, b, 1.0)['sigma'])


# -- the entry guard --------------------------------------------------------------


def test_no_entry_until_the_daily_sigma_is_measured(config, pair, legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    md = coordinator.market[pair.key]
    daily(coordinator, None, '4 daily changes of the spread')
    reason = coordinator._levels_check(pair, md)
    assert 'daily sigma is not measured' in reason and '4 daily' in reason
    daily(coordinator, 5.0)                               # the control
    assert coordinator._levels_check(pair, md) is None


def test_no_vol_entry_with_a_stop_inside_the_bid_ask(config, pair, legs):
    coordinator = engine(config, legs)
    vol_mode(pair)
    md = coordinator.market[pair.key]
    width = md['long_spread'] - md['short_spread']
    daily(coordinator, width / 5.0)                       # stop = w / 2
    assert 'inside the bid-ask' in coordinator._levels_check(pair, md)
    daily(coordinator, width)                             # the control
    assert coordinator._levels_check(pair, md) is None


# -- the replay ---------------------------------------------------------------------


def test_the_replay_prices_vol_levels_and_says_whose_sigma():
    on = backtest.run(ranging(), dict(PLAIN, stop_mode='VOL'), 0.01, COST,
                      LEVELS)
    assert backtest.VOL_CAVEAT in on['caveats']
    off = backtest.run(ranging(), PLAIN, 0.01, COST, LEVELS)   # control
    assert backtest.VOL_CAVEAT not in off['caveats']


def test_the_replay_fires_a_stop_at_the_candle_whatever_the_confirm():
    on = backtest.run(ranging(), dict(PLAIN, stop_confirm_quotes=3), 0.01,
                      COST, LEVELS)
    off = backtest.run(ranging(), PLAIN, 0.01, COST, LEVELS)
    assert [t.get('reason') for t in on['trades']] == \
        [t.get('reason') for t in off['trades']]
    assert backtest.STOP_CONFIRM_CAVEAT in on['caveats']
    assert backtest.STOP_CONFIRM_CAVEAT not in off['caveats']


# -- the decision: a shut market, and fresh quotes ------------------------------------


BODY = {'mean': 22.0, 'sigma': 0.08}
POS = {'position_id': 'P1', 'side': 'BUY', 'entry_spread': 22.07,
       'break_even': 22.08, 'tp': 22.28, 'sl': 21.08}
SHUT = {'session_closed': 'outside its hours (opens 08:00) broker time, '
                          "and Leg A's quote has not moved for 40.0s"}


def look(signal, md, closing, now=0.0, pos=POS, quote=None):
    """One evaluation of one position on one quote."""
    md = dict(md, short_spread=closing, long_spread=closing + 0.05,
              mid_spread=closing + 0.025, quote_id=quote)
    stats = {'ready': True, 'count': 20, 'needed': 20, **BODY}
    body = signal.evaluate(now, md, stats, [dict(pos)])
    return body['positions'][0], body


def test_a_stop_on_a_shut_market_is_held_and_said():
    row, body = look(algo.AlgoSignal({}), SHUT, 20.94)
    assert row['exit'] is None and body['intents'] == []
    assert 'while the market is shut' in row['stop_held']
    assert 'outside its hours' in row['stop_held']
    assert 'first live quote' in row['stop_held']


def test_the_CONTROL_the_same_breach_on_an_open_market_stops():
    row, body = look(algo.AlgoSignal({}), {}, 20.94)
    assert row['exit'] == 'STOP_LOSS'
    assert body['intents'][0]['reason'] == 'STOP_LOSS'
    assert 'stop_held' not in row


def test_the_CONTROL_switched_off_a_shut_market_stops_as_before():
    row, body = look(algo.AlgoSignal({'stop_shut_hold': False}), SHUT, 20.94)
    assert row['exit'] == 'STOP_LOSS' and body['intents']


def test_at_the_reopen_a_breach_still_there_fires_on_the_first_quote():
    signal = algo.AlgoSignal({})
    assert look(signal, SHUT, 20.90, quote=1)[0]['exit'] is None
    row, body = look(signal, {}, 20.90, now=60, quote=2)
    assert row['exit'] == 'STOP_LOSS' and body['intents']
    # ...and one that came back by the reopen does not.
    signal = algo.AlgoSignal({})
    assert look(signal, SHUT, 20.90, quote=1)[0]['exit'] is None
    assert look(signal, {}, 21.86, now=60, quote=2)[0]['exit'] is None


def test_a_target_on_a_shut_market_is_not_held():
    row, body = look(algo.AlgoSignal({}), SHUT, 22.30)
    assert row['exit'] == 'PROFIT_TARGET'
    assert body['intents'][0]['reason'] == 'PROFIT_TARGET'


def test_a_held_stop_does_not_hold_a_time_stop():
    signal = algo.AlgoSignal({'time_stop_on': True, 'time_stop_candles': 1})
    row, body = look(signal, SHUT, 20.94, now=10 ** 6,
                     pos=dict(POS, opened_at=0.0))
    assert row['exit'] == 'TIME_STOP' and row['stop_held']


def test_a_z_stop_on_a_shut_market_is_held_too():
    signal = algo.AlgoSignal({'stop_z_on': True, 'stop_z': 4.0,
                              'stop_loss_on': False})
    pos = dict(POS, tp=None, sl=None)
    row, _ = look(signal, SHUT, 21.5, pos=pos)            # z -6.25
    assert row['exit'] is None and 'z-stop' in row['stop_held']
    signal = algo.AlgoSignal({'stop_z_on': True, 'stop_z': 4.0,
                              'stop_loss_on': False})
    assert look(signal, {}, 21.5, pos=pos)[0]['exit'] == 'Z_STOP'  # control


def test_the_default_stop_fires_on_the_first_quote():
    """`stop_confirm_quotes` 1: one quote - and on a quote polled again
    (no new quote id), as it always did."""
    row, body = look(algo.AlgoSignal({}), {}, 20.94, quote=7)
    assert row['exit'] == 'STOP_LOSS' and body['intents']


def test_a_stop_confirmed_on_three_quotes_waits_for_three_fresh_ones():
    signal = algo.AlgoSignal({'stop_confirm_quotes': 3})
    row, body = look(signal, {}, 20.94, quote=1)
    assert row['exit'] is None and body['intents'] == []
    assert '1 of 3 fresh quotes' in row['stop_held']
    # The same quote polled again is not a second one.
    assert look(signal, {}, 20.94, quote=1)[0]['exit'] is None
    assert '2 of 3' in look(signal, {}, 20.94, quote=2)[0]['stop_held']
    row, body = look(signal, {}, 20.94, quote=3)
    assert row['exit'] == 'STOP_LOSS' and body['intents']


def test_a_breach_that_comes_back_is_forgotten():
    signal = algo.AlgoSignal({'stop_confirm_quotes': 2})
    assert look(signal, {}, 20.94, quote=1)[0]['exit'] is None
    assert look(signal, {}, 21.50, quote=2)[0]['exit'] is None   # back
    assert look(signal, {}, 20.94, quote=3)[0]['exit'] is None   # 1 of 2
    assert look(signal, {}, 20.94, quote=4)[0]['exit'] == 'STOP_LOSS'


def test_a_target_never_waits_for_confirmation():
    row, _ = look(algo.AlgoSignal({'stop_confirm_quotes': 5}), {}, 22.30)
    assert row['exit'] == 'PROFIT_TARGET'


# -- the engine: a real poll, LIVE, closes by ticket -----------------------------------


BROKER_OPEN = datetime(2026, 12, 15, 10, 0)
BROKER_SHUT = datetime(2026, 12, 15, 20, 0)
BROKER_REOPEN = datetime(2026, 12, 16, 8, 30)
#: The future's quote far against a SHORT spread: past any stop here.
AGAINST = (4356.00, 4356.10)


@pytest.fixture
def desk(config, pair, legs):
    """A LIVE ladder holding the Algo's SHORT, with a 2 % of margin stop,
    a stale limit of 5 s and its own hours 08:00-16:00 broker time."""
    give_history(legs)
    legs['acct_a'].broker.margin_per_lot = 3000.0
    legs['acct_b'].broker.margin_per_lot = 2000.0
    pair.tp_target_pct_of_margin = 0.0
    pair.max_quote_age_sec = 5.0
    clock = Clock()
    coordinator = live_engine(config, legs, clock=clock)
    coordinator.quote_ages = QuoteAgeTracker(clock)
    broker = {'now': BROKER_OPEN}
    coordinator.session_clock.now = lambda: broker['now']
    coordinator.session_clock.offset = lambda: 0
    return coordinator, config, pair, legs, clock, broker


def enter(desk, **params):
    coordinator, config, pair, legs, clock, broker = desk
    pair.algo_params = dict(QUIET, stop_loss_on=True, stop_loss_pct=2.0,
                            **params)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [position] = coordinator.book.positions(pair.key)
    pair.session_open, pair.session_close = '08:00', '16:00'
    return position


def tickets(legs):
    return {str(p['ticket']) for leg in ('acct_a', 'acct_b')
            for p in legs[leg].broker.open_positions()}


def closes(legs):
    return [e for e in sent(legs) if e.get('action') == 'close']


def shut_and_against(desk):
    """The market shuts with leg A frozen; B's last quote is against."""
    coordinator, config, pair, legs, clock, broker = desk
    broker['now'] = BROKER_SHUT
    clock.now += 30                         # A has not moved for 30 s
    quote_b(legs, AGAINST)
    coordinator.poll_once()


def test_a_stop_on_an_OPEN_market_with_the_defaults_fires_at_once(desk):
    """The default settings, an open market: the first quote past the
    stop closes both legs BY TICKET, on that poll - as before."""
    coordinator, config, pair, legs, clock, broker = desk
    position = enter(desk)
    held = tickets(legs)
    quote_b(legs, AGAINST)
    coordinator.poll_once()
    assert not position.is_open
    assert {str(e['ticket']) for e in closes(legs)} == held


def test_on_a_shut_market_the_stop_is_held_and_said(desk):
    coordinator, config, pair, legs, clock, broker = desk
    position = enter(desk)
    shut_and_against(desk)
    md = coordinator.market[pair.key]
    assert 'outside its hours' in md['session_closed']
    assert position.is_open and closes(legs) == []
    [row] = coordinator.snapshot()['pairs'][pair.key]['algo_block'][
        'positions']
    assert 'while the market is shut' in row['stop_held']


def test_at_the_reopen_the_first_live_quote_takes_the_stop(desk):
    coordinator, config, pair, legs, clock, broker = desk
    position = enter(desk)
    held = tickets(legs)
    shut_and_against(desk)
    assert position.is_open
    broker['now'] = BROKER_REOPEN
    clock.now += 5
    legs['acct_a'].broker.quote(pair.symbol_a, 4292.20, 4292.30)
    quote_b(legs, (4356.10, 4356.20))
    coordinator.poll_once()
    assert coordinator.market[pair.key]['session_closed'] is None
    assert not position.is_open
    assert {str(e['ticket']) for e in closes(legs)} == held


def test_the_CONTROL_switched_off_the_shut_quote_is_taken(desk):
    coordinator, config, pair, legs, clock, broker = desk
    position = enter(desk, stop_shut_hold=False)
    shut_and_against(desk)
    assert not position.is_open and closes(legs)


def test_the_CONTROL_a_quote_that_still_ticks_is_an_open_market(desk):
    """The hours say shut, but both legs are quoting: that is a live
    market, and the stop is taken."""
    coordinator, config, pair, legs, clock, broker = desk
    position = enter(desk)
    broker['now'] = BROKER_SHUT
    clock.now += 30
    legs['acct_a'].broker.quote(pair.symbol_a, 4292.20, 4292.30)
    quote_b(legs, AGAINST)
    coordinator.poll_once()
    assert coordinator.market[pair.key]['session_closed'] is None
    assert not position.is_open and closes(legs)


def test_the_CONTROL_a_ladder_with_no_hours_is_never_shut(desk):
    coordinator, config, pair, legs, clock, broker = desk
    position = enter(desk)
    pair.session_open = pair.session_close = None
    broker['now'] = datetime(2026, 12, 15, 23, 0)   # past the desk cutoff
    clock.now += 30
    quote_b(legs, AGAINST)
    coordinator.poll_once()
    assert coordinator.market[pair.key]['session_closed'] is None
    assert not position.is_open


@pytest.mark.parametrize('how', ['flatten', 'kill', 'manual'])
def test_a_held_stop_never_holds_a_flatten_a_kill_or_a_manual_close(
        desk, tmp_path, how):
    coordinator, config, pair, legs, clock, broker = desk
    position = enter(desk, stop_confirm_quotes=5)
    held = tickets(legs)
    shut_and_against(desk)
    assert position.is_open                         # the stop is held
    runner = CommandRunner(coordinator, str(tmp_path / 'c.jsonl'),
                           str(tmp_path / 'r.json'))
    if how == 'flatten':
        result = runner._do_flatten_pair({'pair': pair.key})
        assert result['failed'] == []
    elif how == 'kill':
        runner._do_kill({'flatten': True})
    else:
        assert runner._do_close_position(
            {'position_id': position.position_id})['ok']
    assert not position.is_open
    assert {str(e['ticket']) for e in closes(legs)} == held


def test_a_stop_confirmed_on_quotes_in_the_engine(desk):
    """Raised to 2, the stop waits for a second FRESH quote; a poll of
    the same quote is not one."""
    coordinator, config, pair, legs, clock, broker = desk
    position = enter(desk, stop_confirm_quotes=2)
    quote_b(legs, AGAINST)
    coordinator.poll_once()
    coordinator.poll_once()                          # the same quote
    assert position.is_open and closes(legs) == []
    quote_b(legs, (4356.10, 4356.20))
    coordinator.poll_once()
    assert not position.is_open and closes(legs)
