# Working on Checksum

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev,sheets,docs,backup]"
```

Run the app with automatic reloads while you edit code, templates or styles:

```bash
.venv/bin/python -m checksum serve --reload
```

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -t .
```

- Tests use **synthetic data only**: generated PDFs (`tests/fixtures.py`, via reportlab) and the example institution
  configs in `tests/example_institutions/`, which the test package registers for itself.
- Web tests use Flask's test client with a temporary database; Google access is tested against fake sessions, never the
  network.
- Never commit real statements, exports, databases, keys or `local_*` configs. `.gitignore` excludes the common ones.
- GitHub Actions (`.github/workflows/tests.yml`) runs the tests on Ubuntu (the oldest supported Python and the newest)
  for every push, and checks that the docs build; macOS is covered by running the tests locally. Keep the code free of OS-specific assumptions: use
  `pathlib`, compare file extensions case-insensitively (Linux file names are case-sensitive), and put per-OS
  locations in `checksum/paths.py`.

## Demo data { #demo-data }

`scripts/seed_demo.py` builds a data folder for a **fictional** household: Alex and Sam, with accounts at Maple Credit
Union, Summit Bank and Orbit Financial, six months of statements and a matching spending log (plus, with
`--years 5`, statement history back to five years ago). It's designed to show
every feature: recurring bills with a price increase, a card annual fee, a coffee habit, a grocery spike, transfers and
card payments, a reversed charge, a split charge, and spending-log typos, a duplicate row, cash purchases and an
unlogged charge.

```bash
.venv/bin/python scripts/seed_demo.py --home /tmp/checksum-demo --years 5
CHECKSUM_HOME=/tmp/checksum-demo .venv/bin/python -m checksum serve
```

`--years 5` adds the statement history the multi-year views need: raises and inflation, rent and then a mortgage, a
car loan, seasonal bills, December gifts and summer trips, a subscription whose price keeps rising, and a card opened
part-way (Sam's, in 2024). The documentation screenshots are taken from this five-year demo.

Statements go through the normal balance-checked import and the spending log through the normal CSV sync. The script
refuses to write into your real data folder.

## Screenshots

```bash
.venv/bin/python scripts/seed_demo.py --home /tmp/checksum-demo --years 5 --force
.venv/bin/python scripts/docs_screenshots.py --home /tmp/checksum-demo --out docs/assets/screenshots
```

The script serves the demo folder on a temporary local port and photographs each page with headless Chrome or Chromium
(found in the usual place on macOS, or on the `PATH` on Linux as `google-chrome` or `chromium`; set `CHECKSUM_CHROME`
to use another) using a throwaway profile, **in both themes**: `<name>.png` (light) and `<name>-dark.png` (dark). `--only overview cashflow`
retakes just those. The `readme-` ones show only the top of a page, for the README. The list of pages and their heights is at the top of the script. **Only ever take screenshots from
demo data.**

In the Markdown, always reference both, so readers see the one matching their theme:

```markdown
![Cash flow](../assets/screenshots/cashflow.png#only-light)
![Cash flow](../assets/screenshots/cashflow-dark.png#only-dark)
```

Inside an indented block (a list or definition), indent both lines.

## Documentation

The documentation is Markdown in `docs/`, built with [Zensical](https://zensical.org) (`zensical.toml`):

```bash
.venv/bin/zensical serve                 # live preview at http://localhost:8000/checksum/, rebuilds on every edit
.venv/bin/python scripts/docs_check.py   # check the docs build (strict), without touching site/
```

**Publishing is automatic.** Pushing a documentation change to `main` rebuilds
<https://zacappella.github.io/checksum/> within a few minutes (`.github/workflows/docs.yml`). The build is strict, so a
broken page stops the publish and the last good site stays up.

`zensical serve` builds into and serves from `site/`, so keep a preview running while you work and **don't delete or
rebuild `site/` underneath it**: that's what breaks a running preview. To check that the docs build, use
`scripts/docs_check.py`, which builds into a hidden temporary folder (`.docs-check/`) with a temporary copy of the
config and removes both afterwards. Editing Markdown or replacing screenshots is fine while the preview runs: it picks
the changes up on its own.

**Keep it current.** A change to what the app does isn't finished until the documentation says so:

- a new or changed page, field, rule or threshold → the matching page under *Using Checksum* and, for rules,
  [How the numbers are made](algorithms.md);
- a new command or option → [Command line](../reference/cli.md); a new setting →
  [Configuration](../reference/configuration.md);
- a schema change → the table list in [Architecture](architecture.md);
- a visible UI change → retake the affected screenshots from demo data, and extend `seed_demo.py` if the feature needs
  data to show up;
- documentation never contains real names, institutions, amounts or account numbers.

## Conventions

- Money is integer cents, negative for money out. Dates are ISO strings in the database.
- Unverified statements never enter the database; parse problems are surfaced, never silently dropped.
- Review decisions are stored by content fingerprints, so they survive re-syncs.
- No JavaScript and nothing loaded from outside the app (see [Data, privacy and security](../reference/privacy-security.md)).
- Database changes are new migrations appended to `MIGRATIONS` in `store.py`; existing ones never change.
- `ROADMAP.md` holds the plan, settled decisions and open questions; update it at the end of a working session.
