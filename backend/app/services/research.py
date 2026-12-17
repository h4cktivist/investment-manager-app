"""Карточка и история любого инструмента Мосбиржи.

Страница «Обзор бумаги» ищет инструмент по тикеру, названию или ISIN, даже
если он не заведён в базе. Здесь собирается всё, что нужно для решения:
история цены, доходности за окна, волатильность и просадка, параметры
облигации с денежным потоком и дивиденды по акциям.

Модуль не пишет в БД: для незаведённых бумаг данные берутся напрямую из ISS,
а для известных — из локальной истории, если она покрывает запрошенный период.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.enums import AssetClass, PaymentKind
from app.models import Asset, IfrsIssuer, PaymentSchedule, PriceHistory, Transaction
from app.services import bond_math
from app.services import metrics as risk
from app.services.dividends import fetch_dividends
from app.services.market_data import is_unresolved
from app.services.moex import MoexError, MoexISS, normalize_price

log = logging.getLogger(__name__)

TRADING_DAYS = 252


class InstrumentNotFound(LookupError):
    """Инструмент не найден ни в базе, ни на Мосбирже."""


# ------------------------------------------------------------------ поиск


def _pick_search_result(rows: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    """Выбирает из выдачи ISS самый точный результат.

    Сначала совпадение по тикеру, затем по ISIN, иначе первый торгуемый
    инструмент — поиск по названию часто возвращает несколько бумаг.
    """
    code = query.strip().upper()
    for row in rows:
        if (row.get("secid") or "").upper() == code:
            return row
    for row in rows:
        if (row.get("isin") or "").upper() == code:
            return row
    return rows[0] if rows else None


def _instrument_from_info(info: dict[str, Any], fallback: dict[str, Any] | None) -> Any:
    """Собирает объект с полями Asset для незаведённой в базе бумаги."""
    fallback = fallback or {}
    return SimpleNamespace(
        id=0,
        secid=info.get("secid") or fallback.get("secid"),
        name=info.get("name") or fallback.get("name") or fallback.get("secid"),
        short_name=info.get("short_name") or fallback.get("short_name"),
        asset_class=info.get("asset_class") or fallback.get("asset_class") or "SHARE",
        currency=info.get("currency") or "RUB",
        engine=info.get("engine") or fallback.get("engine"),
        market=info.get("market"),
        board=info.get("board") or fallback.get("board"),
        isin=info.get("isin") or fallback.get("isin"),
        lot_size=info.get("lot_size") or 1,
        face_value=info.get("face_value"),
        initial_face_value=info.get("initial_face_value"),
        coupon_rate=info.get("coupon_rate"),
        coupon_period=info.get("coupon_period"),
        maturity_date=info.get("maturity_date"),
        offer_date=info.get("offer_date"),
        is_custom=False,
        is_active=bool(info.get("is_traded", True)),
        issuer_id=None,
    )


async def resolve_instrument(
    db: AsyncSession, query: str, iss: MoexISS
) -> tuple[Any, dict[str, Any]]:
    """Находит бумагу по тикеру, названию или ISIN.

    Возвращает объект инструмента и метаданные: эмитент, ИНН, наличие в
    портфеле. Для бумаги из базы справочник не перезапрашивается.
    """
    code = query.strip().upper()
    asset = await db.scalar(select(Asset).where(Asset.secid == code))

    if asset is not None and not is_unresolved(asset):
        issuer = await db.get(IfrsIssuer, asset.issuer_id) if asset.issuer_id else None
        trades = await db.scalar(
            select(func.count(Transaction.id)).where(Transaction.asset_id == asset.id)
        )
        return asset, {
            "issuer": issuer.name if issuer else None,
            "issuer_inn": issuer.inn if issuer else None,
            "in_portfolio": bool(trades),
            "asset_id": asset.id,
        }

    rows: list[dict[str, Any]] = []
    try:
        rows = await iss.search(query, limit=10)
    except Exception as exc:  # noqa: BLE001 — ISS может быть недоступен
        log.warning("ISS search(%s): %s", query, exc)

    chosen = _pick_search_result(rows, query)
    info: dict[str, Any] | None = None
    if chosen and chosen.get("secid"):
        try:
            info = await iss.security_info(chosen["secid"])
        except Exception as exc:  # noqa: BLE001
            log.warning("ISS security_info(%s): %s", chosen["secid"], exc)

    if info is None and asset is None:
        try:
            info = await iss.security_info(code)
        except Exception as exc:  # noqa: BLE001
            log.warning("ISS security_info(%s): %s", code, exc)

    if info is None:
        if asset is None:
            raise InstrumentNotFound(query)
        return asset, {"issuer": None, "issuer_inn": None, "in_portfolio": False, "asset_id": asset.id}

    instrument = _instrument_from_info(info, chosen)
    issuer = (chosen or {}).get("issuer")
    issuer_inn = (chosen or {}).get("issuer_inn")

    if asset is not None and asset.issuer_id:
        issuer_row = await db.get(IfrsIssuer, asset.issuer_id)
        if issuer_row:
            issuer = issuer_row.name
            issuer_inn = issuer_row.inn

    return instrument, {
        "issuer": issuer,
        "issuer_inn": issuer_inn,
        "in_portfolio": False,
        "asset_id": asset.id if asset is not None else None,
    }


# --------------------------------------------------------------- история


def _covers(points: list[dict[str, Any]], start: date) -> bool:
    """Достаточно ли локальной истории, чтобы не идти в ISS."""
    if len(points) < 5:
        return False
    return (
        points[0]["date"] <= start + timedelta(days=45)
        and points[-1]["date"] >= date.today() - timedelta(days=10)
    )


def _bond_pct(asset_class: str, raw_close: float, face: float | None) -> float | None:
    if asset_class != AssetClass.BOND.value or not face:
        return None
    return raw_close


async def load_price_points(
    db: AsyncSession, asset: Any, iss: MoexISS, days: int
) -> list[dict[str, Any]]:
    """Дневные цены за период: локальная история или ISS."""
    start = date.today() - timedelta(days=days)
    points: list[dict[str, Any]] = []

    if getattr(asset, "id", 0):
        rows = (
            await db.execute(
                select(
                    PriceHistory.date,
                    PriceHistory.close_norm,
                    PriceHistory.accrued_interest,
                    PriceHistory.volume,
                )
                .where(PriceHistory.asset_id == asset.id, PriceHistory.date >= start)
                .order_by(PriceHistory.date)
            )
        ).all()
        face = float(asset.face_value or asset.initial_face_value or 0) or None
        points = [
            {
                "date": row[0],
                "close": float(row[1]),
                "close_pct": (
                    float(row[1]) / face * 100
                    if asset.asset_class == AssetClass.BOND.value and face
                    else None
                ),
                "accrued_interest": float(row[2]) if row[2] is not None else None,
                "volume": float(row[3]) if row[3] is not None else None,
            }
            for row in rows
            if row[1] is not None
        ]

    if _covers(points, start):
        return points
    if asset.is_custom or not asset.engine or not asset.market:
        return points

    try:
        rows = await iss.history(
            asset.engine, asset.market, asset.secid, start, date.today(), board=asset.board
        )
    except MoexError as exc:
        log.warning("ISS history(%s): %s", asset.secid, exc)
        return points
    if not rows and asset.board:
        try:
            rows = await iss.history(asset.engine, asset.market, asset.secid, start, date.today())
        except MoexError as exc:
            log.warning("ISS history(%s) без доски: %s", asset.secid, exc)
            return points
    if not rows:
        return points

    face = float(asset.face_value or asset.initial_face_value or 0) or None
    out: list[dict[str, Any]] = []
    for row in rows:
        close = row.get("close")
        if close is None:
            continue
        row_face = row.get("face_value") or face
        out.append(
            {
                "date": row["date"],
                "close": normalize_price(asset.asset_class, close, row_face),
                "close_pct": _bond_pct(asset.asset_class, close, row_face),
                "accrued_interest": row.get("accrued_interest"),
                "volume": row.get("volume"),
            }
        )
    return out


# ------------------------------------------------------------------ метрики


def _max_drawdown(closes: list[float]) -> float | None:
    if len(closes) < 2:
        return None
    peak = closes[0]
    worst = 0.0
    for value in closes[1:]:
        peak = max(peak, value)
        if peak > 0:
            worst = min(worst, value / peak - 1.0)
    return worst


def _return_since(
    points: list[dict[str, Any]], since: date, tolerance_days: int = 10
) -> float | None:
    """Доходность от ближайшей точки после ``since`` до последней цены."""
    if not points:
        return None
    last = points[-1]["close"]
    base_point = next((point for point in points if point["date"] >= since), None)
    if base_point is None or base_point["close"] <= 0:
        return None
    if (base_point["date"] - since).days > tolerance_days:
        return None
    return last / base_point["close"] - 1.0


def window_returns(points: list[dict[str, Any]], as_of: date) -> dict[str, float | None]:
    """Доходности за стандартные окна. Нет истории — None, а не ноль."""
    return {
        "week": _return_since(points, as_of - timedelta(days=7), tolerance_days=7),
        "month": _return_since(points, as_of - timedelta(days=30)),
        "quarter": _return_since(points, as_of - timedelta(days=91), tolerance_days=20),
        "half_year": _return_since(points, as_of - timedelta(days=182), tolerance_days=30),
        "ytd": _return_since(points, date(as_of.year, 1, 1), tolerance_days=20),
        "year": _return_since(points, as_of - timedelta(days=365), tolerance_days=45),
        "three_years": _return_since(points, as_of - timedelta(days=1095), tolerance_days=90),
    }


def compute_stats(points: list[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """Доходность, риск и диапазон цен по дневному ряду."""
    empty = {
        "observations": 0,
        "start": None,
        "end": None,
        "first": None,
        "last": None,
        "high": None,
        "low": None,
        "high_52w": None,
        "low_52w": None,
        "volatility": None,
        "max_drawdown": None,
        "total_return": None,
        "annual_return": None,
        "avg_turnover": None,
        "returns": window_returns([], as_of),
    }
    if not points:
        return empty

    closes = [point["close"] for point in points]
    first, last = closes[0], closes[-1]
    returns = [
        closes[i] / closes[i - 1] - 1.0
        for i in range(1, len(closes))
        if closes[i - 1] > 0
    ]
    span = (points[-1]["date"] - points[0]["date"]).days
    total = last / first - 1.0 if first > 0 else None

    year_points = [point for point in points if point["date"] >= as_of - timedelta(days=365)]
    volumes = [point["volume"] for point in points if point.get("volume")]

    return {
        "observations": len(points),
        "start": points[0]["date"],
        "end": points[-1]["date"],
        "first": first,
        "last": last,
        "high": max(closes),
        "low": min(closes),
        "high_52w": max(point["close"] for point in year_points) if year_points else None,
        "low_52w": min(point["close"] for point in year_points) if year_points else None,
        "volatility": risk.volatility(returns) if len(returns) >= 2 else None,
        "max_drawdown": _max_drawdown(closes),
        "total_return": total,
        "annual_return": risk.annualize(total, span) if total is not None else None,
        "avg_turnover": sum(volumes) / len(volumes) if volumes else None,
        "returns": window_returns(points, as_of),
    }


# --------------------------------------------------------------- облигации


def _coupon_frequency(asset: Any, coupons: list[dict[str, Any]]) -> tuple[int | None, int | None]:
    if asset.coupon_period:
        period = int(asset.coupon_period)
        return max(round(365 / period), 1), period
    dates = sorted({c["date"] for c in coupons if c.get("date")})
    if len(dates) >= 2:
        gaps = sorted(
            (dates[i] - dates[i - 1]).days
            for i in range(1, len(dates))
            if 0 < (dates[i] - dates[i - 1]).days < 400
        )
        if gaps:
            period = gaps[len(gaps) // 2]
            return max(round(365 / period), 1), period
    return None, None


def _next_offer(
    asset: Any, offers: list[dict[str, Any]], today: date
) -> tuple[date | None, float]:
    """Ближайшая будущая оферта и цена выкупа в процентах от номинала."""
    future = [
        offer
        for offer in offers
        if offer.get("date")
        and offer["date"] > today
        and (not asset.maturity_date or offer["date"] < asset.maturity_date)
    ]
    if future:
        offer = min(future, key=lambda item: item["date"])
        price = offer.get("price")
        if price is None:
            price = offer.get("value")
        price = float(price) if price else 100.0
        return offer["date"], price
    if (
        asset.offer_date
        and asset.offer_date > today
        and (not asset.maturity_date or asset.offer_date < asset.maturity_date)
    ):
        return asset.offer_date, 100.0
    return None, 100.0


def _outstanding_face(
    face: float,
    flows: list[bond_math.CashFlow],
    today: date,
    horizon: date,
) -> float:
    """Остаток номинала на дату горизонта после будущих амортизаций до неё.

    ``face`` — текущий номинал, поэтому уже прошедшие амортизации вычитать
    не нужно: они в нём учтены.
    """
    repaid = sum(
        flow.amount
        for flow in flows
        if flow.kind in ("AMORTIZATION", "MATURITY")
        and today < flow.date < horizon
    )
    return max(face - repaid, 0.0)


async def _bond_data(db: AsyncSession, asset: Any, iss: MoexISS) -> dict[str, list[dict[str, Any]]]:
    try:
        return await iss.bondization(asset.secid)
    except MoexError as exc:
        log.warning("ISS bondization(%s): %s", asset.secid, exc)

    if not getattr(asset, "id", 0):
        return {"coupons": [], "amortizations": [], "offers": []}

    rows = (
        await db.scalars(
            select(PaymentSchedule)
            .where(
                PaymentSchedule.asset_id == asset.id,
                PaymentSchedule.kind.in_(
                    [
                        PaymentKind.COUPON.value,
                        PaymentKind.AMORTIZATION.value,
                        PaymentKind.MATURITY.value,
                        PaymentKind.OFFER.value,
                    ]
                ),
            )
            .order_by(PaymentSchedule.payment_date)
        )
    ).all()
    coupons: list[dict[str, Any]] = []
    amortizations: list[dict[str, Any]] = []
    offers: list[dict[str, Any]] = []
    for row in rows:
        item = {
            "date": row.payment_date,
            "value": float(row.value_per_unit) if row.value_per_unit is not None else None,
            "record_date": row.record_date,
            "currency": row.currency,
        }
        if row.kind == PaymentKind.COUPON.value:
            coupons.append(item)
        elif row.kind == PaymentKind.OFFER.value:
            offers.append({**item, "type": row.note})
        else:
            amortizations.append(item)
    return {"coupons": coupons, "amortizations": amortizations, "offers": offers}


async def build_bond_section(
    db: AsyncSession,
    asset: Any,
    quote: dict[str, Any],
    last_price: float | None,
    iss: MoexISS,
) -> dict[str, Any] | None:
    if asset.asset_class != AssetClass.BOND.value:
        return None

    today = date.today()
    data = await _bond_data(db, asset, iss)
    coupons = data.get("coupons") or []
    amortizations = data.get("amortizations") or []
    offers = data.get("offers") or []

    face = float(asset.face_value or asset.initial_face_value or 0) or 1000.0
    clean = quote.get("price") or last_price or 0.0
    accrued = quote.get("accrued_interest") or 0.0

    known = [c["value"] for c in coupons if c.get("value") is not None]
    forecast_value = known[-1] if known else None

    flows: list[bond_math.CashFlow] = []
    has_forecast = False
    for coupon in coupons:
        value = coupon.get("value")
        is_forecast = value is None
        if is_forecast:
            value = forecast_value
            has_forecast = has_forecast or value is not None
        if value is None or not coupon.get("date"):
            continue
        flows.append(bond_math.CashFlow(coupon["date"], float(value), "COUPON"))

    amort_dates: set[date] = set()
    for amort in amortizations:
        value = amort.get("value")
        if not value or not amort.get("date"):
            continue
        kind = (
            "MATURITY"
            if asset.maturity_date and amort["date"] == asset.maturity_date
            else "AMORTIZATION"
        )
        amort_dates.add(amort["date"])
        flows.append(bond_math.CashFlow(amort["date"], float(value), kind))

    if asset.maturity_date and asset.maturity_date > today and asset.maturity_date not in amort_dates:
        repaid = sum(
            float(a["value"])
            for a in amortizations
            if a.get("value") and a.get("date") and a["date"] <= asset.maturity_date
        )
        remaining = max(face - repaid, 0.0)
        if remaining > 0:
            flows.append(bond_math.CashFlow(asset.maturity_date, remaining, "MATURITY"))

    coupons_per_year, coupon_period_days = _coupon_frequency(asset, coupons)
    flows.sort(key=lambda flow: flow.date)

    yields = bond_math.compute_bond_yields(
        flows=flows,
        clean_price=clean,
        accrued_interest=accrued,
        face_value=face,
        as_of=today,
        maturity_date=asset.maturity_date,
        coupons_per_year=coupons_per_year,
        has_forecast=has_forecast,
    )

    dirty = clean + accrued
    curve: list[tuple[float, float]] = []
    curve_date: date | None = None
    try:
        points = await iss.zcyc()
        curve = [(point["tenor"], point["value"] / 100.0) for point in points]
        curve_date = next(
            (point["date"] for point in points if point.get("date")), None
        )
    except MoexError as exc:
        log.warning("ISS zcyc: %s", exc)

    spread = bond_math.z_spread(flows, dirty, today, curve)

    selected_offer, offer_price_pct = _next_offer(asset, offers, today)
    yield_to_offer = None
    oas = None
    if selected_offer is not None:
        outstanding = _outstanding_face(face, flows, today, selected_offer)
        redemption = outstanding * offer_price_pct / 100.0
        offer_flows = bond_math.flows_to_horizon(
            flows, today, selected_offer, redemption
        )
        yield_to_offer = bond_math.solve_effective_yield(offer_flows, dirty, today)
        oas = bond_math.z_spread(offer_flows, dirty, today, curve)

    amortization_date: date | None = None
    yield_to_amortization = None
    future_amortizations = [
        item
        for item in amortizations
        if item.get("date") and item["date"] > today and item.get("value")
    ]
    if future_amortizations:
        first = min(future_amortizations, key=lambda item: item["date"])
        # единственная амортизация в дату погашения — это обычный YTM
        if not asset.maturity_date or first["date"] < asset.maturity_date:
            amortization_date = first["date"]
            amortization_flows = bond_math.flows_to_horizon(
                flows, today, amortization_date, face
            )
            yield_to_amortization = bond_math.solve_effective_yield(
                amortization_flows, dirty, today
            )

    coupon_items: list[dict[str, Any]] = []
    for coupon in coupons:
        if not coupon.get("date") or coupon["date"] <= today:
            continue
        value = coupon.get("value")
        is_forecast = value is None
        if is_forecast:
            value = forecast_value
        if value is None:
            continue
        coupon_items.append(
            {
                "date": coupon["date"],
                "value": float(value),
                "is_forecast": is_forecast,
            }
        )

    # Купонный календарь на ближайшие 12 месяцев — для калькулятора денежного
    # потока. Окно совпадает с annual_coupon, поэтому сумма календаря равна
    # годовому купону.
    calendar_end = today + timedelta(days=365)
    coupon_calendar = [item for item in coupon_items if item["date"] <= calendar_end]

    payments: list[dict[str, Any]] = [
        {**item, "kind": PaymentKind.COUPON.value} for item in coupon_items
    ]
    for amort in amortizations:
        if not amort.get("date") or amort["date"] <= today or not amort.get("value"):
            continue
        kind = (
            PaymentKind.MATURITY.value
            if asset.maturity_date and amort["date"] == asset.maturity_date
            else PaymentKind.AMORTIZATION.value
        )
        payments.append(
            {
                "date": amort["date"],
                "kind": kind,
                "value": float(amort["value"]),
                "is_forecast": False,
            }
        )
    for offer in offers:
        if not offer.get("date") or offer["date"] <= today:
            continue
        payments.append(
            {
                "date": offer["date"],
                "kind": PaymentKind.OFFER.value,
                "value": float(offer.get("value") or 0.0),
                "is_forecast": False,
            }
        )
    payments.sort(key=lambda item: item["date"])
    next_payment = next(
        (item for item in payments if item["kind"] != PaymentKind.OFFER.value), None
    )

    return {
        "clean_price": clean or None,
        "clean_price_pct": (clean / face * 100) if clean and face else None,
        "accrued_interest": accrued,
        "dirty_price": (clean + accrued) if clean else None,
        "face_value": face,
        "current_yield": bond_math.sanitize(yields.current_yield),
        "simple_yield": bond_math.sanitize(yields.simple_yield),
        "effective_yield": bond_math.sanitize(yields.effective_yield),
        "macaulay_duration_years": bond_math.sanitize(yields.macaulay_duration_years),
        "duration_days": yields.macaulay_duration_days,
        "modified_duration": bond_math.sanitize(yields.modified_duration),
        "dv01": bond_math.sanitize(
            bond_math.dv01(yields.modified_duration, (clean + accrued) if clean else None)
        ),
        "convexity": bond_math.sanitize(yields.convexity),
        "z_spread": bond_math.sanitize(spread),
        "z_spread_date": curve_date,
        "yield_to_offer": bond_math.sanitize(yield_to_offer),
        "oas": bond_math.sanitize(oas),
        "yield_to_amortization": bond_math.sanitize(yield_to_amortization),
        "amortization_date": amortization_date,
        "days_to_maturity": yields.days_to_maturity,
        "maturity_date": asset.maturity_date,
        "offer_date": selected_offer or asset.offer_date,
        "coupon_rate": float(asset.coupon_rate) if asset.coupon_rate else None,
        "annual_coupon": yields.annual_coupon,
        "coupons_per_year": coupons_per_year,
        "coupon_period_days": coupon_period_days,
        "next_payment_date": next_payment["date"] if next_payment else None,
        "next_payment_value": next_payment["value"] if next_payment else None,
        "total_future_cash": yields.total_future_cash,
        "is_estimate": yields.is_estimate,
        "payments": payments[:12],
        "coupon_calendar": coupon_calendar,
    }


# --------------------------------------------------------------- дивиденды


async def build_dividends(
    asset: Any, last_price: float | None, iss: MoexISS
) -> dict[str, Any] | None:
    if asset.asset_class not in (AssetClass.SHARE.value, AssetClass.ETF.value):
        return None

    rows = await fetch_dividends(asset.secid)
    if not rows:
        # ISS когда-то отдавал дивиденды сам — пробуем, если Smart-Lab не ответил
        try:
            rows = await iss.dividends(asset.secid)
        except MoexError as exc:
            log.warning("ISS dividends(%s): %s", asset.secid, exc)
            rows = []

    today = date.today()
    items = [
        {
            "record_date": row["record_date"],
            "value": float(row["value"]),
            "currency": row.get("currency"),
        }
        for row in rows
    ]
    ttm = sum(
        item["value"]
        for item in items
        if today - timedelta(days=365) < item["record_date"] <= today
    )
    paid = [item for item in items if item["record_date"] <= today]
    last = paid[-1] if paid else None

    return {
        "ttm": ttm or None,
        "yield_ttm": (ttm / last_price) if ttm and last_price else None,
        "last_value": last["value"] if last else None,
        "last_record_date": last["record_date"] if last else None,
        "items": list(reversed(items))[:20],
    }
