"""HTTP-слой анализа опционов Мосбиржи."""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.api.deps import DB, PortfolioIds
from app.config import settings
from app.models import Asset
from app.schemas import OptionStrategyIn
from app.services import options as opt
from app.services.moex import MoexError, MoexISS
from app.services.portfolio import load_transactions, replay

router = APIRouter(prefix="/options", tags=["Опционы"])

_SOURCE = "MOEX ISS, рынок срочный (доска ROPD), опционы на акции"
_NOTES = [
    "Котировки ISS анонимным пользователям отдаются с задержкой около 15 минут.",
    "В сканере IV — биржевой VOLAT с доски опционов ISS; если он недоступен, "
    "IV считается по Блэку–Шоулзу из середины спреда. Серии без нормального "
    "рынка и IV выше 100 % в рейтинг не попадают.",
    "В конструкторе IV выводится из цены выбранной ноги: середина спреда → "
    "последняя сделка → расчётная цена.",
    "Поддерживаются только опционы на акции: для covered call и cash-secured put "
    "нужен базовый актив-акция, а не фьючерс.",
]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _iss_failure(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail=f"Мосбиржа не отдала данные опционов: {exc}",
    )


async def _portfolio_snapshot(
    db: DB, portfolio_ids: list[int] | None
) -> tuple[float, list[dict]]:
    """Свободные деньги и открытые позиции по акциям без загрузки истории цен."""
    transactions = await load_transactions(db, portfolio_ids)
    ledger = replay(transactions)
    asset_ids = {aid for aid, pos in ledger.positions.items() if pos.qty > 1e-9}
    assets: dict[int, Asset] = {}
    if asset_ids:
        rows = await db.scalars(select(Asset).where(Asset.id.in_(asset_ids)))
        assets = {asset.id: asset for asset in rows.all()}
    positions: list[dict] = []
    for asset_id in asset_ids:
        asset = assets.get(asset_id)
        if asset is None or asset.asset_class != "SHARE":
            continue
        positions.append(
            {
                "secid": asset.secid,
                "name": asset.short_name or asset.name,
                "quantity": ledger.positions[asset_id].qty,
                "lot_size": asset.lot_size,
            }
        )
    positions.sort(key=lambda p: -p["quantity"])
    return ledger.cash, positions


@router.get("/scan", summary="Бумаги с высокой подразумеваемой волатильностью")
async def scan(
    min_days: int = Query(7, ge=0, le=365, description="Минимум дней до экспирации"),
    max_days: int = Query(120, ge=1, le=730, description="Максимум дней до экспирации"),
    min_oi: float = Query(0, ge=0, description="Минимальный открытый интерес"),
    limit: int = Query(30, ge=1, le=100),
):
    try:
        async with MoexISS() as iss:
            items = await opt.scan_high_iv(
                iss, min_days=min_days, max_days=max_days, min_oi=min_oi, limit=limit
            )
    except MoexError as exc:
        raise _iss_failure(exc) from exc
    return {
        "as_of": _now(),
        "source": _SOURCE,
        "risk_free_rate": settings.risk_free_rate,
        "items": items,
        "notes": _NOTES,
    }


@router.get("/assets", summary="Бумаги, на которые есть опционы, и их серии")
async def assets():
    try:
        async with MoexISS() as iss:
            quotes = await opt.load_board(iss)
    except MoexError as exc:
        raise _iss_failure(exc) from exc
    return {
        "as_of": _now(),
        "source": _SOURCE,
        "items": opt.list_assets(quotes, date.today()),
        "notes": _NOTES,
    }


@router.get("/chain", summary="Цепочка страйков по бумаге и экспирации")
async def chain(
    underlying: str = Query(..., min_length=1, description="Тикер базовой акции, например SBER"),
    expiry: date = Query(..., description="Дата экспирации"),
):
    try:
        async with MoexISS() as iss:
            quotes = await opt.load_board(iss)
    except MoexError as exc:
        raise _iss_failure(exc) from exc
    data = opt.build_chain(
        quotes,
        underlying.upper(),
        expiry,
        date.today(),
        settings.risk_free_rate,
    )
    if data is None:
        raise HTTPException(status_code=404, detail="Серия опционов не найдена")
    data["as_of"] = _now()
    data["notes"] = [
        "Цена опциона указана за единицу базового актива.",
        "IV считается по середине спреда; при односторонней котировке — "
        "по последней сделке или расчётной цене.",
        "Стоимость контракта = цена × размер лота; лот подтягивается при добавлении ноги.",
    ]
    return data


@router.post("/strategy", summary="P/L позиции, классификация и ролл")
async def strategy(body: OptionStrategyIn, db: DB, portfolio_id: PortfolioIds = None):
    legs = [opt.leg_from_dict(leg.model_dump()) for leg in body.legs]
    cash = body.cash
    if cash is None and portfolio_id:
        cash, _ = await _portfolio_snapshot(db, portfolio_id)

    try:
        async with MoexISS() as iss:
            # Лот опциона в ISS лежит только в карточке инструмента,
            # поэтому догружаем его для выбранных ног.
            for leg in legs:
                if leg.is_option and leg.lotsize is None and leg.secid:
                    leg.lotsize = await opt.fetch_lotsize(iss, leg.secid)
            roll = None
            if body.roll is not None:
                new_lotsize = body.roll.new_lotsize
                if new_lotsize is None and body.roll.new_secid:
                    new_lotsize = await opt.fetch_lotsize(iss, body.roll.new_secid)
                roll = opt.RollSpec(
                    leg_index=body.roll.leg_index,
                    new_expiry=body.roll.new_expiry,
                    new_strike=body.roll.new_strike,
                    new_price=body.roll.new_price,
                    new_iv=body.roll.new_iv,
                    new_lotsize=new_lotsize,
                    new_secid=body.roll.new_secid,
                    close_price=body.roll.close_price,
                )
    except MoexError as exc:
        raise _iss_failure(exc) from exc

    try:
        result = opt.build_strategy(
            legs,
            body.underlying.upper(),
            body.spot,
            date.today(),
            settings.risk_free_rate,
            cash=cash,
            roll=roll,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result["as_of"] = _now()
    return result


@router.get("/portfolio", summary="Покрытые коллы и обеспеченные путы по портфелю")
async def portfolio(
    db: DB,
    portfolio_id: PortfolioIds = None,
    min_days: int = Query(7, ge=0, le=365),
    max_days: int = Query(60, ge=1, le=730),
    limit: int = Query(10, ge=1, le=50),
):
    cash, positions = await _portfolio_snapshot(db, portfolio_id)
    try:
        async with MoexISS() as iss:
            result = await opt.portfolio_suggestions(
                iss,
                cash,
                positions,
                min_days=min_days,
                max_days=max_days,
                limit=limit,
            )
    except MoexError as exc:
        raise _iss_failure(exc) from exc
    if not positions and cash <= 1e-9:
        result["available"] = False
        result["reason"] = (
            "В выбранных портфелях нет открытых позиций по акциям и свободных денег."
        )
    result["as_of"] = _now()
    return result
