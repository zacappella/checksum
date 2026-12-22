# Checksum

[![tests](https://github.com/zacappella/checksum/actions/workflows/tests.yml/badge.svg)](https://github.com/zacappella/checksum/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**A private finance app that runs on your own computer. It reads your bank statements, checks them to the cent, and
shows where your money goes.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/readme-cashflow-dark.png">
  <img alt="Cash flow for a year: money in, spending, saved and moved into savings, with a chart by month" src="docs/assets/screenshots/readme-cashflow.png">
</picture>

<sub>Every screenshot shows a made-up household with made-up banks and amounts.</sub>

## Why I built it

I couldn't find a free app for planning, budgeting and tracking spending that would let me import my own bank
statements and categorize what I spend. I wanted to see trends and understand how I'm using my money, so I built one.

## What it does

- **Imports statement PDFs.** A statement is stored only if its opening balance plus every transaction equals its
  closing balance. [Importing](docs/guide/importing.md)
- **Shows your cash flow** by month, year or several years: money in, spending, and what you saved. Transfers between
  your own accounts aren't counted as either. [Cash flow](docs/guide/cash-flow.md)
- **Categorizes your spending**, learning from the choices you make, and lets you sort categories into essential and
  non-essential. [Categories](docs/guide/categories.md)
- **Spots what's changing**: categories running above a typical month, recurring charges, and prices that went up.
  [Trends](docs/guide/trends.md)
- **Suggests ways to spend less**, each with the charges behind it. [Insights](docs/guide/insights.md)
- **Checks your own spending log against the bank**, so a charge you don't recognize stands out.
  [Spending log](docs/guide/spending-log.md) · [Anomalies](docs/guide/anomalies.md)
- **Backs itself up** every day you use it, with optional encrypted copies off your computer.
  [Backups](docs/guide/backups.md)

Budget targets for each category are [next on the roadmap](ROADMAP.md#next-up).

<table>
  <tr>
    <td width="50%"><picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/readme-trends-dark.png">
      <img alt="Trends: each category compared with its typical month and a year ago" src="docs/assets/screenshots/readme-trends.png">
    </picture></td>
    <td width="50%"><picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/readme-insights-dark.png">
      <img alt="Insights: ideas for spending less, with what each could save a year" src="docs/assets/screenshots/readme-insights.png">
    </picture></td>
  </tr>
  <tr>
    <td align="center"><b>Trends</b>: this month against a typical one</td>
    <td align="center"><b>Insights</b>: ideas from your own transactions</td>
  </tr>
</table>

## Try it with demo data

You need macOS or Linux and **Python 3.11 or newer**. Check with `python3 --version`: the one that comes with macOS is
older, so use a newer one there (`brew install python`).

```bash
git clone https://github.com/zacappella/checksum.git
cd checksum
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python scripts/seed_demo.py --home /tmp/checksum-demo --years 5
CHECKSUM_HOME=/tmp/checksum-demo .venv/bin/python -m checksum serve
```

Open the address it prints. You get the household from the screenshots, with five years of history.

To use your own statements, follow [Getting started](docs/getting-started.md). Each bank lays out its PDFs differently,
so a bank Checksum hasn't seen needs a small config file. `python -m checksum suggest` drafts one from a statement and uses the
balances to check it. [Adding a bank](docs/reference/institutions.md)

## How it's designed

- **Wrong numbers are refused.** A statement that doesn't add up is rejected with the reason, never partly imported.
  The database layer enforces this too, not just the page.
- **Private by default.** The app only listens on your own computer. The only thing it contacts is Google Sheets, and
  only if you set that up. There's no telemetry and no connection to your bank.
  [Privacy and security](docs/reference/privacy-security.md)
- **No JavaScript.** The pages show text taken from PDFs and spreadsheets, so a strict content security policy blocks
  every script. Pages are rendered on the server, and charts are SVG.
- **Money is whole cents**, never floating point.
- **Nothing goes stale.** Reports are worked out from the stored transactions each time a page loads, so a new
  statement or a changed category shows up everywhere at once.
- **Your decisions last.** Categories and reviews are tied to the content of a transaction, so they survive
  re-importing and re-syncing.
- **Tested.** More than 450 tests run on Linux with every push, using only made-up data.

It's written in Python with Flask, Jinja, SQLite and pdfplumber. [Architecture](docs/development/architecture.md)
covers how the parts fit together, and [How the numbers are made](docs/development/algorithms.md) gives the rule behind
every figure.

## How it was built

I built Checksum with [Claude Code](https://claude.com/claude-code), which wrote most of the code, as most of the
commits note. I decided what the app should do and how it should behave, used it on my own finances, and turned what looked
wrong into the next change. The [roadmap](ROADMAP.md) records those decisions and the reasons for them.

## Documentation

Read it at **[zacappella.github.io/checksum](https://zacappella.github.io/checksum/)**, or here:

- [Getting started](docs/getting-started.md)
- Reference: [command line](docs/reference/cli.md) · [configuration](docs/reference/configuration.md) ·
  [bank configs](docs/reference/institutions.md)
- [Working on Checksum](docs/development/contributing.md): tests, demo data and screenshots

## License

[MIT](LICENSE)
