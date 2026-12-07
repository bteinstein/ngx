import json

from ngxprices import checks as C
from ngxprices import portfolio as P


def test_eps_trend_and_slowing_note():
    res = [dict(ticker="X", period=p, eps=e) for p, e in [
        ("Q1 2025", 1.0), ("Q1 2026", 3.0), ("H1 2025", 2.0), ("H1 2026", 5.0),
        ("9M 2025", 3.0), ("9M 2026", 6.0), ("FY 2024", 4.0), ("FY 2025", 7.0)]]
    v = P.eps_view(res, "X")
    # growth: FY 2025 +75%, Q1 2026 +200%, H1 2026 +150%, 9M 2026 +100%
    assert [d["growth_pct"] for d in v["pairs"]] == [100.0, 150.0, 200.0, 75.0]
    assert v["trend"] == "slowing" and v["slowing_reports"] == 2
    res[-1] = dict(ticker="X", period="FY 2025", eps=13.0)  # FY 2025 +225%: now 3 slowing in a row
    v = P.eps_view(res, "X")
    assert v["slowing_reports"] == 3
    assert "slowing 3 reports" in P._slowing_note("long", v, {})
    assert P._slowing_note("short", v, {}) is None


def test_market_index_and_vs_market():
    days = {"2026-11-02": {"A": [10, 1, 100, 10], "B": [5, 1, 100, 5]},
            "2026-11-03": {"A": [11, 1, 110, 10], "B": [5, 1, 100, 5]}}
    idx = C._index(days)
    assert idx == {"2026-11-02": 1000.0, "2026-11-03": 1050.0}
    hist = [dict(date="2026-11-02", close=20.0), dict(date="2026-11-03", close=19.0)]
    vm = C.vs_market(hist, idx, "2026-11-03", days=1)
    assert vm["market_pct"] == 5.0 and vm["stock_pct"] == -5.0 and "weak vs the market" in vm["sign"]


def _rows():
    base = dict(status="warn", weight_pct=2.0, pe=5.0, general_signs=[])
    return [dict(base, ticker="L1", gain_pct=-30, status="loser"), dict(base, ticker="L2", gain_pct=-12),
            dict(base, ticker="W1", gain_pct=20, status="ok"), dict(base, ticker="W2", gain_pct=5, status="ok")]


def test_losers_cap_and_cards(tmp_path):
    (tmp_path / "company_results.json").write_text(json.dumps([
        dict(ticker="L1", period="9M 2025", eps=2.0), dict(ticker="L1", period="9M 2026", eps=1.0),
        dict(ticker="L1", period="H1 2025", eps=1.5), dict(ticker="L1", period="H1 2026", eps=1.0),
        dict(ticker="L2", period="9M 2025", eps=1.0), dict(ticker="L2", period="9M 2026", eps=1.2)]))
    c = C.losers_cap(_rows(), tmp_path, "2026-12-04")
    assert c["on"] and c["count"] == 2 and len(c["why"]) == 1  # 2 of 4 (50%); value 4% under the 10% cap
    v = {x["ticker"]: x["verdict"] for x in c["cards"]}
    assert v == {"L1": "sell", "L2": "hold"}
    c = C.losers_cap(_rows() + [dict(ticker=f"G{i}", gain_pct=10, weight_pct=1, status="ok") for i in range(8)],
                     tmp_path, "2026-12-04")
    assert not c["on"] and [x["ticker"] for x in c["cards"]] == ["L1"]  # only the one past its limit


def test_plan_status(tmp_path):
    (tmp_path / "holdings.json").write_text(json.dumps([
        dict(id="a", ticker="M", account="A1", units=100, unit_cost=1, bought_from="2026-12-02", horizon="long"),
        dict(id="b", ticker="T", account="A1", units=10, unit_cost=1, bought_from="2026-12-02", trade="T1"),
        dict(id="c", ticker="S", account="A1", units=10, unit_cost=1, bought_from="2026-12-03", horizon="short",
             plan=dict(target_pct=30, stop_pct=15)),
        dict(id="d", ticker="O", account="A1", units=10, unit_cost=1, bought_from="2025-01-01")]))
    p = C.plan_status(tmp_path)
    assert [x["id"] for x in p] == ["a"] and "20% loss limit" in p[0]["text"]


def test_swap_candidates(tmp_path):
    (tmp_path / "holdings.json").write_text("[]")
    (tmp_path / "year_end_closes.json").write_text(json.dumps({"2025": {"closes": {"UP": 10.0, "DOWN": 10.0, "THIN": 10.0}}}))
    days = {}
    for i in range(20):
        d = f"2026-11-{i + 1:02d}"
        up = 5.0 + (0.1 * i if i >= 10 else -0.05 * i)  # falls, then turns up
        days[d] = {"UP": [up, 2e7, None, None], "DOWN": [6.0 - 0.05 * i, 2e7, None, None], "THIN": [up, 1e5, None, None]}
    (tmp_path / "market_tape.json").write_text(json.dumps({"days": days}))
    s = C.swap_candidates(tmp_path, "2026-11-20", {"swap": {"avg_days": 20, "low_days": 10}}, fetch=False)
    assert [x["ticker"] for x in s["candidates"]] == ["UP"] and len(s["losers"]) == 3
    assert C.swap_candidates(tmp_path, "2026-06-01", fetch=False) is None


def test_sector_view_bank_warning(tmp_path):
    (tmp_path / "holdings.json").write_text(json.dumps([
        dict(id="1", ticker="B", account="A", units=30, unit_cost=1, sector="Banking"),
        dict(id="2", ticker="C", account="A", units=70, unit_cost=1, sector="Industrial")]))
    sv = C.sector_view(tmp_path, [dict(ticker="B", close=1.0), dict(ticker="C", close=1.0)])
    assert sv["bank_pct"] == 30.0 and "30.0%" in sv["warning"] and sv["bank_room_ngn"] == 0
