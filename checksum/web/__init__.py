"""Local-only web UI (Flask, server-rendered, no JavaScript, no external requests).

Security model (this app shows financial data):
  * binds to 127.0.0.1 only;
  * a random access token (in the URL once, then a SameSite=Strict session cookie), kept with its session key in the
    private data folder so restarts keep the same URL; `serve --new-token` replaces both;
  * Host-header allow-list (blocks DNS rebinding) and Origin check on unsafe methods;
  * CSRF token on every POST;
  * strict Content-Security-Policy (no scripts at all), no-store caching, no cross-origin referrers;
  * uploads are validated, size-limited, written to a private temp dir, analyzed, and deleted. Nothing is persisted
    until you import it; parsed statements wait in memory (15 minutes) for that.
"""
from __future__ import annotations

import calendar
import hmac
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import webbrowser
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Response, abort, g, redirect, render_template, request, session, url_for

from .. import analytics
from .. import backup as bk
from ..bulk import import_folder
from .. import log_export
from ..config import ConfigError, NoSpendingLog, load_reconcile_rules, load_sheet_config, load_statements_folder
from ..institutions import ALL_CONFIGS, LOAD_ERRORS
from ..models import ParsedStatement
from ..money import fmt_cents
from ..paths import data_dir, ensure_private_dir
from ..paths import db_path as default_db_path
from ..reconcile import is_apple_cash, reconcile
from ..sheets import SourceError, build_source, sync_sheet
from ..store import (BUCKET_COLORS, ISSUE_STATUSES, KINDS, OWNERS, AlreadyImported, ImportRejected, Store, StoreError,
                     suggest_account)
from . import charts
from .analysis import Analysis, analyze_pdf_file

PENDING_TTL = 15 * 60
SYNC_STALE_DAYS = 7
AUTO_SYNC_HOURS = 6  # opening the overview re-syncs a Google spending log older than this
THEMES = ("system", "light", "dark")
THEME_COOKIE = "checksum_theme"  # the overview nudges you to sync the spending log after this long
PENDING_MAX = 10

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSP = ("default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
       "base-uri 'none'; frame-ancestors 'none'")


@dataclass
class Upload:
    """One analyzed upload, kept in memory only: its importable statements by part index, and what was imported."""
    analysis: Analysis
    filename: str
    stmts: dict[int, ParsedStatement]
    done: dict[int, tuple] = field(default_factory=dict)  # part -> (Account, ImportResult)


def create_app(token: str | None = None, *, max_mb: int = 25, db_path=None, source_factory=build_source,
               config_loader=load_sheet_config, secret_key: bytes | None = None,
               folder_default=load_statements_folder, rules_loader=load_reconcile_rules,
               backups: bool = False, export_session=None) -> Flask:
    """backups: back the database up automatically (at most daily, in the background) and report backup health on
    the Overview. `serve` turns it on; tests leave it off."""
    app = Flask(__name__)
    backup_lock = threading.Lock()
    backup_retry: dict[str, float] = {}  # "at": when to try again after a failure (in memory: a restart tries at once)
    export_lock, export_again = threading.Lock(), threading.Event()
    pending: dict[str, tuple] = {}  # parsed statements awaiting "Import"; memory only, never written to disk
    pending_lock = threading.Lock()
    app.config.update(
        SECRET_KEY=secret_key or secrets.token_bytes(32),  # serve passes the stored key; tests get a fresh one
        MAX_CONTENT_LENGTH=max_mb * 1024 * 1024,
        SESSION_COOKIE_NAME="checksum_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
    )
    app.config["CHECKSUM_BACKUPS"] = backups
    app.jinja_env.filters["money"] = fmt_cents
    app.jinja_env.filters["pct"] = lambda n: f"{n:,}"
    app.jinja_env.filters["flow"] = lambda c: ("+" if c > 0 else "") + fmt_cents(c)

    def backup_home() -> Path:
        return Path(db_path or default_db_path()).parent

    def backup_in_background() -> None:
        """A daily backup, started by the first request after one is due; never blocks a page."""
        from ..config import load_backup_offsite

        home = backup_home()
        if time.monotonic() < backup_retry.get("at", 0) or not bk.due(home) or not backup_lock.acquire(blocking=False):
            return
        def work():
            try:
                try:
                    offsite = load_backup_offsite()
                except Exception as e:
                    bk.record_failure(home, e)
                    raise
                bk.run(Path(db_path or default_db_path()), home, offsite)  # records its own failures
            except Exception as e:  # shown on the Overview; the app keeps working
                backup_retry["at"] = time.monotonic() + bk.RETRY_AFTER.total_seconds()
                print(f"Backup failed: {e}", file=sys.stderr)
            finally:
                backup_lock.release()
        threading.Thread(target=work, daemon=True, name="checksum-backup").start()

    def export_in_background() -> None:
        """Copy the spending log to Google Sheets ([sheet] write_log) after a change; a change made while a copy is
        running gets one more copy afterwards."""
        try:
            cfg = config_loader()
        except (ConfigError, NoSpendingLog):
            return
        if not getattr(cfg, "write_log", False):
            return
        export_again.set()
        if not export_lock.acquire(blocking=False):
            return
        def work():
            from ..log_export import export
            try:
                while export_again.is_set():
                    export_again.clear()
                    with Store(db_path or default_db_path()) as st:
                        export(st, cfg, export_session)
            except Exception as e:  # shown on the Spending log page; the app keeps working
                print(f"Copying the spending log failed: {e}", file=sys.stderr)
            finally:
                export_lock.release()
        threading.Thread(target=work, daemon=True, name="checksum-log-export").start()

    @app.after_request
    def export_after_log_change(resp):
        if (request.method == "POST" and resp.status_code == 302
                and request.endpoint in ("log_add", "log_edit", "log_bills", "log_delete", "log_bring_in", "log_link")):
            export_in_background()
        return resp

    def ago(iso: str | None) -> str:
        if not iso:
            return "never"
        secs = (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()
        for unit, n in (("day", 86400), ("hour", 3600), ("minute", 60)):
            if secs >= n:
                k = int(secs // n)
                return f"{k} {unit}{'s' if k != 1 else ''} ago"
        return "just now"

    @app.before_request
    def guard():
        host = urlsplit("//" + request.host).hostname
        if host not in ALLOWED_HOSTS:
            abort(400, "Unexpected Host header.")
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc != request.host:
                abort(403, "Cross-origin request refused.")
        if token:
            supplied = request.args.get("token")
            if supplied is not None and hmac.compare_digest(supplied, token):
                session.clear()
                session["auth"] = True
                session["csrf"] = secrets.token_urlsafe(32)
                return redirect(request.path)  # drop the token from the URL
            if not session.get("auth"):
                return Response("Forbidden: open the URL printed by `python -m checksum serve` (it contains the "
                                "access token).\n", 403, mimetype="text/plain")
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        if request.method == "POST":
            if not hmac.compare_digest(request.form.get("csrf_token", ""), session["csrf"]):
                abort(403, "Security check failed. Reload the page and try again.")


    @app.before_request
    def maybe_backup():
        if app.config.get("CHECKSUM_BACKUPS"):
            backup_in_background()

    @app.after_request
    def headers(resp):
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"  # "no-referrer" makes browsers send Origin: null on POSTs
        resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return resp

    @app.context_processor
    def inject():
        theme = request.cookies.get(THEME_COOKIE)
        # Where the theme switch returns you: this page if it can be reloaded with GET, else the overview.
        back = request.full_path.rstrip("?") if request.method == "GET" else "/"
        return {"csrf_token": session.get("csrf", ""), "max_mb": max_mb,
                "theme": theme if theme in THEMES else "system", "theme_back": back}

    @app.post("/theme")
    def set_theme():
        theme = request.form.get("theme", "")
        if theme not in THEMES:
            abort(400, "Unknown theme.")
        back = request.form.get("next", "/")
        if not back.startswith("/") or back.startswith("//") or "\\" in back:
            back = "/"  # same-site paths only: never an open redirect
        resp = redirect(back)
        resp.set_cookie(THEME_COOKIE, theme, max_age=365 * 24 * 3600, path="/", samesite="Strict", httponly=True)
        return resp

    def error_page(message: str, code: int):
        return render_template("error.html", message=message, code=code), code

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def handled(e):
        return error_page(getattr(e, "description", "Error"), e.code)

    @app.errorhandler(413)
    def too_large(_):
        return error_page(f"That file is larger than the {max_mb} MB limit.", 413)

    def run_reconcile():
        """(results by month, decisions, config error). Cheap: a few hundred rows, recomputed per request."""
        st = store()
        try:
            rules, err = rules_loader(), None
        except ConfigError as e:
            rules, err = None, str(e)
        sheet, bank, months = st.recon_inputs()
        return reconcile(sheet, bank, months, rules, st.statements_cover_until()), st.recon_decisions(), err

    def month_ranges(ms: list[str]) -> list[str]:
        """["2026-01", "2026-02", "2026-04"] -> ["2026-01 – 2026-02", "2026-04"]."""
        out, run = [], []
        for m in sorted(ms):
            if run and analytics.month_range(run[-1], m)[1:] != [m]:
                out.append(run[0] if len(run) == 1 else f"{run[0]} – {run[-1]}")
                run = []
            run.append(m)
        if run:
            out.append(run[0] if len(run) == 1 else f"{run[0]} – {run[-1]}")
        return out

    @app.get("/reconcile")
    @app.get("/anomalies")
    def reconcile_page():
        """Anomalies: what a month's statements show that your log doesn't explain. The matching underneath carries
        your categories, vendor names and notes onto the real charges; here only charges you never logged need a
        look. Amount differences and entries with no charge are listed for reference, never as things to fix."""
        results, decisions, rules_error = run_reconcile()
        months = sorted(results, reverse=True)
        try:
            config_loader()
            no_log = False
        except NoSpendingLog:
            no_log = True
        except ConfigError:
            no_log = False
        # Months with statements but no spending log: not checked, and that's fine (not tracked).
        untracked = month_ranges([m for m in store().months() if m not in results]) if not no_log else []
        month = request.args.get("month") or (months[0] if months else "")
        if months and month not in results:
            abort(404, "No spending log for that month.")
        r = results.get(month)
        unlogged, flagged, left_out, differs, no_charge = [], [], [], [], []
        if r is not None:
            for f in r.findings:
                if f.kind == "bank_only":
                    d = decisions.get(f.fingerprint)
                    (unlogged if not d else flagged if d["decision"] == "confirmed" else left_out).append((f, d))
                elif f.kind == "sheet_only":
                    no_charge.append(f.sheet)
            differs = [m for m in r.matches if m.kind == "amount_differs"]
        return render_template("reconcile.html", months=months, month=month, r=r, no_log=no_log, untracked=untracked,
                               vendor_of=lambda d: analytics.title(analytics.merchant_key(d)),
                               covered_until=store().statements_cover_until(), rules_error=rules_error,
                               unlogged=unlogged, flagged=flagged, left_out=left_out, differs=differs,
                               differs_total=sum(m.difference_cents for m in differs), no_charge=no_charge,
                               fixed_msg=request.args.get("fixed"))

    @app.post("/reconcile/decide")
    def reconcile_decide():
        f = request.form
        month, fp = f.get("month", ""), f.get("fingerprint", "")
        results, _, _ = run_reconcile()
        finding = next((x for x in (results.get(month).findings if month in results else []) if x.fingerprint == fp), None)
        decision = f.get("decision", "")
        note = f.get("note")
        if decision == "other_account":  # one-click "paid from an account that isn't imported"
            decision, note = "dismissed", note or "Paid from an account that isn't imported."
        if finding is None and decision != "reopen":
            return error_page("That finding no longer exists (the data changed since this page was loaded).", 400)
        try:
            store().decide_finding(fp, decision, month, finding.summary if finding else "", note)
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(url_for("reconcile_page", month=month) + f"#{f.get('next', '')}")

    def reconcile_back(month: str, msg: str, anchor: str = ""):
        return redirect(url_for("reconcile_page", month=month, fixed=msg) + (f"#{anchor}" if anchor else ""))

    @app.post("/reconcile/add-to-log")
    def reconcile_add_to_log():
        """Add the checked statement charges that were never logged as Checksum entries: the date and amount from the
        statement, the vendor's known spelling, and the category guessed like an empty one on the Spending log."""
        month = request.form.get("month", "")
        results, _, _ = run_reconcile()
        wanted = set(request.form.getlist("fp"))
        found = [x for x in (results.get(month).findings if month in results else [])
                 if x.kind == "bank_only" and x.fingerprint in wanted]
        st, a = store(), analysis()
        for x in found:
            b = x.bank[0]
            vendor = check_vendor(a, analytics.title(analytics.merchant_key(b.description)))[0]
            cat = guess_category(a, vendor)[0]
            st.add_log_entry(b.posted, b.amount_cents, vendor, cat)
        if found:
            export_in_background()
        n = len(found)
        return reconcile_back(month, f"Added {n} charge{'s' if n != 1 else ''} to your log" if n else "Nothing checked")

    # ---- analytics: cash flow, trends, insights ----

    def analysis():
        try:
            rules = rules_loader()
        except ConfigError:
            rules = None  # the Anomalies page reports the config error
        return store().analysis(rules)

    def month_name(m: str) -> str:
        """'2026-10' -> 'October 2026'."""
        y, mo = m.split("-")
        return f"{calendar.month_name[int(mo)]} {y}"

    def month_menu(months) -> list[tuple[str, list[str]]]:
        """Months grouped by year, newest first, for the month menus (_months.html)."""
        years: dict[str, list[str]] = {}
        for m in sorted(set(months), reverse=True):
            years.setdefault(m[:4], []).append(m)
        return list(years.items())

    def month_label(m: str, months: list[str]) -> str:
        y, mo = m.split("-")
        multi_year = len({x[:4] for x in months}) > 1
        return calendar.month_abbr[int(mo)] + (f" '{y[2:]}" if multi_year else "")

    def safe_back(value: str | None, default: str) -> str:
        v = value or default
        return v if v.startswith("/") and not v.startswith("//") and "\\" not in v else default

    @app.get("/cashflow")
    def cashflow():
        """One month (?month=YYYY-MM, the default view), one year (?view=year&year=YYYY) or a range of months
        (?view=range&span=12|24|all, or span=custom&from=YYYY-MM&to=YYYY-MM), all laid out the same way."""
        a = analysis()
        if not a.months:
            return render_template("cashflow.html", empty=True)
        years = sorted({m[:4] for m in a.months}, reverse=True)
        args = request.args
        view = args.get("view") if args.get("view") in ("year", "range") else "month"
        span = None
        if view == "range":
            span = args.get("span") or ("custom" if args.get("from") else "12")
            if span == "custom":
                lo, hi = args.get("from") or a.months[0], args.get("to") or a.months[-1]
                if lo not in a.flows or hi not in a.flows:
                    abort(404, "No data for that range.")
                lo, hi = min(lo, hi), max(lo, hi)
                ms = [m for m in a.months if lo <= m <= hi]
                place = {"view": "range", "span": "custom", "from": lo, "to": hi}
            elif span == "all":
                ms = list(a.months)
                place = dict(view="range", span="all")
            elif span.isdigit() and int(span) > 0:
                ms = a.months[-int(span):]
                place = dict(view="range", span=span)
            else:
                abort(404, "Unknown range.")
            month, year = None, ms[-1][:4]
            prev = nxt = None
            heading = f"{month_name(ms[0])} to {month_name(ms[-1])}"
            switch = dict(month=dict(month=ms[-1]), year=dict(view="year", year=year), range=place)
        elif view == "year":
            year = args.get("year") or (args.get("month") or "")[:4] or years[0]
            if year not in years:
                abort(404, "No data for that year.")
            ms = [m for m in a.months if m[:4] == year]
            month = None
            place = dict(view="year", year=year)
            i = years.index(year)
            prev = dict(view="year", year=years[i + 1]) if i + 1 < len(years) else None
            nxt = dict(view="year", year=years[i - 1]) if i > 0 else None
            switch = dict(month=dict(month=ms[-1]), year=place, range=dict(view="range", span="12"))
            heading = year
        else:
            month = args.get("month") or a.months[-1]
            if month not in a.flows:
                abort(404, "No data for that month.")
            ms = [month]
            year = month[:4]
            place = dict(month=month)
            i = a.months.index(month)
            prev = dict(month=a.months[i - 1]) if i > 0 else None
            nxt = dict(month=a.months[i + 1]) if i + 1 < len(a.months) else None
            switch = dict(month=place, year=dict(view="year", year=year), range=dict(view="range", span="12"))
            heading = month_name(month)
        fl = [a.flows[m] for m in ms]
        n = len(ms)
        tot = dict(income=sum(f.income for f in fl), spending=sum(f.spending for f in fl),
                   to_savings=sum(f.to_savings for f in fl), net=sum(f.net for f in fl))
        tot["everyday"] = tot["net"] - tot["to_savings"]
        spent, income = Counter(), Counter()
        for f in fl:
            spent.update(f.by_category)
            income.update(f.income_by)
        items, in_items = charge_items(a, ms)
        cats = []
        for c, v in sorted(spent.items(), key=lambda kv: -kv[1]):
            if not v:
                continue
            row = dict(name=c, total=v, items=items.get(c, []), slug=category_slug(c),
                       share=round(v * 100 / tot["spending"], 1) if tot["spending"] > 0 else 0,
                       meter=charts.meter(max(v, 0), max(tot["spending"], 1),
                                          css="s-out" if c != analytics.UNCATEGORIZED else "s-muted",
                                          label=f"{c}: {charts.money(v)}"))
            if view == "month":
                row["typical"] = a.typical(c, month)[0]
                ly = f"{int(month[:4]) - 1}{month[4:]}"  # the same month last year
                row["last_year"] = a.flows[ly].by_category.get(c, 0) if ly in a.flows else None
            else:
                row.update(per_month=v // n, months=sum(1 for f in fl if f.by_category.get(c)))
            cats.append(row)
        money_in = [dict(name=c, total=v, items=in_items.get(c, []), slug=category_slug(c),
                         share=round(v * 100 / tot["income"], 1) if tot["income"] > 0 else 0,
                         meter=charts.meter(max(v, 0), max(tot["income"], 1), css="s-in", label=f"{c}: {charts.money(v)}"))
                    for c, v in income.most_common() if v]
        # The chart: a year's months, the 12 months up to the chosen one (highlighted), or a range grouped by month,
        # quarter or year (by month up to 24 months, else by year, unless you choose).
        if view == "year":
            shown, hl = ms, None
        elif view == "month":
            shown = a.months[max(0, i - 11):i + 1]
            hl = len(shown) - 1
        else:
            shown, hl = ms, None
        grain = "month"
        if view == "range":
            grain = args.get("by") if args.get("by") in ("month", "quarter", "year") else ("month" if n <= 24 else "year")
        periods = group_months(shown, grain)
        def agg(months, attr):
            return sum(getattr(a.flows[m], attr) for m in months)
        labels = [p["label"] + (" (log)" if all(a.flows[m].provisional for m in p["months"]) else "") for p in periods]
        rolling = None
        if grain == "month":  # average monthly spending over the 12 months up to each one, once there are 12
            idx = {m: k for k, m in enumerate(a.months)}
            rolling = [sum(a.flows[x].spending for x in a.months[idx[m] - 11:idx[m] + 1]) // 12 if idx[m] >= 11 else None
                       for m in shown]
            if not any(v is not None for v in rolling) or view != "range":
                rolling = None
        chart = charts.bars(labels, [("Money in", "s-in", [agg(p["months"], "income") for p in periods]),
                                     ("Spending", "s-out", [agg(p["months"], "spending") for p in periods]),
                                     ("Into savings", "s-save", [agg(p["months"], "to_savings") for p in periods])],
                            line=("Saved", "s-net", [agg(p["months"], "net") for p in periods]),
                            lines=[("Spending, 12-month average", "s-avg", rolling)] if rolling else None,
                            marks={k for k, p in enumerate(periods) if any(a.flows[m].partial for m in p["months"])},
                            highlight=hl,
                            title=f"Money in, spending and saved by {grain}{', ' + year if view == 'year' else ''}")
        period_rows = [dict(p, income=agg(p["months"], "income"), spending=agg(p["months"], "spending"),
                            net=agg(p["months"], "net"), to_savings=agg(p["months"], "to_savings"),
                            provisional=any(a.flows[m].provisional for m in p["months"]),
                            partial=any(a.flows[m].partial for m in p["months"]))
                       for p in periods]
        compare_months = ([m for m in a.months if m[:4] == str(int(year) - 1)] + ms) if view == "year" else ms
        by_year = (year_compare(a, compare_months, same_accounts=args.get("same") == "1")
                   if view == "year" or (view == "range" and n > 12) else None)
        # Buckets: each category's bucket (by normalized label), its color, and the spending split between them.
        from ..categories import label_key

        bks = {b["id"]: b for b in store().buckets()}
        assigned = store().category_buckets()
        def bucket_of(category):
            return bks.get(assigned.get(label_key(category or "")))
        split = Counter()
        for c in cats:
            b = bucket_of(c["name"])
            split[b["id"] if b else None] += c["total"]
        bucket_split = [dict(bucket=bks[k] if k else None, total=v,
                             share=round(v * 100 / tot["spending"]) if tot["spending"] > 0 else 0)
                        for k, v in sorted(split.items(), key=lambda kv: (kv[0] is None, -kv[1])) if v]
        ctx_buckets = dict(bucket_of=bucket_of, bucket_split=bucket_split, any_buckets=bool(assigned),
                           bucket_bar=charts.stack([(x["total"], f"bk-{x['bucket']['color']}" if x["bucket"] else "bk-none",
                                                     f"{x['bucket']['name'] if x['bucket'] else 'No bucket'}: {charts.money(x['total'])}")
                                                    for x in bucket_split], label="Spending by bucket"))
        ctx = dict(empty=False, a=a, view=view, span=span, grain=grain, period_rows=period_rows, by_year=by_year,
                   rolling=bool(rolling), same=args.get("same") == "1", year=year, years=years, month=month, ms=ms, n=n, tot=tot, place=place,
                   prev=prev, nxt=nxt, switch=switch, heading=heading, cats=cats, money_in=money_in, chart=chart,
                   shown=shown, saved_rate=round(tot["net"] * 100 / tot["income"], 1) if tot["income"] > 0 else None,
                   provisional=[month_name(m) for m in ms if a.flows[m].provisional],
                   partial=[month_name(m) for m in ms if a.flows[m].partial],
                   uncategorized_total=spent.get(analytics.UNCATEGORIZED, 0),
                   coverage=round(sum(f.categorized for f in fl) * 100 / tot["spending"]) if tot["spending"] > 0 else 100,
                   any_partial=any(a.flows[m].partial for m in shown), categories=category_choices(a),
                   opened=args.get("open"), merchants=merchant_counts(a), sources=SOURCES, title=analytics.title,
                   month_name=month_name, month_options=month_menu(a.months))
        ctx.update(ctx_buckets)
        check = analytics.balance_check(a, ms)
        ctx.update(check=check, check_left_out=[month_name(m) for m in ms if a.flows[m].provisional] if check else [],
                   check_items=[dict(txn=t, date=t.posted, amount=t.amount_cents) for t in check.outside_txns] if check else [])
        if view == "month":
            f = a.flows[month]
            month_txns = [t for t in a.txns if t.month == month and t.flow in ("spending", "refund")]
            recent = set(a.months[-3:])
            unc = Counter()
            for t in a.txns:
                if t.flow == "spending" and t.category == analytics.UNCATEGORIZED and t.month in recent:
                    unc[t.merchant] -= t.amount_cents
            # Balances over time: carry each account's last closing balance forward.
            bank_accts = [x for x, k in a.account_kinds.items() if k == "bank"]
            card_accts = [x for x, k in a.account_kinds.items() if k == "card"]
            def at(acct, m):
                known = [mm for mm in a.balances.get(acct, {}) if mm <= m]
                return a.balances[acct][max(known)] if known else None
            cash = [sum(v for v in (at(x, m) for x in bank_accts) if v is not None) for m in shown]
            owed = [sum(v for v in (at(x, m) for x in card_accts) if v is not None) for m in shown]
            ctx.update(f=f, largest=sorted(month_txns, key=lambda t: t.amount_cents)[:8],
                       uncategorized=unc.most_common(12),
                       log_rows=sorted((r for r in a.provisional_rows.get(month, []) if r.amount_cents < 0),
                                       key=lambda r: r.amount_cents)[:8] if f.provisional else [],
                       log_count=len(a.provisional_rows.get(month, [])),
                       balance_chart=charts.lines(labels, [("Cash in bank accounts", "s-in", cash),
                                                           ("Owed on cards", "s-out", owed),
                                                           ("Cash minus card balances", "s-net", [c - o for c, o in zip(cash, owed)])],
                                                  title="Balances at each statement's close"))
        return render_template("cashflow.html", **ctx)

    @app.get("/year")
    def year_page():
        """The year view moved into Cash flow; old links (and their open category) still work."""
        q = {k: v for k, v in request.args.items() if k in ("year", "open")}
        return redirect(url_for("cashflow", view="year", **q), code=301)

    def category_choices(a) -> list[str]:
        names = {c for c in a.categories + a.categorizer.categories()
                 if c != analytics.UNCATEGORIZED and not analytics.not_spending(c)}
        return sorted(names, key=str.lower) + ["Not spending"]


    @app.get("/categories")
    def categories_page():
        a = analysis()
        cz = a.categorizer
        recent = set(a.months[-12:])
        counted = [t for t in a.txns if t.flow in ("spending", "refund")]
        totals, counts = Counter(), Counter()
        for t in counted:
            if t.month in recent:
                totals[t.category] -= t.amount_cents
                counts[t.category] += 1
        spellings: dict[str, list[str]] = {}
        for label, n in sorted(cz.labels.items(), key=lambda kv: -kv[1]):
            spellings.setdefault(cz.canonical(label), []).append(label)
        names = [c for c in sorted(set(totals) | set(spellings), key=lambda c: (-totals.get(c, 0), c.lower()))
                 if c != analytics.UNCATEGORIZED and not analytics.not_spending(c)]
        rows = [dict(name=c, spent=totals[c], n=counts[c], also=[x for x in spellings.get(c, []) if x != c])
                for c in names if counts.get(c)]
        idle = sorted((c for c in names if not counts.get(c)), key=str.lower)  # income labels, or unused lately
        suggestions = [dict(x, spent=totals.get(x["label"], 0), charges=counts.get(x["label"], 0))
                       for x in cz.suggestions()]
        unc = sorted((t for t in counted if t.flow == "spending" and t.category == analytics.UNCATEGORIZED),
                     key=lambda t: t.amount_cents)
        by_merchant = Counter()
        for t in unc:
            by_merchant[t.merchant] += 1
        ruled = sorted((t for t in counted if t.category_source == "rule"), key=lambda t: t.amount_cents)
        yours = sorted((t for t in a.txns if t.category_source == "txn"), key=lambda t: t.posted, reverse=True)
        from ..categories import label_key

        bks = store().buckets()
        assigned = store().category_buckets()
        bucket_totals, bucket_counts = Counter(), Counter()
        # Every category, for the per-bucket multi-select (a category is in one bucket at most).
        choices = []
        for name in sorted([r["name"] for r in rows] + idle, key=str.lower):
            choices.append(dict(name=name, bucket=assigned.get(label_key(name))))
        members: dict[int, list[str]] = {}
        for ch in choices:
            if ch["bucket"]:
                members.setdefault(ch["bucket"], []).append(ch["name"])
        for r in rows:
            r["bucket"] = assigned.get(label_key(r["name"]))
            bucket_totals[r["bucket"]] += r["spent"]
            bucket_counts[r["bucket"]] += 1
        return render_template("categories.html", rows=rows, idle=idle, suggestions=suggestions, merges=store().category_merges(),
                               buckets=bks, bucket_totals=bucket_totals, bucket_counts=bucket_counts, colors=BUCKET_COLORS,
                               choices=choices, members=members, bucket_names={b["id"]: b["name"] for b in bks},
                               choose=request.args.get("choose", type=int), tick_free=request.args.get("tick") == "free",
                               merchant_merges=store().merchant_merges(), title=analytics.title,
                               unc=unc[:25], unc_total=-sum(t.amount_cents for t in unc), unc_count=len(unc),
                               repeat_merchants=by_merchant, ruled=ruled, ruled_total=-sum(t.amount_cents for t in ruled),
                               yours=yours, categories=category_choices(a), months=len(recent),
                               other_sides=analytics.other_sides(a),
                               **vendor_review())

    @app.post("/categories/buckets")
    def category_buckets_save():
        """The bucket chosen for each category in the Your categories table ("" = no bucket)."""
        st = store()
        try:
            for key, value in request.form.items():
                if key.startswith("b:"):
                    st.set_category_bucket(key[2:], int(value) if value else None)
        except (ValueError, StoreError) as e:
            return error_page(str(e) if isinstance(e, StoreError) else "Unknown bucket.", 400)
        return redirect(url_for("categories_page") + "#buckets")

    @app.post("/buckets/<int:bucket_id>/categories")
    def bucket_categories(bucket_id: int):
        """The checked categories go into this bucket (out of any other); unchecked ones that were in it leave it."""
        from ..categories import label_key

        st = store()
        if bucket_id not in {b["id"] for b in st.buckets()}:
            abort(404, "Unknown bucket.")
        ticked = {label_key(c) for c in request.form.getlist("cat")}
        assigned = st.category_buckets()
        try:
            for name in request.form.getlist("all"):
                key = label_key(name)
                if key in ticked:
                    if assigned.get(key) != bucket_id:
                        st.set_category_bucket(name, bucket_id)
                elif assigned.get(key) == bucket_id:
                    st.set_category_bucket(name, None)
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(url_for("categories_page") + "#buckets")

    @app.post("/buckets/add")
    def bucket_add():
        try:
            store().add_bucket(request.form.get("name", ""), request.form.get("color", ""))
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(url_for("categories_page") + "#buckets")

    @app.post("/buckets/<int:bucket_id>/edit")
    def bucket_edit(bucket_id: int):
        try:
            if request.form.get("action") == "delete":
                store().delete_bucket(bucket_id)
            else:
                store().update_bucket(bucket_id, name=request.form.get("name", ""), color=request.form.get("color", ""))
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(url_for("categories_page") + "#buckets")

    def vendor_review() -> dict:
        """Vendors to review (likely duplicates), your vendor decisions, and the names to merge into."""
        from .. import vendors
        from ..categories import label_key

        st = store()
        decisions = st.vendor_merges()
        counts = st.vendor_counts()
        found = vendors.suggestions(counts, st.vendor_namer(), {r["vendor_key"] for r in decisions})
        name = st.vendor_namer()
        choices = sorted({name(v) for v in counts}, key=str.lower)
        return dict(vendor_suggestions=found, vendor_merges=decisions, vendor_choices=choices)

    @app.post("/vendors/merge")
    def vendor_merge():
        f = request.form
        action = f.get("action")
        if action not in ("merge", "keep", "undo"):
            abort(400, "Unknown action.")
        try:
            if action == "merge" and not (f.get("target") or "").strip():
                raise StoreError("Choose the vendor to merge it into.")
            store().set_vendor_merge(f.get("vendor", ""), f.get("target") if action == "merge" else None,
                                     keep=action == "keep")
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(url_for("categories_page") + ("#vendors" if action != "undo" else "#vendor-decisions"))

    @app.post("/categories/merge")
    def category_merge():
        f = request.form
        action = f.get("action")
        if action not in ("merge", "keep", "undo"):
            abort(400, "Unknown action.")
        try:
            if action == "merge" and not (f.get("target") or "").strip():
                raise StoreError("Choose the category to merge it into.")
            store().set_category_merge(f.get("label", ""), f.get("target") if action == "merge" else None,
                                       keep=action == "keep")
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(safe_back(f.get("next"), url_for("categories_page")))

    @app.post("/transactions/category")
    def txn_category():
        try:
            txn_id = int(request.form.get("txn", ""))
        except ValueError:
            abort(400, "Unknown transaction.")
        category = request.form.get("category", "")
        try:
            store().set_txn_category(txn_id, category)
        except StoreError as e:
            return error_page(str(e), 400)
        if analytics.not_spending(category):  # one side of an Apple Cash transfer: show what looks like the other
            if any(t.id == txn_id for t, _ in analytics.other_sides(analysis())):
                return redirect(url_for("categories_page") + "#transfers")
        return redirect(safe_back(request.form.get("next"), url_for("categories_page")))

    @app.post("/merchants/category")
    def merchant_category():
        try:
            store().set_merchant_category(request.form.get("merchant", ""), request.form.get("category", ""))
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(safe_back(request.form.get("next"), url_for("cashflow")))

    @app.post("/merchants/merge")
    def merchant_merge():
        f = request.form
        try:
            merge_id = int(f.get("id", ""))
        except ValueError:
            abort(400, "Unknown merge.")
        if f.get("action") not in ("keep", "switch"):
            abort(400, "Unknown action.")
        try:
            store().resolve_merchant_merge(merge_id, f.get("action") == "switch")
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(url_for("categories_page") + "#merged")

    @app.post("/recurring/name")
    def recurring_name():
        f = request.form
        try:
            anchor = int(f["anchor"]) if f.get("anchor") else None
        except ValueError:
            abort(400, "Unknown amount.")
        try:
            store().set_recurring_name(f.get("merchant", ""), anchor, f.get("name", ""))
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(safe_back(f.get("next"), url_for("trends") + "#recurring"))

    @app.get("/trends")
    def trends():
        a = analysis()
        if not a.months:
            return render_template("trends.html", empty=True)
        window = request.args.get("window", "6")
        if window not in ("6", "12", "24", "all"):
            abort(404, "Unknown window.")
        shown = a.months if window == "all" else a.months[-int(window):]
        current = shown[-1]
        ly = f"{int(current[:4]) - 1}{current[4:]}"  # the same month last year
        rows = []
        for cat in a.categories:
            vals = [a.flows[m].by_category.get(cat, 0) for m in shown]
            typical, n = a.typical(cat, current)
            this = vals[-1]
            change = None if not typical else round((this - typical) * 100 / typical)
            # Nothing to compare with: usually nothing in this category (new spending, worth a look) or no history.
            status = None
            if this > 0 and typical == 0:
                status = "new" if this >= UNUSUAL_MIN else "new-small"
            elif this > 0 and typical is None:
                status = "no-history"
            rows.append(dict(name=cat, vals=vals, this=this, typical=typical, n=n, change=change, status=status,
                             year=current[:4], slug=category_slug(cat),
                             last_year=a.flows[ly].by_category.get(cat, 0) if ly in a.flows else None,
                             spark=charts.spark(vals, width=120 if len(shown) <= 12 else 220, css="s-out" if (change and change > 20) or status == "new" else "s-accent",
                                                label=f"{cat}: " + ", ".join(f"{month_label(m, shown)} {charts.money(v)}" for m, v in zip(shown, vals)))))
        rows.sort(key=lambda r: -max(r["this"], r["typical"] or 0))
        last3 = set(a.months[-3:])
        merch = Counter()
        for t in a.txns:
            if t.flow == "spending" and t.month in last3:
                merch[t.merchant] -= t.amount_cents
        top_merchants = []
        for m, total in merch.most_common(12):
            by_month = Counter()
            for t in a.txns:
                if t.merchant == m and t.flow == "spending":
                    by_month[t.month] -= t.amount_cents
            vals = [by_month.get(mm, 0) for mm in shown]
            top_merchants.append(dict(name=analytics.title(m), total=total,
                                      spark=charts.spark(vals, width=120 if len(shown) <= 12 else 220, label=analytics.title(m))))
        recent = shown[-12:]  # the coverage pills: the last 12 months at most
        coverage = [(month_label(m, recent), round(a.flows[m].coverage * 100), a.flows[m].provisional) for m in recent]
        return render_template("trends.html", empty=False, a=a, rows=rows, shown=shown, current=current, window=window,
                               has_last_year=ly in a.flows,
                               labels=[month_label(m, shown) + (" (log)" if a.flows[m].provisional else "") for m in shown],
                               top_merchants=top_merchants, provisional=a.flows[current].provisional,
                               coverage=coverage, recurring=a.recurring, title=analytics.title, as_of=a.as_of,
                               logged={f"{t['year']:04d}-{t['month']:02d}" for t in store().sheet_tabs()},
                               baseline_ok=analytics.COVERAGE_FOR_BASELINE, unusual_min=UNUSUAL_MIN)

    @app.get("/insights")
    def insights_page():
        a = analysis()
        found = analytics.insights(a)
        decisions = store().insight_decisions()
        active = [i for i in found if i.fingerprint not in decisions]
        hidden = [(i, decisions[i.fingerprint]) for i in found if i.fingerprint in decisions]
        # What-if: cut a category by a percentage, based on its average over the last 3 months.
        cats = [c for c in a.categories if c != analytics.UNCATEGORIZED]
        whatif = None
        cat = request.args.get("cat")
        if cat:
            try:
                pct = max(1, min(100, int(request.args.get("pct", "20"))))
            except ValueError:
                abort(400, "Percent must be a number.")
            if cat not in cats:
                abort(400, "Unknown category.")
            recent = a.months[-3:]
            avg = sum(a.flows[m].by_category.get(cat, 0) for m in recent) // max(1, len(recent))
            whatif = dict(cat=cat, pct=pct, avg=avg, monthly=avg * pct // 100, yearly=avg * pct // 100 * 12, months=len(recent))
        return render_template("insights.html", a=a, active=active, hidden=hidden, cats=cats, whatif=whatif,
                               total=sum(i.annual_cents for i in active), title=analytics.title)

    @app.post("/insights/decide")
    def insight_decide():
        fp, decision = request.form.get("fingerprint", ""), request.form.get("decision", "")
        found = {i.fingerprint: i for i in analytics.insights(analysis())}
        if fp not in found and decision != "reopen":
            return error_page("That idea no longer applies (the data changed since this page was loaded).", 400)
        try:
            store().decide_insight(fp, decision, found[fp].title if fp in found else "")
        except StoreError as e:
            return error_page(str(e), 400)
        return redirect(url_for("insights_page") + (f"#{request.form['next']}" if request.form.get("next") else ""))

    @app.get("/")
    def overview():
        st = store()
        no_log = False
        try:
            sheet_cfg, sheet_error = config_loader(), None
        except NoSpendingLog:
            sheet_cfg, sheet_error, no_log = None, None, True  # optional: not an error
        except ConfigError as e:
            sheet_cfg, sheet_error = None, str(e)
        # Automatic pull: a Google spending log is re-synced when it's stale. A failure is recorded as a sync (so it
        # isn't retried on every page load) and shows under "Needs attention".
        auto_synced = None
        if sheet_cfg is not None and sheet_cfg.source == "google":
            prev = st.last_sync()
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(prev["finished_at"])) if prev else None
            if age is None or age.total_seconds() >= AUTO_SYNC_HOURS * 3600:
                try:
                    auto_synced = sync_sheet(source_factory(sheet_cfg), st, sheet_cfg)
                except SourceError:
                    pass  # recorded by sync_sheet; reported below as a failed sync
        accounts, stats = st.accounts(), st.account_stats()
        # Spreadsheet-row problems only matter until a month's statements are in: after that the statements decide.
        tabs, last, counts = st.sheet_tabs(), st.last_sync(), st.issue_counts(after=st.statements_cover_until())

        attention = []  # (level, text, link, link text): what's waiting on you, most important first
        results, decisions, _ = run_reconcile()
        recon_open = 0
        for month in sorted(results, reverse=True):
            n = sum(f.kind == "bank_only" and f.fingerprint not in decisions for f in results[month].findings)
            recon_open += n
            if n:
                attention.append(("warn", f"{month}: {n} charge{'s' if n != 1 else ''} in your statements you didn't log.",
                                  url_for("reconcile_page", month=month), "Anomalies"))
        if counts["open"]:
            attention.append(("warn", f"{counts['open']} spending-log row(s) to review.", url_for("sheet_issues"), "Review"))
        if st.analysis_ready():
            a = analysis()
            ideas = [i for i in analytics.insights(a) if i.fingerprint not in st.insight_decisions()]
            saving = sum(i.annual_cents for i in ideas)
            if ideas:
                attention.append(("info", f"{len(ideas)} idea(s) for spending less" +
                                  (f", worth about {charts.money(saving)} a year." if saving else "."),
                                  url_for("insights_page"), "Insights"))
            sides = analytics.other_sides(a)
            if sides:
                attention.append(("info", f"{len(sides)} Apple Cash line(s) that look like the other side of a transfer you "
                                          "labelled.", url_for("categories_page") + "#transfers", "Review"))
            labels = a.categorizer.suggestions()
            if labels:
                attention.append(("info", f"{len(labels)} category label(s) that may be duplicates or one-offs.",
                                  url_for("categories_page") + "#review", "Categories"))
        backup_state = None
        if app.config.get("CHECKSUM_BACKUPS"):
            from ..config import load_backup_offsite

            offsite = load_backup_offsite()
            for level, text in bk.health(backup_home(), offsite):
                attention.append((level, text, url_for("overview") + "#backups", "Backups"))
            backup_state = dict(bk.read_status(backup_home()), offsite_folder=str(offsite) if offsite else None)
        if counts["confirmed"]:
            attention.append(("warn", f"{counts['confirmed']} spending-log row(s) you marked as needing a fix in the sheet.",
                              url_for("sheet_issues", status="confirmed"), "See them"))
        for c in st.continuity_problems():
            a = c["account"]
            if c["kind"] == "gap":
                text = f"{a.name}: no statement covers {c['start']} to {c['end']}; one may be missing."
            else:
                text = (f"{a.name}: the {c['start']} closing balance ({fmt_cents(c['closing'])}) doesn't match the next "
                        f"opening balance ({fmt_cents(c['opening'])}).")
            attention.append(("warn", text, url_for("account_detail", account_id=a.id), "Account"))
        for a in accounts:
            if not stats[a.id]["statements"]:
                attention.append(("info", f"No statements imported for {a.name} yet.", url_for("import_folder_page"),
                                  "Import"))
        if sheet_cfg is not None:
            if last is None:
                attention.append(("info", "The spending log has never been synced.", url_for("sheet"), "Sync"))
            elif not last["ok"]:
                why = json.loads(last["summary"]).get("error", "") if last["summary"] else ""
                attention.append(("bad", "The last spending-log sync failed" + (f": {why}" if why else "."), url_for("sheet"),
                                  "Details"))
            else:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(last["finished_at"])).days
                if age >= SYNC_STALE_DAYS:
                    attention.append(("info", f"The spending log was last synced {age} days ago.", url_for("sheet"), "Sync"))

        steps = [  # getting started: shown until each is done (the spending log is optional)
            ("Import your statements", any(s["statements"] for s in stats.values()), url_for("import_folder_page")),
        ]
        if not no_log:
            steps += [("Set up the spending log (config.toml)", sheet_error is None, url_for("sheet")),
                      ("Sync the spending log", bool(tabs), url_for("sheet"))]
        months = st.months()
        tiles = dict(accounts=len(accounts), statements=sum(s["statements"] for s in stats.values()),
                     entries=sum(t["entries"] for t in tabs), review=recon_open + counts["open"])
        return render_template("overview.html", attention=attention, steps=steps, tiles=tiles, auto_synced=auto_synced,
                               backup_state=backup_state, ago=ago,
                               setup_done=all(done for _, done, _ in steps), latest=st.latest_statements(),
                               month=months[0] if months else None, last=last, tabs=tabs, sheet_error=sheet_error,
                               no_log=no_log,
                               sheet_ok=sheet_cfg is not None)

    @app.get("/check")
    def index():  # the old start page: checking one statement now lives on the Import page
        return redirect(url_for("import_folder_page") + "#single")

    def store() -> Store:
        if "store" not in g:
            g.store = Store(db_path or default_db_path())
        return g.store

    @app.teardown_appcontext
    def close_store(_exc):
        st = g.pop("store", None)
        if st is not None:
            st.close()

    def stash(upload: "Upload") -> str:
        now = time.time()
        with pending_lock:
            for k in [k for k, v in pending.items() if v[0] < now]:
                del pending[k]
            while len(pending) >= PENDING_MAX:
                del pending[min(pending, key=lambda k: pending[k][0])]
            pid = secrets.token_urlsafe(16)
            pending[pid] = (now + PENDING_TTL, upload)
            return pid

    def lookup(pid: str) -> "Upload | None":
        with pending_lock:
            item = pending.get(pid)
            return item[1] if item and item[0] >= time.time() else None

    def show_result(upload: "Upload", pid: str | None):
        accts = store().accounts() if pid else []
        by_kind = {k: [a for a in accts if a.kind == k] for k in KINDS}
        defaults = {i: suggest_account(accts, p.statement) for i, p in enumerate(upload.analysis.parts)}
        return render_template("result.html", a=upload.analysis, filename=upload.filename, pending_id=pid,
                               importable=upload.stmts, done=upload.done, accounts_by_kind=by_kind, defaults=defaults)

    @app.post("/import")
    def import_statement():
        f = request.files.get("statement")
        if f is None or not f.filename:
            return error_page("Choose a PDF file first.", 400)
        if b"%PDF-" not in f.stream.read(1024):
            return error_page("That file doesn't look like a PDF.", 400)
        f.stream.seek(0)
        with tempfile.TemporaryDirectory(prefix="checksum_") as d:  # private (0700) and always removed
            path = Path(d) / "upload.pdf"
            f.save(path)
            analysis = analyze_pdf_file(path)
        filename = os.path.basename(f.filename)[:120]
        ok = {i: p.statement for i, p in enumerate(analysis.parts)
              if analysis.status in ("ok", "mixed") and p.report.ok}
        upload = Upload(analysis, filename, ok)
        return show_result(upload, stash(upload) if ok else None)

    @app.route("/import-folder", methods=["GET", "POST"])
    def import_folder_page():
        f = request.form
        folder = (f.get("folder") or "").strip()
        if not folder:
            default = folder_default()
            folder = str(default) if default else ""
        owner = f.get("owner", "me") if f.get("owner") in OWNERS else "me"
        create = f.get("create") == "1" if request.method == "POST" else True
        ctx = dict(folder=folder, owner=owner, create=create, owners=OWNERS, results=None, error=None, applied=False)
        if request.method == "POST":
            action = f.get("action", "preview")
            try:
                ctx["results"] = import_folder(store(), Path(folder), create_owner=owner if create else None,
                                               dry_run=action != "import")
                ctx["applied"] = action == "import"
            except StoreError as e:
                ctx["error"] = str(e)
            if ctx["results"] is not None:
                order = ("imported", "would import", "would replace", "already imported", "rejected", "no account",
                         "unreadable")
                ctx["counts"] = [(s, n) for s in order if (n := sum(r.status == s for r in ctx["results"]))]
                ctx["pending"] = sum(r.status == "would import" for r in ctx["results"])
        return render_template("import_folder.html", configs=ALL_CONFIGS, load_errors=LOAD_ERRORS, **ctx), \
            (400 if ctx["error"] else 200)

    @app.get("/import/<pid>")
    def import_view(pid: str):
        upload = lookup(pid)
        if upload is None:
            return error_page("That analysis has expired (it is only kept in memory for 15 minutes). "
                              "Upload the statement again.", 400)
        return show_result(upload, pid)

    @app.post("/import/confirm")
    def import_confirm():
        pid = request.form.get("pending_id", "")
        upload = lookup(pid)
        if upload is None:
            return error_page("That analysis has expired (it is only kept in memory for 15 minutes). "
                              "Upload the statement again.", 400)
        try:
            part = int(request.form.get("part", "0"))
            account_id = int(request.form.get("account_id", ""))
        except ValueError:
            return error_page("Choose an account first.", 400)
        stmt = upload.stmts.get(part)
        if stmt is None:
            return error_page("That statement has already been imported or cannot be imported.", 400)
        replace = request.form.get("replace") == "1"
        common = dict(filename=upload.filename, pending_id=pid, part=part, more=len(upload.stmts) > 1)
        try:
            result = store().import_statement(account_id, stmt, replace=replace)
        except AlreadyImported as e:
            return render_template("import_done.html", error=str(e), can_replace=True, account_id=account_id,
                                   **common), 409
        except (ImportRejected, StoreError) as e:
            return render_template("import_done.html", error=str(e), **common), 400
        account = store().account(account_id)
        with pending_lock:
            upload.stmts.pop(part, None)
            upload.done[part] = (account, result)
            if not upload.stmts:
                pending.pop(pid, None)
        common["more"] = bool(upload.stmts)
        return render_template("import_done.html", result=result, stmt=stmt, account=account, **common)

    def known_institutions() -> list[str]:
        return sorted({c.institution for c in ALL_CONFIGS})

    @app.route("/accounts", methods=["GET", "POST"])
    def accounts():
        error = None
        if request.method == "POST":
            try:
                last4 = request.form.get("last4", "").strip() or None
                store().create_account(request.form.get("name", ""), request.form.get("institution", "").strip() or "Unknown",
                                       request.form.get("kind", ""), request.form.get("owner", ""), last4)
                return redirect(request.path)
            except StoreError as e:
                error = str(e)
        st = store()
        return render_template("accounts.html", accounts=st.accounts(), stats=st.account_stats(), error=error,
                               kinds=KINDS, owners=OWNERS, institutions=known_institutions()), (400 if error else 200)

    @app.get("/accounts/<int:account_id>")
    def account_detail(account_id: int, error: str | None = None, saved: bool = False):
        acct = store().account(account_id)
        if acct is None:
            abort(404, "No such account.")
        return render_template("account.html", account=acct, statements=store().statements(account_id),
                               kinds=KINDS, owners=OWNERS, institutions=known_institutions(), error=error,
                               saved=saved or request.args.get("saved") == "1"), (400 if error else 200)

    @app.post("/accounts/<int:account_id>/edit")
    def account_edit(account_id: int):
        if store().account(account_id) is None:
            abort(404, "No such account.")
        f = request.form
        try:
            store().update_account(account_id, name=f.get("name", ""), institution=f.get("institution", ""),
                                   kind=f.get("kind", ""), owner=f.get("owner", ""),
                                   last4=f.get("last4", "").strip() or None,
                                   **({"savings": f["savings"] == "1"} if f.get("savings") in ("0", "1") else {}))
        except StoreError as e:
            return account_detail(account_id, error=str(e))
        return redirect(f"/accounts/{account_id}?saved=1")

    @app.get("/review")
    def review():
        st = store()
        months = st.months()
        month = request.args.get("month") or (months[0] if months else "")
        m = re.fullmatch(r"(\d{4})-(\d{2})", month)
        if month and not (m and 1 <= int(m.group(2)) <= 12):
            abort(400, "Month must look like 2026-07.")
        try:
            account_id = int(request.args["account"]) if request.args.get("account") else None
        except ValueError:
            abort(400, "Unknown account.")
        search = request.args.get("q", "").strip()[:100]
        statements, txns = [], []
        if m:
            y, mo = int(m.group(1)), int(m.group(2))
            first, last = date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1])
            statements = [s for s in st.month_statements(first, last) if account_id in (None, s["account_id"])]
            txns = st.month_transactions(first, last, account_id, search or None)
        return render_template("review.html", months=months, month=month, accounts=st.accounts(), account_id=account_id,
                               search=search, statements=statements, txns=txns,
                               money_in=sum(t["amount_cents"] for t in txns if t["amount_cents"] > 0),
                               money_out=-sum(t["amount_cents"] for t in txns if t["amount_cents"] < 0))

    @app.get("/statements/<int:statement_id>")
    def statement_detail(statement_id: int):
        st = store()
        row = st.statement(statement_id)
        if row is None:
            abort(404, "No such statement.")
        return render_template("statement.html", s=row, account=st.account(row["account_id"]),
                               txns=st.transactions(statement_id))

    @app.post("/statements/<int:statement_id>/delete")
    def statement_delete(statement_id: int):
        st = store()
        row = st.statement(statement_id)
        if row is None:
            abort(404, "No such statement.")
        st.delete_statement(statement_id)
        return redirect(f"/accounts/{row['account_id']}")

    def sheet_context(**extra):
        st = store()
        no_log = False
        try:
            cfg = config_loader()
            config_error, source_kind = None, cfg.source
            source_where = str(cfg.csv_dir) if cfg.source == "csv" else None
        except NoSpendingLog:
            config_error, source_kind, source_where, no_log = None, None, None, True
        except ConfigError as e:
            config_error, source_kind, source_where = str(e), None, None
        return dict(tabs=st.sheet_tabs(), last=st.last_sync(), counts=st.issue_counts(), no_log=no_log,
                    config_error=config_error, source_kind=source_kind, source_where=source_where, **extra)

    # ---- the spending log kept in Checksum ----

    def parse_amount(text: str) -> int | None:
        """'12.34', '$1,234.56' -> cents (positive), or None."""
        t = re.sub(r"[$,\s]", "", text or "")
        if not re.fullmatch(r"\d+(\.\d{1,2})?", t):
            return None
        whole, _, frac = t.partition(".")
        return int(whole) * 100 + int((frac + "00")[:2])

    def known_categories(a, exclude: Counter | None = None) -> list[str]:
        """Every category in use (spending and money in), plus Not spending. exclude: label uses not to count (the
        spreadsheet rows being brought in), so a typo there doesn't make itself a category."""
        from ..categories import label_key

        if exclude:
            uses = Counter()
            for label, n in a.categorizer.labels.items():
                uses[label_key(label)] += n
            names = {a.categorizer.canonical(lbl) for lbl in a.categorizer.labels
                     if uses[label_key(lbl)] - exclude.get(label_key(lbl), 0) > 0}
            names |= {t.category for t in a.txns if t.category_source in ("txn", "yours", "rule")}
        else:
            names = set(a.categorizer.categories()) | set(a.categories)
            for t in a.txns:
                if t.flow == "income":
                    names.add(t.category)
        names.discard(analytics.UNCATEGORIZED)
        return sorted(names, key=str.lower) + ["Not spending"]

    def guess_category(a, vendor: str) -> tuple[str | None, str]:
        """A category for a vendor, and where it came from: your log, your merchant category, what its statement
        charges are, or a description rule."""
        from ..categories import label_key

        key = analytics.merchant_key(vendor)
        st = store()
        name = st.vendor_namer()
        vendor = name(vendor)
        seen = Counter()
        for r in st.conn.execute("SELECT vendor, category FROM log_entries WHERE category IS NOT NULL "
                                 "UNION ALL SELECT vendor, category FROM sheet_entries WHERE category IS NOT NULL"):
            v = name(r["vendor"] or "")
            if analytics.merchant_key(v) == key or label_key(v) == label_key(vendor):
                seen[a.categorizer.canonical(r["category"])] += 1
        varies = is_apple_cash(vendor)  # each payment can be for something different: only a category you set applies
        if seen and not varies:
            return seen.most_common(1)[0][0], "what you logged for it before"
        mine = st.merchant_categories().get(key)
        if mine:
            return a.categorizer.canonical(mine), "the category you set for this merchant"
        if varies:
            return None, ""
        charges = Counter(t.category for t in a.txns if t.merchant == key and t.category != analytics.UNCATEGORIZED)
        if charges:
            return charges.most_common(1)[0][0], "what its statement charges are"
        ruled = a.categorizer.from_rules(vendor)
        return (ruled, "a description rule") if ruled else (None, "")

    def check_category(a, label: str, exclude: Counter | None = None) -> tuple[str, bool, list[str]]:
        """(the category to store, whether it's new, close existing ones). Spelling variants of an existing category
        aren't new: they're stored as that category."""
        import difflib

        from ..categories import label_key

        existing = known_categories(a, exclude)
        by_key = {label_key(c): c for c in existing}
        canonical = a.categorizer.canonical(label)
        if label_key(canonical) in by_key:
            return by_key[label_key(canonical)], False, []
        close = difflib.get_close_matches(label.lower(), [c.lower() for c in existing], n=3, cutoff=0.6)
        lower = {c.lower(): c for c in existing}
        return label.strip(), True, [lower[c] for c in close]

    def known_vendors(a) -> dict[str, str]:
        """Every vendor you've used, by normalized name -> the spelling you use most: Checksum entries and spreadsheet
        rows first, then the merchants on your statements (so a store is suggested even before you log it)."""
        from ..categories import label_key

        st = store()
        name = st.vendor_namer()
        spellings: dict[str, Counter] = {}
        for r in st.conn.execute("SELECT vendor FROM log_entries UNION ALL SELECT vendor FROM sheet_entries"):
            v = name((r["vendor"] or "").strip())
            if v:
                spellings.setdefault(label_key(v), Counter())[v] += 10  # what you typed beats a statement's version
        for t in a.txns:
            if t.flow in ("spending", "refund", "income"):
                v = analytics.title(t.merchant)
                spellings.setdefault(label_key(v), Counter())[v] += 1
        return {k: c.most_common(1)[0][0] for k, c in spellings.items() if k}

    def check_vendor(a, vendor: str) -> tuple[str, bool, list[str]]:
        """(the spelling to store, whether it's a near-miss of a known vendor, the close ones). A spelling variant of a
        known vendor is stored as that vendor; a genuinely new vendor isn't questioned unless it's close to one."""
        import difflib

        from ..categories import label_key

        known = known_vendors(a)
        vendor = store().vendor_namer()(vendor.strip())
        if label_key(vendor) in known:
            return known[label_key(vendor)], False, []
        names = list(known.values())
        lower = {n.lower(): n for n in names}
        close = difflib.get_close_matches(vendor.strip().lower(), list(lower), n=3, cutoff=0.85)
        return vendor.strip(), bool(close), [lower[c] for c in close]

    def log_form_from(f) -> dict:
        form = dict(date=f.get("date", ""), monthly=f.get("monthly") == "1", amount=f.get("amount", ""),
                    direction=f.get("direction", "out"), vendor=f.get("vendor", "").strip(),
                    category=f.get("category", "").strip(), notes=f.get("notes", "").strip(),
                    vendor_ok=f.get("vendor_ok") == "1", repeat=f.get("repeat") == "1")
        if f.get("use"):  # chose an existing category from the did-you-mean
            form["category"] = f["use"]
        if f.get("use_vendor"):  # chose a known vendor from the did-you-mean
            form["vendor"], form["vendor_ok"] = f["use_vendor"], True
        if f.get("keep_vendor") == "1":
            form["vendor_ok"] = True
        return form

    def save_log_form(form: dict, entry_id: int | None, confirm_new: bool):
        """Validate and store an entry. Returns (None, message) when saved, or (problem, guardrail) to show the form
        again: problem is an error message; guardrail is a new-category question."""
        a = analysis()
        try:
            d = date.fromisoformat(form["date"])
        except ValueError:
            return "Choose a date.", None
        cents = parse_amount(form["amount"])
        if not cents:
            return "Enter an amount, like 12.34.", None
        if not form["vendor"]:
            return "Enter who it was paid to (or received from).", None
        vendor, near_miss, close = check_vendor(a, form["vendor"])
        if near_miss and not form["vendor_ok"]:
            return None, dict(kind="vendor", label=vendor, close=close)
        form["vendor"] = vendor
        category, guessed = form["category"], ""
        if not category:
            category, why = guess_category(a, form["vendor"])
            guessed = why if category else ""
        if category:
            category, is_new, close = check_category(a, category)
            if is_new and not confirm_new:
                return None, dict(kind="category", label=category, close=close)
        signed = -cents if form["direction"] == "out" else cents
        st = store()
        try:
            if entry_id is None:
                bill_id = None
                if form.get("repeat"):
                    bill_id = st.add_bill(form["vendor"], category, signed, None if form["monthly"] else d.day,
                                          d.strftime("%Y-%m"))
                st.add_log_entry(d, signed, form["vendor"], category, form["notes"], day_known=not form["monthly"],
                                 bill_id=bill_id)
            else:
                st.update_log_entry(entry_id, d, signed, form["vendor"], category, form["notes"],
                                    day_known=not form["monthly"])
        except StoreError as e:
            return str(e), None
        what = f"{form['vendor']} {charts.money(signed)}" + (" (a monthly bill from now on)" if form.get("repeat")
                                                              and entry_id is None else "")
        return None, (f"Saved: {what}" + (f", {category} (from {guessed})" if guessed else f", {category}" if category else
                                          ", no category"))

    def log_statuses(month: str) -> dict:
        """Each spending-log row's key in this month -> what reconciling found: matched (to which charge), amount
        differs, not in any statement, or waiting for statements."""
        res, _, _ = run_reconcile()
        r = (res or {}).get(month)
        out = {}
        if not r:
            return out
        for m in r.matches:
            b = m.bank[0]
            if m.kind == "amount_differs":  # still a match: the statement's amount is what counts
                out[m.sheet.key] = dict(kind="matched", text=f"{b.account}, {b.posted}, charged "
                                        f"{charts.money(sum(x.amount_cents for x in m.bank))}")
            else:
                out[m.sheet.key] = dict(kind="matched", text=f"{b.account}, {b.posted}" + (f" (+{len(m.bank) - 1} more)" if len(m.bank) > 1 else ""))
        for f in r.findings:
            if f.kind == "sheet_only":
                out[f.sheet.key] = dict(kind="missing", text="no statement charge")
        for w in r.waiting:
            out[w.key] = dict(kind="waiting", text="waiting for statements")
        return out

    def possible_duplicate(row, entries) -> sqlite3.Row | None:
        """A Checksum entry that looks like the same purchase as a spreadsheet row: same amount, within 3 days."""
        d = date.fromisoformat(row["entry_date"])
        for e in entries:
            if (e["amount_cents"] == row["amount_cents"] and not e["sheet_key"]
                    and abs((date.fromisoformat(e["entry_date"]) - d).days) <= 3):
                return e
        return None

    def export_enabled() -> bool:
        try:
            return bool(getattr(config_loader(), "write_log", False))
        except (ConfigError, NoSpendingLog):
            return False

    def bill_date(b: dict, month: str) -> tuple[date, bool]:
        """The date a bill is logged on in a month (its day, or the month's last day if shorter), and whether the day
        is known."""
        y, m = map(int, month.split("-"))
        if b["day"] is None:
            return date(y, m, 1), False
        return date(y, m, min(b["day"], calendar.monthrange(y, m)[1])), True

    def same_merchant(vendor: str, merchant: str) -> bool:
        """A vendor as you name it and a statement merchant are the same when one's words start the other's:
        "Fibernet" and "FIBERNET-INTERNET SVCS", "Harbor Mortgage" and "HARBOR MORTGAGE CO"."""
        v, m = re.findall(r"[A-Z0-9]+", vendor.upper()), re.findall(r"[A-Z0-9]+", merchant.upper())
        n = min(len(v), len(m))
        return n > 0 and v[:n] == m[:n]

    def bills_for(month: str) -> dict:
        """The bills in a month: due (not logged yet, with the amount to log: the statement's charge when there is
        one, else the latest amount), logged (in Checksum, or a matching spreadsheet row), and stopped."""
        from ..categories import label_key

        st, a = store(), analysis()
        sheet, _, _ = st.recon_inputs()
        others = [s for s in sheet if (s.year, s.month) == tuple(map(int, month.split("-")))]

        def same(vendor: str, cents: int, other_vendor: str, other_cents: int) -> bool:
            return ((label_key(vendor) == label_key(other_vendor)
                     or analytics.merchant_key(vendor) == analytics.merchant_key(other_vendor))
                    and (cents < 0) == (other_cents < 0) and abs(abs(other_cents) - abs(cents)) <= 0.15 * abs(cents))

        due, logged, stopped = [], [], []
        for b in st.bills():
            if b["started"] > month:
                continue
            if b["stopped"] and month >= b["stopped"]:
                stopped.append(b)
                continue
            # the statement charge for it this month: same merchant (by name, or the spreadsheet vendor its charges
            # matched before), same direction, the closest amount within half
            cands = []
            for t in a.txns:
                if t.posted.strftime("%Y-%m") != month or (t.amount_cents < 0) != (b["amount_cents"] < 0):
                    continue
                linked = any(label_key(v) == label_key(b["vendor"]) for v, _, _ in t.sheet_links)
                if (same_merchant(b["vendor"], t.merchant) or linked) and abs(abs(t.amount_cents) - abs(b["amount_cents"])) <= 0.5 * abs(b["amount_cents"]):
                    cands.append(t)
            stmt = min(cands, key=lambda t: abs(abs(t.amount_cents) - abs(b["amount_cents"])), default=None)
            if month in b["logged"]:
                logged.append(dict(b=b, where="Checksum", stmt=stmt, cents=abs(b["amount_cents"])))
                continue
            other = next((s for s in others if same(b["vendor"], b["amount_cents"], s.vendor, s.amount_cents)), None)
            if other is not None:
                logged.append(dict(b=b, where="your spreadsheet" if not other.key.startswith("log|") else "Checksum",
                                   stmt=stmt, cents=abs(other.amount_cents)))
                continue
            d, known = bill_date(b, month)
            due.append(dict(b=b, date=d, day_known=known, stmt=stmt,
                            cents=abs(stmt.amount_cents if stmt else b["amount_cents"])))
        return dict(due=due, logged=logged, stopped=stopped, due_cents=sum(x["cents"] for x in due if x["b"]["amount_cents"] < 0))

    def not_bills() -> list[list]:
        """Monthly charges you marked as not bills: [merchant, amount in cents when marked, how it was shown]."""
        try:
            return json.loads(store().setting("not_bills") or "[]")
        except ValueError:
            return []

    def is_not_bill(merchant: str, cents: int, marked: list[list]) -> bool:
        """Same merchant and within 15% of the amount it was marked at (two loans at one servicer stay apart)."""
        return any(m == merchant and abs(cents - c) <= 0.15 * c for m, c, _ in marked)

    def bill_suggestions(month: str) -> list:
        """Steady monthly charges on your statements, still going, that aren't a bill yet."""
        from ..categories import label_key

        a = analysis()
        bills = store().bills()
        have = {analytics.merchant_key(b["vendor"]) for b in bills} | {label_key(b["vendor"]) for b in bills}
        y, m = map(int, month.split("-"))
        recent = {f"{y - (m <= k)}-{(m - k - 1) % 12 + 1:02d}" for k in range(3)}  # this month and the two before
        out, marked = [], not_bills()
        for r in a.recurring:
            if is_not_bill(r.merchant, r.last_cents, marked):
                continue
            if r.months[-1] not in recent or r.merchant in have or any(same_merchant(b["vendor"], r.merchant) for b in bills):
                continue
            if any(label_key(s.split(" · ")[0]) in have for s in r.sheet):
                continue
            vendor = (r.sheet[0].split(" · ")[0] if r.sheet else None) or r.name or analytics.title(r.merchant)
            out.append(dict(vendor=vendor, category=r.category if r.category != analytics.UNCATEGORIZED else "",
                            cents=r.last_cents, day=r.txns[-1].posted.day, account=r.account, merchant=r.merchant))
        return sorted(out, key=lambda x: -x["cents"])

    @app.get("/log")
    def log_page(form: dict | None = None, problem: str | None = None, guardrail: dict | None = None,
                 saved: str | None = None, edit_id: int | None = None, bill_state: dict | None = None):
        st = store()
        a = analysis()
        entries_all = st.log_entries()
        month = (request.args.get("month") or (bill_state or {}).get("month") or (form or {}).get("date", "")[:7]
                 or date.today().strftime("%Y-%m"))
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            abort(404, "Unknown month.")
        args = request.args
        if form is None:  # prefilled from a statement charge (Add to log), or a blank form dated today (or in the month shown)
            today = date.today()
            if month != today.strftime("%Y-%m"):
                y_, mm = map(int, month.split("-"))
                today = date(y_, mm, calendar.monthrange(y_, mm)[1])
            form = dict(date=args.get("date") or today.isoformat(), monthly=False,
                        amount=args.get("amount", ""), direction=args.get("direction", "out"),
                        vendor=args.get("vendor", ""), category=args.get("category", ""), notes="")
        statuses = log_statuses(month)
        entries = [dict(e=e, status=statuses.get(f"log|{e['id']}")) for e in st.log_entries(month)]
        from ..categories import label_key

        rows = st.inbox()
        incoming = Counter(label_key(r["category"]) for r in rows if r["category"])
        inbox = []
        for r in rows:
            cat, is_new, _ = check_category(a, r["category"], incoming) if r["category"] else (None, False, [])
            inbox.append(dict(r=r, dup=possible_duplicate(r, entries_all), known=not is_new, category=cat))
        brought = st.brought_in_keys()
        tab_rows = [r for r in st.conn.execute(
            "SELECT e.tab, e.row_hash FROM sheet_entries e JOIN sheet_tabs t ON t.tab = e.tab WHERE printf('%04d-%02d', t.year, t.month) = ?",
            (month,)) if f"{r['tab']}|{r['row_hash']}" not in brought]
        y, m_ = map(int, month.split("-"))
        prev_m = f"{y - (m_ == 1)}-{12 if m_ == 1 else m_ - 1:02d}"
        next_m = f"{y + (m_ == 12)}-{1 if m_ == 12 else m_ + 1:02d}"
        # The menu: every month from the first with statements, log entries or a spreadsheet tab to the current one (or
        # the last with any), plus the one shown, which the arrows can take past either end.
        known = {date.today().strftime("%Y-%m"), *a.months, *(e["entry_date"][:7] for e in entries_all),
                 *(f"{r['year']:04d}-{r['month']:02d}" for r in st.conn.execute("SELECT year, month FROM sheet_tabs"))}
        choices = {*analytics.month_range(min(known), max(known)), month}
        return render_template("log.html", month=month, month_name=month_name, prev_m=prev_m, next_m=next_m,
                               entries=entries, form=form, problem=problem, guardrail=guardrail, saved=saved,
                               edit_id=edit_id, categories=known_categories(a), inbox=inbox,
                               vendors=sorted(known_vendors(a).values(), key=str.lower),
                               started=st.setting("log_started"), month_options=month_menu(choices),
                               sheet_tabs=sorted({r["tab"] for r in tab_rows}), sheet_count=len(tab_rows),
                               total_out=-sum(x["e"]["amount_cents"] for x in entries if x["e"]["amount_cents"] < 0),
                               total_in=sum(x["e"]["amount_cents"] for x in entries if x["e"]["amount_cents"] > 0),
                               editing=st.log_entry(edit_id) if edit_id else None,
                               bills=bills_for(month), bill_suggestions=bill_suggestions(month), not_bills=not_bills(),
                               bills_hidden=st.setting("bills_hidden") == "1", bill_state=bill_state,
                               export_on=export_enabled(), export_status=log_export.last_status(st),
                               month_label=lambda ym: month_name(ym),
                               bill_names={b["id"]: b["vendor"] for b in st.bills()})

    def shifted(form: dict) -> bool:
        """The ‹ › buttons beside the date: move it a day without saving, keeping what's typed."""
        step = request.form.get("shift")
        if step not in ("-1", "1"):
            return False
        try:
            form["date"] = (date.fromisoformat(form["date"]) + timedelta(days=int(step))).isoformat()
        except ValueError:
            form["date"] = date.today().isoformat()
        return True

    @app.post("/log/add")
    def log_add():
        form = log_form_from(request.form)
        if shifted(form):
            return log_page(form=form)
        problem, result = save_log_form(form, None, request.form.get("confirm_new") == "1")
        if problem or isinstance(result, dict):
            return log_page(form=form, problem=problem, guardrail=result if isinstance(result, dict) else None)
        # back to the top with a blank form for the next entry, keeping the date (for logging a batch of receipts)
        return redirect(url_for("log_page", month=form["date"][:7], saved=result, date=form["date"]))

    @app.get("/log/<int:entry_id>/edit")
    def log_edit_page(entry_id: int):
        e = store().log_entry(entry_id)
        if e is None:
            abort(404, "No such entry.")
        form = dict(date=e["entry_date"], monthly=not e["day_known"], amount=f"{abs(e['amount_cents']) / 100:.2f}",
                    direction="out" if e["amount_cents"] < 0 else "in", vendor=e["vendor"], category=e["category"] or "",
                    notes=e["notes"] or "")
        return log_page(form=form, edit_id=entry_id)

    @app.post("/log/<int:entry_id>/edit")
    def log_edit(entry_id: int):
        form = log_form_from(request.form)
        if shifted(form):
            return log_page(form=form, edit_id=entry_id)
        problem, result = save_log_form(form, entry_id, request.form.get("confirm_new") == "1")
        if problem or isinstance(result, dict):
            return log_page(form=form, problem=problem, guardrail=result if isinstance(result, dict) else None,
                            edit_id=entry_id)
        return redirect(url_for("log_page", month=form["date"][:7], saved=result) + "#entries")

    @app.post("/log/bills")
    def log_bills():
        """Log the checked bills for a month, each at the amount in its row."""
        month = request.form.get("month", "")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            abort(400)
        if request.form.get("tick") in ("all", "none"):  # Check all / Uncheck all: show the list again, amounts kept
            return log_page(bill_state=dict(month=month, all=request.form["tick"] == "all",
                                            amounts={k[7:]: v for k, v in request.form.items() if k.startswith("amount:")}))
        st = store()
        due = {str(x["b"]["id"]): x for x in bills_for(month)["due"]}
        done, total, bad = [], 0, []
        for bid in request.form.getlist("bill"):
            x = due.get(bid)
            if x is None:
                continue
            cents = parse_amount(request.form.get(f"amount:{bid}", ""))
            if not cents:
                bad.append(x["b"]["vendor"])
                continue
            signed = -cents if x["b"]["amount_cents"] < 0 else cents
            st.add_log_entry(x["date"], signed, x["b"]["vendor"], x["b"]["category"], day_known=x["day_known"],
                             bill_id=x["b"]["id"])
            done.append(x["b"]["vendor"])
            total += signed
        msg = (f"Logged {len(done)} bill{'s' if len(done) != 1 else ''}, {charts.money(total)}" if done else "No bills logged")
        if bad:
            msg += f"; {', '.join(bad)} need{'s' if len(bad) == 1 else ''} an amount"
        return redirect(url_for("log_page", month=month, saved=msg) + "#bills")

    @app.post("/log/bills/add")
    def log_bill_add():
        """Set up a bill suggested from your statements, due from the month shown."""
        f = request.form
        month = f.get("month", "")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            abort(400)
        a = analysis()
        cents = parse_amount(f.get("amount", ""))
        category = f.get("category", "").strip() or None
        if category:
            category = check_category(a, category)[0]
        vendor = check_vendor(a, f.get("vendor", ""))[0]
        for b in store().bills():
            if (not b["stopped"] and same_merchant(vendor, b["vendor"]) and cents
                    and abs(abs(b["amount_cents"]) - cents) <= 0.15 * cents):
                return redirect(url_for("log_page", month=month, saved=f"{b['vendor']} is already a bill") + "#bills")
        try:
            store().add_bill(vendor, category, -(cents or 0),
                             int(f["day"]) if f.get("day", "").isdigit() else None, month)
        except StoreError as e:
            return redirect(url_for("log_page", month=month, saved=f"Not added: {e}") + "#bills")
        return redirect(url_for("log_page", month=month, saved=f"Added {f.get('vendor')} as a monthly bill") + "#bills")

    @app.post("/log/export")
    def log_export_now():
        export_in_background()
        month = request.form.get("month", "")
        return redirect(url_for("log_page", month=month if re.fullmatch(r"\d{4}-\d{2}", month) else None,
                                saved="Copying to Google Sheets…") + "#copy")

    @app.post("/log/bills/toggle")
    def log_bills_toggle():
        """Collapse or expand the Bills section (remembered)."""
        month = request.form.get("month", "")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            abort(400)
        store().set_setting("bills_hidden", "1" if request.form.get("hidden") == "1" else None)
        return redirect(url_for("log_page", month=month) + "#bills")

    @app.post("/log/bills/not-a-bill")
    def log_not_a_bill():
        """Hide a suggested monthly charge from the suggestions (again=1: show it again)."""
        f = request.form
        month = f.get("month", "")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            abort(400)
        merchant = f.get("merchant", "").strip()
        label = f.get("vendor", "").strip()[:80] or next((x[2] for x in not_bills() if x[0] == merchant), merchant)
        cents = parse_amount(f.get("amount", "")) or 0
        if not merchant:
            abort(400)
        marked = [x for x in not_bills() if not (x[0] == merchant and (f.get("again") == "1" or abs(cents - x[1]) <= 0.15 * x[1]))]
        if f.get("again") != "1":
            marked.append([merchant, cents, label])
        store().set_setting("not_bills", json.dumps(marked) if marked else None)
        msg = f"{label} is suggested again" if f.get("again") == "1" else f"{label}: not a bill, no longer suggested"
        return redirect(url_for("log_page", month=month, saved=msg) + "#bills")

    @app.post("/log/bills/<int:bill_id>/stop")
    def log_bill_stop(bill_id: int):
        month = request.form.get("month", "")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            abort(400)
        again = request.form.get("again") == "1"
        store().stop_bill(bill_id, None if again else month)
        return redirect(url_for("log_page", month=month, saved="Bill due again" if again else
                                f"Bill stopped from {month_name(month)} on (entries already logged stay)") + "#bills")

    @app.post("/log/<int:entry_id>/delete")
    def log_delete(entry_id: int):
        e = store().log_entry(entry_id)
        if e is None:
            abort(404, "No such entry.")
        store().delete_log_entry(entry_id)
        return redirect(url_for("log_page", month=e["entry_date"][:7],
                                saved=f"Deleted: {e['vendor']} {charts.money(e['amount_cents'])}") + "#entries")

    @app.post("/log/bring-in")
    def log_bring_in():
        """Copy synced spreadsheet rows into the Checksum log (keeping their key, so they count once). A row whose
        category isn't one of yours needs one chosen (or confirmed) first."""
        from ..categories import label_key

        st, a = store(), analysis()
        keys = request.form.getlist("key")
        rows = st.inbox()
        by_key = {f"{r['tab']}|{r['row_hash']}": r for r in rows}
        incoming = Counter(label_key(r["category"]) for r in rows if r["category"])
        done, skipped = 0, 0
        for k in keys:
            r = by_key.get(k)
            if r is None:
                continue
            cat = request.form.get(f"category:{k}", r["category"] or "").strip() or None
            if cat:
                cat, is_new, _ = check_category(a, cat, incoming)
                if is_new and request.form.get(f"confirm:{k}") != "1":
                    skipped += 1
                    continue
            try:
                st.add_log_entry(date.fromisoformat(r["entry_date"]), r["amount_cents"], r["vendor"], cat, r["notes"],
                                 day_known=bool(r["day_known"]), sheet_key=k)
                done += 1
            except StoreError:
                skipped += 1
        msg = f"Brought in {done} entr{'y' if done == 1 else 'ies'} from Google Sheets."
        if skipped:
            msg += f" {skipped} need a category first (shown below)."
        return redirect(url_for("log_page", month=request.form.get("month") or None, saved=msg) + "#inbox")

    @app.post("/log/link")
    def log_link():
        try:
            store().link_sheet_row(int(request.form.get("entry", "0")), request.form.get("key", ""))
        except (ValueError, StoreError) as e:
            return error_page(str(e) if isinstance(e, StoreError) else "Unknown entry.", 400)
        return redirect(url_for("log_page", month=request.form.get("month") or None,
                                saved="Marked as the same purchase: the spreadsheet row won't be counted again.") + "#inbox")

    @app.get("/sheet")
    def sheet():
        return render_template("sheet.html", **sheet_context(report=None, sync_error=None))

    @app.post("/sheet/sync")
    def sheet_sync():
        report = sync_error = None
        try:
            cfg = config_loader()
            report = sync_sheet(source_factory(cfg), store(), cfg, force=request.form.get("force") == "1")
        except (ConfigError, SourceError) as e:
            sync_error = str(e)
        return render_template("sheet.html", **sheet_context(report=report, sync_error=sync_error))

    def issue_context(p) -> dict:
        """What helps decide: the row as stored, the row it duplicates, and bank transactions with the same amount."""
        st = store()
        ctx = {"issue": p, "raw": json.loads(p["raw"]), "entry": None, "other": None, "matches": []}
        entry = st.sheet_entry(p["tab"], p["row_number"]) if p["row_number"] else None
        if entry is not None:
            ctx["entry"] = entry
            m = re.search(r"as row (\d+)", p["message"])
            if m:
                ctx["other"] = st.sheet_entry(p["tab"], int(m.group(1)))
            d = date.fromisoformat(entry["entry_date"])
            ctx["matches"] = (st.bank_matches(entry["amount_cents"], d) if entry["day_known"] else
                              st.bank_matches(entry["amount_cents"], d.replace(day=15), days=17))
        return ctx

    @app.get("/sheet/issues")
    def sheet_issues():
        status = request.args.get("status", "open")
        if status not in ISSUE_STATUSES + ("all",):
            abort(400, "Unknown status.")
        tab = request.args.get("tab") or None
        st = store()
        return render_template("issues.html", status=status, tab=tab, counts=st.issue_counts(),
                               issues=[issue_context(p) for p in st.sheet_issues(status, tab)],
                               fixed=st.fixed_issues(), tabs=[t["tab"] for t in st.sheet_tabs()])

    @app.post("/sheet/issues/decide")
    def sheet_issue_decide():
        f = request.form
        try:
            store().review_issue(f.get("fingerprint", ""), f.get("decision", ""), f.get("note"))
        except StoreError as e:
            return error_page(str(e), 400)
        back = f.get("status") if f.get("status") in ISSUE_STATUSES + ("all",) else "open"
        tab = f.get("tab") or None
        return redirect(url_for("sheet_issues", status=back, tab=tab) + f"#{f.get('next', '')}")

    @app.get("/sheet/tab")
    def sheet_tab():
        name = request.args.get("name", "")
        st = store()
        tab = st.sheet_tab(name)
        if tab is None:
            abort(404, "No such tab. Sync first.")
        return render_template("sheet_tab.html", tab=tab, entries=st.sheet_entries(name), problems=st.sheet_problems(name, limit=500))

    return app


UNUSUAL_MIN = 5000  # Trends: spending in a category that's usually $0 is flagged from $50.00


SOURCES = dict(txn="set on this charge", yours="set for the merchant", sheet="spending log", learned="learned",
               rule="rule", none="none")


def charge_items(a, months: list[str]) -> tuple[dict[str, list], dict[str, list]]:
    """What makes up each category's total in these months, for spending and for money in: statement transactions, or
    spending-log rows in months in progress. Each item: dict(txn= or row=, date, amount)."""
    out: dict[str, list] = {}
    into: dict[str, list] = {}
    for t in a.txns:
        if t.month in months and not a.flows[t.month].provisional:
            if t.flow in ("spending", "refund"):
                out.setdefault(t.category, []).append(dict(txn=t, date=t.posted, amount=t.amount_cents))
            elif t.flow == "income":
                into.setdefault(t.category, []).append(dict(txn=t, date=t.posted, amount=t.amount_cents))
            if t.fee_cents:
                out.setdefault(a.fee_category, []).append(dict(fee=t, date=t.posted, amount=-t.fee_cents))
    for m in (m for m in months if a.flows[m].provisional):
        for s in a.provisional_rows.get(m, []):
            cat = a.categorizer.canonical(s.category)
            if analytics.not_spending(cat):
                continue
            item = dict(row=s, date=s.entry_date, amount=s.amount_cents)
            if s.amount_cents < 0 or "refund" in cat.lower():
                out.setdefault(cat, []).append(item)
            else:
                into.setdefault(cat, []).append(item)
    for v in list(out.values()) + list(into.values()):
        v.sort(key=lambda x: (x["date"], x["amount"]))
    return out, into


def merchant_counts(a) -> dict[str, Counter]:
    """Per merchant (all time, in and out): how many transactions in which categories, so "Merchant (n)" says what it
    would change (a merchant's category applies to money in and out alike)."""
    merchants: dict[str, Counter] = {}
    for t in a.txns:  # all of them, set-aside ones too: a merchant's category applies to every one
        merchants.setdefault(t.merchant, Counter())[t.category] += 1
    return merchants


def group_months(months: list[str], grain: str) -> list[dict]:
    """Consecutive months grouped by month, quarter or year: [{label, months, key}] (key: what to link to)."""
    out: list[dict] = []
    for m in months:
        y, mo = int(m[:4]), int(m[5:])
        if grain == "year":
            key, label = str(y), str(y)
        elif grain == "quarter":
            q = (mo - 1) // 3 + 1
            key, label = f"{y}-Q{q}", f"Q{q} '{str(y)[2:]}"
        else:
            key, label = m, calendar.month_abbr[mo] + (f" '{str(y)[2:]}" if len({x[:4] for x in months}) > 1 else "")
        if out and out[-1]["key"] == key:
            out[-1]["months"].append(m)
        else:
            out.append(dict(key=key, label=label, months=[m]))
    for p in out:  # say when a year or quarter is only partly covered
        full = 12 if grain == "year" else 3 if grain == "quarter" else 1
        if len(p["months"]) < full:
            first, last = (calendar.month_abbr[int(p["months"][k][5:])] for k in (0, -1))
            p["covers"] = first if first == last else f"{first}-{last}"
    return out


def year_compare(a, months: list[str], *, same_accounts: bool = False) -> dict | None:
    """Spending by category for each calendar year in `months`, and the latest year against the same months of the
    year before (like for like). same_accounts: only accounts with statements in every one of those years (the
    spending log, which has no accounts, is then left out). None with fewer than two years."""
    yrs = sorted({m[:4] for m in months})
    if len(yrs) < 2:
        return None
    sel = set(months)
    by_acct_year: dict[str, set] = {}
    for t in a.txns:
        by_acct_year.setdefault(t.account, set()).add(t.month[:4])
    keep = {acc for acc, ys in by_acct_year.items() if set(yrs) <= ys} if same_accounts else None
    left_out = sorted(set(by_acct_year) - keep) if keep is not None else []
    totals: dict[str, Counter] = {y: Counter() for y in yrs}
    month_nums: dict[str, set] = {y: set() for y in yrs}
    def add_month(m, into):
        f = a.flows[m]
        if f.provisional:
            if keep is not None:
                return False
            for s in a.provisional_rows.get(m, []):
                cat = a.categorizer.canonical(s.category)
                if not analytics.not_spending(cat) and (s.amount_cents < 0 or "refund" in cat.lower()):
                    into[cat] -= s.amount_cents
            return True
        if keep is None:
            for c, v in f.by_category.items():
                into[c] += v
        else:
            for t in a.txns:
                if t.month == m and t.account in keep and t.flow in ("spending", "refund"):
                    into[t.category] -= t.amount_cents
                if t.month == m and t.account in keep and t.fee_cents:
                    into[a.fee_category] += t.fee_cents
        return True
    for m in months:
        if add_month(m, totals[m[:4]]):
            month_nums[m[:4]].add(m[5:])
    latest, before = yrs[-1], yrs[-2]
    like = Counter()  # the year before, over the latest year's months only
    for mo in sorted(month_nums[latest]):
        m = f"{before}-{mo}"
        if m in a.flows:
            add_month(m, like)
    cats = sorted({c for y in yrs for c, v in totals[y].items() if v}, key=lambda c: -totals[latest].get(c, 0))
    rows = []
    for c in cats:
        now, then = totals[latest].get(c, 0), like.get(c, 0)
        rows.append(dict(name=c, by_year=[totals[y].get(c, 0) for y in yrs], now=now, then=then, change=now - then,
                         pct=round((now - then) * 100 / then) if then > 0 else None))
    def covers(y):
        ns = sorted(month_nums[y])
        if len(ns) == 12 or not ns:
            return None
        first, last = calendar.month_abbr[int(ns[0])], calendar.month_abbr[int(ns[-1])]
        return first if first == last else f"{first}-{last}"
    first_seen = {}
    for t in a.txns:
        if t.account not in first_seen or t.month < first_seen[t.account]:
            first_seen[t.account] = t.month
    joined = sorted((acc, m) for acc, m in first_seen.items() if m > months[0] and acc in (keep or first_seen))
    return dict(years=yrs, covers={y: covers(y) for y in yrs}, rows=rows, latest=latest, before=before,
                like_months=covers(latest) or "Jan-Dec", total_now=sum(r["now"] for r in rows),
                total_then=sum(r["then"] for r in rows), left_out=left_out, joined=joined,
                totals=[sum(totals[y].values()) for y in yrs])


def category_slug(name: str) -> str:
    """The anchor of a category on the Year page."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "x"

# The access token and session key are kept in the private data folder (readable only by you), so restarting the
# server, or --reload restarting it on a code change, keeps the same URL and an open tab stays signed in.
# `serve --new-token` replaces them (signing out every open tab).
WEB_KEYS_FILE = "web-keys.json"


def load_web_keys(new: bool = False) -> tuple[str, bytes]:
    path = ensure_private_dir(data_dir()) / WEB_KEYS_FILE
    if not new:
        try:
            k = json.loads(path.read_text())
            token, secret = k["token"], bytes.fromhex(k["secret"])
            if len(token) >= 32 and len(secret) >= 32:
                os.chmod(path, 0o600)
                return token, secret
        except (OSError, ValueError, KeyError, TypeError):
            pass  # missing or damaged: make new ones
    token, secret = secrets.token_urlsafe(32), secrets.token_bytes(32)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "secret": secret.hex()}, f)
    os.replace(tmp, path)
    return token, secret


def _reload_watch_files() -> list[str]:
    """Templates and static files aren't imported modules, so the reloader must be told about them."""
    here = Path(__file__).parent
    return [str(f) for d in ("templates", "static") for f in sorted((here / d).rglob("*")) if f.is_file()]


def run_server(port: int = 8765, open_browser: bool = False, reload: bool = False, new_token: bool = False) -> int:
    from werkzeug.serving import is_running_from_reloader

    child = reload and is_running_from_reloader()
    token, secret = load_web_keys(new=new_token and not child)
    app = create_app(token, secret_key=secret, backups=True)
    if not child:  # print (and maybe open the browser) once, not on every reload
        url = f"http://127.0.0.1:{port}/?token={token}"
        print("Checksum is running locally (127.0.0.1 only; Ctrl+C to stop).\n"
              f"Open this URL (it stays the same across restarts; an already-open tab just needs a refresh):\n  {url}")
        if new_token:
            print("New access token: tabs opened with the old one must use this URL.")
        if reload:
            print("Reloading on code changes (statements waiting for Import are lost on each reload).")
        if open_browser:
            threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    try:
        app.run(host="127.0.0.1", port=port, debug=False, use_reloader=reload, threaded=True,
                extra_files=_reload_watch_files() if reload else None)
    except OSError as e:
        print(f"ERROR: could not start on port {port}: {e}", file=sys.stderr)
        return 1
    return 0
