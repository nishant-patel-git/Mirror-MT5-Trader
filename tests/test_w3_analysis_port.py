"""The Analysis and report figures ported from Stat_Arb_W3 / IBKR_StatArb.

Costs as a share of the gross, Sharpe / Sortino, the time-weighted
return with its monthly and annualised pace, the client's capital
deployed each day, trade notes, the Algo against the trader, volume at
open and at close, and a backtest over a window on the broker's clock.
Each figure that withholds a number has a control that shows it given.
"""

import datetime
import time

import pytest

from mt5trader import analysis, backtest, report
from mt5trader.database import Store


DAY = 86400.0
T0 = 1_700_006_400.0            # a UTC midnight


def trip(i, pnl, source='ALGO', gross=None, margin=100.0, day=None,
         held=1800.0):
    closed = T0 + (i if day is None else day) * DAY + 3600.0 * (i % 5 + 1)
    return {'position_id': f'T{i}', 'pair_key': 'oil', 'side': 'BUY',
            'source': source, 'opened_at': closed - held,
            'closed_at': closed, 'pnl': pnl,
            'gross_pnl': pnl if gross is None else gross,
            'margin': margin, 'held_sec': held,
            'pct_margin': None if not margin else pnl / margin * 100.0}


# -- 1. costs as a share of the gross ------------------------------------------

def test_costs_are_read_as_a_share_of_the_gross():
    journal = [{'position_id': 'P2', 'fees': 5.0, 'gross_pnl': -10.0,
                'pnl': -15.0},
               {'position_id': 'P1', 'fees': 4.0, 'gross_pnl': 40.0,
                'pnl': 36.0}]
    tally = analysis.attach_costs(journal, [], [])
    p2, p1 = journal
    # The desk's estimate (no deals on record): 4 of the 40 gross.
    assert p1['costs_pct_gross'] == 10.0
    # A move that lost has no share: a dash, not a negative percent.
    assert p2['costs_pct_gross'] is None
    assert tally['gross'] == 30.0 and tally['costs_pct_gross'] == 30.0


def test_CONTROL_an_unmeasured_gross_is_no_share_at_all():
    journal = [{'position_id': 'P1', 'fees': None, 'gross_pnl': None,
                'pnl': None}]
    tally = analysis.attach_costs(journal, [], [])
    assert journal[0]['costs_pct_gross'] is None
    assert tally['gross'] is None and tally['costs_pct_gross'] is None


def test_mt5s_own_commission_and_swap_are_the_costs_counted():
    position = {'position_id': 'P1', 'entry_width': 0.02,
                'spread_units': 100.0,
                'leg_a': {'position_tickets': ['11']},
                'leg_b': {'position_tickets': ['22']}}
    fills = [{'account': 'a', 'deal_id': '1', 'position_ticket': '11',
              'commission': -3.0, 'swap': -1.0, 'fee': 0.0},
             {'account': 'b', 'deal_id': '2', 'position_ticket': '22',
              'commission': -4.0, 'swap': 0.0, 'fee': 0.0}]
    journal = [{'position_id': 'P1', 'fees': 99.0, 'gross_pnl': 80.0,
                'pnl': 72.0}]
    analysis.attach_costs(journal, [position], fills)
    # 7 commission + 1 swap of 80 - the bid-ask (already in the gross)
    # is not counted again.
    assert journal[0]['charges'] == 8.0
    assert journal[0]['costs_pct_gross'] == 10.0


# -- 2 / 3. Sharpe, Sortino, the time-weighted return and its pace --------------

def test_the_time_weighted_return_chains_each_day_on_its_own_equity():
    trips = [trip(0, 100.0, day=0), trip(1, -50.0, day=1),
             trip(2, 105.0, day=2)]
    perf = analysis.performance(trips, 1000.0, now=T0 + 2.5 * DAY,
                                period_start=T0)
    # +10% on 1000, -50/1100, +105/1050: 1.1 x 0.954545 x 1.1 - 1.
    assert perf['days'] == 3
    assert perf['twr'] == pytest.approx(15.5, abs=0.001)
    month, year = analysis.scaled_returns(perf['twr'], 3)
    assert perf['monthly'] == month and perf['annual_pace'] == year
    # Under a year it is never annualised - only projected.
    assert perf['annualised'] is None
    assert perf['sharpe'] is not None and perf['sortino'] is not None
    assert perf['sharpe_se'] > 0
    assert perf['max_dd_pct'] == pytest.approx(50 / 1100 * 100, abs=0.001)
    assert perf['median_trade'] == 100.0 and perf['profit_factor'] == 4.1


def test_quiet_days_are_days_the_capital_was_there():
    """A day with no trade is a return of 0, not a day left out: the
    same two trades over a week read a lower Sharpe than over two days."""
    trips = [trip(0, 10.0, day=0), trip(1, 12.0, day=1)]
    short = analysis.performance(trips, 1000.0, now=T0 + 1.5 * DAY)
    week = analysis.performance(trips, 1000.0, now=T0 + 6.5 * DAY,
                                period_start=T0)
    assert short['days'] == 2 and week['days'] == 7
    assert week['sharpe'] < (short['sharpe'] or 1e9)


def test_sharpe_and_sortino_on_known_returns():
    returns = [0.01, -0.005, 0.02, -0.01]
    sharpe, sortino = analysis._ratios(returns)
    mean = sum(returns) / 4
    sd = (sum((r - mean) ** 2 for r in returns) / 3) ** 0.5
    down = ((0.005 ** 2 + 0.01 ** 2) / 4) ** 0.5
    assert sharpe == round(mean / sd, 2) and sortino == round(mean / down, 2)
    annual, _s, se = analysis.sharpe_annual(returns)
    assert annual == pytest.approx(round(mean / sd * 365 ** 0.5, 2), abs=0.01)
    assert se > 0


def test_without_a_starting_equity_the_returns_are_unmeasured_not_zero():
    trips = [trip(0, 100.0), trip(1, -50.0)]
    perf = analysis.performance(trips, None)
    for key in ('twr', 'sharpe', 'sortino', 'monthly', 'max_dd_pct'):
        assert perf.get(key) is None, key
    # The trade figures need no equity and are still there - the control.
    assert perf['win_rate'] == 50.0 and perf['expectancy'] == 25.0


def test_the_pace_is_compounded_and_capped_in_words():
    month, year = analysis.scaled_returns(1.13, 7)
    assert month == pytest.approx(5.00, abs=0.01)
    assert year == pytest.approx(79.66, abs=0.01)
    assert analysis.scaled_returns(None, 7) == (None, None)
    assert analysis.scaled_returns(5.0, 0) == (None, None)
    assert report.pace(123456.0) == '> +10,000%'
    assert report.pace(12.3456) == '+12.35%'


def _report_rows():
    rows = []
    for i, pnl in enumerate((12.0, -4.0, 9.0, 6.0)):
        opened = T0 + i * DAY + 3600
        rows.append({'position_id': f'p{i}', 'pair_key': 'oil',
                     'side': 'BUY', 'quantity': 1.0,
                     'source': 'ALGO' if i % 2 == 0 else 'MANUAL',
                     'opened_at': opened, 'closed_at': opened + 1800,
                     'entry_spread': 10.0, 'exit_spread': 10.0 + pnl / 10,
                     'spread_units': 10.0, 'realized_pnl': pnl - 1.0,
                     'entry_margin': 50.0, 'close_reason': 'closed'})
    return rows


def test_the_trader_report_carries_the_statistics():
    body = analysis.report(_report_rows(), now=T0 + 4 * DAY, capital=1000,
                           period_start=T0)
    page = report.render(body, {'oil': 'Oil'}, 7, None, T0 + 4 * DAY)
    assert 'Performance statistics' in page
    assert 'Sharpe · Sortino' in page and 'Sortino, annualised' in page
    assert 'Return, time-weighted (5 days)' in page
    assert 'Monthly, compounded' in page and 'projected from 5 days' in page


def test_CONTROL_no_capital_no_return_tile_figure():
    body = analysis.report(_report_rows(), now=T0 + 4 * DAY, capital=0)
    page = report.render(body, {'oil': 'Oil'}, 7, None, T0 + 4 * DAY)
    assert 'capital not set' in page
    assert body['performance'].get('twr') is None


def test_the_client_report_says_its_pace_and_its_sharpe():
    body = analysis.report(_report_rows(), now=T0 + 4 * DAY, capital=1000,
                           period_start=T0)
    page = report.render_client(body, 7, T0 + 4 * DAY)
    assert 'Monthly return' in page and 'Annualised return' in page
    assert 'a projection of the pace, not a forecast' in page
    assert 'Sharpe ratio' in page and 'Sortino' in page


# -- 4. the client report's capital deployed, each day -----------------------

def test_the_client_report_carries_the_capital_deployed_each_day():
    body = analysis.report(_report_rows(), now=T0 + 4 * DAY, capital=1000)
    page = report.render_client(body, 7, T0 + 4 * DAY)
    assert 'Capital<br><small>deployed</small>' in page
    assert 'Capital<br><small>utilised</small>' in page
    # One trade a day at $50 of margin: $50 deployed, 5.0% of $1,000.
    assert '$50.00' in page and '<td>5.0%</td>' in page
    # The client still never reads the word margin.
    text = page.split('</style>', 1)[1]
    assert 'margin' not in text.lower().replace('margin:', '')


def test_capital_deployed_is_the_most_at_once_not_the_sum():
    # Two trades the same day, one after the other: 100 deployed, not 200.
    # Two at once: 200.
    def t(opened, closed, margin=100.0):
        return {'pnl': 1.0, 'opened_at': opened, 'closed_at': closed,
                'margin': margin}
    base = time.mktime((2026, 3, 10, 9, 0, 0, 0, 0, -1))
    after = [t(base, base + 600), t(base + 900, base + 1500)]
    label = time.strftime('%a %d %b %Y', time.localtime(base))
    assert report._deployed(after, False)[label] == (200.0, 100.0)
    together = [t(base, base + 1500), t(base + 600, base + 1200)]
    assert report._deployed(together, False)[label] == (200.0, 200.0)


def test_CONTROL_no_margin_priced_is_a_dash_not_zero_deployed():
    rows = _report_rows()
    for r in rows:
        r['entry_margin'] = None
    body = analysis.report(rows, now=T0 + 4 * DAY, capital=1000)
    page = report.render_client(body, 7, T0 + 4 * DAY)
    assert '$0.00</td>' not in page
    assert '<td>—</td>' in page


# -- 5. trade notes -----------------------------------------------------------------

class _Position:
    def __init__(self, pid):
        self.pid = pid

    def to_dict(self):
        now = time.time()
        return {'position_id': self.pid, 'pair_key': 'A|B', 'side': 'SELL',
                'quantity': 1.0, 'opened_at': now - 600, 'closed_at': now - 60,
                'entry_spread': 1.0, 'exit_spread': 0.5, 'realized_pnl': 1.0,
                'spread_units': 1.0, 'order_type': 'MARKET',
                'close_reason': 'x', 'entry_slippage': 0.0,
                'exit_slippage': 0.0, 'click_to_on_ms': 0,
                'leg_a': {}, 'leg_b': {}}


def _app(tmp_path):
    import json
    from mt5trader.webapp import create_app
    status = tmp_path / 'status.json'
    status.write_text(json.dumps({'pairs': {}, 'accounts': {}}))
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'accounts': {}, 'pairs': {},
                                  'settings': {}}))
    db_path = str(tmp_path / 'mt5trader.db')
    app = create_app(str(status), str(tmp_path / 'c.jsonl'),
                     str(tmp_path / 'r.json'), str(config), db_path=db_path)
    return app, Store(db_path)


def test_a_trades_note_is_saved_read_back_and_cleared(tmp_path):
    app, db = _app(tmp_path)
    db.save_position(_Position('N1'))
    client = app.test_client()
    answer = client.post('/api/trade-note', json={
        'position_id': 'N1', 'note': '  Took profit too early  '}).get_json()
    assert answer['ok'] and answer['note'] == 'Took profit too early'
    journal = client.get('/api/analysis?days=0').get_json()['journal']
    [row] = [t for t in journal if t['position_id'] == 'N1']
    assert row['note'] == 'Took profit too early' and row['note_at']
    client.post('/api/trade-note', json={'position_id': 'N1', 'note': ''})
    assert db.notes() == {}
    assert client.post('/api/trade-note', json={
        'position_id': 'nope', 'note': 'x'}).status_code == 404


def test_a_note_is_kept_across_a_restart_and_capped(tmp_path):
    path = str(tmp_path / 'n.db')
    Store(path).set_note('P1', 'x' * 5000)
    assert len(Store(path).notes()['P1']) == Store.NOTE_LIMIT


def test_a_note_is_on_the_trader_report_and_never_the_clients():
    body = analysis.report(_report_rows(), now=T0 + 4 * DAY, capital=1000)
    body['journal'][0]['note'] = 'Entered early; spread kept widening'
    page = report.render(body, {'oil': 'Oil'}, 7, None, T0 + 4 * DAY)
    assert '“Entered early; spread kept widening”' in page
    client = report.render_client(body, 7, T0 + 4 * DAY)
    assert 'Entered early' not in client


# -- 7. the Algo against the trader ---------------------------------------------

def test_the_algo_and_the_trader_are_two_books():
    trips = [trip(0, 30.0, 'ALGO', gross=34.0), trip(1, -10.0, 'ALGO'),
             trip(2, 5.0, 'MANUAL', margin=None)]
    who = analysis.who_split(trips)
    assert who['ALGO']['count'] == 2 and who['ALGO']['won'] == 1
    assert who['ALGO']['net'] == 20.0 and who['ALGO']['win_rate'] == 50.0
    assert who['ALGO']['on_margin'] == 10.0          # 20 on 200 of margin
    # The trader's one trade had no margin priced: no return on it.
    assert who['MANUAL']['net'] == 5.0 and who['MANUAL']['on_margin'] is None


def test_CONTROL_a_side_with_no_trade_is_a_dash_not_zero():
    who = analysis.who_split([trip(0, 30.0, 'ALGO')])
    assert who['MANUAL']['count'] == 0 and who['MANUAL']['net'] is None


# -- 8. volume at open and at close ------------------------------------------------

def _deal(deal_id, entry, volume, price, at):
    return {'deal_id': deal_id, 'account': 'a', 'symbol': 'XAU',
            'pair_key': 'gold', 'leg': 'A', 'entry': entry,
            'volume': volume, 'price': price, 'broker_time_ms': at * 1000,
            'server_offset_s': 0}


def test_volume_is_split_into_opening_and_closing_deals():
    now = T0 + 3600
    fills = [_deal('1', 'open', 1.0, 2000.0, now - 600),
             _deal('2', 'close', 1.0, 2010.0, now - 300),
             _deal('3', 'open', 0.5, 2005.0, now - 100)]
    out = analysis.notional_traded(fills, {('a', 'XAU'): 100.0}, now)
    week = out['total']['7d']
    assert week['open'] == {'notional': 300250.0, 'lots': 1.5, 'fills': 2,
                            'unpriced': 0}
    assert week['close']['notional'] == 201000.0
    assert week['close']['lots'] == 1.0
    assert week['notional'] == 501250.0             # both, as before


def test_CONTROL_an_unpriced_deal_is_counted_not_priced_at_open():
    now = T0 + 3600
    fills = [_deal('1', 'open', 1.0, 2000.0, now - 600)]
    out = analysis.notional_traded(fills, {}, now)
    week = out['total']['7d']
    assert week['open']['fills'] == 1 and week['open']['unpriced'] == 1
    assert week['open']['notional'] == 0.0 and week['unpriced'] == 1


def test_the_trader_report_shows_volume_at_open_and_close():
    body = analysis.report(_report_rows(), now=T0 + 4 * DAY, capital=1000)
    body['volume'] = {'fills': 3, 'lots': 2.5, 'notional': 500.0,
                      'unpriced': 0, 'window': [T0, T0 + DAY],
                      'open': {'fills': 2, 'lots': 1.5, 'notional': 300.0},
                      'close': {'fills': 1, 'lots': 1.0, 'notional': 200.0}}
    page = report.render(body, {'oil': 'Oil'}, 7, None, T0 + 4 * DAY)
    assert 'Volume traded' in page
    assert 'At open (opening deals)' in page and '$300' in page
    assert 'At close (closing deals)' in page and '$200' in page
    hidden = report.render(body, {'oil': 'Oil'}, 7, None, T0 + 4 * DAY,
                           pnl='hide')
    assert 'At open (opening deals)' in hidden and '$300' not in hidden


# -- 9. a backtest over a window on the broker's clock ------------------------------

def test_mae_and_mfe_are_the_worst_and_best_along_the_way():
    rows = [(0, 10.0), (900, 10.30), (1800, 9.80), (2700, 9.90)]
    trades = [{'side': 'SELL', 'opened_at': 0, 'closed_at': 2700,
               'entry': 10.0, 'exit': 9.90},
              {'side': 'BUY', 'opened_at': 1800, 'closed_at': 2700,
               'entry': 9.80, 'exit': 9.90}]
    backtest.excursions(trades, rows, k=1000.0, quantity=1.0)
    short, long_ = trades
    assert short['mae_points'] == pytest.approx(-0.30)
    assert short['mfe_points'] == pytest.approx(0.20)
    assert short['mae'] == pytest.approx(-300.0)
    assert short['duration_sec'] == 2700
    assert long_['mae_points'] == 0.0                      # CONTROL
    assert long_['mfe_points'] == pytest.approx(0.10)
    unpriced = [dict(trades[0])]
    backtest.excursions(unpriced, rows, k=None)
    assert unpriced[0]['mae'] is None                   # not $0


def _broker_text(epoch, offset):
    return datetime.datetime.fromtimestamp(
        epoch + offset, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M')


def test_a_window_counts_only_trades_entered_inside_it(config, pair, legs):
    from mt5trader.coordinator import Coordinator
    from test_algo_desk import Clock, OFFSET
    from test_backtest import give_reverting_history
    give_reverting_history(legs, count=600)
    clock = Clock()
    coordinator = Coordinator(config, legs, sleep=lambda s: None,
                              clock=clock)
    coordinator.start()
    coordinator.poll_once()
    whole = coordinator.algo_backtest(pair.key, days=7)
    assert whole['ok'], whole
    opened = sorted(t['opened_at'] for t in whole['trades'])
    assert len(opened) >= 3, whole['summary']
    start = opened[len(opened) // 2] - 1
    start -= start % 60
    answer = coordinator.algo_backtest(
        pair.key, start=_broker_text(start, OFFSET),
        end=_broker_text(clock.now + 120, OFFSET))
    assert answer['ok'], answer
    inside = [t['opened_at'] for t in answer['trades']]
    assert inside and all(at >= start for at in inside)
    assert len(inside) < len(opened)                         # CONTROL
    assert answer['summary']['trades'] == len(inside)
    assert answer['window']['from'] == pytest.approx(start)
    assert all('mae_points' in t for t in answer['trades'])
    # A backtest only: nothing was sent.
    assert legs['acct_a'].broker.sent == [] and legs['acct_b'].broker.sent == []


@pytest.mark.parametrize('start, end, words', [
    ('', '2026-12-01T09:00', 'needs a start'),
    ('yesterday', None, 'not a date and time'),
    ('2026-12-01T10:00', '2026-12-01T09:00', 'ends before it starts'),
])
def test_CONTROL_a_bad_window_is_refused_in_words(start, end, words):
    from mt5trader.coordinator import backtest_window
    with pytest.raises(ValueError, match=words):
        backtest_window(start, end, 1e10, 0)


def test_a_window_needs_the_brokers_clock_measured():
    from mt5trader.coordinator import backtest_window
    with pytest.raises(ValueError, match='not measured'):
        backtest_window('2026-12-01T09:00', None, 1e10, None)
    # CONTROL: measured, the same window is placed - at the broker's
    # 09:00, which is 06:00 UTC on a UTC+3 server.
    begin, _end = backtest_window('2026-12-01T09:00', None, 1e10, 3 * 3600)
    assert begin == datetime.datetime(
        2026, 12, 1, 6, tzinfo=datetime.timezone.utc).timestamp()
