"""Тесты расчётного ядра: FIFO-учёт, метрики, доходности облигаций, импорт."""
import math
import random
from datetime import date, datetime, timedelta

import pytest

from app.services import bond_math, metrics as m
from app.services.analytics import _returns_on_grid
from app.services.importers.broker_csv import parse_csv, parse_number, resolve_payment_amount
from app.services.portfolio import (
    PriceBook,
    ValuationPoint,
    available_quantity,
    build_valuation_series,
    replay,
    resample_to_trading_days,
)


class FakeTx:
    """Заменяет модель Transaction — движку нужны только эти поля."""

    _seq = 0

    def __init__(
        self,
        type: str,
        day: str,
        price: float = 0,
        quantity: float = 0,
        amount: float = 0,
        fee: float = 0,
        tax: float = 0,
        accrued_interest: float = 0,
        asset_id: int | None = 1,
    ) -> None:
        FakeTx._seq += 1
        self.id = FakeTx._seq
        self.type = type
        self.executed_at = datetime.fromisoformat(f"{day}T00:00:00")
        self.price = price
        self.quantity = quantity
        self.amount = amount or price * quantity
        self.fee = fee
        self.tax = tax
        self.accrued_interest = accrued_interest
        self.asset_id = asset_id
        self.do_not_adjust_cash = False


# ------------------------------------------------------------------ FIFO


def test_fifo_realized_pnl_uses_oldest_lot_first():
    ledger = replay(
        [
            FakeTx("BUY", "2025-01-10", price=100, quantity=10),
            FakeTx("BUY", "2025-02-10", price=120, quantity=10),
            FakeTx("SELL", "2025-03-10", price=130, quantity=10),
        ]
    )
    pos = ledger.positions[1]
    # продали первый лот по 100 -> прибыль 30 на бумагу
    assert pos.realized_pnl == pytest.approx(300)
    assert pos.qty == pytest.approx(10)
    # остался лот по 120
    assert pos.avg_price == pytest.approx(120)


def test_fees_and_nkd_land_in_cost_basis():
    ledger = replay([FakeTx("BUY", "2025-01-10", price=1000, quantity=2, fee=6, accrued_interest=14)])
    pos = ledger.positions[1]
    # НКД за единицу 14 × 2 шт. = 28; себестоимость = 2000 + 6 комиссии + 28 НКД
    assert pos.cost_basis == pytest.approx(2034)
    assert pos.avg_clean_price == pytest.approx(1000)


def test_position_tracks_price_pnl_fees_and_nkd_separately():
    ledger = replay(
        [
            FakeTx("BUY", "2025-01-10", price=1000, quantity=2, fee=6, accrued_interest=14),
            FakeTx("SELL", "2025-02-10", price=1200, quantity=1, fee=2, accrued_interest=5),
        ]
    )
    pos = ledger.positions[1]
    # Вложено при покупке: 2000 + 6 комиссии + 28 НКД.
    assert pos.cost_invested == pytest.approx(2034)
    # Купили НКД на 28, при продаже получили 5.
    assert pos.accrued_paid == pytest.approx(28)
    assert pos.accrued_received == pytest.approx(5)
    # Результат только по цене: (1200 − 1000) × 1 шт.
    assert pos.price_pnl == pytest.approx(200)
    assert pos.fees == pytest.approx(8)


def test_split_multiplies_quantity_and_divides_price():
    ledger = replay(
        [
            FakeTx("BUY", "2025-01-10", price=3000, quantity=2),
            FakeTx("SPLIT", "2025-06-01", price=10),
        ]
    )
    pos = ledger.positions[1]
    assert pos.qty == pytest.approx(20)
    assert pos.avg_price == pytest.approx(300)
    assert pos.cost_basis == pytest.approx(6000)  # стоимость позиции не меняется


def test_amortization_reduces_cost_basis_not_quantity():
    ledger = replay(
        [
            FakeTx("BUY", "2025-01-10", price=1000, quantity=10),
            FakeTx("AMORTIZATION", "2025-06-01", amount=500),
        ]
    )
    pos = ledger.positions[1]
    assert pos.qty == pytest.approx(10)
    assert pos.cost_basis == pytest.approx(9500)
    assert pos.amortization == pytest.approx(500)


def test_available_quantity_counts_only_earlier_transactions():
    txs = [
        FakeTx("BUY", "2025-01-10", price=100, quantity=10),
        FakeTx("SELL", "2025-02-10", price=120, quantity=4),
    ]
    sale = txs[1]
    sale_day = datetime(2025, 2, 10, 0, 0)

    # новая продажа встанет после уже существующих сделок дня
    assert available_quantity(txs, 1, (sale_day, float("inf"))) == pytest.approx(6)
    # правка той же продажи: её собственное количество не должно попадать в остаток
    assert available_quantity(txs, 1, (sale_day, sale.id)) == pytest.approx(10)
    assert available_quantity(
        txs, 1, (sale.executed_at, sale.id), exclude_id=sale.id
    ) == pytest.approx(10)


def test_available_quantity_is_zero_without_holdings():
    txs = [FakeTx("BUY", "2025-01-10", price=100, quantity=10, asset_id=7)]
    assert available_quantity(txs, 1, (datetime(2025, 1, 10), float("inf"))) == 0.0


def test_available_quantity_respects_same_day_order_and_split():
    txs = [
        FakeTx("BUY", "2025-01-10", price=100, quantity=10),
        FakeTx("BUY", "2025-01-10", price=100, quantity=5),
        FakeTx("SPLIT", "2025-02-01", price=2),
        FakeTx("SELL", "2025-03-01", price=100, quantity=12),
    ]
    second_buy = txs[1]
    sale = txs[3]
    assert available_quantity(
        txs, 1, (second_buy.executed_at, second_buy.id)
    ) == pytest.approx(10)
    assert available_quantity(
        txs, 1, (sale.executed_at, float("inf"))
    ) == pytest.approx(18)


def test_dividend_net_of_tax_goes_to_cash():
    ledger = replay(
        [
            FakeTx("BUY", "2025-01-10", price=100, quantity=10),
            FakeTx("DIVIDEND", "2025-05-10", amount=200, tax=26),
        ]
    )
    assert ledger.dividends == pytest.approx(174)
    assert ledger.cash == pytest.approx(174)


def test_missing_deposits_are_auto_funded():
    """В выгрузках брокеров пополнений нет — иначе денежный остаток уйдёт в минус."""
    ledger = replay([FakeTx("BUY", "2025-01-10", price=100, quantity=10, fee=1)])
    assert ledger.cash == pytest.approx(0)
    assert ledger.total_deposits == pytest.approx(1001)
    assert ledger.external_flows == [(date(2025, 1, 10), pytest.approx(1001))]


def test_explicit_deposit_is_not_double_counted():
    ledger = replay(
        [
            FakeTx("DEPOSIT", "2025-01-09", amount=5000, asset_id=None),
            FakeTx("BUY", "2025-01-10", price=100, quantity=10),
        ]
    )
    assert ledger.total_deposits == pytest.approx(5000)
    assert ledger.cash == pytest.approx(4000)


# ------------------------------------------------------------- переоценка


def _book(prices: dict[str, float], asset_id: int = 1) -> PriceBook:
    return PriceBook(
        series={asset_id: [(date.fromisoformat(d), p) for d, p in sorted(prices.items())]},
        live={},
    )


def test_position_without_quote_is_valued_at_cost_not_zero():
    ledger = replay([FakeTx("BUY", "2025-01-10", price=100, quantity=10)])
    points = build_valuation_series(
        ledger, PriceBook(series={}, live={}), start=date(2025, 1, 10), end=date(2025, 1, 12)
    )
    assert all(p.total == pytest.approx(1000) for p in points)


def test_valuation_follows_market_price():
    ledger = replay([FakeTx("BUY", "2025-01-10", price=100, quantity=10)])
    book = _book({"2025-01-10": 100, "2025-01-11": 110})
    points = build_valuation_series(ledger, book, start=date(2025, 1, 10), end=date(2025, 1, 11))
    assert points[0].total == pytest.approx(1000)
    assert points[1].total == pytest.approx(1100)


def test_resample_moves_weekend_flows_to_next_trading_day():
    points = [
        ValuationPoint(date(2025, 3, 7), 100, 0, 100, 0, 100, 0),    # пятница
        ValuationPoint(date(2025, 3, 8), 100, 0, 100, 50, 100, 5),   # суббота
        ValuationPoint(date(2025, 3, 10), 160, 0, 160, 0, 150, 0),   # понедельник
    ]
    trading = {date(2025, 3, 7), date(2025, 3, 10)}
    out = resample_to_trading_days(points, trading)
    assert [p.day for p in out] == [date(2025, 3, 7), date(2025, 3, 10)]
    assert out[1].external_flow == pytest.approx(50)
    assert out[1].income == pytest.approx(5)


# ---------------------------------------------------------------- метрики


def _points(values: list[tuple[str, float, float]]) -> list[ValuationPoint]:
    return [
        ValuationPoint(date.fromisoformat(d), total, 0, total, flow, total, 0)
        for d, total, flow in values
    ]


def test_twr_ignores_deposits():
    """Внесение денег не должно выглядеть как доходность."""
    points = _points([("2025-01-01", 100, 100), ("2025-01-02", 200, 100), ("2025-01-03", 220, 0)])
    series = m.twr_returns(points)
    # день 2: (200 - 100 внесённых) / 100 = 0 %; день 3: +10 %
    assert series.daily[1] == pytest.approx(0.0)
    assert series.daily[2] == pytest.approx(0.1)
    assert series.total == pytest.approx(0.1)


def test_twr_uses_opening_value_for_partial_period():
    """Без стоимости на начало периода короткий интервал давал тысячи процентов."""
    points = _points([("2025-06-01", 10_000, 40), ("2025-06-02", 10_100, 0)])
    naive = m.twr_returns(points)
    correct = m.twr_returns(points, opening_value=9_990)
    assert naive.total > 100          # старая ошибка: старт от платежа 40 ₽
    # день 1: 10000 / (9990 + 40) − 1 = −0,299 %; день 2: +1 %
    assert correct.daily[0] == pytest.approx(-0.002991, abs=1e-5)
    assert correct.daily[1] == pytest.approx(0.01, abs=1e-6)
    assert correct.total == pytest.approx(0.006979, abs=1e-5)


def test_annualize_skipped_for_short_windows():
    assert m.annualize(0.02, 14) is None
    assert m.annualize(0.10, 365) == pytest.approx(0.10, abs=1e-3)


def test_xirr_matches_known_case():
    # вложили 1000, через год получили 1100 -> 10 % годовых
    rate = m.xirr([(date(2025, 1, 1), -1000), (date(2026, 1, 1), 1100)])
    assert rate == pytest.approx(0.10, abs=1e-3)


def test_xirr_accounts_for_opening_balance():
    rate = m.money_weighted_return(
        external_flows=[],
        final_value=1100,
        as_of=date(2026, 1, 1),
        opening_value=1000,
        opening_date=date(2025, 1, 1),
    )
    assert rate == pytest.approx(0.10, abs=1e-3)


def test_volatility_and_sortino_ignore_upside():
    daily = [0.01, -0.02, 0.03, -0.01, 0.005]
    assert m.volatility(daily) > 0
    # у ряда без падений просадочная волатильность нулевая -> Сортино не определён
    assert m.sortino(0.2, [0.01] * 10, 0.0) is None


def test_beta_of_identical_series_is_one():
    series = [0.01, -0.02, 0.03, -0.01, 0.005, 0.002]
    beta, _, corr = m.beta_alpha(series, series)
    assert beta == pytest.approx(1.0)
    assert corr == pytest.approx(1.0)


def test_max_drawdown_finds_worst_peak_to_trough():
    index = [1.0, 1.2, 0.9, 1.0, 0.8, 1.1]
    dd, start, end = m.max_drawdown(index)
    assert dd == pytest.approx(0.8 / 1.2 - 1.0)
    assert (start, end) == (1, 4)


def test_historical_var_and_expected_shortfall():
    daily = [0.01, -0.05, 0.02, -0.01, -0.03, 0.005, -0.02, 0.0, 0.015, -0.04]
    # позиция 9 × 5 % = 0,45 → интерполяция между −5 % и −4 %
    assert m.historical_var(daily, 0.95) == pytest.approx(-0.0455)
    # за границей VaR остаётся только худший день
    assert m.expected_shortfall(daily, 0.95) == pytest.approx(-0.05)
    assert m.historical_var([0.01], 0.95) is None


def test_risk_values_annualize_by_root_time():
    assert m.annualize_risk(-0.01) == pytest.approx(-0.01 * 252 ** 0.5)
    assert m.annualize_risk(None) is None


def test_calmar_is_return_per_unit_of_drawdown():
    assert m.calmar(0.20, -0.10) == pytest.approx(2.0)
    assert m.calmar(0.20, 0.0) is None
    assert m.calmar(None, -0.10) is None


def test_compute_metrics_exposes_tail_risk_and_extremes():
    day = date(2025, 1, 1)
    total = 10_000.0
    points = [ValuationPoint(day, total, 0, total, 0, total, 0)]
    moves = [0.01, -0.02, 0.005, -0.03, 0.02] * 15  # 75 торговых дней
    for offset, move in enumerate(moves, start=1):
        total *= 1 + move
        points.append(
            ValuationPoint(day + timedelta(days=offset), total, 0, total, 0, total, 0)
        )

    bundle = m.compute_metrics(points, [], total, risk_free=0.0)
    assert bundle.observations == len(points)
    assert bundle.var_95_daily is not None
    assert bundle.var_99_daily is not None
    # ES не может быть мягче VaR: это средний убыток за его границей
    assert bundle.es_95_daily <= bundle.var_95_daily
    assert bundle.worst_day == pytest.approx(-0.03)
    assert bundle.worst_day_date is not None
    assert bundle.best_day == pytest.approx(0.02)
    assert bundle.best_day_date is not None


def test_covariance_and_correlation_of_identical_series():
    series = [0.01, -0.02, 0.03, -0.01, 0.005]
    assert m.covariance(series, series) == pytest.approx(m.stdev(series) ** 2)
    assert m.correlation(series, series) == pytest.approx(1.0)


def test_correlation_of_opposite_series_is_minus_one():
    series = [0.01, -0.02, 0.03, -0.01, 0.005]
    assert m.correlation(series, [-value for value in series]) == pytest.approx(-1.0)


def test_correlation_is_undefined_without_variation():
    assert m.correlation([0.01] * 10, [0.01, 0.02] * 5) is None
    assert m.correlation([0.01, 0.02], [0.01, 0.02]) is None  # меньше трёх точек


def test_pair_statistics_reports_covariance_and_annual_scale():
    a = [0.01, -0.02, 0.03, 0.005]
    b = [0.02, -0.04, 0.06, 0.01]
    stats = m.pair_statistics(a, b)
    assert stats["observations"] == 4
    assert stats["correlation"] == pytest.approx(1.0)
    assert stats["covariance_annual"] == pytest.approx(stats["covariance"] * 252)


def _cointegrated_prices(seed: int = 7, count: int = 300) -> tuple[list[float], list[float]]:
    """Два ряда с общим случайным трендом и стационарным спредом."""
    rng = random.Random(seed)
    x = [100.0]
    for _ in range(count - 1):
        x.append(x[-1] * math.exp(rng.gauss(0.0, 0.01)))
    y = [x[i] * math.exp(0.3 + rng.gauss(0.0, 0.01)) for i in range(count)]
    return y, x


def test_cointegration_detects_stationary_spread():
    y, x = _cointegrated_prices()

    result = m.cointegration(y, x)

    assert result is not None
    assert result["is_cointegrated"] is True
    assert result["confidence"] == 99
    assert result["statistic"] < result["critical_1"]
    assert result["beta"] == pytest.approx(1.0, abs=0.05)
    assert result["half_life"] is not None


def test_cointegration_does_not_flag_unrelated_walks():
    rng = random.Random(11)
    x = [100.0]
    y = [50.0]
    for _ in range(299):
        x.append(x[-1] * math.exp(rng.gauss(0.0, 0.01)))
        y.append(y[-1] * math.exp(rng.gauss(0.0, 0.01)))

    result = m.cointegration(y, x)

    assert result is not None
    assert result["is_cointegrated"] is False
    assert result["confidence"] is None
    assert result["half_life"] is None


def test_cointegration_requires_enough_history():
    prices = [100.0 + index for index in range(59)]

    assert m.cointegration(prices, prices) is None


def test_pair_statistics_adds_cointegration_for_price_levels():
    y, x = _cointegrated_prices()
    returns = [y[i] / y[i - 1] - 1.0 for i in range(1, len(y))]
    other = [x[i] / x[i - 1] - 1.0 for i in range(1, len(x))]

    stats = m.pair_statistics(returns, other, y, x)

    assert stats["cointegration"]["is_cointegrated"] is True
    assert stats["cointegration"]["observations"] == len(y)


def test_monte_carlo_is_reproducible_and_orders_percentiles():
    daily = [0.01, -0.02, 0.005, -0.03, 0.02, 0.0, -0.01, 0.015] * 6

    out = m.monte_carlo_forecast(daily, 100_000.0, 63, simulations=400)
    again = m.monte_carlo_forecast(daily, 100_000.0, 63, simulations=400)

    # фиксированное зерно: один и тот же вход даёт один и тот же прогноз
    assert out == again
    assert len(out["points"]) == 64
    assert out["points"][0]["p50"] == pytest.approx(100_000.0)
    for point in out["points"]:
        assert point["p5"] <= point["p25"] <= point["p50"] <= point["p75"] <= point["p95"]

    assert 0.0 <= out["probability_of_loss"] <= 1.0
    assert out["var_95"] >= 0.0
    # ES — средний убыток за границей VaR, он не может быть меньше VaR
    assert out["es_95"] >= out["var_95"]
    assert out["final"]["min"] <= out["final"]["p5"]
    assert out["final"]["max"] >= out["final"]["p95"]


def test_monte_carlo_with_constant_return_has_no_spread():
    out = m.monte_carlo_forecast([0.001] * 40, 1000.0, 21, simulations=50)

    assert out["final"]["p5"] == pytest.approx(out["final"]["p95"])
    assert out["probability_of_loss"] == 0.0
    assert out["var_95"] == 0.0
    assert out["median_return"] > 0


def test_monte_carlo_requires_history_and_value():
    assert m.monte_carlo_forecast([0.01] * 10, 1000.0, 21) is None
    assert m.monte_carlo_forecast([0.01] * 40, 0.0, 21) is None


def test_returns_on_grid_forward_fills_and_skips_leading_gap():
    days = [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7), date(2026, 1, 8)]
    prices = [(date(2026, 1, 6), 100.0), (date(2026, 1, 8), 110.0)]
    out = dict(_returns_on_grid(prices, days))

    # до первой цены доходности нет, первый день лишь задаёт базу
    assert date(2026, 1, 5) not in out
    assert date(2026, 1, 6) not in out
    assert out[date(2026, 1, 7)] == pytest.approx(0.0)   # цена протянута
    assert out[date(2026, 1, 8)] == pytest.approx(0.1)


# ------------------------------------------------------------- облигации


def _annual_bond(years: int, coupon: float, face: float = 1000) -> list[bond_math.CashFlow]:
    today = date(2026, 1, 1)
    flows = [
        bond_math.CashFlow(today + timedelta(days=365 * i), coupon, "COUPON")
        for i in range(1, years + 1)
    ]
    flows.append(bond_math.CashFlow(today + timedelta(days=365 * years), face, "MATURITY"))
    return flows


def test_bond_priced_at_par_yields_its_coupon():
    flows = _annual_bond(3, 100)
    y = bond_math.compute_bond_yields(
        flows, clean_price=1000, accrued_interest=0, face_value=1000,
        as_of=date(2026, 1, 1), maturity_date=date(2028, 12, 31), coupons_per_year=1,
    )
    assert y.current_yield == pytest.approx(0.10, abs=1e-3)
    assert y.effective_yield == pytest.approx(0.10, abs=2e-3)


def test_discount_bond_yields_more_than_coupon():
    flows = _annual_bond(3, 100)
    y = bond_math.compute_bond_yields(
        flows, clean_price=900, accrued_interest=0, face_value=1000,
        as_of=date(2026, 1, 1), maturity_date=date(2028, 12, 31), coupons_per_year=1,
    )
    assert y.effective_yield > 0.10
    assert y.current_yield == pytest.approx(100 / 900, abs=1e-4)


def test_duration_is_shorter_than_maturity_and_below_it_for_coupon_bond():
    flows = _annual_bond(3, 100)
    y = bond_math.compute_bond_yields(
        flows, clean_price=1000, accrued_interest=0, face_value=1000,
        as_of=date(2026, 1, 1), maturity_date=date(2028, 12, 31), coupons_per_year=1,
    )
    assert 2.0 < y.macaulay_duration_years < 3.0
    assert y.modified_duration < y.macaulay_duration_years


def test_portfolio_summary_weights_modified_duration_and_dv01():
    flows = _annual_bond(3, 100)
    y = bond_math.compute_bond_yields(
        flows, clean_price=1000, accrued_interest=0, face_value=1000,
        as_of=date(2026, 1, 1), maturity_date=date(2028, 12, 31), coupons_per_year=1,
    )
    summary = bond_math.portfolio_bond_summary([(y, 100_000.0)])

    assert summary["weighted_modified_duration"] == pytest.approx(y.modified_duration)
    assert summary["dv01"] == pytest.approx(y.modified_duration * 100_000.0 * 1e-4)
    assert bond_math.dv01(None, 1000.0) is None
    assert bond_math.portfolio_bond_summary([])["dv01"] is None


def test_zero_coupon_duration_equals_maturity():
    flows = [bond_math.CashFlow(date(2029, 1, 1), 1000, "MATURITY")]
    y = bond_math.compute_bond_yields(
        flows, clean_price=700, accrued_interest=0, face_value=1000,
        as_of=date(2026, 1, 1), maturity_date=date(2029, 1, 1),
    )
    assert y.macaulay_duration_years == pytest.approx(3.0, abs=0.02)


def test_convexity_of_zero_coupon_matches_formula():
    as_of = date(2026, 1, 1)
    horizon = date(2028, 1, 1)
    rate = 0.12
    flows = [
        bond_math.CashFlow(horizon, 1000 * (1 + rate) ** 2, "MATURITY")
    ]
    y = bond_math.compute_bond_yields(
        flows,
        clean_price=1000,
        accrued_interest=0,
        face_value=1000,
        as_of=as_of,
        maturity_date=horizon,
    )
    assert y.convexity == pytest.approx(2 * 3 / (1 + rate) ** 2, rel=1e-6)


def test_z_spread_is_zero_on_the_curve():
    as_of = date(2026, 1, 1)
    flows = _annual_bond(3, 100)
    curve = [(1.0, 0.10), (2.0, 0.11), (3.0, 0.12)]
    price = 0.0
    for flow in flows:
        t = (flow.date - as_of).days / 365
        z = bond_math.interpolate_curve(curve, t)
        price += flow.amount / (1 + z) ** t

    spread = bond_math.z_spread(flows, price, as_of, curve)

    assert spread == pytest.approx(0.0, abs=1e-4)


def test_z_spread_finds_deep_negative_spread_of_short_premium_bond():
    as_of = date(2026, 1, 1)
    horizon = date(2026, 4, 1)
    flows = [bond_math.CashFlow(horizon, 1000, "MATURITY")]
    tenor = (horizon - as_of).days / 365
    curve = [(0.25, 0.10)]
    expected = (1000 / 1200) ** (1 / tenor) - 1.10

    spread = bond_math.z_spread(flows, 1200, as_of, curve)

    assert expected < -0.5
    assert spread == pytest.approx(expected, abs=1e-6)


def test_z_spread_grows_when_price_falls():
    as_of = date(2026, 1, 1)
    flows = _annual_bond(3, 100)
    curve = [(1.0, 0.10), (2.0, 0.11), (3.0, 0.12)]
    shifted = [(tenor, rate + 0.02) for tenor, rate in curve]
    price = 0.0
    for flow in flows:
        t = (flow.date - as_of).days / 365
        z = bond_math.interpolate_curve(shifted, t)
        price += flow.amount / (1 + z) ** t

    spread = bond_math.z_spread(flows, price, as_of, curve)

    assert spread == pytest.approx(0.02, abs=1e-4)


def test_flows_to_horizon_replaces_amortization_with_redemption():
    as_of = date(2026, 1, 1)
    flows = [
        bond_math.CashFlow(date(2026, 6, 1), 50, "COUPON"),
        bond_math.CashFlow(date(2027, 1, 1), 50, "COUPON"),
        bond_math.CashFlow(date(2027, 1, 1), 500, "AMORTIZATION"),
        bond_math.CashFlow(date(2028, 1, 1), 500, "MATURITY"),
    ]

    trimmed = bond_math.flows_to_horizon(
        flows, as_of, date(2027, 1, 1), 1000
    )

    assert [flow.amount for flow in trimmed] == [50, 50, 1000]
    assert trimmed[-1].kind == "MATURITY"


def test_yield_to_offer_uses_full_redemption_at_horizon():
    flows = _annual_bond(3, 100)
    as_of = date(2026, 1, 1)

    yto = bond_math.yield_to_offer(
        flows, 1000, 0, date(2027, 1, 1), 1000, as_of
    )

    assert yto == pytest.approx(0.10, abs=2e-3)


def test_accrued_interest_is_part_of_price_for_yield():
    flows = _annual_bond(2, 100)
    clean = bond_math.compute_bond_yields(
        flows, 1000, 0, 1000, date(2026, 1, 1), date(2027, 12, 31), 1
    )
    dirty = bond_math.compute_bond_yields(
        flows, 1000, 50, 1000, date(2026, 1, 1), date(2027, 12, 31), 1
    )
    assert dirty.effective_yield < clean.effective_yield


# ---------------------------------------------------------------- импорт


def test_parse_number_handles_russian_decimals():
    assert parse_number("1355,8") == pytest.approx(1355.8)
    assert parse_number("1 355,80") == pytest.approx(1355.8)
    assert parse_number("") == 0.0


@pytest.mark.parametrize(
    "price,quantity,held,expected",
    [
        (30.77, 30.77, 1, 30.77),    # сумма продублирована в обеих колонках
        (29.01, 1, 1, 29.01),        # Quantity — число бумаг
        (19.15, 57.45, 3, 57.45),    # Quantity — уже сумма выплаты
        (17.26, 155.34, 0, 155.34),  # позиция закрыта, дробное число = сумма
        (59.82, 59.82, 1000, 59.82),
    ],
)
def test_payment_amount_resolution(price, quantity, held, expected):
    amount, rule = resolve_payment_amount(price, quantity, held)
    assert amount == pytest.approx(expected)
    assert rule


def test_parse_csv_reads_expected_columns():
    csv = (
        "Event,Date,Symbol,Price,Quantity,Currency,FeeTax,Exchange,NKD,"
        "FeeCurrency,DoNotAdjustCash,Note\n"
        'BUY,2025-07-22 00:00:00,RU000A10C5K9,"1000","3",RUB,"24",MCX,"0","RUB","False",""\n'
        'DIVIDEND,2025-08-21 00:00:00,RU000A10C5K9,"19,15","57,45",RUB,"0",MCX,"","RUB","False",""\n'
        'SPLIT,2026-04-16 03:00:00,T,"10","0",RUB,"0",MCX,"0","","",""\n'
    )
    result = parse_csv(csv)
    assert not result.errors
    assert [r.type for r in result.rows] == ["BUY", "DIVIDEND", "SPLIT"]
    assert result.rows[0].amount == pytest.approx(3000)
    assert result.rows[0].fee == pytest.approx(24)
    assert result.rows[1].amount == pytest.approx(57.45)
    assert result.symbols == ["RU000A10C5K9", "T"]


def test_parse_csv_rejects_foreign_header():
    with pytest.raises(Exception):
        parse_csv("foo,bar\n1,2\n")


def test_duplicate_rows_get_distinct_ids():
    line = 'BUY,2025-07-22 00:00:00,SBER,"300","1",RUB,"1",MCX,"0","RUB","False",""\n'
    header = (
        "Event,Date,Symbol,Price,Quantity,Currency,FeeTax,Exchange,NKD,"
        "FeeCurrency,DoNotAdjustCash,Note\n"
    )
    result = parse_csv(header + line + line)
    assert len({r.external_id for r in result.rows}) == 2
