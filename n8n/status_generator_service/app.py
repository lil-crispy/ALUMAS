from __future__ import annotations

from collections import defaultdict
import datetime as dt
import json
import os
import sys
import uuid
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from flask import Flask, jsonify, request, send_from_directory
import mysql.connector
from PIL import Image, ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


REPO_ROOT = Path(os.environ.get("ALUMAS_REPO_ROOT", "/workspace/alumas")).resolve()
RUNTIME_ROOT = Path(os.environ.get("STATUS_RUNTIME_DIR", "/data/alumas_runtime/statuses")).resolve()
PUBLIC_BASE_URL = os.environ.get("STATUS_GENERATOR_PUBLIC_BASE_URL", "http://status_generator:8000/generated").rstrip("/")
INTERNAL_BASE_URL = os.environ.get("STATUS_GENERATOR_INTERNAL_BASE_URL", "http://status_generator:8000/generated").rstrip("/")
DEFAULT_COUNT = int(os.environ.get("STATUS_GENERATOR_DEFAULT_COUNT", "15"))
DEFAULT_ORDER = os.environ.get("STATUS_GENERATOR_DEFAULT_ORDER", "aleatorio")
DEFAULT_IMAGE_FOLDER = os.environ.get("PRODUCT_IMAGES_FOLDER", "").strip()
DEFAULT_IMAGE_URL = os.environ.get("PRODUCT_IMAGES_URL", "").strip()
DEFAULT_LOGO_PATH = os.environ.get("STATUS_GENERATOR_LOGO_PATH", str(REPO_ROOT / "img" / "LOGO3.png")).strip()
DEFAULT_RETENTION_DAYS = int(os.environ.get("STATUS_RETENTION_DAYS", "5"))
BOGOTA_TZ = ZoneInfo("America/Bogota")
DEBUG_ENV_PATH = REPO_ROOT / ".dbg" / "damaged-statuses-8am.env"
REPORT_POINTS = ("ferreteria", "bodega")
REPORT_RECIPIENTS = ["3232818874", "3028379185", "3015827791"]
POINT_LABELS = {
    "ferreteria": "Ferreteria",
    "bodega": "Bodega",
}
PAYMENT_TOTAL_KEYS = ("efectivo", "qr", "tarjeta")
MONEY_QUANT = Decimal("0.01")
MONTH_LABELS = {
    1: "ENE",
    2: "FEB",
    3: "MAR",
    4: "ABR",
    5: "MAY",
    6: "JUN",
    7: "JUL",
    8: "AGO",
    9: "SEP",
    10: "OCT",
    11: "NOV",
    12: "DIC",
}

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import generar_estados_v3 as generator  # noqa: E402


app = Flask(__name__)


def _debug_config() -> tuple[str, str]:
    url = "http://127.0.0.1:7777/event"
    session = "damaged-statuses-8am"
    try:
        content = DEBUG_ENV_PATH.read_text(encoding="utf-8")
        for line in content.splitlines():
            if line.startswith("DEBUG_SERVER_URL="):
                url = line.split("=", 1)[1].strip() or url
            elif line.startswith("DEBUG_SESSION_ID="):
                session = line.split("=", 1)[1].strip() or session
    except Exception:
        pass
    return url, session


def _report_debug_event(hypothesis_id: str, location: str, msg: str, data: dict, trace_id: str | None = None) -> None:
    try:
        import urllib.request

        url, session = _debug_config()
        body = json.dumps(
            {
                "sessionId": session,
                "runId": "pre-fix",
                "hypothesisId": hypothesis_id,
                "location": location,
                "msg": msg,
                "data": data,
                "traceId": trace_id,
                "ts": int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000),
            }
        ).encode("utf-8")
        urllib.request.urlopen(
            urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}),
            timeout=2,
        ).read()
    except Exception:
        pass


def _safe_within(base: Path, target: Path) -> Path:
    resolved = target.resolve()
    if base.resolve() not in resolved.parents and resolved != base.resolve():
        raise ValueError("Ruta fuera del directorio permitido.")
    return resolved


def _cleanup_old_runs(base_dir: Path, retention_days: int) -> None:
    if retention_days <= 0 or not base_dir.exists():
        return
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=retention_days)
    for child in base_dir.iterdir():
        try:
            modified = dt.datetime.fromtimestamp(child.stat().st_mtime, tz=dt.timezone.utc)
            if modified < cutoff:
                if child.is_dir():
                    for nested in sorted(child.rglob("*"), reverse=True):
                        if nested.is_file():
                            nested.unlink(missing_ok=True)
                        elif nested.is_dir():
                            nested.rmdir()
                    child.rmdir()
                elif child.is_file():
                    child.unlink(missing_ok=True)
        except Exception:
            continue


def _resolve_output_dir(output_subdir: str | None) -> Path:
    now = dt.datetime.now()
    folder = now.strftime("%Y%m%d")
    run_id = output_subdir or f"{now.strftime('%H%M%S')}_{uuid.uuid4().hex[:8]}"
    output_dir = RUNTIME_ROOT / folder / run_id
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def _public_url_for(relative_path: Path) -> str:
    return f"{PUBLIC_BASE_URL}/{quote(relative_path.as_posix(), safe='/')}"


def _internal_url_for(relative_path: Path) -> str:
    return f"{INTERNAL_BASE_URL}/{quote(relative_path.as_posix(), safe='/')}"


def _build_delivery_image(original_path: Path, index: int) -> tuple[Path, str]:
    delivery_name = f"status_{index:02d}.jpg"
    delivery_path = original_path.with_name(delivery_name)
    with Image.open(original_path) as image:
        image.convert("RGB").save(delivery_path, "JPEG", quality=92, optimize=True)
    return delivery_path, delivery_name


def _to_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))


def _money(value: object) -> Decimal:
    return _to_decimal(value).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def _format_currency(value: object) -> str:
    return f"${float(_money(value)):,.2f}"


def _format_currency_compact(value: object) -> str:
    return f"${float(_money(value)):,.0f}"


def _normalize_payment_method(value: object) -> str | None:
    normalized = str(value or "").strip().upper()
    if normalized in {"EFECTIVO", "CASH", "10"}:
        return "efectivo"
    if normalized in {"QR", "42"}:
        return "qr"
    if normalized in {"TARJETA", "CARD", "48"}:
        return "tarjeta"
    return None


def _format_electronic_status(factura_electronica: object, electronic_status: object) -> str:
    if not bool(factura_electronica):
        return "NO APLICA"
    normalized = str(electronic_status or "").strip().lower()
    if normalized == "validated":
        return "VALIDADA"
    if normalized == "pending":
        return "PENDIENTE"
    return normalized.upper() if normalized else "SIN ESTADO"


def _document_type(row: dict) -> str:
    return "FACTURA ELECTRONICA" if bool(row.get("factura_electronica")) else "REMISION"


def _build_report_message(total_general: Decimal) -> str:
    return (
        "Adjunto reporte de ventas de HOY por punto de venta:\n"
        "- Ferreteria\n"
        "- Bodega\n"
        f"total vendido : {_format_currency(total_general)}"
    )


def _build_monthly_closure_message(reference_date: dt.date, monthly_total: Decimal) -> str:
    month_label = MONTH_LABELS.get(reference_date.month, reference_date.strftime("%m"))
    return (
        f"CIERRE DE MES ALUMAS - {month_label} {reference_date.year}\n"
        f"TOTAL VENDIDO: {_format_currency(monthly_total)}\n"
        "ADJUNTO COMPARATIVO DEL TOTAL VENDIDO DE LA EMPRESA POR MES."
    )


def _build_year_end_message(year_total: Decimal) -> str:
    return (
        f"FELICITACIONES EQUIPO ALUMAS ESTE AÑO VENDIMOS {_format_currency(year_total)}\n"
        "FELIZ AÑO"
    )


def _month_start(target_date: dt.date) -> dt.date:
    return target_date.replace(day=1)


def _last_day_of_month(target_date: dt.date) -> dt.date:
    if target_date.month == 12:
        return target_date.replace(day=31)
    return target_date.replace(month=target_date.month + 1, day=1) - dt.timedelta(days=1)


def _is_monthly_closure_date(target_date: dt.date) -> bool:
    last_day = _last_day_of_month(target_date).day
    if last_day >= 30:
        return target_date.day == 30
    return target_date.day == last_day


def _is_year_end_date(target_date: dt.date) -> bool:
    return target_date.month == 12 and target_date.day == 31


def _get_db_connection():
    cfg = generator._db_config()
    return mysql.connector.connect(
        host=cfg["host"],
        port=int(cfg["port"]),
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        use_pure=True,
        connection_timeout=15,
        charset="utf8mb4",
    )


def _normalize_phone(raw_phone) -> str | None:
    digits = "".join(ch for ch in str(raw_phone or "") if ch.isdigit()).lstrip("0")
    if len(digits) == 10 and digits.startswith("3"):
        return f"57{digits}"
    if len(digits) == 12 and digits.startswith("57") and digits[2] == "3":
        return digits
    return digits or None


def _query_registered_clients() -> list[dict]:
    conn = _get_db_connection()
    cursor = conn.cursor()
    clients: dict[str, dict] = {}
    try:
        cursor.execute("SHOW COLUMNS FROM clientes")
        columns = {str(row[0]) for row in cursor.fetchall()}
        has_flag = "enviar_mensaje_semanal" in columns
        has_message = "mensaje_semanal" in columns

        fields = ["nombre", "telefono"]
        conditions = ["TRIM(COALESCE(telefono, '')) <> ''"]
        if has_flag:
            fields.append("enviar_mensaje_semanal")
            conditions.append("COALESCE(enviar_mensaje_semanal, 1) = 1")
        if has_message:
            fields.append("mensaje_semanal")

        query = f"SELECT {', '.join(fields)} FROM clientes WHERE {' AND '.join(conditions)}"
        cursor.execute(query)
        for row in cursor.fetchall():
            clean_name = " ".join(str(row[0] or "").split())
            raw_phone = row[1]
            message = ""
            if has_message:
                message_index = 2 + (1 if has_flag else 0)
                message = str(row[message_index] or "").strip()
            for chunk in str(raw_phone or "").split("-"):
                normalized = _normalize_phone(chunk)
                if normalized and normalized not in clients:
                    clients[normalized] = {
                        "phone": normalized,
                        "name": clean_name,
                        "mensaje": message or None,
                    }
    finally:
        cursor.close()
        conn.close()
    return [clients[phone] for phone in sorted(clients)]


def _query_sales_rows(report_date: dt.date, point_sale: str) -> list[dict]:
    start_dt = dt.datetime.combine(report_date, dt.time.min)
    end_dt = dt.datetime.combine(report_date, dt.time.max.replace(microsecond=0))
    query = """
        SELECT
            v.id_consecutivo,
            v.fecha,
            v.total,
            UPPER(TRIM(COALESCE(v.tipo_pago, ''))) AS tipo_pago,
            UPPER(TRIM(COALESCE(v.forma_pago, ''))) AS forma_pago,
            LOWER(TRIM(COALESCE(v.punto_venta, 'ferreteria'))) AS punto_venta,
            COALESCE(c.nombre, 'Cliente General') AS cliente_nombre,
            COALESCE(u.nombre, CONCAT('Usuario ', v.usuario_id)) AS vendedor_nombre,
            COALESCE(v.factura_electronica, 0) AS factura_electronica,
            COALESCE(v.electronic_status, '') AS electronic_status,
            COALESCE(v.factus_number, '') AS factus_number,
            COALESCE(ab.total_abonos, 0) AS total_abonos
        FROM ventas v
        LEFT JOIN clientes c
            ON c.id_cliente = v.cliente_id
        LEFT JOIN usuarios u
            ON u.id_usuario = v.usuario_id
        LEFT JOIN (
            SELECT id_consecutivo, SUM(monto_abono) AS total_abonos
            FROM cartera
            GROUP BY id_consecutivo
        ) ab
            ON ab.id_consecutivo = v.id_consecutivo
        WHERE v.fecha >= %s
          AND v.fecha <= %s
          AND LOWER(TRIM(COALESCE(v.punto_venta, 'ferreteria'))) = %s
          AND (
              UPPER(TRIM(COALESCE(v.tipo_pago, ''))) = 'CONTADO'
              OR (
                  UPPER(TRIM(COALESCE(v.tipo_pago, ''))) = 'CREDITO'
                  AND COALESCE(ab.total_abonos, 0) >= COALESCE(v.total, 0)
              )
          )
        ORDER BY v.id_consecutivo DESC
    """
    conn = _get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            query,
            (
                start_dt.strftime("%Y-%m-%d %H:%M:%S"),
                end_dt.strftime("%Y-%m-%d %H:%M:%S"),
                point_sale,
            ),
        )
        return cursor.fetchall()
    finally:
        cursor.close()
        conn.close()


def _query_sales_rows_between(start_dt: dt.datetime, end_dt: dt.datetime) -> list[dict]:
    query = """
        SELECT
            v.id_consecutivo,
            v.fecha,
            v.total,
            LOWER(TRIM(COALESCE(v.punto_venta, 'ferreteria'))) AS punto_venta
        FROM ventas v
        LEFT JOIN (
            SELECT id_consecutivo, SUM(monto_abono) AS total_abonos
            FROM cartera
            GROUP BY id_consecutivo
        ) ab
            ON ab.id_consecutivo = v.id_consecutivo
        WHERE v.fecha >= %s
          AND v.fecha <= %s
          AND (
              UPPER(TRIM(COALESCE(v.tipo_pago, ''))) = 'CONTADO'
              OR (
                  UPPER(TRIM(COALESCE(v.tipo_pago, ''))) = 'CREDITO'
                  AND COALESCE(ab.total_abonos, 0) >= COALESCE(v.total, 0)
              )
          )
        ORDER BY v.fecha ASC, v.id_consecutivo ASC
    """
    conn = _get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            query,
            (
                start_dt.strftime("%Y-%m-%d %H:%M:%S"),
                end_dt.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        return cursor.fetchall()
    finally:
        cursor.close()
        conn.close()


def _query_monthly_sales_summary_rows(reference_date: dt.date) -> list[dict]:
    query = """
        SELECT
            anio,
            mes,
            total
        FROM ventas_mes
        WHERE anio = %s
          AND mes <= %s
        ORDER BY mes ASC
    """
    conn = _get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(query, (reference_date.year, reference_date.month))
        return cursor.fetchall()
    finally:
        cursor.close()
        conn.close()


def _query_live_monthly_totals_between(start_dt: dt.datetime, end_dt: dt.datetime) -> dict[str, Decimal]:
    query = """
        SELECT
            DATE_FORMAT(fecha, '%Y-%m') AS month_key,
            SUM(COALESCE(total, 0)) AS total
        FROM ventas
        WHERE fecha >= %s
          AND fecha <= %s
        GROUP BY DATE_FORMAT(fecha, '%Y-%m')
        ORDER BY month_key ASC
    """
    conn = _get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            query,
            (
                start_dt.strftime("%Y-%m-%d %H:%M:%S"),
                end_dt.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        return {
            str(row.get("month_key") or ""): _money(row.get("total"))
            for row in cursor.fetchall()
            if str(row.get("month_key") or "").strip()
        }
    finally:
        cursor.close()
        conn.close()


def _build_monthly_sales_summary(reference_date: dt.date) -> dict:
    summary_rows = _query_monthly_sales_summary_rows(reference_date)
    if summary_rows:
        summary_month_totals: dict[str, Decimal] = {}
        for row in summary_rows:
            year = int(row.get("anio") or 0)
            month = int(row.get("mes") or 0)
            if year <= 0 or month <= 0 or month > 12:
                continue
            month_key = f"{year}-{month:02d}"
            summary_month_totals[month_key] = _money(row.get("total"))

        live_month_totals = _query_live_monthly_totals_between(
            dt.datetime(reference_date.year, 1, 1, 0, 0, 0),
            dt.datetime.combine(reference_date, dt.time.max.replace(microsecond=0)),
        )
        ordered_months = []
        for month_number in range(1, reference_date.month + 1):
            month_key = f"{reference_date.year}-{month_number:02d}"
            ordered_months.append(
                {
                    "month_key": month_key,
                    "label": f"{MONTH_LABELS[month_number]} {reference_date.year}",
                    "total": _money(summary_month_totals.get(month_key, live_month_totals.get(month_key, Decimal("0")))),
                }
            )
    else:
        monthly_totals = _query_live_monthly_totals_between(
            dt.datetime(reference_date.year, 1, 1, 0, 0, 0),
            dt.datetime.combine(reference_date, dt.time.max.replace(microsecond=0)),
        )
        ordered_months = []
        for month_number in range(1, reference_date.month + 1):
            month_key = f"{reference_date.year}-{month_number:02d}"
            ordered_months.append(
                {
                    "month_key": month_key,
                    "label": f"{MONTH_LABELS[month_number]} {reference_date.year}",
                    "total": _money(monthly_totals.get(month_key, Decimal("0"))),
                }
            )

    current_month_key = f"{reference_date.year}-{reference_date.month:02d}"
    current_month = next((item for item in ordered_months if item["month_key"] == current_month_key), None)
    year_total = sum(
        (
            item["total"]
            for item in ordered_months
            if str(item["month_key"]).startswith(f"{reference_date.year}-")
        ),
        Decimal("0"),
    )
    return {
        "months": ordered_months,
        "current_month_key": current_month_key,
        "current_month_total": current_month["total"] if current_month else Decimal("0"),
        "year_total": _money(year_total),
    }


def _create_monthly_comparison_chart(file_path: Path, *, title: str, subtitle: str, months: list[dict]) -> None:
    width = 1400
    height = 900
    margin_left = 110
    margin_right = 60
    margin_top = 120
    margin_bottom = 140
    chart_width = width - margin_left - margin_right
    chart_height = height - margin_top - margin_bottom
    bar_gap = 24

    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    font = None

    draw.text((margin_left, 30), title, fill=(26, 32, 44), font=font)
    draw.text((margin_left, 62), subtitle, fill=(92, 107, 128), font=font)

    max_total = max((item["total"] for item in months), default=Decimal("0"))
    safe_max = max(max_total, Decimal("1"))

    draw.line((margin_left, margin_top, margin_left, margin_top + chart_height), fill=(120, 130, 145), width=3)
    draw.line((margin_left, margin_top + chart_height, margin_left + chart_width, margin_top + chart_height), fill=(120, 130, 145), width=3)

    if months:
        bar_width = max(30, int((chart_width - bar_gap * (len(months) - 1)) / len(months)))
    else:
        bar_width = 60

    for index, month in enumerate(months):
        x0 = margin_left + index * (bar_width + bar_gap)
        x1 = x0 + bar_width
        bar_height = int((float(month["total"]) / float(safe_max)) * (chart_height - 40)) if safe_max > 0 else 0
        y0 = margin_top + chart_height - bar_height
        y1 = margin_top + chart_height
        draw.rectangle((x0, y0, x1, y1), fill=(47, 128, 237), outline=(31, 93, 182))
        value_text = _format_currency_compact(month["total"])
        label_text = month["label"]
        draw.text((x0, y0 - 22), value_text, fill=(26, 32, 44), font=font)
        draw.text((x0 + 6, y1 + 18), label_text, fill=(26, 32, 44), font=font)

    image.save(file_path, "PNG")


def _build_closure_chart_asset(reference_date: dt.date, *, summary: dict, output_dir: Path, kind: str) -> dict:
    file_name = f"{kind}_ventas_{reference_date.strftime('%Y%m%d')}.png"
    chart_path = output_dir / file_name
    title = "Comparativo de ventas por mes"
    subtitle = f"Ano {reference_date.year} - acumulado hasta {reference_date.strftime('%d/%m/%Y')}"
    _create_monthly_comparison_chart(chart_path, title=title, subtitle=subtitle, months=summary["months"])
    relative_path = chart_path.resolve().relative_to(RUNTIME_ROOT)
    return {
        "file_name": file_name,
        "file_path": str(chart_path),
        "relative_path": relative_path.as_posix(),
        "public_url": _public_url_for(relative_path),
        "internal_url": _internal_url_for(relative_path),
    }


def _query_abono_breakdown(sale_ids: list[int]) -> dict[int, dict[str, Decimal]]:
    if not sale_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(sale_ids))
    query = f"""
        SELECT
            id_consecutivo,
            UPPER(TRIM(COALESCE(metodo_pago, ''))) AS metodo_pago,
            SUM(monto_abono) AS total_abonos
        FROM cartera
        WHERE id_consecutivo IN ({placeholders})
        GROUP BY id_consecutivo, UPPER(TRIM(COALESCE(metodo_pago, '')))
    """
    breakdown: dict[int, dict[str, Decimal]] = defaultdict(dict)
    conn = _get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(query, tuple(sale_ids))
        for row in cursor.fetchall():
            sale_id = int(row["id_consecutivo"])
            method_key = _normalize_payment_method(row.get("metodo_pago"))
            if not method_key:
                continue
            breakdown[sale_id][method_key] = _money(row.get("total_abonos"))
    finally:
        cursor.close()
        conn.close()
    return dict(breakdown)


def _query_payment_details_breakdown(sale_ids: list[int]) -> dict[int, dict[str, Decimal]]:
    if not sale_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(sale_ids))
    query = f"""
        SELECT
            venta_id,
            UPPER(TRIM(COALESCE(payment_method_code, ''))) AS payment_method_code,
            SUM(amount) AS total_amount
        FROM ventas_payment_details
        WHERE venta_id IN ({placeholders})
        GROUP BY venta_id, UPPER(TRIM(COALESCE(payment_method_code, '')))
    """
    breakdown: dict[int, dict[str, Decimal]] = defaultdict(dict)
    conn = _get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(query, tuple(sale_ids))
        for row in cursor.fetchall():
            sale_id = int(row["venta_id"])
            method_key = _normalize_payment_method(row.get("payment_method_code"))
            if not method_key:
                continue
            breakdown[sale_id][method_key] = _money(row.get("total_amount"))
    finally:
        cursor.close()
        conn.close()
    return dict(breakdown)


def _build_payment_totals(records: list[dict]) -> dict[str, Decimal]:
    totals = {key: Decimal("0") for key in PAYMENT_TOTAL_KEYS}
    for record in records:
        total_sale = _money(record.get("total"))
        tipo_pago = str(record.get("tipo_pago") or "").upper()
        payment_details_breakdown = record.get("payment_details_breakdown") or {}
        if payment_details_breakdown:
            recognized_total = sum((_money(amount) for amount in payment_details_breakdown.values()), Decimal("0"))
            if recognized_total > 0:
                factor = min(Decimal("1"), total_sale / recognized_total) if total_sale > 0 else Decimal("1")
                for method, amount in payment_details_breakdown.items():
                    if method in totals:
                        totals[method] += _money(amount) * factor
                continue
        if tipo_pago == "CREDITO":
            breakdown = record.get("abono_breakdown") or {}
            recognized_total = sum((_money(amount) for amount in breakdown.values()), Decimal("0"))
            if recognized_total > 0:
                factor = min(Decimal("1"), total_sale / recognized_total)
                for method, amount in breakdown.items():
                    if method in totals:
                        totals[method] += _money(amount) * factor
                continue
        payment_key = _normalize_payment_method(record.get("forma_pago"))
        if payment_key in totals:
            totals[payment_key] += total_sale
    return {key: _money(value) for key, value in totals.items()}


def _create_pdf_report(file_path: Path, filtered_data: list[dict], generated_at: dt.datetime, point_sale: str) -> dict[str, Decimal | int]:
    doc = SimpleDocTemplate(str(file_path), pagesize=A4)
    story = []
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "CustomTitle",
        parent=styles["Heading1"],
        fontSize=18,
        spaceAfter=30,
        alignment=1,
    )

    story.append(Paragraph("REPORTE DE VENTAS", title_style))
    story.append(Paragraph(f"Generado el: {generated_at.strftime('%d/%m/%Y %H:%M')}", styles["Normal"]))
    story.append(Paragraph(f"Punto de venta: {POINT_LABELS.get(point_sale, point_sale.title())}", styles["Normal"]))
    story.append(Spacer(1, 20))

    total_ventas = sum((_money(record.get("total")) for record in filtered_data), Decimal("0"))
    num_facturas = len(filtered_data)
    promedio = (total_ventas / num_facturas) if num_facturas > 0 else Decimal("0")
    payment_totals = _build_payment_totals(filtered_data)

    resumen_data = [
        ["Metrica", "Valor"],
        ["Total de Ventas", _format_currency(total_ventas)],
        ["Numero de Facturas", str(num_facturas)],
        ["Promedio por Venta", _format_currency(promedio)],
        ["Total Ventas en Efectivo", _format_currency(payment_totals["efectivo"])],
        ["Total Ventas en QR", _format_currency(payment_totals["qr"])],
        ["Total Ventas en Tarjeta", _format_currency(payment_totals["tarjeta"])],
    ]

    resumen_table = Table(resumen_data)
    resumen_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.grey),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 14),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 12),
                ("BACKGROUND", (0, 1), (-1, -1), colors.beige),
                ("GRID", (0, 0), (-1, -1), 1, colors.black),
            ]
        )
    )

    story.append(Paragraph("Resumen Ejecutivo", styles["Heading2"]))
    story.append(resumen_table)
    story.append(Spacer(1, 20))
    story.append(Paragraph("Detalle de Ventas", styles["Heading2"]))

    table_data = [[
        "Documento",
        "Interno",
        "Tipo Doc.",
        "Fecha",
        "Cliente",
        "Vendedor",
        "Estado FE",
        "Total",
    ]]

    for record in filtered_data[:50]:
        fecha = record.get("fecha")
        fecha_str = fecha.strftime("%d/%m/%Y") if hasattr(fecha, "strftime") else str(fecha or "")
        table_data.append(
            [
                str(record.get("numero_visible") or record.get("id_consecutivo") or ""),
                str(record.get("id_consecutivo") or ""),
                str(record.get("tipo_documento") or "")[:16],
                fecha_str,
                str(record.get("cliente_nombre") or "")[:20],
                str(record.get("vendedor_nombre") or "")[:20],
                str(record.get("estado_electronico_label") or "")[:12],
                _format_currency_compact(record.get("total")),
            ]
        )

    data_table = Table(
        table_data,
        colWidths=[55, 45, 60, 55, 95, 90, 60, 65],
        repeatRows=1,
    )
    data_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.grey),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 10),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 12),
                ("BACKGROUND", (0, 1), (-1, -1), colors.beige),
                ("GRID", (0, 0), (-1, -1), 1, colors.black),
                ("FONTSIZE", (0, 1), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )

    story.append(data_table)

    if not filtered_data:
        story.append(Spacer(1, 10))
        story.append(Paragraph("Sin ventas registradas para este punto de venta en HOY.", styles["Normal"]))
    elif len(filtered_data) > 50:
        story.append(Spacer(1, 10))
        story.append(
            Paragraph(
                f"Nota: Se muestran los primeros 50 registros de {len(filtered_data)} totales.",
                styles["Normal"],
            )
        )

    doc.build(story)
    return {
        "total_ventas": _money(total_ventas),
        "num_facturas": num_facturas,
        "promedio": _money(promedio),
        "total_efectivo": payment_totals["efectivo"],
        "total_qr": payment_totals["qr"],
        "total_tarjeta": payment_totals["tarjeta"],
    }


def _build_sales_report_for_point(report_date: dt.date, point_sale: str, output_dir: Path, generated_at: dt.datetime) -> dict:
    rows = _query_sales_rows(report_date, point_sale)
    sale_ids = [int(row["id_consecutivo"]) for row in rows]
    abono_breakdown = _query_abono_breakdown(sale_ids)
    payment_details_breakdown = _query_payment_details_breakdown(sale_ids)
    records = []

    for row in rows:
        sale_id = int(row["id_consecutivo"])
        records.append(
            {
                **row,
                "numero_visible": row.get("factus_number") or row.get("id_consecutivo"),
                "tipo_documento": _document_type(row),
                "estado_electronico_label": _format_electronic_status(
                    row.get("factura_electronica"),
                    row.get("electronic_status"),
                ),
                "abono_breakdown": abono_breakdown.get(sale_id, {}),
                "payment_details_breakdown": payment_details_breakdown.get(sale_id, {}),
                "total": _money(row.get("total")),
                "total_abonos": _money(row.get("total_abonos")),
            }
        )

    filename = f"reporte_ventas_{point_sale}_{report_date.strftime('%Y%m%d')}.pdf"
    pdf_path = output_dir / filename
    summary = _create_pdf_report(pdf_path, records, generated_at, point_sale)
    relative_path = pdf_path.resolve().relative_to(RUNTIME_ROOT)
    return {
        "point_sale": point_sale,
        "label": POINT_LABELS.get(point_sale, point_sale.title()),
        "date": report_date.isoformat(),
        "file_name": filename,
        "file_path": str(pdf_path),
        "relative_path": relative_path.as_posix(),
        "public_url": _public_url_for(relative_path),
        "records_total": len(records),
        "summary": {
            "total_ventas": float(summary["total_ventas"]),
            "num_facturas": summary["num_facturas"],
            "promedio": float(summary["promedio"]),
            "total_efectivo": float(summary["total_efectivo"]),
            "total_qr": float(summary["total_qr"]),
            "total_tarjeta": float(summary["total_tarjeta"]),
        },
    }


@app.get("/health")
def health():
    logo_exists = Path(DEFAULT_LOGO_PATH).is_file()
    return jsonify(
        {
            "status": "ok",
            "repo_root": str(REPO_ROOT),
            "runtime_root": str(RUNTIME_ROOT),
            "default_count": DEFAULT_COUNT,
            "default_order": DEFAULT_ORDER,
            "default_image_url": DEFAULT_IMAGE_URL or generator._product_images_default_url(),
            "default_image_folder": DEFAULT_IMAGE_FOLDER or generator._product_images_default_folder(),
            "logo_exists": logo_exists,
            "logo_path": DEFAULT_LOGO_PATH,
        }
    )


@app.get("/clientes-telefonos")
def clientes_telefonos():
    try:
        clients = _query_registered_clients()
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error", "message": str(exc)}), 500
    phones = [client["phone"] for client in clients]
    return jsonify({"status": "ok", "count": len(phones), "phones": phones, "contacts": clients})


@app.post("/generate")
def generate():
    payload = request.get_json(silent=True) or {}
    count = int(payload.get("count") or DEFAULT_COUNT)
    order = str(payload.get("order") or DEFAULT_ORDER).strip()
    image_url = str(payload.get("image_url") or DEFAULT_IMAGE_URL or generator._product_images_default_url()).strip()
    image_folder = str(payload.get("image_folder") or DEFAULT_IMAGE_FOLDER or generator._product_images_default_folder()).strip()
    logo_path = str(payload.get("logo_path") or DEFAULT_LOGO_PATH).strip()
    promos = payload.get("promos")
    retention_days = int(payload.get("retention_days") or DEFAULT_RETENTION_DAYS)

    if count <= 0:
        return jsonify({"status": "error", "message": "count debe ser mayor que cero"}), 400

    _cleanup_old_runs(RUNTIME_ROOT, retention_days)
    output_dir = _resolve_output_dir(payload.get("output_subdir"))
    trace_id = output_dir.name

    try:
        result = generator.generar_estados_lote(
            cantidad=count,
            orden=order,
            salida_dir=str(output_dir),
            url_imagenes=image_url,
            logo_path=logo_path if Path(logo_path).is_file() else None,
            carpeta_imagenes=image_folder,
            promos=promos,
        )
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500

    enriched_files = []
    for item in result["generated_files"]:
        original_path = Path(item["file_path"]).resolve()
        relative_path = original_path.relative_to(RUNTIME_ROOT)
        delivery_path, delivery_name = _build_delivery_image(original_path, int(item.get("index") or len(enriched_files) + 1))
        delivery_relative_path = delivery_path.resolve().relative_to(RUNTIME_ROOT)
        with Image.open(original_path) as original_image:
            original_format = original_image.format
            original_mode = original_image.mode
            original_size = original_image.size
        with Image.open(delivery_path) as delivery_image:
            delivery_format = delivery_image.format
            delivery_mode = delivery_image.mode
            delivery_size = delivery_image.size
        # #region debug-point D:generated-delivery-file
        _report_debug_event(
            "D",
            "app.py:generate",
            "[DEBUG] Generated delivery image for status publication",
            {
                "index": int(item.get("index") or len(enriched_files) + 1),
                "original_file_name": item.get("file_name"),
                "original_relative_path": relative_path.as_posix(),
                "original_size_bytes": original_path.stat().st_size,
                "original_format": original_format,
                "original_mode": original_mode,
                "original_dimensions": list(original_size),
                "delivery_file_name": delivery_name,
                "delivery_relative_path": delivery_relative_path.as_posix(),
                "delivery_size_bytes": delivery_path.stat().st_size,
                "delivery_format": delivery_format,
                "delivery_mode": delivery_mode,
                "delivery_dimensions": list(delivery_size),
                "internal_url": _internal_url_for(delivery_relative_path),
                "public_url": _public_url_for(delivery_relative_path),
            },
            trace_id=trace_id,
        )
        # #endregion
        enriched_files.append(
            {
                **item,
                "original_file_name": item.get("file_name"),
                "original_relative_path": relative_path.as_posix(),
                "original_public_url": _public_url_for(relative_path),
                "relative_path": relative_path.as_posix(),
                "delivery_file_name": delivery_name,
                "delivery_relative_path": delivery_relative_path.as_posix(),
                "internal_url": _internal_url_for(delivery_relative_path),
                "public_url": _public_url_for(delivery_relative_path),
            }
        )

    metadata = {
        "status": "ok",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "count": result["count"],
        "order": result["order"],
        "output_dir": str(output_dir),
        "image_url": image_url,
        "image_folder": image_folder,
        "logo_path": logo_path if Path(logo_path).is_file() else None,
        "generated_files": enriched_files,
    }
    (output_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    (RUNTIME_ROOT / "latest.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    return jsonify(metadata)


@app.post("/generate-sales-reports")
def generate_sales_reports():
    payload = request.get_json(silent=True) or {}
    date_value = str(payload.get("date") or "").strip()
    retention_days = int(payload.get("retention_days") or DEFAULT_RETENTION_DAYS)
    requested_points = payload.get("points")
    if isinstance(requested_points, list) and requested_points:
        points = [str(point or "").strip().lower() for point in requested_points if str(point or "").strip()]
    else:
        points = list(REPORT_POINTS)
    points = [point for point in points if point in REPORT_POINTS]
    if not points:
        return jsonify({"status": "error", "message": "Debe especificar al menos un punto de venta valido."}), 400

    try:
        report_date = dt.datetime.strptime(date_value, "%Y-%m-%d").date() if date_value else dt.datetime.now(BOGOTA_TZ).date()
    except ValueError:
        return jsonify({"status": "error", "message": "La fecha debe estar en formato YYYY-MM-DD."}), 400

    _cleanup_old_runs(RUNTIME_ROOT, retention_days)
    output_dir = _resolve_output_dir(payload.get("output_subdir") or f"sales_reports_{report_date.strftime('%Y%m%d')}")
    generated_at = dt.datetime.now(BOGOTA_TZ)

    try:
        report_files = [_build_sales_report_for_point(report_date, point_sale, output_dir, generated_at) for point_sale in points]
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500

    total_general = sum((Decimal(str(report["summary"]["total_ventas"])) for report in report_files), Decimal("0"))
    metadata = {
        "status": "ok",
        "generated_at": generated_at.isoformat(),
        "report_date": report_date.isoformat(),
        "reports": report_files,
        "total_general": float(_money(total_general)),
        "message_text": _build_report_message(_money(total_general)),
        "recipients": REPORT_RECIPIENTS,
    }
    (output_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    (RUNTIME_ROOT / "latest_sales_reports.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    return jsonify(metadata)


@app.post("/generate-sales-closing-summary")
def generate_sales_closing_summary():
    payload = request.get_json(silent=True) or {}
    date_value = str(payload.get("date") or "").strip()
    execution_mode = str(payload.get("execution_mode") or "").strip() or "scheduled"
    retention_days = int(payload.get("retention_days") or DEFAULT_RETENTION_DAYS)
    force_monthly = bool(payload.get("force_monthly"))
    force_annual = bool(payload.get("force_annual"))

    try:
        reference_date = dt.datetime.strptime(date_value, "%Y-%m-%d").date() if date_value else dt.datetime.now(BOGOTA_TZ).date()
    except ValueError:
        return jsonify({"status": "error", "message": "La fecha debe estar en formato YYYY-MM-DD."}), 400

    monthly_due = force_monthly or _is_monthly_closure_date(reference_date)
    annual_due = force_annual or _is_year_end_date(reference_date)

    _cleanup_old_runs(RUNTIME_ROOT, retention_days)
    output_dir = _resolve_output_dir(payload.get("output_subdir") or f"sales_closing_{reference_date.strftime('%Y%m%d')}")
    generated_at = dt.datetime.now(BOGOTA_TZ)
    summary = _build_monthly_sales_summary(reference_date)

    deliveries: list[dict] = []
    monthly_payload = None
    annual_payload = None

    if monthly_due:
        monthly_chart = _build_closure_chart_asset(reference_date, summary=summary, output_dir=output_dir, kind="cierre_mensual")
        monthly_message = _build_monthly_closure_message(
            reference_date,
            summary["current_month_total"],
        )
        deliveries.extend(
            [
                {
                    "campaign": "monthly_closure",
                    "order": 1,
                    "type": "image",
                    "caption": "Comparativo de ventas por mes",
                    "media_url": monthly_chart["public_url"],
                    "file_name": monthly_chart["file_name"],
                    "mime_type": "image/png",
                },
                {
                    "campaign": "monthly_closure",
                    "order": 2,
                    "type": "text",
                    "text": monthly_message,
                },
            ]
        )
        monthly_payload = {
            "reference_date": reference_date.isoformat(),
            "total_general": float(_money(summary["current_month_total"])),
            "chart": monthly_chart,
            "message_text": monthly_message,
        }

    if annual_due:
        annual_chart = _build_closure_chart_asset(reference_date, summary=summary, output_dir=output_dir, kind="cierre_anual")
        annual_message = _build_year_end_message(summary["year_total"])
        deliveries.extend(
            [
                {
                    "campaign": "year_end",
                    "order": 1,
                    "type": "image",
                    "caption": "Comparativo anual de ventas por mes",
                    "media_url": annual_chart["public_url"],
                    "file_name": annual_chart["file_name"],
                    "mime_type": "image/png",
                },
                {
                    "campaign": "year_end",
                    "order": 2,
                    "type": "text",
                    "text": annual_message,
                },
            ]
        )
        annual_payload = {
            "reference_date": reference_date.isoformat(),
            "total_general": float(_money(summary["year_total"])),
            "chart": annual_chart,
            "message_text": annual_message,
        }

    months_payload = [
        {
            "month_key": item["month_key"],
            "label": item["label"],
            "total": float(_money(item["total"])),
        }
        for item in summary["months"]
    ]
    metadata = {
        "status": "ok",
        "generated_at": generated_at.isoformat(),
        "reference_date": reference_date.isoformat(),
        "execution_mode": execution_mode,
        "monthly_due": monthly_due,
        "annual_due": annual_due,
        "recipients": REPORT_RECIPIENTS,
        "deliveries": deliveries,
        "months": months_payload,
        "monthly_summary": monthly_payload,
        "annual_summary": annual_payload,
    }
    (output_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    (RUNTIME_ROOT / "latest_sales_closing_summary.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    return jsonify(metadata)


@app.get("/generated/<path:relative_path>")
def generated_file(relative_path: str):
    target = _safe_within(RUNTIME_ROOT, RUNTIME_ROOT / relative_path)
    return send_from_directory(target.parent, target.name)


if __name__ == "__main__":
    RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
    app.run(host="0.0.0.0", port=8000)
