"""Расчёты опционов: Блэк–Шоулз, IV, P/L, классификация и роллы."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.services import options as opt

TODAY = date(2026, 11, 27)
RATE = 0.16


def _quote(
    *,
    underlying: str = "SBER",
    kind: str = "call",
    strike: float = 100.0,
    spot: float = 100.0,
    expiry: date | None = None,
    bid: float | None = None,
    ask: float | None = None,
    last: float | None = None,
    prev_settle: float | None = None,
    open_interest: float = 10.0,
    secid: str | None = None,
) -> opt.OptionQuote:
    return opt.OptionQuote(
        secid=secid or f"{underlying}-{kind}-{strike:g}",
        asset_code=underlying,
        underlying=underlying,
        kind=kind,
        strike=strike,
        expiry=expiry or TODAY + timedelta(days=30),
        spot=spot,
        bid=bid,
        ask=ask,
        last=last,
        prev_settle=prev_settle,
        open_interest=open_interest,
    )


def _priced(
    *,
    underlying: str = "SBER",
    kind: str = "call",
    strike: float = 100.0,
    spot: float = 100.0,
    vol: float = 0.3,
    days: int = 30,
) -> opt.OptionQuote:
    price = opt.black_scholes(spot, strike, days / 365.0, RATE, vol, kind)
    return _quote(
        underlying=underlying,
        kind=kind,
        strike=strike,
        spot=spot,
        expiry=TODAY + timedelta(days=days),
        bid=price - 0.01,
        ask=price + 0.01,
    )


# ------------------------------------------------------------------ модель


def test_black_scholes_matches_reference_value():
    # S=K=100, r=0, sigma=0.2, t=1 → 7.9656
    assert opt.black_scholes(100, 100, 1.0, 0.0, 0.2, "call") == pytest.approx(7.9656, abs=1e-3)


def test_put_call_parity():
    call = opt.black_scholes(100, 95, 0.5, 0.16, 0.25, "call")
    put = opt.black_scholes(100, 95, 0.5, 0.16, 0.25, "put")
    assert call - put == pytest.approx(100 - 95 * 2.718281828 ** (-0.16 * 0.5), abs=1e-6)


@pytest.mark.parametrize("kind", ["call", "put"])
def test_implied_vol_roundtrip(kind: str):
    price = opt.black_scholes(100, 105, 0.25, RATE, 0.37, kind)
    value = opt.implied_vol(price, 100, 105, 0.25, RATE, kind)
    assert value == pytest.approx(0.37, abs=1e-5)


def test_implied_vol_rejects_price_below_intrinsic():
    assert opt.implied_vol(1.0, 120, 100, 0.25, RATE, "call") is None


def test_expired_option_is_intrinsic():
    assert opt.black_scholes(120, 100, 0.0, RATE, 0.3, "call") == pytest.approx(20.0)
    assert opt.black_scholes(80, 100, 0.0, RATE, 0.3, "put") == pytest.approx(20.0)


def test_mid_prefers_spread_then_last_then_settle():
    assert _quote(bid=4.9, ask=5.1, last=4.0, prev_settle=3.0).mid == pytest.approx(5.0)
    assert _quote(last=4.0, prev_settle=3.0).mid == pytest.approx(4.0)
    assert _quote(prev_settle=3.0).mid == pytest.approx(3.0)
    assert _quote().mid is None


def test_two_sided_requires_valid_bid_and_ask():
    assert _quote(bid=4.9, ask=5.1).two_sided is True
    assert _quote(bid=0, ask=5.1).two_sided is False
    assert _quote(bid=4.9, ask=0).two_sided is False
    assert _quote(bid=5.1, ask=4.9).two_sided is False


def test_strict_iv_skips_one_sided_market():
    quote = _quote(bid=0.31, ask=0, last=2.0)
    assert opt.quote_iv(quote, TODAY, RATE, strict=True) is None
    # без строгого режима последняя сделка допустима
    assert opt.quote_iv(quote, TODAY, RATE) is not None


# ---------------------------------------------------------------- парсинг


def test_parse_board_keeps_only_stock_options():
    payload = {
        "securities": {
            "columns": [
                "SECID",
                "ASSETCODE",
                "OPTIONTYPE",
                "STRIKE",
                "LASTTRADEDATE",
                "UNDERLYINGASSET",
                "UNDERLYINGTYPE",
                "UNDERLYINGSETTLEPRICE",
                "PREVSETTLEPRICE",
                "IMNP",
                "IMP",
                "PREVOPENPOSITION",
            ],
            "data": [
                [
                    "SBERC110",
                    "SBRF",
                    "C",
                    110,
                    "2026-12-17",
                    "SBER",
                    "S",
                    100,
                    2.5,
                    40.5,
                    41.0,
                    100,
                ],
                [
                    "SBRFC110",
                    "SBRF",
                    "C",
                    110,
                    "2026-12-17",
                    "SBRF",
                    "F",
                    100,
                    2.5,
                    40.5,
                    41.0,
                    100,
                ],
                [
                    "SBERP100",
                    "SBRF",
                    "P",
                    100,
                    "2026-12-17",
                    "SBER",
                    "S",
                    100,
                    3.0,
                    None,
                    None,
                    50,
                ],
            ],
        },
        "marketdata": {
            "columns": ["SECID", "BID", "OFFER", "LAST", "OPENPOSITION"],
            "data": [
                ["SBERC110", 2.4, 2.6, 2.5, 120],
                ["SBERP100", 2.9, 3.1, 3.0, 70],
            ],
        },
    }

    quotes = opt._parse_board(payload, today=TODAY)

    assert [q.secid for q in quotes] == ["SBERC110", "SBERP100"]
    call = quotes[0]
    assert call.kind == "call"
    assert call.underlying == "SBER"
    assert call.strike == 110
    assert call.mid == pytest.approx(2.5)
    assert call.two_sided is True
    assert call.open_interest == 120
    assert quotes[1].kind == "put"


def test_list_assets_groups_expiries():
    near = TODAY + timedelta(days=20)
    far = TODAY + timedelta(days=60)
    quotes = [
        _quote(strike=100, expiry=near),
        _quote(kind="put", strike=100, expiry=near),
        _quote(strike=100, expiry=far),
    ]
    assets = opt.list_assets(quotes, TODAY)

    assert len(assets) == 1
    assert assets[0]["underlying"] == "SBER"
    assert [item["date"] for item in assets[0]["expiries"]] == [
        near.isoformat(),
        far.isoformat(),
    ]


# ---------------------------------------------------------------- сканер


def test_scanner_ranks_by_atm_iv():
    quotes = [
        _priced(underlying="AAA", vol=0.55),
        _priced(underlying="AAA", kind="put", vol=0.55),
        _priced(underlying="BBB", vol=0.20),
        _priced(underlying="BBB", kind="put", vol=0.20),
    ]

    rows = opt.build_scanner(quotes, TODAY, RATE)

    assert [row.underlying for row in rows] == ["AAA", "BBB"]
    assert rows[0].atm_iv == pytest.approx(0.55, abs=0.01)
    assert rows[1].atm_iv == pytest.approx(0.20, abs=0.01)


def test_scanner_skips_series_outside_day_window():
    quotes = [
        _priced(underlying="AAA", days=5),
        _priced(underlying="AAA", kind="put", days=5),
    ]
    assert opt.build_scanner(quotes, TODAY, RATE, min_days=7) == []


def test_scanner_skips_one_sided_quotes():
    # Как у неликвидных серий: есть только одна сторона рынка и старая сделка.
    quotes = [
        _quote(underlying="AAA", bid=0.31, ask=0, last=0.79),
        _quote(underlying="AAA", kind="put", bid=0, ask=1.14),
    ]
    assert opt.build_scanner(quotes, TODAY, RATE) == []


def test_scanner_skips_inconsistent_call_and_put_iv():
    # Котировки колла и пута на один страйк должны давать близкую IV.
    quotes = [
        _priced(underlying="AAA", vol=0.2),
        _priced(underlying="AAA", kind="put", vol=0.8),
    ]
    assert opt.build_scanner(quotes, TODAY, RATE) == []


def test_scanner_can_trust_exchange_iv_without_consistency_check():
    # Сканер заменяет расчёт по спреду биржевым VOLAT, поэтому расхождение
    # IV колла и пута не должно выбрасывать серию до запроса VOLAT.
    quotes = [
        _priced(underlying="AAA", vol=0.2),
        _priced(underlying="AAA", kind="put", vol=0.8),
    ]
    rows = opt.build_scanner(quotes, TODAY, RATE, require_consistent=False)
    assert len(rows) == 1


def _optionboard(expiry: date, call: list[list[float]], put: list[list[float]]) -> dict:
    return {
        "asset": {
            "columns": ["LASTDELDATE"],
            "data": [[expiry.isoformat()]],
        },
        "call": {"columns": ["STRIKE", "VOLAT"], "data": call},
        "put": {"columns": ["STRIKE", "VOLAT"], "data": put},
    }


def test_parse_exchange_volat_takes_atm_strike():
    expiry = TODAY + timedelta(days=30)
    payload = _optionboard(
        expiry,
        [[90.0, 40.0], [100.0, 44.12], [110.0, 50.0]],
        [[90.0, 39.0], [100.0, 44.12], [110.0, 51.0]],
    )
    assert opt.parse_exchange_volat(payload, expiry, 100) == pytest.approx(0.4412)


def test_parse_exchange_volat_rejects_another_expiry():
    expiry = TODAY + timedelta(days=30)
    payload = _optionboard(
        TODAY + timedelta(days=60),
        [[100.0, 44.12]],
        [[100.0, 44.12]],
    )
    assert opt.parse_exchange_volat(payload, expiry, 100) is None


def test_parse_exchange_volat_returns_none_without_rows():
    expiry = TODAY + timedelta(days=30)
    payload = _optionboard(expiry, [], [])
    assert opt.parse_exchange_volat(payload, expiry, 100) is None


def test_scanner_prefers_series_with_both_sides():
    quotes = [
        _priced(underlying="AAA", days=15),
        _priced(underlying="AAA", kind="put", days=15),
        _priced(underlying="AAA", days=40),
    ]
    rows = opt.build_scanner(quotes, TODAY, RATE)
    assert rows[0].days == 15


# ---------------------------------------------------------------- позиции


def test_leg_multiplier_and_serialization():
    leg = opt.leg_from_dict(
        {"kind": "call", "side": "short", "quantity": 2, "entry_price": 5, "lotsize": 100}
    )
    assert leg.multiplier == 100
    payload = opt.leg_payload(leg, 100, TODAY, RATE)
    assert payload["lotsize"] == 100


def test_classify_covered_call_requires_enough_shares():
    stock = opt.Leg(kind="stock", side="long", quantity=100, entry_price=100)
    call = opt.Leg(
        kind="call",
        side="short",
        quantity=1,
        entry_price=5,
        strike=110,
        expiry=TODAY + timedelta(days=30),
        iv=0.3,
        lotsize=100,
    )

    result = opt.classify([stock, call], 100)
    assert "covered_call" in result["tags"]
    assert result["covered_call"]["covered"] is True
    assert result["covered_call"]["covered_contracts"] == 1

    partial = opt.classify([stock, call, call], 100)
    assert "partially_covered_call" in partial["tags"]
    assert partial["covered_call"]["covered_contracts"] == 1


def test_classify_cash_secured_put_checks_cash():
    put = opt.Leg(
        kind="put",
        side="short",
        quantity=1,
        entry_price=4,
        strike=90,
        expiry=TODAY + timedelta(days=30),
        iv=0.3,
        lotsize=100,
    )

    secured = opt.classify([put], 100, cash=10_000)
    assert "cash_secured_put" in secured["tags"]
    assert secured["cash_secured_put"]["secured"] is True
    assert secured["cash_secured_put"]["shortfall"] == pytest.approx(0.0)

    unsecured = opt.classify([put], 100, cash=5_000)
    assert "unsecured_put" in unsecured["tags"]
    assert unsecured["cash_secured_put"]["secured"] is False
    assert unsecured["cash_secured_put"]["shortfall"] == pytest.approx(4_000.0)

    unknown = opt.classify([put], 100, cash=None)
    assert "short_put" in unknown["tags"]
    assert unknown["cash_secured_put"]["secured"] is None


def test_classify_spreads():
    long_call = opt.Leg(
        kind="call", side="long", quantity=1, entry_price=5, strike=100,
        expiry=TODAY + timedelta(days=30), iv=0.3, lotsize=100,
    )
    short_call = opt.Leg(
        kind="call", side="short", quantity=1, entry_price=2, strike=110,
        expiry=TODAY + timedelta(days=30), iv=0.3, lotsize=100,
    )
    assert "bull_call_spread" in opt.classify([long_call, short_call], 100)["tags"]
    # медвежий: продан низкий страйк, куплен высокий
    bear_short = opt.Leg(
        kind="call", side="short", quantity=1, entry_price=5, strike=100,
        expiry=TODAY + timedelta(days=30), iv=0.3, lotsize=100,
    )
    bear_long = opt.Leg(
        kind="call", side="long", quantity=1, entry_price=2, strike=110,
        expiry=TODAY + timedelta(days=30), iv=0.3, lotsize=100,
    )
    assert "bear_call_spread" in opt.classify([bear_short, bear_long], 100)["tags"]


# ------------------------------------------------------------------ P/L


def _covered_call_legs() -> list[opt.Leg]:
    return [
        opt.Leg(kind="stock", side="long", quantity=100, entry_price=100),
        opt.Leg(
            kind="call",
            side="short",
            quantity=1,
            entry_price=5,
            strike=110,
            expiry=TODAY + timedelta(days=30),
            iv=0.3,
            lotsize=100,
        ),
    ]


def test_covered_call_curve_breakeven_and_extremes():
    result = opt.build_strategy(_covered_call_legs(), "SBER", 100, TODAY, RATE, cash=100_000)
    curve = result["curve"]
    metrics = result["metrics"]

    assert curve["breakevens"] == pytest.approx([95.0], abs=0.01)
    assert metrics["max_profit"] == pytest.approx(1500.0, abs=1.0)
    assert metrics["max_loss"] == pytest.approx(-9500.0, abs=1.0)
    assert metrics["net_premium"] == pytest.approx(500.0, abs=1e-6)
    assert metrics["unbounded_profit"] is False
    assert metrics["unbounded_loss"] is False
    assert result["classification"]["covered_call"]["covered"] is True


def test_long_stock_has_unbounded_profit():
    legs = [opt.Leg(kind="stock", side="long", quantity=10, entry_price=100)]
    result = opt.build_strategy(legs, "SBER", 100, TODAY, RATE)
    assert result["metrics"]["unbounded_profit"] is True
    assert result["metrics"]["max_loss"] == pytest.approx(-1000.0, abs=1.0)


def test_curve_horizon_is_half_of_nearest_expiry():
    result = opt.build_strategy(_covered_call_legs(), "SBER", 100, TODAY, RATE)
    assert result["curve"]["horizon_days"] == 15


# ------------------------------------------------------------------ роллы


def test_roll_compares_before_and_after():
    legs = _covered_call_legs()
    roll = opt.RollSpec(
        leg_index=1,
        new_expiry=TODAY + timedelta(days=60),
        new_strike=115,
        new_price=6,
        new_iv=0.3,
        new_lotsize=100,
        close_price=5.0,
    )

    result = opt.build_strategy(legs, "SBER", 100, TODAY, RATE, roll=roll)
    data = result["roll"]

    assert data["realized_pnl"] == pytest.approx(0.0, abs=1e-6)
    assert data["net_credit"] == pytest.approx(100.0, abs=1e-6)
    assert data["new"]["strike"] == 115
    assert data["before"]["prices"] == data["after"]["prices"]
    assert data["after_metrics"]["max_profit"] > data["before_metrics"]["max_profit"]


def test_roll_rejects_stock_leg():
    legs = _covered_call_legs()
    roll = opt.RollSpec(
        leg_index=0,
        new_expiry=TODAY + timedelta(days=60),
        new_strike=115,
        new_price=6,
    )
    with pytest.raises(ValueError):
        opt.build_strategy(legs, "SBER", 100, TODAY, RATE, roll=roll)


def test_roll_index_out_of_range():
    roll = opt.RollSpec(
        leg_index=5,
        new_expiry=TODAY + timedelta(days=60),
        new_strike=115,
        new_price=6,
    )
    with pytest.raises(ValueError):
        opt.build_strategy(_covered_call_legs(), "SBER", 100, TODAY, RATE, roll=roll)
