"""Кредитные рейтинги эмитентов: разбор страниц и сопоставление."""
from datetime import date

from app.schemas import CreditRatingEntry, IssuerCreditRatings
from app.services import ratings as r


def test_normalize_name_strips_legal_forms_and_quotes():
    assert r.normalize_name('ПАО «Газпром»') == 'газпром'
    assert r.normalize_name('Газпром капитал') == 'газпром капитал'
    assert r.normalize_name('Банк ВТБ (ПАО)') == 'втб'
    assert r.normalize_name('Авангард-АГРО') == 'авангард-агро'
    assert r.normalize_name('АО «Тинькофф Банк»') == 'тинькофф'
    assert r.normalize_name(None) == ''


def test_match_by_ticker_handles_grouped_and_preferred_tickers():
    items = [
        {'slug': 'sberbank', 'name': 'Сбербанк', 'ticker': 'SBER+1'},
        {'slug': 'gazprom', 'name': 'Газпром', 'ticker': 'GAZP'},
    ]

    assert r.match_by_ticker(items, 'SBER')['slug'] == 'sberbank'
    assert r.match_by_ticker(items, 'SBERP')['slug'] == 'sberbank'
    assert r.match_by_ticker(items, 'GAZP')['slug'] == 'gazprom'
    assert r.match_by_ticker(items, 'VTBR') is None


def test_match_by_name_is_conservative():
    items = [
        {'slug': 'gazprom', 'name': 'Газпром', 'ticker': 'GAZP'},
        {'slug': 'gazprom-kapital', 'name': 'Газпром капитал', 'ticker': ''},
        {'slug': 'sberbank', 'name': 'Сбербанк', 'ticker': 'SBER+1'},
    ]

    assert r.match_by_name(items, 'ПАО «Газпром»')['slug'] == 'gazprom'
    assert r.match_by_name(items, 'Газпром капитал')['slug'] == 'gazprom-kapital'
    assert r.match_by_name(items, 'Газпром нефть') is None
    assert r.match_by_name(items, 'Банк') is None
    assert r.match_by_name(items, None) is None


def test_parse_issuer_index_extracts_cards():
    html = """
    <ul>
      <li data-kind="bond stock">
        <a href="/issuer/sberbank.html">
          <span class="i-n">Сбербанк</span>
          <span class="i-s">Банки</span>
          <span class="i-t">SBER+1</span>
          <span class="i-m">228 облигаций</span>
          <span class="i-r"><span class="cf-rt cf-rt--aaa">AAA</span></span>
        </a>
      </li>
    </ul>
    """

    items = r.parse_issuer_index(html)

    assert items == [
        {'slug': 'sberbank', 'name': 'Сбербанк', 'ticker': 'SBER+1'}
    ]


def test_parse_bond_page_finds_issuer():
    html = '<a href="/issuer/gazprom-kapital.html#rsbu">Газпром капитал</a>'

    assert r.parse_bond_issuer_slug(html) == 'gazprom-kapital'
    assert r.parse_bond_issuer_slug('<html>нет ссылки</html>') is None


def test_parse_issuer_page_reads_current_and_history():
    html = """
    <script type="application/json" id="ipData">
    {"history": [
      {"d": "2026-10-12", "ag": "НКР", "a": "affirmed", "r": "AAA", "p": null},
      {"d": "2026-08-18", "ag": "Эксперт РА", "a": "upgraded", "r": "AAA", "p": "AA+"}
    ]}
    </script>
    <div class="rt-ag">
      <i style="background:var(--c-teal)"></i><b>НКР</b>
      <span>стабильный</span><strong>AAA</strong><time>12.10.2026</time>
    </div>
    <script type="application/ld+json">{"taxID":"7707083893"}</script>
    """

    page = r.parse_issuer_page(html)

    assert page is not None
    assert page['inn'] == '7707083893'
    assert page['current'] == [
        {
            'agency': 'НКР',
            'rating': 'AAA',
            'outlook': 'стабильный',
            'date': date(2026, 10, 12),
        }
    ]
    assert page['history'][0]['action'] == 'Подтверждён'
    assert page['history'][1]['action'] == 'Повышен'
    assert page['history'][1]['previous'] == 'AA+'


def test_parse_issuer_page_falls_back_to_history_and_skips_withdrawn():
    html = """
    <script type="application/json" id="ipData">
    {"history": [
      {"d": "2026-10-12", "ag": "НКР", "a": "withdrawn", "r": "AAA", "p": null},
      {"d": "2026-08-18", "ag": "АКРА", "a": "affirmed", "r": "AA+", "p": null},
      {"d": "2025-01-01", "ag": "АКРА", "a": "assigned", "r": "AA", "p": null}
    ]}
    </script>
    """

    page = r.parse_issuer_page(html)

    assert page is not None
    assert page['current'] == [
        {
            'agency': 'АКРА',
            'rating': 'AA+',
            'outlook': None,
            'date': date(2026, 8, 18),
        }
    ]


def test_parse_issuer_page_returns_none_without_ratings():
    assert r.parse_issuer_page('<html><body>нет данных</body></html>') is None


def test_schema_keeps_date_field():
    """Поле ``date`` перекрывает тип ``date``, поэтому проверяем сериализацию."""
    payload = IssuerCreditRatings(
        issuer='Сбербанк',
        current=[
            CreditRatingEntry(
                agency='АКРА',
                rating='AAA',
                outlook='стабильный',
                date=date(2026, 5, 19),
            )
        ],
        history=[],
    ).model_dump(mode='json')

    assert payload['current'][0]['date'] == '2026-05-19'
    assert payload['current'][0]['agency'] == 'АКРА'
