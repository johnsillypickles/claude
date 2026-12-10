"""Build the feed tabs of the Master Marketing Dashboard from Omni + monday.com.

The dashboard workbook is formulas over three machine-owned tabs: DATA_Live, DATA_Daily and
LEAGUE_Details. This script turns saved connector results into those tabs (one small .xlsx) and writes
the exact Sheets batch request that swaps them in. The dashboard-refresh agent uploads the file,
copies the tabs into the workbook and sends the batch, so no number is ever retyped.

The Stoq tab is NOT ours: an hourly Stoq sync that lives outside this repo rewrites it. Never write to it.

  python3 build_dashboard.py build --now F --newrepeat F --source F --spend-league F --spend-daily F \
      --regs-daily F --regs-meta-league-daily F --monday F [F ...] --static-ids F --out DIR
  python3 build_dashboard.py batch --out DIR --copy DATA_Live=ID --copy DATA_Daily=ID \
      --copy LEAGUE_Details=ID --copy STATIC_Append=ID

Each F is a connector result exactly as the app saved it. `build` writes DIR/dashboard_feed.xlsx and
DIR/summary.json. `batch` takes the sheet ids of the four "Copy of ..." tabs (returned when each tab is
copied into the dashboard) and prints the requests list for one spreadsheets.batchUpdate call.
"""
import argparse, collections, datetime, hashlib, json, os, re, sys
from zoneinfo import ZoneInfo

START = datetime.date(2026, 3, 31)          # first day of DATA_Daily, same as the old feed
PT = ZoneInfo('America/Los_Angeles')
FEED_TABS = ['DATA_Live', 'DATA_Daily', 'LEAGUE_Details']
APPEND_TAB = 'STATIC_Append'
# sheet ids inside the Master Marketing Dashboard workbook (they never change, even if a tab is renamed)
SHEET_IDS = {'DATA_Live': 408681854, 'DATA_Daily': 252550728, 'LEAGUE_Details': 1127263064,
             'DATA_Static': 170143195}

LIVE_HDR = ['Product ID', 'League Name', 'Metro', 'Season (raw)', 'Season', 'Start Date', 'Created Date',
            'Signups', 'Remaining', 'Capacity', 'Net Revenue', 'Total Ad Spend', 'Meta Spend', 'Meta Phase 0',
            'Meta Phase 1', 'Google Spend', 'Meta Signups (Shopify)', 'Google Signups (Shopify)', 'Facility Lead',
            'Organic Lead', 'Facility Signups', 'Organic Signups', 'Unattributed $', 'New Customer Signups',
            'New Customer Net Revenue', 'Repeat Customer Signups', 'Repeat Customer Net Revenue', 'TikTok Phase 0',
            'TikTok Phase 1', 'TikTok Spend']
DAILY_HDR = ['Date', 'Signups (blended)', 'Net Revenue (blended)', 'Meta P0 Spend', 'Meta P0 Purchases',
             'Meta P0 Revenue', 'Meta P1 Spend', 'Meta P1 Purchases', 'Meta P1 Revenue', 'Google Spend',
             'Google Purchases', 'Google Revenue', 'League Orders', 'TikTok Spend', 'TikTok Purchases',
             'TikTok Revenue', 'TikTok P0 Spend', 'TikTok P1 Spend']
# LEAGUE_Details: headers sit in row 3 (the Karlei tab finds columns by these names). Order is fixed:
# DATA_Static and By League read columns by letter (see D_COL).
DET_HDR = ['Product ID', 'League Name', 'Renewal or New Facility?', 'League Start Date', 'League End Date',
           'Shopify Product Unlist Date', 'Skipping Weeks?', 'Day of Week', 'Times', 'Zip Code', 'Metro-Area',
           'Season', 'Year', '# Player Spots', '# Signed Up through Website', 'Spots Remaining', 'Player Price',
           'Courts per Hour', 'Court Rate ($/hr)', 'Hours of Play', 'Weeks', 'Projected Total Court Cost',
           'Social Budget', 'League Host Compensation (season)', 'Facility Address', 'Product URL', 'Sport',
           'Indoor / Outdoor', 'Payment Schedule', 'Sell Out Priority', 'Facility Lead', 'Organic Lead',
           'monday Status', 'Registration Status', 'Registration Closes', 'Registration Live', 'Season (full)',
           'On monday board', 'monday item']
D_COL = {h: i + 1 for i, h in enumerate(DET_HDR)}
NON_LEAGUE = re.compile(r'\b(test|testing|template)\b|join as a sub', re.I)
# DATA_Static column (1-based) -> LEAGUE_Details header it reads
STATIC_LINK = {3: 'Player Price', 4: 'Courts per Hour', 5: 'Court Rate ($/hr)', 6: 'Hours of Play', 7: 'Weeks',
               10: 'Social Budget', 16: 'Facility Address', 17: 'Product URL', 18: 'Sport',
               19: 'Renewal or New Facility?'}


def col_letter(n):
    s = ''
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def static_formula(row, static_col, fallback='""'):
    """DATA_Static cell: the LEAGUE_Details value when there is one, else the fallback (the old typed value)."""
    c = col_letter(D_COL[STATIC_LINK[static_col]])
    look = f'INDEX(LEAGUE_Details!${c}:${c},MATCH($A{row},LEAGUE_Details!$A:$A,0))'
    return f'=IFERROR(IF({look}="",{fallback},{look}),{fallback})'


def load_rows(path):
    raw = open(path, encoding='utf-8').read().strip()
    data = json.loads(raw) if raw[:1] in '[{' else raw
    if isinstance(data, list) and data and isinstance(data[0], dict) and 'text' in data[0] and 'type' in data[0]:
        data = data[0]['text']
    if isinstance(data, str):
        data, _ = json.JSONDecoder().raw_decode(data[data.index('['):])
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        sys.exit(f'{path}: no rows found')
    return data


def load_json(path):
    d = json.loads(open(path, encoding='utf-8').read())
    if isinstance(d, list) and d and isinstance(d[0], dict) and 'text' in d[0]:
        d = json.loads(d[0]['text'])
    return d


def need(rows, cols, what):
    missing = [c for c in cols if c not in rows[0]]
    if missing:
        sys.exit(f'{what}: result is missing columns {missing}. Has: {list(rows[0])}')


def pdate(s):
    return datetime.datetime.strptime(s, '%b %d, %Y').date() if s else None


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def pid_of(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def clean_num(v):
    if v is None or v == '':
        return None
    try:
        f = float(re.sub(r'[$,]', '', str(v)))
    except ValueError:
        return None
    return int(f) if f == int(f) else f


def mtext(it, cid):
    v = it['column_values'].get(cid)
    if isinstance(v, dict):                      # a status with no label set comes back as a bare dict
        v = v.get('text') or v.get('label')
    if isinstance(v, list):
        v = ', '.join(str(x.get('name') if isinstance(x, dict) else x) for x in v)
    if cid == 'link_mm7n424j' and isinstance(v, str) and ' - http' in v:
        v = 'http' + v.split(' - http', 1)[1]    # link columns can read as "text - url": keep the url
    return str(v).strip() if v not in (None, '') else None


def mdate(it, cid):
    v = mtext(it, cid)
    try:
        return datetime.date.fromisoformat(v[:10]) if v else None
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------ build
def build(a):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    now = load_rows(a.now)
    need(now, ['Product ID', 'League', 'Season', 'Start', 'End', 'Registration live', 'Registration closes',
               'League price', 'Sport', 'Plays on', 'Play time', 'Skipped weeks', 'League duration (weeks)',
               'Organic lead', 'Max players', 'City and state', 'Metro area', 'Facility address',
               'Signed up (per league)', 'Spots left (per league)', 'Capacity (per league)',
               'Net revenue to date (per league)', 'Total paid ad spend to date (per league)',
               'Meta spend to date (per league)', 'Google spend to date (per league)',
               'TikTok spend to date (per league)', 'Allocated spend to date (per league)',
               'Still waiting (per league)',
               'Waitlist requests (per league)'], 'Omni league seasons')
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
    need(rl, ['Ordered on Date', 'Product ID', SRC, 'Seats ordered', 'Net revenue'], 'Omni Meta registrations by league and day')

    mon_items, seen = [], set()
    for p in a.monday:
        for it in load_json(p)['items']:
            if it['id'] not in seen:
                seen.add(it['id'])
                mon_items.append(it)
    mon = {}                                      # product id -> newest monday item
    for it in sorted(mon_items, key=lambda it: it['updated_at'], reverse=True):
        p = pid_of((it['column_values'].get('text_mm6rbvex') or '').strip())
        if p and p not in mon:
            mon[p] = it

    run_at = datetime.datetime.now(datetime.timezone.utc)
    if a.run_at:
        run_at = datetime.datetime.fromisoformat(a.run_at).astimezone(datetime.timezone.utc)
    run_pt = run_at.astimezone(PT)
    run_naive = run_pt.replace(tzinfo=None, microsecond=0)

    # ---- per-league lookups
    # Omni's own split, per league and platform, read as is: Named spend (ads that name the league,
    # Phase 1) and Allocated spend (the league's share of ads that name no league, Phase 0).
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

    leagues, excluded = [], []
    for r in now:
        r = dict(r)
        r['pid'] = pid_of(r['Product ID'])
        if r['pid'] is None:
            continue
        if NON_LEAGUE.search(r['League'] or ''):   # Shopify template, test and sub products are not leagues
            excluded.append(f"{r['pid']} {r['League']}")
            continue
        r['start'] = pdate(r['Start'])
        leagues.append(r)
    if len({r['pid'] for r in leagues}) != len(leagues):
        sys.exit('Omni league seasons has a Product ID twice; expected one row per league season')
    leagues.sort(key=lambda r: (-(r['start'] or datetime.date(1900, 1, 1)).toordinal(), r['League'] or ''))

    wb = Workbook()
    HEAD = Font(bold=True, color='FFFFFF')
    FILL = PatternFill('solid', fgColor='595959')

    def header(ws, row, n):
        for c in range(1, n + 1):
            ws.cell(row=row, column=c).font = HEAD
            ws.cell(row=row, column=c).fill = FILL

    def people(it, cid):
        return mtext(it, cid) if it else None

    # ---- DATA_Live
    ws = wb.active
    ws.title = 'DATA_Live'
    ws.append(LIVE_HDR)
    tot = collections.Counter()
    for r in leagues:
        p, it = r['pid'], mon.get(r['pid'])
        season = r['Season'] or ((r['League'] or '').rsplit('|', 1)[1].strip() if '|' in (r['League'] or '') else '')
        signups = num(r['Signed up (per league)'])
        remaining = num(r['Spots left (per league)'])
        cap = r['Capacity (per league)']
        cap = cap if isinstance(cap, (int, float)) and cap else signups + remaining
        meta, goog, tt = (num(r[f'{k} spend to date (per league)']) for k in ('Meta', 'Google', 'TikTok'))
        # Phase split and Unattributed $ are Omni's fields, not computed here.
        meta_p0, meta_p1 = alloc[p]['Meta'], named[p]['Meta']
        tt_p0, tt_p1 = alloc[p]['TikTok'], named[p]['TikTok']
        unattributed = num(r['Allocated spend to date (per league)'])   # all platforms
        live = pdate(r['Registration live'])
        n = newrep[p]
        ws.append([p, r['League'], r['Metro area'] or r['City and state'], season, season, r['start'],
                   live.strftime('%Y-%m-%dT00:00:00Z') if live else None, signups, remaining, cap,
                   num(r['Net revenue to date (per league)']), num(r['Total paid ad spend to date (per league)']),
                   meta, round(meta_p0, 2), round(meta_p1, 2), goog,
                   bysrc[p]['Meta'], bysrc[p]['Google'], people(it, 'multiple_person_mm9279j8'),
                   r['Organic lead'] or people(it, 'multiple_person_mm92n78w'),
                   bysrc[p]['Facility marketing'], bysrc[p]['Organic marketing'], unattributed,
                   n[0], round(n[1], 2), n[2], round(n[3], 2), round(tt_p0, 2), round(tt_p1, 2), tt])
        tot['signups'] += signups
        tot['net_revenue'] += num(r['Net revenue to date (per league)'])
        tot['ad_spend'] += num(r['Total paid ad spend to date (per league)'])
        tot['unattributed'] += unattributed
        tot['meta_p0'] += meta_p0
        tot['meta_p1'] += meta_p1
        tot['meta'] += meta
    header(ws, 1, len(LIVE_HDR))
    for row in range(2, len(leagues) + 2):
        ws.cell(row=row, column=1).number_format = '0'
        ws.cell(row=row, column=6).number_format = 'm/d/yyyy'
    live_rows = len(leagues) + 1

    # ---- DATA_Daily
    last_spend = max(pdate(r['Report date']) for r in sd)
    yesterday = run_pt.date() - datetime.timedelta(days=1)
    end = min(yesterday, last_spend)             # today is always partial; never past the last day with spend
    day = collections.defaultdict(lambda: collections.defaultdict(float))
    for r in sd:
        d, pf = pdate(r['Report date']), r['Platform']
        day[d][pf + '_p1'] += num(r['Named spend'])
        day[d][pf + '_p0'] += num(r['Allocated spend']) + num(r['Unallocated spend'])
    for r in rd:
        d, s = pdate(r['Ordered on Date']), r[SRC]
        day[d]['seats'] += num(r['Seats ordered'])
        day[d]['rev'] += num(r['Net revenue'])
        day[d]['lines'] += num(r['Order lines'])
        day[d][s + '_s'] += num(r['Seats ordered'])
        day[d][s + '_r'] += num(r['Net revenue'])
    # Meta orders by phase: an estimate. Each league's Meta-credited orders are split by the share of
    # that league's Meta spend that came from ads naming it (Phase 1) vs shared ads (Phase 0).
    for r in rl:
        if r[SRC] != 'Meta':
            continue
        d, p = pdate(r['Ordered on Date']), pid_of(r['Product ID'])
        share = (named[p]['Meta'] / spend[p]['Meta']) if p and spend[p]['Meta'] > 0 else 0.0
        share = max(0.0, min(1.0, share))
        day[d]['m1_s'] += num(r['Seats ordered']) * share
        day[d]['m1_r'] += num(r['Net revenue']) * share
    ws = wb.create_sheet('DATA_Daily')
    ws.append(DAILY_HDR)
    d, dtot = START, collections.Counter()
    while d <= end:
        x = day[d]
        m1s, m1r = min(x['m1_s'], x['Meta_s']), x['m1_r']
        ws.append([d, x['seats'], round(x['rev'], 2), round(x['Meta_p0'], 2), round(x['Meta_s'] - m1s, 2),
                   round(x['Meta_r'] - m1r, 2), round(x['Meta_p1'], 2), round(m1s, 2), round(m1r, 2),
                   round(x['Google_p0'] + x['Google_p1'], 2), x['Google_s'], round(x['Google_r'], 2), x['lines'],
                   round(x['TikTok_p0'] + x['TikTok_p1'], 2), x['TikTok_s'], round(x['TikTok_r'], 2),
                   round(x['TikTok_p0'], 2), round(x['TikTok_p1'], 2)])
        dtot['signups'] += x['seats']
        dtot['net_revenue'] += x['rev']
        dtot['meta_spend'] += x['Meta_p0'] + x['Meta_p1']
        dtot['google_spend'] += x['Google_p0'] + x['Google_p1']
        dtot['tiktok_spend'] += x['TikTok_p0'] + x['TikTok_p1']
        d += datetime.timedelta(days=1)
    daily_rows = ws.max_row
    header(ws, 1, len(DAILY_HDR))
    for row in range(2, daily_rows + 1):
        ws.cell(row=row, column=1).number_format = 'mm/dd/yyyy'

    # ---- LEAGUE_Details
    ws = wb.create_sheet('LEAGUE_Details')
    ws.append(['Source: monday.com Leagues board (league details, costs) + Omni (Shopify dates, price, signups). '
               'Rebuilt by the daily refresh. Do not edit.', None, 'Refreshed (PT):', run_naive,
               'Data through:', end, 'Leagues:', None])
    ws.append([])                                 # row 2: the totals this refresh expects, filled in below
    ws.append(DET_HDR)
    ws_det = ws
    omni_by = {r['pid']: r for r in leagues}
    skip = {int(e.split(' ', 1)[0]) for e in excluded}
    pids = [r['pid'] for r in leagues] + sorted(
        p for p in mon if p not in omni_by and p not in skip and not NON_LEAGUE.search(mon[p].get('name') or ''))

    def norm_renewal(v):
        if not v:
            return None
        return 'Renewal' if 'renew' in v.lower() else ('New' if 'new' in v.lower() else v)

    for p in pids:
        r, it = omni_by.get(p, {}), mon.get(p)
        m = (lambda cid: mtext(it, cid)) if it else (lambda cid: None)
        mn = (lambda cid: clean_num(mtext(it, cid))) if it else (lambda cid: None)
        md = (lambda cid: mdate(it, cid)) if it else (lambda cid: None)
        full = r.get('Season') or m('text_mm97335f') or ''
        ym = re.search(r'(.*?)\s*((?:19|20)\d\d)\s*$', full)
        s_word, s_year = (ym.group(1).strip(), int(ym.group(2))) if ym else (full or None, None)
        addr = m('location_mm95r5jm') or r.get('Facility address') or None
        zipc = m('text_mm95dsfe')
        if not zipc and addr:
            z = re.findall(r'\b(\d{5})(?:-\d{4})?\b', addr)
            zipc = z[-1] if z else None
        courts, hours = mn('numeric_mm6crvgr'), mn('numeric_mm6cpqfx')
        wk = re.search(r'\d+', m('color_mm8548hc') or '')
        weeks = int(wk.group()) if wk else (r.get('League duration (weeks)') or None)
        rates = [x for x in (mn('numeric_mm8579px'), mn('numeric_mm854hyr'), mn('numeric_mm97fyp6')) if x]
        proj = mn('formula_mm898vbj')
        if len(rates) == 1:
            rate = rates[0]
        elif proj and courts and hours and weeks:
            rate = round(proj / (courts * hours * weeks), 2)   # blended rate when a league mixes court types
        else:
            rate = max(rates) if rates else None
        skips = m('text_mm6j8g3p') or (f"{r.get('Skipped weeks')} skipped" if num(r.get('Skipped weeks')) else None)
        cap = r.get('Capacity (per league)')
        cap = cap if isinstance(cap, (int, float)) and cap else mn('formula_mm6cttpj')
        row = [p, r.get('League') or (it['name'] if it else None), norm_renewal(m('color_mm8g174')),
               pdate(r.get('Start')) or md('date4'), pdate(r.get('End')) or md('date_mm6akgra'),
               md('date_mm92vhy3'), skips, r.get('Plays on') or m('color_mm6rchdz'),
               r.get('Play time') or m('text_mm6j4z8x'), zipc, r.get('Metro area') or m('dropdown_mm8b1avv'),
               s_word, s_year, cap,
               r.get('Signed up (per league)') if r else mn('numeric_mm6jb094'),
               (r.get('Spots left (per league)') if r.get('Spots left (per league)') != '' else None) if r else mn('numeric_mm6jpdeg'),
               r.get('League price') or mn('numeric_mm6jv87e'), courts, rate, hours, weeks, proj,
               mn('numeric_mm8rxdr0'), mn('formula_mm85f5a1'), addr, m('link_mm7n424j'),
               r.get('Sport') or m('color_mm8g2b7z'), m('dropdown_mm8gry26'), m('color_mm8c13hh'),
               m('color_mm844z8p'), m('multiple_person_mm9279j8'),
               r.get('Organic lead') or m('multiple_person_mm92n78w'), m('color_mm90pqcw'), m('color_mm6a1v0d'),
               pdate(r.get('Registration closes')), pdate(r.get('Registration live')), full or None,
               'Yes' if it else 'No', it['url'] if it else None]
        ws.append([None if v == '' else v for v in row])
    header(ws, 3, len(DET_HDR))
    det_rows = ws.max_row
    ws.cell(row=1, column=8).value = det_rows - 3
    ws.cell(row=1, column=4).number_format = 'm/d/yyyy h:mm'
    ws.cell(row=1, column=6).number_format = 'm/d/yyyy'
    for row in range(4, det_rows + 1):
        ws.cell(row=row, column=1).number_format = '0'
        for c in (4, 5, 6, 35, 36):
            ws.cell(row=row, column=c).number_format = 'm/d/yyyy'

    # ---- STATIC_Append: leagues not yet on DATA_Static, at the rows they will occupy there
    sv = load_json(a.static_ids).get('values', [])
    static_ids = {pid_of(str(r[0]).replace(',', '')) for r in sv[1:] if r and r[0] != ''}
    next_row = len(sv) + 1
    while next_row > 2 and (len(sv[next_row - 2]) == 0 or sv[next_row - 2][0] == ''):
        next_row -= 1
    new_ids = [p for p in pids if p not in static_ids]
    ws = wb.create_sheet(APPEND_TAB)
    for i, p in enumerate(new_ids):
        row = next_row + i
        ws.cell(row=row, column=1, value=p).number_format = '0'
        ws.cell(row=row, column=2, value=f'=IFERROR(INDEX(LEAGUE_Details!$B:$B,MATCH($A{row},LEAGUE_Details!$A:$A,0)),"")')
        for c in STATIC_LINK:
            ws.cell(row=row, column=c, value=static_formula(row, c))
    if not new_ids:
        ws.cell(row=1, column=1, value='no new leagues')

    # What the workbook must hold after the swap. Written to LEAGUE_Details row 2 (C2 label, D2:M2 values);
    # Control!D13:G22 compares each one with the live tabs and shows OK or MISMATCH.
    sheet_checks = [
        ['DATA_Live leagues', live_rows - 1],
        ['DATA_Live unique product IDs', live_rows - 1],
        ['DATA_Live signups', tot['signups']],
        ['DATA_Live net revenue', round(tot['net_revenue'], 2)],
        ['DATA_Live ad spend', round(tot['ad_spend'], 2)],
        ['DATA_Daily days', daily_rows - 1],
        ['DATA_Daily signups', dtot['signups']],
        ['DATA_Daily Meta spend', round(dtot['meta_spend'], 2)],
        ['LEAGUE_Details leagues', det_rows - 3],
        ['DATA_Static rows (at least)', next_row - 2 + len(new_ids)],
    ]
    ws_det.cell(row=2, column=3, value='Refresh expects:')
    for i, (_, v) in enumerate(sheet_checks):
        ws_det.cell(row=2, column=4 + i, value=v)

    os.makedirs(a.out, exist_ok=True)
    out = os.path.join(a.out, 'dashboard_feed.xlsx')
    wb.save(out)
    summary = {
        'xlsx': os.path.abspath(out),
        'sha256': hashlib.sha256(open(out, 'rb').read()).hexdigest(),
        'run_at_pt': run_naive.isoformat(sep=' '),
        'data_through': end.isoformat(),
        'extents': {'DATA_Live': [live_rows, len(LIVE_HDR)], 'DATA_Daily': [daily_rows, len(DAILY_HDR)],
                    'LEAGUE_Details': [det_rows, len(DET_HDR)]},
        'static_append': {'first_row': next_row, 'count': len(new_ids), 'last_col': 19, 'ids': new_ids},
        'excluded_non_league_products': excluded,
        'sheet_checks': sheet_checks,
        'checks': {
            'leagues': len(leagues), 'monday_items_with_product_id': len(mon),
            'live_total_signups': tot['signups'], 'live_total_net_revenue': round(tot['net_revenue'], 2),
            'live_total_ad_spend': round(tot['ad_spend'], 2),
            'live_total_unattributed': round(tot['unattributed'], 2),
            'live_total_meta_p0': round(tot['meta_p0'], 2),
            'live_total_meta_p1': round(tot['meta_p1'], 2),
            'live_meta_spend_minus_p0_p1': round(tot['meta'] - tot['meta_p0'] - tot['meta_p1'], 2),
            'daily_days': daily_rows - 1, 'daily_signups': dtot['signups'],
            'daily_net_revenue': round(dtot['net_revenue'], 2), 'daily_meta_spend': round(dtot['meta_spend'], 2),
            'daily_google_spend': round(dtot['google_spend'], 2), 'daily_tiktok_spend': round(dtot['tiktok_spend'], 2),
        },
    }
    json.dump(summary, open(os.path.join(a.out, 'summary.json'), 'w'), indent=1)
    print(json.dumps(summary, indent=1))


# ------------------------------------------------------------------------------------------ batch
def batch(a):
    summary = json.load(open(os.path.join(a.out, 'summary.json')))
    copies = dict(c.split('=', 1) for c in a.copy)
    missing = [t for t in FEED_TABS + [APPEND_TAB] if t not in copies]
    if missing:
        sys.exit(f'--copy is missing the copied tab ids for: {missing}')
    copies = {t: int(v) for t, v in copies.items()}
    reqs = []
    for tab in FEED_TABS:
        rows, cols = summary['extents'][tab]
        dst = SHEET_IDS[tab]
        # A filter that hides rows makes a paste skip them and leaves old data behind, so drop it first.
        # No row-count change here: a paste that starts at row 1 grows the tab when needed, and
        # shrinking a tab shortens every formula range that points at it.
        reqs.append({'clearBasicFilter': {'sheetId': dst}})
        reqs.append({'updateCells': {'range': {'sheetId': dst}, 'fields': 'userEnteredValue,note'}})
        rng = {'startRowIndex': 0, 'endRowIndex': rows, 'startColumnIndex': 0, 'endColumnIndex': cols}
        reqs.append({'copyPaste': {'source': dict(rng, sheetId=copies[tab]),
                                   'destination': dict(rng, sheetId=dst), 'pasteType': 'PASTE_NORMAL'}})
        if tab == 'DATA_Live':                   # put the header dropdowns back, with nothing hidden
            reqs.append({'setBasicFilter': {'filter': {'range': dict(rng, sheetId=dst)}}})
    ap = summary['static_append']
    if ap['count']:
        dst = SHEET_IDS['DATA_Static']
        # A paste that starts below the last grid row is rejected (one that starts inside the grid grows
        # the tab by itself), so add the rows first. Adding rows never shortens a formula range.
        reqs.append({'appendDimension': {'sheetId': dst, 'dimension': 'ROWS', 'length': ap['count']}})
        rng = {'startRowIndex': ap['first_row'] - 1, 'endRowIndex': ap['first_row'] - 1 + ap['count'],
               'startColumnIndex': 0, 'endColumnIndex': ap['last_col']}
        reqs.append({'copyPaste': {'source': dict(rng, sheetId=copies[APPEND_TAB]),
                                   'destination': dict(rng, sheetId=dst), 'pasteType': 'PASTE_FORMULA'}})
    for tab in FEED_TABS + [APPEND_TAB]:
        reqs.append({'deleteSheet': {'sheetId': copies[tab]}})
    out = os.path.join(a.out, 'batch.json')
    json.dump(reqs, open(out, 'w'))
    print(json.dumps(reqs))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build')
    for f in ('now', 'newrepeat', 'source', 'spend-league', 'spend-daily', 'regs-daily', 'regs-meta-league-daily',
              'static-ids', 'out'):
        b.add_argument('--' + f, required=True)
    b.add_argument('--monday', required=True, nargs='+')
    b.add_argument('--run-at', help='ISO time the data was pulled; default now')
    c = sub.add_parser('batch')
    c.add_argument('--copy', required=True, action='append', metavar='TAB=SHEETID',
                   help='sheet id of each "Copy of TAB" in the dashboard, once per tab')
    c.add_argument('--out', required=True)
    a = ap.parse_args()
    build(a) if a.cmd == 'build' else batch(a)
