"""Build the raw data tabs for the Kam Ad Tracker (Omni + monday.com) as a small .xlsx.

The tracker sheet is formulas over three raw tabs: OMNI_Leagues, OMNI_NewRepeat, MONDAY_Leagues.
This script turns saved connector results into those three tabs. The kam-tracker-refresh agent then
uploads the file to Drive and copies the tabs over the old ones, so no number is ever retyped.

Usage:
  python3 build_refresh.py --omni-leagues FILE --omni-newrepeat FILE --monday FILE [FILE ...] --out OUT.xlsx

Each FILE is a connector result exactly as the app saved it (Omni runQuery, monday get_board_items_page).
Prints a JSON summary (row counts, totals, cell extents) for the read-back check.
"""
import argparse, datetime, hashlib, json, re, sys
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.comments import Comment
from openpyxl.utils import get_column_letter as L

ap = argparse.ArgumentParser()
ap.add_argument('--omni-leagues', required=True)
ap.add_argument('--omni-newrepeat', required=True)
ap.add_argument('--monday', required=True, nargs='+')
ap.add_argument('--out', required=True)
ap.add_argument('--run-at', help='when the data was pulled, e.g. "2026-12-07 23:33 UTC"; default: when the Omni leagues file was saved')
args = ap.parse_args()
import os
RUN_AT = args.run_at or datetime.datetime.fromtimestamp(
    os.path.getmtime(args.omni_leagues), datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def load_rows(path):
    """Rows from a saved Omni runQuery result: a JSON array, possibly wrapped in [{"type":"text","text":...}]."""
    raw = open(path, encoding='utf-8').read().strip()
    data = json.loads(raw) if raw[:1] in '[{' else raw
    if isinstance(data, list) and data and isinstance(data[0], dict) and 'text' in data[0] and 'type' in data[0]:
        data = data[0]['text']
    if isinstance(data, str):
        data, _ = json.JSONDecoder().raw_decode(data[data.index('['):])
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        sys.exit(f'{path}: no rows found')
    return data


def load_monday(paths):
    items, seen = [], set()
    for p in paths:
        d = json.loads(open(p, encoding='utf-8').read())
        if isinstance(d, list) and d and isinstance(d[0], dict) and 'text' in d[0]:
            d = json.loads(d[0]['text'])
        for it in d['items']:
            if it['id'] not in seen:
                seen.add(it['id'])
                items.append(it)
    return items


def pdate(s):
    return datetime.datetime.strptime(s, '%b %d, %Y').date() if s else None


omni = load_rows(args.omni_leagues)
nr = load_rows(args.omni_newrepeat)
mon = load_monday(args.monday)

O_NEED = ['Product ID', 'League', 'Season', 'Start Date', 'Status (per league)', 'Signed up (per league)',
          'Spots left (per league)', 'Capacity (per league)', 'Max players', 'League price', 'Metro area',
          'Total paid ad spend to date (per league)', 'Meta spend to date (per league)',
          'Google spend to date (per league)', 'TikTok spend to date (per league)', 'Net revenue to date (per league)']
missing = [h for h in O_NEED if h not in omni[0]]
if missing:
    sys.exit(f'Omni leagues result is missing columns the tracker reads: {missing}')
N_HDR = ['Product ID', 'New customer (first-ever paid registration in this league)', 'Seats', 'Net revenue', 'Purchasers']
missing = [h for h in N_HDR if h not in nr[0]]
if missing:
    sys.exit(f'Omni new/repeat result is missing columns: {missing}')

for r in omni:
    r['Product ID'] = int(r['Product ID'])
    r['Start Date'] = pdate(r['Start Date'])
omni.sort(key=lambda r: (r['Start Date'] or datetime.date(2100, 1, 1), r['League'] or ''))
on_board = [r['Product ID'] for r in omni]
on_board_set = set(on_board)
if len(on_board_set) != len(on_board):
    sys.exit('Omni leagues result has a Product ID twice; expected one row per league')

wb = Workbook()
FONT = 'Arial'
RAW_FILL = PatternFill('solid', fgColor='595959')
WHITE_BOLD = Font(name=FONT, bold=True, color='FFFFFF', size=10)


def style_header(ws, ncols):
    for c in range(1, ncols + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = WHITE_BOLD
        cell.fill = RAW_FILL
        cell.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')


# ---------------------------------------------------------------- OMNI_Leagues
ws_o = wb.active
ws_o.title = 'OMNI_Leagues'
O_HDR = list(omni[0].keys())
assert O_HDR[0] == 'Product ID', O_HDR
ws_o.append(O_HDR)
for r in omni:
    ws_o.append([r.get(h) for h in O_HDR])
style_header(ws_o, len(O_HDR))
for i, h in enumerate(O_HDR, 1):
    if h == 'Start Date':
        for row in range(2, len(omni) + 2):
            ws_o.cell(row=row, column=i).number_format = 'm/d/yyyy'
ws_o['A1'].comment = Comment(
    f'Source: Omni Analytics (topic league_seasons_now, filter On the board = true), {len(omni)} rows, '
    f'run {RUN_AT}. Run by Claude. Full query on the Data Sources tab.', 'Claude')

# -------------------------------------------------------------- OMNI_NewRepeat
ws_n = wb.create_sheet('OMNI_NewRepeat')
ws_n.append(N_HDR)
for r in nr:
    ws_n.append([int(r['Product ID']), bool(r[N_HDR[1]]), r['Seats'], r['Net revenue'], r['Purchasers']])
style_header(ws_n, len(N_HDR))
ws_n['A1'].comment = Comment(
    f'Source: Omni Analytics (topic registrations_and_revenue, filter On the board = true), {len(nr)} rows, '
    f'run {RUN_AT}. Run by Claude. Full query on the Data Sources tab.', 'Claude')

# -------------------------------------------------------------- MONDAY_Leagues
M_COLS = [  # (header = monday column title, column id, kind)
    ('Shopify Product ID', 'text_mm6rbvex', 'pid'),
    ('Name', None, 'name'),
    ('Status', 'color_mm90pqcw', 'text'),
    ('Registration Status', 'color_mm6a1v0d', 'text'),
    ('New or Renewal League', 'color_mm8g174', 'text'),
    ('Player Price', 'numeric_mm6jv87e', 'num'),
    ('Registration Link', 'link_mm7n424j', 'text'),
    ('Indoor / Outdoor / Covered Outdoor', 'dropdown_mm8gry26', 'text'),
    ('Facility Address', 'location_mm95r5jm', 'text'),
    ('Metro Area', 'dropdown_mm8b1avv', 'text'),
    ('Season', 'text_mm97335f', 'text'),
    ('Start Date', 'date4', 'date'),
    ('End Date', 'date_mm6akgra', 'date'),
    ('Day of Week', 'color_mm6rchdz', 'text'),
    ('Length of Season (Weeks)', 'color_mm8548hc', 'text'),
    ('Hours of Play', 'numeric_mm6cpqfx', 'num'),
    ("Total Number of Courts per Hour We're Using", 'numeric_mm6crvgr', 'num'),
    ('Indoor Court Cost', 'numeric_mm8579px', 'num'),
    ('Outdoor Court Cost', 'numeric_mm854hyr', 'num'),
    ('Covered Outdoor Court Cost', 'numeric_mm97fyp6', 'num'),
    ('Projected Total Court Cost', 'formula_mm898vbj', 'money'),
    ('Total Season League Host Compensation', 'formula_mm85f5a1', 'money'),
    ('Social Budget', 'numeric_mm8rxdr0', 'num'),
    ('Total Capacity (Incld. 10% Oversell)', 'formula_mm6cttpj', 'num'),
    ('Payment Schedule', 'color_mm8c13hh', 'text'),
    ('Sell Out Priority', 'color_mm844z8p', 'text'),
    ('Note on Sell Out Priority', 'text_mm84dvjq', 'text'),
    ('League Special Notes', 'long_text_mm8gr18y', 'text'),
    ('Shopify Unlist Date', 'date_mm92vhy3', 'date'),
    ('monday item', None, 'url'),
    ('Last updated in monday (UTC)', None, 'updated'),
]

def mval(it, cid, kind):
    if kind == 'name':
        return it['name']
    if kind == 'url':
        return it['url']
    if kind == 'updated':
        return it['updated_at']
    v = it['column_values'].get(cid)
    if isinstance(v, dict):
        v = v.get('text') or v.get('label')  # a status with no label set comes back as a bare dict: treat as blank
    if cid == 'link_mm7n424j' and isinstance(v, str) and ' - http' in v:
        v = 'http' + v.split(' - http', 1)[1]  # link columns read as "text - url": keep the url
    if v is None or v == '':
        return None
    if kind == 'pid':
        return int(v)
    if kind == 'num':
        try:
            f = float(v)
            return int(f) if f == int(f) else f
        except ValueError:
            return v
    if kind == 'money':
        s = re.sub(r'[$,]', '', str(v))
        try:
            f = float(s)
            return int(f) if f == int(f) else f
        except ValueError:
            return v
    if kind == 'date':
        try:
            return datetime.date.fromisoformat(str(v)[:10])
        except ValueError:
            return v
    return str(v)

ws_m = wb.create_sheet('MONDAY_Leagues')
M_HDR = [c[0] for c in M_COLS]
ws_m.append(M_HDR)
mon_rows = []
for it in mon:
    p = (it['column_values'].get('text_mm6rbvex') or '').strip()
    if p.isdigit() and int(p) in on_board_set:
        mon_rows.append(it)
order = {p: i for i, p in enumerate(on_board)}
# tracker order; within a duplicated product id the newest monday edit comes first, so lookups read it
mon_rows.sort(key=lambda it: it['updated_at'], reverse=True)
mon_rows.sort(key=lambda it: order[int(it['column_values']['text_mm6rbvex'].strip())])
seen = {}
for it in mon_rows:
    p = int(it['column_values']['text_mm6rbvex'].strip())
    seen[p] = seen.get(p, 0) + 1
    ws_m.append([mval(it, cid, kind) for _, cid, kind in M_COLS])
style_header(ws_m, len(M_HDR))
for i, (h, _, kind) in enumerate(M_COLS, 1):
    if kind == 'date':
        for row in range(2, len(mon_rows) + 2):
            ws_m.cell(row=row, column=i).number_format = 'm/d/yyyy'
ws_m['A1'].comment = Comment(
    f'Source: monday.com (Leagues board 18426886336), {len(mon_rows)} rows, read {RUN_AT}. Run by Claude. '
    f'Rows kept: items whose Shopify Product ID is on the Omni board. Details on the Data Sources tab.', 'Claude')

wb.save(args.out)
sha = hashlib.sha256(open(args.out, 'rb').read()).hexdigest()


def tot(rows, key):
    return round(sum(float(r.get(key) or 0) for r in rows), 2)


print(json.dumps({
    'out': args.out,
    'file_reference': f'sha256:{sha}:{args.out}',
    'run_at': RUN_AT,
    'extents': {  # rows include the header row; use as endRowIndex / endColumnIndex in copyPaste
        'OMNI_Leagues': {'rows': len(omni) + 1, 'cols': len(O_HDR)},
        'OMNI_NewRepeat': {'rows': len(nr) + 1, 'cols': len(N_HDR)},
        'MONDAY_Leagues': {'rows': len(mon_rows) + 1, 'cols': len(M_HDR)},
    },
    'leagues_on_board': len(omni),
    'monday_items_read': len(mon),
    'totals': {
        'ad_spend': tot(omni, 'Total paid ad spend to date (per league)'),
        'signups': tot(omni, 'Signed up (per league)'),
        'net_revenue': tot(omni, 'Net revenue to date (per league)'),
    },
    'on_board_not_in_monday': [p for p in on_board if p not in seen],
    'product_ids_on_two_monday_items': sorted(p for p, n in seen.items() if n > 1),
}, indent=1))
