"""Анализ опционов на акции Мосбиржи.

Источник данных — бесплатный MOEX ISS, без ключей:
* ``/engines/futures/markets/options/boards/ROPD/securities.json`` —
  справочник контрактов и текущие котировки (bid/ask/last, открытый интерес);
* ``/securities/{secid}.json`` — размер лота конкретного контракта (LOTSIZE);
* ``/statistics/engines/futures/markets/options/assets/{asset}/optionboard.json`` —
  биржевая подразумеваемая волатильность (VOLAT) по сериям.

Истории опционов в ISS нет, поэтому все расчёты строятся по текущей
улыбке волатильности. Для рейтинга сканера берётся биржевой ``VOLAT``
с доски опционов: он сглажен по улыбке и не разъезжается из-за широкого
спреда. Если ``VOLAT`` недоступен, IV считается самим приложением по
Блэку–Шоулзу из середины спреда. Поля ISS ``IMP``/``IMNP`` — это
гарантийное обеспечение, а не волатильность, поэтому они не используются.

Все функции расчёта — чистые и не ходят в сеть; сетевые обёртки вынесены
в ``load_board`` / ``scan_high_iv`` / ``portfolio_suggestions``.
"""
from __future__ import annotations

import asyncio
import logging
import math
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable

from app.config import settings
from app.services.moex import MoexISS, _rows, _to_date, _to_float

log = logging.getLogger(__name__)

#: Доска срочного рынка, на которой торгуются опционы на акции.
BOARD = "ROPD"
BOARD_PATH = f"/engines/futures/markets/options/boards/{BOARD}/securities.json"
#: Доска опционов по конкретному базовому активу: там ISS отдаёт VOLAT.
OPTIONBOARD_PATH = (
    "/statistics/engines/futures/markets/options/assets/{asset}/optionboard.json"
)

#: Сколько живёт кэш доски. ISS отдаёт ~5 МБ, дёргать на каждый запрос дорого.
BOARD_TTL = 300.0
#: Размер лота контракта меняется редко.
LOTSIZE_TTL = 6 * 3600.0

DEFAULT_IV = 0.30
MAX_IV = 5.0
EPS = 1e-9
#: Максимальный относительный спред лучшей стороны для сканера. Совсем
#: неликвидные серии с «бумажными» котировками дают фантастическую IV.
SCANNER_MAX_SPREAD = 1.5
#: IV выше 100 % на опционах на акции почти всегда артефакт неликвидной серии.
SCANNER_MAX_IV = 1.0

_board_cache: tuple[float, list["OptionQuote"]] | None = None
_board_lock = asyncio.Lock()
_lotsize_cache: dict[str, tuple[float, int]] = {}
_volat_cache: dict[tuple[str, str, float | None], tuple[float, float | None]] = {}


# --------------------------------------------------------------------- модель


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def intrinsic(spot: float, strike: float, kind: str) -> float:
    """Внутренняя стоимость опциона на единицу базового актива."""
    if kind == "call":
        return max(spot - strike, 0.0)
    return max(strike - spot, 0.0)


def black_scholes(
    spot: float,
    strike: float,
    t: float,
    rate: float,
    vol: float,
    kind: str,
) -> float:
    """Цена европейского опциона на единицу базового актива.

    ``t`` — срок в годах, ``vol`` — годовая волатильность долей (0.3 == 30%).
    """
    if spot <= 0 or strike <= 0:
        return 0.0
    if t <= 0 or vol <= 0:
        return intrinsic(spot, strike, kind)
    root = vol * math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + 0.5 * vol * vol) * t) / root
    d2 = d1 - root
    if kind == "call":
        return spot * _norm_cdf(d1) - strike * math.exp(-rate * t) * _norm_cdf(d2)
    return strike * math.exp(-rate * t) * _norm_cdf(-d2) - spot * _norm_cdf(-d1)


def implied_vol(
    price: float,
    spot: float,
    strike: float,
    t: float,
    rate: float,
    kind: str,
) -> float | None:
    """Волатильность, при которой Блэк–Шоулз даёт ``price``.

    Возвращает ``None``, если цена ниже внутренней стоимости или выше
    разумного потолка — такие котировки обычно устаревшие.
    """
    if price <= 0 or spot <= 0 or strike <= 0 or t <= 0:
        return None
    if price <= intrinsic(spot, strike, kind) + EPS:
        return None
    lo, hi = 0.001, MAX_IV
    if black_scholes(spot, strike, t, rate, hi, kind) < price:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if black_scholes(spot, strike, t, rate, mid, kind) < price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ------------------------------------------------------------------ контракты


@dataclass(slots=True)
class OptionQuote:
    secid: str
    asset_code: str
    underlying: str
    kind: str
    strike: float
    expiry: date
    spot: float
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    prev_settle: float | None = None
    open_interest: float = 0.0
    lotsize: int | None = None

    @property
    def two_sided(self) -> bool:
        """Есть ли обе стороны рынка: только по такой котировке IV надёжна."""
        return bool(self.bid and self.ask and self.bid > 0 and self.ask > 0 and self.ask >= self.bid)

    @property
    def mid(self) -> float | None:
        """Лучшая доступная цена: середина спреда → последняя → расчётная."""
        if self.two_sided:
            return (self.bid + self.ask) / 2  # type: ignore[operator]
        if self.last and self.last > 0:
            return self.last
        if self.prev_settle and self.prev_settle > 0:
            return self.prev_settle
        return None

    def days_to(self, today: date) -> int:
        return max((self.expiry - today).days, 0)


def _parse_board(payload: dict[str, Any], today: date | None = None) -> list[OptionQuote]:
    today = today or date.today()
    market = {row.get("SECID"): row for row in _rows(payload, "marketdata")}
    out: list[OptionQuote] = []
    for row in _rows(payload, "securities"):
        # Нас интересуют только опционы на акции: для covered call / CSP
        # нужен именно базовый актив-акция, а не фьючерс.
        if (row.get("UNDERLYINGTYPE") or "").upper() != "S":
            continue
        kind = (row.get("OPTIONTYPE") or "").upper()
        if kind not in ("C", "P"):
            continue
        secid = row.get("SECID")
        underlying = row.get("UNDERLYINGASSET")
        strike = _to_float(row.get("STRIKE"))
        spot = _to_float(row.get("UNDERLYINGSETTLEPRICE"))
        expiry = _to_date(row.get("LASTTRADEDATE"))
        if not secid or not underlying or not strike or not spot or not expiry:
            continue
        if strike <= 0 or spot <= 0 or expiry < today:
            continue
        md = market.get(secid) or {}
        oi = (
            _to_float(md.get("OPENPOSITION"))
            or _to_float(row.get("PREVOPENPOSITION"))
            or 0.0
        )
        out.append(
            OptionQuote(
                secid=secid,
                asset_code=row.get("ASSETCODE") or underlying,
                underlying=underlying,
                kind="call" if kind == "C" else "put",
                strike=strike,
                expiry=expiry,
                spot=spot,
                bid=_to_float(md.get("BID")),
                ask=_to_float(md.get("OFFER")),
                last=_to_float(md.get("LAST")),
                prev_settle=_to_float(row.get("PREVSETTLEPRICE")),
                open_interest=oi,
            )
        )
    return out


async def load_board(iss: MoexISS, *, force: bool = False) -> list[OptionQuote]:
    """Справочник + котировки всех опционов на акции (кэш на 5 минут)."""
    global _board_cache
    now = time.monotonic()
    if not force and _board_cache and now - _board_cache[0] < BOARD_TTL:
        return _board_cache[1]
    async with _board_lock:
        if not force and _board_cache and time.monotonic() - _board_cache[0] < BOARD_TTL:
            return _board_cache[1]
        payload = await iss.raw(
            BOARD_PATH,
            {
                "iss.only": "securities,marketdata",
                "securities.columns": (
                    "SECID,ASSETCODE,SHORTNAME,OPTIONTYPE,STRIKE,LASTTRADEDATE,"
                    "UNDERLYINGASSET,UNDERLYINGTYPE,UNDERLYINGSETTLEPRICE,"
                    "PREVSETTLEPRICE,PREVOPENPOSITION"
                ),
                "marketdata.columns": "SECID,BID,OFFER,LAST,OPENPOSITION",
            },
        )
        quotes = _parse_board(payload)
        _board_cache = (time.monotonic(), quotes)
        return quotes


async def fetch_lotsize(iss: MoexISS, secid: str) -> int:
    """Размер лота контракта. При сбое считаем, что лот равен единице."""
    cached = _lotsize_cache.get(secid)
    if cached and time.monotonic() - cached[0] < LOTSIZE_TTL:
        return cached[1]
    try:
        desc = await iss.description(secid)
        lotsize = int(_to_float(desc.get("LOTSIZE")) or 1)
    except Exception as exc:  # noqa: BLE001 - размер лота не должен ломать расчёт
        log.warning("опцион %s: не удалось получить LOTSIZE: %s", secid, exc)
        lotsize = 1
    lotsize = max(lotsize, 1)
    _lotsize_cache[secid] = (time.monotonic(), lotsize)
    return lotsize


async def fill_lotsizes(iss: MoexISS, quotes: Iterable[OptionQuote]) -> None:
    """Догружает размеры лотов пачкой (параллельно, с общим семафором ISS)."""
    targets = {q.secid: q for q in quotes if q.lotsize is None}
    if not targets:
        return
    sizes = await asyncio.gather(
        *(fetch_lotsize(iss, secid) for secid in targets), return_exceptions=True
    )
    for secid, size in zip(targets, sizes):
        if isinstance(size, int) and size > 0:
            targets[secid].lotsize = size


async def fetch_exchange_volat(
    iss: MoexISS, underlying: str, expiry: date, spot: float, strike: float | None = None
) -> float | None:
    """Биржевая IV (``VOLAT``) с доски опционов ISS для конкретной серии.

    ``IMP``/``IMNP`` на доске ROPD — это гарантийное обеспечение, а не
    волатильность. Настоящая IV лежит в статистике опционов по базовому
    активу. Она сглажена по улыбке и не разъезжается из-за широкого спреда,
    поэтому для рейтинга сканера надёжнее расчёта по середине спреда.
    """
    key = (underlying, expiry.isoformat(), strike)
    cached = _volat_cache.get(key)
    if cached and time.monotonic() - cached[0] < BOARD_TTL:
        return cached[1]
    value: float | None = None
    try:
        payload = await iss.raw(
            OPTIONBOARD_PATH.format(asset=underlying),
            {"expiration_date": expiry.isoformat()},
        )
        value = parse_exchange_volat(payload, expiry, spot, strike)
    except Exception as exc:  # noqa: BLE001 - без VOLAT останется расчёт по цене
        if "404" in str(exc):
            # У бумаги может не быть статистики по этой серии — это не сбой.
            log.debug("опцион %s %s: нет VOLAT в ISS", underlying, expiry)
        else:
            log.warning("опцион %s %s: не удалось получить VOLAT: %s", underlying, expiry, exc)
    _volat_cache[key] = (time.monotonic(), value)
    return value


def parse_exchange_volat(
    payload: dict[str, Any], expiry: date, spot: float, strike: float | None = None
) -> float | None:
    """Достаёт VOLAT страйка (или ближайшего к споту) из ответа optionboard."""
    meta = _rows(payload, "asset")
    actual = _to_date(meta[0].get("LASTDELDATE")) if meta else None
    if actual != expiry:
        return None
    values: list[float] = []
    for block in ("call", "put"):
        rows = [
            row
            for row in _rows(payload, block)
            if (_to_float(row.get("VOLAT")) or 0.0) > 0
            and (_to_float(row.get("STRIKE")) or 0.0) > 0
        ]
        if not rows:
            continue
        exact = (
            [
                row
                for row in rows
                if abs((_to_float(row.get("STRIKE")) or 0.0) - strike) < 1e-6
            ]
            if strike is not None
            else []
        )
        atm = (
            exact[0]
            if exact
            else min(
                rows,
                key=lambda row: abs((_to_float(row.get("STRIKE")) or 0.0) - spot),
            )
        )
        values.append(_to_float(atm.get("VOLAT")) or 0.0)
    values = [value for value in values if value > 0]
    if not values:
        return None
    value = statistics.median(values)
    if value > 2:
        # ISS отдаёт волатильность в процентах (44.12), храним долей
        value /= 100
    return value


# ---------------------------------------------------------------- волатильность


def quote_iv(q: OptionQuote, today: date, rate: float, *, strict: bool = False) -> float | None:
    """IV из цены опциона по Блэку–Шоулзу.

    ``strict=True`` — только по двусторонней котировке (середина спреда).
    Это режим сканера: последняя сделка или расчётная цена могут быть
    устаревшими и дают завышенную IV. Без строгого режима порядок такой:
    середина спреда → последняя сделка → расчётная цена прошлой сессии.

    Биржевые поля ``IMP``/``IMNP`` — это гарантийное обеспечение, а не
    волатильность, поэтому как источник IV они не используются.
    """
    if strict and not q.two_sided:
        return None
    price = q.mid
    if price is None or price <= 0:
        return None
    t = q.days_to(today) / 365.0
    value = implied_vol(price, q.spot, q.strike, t, rate, q.kind)
    if value is None or not math.isfinite(value) or not (0.001 < value < MAX_IV):
        return None
    return value


def _liquidity(q: OptionQuote) -> tuple[int, float, float]:
    """Чем больше — тем охотнее берём контракт из нескольких серий."""
    has_two_sides = 1 if q.two_sided else 0
    spread = 1.0
    if q.two_sided:
        spread = (q.ask - q.bid) / max(q.ask, EPS)  # type: ignore[operator]
    return (has_two_sides, q.open_interest, -spread)


def _by_strike(quotes: Iterable[OptionQuote]) -> dict[float, dict[str, OptionQuote]]:
    """Схлопывает несколько серий с одинаковым страйком в одну пару call/put."""
    out: dict[float, dict[str, OptionQuote]] = {}
    for q in quotes:
        pair = out.setdefault(q.strike, {})
        current = pair.get(q.kind)
        if current is None or _liquidity(q) > _liquidity(current):
            pair[q.kind] = q
    return out


def option_payload(q: OptionQuote | None, today: date, rate: float) -> dict[str, Any] | None:
    if q is None:
        return None
    mid = q.mid
    return {
        "secid": q.secid,
        "bid": q.bid,
        "ask": q.ask,
        "last": q.last,
        "prev_settle": q.prev_settle,
        "mid": mid,
        "iv": quote_iv(q, today, rate),
        "open_interest": q.open_interest,
        "lotsize": q.lotsize,
        "premium_rub": mid * q.lotsize if mid and q.lotsize else None,
    }


# -------------------------------------------------------------------- сканер


@dataclass(slots=True)
class ScannerRow:
    underlying: str
    asset_code: str
    spot: float
    expiry: date
    days: int
    strike: float
    atm_iv: float
    call: OptionQuote | None
    put: OptionQuote | None
    call_iv: float | None
    put_iv: float | None
    open_interest: float
    iv_source: str = "bs"


def build_scanner(
    quotes: Iterable[OptionQuote],
    today: date,
    rate: float,
    *,
    min_days: int = 7,
    max_days: int = 120,
    min_oi: float = 0.0,
    max_moneyness: float = 0.15,
    limit: int = 30,
    require_consistent: bool = True,
) -> list[ScannerRow]:
    """Ищет ближайшую ликвидную серию по каждой бумаге и считает ATM IV.

    ATM IV — среднее IV колла и пута со страйком, ближайшим к споту.
    Сравниваем именно ближайшие серии: так таблица отвечает на вопрос
    «где сейчас дорого продавать волатильность», а не «где она была когда-то».

    При ``require_consistent=True`` берём только серии, где обе ноги имеют
    двустороннюю котировку и IV колла и пута близки. Если стороны расходятся,
    котировка устарела или неликвидна. Сканер отключает эту проверку, потому
    что заменяет расчёт по спреду биржевой IV (``VOLAT``) и сам решает,
    доверять ли цене.
    """
    groups: dict[str, list[OptionQuote]] = defaultdict(list)
    for q in quotes:
        groups[q.underlying].append(q)

    rows: list[ScannerRow] = []
    for underlying, items in groups.items():
        spot = statistics.median(q.spot for q in items)
        if spot <= 0:
            continue
        by_expiry: dict[date, list[OptionQuote]] = defaultdict(list)
        for q in items:
            if min_days <= q.days_to(today) <= max_days:
                by_expiry[q.expiry].append(q)

        candidates: list[ScannerRow] = []
        for expiry, exp_items in by_expiry.items():
            strikes = _by_strike(exp_items)
            if not strikes:
                continue
            atm = min(strikes, key=lambda k: abs(k / spot - 1.0))
            if abs(atm / spot - 1.0) > max_moneyness:
                continue
            call = strikes[atm].get("call")
            put = strikes[atm].get("put")
            if call is None or put is None:
                continue
            call_iv = quote_iv(call, today, rate, strict=True)
            put_iv = quote_iv(put, today, rate, strict=True)
            ivs = [value for value in (call_iv, put_iv) if value is not None]
            if not ivs:
                continue
            if require_consistent:
                if call_iv is None or put_iv is None:
                    continue
                # У европейских опционов на один страйк IV колла и пута близки.
                # Сильное расхождение — признак устаревшей или неликвидной
                # котировки.
                if abs(call_iv - put_iv) > 0.35 * max(call_iv, put_iv):
                    continue
            oi = call.open_interest + put.open_interest
            if oi < min_oi:
                continue
            candidates.append(
                ScannerRow(
                    underlying=underlying,
                    asset_code=call.asset_code,
                    spot=spot,
                    expiry=expiry,
                    days=(expiry - today).days,
                    strike=atm,
                    atm_iv=statistics.median(ivs),
                    call=call,
                    put=put,
                    call_iv=call_iv,
                    put_iv=put_iv,
                    open_interest=oi,
                )
            )

        if not candidates:
            continue
        best = min(candidates, key=lambda c: c.days)
        rows.append(best)

    rows.sort(key=lambda r: (-r.atm_iv, r.days))
    return rows[:limit]


def _spread_quality(q: OptionQuote | None) -> float | None:
    """Относительный спред котировки; None, если рынка нет."""
    if q is None or not q.two_sided:
        return None
    mid = q.mid
    if mid is None or mid <= 0:
        return None
    return (q.ask - q.bid) / mid  # type: ignore[operator]


def _has_tradable_market(row: ScannerRow) -> bool:
    """Есть ли хотя бы с одной стороны рынок разумной ширины.

    У неликвидных серий VOLAT считается по «бумажным» котировкам и может
    показывать 100–200 %. Проверка отсекает такие строки, но не мешает
    бумагам, где ликвидна только одна сторона.
    """
    spreads = [
        spread
        for quote in (row.call, row.put)
        if (spread := _spread_quality(quote)) is not None
    ]
    return bool(spreads) and min(spreads) <= SCANNER_MAX_SPREAD


def serialize_scanner(rows: Iterable[ScannerRow], today: date, rate: float) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        call = option_payload(row.call, today, rate)
        put = option_payload(row.put, today, rate)
        out.append(
            {
                "underlying": row.underlying,
                "asset_code": row.asset_code,
                "spot": row.spot,
                "expiry": row.expiry.isoformat(),
                "days": row.days,
                "strike": row.strike,
                "atm_iv": row.atm_iv,
                "iv_source": row.iv_source,
                "call": call,
                "put": put,
                "open_interest": row.open_interest,
                "call_yield": (row.call.mid / row.spot) if row.call and row.call.mid else None,
                "put_yield": (row.put.mid / row.spot) if row.put and row.put.mid else None,
                "call_premium_rub": call["premium_rub"] if call else None,
                "put_premium_rub": put["premium_rub"] if put else None,
            }
        )
    return out


async def scan_high_iv(
    iss: MoexISS,
    *,
    min_days: int = 7,
    max_days: int = 120,
    min_oi: float = 0.0,
    limit: int = 30,
) -> list[dict[str, Any]]:
    today = date.today()
    rate = settings.risk_free_rate
    quotes = await load_board(iss)
    rows = [
        row
        for row in build_scanner(
            quotes,
            today,
            rate,
            min_days=min_days,
            max_days=max_days,
            min_oi=min_oi,
            limit=1000,
            require_consistent=False,
        )
        if _has_tradable_market(row)
    ]
    # Биржевая IV сглажена по улыбке и не зависит от ширины спреда.
    volats = await asyncio.gather(
        *(
            fetch_exchange_volat(iss, row.underlying, row.expiry, row.spot, row.strike)
            for row in rows
        )
    )
    kept: list[ScannerRow] = []
    for row, volat in zip(rows, volats):
        if volat is not None and volat <= SCANNER_MAX_IV:
            row.atm_iv = volat
            row.iv_source = "moex"
            kept.append(row)
        elif (
            row.call_iv is not None
            and row.put_iv is not None
            and abs(row.call_iv - row.put_iv) <= 0.35 * max(row.call_iv, row.put_iv)
        ):
            # Без VOLAT (или при подозрительно высокой биржевой IV) остаётся
            # расчёт по середине спреда; берём его, только если стороны
            # согласуются.
            row.atm_iv = (row.call_iv + row.put_iv) / 2
            if row.atm_iv <= SCANNER_MAX_IV:
                kept.append(row)
    kept.sort(key=lambda row: (-row.atm_iv, row.days))
    kept = kept[:limit]
    # Для премии в рублях нужен размер лота. Тянем только ATM-контракты.
    await fill_lotsizes(iss, [q for row in kept for q in (row.call, row.put) if q])
    return serialize_scanner(kept, today, rate)


# ------------------------------------------------------------------ справочник


def list_assets(quotes: Iterable[OptionQuote], today: date) -> list[dict[str, Any]]:
    groups: dict[str, list[OptionQuote]] = defaultdict(list)
    for q in quotes:
        groups[q.underlying].append(q)
    out = []
    for underlying, items in groups.items():
        by_expiry: dict[date, list[OptionQuote]] = defaultdict(list)
        for q in items:
            if q.expiry >= today:
                by_expiry[q.expiry].append(q)
        if not by_expiry:
            continue
        expiries = []
        for expiry, exp_items in sorted(by_expiry.items()):
            expiries.append(
                {
                    "date": expiry.isoformat(),
                    "days": (expiry - today).days,
                    "strikes": len(_by_strike(exp_items)),
                    "options": len(exp_items),
                }
            )
        out.append(
            {
                "underlying": underlying,
                "asset_code": items[0].asset_code,
                "spot": statistics.median(q.spot for q in items),
                "expiries": expiries,
            }
        )
    out.sort(key=lambda r: r["underlying"])
    return out


def build_chain(
    quotes: Iterable[OptionQuote],
    underlying: str,
    expiry: date,
    today: date,
    rate: float,
) -> dict[str, Any] | None:
    items = [q for q in quotes if q.underlying == underlying and q.expiry == expiry]
    if not items:
        return None
    spot = statistics.median(q.spot for q in items)
    strikes = _by_strike(items)
    return {
        "underlying": underlying,
        "asset_code": items[0].asset_code,
        "spot": spot,
        "expiry": expiry.isoformat(),
        "days": (expiry - today).days,
        "risk_free_rate": rate,
        "strikes": [
            {
                "strike": strike,
                "call": option_payload(pair.get("call"), today, rate),
                "put": option_payload(pair.get("put"), today, rate),
            }
            for strike, pair in sorted(strikes.items())
        ],
    }


# ------------------------------------------------------------------- позиции


@dataclass(slots=True)
class Leg:
    kind: str  # stock | call | put
    side: str  # long | short
    quantity: float
    entry_price: float
    strike: float | None = None
    expiry: date | None = None
    iv: float | None = None
    lotsize: int | None = None
    secid: str | None = None
    name: str | None = None

    @property
    def is_option(self) -> bool:
        return self.kind in ("call", "put")

    @property
    def multiplier(self) -> int:
        # Акция задаётся в штуках, опцион — в контрактах; лот переводит
        # контракты в количество базовых акций.
        if self.kind == "stock":
            return 1
        return max(int(self.lotsize or 1), 1)

    @property
    def sign(self) -> int:
        return 1 if self.side == "long" else -1


def leg_from_dict(data: dict[str, Any]) -> Leg:
    kind = str(data.get("kind") or "call").lower()
    if kind not in ("stock", "call", "put"):
        kind = "call"
    side = str(data.get("side") or "long").lower()
    if side not in ("long", "short"):
        side = "long"
    expiry = data.get("expiry")
    if isinstance(expiry, str):
        expiry = _to_date(expiry)
    return Leg(
        kind=kind,
        side=side,
        quantity=max(float(data.get("quantity") or 0), 0.0),
        entry_price=max(float(data.get("entry_price") or 0), 0.0),
        strike=_to_float(data.get("strike")),
        expiry=expiry,
        iv=_to_float(data.get("iv")),
        lotsize=(
            max(int(_to_float(data.get("lotsize")) or 0), 1)
            if data.get("lotsize") is not None
            else None
        ),
        secid=data.get("secid"),
        name=data.get("name"),
    )


def leg_payload(leg: Leg, spot: float, today: date, rate: float) -> dict[str, Any]:
    current = None
    if leg.is_option and leg.strike and leg.expiry:
        t = max((leg.expiry - today).days, 0) / 365.0
        current = black_scholes(
            spot, leg.strike, t, rate, leg.iv or DEFAULT_IV, leg.kind
        )
    return {
        "kind": leg.kind,
        "side": leg.side,
        "quantity": leg.quantity,
        "entry_price": leg.entry_price,
        "strike": leg.strike,
        "expiry": leg.expiry.isoformat() if leg.expiry else None,
        "iv": leg.iv,
        "lotsize": leg.multiplier,
        "secid": leg.secid,
        "name": leg.name,
        "current_price": current,
    }


def _unit_value(leg: Leg, price: float, t: float, rate: float, at_expiry: bool) -> float:
    if leg.kind == "stock":
        return price
    if at_expiry or t <= 0 or not leg.strike:
        return intrinsic(price, leg.strike or 0.0, leg.kind)
    return black_scholes(price, leg.strike, t, rate, leg.iv or DEFAULT_IV, leg.kind)


def leg_pnl(leg: Leg, price: float, eval_date: date, rate: float, at_expiry: bool = False) -> float:
    if leg.kind == "stock":
        return (price - leg.entry_price) * leg.sign * leg.quantity
    if not leg.expiry:
        return 0.0
    t = 0.0 if at_expiry else max((leg.expiry - eval_date).days, 0) / 365.0
    value = _unit_value(leg, price, t, rate, at_expiry)
    return (value - leg.entry_price) * leg.sign * leg.quantity * leg.multiplier


def _grid(legs: list[Leg], spot: float) -> list[float]:
    anchors = [spot]
    for leg in legs:
        if leg.strike:
            anchors.append(leg.strike)
        if leg.kind == "stock" and leg.entry_price:
            anchors.append(leg.entry_price)
    low = min(anchors) * 0.7
    high = max(anchors) * 1.3
    if high - low < spot * 0.2:
        low, high = spot * 0.8, spot * 1.2
    low = max(low, 0.0)
    span = high - low
    if span <= 0:
        low, high, span = 0.0, max(spot, 1.0), max(spot, 1.0)

    raw = span / 120.0
    step = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    for mult in (1.0, 2.0, 2.5, 5.0, 10.0):
        if span / (step * mult) <= 160:
            step *= mult
            break
    low = math.floor(low / step) * step
    high = math.ceil(high / step) * step
    count = max(int(round((high - low) / step)) + 1, 2)
    return [round(low + i * step, 6) for i in range(count)]


def _breakevens(prices: list[float], values: list[float]) -> list[float]:
    out: list[float] = []
    for i in range(1, len(prices)):
        a, b = values[i - 1], values[i]
        if abs(a) < EPS:
            out.append(prices[i - 1])
        elif a * b < 0:
            x = prices[i - 1] + (0.0 - a) * (prices[i] - prices[i - 1]) / (b - a)
            out.append(round(x, 4))
    unique: list[float] = []
    for x in out:
        if not unique or abs(x - unique[-1]) > 1e-6:
            unique.append(x)
    return unique


def _curve_values(
    legs: list[Leg], prices: list[float], eval_date: date, rate: float, at_expiry: bool
) -> list[float]:
    return [
        sum(leg_pnl(leg, price, eval_date, rate, at_expiry) for leg in legs)
        for price in prices
    ]


def build_curve(
    legs: list[Leg],
    spot: float,
    today: date,
    rate: float,
    *,
    grid: list[float] | None = None,
) -> dict[str, Any]:
    """P/L позиции при трёх сценариях: сегодня, середина срока, экспирация."""
    prices = grid or _grid(legs, spot)
    option_days = [
        (leg.expiry - today).days
        for leg in legs
        if leg.is_option and leg.expiry and (leg.expiry - today).days > 0
    ]
    horizon = max(1, min(option_days) // 2) if option_days else 0
    mid_date = today + timedelta(days=horizon)
    today_values = _curve_values(legs, prices, today, rate, False)
    mid_values = (
        _curve_values(legs, prices, mid_date, rate, False) if horizon else today_values
    )
    expiry_values = _curve_values(legs, prices, today, rate, True)
    return {
        "prices": prices,
        "today": today_values,
        "mid": mid_values,
        "expiry": expiry_values,
        "horizon_days": horizon,
        "spot": spot,
        "breakevens": _breakevens(prices, expiry_values),
    }


def curve_metrics(legs: list[Leg], curve: dict[str, Any], spot: float, today: date, rate: float) -> dict[str, Any]:
    prices = curve["prices"]
    expiry = curve["expiry"]
    slope_high = 0.0
    if len(prices) >= 2 and prices[-1] != prices[-2]:
        slope_high = (expiry[-1] - expiry[-2]) / (prices[-1] - prices[-2])

    unbounded_profit = slope_high > 1e-9
    unbounded_loss = slope_high < -1e-9
    # Край графика может не доходить до нуля, а для длинной акции или
    # длинного пута максимум/минимум как раз там. Добавляем цену 0.
    at_zero = _curve_values(legs, [0.0], today, rate, True)[0]
    extremes = [at_zero, *expiry]
    max_profit = None if unbounded_profit else max(extremes)
    max_loss = None if unbounded_loss else min(extremes)

    net_premium = sum(
        -leg.sign * leg.entry_price * leg.quantity * leg.multiplier
        for leg in legs
        if leg.is_option
    )
    option_value = 0.0
    for leg in legs:
        if not leg.is_option or not leg.expiry:
            continue
        t = max((leg.expiry - today).days, 0) / 365.0
        option_value += (
            leg.sign
            * leg.quantity
            * leg.multiplier
            * _unit_value(leg, spot, t, rate, False)
        )
    pnl_at_spot = sum(leg_pnl(leg, spot, today, rate, False) for leg in legs)

    return {
        "net_premium": net_premium,
        "option_value": option_value,
        "pnl_at_spot": pnl_at_spot,
        "max_profit": max_profit,
        "max_loss": max_loss,
        "unbounded_profit": unbounded_profit,
        "unbounded_loss": unbounded_loss,
    }


# ---------------------------------------------------------------- классификация


def _same_expiry(a: Leg, b: Leg) -> bool:
    return a.expiry is not None and a.expiry == b.expiry


def classify(legs: list[Leg], spot: float, cash: float | None = None) -> dict[str, Any]:
    """Определяет покрытый колл, обеспеченный пут и простые комбинации."""
    stock = [leg for leg in legs if leg.kind == "stock"]
    calls = [leg for leg in legs if leg.kind == "call"]
    puts = [leg for leg in legs if leg.kind == "put"]
    long_stock = sum(leg.quantity for leg in stock if leg.side == "long") - sum(
        leg.quantity for leg in stock if leg.side == "short"
    )
    short_calls = [leg for leg in calls if leg.side == "short"]
    short_puts = [leg for leg in puts if leg.side == "short"]
    long_puts = [leg for leg in puts if leg.side == "long"]

    tags: list[str] = []
    names: list[str] = []
    explanations: list[str] = []
    covered_call = None
    cash_secured_put = None

    def add(tag: str, name: str, explanation: str | None = None) -> None:
        if tag not in tags:
            tags.append(tag)
        if name not in names:
            names.append(name)
        if explanation:
            explanations.append(explanation)

    # ---------------------------------------------------------- покрытый колл
    if short_calls:
        required = sum(leg.quantity * leg.multiplier for leg in short_calls)
        if long_stock > EPS:
            covered = required <= long_stock + EPS
            # Сколько контрактов реально обеспечено акциями (для частичного
            # покрытия тоже считаем, а не обнуляем).
            remaining = long_stock
            covered_contracts = 0.0
            for leg in short_calls:
                per_contract = max(leg.multiplier, 1)
                can = min(leg.quantity, remaining / per_contract)
                covered_contracts += can
                remaining -= can * per_contract
            covered_call = {
                "covered": covered,
                "shares": long_stock,
                "required_shares": required,
                "covered_contracts": int(covered_contracts),
                "note": (
                    "Короткие коллы покрыты акциями — поставка обеспечена."
                    if covered
                    else "Акций меньше, чем нужно для покрытия коротких коллов."
                ),
            }
            if covered:
                add(
                    "covered_call",
                    "Покрытый колл (covered call)",
                    f"Короткие коллы покрыты {long_stock:g} акциями — поставка обеспечена.",
                )
            else:
                add(
                    "partially_covered_call",
                    "Частично покрытый колл",
                    f"Акций {long_stock:g}, для покрытия нужно {required:g} — "
                    f"не хватает {required - long_stock:g}.",
                )
        else:
            covered_call = {
                "covered": False,
                "shares": 0.0,
                "required_shares": required,
                "covered_contracts": 0,
                "note": "Акций в позиции нет.",
            }
            add(
                "naked_call",
                "Непокрытый колл (naked call)",
                "Короткий колл не покрыт акциями: риск неограниченного роста цены.",
            )

    # ------------------------------------------------------ обеспеченный пут
    if short_puts:
        required_cash = sum(
            (leg.strike or 0.0) * leg.quantity * leg.multiplier for leg in short_puts
        )
        if cash is None:
            cash_secured_put = {
                "secured": None,
                "cash": None,
                "required_cash": required_cash,
                "shortfall": required_cash,
                "note": "Свободные деньги не переданы — обеспечение не проверялось.",
            }
            add("short_put", "Короткий пут")
        else:
            secured = cash + EPS >= required_cash
            cash_secured_put = {
                "secured": secured,
                "cash": cash,
                "required_cash": required_cash,
                "shortfall": max(required_cash - cash, 0.0),
                "note": (
                    "Путы обеспечены свободными деньгами."
                    if secured
                    else "Свободных денег меньше, чем нужно для обеспечения путов."
                ),
            }
            if secured:
                add(
                    "cash_secured_put",
                    "Обеспеченный пут (cash-secured put)",
                    f"Для обеспечения нужно {required_cash:,.0f} ₽, свободно {cash:,.0f} ₽.",
                )
            else:
                add(
                    "unsecured_put",
                    "Пут без денежного обеспечения",
                    f"Для обеспечения нужно {required_cash:,.0f} ₽, "
                    f"свободно только {cash:,.0f} ₽.",
                )

    # ------------------------------------------------------ простые комбинации
    if len(calls) == 1 and len(puts) == 1 and not stock:
        call, put = calls[0], puts[0]
        if _same_expiry(call, put):
            if call.strike == put.strike:
                long_straddle = call.side == "long" and put.side == "long"
                short_straddle = call.side == "short" and put.side == "short"
                if long_straddle:
                    add("straddle", "Длинный стрэддл (long straddle)")
                elif short_straddle:
                    add("straddle", "Короткий стрэддл (short straddle)")
            elif call.side == put.side:
                add(
                    "strangle",
                    "Длинный стрэнгл (long strangle)"
                    if call.side == "long"
                    else "Короткий стрэнгл (short strangle)",
                )

    if len(calls) == 2 and not puts and len(stock) == 0:
        long_c = next((leg for leg in calls if leg.side == "long"), None)
        short_c = next((leg for leg in calls if leg.side == "short"), None)
        if long_c and short_c and _same_expiry(long_c, short_c) and long_c.strike and short_c.strike:
            if long_c.strike < short_c.strike:
                add("bull_call_spread", "Бычий колл-спред (bull call spread)")
            else:
                add("bear_call_spread", "Медвежий колл-спред (bear call spread)")

    if len(puts) == 2 and not calls and len(stock) == 0:
        long_p = next((leg for leg in puts if leg.side == "long"), None)
        short_p = next((leg for leg in puts if leg.side == "short"), None)
        if long_p and short_p and _same_expiry(long_p, short_p) and long_p.strike and short_p.strike:
            if long_p.strike > short_p.strike:
                add("bear_put_spread", "Медвежий пут-спред (bear put spread)")
            else:
                add("bull_put_spread", "Бычий пут-спред (bull put spread)")

    if long_stock > EPS and long_puts and short_calls:
        add("collar", "Коллар (collar)")

    if not names:
        if stock and not calls and not puts:
            add("stock", "Позиция по базовому активу")
        elif len(calls) == 1 and not puts and not stock:
            add(
                "long_call" if calls[0].side == "long" else "short_call",
                "Длинный колл (long call)"
                if calls[0].side == "long"
                else "Короткий колл (short call)",
            )
        elif len(puts) == 1 and not calls and not stock:
            add(
                "long_put" if puts[0].side == "long" else "short_put",
                "Длинный пут (long put)"
                if puts[0].side == "long"
                else "Короткий пут (short put)",
            )
        else:
            add("combination", "Комбинированная опционная позиция")

    return {
        "name": " + ".join(names),
        "tags": tags,
        "explanations": explanations,
        "covered_call": covered_call,
        "cash_secured_put": cash_secured_put,
    }


# ---------------------------------------------------------------------- роллы


@dataclass(slots=True)
class RollSpec:
    leg_index: int
    new_expiry: date
    new_strike: float
    new_price: float
    new_iv: float | None = None
    new_lotsize: int | None = None
    new_secid: str | None = None
    close_price: float | None = None


def _shift_curve(curve: dict[str, Any], amount: float) -> dict[str, Any]:
    return {
        **curve,
        "today": [v + amount for v in curve["today"]],
        "mid": [v + amount for v in curve["mid"]],
        "expiry": [v + amount for v in curve["expiry"]],
        "breakevens": _breakevens(curve["prices"], [v + amount for v in curve["expiry"]]),
    }


def _delta(before: float | None, after: float | None) -> float | None:
    if before is None or after is None:
        return None
    return after - before


def build_roll(
    legs: list[Leg],
    roll: RollSpec,
    spot: float,
    today: date,
    rate: float,
    before: dict[str, Any],
    before_metrics: dict[str, Any],
) -> dict[str, Any]:
    """Сравнивает позицию до и после ролла одной ноги.

    «После» = позиция без старой ноги + новая нога + реализованный P/L
    от закрытия старой ноги по текущей модельной цене. Так график
    показывает не бухгалтерскую, а экономическую картину ролла.
    """
    if not (0 <= roll.leg_index < len(legs)):
        raise ValueError("Нога для ролла не найдена")
    old = legs[roll.leg_index]
    if not old.is_option or not old.strike or not old.expiry:
        raise ValueError("Роллировать можно только опционную ногу")

    close_price = roll.close_price
    if close_price is None:
        t = max((old.expiry - today).days, 0) / 365.0
        close_price = black_scholes(
            spot, old.strike, t, rate, old.iv or DEFAULT_IV, old.kind
        )

    new_leg = Leg(
        kind=old.kind,
        side=old.side,
        quantity=old.quantity,
        entry_price=roll.new_price,
        strike=roll.new_strike,
        expiry=roll.new_expiry,
        iv=roll.new_iv if roll.new_iv is not None else old.iv,
        lotsize=roll.new_lotsize or old.multiplier,
        secid=roll.new_secid,
        name=old.name,
    )
    after_legs = [leg for i, leg in enumerate(legs) if i != roll.leg_index] + [new_leg]

    # Реализованный P/L от закрытия старой ноги по текущей цене.
    realized = (
        (close_price - old.entry_price) * old.sign * old.quantity * old.multiplier
    )
    grid = _grid(legs + [new_leg], spot)
    aligned_before = build_curve(legs, spot, today, rate, grid=grid)
    after_base = build_curve(after_legs, spot, today, rate, grid=grid)
    after = _shift_curve(after_base, realized)
    after_metrics = curve_metrics(after_legs, after, spot, today, rate)
    after_metrics["pnl_at_spot"] += realized

    # Денежный поток ролла: закрытие старой ноги и открытие новой.
    net_credit = (
        old.sign * close_price * old.quantity * old.multiplier
        - new_leg.sign * new_leg.entry_price * new_leg.quantity * new_leg.multiplier
    )

    notes: list[str] = []
    if net_credit > EPS:
        notes.append(f"Ролл приносит кредит {net_credit:,.0f} ₽.")
    elif net_credit < -EPS:
        notes.append(f"Ролл требует дебет {abs(net_credit):,.0f} ₽.")
    else:
        notes.append("Ролл без изменения денежного потока.")
    if realized > EPS:
        notes.append(f"По старой ноге зафиксирована прибыль {realized:,.0f} ₽.")
    elif realized < -EPS:
        notes.append(f"По старой ноге зафиксирован убыток {abs(realized):,.0f} ₽.")

    return {
        "leg_index": roll.leg_index,
        "old": leg_payload(old, spot, today, rate),
        "new": leg_payload(new_leg, spot, today, rate),
        "close_price": close_price,
        "realized_pnl": realized,
        "net_credit": net_credit,
        "before": aligned_before,
        "after": after,
        "before_metrics": before_metrics,
        "after_metrics": after_metrics,
        "change": {
            "max_profit_delta": _delta(before_metrics["max_profit"], after_metrics["max_profit"]),
            "max_loss_delta": _delta(before_metrics["max_loss"], after_metrics["max_loss"]),
            "breakevens_before": aligned_before["breakevens"],
            "breakevens_after": after["breakevens"],
        },
        "notes": notes,
    }


def build_strategy(
    legs: list[Leg],
    underlying: str,
    spot: float,
    today: date,
    rate: float,
    *,
    cash: float | None = None,
    roll: RollSpec | None = None,
) -> dict[str, Any]:
    curve = build_curve(legs, spot, today, rate)
    metrics = curve_metrics(legs, curve, spot, today, rate)
    result: dict[str, Any] = {
        "available": bool(legs) and spot > 0,
        "underlying": underlying,
        "spot": spot,
        "risk_free_rate": rate,
        "legs": [leg_payload(leg, spot, today, rate) for leg in legs],
        "curve": curve,
        "metrics": metrics,
        "classification": classify(legs, spot, cash),
        "roll": None,
        "notes": [
            "P/L считается в рублях на всю позицию с учётом размера лота контракта.",
            "Модель: Блэк–Шоулз, календарные дни, без дивидендов и комиссий.",
        ],
    }
    if roll is not None:
        result["roll"] = build_roll(legs, roll, spot, today, rate, curve, metrics)
    return result


# ------------------------------------------------------- портфельные подсказки


def _annualized_yield(price: float, spot: float, days: int) -> float:
    if spot <= 0 or days <= 0:
        return 0.0
    return (price / spot) * 365.0 / days


def _best_put_candidates(
    quotes: Iterable[OptionQuote],
    today: date,
    rate: float,
    *,
    min_days: int,
    max_days: int,
) -> list[OptionQuote]:
    """Лучший OTM-пут по каждой бумаге — для подсказок cash-secured put."""
    groups: dict[str, list[OptionQuote]] = defaultdict(list)
    for q in quotes:
        if (
            q.kind == "put"
            and q.strike <= q.spot
            and min_days <= q.days_to(today) <= max_days
            and q.two_sided
        ):
            groups[q.underlying].append(q)
    out = []
    for items in groups.values():
        spot = statistics.median(q.spot for q in items)
        out.append(
            max(
                items,
                key=lambda q: _annualized_yield(q.mid or 0.0, spot, q.days_to(today)),
            )
        )
    return out


async def portfolio_suggestions(
    iss: MoexISS,
    cash: float,
    positions: list[dict[str, Any]],
    *,
    min_days: int = 7,
    max_days: int = 60,
    limit: int = 10,
) -> dict[str, Any]:
    """Подсказки covered call по акциям портфеля и CSP по свободным деньгам."""
    today = date.today()
    rate = settings.risk_free_rate
    quotes = await load_board(iss)
    by_underlying: dict[str, list[OptionQuote]] = defaultdict(list)
    for q in quotes:
        by_underlying[q.underlying].append(q)

    # Дополняем позиции сведениями о базовом активе: фронтенду нужно
    # показать, по каким бумагам опционы вообще есть.
    for position in positions:
        items = by_underlying.get(position["secid"].upper()) or []
        position["has_options"] = bool(items)
        position["spot"] = statistics.median(q.spot for q in items) if items else None

    covered: list[dict[str, Any]] = []
    for position in positions:
        items = by_underlying.get(position["secid"].upper())
        if not items:
            continue
        spot = statistics.median(q.spot for q in items)
        calls = [
            q
            for q in items
            if q.kind == "call"
            and q.strike >= spot
            and min_days <= q.days_to(today) <= max_days
            and q.two_sided
        ]
        if not calls:
            continue
        best = max(
            calls,
            key=lambda q: _annualized_yield(q.mid or 0.0, spot, q.days_to(today)),
        )
        lotsize = await fetch_lotsize(iss, best.secid)
        contracts = int(position["quantity"] // lotsize)
        if contracts <= 0:
            continue
        price = best.mid or 0.0
        covered.append(
            {
                "underlying": best.underlying,
                "name": position["name"],
                "quantity": position["quantity"],
                "spot": spot,
                "expiry": best.expiry.isoformat(),
                "days": best.days_to(today),
                "strike": best.strike,
                "secid": best.secid,
                "lotsize": lotsize,
                "contracts": contracts,
                "price": price,
                "premium_rub": price * lotsize,
                "total_premium": price * lotsize * contracts,
                "yield_pct": price / spot if spot else 0.0,
                "annualized_pct": _annualized_yield(price, spot, best.days_to(today)),
                "iv": quote_iv(best, today, rate),
                "open_interest": best.open_interest,
            }
        )

    covered.sort(key=lambda row: -row["annualized_pct"])
    covered = covered[:limit]

    puts = _best_put_candidates(
        quotes, today, rate, min_days=min_days, max_days=max_days
    )
    puts.sort(
        key=lambda q: -_annualized_yield(q.mid or 0.0, q.spot, q.days_to(today))
    )
    # Проверяем обеспеченность деньгами по всем кандидатам: дешёвый пут
    # с меньшим страйком может подойти, даже если лидер по доходности — нет.
    candidates = puts
    await fill_lotsizes(iss, candidates)

    secured: list[dict[str, Any]] = []
    for q in candidates:
        lotsize = q.lotsize or 1
        required = q.strike * lotsize
        if required <= 0:
            continue
        contracts = int(cash // required)
        if contracts <= 0:
            continue
        price = q.mid or 0.0
        secured.append(
            {
                "underlying": q.underlying,
                "expiry": q.expiry.isoformat(),
                "days": q.days_to(today),
                "strike": q.strike,
                "secid": q.secid,
                "lotsize": lotsize,
                "contracts": contracts,
                "required_cash": required,
                "price": price,
                "premium_rub": price * lotsize,
                "total_premium": price * lotsize * contracts,
                "yield_pct": price / q.spot if q.spot else 0.0,
                "annualized_pct": _annualized_yield(price, q.spot, q.days_to(today)),
                "iv": quote_iv(q, today, rate),
                "open_interest": q.open_interest,
            }
        )
    secured.sort(key=lambda row: -row["annualized_pct"])
    secured = secured[:limit]

    notes = [
        "Покрытый колл: короткий колл против акций, которые уже есть в портфеле.",
        "Cash-secured put: короткий пут, полностью обеспеченный свободными деньгами.",
        "Доходность — премия к цене базового актива; годовая — простая, без реинвестирования.",
        "IV в подсказках считается по середине спреда и при широком рынке бывает завышена.",
        "Это не рекомендация: учитывайте ликвидность, спред и риск исполнения.",
    ]
    if not positions:
        notes.append("В портфеле нет открытых позиций по акциям.")
    if cash <= EPS:
        notes.append("Свободных денег нет — подсказки по путам недоступны.")

    return {
        "available": True,
        "cash": cash,
        "positions": positions,
        "covered_calls": covered,
        "cash_secured_puts": secured,
        "notes": notes,
    }
