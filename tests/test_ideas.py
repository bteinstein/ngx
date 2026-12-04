import json

from ngxprices import ideas as I
from ngxprices import portfolio as P

from test_portfolio import data  # noqa: F401  (fixture)

CFG = {"buy_limit_pct": 1, "wait_if_up_pct": 5, "near_pct": 3}


def test_check_buy_states():
    lim = {"kind": "limit", "limit": 13, "amount": 90000}
    assert I.check_buy(lim, 11.8, CFG)["state"] == "buy"
    assert I.check_buy(lim, 13.1, CFG)["state"] == "buy"  # within 1% above the limit
    assert I.check_buy(lim, 13.5, CFG)["state"] == "near"
    assert I.check_buy(lim, 14.0, CFG)["state"] == "wait"
    stop = {"kind": "close_above", "level": 17, "amount": 128000}
    assert I.check_buy(stop, 17.2, CFG)["state"] == "buy"
    assert I.check_buy(stop, 16.6, CFG)["state"] == "near"
    assert I.check_buy(stop, 16.0, CFG)["state"] == "wait"
    both = {"kind": "limit_or_close_above", "limit": 760, "level": 830, "amount": 70000}
    r = I.check_buy(both, 796.4, CFG)
    assert r["state"] == "near" and "limit" in r["text"] and "830" in r["text"]
    assert I.check_buy(both, 835, CFG)["state"] == "buy"
    assert I.check_buy(lim, 11.8, CFG)["units"] == int(90000 // (11.8 * 1.02))


def test_trade_lots_kept_out_of_sell_rules(data):  # noqa: F811
    (data / "rules.json").write_text(json.dumps({"loss_limit_pct": 20, "warn_pct": 10, "trail_pct": 15,
                                                "trail_min_peak_gain_pct": 20}))
    h = json.loads((data / "holdings.json").read_text())
    h.append({"id": "A1-BBB-TRADE", "account": "Account 1", "ticker": "BBB", "name": "Bbb", "sector": "S",
              "units": 10, "unit_cost": 200.0, "bought_from": "2026-11-13", "trade": "T1-BBB"})
    (data / "holdings.json").write_text(json.dumps(h))
    st = {s["ticker"]: s for s in P.rules_status(data)}
    assert st["BBB"]["avg_cost"] == 100.0 and st["BBB"]["accounts"] == []


def test_plan_status(data):  # noqa: F811
    (data / "transactions.json").write_text(json.dumps([{"id": "t1", "date": "2026-11-01", "side": "Buy", "ticker": "AAA",
                                                         "units": 100, "price": 10.0, "total": 1020.0}]))
    (data / "plan_2_2M.json").write_text(json.dumps([
        {"ticker": "AAA", "action": "Buy now", "amount": 1000, "trigger": None, "since": "2026-10-12", "buys": ["t1"]},
        {"ticker": "BBB", "action": "Buy if", "amount": 500, "trigger": 120, "since": "2026-10-12"},
        {"ticker": "CASH", "action": "Keep", "amount": 200, "trigger": None, "since": "2026-10-12"},
    ]))
    ps = I.plan_status(data)
    r = {x["ticker"]: x for x in ps["rows"]}
    assert r["AAA"]["state"] == "Bought" and r["AAA"]["value"] == 1200.0 and r["AAA"]["pl"] == 180.0
    assert r["BBB"]["state"] == "Waiting" and r["BBB"]["gap_pct"] == -8.33
    assert r["CASH"]["state"] == "Cash" and ps["unspent"] == 700 and ps["spent"] == 1020.0
