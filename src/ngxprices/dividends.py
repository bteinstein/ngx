"""Dividends: what the portfolio received, the cash waiting to be reinvested, and where to put it.

Owner's choice (4-7 Dec 2026, webinar lesson "long term means dividends reinvested"):
* dividends keep going to his bank (registrar e-dividend mandate); he reinvests BY HAND,
  once a quarter or earlier once the cash waiting reaches ``threshold_ngn`` (₦100K), so ~2% fees stay small;
* total return = price gain + dividends received (net of 10% withholding tax);
* a long-term holding with no dividend in ``no_dividend_years`` (3) is flagged;
* each refresh shows the cash waiting and the best long-term candidates to add to.

Estimates come from the dividends in ``corporate_actions.json`` (per-share amount and ex-date) times the
units held before the ex-date. The owner confirms real amounts from bank alerts or registrar emails
(``dividends.json`` → ``confirmed``) and records each reinvestment (``reinvested``).
Settings: ``rules.json`` → ``dividends``. The latest NGX dividend metadata per stock (last ex-date,
payment date, amounts) is kept in ``dividend_meta.json`` by each refresh.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

DIV_DEFAULTS = dict(tax_pct=10, threshold_ngn=100_000, no_dividend_years=3, reinvest_from="2026-12-07", candidates=3)
META_FIELDS = ("last_exdiv_date", "div_paid_date", "div_interim", "div_final", "last_exscrip_date")


def _load(data_dir, name, default):
    p = Path(data_dir) / name
    return json.loads(p.read_text()) if p.exists() else default


def settings(data_dir) -> dict:
    return {**DIV_DEFAULTS, **(_load(data_dir, "rules.json", {}).get("dividends") or {})}


def save_meta(data_dir, rows: dict, date: str, tickers) -> None:
    """Keep NGX's latest dividend fields (from a day's rows) for ``tickers`` in ``dividend_meta.json``."""
    p = Path(data_dir) / "dividend_meta.json"
    meta = _load(data_dir, "dividend_meta.json", {})
    changed = False
    for t in tickers:
        r = rows.get(t) or {}
        got = {k: r.get(k) for k in META_FIELDS if r.get(k) not in (None, "")}
        if got:
            new = dict(got, as_of=date)
            if {k: v for k, v in meta.get(t, {}).items() if k != "as_of"} != got:
                meta[t] = new
                changed = True
    if changed:
        p.write_text(json.dumps(dict(sorted(meta.items())), indent=1, ensure_ascii=False) + "\n")


def _quarter_end(d: str) -> str:
    y, m = int(d[:4]), int(d[5:7])
    q = (m - 1) // 3 + 1
    end = dt.date(y + (q == 4), (q * 3) % 12 + 1, 1) - dt.timedelta(days=1)
    return end.isoformat()


def received(data_dir, date: str) -> list[dict]:
    """Every dividend the current holdings earned up to ``date``: one row per ticker and ex-date.

    Units = the lots bought before the ex-date (``bought_from``; a lot without one counts as held), plus
    units sold on or after the ex-date (``transactions.json``). Net = gross less ``tax_pct``. A row in
    ``dividends.json`` → ``confirmed`` (same ticker and ex-date) replaces the estimate."""
    cfg = settings(data_dir)
    lots = _load(data_dir, "holdings.json", [])
    tx = _load(data_dir, "transactions.json", [])
    meta = _load(data_dir, "dividend_meta.json", {})
    conf = {(c["ticker"], c["ex_date"]): c for c in (_load(data_dir, "dividends.json", {}).get("confirmed") or [])}
    out = []
    for a in _load(data_dir, "corporate_actions.json", []):
        if a.get("type") != "dividend" or a["ex_date"] > date:
            continue
        t, ex = a["ticker"], a["ex_date"]
        units = sum(h["units"] for h in lots if h["ticker"] == t and (h.get("bought_from") or "0000") < ex)
        units += sum(x["units"] for x in tx if x["ticker"] == t and str(x["side"]).lower() == "sell" and x["date"] >= ex)
        if units <= 0:
            continue
        gross = units * a["amount"]
        m = meta.get(t, {})
        paid = m.get("div_paid_date") if m.get("last_exdiv_date") == ex else None
        row = dict(ticker=t, ex_date=ex, per_share=a["amount"], units=units, gross_ngn=round(gross, 2),
                   net_ngn=round(gross * (1 - cfg["tax_pct"] / 100), 2), paid_date=paid,
                   pending=bool(paid and paid > date), confirmed=False)
        c = conf.get((t, ex))
        if c:
            row.update(net_ngn=c["amount_ngn"], confirmed=True, note=c.get("note"))
        out.append(row)
    return sorted(out, key=lambda r: (r["ex_date"], r["ticker"]))


def _eps_rising(results, ticker) -> bool | None:
    from .portfolio import eps_view
    v = eps_view(results, ticker)
    return (not v["pairs"][0]["fell"]) if v["pairs"] else None


def status(data_dir, date: str, rows: list[dict]) -> dict:
    """Dividend view for the refresh and dashboard. ``rows`` are ``rules_status`` rows (for prices, weights).

    * ``by_ticker``: net dividends per held stock (this calendar year and since bought) and total return;
    * ``waiting``: net dividends with ex-date on or after ``reinvest_from``, already paid, less what was
      reinvested; ``pending``: declared but not paid yet;
    * ``due``: reinvest now when ``waiting`` ≥ ``threshold_ngn`` or a calendar quarter has ended since the
      oldest dividend still waiting;
    * ``candidates``: long-term holdings with earnings rising, a dividend in the last 12 months, not red and
      under the size cap, ranked by trailing dividend yield (add-on zone first);
    * ``no_dividend``: long-term holdings with no dividend in ``no_dividend_years`` (from NGX's last ex-date)."""
    cfg = settings(data_dir)
    rec = received(data_dir, date)
    book = _load(data_dir, "dividends.json", {})
    reinvested = sum(float(x.get("amount_ngn") or 0) for x in book.get("reinvested") or [])
    since = book.get("reinvest_from") or cfg["reinvest_from"]
    new = [r for r in rec if r["ex_date"] >= since]
    paid = [r for r in new if not r["pending"]]
    waiting = round(max(0.0, sum(r["net_ngn"] for r in paid) - reinvested), 2)
    pending = round(sum(r["net_ngn"] for r in new if r["pending"]), 2)
    due, why = False, None
    if waiting >= cfg["threshold_ngn"]:
        due, why = True, f"₦{waiting:,.0f} waiting (≥ ₦{cfg['threshold_ngn']:,.0f})"
    elif waiting > 0 and paid:
        # oldest dividend not yet covered by reinvestments
        left, oldest = reinvested, None
        for r in paid:
            if left >= r["net_ngn"]:
                left -= r["net_ngn"]
                continue
            oldest = r
            break
        if oldest and date > _quarter_end(oldest["ex_date"]):
            due, why = True, f"quarter ended {_quarter_end(oldest['ex_date'])}"

    year = date[:4]
    by = {}
    for r in rec:
        b = by.setdefault(r["ticker"], dict(ticker=r["ticker"], net_this_year=0.0, net_total=0.0, last_ex=None))
        b["net_total"] += r["net_ngn"]
        if r["ex_date"][:4] == year:
            b["net_this_year"] += r["net_ngn"]
        b["last_ex"] = r["ex_date"]
    st = {r["ticker"]: r for r in rows if r.get("ticker")}
    units, cost = {}, {}
    for h in _load(data_dir, "holdings.json", []):
        units[h["ticker"]] = units.get(h["ticker"], 0) + h["units"]
        cost[h["ticker"]] = cost.get(h["ticker"], 0) + h["units"] * h["unit_cost"]
    for t, b in by.items():
        b["net_this_year"], b["net_total"] = round(b["net_this_year"], 2), round(b["net_total"], 2)
        r = st.get(t)
        px = (r or {}).get("real_price") or (r or {}).get("close")
        if px and cost.get(t):
            b["total_return_pct"] = round((units[t] * px + b["net_total"] - cost[t]) / cost[t] * 100, 2)
            b["price_return_pct"] = round((units[t] * px - cost[t]) / cost[t] * 100, 2)

    results = _load(data_dir, "company_results.json", [])
    yr_ago = (dt.date.fromisoformat(date) - dt.timedelta(days=365)).isoformat()
    per_share = {}
    for a in _load(data_dir, "corporate_actions.json", []):
        if a.get("type") == "dividend" and yr_ago < a["ex_date"] <= date:
            per_share[a["ticker"]] = per_share.get(a["ticker"], 0) + a["amount"]
    cap = (_load(data_dir, "rules.json", {}).get("take_profit") or {}).get("size_cap_pct", 15)
    cands = []
    for t, r in st.items():
        px = r.get("real_price") or r.get("close")
        if r.get("horizon") != "long" or not px or t not in per_share or r.get("light") == "red":
            continue
        if (r.get("weight_pct") or 0) >= cap or _eps_rising(results, t) is not True:
            continue
        cands.append(dict(ticker=t, yield_pct=round(per_share[t] / px * 100, 2), price=px,
                          gain_pct=r.get("gain_pct"), weight_pct=r.get("weight_pct"),
                          add_on_zone=bool(r.get("add_on_zone"))))
    cands.sort(key=lambda c: (not c["add_on_zone"], -c["yield_pct"]))
    try:  # item 11: mark bank adds that would take banks past the warning level
        from .checks import sector_view
        sv = sector_view(data_dir, rows)
        for c in cands:
            if c["ticker"] in sv["bank_tickers"] and max(waiting, cfg["threshold_ngn"]) > sv["bank_room_ngn"]:
                c["bank_cap_note"] = f"would take banks past {sv['bank_warn_pct']}% (now {sv['bank_pct']:.1f}%)"
    except Exception:  # noqa: BLE001
        pass

    meta = _load(data_dir, "dividend_meta.json", {})
    cutoff = (dt.date.fromisoformat(date) - dt.timedelta(days=round(365.25 * cfg["no_dividend_years"]))).isoformat()
    nodiv = []
    for t, r in sorted(st.items()):
        if r.get("horizon") != "long":
            continue
        last = max([x for x in (meta.get(t, {}).get("last_exdiv_date"), (by.get(t) or {}).get("last_ex")) if x], default=None)
        if not last or last < cutoff:
            nodiv.append(dict(ticker=t, last_exdiv_date=last))
    return dict(date=date, reinvest_from=since, threshold_ngn=cfg["threshold_ngn"], waiting_ngn=waiting,
                pending_ngn=pending, reinvested_ngn=round(reinvested, 2), due=due, due_reason=why,
                new=new, by_ticker=sorted(by.values(), key=lambda b: -b["net_this_year"]),
                total_this_year=round(sum(b["net_this_year"] for b in by.values()), 2),
                candidates=cands[:cfg["candidates"]], no_dividend=nodiv)


def summary_line(s: dict) -> str:
    """One report line, e.g. 'Dividends: ₦12,400 waiting to reinvest (₦100,000 or quarter end); add to SEPLAT, ...'."""
    txt = f"Dividends: ₦{s['waiting_ngn']:,.0f} waiting to reinvest"
    if s["pending_ngn"]:
        txt += f" (+₦{s['pending_ngn']:,.0f} declared, not paid yet)"
    txt += f". REINVEST NOW: {s['due_reason']}" if s["due"] else \
        f" (reinvest at ₦{s['threshold_ngn']:,.0f} or the quarter end)"
    if s["candidates"]:
        txt += "; best long-term adds: " + ", ".join(
            f"{c['ticker']} ({c['yield_pct']:.1f}% yield{', add-on zone' if c['add_on_zone'] else ''}"
            f"{'; ' + c['bank_cap_note'] if c.get('bank_cap_note') else ''})" for c in s["candidates"])
    return txt
