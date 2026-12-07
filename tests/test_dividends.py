import json

from ngxprices import dividends as D
from ngxprices import portfolio as P


def _setup(d, actions, book=None, meta=None, tx=()):
    (d / "holdings.json").write_text(json.dumps([
        {"id": "L1", "account": "A1", "ticker": "AAA", "units": 1000, "unit_cost": 10.0, "bought_from": "2026-01-05"},
        {"id": "L2", "account": "A1", "ticker": "AAA", "units": 500, "unit_cost": 12.0, "bought_from": "2026-12-10"},
        {"id": "L3", "account": "A1", "ticker": "BBB", "units": 100, "unit_cost": 50.0},
    ]))
    (d / "transactions.json").write_text(json.dumps(list(tx)))
    (d / "corporate_actions.json").write_text(json.dumps(actions))
    (d / "dividends.json").write_text(json.dumps(book or {"reinvest_from": "2026-12-07", "confirmed": [], "reinvested": []}))
    (d / "dividend_meta.json").write_text(json.dumps(meta or {}))


def test_received_units_tax_and_confirmed(tmp_path):
    _setup(tmp_path, [dict(ticker="AAA", ex_date="2026-12-08", type="dividend", amount=1.0),
                      dict(ticker="BBB", ex_date="2026-06-01", type="dividend", amount=2.0)],
           book={"confirmed": [dict(ticker="BBB", ex_date="2026-06-01", amount_ngn=175.0)]},
           tx=[dict(ticker="AAA", side="Sell", units=200, date="2026-12-09")])
    r = {x["ticker"]: x for x in D.received(tmp_path, "2026-12-31")}
    assert r["AAA"]["units"] == 1200  # lot bought after ex excluded, units sold after ex count
    assert r["AAA"]["net_ngn"] == 1080.0  # 10% withholding tax
    assert r["BBB"]["net_ngn"] == 175.0 and r["BBB"]["confirmed"]


def test_waiting_threshold_quarter_and_reinvested(tmp_path):
    acts = [dict(ticker="AAA", ex_date="2026-12-08", type="dividend", amount=100.0),
            dict(ticker="BBB", ex_date="2026-06-01", type="dividend", amount=2.0)]  # before reinvest_from: ignored
    _setup(tmp_path, acts)
    s = D.status(tmp_path, "2026-12-20", [])
    assert s["waiting_ngn"] == 90_000.0 and not s["due"]
    s = D.status(tmp_path, "2027-01-02", [])
    assert s["due"] and "quarter ended 2026-12-31" in s["due_reason"]
    _setup(tmp_path, acts + [dict(ticker="AAA", ex_date="2027-01-05", type="dividend", amount=20.0)],
           book={"reinvest_from": "2026-12-07", "reinvested": [dict(date="2027-01-03", amount_ngn=90_000)]})
    s = D.status(tmp_path, "2027-01-10", [])
    assert s["waiting_ngn"] == 27_000.0 and not s["due"]  # 1,500 units x 20 x 0.9; Q1 not over yet
    _setup(tmp_path, acts, meta={"AAA": {"last_exdiv_date": "2026-12-08", "div_paid_date": "2026-12-30"}})
    s = D.status(tmp_path, "2026-12-20", [])
    assert s["waiting_ngn"] == 0 and s["pending_ngn"] == 90_000.0


def test_candidates_and_no_dividend(tmp_path):
    _setup(tmp_path, [dict(ticker="AAA", ex_date="2026-06-01", type="dividend", amount=1.0)],
           meta={"BBB": {"last_exdiv_date": "2021-05-01"}})
    (tmp_path / "company_results.json").write_text(json.dumps([
        {"ticker": "AAA", "period": "9M 2026", "eps": 2.0}, {"ticker": "AAA", "period": "9M 2025", "eps": 1.5}]))
    rows = [dict(ticker="AAA", horizon="long", close=10.0, light="note", weight_pct=5, gain_pct=-12, add_on_zone=True),
            dict(ticker="BBB", horizon="long", close=50.0, light="green", weight_pct=5, gain_pct=0)]
    s = D.status(tmp_path, "2026-12-08", rows)
    assert [c["ticker"] for c in s["candidates"]] == ["AAA"] and s["candidates"][0]["yield_pct"] == 10.0
    assert [x["ticker"] for x in s["no_dividend"]] == ["BBB"]
    assert "add-on zone" in D.summary_line(s)


def test_add_on_zone_not_a_warning():
    r = dict(status="warn", gain_pct=-12, warn_pct=10, add_on_zone=True, trail_level=None, off_peak_pct=None, gap_pct=8)
    ew = P.early_warning(r, [], {"warn_pct": 10}, "2026-12-08")
    assert not ew["tolerance_signals"] and ew["light"] == "note"
    g = {x["key"]: [i["ticker"] for i in x["items"]] for x in P.decision_groups([dict(r, ticker="X", horizon="long", exit_signals=[])])}
    assert g["hold"] == ["X"] and not g["long_in_loss"]
