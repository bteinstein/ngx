import json

import pytest

from ngxprices import portfolio as P


@pytest.fixture()
def data(tmp_path):
    d = tmp_path
    (d / "holdings.json").write_text(json.dumps([
        {"id": "A1-AAA", "account": "Account 1", "ticker": "AAA", "name": "Aaa", "sector": "S", "units": 100, "unit_cost": 10.0},
        {"id": "A2-AAA", "account": "Account 2", "ticker": "AAA", "name": "Aaa", "sector": "S", "units": 50, "unit_cost": 12.0},
        {"id": "A1-BBB", "account": "Account 1", "ticker": "BBB", "name": "Bbb", "sector": "S", "units": 10, "unit_cost": 100.0},
    ]))
    (d / "transactions.json").write_text("[]")
    (d / "watchlist.json").write_text(json.dumps([
        {"ticker": "AAA", "rule": "low", "trigger": 11.0},
        {"ticker": "BBB", "rule": "cost", "trigger": None},
    ]))
    (d / "price_history.json").write_text(json.dumps([
        {"id": "AAA-2026-11-13", "ticker": "AAA", "date": "2026-11-13", "close": 12.0, "volume": 1000, "source": "x"},
        {"id": "BBB-2026-11-13", "ticker": "BBB", "date": "2026-11-13", "close": 110.0, "volume": 10, "source": "x"},
    ]))
    (d / "prices_2026-11-13.json").write_text(json.dumps([
        {"ticker": "AAA", "name": "Aaa Plc", "price": 12.0, "as_of": "2026-11-13", "prev_close": 12.0, "chg_1d_pct": 0},
        {"ticker": "BBB", "name": "Bbb Plc", "price": 110.0, "as_of": "2026-11-13", "prev_close": 110.0, "chg_1d_pct": 0},
    ]))
    (d / "daily_log.json").write_text(json.dumps([
        {"date": "2026-11-13", "value": 2900.0, "cost": 2600.0, "gain": 300.0, "cash_in": 0, "day_pl": None,
         "day_pl_pct": None, "holdings": 2, "note": "hand-written"},
    ], indent=1))
    return d


def day(kind, aaa, bbb, vol_a=5000):
    label = P.OFFICIAL_SOURCE if kind == "official" else P.LIVE_PREFIX + ", test"
    return {"date": "2026-11-16", "kind": kind, "label": label, "rows": {
        "AAA": {"symbol": "AAA", "name": "AAA PLC", "close": aaa, "prev_close": 12.0, "volume": vol_a, "trades": 9, "value_ngn": 5e7},
        "BBB": {"symbol": "BBB", "name": "BBB PLC", "close": bbb, "prev_close": 110.0, "volume": 10, "trades": 1, "value_ngn": 2.0},
    }}


def test_cost_and_units(data):
    units, cost = P.units_and_cost(data)
    assert units == {"AAA": 150, "BBB": 10} and cost == 2600.0


def test_live_day_then_official_upgrade(data):
    s = P.upsert_day(day("live", 10.0, 120.0), data)
    assert s["value"] == 150 * 10.0 + 10 * 120.0 and s["day_pl"] == 2700.0 - 2900.0
    wl = {w["ticker"]: w for w in s["watchlist"]}
    assert wl["AAA"]["breach"] and not wl["BBB"]["breach"]
    assert wl["BBB"]["trigger"] == 100.0  # average cost
    assert s["volume"][0]["ticker"] == "AAA" and s["volume"][0]["ratio"] == 5.0
    assert s["volume"][0]["direction"] == "down" and s["volume"][0]["held"]
    (data / "rules.json").write_text(json.dumps({"unusual_volume": {"min_value_ngn": 1e8}}))
    assert P.volume_highlights(data, "2026-11-16") == []  # under the value floor
    (data / "rules.json").unlink()
    log = json.loads((data / "daily_log.json").read_text())
    assert log[0]["note"] == "hand-written" and log[1]["auto_note"] and "AAA 10.00 below 11.00" in log[1]["note"]
    # official figures replace the live rows, no duplicates, auto note regenerated
    s2 = P.upsert_day(day("official", 11.5, 120.0, vol_a=6000), data)
    ph = json.loads((data / "price_history.json").read_text())
    rows = [r for r in ph if r["date"] == "2026-11-16"]
    assert len(rows) == 2 and all(r["source"] == P.OFFICIAL_SOURCE for r in rows)
    assert next(r for r in rows if r["ticker"] == "AAA")["volume"] == 6000
    log = json.loads((data / "daily_log.json").read_text())
    assert len(log) == 2 and log[1]["value"] == s2["value"] == 150 * 11.5 + 1200
    assert "all above their triggers" in log[1]["note"]
    prices = json.loads((data / "prices_2026-11-16.json").read_text())
    assert {p["ticker"]: p["name"] for p in prices}["AAA"] == "Aaa Plc"  # display names kept


def test_missing_held_price_refused(data):
    d = day("live", 10.0, 120.0)
    del d["rows"]["BBB"]
    with pytest.raises(RuntimeError):
        P.upsert_day(d, data)


def test_stage(data, tmp_path):
    P.upsert_day(day("live", 10.0, 120.0), data)
    out = P.stage_dashboard_files(data, tmp_path / "stage")
    assert out["prices"].endswith("prices_2026-11-16.json") and out["daily"].endswith("daily_2026-11-16.json")


def test_rules_loss_trail_warn(data):
    (data / "rules.json").write_text(json.dumps({"loss_limit_pct": 20, "warn_pct": 10, "trail_pct": 15,
                                                "trail_min_peak_gain_pct": 20}))
    ph = json.loads((data / "price_history.json").read_text())
    ph.append({"id": "BBB-2026-11-12", "ticker": "BBB", "date": "2026-11-12", "close": 150.0, "volume": 1, "source": "x"})
    (data / "price_history.json").write_text(json.dumps(ph))
    # AAA avg cost 10.6667: 8.0 is past -20%; BBB peak 150 (+50%), 120 is 20% off peak -> trail
    s = P.upsert_day(day("official", 8.0, 120.0), data)
    wl = {w["ticker"]: w for w in s["watchlist"]}
    assert wl["AAA"]["status"] == "loser" and wl["AAA"]["rule"] == "loss_limit" and wl["AAA"]["trigger"] == 8.53
    assert wl["BBB"]["status"] == "trail" and wl["BBB"]["trigger"] == 127.5 and wl["BBB"]["peak"] == 150.0
    gen = json.loads((data / "watchlist.json").read_text())
    assert {w["ticker"]: w["rule"] for w in gen} == {"AAA": "loss_limit", "BBB": "trailing"}
    assert "past the loss limit: AAA" in json.loads((data / "daily_log.json").read_text())[-1]["note"]
    # warning band, and trailing inactive when the peak gain is under 20%
    s = P.upsert_day(day("official", 9.5, 130.0), data)
    wl = {w["ticker"]: w for w in s["watchlist"]}
    assert wl["AAA"]["status"] == "warn" and wl["AAA"]["trail_level"] is None  # AAA peak 12 is only +12.5%
    assert wl["BBB"]["status"] == "ok"


def test_early_warning_lights():
    rules = {"warn_pct": 10}
    base = dict(status="ok", trail_level=90.0, off_peak_pct=-11.0, gap_pct=3.0, gain_pct=50.0)
    days = [f"2026-10-{d:02d}" for d in range(1, 32)] + [f"2026-11-{d:02d}" for d in range(1, 18)]
    hist = [{"date": d, "close": 100.0, "volume": 100} for d in days[-30:]]
    hist[-1] = {"date": days[-1], "close": 90.0, "volume": 300}  # -10% on 3x volume
    ew = P.early_warning(base, hist, rules, "2026-11-17")
    assert ew["light"] == "amber" and len(ew["tolerance_signals"]) == 2
    assert any("heavy volume" in g for g in ew["general_signs"]) and any("limit-down" in g for g in ew["general_signs"])
    flat = [{"date": d, "close": 100.0, "volume": 100} for d in days[-30:]]
    assert P.early_warning(base, flat, rules, "2026-11-17")["light"] == "watch"
    calm = dict(base, off_peak_pct=-2.0, gap_pct=15.0)
    assert P.early_warning(calm, hist, rules, "2026-11-17")["light"] == "note"
    assert P.early_warning(calm, flat, rules, "2026-11-17")["light"] == "green"
    assert P.early_warning(dict(base, status="trail"), flat, rules, "2026-11-17")["light"] == "red"


def test_take_profit():
    rules = {}
    r = dict(close=300.0, gain_pct=200.0)
    tp = P.take_profit(r, 1000, 100000.0, 1_000_000.0, [], rules)
    kinds = {x["kind"]: x for x in tp["take_profit"]}
    assert kinds["target"]["units"] == 500 and "+50% and +100%" in kinds["target"]["text"]
    assert kinds["recover_cost"]["units"] == 341  # 100,000 / (300 x 0.98) rounded up
    assert kinds["size_cap"]["units"] == 500 and tp["weight_pct"] == 30.0  # 300K of 1M, cap 15%
    # one sell since the rules were set = first target taken
    tp = P.take_profit(r, 750, 100000.0, 10_000_000.0, [{"total": 40000.0}], rules)
    assert [x["kind"] for x in tp["take_profit"]] == ["target", "recover_cost"]
    assert tp["take_profit"][0]["units"] == 187 and "+100%" in tp["take_profit"][0]["text"]
    assert P.take_profit(dict(close=110.0, gain_pct=10.0), 10, 1000.0, 1e6, [], rules)["take_profit"] == []


def test_adjusted_history_dividend_and_reconstruction():
    rows = [{"ticker": "ZZ", "date": "2026-10-07", "close": 7.7, "volume": 1000},
            {"ticker": "ZZ", "date": "2026-10-08", "close": 77.0, "volume": 10},
            {"ticker": "DD", "date": "2026-10-23", "close": 120.9, "volume": 5},
            {"ticker": "DD", "date": "2026-10-26", "close": 119.4, "volume": 5}]
    acts = [{"ticker": "ZZ", "ex_date": "2026-10-08", "type": "reconstruction", "old_per_new": 10},
            {"ticker": "DD", "ex_date": "2026-10-26", "type": "dividend", "amount": 1.5}]
    a = {(r["ticker"], r["date"]): r for r in P.adjusted_history(rows, acts)}
    assert a[("ZZ", "2026-10-07")]["close"] == 77.0 and a[("ZZ", "2026-10-07")]["volume"] == 100
    assert a[("ZZ", "2026-10-07")]["raw_close"] == 7.7 and "raw_close" not in a[("ZZ", "2026-10-08")]
    assert a[("DD", "2026-10-23")]["close"] == 119.4 and a[("DD", "2026-10-26")]["close"] == 119.4
    assert rows[0]["close"] == 7.7  # input untouched


def test_peak_from_and_accounts(data):
    (data / "rules.json").write_text(json.dumps({"loss_limit_pct": 20, "warn_pct": 10, "trail_pct": 15,
                                                "trail_min_peak_gain_pct": 20, "peak_from_default": "2026-11-01"}))
    ph = json.loads((data / "price_history.json").read_text())
    ph.append({"id": "BBB-2026-10-01", "ticker": "BBB", "date": "2026-10-01", "close": 200.0, "volume": 1, "source": "x"})
    ph.append({"id": "BBB-2026-11-12", "ticker": "BBB", "date": "2026-11-12", "close": 150.0, "volume": 1, "source": "x"})
    (data / "price_history.json").write_text(json.dumps(ph))
    rows = {r["ticker"]: r for r in P.rules_status(data, "2026-11-13")}
    assert rows["BBB"]["peak"] == 150.0 and rows["BBB"]["peak_from"] == "2026-11-01"  # 1 Oct peak is before
    assert rows["BBB"]["accounts"] == []
    acc = rows["AAA"]["accounts"]
    assert [(a["account"], a["units"], a["gain_pct"]) for a in acc] == [("Account 1", 100, 20.0), ("Account 2", 50, 0.0)]
    h = json.loads((data / "holdings.json").read_text())
    h[2]["bought_from"] = "2026-09-01"
    (data / "holdings.json").write_text(json.dumps(h))
    rows = {r["ticker"]: r for r in P.rules_status(data, "2026-11-13")}
    assert rows["BBB"]["peak"] == 200.0 and rows["BBB"]["peak_from"] == "2026-09-01"


def test_dashboard_build(data, tmp_path):
    from ngxprices import dashboard as D
    (data / "accounts.json").write_text(json.dumps([{"account": "Account 1", "broker": "B", "short": "B", "cscs": "SECRET-1"}]))
    tpl = tmp_path / "t.html"
    tpl.write_text("<script>const DATA = " + D.MARK + ";</script>")
    out = tmp_path / "o" / "index.html"
    info = D.build(data, tpl, out)
    assert info["date"] == "2026-11-13" and info["holdings"] == 3
    html = out.read_text()
    assert "SECRET-1" not in html and D.MARK not in html
    blob = json.loads(html.split("const DATA = ", 1)[1].rsplit(";</script>", 1)[0])
    assert blob["history"]["AAA"] == {"d": ["2026-11-13"], "c": [12.0], "v": [1000]}
    assert blob["source"] == "x" and len(blob["status"]) >= 1


def test_realistic_price_stale_and_block():
    hist = [{"date": f"2026-11-{d:02d}", "close": 100.0, "volume": 1000, "value_ngn": 90000.0} for d in range(1, 21)]
    rp = P.realistic_price(100.0, hist, {})
    assert rp["real_price"] == 90.0 and "unchanged" in rp["price_note"] and rp["max_units_day"] == 200
    moving = [dict(x, close=100.0 + i) for i, x in enumerate(hist)]
    assert P.realistic_price(119.0, moving, {})["real_price"] == 119.0  # close moves: not stale
    moving[-1] = dict(moving[-1], volume=10000, value_ngn=10000 * 107.0)  # block at -10%
    rp = P.realistic_price(119.0, moving, {})
    assert rp["real_price"] == 107.0 and "block" in rp["price_note"]
    junk = [dict(x, value_ngn=1.0) for x in hist]  # absurd trade prices are ignored
    assert P.realistic_price(100.0, junk, {})["real_price"] == 100.0


def test_eps_view_and_horizon_signals():
    res = [{"ticker": "X", "period": p, "eps": e} for p, e in
           [("H1 2025", 10), ("H1 2026", 8), ("9M 2025", 15), ("9M 2026", 12), ("FY 2025", 20)]]
    v = P.eps_view(res, "X")
    assert v["ttm_eps"] == 17 and v["latest_fell"] and v["thesis_broken"]
    hz = {k: dict(P.HZ_DEFAULTS[k]) for k in P.HZ_DEFAULTS}
    s = P.horizon_signals("short", v, "2026-11-20", "2026-11-24", hz)
    assert len(s) == 1 and s[0].startswith("earnings stop")
    assert any(x.startswith("time stop") for x in P.horizon_signals("short", v, "2026-09-01", "2026-11-24", hz))
    assert P.horizon_signals("long", v, "2026-11-20", "2026-11-24", hz)[0].startswith("thesis check")
    up = P.eps_view([dict(r, eps=r["eps"] * (2 if "2026" in r["period"] else 1)) for r in res], "X")
    assert not up["thesis_broken"] and P.horizon_signals("long", up, "2026-01-01", "2026-11-24", hz) == []
    # bonus issue: prior-year EPS restated on the new share count clears a false fall
    bonus = [dict(r, prior_eps_restated=11) if r["period"] == "9M 2026" else r for r in res]
    assert not P.eps_view(bonus, "X")["thesis_broken"]


def test_take_profit_by_horizon():
    # short term: +30% sells half; long term: no targets but recover cost and P/E ceiling
    r = dict(close=150.0, real_price=150.0, gain_pct=50.0, horizon="short", max_units_day=100)
    tp = P.take_profit(r, 1000, 100000.0, 1e7, [], {})["take_profit"]
    assert tp[0]["kind"] == "target" and tp[0]["units"] == 500 and "over about 5 days" in tp[0]["text"]
    r = dict(close=300.0, real_price=300.0, gain_pct=200.0, horizon="long", pe=30.0)
    kinds = [x["kind"] for x in P.take_profit(r, 1000, 100000.0, 1e7, [], {})["take_profit"]]
    assert kinds == ["recover_cost", "pe_ceiling"]
    # fee check: a stale close shows +11% but the realistic price is break-even -> no target; size cap says loss
    r = dict(close=1656.8, real_price=1498.0, gain_pct=0.02, horizon=None)
    tp = P.take_profit(r, 1030, 1030 * 1497.65, 1030 * 1498 / 0.17, [], {})["take_profit"]
    assert [x["kind"] for x in tp] == ["size_cap"] and "at a loss after fees" in tp[0]["text"]


def test_breakeven_and_horizon_loss_limits():
    assert P.breakeven_gain(90, 100) == 11.1 and P.breakeven_gain(50, 100) == 100.0
    assert P.breakeven_gain(80, 100) == 25.0 and P.breakeven_gain(110, 100) is None
    rules = {"loss_limit_pct": 20, "warn_pct": 10,
             "horizons": {"short": {"loss_limit_pct": 15, "warn_pct": 10}, "long": {"loss_limit_pct": 20}}}
    assert P.loss_limit_for("short", {}, rules)["loss_limit_pct"] == 15
    assert P.loss_limit_for("long", {"thesis_broken": False}, rules)["loss_limit_pct"] == 20
    lim = P.loss_limit_for("long", {"thesis_broken": True}, rules)
    assert lim["loss_limit_pct"] == 15 and lim["note"]
    assert P.loss_limit_for(None, {}, rules)["loss_limit_pct"] == 20


def test_short_term_loss_limit_in_rules(data):
    rules = {"set": "2026-11-18", "loss_limit_pct": 20, "warn_pct": 10, "trail_pct": 15, "trail_min_peak_gain_pct": 20,
             "horizons": {"short": {"loss_limit_pct": 15, "warn_pct": 10}}}
    h = json.loads((data / "holdings.json").read_text())
    for x in h:
        if x["ticker"] == "BBB":
            x["horizon"] = "short"
    (data / "holdings.json").write_text(json.dumps(h))
    px = {"AAA": {"price": 12.0, "as_of": "2026-11-13"}, "BBB": {"price": 84.0, "as_of": "2026-11-13"}}
    st = {r["ticker"]: r for r in P.rules_status(data, "2026-11-13", px, rules)}
    assert st["BBB"]["status"] == "loser" and st["BBB"]["loss_level"] == 85.0  # -16%: past 15%, not 20%
    assert st["BBB"]["breakeven_gain_pct"] == 19.0


def test_horizon_log_and_switch_warning(data):
    h = json.loads((data / "holdings.json").read_text())
    for x in h:
        x["horizon"], x["horizon_note"] = "short", "first"
    (data / "holdings.json").write_text(json.dumps(h))
    new = P.update_horizon_log(data, "2026-11-13", [{"ticker": "AAA", "gain_pct": 5.0}, {"ticker": "BBB", "gain_pct": -12.0}])
    assert {e["ticker"] for e in new} == {"AAA", "BBB"} and all(e["from"] is None for e in new)
    assert P.update_horizon_log(data, "2026-11-13", []) == []  # nothing changed
    for x in h:
        if x["ticker"] == "BBB":
            x["horizon"], x["horizon_note"] = "long", "hold it"
    (data / "holdings.json").write_text(json.dumps(h))
    new = P.update_horizon_log(data, "2026-11-16", [{"ticker": "BBB", "gain_pct": -12.0}])
    assert new == [{"date": "2026-11-16", "ticker": "BBB", "from": "short", "to": "long", "gain_pct": -12.0, "reason": "hold it"}]
    sw = P.horizon_switches(json.loads((data / "horizon_log.json").read_text()), "2026-11-16")
    assert list(sw) == ["BBB"] and "losing trade" in sw["BBB"]["warning"]
    assert P.horizon_switches([{"date": "2026-11-16", "ticker": "X", "from": "long", "to": "short", "gain_pct": 80}],
                              "2026-11-16")["X"]["warning"].startswith("switched from long")


def test_buy_alerts(data):
    (data / "webinar_levels.json").write_text(json.dumps([
        {"ticker": "AAA", "rule": "above", "level": 11.5, "level_high": None, "target": None},
        {"ticker": "BBB", "rule": "buy_stop", "level": 100, "level_high": 115, "target": None},
        {"ticker": "CCC", "rule": "above", "level": 50, "level_high": None, "target": None},
        {"ticker": "DDD", "rule": "buy_below", "level": 20, "level_high": None, "target": None},
        {"ticker": "EEE", "rule": "none", "level": None, "level_high": None, "target": None},
    ]))
    ph = json.loads((data / "price_history.json").read_text())
    ph.append({"ticker": "AAA", "date": "2026-11-12", "close": 11.0})
    (data / "price_history.json").write_text(json.dumps(ph))
    px = {"AAA": {"price": 12.0, "as_of": "2026-11-13"}, "BBB": {"price": 110.0, "as_of": "2026-11-13"},
          "CCC": {"price": 49.0, "as_of": "2026-11-13"}, "DDD": {"price": 30.0, "as_of": "2026-11-13"}}
    ba = {b["ticker"]: b for b in P.buy_alerts(data, "2026-11-13", px)}
    assert ba["AAA"]["status"] == "triggered" and ba["AAA"]["since"] == "2026-11-13" and ba["AAA"]["held"]
    assert ba["BBB"]["status"] == "in range" and ba["CCC"]["status"] == "near" and ba["DDD"]["status"] == "waiting"
    assert "EEE" not in ba


def test_decision_groups():
    base = dict(light="red", weight_pct=1.0, breakeven_gain_pct=None, take_profit=[], off_peak_pct=-20, peak=10, trail_level=9)
    rows = [dict(base, ticker="A", horizon="short", status="loser", gain_pct=-30, exit_signals=[]),
            dict(base, ticker="B", horizon="short", status="trail", gain_pct=80, exit_signals=["earnings stop: x"]),
            dict(base, ticker="C", horizon="short", status="trail", gain_pct=5, exit_signals=[]),
            dict(base, ticker="D", horizon="long", status="loser", gain_pct=-25, exit_signals=[]),
            dict(base, ticker="E", horizon="long", status="ok", gain_pct=150, exit_signals=[],
                 take_profit=[dict(kind="recover_cost", text="recover")]),
            dict(base, ticker="F", horizon="long", status="ok", gain_pct=10, exit_signals=[])]
    g = {x["key"]: [i["ticker"] for i in x["items"]] for x in P.decision_groups(rows)}
    assert g == {"failed_trades": ["A"], "winners_earnings_fell": ["B"], "off_peak": ["C"], "long_in_loss": ["D"],
                 "long_recover_cost": ["E"], "hold": ["F"]}


def test_block_at_its_own_close_is_not_a_block():
    hist = [{"date": f"2026-11-{d:02d}", "close": 100.0 + d * 0.5, "volume": 1000, "value_ngn": 1000 * (100.0 + d * 0.5)}
            for d in range(1, 21)]
    hist[-2] = dict(hist[-2], close=100.0, volume=50000, value_ngn=50000 * 100.0)  # heavy day at its close
    assert P.realistic_price(110.0, hist, {})["real_price"] == 110.0


def test_trade_levels_and_alerts():
    from ngxprices import trades as T
    r = dict(T.TRADE_DEFAULTS)
    lv = T.levels(110.976, 0.0, r)
    assert lv["target1"] == 124.56 and lv["target2"] == 135.89 and lv["stop"] == 99.88
    assert T.levels(110.976, 7.875, r)["target1"] == round((110.976 * 1.1 - 7.875) / 0.98, 2)
    plan = {"id": "X", "ticker": "Z", "status": "planned", "budget": 200000, "planned_price": 108.8,
            "dividends_expected": [{"ex_date_est": "2027-04-27", "gross_est": 8.75}]}
    p = T.check_trade(plan, 108.8, "2026-11-27", [], {}, {"units": 3075, "cost": 3075 * 88.26})
    assert p["units"] == 1802 and p["alerts"][0]["kind"] == "buy" and p["combined"]["units_after"] == 4877
    assert T.check_trade(plan, 115.0, "2026-11-27", [], {})["alerts"][0]["kind"] == "wait"
    tr = dict(plan, status="open", buys=[{"date": "2026-12-01", "units": 1000, "price": 108.8, "total": 110976.0}], sells=[])
    k = lambda price, date="2026-12-10", **kw: [a["kind"] for a in T.check_trade(dict(tr, **kw), price, date, [], {})["alerts"]]  # noqa: E731
    assert k(125.0) == ["target1"] and k(136.0) == ["target2"] and k(99.0) == ["stop"] and k(110.0) == []
    sold = [{"date": "2026-12-20", "units": 500, "price": 125.0}]
    assert k(116.0, "2026-12-21", sells=sold) == ["protect"] and k(120.0, "2026-12-21", sells=sold) == []
    assert "review" in k(110.0, "2027-06-05")
    assert "dividend" in k(110.0, "2027-04-01")
    # a dividend received lowers the stop: the ex-date drop alone does not trigger it
    acts = [{"ticker": "Z", "type": "dividend", "ex_date": "2027-04-27", "amount": 8.75}]
    s = T.check_trade(tr, 95.0, "2027-04-28", acts, {})
    assert s["dividend_cash"] == 7875.0 and s["levels"]["stop"] == 92.0 and "stop" not in [a["kind"] for a in s["alerts"]]
    # reserve: a 5% dip below the entry
    assert "add" in [a["kind"] for a in T.check_trade(tr, 103.0, "2026-12-10", [], {}, None, 100000)["alerts"]]


def test_volume_labels():
    from ngxprices.portfolio import _vol_label
    assert _vol_label(2.0, None, 1) == "heavy buying"
    assert _vol_label(-2.0, None, 1) == "heavy selling"
    assert _vol_label(0.5, None, 1) == "absorbed"
    assert _vol_label(-4.2, 1.6, 1) == "late fade"
    assert _vol_label(3.0, -2.0, 1) == "late lift"
    assert _vol_label(0.0, -9.9, 1, -9.9) == "traded below the close"
