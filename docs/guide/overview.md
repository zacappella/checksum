# Overview

The Overview is the home page. It answers one question: **what needs my attention?**

![Overview](../assets/screenshots/overview.png#only-light)
![Overview](../assets/screenshots/overview-dark.png#only-dark)

## Tiles

| Tile | Meaning |
|---|---|
| accounts | Accounts you have, including ones with no statements yet |
| statements imported | Statements stored (each one balanced when imported) |
| spending-log entries | Rows read from the spending log across all synced months |
| to review | Charges you didn't log plus spending-log rows to review; turns green at zero |

## Needs attention

Each item links to the page where you resolve it:

- **Charges you didn't log** per month, to look at on [Anomalies](anomalies.md). Amount differences and entries with
  no charge aren't counted: they're for reference only.
- **Spending-log rows to review**: rows the sync couldn't read or that look suspicious (see
  [Issues](spending-log.md#issues)), and rows you marked as needing a fix in the sheet. Only for months your statements
  don't fully cover yet: after that the statements decide, so older rows stay on the Issues page without counting here.
- **Missing statements**: a gap between two consecutive statements of an account ("no statement covers ... ; one may be
  missing"), or a closing balance that doesn't carry into the next statement's opening balance. A gap the balance
  carries across unchanged isn't flagged: nothing happened, and banks often skip the statement for such a month.
- **Accounts without statements.**
- **Spending-log sync**: never synced, the last sync failed (with the reason), or not synced for 7 days.
- **Ideas for spending less**, with their estimated yearly value, from [Insights](insights.md).
- **Backups**: none made yet, the last one failed (with the reason) or is more than two days old, the off-computer copy failed or isn't set up
  ([Backups and recovery](backups.md)). The Overview also has a *Backups* section with when each copy was last made.
- **Other side of a transfer**: Apple Cash lines that look like the other half of one you labelled, on
  [Categories](categories.md#other-side).
- **Category labels to review**: likely duplicates and one-off labels, on [Categories](categories.md#labels-to-review).

When nothing is waiting, the list is replaced by *Nothing needs your attention*.

## Automatic spreadsheet sync

With a Google Drive spending log, opening the Overview first re-syncs it if the last sync is more than **6 hours** old
and shows *Spending log synced just now*. A failure (no network, an API not enabled) is recorded as a failed sync and
shown under *Needs attention*; it isn't retried on every page load. CSV folders are never synced automatically.

## Balances

Each account's closing balance on its most recent statement, with the date. Card balances are the amount owed.

## Getting started

On a fresh install the Overview shows a short checklist: import statements, set up the spending log, sync it. Each step
ticks itself off. The spending-log steps only appear while a log is set up but not working yet; without a log
(it's [optional](spending-log.md#optional)), importing statements is the only step.

## Light and dark

The three buttons at the top right choose the theme: match your system, light, or dark. The choice is remembered.

![Overview in light mode](../assets/screenshots/overview.png){ width="49%" }
![Overview in dark mode](../assets/screenshots/overview-dark.png){ width="49%" }
