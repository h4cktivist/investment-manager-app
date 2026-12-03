"""Кредитные рейтинги эмитентов.

MOEX ISS отдаёт кредитные рейтинги только в платном разделе CCI, поэтому
берём публичную сводку Cashflow Pro: она агрегирует АКРА, Эксперт РА, НКР
и НРА и хранит историю изменений. Для акций эмитент ищется по тикеру или
названию, для облигаций — по ISIN через карточку выпуска.

Модуль ничего не пишет в БД и никогда не ломает страницу бумаги: при
недоступности источника или отсутствии рейтингов возвращается ``None``.
Ответы кешируются в памяти на несколько часов.
"""
from __future__ import annotations

import html as html_module
import json
import logging
import re
import time
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any

import httpx

from app.config import settings
from app.services.tls import external_ssl_context

log = logging.getLogger(__name__)

BASE = "https://cfpro.ru"
ISSUERS_URL = f"{BASE}/issuers.html"
CACHE_TTL_SECONDS = 12 * 3600
HISTORY_LIMIT = 24
REQUEST_TIMEOUT = min(settings.http_timeout, 10.0)

#: коды действий в истории рейтингов -> подписи для интерфейса
ACTION_LABELS = {
    "upgraded": "Повышен",
    "downgraded": "Понижен",
    "assigned": "Присвоен",
    "affirmed": "Подтверждён",
    "withdrawn": "Отозван",
    "outlook": "Прогноз изменён",
    "watch": "На пересмотре",
}

#: организационно-правовые формы, которые не помогают отличить эмитентов
_LEGAL_FORMS = re.compile(
    r"\b(?:пао|оао|зао|ао|ооо|одо|ип|гк|гуп|муп|фгуп|нко|банк|группа|"
    r"групп|компания|холдинг)\b",
    re.IGNORECASE,
)

_CACHE: dict[str, tuple[float, Any]] = {}


def _clean(value: str | None) -> str:
    """Убирает теги, схлопывает пробелы и раскрывает HTML-сущности."""
    if not value:
        return ""
    text = re.sub(r"<[^>]+>", " ", value)
    return " ".join(html_module.unescape(text).split())


def _parse_date(value: str | None) -> date | None:
    text = (value or "").strip()
    if not text:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def normalize_name(value: str | None) -> str:
    """Приводит название эмитента к сравнимому виду.

    Убирает кавычки, пунктуацию и организационно-правовые формы: «ПАО
    "Газпром"» и «Газпром» должны совпасть.
    """
    if not value:
        return ""
    text = value.lower().replace("ё", "е")
    text = re.sub(r"[«»\"'`()\[\]{}]", " ", text)
    text = re.sub(r"[–—]", "-", text)
    text = _LEGAL_FORMS.sub(" ", text)
    text = re.sub(r"[^0-9a-zа-я\- ]", " ", text)
    return " ".join(text.split())


class _IssuerIndexParser(HTMLParser):
    """Собирает карточки эмитентов со страницы ``/issuers.html``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._field: str | None = None
        self._buffer: list[str] = []
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "li" and values.get("data-kind") is not None:
            self._current = {"slug": "", "name": "", "ticker": ""}
            self._depth = 1
            return
        if self._current is None:
            return
        if tag == "li":
            self._depth += 1
        elif tag == "a" and not self._current["slug"]:
            match = re.match(
                r"/issuer/([^#?]+?)\.html", values.get("href") or ""
            )
            if match:
                self._current["slug"] = match.group(1)
        elif tag == "span":
            classes = (values.get("class") or "").split()
            field = next(
                (
                    name
                    for css, name in (("i-n", "name"), ("i-t", "ticker"))
                    if css in classes
                ),
                None,
            )
            if field:
                self._field = field
                self._buffer = []

    def handle_endtag(self, tag: str) -> None:
        if self._current is None:
            return
        if tag == "span" and self._field:
            self._current[self._field] = _clean("".join(self._buffer))
            self._field = None
        elif tag == "li":
            self._depth -= 1
            if self._depth <= 0:
                if self._current.get("slug") and self._current.get("name"):
                    self.items.append(self._current)
                self._current = None

    def handle_data(self, data: str) -> None:
        if self._current is not None and self._field:
            self._buffer.append(data)


def parse_issuer_index(html_text: str) -> list[dict[str, str]]:
    """Разбирает список эмитентов: slug, название и тикеры."""
    parser = _IssuerIndexParser()
    parser.feed(html_text)
    return parser.items


def parse_bond_issuer_slug(html_text: str) -> str | None:
    """Достаёт slug эмитента из карточки облигации."""
    match = re.search(r'href="(/issuer/[^"#?]+?)\.html', html_text)
    if not match:
        return None
    return match.group(1).rsplit("/", 1)[-1]


def _extract_json_block(html_text: str) -> dict[str, Any] | None:
    match = re.search(
        r'<script[^>]*id="ipData"[^>]*>(.*?)</script>', html_text, re.S
    )
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _parse_current_ratings(html_text: str) -> list[dict[str, Any]]:
    """Действующие рейтинги из блока ``.rt-ag``."""
    out: list[dict[str, Any]] = []
    for block in re.findall(r'<div class="rt-ag">(.*?)</div>', html_text, re.S):
        agency = re.search(r"<b>(.*?)</b>", block, re.S)
        outlook = re.search(r"<span>(.*?)</span>", block, re.S)
        rating = re.search(r"<strong>(.*?)</strong>", block, re.S)
        when = re.search(r"<time>(.*?)</time>", block, re.S)
        agency_text = _clean(agency.group(1)) if agency else ""
        rating_text = _clean(rating.group(1)) if rating else ""
        if not agency_text or not rating_text:
            continue
        out.append(
            {
                "agency": agency_text,
                "rating": rating_text,
                "outlook": _clean(outlook.group(1)) if outlook else None,
                "date": _parse_date(_clean(when.group(1))) if when else None,
            }
        )
    return out


def _parse_history(data: dict[str, Any] | None) -> list[dict[str, Any]]:
    rows = (data or {}).get("history") or []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        agency = _clean(str(row.get("ag") or ""))
        rating = _clean(str(row.get("r") or ""))
        if not agency or not rating:
            continue
        out.append(
            {
                "agency": agency,
                "rating": rating,
                "date": _parse_date(str(row.get("d") or "")),
                "action": ACTION_LABELS.get(str(row.get("a") or "")),
                "previous": _clean(str(row.get("p") or "")) or None,
            }
        )
    out.sort(key=lambda item: item["date"] or date.min, reverse=True)
    return out[:HISTORY_LIMIT]


def _current_from_history(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Запасной вариант: последний рейтинг каждого агентства."""
    latest: dict[str, dict[str, Any]] = {}
    for row in history:
        latest.setdefault(row["agency"], row)
    return [
        {
            "agency": agency,
            "rating": row["rating"],
            "outlook": None,
            "date": row["date"],
        }
        for agency, row in latest.items()
        if row.get("action") != "Отозван"
    ]


def parse_issuer_page(html_text: str) -> dict[str, Any] | None:
    """Разбирает карточку эмитента: текущие рейтинги, история и ИНН."""
    data = _extract_json_block(html_text)
    history = _parse_history(data)
    current = _parse_current_ratings(html_text) or _current_from_history(history)
    inn = re.search(r'"taxID":"(\d+)"', html_text)
    if not current and not history:
        return None
    return {
        "current": current,
        "history": history,
        "inn": inn.group(1) if inn else None,
    }


def _item_tickers(item: dict[str, str]) -> set[str]:
    return {
        part.strip().upper()
        for part in (item.get("ticker") or "").split("+")
        if part.strip()
    }


def match_by_ticker(
    items: list[dict[str, str]], secid: str | None
) -> dict[str, str] | None:
    """Ищет эмитента по тикеру; понимает сводные тикеры вида ``SBER+1``."""
    code = (secid or "").strip().upper()
    if not code:
        return None
    for item in items:
        if code in _item_tickers(item):
            return item
    # привилегированная акция: SBERP -> SBER
    if len(code) > 1 and code.endswith("P"):
        base = code[:-1]
        for item in items:
            if base in _item_tickers(item):
                return item
    return None


def match_by_name(
    items: list[dict[str, str]], issuer: str | None
) -> dict[str, str] | None:
    """Ищет эмитента по названию, не угадывая при неоднозначности.

    Сравниваем только нормализованные названия целиком: «Газпром» и
    «Газпром нефть» — разные эмитенты, поэтому частичное совпадение здесь
    опаснее, чем полезно.
    """
    target = normalize_name(issuer)
    if not target:
        return None
    exact = [item for item in items if normalize_name(item.get("name")) == target]
    return exact[0] if len(exact) == 1 else None


def _cached(key: str) -> Any:
    entry = _CACHE.get(key)
    if entry and time.monotonic() - entry[0] < CACHE_TTL_SECONDS:
        return entry[1]
    return None


def _store(key: str, value: Any) -> Any:
    _CACHE[key] = (time.monotonic(), value)
    return value


async def _get(client: httpx.AsyncClient, url: str) -> str | None:
    try:
        response = await client.get(url)
    except Exception as exc:  # noqa: BLE001 — внешний сайт может быть недоступен
        log.warning("Cashflow Pro %s: %s", url, exc)
        return None
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        log.info("Cashflow Pro %s: HTTP %s", url, response.status_code)
        return None
    return response.text


async def _issuer_index(client: httpx.AsyncClient) -> list[dict[str, str]]:
    cached = _cached("index")
    if cached is not None:
        return cached
    html_text = await _get(client, ISSUERS_URL)
    items = parse_issuer_index(html_text) if html_text else []
    return _store("index", items)


async def _bond_issuer_slug(
    client: httpx.AsyncClient, isin: str | None
) -> str | None:
    code = (isin or "").strip().upper()
    if not code:
        return None
    key = f"bond:{code}"
    cached = _cached(key)
    if cached is not None:
        return cached or None
    html_text = await _get(client, f"{BASE}/bond/{code}.html")
    slug = parse_bond_issuer_slug(html_text) if html_text else None
    _store(key, slug or "")
    return slug


async def _issuer_page(
    client: httpx.AsyncClient, slug: str
) -> dict[str, Any] | None:
    key = f"issuer:{slug}"
    cached = _cached(key)
    if cached is not None:
        return cached or None
    html_text = await _get(client, f"{BASE}/issuer/{slug}.html")
    page = parse_issuer_page(html_text) if html_text else None
    _store(key, page or {})
    return page


async def _resolve_slug(
    client: httpx.AsyncClient,
    *,
    secid: str,
    isin: str | None,
    issuer: str | None,
    asset_class: str,
) -> tuple[str | None, str | None]:
    if asset_class == "BOND":
        # у облигаций Мосбиржи SECID обычно и есть ISIN
        bond_code = isin or secid
        slug = await _bond_issuer_slug(client, bond_code)
        if slug:
            return slug, issuer
    index = await _issuer_index(client)
    item = match_by_ticker(index, secid) or match_by_name(index, issuer)
    if item:
        return item["slug"], item["name"]
    return None, None


async def fetch_credit_ratings(
    *,
    secid: str,
    isin: str | None,
    issuer: str | None,
    issuer_inn: str | None,
    asset_class: str,
) -> dict[str, Any] | None:
    """Возвращает рейтинги эмитента или ``None``, если их не удалось найти.

    Ошибки внешнего сайта не пробрасываются: страница бумаги должна
    открываться и без рейтингов.
    """
    code = (secid or "").strip().upper()
    if not code:
        return None
    cache_key = f"ratings:{code}"
    cached = _cached(cache_key)
    if cached is not None:
        return cached or None

    try:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126 Safari/537.36"
                ),
                "Accept-Language": "ru-RU,ru;q=0.9",
            },
            verify=external_ssl_context(),
            follow_redirects=True,
        ) as client:
            slug, name = await _resolve_slug(
                client,
                secid=code,
                isin=isin,
                issuer=issuer,
                asset_class=asset_class,
            )
            if not slug:
                log.info("Cashflow Pro: эмитент для %s не найден", code)
                _store(cache_key, {})
                return None
            page = await _issuer_page(client, slug)
    except Exception as exc:  # noqa: BLE001 — источник не должен ломать страницу
        log.warning("Cashflow Pro ratings(%s): %s", code, exc)
        _store(cache_key, {})
        return None

    if page is None:
        _store(cache_key, {})
        return None

    # для акций и фондов slug выбран по тикеру/названию — сверяем ИНН,
    # чтобы не показать рейтинг чужой компании
    if (
        asset_class != "BOND"
        and issuer_inn
        and page.get("inn")
        and issuer_inn != page["inn"]
    ):
        log.info(
            "Cashflow Pro: ИНН %s не совпал с %s для %s",
            issuer_inn,
            page["inn"],
            code,
        )
        _store(cache_key, {})
        return None

    result = {
        "issuer": name or issuer,
        "inn": page.get("inn") or issuer_inn,
        "source": "Cashflow Pro",
        "url": f"{BASE}/issuer/{slug}.html",
        "current": page["current"],
        "history": page["history"],
    }
    return _store(cache_key, result)
