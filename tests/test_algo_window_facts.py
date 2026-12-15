"""What the Algo window is told beyond the Algo's own numbers: each
leg's expiry, the spread a blocked signal would have gone at, and a log
line that says LIVE when an order is going out.

All display: nothing here decides or withholds an order.
"""

import logging
from datetime import datetime

from mt5trader import algo as algo_module
from mt5trader.algodesk import RecordingSink
from mt5trader.commands import CommandRunner
from mt5trader.config import DEFAULT_SETTINGS
from mt5trader.coordinator import Coordinator

from test_algo_warmup import engine, stretch
from test_algo_desk import give_history

NOW = datetime(2026, 12, 3, 12, 0)


def _coordinator(config, legs):
    coordinator = Coordinator(config, legs, sleep=lambda s: None)
    coordinator.session_clock.broker_now = lambda: NOW
    return coordinator


# -- expiry ---------------------------------------------------------------

def test_the_default_warning_is_ten_days():
    assert DEFAULT_SETTINGS['EXPIRY_WARN_DAYS'] == 10


def test_a_leg_inside_ten_days_carries_a_warning(config, pair, legs):
    """FxPro made #UKOil_F27 close-only before its date and every Algo
    entry came back 10044: the leg's expiry is on the screen, and red
    from ten days out, so that is seen coming."""
    pair.expiry_a = ''
    pair.meta_a = {}                                # spot: no expiry
    pair.expiry = '2026-12-10'                      # typed, 7 days
    out = _coordinator(config, legs).leg_expiry(pair)
    assert out['warn_days'] == 10
    assert out['a']['date'] is None and out['a']['days_left'] is None
    assert out['b'] == {'date': '2026-12-10', 'days_left': 7,
                        'source': 'typed', 'symbol': pair.symbol_b}
    assert out['warning'] == f'leg B {pair.symbol_b} expires in 7 days'


def test_CONTROL_a_leg_outside_the_warning_carries_none(config, pair, legs):
    pair.expiry = '2026-12-21'                      # 18 days
    out = _coordinator(config, legs).leg_expiry(pair)
    assert out['b']['days_left'] == 18
    assert out['warning'] is None


def test_MT5s_own_expiry_is_used_when_none_is_typed(config, pair, legs):
    pair.expiry = ''
    stamp = int(datetime(2026, 12, 1).timestamp()) + 12 * 3600
    pair.meta_b = dict(pair.meta_b or {}, expiry=stamp)
    out = _coordinator(config, legs).leg_expiry(pair)
    # Past its date: negative days, said as EXPIRED - never "0, fine".
    assert out['b']['source'] == 'MT5'
    assert out['b']['date'] == '2026-12-01'
    assert out['b']['days_left'] == -2
    assert 'EXPIRED' in out['warning']


def test_the_warning_follows_the_setting(config, pair, legs):
    pair.expiry = '2026-12-10'
    coordinator = _coordinator(config, legs)
    config.settings['EXPIRY_WARN_DAYS'] = 5
    assert coordinator.leg_expiry(pair)['warning'] is None
    config.settings['EXPIRY_WARN_DAYS'] = 7
    assert coordinator.leg_expiry(pair)['warning'] is not None


def test_the_setting_is_hot_and_blank_is_none():
    coerce = CommandRunner.HOT_SETTINGS['EXPIRY_WARN_DAYS']
    assert coerce('14') == 14.0
    assert coerce(None) is None
    assert coerce(-3) == 0.0


def test_the_snapshot_publishes_it(config, pair, legs):
    pair.expiry = '2026-12-10'
    coordinator = _coordinator(config, legs)
    coordinator.start()
    coordinator.poll_once()
    row = coordinator.snapshot()['pairs'][pair.key]
    assert row['leg_expiry']['b']['date'] == '2026-12-10'


# -- the spread on a blocked signal ---------------------------------------

def test_a_blocked_signal_carries_the_spread_it_would_have_gone_at(
        config, pair, legs):
    give_history(legs)
    coordinator, pair, clock = engine(config, legs, {'warmup_min': 90})
    body = stretch(coordinator, legs, pair)
    block = coordinator.snapshot()['pairs'][pair.key]['algo_block']
    last = block['last_blocked']
    assert last['side'] == 'SELL', last
    md = coordinator.snapshot()['pairs'][pair.key]['market']
    # A SELL goes on the bid: the short spread.
    assert last['spread'] == md['short_spread']
    assert 'warming up' in body['blocked']


# -- the log line ---------------------------------------------------------

INTENT = {'action': 'ENTER', 'side': 'SELL', 'reason': 'band', 'z': 2.6,
          'spread': 1.23}


def test_a_LIVE_signal_says_it_is_sending(caplog):
    with caplog.at_level(logging.INFO):
        RecordingSink().handle('K', INTENT, algo_module.LIVE)
    assert '(LIVE - sending)' in caplog.text
    assert 'nothing sent' not in caplog.text


def test_CONTROL_a_signals_run_says_nothing_is_sent(caplog):
    with caplog.at_level(logging.INFO):
        RecordingSink().handle('K', INTENT, algo_module.DRY_RUN)
    assert 'nothing sent' in caplog.text
    assert 'LIVE - sending' not in caplog.text
