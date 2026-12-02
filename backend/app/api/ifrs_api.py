"""Отчётность эмитентов по МСФО: загрузка файлов и распознанные показатели."""
from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import DB, not_found
from app.config import settings
from app.models import Asset, IfrsFigure, IfrsIssuer, IfrsReport
from app.schemas import (
    IfrsAssetLink,
    IfrsAssetRef,
    IfrsFigureOut,
    IfrsFigureUpdate,
    IfrsIssuerCreate,
    IfrsIssuerOut,
    IfrsIssuerUpdate,
    IfrsMetricOut,
    IfrsReportDetail,
    IfrsReportOut,
    IfrsSeriesPoint,
)
from app.services import ifrs
from app.services.market_data import get_or_create_asset
from app.services.moex import MoexISS

log = logging.getLogger(__name__)

router = APIRouter(prefix="/ifrs", tags=["Отчётность МСФО"])

SECTION_ORDER = {code: index for index, (code, _) in enumerate(ifrs.SECTIONS)}


def _upload_dir() -> Path:
    path = Path(settings.ifrs_upload_dir)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def _issuer_out(issuer: IfrsIssuer, reports_count: int = 0) -> IfrsIssuerOut:
    assets = sorted(
        (
            IfrsAssetRef(
                id=asset.id,
                secid=asset.secid,
                name=asset.short_name or asset.name,
                short_name=asset.short_name,
                asset_class=asset.asset_class,
            )
            for asset in issuer.assets
        ),
        key=lambda item: (item.asset_class, item.secid),
    )
    return IfrsIssuerOut(
        id=issuer.id,
        name=issuer.name,
        inn=issuer.inn,
        note=issuer.note,
        reports_count=reports_count,
        assets=assets,
    )


def _report_out(report: IfrsReport, issuer_name: str) -> IfrsReportOut:
    return IfrsReportOut(
        id=report.id,
        issuer_id=report.issuer_id,
        issuer_name=issuer_name,
        fiscal_year=report.fiscal_year,
        period_type=report.period_type,
        period_start=report.period_start,
        period_end=report.period_end,
        currency=report.currency,
        scale=float(report.scale),
        filename=report.filename,
        file_format=report.file_format,
        size_bytes=report.size_bytes,
        status=report.status,
        warnings=list(report.warnings or []),
        figures_count=report.figures_count,
        note=report.note,
        created_at=report.created_at,
    )


def _report_status(warnings: list[str]) -> str:
    """«Частично» — только если есть проблемы с самими значениями."""
    critical = any(
        "расхождение" in warning.lower() or "мало показателей" in warning.lower()
        for warning in warnings
    )
    return "PARTIAL" if critical else "PARSED"


def _figure_out(figure: IfrsFigure) -> IfrsFigureOut:
    return IfrsFigureOut(
        id=figure.id,
        metric=figure.metric,
        section=figure.section,
        title=ifrs.METRIC_TITLES.get(figure.metric, figure.metric),
        value=float(figure.value),
        raw_value=figure.raw_value,
        raw_label=figure.raw_label,
    )


def _detail(report: IfrsReport, issuer_name: str) -> IfrsReportDetail:
    figures = sorted(
        (_figure_out(figure) for figure in report.figures),
        key=lambda item: (SECTION_ORDER.get(item.section, 99), item.title),
    )
    values = {figure.metric: figure.value for figure in figures}
    for derived in ifrs.derived_figures(values):
        figures.append(
            IfrsFigureOut(
                id=None,
                metric=derived.metric,
                section=derived.section,
                title=derived.title,
                value=derived.value,
                raw_label=derived.raw_label,
                is_derived=True,
            )
        )
    figures.sort(key=lambda item: (SECTION_ORDER.get(item.section, 99), item.title))
    base = _report_out(report, issuer_name)
    return IfrsReportDetail(**base.model_dump(), figures=figures)


# ------------------------------------------------------------------ эмитенты


async def _load_issuer(db: DB, issuer_id: int) -> IfrsIssuer | None:
    return await db.scalar(
        select(IfrsIssuer)
        .where(IfrsIssuer.id == issuer_id)
        .options(selectinload(IfrsIssuer.assets))
    )


async def _issuer_payload(db: DB, issuer_id: int) -> IfrsIssuerOut:
    issuer = await _load_issuer(db, issuer_id)
    if issuer is None:
        raise not_found("Эмитент")
    reports_count = await db.scalar(
        select(func.count(IfrsReport.id)).where(IfrsReport.issuer_id == issuer_id)
    )
    return _issuer_out(issuer, reports_count or 0)


async def _link_secids(db: DB, issuer_id: int, secids: list[str]) -> None:
    """Привязывает бумаги к эмитенту; неизвестные заводятся по данным ISS."""
    codes = list(dict.fromkeys(code.strip().upper() for code in secids if code.strip()))
    if not codes:
        return
    async with MoexISS() as iss:
        for code in codes:
            asset = await get_or_create_asset(db, code, iss)
            if asset is not None:
                asset.issuer_id = issuer_id


@router.get("/issuers", response_model=list[IfrsIssuerOut], summary="Эмитенты с отчётностью")
async def list_issuers(db: DB):
    issuers = (
        await db.scalars(
            select(IfrsIssuer)
            .options(selectinload(IfrsIssuer.assets))
            .order_by(IfrsIssuer.name)
        )
    ).all()
    counts = dict(
        (
            await db.execute(
                select(IfrsReport.issuer_id, func.count(IfrsReport.id)).group_by(
                    IfrsReport.issuer_id
                )
            )
        ).all()
    )
    return [_issuer_out(issuer, counts.get(issuer.id, 0)) for issuer in issuers]


@router.post("/issuers", response_model=IfrsIssuerOut, summary="Добавить эмитента")
async def create_issuer(payload: IfrsIssuerCreate, db: DB):
    """Создаёт эмитента и сразу привязывает выбранные акции и облигации.

    Повторное добавление с тем же названием не падает: к существующему
    эмитенту просто добавляются новые бумаги.
    """
    name = payload.name.strip()
    issuer = await db.scalar(
        select(IfrsIssuer).where(func.lower(IfrsIssuer.name) == name.lower())
    )
    if issuer is None:
        issuer = IfrsIssuer(name=name, inn=payload.inn, note=payload.note)
        db.add(issuer)
        await db.flush()
    else:
        if payload.inn and not issuer.inn:
            issuer.inn = payload.inn
        if payload.note and not issuer.note:
            issuer.note = payload.note

    if payload.secids:
        await _link_secids(db, issuer.id, payload.secids)
    await db.commit()
    return await _issuer_payload(db, issuer.id)


@router.patch("/issuers/{issuer_id}", response_model=IfrsIssuerOut, summary="Изменить эмитента")
async def update_issuer(issuer_id: int, payload: IfrsIssuerUpdate, db: DB):
    issuer = await db.get(IfrsIssuer, issuer_id)
    if issuer is None:
        raise not_found("Эмитент")
    data = payload.model_dump(exclude_unset=True)
    if data.get("name") is not None:
        name = data["name"].strip()
        clash = await db.scalar(
            select(IfrsIssuer).where(
                func.lower(IfrsIssuer.name) == name.lower(), IfrsIssuer.id != issuer_id
            )
        )
        if clash is not None:
            raise HTTPException(409, "Эмитент с таким названием уже есть")
        data["name"] = name
    for key, value in data.items():
        setattr(issuer, key, value)
    await db.commit()
    return await _issuer_payload(db, issuer_id)


@router.post(
    "/issuers/{issuer_id}/assets",
    response_model=IfrsIssuerOut,
    summary="Привязать бумагу к эмитенту",
)
async def link_issuer_asset(issuer_id: int, payload: IfrsAssetLink, db: DB):
    issuer = await db.get(IfrsIssuer, issuer_id)
    if issuer is None:
        raise not_found("Эмитент")
    await _link_secids(db, issuer_id, [payload.secid])
    await db.commit()
    return await _issuer_payload(db, issuer_id)


@router.delete(
    "/issuers/{issuer_id}/assets/{asset_id}",
    response_model=IfrsIssuerOut,
    summary="Отвязать бумагу от эмитента",
)
async def unlink_issuer_asset(issuer_id: int, asset_id: int, db: DB):
    asset = await db.get(Asset, asset_id)
    if asset is None or asset.issuer_id != issuer_id:
        raise not_found("Бумага у этого эмитента")
    asset.issuer_id = None
    await db.commit()
    return await _issuer_payload(db, issuer_id)


# ------------------------------------------------------------------- отчёты


@router.get("/metrics", response_model=list[IfrsMetricOut], summary="Справочник показателей")
async def list_metrics():
    return [
        IfrsMetricOut(
            code=spec.code,
            section=spec.section,
            section_title=ifrs.SECTION_TITLES.get(spec.section, spec.section),
            title=spec.title,
        )
        for spec in (*ifrs.METRICS, *ifrs.DERIVED_METRICS)
    ]


@router.get("/reports", response_model=list[IfrsReportOut], summary="Загруженные отчёты")
async def list_reports(db: DB, issuer_id: int | None = None):
    stmt = (
        select(IfrsReport, IfrsIssuer.name)
        .join(IfrsIssuer, IfrsIssuer.id == IfrsReport.issuer_id)
        .order_by(IfrsReport.fiscal_year.desc(), IfrsReport.period_type)
    )
    if issuer_id is not None:
        stmt = stmt.where(IfrsReport.issuer_id == issuer_id)
    rows = (await db.execute(stmt)).all()
    return [_report_out(report, name) for report, name in rows]


@router.get("/reports/{report_id}", response_model=IfrsReportDetail, summary="Отчёт с показателями")
async def get_report(report_id: int, db: DB):
    report = await db.scalar(
        select(IfrsReport)
        .where(IfrsReport.id == report_id)
        .options(selectinload(IfrsReport.issuer), selectinload(IfrsReport.figures))
    )
    if report is None:
        raise not_found("Отчёт")
    return _detail(report, report.issuer.name)


@router.get("/reports/{report_id}/file", summary="Скачать исходный файл")
async def download_report(report_id: int, db: DB):
    report = await db.get(IfrsReport, report_id)
    if report is None:
        raise not_found("Отчёт")
    if not report.stored_name:
        raise HTTPException(404, "Исходный файл не сохранён")
    path = _upload_dir() / report.stored_name
    if not path.exists():
        raise HTTPException(404, "Исходный файл не найден на диске")
    return FileResponse(path, filename=report.filename)


@router.post("/reports", response_model=IfrsReportDetail, status_code=201, summary="Загрузить отчёт")
async def upload_report(
    db: DB,
    file: UploadFile = File(...),
    issuer_id: int = Form(...),
    fiscal_year: int = Form(..., ge=2000, le=2100),
    period_type: str = Form("YEAR"),
    currency: str | None = Form(None),
    scale: float | None = Form(None),
    note: str | None = Form(None),
):
    issuer = await db.get(IfrsIssuer, issuer_id)
    if issuer is None:
        raise not_found("Эмитент")
    if period_type not in ifrs.PERIODS:
        raise HTTPException(422, f"Неизвестный период: {period_type}")

    filename = (file.filename or "report").strip()[:256]
    content = await file.read()
    if not content:
        raise HTTPException(422, "Файл пустой")
    if len(content) > ifrs.MAX_FILE_BYTES:
        raise HTTPException(422, "Файл больше 30 МБ")

    existing = await db.scalar(
        select(IfrsReport).where(
            IfrsReport.issuer_id == issuer_id,
            IfrsReport.fiscal_year == fiscal_year,
            IfrsReport.period_type == period_type,
        )
    )
    if existing is not None:
        raise HTTPException(
            409,
            "Отчёт этого эмитента за выбранный период уже загружен. "
            "Удалите старый отчёт, чтобы заменить его.",
        )

    try:
        result = await asyncio.to_thread(ifrs.parse_report, content, filename, scale=scale)
    except ifrs.IfrsParseError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — не ломаем страницу из-за одного файла
        log.exception("МСФО: не удалось разобрать %s", filename)
        raise HTTPException(422, f"Не удалось разобрать файл: {exc}") from exc

    period_start, period_end = ifrs.period_bounds(fiscal_year, period_type)
    stored_name = f"{uuid.uuid4().hex}{Path(filename).suffix.lower()}"
    path = _upload_dir() / stored_name
    path.write_bytes(content)

    report = IfrsReport(
        issuer_id=issuer_id,
        fiscal_year=fiscal_year,
        period_type=period_type,
        period_start=period_start,
        period_end=period_end,
        currency=(currency or result.currency).upper(),
        scale=result.scale,
        filename=filename,
        stored_name=stored_name,
        file_format=result.file_format,
        size_bytes=len(content),
        status=_report_status(result.warnings),
        warnings=result.warnings or None,
        figures_count=len(result.figures),
        note=note,
    )
    db.add(report)
    try:
        await db.flush()
        for figure in result.figures:
            db.add(
                IfrsFigure(
                    report_id=report.id,
                    metric=figure.metric,
                    section=figure.section,
                    value=figure.value,
                    raw_value=figure.raw_value[:64],
                    raw_label=figure.raw_label[:512],
                )
            )
        await db.commit()
    except Exception:
        await db.rollback()
        path.unlink(missing_ok=True)
        raise

    loaded = await db.scalar(
        select(IfrsReport)
        .where(IfrsReport.id == report.id)
        .options(selectinload(IfrsReport.issuer), selectinload(IfrsReport.figures))
    )
    assert loaded is not None
    return _detail(loaded, loaded.issuer.name)


@router.delete("/reports/{report_id}", status_code=204, summary="Удалить отчёт")
async def delete_report(report_id: int, db: DB):
    report = await db.get(IfrsReport, report_id)
    if report is None:
        raise not_found("Отчёт")
    stored_name = report.stored_name
    await db.delete(report)
    await db.commit()
    if stored_name:
        (_upload_dir() / stored_name).unlink(missing_ok=True)


@router.patch(
    "/reports/{report_id}/figures/{figure_id}",
    response_model=IfrsFigureOut,
    summary="Исправить значение показателя",
)
async def update_figure(report_id: int, figure_id: int, payload: IfrsFigureUpdate, db: DB):
    figure = await db.get(IfrsFigure, figure_id)
    if figure is None or figure.report_id != report_id:
        raise not_found("Показатель")
    figure.value = payload.value
    await db.commit()
    await db.refresh(figure)
    return _figure_out(figure)


# ------------------------------------------------------------------ динамика


@router.get("/series", response_model=list[IfrsSeriesPoint], summary="Динамика показателя")
async def metric_series(db: DB, issuer_id: int, metric: str):
    rows = (
        await db.execute(
            select(IfrsReport, IfrsFigure.value)
            .join(IfrsFigure, IfrsFigure.report_id == IfrsReport.id)
            .where(IfrsReport.issuer_id == issuer_id, IfrsFigure.metric == metric)
            .order_by(IfrsReport.fiscal_year, IfrsReport.period_end)
        )
    ).all()
    return [
        IfrsSeriesPoint(
            report_id=report.id,
            fiscal_year=report.fiscal_year,
            period_type=report.period_type,
            period_end=report.period_end,
            value=float(value),
        )
        for report, value in rows
    ]
