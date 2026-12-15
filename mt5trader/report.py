"""The printable trading report: the Analysis tab's record as one
document - the logo, the headline returns, the split
by ladder and by who traded, and every closed trade - laid out for A4
landscape and the browser's Print / Save as PDF.

Built from `analysis.report`, the same numbers the tab shows. It works
out nothing of its own beyond sums of those rows.

THE LOGO: a file named `report_logo.png` (or .svg, .jpg, .jpeg, .webp)
beside config.json, embedded in the page; without one, the Nexus mark.
"""

import base64
import calendar
import html
import os
import re
import time

LOGO_NAMES = ('report_logo.svg', 'report_logo.png', 'report_logo.jpg',
              'report_logo.jpeg', 'report_logo.webp')
LOGO_TYPES = {'.svg': 'image/svg+xml', '.png': 'image/png',
              '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
              '.webp': 'image/webp'}

NEXUS_MARK = (
    '<svg class="mark" viewBox="0 0 16 16" xmlns="http://www.w3.org/2000/svg">'
    '<rect x="4" y="7.2" width="8" height="1.6" fill="#1a1a1a"/>'
    '<circle cx="4.6" cy="8" r="2.6" fill="#2f6fb0"/>'
    '<circle cx="11.4" cy="8" r="2.6" fill="#c0342f"/></svg>')

DASH = '—'
MASK = '•••••'

#: How the money a trade made is shown: in full, masked (the column is
#: there, the dollars are dots) or hidden (the columns are left out).
#: The percentages - on margin, on capital, the win rate - stay either
#: way: a report can be shared without saying how much was traded.
PNL_MODES = ('show', 'mask', 'hide')


def logo_html(folder):
    """The trader's own logo, embedded, or the Nexus mark."""
    for name in LOGO_NAMES:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            try:
                with open(path, 'rb') as f:
                    data = base64.b64encode(f.read()).decode('ascii')
            except OSError:
                continue
            kind = LOGO_TYPES[os.path.splitext(name)[1].lower()]
            return (f'<img class="logo" alt="logo" '
                    f'src="data:{kind};base64,{data}">')
    return NEXUS_MARK


def _joints(text):
    """A ladder's name, escaped, that may break onto the next line only
    at its joints - after a '|' or '_' - never in the middle of a word."""
    return _e(text).replace('|', '|<wbr>').replace('_', '_<wbr>')


def _e(text):
    return html.escape(str(text))


def money(x, sign=True):
    if x is None:
        return DASH
    x = round(x, 2) + 0.0
    s = f'${abs(x):,.2f}'
    if not sign:
        return s
    return ('+' if x > 0 else ('−' if x < 0 else '')) + s


def pct(x, places=2):
    if x is None:
        return DASH
    return ('+' if x > 0 else ('−' if x < 0 else '')) + \
        f'{abs(x):.{places}f}%'


def tone(x):
    return '' if not x else ('up' if x > 0 else 'down')


def spread(x):
    if x is None:
        return DASH
    text = f'{x:.4f}'.rstrip('0')
    whole, _, frac = text.partition('.')
    return whole + '.' + frac.ljust(2, '0')


def pace(x, places=2):
    """A projected return: as `pct`, but past +-10,000% it says so
    rather than print a number no one can read - a short period's pace
    compounded to a year can run to dozens of digits."""
    if x is not None and abs(x) >= 10000:
        return ('> +' if x > 0 else '< −') + '10,000%'
    return pct(x, places)


def ratio_pair(a, b):
    def one(x):
        return DASH if x is None else f'{x:.2f}'
    return f'{one(a)} · {one(b)}'


def sharpe_words(perf):
    """Under the Sharpe: what it is measured on, how sure it is, and -
    with too few days to read much into it - that it is indicative."""
    days = perf.get('days') or 0
    se = perf.get('sharpe_se')
    if perf.get('sharpe') is None:
        return 'daily, annualised - too few days to measure'
    words = f'daily on equity, annualised · ±{se:.2f} · {days} days'
    return words + (' · indicative under 90 days' if days < 90 else '')


def stats_panel(perf, d, gross, costs, hide, cash):
    """PERFORMANCE STATISTICS, the way an allocator reads a track
    record: returns, risk and trades side by side."""
    if not perf.get('trades'):
        return ''

    def row(label, value, cls=''):
        return (f'<tr><td class="l">{label}</td>'
                f'<td class="{cls}">{value}</td></tr>')

    def num(x, digits=2):
        return DASH if x is None else f'{x:.{digits}f}'
    annual = perf.get('annualised')
    returns = ''.join([
        row('Gross return, time-weighted, before commission',
            pct(perf.get('twr_gross'), 2), tone(perf.get('twr_gross'))),
        row('Return, time-weighted' + (f' ({perf["days"]} days)'
                                       if perf.get('days') else ''),
            pct(perf.get('twr'), 2), tone(perf.get('twr'))),
        row('Monthly, compounded', pace(perf.get('monthly'), 2),
            tone(perf.get('monthly'))),
        row('Annualised', (pct(annual, 1) if annual is not None
                           else pace(perf.get('annual_pace'), 1)
                           + (f' <small>projected from {perf["days"]} '
                              'days</small>' if perf.get('days') else '')),
            tone(annual if annual is not None else perf.get('annual_pace'))),
        row('Best day', pct(perf.get('best_day'), 2),
            tone(perf.get('best_day'))),
        row('Worst day', pct(perf.get('worst_day'), 2),
            tone(perf.get('worst_day'))),
        row('Days in profit', DASH if perf.get('positive_days') is None
            else f'{perf["positive_days"]:.0f}% of '
                 f'{perf.get("traded_days") or 0} trading days'),
        row('Days measured', str(perf.get('days') or 0))])
    risk = ''.join([
        row('Sharpe, annualised', num(perf.get('sharpe')) + (
            '' if perf.get('sharpe_se') is None
            else f' <small>±{perf["sharpe_se"]:.2f}</small>')),
        row('Sortino, annualised', num(perf.get('sortino'))),
        row('Volatility, annualised', pct(perf.get('volatility'), 1)),
        row('Max drawdown, of equity', DASH if perf.get('max_dd_pct') is None
            else pct(-perf['max_dd_pct'], 2),
            'down' if perf.get('max_dd_pct') else ''),
        row('Return ÷ max drawdown', num(perf.get('return_over_dd'))),
        row('Deepest point inside a trade', DASH if d.get(
            'open_max_pct_capital') is None
            else pct(-d['open_max_pct_capital'], 2), 'down')])
    trades = ''.join([
        row('Trades · win rate', f'{perf.get("trades")} · '
            + (DASH if perf.get('win_rate') is None
               else f'{perf["win_rate"]:.1f}%')),
        row('Profit factor · payoff', num(perf.get('profit_factor')) + ' · '
            + num(perf.get('payoff'))),
        row('On margin, weighted', pct(perf.get('margin_weighted'), 2),
            tone(perf.get('margin_weighted'))),
        row('Median trade on margin', pct(perf.get('median_on_margin'), 2),
            tone(perf.get('median_on_margin'))),
        '' if hide else row('Mean · median trade',
                            cash(perf.get('expectancy')) + ' · '
                            + cash(perf.get('median_trade'))),
        '' if hide else row('Gross P&amp;L · costs', cash(gross) + ' · '
                            + cash(costs, sign=False)),
        row('Costs, of gross', DASH if not gross or gross <= 0
            or costs is None else f'{costs / gross * 100.0:.1f}%'),
        row('Median time held', held(perf.get('median_held')))])
    return ('<section class="panel stats"><h2>Performance statistics '
            '<small>daily returns on the equity, risk-free 0, calendar '
            'days annualised by √365</small></h2><div class="cols">'
            f'<table><thead><tr><th class="l" colspan="2">Returns</th></tr>'
            f'</thead><tbody>{returns}</tbody></table>'
            f'<table><thead><tr><th class="l" colspan="2">Risk</th></tr>'
            f'</thead><tbody>{risk}</tbody></table>'
            f'<table><thead><tr><th class="l" colspan="2">Trades</th></tr>'
            f'</thead><tbody>{trades}</tbody></table></div></section>')


def window_text(window):
    """'20 Nov 2026 14:05 – 27 Nov 2026 19:10 (7.2 days) · ' - the time
    frame a figure covers, or '' when it is not known."""
    if not window or window[0] is None or window[1] is None:
        return ''
    since, until = window
    stamp = '%d %b %Y %H:%M'
    days = max(0.0, (until - since) / 86400.0)
    return (f'<b>{time.strftime(stamp, time.localtime(since))} – '
            f'{time.strftime(stamp, time.localtime(until))}</b> '
            f'({days:.1f} days) · ')


def volume_html(v, pnl='show'):
    """VOLUME TRADED over the report's period, from the broker's own
    deals: the ones that OPENED a position and the ones that CLOSED one,
    lots and notional (lots x contract size x price). The money masked
    or left out as the report's P&L is; deals and lots always shown."""
    if not v or not v.get('fills'):
        return ''
    hide = pnl == 'hide'

    def cash(x, unpriced):
        if hide:
            return ''
        shown = MASK if pnl != 'show' else (
            DASH if x is None else f'${x:,.0f}')
        return f'<td>{shown}{"*" if unpriced else ""}</td>'

    def row(name, x, bold=False):
        x = x or {}
        tag = 'b' if bold else 'span'
        return (f'<tr><td class="l"><{tag}>{name}</{tag}></td>'
                f'<td>{x.get("fills") or 0}</td>'
                f'<td>{(x.get("lots") or 0):,.2f}</td>'
                + cash(x.get('notional'), x.get('unpriced')) + '</tr>')
    rows = (row('At open (opening deals)', v.get('open'))
            + row('At close (closing deals)', v.get('close'))
            + row('Total', v, True))
    note = ('<p class="tally">* some deals had no known contract size: '
            'counted, not priced.</p>' if v.get('unpriced') else '')
    return ('<section class="panel jr"><h2>Volume traded <small>'
            + window_text(v.get('window')) + 'every deal, both legs, '
            'opening and closing: 1 lot bought and sold to close is 2 lots '
            '· notional = lots × contract size × price</small></h2>'
            '<table class="journal volume"><thead><tr>'
            '<th class="l">Deals</th><th>Count</th><th>Lots</th>'
            + ('' if hide else '<th>Notional</th>') +
            '</tr></thead><tbody>' + rows + '</tbody></table>' + note +
            '</section>')


def held(seconds):
    if seconds is None:
        return DASH
    s = max(0, int(round(seconds)))
    h, m = s // 3600, (s % 3600) // 60
    return f'{h}h {m}m' if h else (f'{m}m {s % 60}s' if m else f'{s}s')


def clock(at, with_date=True):
    if not at:
        return DASH
    t = time.localtime(at)
    return time.strftime('%d %b %H:%M' if with_date else '%H:%M', t)


def size(value):
    if value is None:
        return DASH
    return f'{value:,.2f}'.rstrip('0').rstrip('.')


def side(value):
    return {'BUY': 'Long', 'SELL': 'Short'}.get(value, value or DASH)


def period_text(days):
    return {0: 'Whole record', 1: 'Last day', 7: 'Last 7 days',
            30: 'Last 30 days'}.get(int(days) if days == int(days) else -1,
                                     f'Last {days:g} days')


def equity_svg(trips, width=1000, height=190, cash=None):
    """The running net P&L, trade by trade, oldest first."""
    cash = cash or money
    points = [t['cum_pnl'] for t in trips if t.get('cum_pnl') is not None]
    if len(points) < 1:
        return ''
    values = [0.0] + points
    lo, hi = min(values), max(values)
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    pad = (hi - lo) * 0.1
    lo, hi = lo - pad, hi + pad
    left, right, top, bottom = 64, 12, 10, 24
    w, h = width - left - right, height - top - bottom

    def x(i):
        return left + w * i / max(1, len(values) - 1)

    def y(v):
        return top + h * (hi - v) / (hi - lo)

    line = ' '.join(f'{x(i):.1f},{y(v):.1f}' for i, v in enumerate(values))
    area = (f'{x(0):.1f},{y(0):.1f} ' + line +
            f' {x(len(values) - 1):.1f},{y(0):.1f}')
    ticks = []
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        ticks.append(f'<line x1="{left}" x2="{width - right}" '
                     f'y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                     f'<text x="{left - 6}" y="{y(v) + 3:.1f}" '
                     f'class="ax" text-anchor="end">'
                     f'{_e(cash(v))}</text>')
    labels = []
    step = max(1, len(points) // 12)
    for i in range(1, len(values)):
        if i % step == 0 or i == len(values) - 1:
            labels.append(f'<text x="{x(i):.1f}" y="{height - 6}" '
                          f'class="ax" text-anchor="middle">{i}</text>')
    dots = ''.join(
        f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="2.2" class="dot"/>'
        for i, v in enumerate(values) if i)
    return (f'<svg class="equity" viewBox="0 0 {width} {height}" '
            f'preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">'
            + ''.join(ticks) +
            f'<line x1="{left}" x2="{width - right}" y1="{y(0):.1f}" '
            f'y2="{y(0):.1f}" class="zero"/>'
            f'<polygon points="{area}" class="area"/>'
            f'<polyline points="{line}" class="line"/>' + dots +
            ''.join(labels) + '</svg>')


def _group(trips, key):
    out = {}
    for t in trips:
        if t.get('pnl') is None:
            continue
        row = out.setdefault(key(t), {'n': 0, 'wins': 0, 'net': 0.0,
                                      'fees': 0.0, 'held': 0.0})
        row['n'] += 1
        row['wins'] += 1 if t['pnl'] > 0 else 0
        row['net'] += t['pnl']
        row['fees'] += t.get('fees') or 0.0
        row['held'] += t.get('held_sec') or 0.0
    return out


def split_table(title, groups, cash=None, hide=False):
    if not groups:
        return ''
    cash = cash or money

    def money_cells(g):
        if hide:
            return ''
        return (f'<td class="{tone(g["net"])}">{cash(g["net"])}</td>'
                f'<td class="{tone(g["net"])}">{cash(g["net"] / g["n"])}</td>'
                f'<td>{cash(g["fees"], sign=False)}</td>')
    rows = ''.join(
        f'<tr><td class="l">{_joints(name)}</td><td>{g["n"]}</td>'
        f'<td>{g["wins"]} / {g["n"] - g["wins"]}</td>'
        f'<td>{100.0 * g["wins"] / g["n"]:.1f}%</td>'
        + money_cells(g) +
        f'<td>{held(g["held"] / g["n"])}</td></tr>'
        for name, g in sorted(groups.items()))
    return (f'<table class="split"><thead><tr><th class="l">{_e(title)}</th>'
            '<th>Trades</th><th>Won / lost</th><th>Win rate</th>' +
            ('' if hide else '<th>Net P&amp;L</th><th>Per trade</th>'
                             '<th>Commission</th>') +
            '<th>Avg held</th></tr></thead><tbody>' + rows +
            '</tbody></table>')


def render(body, names=None, days=7.0, pair_key=None, now=None,
           logo='', desk_name='Nexus', pnl='show', link=None):
    """The whole report as one HTML page. `pnl`: one of PNL_MODES.
    `link(mode)`: this report's address in that mode, for the toolbar."""
    pnl = pnl if pnl in PNL_MODES else 'show'
    hide = pnl == 'hide'

    def cash(x, sign=True):
        return money(x, sign) if pnl == 'show' else MASK
    names = names or {}
    now = time.time() if now is None else now
    s = body.get('summary') or {}
    d = body.get('drawdown') or {}
    trips = list(reversed(body.get('journal') or []))      # oldest first
    # What this desk trades, by its own ladders' names - on MT5.
    traded = sorted({names.get(t.get('pair_key'), t.get('pair_key'))
                     for t in trips if t.get('pair_key')})
    subtitle = ('Spread desk · MetaTrader 5' +
                (' · ' + ', '.join(traded[:4]) +
                 (f' +{len(traded) - 4} more' if len(traded) > 4 else '')
                 if traded else ''))
    priced = [t for t in trips if t.get('pnl') is not None]
    gross = sum(t['gross_pnl'] for t in priced
                if t.get('gross_pnl') is not None)
    fees = sum(t['fees'] for t in priced if t.get('fees') is not None)
    wins = [t['pnl'] for t in priced if t['pnl'] > 0]
    losses = [t['pnl'] for t in priced if t['pnl'] <= 0]
    avg_win = sum(wins) / len(wins) if wins else None
    avg_loss = sum(losses) / len(losses) if losses else None
    factor = (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 \
        else None
    span = ''
    if trips:
        first = min(t['opened_at'] or t['closed_at'] for t in trips)
        span = (time.strftime('%d %b %Y', time.localtime(first)) + ' – ' +
                time.strftime('%d %b %Y',
                              time.localtime(trips[-1]['closed_at'])))

    def name(key):
        return names.get(key) or key or DASH

    def tile(label, value, cls='', note=''):
        # A long value is set smaller rather than broken: a number split
        # across two lines is a number misread. Two values ("+$8,025.60 /
        # -$7,200.00") may still wrap at the space between them.
        longest = max((len(part) for part in re.sub(
            '<[^>]+>', '', value.replace('<br>', ' ')).split(' ')),
            default=0)
        size = ' sm' if longest > 10 else ''
        size = ' xs' if longest > 13 else size
        return (f'<div class="tile"><div class="tl">{label}</div>'
                f'<div class="tv {cls}{size}">{value}</div>'
                f'<div class="tn">{note}</div></div>')

    capital = s.get('capital')
    perf = body.get('performance') or {}
    tiles = ''.join([
        '' if hide else
        tile('Net P&amp;L', cash(s.get('net_pnl')), tone(s.get('net_pnl')),
             'after commission'),
        tile('Return' + (f' ({perf["days"]} days)' if perf.get('days')
                         else ''), pct(perf.get('twr'), 2),
             tone(perf.get('twr')),
             ('time-weighted · ' + (
                 f'{pct(perf["annualised"], 1)} a year'
                 if perf.get('annualised') is not None
                 else f'≈ {pace(perf.get("monthly"), 2)} a month at '
                      'this pace'))
             if perf.get('twr') is not None else 'capital not set'),
        tile('Sharpe · Sortino', ratio_pair(perf.get('sharpe'),
                                            perf.get('sortino')), '',
             sharpe_words(perf)),
        tile('Return on capital', pct(s.get('return_on_capital')),
             tone(s.get('return_on_capital')),
             (f'on {money(capital, sign=False)} managed' if pnl == 'show'
              else 'on the capital managed') if capital
             else 'capital not set'),
        tile('Return on margin', pct(s.get('return_on_margin')),
             tone(s.get('return_on_margin')),
             f'{s.get("margin_trades") or 0} trades with margin priced'),
        tile('Win rate', '' if s.get('win_rate') is None
             else f'{s["win_rate"]:.1f}%', '',
             f'{s.get("wins") or 0} won · {s.get("losses") or 0} lost'),
        tile('Trades closed', str(s.get('closed') or 0), '',
             f'{s.get("open") or 0} still open'),
        tile('Max drawdown', DASH if d.get('max') is None
             else (pct(-d['max'] / capital * 100.0) if hide and capital
                   else cash(-d['max'])), 'down' if d.get('max') else '',
             'worst fall from a peak' + (', of capital' if hide and capital
                                         else '')),
        tile('Deepest open DD', DASH if d.get('open_max') is None
             else (pct(-d['open_max_pct_capital'])
                   if hide and d.get('open_max_pct_capital') is not None
                   else cash(-d['open_max'])), 'down' if d.get('open_max')
             else '', 'worst point while a trade was open' + (
                 f", {pct(-d['open_max_pct_capital'])} of capital"
                 if d.get('open_max_pct_capital') is not None and not hide
                 and pnl == 'show' else '')),
        tile('Profit factor', f'{factor:.2f}' if factor else DASH, '',
             'won ÷ lost, in money') if hide else
        tile('Avg win / loss',
             f'<span class="up">{cash(avg_win)}</span><br>'
             f'<span class="down">{cash(avg_loss)}</span>', 'pair',
             'profit factor ' + (f'{factor:.2f}' if factor else DASH)),
        '' if hide else
        tile('Gross → commission', f'{cash(gross)}', '',
             f'commission {cash(fees, sign=False)}'),
    ])

    def cost(value, estimate=False):
        if value is None:
            return DASH
        # ~ : the desk's estimate, where MT5's deals are not recorded.
        return ('~' if estimate and pnl == 'show' else '') + \
            cash(value, sign=False)

    def commission(t):
        value = t.get('commission', t.get('fees'))
        if value is not None and t.get('costs_source') == 'MT5':
            value += t.get('fee') or 0.0
        return cost(value, t.get('costs_source') == 'estimate')

    def stacked(at):
        # The date over the time: one column narrower than a line each,
        # and a number is never split.
        text = clock(at)
        return text if text == DASH else text.replace(' ', '&nbsp;', 1) \
            .replace(' ', '<br>', 1)

    def cost_share(t):
        value = t.get('costs_pct_gross')
        return DASH if value is None else f'{value:.1f}%'

    rows = []
    for i, t in enumerate(trips, 1):
        rows.append(
            f'<tr><td>{t.get("trade_no") or i}</td>'
            f'<td>{stacked(t.get("opened_at"))}</td>'
            f'<td>{stacked(t.get("closed_at"))}</td>'
            f'<td class="l">{_joints(name(t.get("pair_key")))}</td>'
            f'<td>{side(t.get("side"))}</td>'
            f'<td>{"Algo" if t.get("source") == "ALGO" else "Manual"}</td>'
            f'<td>{size(t.get("quantity"))}</td>'
            f'<td>{spread(t.get("entry_spread"))} →<br>'
            f'{spread(t.get("exit_spread"))}</td>'
            f'<td>{held(t.get("held_sec"))}</td>'
            f'<td class="l">{_e(t.get("exit_reason") or DASH)}'
            + (f'<div class="jnote">“{_e(t["note"])}”</div>'
               if t.get('note') else '') + '</td>'
            + ('' if hide else
               f'<td>{cash(t.get("gross_pnl"))}</td>'
               f'<td>{cost(t.get("bid_ask"))}</td>'
               f'<td>{commission(t)}</td>'
               f'<td>{cost(t.get("swap"))}</td>')
            + f'<td>{cost_share(t)}</td>'
            + ('' if hide else
               f'<td class="{tone(t.get("pnl"))}"><b>{cash(t.get("pnl"))}</b>'
               '</td>') +
            f'<td class="{tone(t.get("pct_margin"))}">'
            f'{pct(t.get("pct_margin"))}</td>'
            f'<td class="{tone(t.get("pct_capital"))}">'
            f'{pct(t.get("pct_capital"), 3)}</td>'
            + ('' if hide else
               '<td>' + (DASH if t.get('notional') is None else
                         MASK if pnl != 'show' else
                         f'${t["notional"]:,.0f}') + '</td>'
               f'<td class="{tone(t.get("cum_pnl"))}">{cash(t.get("cum_pnl"))}'
               '</td>') +
            '</tr>')
    journal = ('<table class="journal"><thead><tr><th>Trade no</th>'
               '<th>Opened</th>'
               '<th>Closed</th><th class="l">Ladder</th><th>Side</th>'
               '<th>Who</th><th>Size</th><th>Spread in → out</th>'
               '<th>Held</th><th class="l">Exit</th>' +
               ('' if hide else '<th>Gross</th><th>Bid-ask</th>'
                                '<th>Commission</th><th>Swap</th>') +
               '<th class="nw">Costs %<br>of gross</th>' +
               ('' if hide else '<th>Net P&amp;L</th>') +
               '<th>On margin</th><th>On capital</th>' +
               ('' if hide else '<th>Notional value</th><th>Running</th>') +
               '</tr></thead><tbody>' +
               (''.join(rows) or '<tr><td colspan="20">No closed trade in '
                                 'this period.</td></tr>') +
               '</tbody></table>')

    tally = body.get('cost_tally') or {}
    cost_line = ''
    if not hide and (tally.get('trades') or tally.get('bid_ask_trades')):
        parts = [f'<b>Round trip costs</b> '
                 f'{cash(tally.get("round_trip"), sign=False)}',
                 f'<b>bid-ask</b> {cash(tally.get("bid_ask"), sign=False)} '
                 f'({tally.get("bid_ask_trades") or 0} trade(s), already in '
                 'the P&amp;L)',
                 f'<b>commission</b> '
                 f'{cash((tally.get("commission") or 0.0) + (tally.get("fee") or 0.0), sign=False)}',
                 f'<b>swap</b> {cash(tally.get("swap"), sign=False)}']
        if tally.get('costs_pct_gross') is not None:
            parts.append(f'<b>gross</b> {cash(tally.get("gross"))} = '
                         f'<b>commission and swap '
                         f'{tally["costs_pct_gross"]:.1f}% of gross</b>')
        if tally.get('measured'):
            parts.append(f'{tally["measured"]} trade(s) from MT5\u2019s own '
                         f'{tally.get("deals") or 0} deals')
        if tally.get('estimated'):
            parts.append(f'{tally["estimated"]} trade(s) estimated (~): '
                         'their deals are not on record')
        cost_line = '<p class="tally">' + ' · '.join(parts) + '</p>'

    def share(value, base):
        if value is None or not base:
            return DASH
        return pct(value / base * 100.0)
    ex_rows = []
    for r in reversed(body.get('excursion') or []):        # oldest first
        mae = None if r.get('mae') is None else -r['mae']
        mfe = r.get('mfe')
        ex_rows.append(
            f'<tr><td>{r.get("trade_no") or DASH}</td>'
            f'<td>{clock(r.get("closed_at"))}</td>'
            f'<td class="l">{_joints(name(r.get("pair_key")))}</td>'
            f'<td>{side(r.get("side"))}</td>'
            f'<td class="l">{_e(r.get("exit_reason") or DASH)}</td>'
            + ('' if hide else f'<td class="down">{cash(mae)}</td>') +
            f'<td class="{tone(mae)}">{share(mae, capital)}</td>'
            f'<td class="{tone(mae)}">{share(mae, r.get("margin"))}</td>'
            + ('' if hide else f'<td class="up">{cash(mfe)}</td>') +
            f'<td class="{tone(mfe)}">{share(mfe, capital)}</td>'
            f'<td class="{tone(mfe)}">{share(mfe, r.get("margin"))}</td>'
            + ('' if hide else
               f'<td class="{tone(r.get("pnl"))}">{cash(r.get("pnl"))}</td>')
            + '<td>' + (DASH if r.get('utilisation_pct') is None
                        else f'{r["utilisation_pct"]:.0f}%') + '</td></tr>')
    excursion = ''
    if ex_rows:
        excursion = (
            '<section class="panel jr"><h2>Worst and best points '
            '<small>MAE: the worst net P&amp;L while open · MFE: the best · '
            'each on the capital and on the margin the trade tied up'
            '</small></h2><table class="journal excursion"><thead><tr>'
            '<th>Trade no</th><th>Closed</th><th class="l">Ladder</th>'
            '<th>Side</th><th class="l">Exit</th>' +
            ('' if hide else '<th>MAE</th>') +
            '<th>MAE<br>% capital</th><th>MAE<br>% margin</th>' +
            ('' if hide else '<th>MFE</th>') +
            '<th>MFE<br>% capital</th><th>MFE<br>% margin</th>' +
            ('' if hide else '<th>Net P&amp;L</th>') +
            '<th>Kept</th></tr></thead><tbody>' + ''.join(ex_rows) +
            '</tbody></table></section>')

    by_pair = split_table('Ladder', _group(
        trips, lambda t: name(t.get('pair_key'))), cash=cash, hide=hide)
    by_who = split_table('Who traded', _group(
        trips, lambda t: 'Algo' if t.get('source') == 'ALGO' else 'Manual'),
        cash=cash, hide=hide)
    extremes = '' if hide else (
        f'<div><span>Best trade</span><b class="up">'
        f'{cash(d.get("best_trade"))}</b></div>'
        f'<div><span>Worst trade</span><b class="down">'
        f'{cash(d.get("worst_trade"))}</b></div>')
    modes = ''.join(
        f'<a class="{"on" if m == pnl else ""}" href="{_e(link(m))}">'
        f'{m.title()}</a>' for m in PNL_MODES) if link else ''

    charges = sum(t['charges'] for t in priced
                  if t.get('charges') is not None) if any(
        t.get('charges') is not None for t in priced) else None
    stats = stats_panel(perf, d, gross if priced else None, charges, hide,
                        cash)
    volume = volume_html(body.get('volume'), pnl)
    meta = [('Period', period_text(days) + (f' · {span}' if span
                                            else '')),
            ('Ladders', name(pair_key) if pair_key else 'Every ladder'),
            ('Capital managed', ((money(capital, sign=False)
                                  + (' (account balance)' if
                                     s.get('capital_source') == 'balance'
                                     else ''))
                                 if pnl == 'show' else 'not shown')
             if capital else 'not set'),
            ('Prepared', time.strftime('%d %b %Y, %H:%M',
                                       time.localtime(now)))]
    meta_html = ''.join(f'<div><span>{k}</span>{_e(v)}</div>'
                        for k, v in meta)

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(desk_name)} — Trading Report</title>
<style>{CSS}</style></head>
<body>
<div class="toolbar"><button onclick="window.print()">Print / Save as PDF</button>
{f'<span class="modes">Net P&amp;L: {modes}</span>' if modes else ''}
<span>A4 landscape. In the print dialog, turn on “Background graphics”
for the colours.</span></div>
<main>
<header class="head">
  <div class="brand">{logo}<div><div class="desk">{_e(desk_name)}</div>
  <h1>Trading Report</h1><div class="sub">{_e(subtitle)}</div></div></div>
  <div class="meta">{meta_html}</div>
</header>
<section class="tiles">{tiles}</section>
<section class="breakdown">
  <div class="panel"><h2>Breakdown</h2>{by_pair}{by_who}
  <div class="kv">{extremes}
  <div><span>Capital used / trade</span><b>{'' if s.get('capital_used_avg') is None else f"{s['capital_used_avg']:.1f}% avg · {s.get('capital_used_max') or 0:.1f}% max"}</b></div></div></div>
</section>
{stats}
<section class="panel jr"><h2>Trade journal <small>{len(trips)} closed
trade(s), oldest first</small></h2>{journal}{cost_line}</section>
{volume}
{excursion}
<footer class="notes"><b>Net P&amp;L</b> is the move of the spread at the
prices both legs filled at, less the commission per lot set in the
settings, both legs, both ends. <b>Bid-ask</b>: the round turn of both
legs' bid-ask when the trade was entered, times its size - already in
the P&amp;L, shown not charged again. <b>Commission</b> and <b>Swap</b>:
what MT5 booked on the trade's own deals (~ the desk's estimate where
they are not on record). <b>Costs % of gross</b>: commission and swap
as a share of what the spread move made (a dash where the move lost).
<b>Return</b>: time-weighted, each day's net over the equity at its
start, chained; <b>Sharpe</b> and <b>Sortino</b> from those daily
returns, calendar days, annualised by √365, risk-free 0 (± its standard
error). Deposits and withdrawals are not on the desk's record, so they
are not taken out. <b>On margin</b>:
net ÷ the margin both legs tied up at entry. <b>On capital</b>: net ÷
the capital managed. <b>Max drawdown</b>: the worst fall of the running
net from a peak, closed trades only. Swap (overnight financing) is not
included: MT5 books it on the positions separately. Built from
the desk’s own record of fills; past results do not promise future ones.
</footer>
</main></body></html>"""



#: Who a report is for. The TRADER's report is the desk's whole record;
#: the CLIENT's shows returns only - no ladder, instrument, side, size,
#: trade or count of trades, nothing that says what was traded or how
#: often.
AUDIENCES = ('trader', 'client')


def _periods(trips, days, now):
    """Closed P&L summed by day (a month or less) or by month, oldest
    first: [(label, pnl)]. Only the sums leave here - never a trade."""
    monthly = days <= 0 or days > 31
    fmt, label = ('%Y-%m', '%b %Y') if monthly else ('%Y-%m-%d',
                                                     '%a %d %b %Y')
    out = {}
    for t in trips:
        if t.get('pnl') is None or t.get('closed_at') is None:
            continue
        at = time.localtime(t['closed_at'])
        key = time.strftime(fmt, at)
        if key not in out:
            out[key] = [time.strftime(label, at), 0.0]
        out[key][1] += t['pnl']
    return monthly, [tuple(out[k]) for k in sorted(out)]


def _deployed(trips, monthly):
    """{period label: (margin, peak)} - the CAPITAL DEPLOYED in each
    period, as sums only (the period as `_periods` reads it, on this
    PC's clock):

    - `margin`: the margin of the trades that CLOSED in it, each counted
      once - what its result was earned on;
    - `peak`: the most margin tied up AT ONCE at any moment in it (a
      trade open across midnight counts in both days), so margin used
      twice in a row is not counted twice.

    A trade whose margin was not priced adds nothing to either - and a
    period with none priced reads as a dash, not as $0 deployed."""
    fmt, label = ('%Y-%m', '%b %Y') if monthly else ('%Y-%m-%d',
                                                     '%a %d %b %Y')
    closed = [t for t in trips if t.get('pnl') is not None
              and t.get('closed_at') is not None]
    out = {}
    for t in closed:
        at = time.localtime(t['closed_at'])
        key = time.strftime(fmt, at)
        row = out.setdefault(key, [time.strftime(label, at), 0.0, 0.0])
        row[1] += float(t.get('margin') or 0.0)
    for key, row in out.items():
        if monthly:
            y, m = (int(x) for x in key.split('-'))
            start = time.mktime((y, m, 1, 0, 0, 0, 0, 0, -1))
            end = time.mktime((y + (m == 12), m % 12 + 1, 1, 0, 0, 0, 0, 0,
                               -1))
        else:
            y, m, d = (int(x) for x in key.split('-'))
            start = time.mktime((y, m, d, 0, 0, 0, 0, 0, -1))
            end = time.mktime((y, m, d + 1, 0, 0, 0, 0, 0, -1))
        moves = []
        for t in closed:
            opened = t.get('opened_at') or t['closed_at']
            margin = float(t.get('margin') or 0.0)
            if not margin or opened >= end or t['closed_at'] < start:
                continue
            moves.append((max(opened, start), 1, margin))
            moves.append((min(t['closed_at'], end), 0, -margin))
        # A close and an open at the same moment: the close first - the
        # margin is freed before it is used again.
        level = peak = 0.0
        for _at, _kind, change in sorted(moves):
            level += change
            peak = max(peak, level)
        row[2] = peak
    return {row[0]: (round(row[1], 2), round(row[2], 2))
            for row in out.values()}


def render_client(body, days=7.0, now=None, logo='', desk_name='Nexus',
                  pnl='show', link=None):
    """The CLIENT's report: what the capital returned over the period,
    and how far it fell on the way. Nothing about what was traded, or
    how many times. `pnl` hides or masks the money as on the trader's
    report; the percentages stay."""
    pnl = pnl if pnl in PNL_MODES else 'show'
    hide = pnl == 'hide'

    def cash(x, sign=True):
        return money(x, sign) if pnl == 'show' else MASK
    now = time.time() if now is None else now
    s = body.get('summary') or {}
    d = body.get('drawdown') or {}
    trips = list(reversed(body.get('journal') or []))
    capital = s.get('capital') or 0.0

    def on_cap(x):
        return None if x is None or not capital else x / capital * 100.0
    monthly, periods = _periods(trips, days, now)
    best = max(periods, key=lambda p: p[1]) if periods else None
    worst = min(periods, key=lambda p: p[1]) if periods else None
    unit = 'month' if monthly else 'day'

    def tile(label, value, cls='', note=''):
        return (f'<div class="tile"><div class="tl">{label}</div>'
                f'<div class="tv {cls}">{value}</div>'
                f'<div class="tn">{note}</div></div>')
    dd_pct = d.get('max_pct_capital')
    perf = body.get('performance') or {}
    # The DAYS the return is over: the period's own, or - the whole
    # record - from the first trade's day to today.
    span_days = perf.get('days') or (int(round(days)) if days > 0 else None)
    from .analysis import scaled_returns
    ret = s.get('return_on_capital')
    monthly_ret, annual_ret = scaled_returns(ret, span_days)
    if annual_ret == float('inf'):
        annual_ret = 1e12
    tiles = ''.join([
        tile('Return on capital' + (f' ({span_days} days)' if span_days
                                    else ''), pct(ret), tone(ret),
             'after trading costs' if capital else 'capital not set'),
        tile('Monthly return', pace(monthly_ret), tone(monthly_ret),
             f'compounded from {span_days} days' if span_days
             and monthly_ret is not None else ''),
        tile('Annualised return', pace(annual_ret, 1), tone(annual_ret),
             (f'compounded from {span_days} days'
              + (' - a projection of the pace, not a forecast'
                 if span_days < 365 else ''))
             if span_days and annual_ret is not None else ''),
        tile('Sharpe ratio', DASH if perf.get('sharpe') is None
             else f"{perf['sharpe']:.2f}", '',
             'Sortino ' + (DASH if perf.get('sortino') is None
                           else f"{perf['sortino']:.2f}") + ' · '
             + sharpe_words(perf)),
        '' if hide else
        tile('Net P&amp;L', cash(s.get('net_pnl')), tone(s.get('net_pnl')),
             'after trading costs'),
        tile('Max drawdown', DASH if not d.get('max')
             else pct(-dd_pct) if dd_pct is not None
             else cash(-d['max']), 'down' if d.get('max') else '',
             'worst fall from a peak' + (
                 f', {cash(-d["max"])}' if d.get('max') and dd_pct is not None
                 and pnl == 'show' else '')),
        tile(f'Best {unit}', DASH if best is None else
             pct(on_cap(best[1])) if capital else cash(best[1]),
             tone(best and best[1]), _e(best[0]) if best else ''),
        tile(f'Worst {unit}', DASH if worst is None else
             pct(on_cap(worst[1])) if capital else cash(worst[1]),
             tone(worst and worst[1]), _e(worst[0]) if worst else ''),
    ])

    # CAPITAL DEPLOYED, each period: the most margin tied up at once,
    # that as a share of the capital managed, the return on it, and the
    # return on the margin of the trades closed - sums only.
    deployed = _deployed(trips, monthly)

    def share(value, base):
        return None if not base else value / base * 100.0
    rows, running = [], 0.0
    for label, value in periods:
        running += value
        _margin, peak = deployed.get(label, (0.0, 0.0))
        used = None if not peak or not capital else peak / capital * 100.0
        rows.append(
            f'<tr><td class="l">{_e(label)}</td>' +
            ('' if hide else
             f'<td class="{tone(value)}">{cash(value)}</td>') +
            f'<td class="{tone(value)}">{pct(on_cap(value))}</td>'
            + ('' if hide else
               f'<td>{cash(peak, sign=False) if peak else DASH}</td>') +
            f'<td>{DASH if used is None else f"{used:.1f}%"}</td>'
            f'<td class="{tone(value)}">{pct(share(value, peak))}</td>'
            f'<td class="{tone(running)}"><b>{pct(on_cap(running))}</b></td>'
            + ('' if hide else
               f'<td class="{tone(running)}">{cash(running)}</td>') +
            '</tr>')
    table = ('<table class="returns"><thead><tr>'
             f'<th class="l">{"Month" if monthly else "Day"}</th>' +
             ('' if hide else '<th>Net P&amp;L</th>') +
             '<th>Return<br><small>on capital</small></th>' +
             ('' if hide else '<th>Capital<br><small>deployed</small></th>') +
             '<th>Capital<br><small>utilised</small></th>'
             '<th>Return on capital<br><small>deployed</small></th>'
             '<th>Cumulative return</th>' +
             ('' if hide else '<th>Cumulative P&amp;L</th>') +
             '</tr></thead><tbody>' +
             (''.join(rows) or '<tr><td colspan="8">No result in this '
                               'period.</td></tr>') + '</tbody></table>')
    modes = ''.join(
        f'<a class="{"on" if m == pnl else ""}" href="{_e(link(m))}">'
        f'{m.title()}</a>' for m in PNL_MODES) if link else ''
    start = None if days <= 0 else now - days * 86400.0
    span = '' if start is None else (
        time.strftime('%d %b %Y', time.localtime(start)) + ' – ' +
        time.strftime('%d %b %Y', time.localtime(now)))
    meta = [('Period', period_text(days) + (f' · {span}' if span else '')),
            ('Capital managed', (money(capital, sign=False)
                                 if pnl == 'show' else 'not shown')
             if capital else 'not set'),
            ('Prepared', time.strftime('%d %b %Y, %H:%M',
                                       time.localtime(now)))]
    meta_html = ''.join(f'<div><span>{k}</span>{_e(v)}</div>'
                        for k, v in meta)
    css = CSS.replace('Trading Report', 'Performance Report')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(desk_name)} — Performance Report</title>
<style>{css}</style></head>
<body>
<div class="toolbar"><button onclick="window.print()">Print / Save as PDF</button>
{f'<span class="modes">Net P&amp;L: {modes}</span>' if modes else ''}
<span>Client report: returns only, no trade details. A4 landscape.</span></div>
<main>
<header class="head">
  <div class="brand">{logo}<div><div class="desk">{_e(desk_name)}</div>
  <h1>Performance Report</h1><div class="sub">Returns on the capital
  managed</div></div></div>
  <div class="meta">{meta_html}</div>
</header>
<section class="tiles client">{tiles}</section>
<section class="panel"><h2>Returns by {unit}</h2>{table}</section>
<footer class="notes"><b>Return</b> is the net result after trading
costs, divided by the capital managed. <b>Cumulative return</b> adds
each {unit}'s return. <b>Capital deployed</b>: the most capital the
positions tied up with the brokers at any one moment in the {unit};
<b>capital utilised</b> is that as a % of the capital managed;
<b>return on capital deployed</b> is the net over it. <b>Monthly</b> and
<b>annualised</b> returns compound the period's return - a projection
of its pace, not a forecast. <b>Sharpe</b> is the average daily return
on the equity over its standard deviation, <b>Sortino</b> over its
downside deviation only - days with no trade included, annualised by
√365, risk-free 0; ± is its standard error, wide under 90 days.
<b>Max drawdown</b>: the worst fall of the
running result from a peak, closed results only. Overnight financing
is not included. Past results do not promise future ones.</footer>
</main></body></html>"""

CSS = """
@page { size: A4 landscape; margin: 9mm 9mm 11mm;
  @bottom-left { content: "Nexus \\2014  Trading Report"; font: 8px Segoe UI, Arial, sans-serif; color: #6b7280; }
  @bottom-right { content: "Page " counter(page) " of " counter(pages); font: 8px Segoe UI, Arial, sans-serif; color: #6b7280; } }
:root { --ink:#1f2933; --mute:#6b7280; --line:#d5dae1; --band:#f3f5f8;
  --navy:#16324f; --up:#127a3a; --down:#b42318; }
* { box-sizing: border-box; }
body { margin: 0; background: #e9ecf0; color: var(--ink);
  font: 12px/1.35 "Segoe UI", Arial, sans-serif;
  -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.toolbar { position: sticky; top: 0; z-index: 2; display: flex; gap: 12px;
  align-items: center; padding: 8px 16px; background: var(--navy); color: #dbe4ee; }
.toolbar .modes a { color: #dbe4ee; margin: 0 2px; padding: 3px 9px;
  border: 1px solid #5b7590; border-radius: 3px; text-decoration: none; }
.toolbar .modes a.on { background: #fff; color: var(--navy); border-color: #fff; }
.toolbar button { font: 600 12px inherit; padding: 6px 14px; border: 0;
  border-radius: 4px; background: #fff; color: var(--navy); cursor: pointer; }
main { max-width: 1120px; margin: 16px auto; background: #fff; padding: 22px 26px;
  box-shadow: 0 1px 4px rgba(0,0,0,.12); }
.head { display: flex; justify-content: space-between; align-items: flex-end;
  border-bottom: 3px solid var(--navy); padding-bottom: 10px; gap: 20px; }
.brand { display: flex; align-items: center; gap: 14px; }
.mark, .logo { width: 56px; height: 56px; object-fit: contain; }
.logo { width: auto; max-width: 180px; }
.desk { font-weight: 700; letter-spacing: .18em; text-transform: uppercase;
  font-size: 11px; color: var(--mute); }
h1 { margin: 0; font-size: 24px; color: var(--navy); letter-spacing: -.01em; }
.sub { color: var(--mute); font-size: 11px; }
.meta { display: grid; grid-template-columns: auto auto; gap: 2px 18px;
  font-size: 11px; text-align: right; }
.meta span { color: var(--mute); margin-right: 6px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(118px, 1fr)); gap: 8px; margin: 14px 0; }
.tile { border: 1px solid var(--line); border-top: 3px solid var(--navy);
  border-radius: 3px; padding: 7px 8px; background: var(--band); }
.tl { font-size: 9.5px; text-transform: uppercase; letter-spacing: .06em; color: var(--mute); }
.tv { font-size: 16px; font-weight: 700; margin: 2px 0; line-height: 1.15; }
.tv.sm { font-size: 13.5px; }
.tv.pair { font-size: 13.5px; line-height: 1.25; white-space: nowrap; }
.tv.xs { font-size: 11.5px; }
.tn { font-size: 9.5px; color: var(--mute); }
.two { display: grid; grid-template-columns: 1.35fr 1fr; gap: 12px; }
.panel { border: 1px solid var(--line); border-radius: 3px; padding: 8px 10px; }
h2 { margin: 0 0 6px; font-size: 12.5px; color: var(--navy); text-transform: uppercase;
  letter-spacing: .05em; }
h2 small { text-transform: none; letter-spacing: 0; color: var(--mute); font-weight: 400; }
.equity { width: 100%; height: 190px; display: block; }
.equity .grid { stroke: #e6e9ee; } .equity .zero { stroke: #8a94a3; stroke-dasharray: 3 3; }
.equity .area { fill: rgba(22,50,79,.08); }
.equity .line { fill: none; stroke: var(--navy); stroke-width: 2; vector-effect: non-scaling-stroke; }
.equity .dot { fill: var(--navy); } .equity .ax { font-size: 10px; fill: var(--mute); }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { border: 1px solid var(--line); padding: 3px 5px; text-align: center; white-space: nowrap; }
th { background: var(--navy); color: #fff; font-weight: 600; font-size: 10.5px; }
td.l, th.l { text-align: left; }
/* Words may wrap - a ladder's name, an exit reason, a heading - so a
 * long one stays inside its column and the page; numbers never do. */
td.l, th { white-space: normal; overflow-wrap: normal; word-break: normal; }
.split { margin-bottom: 8px; font-size: 11px; }
.split th, .split td { white-space: nowrap; }
.split td.l, .split th.l { width: 34%; white-space: normal; }
.journal { font-size: 9.5px; }
.tally { margin: 6px 0 0; font-size: 10.5px; }
.jnote { margin-top: 2px; font-style: italic; color: #5b4a12; }
.journal th.nw { white-space: nowrap; }
.stats { margin: 0 0 12px; break-inside: avoid; }
.stats .cols { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.stats table { font-size: 11px; }
.stats td.l { color: #33404f; }
.stats td small { color: var(--mute); }
.returns small { font-weight: 400; color: var(--mute); }
.excursion { margin-top: 2px; }
.returns { font-size: 12px; max-width: 760px; }
.returns td, .returns th { padding: 5px 10px; }
.tiles.client { grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }
.tiles.client .tv { font-size: 22px; }
.journal th, .journal td { padding: 2px 3px; }
/* On a narrow screen a journal cell may break at a SPACE - a date above
 * its time, "26h" above "30m" - and never inside a number. */
@media screen and (max-width: 960px) {
  .journal td { white-space: normal; }
  .journal { font-size: 9.5px; }
  .journal th, .journal td { padding: 2px 3px; }
}
@media screen and (max-width: 840px) {
  .journal { font-size: 8.5px; }
  .journal th, .journal td { padding: 2px 2px; }
}
.journal tbody tr:nth-child(even) td { background: var(--band); }
.journal thead { display: table-header-group; }
.journal tr { break-inside: avoid; }
.jr { margin-top: 12px; }
.kv { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; font-size: 11px; }
.kv span { display: block; color: var(--mute); font-size: 9.5px; text-transform: uppercase; }
.up { color: var(--up); } .down { color: var(--down); }
.none { color: var(--mute); }
.notes { margin-top: 10px; font-size: 9.5px; color: var(--mute); border-top: 1px solid var(--line);
  padding-top: 6px; }
@media print {
  body { background: #fff; } .toolbar { display: none; }
  main { margin: 0; padding: 0; box-shadow: none; max-width: none; }
  .breakdown { break-inside: avoid; }
}
"""
