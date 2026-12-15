"""The Algo's ADD: one more trade on the same side, averaged with it.

What these hold the Algo and the engine to, each beside a CONTROL:

- the add goes on only once the spread has GONE `add_sigma` past the
  entry, on the same side, on the normal entry signal (the re-entry,
  never the spike), at a price no worse than the entry - and at most
  `max_adds` of them;
- it clears every gate the entry clears - the filters, the day's
  limits, the cutoff - plus its own size and the ladder's Max
  positions; a gate it cannot clear holds it, in words;
- it is OFF by default, and Back to mean is ON only for a NEW ladder:
  a ladder saved before keeps the OFF it had;
- LIVE: the add goes on MARKET both legs through the same executor the
  trade does; the trade and its add share ONE averaged break-even,
  target and stop (the units-weighted average of the fills); the close
  takes every fill off, each by its own tickets; a failed add leaves no
  leg on alone.
"""

import pytest

from mt5trader import algo, backtest, combined, config as cfg
from mt5trader.models import ALGO_SOURCE, MANUAL, OrderType, SpreadSide
from mt5trader.shadow import ShadowAlgo

from test_algo_signal import STATS, feed, market, position, run
from test_algo_desk import QUIET
from test_algo_live import (BACK, STRETCH, FakeLive, engine, live, quote_b,
                            sent)


def adding(params=None):
    """The Algo on the TOUCH of the band, with the add switched on."""
    return algo.AlgoSignal(dict({'reentry_on': False, 'add_on': True},
                                **(params or {})))


# -- the signal ------------------------------------------------------------------

def test_an_add_goes_on_once_the_spread_is_two_sigma_past_the_entry():
    """Short from 10.00; mean 10.00, sigma 0.1. The bid at 10.26 is 2.6
    sigma past it: the add goes on, on the same side."""
    signal = adding()
    held = [position(entry=10.00, tp=9.9, be=10.05)]
    body = feed(signal, 10.26, 10.30, 3, positions=held)
    assert body['state'] == 'SIGNAL' and body['signal'] == 'SELL'
    [intent] = body['intents']
    assert intent['action'] == 'ENTER' and intent['side'] == 'SELL'
    assert intent['add'] is True and intent['spread'] == 10.26


def test_CONTROL_no_add_short_of_the_distance_and_it_says_why():
    """Short from 10.10: an add needs the bid to have gone to 10.30."""
    signal = adding()
    held = [position(entry=10.10, tp=9.9, be=10.15)]
    body = feed(signal, 10.26, 10.30, 3, positions=held)
    assert body['state'] == 'IN_POSITION' and body['intents'] == []
    assert body['add']['beyond'] == pytest.approx(10.30)
    assert 'sigma past the entry' in body['add']['waiting']
    assert 'furthest 10.2600' in body['add']['waiting']
    assert 'blocked_side' not in body              # not a blocked signal


def test_one_add_at_most_and_never_the_other_side():
    signal = adding()
    two = [position(entry=10.00, tp=9.9, be=10.05),
           position(entry=10.26, tp=10.1, be=10.31, pid='POS-2')]
    body = feed(signal, 10.40, 10.42, 3, positions=two)
    assert body['state'] == 'IN_POSITION' and body['intents'] == []
    assert 'the most' in body['add']['why']
    # A long on: a SELL stretch is not an add to it.
    signal = adding()
    long_ = [position(side='BUY', entry=10.00, tp=10.1, be=9.95)]
    body = feed(signal, 10.26, 10.30, 3, positions=long_)
    assert body['intents'] == []


def test_a_desk_position_read_as_one_counts_its_fills():
    """Signals: the trader's two fills are ONE combined row. That is a
    trade and an add - not a trade with room for one more."""
    fills = [dict(position(entry=10.00, tp=9.9, be=10.05),
                  spread_units=1.0, quantity=1.0),
             dict(position(entry=10.30, tp=10.1, be=10.35, pid='POS-2'),
                  spread_units=1.0, quantity=1.0)]
    [row] = combined.combine(fills)
    body = feed(adding(), 10.26, 10.30, 3, positions=[row])
    assert body['intents'] == [] and 'the most' in body['add']['why']
    # The control: one fill, the same market - an add.
    body = feed(adding(), 10.26, 10.30, 3, positions=[fills[0]])
    assert body['intents'] and body['intents'][0]['add'] is True


def test_CONTROL_adding_switched_off_holds_one_trade():
    signal = adding({'add_on': False})
    held = [position(entry=10.00, tp=9.9, be=10.05)]
    body = feed(signal, 10.26, 10.30, 3, positions=held)
    assert body['state'] == 'IN_POSITION' and body['intents'] == []
    assert body['add'] == {'why': 'adding is off'}


def test_the_add_is_taken_on_the_reentry_not_on_the_spike():
    """Short, then a spike far past the band. The add is NOT sold into
    the spike; it arms there and is taken when the spread comes back
    inside the band (2.5 armed, 0.5 back: z 2.0)."""
    signal = algo.AlgoSignal({'max_entry_z': 0, 'add_on': True})
    held = [position(entry=9.95, tp=9.85, be=10.0, sl=None)]
    body = feed(signal, 10.45, 10.47, 3, positions=held)     # z +4.5
    assert body['intents'] == [] and body['armed']['SELL']
    body = feed(signal, 10.30, 10.32, 3, start=10, positions=held)
    assert body['intents'] == []                    # still outside
    body = feed(signal, 10.19, 10.21, 3, start=20, positions=held)
    [intent] = body['intents']
    assert intent['side'] == 'SELL' and intent['add'] is True
    assert intent['spread'] == 10.19


def test_the_add_follows_how_far_the_spread_WENT_not_where_it_re_enters():
    """Long at 9.80, the spread went further and armed again, came back
    to the re-entry near the entry band. It is how far the spread WENT
    that counts: past the line, then the re-entry adds - at a price no
    worse than the entry."""
    signal = algo.AlgoSignal({'max_entry_z': 0, 'add_sigma': 1.0,
                              'add_on': True})
    held = [position(side='BUY', entry=9.80, tp=9.95, be=9.82)]
    # Down to 9.65 (offer): 1.5 sigma past the entry, z -3.5 - armed.
    body = feed(signal, 9.63, 9.65, 3, positions=held)
    assert body['intents'] == [] and body['add']['reached']
    assert body['add']['extreme'] == 9.65
    # Back to z -1.9 at 9.81: the re-entry - but a WORSE price than the
    # 9.80 entry, so no add.
    body = feed(signal, 9.79, 9.81, 3, start=10, positions=held)
    assert body['intents'] == []
    assert 'worse price' in body['add']['waiting']
    # Back to z -2.0 at 9.80: no worse than the entry - the add.
    body = feed(signal, 9.78, 9.80, 1, start=30, positions=held)
    [intent] = body['intents']
    assert intent['side'] == 'BUY' and intent['add'] is True
    assert intent['spread'] == 9.80


def test_CONTROL_a_spread_that_never_went_far_does_not_add():
    signal = algo.AlgoSignal({'max_entry_z': 0, 'add_sigma': 1.0,
                              'add_on': True})
    held = [position(side='BUY', entry=9.80, tp=9.95, be=9.82)]
    # z -2.6 at 9.74: armed, but only 0.6 sigma past the entry.
    feed(signal, 9.72, 9.74, 3, positions=held)
    body = feed(signal, 9.78, 9.80, 3, start=10, positions=held)
    assert body['intents'] == [] and not body['add']['reached']
    assert 'furthest 9.7400' in body['add']['waiting']


def test_a_glitch_is_not_how_far_the_spread_went():
    """The furthest point is kept on TRUSTED prices only."""
    signal = adding()
    held = [position(entry=10.00, tp=9.9, be=10.05)]
    run(signal, market(10.40, 10.42, 1), positions=held,
        gates={'health': 'leg B stale'})
    body = run(signal, market(10.10, 10.12, 2), positions=held)
    assert body['add']['extreme'] == 10.10 and not body['add']['reached']


# -- the add clears every gate the entry clears ------------------------------------

HELD = [position(entry=10.00, tp=9.9, be=10.05)]


@pytest.mark.parametrize('gates,words', [
    ({'halt': '3 Algo trades today'}, '3 Algo trades today'),
    ({'entry_check': lambda side, z: 'edge filter: capture 1.0x'},
     'edge filter'),
    ({'entry_check': lambda side, z: 'calm filter: moved 3%'}, 'calm'),
    ({'cutoff_min': 5}, 'cutoff'),
    ({'session': 'outside this ladder\'s hours'}, 'hours'),
    ({'add_limit': '1 open position - 1 is the most'}, 'the most'),
    ({'add_size': 'leg A: 0.001 lots is under the 0.01 minimum'},
     'add size'),
    ({'warmup': {'sec': 60, 'need_sec': 600, 'done': False}}, 'warming up'),
])
def test_the_add_is_held_by_every_entry_gate(gates, words):
    signal = adding({'cutoff_buffer_min': 20})
    body = feed(signal, 10.26, 10.30, 3, positions=HELD, gates=gates)
    assert body['intents'] == [] and body['state'] == 'IN_POSITION'
    assert words in body['add']['waiting']
    # The CONTROL: the same market, the gate clear - the add.
    signal = adding({'cutoff_buffer_min': 20})
    body = feed(signal, 10.26, 10.30, 3, positions=HELD,
                gates={'cutoff_min': 120})
    assert body['intents'][0]['add'] is True


def test_the_trades_size_gate_does_not_hold_an_add_of_its_own_size():
    """The add is held by ITS size, not the trade's."""
    signal = adding({'add_size_by': 'QTY', 'add_qty': 0.5})
    body = feed(signal, 10.26, 10.30, 3, positions=HELD,
                gates={'size': 'Algo qty 7 is over the volume maximum'})
    assert body['intents'][0]['add'] is True


def test_an_add_whose_own_size_is_not_set_is_held_and_says_why():
    signal = adding({'add_size_by': 'QTY', 'add_qty': 0})
    body = feed(signal, 10.26, 10.30, 3, positions=HELD)
    assert body['intents'] == []
    assert 'own size is not set' in body['add']['waiting']
    # The CONTROL: sized the same as the trade.
    signal = adding({'add_size_by': 'SAME', 'add_qty': 0})
    assert feed(signal, 10.26, 10.30, 3,
                positions=HELD)['intents'][0]['add'] is True


# -- the settings -----------------------------------------------------------------

def test_add_settings_are_read_and_checked():
    p = algo.clean_params({'add_on': 'true', 'add_sigma': '1.5',
                           'max_adds': '2', 'add_size_by': 'margin',
                           'add_margin': '250'})
    assert (p['add_on'], p['add_sigma'], p['max_adds']) == (True, 1.5, 2)
    assert p['add_size_by'] == 'MARGIN' and p['add_margin'] == 250.0
    assert algo.check_params({'add_sigma': 0})
    assert algo.check_params({'add_size_by': 'LOTS'})
    assert algo.check_params({'add_qty': -1})
    assert not algo.check_params({'add_sigma': 1.0, 'add_size_by': 'QTY',
                                  'add_qty': 0.5, 'max_adds': 1})
    assert algo.clean_params({'add_sigma': 0})['add_sigma'] == 2.0


def test_the_add_is_off_by_default_and_sized_as_the_trade():
    d = algo.DEFAULT_PARAMS
    assert d['add_on'] is False and d['add_size_by'] == 'SAME'
    assert (d['add_sigma'], d['max_adds']) == (2.0, 1)
    assert algo.add_quantity(algo.clean_params({'algo_qty': 4})) == 4
    assert algo.add_quantity(algo.clean_params(
        {'add_size_by': 'QTY', 'add_qty': 0.5})) == 0.5
    assert algo.add_quantity(algo.clean_params({'add_size_by': 'QTY'})) \
        is None


def test_the_add_margin_is_worked_out_like_the_trades():
    """params_for reads the add's own margin as the size the engine
    worked out this poll - and 0 (no add) while it could not."""
    class Pair:
        algo_params = {'add_on': True, 'add_size_by': 'MARGIN',
                       'add_margin': 1000.0, 'algo_qty': 3.0}
        algo_add_sized_qty = 2.22
    assert algo.params_for(Pair)['add_qty'] == 2.22
    assert algo.params_for(Pair)['algo_qty'] == 3.0
    Pair.algo_add_sized_qty = None
    assert algo.add_quantity(algo.params_for(Pair)) is None


def test_the_journal_and_the_backtest_follow_one_trade():
    shadow = ShadowAlgo({'add_on': True})
    assert shadow.params['add_on'] is False
    shadow.retune({'add_on': True, 'entry_z': 3})
    assert shadow.params['add_on'] is False
    rows = [(900.0 * i, 10.0 + (0.1 if i % 2 else -0.1)) for i in range(60)]
    report = backtest.run(rows, {'add_on': True}, 0.01, {}, None)
    assert backtest.ADD_CAVEAT in report['caveats']
    # The control: no add asked for, nothing said.
    report = backtest.run(rows, {}, 0.01, {}, None)
    assert backtest.ADD_CAVEAT not in report['caveats']


# -- Back to mean: ON for a new ladder, as it was for one already set up ----------

def test_back_to_mean_is_on_for_a_new_ladder():
    assert algo.DEFAULT_PARAMS['reversion_on'] is True
    assert algo.clean_params({})['reversion_on'] is True


def test_a_ladder_saved_before_keeps_back_to_mean_off():
    """An upgrade never changes the exits of a ladder somebody set up:
    one whose saved settings do not name Back to mean keeps the OFF it
    had. One that names it keeps what it says."""
    old = cfg.PairConfig.from_dict('A|B', {'algo_params': {'entry_z': 2}})
    assert algo.clean_params(old.algo_params)['reversion_on'] is False
    on = cfg.PairConfig.from_dict('A|B', {'algo_params': {
        'reversion_on': True}})
    assert algo.clean_params(on.algo_params)['reversion_on'] is True
    # A later save that does not name it (Telegram sends only what is
    # typed) keeps the ladder's own.
    old.apply_hot({'algo_params': {'entry_z': 2.5}})
    assert old.algo_params['reversion_on'] is False
    on.apply_hot({'algo_params': {'entry_z': 2.5}})
    assert on.algo_params['reversion_on'] is True
    on.apply_hot({'algo_params': {'reversion_on': False}})
    assert on.algo_params['reversion_on'] is False


def test_a_ladder_created_now_is_written_with_back_to_mean_on(tmp_path):
    import json
    from mt5trader.webapp import create_app
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'pairs': {'OLD|ONE': {'name': 'old'}}}))
    app = create_app(str(tmp_path / 's.json'), str(tmp_path / 'c.jsonl'),
                     str(tmp_path / 'r.json'), str(path))
    app.config.update(TESTING=True)
    client = app.test_client()
    assert client.post('/api/pairs/NEW|ONE',
                       json={'name': 'new'}).status_code == 200
    # The CONTROL: an existing ladder's save is not stamped.
    assert client.post('/api/pairs/OLD|ONE',
                       json={'algo_params': {'entry_z': 2}}).status_code \
        == 200
    pairs = json.loads(path.read_text())['pairs']
    assert pairs['NEW|ONE']['algo_params']['reversion_on'] is True
    assert 'reversion_on' not in pairs['OLD|ONE']['algo_params']
    # What a new ladder was sent wins.
    assert client.post('/api/pairs/NEW|TWO', json={'algo_params': {
        'reversion_on': False}}).status_code == 200
    pairs = json.loads(path.read_text())['pairs']
    assert pairs['NEW|TWO']['algo_params']['reversion_on'] is False


def test_a_mean_short_of_the_target_is_where_a_long_comes_off():
    """Back to mean on: the bid at the mean, past break-even, before the
    TP takes the long off; a mean not yet past break-even does not."""
    signal = algo.AlgoSignal({'reentry_on': False})
    body = run(signal, market(10.0, 10.02, 1))
    mean = body['mean']
    held = [position(side='BUY', tp=mean + 1.0, be=mean - 1.0)]
    assert run(signal, market(mean - 0.01, mean + 0.05, 2),
               positions=held)['positions'][0]['exit'] is None
    assert run(signal, market(mean + 0.001, mean + 0.05, 3),
               positions=held)['positions'][0]['exit'] == 'MEAN_REVERSION'
    signal = algo.AlgoSignal({'reentry_on': False})
    run(signal, market(10.0, 10.02, 1))
    under = [position(side='BUY', tp=mean + 2.0, be=mean + 1.0)]
    assert run(signal, market(mean + 0.001, mean + 0.05, 2),
               positions=under)['positions'][0]['exit'] is None


# -- LIVE, in the engine ------------------------------------------------------------

ADDING = dict(QUIET, cooldown_min=0, add_on=True, add_sigma=1.0)
#: The bid on leg B that takes the short spread from the trade's 59.80
#: to 59.85 - not yet a sigma past it - and to 60.10, past it.
SHORT_OF_THE_LINE = (4352.05, 4352.15)
PAST_THE_LINE = (4352.30, 4352.40)


@pytest.fixture
def adds(config, pair, legs):
    from test_algo_desk import give_history
    give_history(legs)
    pair.algo_params = dict(ADDING)
    pair.tp_target_pct_of_margin = 0.0          # TP = break-even here
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()                     # the trade
    [first] = coordinator.book.positions(pair.key)
    return coordinator, pair, legs, first


def block(coordinator, pair):
    return coordinator.snapshot()['pairs'][pair.key]['algo_block']


def test_LIVE_adds_MARKET_both_legs_once_past_the_line(adds):
    coordinator, pair, legs, first = adds
    before = len(sent(legs))
    # The CONTROL: not yet a sigma past the entry - no add, and why.
    quote_b(legs, SHORT_OF_THE_LINE)
    coordinator.poll_once()
    assert coordinator.book.positions(pair.key) == [first]
    assert len(sent(legs)) == before
    assert 'sigma past the entry' in block(coordinator, pair)['add'][
        'waiting']
    # Past it: the add, on the same side, MARKET on both legs, the
    # Algo's.
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    held = coordinator.book.positions(pair.key)
    assert len(held) == 2
    add = next(p for p in held if p is not first)
    assert add.side is SpreadSide.SELL and add.source == ALGO_SOURCE
    assert add.entry_spread > first.entry_spread
    orders = sent(legs)[before:]
    assert len(orders) == 2
    assert all(o.get('action') != 'close' for o in orders)
    assert all(o.get('type', 'MARKET') == 'MARKET' for o in orders)
    # The most adds is 1: further out, nothing more.
    quote_b(legs, (4352.80, 4352.90))
    coordinator.poll_once()
    assert len(coordinator.book.positions(pair.key)) == 2


def test_the_trade_and_its_add_share_one_averaged_set_of_levels(adds):
    """Both fills are judged against ONE break-even, target and stop -
    the units-weighted average of the fills - and each keeps its own
    entry."""
    coordinator, pair, legs, first = adds
    md = coordinator.market[pair.key]
    alone = {r['position_id']: r
             for r in coordinator._algo_positions(pair, md)}
    own_first = alone[first.position_id]
    assert 'averaged' not in own_first
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    md = coordinator.market[pair.key]
    rows = coordinator._algo_positions(pair, md)
    assert len(rows) == 2
    a, b = rows
    assert a['break_even'] == b['break_even'] and a['tp'] == b['tp']
    assert a['sl'] == b['sl']
    assert a['entry_spread'] != b['entry_spread']    # each keeps its fill
    assert a['averaged']['fills'] == 2
    assert a['averaged']['quantity'] == pytest.approx(2 * first.quantity)
    # The average IS the units-weighted average of each fill's own.
    own = {}
    for position in coordinator.book.positions(pair.key):
        own[position.position_id] = coordinator._position_levels(
            pair, md, position, algo.params_for(pair),
            pair.exit_settings(coordinator.config.settings),
            coordinator.entry_margin(pair, position), None)
    units = {p.position_id: p.spread_units
             for p in coordinator.book.positions(pair.key)}
    total = sum(units.values())
    for name in ('break_even', 'tp', 'sl'):
        if a[name] is None:
            continue
        expected = sum(own[pid][name] * units[pid] for pid in own) / total
        assert a[name] == pytest.approx(expected)
    entries = sorted([a['entry_spread'], b['entry_spread']])
    assert entries[0] < a['averaged']['entry'] < entries[1]
    # One target worth the sum of what each fill makes there.
    assert a['averaged']['tp_money'] == pytest.approx(
        a['tp_money'] + b['tp_money'], abs=0.02)


def test_a_manual_position_is_never_averaged_into_the_Algos_trade(adds):
    coordinator, pair, legs, first = adds
    rows = [{'position_id': 'A1', 'side': 'SELL', 'source': ALGO_SOURCE,
             'quantity': 1.0, 'entry_spread': 10.0, 'break_even': 9.9,
             'tp': 9.8, 'sl': 10.2, 'spread_units': 1.0},
            {'position_id': 'M1', 'side': 'SELL', 'source': MANUAL,
             'quantity': 1.0, 'entry_spread': 11.0, 'break_even': 10.9,
             'tp': 10.8, 'sl': 11.2, 'spread_units': 1.0}]
    out = coordinator._average_algo_adds([dict(r) for r in rows])
    assert out[0]['tp'] == 9.8 and out[1]['tp'] == 10.8
    assert not any('averaged' in r for r in out)
    # The CONTROL: two Algo fills are averaged.
    rows[1]['source'] = ALGO_SOURCE
    out = coordinator._average_algo_adds([dict(r) for r in rows])
    assert out[0]['tp'] == out[1]['tp'] == pytest.approx(10.3)


def test_the_close_takes_both_fills_off_each_by_its_own_tickets(adds):
    coordinator, pair, legs, first = adds
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    held = coordinator.book.positions(pair.key)
    assert len(held) == 2
    tickets = {leg: {str(p['ticket'])
                     for p in legs[leg].broker.open_positions()}
               for leg in ('acct_a', 'acct_b')}
    assert [len(t) for t in tickets.values()] == [2, 2]   # 2 fills a leg
    quote_b(legs, BACK)
    coordinator.poll_once()
    assert all(not p.is_open for p in held)
    assert coordinator.book.positions(pair.key) == []
    for leg in ('acct_a', 'acct_b'):
        assert legs[leg].broker.open_positions() == []
        # Every close went by one of the TICKETS the fills opened -
        # never an opposite order, which would open a second position.
        closes = [e for e in legs[leg].broker.sent
                  if e.get('action') == 'close']
        assert {str(e['ticket']) for e in closes} == tickets[leg]


def test_one_exit_on_one_fill_closes_the_whole_average(adds):
    """The exit is decided on the AVERAGE: whichever fill's intent is
    sent first takes every fill off - a fill left on alone would fall
    back to its own levels."""
    coordinator, pair, legs, first = adds
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    held = coordinator.book.positions(pair.key)
    answer = coordinator.algo_exit(pair, first.position_id, 'STOP_LOSS')
    assert answer['ok'], answer
    assert all(not p.is_open for p in held)
    # The CONTROL: a lone Algo position closes alone - and a manual
    # position beside it is never taken with it.
    assert coordinator._averaged_with(pair, first) == []


def test_a_failed_add_leaves_no_leg_on_alone(adds):
    coordinator, pair, legs, first = adds
    before_a = len(legs['acct_a'].broker.open_positions())
    before_b = len(legs['acct_b'].broker.open_positions())
    # Leg B refuses the add; whatever went on on leg A is unwound.
    legs['acct_b'].broker.reject_orders['GC1226'] = '10019 No money'
    tried = len(sent(legs))
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    assert len(sent(legs)) > tried                # the add WAS sent
    assert coordinator.book.positions(pair.key) == [first]
    assert len(legs['acct_a'].broker.open_positions()) == before_a
    assert len(legs['acct_b'].broker.open_positions()) == before_b
    # Not re-sent on every poll: the refused add starts the cooldown
    # (0 here, so it may try again) - and the trade is untouched.
    assert first.is_open


def test_max_positions_holds_the_add(config, pair, legs):
    from test_algo_desk import give_history
    give_history(legs)
    pair.algo_params = dict(ADDING)
    pair.tp_target_pct_of_margin = 0.0
    pair.max_positions = 1
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    assert len(coordinator.book.positions(pair.key)) == 1
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    assert len(coordinator.book.positions(pair.key)) == 1
    assert 'Max positions' in block(coordinator, pair)['add']['waiting']
    # The CONTROL: room for two, and the add goes on.
    pair.max_positions = 2
    coordinator.poll_once()
    assert len(coordinator.book.positions(pair.key)) == 2


def test_an_add_goes_on_at_its_own_size(config, pair, legs):
    """The trade keeps the Algo's size; the add goes on at its own. One
    whose own size is not set is not sent - and says why."""
    from test_algo_desk import give_history
    give_history(legs)
    pair.algo_params = dict(ADDING, algo_qty=2.0, add_size_by='QTY',
                            add_qty=0.5)
    coordinator = engine(config, legs)
    live(coordinator, pair)
    coordinator.poll_once()
    fake = coordinator.algos.live = FakeLive()
    desk = coordinator.algos
    run_ = desk._runs[pair.key]
    desk._send(pair, run_, {'action': 'ENTER', 'side': 'SELL', 'z': 2.6,
                            'add': True}, 0.0)
    desk._send(pair, run_, {'action': 'ENTER', 'side': 'SELL', 'z': 2.6},
               0.0)
    assert [q for _side, q in fake.entered] == [0.5, 2.0]
    run_.params = dict(run_.params, add_size_by='SAME')
    desk._send(pair, run_, {'action': 'ENTER', 'side': 'SELL', 'z': 2.6,
                            'add': True}, 0.0)
    assert fake.entered[-1][1] == 2.0
    run_.params = dict(run_.params, add_size_by='QTY', add_qty=0.0)
    answer = desk._send(pair, run_, {'action': 'ENTER', 'side': 'SELL',
                                     'z': 2.6, 'add': True}, 0.0)
    assert not answer['ok'] and 'add size' in answer['reason']
    assert len(fake.entered) == 3


def test_the_add_goes_on_at_the_size_its_own_margin_buys(config, pair,
                                                         legs):
    from test_algo_margin_size import _price_margin
    from test_algo_desk import give_history
    give_history(legs)
    _price_margin(legs, 5000.0)
    pair.algo_params = dict(ADDING, add_size_by='MARGIN', add_margin=1500.0)
    pair.tp_target_pct_of_margin = 0.0
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    per_spread = 5000.0 * pair.clip_lots_a + 5000.0 * pair.clip_lots_b
    expected = round(int(1500.0 / per_spread / 0.01 + 1e-9) * 0.01, 2)
    trade, add = sorted(coordinator.book.positions(pair.key),
                        key=lambda p: p.opened_at or 0)
    assert trade.quantity == 1.0
    assert add.quantity == pytest.approx(expected) and expected != 1.0


def test_signals_mode_sends_no_add_and_says_it(config, pair, legs):
    """Signals: the trader's position, and an ADD alert - nothing sent."""
    from test_algo_desk import give_history
    give_history(legs)
    pair.algo_params = dict(ADDING)
    pair.order_type = OrderType.MARKET
    coordinator = engine(config, legs)
    md = coordinator.market[pair.key]
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, 'SELL', md['short_spread'], 1)['ok']
    coordinator.set_algo(pair.key, 'ALGO', mode='DRY_RUN')
    coordinator.poll_once()
    before = len(sent(legs))
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    assert len(sent(legs)) == before
    alert = block(coordinator, pair)['signal_alert']
    assert alert and alert['text'].startswith('ADD ')


def test_the_furthest_point_is_carried_with_the_arming(tmp_path):
    from mt5trader.database import Store
    store = Store(str(tmp_path / 't.db'))
    store.save_warmup('K', 60.0, 5.0, {'SELL': True, 'BUY': False,
                                       'extreme': {'SELL': 60.1,
                                                   'BUY': None}})
    state = store.warmup_state('K')
    assert state['extreme'] == {'SELL': 60.1, 'BUY': None}
    assert state['armed'] == {'SELL': True, 'BUY': False}


# -- a manual trade beside a LIVE Algo: the add counts the Algo's own ---------


def test_a_manual_position_beside_LIVE_does_not_use_up_the_Algos_add(
        config, pair, legs):
    """A manual SELL beside the Algo's SELL: the Algo's add room
    (`_add_room`, max_adds 1) and its Max positions (2) count ITS
    fills only, so the add still goes on - and the manual one is not in
    the average."""
    from test_algo_desk import give_history
    give_history(legs)
    pair.algo_params = dict(ADDING)
    pair.tp_target_pct_of_margin = 0.0
    pair.max_positions = 2
    pair.order_type = OrderType.MARKET
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [first] = coordinator.book.positions(pair.key)
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.SELL,
                             md['short_spread']).get('ok')
    [manual] = [p for p in coordinator.book.positions(pair.key)
                if p is not first]
    assert manual.source == MANUAL
    # Its own count: no add on yet, room under Max positions.
    coordinator.poll_once()
    room = block(coordinator, pair)['add']
    assert room.get('count') == 0 and room.get('side') == 'SELL', room
    assert coordinator._add_gates(pair, md)[1] is None

    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    held = coordinator.book.positions(pair.key)
    assert len(held) == 3
    [add] = [p for p in held if p not in (first, manual)]
    assert add.source == ALGO_SOURCE
    md = coordinator.market[pair.key]
    rows = {r['position_id']: r
            for r in coordinator._algo_positions(pair, md)}
    assert rows[first.position_id]['averaged']['fills'] == 2
    assert 'averaged' not in rows[manual.position_id]


def test_CONTROL_counted_as_the_Algos_the_same_position_fills_its_room(
        config, pair, legs):
    """The same two positions, both the Algo's: its one add is used up
    and Max positions (2) is reached - so it is the OWNER that decided
    the test above, not the market."""
    from test_algo_desk import give_history
    give_history(legs)
    pair.algo_params = dict(ADDING)
    pair.tp_target_pct_of_margin = 0.0
    pair.max_positions = 2
    pair.order_type = OrderType.MARKET
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [first] = coordinator.book.positions(pair.key)
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.SELL,
                             md['short_spread']).get('ok')
    [other] = [p for p in coordinator.book.positions(pair.key)
               if p is not first]
    other.source = ALGO_SOURCE
    coordinator.algos._runs[pair.key].mine.add(other.position_id)
    assert 'Max positions' in coordinator._add_gates(pair, md)[1]
    quote_b(legs, PAST_THE_LINE)
    coordinator.poll_once()
    assert len(coordinator.book.positions(pair.key)) == 2
    assert block(coordinator, pair)['add'].get('count') == 1


def test_a_manual_click_counts_the_Algos_positions_toward_Max_positions(
        config, pair, legs):
    """The total cap stays on the CLICK (as Stat_Arb_W3): the Algo's
    position counts as held, and an opposite click - which never closes
    it - opens beside it, so it is judged as an opening."""
    from test_algo_desk import QUIET, give_history
    give_history(legs)
    pair.algo_params = dict(QUIET)
    pair.tp_target_pct_of_margin = 0.0
    pair.max_positions = 1
    pair.order_type = OrderType.MARKET
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [algo_trade] = coordinator.book.positions(pair.key)
    md = coordinator.market[pair.key]
    answer = coordinator.click(pair.key, SpreadSide.BUY, md['long_spread'])
    assert answer['ok'] is False and 'most this ladder may hold' in \
        answer['reason']
    assert coordinator.book.positions(pair.key) == [algo_trade]
    # The CONTROL: room for two, and the same click opens beside it.
    pair.max_positions = 2
    answer = coordinator.click(pair.key, SpreadSide.BUY, md['long_spread'])
    assert answer.get('ok') and not answer.get('closed'), answer
    assert len(coordinator.book.positions(pair.key)) == 2
    assert algo_trade.is_open
