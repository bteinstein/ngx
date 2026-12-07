"""Portfolio-wide checks from the Globfolio webinar review (owner's choices, 4-7 Dec 2026).

* item 3  ``losers_cap``: too many losers at once, plus a hold-or-sell card on each loser (``loser_card``);
* item 5  ``plan_status``: every lot bought from ``buy_plan.from`` needs a written plan (``plan`` in holdings.json);
* item 10 ``swap_candidates``: Oct-Dec, this year's big losers that are turning (all NGX stocks);
* item 11 ``sector_view``: weight per sector, a warning above ``concentration.bank_warn_pct`` in banks;
* item 12 ``vs_market``: a holding that fell over 20 days while the market rose (index rebuilt from market caps).

All information from the owner's own rules; nothing here buys or sells. Settings in ``rules.json``:
``losers_cap``, ``buy_plan``, ``swap``, ``concentration``, ``vs_market``.
The market tape (``market_tape.json``) keeps the last ``TAPE_DAYS`` trading days of every NGX stock (close,
value traded, market cap, previous close), written by each refresh, and the rebuilt all-share index.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
from pathlib import Path

TAPE_DAYS = 45
DEFAULTS = {
    "losers_cap": dict(loss_pct=10, max_share_pct=20, max_value_pct=10, sharp_fall_pct=20),
    "buy_plan": {"from": "2026-12-01",
                 "trade": dict(target_pct=30, sell_pct=50, stop_pct=15, review_weeks=8),
                 "invest": dict(loss_limit_pct=20, note="20% loss limit while earnings rise")},
    "swap": dict(months=[10, 11, 12], down_pct=30, min_value_ngn=10_000_000, avg_days=20, low_days=10),
    "concentration": dict(bank_warn_pct=25, bank_sectors=["Banking"]),
    "vs_market": dict(days=20),
}


def _load(data_dir, name, default):
    p = Path(data_dir) / name
    return json.loads(p.read_text()) if p.exists() else default


def settings(data_dir, rules: dict | None = None) -> dict:
    rules = rules if rules is not None else _load(data_dir, "rules.json", {})
    out = {}
    for k, v in DEFAULTS.items():
        got = rules.get(k) or {}
        out[k] = {**v, **got}
        if k == "buy_plan":
            for sub in ("trade", "invest"):
                out[k][sub] = {**v[sub], **(got.get(sub) or {})}
    return out


# ---------------------------------------------------------------- market tape and index (items 10, 12)

def save_tape(data_dir, date: str, rows: dict) -> None:
    """Keep the day's close, value, market cap and previous close of every NGX stock in ``market_tape.json``
    (last ``TAPE_DAYS`` days) and rebuild the all-share index. Days without market caps (live feed) keep only
    closes and values; the official upgrade later fills them in."""
    tape = _load(data_dir, "market_tape.json", {"days": {}})
    day = {}
    for t, r in rows.items():
        c = _num(r.get("close"))
        if c is None:
            continue
        day[t] = [c, _num(r.get("value_ngn")), _num(r.get("market_cap_ngn")), _num(r.get("prev_close"))]
    if not day:
        return
    tape["days"][date] = day
    tape["days"] = dict(sorted(tape["days"].items())[-TAPE_DAYS:])
    tape["index"] = _index(tape["days"])
    tape["note"] = ("Every NGX stock, last %d trading days: [close, value traded ₦, market cap ₦, previous close]. "
                    "index = all-share index rebuilt from market caps (cap-weighted price change each day, chained "
                    "from 1000 on the first day with caps); NGX's own ASI level differs but moves the same way." % TAPE_DAYS)
    (Path(data_dir) / "market_tape.json").write_text(json.dumps(tape, separators=(",", ":")) + "\n")


def _num(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _index(days: dict) -> dict:
    out, level = {}, None
    for d, rows in sorted(days.items()):
        now = prev = 0.0
        for c, _, cap, pc in rows.values():
            if cap and c and pc:
                now += cap
                prev += cap * pc / c
        if not prev:
            continue
        level = 1000.0 if level is None else level * now / prev
        out[d] = round(level, 4)
    return out


def vs_market(hist: list[dict], index: dict, date: str, days: int = 20) -> dict | None:
    """Item 12: a holding's change over ``days`` trading days against the rebuilt index. ``hist``: its dated
    rows (dividend-adjusted), oldest first. Returns the changes and ``sign`` when it fell while the market rose."""
    dates = [d for d in sorted(index) if d <= date]
    if len(dates) <= days or dates[-1] != date:
        return None
    base = dates[-days - 1]
    px = {r["date"]: float(r["close"]) for r in hist if r.get("close") not in (None, "")}
    before = [d for d in px if d <= base]
    if date not in px or not before:
        return None
    mine = px[date] / px[max(before)] - 1
    mkt = index[date] / index[base] - 1
    out = dict(stock_pct=round(mine * 100, 1), market_pct=round(mkt * 100, 1), since=base)
    if mine < 0 < mkt:
        out["sign"] = f"weak vs the market: {mine * 100:+.1f}% over {days} days while the market rose {mkt * 100:+.1f}%"
    return out


# ---------------------------------------------------------------- item 3: losers cap and cards

def losers_cap(rows: list[dict], data_dir, date: str, rules: dict | None = None) -> dict:
    """Item 3: warn when more than ``max_share_pct`` of holdings are ``loss_pct`` or more below cost, or losers
    are more than ``max_value_pct`` of the portfolio. Each loser (all of them when the warning is on, else only
    those past their loss limit) gets a hold-or-sell card from its fundamentals."""
    cfg = settings(data_dir, rules)["losers_cap"]
    held = [r for r in rows if r.get("ticker") and r.get("gain_pct") is not None]
    losers = [r for r in held if r["gain_pct"] <= -cfg["loss_pct"]]
    share = len(losers) / len(held) * 100 if held else 0
    value = sum(r.get("weight_pct") or 0 for r in losers)
    why = []
    if share > cfg["max_share_pct"]:
        why.append(f"{len(losers)} of {len(held)} holdings ({share:.0f}%) are {cfg['loss_pct']}%+ below cost (cap {cfg['max_share_pct']}%)")
    if value > cfg["max_value_pct"]:
        why.append(f"losers are {value:.1f}% of the portfolio (cap {cfg['max_value_pct']}%)")
    on = bool(why)
    carded = losers if on else [r for r in held if r.get("status") == "loser"]
    results = _load(data_dir, "company_results.json", [])
    cards = [loser_card(r, results, data_dir, date, cfg) for r in sorted(carded, key=lambda r: r["gain_pct"])]
    return dict(on=on, why=why, count=len(losers), holdings=len(held), share_pct=round(share, 1),
                value_pct=round(value, 2), tickers=[r["ticker"] for r in sorted(losers, key=lambda r: r["gain_pct"])],
                cards=cards)


def loser_card(r: dict, results: list, data_dir, date: str, cfg: dict) -> dict:
    """Hold / Sell / Your call from the stored results: Sell if the company made a loss or EPS fell in both of the
    last 2 reports; Hold if the latest EPS rose and neither report fell more than ``sharp_fall_pct``; else your call."""
    from .portfolio import eps_view
    v = eps_view(results, r["ticker"])
    last2 = v["pairs"][:2]
    earnings = [f"{d['period']} ₦{d['eps']:,.2f} vs ₦{d['prior']:,.2f} ({'down' if d['fell'] else 'up'}"
                + (f" {abs(d['growth_pct']):.0f}%" if d.get("growth_pct") is not None else "") + ")" for d in last2]
    loss = bool(last2) and last2[0]["eps"] < 0
    sharp = any(d["prior"] and d["prior"] > 0 and (d["eps"] / d["prior"] - 1) * 100 <= -cfg["sharp_fall_pct"] for d in last2)
    if not last2:
        verdict, reason = "your call", "no year-on-year results on record"
    elif loss or all(d["fell"] for d in last2):
        verdict, reason = "sell", ("the company made a loss" if loss else
                                   "earnings fell in both of the last 2 reports" if len(last2) == 2 else
                                   "earnings fell in the only report on record")
    elif not last2[0]["fell"] and not sharp:
        verdict, reason = "hold", "latest earnings are up and no report fell sharply"
    else:
        verdict, reason = "your call", "mixed: " + ("a report fell sharply" if sharp else "the latest earnings fell")
    yr_ago = (dt.date.fromisoformat(date) - dt.timedelta(days=365)).isoformat()
    divs = [a for a in _load(data_dir, "corporate_actions.json", [])
            if a.get("ticker") == r["ticker"] and a.get("type") == "dividend" and yr_ago < a["ex_date"] <= date]
    meta = _load(data_dir, "dividend_meta.json", {}).get(r["ticker"], {})
    paid = bool(divs) or (meta.get("last_exdiv_date") or "") > yr_ago
    heavy = [s for s in (r.get("general_signs") or []) if s.startswith("fell on heavy volume")]
    return dict(ticker=r["ticker"], horizon=r.get("horizon"), gain_pct=r["gain_pct"], weight_pct=r.get("weight_pct"),
                breakeven_gain_pct=r.get("breakeven_gain_pct"), status=r.get("status"), earnings=earnings,
                pe=r.get("pe"), dividend_last_year=paid, selling_pressure=heavy, verdict=verdict, reason=reason)


# ---------------------------------------------------------------- item 5: a plan for every buy

def plan_status(data_dir, rules: dict | None = None) -> list[dict]:
    """Item 5: lots bought on or after ``buy_plan.from`` without a written ``plan`` (trade lots are planned in
    trades.json). The defaults for its term apply until the owner writes one."""
    cfg = settings(data_dir, rules)["buy_plan"]
    out = []
    for h in _load(data_dir, "holdings.json", []):
        if h.get("trade") or (h.get("bought_from") or "") < cfg["from"]:
            continue
        p = h.get("plan") or {}
        if p.get("reason") or p.get("target_pct") or p.get("stop_pct"):
            continue
        hz = h.get("horizon")
        if hz == "short":
            d = cfg["trade"]
            default = (f"+{d['target_pct']}% sell {d['sell_pct']}%, {d['stop_pct']}% stop, review at {d['review_weeks']} weeks")
        else:
            default = cfg["invest"]["note"]
        out.append(dict(id=h["id"], ticker=h["ticker"], account=h["account"], units=h["units"], bought_from=h.get("bought_from"),
                        horizon=hz, default=default,
                        text=f"{h['ticker']} {h['units']:,} ({h['account']}, bought {h.get('bought_from')}): no plan; "
                             f"until you write one: {'short' if hz == 'short' else 'long'} term, {default}"))
    return out


# ---------------------------------------------------------------- item 10: year-end swap candidates

def year_end_closes(data_dir, year: int, fetch=True) -> dict:
    """Closes of every stock on ``year``'s last trading day (``year_end_closes.json``; fetched once if missing)."""
    p = Path(data_dir) / "year_end_closes.json"
    book = _load(data_dir, "year_end_closes.json", {})
    got = book.get(str(year))
    if got or not fetch:
        return (got or {}).get("closes", {})
    from .portfolio import fetch_day
    d = dt.date(year, 12, 31)
    for _ in range(10):
        if d.weekday() < 5:
            try:
                day = fetch_day(d.isoformat())
                closes = {t: _num(r.get("close")) for t, r in day["rows"].items() if _num(r.get("close"))}
                if day["date"] == d.isoformat() and closes:
                    book[str(year)] = dict(date=d.isoformat(), source=day["label"], closes=closes)
                    p.write_text(json.dumps(book, indent=1, sort_keys=True) + "\n")
                    return closes
            except Exception:  # noqa: BLE001 - holiday or not published: try the day before
                pass
        d -= dt.timedelta(days=1)
    return {}


def swap_candidates(data_dir, date: str, rules: dict | None = None, fetch=True) -> dict | None:
    """Item 10 (Oct-Dec only): stocks down ``down_pct``+ since last year end that are turning: ₦``min_value_ngn``+
    traded a day on average, a close above the ``avg_days`` average, and a higher low (lowest close of the last
    ``low_days`` days above the lowest of the ``low_days`` before). Latest results are checked by hand."""
    cfg = settings(data_dir, rules)["swap"]
    if int(date[5:7]) not in cfg["months"]:
        return None
    tape = _load(data_dir, "market_tape.json", {"days": {}})["days"]
    days = [d for d in sorted(tape) if d <= date]
    if not days:
        return dict(date=date, candidates=[], losers=[], note="no market tape yet")
    ye = year_end_closes(data_dir, int(date[:4]) - 1, fetch)
    held = {h["ticker"] for h in _load(data_dir, "holdings.json", [])}
    results = _load(data_dir, "company_results.json", [])
    out, losers = [], []
    n, k = cfg["avg_days"], cfg["low_days"]
    for t, (c, *_rest) in tape[days[-1]].items():
        y = ye.get(t)
        if not y or c / y - 1 > -cfg["down_pct"] / 100:
            continue
        cl = [tape[d][t][0] for d in days if t in tape[d]]
        val = [tape[d][t][1] or 0 for d in days[-n:] if t in tape[d]]
        avg = sum(cl[-n:]) / len(cl[-n:])
        avg_val = sum(val) / len(val) if val else 0
        higher_low = len(cl) >= 2 * k and min(cl[-k:]) > min(cl[-2 * k:-k])
        tests = dict(liquid=avg_val >= cfg["min_value_ngn"], above_avg=c > avg, higher_low=higher_low)
        row = dict(ticker=t, held=t in held, ytd_pct=round((c / y - 1) * 100, 1), close=c, avg=round(avg, 2),
                   avg_value_ngn=round(avg_val), **tests, passes=all(tests.values()))
        if row["passes"]:
            from .portfolio import eps_view
            v = eps_view(results, t)
            row["results"] = (f"{v['pairs'][0]['period']} EPS {v['pairs'][0]['growth_pct']:+.0f}%"
                              if v["pairs"] and v["pairs"][0].get("growth_pct") is not None else "check latest results")
            out.append(row)
        losers.append(row)
    return dict(date=date, since=f"{int(date[:4]) - 1}-12-31", candidates=sorted(out, key=lambda r: r["ytd_pct"]),
                losers=sorted(losers, key=lambda r: r["ytd_pct"]),
                note=f"{len(losers)} stocks down {cfg['down_pct']}%+ this year; {len(out)} pass all three tests.")


# ---------------------------------------------------------------- item 11: sectors

def sector_view(data_dir, rows: list[dict], prices: dict | None = None, rules: dict | None = None) -> dict:
    """Item 11: value and weight per sector (all lots, trade lots included), with a warning when banks pass
    ``bank_warn_pct``."""
    cfg = settings(data_dir, rules)["concentration"]
    px = {r["ticker"]: (r.get("real_price") or r.get("close")) for r in rows if r.get("ticker")}
    for t, p in (prices or {}).items():
        px.setdefault(t, p.get("price"))
    val, names = collections.Counter(), collections.defaultdict(set)
    for h in _load(data_dir, "holdings.json", []):
        p = px.get(h["ticker"])
        if p:
            s = h.get("sector") or "Other"
            val[s] += h["units"] * p
            names[s].add(h["ticker"])
    total = sum(val.values()) or 1
    sectors = [dict(sector=s, value=round(v), weight_pct=round(v / total * 100, 1), tickers=sorted(names[s]))
               for s, v in val.most_common()]
    bank = round(sum(x["weight_pct"] for x in sectors if x["sector"] in cfg["bank_sectors"]), 1)
    warn = (f"banks are {bank:.1f}% of the portfolio (warning above {cfg['bank_warn_pct']}%)"
            if bank > cfg["bank_warn_pct"] else None)
    return dict(sectors=sectors, bank_pct=bank, bank_warn_pct=cfg["bank_warn_pct"], warning=warn,
                bank_room_ngn=round(max(0.0, cfg["bank_warn_pct"] / 100 * total - bank / 100 * total)),
                bank_tickers=sorted({t for x in sectors if x["sector"] in cfg["bank_sectors"] for t in x["tickers"]}))


def report(data_dir, date: str, rows: list[dict], prices: dict | None = None, fetch=True) -> dict:
    """All the checks for a refresh or the dashboard."""
    rules = _load(data_dir, "rules.json", {})
    rows = [r for r in rows if r.get("ticker")]
    guard = lambda fn: _guard(fn)  # noqa: E731
    return dict(losers_cap=guard(lambda: losers_cap(rows, data_dir, date, rules)),
                plans=guard(lambda: plan_status(data_dir, rules)),
                sectors=guard(lambda: sector_view(data_dir, rows, prices, rules)),
                swap=guard(lambda: swap_candidates(data_dir, date, rules, fetch)))


def _guard(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - one failed check must not stop the refresh
        return {"error": f"{type(e).__name__}: {e}"}


def lines(c: dict) -> list[str]:
    """Short report lines for the refresh."""
    out = []
    lc = c.get("losers_cap") or {}
    if lc.get("on"):
        out.append("LOSERS CAP: " + "; ".join(lc["why"]) + ". Hold or sell: " + ", ".join(
            f"{x['ticker']} {x['verdict'].upper()}" for x in lc["cards"]))
    elif lc.get("cards"):
        out.append("Past the loss limit: " + ", ".join(f"{x['ticker']} {x['verdict'].upper()}" for x in lc["cards"]))
    plans = c.get("plans")
    for p in plans if isinstance(plans, list) else []:
        out.append("NO PLAN: " + p["text"])
    sv = c.get("sectors") or {}
    if sv.get("warning"):
        out.append("BANKS: " + sv["warning"])
    sw = c.get("swap")
    if sw and not sw.get("error"):
        out.append("Year-end swap: " + sw["note"] + (" " + ", ".join(
            f"{x['ticker']} ({x['ytd_pct']:+.0f}%, {x['results']})" for x in sw["candidates"]) if sw["candidates"] else ""))
    for k in ("losers_cap", "plans", "sectors", "swap"):
        if isinstance(c.get(k), dict) and c[k].get("error"):
            out.append(f"{k} check failed: {c[k]['error']}")
    return out
