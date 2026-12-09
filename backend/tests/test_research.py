"""Обзор бумаги: выбор результата поиска, метрики ряда и облигационный расчёт."""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services import research
from app.services import dividends


def _point(day: date, close: float, volume: float | None = None) -> dict:
    return {"date": day, "close": close, "close_pct": None, "accrued_interest": None, "volume": volume}


def test_search_result_prefers_exact_secid_then_isin():
    rows = [
        {"secid": "SBERP", "isin": "RU0009029557"},
        {"secid": "SBER", "isin": "RU0009029540"},
        {"secid": "SBER03", "isin": "RU0009029540"},
    ]
    assert research._pick_search_result(rows, "sber")["secid"] == "SBER"
    assert research._pick_search_result(rows, "RU0009029557")["secid"] == "SBERP"
    assert research._pick_search_result([], "X") is None


def test_parse_dividends_html_merges_tables_and_deduplicates():
    header = (
        "<tr><th>Тикер</th><th>дата T-1</th><th>дата отсечки</th>"
        "<th>Период</th><th>дивиденд</th><th>Цена акции</th></tr>"
    )
    html = f"""
    <table class="simple-little-table financials dividends sort-table">
      {header}
      <tr><td>SBER</td><td>17.07.2026</td><td>20.07.2026</td>
          <td>2025 год</td><td><strong>37,64</strong>₽</td><td>277,43</td></tr>
    </table>
    <table class="simple-little-table financials dividends sort-table">
      {header}
      <tr><td>SBER</td><td>17.07.2025</td><td>18.07.2025</td>
          <td>2024 год</td><td><strong>34,84</strong>₽</td><td>325,92</td></tr>
      <tr><td>SBERP</td><td>17.07.2025</td><td>18.07.2025</td>
          <td>2024 год</td><td><strong>34,84</strong>₽</td><td>323,41</td></tr>
      <tr><td>SBER</td><td>17.07.2025</td><td>18.07.2025</td>
          <td>2024 год</td><td><strong>34,84</strong>₽</td><td>325,92</td></tr>
    </table>
    <table class="simple-little-table financials dividends">
      <tr><td>Сбербанк дивиденды по годам</td></tr>
      <tr><td>Дивиденд, руб/акцию</td><td>2025</td></tr>
    </table>
    """

    rows = dividends.parse_dividends_html(html, "SBER")
    assert [row["value"] for row in rows] == pytest.approx([34.84, 37.64])
    assert rows[-1]["record_date"] == date(2026, 7, 20)

    # у привилегированных бумаг отдельной страницы может не быть —
    # их строки берутся из таблицы обыкновенных, но фильтр остаётся строгим
    preferred = dividends.parse_dividends_html(html, "SBERP")
    assert preferred == [
        {"record_date": date(2025, 7, 18), "value": 34.84, "currency": "RUB"}
    ]
    assert dividends.parse_dividends_html(html, "GAZP") == []


def test_compute_stats_returns_drawdown_and_range():
    start = date(2026, 1, 1)
    points = [
        _point(start, 100, 1000),
        _point(start + timedelta(days=30), 110, 2000),
        _point(start + timedelta(days=60), 99, 1500),
        _point(start + timedelta(days=90), 121, 3000),
    ]
    stats = research.compute_stats(points, start + timedelta(days=90))

    assert stats["observations"] == 4
    assert stats["total_return"] == pytest.approx(0.21)
    assert stats["high"] == 121
    assert stats["low"] == 99
    assert stats["max_drawdown"] == pytest.approx(99 / 110 - 1)
    assert stats["avg_turnover"] == pytest.approx(1875)
    assert stats["volatility"] is not None and stats["volatility"] > 0


def test_compute_stats_on_empty_series_is_none():
    stats = research.compute_stats([], date(2026, 1, 1))
    assert stats["observations"] == 0
    assert stats["total_return"] is None
    assert stats["returns"]["month"] is None


def test_window_returns_use_nearest_point_and_skip_short_history():
    as_of = date(2026, 1, 1)
    points = [
        _point(as_of - timedelta(days=364), 80),
        _point(as_of - timedelta(days=88), 90),
        _point(as_of - timedelta(days=30), 100),
        _point(as_of, 110),
    ]
    returns = research.window_returns(points, as_of)

    assert returns["month"] == pytest.approx(0.10)
    assert returns["quarter"] == pytest.approx(110 / 90 - 1)
    assert returns["year"] == pytest.approx(110 / 80 - 1)
    # истории на три года нет — доходность не выдумываем
    assert returns["three_years"] is None


class _FakeISS:
    async def bondization(self, secid: str) -> dict:
        today = date.today()
        return {
            "coupons": [
                {"date": today + timedelta(days=182), "value": 50.0},
                {"date": today + timedelta(days=365), "value": 50.0},
                # за пределами годового окна — в календарь не попадает
                {"date": today + timedelta(days=500), "value": 50.0},
            ],
            "amortizations": [
                {"date": today + timedelta(days=365), "value": 1000.0},
            ],
            "offers": [
                {"date": today + timedelta(days=300), "price": 100.0, "type": "CALL"},
            ],
        }

    async def zcyc(self) -> list[dict]:
        today = date.today()
        return [
            {"tenor": 0.5, "value": 10.0, "date": today},
            {"tenor": 1.0, "value": 11.0, "date": today},
            {"tenor": 5.0, "value": 12.0, "date": today},
        ]


def test_bond_section_computes_yields_and_payments():
    asset = SimpleNamespace(
        id=0,
        secid="TESTBOND",
        asset_class="BOND",
        face_value=1000.0,
        initial_face_value=1000.0,
        coupon_rate=10.0,
        coupon_period=182,
        maturity_date=date.today() + timedelta(days=365),
        offer_date=None,
    )
    quote = {"price": 950.0, "accrued_interest": 10.0, "as_of": date.today(), "source": "test"}

    bond = asyncio.run(
        research.build_bond_section(None, asset, quote, 950.0, _FakeISS())  # type: ignore[arg-type]
    )

    assert bond is not None
    assert bond["clean_price_pct"] == pytest.approx(95.0)
    assert bond["dirty_price"] == pytest.approx(960.0)
    assert bond["effective_yield"] is not None and bond["effective_yield"] > 0
    assert bond["convexity"] is not None and bond["convexity"] > 0
    assert bond["z_spread"] is not None
    assert bond["z_spread_date"] == date.today()
    assert bond["yield_to_offer"] is not None
    assert bond["oas"] is not None
    # единственная амортизация совпадает с погашением — это обычный YTM
    assert bond["yield_to_amortization"] is None
    assert bond["coupons_per_year"] == 2
    assert bond["next_payment_date"] == date.today() + timedelta(days=182)
    kinds = {payment["kind"] for payment in bond["payments"]}
    assert {"COUPON", "MATURITY", "OFFER"} <= kinds
    # купонный календарь — только купоны на ближайшие 12 месяцев
    assert [item["value"] for item in bond["coupon_calendar"]] == [50.0, 50.0]
    assert [item["date"] for item in bond["coupon_calendar"]] == [
        date.today() + timedelta(days=182),
        date.today() + timedelta(days=365),
    ]
    assert bond["annual_coupon"] == pytest.approx(100.0)


class _AmortizingISS:
    async def bondization(self, secid: str) -> dict:
        today = date.today()
        return {
            "coupons": [
                {"date": today + timedelta(days=182), "value": 50.0},
                {"date": today + timedelta(days=365), "value": 50.0},
            ],
            "amortizations": [
                {"date": today + timedelta(days=182), "value": 500.0},
                {"date": today + timedelta(days=365), "value": 500.0},
            ],
            "offers": [],
        }

    async def zcyc(self) -> list[dict]:
        today = date.today()
        return [
            {"tenor": 0.5, "value": 10.0, "date": today},
            {"tenor": 1.0, "value": 11.0, "date": today},
        ]


def test_bond_section_adds_yield_to_amortization():
    asset = SimpleNamespace(
        id=0,
        secid="AMORTBOND",
        asset_class="BOND",
        face_value=1000.0,
        initial_face_value=1000.0,
        coupon_rate=10.0,
        coupon_period=182,
        maturity_date=date.today() + timedelta(days=365),
        offer_date=None,
    )
    quote = {"price": 990.0, "accrued_interest": 10.0, "as_of": date.today()}

    bond = asyncio.run(
        research.build_bond_section(None, asset, quote, 990.0, _AmortizingISS())  # type: ignore[arg-type]
    )

    assert bond is not None
    assert bond["amortization_date"] == date.today() + timedelta(days=182)
    assert bond["yield_to_amortization"] is not None
    assert bond["yield_to_amortization"] > 0
    assert bond["oas"] is None
