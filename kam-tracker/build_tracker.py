"""Build the Marketing Tracker workbook (Omni + Shopify + monday.com).

One workbook, seven tabs:
  Weekly Performance Report   formulas over Daily Snapshot / DATA_Leagues / Settings (never rewritten)
  Daily Snapshot              one row per day, newest first            (rewritten every refresh)
  Weekly Snapshot             one row per Mon-Sun week, newest first   (rewritten every refresh)
  By League                   upcoming leagues, sorted by start date   (rewritten every refresh; columns
                              people add by hand are kept, matched to the league by Product ID)
  Kam Static Ad Tracker       Product ID + Kam's hand-typed columns stay put; every other column is a
                              header-row array formula that looks the league up in DATA_Leagues
  Settings                    targets, thresholds and the refresh checks
  DATA_Leagues                one row per league, every field          (rewritten every refresh)

Sources: Omni = signups, revenue, spend, phase split. Shopify = league details and remaining spots for
products in the pulled pages. monday.com Leagues board = costs, payment schedule, new/renewal.

  python3 build_tracker.py build --template --now F --newrepeat F --source F --spend-league F \
      --spend-daily F --regs-daily F --regs-meta-league-daily F --monday F [F ...] --shopify F [F ...] \
      --kam F [--byl F] [--priority F] --out DIR
  python3 build_tracker.py batch --out DIR --config tracker_config.json --copy TAB=ID [--copy ...]
  python3 build_tracker.py cursor F        (endCursor of a saved Shopify page, for the next page's `after`)

Each F is a connector result exactly as the app saved it. `build --template` writes the whole workbook
(DIR/tracker_template.xlsx) to upload as a new Google Sheet; after the upload, replace "@@=" with "=" on all
sheets (switches the Sheets-only formulas on) and set the font. Without --template it writes the daily feed
(DIR/tracker_feed.xlsx) and `batch` prints the Sheets batch request that swaps it in; `batch --part cleanup`
prints the second request, which deletes the copied tabs.
"""
import argparse, collections, datetime, hashlib, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_dashboard import (START, PT, NON_LEAGUE, col_letter, load_rows, load_json, need, pdate, num,   # noqa: E402
                             pid_of, clean_num, mtext, mdate)

T_WPR, T_DAILY, T_WEEKLY, T_BYL, T_KAM, T_SET, T_DATA, T_APPEND = (
    'Weekly Performance Report', 'Daily Snapshot', 'Weekly Snapshot', 'By League', 'Kam Static Ad Tracker',
    'Settings', 'DATA_Leagues', 'Kam_Append')
FEED_TABS = [T_DAILY, T_WEEKLY, T_BYL, T_DATA]
LOW_SPEND = 0.4        # warn when the latest day's ad spend is under this share of the prior 7-day average
MARK = '@@='           # Sheets-only formulas travel as text and are switched on after upload (find "@@=" -> "=")

# ---- DATA_Leagues: header in row 3, data from row 4. Order is fixed: formulas read columns by position.
DATA_HDR = ['Product ID', 'League Name', 'Metro', 'Season', 'Season Group', 'Start Date', 'End Date', 'Live Date',
            'Signups', 'Remaining', 'Capacity', 'Fill %', 'Net Revenue', 'Total Ad Spend', 'Meta Spend',
            'Meta Phase 0', 'Meta Phase 1', 'Google Spend', 'TikTok Spend', 'TikTok Phase 0', 'TikTok Phase 1',
            'Unattributed $', 'Meta Signups', 'Google Signups', 'TikTok Signups', 'Email Signups',
            'New Customer Signups', 'New Customer Net Revenue', 'Repeat Customer Signups',
            'Repeat Customer Net Revenue', 'Player Price', 'Day of Week', 'Time', 'League Address', 'Product URL',
            'Shopify Status', 'Board Status (Omni)', 'Registration Status (monday)', 'New or Renewal',
            'Payment Schedule (monday)', 'Courts per Hour', 'Court Rate ($/hr)', 'Hours of Play', 'Weeks',
            'Total Court Cost', 'Social Budget', 'Host Compensation', 'Sport', 'Facility', 'In Omni', 'On monday',
            'In Shopify pull',
            # added 2026-12-16; new columns go at the END so position lookups (Kam tab, WPR) keep working
            'League Ops Lead', 'Facility Marketing Manager', 'Organic Marketer', 'Waitlist Count', 'Usable Courts',
            # added 2026-12-18: Omni's own paid fields (people credited to paid ads, their net revenue)
            'Paid Purchasers', 'Paid-Attributed Net Revenue', 'Paid CAC', 'Paid ROAS',
            # added 2026-12-21: monday.com League Status (Upcoming, In Season, Completed, League Cancelled ...)
            'League Status (monday)']
DC = {h: i + 1 for i, h in enumerate(DATA_HDR)}
DATA_LAST = col_letter(len(DATA_HDR))
PREV_CHECKS = 9        # Settings rows 23 to 31: totals compared with the previous refresh
DATA_DATES = ('Start Date', 'End Date', 'Live Date')

# ---- Daily / Weekly Snapshot: group label (row 2), column label (row 3). Columns A:AM match the old tab.
SRC_EXTRA = ['Email', 'Refer A Friend', 'Organic marketing', 'Facility marketing', 'All other']
SNAP = [('', 'Date'),
        ('OVERALL BLENDED', 'Total Ad Spend'), ('', 'Signups'), ('', 'Net Revenue'),
        ('', 'Blended CAC (spend / orders)'), ('', 'Blended ROAS'),
        ('PAID ADS TOTAL', 'Spend'), ('', 'Purchases'), ('', 'Revenue'), ('', 'CAC'), ('', 'ROAS'),
        ('META TOTAL', 'Spend'), ('', 'Purchases'), ('', 'Revenue'), ('', 'CAC'), ('', 'ROAS'),
        ('META PHASE 0', 'Spend'), ('', 'Purchases (est.)'), ('', 'Revenue (est.)'), ('', 'CAC'), ('', 'ROAS'),
        ('META PHASE 1', 'Spend'), ('', 'Purchases (est.)'), ('', 'Revenue (est.)'), ('', 'CAC'), ('', 'ROAS'),
        ('GOOGLE ADS', 'Spend'), ('', 'Purchases'), ('', 'Revenue'), ('', 'CAC'), ('', 'ROAS'),
        ('ORDERS', 'Orders'),
        ('TIKTOK ADS', 'Spend'), ('', 'Purchases'), ('', 'Revenue'), ('', 'CAC'), ('', 'ROAS'),
        ('TIKTOK PHASES', 'Phase 0 Spend'), ('', 'Phase 1 Spend')]
for _s in SRC_EXTRA:
    SNAP += [(_s.upper() + ' (order source)', 'Signups'), ('', 'Revenue')]
SNAP_MONEY = {2, 4, 5, 7, 9, 10, 12, 14, 15, 17, 19, 20, 22, 24, 25, 27, 29, 30, 33, 35, 36, 38, 39} | {
    41 + 2 * i for i in range(len(SRC_EXTRA))}
SNAP_ROAS = {6, 11, 16, 21, 26, 31, 37}
SNAP_CAC = {5, 10, 15, 20, 25, 30, 36}

BYL_HDR = ['Status', 'Product ID', 'League Name', 'Metro', 'Season',
           'Days to Start', 'Start Date', 'Signups', 'Remaining', 'Capacity', 'Fill %', 'Net Revenue',
           'Total Ad Spend', 'Blended CAC', 'Blended ROAS', 'Paid CAC', 'Paid ROAS', 'Meta Spend', 'Meta Phase 0',
           'Meta Phase 1', 'Google Spend', 'TikTok Spend', 'TikTok Phase 0', 'TikTok Phase 1', 'Recommendation',
           'Meta Signups',
           'Google Signups', 'TikTok Signups', 'League Ops Lead', 'Facility Marketing Manager', 'Organic Marketer',
           'League Address', 'Payment Schedule (monday)', 'Shopify Status', 'Product URL', 'Live Date',
           'Waitlist Count', 'Usable Courts', "Courts We're Using", 'Day of Week', 'Time', 'Hours per Week']

# ---- Kam Static Ad Tracker: same 46 columns, same order as the old tab, plus three at the end.
KAM_HDR = ['Product ID', 'League Name', 'Meta P0', 'Meta P1', 'Meta P0 - Remarketing',
           'Meta P0 - TommyTalking video (awareness)', 'Google Ads P0 - Search',
           'Google Ads P0 - PMAX (creative test)', 'Google Ads P0 - PMAX (audience test)',
           'GADS P0 - Demand Gen (Awareness)', 'TikTok Phase 0', 'TikTok Phase 1', 'TikTok Phase 2', 'Blended CAC',
           'Start Date', 'Days Left Till Start', 'Remaining Signups', 'Current Signups', 'Max Capacity', 'Fill %',
           'Minimum 30 Signups?', 'Payment Terms', 'Season', 'League Address',
           'DMA \n(for TikTok location targeting)', 'Product URL', 'Notes', 'New or Renewal League',
           'Total Ad Spend', 'League Court Cost', 'ROAS', 'CAC', 'Total Net Revenue', 'Total Net Profit',
           'Total Gross Profit', 'Net Rev per New Customer', 'Net Profit per New Customer',
           'Net Rev per Repeat Customer', 'Net Profit per Repeat Customer', 'Player Price', 'Court Cost',
           'Gross Profit', 'Gross Margin', 'Gross ROI', 'Est. tCPP', 'Est. tROAS', 'Shopify Status',
           'Registration Status (monday)', 'Payment Schedule (monday)']
KC = {h: i + 1 for i, h in enumerate(KAM_HDR)}
KAM_TYPED = list(range(3, 14)) + [21, 22, 25, 27]          # C:M, U, V, Y, AA: Kam's cells, never rewritten
KAM_STATUS = ['Live', 'Do Not Run', 'No', 'Paused', "Let's Pause", "Let's Run"]
KAM_MIN30 = ['Yes', 'No', 'N/A', 'Canceled']
KAM_WIDTH_PX = [119, 392, 73, 74, 78, 100, 78, 87, 87, 78, 78, 78, 76, 70, 78, 69, 82, 82, 82, 60, 70, 301, 125,
                335, 160, 180, 292, 96, 82, 82, 82, 82, 82, 82, 82, 82, 82, 82, 82, 90, 70, 70, 70, 70, 70, 70,
                95, 150, 190]

NAVY, BLUE, YELLOW, PRIORITY, PHASE1 = '1F3864', '2E5496', 'FFD966', 'FFF2CC', 'F4B183'


def div(a, b):
    return round(a / b, 4) if b else None


def season_group(s):
    return re.sub(r'^(Early|Late|Mid)\s+', '', s or '').strip()


def load_shopify(paths):
    """Shopify product nodes from saved graphql_query results, keyed by product id."""
    out = {}
    for p in paths:
        raw = open(p, encoding='utf-8').read().strip()
        d = json.loads(raw)
        if isinstance(d, list) and d and isinstance(d[0], dict) and 'text' in d[0]:
            d = json.loads(d[0]['text'])
        for n in d['data']['products']['nodes']:
            mf = lambda k: ((n.get(k) or {}).get('value') or '').strip() or None   # noqa: E731
            sd = lambda k: (datetime.date.fromisoformat(mf(k)[:10]) if mf(k) else None)   # noqa: E731
            price = clean_num(((n.get('price') or {}).get('minVariantPrice') or {}).get('amount'))
            out[int(n['id'])] = {
                'title': n['title'], 'status': n['status'], 'type': n.get('productType') or '',
                'url': n.get('onlineStoreUrl') or f"https://sillypickles.com/products/{n['handle']}",
                'inventory': n.get('totalInventory') if n.get('tracksInventory') else None, 'price': price,
                'start': sd('start'), 'end': sd('end'), 'address': mf('address'), 'facility': mf('facility'),
                'day': mf('day'), 'timing': mf('timing'), 'season': mf('season'), 'sport': mf('sport'),
                'season_number': clean_num(mf('seasonNumber')),
                'published': (datetime.datetime.fromisoformat(n['publishedAt'].replace('Z', '+00:00'))
                              .astimezone(PT).date() if n.get('publishedAt') else None),
            }
    return out


def is_league_product(s):
    return 'league' in s['type'].lower() and not NON_LEAGUE.search(s['title'] or '')


def read_kam(path):
    """Rows of a saved read of the Kam tab (header in row 2, data from row 3): [(sheet_row, id, cells)]."""
    v = load_json(path).get('values', [])
    rows = []
    for i, r in enumerate(v[2:], start=3):
        p = pid_of(str(r[0]).replace(',', '').strip()) if r and str(r[0]).strip() else None
        if p:
            rows.append((i, p, r + [''] * (len(KAM_HDR) - len(r))))
    return rows


def kam_columns(path):
    """(DMA column, Notes column), 1-based, found by header name in row 2 of a saved read of the Kam tab.

    Kameron adds, renames and moves columns on that tab, so the refresh never assumes where these two are.
    None when a header is not in the read."""
    v = load_json(path).get('values', [])
    hdr = [str(h).strip() for h in (v[1] if len(v) > 1 else [])]
    find = lambda test: next((i + 1 for i, h in enumerate(hdr) if test(h)), None)   # noqa: E731
    return find(lambda h: h.upper().startswith('DMA')), find(lambda h: h.lower() == 'notes')


def read_byl_typed(path):
    """Columns people typed on By League, from a saved read of the whole tab: (headers, {product id: values}).

    A typed column is any column whose header is not one of the refresh's own (BYL_HDR), or that has no
    header but holds values. The refresh re-sorts the rows, so the cells are matched by Product ID."""
    v = load_json(path).get('values', [])
    h = next((i for i, r in enumerate(v[:10]) if 'Product ID' in [str(c).strip() for c in r]), None)
    if h is None:
        sys.exit('By League read: no header row with "Product ID" in the first 10 rows; not building, so '
                 'hand-typed columns on that tab are not lost')
    hdr = [str(c).strip() for c in v[h]]
    pid_col = hdr.index('Product ID')
    width = max(len(r) for r in v[h:])
    hdr += [''] * (width - len(hdr))
    body = [r + [''] * (width - len(r)) for r in v[h + 1:]]
    extra = [i for i in range(width) if hdr[i] not in BYL_HDR and (hdr[i] or any(str(r[i]).strip() for r in body))]

    def val(x):
        x = str(x).strip()
        return (float(x) if '.' in x else int(x)) if re.fullmatch(r'-?\d+(\.\d+)?', x) else (x or None)
    typed = {}
    for r in body:
        p = pid_of(str(r[pid_col]).replace(',', '').strip()) if str(r[pid_col]).strip() else None
        vals = [val(r[i]) for i in extra]
        if p and any(x is not None for x in vals):
            typed[p] = vals
    return [hdr[i] for i in extra], typed


def read_priority(path):
    """Product IDs whose row is filled yellow in a saved get_spreadsheet read of the Kam tab A3:D."""
    out = set()
    for r in load_json(path)['content']['sheets'][0]['data'][0].get('rowData', []):
        vals = r.get('values') or [{}]
        bg = (vals[0].get('userEnteredFormat') or {}).get('backgroundColor')
        p = (vals[0].get('userEnteredValue') or {}).get('numberValue')
        if p and bg and bg.get('red', 0) > 0.95 and bg.get('green', 0) > 0.9 and bg.get('blue', 0) < 0.9:
            out.add(int(p))
    return out


# ------------------------------------------------------------------------------------------ build
def build(a):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.formatting.rule import FormulaRule, ColorScaleRule
    from openpyxl.worksheet.datavalidation import DataValidation

    now = load_rows(a.now)
    need(now, ['Product ID', 'League', 'Season', 'Start', 'End', 'Registration live', 'League price', 'Sport',
               'Plays on', 'Play time', 'League duration (weeks)', 'Board status', 'City and state', 'Metro area',
               'Facility address', 'Facility', 'Signed up (per league)', 'Spots left (per league)',
               'Capacity (per league)', 'Net revenue to date (per league)',
               'Total paid ad spend to date (per league)', 'Meta spend to date (per league)',
               'Google spend to date (per league)', 'TikTok spend to date (per league)',
               'Allocated spend to date (per league)', 'Paid purchasers (per league)',
               'Paid-attributed net revenue (per league)', 'Paid CAC (per league)'], 'Omni league seasons')
    nr = load_rows(a.newrepeat)
    NEWCOL = 'New customer (first-ever paid registration in this league)'
    need(nr, ['Product ID', NEWCOL, 'Seats', 'Net revenue'], 'Omni new/repeat')
    src = load_rows(a.source)
    need(src, ['Product ID', 'Purchaser source row', 'Seats'], 'Omni purchaser source')
    sl = load_rows(a.spend_league)
    need(sl, ['Product ID', 'Platform', 'Paid spend', 'Named spend', 'Allocated spend'], 'Omni spend by league')
    sd = load_rows(a.spend_daily)
    need(sd, ['Report date', 'Platform', 'Paid spend', 'Named spend', 'Allocated spend', 'Unallocated spend'],
         'Omni spend by day')
    rd = load_rows(a.regs_daily)
    SRC = 'Attributed source row (this order)'
    need(rd, ['Ordered on Date', SRC, 'Order lines', 'Seats ordered', 'Net revenue'], 'Omni registrations by day')
    rl = load_rows(a.regs_meta_league_daily)
    need(rl, ['Ordered on Date', 'Product ID', SRC, 'Seats ordered', 'Net revenue'],
         'Omni Meta registrations by league and day')

    mon_items, seen = [], set()
    for p in a.monday:
        for it in load_json(p)['items']:
            if it['id'] not in seen:
                seen.add(it['id'])
                mon_items.append(it)
    mon = {}
    for it in sorted(mon_items, key=lambda it: it['updated_at'], reverse=True):
        p = pid_of((it['column_values'].get('text_mm6rbvex') or '').strip())
        if p and p not in mon:
            mon[p] = it
    shop = load_shopify(a.shopify)
    kam_rows = read_kam(a.kam)
    kam_ids = [p for _, p, _ in kam_rows]
    if not a.template and not a.byl:
        sys.exit('--byl is required for the daily feed: a saved read of the whole By League tab, so the '
                 'columns people typed there are carried over instead of wiped')
    byl_extra, byl_typed = read_byl_typed(a.byl) if a.byl else ([], {})

    run_at = datetime.datetime.now(datetime.timezone.utc)
    if a.run_at:
        run_at = datetime.datetime.fromisoformat(a.run_at).astimezone(datetime.timezone.utc)
    run_pt = run_at.astimezone(PT)
    run_naive = run_pt.replace(tzinfo=None, microsecond=0)
    today = run_pt.date()

    # ---- Omni per-league lookups. Phase split and Unattributed $ are Omni's own fields, read as is.
    named = collections.defaultdict(lambda: collections.defaultdict(float))
    alloc = collections.defaultdict(lambda: collections.defaultdict(float))
    spend = collections.defaultdict(lambda: collections.defaultdict(float))
    for r in sl:
        p = pid_of(r['Product ID'])
        named[p][r['Platform']] += num(r['Named spend'])
        alloc[p][r['Platform']] += num(r['Allocated spend'])
        spend[p][r['Platform']] += num(r['Paid spend'])
    newrep = collections.defaultdict(lambda: [0, 0.0, 0, 0.0])
    for r in nr:
        x = newrep[pid_of(r['Product ID'])]
        i = 0 if r[NEWCOL] else 2
        x[i] += num(r['Seats'])
        x[i + 1] += num(r['Net revenue'])
    bysrc = collections.defaultdict(lambda: collections.defaultdict(float))
    for r in src:
        bysrc[pid_of(r['Product ID'])][r['Purchaser source row']] += num(r['Seats'])

    omni, excluded = {}, []
    for r in now:
        p = pid_of(r['Product ID'])
        if p is None:
            continue
        if NON_LEAGUE.search(r['League'] or ''):
            excluded.append(f"{p} {r['League']}")
            continue
        if p in omni:
            sys.exit('Omni league seasons has a Product ID twice; expected one row per league season')
        omni[p] = r
    skip = {int(e.split(' ', 1)[0]) for e in excluded}
    shop_only = [p for p, s in shop.items() if p not in omni and p not in skip and is_league_product(s)
                 and s['status'] in ('ACTIVE', 'UNLISTED')]
    mon_only = [p for p in mon if p not in omni and p not in skip and p not in shop_only
                and not NON_LEAGUE.search(mon[p].get('name') or '')]

    def league(p):
        r, it, s = omni.get(p, {}), mon.get(p), shop.get(p)
        m = (lambda cid: mtext(it, cid)) if it else (lambda cid: None)
        mn = (lambda cid: clean_num(mtext(it, cid))) if it else (lambda cid: None)
        md = (lambda cid: mdate(it, cid)) if it else (lambda cid: None)
        # House rule: Shopify is the source of truth for league details once a product is live.
        live_shop = s if s and s['status'] in ('ACTIVE', 'UNLISTED') else None
        sv = (lambda k: live_shop[k] if live_shop and live_shop[k] not in (None, '') else None)
        name = (s['title'] if s else None) or r.get('League') or (it['name'] if it else None)
        # Season as the product title words it ("Late Winter 2027"); Omni reads the same title.
        season = r.get('Season') or (name.rsplit('|', 1)[1].strip() if name and '|' in name else '') or (
            sv('season') or m('text_mm97335f') or '')
        start = sv('start') or pdate(r.get('Start')) or md('date4')
        end = sv('end') or pdate(r.get('End')) or md('date_mm6akgra')
        livedate = pdate(r.get('Registration live')) or (s['published'] if s else None)
        signups = r.get('Signed up (per league)') if r else None
        signups = signups if isinstance(signups, (int, float)) else None
        omni_left = r.get('Spots left (per league)')
        omni_left = omni_left if isinstance(omni_left, (int, float)) else None
        remaining = s['inventory'] if live_shop and s['inventory'] is not None else omni_left
        cap = r.get('Capacity (per league)')
        if not (isinstance(cap, (int, float)) and cap):
            cap = (signups or 0) + remaining if remaining is not None and (signups or remaining) else (
                mn('formula_mm6cttpj') or None)
        metro = r.get('Metro area') or (name.split(':', 1)[0].strip() if name and ':' in name else None) or (
            m('dropdown_mm8b1avv') or r.get('City and state'))
        courts, hours = mn('numeric_mm6crvgr'), mn('numeric_mm6cpqfx')
        wk = re.search(r'\d+', m('color_mm8548hc') or '')
        weeks = int(wk.group()) if wk else (r.get('League duration (weeks)') or None)
        rates = [x for x in (mn('numeric_mm8579px'), mn('numeric_mm854hyr'), mn('numeric_mm97fyp6')) if x]
        proj = mn('formula_mm898vbj')
        if len(rates) == 1:
            rate = rates[0]
        elif proj and courts and hours and weeks:
            rate = round(proj / (courts * hours * weeks), 2)
        else:
            rate = max(rates) if rates else None
        renewal = m('color_mm8g174')
        if renewal:
            renewal = 'Renewal' if 'renew' in renewal.lower() else ('New' if 'new' in renewal.lower() else renewal)
        elif s and s['season_number']:
            renewal = 'New' if s['season_number'] == 1 else 'Renewal'
        n = newrep[p]
        # Cancelled (John, 2026-12-21): monday.com says "League Cancelled" in League Status or Registration Status.
        league_status, reg_status = m('color_mm90pqcw'), m('color_mm6a1v0d')
        cancelled = any('cancel' in (x or '').lower() for x in (league_status, reg_status))
        waitlist = r.get('Still waiting (per league)')
        meta, goog, tt = (num(r.get(f'{k} spend to date (per league)')) for k in ('Meta', 'Google', 'TikTok'))
        net = num(r.get('Net revenue to date (per league)'))
        ad = num(r.get('Total paid ad spend to date (per league)'))
        # Omni's own paid figures, read as is. Paid CAC = spend / people whose first order in the league came
        # through a paid ad and who still hold a seat. Paid ROAS = Omni's paid-attributed net revenue / spend
        # (the same division as Omni's Paid ROAS measure).
        onum = lambda k: r.get(k) if isinstance(r.get(k), (int, float)) else None   # noqa: E731
        paid_people, paid_rev = onum('Paid purchasers (per league)'), onum('Paid-attributed net revenue (per league)')
        paid_cac = onum('Paid CAC (per league)')
        d = {
            'Product ID': p, 'League Name': name, 'Metro': metro, 'Season': season or None,
            'Season Group': season_group(season) or None, 'Start Date': start, 'End Date': end,
            'Live Date': livedate, 'Signups': signups, 'Remaining': remaining, 'Capacity': cap,
            'Fill %': div(signups or 0, cap) if cap else None,
            'Net Revenue': net if r else None, 'Total Ad Spend': ad if r else None,
            'Meta Spend': meta if r else None, 'Meta Phase 0': round(alloc[p]['Meta'], 2) if r else None,
            'Meta Phase 1': round(named[p]['Meta'], 2) if r else None, 'Google Spend': goog if r else None,
            'TikTok Spend': tt if r else None, 'TikTok Phase 0': round(alloc[p]['TikTok'], 2) if r else None,
            'TikTok Phase 1': round(named[p]['TikTok'], 2) if r else None,
            'Unattributed $': num(r.get('Allocated spend to date (per league)')) if r else None,
            'Meta Signups': bysrc[p]['Meta'] if r else None, 'Google Signups': bysrc[p]['Google'] if r else None,
            'TikTok Signups': bysrc[p]['TikTok'] if r else None, 'Email Signups': bysrc[p]['Email'] if r else None,
            'New Customer Signups': n[0] if r else None, 'New Customer Net Revenue': round(n[1], 2) if r else None,
            'Repeat Customer Signups': n[2] if r else None,
            'Repeat Customer Net Revenue': round(n[3], 2) if r else None,
            'Player Price': sv('price') or r.get('League price') or mn('numeric_mm6jv87e'),
            'Day of Week': sv('day') or r.get('Plays on') or m('color_mm6rchdz'),
            'Time': sv('timing') or r.get('Play time') or m('text_mm6j4z8x'),
            'League Address': sv('address') or m('location_mm95r5jm') or r.get('Facility address'),
            'Product URL': (s['url'] if s else None) or m('link_mm7n424j'),
            'Shopify Status': s['status'] if s else None, 'Board Status (Omni)': r.get('Board status'),
            'Registration Status (monday)': reg_status, 'New or Renewal': renewal,
            'League Status (monday)': league_status, 'Cancelled': cancelled,
            'Payment Schedule (monday)': m('color_mm8c13hh'), 'Courts per Hour': courts,
            'Court Rate ($/hr)': rate, 'Hours of Play': hours, 'Weeks': weeks, 'Total Court Cost': proj or None,
            'Social Budget': mn('numeric_mm8rxdr0'), 'Host Compensation': mn('formula_mm85f5a1'),
            'Sport': sv('sport') or r.get('Sport') or m('color_mm8g2b7z'),
            'Facility': sv('facility') or r.get('Facility'), 'In Omni': 'Yes' if r else 'No',
            'On monday': 'Yes' if it else 'No', 'In Shopify pull': 'Yes' if s else 'No',
            # monday: League Operations Manager, Facility Marketing Lead, Organic Marketing Lead
            'League Ops Lead': m('multiple_person_mm8g76ny'),
            'Facility Marketing Manager': m('multiple_person_mm9279j8'),
            'Organic Marketer': r.get('Organic lead') or m('multiple_person_mm92n78w'),
            # Omni: people still on the waitlist right now
            'Waitlist Count': waitlist if isinstance(waitlist, (int, float)) else None,
            # monday: Total Number of Courts at Facility
            'Usable Courts': mn('numeric_mm985zp6'),
            'Paid Purchasers': paid_people, 'Paid-Attributed Net Revenue': paid_rev,
            'Paid CAC': round(paid_cac, 2) if paid_cac is not None else None,
            'Paid ROAS': div(paid_rev, ad) if r and ad and paid_rev is not None else None,
        }
        return {k: (None if v == '' else v) for k, v in d.items()}

    leagues = [league(p) for p in list(omni) + shop_only + mon_only]
    leagues.sort(key=lambda d: (-(d['Start Date'] or datetime.date(1900, 1, 1)).toordinal(), d['League Name'] or ''))
    by_id = {d['Product ID']: d for d in leagues}
    tot = collections.Counter()
    for d in leagues:
        tot['signups'] += d['Signups'] or 0
        tot['net_revenue'] += d['Net Revenue'] or 0
        tot['ad_spend'] += d['Total Ad Spend'] or 0
        tot['unattributed'] += d['Unattributed $'] or 0

    # ---- daily numbers
    last_spend = max(pdate(r['Report date']) for r in sd)
    end = min(today - datetime.timedelta(days=1), last_spend)   # today is partial; never past the last spend day
    day = collections.defaultdict(lambda: collections.defaultdict(float))
    for r in sd:
        d, pf = pdate(r['Report date']), r['Platform']
        day[d][pf + '_p1'] += num(r['Named spend'])
        day[d][pf + '_p0'] += num(r['Allocated spend']) + num(r['Unallocated spend'])
    other_sources = set()
    for r in rd:
        d, s = pdate(r['Ordered on Date']), r[SRC]
        if s not in ('Meta', 'Google', 'TikTok') and s not in SRC_EXTRA:
            other_sources.add(s)
            s = 'All other'
        day[d]['seats'] += num(r['Seats ordered'])
        day[d]['rev'] += num(r['Net revenue'])
        day[d]['lines'] += num(r['Order lines'])
        day[d][s + '_s'] += num(r['Seats ordered'])
        day[d][s + '_r'] += num(r['Net revenue'])
    # Meta orders by phase: an estimate. Each league's Meta-credited orders are split by the share of that
    # league's Meta spend that came from ads naming it (Phase 1) vs shared ads (Phase 0).
    for r in rl:
        if r[SRC] != 'Meta':
            continue
        d, p = pdate(r['Ordered on Date']), pid_of(r['Product ID'])
        share = (named[p]['Meta'] / spend[p]['Meta']) if p and spend[p]['Meta'] > 0 else 0.0
        share = max(0.0, min(1.0, share))
        day[d]['m1_s'] += num(r['Seats ordered']) * share
        day[d]['m1_r'] += num(r['Net revenue']) * share

    BASE = ['seats', 'rev', 'lines', 'Meta_p0', 'Meta_p1', 'Google', 'TikTok_p0', 'TikTok_p1', 'Meta_s', 'Meta_r',
            'm1_s', 'm1_r', 'Google_s', 'Google_r', 'TikTok_s', 'TikTok_r'] + [
            f'{s}_{k}' for s in SRC_EXTRA for k in 'sr']

    def base_of(d):
        x = day[d]
        b = {k: x[k] for k in BASE}
        b['Google'] = x['Google_p0'] + x['Google_p1']
        b['m1_s'] = min(x['m1_s'], x['Meta_s'])
        return b

    def snap_row(label, b):
        meta = b['Meta_p0'] + b['Meta_p1']
        tt = b['TikTok_p0'] + b['TikTok_p1']
        total = meta + b['Google'] + tt
        pp, pr = b['Meta_s'] + b['Google_s'] + b['TikTok_s'], b['Meta_r'] + b['Google_r'] + b['TikTok_r']
        m0s, m0r = b['Meta_s'] - b['m1_s'], b['Meta_r'] - b['m1_r']
        r2 = lambda v: round(v, 2)   # noqa: E731
        row = [label, r2(total), b['seats'], r2(b['rev']), div(total, b['lines']), div(b['rev'], total),
               r2(total), pp, r2(pr), div(total, pp), div(pr, total),
               r2(meta), b['Meta_s'], r2(b['Meta_r']), div(meta, b['Meta_s']), div(b['Meta_r'], meta),
               r2(b['Meta_p0']), r2(m0s), r2(m0r), div(b['Meta_p0'], m0s), div(m0r, b['Meta_p0']),
               r2(b['Meta_p1']), r2(b['m1_s']), r2(b['m1_r']), div(b['Meta_p1'], b['m1_s']),
               div(b['m1_r'], b['Meta_p1']),
               r2(b['Google']), b['Google_s'], r2(b['Google_r']), div(b['Google'], b['Google_s']),
               div(b['Google_r'], b['Google']),
               b['lines'],
               r2(tt), b['TikTok_s'], r2(b['TikTok_r']), div(tt, b['TikTok_s']), div(b['TikTok_r'], tt),
               r2(b['TikTok_p0']), r2(b['TikTok_p1'])]
        for s in SRC_EXTRA:
            row += [b[f'{s}_s'], r2(b[f'{s}_r'])]
        return row

    days, d = [], START
    while d <= end:
        days.append(d)
        d += datetime.timedelta(days=1)
    daily_rows = [snap_row(d, base_of(d)) for d in reversed(days)]
    dtot = collections.Counter()
    for d in days:
        b = base_of(d)
        dtot['signups'] += b['seats']
        dtot['net_revenue'] += b['rev']
        dtot['meta_spend'] += b['Meta_p0'] + b['Meta_p1']
        dtot['google_spend'] += b['Google']
        dtot['tiktok_spend'] += b['TikTok_p0'] + b['TikTok_p1']
    # ---- Data warnings: things that look wrong in what Omni returned. They show in the status banner.
    warnings = []
    md_ = lambda x: f'{x.month}/{x.day}'   # noqa: E731
    expected = today - datetime.timedelta(days=1)
    if end < expected:
        warnings.append(f'Omni spend only runs through {md_(end)}, expected {md_(expected)}')
    last, prior = base_of(end), [base_of(end - datetime.timedelta(days=i)) for i in range(1, 8)]
    spend = {'Meta': lambda b: b['Meta_p0'] + b['Meta_p1'], 'Google': lambda b: b['Google'],
             'TikTok': lambda b: b['TikTok_p0'] + b['TikTok_p1']}
    zero = [k for k, f in spend.items() if f(last) <= 0 and sum(f(b) for b in prior) / 7 >= 50]
    for k in zero:
        warnings.append(f'No {k} spend on {md_(end)} (7-day average ${sum(spend[k](b) for b in prior) / 7:,.0f}): '
                        'the ad data may have loaded late')
    tot_last = sum(f(last) for f in spend.values())
    tot_avg = sum(f(b) for f in spend.values() for b in prior) / 7
    if not zero and tot_avg >= 100 and tot_last < LOW_SPEND * tot_avg:
        warnings.append(f'Ad spend on {md_(end)} is ${tot_last:,.0f}, under {LOW_SPEND:.0%} of the 7-day average '
                        f'${tot_avg:,.0f}: the ad data may have loaded late')
    if last['seats'] <= 0 and sum(b['seats'] for b in prior) > 0:
        warnings.append(f'No signups on {md_(end)}')
    warn_text = '; '.join(warnings) if warnings else 'None'

    weeks = collections.OrderedDict()
    for d in days:
        sunday = d + datetime.timedelta(days=6 - d.weekday())
        if sunday > end:
            continue                              # the current week is not finished
        w = weeks.setdefault(sunday, collections.Counter())
        for k, v in base_of(d).items():
            w[k] += v
    weekly_rows = [snap_row(s, {k: w[k] for k in BASE}) for s, w in reversed(list(weeks.items()))]

    # ---- By League: upcoming leagues
    def upcoming(d):
        if d['In Omni'] == 'No' and d['In Shopify pull'] == 'No':
            return False
        if d['Shopify Status'] in ('DRAFT', 'ARCHIVED'):
            return False
        if d['Start Date'] is None:
            return d['Board Status (Omni)'] not in (None, 'NOT ACTIVE') or d['Shopify Status'] == 'ACTIVE'
        return d['Start Date'] > today
    byl = sorted((d for d in leagues if upcoming(d)),
                 key=lambda d: (d['Start Date'] or datetime.date(2999, 1, 1), d['League Name'] or ''))

    # ---- Kam tab: what is on it, what to add
    # In a feed run the DMA and Notes columns are found by header on the live tab; the template uses its own layout.
    KDMA, KNOTES = (KC['DMA \n(for TikTok location targeting)'], KC['Notes']) if a.template else kam_columns(a.kam)
    for name, col in (('DMA', KDMA), ('Notes', KNOTES)):
        if not col:
            warnings.append(f'Kam tab: no {name} column found by its header, so new leagues are added without it')
    warn_text = '; '.join(warnings) if warnings else 'None'
    metro_dma = collections.defaultdict(collections.Counter)
    for _, p, c in kam_rows:
        dma = str(c[KDMA - 1]).strip() if KDMA and len(c) >= KDMA else ''
        if dma and p in by_id and by_id[p]['Metro']:
            metro_dma[by_id[p]['Metro']][dma] += 1
    kam_set = set(kam_ids)
    kam_new = [d for d in byl if d['Product ID'] not in kam_set]
    kam_unknown = [p for p in kam_ids if p not in by_id]
    kam_next = (max(i for i, _, _ in kam_rows) + 1) if kam_rows else 3
    stamp = f'{today.month}/{today.day}/{today.strftime("%y")}'

    def new_kam_cells(d):
        """{column: value} for a league the refresh adds to the Kam tab."""
        dma = metro_dma.get(d['Metro'])
        cells = {1: d['Product ID']}
        if KDMA:
            cells[KDMA] = dma.most_common(1)[0][0] if dma else None
        if KNOTES:
            cells[KNOTES] = f'Added {stamp} by daily refresh. Statuses not set yet.'
        return cells

    # ------------------------------------------------------------------------------ workbook
    wb = Workbook()
    wb._named_styles['Normal'].font = Font(name='Arial', size=10)
    WHITE = Font(name='Arial', size=10, bold=True, color='FFFFFF')
    BOLD = Font(name='Arial', size=10, bold=True)
    fill = lambda c: PatternFill('solid', fgColor=c)   # noqa: E731
    WRAP = Alignment(wrap_text=True, vertical='center')
    template = a.template
    PAD = {T_DAILY: 1500, T_WEEKLY: 400, T_BYL: 800, T_KAM: 1500} if template else {}

    def head(ws, row, n, color=NAVY, c0=1):
        for c in range(c0, n + 1):
            x = ws.cell(row=row, column=c)
            x.font, x.fill, x.alignment = WHITE, fill(color), WRAP

    def widths(ws, px):
        for i, w in enumerate(px, start=1):
            ws.column_dimensions[col_letter(i)].width = round(w / 7.0, 1)

    # ---- Weekly Performance Report (template only)
    if template:
        ws = wb.active
        ws.title = T_WPR
        build_wpr(ws, head, fill, BOLD, WHITE)
    else:
        wb.remove(wb.active)

    # ---- Daily / Weekly Snapshot
    S = f"'{T_SET}'" if ' ' in T_SET else T_SET
    STATUS = f'={S}!$B$2'
    NOTE_COL = 12              # the banner text spills over the empty cells to its right, so the note sits further out

    def snapshot(title, first_label, note, rows, pad):
        ws = wb.create_sheet(title)
        ws.cell(row=1, column=1, value=title.upper()).font = BOLD     # column A is frozen: keep A1 short
        ws.cell(row=1, column=2, value=STATUS).font = BOLD            # tracker status banner (Settings!B2)
        ws.cell(row=1, column=NOTE_COL, value=note)
        for c, (g, h) in enumerate(SNAP, start=1):
            ws.cell(row=2, column=c, value=g or None)
            ws.cell(row=3, column=c, value=first_label if c == 1 else h)
        head(ws, 2, len(SNAP), BLUE)
        head(ws, 3, len(SNAP))
        for r in rows:
            ws.append(r)
        for row in range(4, max(len(rows) + 3, pad) + 1):
            for c in range(1, len(SNAP) + 1):
                x = ws.cell(row=row, column=c)
                x.number_format = ('m/d/yyyy' if c == 1 else '$#,##0.00' if c in SNAP_CAC else '0.00"x"'
                                   if c in SNAP_ROAS else '$#,##0' if c in SNAP_MONEY else '#,##0')
        ws.freeze_panes = 'B4'
        widths(ws, [95] + [92] * (len(SNAP) - 1))
        ws.row_dimensions[3].height = 30
        return ws

    snapshot(T_DAILY, 'Date', 'Source: Omni. Conversions = Omni last-click orders by attributed '
             'source. Meta purchases and revenue by phase are estimates. Trusted from Oct 1, 2026; earlier rows '
             'are kept for reference. Rewritten by the daily refresh: do not edit.', daily_rows, PAD.get(T_DAILY, 0))
    snapshot(T_WEEKLY, 'Week Ending (Sun)', 'Weeks run Monday to Sunday; only finished weeks '
             'are shown. Source: Omni. Rewritten by the daily refresh: do not edit.', weekly_rows,
             PAD.get(T_WEEKLY, 0))

    # ---- By League
    ws = wb.create_sheet(T_BYL)
    ws.cell(row=1, column=1, value='BY LEAGUE').font = BOLD             # columns A:C are frozen: keep A1 short
    ws.cell(row=1, column=3, value=STATUS).font = BOLD                  # tracker status banner (Settings!B2)
    ws.cell(row=1, column=4, value='Upcoming leagues, sorted by start date. Signups, revenue and spend: Omni. '
            'Remaining spots, dates, times, status: Shopify. People, courts, hours: monday.com. Waitlist: Omni. '
            'Blended = spend over all signups and all net revenue. Paid = Omni: spend over people whose first '
            'order in the league came from a paid ad; paid-ad net revenue over spend. '
            'CANCELLED = monday.com League Status or Registration Status says League Cancelled. '
            'Rewritten by the daily refresh: do not edit.')
    for c, h in enumerate(BYL_HDR, start=1):
        ws.cell(row=2, column=c, value=h)
    head(ws, 2, len(BYL_HDR))
    L = {h: col_letter(i + 1) for i, h in enumerate(BYL_HDR)}     # formulas find columns by header name
    ST, DAYS, START_, SU, REM, FILL, CAC, LIVE = (L[h] for h in (
        'Status', 'Days to Start', 'Start Date', 'Signups', 'Remaining', 'Fill %', 'Blended CAC', 'Live Date'))
    for i, d in enumerate(byl):
        r = i + 3
        sp, su = d['Total Ad Spend'], d['Signups']
        row = {h: d.get(h) for h in BYL_HDR}
        row.update({
            'Hours per Week': d['Hours of Play'], "Courts We're Using": d['Courts per Hour'],
            'Status': f'=IF({START_}{r}="","NO START DATE",IF(AND({REM}{r}<=0,{SU}{r}>0),"SOLD OUT",'
                      f'IF(AND({REM}{r}<=0,{SU}{r}<=0),"CHECK INV",IF({DAYS}{r}<=0,"STARTED",'
                      f'IF({DAYS}{r}<={S}!$B$19,"CLOSING SOON",IF(AND({LIVE}{r}<>"",TODAY()-{LIVE}{r}<={S}!$B$18),'
                      f'"JUST LIVE","LIVE"))))))',
            'Days to Start': f'=IF({START_}{r}="","",{START_}{r}-TODAY())',
            'Blended CAC': div(sp, su) if sp is not None and su else None,
            'Blended ROAS': div(d['Net Revenue'], sp) if sp else None,
            'Recommendation': f'=IF({ST}{r}="NO START DATE","Fix start date first",IF(OR({ST}{r}="SOLD OUT",'
                              f'{ST}{r}="STARTED",{FILL}{r}>=1),"Pause spend",IF(AND({DAYS}{r}>{S}!$B$15,'
                              f'{FILL}{r}>={S}!$B$14),"Increase capacity",IF(AND({DAYS}{r}<={S}!$B$15,'
                              f'{FILL}{r}<0.6),"Investigate - underfilling",IF(AND({SU}{r}>=10,{DAYS}{r}<=21,'
                              f'ISNUMBER({CAC}{r}),{CAC}{r}>{S}!$B$17*{S}!$B$16),"Investigate - high CAC",'
                              f'"Keep live")))))',
        })
        if d['Cancelled']:
            # monday.com says the league is cancelled: that beats LIVE, SOLD OUT and the rest
            row['Status'] = 'CANCELLED'
            row['Recommendation'] = 'Cancelled: pause spend'
        for c, h in enumerate(BYL_HDR, start=1):
            ws.cell(row=r, column=c, value=row[h])
        # columns people typed on the live tab ride along on their league's row, to the right of ours
        for c, x in enumerate(byl_typed.get(pid_of(d['Product ID']), []), start=len(BYL_HDR) + 1):
            ws.cell(row=r, column=c, value=x)
    for c, h in enumerate(byl_extra, start=len(BYL_HDR) + 1):
        ws.cell(row=2, column=c, value=h or None)
    byl_cols = len(BYL_HDR) + len(byl_extra)
    byl_on_tab = {pid_of(d['Product ID']) for d in byl}
    byl_typed_dropped = sorted(str(p) for p in byl_typed if p not in byl_on_tab)
    byl_last = len(byl) + 2
    USD0 = '$#,##0'
    BYL_FMT = {'Product ID': '0', 'Days to Start': '0', 'Start Date': 'm/d/yyyy', 'Fill %': '0.0%',
               'Net Revenue': USD0, 'Total Ad Spend': USD0, 'Blended CAC': '$#,##0.00', 'Blended ROAS': '0.00"x"',
               'Paid CAC': '$#,##0.00', 'Paid ROAS': '0.00"x"',
               'Meta Spend': USD0, 'Meta Phase 0': USD0, 'Meta Phase 1': USD0, 'Google Spend': USD0,
               'TikTok Spend': USD0, 'TikTok Phase 0': USD0, 'TikTok Phase 1': USD0, 'Live Date': 'm/d/yyyy'}
    for row in range(3, max(byl_last, PAD.get(T_BYL, 0)) + 1):
        for h, f in BYL_FMT.items():
            ws.cell(row=row, column=BYL_HDR.index(h) + 1).number_format = f
    ws.freeze_panes = 'D3'
    ws.auto_filter.ref = f'A2:{col_letter(byl_cols)}{max(byl_last, 3)}'
    BYL_W = {'Status': 105, 'Product ID': 115, 'League Name': 420, 'Metro': 150, 'League Address': 300,
             'Season': 125, 'Day of Week': 95, 'Time': 130, 'Hours per Week': 75, 'Recommendation': 190,
             'League Ops Lead': 150, 'Facility Marketing Manager': 150, 'Organic Marketer': 150,
             'Payment Schedule (monday)': 190, 'Shopify Status': 100, 'Product URL': 300}
    widths(ws, [BYL_W.get(h, 88) for h in BYL_HDR])
    ws.row_dimensions[2].height = 30
    if template:
        rng = 'A3:A2000'
        for text, color in (('SOLD OUT', 'C6EFCE'), ('CHECK INV', 'FFC7CE'), ('CLOSING SOON', 'FFEB9C'),
                            ('JUST LIVE', 'BDD7EE'), ('STARTED', 'D9D9D9'), ('NO START DATE', 'FFC7CE'),
                            ('CANCELLED', 'F4B183')):
            ws.conditional_formatting.add(rng, FormulaRule(formula=[f'$A3="{text}"'], fill=fill(color)))
        ws.conditional_formatting.add(f'{FILL}3:{FILL}2000', ColorScaleRule(
            start_type='num', start_value=0, start_color='F8696B', mid_type='num', mid_value=0.5,
            mid_color='FFEB84', end_type='num', end_value=1, end_color='63BE7B'))

    # ---- Settings
    ws = wb.create_sheet(T_SET)
    D = T_DATA
    checks = [
        ('Leagues in DATA_Leagues', len(leagues), f'COUNT({D}!A4:A)'),
        ('Unique product IDs', len(leagues), f'COUNTUNIQUE({D}!A4:A)'),
        ('Total signups (leagues)', tot['signups'], f'SUM({D}!{col_letter(DC["Signups"])}4:{col_letter(DC["Signups"])})'),
        ('Total net revenue (leagues)', round(tot['net_revenue'], 2),
         f'ROUND(SUM({D}!{col_letter(DC["Net Revenue"])}4:{col_letter(DC["Net Revenue"])}),2)'),
        ('Total ad spend (leagues)', round(tot['ad_spend'], 2),
         f'ROUND(SUM({D}!{col_letter(DC["Total Ad Spend"])}4:{col_letter(DC["Total Ad Spend"])}),2)'),
        ('Days in Daily Snapshot', len(daily_rows), f"COUNT('{T_DAILY}'!A4:A)"),
        ('Daily Snapshot signups', dtot['signups'], f"SUM('{T_DAILY}'!C4:C)"),
        ('Daily Snapshot Meta spend', round(dtot['meta_spend'], 2), f"ROUND(SUM('{T_DAILY}'!L4:L),2)"),
        ('Weeks in Weekly Snapshot', len(weekly_rows), f"COUNT('{T_WEEKLY}'!A4:A)"),
        ('Leagues in By League', len(byl), f"COUNT('{T_BYL}'!B3:B)"),
        ('Upcoming leagues missing from the Kam tab', 0,
         f"SUMPRODUCT(('{T_BYL}'!B3:B<>\"\")*ISNA(MATCH('{T_BYL}'!B3:B,'{T_KAM}'!A3:A,0)))"),
        ('Kam tab rows with no league data', len(kam_unknown),
         f"SUMPRODUCT(('{T_KAM}'!A3:A<>\"\")*ISNA(MATCH('{T_KAM}'!A3:A,{D}!A4:A,0)))"),
    ]
    settings = [
        ('SETTINGS. Yellow cells are yours to edit. Everything else is filled by the daily refresh.', None, None),
        ('TRACKER STATUS', '=IF($B$21<>"ALL OK","BROKEN: a refresh check failed. See the checks on the Settings tab.",'
         'IF($B$36>$B$37,"STALE: last refreshed "&TEXT($B$4,"m/d h:mm AM/PM")&" PT. The daily refresh did not '
         'finish.",IF(COUNTIF($F$23:$F$34,"DROPPED")>0,"WARNING: a total fell more than 1% since the previous '
         'refresh. See Settings column F.",IF($B$38<>"None","WARNING: "&$B$38,"OK: refreshed "&'
         'TEXT($B$4,"m/d h:mm AM/PM")&" PT, data through "&TEXT($B$3,"m/d")))))', None),
        ('Data through', f'={D}!$F$1', 'Last full day of Omni data'),
        ('Last refreshed (PT)', f'={D}!$D$1', None),
        ('Report season', 'Winter 2027', 'Used by the season tables on Weekly Performance Report. Early and Late '
         'sub-seasons count toward the main season (Early Winter 2027 = Winter 2027).'),
        ('Quarter label', '=IF($B$3="","","Q"&(MOD(ROUNDUP(MONTH($B$3)/3,0)+2,4)+1))',
         'Assumes a fiscal year starting April 1 (Oct to Dec = Q3, as the old report labeled it). Type over it '
         'to change.'),
        ('Quarter start', '=IF($B$3="","",DATE(YEAR($B$3),FLOOR((MONTH($B$3)-1)/3,1)*3+1,1))', 'Calendar quarter of the data-through date'),
        ('Quarter end', '=IF($B$3="","",EDATE($B$7,3)-1)', None),
        ('Days in quarter', '=IF($B$3="","",$B$8-$B$7+1)', None),
        ('% of quarter elapsed', '=IF($B$3="","",($B$3-$B$7+1)/$B$9)', None),
        ('Net revenue target (quarter)', 1900000, 'Goal set by John'),
        ('Ad spend target (% of revenue)', 0.3, 'Goal set by John'),
        ('Blended ROAS target', 3.33, 'Goal set by John'),
        ('Near-full threshold (fill %)', 0.9, 'By League: "Increase capacity" at or above this fill'),
        ('Min days to start for capacity increase', 12, 'By League'),
        ('High-CAC multiple', 1.5, 'By League: "Investigate - high CAC" when CAC is above target x this'),
        ('Default target CAC (tCPP)', 35, 'By League high-CAC flag and Kam tab Est. tCPP'),
        ('Just-live window (days)', 10, 'By League status JUST LIVE'),
        ('Closing-soon window (days)', 7, 'By League status CLOSING SOON'),
        (None, None, None),
        ('REFRESH CHECKS', MARK + 'IF(COUNTIF(D23:D40,"MISMATCH")=0,"ALL OK","CHECK")', None),
        ('Check', 'Refresh expects', 'In the workbook now'),
    ]
    for r in settings:
        ws.append(list(r))
    for i, (label, expect, formula) in enumerate(checks):
        r = 23 + i
        ws.cell(row=r, column=1, value=label)
        ws.cell(row=r, column=2, value=f'={D}!${col_letter(4 + i)}$2')
        ws.cell(row=r, column=3, value=MARK + formula)
        ws.cell(row=r, column=4, value=f'=IF(ROUND(B{r}-C{r},2)=0,"OK","MISMATCH")')
    ws.cell(row=22, column=4, value='Result')
    ws.cell(row=22, column=5, value='Previous refresh')
    ws.cell(row=22, column=6, value='vs previous')
    for r in range(23, 23 + PREV_CHECKS):      # totals that should never fall; the batch fills column E
        ws.cell(row=r, column=6, value=f'=IF($E{r}="","",IF($C{r}<$E{r}*0.99,"DROPPED","OK"))')
    for r, (label, v, note) in enumerate((
            ('Hours since last refresh', '=IF($B$4="","",ROUND((NOW()-$B$4)*24,1))', None),
            ('Flag as stale after (hours)', 26, 'The daily refresh runs about 7am PT'),
            ('Data warnings from the last refresh', f'=IF({D}!$J$1="","None",{D}!$J$1)',
             'Late or missing ad spend, no signups, data not through yesterday')), start=36):
        for c, x in enumerate((label, v, note), start=1):
            ws.cell(row=r, column=c, value=x)
    ws.cell(row=37, column=2).fill = fill(PRIORITY)
    ws.cell(row=2, column=1).font = ws.cell(row=2, column=2).font = BOLD
    ws.cell(row=1, column=1).font = BOLD
    ws.cell(row=21, column=1).font = BOLD
    head(ws, 22, 6)
    for r in (5, 6, 11, 12, 13, 14, 15, 16, 17, 18, 19):
        ws.cell(row=r, column=2).fill = fill(PRIORITY)
    for r, f in ((3, 'm/d/yyyy'), (4, 'm/d/yyyy h:mm'), (7, 'm/d/yyyy'), (8, 'm/d/yyyy'), (10, '0.0%'),
                 (11, '$#,##0'), (12, '0%'), (13, '0.00'), (14, '0%'), (17, '$#,##0')):
        ws.cell(row=r, column=2).number_format = f
    for r in range(23, 23 + len(checks)):
        ws.cell(row=r, column=2).number_format = ws.cell(row=r, column=3).number_format = '#,##0.00'
    widths(ws, [300, 170, 170, 110])
    ws.column_dimensions['C'].width = 60

    # ---- DATA_Leagues
    ws = wb.create_sheet(T_DATA)
    ws.append(['Sources: Omni (signups, revenue, spend), Shopify (league details, remaining spots), monday.com '
               '(costs, payment schedule). Rebuilt by the daily refresh. Do not edit.', None, 'Refreshed (PT):',
               run_naive, 'Data through:', end, 'Leagues:', len(leagues), 'Warnings:', warn_text])
    ws.append([None, None, 'Refresh expects:'] + [c[1] for c in checks])
    ws.append(DATA_HDR)
    for d in leagues:
        ws.append([d[h] for h in DATA_HDR])
    head(ws, 3, len(DATA_HDR), '595959')
    ws.cell(row=1, column=4).number_format = 'm/d/yyyy h:mm'
    ws.cell(row=1, column=6).number_format = 'm/d/yyyy'
    data_rows = len(leagues) + 3
    for row in range(4, data_rows + 1):
        ws.cell(row=row, column=1).number_format = '0'
        for h in DATA_DATES:
            ws.cell(row=row, column=DC[h]).number_format = 'm/d/yyyy'
        ws.cell(row=row, column=DC['Fill %']).number_format = '0.0%'
    ws.freeze_panes = 'C4'
    widths(ws, [115, 380] + [100] * (len(DATA_HDR) - 2))

    # ---- Kam Static Ad Tracker (template) or Kam_Append (feed)
    kam_append = {'first_row': kam_next, 'count': len(kam_new), 'ids': [d['Product ID'] for d in kam_new],
                  'cols': sorted({1} | {c for c in (KDMA, KNOTES) if c}),
                  'dma_col': KDMA, 'notes_col': KNOTES}
    if template:
        ws = wb.create_sheet(T_KAM, 4)
        build_kam(ws, kam_rows, kam_new, new_kam_cells, read_priority(a.priority) if a.priority else set(),
                  head, fill, widths, BOLD, PAD[T_KAM], FormulaRule, ColorScaleRule, DataValidation, Alignment)
    else:
        ws = wb.create_sheet(T_APPEND)
        for i, d in enumerate(kam_new):
            for c, v in new_kam_cells(d).items():
                ws.cell(row=kam_next + i, column=c, value=v)
            ws.cell(row=kam_next + i, column=1).number_format = '0'
        if not kam_new:
            ws.cell(row=1, column=1, value='no new leagues')

    os.makedirs(a.out, exist_ok=True)
    out = os.path.join(a.out, 'tracker_template.xlsx' if template else 'tracker_feed.xlsx')
    wb.save(out)
    summary = {
        'xlsx': os.path.abspath(out), 'sha256': hashlib.sha256(open(out, 'rb').read()).hexdigest(),
        'template': bool(template), 'run_at_pt': run_naive.isoformat(sep=' '), 'data_through': end.isoformat(),
        'extents': {T_DAILY: [len(daily_rows) + 3, len(SNAP)], T_WEEKLY: [len(weekly_rows) + 3, len(SNAP)],
                    T_BYL: [byl_last, byl_cols], T_DATA: [data_rows, len(DATA_HDR)]},
        # hand-typed By League columns carried over by Product ID; `dropped` = leagues that had typed values
        # and are no longer on the tab (their values are not written anywhere)
        'by_league_typed': {'columns': byl_extra, 'leagues_with_values': len(byl_typed) - len(byl_typed_dropped),
                            'dropped': byl_typed_dropped},
        'kam_append': kam_append,
        'kam_rows_on_tab': len(kam_ids), 'kam_ids_without_league_data': kam_unknown,
        'new_kam_leagues': [f"{d['Product ID']} {d['League Name']}" for d in kam_new],
        'shopify_only_leagues': [f"{p} {shop[p]['title']}" for p in shop_only],
        'monday_only_leagues': len(mon_only),
        'cancelled_by_league': [f"{d['Product ID']} {d['League Name']}" for d in byl if d['Cancelled']],
        'excluded_non_league_products': excluded,
        'order_sources_folded_into_all_other': sorted(other_sources),
        'warnings': warnings,
        'sheet_checks': [[c[0], c[1]] for c in checks],
        'checks': {
            'leagues': len(leagues), 'omni_leagues': len(omni), 'shopify_products_read': len(shop),
            'monday_items_with_product_id': len(mon), 'by_league_rows': len(byl),
            'total_signups': tot['signups'], 'total_net_revenue': round(tot['net_revenue'], 2),
            'total_ad_spend': round(tot['ad_spend'], 2), 'total_unattributed': round(tot['unattributed'], 2),
            'daily_days': len(daily_rows), 'weekly_weeks': len(weekly_rows), 'daily_signups': dtot['signups'],
            'daily_net_revenue': round(dtot['net_revenue'], 2), 'daily_meta_spend': round(dtot['meta_spend'], 2),
            'daily_google_spend': round(dtot['google_spend'], 2),
            'daily_tiktok_spend': round(dtot['tiktok_spend'], 2),
        },
    }
    json.dump(summary, open(os.path.join(a.out, 'summary.json'), 'w'), indent=1)
    print(json.dumps(summary, indent=1))


def build_kam(ws, kam_rows, kam_new, new_kam_cells, priority, head, fill, widths, BOLD, pad, FormulaRule,
              ColorScaleRule, DataValidation, Alignment):
    n = len(KAM_HDR)
    ws.cell(row=1, column=1, value='KAM STATIC AD TRACKER').font = BOLD   # columns A:B are frozen: keep A1 short
    ws.cell(row=1, column=2, value='=Settings!$B$2').font = BOLD       # tracker status banner
    ws.cell(row=1, column=7, value='Priority leagues').fill = fill(PRIORITY)
    ws.cell(row=1, column=8, value='Yellow headers are your columns: type there freely. Every other column fills '
            'in from the Product ID (Omni, Shopify, monday.com). To add a league, type its Product ID in column A.')
    look = lambda h: f'VLOOKUP($A$3:$A,{T_DATA}!$A$4:${DATA_LAST},{DC[h]},FALSE)'   # noqa: E731
    k = lambda h: f'${col_letter(KC[h])}$3:${col_letter(KC[h])}'                    # noqa: E731
    S = T_SET
    profit = (f'({look("Net Revenue")}-N({look("Total Court Cost")})-N({look("Social Budget")})'
              f'-N({look("Host Compensation")})-N({look("Total Ad Spend")}))')
    F = {
        'League Name': look('League Name'),
        'Blended CAC': f'IF({look("Start Date")}>=TODAY(),{look("Total Ad Spend")}/{look("Signups")},"")',
        'Start Date': f'IF({look("Start Date")}="","",{look("Start Date")})',
        'Days Left Till Start': f'IF({look("Start Date")}="","",{look("Start Date")}-TODAY())',
        'Remaining Signups': f'IF({look("Remaining")}="","",{look("Remaining")})',
        'Current Signups': f'IF({look("Signups")}="","",{look("Signups")})',
        'Max Capacity': f'IF({look("Capacity")}="","",{look("Capacity")})',
        'Fill %': f'IF({look("Fill %")}="","",{look("Fill %")})',
        'Season': look('Season'), 'League Address': look('League Address'), 'Product URL': look('Product URL'),
        'New or Renewal League': look('New or Renewal'),
        'Total Ad Spend': f'IF({look("Total Ad Spend")}="","",{look("Total Ad Spend")})',
        'League Court Cost': f'IF(N({look("Total Court Cost")})=0,"",{look("Total Court Cost")})',
        'ROAS': f'{look("Net Revenue")}/{look("Total Ad Spend")}',
        'CAC': f'{look("Total Ad Spend")}/{look("Signups")}',
        'Total Net Revenue': f'IF({look("Net Revenue")}="","",{look("Net Revenue")})',
        'Total Net Profit': f'IF({look("Net Revenue")}="","",{profit})',
        'Total Gross Profit': f'IF({look("Net Revenue")}="","",{look("Net Revenue")}-N({look("Total Court Cost")}))',
        'Net Rev per New Customer': f'{look("New Customer Net Revenue")}/{look("New Customer Signups")}',
        'Net Profit per New Customer': f'{look("New Customer Net Revenue")}/{look("New Customer Signups")}*{profit}/{look("Net Revenue")}',
        'Net Rev per Repeat Customer': f'{look("Repeat Customer Net Revenue")}/{look("Repeat Customer Signups")}',
        'Net Profit per Repeat Customer': f'{look("Repeat Customer Net Revenue")}/{look("Repeat Customer Signups")}*{profit}/{look("Net Revenue")}',
        'Player Price': f'IF({look("Player Price")}="","",{look("Player Price")})',
        'Court Cost': f'IF(N({look("Court Rate ($/hr)")})=0,"",{look("Court Rate ($/hr)")})',
        'Gross Profit': f'IF(ISNUMBER({k("Court Cost")}),{k("Player Price")}-{k("Court Cost")},"")',
        'Gross Margin': f'IF(ISNUMBER({k("Gross Profit")}),{k("Gross Profit")}/{k("Player Price")},"")',
        'Gross ROI': f'IF(ISNUMBER({k("Gross Profit")}),{k("Gross Profit")}/{k("Court Cost")},"")',
        'Est. tCPP': f'IF({look("League Name")}="","",{S}!$B$17)',
        'Est. tROAS': f'IF(ISNUMBER({k("Player Price")}),{k("Player Price")}/{S}!$B$17,"")',
        'Shopify Status': look('Shopify Status'),
        'Registration Status (monday)': look('Registration Status (monday)'),
        'Payment Schedule (monday)': look('Payment Schedule (monday)'),
    }
    for c, h in enumerate(KAM_HDR, start=1):
        x = ws.cell(row=2, column=c)
        if h in F:
            x.value = MARK + '{"%s";ARRAYFORMULA(IF($A$3:$A="","",IFERROR(%s,"")))}' % (h, F[h])
        else:
            x.value = h
    head(ws, 2, n)
    from openpyxl.styles import Font
    for c in KAM_TYPED + [1]:
        ws.cell(row=2, column=c).fill = fill(YELLOW)
        ws.cell(row=2, column=c).font = Font(name='Arial', size=10, bold=True, color='000000')
    r = 3
    for _, p, cells in kam_rows:
        ws.cell(row=r, column=1, value=p)
        for c in KAM_TYPED:
            v = cells[c - 1]
            if str(v).strip() != '':
                ws.cell(row=r, column=c, value=v)
        if p in priority:
            ws.cell(row=r, column=1).fill = ws.cell(row=r, column=2).fill = fill(PRIORITY)
        r += 1
    for d in kam_new:
        for c, v in new_kam_cells(d).items():
            ws.cell(row=r, column=c, value=v)
        r += 1
    last = max(r - 1, pad)
    FMT = {'Product ID': '0', 'Blended CAC': '$#,##0.00', 'Start Date': 'm/d/yyyy', 'Days Left Till Start': '0',
           'Fill %': '0.0%', 'Total Ad Spend': '$#,##0.00', 'League Court Cost': '$#,##0.00', 'ROAS': '0.00"x"',
           'CAC': '$#,##0.00', 'Total Net Revenue': '$#,##0.00', 'Total Net Profit': '$#,##0.00',
           'Total Gross Profit': '$#,##0.00', 'Net Rev per New Customer': '$#,##0.00',
           'Net Profit per New Customer': '$#,##0.00', 'Net Rev per Repeat Customer': '$#,##0.00',
           'Net Profit per Repeat Customer': '$#,##0.00', 'Player Price': '$#,##0', 'Court Cost': '$#,##0.00',
           'Gross Profit': '$#,##0.00', 'Gross Margin': '0.0%', 'Gross ROI': '0.00', 'Est. tCPP': '$#,##0',
           'Est. tROAS': '0.00'}
    wrap = Alignment(wrap_text=True, vertical='top')
    for row in range(3, last + 1):
        for h, f in FMT.items():
            ws.cell(row=row, column=KC[h]).number_format = f
        ws.cell(row=row, column=KC['Notes']).alignment = wrap
    ws.freeze_panes = 'C3'
    ws.auto_filter.ref = f'A2:{col_letter(n)}{last}'
    widths(ws, KAM_WIDTH_PX)
    ws.row_dimensions[2].height = 58
    dv = DataValidation(type='list', formula1='"%s"' % ','.join(KAM_STATUS), allow_blank=True, showErrorMessage=False)
    dv.add(f'C3:M{last}')
    dv2 = DataValidation(type='list', formula1='"%s"' % ','.join(KAM_MIN30), allow_blank=True, showErrorMessage=False)
    dv2.add(f'U3:U{last}')
    ws.add_data_validation(dv)
    ws.add_data_validation(dv2)
    for text, color in (('Live', 'C6EFCE'), ('Do Not Run', 'FFC7CE'), ('Paused', 'FFEB9C'), ('No', 'D9D9D9'),
                        ("Let's Run", 'BDD7EE'), ("Let's Pause", 'FCE4D6')):
        ws.conditional_formatting.add(f'C3:M{last}', FormulaRule(formula=[f'C3="{text}"'], fill=fill(color)))
    for text, color in (('Yes', 'C6EFCE'), ('No', 'FFC7CE'), ('Canceled', 'D9D9D9')):
        ws.conditional_formatting.add(f'U3:U{last}', FormulaRule(formula=[f'U3="{text}"'], fill=fill(color)))
    ws.conditional_formatting.add(f'T3:T{last}', ColorScaleRule(
        start_type='num', start_value=0, start_color='F8696B', mid_type='num', mid_value=0.5, mid_color='FFEB84',
        end_type='num', end_value=1, end_color='63BE7B'))
    ws.conditional_formatting.add(f'X3:X{last}', FormulaRule(
        formula=[f'AND(X3<>"",COUNTIF($X$3:$X${last},X3)>1)'], fill=fill(PRIORITY)))


def build_wpr(ws, head, fill, BOLD, WHITE):
    """Weekly Performance Report: same blocks as the old tab, formulas over Daily Snapshot and DATA_Leagues."""
    S, DS, D = T_SET, f"'{T_DAILY}'", T_DATA
    q = lambda col: (f'=SUMIFS({DS}!{col}:{col},{DS}!$A:$A,">="&{S}!$B$7,{DS}!$A:$A,"<="&{S}!$B$3)')   # noqa: E731
    dl = lambda h: f'{D}!${col_letter(DC[h])}:${col_letter(DC[h])}'                                      # noqa: E731
    sea = lambda h: f'SUMIF({dl("Season Group")},{S}!$B$5,{dl(h)})'                                    # noqa: E731
    QL = f'{S}!$B$6'
    USD, USD2, PCT, X, INT = '$#,##0', '$#,##0.00', '0.0%', '0.00"x"', '#,##0'
    rows = []          # (row, [values], kind, [formats])

    def add(vals, kind=None, fmts=None):
        rows.append((vals, kind, fmts or []))

    add([f'="WEEKLY PERFORMANCE REPORT: Silly Pickles, data thru "&TEXT({S}!$B$3,"mmmm d, yyyy")'], 'title')
    add([f'={S}!$B$2'])                     # tracker status banner
    add(['QUARTER-TO-DATE (blended = all orders, all seasons)'], 'section')
    add(['Metric', f'={QL}&"-to-Date (actual)"', f'={QL}&" Target*"', '% to Target', 'Target to Date',
         '% to Target (paced)'], 'head')
    add(['Ad Spend (Meta+Google+TikTok)', q('B'), '=C6*C7', '=IF(C5=0,"",B5/C5)', f'=C5*{S}!$B$10',
         '=IF(E5=0,"",B5/E5)'], None, [None, USD, USD, '0%', USD, PCT])
    add(['Net Revenue (blended)', q('D'), f'={S}!$B$11', '=IF(C6=0,"",B6/C6)', f'=C6*{S}!$B$10',
         '=IF(E6=0,"",B6/E6)'], None, [None, USD, USD, '0%', USD, PCT])
    add(['Ad Spend as % of Revenue', '=IFERROR(B5/B6,0)', f'={S}!$B$12', 'n/a'], None, [None, '0.00%', '0%'])
    add(['Orders (league, QTD)', q('AF'), 'n/a', 'n/a'], None, [None, INT])
    add(['Blended CAC (spend / all orders)', '=IF(B8=0,"",B5/B8)', 'n/a', 'n/a'], None, [None, USD2])
    add(['Blended ROAS (net rev / spend)', '=IFERROR(B6/B5,0)', f'={S}!$B$13', 'n/a'], None, [None, X, '0.00'])
    add([])
    add([f'="PAID ADS BY CHANNEL: "&{QL}&"-to-Date (conversions = Omni last-click orders, not platform-reported; '
         f'blended-CAC contributions sum to Blended CAC)"'], 'section')
    CH = ['Spend', 'Purchases', 'Revenue', 'ROAS', 'Blended-CAC Contribution', 'CAC / Signup']
    add(['Channel'] + CH, 'head')
    f6 = [None, USD, INT, USD, X, USD2, USD2]

    def perf(label, s, p, r, row, kind=None):
        add([label, q(s), q(p), q(r), f'=IFERROR(D{row}/B{row},0)', f'=IFERROR(B{row}/$B$8,0)',
             f'=IFERROR(B{row}/C{row},0)'], kind, f6)
    perf('Meta Ads', 'L', 'M', 'N', 14)
    perf('Google Ads', 'AA', 'AB', 'AC', 15)
    perf('TikTok Ads', 'AG', 'AH', 'AI', 16)
    add(['Total Paid', '=B14+B15+B16', '=C14+C15+C16', '=D14+D15+D16', '=IFERROR(D17/B17,0)',
         '=IFERROR(B17/$B$8,0)', '=IFERROR(B17/C17,0)'], 'total', f6)
    add([])
    add([f'="PAID ADS BY CHANNEL: "&{S}!$B$5&" leagues only (spend attributed to that season; denominator = that '
         f'season\'s signups). Season-to-date, NOT QTD"'], 'section')
    add(['Channel', 'Spend (season-attributed)', 'Blended-CAC Contribution', 'Signups credited (Omni)'], 'head')
    su = sea('Signups')
    f4 = [None, USD, USD2, INT]
    add(['Meta Ads', f'={sea("Meta Spend")}', f'=IFERROR(B21/{su},0)', f'={sea("Meta Signups")}'], None, f4)
    add(['Google Ads', f'={sea("Google Spend")}', f'=IFERROR(B22/{su},0)', f'={sea("Google Signups")}'], None, f4)
    add(['TikTok Ads', f'={sea("TikTok Spend")}', f'=IFERROR(B23/{su},0)', f'={sea("TikTok Signups")}'], None, f4)
    add(['Total Paid (season)', '=B21+B22+B23', f'=IFERROR(B24/{su},0)', '=D21+D22+D23'], 'total', f4)
    add([f'={S}!$B$5&" signups: "&TEXT({su},"#,##0")&"   |   net revenue: $"&TEXT({sea("Net Revenue")},"#,##0")&'
         f'"   |   Blended CAC: "&IFERROR(TEXT(B24/{su},"$0.00"),"n/a")&"   |   Blended ROAS: "&'
         f'IFERROR(TEXT({sea("Net Revenue")}/B24,"0.00")&"x","n/a")'])
    add([])
    add([f'="META BY PHASE: "&{QL}&"-to-Date (Phase 0 = shared ads that name no league; Phase 1 = ads naming one '
         f'league; purchases and revenue by phase are estimates)"'], 'section')
    add(['Phase'] + CH, 'head')
    perf('Phase 0: National', 'Q', 'R', 'S', 29)
    perf('Phase 1: Problem Children', 'V', 'W', 'X', 30, 'phase1')
    add(['Total Meta', '=B29+B30', '=C29+C30', '=D29+D30', '=IFERROR(D31/B31,0)', '=IFERROR(B31/$B$8,0)',
         '=IFERROR(B31/C31,0)'], 'total', f6)
    add([])
    add([f'="TIKTOK BY PHASE: "&{QL}&"-to-Date (Phase 0 = shared ads; Phase 1 = per-league ad sets; purchases '
         f'and revenue are account-level, not split by phase)"'], 'section')
    add(['Phase'] + CH, 'head')
    add(['Phase 0: Regional', q('AL'), None, None, None, '=IFERROR(B35/$B$8,0)'], None, f6)
    add(['Phase 1: Per-league', q('AM'), None, None, None, '=IFERROR(B36/$B$8,0)'], 'phase1', f6)
    add(['Total TikTok', '=B35+B36', '=C16', '=D16', '=IFERROR(D37/B37,0)', '=IFERROR(B37/$B$8,0)',
         '=IFERROR(B37/C37,0)'], 'total', f6)
    add([])
    add([f'="META BY PHASE: "&{S}!$B$5&" leagues only (spend attributed to that season). Season-to-date, NOT QTD"'],
        'section')
    add(['Phase', 'Spend (season-attributed)', 'Blended-CAC Contribution'], 'head')
    add(['Phase 0: National', f'={sea("Meta Phase 0")}', f'=IFERROR(B41/{su},0)'], None, f4)
    add(['Phase 1: Problem Children', f'={sea("Meta Phase 1")}', f'=IFERROR(B42/{su},0)'], 'phase1', f4)
    add(['Total Meta (season)', '=B41+B42', f'=IFERROR(B43/{su},0)'], 'total', f4)
    add([])
    add([f'="SIGNUPS BY ORDER SOURCE: "&{QL}&"-to-Date (Omni attributed source of each order)"'], 'section')
    add(['Source', 'Signups', 'Net Revenue', '% of Signups', 'Revenue per Signup'], 'head')
    f5 = [None, INT, USD, PCT, USD2]
    first = 47
    srcs = [('Meta', 'M', 'N'), ('Google', 'AB', 'AC'), ('TikTok', 'AH', 'AI')]
    for i, s in enumerate(SRC_EXTRA):
        srcs.append((s, col_letter(40 + 2 * i), col_letter(41 + 2 * i)))
    tot_row = first + len(srcs)
    for i, (label, cs, cr) in enumerate(srcs):
        r = first + i
        add([label, q(cs), q(cr), f'=IFERROR(B{r}/$B${tot_row},0)', f'=IFERROR(C{r}/B{r},0)'], None, f5)
    add(['Total', f'=SUM(B{first}:B{tot_row - 1})', f'=SUM(C{first}:C{tot_row - 1})',
         f'=IFERROR(B{tot_row}/$B${tot_row},0)', f'=IFERROR(C{tot_row}/B{tot_row},0)'], 'total', f5)
    add([])
    for line in (
        'DEFINITIONS. Blended CAC = (Meta+Google+TikTok spend) / all league orders. Blended-CAC Contribution = '
        'that channel or phase spend / all league orders; contributions sum to Blended CAC.',
        'Purchases, Revenue and ROAS by channel are Omni last-click orders by attributed source (seats ordered), '
        'not platform-reported conversions.',
        'Phase 0 spend per league is Omni\'s Allocated spend (its share of ads that name no league). Phase 1 is '
        'Omni\'s Named spend. Meta purchases and revenue by phase are estimates.',
        'Season tables use the Report season on the Settings tab. *Targets are goals set by John (Settings tab), '
        'not computed. Data before Oct 1, 2026 is kept for reference only.'):
        add([line])
    for i, (vals, kind, fmts) in enumerate(rows, start=1):
        for c, v in enumerate(vals, start=1):
            ws.cell(row=i, column=c, value=v)
        for c, f in enumerate(fmts, start=1):
            if f:
                ws.cell(row=i, column=c).number_format = f
        if kind == 'title':
            head(ws, i, 7)
        elif kind == 'section':
            head(ws, i, 7, BLUE)
        elif kind == 'head':
            head(ws, i, 7)
        elif kind == 'total':
            for c in range(1, 8):
                ws.cell(row=i, column=c).font = BOLD
        elif kind == 'phase1':
            for c in range(1, 8):
                ws.cell(row=i, column=c).fill = fill(PHASE1)
    from openpyxl.styles import Alignment
    for i, (vals, kind, _) in enumerate(rows, start=1):
        if kind in ('title', 'section'):
            for c in range(1, 8):
                ws.cell(row=i, column=c).alignment = Alignment(wrap_text=False, vertical='center')
    for i, w in enumerate([279, 150, 186, 150, 167, 170, 125], start=1):
        ws.column_dimensions[col_letter(i)].width = round(w / 7.0, 1)
    ws.freeze_panes = 'A2'


# ------------------------------------------------------------------------------------------ batch
def batch(a):
    summary = json.load(open(os.path.join(a.out, 'summary.json')))
    cfg = json.load(open(a.config))
    ids = cfg['sheet_ids']
    copies = {t: int(v) for t, v in (c.split('=', 1) for c in a.copy)}
    missing = [t for t in FEED_TABS + [T_APPEND] if t not in copies]
    if missing:
        sys.exit(f'--copy is missing the copied tab ids for: {missing}')
    reqs = []
    # Before anything is overwritten, copy the outgoing refresh's totals (DATA_Leagues row 2) into Settings
    # column E, so the "vs previous" column can flag a total that fell.
    n = len(summary['sheet_checks'])
    reqs.append({'copyPaste': {
        'source': {'sheetId': ids[T_DATA], 'startRowIndex': 1, 'endRowIndex': 2,
                   'startColumnIndex': 3, 'endColumnIndex': 3 + n},
        'destination': {'sheetId': ids[T_SET], 'startRowIndex': 22, 'endRowIndex': 22 + n,
                        'startColumnIndex': 4, 'endColumnIndex': 5},
        'pasteType': 'PASTE_VALUES', 'pasteOrientation': 'TRANSPOSE'}})
    for tab in FEED_TABS:
        rows, cols = summary['extents'][tab]
        dst = ids[tab]
        # A filter that hides rows makes a paste skip them, so drop it first. Values only are cleared and
        # pasted: the tab keeps its formats, and its row count is never reduced.
        reqs.append({'clearBasicFilter': {'sheetId': dst}})
        reqs.append({'updateCells': {'range': {'sheetId': dst}, 'fields': 'userEnteredValue'}})
        rng = {'startRowIndex': 0, 'endRowIndex': rows, 'startColumnIndex': 0, 'endColumnIndex': cols}
        reqs.append({'copyPaste': {'source': dict(rng, sheetId=copies[tab]),
                                   'destination': dict(rng, sheetId=dst), 'pasteType': 'PASTE_FORMULA'}})
        if tab == T_BYL:
            reqs.append({'setBasicFilter': {'filter': {'range': dict(rng, sheetId=dst, startRowIndex=1,
                                                                    endRowIndex=max(rows, 3))}}})
    ap = summary['kam_append']
    if ap['count']:
        dst = ids[T_KAM]
        # Rows are added first so the paste always lands inside the grid. Only Product ID, DMA and Notes are
        # written; Kam's other cells and the array-formula columns are left alone.
        reqs.append({'appendDimension': {'sheetId': dst, 'dimension': 'ROWS', 'length': ap['count']}})
        for c in ap['cols']:
            rng = {'startRowIndex': ap['first_row'] - 1, 'endRowIndex': ap['first_row'] - 1 + ap['count'],
                   'startColumnIndex': c - 1, 'endColumnIndex': c}
            reqs.append({'copyPaste': {'source': dict(rng, sheetId=copies[T_APPEND]),
                                       'destination': dict(rng, sheetId=dst), 'pasteType': 'PASTE_VALUES'}})
    # The "Copy of" tabs are deleted by a second, separate call (cleanup.json). A call that deletes tabs can be
    # held for approval; kept apart, a hold there leaves five spare tabs and never delays the data.
    cleanup = [{'deleteSheet': {'sheetId': copies[tab]}} for tab in FEED_TABS + [T_APPEND]]
    json.dump(reqs, open(os.path.join(a.out, 'batch.json'), 'w'))
    json.dump(cleanup, open(os.path.join(a.out, 'cleanup.json'), 'w'))
    print(json.dumps(cleanup if a.part == 'cleanup' else reqs))


def cursor(a):
    raw = json.loads(open(a.file, encoding='utf-8').read())
    if isinstance(raw, list) and raw and isinstance(raw[0], dict) and 'text' in raw[0]:
        raw = json.loads(raw[0]['text'])
    p = raw['data']['products']
    print(json.dumps({'products': len(p['nodes']), 'hasNextPage': p['pageInfo']['hasNextPage'],
                      'endCursor': p['pageInfo']['endCursor'],
                      'oldest_createdAt': p['nodes'][-1]['createdAt'] if p['nodes'] else None}))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build')
    for f in ('now', 'newrepeat', 'source', 'spend-league', 'spend-daily', 'regs-daily', 'regs-meta-league-daily',
              'kam', 'out'):
        b.add_argument('--' + f, required=True)
    b.add_argument('--monday', required=True, nargs='+')
    b.add_argument('--shopify', required=True, nargs='+')
    b.add_argument('--byl', help='saved get_values read of the whole live By League tab; required without '
                                 '--template, so hand-typed columns there are carried over')
    b.add_argument('--priority', help='saved get_spreadsheet read of the old Kam tab (row fills); template only')
    b.add_argument('--template', action='store_true', help='write the whole workbook, not the daily feed')
    b.add_argument('--run-at', help='ISO time the data was pulled; default now')
    c = sub.add_parser('batch')
    c.add_argument('--copy', required=True, action='append', metavar='TAB=SHEETID')
    c.add_argument('--config', required=True)
    c.add_argument('--out', required=True)
    c.add_argument('--part', choices=['swap', 'cleanup'], default='swap',
                   help='which request list to print: the data swap (default) or the delete of the copied tabs')
    k = sub.add_parser('cursor')
    k.add_argument('file')
    a = ap.parse_args()
    {'build': build, 'batch': batch, 'cursor': cursor}[a.cmd](a)
