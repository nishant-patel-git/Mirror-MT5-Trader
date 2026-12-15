"""The desk, in a real browser: compact ladders, Tidy, snapping, the
layout kept on the desk, the position calculator, the poll and the
layout work a redraw does.

All of it is LAYOUT, DISPLAY OR PERFORMANCE. The one thing it must never
change is what a click on a ladder sends - so the first tests here click
the ladder before and after every piece of the new desk and compare the
command, field for field.

A file of its own, on its own page and its own server: the main browser
file is long enough that adding these to it pushes the suite past the
time a desk waits for its start-up tests. It borrows that file's
fixtures and helpers rather than keeping a second copy of them.
"""

import json

import pytest

# Skipped exactly as the main browser file is (playwright missing, or a
# blocked DLL): that module skips itself at import, and so does this.
from test_ui_browser import (                                  # noqa: F401
    WAIT, _algo_block, _algo_off, _ladder_with_algo, command_count,
    commands, last_command, open_ladder, page, server, set_convention,
    settle, tidy, write_chart_history)


KEY = 'XAUUSD_|GC1226'
COMPACT_KEY = 'mt5trader.compact.v1'


def _blur(page):
    page.evaluate("() => { if (document.activeElement && "
                  "document.activeElement.blur) "
                  "{ document.activeElement.blur(); } }")


def _unfold_all(page):
    page.evaluate("""(k) => { localStorage.removeItem(k);
        window.MT5Trader.state.compact = {}; window.MT5Trader.render(); }""",
                  COMPACT_KEY)
    page.wait_for_function(
        "() => !document.querySelector('.window.ladder.compact')",
        timeout=WAIT)


def _fold(page):
    page.locator('.window.ladder .compact-btn').first.dispatch_event('click')
    page.wait_for_selector('.window.ladder.compact', timeout=WAIT)


def _until(page, script, arg=None, timeout_ms=WAIT):
    """Wait for a script that answers with a PROMISE to answer true.
    `wait_for_function` takes a promise for a truthy answer at once."""
    waited = 0
    while not page.evaluate(script, arg):
        assert waited < timeout_ms, f'never true: {script[:80]}'
        page.wait_for_timeout(100)
        waited += 100


def _click_cell(page, column, nth):
    """Click one grid cell the way a hand does, and return (the row's
    level, the command it sent: kind and payload)."""
    _blur(page)
    cell = page.locator(
        '.ladder .grid tbody tr[data-level] td.%s' % column).nth(nth)
    level = float(cell.evaluate('n => n.closest("tr").dataset.level'))
    before = command_count(page)
    cell.click()
    waited = 0
    while command_count(page) < before + 1 and waited < 5000:
        page.wait_for_timeout(50)
        waited += 50
    assert command_count(page) == before + 1, 'the click sent nothing'
    sent = last_command(page)
    return level, {'kind': sent['kind'], 'payload': sent['payload']}


# -- a ladder click sends exactly what it did ------------------------------

def test_a_ladder_click_sends_the_same_command_with_the_new_desk(page):
    """The desk around the ladder changed - compact, Tidy, snapping, the
    calculator, the poll - and the ladder itself must not. A click on a
    bid and on an ask is clicked on the plain ladder first, then again
    after folding and unfolding it, tiling the desk, opening its
    calculator, and with the layout restored from the desk: the command
    is the same, field for field, every time."""
    open_ladder(page)
    tidy(page)
    set_convention(page, 'TT')
    page.wait_for_selector('.ladder .grid tbody td.ask', timeout=WAIT)
    try:
        page.wait_for_timeout(400)
        bid_level, bid = _click_cell(page, 'bid', 6)
        ask_level, ask = _click_cell(page, 'ask', 4)
        # What a click has always sent: a click at THAT row's price.
        assert bid['kind'] == ask['kind'] == 'click'
        assert bid['payload']['pair'] == ask['payload']['pair'] == KEY
        assert bid['payload']['level'] == bid_level
        assert ask['payload']['level'] == ask_level
        # Under TT the bids column is a resting BUY, the asks a SELL.
        assert bid['payload']['side'] == 'BUY'
        assert ask['payload']['side'] == 'SELL'

        # Folded, there is no grid to click at all ...
        _fold(page)
        assert not page.locator('.ladder .grid').first.is_visible()
        # ... and unfolded it is the same ladder.
        _unfold_all(page)
        page.click('#tidy')                       # the tiled desk
        page.evaluate("(k) => window.MT5Trader.openPanel('calc:' + k)", KEY)
        page.wait_for_selector('.window.calcwin', timeout=WAIT)
        page.wait_for_timeout(400)
        assert _click_cell(page, 'bid', 6) == (bid_level, bid)
        assert _click_cell(page, 'ask', 4) == (ask_level, ask)
    finally:
        page.evaluate("(k) => window.MT5Trader.closePanel('calc:' + k)", KEY)
        _unfold_all(page)
        tidy(page)


def test_the_quick_buttons_send_the_same_command_on_a_tidied_desk(page):
    """BUY lifts the offer and SELL hits the bid, on the plain row and on
    the tiled desk alike."""
    open_ladder(page)
    try:
        sent = []
        for tile in (False, True):
            if tile:
                page.click('#tidy')
                page.wait_for_timeout(300)
            for button in ('.buy-touch', '.sell-touch'):
                before = command_count(page)
                _blur(page)
                page.click('.ladder %s' % button)
                waited = 0
                while command_count(page) < before + 1 and waited < 5000:
                    page.wait_for_timeout(50)
                    waited += 50
                got = last_command(page)
                sent.append((got['kind'], got['payload']))
        plain, tiled = sent[:2], sent[2:]
        assert plain == tiled
        assert plain[0][1]['side'] == 'BUY' and plain[0][1]['level'] == 59.11
        assert plain[1][1]['side'] == 'SELL' and plain[1][1]['level'] == 59.09
    finally:
        tidy(page)


# -- compact ladders ---------------------------------------------------------

def test_a_ladder_can_be_compacted_to_its_figures_and_legs(page):
    """Screen room: the ladder folds to the spread figures on top and the
    footer - each leg's bid / ask, the position, its P&L - below.
    Remembered across a reload. The control: unfolded, the price ladder
    and the rail are back."""
    open_ladder(page)
    tidy(page)
    ladder = page.locator('.window.ladder').first
    tall = ladder.bounding_box()['height']
    try:
        _fold(page)
        assert not ladder.locator('.body').is_visible()
        assert ladder.locator('.quotestrip').is_visible()
        assert ladder.locator('.footer .legs').is_visible()
        assert ladder.bounding_box()['height'] < tall / 2
        page.reload()
        page.wait_for_selector('.window.ladder.compact', timeout=WAIT)
        # The control: unfold it and the ladder is back.
        page.locator('.window.ladder .compact-btn').first.dispatch_event(
            'click')
        page.wait_for_function(
            "() => !document.querySelector('.window.ladder').classList"
            ".contains('compact')", timeout=WAIT)
        assert page.locator('.window.ladder .body').first.is_visible()
        assert page.locator('.window.ladder .grid tbody tr').count() > 0
    finally:
        _unfold_all(page)
        open_ladder(page)


def test_tidy_with_compact_ladders_puts_each_algo_under_its_ladder(page):
    """Every ladder folded, each pair a column - its ladder on top and
    its Algo window under it. The control: a full ladder keeps the Algo
    beside it."""
    open_ladder(page)
    try:
        _ladder_with_algo(page, 'SIGNALS')
        page.wait_for_selector('.window.algowin', timeout=WAIT)
        ladder = page.locator('.window.ladder').first
        algo = page.locator('.window.algowin').first

        # CONTROL first: a full ladder - the Algo goes beside it.
        page.click('#tidy')
        page.wait_for_timeout(300)
        lb, ab = ladder.bounding_box(), algo.bounding_box()
        assert ab['x'] >= lb['x'] + lb['width'] - 2

        _fold(page)
        page.click('#tidy')
        page.wait_for_timeout(300)
        lb, ab = ladder.bounding_box(), algo.bounding_box()
        assert abs(ab['x'] - lb['x']) <= 2, (lb, ab)            # one column
        assert abs(ab['y'] - (lb['y'] + lb['height'])) <= 12, (lb, ab)
        assert abs(ab['width'] - lb['width']) <= 2
    finally:
        _unfold_all(page)
        _algo_off(page)
        tidy(page)


def test_a_compact_ladder_can_be_stretched_from_its_corner(page):
    """A height dragged from the corner of a folded ladder holds through
    the redraws. The control: folding again fits the content."""
    open_ladder(page)
    tidy(page)
    ladder = page.locator('.window.ladder').first
    try:
        _fold(page)
        page.wait_for_timeout(300)
        before = ladder.bounding_box()
        grip = ladder.locator('.grip').bounding_box()
        x, y = grip['x'] + grip['width'] / 2, grip['y'] + grip['height'] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x, y + 60, steps=4)
        page.mouse.move(x, y + 150, steps=6)
        page.mouse.up()
        page.wait_for_timeout(900)                 # several redraws
        after = ladder.bounding_box()
        assert after['height'] >= before['height'] + 120, (before, after)
        # CONTROL: unfold and fold again - it fits its content once more.
        ladder.locator('.compact-btn').dispatch_event('click')
        page.wait_for_timeout(200)
        ladder.locator('.compact-btn').dispatch_event('click')
        page.wait_for_timeout(400)
        assert ladder.bounding_box()['height'] <= before['height'] + 4
    finally:
        _unfold_all(page)
        tidy(page)


def test_the_settings_windows_have_room(page):
    """The ladder's settings opened INSIDE the ladder - 390px wide, and
    on a compact ladder a few lines tall. They open as a panel of their
    own, resizable; the Exchanges window maximizes like the Monitor.
    The control: closed, the panel takes no room at all."""
    open_ladder(page)
    ladder = page.locator('.window.ladder').first
    panel = ladder.locator('.ladder-settings')
    assert not panel.is_visible()                         # CONTROL
    try:
        _fold(page)
        ladder.locator('.ladder-cog').dispatch_event('click')
        page.wait_for_selector('.ladder .ladder-settings:not([hidden])',
                               timeout=WAIT)
        box = panel.bounding_box()
        assert box['width'] >= 600 and box['height'] >= 400, box
        assert page.evaluate(
            "() => getComputedStyle(document.querySelector("
            "'.ladder .ladder-settings')).resize") == 'both'
        ladder.locator('.ls-close').dispatch_event('click')
        assert not panel.is_visible()
    finally:
        _unfold_all(page)
    page.click('#open-settings')
    try:
        page.wait_for_selector('.window.settings .winbtn.max', timeout=WAIT)
        page.locator('.window.settings .winbtn.max').dispatch_event('click')
        page.wait_for_selector('.window.settings.maximized', timeout=WAIT)
        page.locator('.window.settings .winbtn.max').dispatch_event('click')
        page.wait_for_selector('.window.settings:not(.maximized)',
                               timeout=WAIT)
    finally:
        page.evaluate("() => window.MT5Trader.closePanel('settings:')")
        open_ladder(page)


def test_with_charts_the_desk_scrolls_sideways_instead_of_squeezing(page):
    """Tidy on a screen too narrow for the pair columns AND the charts:
    each keeps a usable width and the desk scrolls sideways to the
    charts, and the next redraw does not pull them back. The control:
    on a wide screen it all fits, with no scroll."""
    open_ladder(page)
    write_chart_history(page, KEY, 15)
    try:
        _ladder_with_algo(page, 'SIGNALS')
        page.wait_for_selector('.window.algowin', timeout=WAIT)
        page.evaluate("(k) => window.MT5Trader.openPanel('chart:' + k)", KEY)
        page.wait_for_selector('.window.chartwin', timeout=WAIT)
        _fold(page)

        page.set_viewport_size({'width': 800, 'height': 900})
        page.wait_for_timeout(200)
        page.click('#tidy')
        page.wait_for_timeout(400)
        chart = page.locator('.window.chartwin').first
        cw = chart.bounding_box()
        assert cw['width'] >= 540, cw                    # not squeezed
        algo = page.locator('.window.algowin').first.bounding_box()
        assert algo['width'] >= 350, algo
        assert page.evaluate(
            "() => { const d = document.getElementById('desktop');"
            " return d.scrollWidth > d.clientWidth + 50; }")
        page.wait_for_timeout(700)
        assert abs(chart.bounding_box()['x'] - cw['x']) <= 2

        # CONTROL: wide enough, and it all fits on the screen.
        page.set_viewport_size({'width': 1400, 'height': 900})
        page.wait_for_timeout(200)
        page.click('#tidy')
        page.wait_for_timeout(400)
        assert not page.evaluate(
            "() => { const d = document.getElementById('desktop');"
            " return d.scrollWidth > d.clientWidth + 5; }")
    finally:
        page.set_viewport_size({'width': 1400, 'height': 900})
        page.evaluate("(k) => window.MT5Trader.closePanel('chart:' + k)", KEY)
        _unfold_all(page)
        _algo_off(page)
        tidy(page)


#: `tileRight` over windows made for the purpose: `kinds` like
#: ['chart', 'calc'], on a desk `height` tall, from x=1000 in 900px of
#: room. Returns each window's place: [kind, left, top, w, h].
_TILE_RIGHT = """([kinds, height]) => {
    const placed = [];
    const nodes = kinds.map((kind, i) => {
        const node = document.createElement('div');
        node.className = kind === 'chart' ? 'window chartwin'
                                          : 'window calcwin';
        node.dataset.pair = 'P' + i;
        return node;
    });
    const T = window.MT5Trader;
    T.tileRight(T.planRight(nodes, height, 2), 1000, 900, 480, height, 2,
        (node, left, top, w, h) => placed.push([
            node.classList.contains('chartwin') ? 'chart' : 'calc',
            Math.round(left), Math.round(top), Math.round(w),
            Math.round(h)]));
    return placed;
}"""


def test_tidy_never_squeezes_the_charts_flat_it_adds_a_column(page):
    """Each chart keeps its least height, and the ones that do not fit
    go into a column beside the first, shared evenly."""
    least = page.evaluate('window.MT5Trader.TILE_CHART_MIN_H')
    assert least >= 400
    placed = page.evaluate(_TILE_RIGHT, [['chart'] * 5, 1000])
    assert len(placed) == 5
    assert all(h >= least for _, _, _, _, h in placed), placed
    lefts = sorted({left for _, left, _, _, _ in placed})
    assert len(lefts) == 3, placed                # 2 + 2 + 1
    widths = {left: w for _, left, _, w, _ in placed}
    for a, b in zip(lefts, lefts[1:]):
        assert a + widths[a] <= b, placed
    assert all(top + h <= 1000 + 1 for _, _, top, _, h in placed), placed


def test_a_chart_sharing_a_column_keeps_its_least_height(page):
    least = page.evaluate('window.MT5Trader.TILE_CHART_MIN_H')
    placed = page.evaluate(_TILE_RIGHT, [['calc', 'chart', 'calc'], 850])
    assert len({left for _, left, _, _, _ in placed}) == 1, placed
    chart = [h for kind, _, _, _, h in placed if kind == 'chart'][0]
    assert chart >= least, placed
    assert placed[-1][2] + placed[-1][4] <= 850 + 1, placed


def test_CONTROL_windows_that_fit_still_share_one_column(page):
    placed = page.evaluate(_TILE_RIGHT, [['chart', 'calc'], 1000])
    assert len({left for _, left, _, _, _ in placed}) == 1, placed
    (_, _, top_c, _, h_chart), (_, _, top_k, _, h_calc) = placed
    assert top_c == 0 and abs(top_k - (h_chart + 2)) <= 1, placed
    assert h_chart > h_calc and abs(h_chart + h_calc + 2 - 1000) <= 1
    assert all(w == 900 for _, _, _, w, _ in placed), placed


# -- snapping and the layout kept on the desk --------------------------------

def test_windows_snap_edge_to_edge_and_the_layout_is_kept_on_the_desk(page):
    """A window dragged to within a few pixels of another's edge lands
    exactly beside it. The layout - where each window is, and which
    tools are open - is kept on the desk as well as in the browser: a
    browser with none of its own (a cleared cache) gets the desk's back,
    the tools reopened where they were. The control: dropped far from
    any edge, a window stays exactly where it was dropped."""
    open_ladder(page)
    tidy(page)
    page.errors.clear()
    try:
        write_chart_history(page, KEY, 15)
        page.evaluate("(k) => window.MT5Trader.openPanel('chart:' + k)", KEY)
        page.wait_for_selector('.window.chartwin', timeout=WAIT)
        settle(page, '.window.chartwin')
        ladder = page.locator('.window.ladder').first.bounding_box()

        def drop_at(x, y):
            box = page.locator('.window.chartwin .titlebar').bounding_box()
            sx, sy = box['x'] + 30, box['y'] + box['height'] / 2
            page.mouse.move(sx, sy)
            page.mouse.down()
            page.mouse.move(sx + (x - (box['x'])) / 2,
                            sy + (y - box['y']) / 2, steps=4)
            page.mouse.move(sx + x - box['x'], sy + y - box['y'], steps=6)
            page.mouse.up()
            settle(page, '.window.chartwin')
            return page.locator('.window.chartwin').bounding_box()

        # CONTROL: far from every edge, it stays where it was put. The
        # spot is one no other window's edge is near (the fair window
        # floats on this desk too), found by asking the snap itself.
        clear = page.evaluate("""(at) => {
            const node = document.querySelector('.window.chartwin');
            const desk = document.getElementById('desktop');
            const box = desk.getBoundingClientRect();
            const ox = box.left - desk.scrollLeft, oy = box.top - desk.scrollTop;
            for (let dx = 120; dx < 600; dx += 5) {
                const x = at.x + dx - ox, y = at.y - oy;
                const got = window.MT5Trader.snapTo(node, x, y);
                if (got.left === x && got.top === y) { return dx; }
            }
            return null;
        }""", {'x': ladder['x'] + ladder['width'], 'y': ladder['y'] + 140})
        assert clear is not None
        free = drop_at(ladder['x'] + ladder['width'] + clear,
                       ladder['y'] + 140)
        assert free['x'] == pytest.approx(
            ladder['x'] + ladder['width'] + clear, abs=1.5)
        # 6 px short of the ladder's right edge (+ the 2 px gap): caught.
        snapped = drop_at(ladder['x'] + ladder['width'] + 2 + 6,
                          ladder['y'] + 140)
        assert snapped['x'] == pytest.approx(
            ladder['x'] + ladder['width'] + 2, abs=1.5)

        # Kept on the desk, a second after the change: the desk's copy
        # is this browser's, the snapped place and the open chart.
        _until(page, """(id) => fetch('/api/layout').then(r => r.json())
            .then(b => {
                const mine = JSON.parse(localStorage.getItem(
                    'mt5trader.windows.v1') || '{}')[id] || {};
                const desk = (b.layout || {})[id] || {};
                return mine.left !== undefined && desk.left === mine.left &&
                    desk.top === mine.top &&
                    ((b.layout || {})._open || []).indexOf(id) >= 0;
            })""", 'chart:' + KEY)
        # A browser with no layout of its own: the desk's comes back, the
        # chart open where it was.
        page.evaluate("() => window.localStorage.removeItem("
                      "'mt5trader.windows.v1')")
        page.reload()
        page.wait_for_selector('.window.chartwin', timeout=WAIT)
        settle(page, '.window.chartwin')
        back = page.locator('.window.chartwin').bounding_box()
        assert back['x'] == pytest.approx(snapped['x'], abs=2)
        assert page.errors == []
    finally:
        page.evaluate("(k) => window.MT5Trader.closePanel('chart:' + k)", KEY)
        open_ladder(page)
        tidy(page)
        # The desk's own copy saying so too.
        _until(page, """() => fetch('/api/layout').then(r => r.json())
            .then(b => !((b.layout || {})._open || []).length)""")


def test_the_layout_route_keeps_an_object_and_refuses_anything_else(page):
    saved = page.evaluate("""() => fetch('/api/layout', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({layout: [1, 2]})}).then(r => r.status)""")
    assert saved == 400
    # CONTROL: an object is kept and read back.
    page.evaluate("""() => fetch('/api/layout').then(r => r.json())
        .then(b => { window.__layoutWas = b.layout; })""")
    try:
        ok = page.evaluate("""() => fetch('/api/layout', {method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({layout: {'probe:': {left: 4}}})})
            .then(r => r.json())""")
        assert ok['ok'] is True
        back = page.evaluate(
            "() => fetch('/api/layout').then(r => r.json())")
        assert back['layout'] == {'probe:': {'left': 4}}
    finally:
        page.evaluate("""() => fetch('/api/layout', {method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({layout: window.__layoutWas || {}})})""")


# -- the position calculator ---------------------------------------------------

#: The gold basis ladder's own numbers: k = 10 a point per Qty (0.1 lot
#: of 100 oz), MT5's margin $93 a spread buying and $95 selling, $1.40
#: commission a spread round turn, the touch 59.09 / 59.11, and both
#: accounts' equity $6,000.
_CTX = {'k': 10.0, 'marginBuy': 93.0, 'marginSell': 95.0,
        'notional': 926.8, 'notionalB': 466.06, 'commission': 1.4,
        'bid': 59.09, 'ask': 59.11, 'equity': 6000.0}


def _calc(page, inp, ctx=None):
    return page.evaluate(
        "([inp, ctx]) => window.MT5Trader.calcPosition(inp, ctx)",
        [inp, ctx or _CTX])


def test_the_position_calculator_works_out_capital_at_risk(page):
    """Size, stop and target in, capital at risk out - at MT5's margin
    for one spread and the ladder's commission, k the one multiplier."""
    r = _calc(page, {'side': 'BUY', 'sizeBy': 'QTY', 'size': 3,
                     'entry': 59.0, 'sl': 58.5, 'tp': 60.0, 'riskPct': 1,
                     'stressPct': 10})
    assert r['point'] == pytest.approx(30.0)              # k x Qty
    assert r['margin'] == pytest.approx(279.0)            # BUY's margin
    assert r['notional'] == pytest.approx(2780.4)
    assert r['commission'] == pytest.approx(4.2)
    assert r['breakEvenPts'] == pytest.approx(4.2 / 30)
    assert r['stopPts'] == pytest.approx(0.5)
    assert r['loss'] == pytest.approx(0.5 * 30 + 4.2)
    assert r['profit'] == pytest.approx(1.0 * 30 - 4.2)
    assert r['lossPct'] == pytest.approx(r['loss'] / 6000 * 100)
    assert r['rr'] == pytest.approx(r['profit'] / r['loss'])
    # 1% of $6,000 at this stop: $60 over (0.5 x 10 + 1.40) a Qty.
    assert r['riskQty'] == pytest.approx(60 / 6.4)
    assert r['stressLoss'] == pytest.approx(466.06 * 3 * 0.10)
    # A short: blank entry is the bid now, and SELL's own margin.
    r = _calc(page, {'side': 'SELL', 'sizeBy': 'MARGIN', 'size': 190,
                     'sl': 59.5})
    assert r['qty'] == pytest.approx(2.0)                 # 190 / 95
    assert r['entry'] == 59.09
    assert r['stopPts'] == pytest.approx(0.41)
    # A stop on the wrong side is said, not priced.
    r = _calc(page, {'side': 'BUY', 'sizeBy': 'QTY', 'size': 1,
                     'entry': 59.0, 'sl': 59.5})
    assert 'wrong side' in r['stopError']


def test_the_calculator_never_turns_unknown_into_zero(page):
    """No k: no figures at all. No MT5 margin: the margin is unknown,
    and sizing by margin says why. No commission: the loss is the move
    alone and says the commission is not known - never a $0 one."""
    r = _calc(page, {'side': 'BUY', 'sizeBy': 'QTY', 'size': 1},
              dict(_CTX, k=None))
    assert 'k (money per 1.00 of spread)' in r['error']
    r = _calc(page, {'side': 'BUY', 'sizeBy': 'QTY', 'size': 1},
              dict(_CTX, marginBuy=None))
    assert r['margin'] is None and r['marginPct'] is None
    r = _calc(page, {'side': 'BUY', 'sizeBy': 'MARGIN', 'size': 100},
              dict(_CTX, marginBuy=None))
    assert 'has not priced the margin' in r['error']
    r = _calc(page, {'side': 'BUY', 'sizeBy': 'QTY', 'size': 1,
                     'entry': 59.0, 'sl': 58.0},
              dict(_CTX, commission=None))
    assert r['commissionKnown'] is False and r['commission'] is None
    assert r['loss'] == pytest.approx(10.0)
    # CONTROL: with the ladder's commission it is in the loss.
    r = _calc(page, {'side': 'BUY', 'sizeBy': 'QTY', 'size': 1,
                     'entry': 59.0, 'sl': 58.0})
    assert r['commissionKnown'] is True
    assert r['loss'] == pytest.approx(11.4)


def test_the_calculator_opens_from_the_ladder_and_sends_nothing(page):
    open_ladder(page)
    publisher = page.paths['publisher']
    was = dict(publisher.pair_extra)
    publisher.pair_extra.update({
        'margin_per_spread_buy': 93.0, 'margin_per_spread_sell': 95.0,
        'commission_per_spread': 1.4})
    publisher.accounts_extra = {'acct_a': {'equity': 5000.0},
                                'acct_b': {'equity': 1000.0}}
    try:
        publisher.publish()
        page.errors.clear()
        before = command_count(page)
        page.locator('.ladder .calc-btn').first.click()
        page.wait_for_selector('.window.calcwin .pc-out .pc-kv',
                               timeout=WAIT)
        win = page.locator('.window.calcwin')
        assert page.locator('.ladder .calc-btn.on').count() == 1
        win.locator('.pc-sl').fill('58.5')
        win.locator('.pc-sl').press('Tab')
        page.wait_for_function(
            "() => { const t = document.querySelector("
            "'.window.calcwin .pc-out').textContent;"
            " return t.indexOf('Loss at stop') >= 0 &&"
            " t.indexOf('$93.00') >= 0; }", timeout=WAIT)
        text = win.text_content()
        for word in ('Position', 'Margin', '$ per point', 'Commission',
                     'Loss at stop', 'Stress', 'Size for'):
            assert word in text, word
        assert '$93.00' in text                          # MT5's, buying
        assert 'nothing here sends an order' in text
        assert win.locator('.pc-capital').get_attribute(
            'placeholder') == '6000'                     # both accounts
        _blur(page)
        page.locator('.ladder .calc-btn').first.click()  # closes again
        page.wait_for_function(
            "() => !document.querySelector('.window.calcwin')", timeout=WAIT)
        assert command_count(page) == before             # sent nothing
        assert page.errors == []
    finally:
        publisher.pair_extra.clear()
        publisher.pair_extra.update(was)
        publisher.accounts_extra = {}
        publisher.publish()
        page.evaluate("(k) => window.MT5Trader.closePanel('calc:' + k)", KEY)


# -- the Algo window --------------------------------------------------------

def test_the_algo_window_scrolls_inside_itself(page):
    open_ladder(page)
    try:
        _ladder_with_algo(page, 'SIGNALS')
        page.wait_for_selector('.window.algowin', timeout=WAIT)
        style = page.evaluate("""() => { const b = getComputedStyle(
            document.querySelector('.window.algowin .aw-body'));
            return [b.overflowY, getComputedStyle(document.querySelector(
                '.window.algowin')).maxHeight]; }""")
        assert style[0] == 'auto'
        assert style[1] != 'none'
    finally:
        _algo_off(page)


def test_the_algo_gear_reopens_a_closed_ladder_with_its_settings(page):
    """With the ladder closed, the gear said 'open the ... ladder to
    reach its settings'. It opens the ladder again, and its settings.
    The control: the closed ladder is really gone first."""
    open_ladder(page)
    try:
        _ladder_with_algo(page, 'SIGNALS')
        page.wait_for_selector('.window.algowin', timeout=WAIT)
        before = command_count(page)
        page.locator('.window.ladder .titlebar .close').first.click()
        page.wait_for_function(
            "() => !document.querySelector('.window.ladder')", timeout=WAIT)
        page.locator('.window.algowin .aw-cog').first.click()
        page.wait_for_selector(
            '.window.ladder .ladder-settings:not([hidden])', timeout=WAIT)
        assert page.text_content('.window.ladder .ls-pair') == KEY
        page.locator('.window.ladder .ls-close').first.click()
        assert command_count(page) == before
    finally:
        _algo_off(page)
        open_ladder(page)


def _close_algo_window(page, deleted):
    """Click the Algo window's close; `deleted` takes the pair out of the
    snapshot first, as a pair deleted while its window was open is.
    Returns (window still listed as open, commands sent)."""
    open_ladder(page)
    publisher = page.paths['publisher']
    publisher.algo = 'ALGO'
    publisher.algo_block = _algo_block()
    try:
        publisher.publish()
        page.wait_for_selector('.window.algowin', timeout=WAIT)
        if deleted:
            publisher.live.clear()           # the pair is gone ...
            page.wait_for_timeout(400)
        before = command_count(page)
        still_open = page.evaluate("""(deleted) => {
            const T = window.MT5Trader, state = T.state;
            const key = Object.keys(state.snapshot.pairs)[0];
            if (deleted) { delete state.snapshot.pairs[key]; }
            document.querySelector('.window.algowin .close').click();
            return state.open.indexOf(T.panelId('algo', key)) >= 0;
        }""", deleted)
        page.wait_for_timeout(500)
        return still_open, command_count(page) - before
    finally:
        publisher.live.set()
        publisher.algo = 'NONE'
        publisher.algo_block = None
        publisher.publish()
        page.wait_for_function(
            "() => !document.querySelector('.window.algowin')", timeout=WAIT)
        open_ladder(page)


def test_a_deleted_pairs_algo_window_closes_and_asks_the_engine_nothing(page):
    still_open, sent = _close_algo_window(page, deleted=True)
    assert not still_open
    assert sent == 0


def test_CONTROL_a_live_pairs_algo_window_switches_the_algo_off(page):
    still_open, sent = _close_algo_window(page, deleted=False)
    assert sent == 1
    got = last_command(page)
    assert got['kind'] == 'set_algo', got
    assert got['payload']['pair'] == KEY, got


# -- the screen never floods itself ------------------------------------------

_POLL_SPY = """(delayMs) => new Promise(done => {
    const real = window.fetch;
    let inFlight = 0, most = 0, calls = 0;
    window.fetch = function (url, opts) {
        if (String(url).indexOf('/api/status') < 0) {
            return real.apply(this, arguments);
        }
        calls += 1; inFlight += 1; most = Math.max(most, inFlight);
        return new Promise(r => setTimeout(r, delayMs))
            .then(() => real(url, opts))
            .finally(() => { inFlight -= 1; });
    };
    setTimeout(() => { window.fetch = real;
                       done({calls: calls, most: most}); }, 3000);
})"""


def test_the_screen_polls_one_at_a_time_and_no_faster_than_its_refresh(page):
    refresh = page.evaluate('window.MT5Trader.REFRESH_MS')
    assert refresh >= 300
    seen = page.evaluate(_POLL_SPY, 0)
    assert seen['most'] == 1, f'polls overlapped: {seen}'
    assert seen['calls'] <= 3000 / refresh + 2, seen
    assert seen['calls'] >= 3, f'the screen stopped polling: {seen}'


def test_a_slow_answer_never_stacks_up_polls_CONTROL(page):
    # A server taking 800 ms per answer: with a fixed timer the polls
    # overlapped; here the next one waits for the last.
    seen = page.evaluate(_POLL_SPY, 800)
    assert seen['most'] == 1, f'polls overlapped: {seen}'
    assert seen['calls'] <= 4, seen


def test_a_status_request_that_never_answers_does_not_freeze_the_screen(page):
    """One poll at a time means a request that never comes back would be
    the last one the screen ever made - every price a photograph. It is
    abandoned after a few seconds and the screen asks again. The
    control is the test above: answered requests go one at a time."""
    seen = page.evaluate("""() => new Promise(done => {
        const real = window.fetch;
        let calls = 0, hung = false;
        window.fetch = function (url, opts) {
            if (String(url).indexOf('/api/status') < 0) {
                return real.apply(this, arguments);
            }
            calls += 1;
            if (!hung) { hung = true; return new Promise(() => {}); }
            return real(url, opts);
        };
        const at = window.MT5Trader.state.snapshot.at;
        setTimeout(() => { window.fetch = real;
            done({calls: calls,
                  fresh: window.MT5Trader.state.snapshot.at !== at}); },
            6500);
    })""")
    assert seen['calls'] >= 3, seen
    assert seen['fresh'], seen


def test_a_slow_redraw_makes_the_next_poll_wait_longer(page):
    fast, slow, stuck, hidden = page.evaluate(
        """() => [window.MT5Trader.nextWait(10, false),
                  window.MT5Trader.nextWait(400, false),
                  window.MT5Trader.nextWait(5000, false),
                  window.MT5Trader.nextWait(10, true)]""")
    assert fast == 300            # the floor
    assert slow == 1200           # 3 x the time the redraw took
    assert stuck == 3000          # capped: the screen still updates
    assert hidden == 2000         # a hidden tab only ticks over


# -- one layout per redraw, not one per ladder -------------------------------

#: Two ladders on the desk, every row's markup forced to be rewritten,
#: and a log of the order things happen in: W when a ladder row is
#: written, R when a ladder's rail is measured (a layout read). `how`
#: 'render' redraws the desk; 'direct' draws each ladder on its own.
_LAYOUT_ORDER = """(how) => {
    const T = window.MT5Trader, state = T.state;
    const key = Object.keys(state.snapshot.pairs)[0];
    const twin = key + '#twin';
    state.snapshot.pairs[twin] = Object.assign(
        {}, state.snapshot.pairs[key], {key: twin, name: 'Twin'});
    state.open = [T.panelId('ladder', key), T.panelId('ladder', twin)];
    state.closed = {};
    T.render();
    document.querySelectorAll('.ladder .grid tbody tr')
        .forEach(tr => { tr._cells = null; });
    const log = [];
    const html = Object.getOwnPropertyDescriptor(Element.prototype,
                                                 'innerHTML');
    const rect = Element.prototype.getBoundingClientRect;
    Object.defineProperty(Element.prototype, 'innerHTML', {
        configurable: true, get: html.get,
        set(v) { if (this.tagName === 'TR' && this.closest('.ladder')) {
                     log.push('W'); }
                 html.set.call(this, v); }});
    Element.prototype.getBoundingClientRect = function () {
        if (this.closest('.ladder .rail')) { log.push('R'); }
        return rect.call(this);
    };
    try {
        if (how === 'render') { T.render(); }
        else { T.renderLadder(key, state.snapshot.pairs[key]);
               T.renderLadder(twin, state.snapshot.pairs[twin]); }
    } finally {
        Object.defineProperty(Element.prototype, 'innerHTML', html);
        Element.prototype.getBoundingClientRect = rect;
        delete state.snapshot.pairs[twin];
        state.open = [T.panelId('ladder', key)];
        T.render();
    }
    return log.join('');
}"""


def test_a_redraw_measures_the_ladders_only_after_writing_all_of_them(page):
    open_ladder(page)
    tidy(page)
    log = page.evaluate(_LAYOUT_ORDER, 'render')
    assert 'W' in log and 'R' in log, log
    assert log.rindex('W') < log.index('R'), (
        f'a ladder was measured before the last one was written: {log}')


def test_CONTROL_a_ladder_drawn_on_its_own_is_measured_at_once(page):
    open_ladder(page)
    tidy(page)
    log = page.evaluate(_LAYOUT_ORDER, 'direct')
    assert 'W' in log and 'R' in log, log
    assert log.index('R') < log.rindex('W'), log


def test_a_size_that_moves_flashes_without_forcing_a_layout(page):
    open_ladder(page)
    seen = page.evaluate("""() => {
        const T = window.MT5Trader, state = T.state;
        const key = Object.keys(state.snapshot.pairs)[0];
        const pair = state.snapshot.pairs[key];
        const touch = pair.rows.find(r => r.is_best_bid);
        touch.bid_size = 3;
        T.render();                                  // the baseline
        touch.bid_size = 10;
        const width = Object.getOwnPropertyDescriptor(
            HTMLElement.prototype, 'offsetWidth');
        let reads = 0;
        Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
            configurable: true,
            get() { if (this.tagName === 'TD') { reads += 1; }
                    return width.get.call(this); }});
        try { T.render(); }
        finally { Object.defineProperty(HTMLElement.prototype,
                                        'offsetWidth', width); }
        const cell = document.querySelector(
            '.ladder .grid tbody tr.in-bid td.bid.ticked');
        return {reads: reads, ticked: !!cell};
    }""")
    assert seen['ticked'], f'the size moved and did not flash: {seen}'
    assert seen['reads'] == 0, f'the flash forced a layout: {seen}'


def test_the_ladders_own_buttons_stay_inside_its_title_bar(page):
    """Chart, Calc and Compact joined the title bar. The window's own
    buttons - compact, settings, close - must never be pushed off its
    edge, on the plain row or tiled. The control: the pair's name keeps
    some room too."""
    open_ladder(page)
    try:
        _ladder_with_algo(page, 'SIGNALS')
        for tile in (False, True):
            if tile:
                page.click('#tidy')
            else:
                tidy(page)
            page.wait_for_timeout(300)
            seen = page.evaluate("""() => {
                const bar = document.querySelector('.window.ladder .titlebar');
                const box = bar.getBoundingClientRect();
                const close = bar.querySelector('.winbtn.close')
                    .getBoundingClientRect();
                return {overflow: bar.scrollWidth - bar.clientWidth,
                        closeRight: close.right, barRight: box.right,
                        title: bar.querySelector('.title')
                            .getBoundingClientRect().width};
            }""")
            assert seen['overflow'] <= 0, seen
            assert seen['closeRight'] <= seen['barRight'] + 0.5, seen
            assert seen['title'] >= 40, seen
    finally:
        _algo_off(page)
        tidy(page)
