---
name: dashboard-refresh
description: Daily refresh of the Master Marketing Dashboard (Omni + monday) Google Sheet from Omni (ad spend, signups, revenue) and the monday.com Leagues board (league details, costs). Rebuilds the DATA_Live, DATA_Daily and LEAGUE_Details tabs, appends new leagues to DATA_Static, and checks the totals. Use for "refresh the marketing dashboard", "update the master dashboard", or the 7am PT daily run. Writes only to those tabs of that one workbook; never changes Omni, monday.com, Meta or the Stoq tab.
---

Refresh the Master Marketing Dashboard (Omni + monday): Google Sheet `1YwqlYqG3ynAQFqjd8cgvu9kgKox2ypiQFM_lJIhWRPE`.

This workbook is John's copy, made 2026-12-09 from the original Master Marketing Dashboard (Final) (`1c0EMC5Bkm2aq-LlXDzyEeDtseUVHqi8dEP_kmRJl__o`, owned by Nate, who may revert it to his old setup). The refresh writes only to the copy. Never write to the original. Tab sheetIds are the same in both, so always check the spreadsheet ID before a write.

Every other tab in the workbook is formulas over three machine-owned tabs. A refresh replaces those three tabs and nothing else. Never retype numbers into a tool call: every bulk value moves as a file, and the script writes the exact Sheets requests.

| Tab | sheetId | Owner |
|---|---|---|
| DATA_Live | 408681854 | This refresh. One row per league (Omni) |
| DATA_Daily | 252550728 | This refresh. One row per day since 2026-03-31 (Omni) |
| LEAGUE_Details | 1127263064 | This refresh. monday.com league details plus Omni dates and price. Row 2 holds the totals the refresh expects |
| DATA_Static | 170143195 | People. The refresh only appends new leagues at the bottom |
| Stoq | 1983176453 | A snapshot copied from the original on 2026-12-09. The hourly Stoq waitlist sync writes to the original workbook, not this one. Never write to it, resize it or clear it |
| everything else | | Formulas and hand-typed cells. Never write to them |

Script: `kam-tracker/build_dashboard.py`. Queries: `kam-tracker/dashboard_queries.json`. If either file is missing from the checkout, run `git fetch origin claude/eager-albattani-s3164t && git checkout FETCH_HEAD -- kam-tracker` and continue.

## Steps

1. **Omni, seven `runQuery` calls.** Read `kam-tracker/dashboard_queries.json`. For each key under `omni` (`now`, `newrepeat`, `source`, `spend-league`, `spend-daily`, `regs-daily`, `regs-meta-league-daily`) call `runQuery` with `query` set to that object exactly as written, `intent: "neutral"` and a one-sentence `intentMessage`. Each result is large and is saved to a file; note the path for each key. If one comes back inline instead of as a file, or errors, stop: do not retype rows.
2. **monday.com.** Call `get_board_items_page` with the arguments under `monday` in the same file (board `18426886336`, limit 2000, the listed column ids). One page holds the whole board today; if the result says there are more items, follow the cursor and keep every saved file path.
3. **Current DATA_Static.** `get_values` on `DATA_Static!A1:AC` of the dashboard. It is saved to a file; note the path.
4. **Build** (from the repo root; `<out>` is a new folder in the scratchpad):
   ```bash
   python3 kam-tracker/build_dashboard.py build --now <f> --newrepeat <f> --source <f> --spend-league <f> --spend-daily <f> --regs-daily <f> --regs-meta-league-daily <f> --monday <f> [<f> ...] --static-ids <f> --out <out>
   ```
   It writes `<out>/dashboard_feed.xlsx` and `<out>/summary.json` and prints the summary. If it exits with an error (a column it needs is missing, a Product ID appears twice), stop and report. The dashboard has not been touched at that point.
5. **Upload** with Drive `create_file`: title `TEMP dashboard feed upload (safe to delete)`, `contentMimeType` `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `base64Content` = `sha256:<summary.sha256>:<summary.xlsx>`. Then `get_spreadsheet` on the new file with `fields: ["sheets.properties.sheetId","sheets.properties.title"]` to get its four tab ids (DATA_Live, DATA_Daily, LEAGUE_Details, STATIC_Append).
6. **Copy** each of the four temp tabs into the dashboard with `copy_sheet_to_another_spreadsheet`. Each call returns the sheetId of a "Copy of ..." tab.
7. **Swap.** Run
   ```bash
   python3 kam-tracker/build_dashboard.py batch --out <out> --copy DATA_Live=<id> --copy DATA_Daily=<id> --copy LEAGUE_Details=<id> --copy STATIC_Append=<id>
   ```
   and send the printed list, unchanged, as the `requests` of ONE `update_spreadsheet` call on the dashboard. It clears any filter on the three tabs (a filter that hides rows makes a paste skip them), clears the old values, pastes the new ones, appends new leagues to DATA_Static and deletes the four "Copy of" tabs. When there are new leagues, the batch itself adds that many rows to the bottom of DATA_Static before pasting them (a paste that starts below the last grid row is rejected; fixed 2026-12-10). Do not add any other row-count change: shrinking a tab shortens every formula range that points at it.
8. **Check.** `get_values` on `Control!D12:G23`. Rows 13 to 22 are the ten refresh checks: column G must say `OK` on every one, and column F ("Last refresh wrote") must equal `summary.sheet_checks` in the same order. Also read `Control!A3:B4` (data through date) and `'P&L by Season'!A5:N6` (must show numbers, no cell starting with `#`). If a check says MISMATCH, send nothing more to the sheet and report exactly which row.
9. **Trash the temp upload** with Drive `trash_file` (only the file this run created). If the swap in step 7 failed, also delete any "Copy of ..." tabs this run added to the dashboard.

## Report

A few lines: data through date, leagues in DATA_Live, new leagues appended to DATA_Static (names), `excluded_non_league_products` from the summary if the list changed, and the check result. No em dashes or en dashes. On a scheduled run, stay quiet when everything is OK; if a step failed or a check says MISMATCH, DM John on Slack (`U083ZE57P60`) with what failed and that the dashboard still holds the previous day's data (or which tab is wrong).

## What the numbers mean

- DATA_Daily ends at the last full day (yesterday PT, or the last day Omni has spend for, whichever is earlier). Omni rebuilds each morning; a run before Omni finishes shows a day less and Control > Data window says so.
- Spend fields are read from Omni as is; the script does no attribution math (John, 2026-12-07: pull Omni's definition directly, the old sheet logic is deprecated). Per league: Phase 1 = Omni `Named spend` and Phase 0 = Omni `Allocated spend` for that platform (`paid_ad_spend` topic); totals by platform = Omni's league-season table. Per day: Phase 1 = `Named spend`, Phase 0 = `Allocated spend` + `Unallocated spend`. Omni's two tables disagree on three ended leagues (named spend outside the registration window), so Meta Phase 0 + Phase 1 is about $2,485 above Meta Spend in total; `live_meta_spend_minus_p0_p1` in the summary shows it. Do not cap or adjust it.
- Still an estimate, not an Omni field: Meta purchases and revenue by phase in DATA_Daily (each league's Meta-credited orders split by its Phase 1 share of Meta spend). Omni has no field that ties an order to a named or allocated ad. Daily purchases and revenue by channel are Omni last-click orders by order date, not platform-reported.
- DATA_Live `Unattributed $` = Omni's `Allocated spend to date (per league)`, all platforms, read as is. Display only; no dashboard formula reads it.
- Trusted data starts October 2026, Fall 2026 season onward (John, 2026-12-08). Earlier seasons and days stay in the tabs for reference but do not need to be accurate: do not chase or report differences in pre-Fall 2026 leagues (for example the three ended leagues where Omni's two spend tables disagree, or the even split of shared spend before 6/29/2026).
- Per-league spend, signups and net revenue are all time, from Omni's league-season "now" table. Shopify template, test and sub products are dropped (`NON_LEAGUE` in the script).
- LEAGUE_Details takes price, signups and dates from Omni (Shopify) and costs, courts, payment schedule and renewal/new from monday.com. DATA_Static cost columns are formulas that read it and fall back to the value that was typed there before.
- If Control > REFRESH CHECKS shows MISMATCH between runs, something other than this refresh wrote to a machine-owned tab (for example the retired `refresh_dashboard.py` flow). The next refresh puts the Omni data back, but the other writer has to be switched off by whoever runs it.
