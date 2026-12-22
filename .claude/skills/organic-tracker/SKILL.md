---
name: organic-tracker
description: Refresh the Silly Pickles Organic Marketing Tracker (Google Sheet): add new and renewal leagues once they are live in Shopify, update signups and spots remaining, assign organic leads from the Assignments tab (suggesting one for new facilities), and load UpPromote clicks, signups and affiliates. Runs daily on a schedule; also use when John or Megan asks to refresh or update the organic tracker, or asks for organic marketer numbers.
---

# Organic Marketing Tracker refresh

Sheet: **Organic Marketing Tracker**, `1i3tYrN8Toy7ATXrer1qmDDSB7zwJIiGy6xaypt4CS60` (shared drive `0AFFbgsPa4mOTUk9PVA`). It replaced Nate's Organic Marketing Scoreboard (`1AnH2yBWuTUfeTT6xjAjaAM-2VKIzNbEUJe8dn0zFSsE`) and Megan's League Assignments sheet (`11f3xeQtpPcY19mwRnmqr7TyVg9vj_nykQSjj0ahY81Y`) on 2026-10-12. The README tab is the user-facing version of these rules.

Only data goes in. Every metric on Summary and the marketer tabs is a formula; never type results there. Never edit History (May to Sep), Adjustments, Team, or anyone's Marketer / Organic Lead choices.

**Summary (sheetId 0) and John Summary (sheetId 12) are off limits (only Summary B8 is written).** Never sort, clear, insert rows on, or reformat it. Every sort or range request in this runbook names its sheetId explicitly; a sort without one lands on the first tab, which is Summary, and scrambles it (this happened on 2026-10-12).

## Tabs

| Tab | Holds | Written by |
|---|---|---|
| Summary | Stale-data banner (A3), team totals (last week, prior week, change, QTD, MTD, downlines), By marketer table (row 19 header, rows 20-29 marketers, 30 NOT ASSIGNED YET, 31 Total: signups and clicks this week / last week / MTD / since Sept 1, total and new downlines, upcoming leagues, avg fill, # Critical/Push), 12-week team trend, monthly signups by marketer | Formulas. B8 = "UpPromote data through", a date-time (set each refresh) |
| John Summary | Copy of the original Summary layout (affiliates, last week, QTD, MTD by marketer) that the weekly-report skill reads. B8 = Summary!B8. Counts by Activity H / Affiliates L ("John Summary Marketer"), so it also includes Megan's downlines: row 30 "Megan (downlines)", 31 NOT ASSIGNED YET, 32 Total; monthly table rows 51 to 63 (Megan row 62, Total 63). Main Summary does not include Megan's downlines | Formulas. Never write to it |
| Leagues | One row per league. A (Organic Lead), F, I, J, O are formulas filled to row 600; P (Flag), Q (Need / Day) and R (Global Lead, from Assignments column G) are array formulas in row 1; S:U (Paid Spend (season), Paid CAC, Blended CAC) are array formulas in row 1 reading the Paid CAC tab | Refresh writes B:E, G:H, K:L, N. M = Lead Override (people) |
| Cancelled (hidden) | Product ID (text), League, First marked cancelled (date), Source. Any league listed here shows Flag "❌ CANCELLED" on Leagues and the marketer tabs, struck through, and is left out of Summary / John Summary upcoming counts and avg fill (step 2c) | Refresh appends; John / Megan can add or delete rows by hand |
| Paid CAC (hidden) | Product ID, Paid Spend, Buyers, Paid Buyers per league season, season to date, from Omni (step 2b) | Refresh replaces rows 2 onward |
| Assignments | One row per facility: Facility ID (Internal League Tracker ID), facility, city, state, region, sub region, global lead, Organic Lead, previous lead, Status (Confirmed / Suggested), notes | Megan / John. Refresh only appends new facilities as Suggested |
| Megan | Megan's downlines: affiliates whose UpPromote upline (Affiliates K) is meganadara@gmail.com or megan@sillypickles.com | Formulas |
| Unassigned | Affiliates with no Marketer, most signups first, with UpPromote upline, so Megan can assign them | Formulas |
| Jessica ... Ella | One per marketer; name in B1 drives every formula. Leagues where the person is the Organic Lead or the Global Lead, most urgent flag first (A13 FILTER of Leagues, A:N; L:N = Paid Spend (season), Paid CAC, Blended CAC from Leagues S:U). Own account and downlines table is P:R | Formulas |
| Team | Marketer names and tabs (A:D); team members' own UpPromote accounts in I:J (excluded from downline counts; add a row for any new member); flag thresholds in G2:G7 (goal 30, Critical 0.75/day or 14 days and 5 short, Push 0.5/day, Watch 0.25/day, same as Nate's) | Megan / John |
| Affiliates | Every UpPromote affiliate (facility program excluded). C = Marketer (people). G:H, J (own account flag), K (UpPromote upline, from Uplines) and L (John Summary Marketer: C, else "Megan (downlines)" when K is Megan) are formulas | Refresh upserts A, B, D, E, F, I |
| Uplines (hidden) | Affiliate Email, UpPromote Upline Email, for affiliates that have an upline | Refresh replaces rows 2 onward |
| Adjustments | Manual +/- signups by date and marketer, with reason | Megan / John |
| History (May to Sep) | Final monthly signups by marketer from Nate's scoreboard (BixGrow + UpPromote). Frozen | Nobody |
| Facilities | Facility ID, name, city, state from Internal League Tracker `2. Active Facility Info` | Refresh |
| Weekly Data | Period Start, Period End, Affiliate Email, Clicks, Signups; F = Marketer formula | Refresh replaces rows 2 onward |
| Activity | Formula stacking Weekly Data and Adjustments (A:G). H = John Summary Marketer (F, else Affiliates L). All metrics read this | Formula |
| Data Sources | One row per pull | Refresh appends |

Summary, Affiliates, Adjustments, Assignments, Leagues, Facilities, Weekly Data, Activity and History are protected (John and Megan only). The connector runs as John, so writes work.

## 1. UpPromote

Connector: the `uppromote-mcp` server in the repo's `.mcp.json`, authenticated with the `UPPROMOTE_MCP_KEY` environment variable. Never print, log or commit the key. Never call `review_affiliate` (it approves or denies affiliates).

```
python3 -I .claude/skills/organic-tracker/scripts/uppromote_pull.py --start 2026-08-03 --out <scratch>/up
```

It writes `affiliates.json` (`[name, email, program, joined, status, upline_email]`), `weekly.json` (`[period_start, period_end, email, clicks, signups]`) and `referrals.json` (`[period_start, email, order_id]`). Signups = referrals not denied, not refunded, not network credit, counted per league spot (next paragraph). Clicks = `get_top_affiliates` total_clicks per period. Periods are Mon to Sun weeks in Central time, split where a week crosses into a new month.

**Spots, not orders.** UpPromote has one referral per order, so a 2-spot order counts once. Before writing Weekly Data, look up every non-blank `order_id` in `referrals.json` with Shopify Admin GraphQL, 60 per call: `query($ids:[ID!]!){ nodes(ids:$ids){ ... on Order { legacyResourceId lineItems(first:20){ nodes{ quantity product{ tags } } } } } }` with ids `gid://shopify/Order/<order_id>`. Spots for an order = sum of `quantity` over line items whose product has a season tag (`Spring|Summer|Fall|Winter YYYY`, optionally prefixed Early/Late); 1 if none match. Save `{"<order_id>": spots}` as `spots.json`, then run `python3 -I .claude/skills/organic-tracker/scripts/add_spots.py --dir <scratch>/up --spots <scratch>/spots.json`. If Shopify fails, skip it (signups fall back to orders) and say so in the reply and the alert.

- **Weekly Data:** clear `'Weekly Data'!A2:E` and write all of `weekly.json` (it re-pulls from 8/3, so late denials are reflected). Leave column F alone.
- **Affiliates:** read A:I. For each pulled affiliate, match on email (column B). Existing row: update D (program), E (joined), F (status) and leave C and I alone. New row: append with C = the Marketer of the row whose email equals `upline_email`, if that row has one (Ella Lee's downlines have upline ella@sillypickles.com or ellalee888@gmail.com), else blank; I = "Marketer set from UpPromote upline" when set. Rows not in UpPromote stay (BixGrow-era accounts).
- **Uplines:** clear `Uplines!A2:B` and write `[email, upline_email]` for every pulled affiliate with a non-blank `upline_email`, emails lowercased. Affiliates K, the Megan tab and the Unassigned tab read it.
- Set Summary B8 to the pull time in Central time as a plain date-time, for example `2026-10-13 07:05` (no apostrophe, no words). The A3 stale banner does date math on it; text breaks the banner. Only set B8 after Weekly Data was written successfully.

If `UPPROMOTE_MCP_KEY` is not set but the UpPromote connector tools (`list_affiliates`, `list_referrals`, `get_top_affiliates`) are available, make the same calls through the connector and build the same two lists with the same rules: dates as `YYYY-MM-DDTHH:MM:SSZ` for Central-time day boundaries, `per_page` 100 with `has_more` paging, `exclude_network_sales: true` on `get_top_affiliates`. If neither works, skip this step, leave B8 alone, still do Leagues, and send the Slack alert in step 3.

## 2. Leagues

1. Shopify Admin GraphQL, 50 per page, paginate on `endCursor`:
   ```graphql
   query($q:String!,$after:String){ products(first:50, after:$after, query:$q){ pageInfo{hasNextPage endCursor} nodes{ legacyResourceId title onlineStoreUrl totalInventory season: metafield(namespace:"custom", key:"season"){value} start: metafield(namespace:"custom", key:"start_date"){value} metro: metafield(namespace:"custom", key:"metro_area"){value} fac: metafield(namespace:"custom", key:"facility_name"){value} } } }
   ```
   with `q = "status:active AND tag:'Current Leagues'"`.
2. **Live gate:** keep only products with a non-null `onlineStoreUrl` and a start date 14 days ago or later. Drafts and unpublished products are never added, even if Slack announced them.
3. **Signups:** ShopifyQL `FROM sales SHOW net_items_sold GROUP BY product_id, product_title SINCE <6 months ago> UNTIL today` (capped at 400 rows), plus a second query `WHERE product_title CONTAINS '<season>' ... HAVING net_items_sold < 31` for small ones. A live product in neither has 0.
4. **Signups Remaining** = `totalInventory`. Metro = `metro_area` slug made readable ("chicago-illinois" to "Chicago, IL").
5. **Existing rows:** match on Product ID (column K) and overwrite B (metro), C (title), D (season), E (start date) and G:H every run; start dates do change in Shopify (four were stale on 2026-10-20). Write only those columns: F, I, J and O are formulas, never write blanks over them. **Missing rows:** every live product from the full paginated list (no created-date filter) whose Product ID is not in column K is a new row, even if it went live days ago (Millersville The PutAway Winter was missed this way). **New rows:** append with Date Added = today and Facility ID (L) found by matching facility name and city to the Facilities tab (refresh Facilities first from the Internal League Tracker columns A, C, D, H only; that tab also holds contact details that must not be copied).
6. **New facility:** if the league's facility has no row on Assignments, append one: Facility ID (if it is not on the Internal League Tracker yet, use the next free temporary ID `NEW-001`, `NEW-002`, ... and write the same ID in Leagues column L so the lead shows at once; when the facility later appears on the tracker, replace the temporary ID with the real one in both places), facility, city, state, region and sub region copied from another Assignments row in the same state, Global Lead = the Global Lead the other rows in that sub region use, Organic Lead = the Organic Lead most common among Confirmed rows in that sub region (ties: same state, then same city), Status = Suggested, Notes = "Suggested by refresh <date>: <reason>". The league then shows that lead with Assignment Status = Suggested until Megan confirms.
7. Write IDs as text (`'9527440441602`). Re-sort Leagues rows 2 onward by Start Date, then Metro, with one `sortRange` request whose range is exactly `{"sheetId": 1, "startRowIndex": 1, "endRowIndex": 600, "startColumnIndex": 0, "endColumnIndex": 15}` and sort specs on dimensionIndex 4 then 1. Never sort any other tab.
8. Check Slack `#new-league-announcements` since the last refresh. List any announced league that is not live yet in the reply; don't add it.

## 2c. Cancelled leagues

- Source: the Marketing Tracker (`1Dx4hcSXaUwVvbkpNmwd3cNL1xrszc6XcoGUI6nIXukQ`), tab `By League`, read-only. Column A is Status, B is Product ID, C is League Name. "CANCELLED" there means monday.com League Status or Registration Status says League Cancelled.
- Read `'By League'!A3:C`. For each row with A = "CANCELLED" whose Product ID is not already in `Cancelled!A`, append a row to the Cancelled tab: Product ID as text, League name, today's date (YYYY-MM-DD), Source "Marketing Tracker By League (monday League Cancelled)".
- Remove a Cancelled row only when By League lists that Product ID with a status other than CANCELLED (un-cancelled). A league that is missing from By League stays (it drops off there once it starts).
- Never write to Leagues P or Q: the Flag and Need / Day formulas read the Cancelled tab. Never write to the Marketing Tracker.
- If the Marketing Tracker can't be read, leave the Cancelled tab as it is and say so in the reply. Add a Data Sources row (cancelled leagues total, newly added).

## 2b. Paid and blended CAC per league (Omni)

Added 2026-12-16 at John's request: total paid ad spend, Paid CAC and Blended CAC for each league, season to date. No weekly or monthly cuts.

- **Leagues S:U** (Paid Spend (season), Paid CAC, Blended CAC) are array formulas in S1:U1 that look up each row's Product ID (K) on the hidden **Paid CAC** tab (sheetId 14). They follow the rows when Leagues is re-sorted. Never write values into S:U.
- **Paid CAC tab:** A Product ID (text), B Paid Spend (season to date, whole dollars), C Buyers, D Paid Buyers, E2 Ad spend through (YYYY-MM-DD). Refresh clears `'Paid CAC'!A2:D` and rewrites it, one row per league season with spend or buyers above 0.
- **Source:** Omni model `33b720f9-6427-4642-b0bb-ef96ce90f230` (Silly Pickles BigQuery (MARTS)), `runQuery`:
  ```json
  {"modelId":"33b720f9-6427-4642-b0bb-ef96ce90f230","table":"fct_league_season_window","join_paths_from_topic_name":"league_seasons_by_window","fields":["dim_league_season.product_id","fct_league_season_window.paid_spend_total","fct_league_season_window_purchasers.purchasers","fct_league_season_window_purchasers.paid_purchasers","fct_league_season_window.spend_through_date"],"filters":{"fct_league_season_window.date_window":"Season to date","fct_league_season_window.compare_period":"This window","dim_league_season.product_id":{"not":null}},"limit":5000}
  ```
  The result is too big to read inline; parse the saved file with python.
- **Definitions (Omni's):** Paid Spend = paid ad dollars credited to the league (ads naming it in full, shared ads split by paid visits), through Ad spend through (usually yesterday). Buyers = people who bought a seat and still hold one. Paid Buyers = buyers whose first order in the league came through a paid ad. Paid CAC = spend / paid buyers. Blended CAC = spend / all buyers. Blank when the divisor is 0.
- **Who runs it:** the main daily refresh (Omni Analytics was added to its connectors on 2026-12-16). Run it after step 2.
- If Omni fails or its tools are missing, leave the Paid CAC tab as it is, say so in the reply and the Slack alert. Add a Data Sources row (rows written, Ad spend through).

## 3. Finish

- Append a Data Sources row per pull (run time in CT, row counts, filters).
- Read back Summary A1:N61 and 'John Summary' A1:N63 and one marketer tab; check for `#VALUE!`, `#REF!`, `#N/A`, that A1 still reads "Organic Marketing Summary", that A3 (stale banner) is blank, and that row 19 is the "Marketer" header (row 16 is "Total Downlines (as of period end)", F = Month to date; By marketer total is row 31). If Summary looks rearranged, stop writing to it and alert.
- **Slack alert:** if the UpPromote pull failed, Shopify failed, A3 is not blank, or the Summary check failed, post in the private channel `#organic-tracker-alerts` (`C0C8HMX8V3M`, John and Megan) a message starting "Organic tracker refresh problem:" with what failed and the error text (never include keys). Post nothing when everything worked.
- Reply with: leagues added (and any with a Suggested lead), announced but not live, new affiliates with no marketer, and team signups last week vs prior week.
