"""The Algo, LIVE: it trades its own trades, beside the trader's.

What these hold the engine to, each beside a CONTROL:

- LIVE enters with MARKET on both legs and exits by TICKET; DRY_RUN, on
  the same market, sends nothing;
- while LIVE, a manual trade can sit beside the Algo's: the click is
  taken (and sends exactly what it sends with the Algo off), the Algo
  never exits, adds to or counts it, and a manual opposite click never
  closes the Algo's trade - CLOSE ALL closes both;
- LIVE is allowed on a ladder holding a manual position or a working
  order, and does not adopt them;
- who owns each position (ALGO or MANUAL) survives a restart, and an
  owner that is not known is never the Algo's;
- leaving LIVE with a position asks: close it, or hand it to manual;
- a restart comes back OFF, shows the Algo's position as unmanaged, and
  LIVE again adopts it;
- the day's limits stop entries and never exits; a refused entry is not
  re-sent every poll, and a failed exit is retried at a pace.
"""

import pytest

from mt5trader.commands import CommandRunner
from mt5trader.coordinator import Coordinator
from mt5trader.database import Store
from mt5trader.models import ALGO_SOURCE, MANUAL, OrderType, SpreadSide

from test_algo_desk import QUIET, Clock, give_history

#: The SELL stretch every test here uses: the future's bid lifted far
#: over the band (see test_algo_desk.give_history for the band).
STRETCH = (4352.00, 4352.10)
#: ...and back: the offer a short closes at, under what it was sold at.
BACK = (4350.80, 4350.90)


def engine(config, legs, store=None, clock=None):
    coordinator = Coordinator(config, legs, sleep=lambda s: None,
                              clock=clock or Clock(), store=store)
    coordinator.start()
    coordinator.poll_once()
    return coordinator


def live(coordinator, pair, **kw):
    answer = coordinator.set_algo(pair.key, 'ALGO', mode='LIVE',
                                  confirmed=True, **kw)
    assert answer['ok'], answer
    return answer


def sent(legs):
    return legs['acct_a'].broker.sent + legs['acct_b'].broker.sent


def quote_b(legs, bid_ask):
    legs['acct_b'].broker.quote('GC1226', *bid_ask)


@pytest.fixture
def ready(config, pair, legs):
    give_history(legs)
    pair.algo_params = dict(QUIET)
    pair.tp_target_pct_of_margin = 0.0          # TP = break-even here
    return config, pair, legs


def test_LIVE_enters_MARKET_on_both_legs_and_tags_it_ALGO(ready, tmp_path):
    config, pair, legs = ready
    store = Store(str(tmp_path / 'trader.db'))
    coordinator = engine(config, legs, store=store)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()

    [position] = coordinator.book.positions(pair.key)
    assert position.side is SpreadSide.SELL and position.source == ALGO_SOURCE
    assert legs['acct_a'].broker.open_positions()
    assert legs['acct_b'].broker.open_positions()
    [order] = store.events('algo_order')
    assert order['detail']['ok'] is True
    assert order['detail']['position_id'] == position.position_id
    # Remembered as the Algo's: a restart must know whose it is.
    [row] = store.open_positions()
    assert row['source'] == ALGO_SOURCE


def test_DRY_RUN_on_the_same_market_sends_nothing(ready):
    config, pair, legs = ready
    coordinator = engine(config, legs)
    coordinator.set_algo(pair.key, 'ALGO', mode='DRY_RUN')
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    assert coordinator.snapshot()['pairs'][pair.key]['algo_block'][
        'signal'] == 'SELL'
    assert sent(legs) == [] and coordinator.book.positions(pair.key) == []


def test_LIVE_exits_by_TICKET_when_the_target_is_reached(ready):
    config, pair, legs = ready
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [position] = coordinator.book.positions(pair.key)
    held = {str(p['ticket']) for leg in ('acct_a', 'acct_b')
            for p in legs[leg].broker.open_positions()}

    quote_b(legs, BACK)
    coordinator.poll_once()

    assert not position.is_open
    assert 'Algo' in position.close_reason
    assert legs['acct_a'].broker.open_positions() == []
    assert legs['acct_b'].broker.open_positions() == []
    # Both legs closed BY TICKET — the tickets the entry opened — and
    # never by an opposite market order, which on these hedging
    # accounts would open a second position.
    closes = [e for e in sent(legs) if e.get('action') == 'close']
    assert {str(e['ticket']) for e in closes} == held


def test_while_LIVE_a_manual_trade_goes_on_beside_the_Algos(ready):
    """Was: while LIVE a manual order was refused. Now it is taken, it
    is the trader's, and the Algo manages only its own."""
    config, pair, legs = ready
    pair.order_type = OrderType.MARKET
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [algo_trade] = coordinator.book.positions(pair.key)
    assert algo_trade.source == ALGO_SOURCE

    # A manual SELL beside it: taken, its own position, the trader's.
    md = coordinator.market[pair.key]
    answer = coordinator.click(pair.key, SpreadSide.SELL, md['short_spread'])
    assert answer.get('ok'), answer
    [manual] = [p for p in coordinator.book.positions(pair.key)
                if p is not algo_trade]
    assert manual.source == MANUAL and manual.side is SpreadSide.SELL
    assert coordinator.algos.owned(pair.key) == {algo_trade.position_id}
    # The Algo's panel reads its own trade only.
    coordinator.poll_once()
    assert manual.is_open and algo_trade.is_open
    block = coordinator.snapshot()['pairs'][pair.key]['algo_block']
    assert [r['position_id'] for r in block['positions']] == \
        [algo_trade.position_id]

    # The Algo's target is reached: it closes ITS trade, not the manual,
    # though the manual one (sold at the same price) is past the same
    # level.
    quote_b(legs, BACK)
    coordinator.poll_once()
    assert not algo_trade.is_open
    assert manual.is_open
    assert coordinator.book.positions(pair.key) == [manual]
    coordinator.poll_once()
    assert manual.is_open                       # still not the Algo's

    # The CONTROL: handed the same position, the Algo does close it.
    manual.source = ALGO_SOURCE
    coordinator.algos._runs[pair.key].mine.add(manual.position_id)
    coordinator.poll_once()
    assert not manual.is_open


def test_a_click_under_LIVE_sends_what_it_sends_with_the_Algo_off(ready):
    """The click path does not change under LIVE: the same click, with
    the Algo off and then LIVE (holding nothing, on a quiet market), is
    indistinguishable at the broker."""
    config, pair, legs = ready
    pair.order_type = OrderType.MARKET

    def click_once(algo_live):
        coordinator = engine(config, legs)
        if algo_live:
            live(coordinator, pair)
            coordinator.poll_once()
            assert coordinator.algos.mode(pair.key) == 'LIVE'
            assert coordinator.book.positions(pair.key) == []
        legs['acct_a'].broker.sent.clear()
        legs['acct_b'].broker.sent.clear()
        answer = coordinator.click(pair.key, SpreadSide.BUY,
                                   coordinator.market[pair.key]['long_spread'])
        orders = [dict(e) for e in sent(legs)]
        for entry in orders:
            entry.pop('comment', None)          # carries a unique id
        return answer.get('ok'), orders

    off = click_once(False)
    assert off[0] is True and off[1]
    assert click_once(True) == off


def test_a_manual_opposite_click_never_closes_the_Algos_trade(ready):
    config, pair, legs = ready
    pair.order_type = OrderType.MARKET
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [algo_trade] = coordinator.book.positions(pair.key)
    quantity = algo_trade.quantity

    md = coordinator.market[pair.key]
    answer = coordinator.click(pair.key, SpreadSide.BUY, md['long_spread'])
    assert answer.get('ok') and not answer.get('closed'), answer
    assert algo_trade.is_open and algo_trade.quantity == quantity
    [manual] = [p for p in coordinator.book.positions(pair.key)
                if p is not algo_trade]
    assert manual.side is SpreadSide.BUY and manual.source == MANUAL

    # The CONTROL: a second opposite click covers the MANUAL one.
    md = coordinator.market[pair.key]
    answer = coordinator.click(pair.key, SpreadSide.SELL, md['short_spread'])
    assert answer.get('ok') and answer.get('closed') == [manual.position_id]
    assert not manual.is_open and algo_trade.is_open


def test_CLOSE_ALL_closes_the_Algos_trade_and_the_manual_one(ready,
                                                             tmp_path):
    config, pair, legs = ready
    pair.order_type = OrderType.MARKET
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.SELL,
                             md['short_spread']).get('ok')
    held = coordinator.book.positions(pair.key)
    assert len(held) == 2
    tickets = {(leg, str(p['ticket'])) for leg in ('acct_a', 'acct_b')
               for p in legs[leg].broker.open_positions()}
    assert len(tickets) == 4
    runner = CommandRunner(coordinator, str(tmp_path / 'c.jsonl'),
                           str(tmp_path / 'r.json'))
    result = runner._do_flatten_pair({'pair': pair.key})
    assert result['closed'] == 2 and result['failed'] == []
    assert coordinator.book.positions(pair.key) == []
    # By TICKET, every one of them.
    closes = {(leg, str(e['ticket'])) for leg in ('acct_a', 'acct_b')
              for e in legs[leg].broker.sent if e.get('action') == 'close'}
    assert closes == tickets


def test_LIVE_goes_on_beside_a_manual_position_and_leaves_it_alone(ready):
    """Was: LIVE refused on a ladder holding a manual position."""
    config, pair, legs = ready
    pair.order_type = OrderType.MARKET
    coordinator = engine(config, legs)
    md = coordinator.market[pair.key]
    assert coordinator.click(pair.key, SpreadSide.SELL,
                             md['short_spread']).get('ok')
    [manual] = coordinator.book.positions(pair.key)
    live(coordinator, pair)
    assert coordinator.algos.owned(pair.key) == set()      # not adopted
    # The spread stretches: the Algo, flat of its own, enters BESIDE it.
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    held = coordinator.book.positions(pair.key)
    assert len(held) == 2 and manual in held
    [algo_trade] = [p for p in held if p is not manual]
    assert algo_trade.source == ALGO_SOURCE
    # ...and back: the Algo closes its own; the manual stays.
    quote_b(legs, BACK)
    coordinator.poll_once()
    coordinator.poll_once()
    assert manual.is_open and manual.source == MANUAL
    assert not algo_trade.is_open


def test_LIVE_goes_on_while_a_working_order_rests(ready):
    """Was: LIVE refused while a working order rested."""
    config, pair, legs = ready
    pair.order_type = OrderType.LIMIT
    coordinator = engine(config, legs)
    md = coordinator.market[pair.key]
    coordinator.click(pair.key, SpreadSide.BUY, md['short_spread'] - 1.0)
    [order] = coordinator.book.orders(pair.key)
    live(coordinator, pair)
    coordinator.poll_once()
    assert coordinator.book.orders(pair.key) == [order]     # left resting
    assert order.is_working


def test_a_remote_order_is_still_refused_on_a_LIVE_ladder(ready):
    """Telegram never trades beside the Algo: a rest-only (remote)
    order on a LIVE ladder is refused on the engine, in words."""
    config, pair, legs = ready
    pair.order_type = OrderType.LIMIT
    coordinator = engine(config, legs)
    live(coordinator, pair)
    md = coordinator.market[pair.key]
    answer = coordinator.click(pair.key, SpreadSide.BUY,
                               md['short_spread'] - 1.0, rest_only=True)
    assert answer['ok'] is False and 'LIVE' in answer['reason']
    assert coordinator.book.orders(pair.key) == []
    # The CONTROL: the Algo off, the same remote order rests.
    coordinator.set_algo(pair.key, 'NONE')
    answer = coordinator.click(pair.key, SpreadSide.BUY,
                               md['short_spread'] - 1.0, rest_only=True)
    assert answer.get('ok'), answer
    assert coordinator.book.orders(pair.key)


def test_a_remote_order_never_rests_beside_an_Algo_position(ready):
    """A click never closes the Algo's position, so a remote "closing"
    order beside it would OPEN: refused, Algo LIVE or not."""
    config, pair, legs = ready
    pair.order_type = OrderType.LIMIT
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [algo_trade] = coordinator.book.positions(pair.key)
    coordinator.set_algo(pair.key, 'ALGO', mode='DRY_RUN',
                         off_action='manual')
    algo_trade.source = ALGO_SOURCE           # unmanaged, still the Algo's
    md = coordinator.market[pair.key]
    answer = coordinator.click(pair.key, SpreadSide.BUY,
                               md['short_spread'] - 1.0, rest_only=True)
    assert answer['ok'] is False and 'Algo position' in answer['reason']
    assert coordinator.book.orders(pair.key) == []
    # The CONTROL: the same position, the trader's - a closing order
    # from the phone rests.
    algo_trade.source = MANUAL
    answer = coordinator.click(pair.key, SpreadSide.BUY,
                               md['short_spread'] - 1.0, rest_only=True)
    assert answer.get('ok'), answer


def test_leaving_LIVE_with_a_position_asks_what_to_do_with_it(ready):
    config, pair, legs = ready
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [position] = coordinator.book.positions(pair.key)

    answer = coordinator.set_algo(pair.key, 'NONE')
    assert answer['ok'] is False and answer['choose'] == ['close', 'manual']
    assert coordinator.algos.mode(pair.key) == 'LIVE'      # nothing changed

    # Hand it to manual: still open, the trader's now, the Algo off.
    answer = coordinator.set_algo(pair.key, 'NONE', off_action='manual')
    assert answer['ok'] and position.is_open and position.source == MANUAL
    assert coordinator.algos.is_on(pair.key) is False


def test_leaving_LIVE_can_close_the_position_instead(ready):
    config, pair, legs = ready
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [position] = coordinator.book.positions(pair.key)
    answer = coordinator.set_algo(pair.key, 'ALGO', mode='DRY_RUN',
                                  off_action='close')
    assert answer['ok'] and not position.is_open
    assert coordinator.algos.mode(pair.key) == 'DRY_RUN'


def test_a_restart_shows_the_Algos_position_unmanaged_until_LIVE_again(
        ready, tmp_path):
    config, pair, legs = ready
    path = str(tmp_path / 'trader.db')
    first = engine(config, legs, store=Store(path))
    live(first, pair)
    quote_b(legs, STRETCH)
    first.poll_once()
    [held] = first.book.positions(pair.key)

    second = engine(config, legs, store=Store(path))
    second.recover()
    row = second.snapshot()['pairs'][pair.key]
    assert row['algo_on'] is False
    assert row['algo_unmanaged'] == [held.position_id]
    # Nothing manages it: the target is reached and nothing is sent.
    before = len(sent(legs))
    quote_b(legs, BACK)
    second.poll_once()
    assert len(sent(legs)) == before

    # LIVE again adopts it — and manages it on the next pass.
    live(second, pair)
    assert second.snapshot()['pairs'][pair.key]['algo_unmanaged'] == []
    second.poll_once()
    assert second.book.positions(pair.key) == []


def test_Algo_qty_is_the_Algos_own_size(ready):
    config, pair, legs = ready
    pair.algo_params = dict(QUIET, algo_qty=2)
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [position] = coordinator.book.positions(pair.key)
    assert position.quantity == 2
    assert {round(e['volume'], 6) for e in sent(legs)} == {0.2}


# -- the day's limits, and the pacing of failures ----------------------------


class FakeLive:
    """A live sink that records what it was asked and answers as told."""

    def __init__(self, enter_ok=True, leave_ok=True):
        self.entered, self.left = [], []
        self.enter_ok, self.leave_ok = enter_ok, leave_ok

    def enter(self, pair, side, quantity):
        self.entered.append((side, quantity))
        return ({'ok': True, 'position_id': f'P{len(self.entered)}'}
                if self.enter_ok else {'ok': False, 'reason': '10027 nope'})

    def leave(self, pair, position_id, reason):
        self.left.append((position_id, reason))
        return {'ok': self.leave_ok, 'reason': None if self.leave_ok
                else '10018 market closed'}


def test_a_refused_entry_is_not_resent_every_poll(ready):
    config, pair, legs = ready
    pair.algo_params = dict(QUIET, cooldown_min=5)
    clock = Clock()
    coordinator = engine(config, legs, clock=clock)
    live(coordinator, pair)
    fake = coordinator.algos.live = FakeLive(enter_ok=False)
    quote_b(legs, STRETCH)
    for _ in range(5):
        coordinator.poll_once()
    assert len(fake.entered) == 1
    body = coordinator.snapshot()['pairs'][pair.key]['algo_block']
    assert 'cooldown' in (body['blocked'] or '')
    # The control: after the cooldown it tries again.
    clock.now += 301
    coordinator.poll_once()
    assert len(fake.entered) == 2


def test_the_days_trade_limit_stops_entries_not_exits(ready):
    config, pair, legs = ready
    pair.algo_params = dict(QUIET, max_trades_day=1, cooldown_min=0)
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()                          # trade 1 on
    quote_b(legs, BACK)
    coordinator.poll_once()                          # ...and off: an exit
    assert coordinator.book.positions(pair.key) == []
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    body = coordinator.snapshot()['pairs'][pair.key]['algo_block']
    assert coordinator.book.positions(pair.key) == []
    assert "day's limit" in body['blocked']

    # The control: no limit, and the same stretch trades.
    pair.algo_params = dict(QUIET, max_trades_day=0, cooldown_min=0)
    coordinator.poll_once()
    assert len(coordinator.book.positions(pair.key)) == 1


def test_a_losing_run_and_the_daily_loss_stop_entries(ready):
    config, pair, legs = ready
    pair.algo_params = dict(QUIET, max_losses_row=2, daily_loss_limit=0)
    coordinator = engine(config, legs)
    live(coordinator, pair)
    coordinator.poll_once()                  # the Algo has seen its day
    run = coordinator.algos._runs[pair.key]
    run.day.update(losses_row=2)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    assert coordinator.book.positions(pair.key) == []
    assert 'in a row' in coordinator.snapshot()['pairs'][pair.key][
        'algo_block']['blocked']

    pair.algo_params = dict(QUIET, max_losses_row=0, daily_loss_limit=50)
    run.day.update(losses_row=0, pnl=-60.0)
    coordinator.poll_once()
    assert coordinator.book.positions(pair.key) == []
    assert 'limit' in coordinator.snapshot()['pairs'][pair.key][
        'algo_block']['blocked']

    # The control: both limits off, and it trades.
    pair.algo_params = dict(QUIET, max_losses_row=0, daily_loss_limit=0)
    coordinator.poll_once()
    assert len(coordinator.book.positions(pair.key)) == 1


def test_a_loss_is_counted_when_the_Algos_position_closes(ready):
    config, pair, legs = ready
    coordinator = engine(config, legs)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    [position] = coordinator.book.positions(pair.key)
    # Closed by hand at a loss: it still counts against the Algo's day.
    quote_b(legs, (4352.40, 4352.50))
    coordinator.executor.close_position(pair, position,
                                        coordinator.market[pair.key])
    coordinator.poll_once()
    day = coordinator.algos._runs[pair.key].day
    assert day['losses_row'] == 1 and day['pnl'] < 0


def test_a_failed_exit_is_retried_at_a_pace(ready):
    config, pair, legs = ready
    clock = Clock()
    coordinator = engine(config, legs, clock=clock)
    live(coordinator, pair)
    quote_b(legs, STRETCH)
    coordinator.poll_once()
    fake = coordinator.algos.live = FakeLive(leave_ok=False)
    quote_b(legs, BACK)
    for _ in range(5):
        coordinator.poll_once()
    assert len(fake.left) == 1
    clock.now += 5
    coordinator.poll_once()
    assert len(fake.left) == 2


# -- who owns what, across a restart ------------------------------------------


def test_ownership_survives_a_restart_and_LIVE_adopts_only_its_own(
        ready, tmp_path):
    config, pair, legs = ready
    pair.order_type = OrderType.MARKET
    path = str(tmp_path / 'trader.db')
    first = engine(config, legs, store=Store(path))
    live(first, pair)
    quote_b(legs, STRETCH)
    first.poll_once()
    [algo_trade] = first.book.positions(pair.key)
    md = first.market[pair.key]
    assert first.click(pair.key, SpreadSide.SELL, md['short_spread']).get('ok')
    [manual] = [p for p in first.book.positions(pair.key)
                if p.position_id != algo_trade.position_id]

    second = engine(config, legs, store=Store(path))
    second.recover()
    owners = {p.position_id: p.source for p in second.book.positions(pair.key)}
    assert owners == {algo_trade.position_id: ALGO_SOURCE,
                      manual.position_id: MANUAL}
    assert second.algos.is_on(pair.key) is False          # OFF after restart
    row = second.snapshot()['pairs'][pair.key]
    assert row['algo_unmanaged'] == [algo_trade.position_id]

    live(second, pair)
    assert second.algos.owned(pair.key) == {algo_trade.position_id}
    quote_b(legs, BACK)
    second.poll_once()
    second.poll_once()
    left = second.book.positions(pair.key)
    assert [p.position_id for p in left] == [manual.position_id]
    assert left[0].source == MANUAL


@pytest.mark.parametrize('stored', [None, '', 'algo', 'SOMETHING'])
def test_a_recovered_position_whose_owner_is_not_known_is_never_the_Algos(
        ready, tmp_path, stored):
    import sqlite3
    config, pair, legs = ready
    path = str(tmp_path / 'trader.db')
    first = engine(config, legs, store=Store(path))
    live(first, pair)
    quote_b(legs, STRETCH)
    first.poll_once()
    [held] = first.book.positions(pair.key)
    with sqlite3.connect(path) as db:
        db.execute('UPDATE positions SET source = ? WHERE position_id = ?',
                   (stored, held.position_id))

    second = engine(config, legs, store=Store(path))
    second.recover()
    [back] = second.book.positions(pair.key)
    assert back.source == MANUAL
    live(second, pair)
    assert second.algos.owned(pair.key) == set()
    quote_b(legs, BACK)
    second.poll_once()
    second.poll_once()
    assert back.is_open                          # the Algo never closes it


def test_CONTROL_a_recovered_position_tagged_ALGO_is_adopted(ready, tmp_path):
    import sqlite3
    config, pair, legs = ready
    path = str(tmp_path / 'trader.db')
    first = engine(config, legs, store=Store(path))
    live(first, pair)
    quote_b(legs, STRETCH)
    first.poll_once()
    [held] = first.book.positions(pair.key)
    with sqlite3.connect(path) as db:
        db.execute('UPDATE positions SET source = ? WHERE position_id = ?',
                   (ALGO_SOURCE, held.position_id))
    second = engine(config, legs, store=Store(path))
    second.recover()
    live(second, pair)
    assert second.algos.owned(pair.key) == {held.position_id}
    quote_b(legs, BACK)
    second.poll_once()
    assert second.book.positions(pair.key) == []
