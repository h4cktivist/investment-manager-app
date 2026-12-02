"""Разбор отчётности по МСФО: числа, подписи, единицы и производные показатели."""
from __future__ import annotations

import io
from datetime import date

import pytest
from openpyxl import Workbook

from app.services import ifrs


def _figures(result: ifrs.ParseResult) -> dict[str, float]:
    return {figure.metric: figure.value for figure in result.figures}


def test_parse_number_handles_russian_format():
    assert ifrs.parse_number("1 234 567") == pytest.approx(1_234_567)
    assert ifrs.parse_number("1 234,5") == pytest.approx(1234.5)
    assert ifrs.parse_number("(1 234)") == pytest.approx(-1234)
    assert ifrs.parse_number("(1 234) ₽") == pytest.approx(-1234)
    assert ifrs.parse_number("−1 234") == pytest.approx(-1234)
    assert ifrs.parse_number("12,5 %") == pytest.approx(12.5)
    assert ifrs.parse_number("—") is None
    assert ifrs.parse_number("н/д") is None


def test_normalize_label_ignores_case_parentheses_and_footnotes():
    assert ifrs.normalize_label("Прибыль (убыток) до налогообложения¹") == (
        "прибыль до налогообложения"
    )
    assert ifrs.normalize_label("ИТОГО АКТИВЫ") == "итого активы"


def test_csv_report_parses_balance_and_income():
    content = (
        "Отчет о финансовом положении\n"
        "в миллионах рублей\n"
        "АКТИВЫ\n"
        "Денежные средства и эквиваленты;1 234;1 100\n"
        "Дебиторская задолженность;2 000;1 800\n"
        "Запасы;500;450\n"
        "Итого оборотные активы;3 734;3 350\n"
        "Основные средства;10 000;9 500\n"
        "Итого внеоборотные активы;10 000;9 500\n"
        "ИТОГО АКТИВЫ;13 734;12 850\n"
        "ОБЯЗАТЕЛЬСТВА\n"
        "Кредиты и займы;4 000;4 200\n"
        "Кредиторская задолженность;1 500;1 400\n"
        "Итого краткосрочные обязательства;5 500;5 600\n"
        "Итого долгосрочные обязательства;2 500;2 600\n"
        "ИТОГО ОБЯЗАТЕЛЬСТВА;8 000;8 200\n"
        "КАПИТАЛ\n"
        "Уставный капитал;100;100\n"
        "Нераспределенная прибыль;5 634;4 550\n"
        "ИТОГО КАПИТАЛ;5 734;4 650\n"
        "ИТОГО КАПИТАЛ И ОБЯЗАТЕЛЬСТВА;13 734;12 850\n"
        "ОТЧЕТ О ПРИБЫЛЯХ И УБЫТКАХ\n"
        "Выручка;5 000;4 800\n"
        "Себестоимость;(3 000);(2 900)\n"
        "Валовая прибыль;2 000;1 900\n"
        "Прибыль (убыток) до налогообложения;900;800\n"
        "Налог на прибыль;(180);(160)\n"
        "Чистая прибыль;720;640\n"
    ).encode("utf-8")

    result = ifrs.parse_report(content, "report.csv")

    assert result.scale == pytest.approx(1_000_000)
    assert result.currency == "RUB"
    assert result.file_format == "csv"
    values = _figures(result)
    assert values["total_assets"] == pytest.approx(13_734_000_000)
    assert values["total_liabilities"] == pytest.approx(8_000_000_000)
    assert values["total_equity"] == pytest.approx(5_734_000_000)
    assert values["revenue"] == pytest.approx(5_000_000_000)
    assert values["cost_of_sales"] == pytest.approx(-3_000_000_000)
    assert values["net_profit"] == pytest.approx(720_000_000)
    # Баланс сходится: предупреждений о расхождении нет.
    assert not any("расхождение" in warning.lower() for warning in result.warnings)


def test_scale_override_and_currency_detection():
    content = (
        "в тысячах долларов США\n"
        "Выручка;100\n"
        "Чистая прибыль;10\n"
        "Итого активы;500\n"
        "Итого обязательства;300\n"
        "Итого капитал;200\n"
    ).encode("utf-8")

    auto = ifrs.parse_report(content, "report.csv")
    assert auto.scale == pytest.approx(1_000)
    assert auto.currency == "USD"

    manual = ifrs.parse_report(content, "report.csv", scale=1)
    assert _figures(manual)["revenue"] == pytest.approx(100)


def test_balance_mismatch_adds_warning():
    content = (
        "Итого активы;1 000\n"
        "Итого обязательства;600\n"
        "Итого капитал;300\n"
    ).encode("utf-8")

    result = ifrs.parse_report(content, "report.csv")
    assert any("расхождение" in warning.lower() for warning in result.warnings)


def test_wrapped_label_in_pdf_rows_is_glued():
    pages = [
        [
            ["Отчет о финансовом положении"],
            ["АКТИВЫ"],
            ["Денежные средства и"],
            ["эквиваленты", "1 234"],
            ["ИТОГО АКТИВЫ", "1 234"],
        ]
    ]

    figures, _, _ = ifrs._scan_rows(pages, 1.0)
    values = {figure.metric: figure.value for figure in figures}
    assert values["cash_and_equivalents"] == pytest.approx(1234)


def test_note_column_before_value_is_ignored():
    pages = [
        [
            ["Выручка", "4", "5 000", "4 800"],
            ["Себестоимость", "5", "(3 000)", "(2 900)"],
            ["Валовая прибыль", "2 000", "1 900"],
        ]
    ]

    figures, _, _ = ifrs._scan_rows(pages, 1.0)
    values = {figure.metric: figure.value for figure in figures}
    assert values["revenue"] == pytest.approx(5000)
    assert values["cost_of_sales"] == pytest.approx(-3000)
    # Значение 2 000 — не год и не номер пояснения, его нельзя отбрасывать.
    assert values["gross_profit"] == pytest.approx(2000)


def test_xlsx_report_is_parsed():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "МСФО"
    rows = [
        ["Показатель", "2025", "2024"],
        ["Выручка", 5000, 4800],
        ["Себестоимость", -3000, -2900],
        ["Чистая прибыль", 720, 640],
        ["Итого активы", 13734, 12850],
        ["Итого обязательства", 8000, 8200],
        ["Итого капитал", 5734, 4650],
    ]
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)

    result = ifrs.parse_report(buffer.getvalue(), "report.xlsx")
    values = _figures(result)
    assert values["revenue"] == pytest.approx(5000)
    assert values["net_profit"] == pytest.approx(720)
    assert result.file_format == "xlsx"


def test_derived_debt_net_debt_and_free_cash_flow():
    values = {
        "loans_and_borrowings": 1000.0,
        "bonds_payable": 500.0,
        "cash_and_equivalents": 200.0,
        "operating_cash_flow": 300.0,
        "capex": 100.0,
    }

    derived = {figure.metric: figure.value for figure in ifrs.derived_figures(values)}

    assert derived["total_debt"] == pytest.approx(1500)
    assert derived["net_debt"] == pytest.approx(1300)
    assert derived["free_cash_flow"] == pytest.approx(200)


def test_derived_debt_prefers_specific_maturities():
    values = {
        "loans_and_borrowings": 9_999.0,
        "long_term_debt": 700.0,
        "short_term_debt": 300.0,
        "bonds_payable": 500.0,
    }

    derived = {figure.metric: figure.value for figure in ifrs.derived_figures(values)}

    # Общая строка «кредиты и займы» не суммируется с разбивкой по срокам.
    assert derived["total_debt"] == pytest.approx(1500)


def test_period_bounds():
    assert ifrs.period_bounds(2025, "YEAR") == (date(2025, 1, 1), date(2025, 12, 31))
    assert ifrs.period_bounds(2025, "9M") == (date(2025, 1, 1), date(2025, 9, 30))
    with pytest.raises(ifrs.IfrsParseError):
        ifrs.period_bounds(2025, "MONTH")


def test_unsupported_format_is_rejected():
    with pytest.raises(ifrs.IfrsParseError):
        ifrs.parse_report(b"data", "report.doc")


def test_issuer_output_lists_linked_assets():
    from types import SimpleNamespace

    from app.api.ifrs_api import _issuer_out

    issuer = SimpleNamespace(
        id=1,
        name="ПАО Сбербанк",
        inn="7707083893",
        note=None,
        assets=[
            SimpleNamespace(
                id=7,
                secid="SBER",
                name="Сбербанк",
                short_name="Сбербанк",
                asset_class="SHARE",
            ),
            SimpleNamespace(
                id=9,
                secid="RU000A10C5K9",
                name="Селигдар 001P-05",
                short_name="Селигдар5P",
                asset_class="BOND",
            ),
        ],
    )

    out = _issuer_out(issuer, 2)

    assert out.reports_count == 2
    assert [asset.secid for asset in out.assets] == ["RU000A10C5K9", "SBER"]
