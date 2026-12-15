"""The Algo sized by MONEY: Algo margin $ over what MT5 says one spread
ties up, in the dearer direction, rounded DOWN to 0.01 spread - worked
out on every poll, and the entry HELD while the margin is not priced.
Algo margin 0 is the Algo as it always was: Algo qty spreads."""

import pytest

from mt5trader import algo as algo_module
from test_algo_warmup import engine, give_history, stretch


def _price_margin(legs, per_lot):
    """Each fake terminal answers `order_calc_margin`: `per_lot` a lot,
    or None - a terminal that cannot price it."""
    for leg in legs.values():
        def margin_for(symbol, side, volume, price=None):
            return None if per_lot is None else float(per_lot) * float(volume)
        leg.broker.margin_for = margin_for


# -- the arithmetic -------------------------------------------------------------

@pytest.mark.parametrize('margin,per,qty', [
    (1000.0, 450.0, 2.22), (450.0, 450.0, 1.0), (30.0, 20.0, 1.5),
    (100.0, 3.0, 33.33)])
def test_the_size_is_rounded_down_so_it_never_ties_up_more(margin, per, qty):
    spreads, reason = algo_module.size_by_margin(margin, per)
    assert spreads == pytest.approx(qty) and reason is None
    assert spreads * per <= margin + 1e-9


def test_no_size_when_the_margin_is_unpriced_or_too_small():
    spreads, reason = algo_module.size_by_margin(500.0, None)
    assert spreads is None and 'not priced' in reason
    spreads, reason = algo_module.size_by_margin(1.0, 450.0)
    assert spreads is None and 'under one 0.01 spread' in reason


def test_a_negative_margin_is_refused_and_cleaned():
    assert algo_module.check_params({'algo_margin': -5})
    assert algo_module.clean_params({'algo_margin': -5})['algo_margin'] == 0.0


# -- in the engine ---------------------------------------------------------------

def test_the_live_algo_enters_with_the_size_its_margin_buys(config, pair,
                                                            legs):
    give_history(legs)
    _price_margin(legs, 5000.0)
    coordinator, pair, clock = engine(config, legs, {
        'warmup_min': 0, 'algo_qty': 1.0, 'algo_margin': 1500.0})
    per_spread = 5000.0 * pair.clip_lots_a + 5000.0 * pair.clip_lots_b
    expected = round(int(1500.0 / per_spread / 0.01 + 1e-9) * 0.01, 2)
    body = stretch(coordinator, legs, pair)
    [position] = coordinator.book.positions(pair.key)
    assert position.quantity == pytest.approx(expected)
    assert expected != 1.0                    # not the typed Algo qty
    size = coordinator.snapshot()['pairs'][pair.key]['algo_size']
    assert size['qty'] == pytest.approx(expected)
    assert size['per_spread'] == pytest.approx(per_spread)
    # The settings the form shows stay as typed - never the worked size.
    row = coordinator.snapshot()['pairs'][pair.key]
    assert row['algo_params']['algo_qty'] == 1.0


def test_unpriced_margin_holds_the_entry_and_says_why(config, pair, legs):
    """Neither the terminals nor a leverage estimate can price it: the
    entry waits, in words - never a guessed size."""
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {
        'warmup_min': 0, 'algo_qty': 1.0, 'algo_margin': 1500.0})
    coordinator.margin_detail = lambda pair, side=None: {}
    body = stretch(coordinator, legs, pair)
    assert coordinator.book.positions(pair.key) == []
    assert body['blocked'].startswith('Algo qty: ')
    assert 'not priced' in body['blocked']


def test_CONTROL_margin_off_the_algo_trades_algo_qty(config, pair, legs):
    """The same unpriced terminals, Algo margin 0: Algo qty, as always."""
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {
        'warmup_min': 0, 'algo_qty': 1.0, 'algo_margin': 0.0})
    real = coordinator.margin_detail
    coordinator.margin_detail = lambda pair, side=None: (
        {} if side is not None else real(pair))
    stretch(coordinator, legs, pair)
    [position] = coordinator.book.positions(pair.key)
    assert position.quantity == pytest.approx(1.0)
