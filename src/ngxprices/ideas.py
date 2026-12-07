"""Buy and sell ideas, and the ₦2.2M plan's progress, from the data in data/.

* ``sell_ideas``: every holding where the owner's sell rules (``portfolio.rules_status``) or a short-term
  trade (``trades.trade_status``) call for action: exit, sell part, take profit or review. Each idea says
  which account the units sit in.
* ``buy_ideas``: the owner's open buy list (``data/buy_list.json``) checked against the latest prices:
  ``buy`` (level met), ``near`` (within ``near_pct``) or ``wait``.
* ``plan_status``: each line of the ₦2.2M plan (``data/plan_2_2M.json``) with what was bought for it (its
  ``buys`` transaction ids), what that is worth now, and where the open lines stand against their levels.

Information for the owner's own decisions, not advice.
"""
from __future__ import annotations

import json
import math

from . import portfolio as P

FEE = 0.02
SELL_RANK = {"exit": 0, "trade": 1, "trim": 2, "profit": 3, "review": 4}
SELL_LABEL = {"exit": "Exit", "trade": "Trade alert", "trim": "Sell part", "profit": "Take profit", "review": "Review"}
TRADE_SELL = {"stop": "exit", "target2": "profit", "target1": "profit", "protect": "trim", "review": "review"}


def _load(data_dir, name, default=None):
    p = P._p(data_dir, name)
    return json.loads(p.read_text()) if p.exists() else default


def _prices(data_dir) -> dict:
    pf = P.latest_prices_file(data_dir)
    return {r["ticker"]: r for r in json.loads(pf.read_text())} if pf else {}


def _accounts(data_dir) -> dict:
    return {a["account"]: a.get("short") or a["account"] for a in _load(data_dir, "accounts.json", [])}


def sell_ideas(data_dir="data", status: list[dict] | None = None, trades: list[dict] | None = None) -> list[dict]:
    status = status if status is not None else P.rules_status(data_dir)
    if trades is None:
        from .trades import trade_status
        trades = trade_status(data_dir)
    short = _accounts(data_dir)
    lots = {}
    for h in _load(data_dir, "holdings.json", []):
        if not h.get("trade"):
            lots.setdefault(h["ticker"], []).append(h)
    out = []
    for s in status:
        if not s.get("ticker") or s.get("real_price") is None:
            continue
        exits = s.get("exit_signals") or []
        earn = [x for x in exits if x.startswith("earnings stop")]
        tp = [x["text"] for x in s.get("take_profit") or []]
        reasons, kind = [], None
        if s["status"] == "loser":
            kind = "exit"
            reasons.append(f"{s['gain_pct']:+.0f}% on cost: past your 20% loss limit (₦{s['loss_level']:,.2f})")
        if earn:
            kind = kind or "exit"
            reasons += earn
        if s["status"] == "trail":
            kind = kind or "trim"
            reasons.append(f"{s['off_peak_pct']:+.0f}% from its peak ₦{s['peak']:,.2f}: below the trail ₦{s['trail_level']:,.2f}")
        if tp:
            kind = kind or "profit"
            reasons += tp
        rest = [x for x in exits if x not in earn]
        if rest:
            kind = kind or "review"
            reasons += rest
        if not kind:
            continue
        units = sum(h["units"] for h in lots.get(s["ticker"], []))
        where = ", ".join(f"{short.get(h['account'], h['account'])} {h['units']:,.0f}" for h in lots.get(s["ticker"], []))
        if s.get("price_note"):
            reasons.append("real price ₦{:,.2f}: {}".format(s["real_price"], s["price_note"]))
        if s.get("max_units_day"):
            reasons.append(f"thin market: sell at most about {s['max_units_day']:,} a day")
        out.append(dict(ticker=s["ticker"], kind=kind, action=SELL_LABEL[kind], light=s.get("light"), horizon=s.get("horizon"),
                        price=s["real_price"], close=s.get("close"), avg_cost=s["avg_cost"], gain_pct=s["gain_pct"],
                        units=units, value=round(units * s["real_price"], 2), weight_pct=s.get("weight_pct"),
                        where=where, reasons=reasons, source="rules"))
    for t in trades or []:
        if t.get("error") or t.get("status") != "open":
            continue
        al = [a for a in t.get("alerts", []) if a["kind"] in TRADE_SELL]
        if not al:
            continue
        kind = min((TRADE_SELL[a["kind"]] for a in al), key=SELL_RANK.get)
        out.append(dict(ticker=t["ticker"], kind=kind, action=f"Trade: {SELL_LABEL[kind].lower()}", light=None, horizon="trade",
                        price=t["price"], close=t.get("close"), avg_cost=t["unit_cost"], gain_pct=t.get("net_pl_pct"),
                        units=t["units"], value=round(t["units"] * t["price"], 2), weight_pct=None,
                        where=f"{short.get(t.get('account'), t.get('account'))} {t['units']:,} (trade {t['id']})",
                        reasons=[a["text"] for a in al], source="trade"))
    return sorted(out, key=lambda r: (SELL_RANK[r["kind"]], -r["value"]))


def check_buy(item: dict, price: float | None, cfg: dict) -> dict:
    """State of one buy-list item at ``price``: buy / near / wait, with a one-line reason and the units the amount buys."""
    lim_pct, wait_pct, near_pct = cfg.get("buy_limit_pct", 1), cfg.get("wait_if_up_pct", 5), cfg.get("near_pct", 3)
    if price is None:
        return dict(state="no price", text="no price yet", units=None, pay=None, gap_pct=None)
    kind, lim, lvl = item["kind"], item.get("limit"), item.get("level")
    res = []
    if kind in ("limit", "limit_or_close_above") and lim:
        gap = (price / lim - 1) * 100
        if price <= lim * (1 + lim_pct / 100):
            res.append(("buy", f"₦{price:,.2f} is at or below the ₦{lim:,.2f} limit: buy with a limit of ₦{min(price, lim):,.2f}", min(price, lim), gap))
        elif gap >= wait_pct:
            res.append(("wait", f"{gap:.1f}% above the ₦{lim:,.2f} limit: wait", lim, gap))
        else:
            res.append(("near", f"{gap:.1f}% above the ₦{lim:,.2f} limit", lim, gap))
    if kind in ("close_above", "limit_or_close_above") and lvl:
        gap = (price / lvl - 1) * 100
        if price > lvl:
            res.append(("buy", f"closed above ₦{lvl:,.2f} ({gap:+.1f}%): buy-stop met", price, gap))
        elif -gap <= near_pct:
            res.append(("near", f"{-gap:.1f}% below the ₦{lvl:,.2f} buy-stop (needs a close above)", lvl, gap))
        else:
            res.append(("wait", f"{-gap:.1f}% to go to a close above ₦{lvl:,.2f}", lvl, gap))
    order = {"buy": 0, "near": 1, "wait": 2}
    state, text, pay, gap = min(res, key=lambda r: order[r[0]])
    if len(res) > 1:
        text = " · ".join(r[1] for r in sorted(res, key=lambda r: order[r[0]]))
    units = math.floor(item["amount"] / (pay * (1 + FEE))) if item.get("amount") and pay else None
    return dict(state=state, text=text, units=units, pay=round(pay, 2), gap_pct=round(gap, 2))


def buy_ideas(data_dir="data", status: list[dict] | None = None, prices: dict | None = None) -> list[dict]:
    bl = _load(data_dir, "buy_list.json", {}) or {}
    prices = prices if prices is not None else _prices(data_dir)
    status = status if status is not None else P.rules_status(data_dir)
    st = {s["ticker"]: s for s in status if s.get("ticker")}
    short = _accounts(data_dir)
    out = []
    for it in bl.get("items", []):
        if it.get("status", "open") != "open":
            continue
        p = prices.get(it["ticker"]) or {}
        px = p.get("price")
        s = st.get(it["ticker"], {})
        r = check_buy(it, px, bl)
        cautions = []
        if s.get("light") in ("red", "amber"):
            why = (s.get("exit_signals") or s.get("tolerance_signals") or [f"{s['gain_pct']:+.0f}% on your cost"])[0]
            cautions.append(f"your holding is {s['light']} on your sell rules: {why} (avg cost ₦{s['avg_cost']:,.2f})")
        if s.get("price_note"):
            cautions.append("thin market: " + s["price_note"])
        if not it.get("stop") and not it.get("targets") and not it.get("reason_to_hold"):
            cautions.append("no exit plan yet: write a stop and target (trade) or a reason to hold (investment) before buying")
        out.append(dict(it, **r, price=px, chg_1d_pct=p.get("chg_1d_pct"), chg_7d_pct=p.get("chg_7d_pct"),
                        account_short=short.get(it.get("account"), it.get("account")), held=bool(s),
                        light=s.get("light"), avg_cost=s.get("avg_cost"), weight_pct=s.get("weight_pct"), pe=s.get("pe"),
                        cautions=cautions))
    order = {"buy": 0, "near": 1, "wait": 2, "no price": 3}
    return sorted(out, key=lambda r: (order[r["state"]], abs(r["gap_pct"] or 1e9)))


def plan_status(data_dir="data", prices: dict | None = None) -> dict:
    plan = _load(data_dir, "plan_2_2M.json", []) or []
    prices = prices if prices is not None else _prices(data_dir)
    tx = {t["id"]: t for t in _load(data_dir, "transactions.json", [])}
    rows = []
    for p in plan:
        buys = [tx[i] for i in p.get("buys", []) if i in tx]
        units = sum(t["units"] for t in buys if str(t["side"]).lower() == "buy")
        spent = round(sum(t["total"] for t in buys if str(t["side"]).lower() == "buy"), 2)
        px = (prices.get(p.get("ticker")) or {}).get("price")
        value = round(units * px, 2) if px is not None and units else None
        trig = p.get("trigger")
        if buys:
            state = "Bought"
        elif p.get("ticker") in (None, "CASH"):
            state = "Cash"
        elif trig:
            state = "Triggered" if px is not None and px > trig else "Waiting"
        else:
            state = "Not bought"
        rows.append(dict(p, units=units, spent=spent, avg_price=round(sum(t["units"] * t["price"] for t in buys) / units, 2) if units else None,
                         price=px, value=value, pl=round(value - spent, 2) if value is not None else None,
                         pl_pct=round((value / spent - 1) * 100, 2) if value and spent else None,
                         gap_pct=round((px / trig - 1) * 100, 2) if px is not None and trig else None, state=state,
                         bought=[dict(id=t["id"], date=t["date"], units=t["units"], price=t["price"], total=t["total"]) for t in buys]))
    planned = sum(r["amount"] or 0 for r in rows)
    spent = sum(r["spent"] for r in rows)
    value = sum(r["value"] or 0 for r in rows)
    bought_planned = sum(r["amount"] or 0 for r in rows if r["state"] == "Bought")
    return dict(rows=rows, planned=planned, spent=round(spent, 2), value=round(value, 2), pl=round(value - spent, 2),
                pl_pct=round((value / spent - 1) * 100, 2) if spent else None, unspent=round(planned - bought_planned, 2),
                since=min((r.get("since") for r in rows if r.get("since")), default=None))
