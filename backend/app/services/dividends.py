"""Дивиденды по акциям.

MOEX ISS удалил роут ``/securities/{secid}/dividends`` — теперь он отдаёт
только описание бумаги. Публичная таблица Smart-Lab остаётся доступной и
содержит историю выплат с датами отсечек, поэтому используем её как
источник, а ISS оставляем запасным вариантом на случай, если роут вернут.

Разбор намеренно простой: на странице одна таблица с классами
``dividends sort-table``, строки — тикер, дата T-1, дата отсечки, период,
дивиденд, цена, доходность. Ответы кешируются в памяти на несколько часов.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

from app.config import settings
from app.services.tls import external_ssl_context

log = logging.getLogger(__name__)

SMARTLAB_URL = "https://smart-lab.ru/q/{secid}/dividend/"
CACHE_TTL_SECONDS = 6 * 3600
_CACHE: dict[str, tuple[float, list[dict]]] = {}


class _DividendTableParser(HTMLParser):
    """Достаёт строки всех таблиц дивидендов, не трогая остальную страницу.

    На странице Smart-Lab таблиц несколько: ожидаемые выплаты, выплаченная
    история и годовые суммы. Заголовки у первых двух одинаковые, поэтому
    строки просто накапливаются, а нужные колонки ищутся по заголовку.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._collect = False
        self._depth = 0
        self._in_row = False
        self._cell_tag: str | None = None
        self._cell: list[str] = []
        self._row: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            classes = (dict(attrs).get("class") or "").split()
            if self._depth:
                self._depth += 1
            elif "dividends" in classes:
                self._collect = True
                self._depth = 1
            return
        if not self._collect:
            return
        if tag == "tr":
            self._in_row = True
            self._row = []
        elif self._in_row and tag in ("td", "th"):
            self._cell_tag = tag
            self._cell = []
        elif self._cell_tag and tag == "br":
            self._cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            if self._depth:
                self._depth -= 1
                if self._depth == 0:
                    self._collect = False
            return
        if not self._collect:
            return
        if tag == "tr" and self._in_row:
            if self._row:
                self.rows.append(self._row)
            self._in_row = False
        elif self._cell_tag and tag == self._cell_tag:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell_tag = None

    def handle_data(self, data: str) -> None:
        if self._cell_tag:
            self._cell.append(data)


def _parse_number(value: str) -> float | None:
    cleaned = re.sub(r"[^0-9,.\-]", "", value).replace(",", ".")
    if not cleaned or cleaned in ("-", ".", "-."):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_date(value: str) -> date | None:
    try:
        return datetime.strptime(value.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def parse_dividends_html(html_text: str, secid: str) -> list[dict]:
    """Разбирает таблицу выплат и оставляет строки нужного тикера."""
    parser = _DividendTableParser()
    parser.feed(html_text)

    header_index: int | None = None
    header: list[str] = []
    for index, row in enumerate(parser.rows):
        lowered = [cell.lower() for cell in row]
        if "тикер" in lowered and any("отсеч" in cell for cell in lowered):
            header_index = index
            header = lowered
            break
    if header_index is None:
        return []

    try:
        ticker_i = header.index("тикер")
        date_i = next(i for i, cell in enumerate(header) if "отсеч" in cell)
        value_i = next(i for i, cell in enumerate(header) if "дивиденд" in cell)
    except (ValueError, StopIteration):
        return []

    code = secid.strip().upper()
    out: list[dict] = []
    seen: set[tuple[date, float]] = set()
    for row in parser.rows[header_index + 1 :]:
        if len(row) <= max(ticker_i, date_i, value_i):
            continue
        if row[ticker_i].strip().upper() != code:
            continue
        record_date = _parse_date(row[date_i])
        value = _parse_number(row[value_i])
        if record_date is None or value is None:
            continue
        key = (record_date, value)
        if key in seen:
            continue
        seen.add(key)
        out.append({"record_date": record_date, "value": value, "currency": "RUB"})
    out.sort(key=lambda item: item["record_date"])
    return out


async def fetch_dividends(secid: str) -> list[dict]:
    """История дивидендов с кешем. Ошибки сети не ломают страницу бумаги.

    У привилегированных акций отдельной страницы может не быть: Smart-Lab
    ведёт их в таблице обыкновенных. Поэтому при 404 или пустой выборке
    пробуем тикер без завершающей ``P``, но строки всё равно фильтруем по
    исходному коду — чужие выплаты не подмешиваются.
    """
    code = secid.strip().upper()
    cached = _CACHE.get(code)
    if cached and time.monotonic() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    candidates = [code]
    if len(code) > 1 and code.endswith("P"):
        candidates.append(code[:-1])

    rows: list[dict] = []
    try:
        async with httpx.AsyncClient(
            timeout=settings.http_timeout,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
                )
            },
            verify=external_ssl_context(),
            follow_redirects=True,
        ) as client:
            for candidate in candidates:
                response = await client.get(
                    SMARTLAB_URL.format(secid=quote(candidate))
                )
                if response.status_code != 200:
                    # 404 — обычное дело для привилегированных бумаг,
                    # у которых нет отдельной страницы
                    log.info(
                        "Smart-Lab dividends(%s): HTTP %s", candidate, response.status_code
                    )
                    continue
                rows = parse_dividends_html(response.text, code)
                if rows:
                    break
    except Exception as exc:  # noqa: BLE001 — внешний сайт может быть недоступен
        log.warning("Smart-Lab dividends(%s): %s", code, exc)
        return []

    if not rows:
        log.info("Smart-Lab dividends(%s): выплаты не найдены", code)
    _CACHE[code] = (time.monotonic(), rows)
    return rows
