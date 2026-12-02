"""Разбор отчётности по МСФО.

Парсер не пытается понять произвольный документ целиком: он ищет строки
финансовой отчётности, сопоставляет подписи с известными показателями
(активы, обязательства, капитал, P&L, денежные потоки) и забирает первое
числовое значение после подписи — это текущий отчётный период.

Поддерживаются PDF (текстовый слой), XLSX и CSV. Формат PDF разбирается
построчно: pypdf в режиме layout сохраняет колонки, поэтому подпись и числа
обычно разделены двумя и более пробелами. Если таблица «поплыла», строка
может не распознаться — такие случаи попадают в предупреждения, а значение
можно поправить в интерфейсе.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 30 * 1024 * 1024

SECTIONS: tuple[tuple[str, str], ...] = (
    ("assets", "Активы"),
    ("liabilities", "Обязательства"),
    ("equity", "Капитал"),
    ("income", "Прибыль и убытки"),
    ("cash_flow", "Денежные потоки"),
)
SECTION_TITLES = dict(SECTIONS)

PERIODS: dict[str, str] = {
    "YEAR": "Год",
    "H1": "6 месяцев",
    "9M": "9 месяцев",
    "Q1": "3 месяца",
}


class IfrsParseError(ValueError):
    """Файл не удалось разобрать; сообщение показывается пользователю."""


@dataclass(frozen=True)
class MetricSpec:
    code: str
    section: str
    title: str
    synonyms: tuple[str, ...]


@dataclass
class ParsedFigure:
    metric: str
    section: str
    title: str
    value: float
    raw_value: str
    raw_label: str


@dataclass
class ParseResult:
    figures: list[ParsedFigure]
    warnings: list[str] = field(default_factory=list)
    scale: float = 1.0
    currency: str = "RUB"
    file_format: str = "pdf"
    pages: int = 1


# ------------------------------------------------------------------ показатели
#
# Синонимы — как они встречаются в русских МСФО-отчётах. Сопоставление идёт
# по нормализованной подписи, поэтому регистр, «ё», пунктуация и сноски не важны.

METRICS: tuple[MetricSpec, ...] = (
    # активы
    MetricSpec("total_assets", "assets", "Итого активы", (
        "итого активы", "всего активы", "активы итого", "сумма активов",
        "итого активов",
    )),
    MetricSpec("non_current_assets", "assets", "Внеоборотные активы", (
        "внеоборотные активы", "итого внеоборотные активы", "необоротные активы",
    )),
    MetricSpec("current_assets", "assets", "Оборотные активы", (
        "оборотные активы", "итого оборотные активы", "текущие активы",
    )),
    MetricSpec("cash_and_equivalents", "assets", "Денежные средства и эквиваленты", (
        "денежные средства и эквиваленты", "денежные средства и их эквиваленты",
        "денежные средства и краткосрочные депозиты", "денежные средства",
    )),
    MetricSpec("short_term_investments", "assets", "Краткосрочные финансовые вложения", (
        "краткосрочные финансовые вложения", "краткосрочные инвестиции",
        "финансовые активы", "торговые финансовые активы",
    )),
    MetricSpec("receivables", "assets", "Дебиторская задолженность", (
        "дебиторская задолженность", "торговая дебиторская задолженность",
        "дебиторская задолженность покупателей", "счета к получению",
    )),
    MetricSpec("inventories", "assets", "Запасы", (
        "запасы", "товарно материальные запасы", "запасы и незавершенное производство",
    )),
    MetricSpec("property_plant_equipment", "assets", "Основные средства", (
        "основные средства", "основные фонды", "недвижимость здания и оборудование",
    )),
    MetricSpec("intangible_assets", "assets", "Нематериальные активы", (
        "нематериальные активы", "нематериальные активы кроме гудвилла",
    )),
    MetricSpec("goodwill", "assets", "Гудвилл", (
        "гудвилл", "деловая репутация",
    )),
    MetricSpec("right_of_use_assets", "assets", "Активы в форме права пользования", (
        "активы в форме права пользования", "права пользования активами",
    )),
    MetricSpec("deferred_tax_assets", "assets", "Отложенные налоговые активы", (
        "отложенные налоговые активы", "отложенный налоговый актив",
    )),
    MetricSpec("other_current_assets", "assets", "Прочие оборотные активы", (
        "прочие оборотные активы", "прочие текущие активы",
    )),
    MetricSpec("other_non_current_assets", "assets", "Прочие внеоборотные активы", (
        "прочие внеоборотные активы",
    )),
    MetricSpec("other_assets", "assets", "Прочие активы", (
        "прочие активы",
    )),

    # обязательства
    MetricSpec("total_liabilities", "liabilities", "Итого обязательства", (
        "итого обязательства", "всего обязательства", "обязательства итого",
        "сумма обязательств", "итого обязательств",
    )),
    MetricSpec("non_current_liabilities", "liabilities", "Долгосрочные обязательства", (
        "долгосрочные обязательства", "итого долгосрочные обязательства",
    )),
    MetricSpec("current_liabilities", "liabilities", "Краткосрочные обязательства", (
        "краткосрочные обязательства", "итого краткосрочные обязательства",
        "текущие обязательства",
    )),
    MetricSpec("long_term_debt", "liabilities", "Долгосрочные кредиты и займы", (
        "долгосрочные кредиты и займы", "долгосрочные заемные средства",
        "долгосрочные кредиты",
    )),
    MetricSpec("short_term_debt", "liabilities", "Краткосрочные кредиты и займы", (
        "краткосрочные кредиты и займы", "краткосрочные заемные средства",
        "текущая часть долгосрочных кредитов", "краткосрочные кредиты",
    )),
    MetricSpec("loans_and_borrowings", "liabilities", "Кредиты и займы", (
        "кредиты и займы", "заемные средства", "заемные средства и кредиты",
        "кредиты банков", "банковские кредиты",
    )),
    MetricSpec("bonds_payable", "liabilities", "Выпущенные облигации", (
        "выпущенные облигации", "облигационные займы", "облигации к погашению",
        "выпущенные долговые ценные бумаги",
    )),
    MetricSpec("lease_liabilities", "liabilities", "Обязательства по аренде", (
        "обязательства по аренде", "арендные обязательства",
        "обязательства по финансовой аренде",
    )),
    MetricSpec("accounts_payable", "liabilities", "Кредиторская задолженность", (
        "кредиторская задолженность", "торговая кредиторская задолженность",
        "счета к оплате",
    )),
    MetricSpec("deferred_tax_liabilities", "liabilities", "Отложенные налоговые обязательства", (
        "отложенные налоговые обязательства", "отложенное налоговое обязательство",
    )),
    MetricSpec("provisions", "liabilities", "Резервы и оценочные обязательства", (
        "оценочные обязательства", "резервы предстоящих расходов",
        "резервы по обязательствам", "резервы под обесценение",
    )),
    MetricSpec("other_liabilities", "liabilities", "Прочие обязательства", (
        "прочие обязательства", "прочие краткосрочные обязательства",
        "прочие долгосрочные обязательства",
    )),

    # капитал
    MetricSpec("total_equity", "equity", "Итого капитал", (
        "итого капитал", "собственный капитал", "капитал итого",
        "итого собственный капитал", "итого капитал и резервы",
    )),
    MetricSpec("share_capital", "equity", "Уставный капитал", (
        "уставный капитал", "акционерный капитал", "оплаченный капитал",
    )),
    MetricSpec("retained_earnings", "equity", "Нераспределённая прибыль", (
        "нераспределенная прибыль", "накопленная прибыль",
        "нераспределенная прибыль непокрытый убыток",
    )),
    MetricSpec("reserves", "equity", "Резервный капитал", (
        "резервный капитал", "резервы капитала", "прочие резервы",
    )),
    MetricSpec("non_controlling_interests", "equity", "Неконтролирующие доли", (
        "неконтролирующие доли", "доля неконтролирующих акционеров",
        "неконтролируемая доля", "неконтролирующие доли участия",
    )),
    MetricSpec("total_equity_and_liabilities", "equity", "Итого капитал и обязательства", (
        "итого капитал и обязательства", "итого обязательства и капитал",
        "капитал и обязательства итого", "итого пассивы", "всего пассивы",
    )),

    # прибыль и убытки
    MetricSpec("revenue", "income", "Выручка", (
        "выручка", "выручка от реализации", "доходы от реализации",
        "выручка от продаж", "доходы от основной деятельности",
    )),
    MetricSpec("cost_of_sales", "income", "Себестоимость", (
        "себестоимость", "себестоимость продаж", "себестоимость реализации",
        "себестоимость проданных товаров",
    )),
    MetricSpec("gross_profit", "income", "Валовая прибыль", (
        "валовая прибыль", "валовая прибыль убыток",
    )),
    MetricSpec("selling_expenses", "income", "Коммерческие расходы", (
        "коммерческие расходы", "расходы на продажу", "затраты на сбыт",
    )),
    MetricSpec("admin_expenses", "income", "Административные расходы", (
        "административные расходы", "управленческие расходы",
        "общие и административные расходы",
    )),
    MetricSpec("other_operating_income", "income", "Прочие операционные доходы", (
        "прочие операционные доходы", "прочие доходы",
    )),
    MetricSpec("operating_profit", "income", "Операционная прибыль", (
        "операционная прибыль", "прибыль от операционной деятельности",
        "результат от операционной деятельности", "операционный результат",
    )),
    MetricSpec("ebitda", "income", "EBITDA", (
        "ebitda", "скорректированная ebitda", "oibda",
    )),
    MetricSpec("depreciation_amortization", "income", "Амортизация", (
        "амортизация", "износ и амортизация",
        "амортизация основных средств и нематериальных активов",
    )),
    MetricSpec("finance_income", "income", "Финансовые доходы", (
        "проценты к получению", "финансовые доходы", "доходы от финансирования",
    )),
    MetricSpec("finance_costs", "income", "Финансовые расходы", (
        "проценты к уплате", "финансовые расходы", "расходы по финансированию",
        "процентные расходы",
    )),
    MetricSpec("profit_before_tax", "income", "Прибыль до налогообложения", (
        "прибыль до налогообложения", "прибыль убыток до налогообложения",
        "прибыль до налога",
    )),
    MetricSpec("income_tax", "income", "Налог на прибыль", (
        "налог на прибыль", "расходы по налогу на прибыль",
        "налог на прибыль и иные аналогичные обязательные платежи",
    )),
    MetricSpec("net_profit", "income", "Чистая прибыль", (
        "чистая прибыль", "чистая прибыль убыток", "прибыль за период",
        "чистый убыток",
    )),

    # денежные потоки
    MetricSpec("operating_cash_flow", "cash_flow", "Операционный денежный поток", (
        "денежные потоки от операционной деятельности",
        "чистый денежный поток от операционной деятельности",
        "операционный денежный поток",
        "поток от операционной деятельности",
        "чистые денежные средства от операционной деятельности",
    )),
    MetricSpec("investing_cash_flow", "cash_flow", "Инвестиционный денежный поток", (
        "денежные потоки от инвестиционной деятельности",
        "чистый денежный поток от инвестиционной деятельности",
        "инвестиционный денежный поток",
        "поток от инвестиционной деятельности",
        "чистые денежные средства от инвестиционной деятельности",
    )),
    MetricSpec("financing_cash_flow", "cash_flow", "Финансовый денежный поток", (
        "денежные потоки от финансовой деятельности",
        "чистый денежный поток от финансовой деятельности",
        "финансовый денежный поток",
        "поток от финансовой деятельности",
        "чистые денежные средства от финансовой деятельности",
    )),
    MetricSpec("capex", "cash_flow", "Капитальные затраты", (
        "капитальные затраты", "капитальные вложения",
        "приобретение основных средств",
        "приобретение основных средств и нематериальных активов",
    )),
    MetricSpec("free_cash_flow", "cash_flow", "Свободный денежный поток", (
        "свободный денежный поток", "free cash flow", "fcf",
    )),
    MetricSpec("dividends_paid", "cash_flow", "Выплаченные дивиденды", (
        "дивиденды выплаченные", "выплаченные дивиденды", "дивиденды уплаченные",
    )),
    MetricSpec("net_change_in_cash", "cash_flow", "Чистое изменение денежных средств", (
        "чистое изменение денежных средств", "чистое увеличение денежных средств",
        "чистое уменьшение денежных средств",
    )),
)

METRIC_BY_CODE = {m.code: m for m in METRICS}
METRIC_TITLES = {m.code: m.title for m in METRICS}
METRIC_SECTIONS = {m.code: m.section for m in METRICS}

#: показатели, которые считаются из других, если в отчёте их нет
DERIVED_METRICS = (
    MetricSpec("total_debt", "liabilities", "Совокупный долг", ()),
    MetricSpec("net_debt", "liabilities", "Чистый долг", ()),
    MetricSpec("free_cash_flow", "cash_flow", "Свободный денежный поток", ()),
)


# ------------------------------------------------------------------ утилиты

_SECTION_HEADERS = {
    "активы": "assets",
    "внеоборотные активы": "assets",
    "оборотные активы": "assets",
    "обязательства": "liabilities",
    "долгосрочные обязательства": "liabilities",
    "краткосрочные обязательства": "liabilities",
    "капитал": "equity",
    "собственный капитал": "equity",
    "капитал и обязательства": "equity",
    "итого капитал и обязательства": "equity",
    "отчет о прибылях и убытках": "income",
    "отчет о финансовых результатах": "income",
    "отчет о совокупном доходе": "income",
    "отчет о прибыли или убытке": "income",
    "отчет о движении денежных средств": "cash_flow",
}

_SPACES = re.compile(r"\s{2,}")
_HAS_LETTER = re.compile(r"[A-Za-zА-Яа-яЁё]")
_NUMBER_LIKE = re.compile(r"^[−(]?\s*\d[\d\s\u00a0.,]*\)?$")


def normalize_label(text: str) -> str:
    """Приводит подпись к сравнимому виду: без регистра, «ё», сносок и знаков."""
    text = text.replace("\u00a0", " ")
    text = text.replace("ё", "е").replace("Ё", "Е")
    text = re.sub(r"[¹²³⁴⁵⁶⁷⁸⁹⁰]", " ", text)
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\([^)]{0,40}\)", " ", text)
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip().lower()


def parse_number(text: str) -> float | None:
    """Число из ячейки: «1 234 567», «(1 234)», «1 234,5», «—»."""
    raw = text.strip()
    if not raw:
        return None
    negative = raw.startswith("(")
    cleaned = raw.replace("(", "").replace(")", "").replace("−", "-").replace("–", "-")
    cleaned = cleaned.replace("\u00a0", " ").replace(" ", "")
    cleaned = re.sub(r"[^\d,.\-]", "", cleaned)
    if not cleaned or not re.search(r"\d", cleaned):
        return None

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        cleaned = cleaned.replace(",", ".") if len(parts) == 2 and len(parts[1]) <= 2 else cleaned.replace(",", "")
    elif "." in cleaned:
        parts = cleaned.split(".")
        if len(parts) != 2 or len(parts[1]) > 2:
            cleaned = cleaned.replace(".", "")

    try:
        value = float(cleaned)
    except ValueError:
        return None
    return -value if negative else value


def _is_small_int(value: float) -> bool:
    return value == int(value) and 0 < abs(value) <= 99


def _looks_like_number(text: str) -> bool:
    return bool(_NUMBER_LIKE.match(text.strip())) and parse_number(text) is not None


def _split_line(line: str) -> list[str]:
    """Делит строку PDF на ячейки по двум и более пробелам."""
    line = line.replace("\u00a0", " ").rstrip()
    if not line.strip():
        return []
    cells = [c.strip() for c in _SPACES.split(line.strip()) if c.strip()]
    if len(cells) > 1:
        return cells
    # одна колонка: отделяем подпись без цифр от числа в конце
    match = re.match(
        r"^(?P<label>[^\d]*[A-Za-zА-Яа-яЁё][^\d]*?)\s+(?P<num>[−(]?\d[\d\s.,]*\)?)$",
        line.strip(),
    )
    if match:
        return [match.group("label").strip(), match.group("num").strip()]
    return cells


def _decode(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise IfrsParseError("Не удалось определить кодировку CSV — сохраните файл в UTF-8")


def _csv_rows(content: bytes) -> list[list[list[str]]]:
    text = _decode(content)
    sample = text[:8192]
    delimiter = max((",", ";", "\t"), key=sample.count)
    if sample.count(delimiter) == 0:
        delimiter = ";"
    rows: list[list[str]] = []
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        cells = [c.strip() for c in row if c and c.strip()]
        if cells:
            rows.append(cells)
    return [rows]


def _xlsx_rows(content: bytes) -> list[list[list[str]]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - зависимость есть в requirements
        raise IfrsParseError("Для XLSX нужен пакет openpyxl") from exc

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise IfrsParseError(f"Не удалось открыть XLSX: {exc}") from exc

    pages: list[list[list[str]]] = []
    try:
        for sheet in workbook.worksheets:
            rows: list[list[str]] = []
            for row in sheet.iter_rows(values_only=True):
                cells: list[str] = []
                for value in row:
                    if value is None:
                        continue
                    if isinstance(value, float) and value.is_integer():
                        text = str(int(value))
                    else:
                        text = str(value).strip()
                    if text:
                        cells.append(text)
                if cells:
                    rows.append(cells)
            pages.append(rows)
    finally:
        workbook.close()
    return pages


def _pdf_rows(content: bytes) -> list[list[list[str]]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - зависимость есть в requirements
        raise IfrsParseError("Для PDF нужен пакет pypdf") from exc

    try:
        reader = PdfReader(io.BytesIO(content))
    except Exception as exc:  # noqa: BLE001
        raise IfrsParseError(f"Не удалось открыть PDF: {exc}") from exc
    if reader.is_encrypted:
        raise IfrsParseError("PDF защищён паролем — снимите защиту и загрузите снова")

    pages: list[list[list[str]]] = []
    for page in reader.pages:
        try:
            text = page.extract_text(extraction_mode="layout") or ""
        except TypeError:  # старые версии pypdf без режима layout
            text = page.extract_text() or ""
        rows = [cells for line in text.splitlines() if (cells := _split_line(line))]
        pages.append(rows)
    return pages


def detect_format(filename: str) -> str:
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix == "pdf":
        return "pdf"
    if suffix in ("xlsx", "xlsm"):
        return "xlsx"
    if suffix in ("csv", "txt"):
        return "csv"
    if suffix == "xls":
        raise IfrsParseError("Старый формат XLS не поддерживается — сохраните файл как XLSX")
    raise IfrsParseError("Поддерживаются PDF, XLSX и CSV")


def _detect_scale(text: str, user_scale: float | None) -> float:
    if user_scale and user_scale > 0:
        return user_scale
    head = text[:6000].lower().replace("\u00a0", " ")
    if re.search(r"(?:в|,) ?(?:миллиард\w*|млрд)\b", head):
        return 1_000_000_000.0
    if re.search(r"(?:в|,) ?(?:миллион\w*|млн)\b", head):
        return 1_000_000.0
    if re.search(r"(?:в|,) ?(?:тысяч\w*|тыс)\b", head):
        return 1_000.0
    return 1.0


def _detect_currency(text: str) -> str:
    head = text[:6000].lower()
    for pattern, code in (
        (r"\b(?:usd|доллар|долл\.)", "USD"),
        (r"\b(?:eur|евро)", "EUR"),
        (r"\b(?:kzt|тенге)", "KZT"),
        (r"\b(?:byn|белорусск\w* рубл)", "BYN"),
        (r"\b(?:cny|юан)", "CNY"),
    ):
        if re.search(pattern, head):
            return code
    return "RUB"


def _section_of(text: str) -> str | None:
    return _SECTION_HEADERS.get(normalize_label(text))


def _match_metric(label: str, section: str | None) -> tuple[MetricSpec, int] | None:
    norm = normalize_label(label)
    if not norm:
        return None
    best: tuple[MetricSpec, int] | None = None
    for spec in METRICS:
        for synonym in spec.synonyms:
            syn = normalize_label(synonym)
            if not syn:
                continue
            if norm == syn:
                score = 1000 + len(syn)
            elif norm.startswith(syn + " ") or norm.endswith(" " + syn):
                score = 500 + len(syn)
            elif len(syn) >= 5 and syn in norm:
                score = 300 + len(syn)
            else:
                continue
            if section and spec.section == section:
                score += 60
            if best is None or score > best[1]:
                best = (spec, score)
    return best if best and best[1] >= 300 else None


def _row_parts(cells: list[str]) -> tuple[str, list[tuple[str, float]]]:
    """Возвращает подпись строки и числа, стоящие после неё."""
    label = ""
    start = 0
    for index, cell in enumerate(cells):
        if _HAS_LETTER.search(cell) and not _looks_like_number(cell):
            label = cell
            start = index + 1
            break
    numbers: list[tuple[str, float]] = []
    for cell in cells[start:]:
        if not _HAS_LETTER.search(cell):
            value = parse_number(cell)
            if value is not None:
                numbers.append((cell.strip(), value))
    return label, numbers


def _choose_value(numbers: list[tuple[str, float]]) -> tuple[str, float] | None:
    """Первое значение периода, без номера пояснения в начале строки."""
    if not numbers:
        return None
    rest = list(numbers)
    if len(rest) >= 2 and _is_small_int(rest[0][1]) and not _is_small_int(rest[1][1]):
        rest = rest[1:]
    return rest[0] if rest else None


def _scan_rows(
    pages: list[list[list[str]]], scale: float
) -> tuple[list[ParsedFigure], list[str], int]:
    found: dict[str, ParsedFigure] = {}
    warnings: list[str] = []
    pending = ""
    section: str | None = None
    unmatched = 0

    for rows in pages:
        for cells in rows:
            label, numbers = _row_parts(cells)
            if not numbers:
                text = " ".join(cells).strip()
                if not text:
                    continue
                guessed = _section_of(text)
                if guessed:
                    section = guessed
                    pending = ""
                elif _HAS_LETTER.search(text) and len(text) <= 120:
                    pending = f"{pending} {text}".strip() if pending else text
                continue

            candidate = label or pending
            match = _match_metric(candidate, section) if candidate else None
            if match is None and pending and label:
                combined = f"{pending} {label}".strip()
                match = _match_metric(combined, section)
                if match:
                    candidate = combined
            pending = ""

            if match is None:
                if label:
                    unmatched += 1
                continue

            spec, _ = match
            value = _choose_value(numbers)
            if value is None:
                continue
            raw_value, number = value
            if spec.code in found:
                warnings.append(
                    f"«{spec.title}» встретился несколько раз — оставлено первое значение"
                )
                continue
            found[spec.code] = ParsedFigure(
                metric=spec.code,
                section=spec.section,
                title=spec.title,
                value=number * scale,
                raw_value=raw_value,
                raw_label=candidate,
            )

    if unmatched:
        warnings.append(
            f"Не распознано строк с числами: {unmatched}. Проверьте пропущенные показатели "
            "и при необходимости добавьте значения вручную."
        )
    return list(found.values()), warnings, unmatched


def _balance_warnings(values: dict[str, float]) -> list[str]:
    warnings: list[str] = []

    def check(left: str, right: list[str], label: str) -> None:
        if left not in values:
            return
        parts = [values[key] for key in right if key in values]
        if len(parts) != len(right):
            return
        expected = sum(parts)
        diff = values[left] - expected
        if abs(diff) > max(1.0, abs(values[left]) * 0.01):
            formatted = f"{diff:,.0f}".replace(",", " ")
            warnings.append(
                f"{label}: расхождение {formatted} ₽ — проверьте, что все строки распознаны"
            )

    check("total_assets", ["total_liabilities", "total_equity"], "Активы ≠ обязательства + капитал")
    check("total_assets", ["non_current_assets", "current_assets"], "Итого активы ≠ сумма разделов")
    check(
        "total_liabilities",
        ["non_current_liabilities", "current_liabilities"],
        "Итого обязательства ≠ сумма разделов",
    )
    check(
        "total_equity_and_liabilities",
        ["total_assets"],
        "Капитал и обязательства ≠ итого активы",
    )
    return warnings


def parse_report(
    content: bytes,
    filename: str,
    *,
    scale: float | None = None,
) -> ParseResult:
    """Разбирает файл отчётности и возвращает найденные показатели."""
    if not content:
        raise IfrsParseError("Файл пустой")
    if len(content) > MAX_FILE_BYTES:
        raise IfrsParseError("Файл больше 30 МБ")

    file_format = detect_format(filename)
    if file_format == "pdf":
        pages = _pdf_rows(content)
    elif file_format == "xlsx":
        pages = _xlsx_rows(content)
    else:
        pages = _csv_rows(content)

    sample = "\n".join(" ".join(cells) for rows in pages for cells in rows)
    if not sample.strip():
        raise IfrsParseError(
            "В файле нет текстового слоя. Похоже, это скан — распознайте PDF (OCR) "
            "или загрузите XLSX/CSV."
        )

    detected_scale = _detect_scale(sample, scale)
    currency = _detect_currency(sample)
    figures, warnings, _ = _scan_rows(pages, detected_scale)

    values = {f.metric: f.value for f in figures}
    warnings.extend(_balance_warnings(values))

    if not figures:
        raise IfrsParseError(
            "Не удалось найти показатели отчётности. Проверьте, что это отчёт по МСФО "
            "с таблицами «Активы», «Обязательства», «Прибыль и убытки»."
        )
    if len(figures) < 5:
        warnings.append(
            "Распознано мало показателей — возможно, часть таблиц свёрстана нестандартно."
        )

    return ParseResult(
        figures=figures,
        warnings=warnings,
        scale=detected_scale,
        currency=currency,
        file_format=file_format,
        pages=max(len(pages), 1),
    )


def period_bounds(fiscal_year: int, period_type: str) -> tuple[date, date]:
    """Календарные границы отчётного периода."""
    if period_type == "YEAR":
        return date(fiscal_year, 1, 1), date(fiscal_year, 12, 31)
    if period_type == "H1":
        return date(fiscal_year, 1, 1), date(fiscal_year, 6, 30)
    if period_type == "9M":
        return date(fiscal_year, 1, 1), date(fiscal_year, 9, 30)
    if period_type == "Q1":
        return date(fiscal_year, 1, 1), date(fiscal_year, 3, 31)
    raise IfrsParseError(f"Неизвестный период отчётности: {period_type}")


def derived_figures(values: dict[str, float]) -> list[ParsedFigure]:
    """Показатели, которые считаются из распознанных строк."""
    result: list[ParsedFigure] = []
    specs = {spec.code: spec for spec in DERIVED_METRICS}

    def add(code: str, value: float, label: str) -> None:
        if code in values:
            return
        spec = specs[code]
        result.append(
            ParsedFigure(
                metric=code,
                section=spec.section,
                title=spec.title,
                value=value,
                raw_value="",
                raw_label=label,
            )
        )
        values[code] = value

    specific = [
        values[key] for key in ("long_term_debt", "short_term_debt") if key in values
    ]
    if specific:
        debt_parts = list(specific)
    else:
        debt_parts = [values["loans_and_borrowings"]] if "loans_and_borrowings" in values else []
    debt_parts += [
        values[key] for key in ("bonds_payable", "lease_liabilities") if key in values
    ]
    if debt_parts:
        add("total_debt", sum(debt_parts), "сумма кредитов, облигаций и аренды")
    if "total_debt" in values and "cash_and_equivalents" in values:
        add(
            "net_debt",
            values["total_debt"] - values["cash_and_equivalents"],
            "совокупный долг минус денежные средства",
        )
    if "operating_cash_flow" in values and "capex" in values:
        add(
            "free_cash_flow",
            values["operating_cash_flow"] - abs(values["capex"]),
            "операционный поток минус капитальные затраты",
        )
    return result
