"""Command line interface: ``ngxprices fetch|range|live|files|validate|portfolio``."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from .core import (BASIC_FIELDS, FIELDS, LIVE_FIELDS, get_daily_prices, get_live, get_range, list_files,
                   validate, write_csv)
from .http import Fetcher


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ngxprices", description="NGX daily equity prices, volume and metadata")
    ap.add_argument("--cache", help="cache directory (default ~/.cache/ngxprices or $NGXPRICES_CACHE)")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1)")
    ap.add_argument("--fields", choices=["full", "basic"], default="full",
                    help="full = prices, volume, size, fundamentals, dividends (default); basic = v0.1 columns")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch", help="prices for one date")
    p.add_argument("--date", required=True, help="YYYY-MM-DD or DD-MM-YYYY")
    p.add_argument("--out", help="CSV path (default stdout)")
    p = sub.add_parser("range", help="prices for every trading day in a range")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--out", help="CSV path (default stdout)")
    p = sub.add_parser("live", help="live prices (NGX: 30-minute delay) plus latest end-of-day metadata")
    p.add_argument("--out", help="CSV path (default stdout)")
    p.add_argument("--meta-date", help="take shares/EPS/P/E/dividends from this date (default: latest available)")
    p = sub.add_parser("portfolio", help="update and check the portfolio data in data/")
    psub = p.add_subparsers(dest="pcmd", required=True)
    q = psub.add_parser("refresh", help="add/refresh a day (official files, else live feed) and upgrade earlier live days")
    q.add_argument("--date", help="trading day (default: the latest)")
    q.add_argument("--data-dir", default="data")
    q.add_argument("--json", action="store_true", help="print the summary as JSON")
    q = psub.add_parser("losers", help="watchlist stocks against their triggers (latest prices file)")
    q.add_argument("--data-dir", default="data")
    q.add_argument("--json", action="store_true")
    q = psub.add_parser("decisions", help="every holding grouped into the owner's decisions (from the sell rules)")
    q.add_argument("--data-dir", default="data")
    q.add_argument("--json", action="store_true")
    q = psub.add_parser("trades", help="short-term trade plans (data/trades.json): buy/sell alerts at the latest prices")
    q.add_argument("--json", action="store_true")
    q.add_argument("--data-dir", default="data")
    q = psub.add_parser("ideas", help="buy ideas (data/buy_list.json) and sell ideas (sell rules + trades) at the latest prices")
    q.add_argument("--json", action="store_true")
    q.add_argument("--data-dir", default="data")
    q = psub.add_parser("dividends", help="dividends received, cash waiting to reinvest, and the best long-term adds")
    q.add_argument("--json", action="store_true")
    q.add_argument("--data-dir", default="data")
    q = psub.add_parser("checks", help="portfolio checks: losers cap with hold/sell cards, buys with no plan, sectors, year-end swap list")
    q.add_argument("--json", action="store_true")
    q.add_argument("--data-dir", default="data")
    q = psub.add_parser("stage", help="copy the dashboard's three data files into a folder, with dated names")
    q.add_argument("--data-dir", default="data")
    q.add_argument("--out", required=True)
    q = psub.add_parser("dashboard", help="build the self-contained dashboard page from data/")
    q.add_argument("--data-dir", default="data")
    q.add_argument("--template", default="dashboard/template.html")
    q.add_argument("--out", default="dashboard/index.html")
    p = sub.add_parser("files", help="list documents NGX published for a date")
    p.add_argument("--date", required=True)
    p = sub.add_parser("validate", help="cross-check a day's files (closes, volumes, market caps) as JSON")
    p.add_argument("--date", required=True)
    p.add_argument("--details", action="store_true", help="list every mismatch, not just counts")
    a = ap.parse_args(argv)

    f = Fetcher(cache_dir=a.cache, delay=a.delay)
    if a.cmd == "files":
        json.dump(list_files(a.date, f), sys.stdout, indent=1)
        print()
        return 0
    if a.cmd == "portfolio":
        return _portfolio(a, f)
    if a.cmd == "validate":
        v = validate(a.date, f)
        if not a.details:
            for k, x in v.items():
                if isinstance(x, dict):
                    v[k] = {kk: (len(vv) if isinstance(vv, list) else vv) for kk, vv in x.items()}
        json.dump(v, sys.stdout, indent=1)
        print()
        return 0
    fields = FIELDS if a.fields == "full" else BASIC_FIELDS
    if a.cmd == "live":
        rows, info = get_live(f, a.meta_date)
        print(f"live prices for {info['trade_date']} ({info['stocks']} stocks); metadata from "
              f"{info['metadata_date']}", file=sys.stderr)
        for n in info["notes"]:
            print("note: " + n, file=sys.stderr)
        fields = LIVE_FIELDS if a.fields == "full" else BASIC_FIELDS
        if a.out:
            write_csv(rows, a.out, fields)
            print(f"wrote {len(rows)} rows to {a.out}", file=sys.stderr)
        else:
            import csv
            w = csv.DictWriter(sys.stdout, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        return 0
    rows = get_daily_prices(a.date, f) if a.cmd == "fetch" else get_range(a.start, a.end, f)
    if a.cmd == "fetch" and not rows:
        print(f"No files published for {a.date} (non-trading day or not yet published)", file=sys.stderr)
        return 1
    if a.out:
        write_csv(rows, a.out, fields)
        print(f"wrote {len(rows)} rows to {a.out}", file=sys.stderr)
    else:
        import csv
        w = csv.DictWriter(sys.stdout, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return 0


def _naira(v) -> str:
    return ("-" if v < 0 else "+") + "\u20a6" + f"{abs(v):,.0f}"


def _portfolio(a, f) -> int:
    from . import portfolio as P
    if a.pcmd == "dashboard":
        from . import dashboard as D
        print(json.dumps(D.build(a.data_dir, a.template, a.out), indent=1))
        return 0
    if a.pcmd == "stage":
        print(json.dumps(P.stage_dashboard_files(a.data_dir, a.out), indent=1))
        return 0
    if a.pcmd == "decisions":
        groups = P.decision_groups(P.rules_status(a.data_dir), a.data_dir)
        if a.json:
            print(json.dumps(groups, indent=1, ensure_ascii=False))
            return 0
        for n, g in enumerate(groups, 1):
            if not g["items"]:
                continue
            w = sum(x["weight_pct"] or 0 for x in g["items"])
            print(f"\n{n}. {g['title']} ({len(g['items'])} holdings, {w:.1f}% of the portfolio)\n   {g['why']}")
            for x in g["items"]:
                be = f", needs +{x['breakeven_gain_pct']:.0f}% to break even" if (x["breakeven_gain_pct"] or 0) >= 0.5 else ""
                print(f"   {x['ticker']:<11} {x['gain_pct']:+.0f}%{be}; {x['weight_pct']}% of portfolio; in {' / '.join(x['held_in'])}")
                if g["key"] == "hold":
                    for t in x["take_profit"]:
                        print("      note: " + t)
                    continue
                if x["trail"]:
                    print("      " + x["trail"])
                for t in x["exit_signals"]:
                    print("      exit: " + t)
                for t in x["take_profit"]:
                    print("      take profit: " + t)
                if x["signals"] and g["key"] == "long_in_loss":
                    print("      signs: " + "; ".join(x["signals"]))
        ba = [b for b in P.buy_alerts(a.data_dir) if b["status"] != "waiting"]
        if ba:
            print("\nBuy levels (closes): " + "; ".join(b["text"] for b in ba))
        return 0
    if a.pcmd == "checks":
        from . import checks as C
        pf = P.latest_prices_file(a.data_dir)
        date = pf.stem.split("_", 1)[1] if pf else dt.date.today().isoformat()
        c = C.report(a.data_dir, date, P.rules_status(a.data_dir))
        if a.json:
            print(json.dumps(c, indent=1, ensure_ascii=False))
            return 0
        lc = c["losers_cap"]
        if not lc.get("error"):
            print(f"Losers ({lc['count']} of {lc['holdings']}, {lc['value_pct']:.1f}% of the portfolio): "
                  + ("WARNING: " + "; ".join(lc["why"]) if lc["on"] else "within the cap"))
            for x in lc["cards"]:
                print(f"  {x['ticker']:<11} {x['verdict'].upper():<9} {x['gain_pct']:+.0f}% ({x['reason']})")
                for e in x["earnings"]:
                    print("              earnings: " + e)
                extra = [f"P/E {x['pe']}" if x["pe"] else "P/E n/a", "dividend in the last year" if x["dividend_last_year"] else "no dividend in the last year"]
                print("              " + "; ".join(extra + x["selling_pressure"]))
        for p in c["plans"] if isinstance(c["plans"], list) else []:
            print("NO PLAN: " + p["text"])
        sv = c["sectors"]
        if not sv.get("error"):
            print(f"Sectors (banks {sv['bank_pct']:.1f}%, warning above {sv['bank_warn_pct']}%):")
            for x in sv["sectors"]:
                print(f"  {x['sector']:<28} {x['weight_pct']:>5.1f}%  {', '.join(x['tickers'])}")
            if sv["warning"]:
                print("WARNING: " + sv["warning"])
        sw = c["swap"]
        if sw and not sw.get("error"):
            print("Year-end swap: " + sw["note"])
            for x in sw["losers"]:
                print(f"  {x['ticker']:<11}{'*' if x['held'] else ' '} {x['ytd_pct']:+.0f}%  ₦{x['avg_value_ngn'] / 1e6:,.1f}M/day"
                      f"  {'above' if x['above_avg'] else 'below'} 20-day avg  higher low {'yes' if x['higher_low'] else 'no'}"
                      + ("  PASSES: " + x["results"] if x["passes"] else ""))
        for k in ("losers_cap", "sectors", "swap"):
            if isinstance(c[k], dict) and c[k].get("error"):
                print(f"{k} failed: {c[k]['error']}")
        return 0
    if a.pcmd == "dividends":
        from . import dividends as DV
        pf = P.latest_prices_file(a.data_dir)
        date = pf.stem.split("_", 1)[1] if pf else dt.date.today().isoformat()
        s = DV.status(a.data_dir, date, P.rules_status(a.data_dir))
        if a.json:
            print(json.dumps(s, indent=1, ensure_ascii=False))
            return 0
        print(DV.summary_line(s))
        print(f"Counting from {s['reinvest_from']}; reinvested so far \u20a6{s['reinvested_ngn']:,.0f}.")
        for r in s["new"]:
            tag = "confirmed" if r["confirmed"] else ("declared, pays " + r["paid_date"] if r["pending"] else "estimate")
            print(f"  {r['ticker']:<11} ex {r['ex_date']}  {r['units']:,} x \u20a6{r['per_share']:,.2f}  net \u20a6{r['net_ngn']:,.0f} ({tag})")
        print(f"This year (net of tax): \u20a6{s['total_this_year']:,.0f}")
        for b in s["by_ticker"]:
            tr = f"  total return {b['total_return_pct']:+.1f}% (price {b['price_return_pct']:+.1f}%)" if "total_return_pct" in b else ""
            print(f"  {b['ticker']:<11} {b['net_this_year']:>12,.0f} this year  {b['net_total']:>12,.0f} since bought{tr}")
        if s["no_dividend"]:
            print("Long term, no dividend in 3 years: " + ", ".join(
                f"{x['ticker']} (last {x['last_exdiv_date'] or 'none on record'})" for x in s["no_dividend"]))
        return 0
    if a.pcmd == "ideas":
        from . import ideas as I
        st = P.rules_status(a.data_dir)
        b, sl = I.buy_ideas(a.data_dir, st), I.sell_ideas(a.data_dir, st)
        if a.json:
            print(json.dumps({"buy": b, "sell": sl}, indent=1, ensure_ascii=False, default=str))
            return 0
        print("BUY IDEAS")
        for r in b:
            print(f"  {r['ticker']:<11} {r['state'].upper():<5} \u20a6{r['amount']:,.0f}  {r['text']}" + "".join("\n              CAUTION: " + c for c in r["cautions"]))
        print("SELL IDEAS")
        for r in sl:
            print(f"  {r['ticker']:<11} {r['action']:<12} \u20a6{r['value']:,.0f}  held in {r['where']}" + "".join("\n              " + x for x in r["reasons"]))
        return 0
    if a.pcmd == "trades":
        from .trades import trade_status
        rows = trade_status(a.data_dir)
        if a.json:
            print(json.dumps(rows, indent=1, ensure_ascii=False))
            return 0
        if not rows:
            print("No trade plans (data/trades.json).")
        for r in rows:
            lv = r["levels"]
            print(f"{r['ticker']:<11} {r['status'].upper():<8} price {r['price']:>9,.2f}  units {r['units']:>6,}  unit cost {r['unit_cost']:>9,.2f}"
                  f"  stop {lv['stop']:,.2f}  +{10}% {lv['target1']:,.2f}  +{20}% {lv['target2']:,.2f}")
            for x in r["alerts"]:
                print("            " + x["text"])
        return 0
    if a.pcmd == "losers":
        rows = P.watchlist_status(a.data_dir)
        if a.json:
            print(json.dumps(rows, indent=1))
            return 0
        for w in rows:
            if "status" in w:
                extra = f"  {w['off_peak_pct']:+.1f}% from peak" if w["trail_level"] else ""
                if w.get("breakeven_gain_pct"):
                    extra += f"  needs +{w['breakeven_gain_pct']:.1f}% to break even"
                if w.get("loss_limit_note"):
                    extra += f"\n            LOSS LIMIT {w['loss_limit_pct']}%: {w['loss_limit_note']}"
                if w.get("price_note"):
                    extra += f"\n            REAL PRICE {w['real_price']:,.2f}: {w['price_note']}"
                for x in w.get("exit_signals", []):
                    extra += "\n            EXIT: " + x
                sig = w.get("tolerance_signals", []) + w.get("general_signs", [])
                if sig and w["light"] != "red":
                    extra += "\n            " + "; ".join(sig)
                for x in w.get("take_profit", []):
                    extra += "\n            TAKE PROFIT: " + x["text"]
                if w.get("accounts"):
                    extra += "\n            HELD IN: " + P.accounts_text(w["accounts"])
                print(f"{w['ticker']:<11} {(w.get('horizon') or '-')[:5]:<5} {w['light'].upper():<6} {w['status'].upper():<6} close {w['close']:>10,.2f}  cost {w['avg_cost']:>10,.2f}"
                      f" ({w['gain_pct']:+.1f}%)  {w['rule']} {w['trigger']:>10,.2f} ({w['gap_pct']:+.1f}%){extra}")
                continue
            flag = "BELOW TRIGGER" if w["breach"] else "above"
            print(f"{w['ticker']:<11} close {w['close']:>10,.2f}  trigger {w['trigger'] or 0:>10,.2f}  {flag} ({w['gap_pct']:+.1f}%)")
        ba = [b for b in P.buy_alerts(a.data_dir) if b["status"] != "waiting"]
        if ba:
            print("Buy levels:", "; ".join(b["text"] for b in ba))
        return 0
    s = P.refresh(a.date, a.data_dir, f)
    if a.json:
        print(json.dumps(s, indent=1, default=str))
        return 0
    pct = f" ({s['day_pl_pct'] * 100:+.2f}%)" if s.get("day_pl_pct") is not None else ""
    print(f"{s['date']} ({s['kind']}): value \u20a6{s['value']:,.0f}, day {_naira(s['day_pl'] or 0)}{pct}, gain \u20a6{s['gain']:,.0f}")
    print("Source:", s["source"])
    if s["upgraded"]:
        print("Upgraded to official:", ", ".join(s["upgraded"]))
    print("Up:  ", ", ".join(f"{t} {_naira(m)}" for t, m in s["up"]) or "-")
    print("Down:", ", ".join(f"{t} {_naira(m)}" for t, m in s["down"]) or "-")
    br = [w for w in s["watchlist"] if w["breach"]]
    print("Watchlist:", "; ".join(f"{w['ticker']} {w.get('status', '')} {w['close']} vs {w['trigger']}" for w in br)
          if br else "all within their triggers")
    if s["volume"]:
        print("Heavy volume:")
        for v in s["volume"]:
            print("  " + P.volume_line(v))
    ba = [b for b in s.get("buy_alerts", []) if b["status"] != "waiting"]
    if ba:
        print("Buy levels:", "; ".join(b["text"] for b in ba))
    if s.get("dividends"):
        from .dividends import summary_line
        print(summary_line(s["dividends"]))
    if s.get("checks"):
        from .checks import lines
        for x in lines(s["checks"]):
            print(x)
    return 0


def _entry() -> int:
    try:
        return main()
    except BrokenPipeError:  # e.g. `ngxprices fetch ... | head`
        import os
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == "__main__":
    sys.exit(_entry())
