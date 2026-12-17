---
name: tracker-refresh
description: Daily refresh of the Marketing Tracker (Omni + Shopify + monday) Google Sheet, John's and Kameron's tracker (Weekly Performance Report, Daily Snapshot, Weekly Snapshot, By League, Kam Static Ad Tracker). Pulls spend, signups and revenue from Omni, league details and remaining spots from Shopify, costs and payment schedule from the monday.com Leagues board. Rewrites the Daily Snapshot, Weekly Snapshot, By League and DATA_Leagues tabs, adds new upcoming leagues to the bottom of the Kam tab, and checks the totals. Use for "refresh the tracker", "update the marketing tracker", or the 7am PT daily run. Never changes Omni, Shopify, monday.com or Meta, and never touches Kam's typed cells.
---

Refresh the Marketing Tracker (Omni + Shopify + monday): Google Sheet `1Dx4hcSXaUwVvbkpNmwd3cNL1xrszc6XcoGUI6nIXukQ` (created 2026-12-16 as a brand-new workbook; it replaced the Master Marketing Dashboard copies, which are no longer refreshed and must not be written to).

Never retype numbers or rows into a tool call: every bulk value moves as a file, and the script writes the exact Sheets requests.

| Tab | sheetId | Owner |
|---|---|---|
| Weekly Performance Report | 2047621244 | Formulas over Daily Snapshot, DATA_Leagues and Settings. Never write to it |
| Daily Snapshot | 1930245877 | This refresh. One row per day since 2026-03-31, newest first |
| Weekly Snapshot | 1740344577 | This refresh. One row per finished Mon to Sun week |
| By League | 2045477529 | This refresh. Upcoming leagues, sorted by start date |
| Kam Static Ad Tracker | 2115063244 | Kameron. Column A (Product ID) and the yellow-header columns (the status columns from C up to Blended CAC, Minimum 30 Signups?, Payment Terms, DMA, Notes) are typed by people. Kameron adds, renames and moves columns here (two status columns were added on 2026-12-17), so nothing may assume a column letter: the build finds the DMA and Notes columns by their header in row 2. Every other column is one array formula in row 2 that looks the Product ID up in DATA_Leagues. The refresh only adds new upcoming leagues at the bottom (Product ID, a DMA guess, a dated note) |
| Settings | 225999217 | John's targets and thresholds (yellow cells) and the refresh checks. Never write to it |
| DATA_Leagues | 291809713 | This refresh. One row per league; rows 1 and 2 hold the refresh time, data-through date and the totals the refresh expects |

Script: `kam-tracker/build_tracker.py`. Workbook ids and the Shopify query: `kam-tracker/tracker_config.json`. Omni queries and the monday.com call: `kam-tracker/dashboard_queries.json`. If any of these is missing from the checkout, run `git fetch origin claude/eager-albattani-s3164t && git checkout FETCH_HEAD -- kam-tracker` and continue.

## Steps

1. **Omni, seven `runQuery` calls.** Read `kam-tracker/dashboard_queries.json`. For each key under `omni` (`now`, `newrepeat`, `source`, `spend-league`, `spend-daily`, `regs-daily`, `regs-meta-league-daily`) call `runQuery` with `query` set to that object exactly as written, `intent: "neutral"` and a one-sentence `intentMessage`. Each result is large and is saved to a file; note the path for each key. If one comes back inline instead of as a file, or errors, stop: do not retype rows.
2. **monday.com.** Call `get_board_items_page` with the arguments under `monday` in the same file (board `18426886336`, limit 2000). One page holds the whole board today; if the result says there are more items, follow the cursor and keep every saved file path.
3. **Shopify, three pages of 100.** Load the Shopify `admin-graphql` skill first (`use_skill`). Then call `graphql_query` with `query` = `shopify.query` from `kam-tracker/tracker_config.json`, `first: 100`, and no `after`. The result (about 100 KB) is saved to a file. Run `python3 kam-tracker/build_tracker.py cursor <file>` to get its `endCursor`, and call again with `after` set to it. Do that until you have 3 saved pages (the 300 newest products, which covers every upcoming league). Read only. If a page comes back inline or errors, stop.
4. **Current Kam tab.** `get_values` on the `kam_read_range` in `kam-tracker/tracker_config.json` (`Kam Static Ad Tracker!A1:BZ`, the whole tab, so the Notes column is always inside the read). It is saved to a file; note the path.
5. **Build** (from the repo root; `<out>` is a new folder in the scratchpad):
   ```bash
   python3 kam-tracker/build_tracker.py build --now <f> --newrepeat <f> --source <f> --spend-league <f> --spend-daily <f> --regs-daily <f> --regs-meta-league-daily <f> --monday <f> [<f> ...] --shopify <page1> <page2> <page3> --kam <f> --out <out>
   ```
   It writes `<out>/tracker_feed.xlsx` and `<out>/summary.json` and prints the summary. Do not pass `--template` (that builds a whole new workbook). If it exits with an error, stop and report. The tracker has not been touched at that point.
6. **Upload** with Drive `create_file`: title `TEMP tracker feed upload (safe to delete)`, `contentMimeType` `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `base64Content` = `sha256:<summary.sha256>:<summary.xlsx>`. Then `get_spreadsheet` on the new file with `fields: ["sheets.properties.sheetId","sheets.properties.title"]` to get its tab ids.
7. **Copy** five of the temp file's tabs into the tracker with `copy_sheet_to_another_spreadsheet`: Daily Snapshot, Weekly Snapshot, By League, DATA_Leagues, Kam_Append (not its Settings tab, which only exists so formulas keep their references). Each call returns the sheetId of a "Copy of ..." tab.
8. **Swap.** Run
   ```bash
   python3 kam-tracker/build_tracker.py batch --out <out> --config kam-tracker/tracker_config.json --copy "Daily Snapshot=<id>" --copy "Weekly Snapshot=<id>" --copy "By League=<id>" --copy "DATA_Leagues=<id>" --copy "Kam_Append=<id>"
   ```
   and send the printed list, unchanged, as the `requests` of ONE `update_spreadsheet` call on the tracker (no `writeControl`). It first saves the outgoing refresh's totals into Settings column E ("Previous refresh"), then clears any filter on the four data tabs, clears their old values, pastes the new values and formulas (formats stay as they are), puts the By League filter back, adds new leagues to the bottom of the Kam tab and deletes the five "Copy of" tabs. Do not add any other request. If the call fails with a service error, check whether the "Copy of" tabs still exist before sending it again.
9. **Check.** `get_values` on `Settings!A2:F38`. `B21` must say `ALL OK` and column D of rows 23 to 34 must say `OK` on every row; column B ("Refresh expects") must equal `summary.sheet_checks` in the same order. If a row says MISMATCH, send nothing more to the sheet and report exactly which row. Then read `B2` (TRACKER STATUS): it must start with `OK`. It starts with `WARNING` when a total fell more than 1% since the previous refresh (column F says DROPPED) or when the build found a data problem (`summary.warnings`, also shown in `B38`): late or missing ad spend on the latest day, no signups, or Omni data not through yesterday. A WARNING does not undo the swap; it gets reported.
10. **Trash the temp upload** with Drive `trash_file` (only the file this run created). If the swap failed, also delete any "Copy of ..." tabs this run added to the tracker.

## Report

A few lines: data through date, leagues in DATA_Leagues, leagues in By League, new leagues added to the Kam tab (`summary.new_kam_leagues`), leagues that are in Shopify but not yet in Omni (`summary.shopify_only_leagues`), and the check result. No em dashes or en dashes. Always include the TRACKER STATUS text (`Settings!B2`). Do not post to Slack: John gets no notification for DMs sent from his own account and asked (2026-12-16) to be notified in the session the scheduled task fires into. When a step failed (say what failed and that the tracker still holds the previous day's data), a check says MISMATCH (say which row or tab), or the status starts with WARNING (give the status text and, for a DROPPED total, the row with its previous and current value), start the report with `ALERT: Marketing Tracker needs attention.` so the calling session can raise it. A second scheduled task, "Marketing Tracker status check (in session)", reads the status at 8:15am PT and alerts in the same session if the refresh did not finish or is not OK.

## The status flag

`Settings!B2` is the tracker's status, repeated as a colored banner on every tab (Weekly Performance Report A2, Daily and Weekly Snapshot B1, By League C1, Kam tab B1): green OK, yellow WARNING, red BROKEN or STALE. It is a formula, so it also catches a refresh that never ran: STALE shows once the last refresh is older than `Settings!B37` hours (26). BROKEN means a refresh check says MISMATCH. The banner cells on the three rewritten tabs come from the build; the others are fixed formulas. Never overwrite `B2`, column F or rows 36 to 38 of Settings.

## What the numbers mean

- Sources. Omni: signups, net revenue, spend, phase split, new vs repeat, order source. Shopify: status, remaining spots (inventory), price, dates, day, time and address for products that are ACTIVE or UNLISTED and in the three pulled pages (house rule: Shopify is the source of truth for league details once a product is live), plus leagues too new to be in Omni. monday.com: courts, court rate, hours, weeks, projected total court cost, social budget, host compensation, payment schedule, new or renewal.
- By League people and courts. League Ops Lead = monday.com League Operations Manager. Facility Marketing Manager = monday.com Facility Marketing Lead. Organic Marketer = Omni Organic lead (monday.com Organic Marketing Lead is empty today and only a fallback). Hours per Week = monday.com Hours of Play. Courts We're Using = monday.com Total Number of Courts per Hour We're Using. Usable Courts = monday.com Total Number of Courts at Facility (the "# of Court Per Hour Willing to Give Silly Pickles" column is 0 on most leagues, so it is not used). Waitlist Count = Omni "Still waiting" (people on the waitlist right now, not everyone who ever joined it).
- DATA_Leagues column order is fixed: the Kam tab and Weekly Performance Report read it by position. New columns go at the end of `DATA_HDR` only, and the live tab needs the same number of columns added (`appendDimension`) before the refresh batch can paste them.
- Remaining comes from Shopify inventory at refresh time while Signups and Capacity come from Omni's morning snapshot, so Signups + Remaining can be a few off Capacity.
- Daily Snapshot ends at the last full day (yesterday PT, or the last day Omni has spend for, whichever is earlier). A run before Omni's morning load finishes can show the latest day with partial Meta spend; the next run fills it in.
- Spend fields are read from Omni as is; the script does no attribution math (John, 2026-12-07). Per league: Phase 1 = Omni `Named spend`, Phase 0 = Omni `Allocated spend` for that platform. Per day: Phase 1 = `Named spend`, Phase 0 = `Allocated spend` + `Unallocated spend`. `Unattributed $` in DATA_Leagues = Omni's `Allocated spend to date (per league)`, all platforms.
- Still an estimate, not an Omni field: Meta purchases and revenue by phase (each league's Meta-credited orders split by its Phase 1 share of Meta spend). Purchases and revenue by channel are Omni last-click orders by order date, not platform-reported.
- Trusted data starts October 2026 (John, 2026-12-08). Earlier days and seasons stay for reference; do not chase differences in them.
- Kam tab costs: League Court Cost = monday.com Projected Total Court Cost. Court Cost (per-player economics) = the hourly court rate, as in the old tab. Total Net Profit = net revenue minus court cost, social budget, host compensation and ad spend; the old League Fee and Insurance inputs have no source and are left out.
- Shopify template, test and sub products are dropped (`NON_LEAGUE` in `build_dashboard.py`), and so are non-league product types (hats, shirts).
- The workbook was created from `build_tracker.py build --template` (kept for rebuilding from scratch). After uploading a template, replace `@@=` with `=` on all sheets to switch on the Sheets-only formulas, and set the font.
