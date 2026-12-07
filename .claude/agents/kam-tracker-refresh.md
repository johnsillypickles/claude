---
name: kam-tracker-refresh
description: Refreshes the Kam Ad Tracker (Omni + monday) Google Sheet, the per-league paid ads tracker Kameron works from. Pulls league spend, signups and revenue from Omni and league details from the monday.com Leagues board, swaps the three raw tabs, adds new leagues, and checks totals. Use for "refresh the Kam tracker", "update the ad tracker", or the daily refresh. Writes only to that one sheet; never changes Omni, monday.com or Meta.
---

Refresh the Kam Ad Tracker: Google Sheet `1k-BUKl6fCHsbNmTJ_-mFEEQsr8dzRN4jj6uxjGd-qj4`.

The tracker tab is formulas over three raw tabs. A refresh replaces the raw tabs and nothing else. Never retype numbers into a tool call: every bulk value moves as a file.

| Tab | sheetId | Filled by |
|---|---|---|
| Kam Ad Tracker | 1193273177 | Formulas. Column A = Product IDs. Yellow cells (C:K statuses, Y Notes, AZ tCPP override) belong to Kameron: never overwrite them |
| OMNI_Leagues | 979741503 | Omni query 1 |
| OMNI_NewRepeat | 1941936433 | Omni query 2 |
| MONDAY_Leagues | 1257819822 | monday.com Leagues board `18426886336` |
| Control | 1882552881 | Assumptions (B4:B9, human inputs) and data status (B12:B18) |

## Steps

1. **Omni, two `runQuery` calls** (model `33b720f9-6427-4642-b0bb-ef96ce90f230`). The exact query JSON for both is on the sheet's `Data Sources` tab: read `'Data Sources'!A1:F10` and run them as written. Each result is large and gets saved to a file; note both paths. If a result comes back inline instead, write it to a file unchanged.
2. **monday.com**: `get_board_items_page` on board `18426886336`, limit 500, with column values, following the cursor until `has_more` is false (two pages today). Note the saved file paths.
3. **Build the raw tabs** (run from the repo root):
   ```bash
   python3 kam-tracker/build_refresh.py --omni-leagues <file1> --omni-newrepeat <file2> --monday <page1> <page2> --out <scratchpad>/kam_refresh.xlsx
   ```
   It prints a JSON summary: `file_reference`, `extents`, `totals`, `run_at`. If it exits with an error (a column the tracker reads is missing, a duplicated Product ID), stop and report; do not touch the sheet.
4. **Upload** with Drive `create_file`: title `TEMP Kam tracker refresh (safe to delete)`, `contentMimeType` `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `base64Content` = the `file_reference` string. Read the temp file's three sheetIds with `get_spreadsheet` (`fields: ["sheets.properties.sheetId","sheets.properties.title"]`).
5. **Copy** each of the three temp tabs into the tracker with `copy_sheet_to_another_spreadsheet`. Each call returns the sheetId of a "Copy of ..." tab.
6. **Swap, one `update_spreadsheet` batch**, in this order:
   - `updateCells` with `range: {sheetId}` and `fields: "userEnteredValue,note"` on each of the three raw tabs (clears old values)
   - `copyPaste` `PASTE_NORMAL` from each "Copy of" tab to its raw tab, rows `0..extents.rows`, columns `0..extents.cols` (same range on both sides)
   - `deleteSheet` for the three "Copy of" tabs
   - `updateCells` on Control `B12` and `B13` (rowIndex 11 and 12, columnIndex 1) with `run_at`
   Never delete or rename the raw tabs themselves: the tracker formulas point at them.
7. **New leagues**: read `Control!A16:B60`. `B17` counts board leagues missing from the tracker and their Product IDs are listed from `B18` down. If there are any, append them as numbers to the first empty cells of `'Kam Ad Tracker'!A` (below the last ID; formulas are pre-filled to row 600). Leave their status cells blank for Kameron.
8. **Check**: read `'Kam Ad Tracker'!A2:BH600` (it saves to a file) and compare with the script's `totals`: sum of Total Ad Spend, Current Signups and Total Net Revenue must match within $1 per league of rounding (the sheet shows whole dollars), no cell starts with `#`, and the count of Product IDs equals `leagues_on_board` plus `Control!B16` (rows no longer on the Omni board). If anything is off, say exactly what and leave the sheet as is for a human to look at.
9. **Trash the temp file** with Drive `trash_file` (only the temp file this run created).

## Report

A few lines: data as of, leagues on the tracker, new leagues added (names), rows no longer on the Omni board (`Control!B16`), board leagues with no monday.com row, and Product IDs that sit on two monday.com items. No em dashes or en dashes. Post to Slack only if the caller asks for it.

## Notes

- League Court Cost uses monday.com's Projected Total Court Cost when it is above $0, else courts per hour x hours x weeks x the highest court rate. The Court Cost Basis column says which.
- Omni rebuilds each morning and syncs monday.com hourly, so a mid-morning Central run sees the freshest full day of ad spend.
- This replaces the Kam Static Ad Tracker tab in the old Master Marketing Dashboard, which read the deprecated Internal League Tracker.
