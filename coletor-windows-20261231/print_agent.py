"""Print queue for the store's dedicated WhatsApp session."""
import asyncio
import base64
import csv
import gzip
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import time
import unicodedata
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request as UrlRequest, urlopen
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, Field
from typing import Literal

from .whatsapp_canais_ui import _db
from . import windows_collector as win

router = APIRouter(prefix="/api/print-agent")
logger = logging.getLogger(__name__)
SESSION = "atual-04"
AGENT_VERSION = "20270101.1"
NETWORK_SCAN_SETTING = "wa4_windows_scan_request_v1"
NETWORK_MANUAL_SETTING = "wa4_windows_manual_network_printers_v1"
TEST_PRINT_SETTING = "wa4_windows_test_print_v1"
COLLECTION_ASSISTANT_SETTING = "wa4_collection_assistant_v1"
PRINT_LOG_SETTING = "print_agent_print_log_settings"
PRINT_LOG_RETENTION_OPTIONS = (7, 15, 30, 60, 90, 180, 365)
TEST_PRINT_TTL_SECONDS = 180
RECEIVER_HOST = "waha"
SETTING = "print_agent_settings"
RECEIVER_SETTING = "print_agent_receiver"
BOT_SESSIONS = {"atual", "atual-02", "atual-03"}
RECEIVER_SYNC_LOCK = 2026120704
RECEIVER_SYNC_PAGE_SIZE = 100
RECEIVER_SYNC_MAX_PAGES = 100
RECEIVER_SYNC_INITIAL_LOOKBACK_SECONDS = 24 * 60 * 60


class PrintSettings(BaseModel):
    copies: Literal[1, 2] = 2
    senders: list[str] = Field(default_factory=list, max_length=30)
    include_bot_numbers: bool = True
    retention_days: Literal[30, 90, 180, 365] | None = 180


class CollectionAssistantIn(BaseModel):
    enabled: bool


class PrintLogSettings(BaseModel):
    retention_days: Literal[7, 15, 30, 60, 90, 180, 365] | None = 90


class PrintLogClearIn(BaseModel):
    clear_all: bool = False
    older_than_days: int | None = Field(default=None, ge=1, le=3650)


class PrinterDevice(BaseModel):
    device_id: str = Field(min_length=16, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    device_label: str = Field(default="Computador coletor", min_length=2, max_length=80)


class OrderLink(BaseModel):
    order_id: UUID
    origin: Literal["presencial", "whatsapp"]
    queue_id: int | None = Field(default=None, gt=0)


class TextOrderOrigin(BaseModel):
    origin: Literal["presencial", "whatsapp"] | None = None
    payment_method: Literal["pix", "dinheiro"] | None = None


class OrderCustomerChange(BaseModel):
    customer_id: UUID


class ReceiverPairRequest(BaseModel):
    retry_failed: bool = True


class CouponPrintAudit(BaseModel):
    order_id: UUID | None = None
    kind: Literal["order_payment", "order_receipt", "credit_withdrawal", "credit_reprint",
                  "return_record", "return_exchange", "return_refund", "other"] = "other"
    reference_id: str | None = Field(default=None, max_length=120)


_TEST_REVIEW = "TESTE WA4 · sem efeito comercial"
_DUPLICATE_REVIEW = "Duplicata processada nesta execução"
ADMIN_TEST_SENDER = "5512988974666"
TECHNICAL_CUSTOMER_NAME = "WA4 — Cadastro em verificação"
TECHNICAL_CUSTOMER_PHONE = "0000000000"
PROMPT_NOT_FOUND = (
    "Nas primeiras vendas neste novo sistema verificamos o cliente na base de dados.\n"
    "Não encontrei esse cliente no cadastro.\n"
    "Digite o telefone com DDD para nova procura ou responda 1 para imprimir sem informar o telefone."
)
PROMPT_AMBIGUOUS = (
    "Nas primeiras vendas neste novo sistema verificamos o cliente na base de dados.\n"
    "Há mais de um cliente com esse nome no cadastro.\n"
    "Digite o telefone com DDD para nova procura ou responda 1 para imprimir sem informar o telefone."
)
PROMPT_CONFIRM_CLIENT = (
    "Pedido impresso para {name} · final {last4}. Confirma os dados do cliente? (verificação única)\n"
    "Responda 1-Sim, 2-Corrigir nome ou 3-Informar telefone."
)
PROMPT_ASK_PHONE = "Digite o telefone do cliente com DDD:"
PROMPT_ASK_NAME = "Digite o nome correto do cliente:"
PROMPT_ASSOCIATED = "Cliente associado: {name} · final {last4}. Nas próximas vezes o cupom já sai direto."
PROMPT_CONFIRMED = "Cliente confirmado. Nas próximas vezes o cupom já sai direto."
PROMPT_PHONE_NOT_FOUND = "Telefone não encontrado no cadastro. O pedido já foi impresso; digite outro telefone ou responda 1 para imprimir sem informar o telefone."
PROMPT_PHONE_MULTIPLE = "Telefone encontrado em mais de um cliente. Digite outro telefone ou associe no painel."
PROMPT_NAME_NOT_FOUND = "Nome não localizado. Digite o telefone do cliente com DDD:"
PROMPT_NAME_MULTIPLE = "Há mais de um cliente com esse nome. Digite o telefone do cliente com DDD:"
ASSISTANT_SESSION_MINUTES = 20


def _is_admin_test_sender(sender):
    return phone_number(sender) in {ADMIN_TEST_SENDER, "12988974666"}


def _test_senders():
    """Private configuration: canonical sender -> first allowed UTC second."""
    try:
        values = json.loads(os.getenv("WA4_TEST_SENDERS", "{}"))
    except ValueError:
        return {}
    if not isinstance(values, dict) or len(values) > 30:
        return {}
    return {n: t for n, t in values.items()
            if phone_number(n) == n and type(t) is int and 0 < t < 4102444800}


def load_settings(cur):
    row = cur.execute("SELECT valor FROM app_settings WHERE chave=%s", (SETTING,)).fetchone()
    settings = PrintSettings.model_validate_json(row["valor"]) if row else PrintSettings()
    return settings.model_copy(update={"copies": 2})


def load_print_log_settings(cur):
    row = cur.execute("SELECT valor FROM app_settings WHERE chave=%s", (PRINT_LOG_SETTING,)).fetchone()
    if not row:
        return PrintLogSettings()
    raw = row["valor"] if isinstance(row, dict) else row[0]
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return PrintLogSettings()
    if not isinstance(data, dict) or "retention_days" not in data:
        return PrintLogSettings()
    retention = data.get("retention_days")
    if retention is not None and retention not in PRINT_LOG_RETENTION_OPTIONS:
        retention = 90
    return PrintLogSettings(retention_days=retention)


def _cleanup_print_logs(cur, retention_days):
    if retention_days is None:
        return 0
    schema = cur.execute("SELECT to_regclass('print_agent_print_logs') AS table_name").fetchone()
    table = schema["table_name"] if isinstance(schema, dict) else schema[0]
    if not table:
        return 0
    result = cur.execute(
        "DELETE FROM print_agent_print_logs WHERE created_at < now() - (%s * interval '1 day')",
        (int(retention_days),))
    return max(0, result.rowcount or 0)


def collection_assistant_enabled(cur):
    data = win.read(cur, COLLECTION_ASSISTANT_SETTING)
    if isinstance(data, dict) and isinstance(data.get("enabled"), bool):
        return data["enabled"]
    return True


def collection_assistant_status(cur):
    data = win.read(cur, COLLECTION_ASSISTANT_SETTING)
    data = data if isinstance(data, dict) else {}
    return {
        "enabled": data.get("enabled") if isinstance(data.get("enabled"), bool) else True,
        "updated_by": data.get("updated_by"),
        "updated_at": data.get("updated_at"),
    }


def phone_number(value):
    value = str(value or "")
    if "@" in value:
        value, domain = value.rsplit("@", 1)
        if domain not in {"c.us", "s.whatsapp.net"}:
            return None
    value = re.sub(r"[+() .-]", "", value)
    return value if re.fullmatch(r"[1-9][0-9]{9,14}", value) else None


def waha_get(path, host="waha", *, post=False, payload=None):
    with open("/run/secrets/waha-photo-access.json", encoding="utf-8") as handle:
        cfg = json.load(handle)
    url = (cfg.get("gows_url") if host == "gows" else None) or cfg["waha"]
    key = (cfg.get("gows_key") if host == "gows" else None) or cfg["key"]
    headers = {"X-Api-Key": key, "Accept": "application/json"}
    if post:
        headers["Content-Type"] = "application/json"
    body = json.dumps(payload).encode("utf-8") if payload is not None else (b"{}" if post else None)
    request = UrlRequest(url.rstrip("/") + path, data=body, headers=headers)
    with urlopen(request, timeout=4) as response:
        return json.load(response)


def receiver_number(cur):
    row = cur.execute("SELECT valor FROM app_settings WHERE chave=%s", (RECEIVER_SETTING,)).fetchone()
    return phone_number(row["valor"]) if row else None


def discover(include_bots, expected):
    connected_host = None
    mismatch = False
    bots = set()
    hosts_checked = 0
    for host in ("waha", "gows"):
        try:
            sessions = waha_get("/api/sessions?all=true", host)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            continue
        hosts_checked += 1
        for session in sessions:
            name = session.get("name")
            if host == RECEIVER_HOST and name == SESSION and session.get("status") == "WORKING":
                me = session.get("me") or {}
                number = phone_number(me.get("id")) or phone_number(me.get("jid"))
                if expected and number == expected:
                    connected_host = host
                else:
                    mismatch = True
            if include_bots and name in BOT_SESSIONS and session.get("status") == "WORKING":
                me = session.get("me") or {}
                number = phone_number(me.get("id") or me.get("jid"))
                if number:
                    bots.add(number)
    return connected_host, sorted(bots), hosts_checked, mismatch


@router.get("/settings")
def settings(request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        settings = load_settings(cur)
        return {**settings.model_dump(), "receiver": receiver_number(cur)}


def receiver_connection(expected):
    if not expected:
        return False, "Número receptor pendente"
    try:
        session, _host = session_status(expected)
    except WahaSessionNotFound:
        return False, "Aguardando conexão"
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return False, "Conexão não verificada"
    if session.get("status") == "WORKING":
        me = session.get("me") or {}
        if (phone_number(me.get("id")) or phone_number(me.get("jid"))) == expected:
            return True, "Conectado"
        return False, "Número conectado diferente do receptor"
    if session.get("status") == "FAILED":
        return False, "Falha na sessão"
    if session.get("status") == "SCAN_QR_CODE":
        return False, "Aguardando leitura do QR"
    return False, "Aguardando conexão"


@router.get("/collection-assistant")
def get_collection_assistant(request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        return collection_assistant_status(cur)


@router.put("/collection-assistant")
def set_collection_assistant(payload: CollectionAssistantIn, request: Request):
    _require_printer_admin(request)
    operator = actor(request)
    stamp = datetime.now(timezone.utc).isoformat()
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        previous = collection_assistant_enabled(cur)
        win.save(cur, COLLECTION_ASSISTANT_SETTING, {
            "enabled": payload.enabled,
            "updated_by": operator,
            "updated_at": stamp,
        })
        cur.execute("""INSERT INTO audit_events(event_type,entity_type,payload)
            VALUES ('wa4_collection_assistant_changed','print_agent_settings',%s::jsonb)""",
            (json.dumps({"enabled": payload.enabled, "previous": previous,
                         "updated_by": operator}),))
    return {"enabled": payload.enabled, "updated_by": operator, "updated_at": stamp}


@router.post("/pair")
def pair_receiver(request: Request, payload: ReceiverPairRequest = ReceiverPairRequest()):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        expected = receiver_number(cur)
    if not expected:
        raise HTTPException(409, "Configure o número receptor antes de parear")
    try:
        try:
            session, host = session_status(expected)
        except WahaSessionNotFound as missing:
            # Pair is an explicit administrator action. Create the dedicated
            # receiver session only on a WAHA host that answered 404; never
            # create, replace or log out any other session.
            for candidate_host in missing.hosts:
                try:
                    created = waha_get("/api/sessions", candidate_host, post=True,
                                       payload={"name": SESSION})
                    if created.get("name") != SESSION:
                        raise HTTPException(502, "O WAHA não confirmou a criação da sessão atual-04")
                    return {"waiting": True, "created": True}
                except HTTPError as exc:
                    if exc.code == 409:
                        session, host = session_status(expected)
                        break
                    continue
            else:
                raise HTTPException(502, "Não foi possível preparar a sessão WhatsApp 4")
        status = session.get("status")
        if status == "WORKING":
            me = session.get("me") or {}
            number = phone_number(me.get("id")) or phone_number(me.get("jid"))
            if number != expected:
                raise HTTPException(409, "A sessão está ligada a outro número. A coleta permanece bloqueada.")
            return {"connected": True}
        if status == "STOPPED":
            waha_get(f"/api/sessions/{SESSION}/start", host, post=True)
            return {"waiting": True}
        if status == "FAILED":
            if payload.retry_failed:
                waha_get(f"/api/sessions/{SESSION}/restart", host, post=True)
                return {"waiting": True}
            return {"failed": True}
        if status != "SCAN_QR_CODE":
            return {"waiting": True}
        try:
            qr = waha_get(f"/api/{SESSION}/auth/qr?format=image", host)
        except HTTPError as exc:
            if exc.code in {404, 409, 425}:
                return {"waiting": True}
            raise
        image = qr.get("data", "")
        if qr.get("mimetype") != "image/png" or not re.fullmatch(r"[A-Za-z0-9+/=]{1,200000}", image):
            raise HTTPException(502, "O QR não está pronto. Use Parear número novamente.")
        return JSONResponse({"qr": image}, headers={"Cache-Control":"no-store"})
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise HTTPException(502, "O WhatsApp não disponibilizou o QR. Tente novamente.") from exc
    except WahaSessionNotFound as exc:
        raise HTTPException(502, "O WAHA não confirmou a criação da sessão WhatsApp 4.") from exc


class WahaSessionNotFound(Exception):
    def __init__(self, hosts):
        self.hosts = tuple(hosts)
        super().__init__("A sessão WhatsApp 4 ainda não existe")


def session_status(expected=None):
    # The same session name may exist on both gateways. Keep receiver
    # commands and collection on the gateway used by the active panel.
    try:
        return waha_get(f"/api/sessions/{SESSION}", RECEIVER_HOST), RECEIVER_HOST
    except HTTPError as exc:
        if exc.code == 404:
            raise WahaSessionNotFound((RECEIVER_HOST,)) from exc
        raise


@router.post("/disconnect")
def disconnect_receiver(request: Request):
    _require_printer_admin(request)
    """Logout WhatsApp 4 only after verifying the configured receiver number."""
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        expected = receiver_number(cur)
    if not expected:
        raise HTTPException(409, "Configure o número receptor antes de desconectar")
    try:
        session, host = session_status(expected)
        if session.get("status") == "STOPPED":
            return {"ok": True, "connected": False}
        me = session.get("me") or {}
        number = phone_number(me.get("id")) or phone_number(me.get("jid"))
        if number != expected:
            raise HTTPException(409, "A sessão não corresponde ao número receptor; desconexão bloqueada")
        try:
            waha_get("/api/sessions/logout", host, post=True, payload={"name": SESSION})
        except HTTPError as exc:
            # Older WAHA releases expose the per-session logout route.
            if exc.code not in {404, 405}:
                raise
            waha_get(f"/api/{SESSION}/logout", host, post=True)
        return {"ok": True, "connected": False}
    except HTTPException:
        raise
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise HTTPException(502, "Não foi possível desconectar o WhatsApp 4") from exc


PRINTER_LEASE_SECONDS = 180


def _token_hash(token):
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


PRINT_LOG_EVENTS = {
    "coupon_prepared": ("Cupom preparado", "preparado"),
    "order_linked": ("Cliente/pedido vinculado", "vinculado"),
    "coupon_print_authorized": ("Impressão autorizada", "autorizado"),
    "coupon_reprinted": ("Reimpressão solicitada", "reimpressao"),
    "print_dialog_closed": ("Janela de impressão fechada (painel)", "dialogo_fechado"),
    "native_print_spooled": ("Impressão concluída", "concluida"),
    "native_print_needs_review": ("Falha na impressão", "falha"),
    "customer_updated": ("Cliente atualizado pelo operador", "cliente_atualizado"),
    "printer_designated": ("Impressora designada", "configuracao"),
    "printer_reassigned": ("Impressora reatribuída", "configuracao"),
    "printer_claimed": ("Coletor assumiu a impressora", "conexao"),
    "printer_released": ("Coletor liberou a impressora", "conexao"),
    "wa4_review": ("Mensagem WA4 em conferência", "revisao"),
    "teste_impressao_solicitado": ("Teste de impressão solicitado", "teste_pendente"),
    "teste_impressao_resultado": ("Resultado do teste de impressão", "teste"),
}
AUTOMATION_ACTORS = {"", "agente whatsapp 4", "wa4", "coletor térmico", "coletor termico", "sistema"}


def _print_log_context(cur, queue_id=None, order_id=None):
    queue = None
    snapshot = None
    if queue_id is not None:
        queue = cur.execute("""SELECT id,message_id,sender,suggested_order_number,order_id,sale_origin,
            linked_by,issued_by,issued_at,payload_snapshot,copies,created_at,message_occurred_at,
            wa4_intake,wa4_review FROM print_agent_queue WHERE id=%s""", (queue_id,)).fetchone()
        if queue and order_id is None:
            order_id = queue.get("order_id")
    if queue is None and order_id is not None:
        queue = cur.execute("""SELECT id,message_id,sender,suggested_order_number,order_id,sale_origin,
            linked_by,issued_by,issued_at,payload_snapshot,copies,created_at,message_occurred_at,
            wa4_intake,wa4_review FROM print_agent_queue WHERE order_id=%s ORDER BY id DESC LIMIT 1""",
            (order_id,)).fetchone()
    if queue and order_id is None:
        order_id = queue.get("order_id")
    order = None
    if order_id is not None:
        order = cur.execute("""SELECT o.id,o.order_number,o.status,o.source,o.sale_origin,o.requested_at,
            o.customer_id,o.customer_name_snapshot,o.customer_phone_snapshot,
            o.customer_commercial_name_snapshot,c.name AS contact_name,c.phone AS contact_phone
            FROM customer_orders o LEFT JOIN contacts c ON c.id=o.customer_id WHERE o.id=%s""",
            (order_id,)).fetchone()
    if queue and isinstance(queue.get("payload_snapshot"), dict):
        snapshot = queue["payload_snapshot"]
    order_snapshot = snapshot.get("order") if isinstance(snapshot, dict) and isinstance(snapshot.get("order"), dict) else {}
    items = None
    if isinstance(snapshot, dict) and isinstance(snapshot.get("items"), list):
        items = snapshot["items"]
    elif order_id is not None:
        rows = cur.execute("""SELECT product_name_snapshot AS name,quantity,unit_snapshot AS unit,
            coalesce(unit_price_paid_snapshot,unit_price_snapshot) AS price
            FROM customer_order_items WHERE order_id=%s AND status NOT IN ('cancelado','indisponivel')
            ORDER BY id""", (order_id,)).fetchall()
        items = [dict(r) if isinstance(r, dict) else {"name": r[0], "quantity": r[1], "unit": r[2], "price": r[3]} for r in rows]
    total_items = None
    total_amount = None
    if items:
        try:
            total_items = sum(int(item.get("quantity") or 0) for item in items if isinstance(item, dict))
            total_amount = sum((Decimal(str(item.get("quantity") or 0)) * Decimal(str(item.get("price") or 0))
                                for item in items if isinstance(item, dict)), Decimal("0"))
        except (TypeError, ValueError):
            pass
    customer_name = None
    customer_phone = None
    if order:
        customer_name = order.get("customer_name_snapshot") or order.get("contact_name")
        customer_phone = order.get("customer_phone_snapshot") or order.get("contact_phone")
    if not customer_name:
        customer_name = order_snapshot.get("customer_name")
    selection = win.read(cur, win.SELECTION) or {}
    selection = selection if isinstance(selection, dict) else {}
    station_id = str(selection.get("station") or "")
    report = win.report_for(win.collectors(cur), station_id) if station_id else None
    printer = {}
    if selection.get("mode") != "paused" and selection.get("name"):
        printer = {
            "name": str(selection.get("name") or ""),
            "port": str(selection.get("port") or ""),
            "kind": str(selection.get("kind") or ""),
            "host": str(selection.get("host") or ""),
            "hardware_id": "",
        }
        if report:
            for candidate in report.get("printers", []) or []:
                if (candidate.get("name"), candidate.get("port")) == (selection.get("name"), selection.get("port")):
                    printer["hardware_id"] = str(candidate.get("hardware_id") or "")
                    break
    return {
        "queue": queue, "order": order, "snapshot": snapshot, "items": items,
        "order_id": order_id, "queue_id": queue.get("id") if queue else queue_id,
        "customer_id": order.get("customer_id") if order else None,
        "customer_name": customer_name, "customer_phone": customer_phone,
        "customer_found": bool(order and (order.get("customer_id") or customer_name)),
        "total_items": total_items, "total_amount": total_amount,
        "order_snapshot": order_snapshot, "selection": selection, "report": report,
        "station_id": station_id,
        "station_label": str((report or {}).get("label") or ""),
        "agent_version": str((report or {}).get("agent_version") or ""),
        "printer": printer,
    }


def _record_print_log(cur, event_type, *, queue_id=None, order_id=None, actor="Sistema",
                      device_id=None, copies=None, job_id=None, status=None, printed=None,
                      operator_updated=None, operator_acted=None, printer=None, details=None,
                      created_at=None, source_key=None, duration_ms=None):
    label, default_status = PRINT_LOG_EVENTS.get(event_type, (event_type, "info"))
    ctx = _print_log_context(cur, queue_id=queue_id, order_id=order_id)
    queue = ctx["queue"]
    order = ctx["order"]
    printer_data = dict(ctx["printer"] or {})
    if isinstance(printer, dict):
        for key, value in printer.items():
            if value not in (None, ""):
                printer_data[key] = value
    actor_text = str(actor or "Sistema")[:180]
    if operator_acted is None:
        operator_acted = actor_text.strip().lower() not in AUTOMATION_ACTORS
    if operator_updated is None:
        operator_updated = event_type == "customer_updated"
    if printed is None:
        printed = event_type == "native_print_spooled"
    if status is None:
        status = default_status
    copy_count = copies
    if copy_count is None and queue:
        copy_count = queue.get("copies")
    if copy_count is None and ctx["snapshot"]:
        try:
            copy_count = int(ctx["snapshot"].get("copies") or 0) or None
        except (TypeError, ValueError):
            copy_count = None
    if copy_count is None and ctx["order_id"]:
        copy_count = 2
    channel = (details or {}).get("channel") if isinstance(details, dict) else None
    if not channel:
        channel = "whatsapp_04" if queue and queue.get("message_id") else ("painel" if ctx["order_id"] else None)
    sale_origin = None
    if isinstance(details, dict):
        sale_origin = details.get("sale_origin")
    if sale_origin is None and queue:
        sale_origin = queue.get("sale_origin")
    if sale_origin is None and order:
        sale_origin = order.get("sale_origin")
    log_details = dict(details or {}) if isinstance(details, dict) else {}
    log_details.setdefault("evento", label)
    if queue:
        log_details.setdefault("fila", {
            "id": queue.get("id"), "message_id": queue.get("message_id"),
            "remetente": queue.get("sender"), "sugestao_pedido": queue.get("suggested_order_number"),
            "origem": queue.get("sale_origin"), "vinculado_por": queue.get("linked_by"),
            "emitido_por": queue.get("issued_by"), "emitido_em": queue.get("issued_at"),
            "criado_em": queue.get("created_at"), "mensagem_em": queue.get("message_occurred_at"),
            "wa4_intake": queue.get("wa4_intake"), "wa4_review": queue.get("wa4_review"),
        })
    if order:
        log_details.setdefault("pedido", {
            "id": str(order.get("id")), "numero": order.get("order_number"),
            "status": order.get("status"), "origem": order.get("source"),
            "origem_venda": order.get("sale_origin"), "solicitado_em": order.get("requested_at"),
            "cliente_id": str(order.get("customer_id")) if order.get("customer_id") else None,
            "cliente": ctx["customer_name"], "telefone": ctx["customer_phone"],
            "comercial": order.get("customer_commercial_name_snapshot"),
        })
    if ctx["items"]:
        log_details.setdefault("itens", ctx["items"])
    if printer_data:
        log_details.setdefault("impressora", printer_data)
    log_details.setdefault("coletor", {
        "station": ctx["station_id"] or None, "label": ctx["station_label"] or None,
        "agent_version": ctx["agent_version"] or None,
        "selecao_modo": ctx["selection"].get("mode") if ctx["selection"] else None,
        "selecao_impressora": ctx["selection"].get("name") if ctx["selection"] else None,
        "selecao_porta": ctx["selection"].get("port") if ctx["selection"] else None,
    })
    message_id = queue.get("message_id") if queue else None
    sender = queue.get("sender") if queue else None
    cur.execute("""INSERT INTO print_agent_print_logs
        (created_at,source_key,event_type,event_label,status,queue_id,order_id,order_number,order_status,
         customer_id,customer_name,customer_phone,customer_found,operator_acted,operator_updated,printed,
         actor,device_id,station_label,printer_name,printer_port,printer_kind,printer_host,print_mode,
         printer_hardware_id,agent_version,copies,job_id,channel,sale_origin,message_id,sender,
         total_items,total_amount,duration_ms,details)
        VALUES (COALESCE(%s, now()), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (source_key) DO NOTHING""",
        (created_at, source_key, event_type, label, status,
         ctx["queue_id"] if queue else queue_id,
         ctx["order_id"], order.get("order_number") if order else None, order.get("status") if order else None,
         ctx["customer_id"], ctx["customer_name"], ctx["customer_phone"], bool(ctx["customer_found"]),
         bool(operator_acted), bool(operator_updated), bool(printed), actor_text, device_id,
         ctx["station_label"] or None,
         printer_data.get("name") or None, printer_data.get("port") or None,
         printer_data.get("kind") or None, printer_data.get("host") or None,
         printer_data.get("mode") or printer_data.get("kind") or None,
         printer_data.get("hardware_id") or None, ctx["agent_version"] or None,
         copy_count, job_id, channel, sale_origin, message_id, sender,
         ctx["total_items"], ctx["total_amount"], duration_ms,
         json.dumps(log_details, ensure_ascii=False, default=str)))


def _record_event(cur, event_type, *, queue_id=None, order_id=None, operator="Operador",
                  device_id=None, copies=None, details=None):
    inserted = cur.execute("""INSERT INTO print_agent_queue_events
        (queue_id,order_id,event_type,actor,device_id,copies,details)
        VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb) RETURNING id""",
        (queue_id, order_id, event_type, operator, device_id, copies,
         json.dumps(details or {}, ensure_ascii=False))).fetchone()
    event_id = inserted["id"] if isinstance(inserted, dict) else inserted[0]
    _record_print_log(cur, event_type, queue_id=queue_id, order_id=order_id, actor=operator,
                      device_id=device_id, copies=copies, details=details,
                      source_key=f"event:{event_id}")


def _require_printer_admin(request):
    user = getattr(request.state, "panel_user", {}) or {}
    if user.get("login_mode") != "admin":
        raise HTTPException(403, "Somente um administrador pode configurar o computador coletor e a sessão WhatsApp 4")


def _require_printer_lease(cur, request):
    device_id = request.headers.get("x-printer-device", "")
    token = request.headers.get("x-printer-lease", "")
    row = cur.execute("SELECT * FROM print_agent_printer_lease WHERE singleton=TRUE FOR UPDATE").fetchone()
    if (not row or row["designated_device_id"] != device_id or not row["device_id"] or row["device_id"] != device_id or
            not secrets.compare_digest(row["token_hash"] or "", _token_hash(token)) or
            not row["lease_until"] or row["lease_until"] <= datetime.now(timezone.utc)):
        raise HTTPException(409, "Este computador não está com a posse da impressora. Assuma a impressão no computador designado.")
    return device_id


def require_printer_lease(cur, request):
    """Enforce the designated collector on coupon endpoints outside this router."""
    return _require_printer_lease(cur, request)


@router.post("/authorize")
def authorize_coupon_print(payload: CouponPrintAudit, request: Request):
    """Fail closed unless this browser holds the single designated printer lease."""
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        device_id = _require_printer_lease(cur, request)
        _record_event(cur, "coupon_print_authorized", order_id=payload.order_id,
                      operator=actor(request), device_id=device_id,
                      details={"scope": "panel_coupon", "kind": payload.kind,
                               "reference_id": payload.reference_id})
    return {"authorized": True}


@router.post("/panel-print-dialog-closed")
def panel_print_dialog_closed(payload: CouponPrintAudit, request: Request):
    """Record the browser print dialog closing; this is not printer hardware confirmation."""
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        device_id = _require_printer_lease(cur, request)
        _record_event(cur, "print_dialog_closed", order_id=payload.order_id,
                      operator=actor(request), device_id=device_id,
                      details={"scope": "panel_coupon", "kind": payload.kind,
                               "reference_id": payload.reference_id,
                               "physical_output_confirmed": False})
    return {"recorded": True, "physical_output_confirmed": False}


@router.get("/printer/status")
def printer_status(request: Request):
    current_device = request.headers.get("x-printer-device", "")
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute("""SELECT device_id,owner_label,lease_until,
            (lease_until > now() AND device_id=designated_device_id) AS active,
            designated_device_id,designated_owner_label,designated_at
            FROM print_agent_printer_lease WHERE singleton=TRUE""").fetchone()
    user = getattr(request.state, "panel_user", {}) or {}
    if not row:
        row = {"active": False, "device_id": None, "owner_label": None, "lease_until": None,
               "designated_device_id": None, "designated_owner_label": None, "designated_at": None}
    return {"active": bool(row["active"]), "owner_label": row["owner_label"],
            "lease_until": row["lease_until"], "has_designated_device": bool(row["designated_device_id"]),
            "designated_owner_label": row["designated_owner_label"], "designated_at": row["designated_at"],
            "is_designated_here": bool(current_device and current_device == row["designated_device_id"]),
            "is_active_here": bool(current_device and current_device == row["device_id"]),
            "can_manage_printer": user.get("login_mode") == "admin"}


@router.post("/printer/designate")
def printer_designate(payload: PrinterDevice, request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute("SELECT * FROM print_agent_printer_lease WHERE singleton=TRUE FOR UPDATE").fetchone()
        if not row:
            raise HTTPException(503, "Controle da impressora ainda não foi preparado")
        if row["designated_device_id"] and row["designated_device_id"] != payload.device_id:
            raise HTTPException(409, "Outro computador já está fixado como coletor. Use a ação de transferência administrativa.")
        if row["device_id"] and row["device_id"] != payload.device_id and row["lease_until"] and row["lease_until"] > datetime.now(timezone.utc):
            raise HTTPException(409, "A impressora está em uso por outro computador; aguarde ou libere a posse atual")
        label = re.sub(r"\s+", " ", payload.device_label).strip()[:80] or "Computador coletor"
        operator = actor(request)
        cur.execute("""UPDATE print_agent_printer_lease SET designated_device_id=%s,designated_owner_label=%s,
            designated_at=COALESCE(designated_at,now()),designated_by=COALESCE(designated_by,%s)
            WHERE singleton=TRUE""", (payload.device_id, label, operator))
        _record_event(cur, "printer_designated", operator=operator, device_id=payload.device_id,
                      details={"device_label": label})
    return {"designated": True, "device_id": payload.device_id}


@router.post("/printer/reassign")
def printer_reassign(payload: PrinterDevice, request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute("SELECT * FROM print_agent_printer_lease WHERE singleton=TRUE FOR UPDATE").fetchone()
        if not row:
            raise HTTPException(503, "Controle da impressora ainda não foi preparado")
        previous = row["designated_device_id"]
        label = re.sub(r"\s+", " ", payload.device_label).strip()[:80] or "Computador coletor"
        operator = actor(request)
        cur.execute("""UPDATE print_agent_printer_lease SET designated_device_id=%s,designated_owner_label=%s,
            designated_at=now(),designated_by=%s,device_id=NULL,owner_label=NULL,token_hash=NULL,
            acquired_at=NULL,lease_until=NULL WHERE singleton=TRUE""", (payload.device_id, label, operator))
        _record_event(cur, "printer_reassigned", operator=operator, device_id=payload.device_id,
                      details={"previous_device_id": previous, "device_label": label})
    return {"designated": True, "device_id": payload.device_id, "previous_device_id": previous}


@router.post("/printer/claim")
def printer_claim(payload: PrinterDevice, request: Request):
    if request.headers.get("x-printer-device", "") != payload.device_id:
        raise HTTPException(409, "A identificação enviada não corresponde a este navegador")
    new_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute("SELECT * FROM print_agent_printer_lease WHERE singleton=TRUE FOR UPDATE").fetchone()
        if not row or not row["designated_device_id"]:
            return {"claimed": False, "designated": False, "owner_label": None, "lease_until": None}
        if row["designated_device_id"] != payload.device_id:
            return {"claimed": False, "designated": True,
                    "owner_label": row["designated_owner_label"], "lease_until": row["lease_until"]}
        active = bool(row and row["lease_until"] and row["lease_until"] > now)
        if active and row["device_id"] != payload.device_id:
            return {"claimed": False, "owner_label": row["owner_label"], "lease_until": row["lease_until"]}
        expires = now + timedelta(seconds=PRINTER_LEASE_SECONDS)
        cur.execute("""UPDATE print_agent_printer_lease SET device_id=%s,owner_label=%s,token_hash=%s,
            acquired_at=CASE WHEN lease_until > %s THEN acquired_at ELSE %s END,lease_until=%s
            WHERE singleton=TRUE""",
            (payload.device_id, actor(request), _token_hash(new_token), now, now, expires))
        _record_event(cur, "printer_claimed", operator=actor(request), device_id=payload.device_id,
                      details={"expires_at": expires.isoformat(), "reacquired_on_designated_device": active})
        return {"claimed": True, "token": new_token, "lease_until": expires,
                "expires_in_seconds": PRINTER_LEASE_SECONDS}


@router.post("/printer/heartbeat")
def printer_heartbeat(payload: PrinterDevice, request: Request):
    now = datetime.now(timezone.utc)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        device_id = _require_printer_lease(cur, request)
        if device_id != payload.device_id:
            raise HTTPException(409, "Identificação deste computador não corresponde à posse ativa")
        expires = now + timedelta(seconds=PRINTER_LEASE_SECONDS)
        cur.execute("UPDATE print_agent_printer_lease SET lease_until=%s WHERE singleton=TRUE", (expires,))
    return {"active": True, "lease_until": expires, "expires_in_seconds": PRINTER_LEASE_SECONDS}


@router.post("/printer/release")
def printer_release(payload: PrinterDevice, request: Request):
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        device_id = _require_printer_lease(cur, request)
        if device_id != payload.device_id:
            raise HTTPException(409, "Identificação deste computador não corresponde à posse ativa")
        cur.execute("UPDATE print_agent_printer_lease SET device_id=NULL,owner_label=NULL,token_hash=NULL,acquired_at=NULL,lease_until=NULL WHERE singleton=TRUE")
        _record_event(cur, "printer_released", operator=actor(request), device_id=device_id)
    return {"released": True}


@router.put("/settings")
def save_settings(payload: PrintSettings, request: Request):
    _require_printer_admin(request)
    numbers = [phone_number(number) for number in payload.senders]
    if any(number is None for number in numbers):
        raise HTTPException(422, "Informe números completos de WhatsApp com país, DDD e telefone")
    if set(numbers).intersection(_test_senders()):
        raise HTTPException(409, "Remetente de teste não pode receber permissão de venda")
    payload.senders = sorted(set(numbers))
    payload.copies = 2
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("""INSERT INTO app_settings(chave,valor,descricao) VALUES (%s,%s,%s)
                ON CONFLICT (chave) DO UPDATE SET valor=EXCLUDED.valor""",
            (SETTING, payload.model_dump_json(), "Configuração da fila de impressão WhatsApp"))
    return payload


def _cleanup_retained_message_bodies(cur, retention_days):
    # Transaction-only QA. No queue or digest deletion policy is authorized.
    return 0


def _record_storage_sample(cur):
    current = cur.execute("""SELECT pg_database_size(current_database())::bigint AS database_bytes,
        pg_total_relation_size('print_agent_queue')::bigint AS print_queue_bytes,
        count(*)::bigint AS queue_rows,
        count(*) FILTER (WHERE message_text IS NOT NULL)::bigint AS message_bodies,
        (now() AT TIME ZONE 'America/Sao_Paulo')::date AS sample_date
        FROM print_agent_queue""").fetchone()
    cur.execute("""INSERT INTO print_agent_storage_samples
        (sample_date,database_bytes,print_queue_bytes,queue_rows,message_bodies,measured_at)
        VALUES (%s,%s,%s,%s,%s,now()) ON CONFLICT(sample_date) DO UPDATE SET
        database_bytes=EXCLUDED.database_bytes,print_queue_bytes=EXCLUDED.print_queue_bytes,
        queue_rows=EXCLUDED.queue_rows,message_bodies=EXCLUDED.message_bodies,measured_at=now()""",
        (current["sample_date"], current["database_bytes"], current["print_queue_bytes"],
         current["queue_rows"], current["message_bodies"]))
    return current


def maintenance_sweep():
    """Apply retention and record storage once daily when the additive schema exists."""
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        schema = cur.execute("""SELECT to_regclass('print_agent_queue') AS queue_table,
            to_regclass('print_agent_queue_events') AS events_table,
            to_regclass('print_agent_storage_samples') AS samples_table,
            to_regclass('print_agent_receiver_sync_state') AS sync_table""").fetchone()
        if not all(schema.values()):
            return {"ready": False, "redacted": 0}
        config = load_settings(cur)
        redacted = _cleanup_retained_message_bodies(cur, config.retention_days)
        log_settings = load_print_log_settings(cur)
        logs_deleted = _cleanup_print_logs(cur, log_settings.retention_days)
        sample = _record_storage_sample(cur)
    return {"ready": True, "redacted": redacted, "print_logs_deleted": logs_deleted,
            "database_bytes": sample["database_bytes"]}


def receiver_only_enabled():
    return (os.getenv("PANEL_BACKGROUND_TASKS", "true").strip().lower() in {"0", "false", "no"}
            and os.getenv("WA4_RECEIVE_ONLY", "").strip() == "1")


def orders_only_enabled():
    return (os.getenv("PANEL_BACKGROUND_TASKS", "").strip().lower() in {"0", "false", "no"}
            and os.getenv("WA4_RECEIVE_ONLY", "0").strip() == "0"
            and os.getenv("WA4_ORDERS_ONLY", "").strip() == "1")


async def orders_only_loop():
    """Run only the authenticated seller intake. No sweep or unrelated jobs."""
    while orders_only_enabled():
        result = {}
        try:
            result = await asyncio.to_thread(synchronize_messages, receive_only=False)
            if not result.get("busy") and (not result.get("connected") or result.get("failed")
                                           or result.get("truncated_senders")):
                logger.warning("Coleta de pedidos WA4 incompleta")
        except Exception as exc:
            logger.error("Erro na coleta de pedidos WA4: %s", type(exc).__name__)
        await asyncio.sleep(0.5 if result.get("connected") else 15)


async def receive_only_loop():
    """Opt-in only. No order registration, printing or maintenance sweep."""
    while True:
        try:
            result = await asyncio.to_thread(synchronize_messages, receive_only=True)
            if not result.get("busy") and (not result.get("connected") or result.get("failed")
                                           or result.get("truncated_senders")):
                logger.warning("Recepção WA4 incompleta. Conferir conexão, permissões e paginação.")
        except Exception:
            logger.exception("Falha na recepção WA4")
        await asyncio.sleep(30)


async def maintenance_loop():
    next_sweep = 0.0
    while True:
        try:
            sync = await asyncio.to_thread(synchronize_messages)
            if sync.get("truncated_senders"):
                logger.error("A coleta WhatsApp 4 atingiu o limite de páginas para %s remetente(s)", len(sync["truncated_senders"]))
            if time.monotonic() >= next_sweep:
                result = await asyncio.to_thread(maintenance_sweep)
                if not result["ready"]:
                    logger.debug("Limpeza do agente de impressão aguardando as migrations aditivas")
                next_sweep = time.monotonic() + 3600
        except Exception:
            logger.exception("Falha na coleta WhatsApp 4, retenção ou medição do agente de impressão")
        await asyncio.sleep(30)


def incoming_order_message(message, expected_sender):
    sender = phone_number(message.get("from"))
    text = str(message.get("body") or "").strip()
    message_id = message.get("id")
    if isinstance(message_id, dict):
        message_id = message_id.get("_serialized") or message_id.get("id")
    if not sender or sender != expected_sender or message.get("fromMe") or not isinstance(message_id, str) or not message_id.strip():
        return None
    if not text:
        if message.get("hasMedia"):
            text = "[Mensagem com mídia/anexo; conferir no WhatsApp]"
        else:
            return None
    match = re.search(r"\bpedido[\s:#-]*(?:n[º°o.]?[.\s]*)?(\d{1,12})(?!\d)", text, re.IGNORECASE)
    try:
        timestamp = int(message.get("timestamp") or 0)
        if timestamp > 10**12:
            timestamp //= 1000
        occurred_at = datetime.fromtimestamp(timestamp, timezone.utc) if timestamp > 0 else None
    except (TypeError, ValueError, OSError, OverflowError):
        occurred_at = None
    if len(text) > 2000:
        text = text[:1940] + "\n[Mensagem longa: conferir o texto completo no WhatsApp]"
    return message_id[:240], sender, text, int(match[1]) if match else None, occurred_at


def _payment_text_key(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char)).casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _payment_hint_from_text(value):
    """Recognize payment words (pix/din/dinheiro) without rejecting the order."""
    folded = _payment_text_key(value)
    if not folded:
        return None
    has_pix = bool(re.search(r"\bpix\b", folded))
    has_cash = bool(re.search(r"\b(?:dinheiro|din|especie|cash)\b", folded))
    marker = bool(re.search(
        r"(?:^|\s)(?:"
        r"pagamento(?:\s+(?:confirmado|realizado|recebido|pago))?|"
        r"pago(?:\s+(?:confirmado|realizado|no|em|via|com))?|"
        r"forma\s+de\s+pagamento|meio\s+de\s+pagamento|recebimento|"
        r"no\s+pix|via\s+pix|em\s+pix|"
        r"no\s+dinheiro|em\s+dinheiro|via\s+dinheiro|em\s+especie|especie"
        r")(?:\s|$)", folded))
    if not marker and folded not in {"pix", "din", "dinheiro", "especie"}:
        return None
    if has_pix and has_cash:
        return None
    if has_pix:
        return "pix"
    if has_cash:
        return "dinheiro"
    return "nao_informado"


def _payment_method_label(value):
    return {
        "pix": "Pix",
        "dinheiro": "Dinheiro",
        "nao_informado": "Pago · meio não informado",
    }.get(str(value or ""), str(value or ""))


def parse_text_order(text):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if len(lines) > 1 and lines[0].casefold() == "pedido" and re.search(r"recebido\s+e\s+organizado\s*:", lines[1], re.I):
        lines = lines[1:]
    header = re.fullmatch(r"Pedido\s+(?:#([1-9][0-9]{0,11})\s+)?([^:;]{2,180}):", lines[0], re.I) if lines else None
    if not header and lines:
        list_header = re.fullmatch(r".+?\bdo\s+(.+?)\s+recebido\s+e\s+organizado\s*:", lines[0], re.I)
        if list_header:
            lines[0] = "Pedido do " + list_header[1].strip() + " recebido e organizado:"
            header = re.fullmatch(r"Pedido\s+(?:#([1-9][0-9]{0,11})\s+)?([^:;]{2,180}):", lines[0], re.I)
    if not header:
        raise HTTPException(422, "Use o cabeçalho Pedido NOME DO CLIENTE:")
    origin = None
    customer_phone = None
    payment_method = None
    customer_name = header[2].strip()

    def set_payment_hint(hint):
        nonlocal payment_method
        if hint not in {"pix", "dinheiro", "nao_informado"}:
            return
        if payment_method in (None, hint):
            payment_method = hint
        elif payment_method == "nao_informado":
            payment_method = hint
        elif hint != "nao_informado":
            payment_method = None

    header_payment = re.search(
        r"(?:\s*[-–—|/(]\s*|\s+(?:pagamento\s*:?\s*)?)"
        r"(?P<hint>pix|din(?:heiro)?|esp[eé]cie)\s*[)\]]?\s*$",
        customer_name, re.I)
    if header_payment:
        hinted = _payment_hint_from_text(header_payment.group("hint"))
        candidate_name = customer_name[:header_payment.start()].strip(" -–—|/(")
        if hinted and len(candidate_name) >= 2:
            customer_name = candidate_name
            set_payment_hint(hinted)
    while len(lines) > 1:
        match = re.fullmatch(r"Origem:\s*(presencial|whatsapp|balcão|balcao)", lines[1], re.I)
        if match and not origin:
            origin = "whatsapp" if match[1].lower() == "whatsapp" else "presencial"
            del lines[1]
            continue
        match = re.fullmatch(r"(?:Telefone|Celular):\s*(.+)", lines[1], re.I)
        if match and not customer_phone:
            customer_phone = phone_number(match[1])
            if not customer_phone:
                raise HTTPException(422, "Informe o celular com país e DDD")
            del lines[1]
            continue
        if not re.match(r"^\s*(?:\d+\s*;|-\s+1\s+)", lines[1]):
            hint = _payment_hint_from_text(lines[1])
            if hint is not None:
                set_payment_hint(hint)
                del lines[1]
                continue
        break
    item_lines = []
    for line in lines[1:]:
        if not re.match(r"^\s*(?:\d+\s*;|-\s+1\s+)", line):
            hint = _payment_hint_from_text(line)
            if hint is not None:
                set_payment_hint(hint)
                continue
        item_lines.append(line)
    lines = [lines[0]] + item_lines
    if not 2 <= len(lines) <= 101:
        raise HTTPException(422, "Informe de 1 a 100 itens")
    items = []
    for number, line in enumerate(lines[1:], 1):
        # The WhatsApp list shows one amount. Only one unit is unambiguous.
        bullet = re.fullmatch(
            r"-\s+1\s+([^;]{1,220}?)\s+\u2014\s+R\$\s*([0-9.,]+)"
            r"(?:\s*(?:[-–—|/]\s*)?(?P<payhint>(?:pagamento\s*:?\s*)?(?:pix|din(?:heiro)?|esp[eé]cie)))?\s*",
            line, re.I)
        if bullet and "R$" not in bullet[1] and "\u2014" not in bullet[1]:
            if bullet.group("payhint"):
                set_payment_hint(_payment_hint_from_text(bullet.group("payhint")))
            line = f"1;{bullet[1]};{bullet[2]}"
        match = re.fullmatch(
            r"([1-9][0-9]{0,8})\s*;\s*([^;]{1,220}?)\s*;\s*(?:R\$\s*)?"
            r"([0-9]{1,10}|[0-9]{1,3}(?:\.[0-9]{3}){1,3}),([0-9]{2})"
            r"(?:\s*(?:[-–—|/]\s*)?(?P<payhint>(?:pagamento\s*:?\s*)?(?:pix|din(?:heiro)?|esp[eé]cie)))?\s*",
            line, re.I,
        )
        if not match or not match[2].strip():
            raise HTTPException(422, f"Confira quantidade, descrição e valor do item {number}")
        if match.group("payhint"):
            set_payment_hint(_payment_hint_from_text(match.group("payhint")))
        price = Decimal(match[3].replace(".", "") + "." + match[4])
        if price <= 0:
            raise HTTPException(422, f"O valor do item {number} precisa ser positivo")
        items.append((int(match[1]), match[2].strip(), price))
    order_number = int(header[1]) if header[1] else None
    return customer_name, origin, items, customer_phone, order_number, payment_method


def _lookup_key(column):
    return f"""trim(regexp_replace(translate(lower(coalesce({column}, '')),
        'áàâãäéèêëíìîïóòôõöúùûüç', 'aaaaaeeeeiiiiooooouuuuc'), '[^a-z0-9]+', ' ', 'g'))"""


_MISSING_PRODUCT = "Produto sem correspondência. Conferir código e descrição."


def _normalize_customer_key(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char)).casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _reported_customer_name(literal):
    wrapper = re.fullmatch(r"d[oa]\s+(.{2,150}?)\s+recebido\s+e\s+organizado", str(literal or ""), re.I)
    return wrapper[1].strip() if wrapper else str(literal or "").strip()


def _contact_meta(row):
    data = row.get("metadata") if isinstance(row, dict) else None
    return data if isinstance(data, dict) else {}


def _technical_customer(cur):
    row = cur.execute("""SELECT id,name,phone,commercial_name,metadata FROM contacts
        WHERE contact_type='cliente' AND COALESCE(metadata->>'wa4_technical_customer','false')='true'
        ORDER BY id LIMIT 1 FOR UPDATE""").fetchone()
    if row:
        return row
    return cur.execute("""INSERT INTO contacts(name,phone,commercial_name,contact_type,metadata)
        VALUES (%s,%s,'Cadastro em verificação','cliente',
          jsonb_build_object('wa4_technical_customer',true,
            'customer_notes','Cliente técnico para pedidos WA4 aguardando conciliação de cadastro'))
        RETURNING id,name,phone,commercial_name,metadata""",
        (TECHNICAL_CUSTOMER_NAME, TECHNICAL_CUSTOMER_PHONE)).fetchone()


def _alias_norm(kind, value):
    if kind == "telefone":
        digits = re.sub(r"[^0-9]", "", str(value or ""))
        return digits if 10 <= len(digits) <= 15 else ""
    return _normalize_customer_key(value)


def _add_contact_alias(cur, contact_id, kind, value, *, source="wa4", created_by="Assistente WA4"):
    if kind not in {"nome", "comercial", "telefone"}:
        kind = "nome"
    text = " ".join(str(value or "").split())
    norm = _alias_norm(kind, text)
    if not norm:
        return False
    if kind == "telefone":
        conflict = cur.execute("""SELECT c.id FROM contacts c
            WHERE c.active AND c.contact_type='cliente' AND c.id<>%s
              AND COALESCE(c.metadata->>'wa4_technical_customer','false')<>'true'
              AND (regexp_replace(coalesce(c.phone,''),'[^0-9]','','g')=%s
                OR right(regexp_replace(coalesce(c.phone,''),'[^0-9]','','g'),11)=right(%s,11)
                OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=c.id AND a.kind='telefone'
                  AND (a.normalized=%s OR right(a.normalized,11)=right(%s,11))))
            LIMIT 1""", (contact_id, norm, norm, norm, norm)).fetchone()
        if conflict:
            return False
    cur.execute("""INSERT INTO contact_aliases(contact_id,kind,value,normalized,source,created_by)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (contact_id,kind,normalized) DO NOTHING""",
        (contact_id, kind, text[:220], norm, source, created_by))
    return True


def _mark_contact_verified(cur, contact_id, actor):
    cur.execute("""UPDATE contacts SET metadata=coalesce(metadata,'{}'::jsonb) ||
        jsonb_build_object('wa4_verified',true,'wa4_verified_at',now(),'wa4_verified_by',%s::text),
        updated_at=now() WHERE id=%s""", (actor, contact_id))


def _contact_is_verified(row):
    return _contact_meta(row).get("wa4_verified") is True


def _find_contacts_by_phone(cur, phone):
    digits = re.sub(r"[^0-9]", "", str(phone or ""))
    if not 10 <= len(digits) <= 15:
        return []
    return cur.execute("""SELECT c.id,c.name,c.phone,c.commercial_name,c.metadata
        FROM contacts c WHERE c.active AND c.contact_type='cliente'
          AND COALESCE(c.metadata->>'wa4_technical_customer','false')<>'true'
          AND (regexp_replace(coalesce(c.phone,''),'[^0-9]','','g')=%s
            OR right(regexp_replace(coalesce(c.phone,''),'[^0-9]','','g'),11)=right(%s,11)
            OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=c.id AND a.kind='telefone'
              AND (a.normalized=%s OR right(a.normalized,11)=right(%s,11))))
        ORDER BY c.id LIMIT 5""", (digits, digits, digits, digits)).fetchall()


def _find_contacts_by_name(cur, literal):
    name = _reported_customer_name(literal)
    norm = _normalize_customer_key(name)
    if not norm or not re.search(r"[a-z0-9]", norm):
        return []
    key_sql = _lookup_key("c.name")
    commercial_sql = _lookup_key("c.commercial_name")
    return cur.execute(f"""SELECT c.id,c.name,c.phone,c.commercial_name,c.metadata
        FROM contacts c WHERE c.active AND c.contact_type='cliente'
          AND COALESCE(c.metadata->>'wa4_technical_customer','false')<>'true'
          AND ({key_sql}=%s OR {commercial_sql}=%s
            OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=c.id
              AND a.kind IN ('nome','comercial') AND a.normalized=%s))
        ORDER BY c.id LIMIT 5""", (norm, norm, norm)).fetchall()


def _resolve_wa4_customer(cur, literal, phone):
    if phone:
        rows = _find_contacts_by_phone(cur, phone)
        if len(rows) == 1:
            return {"status": "phone", "customer": rows[0], "candidates": rows}
        if len(rows) > 1:
            return {"status": "ambiguous", "customer": None, "candidates": rows}
    rows = _find_contacts_by_name(cur, literal)
    if len(rows) == 1:
        return {"status": "name", "customer": rows[0], "candidates": rows}
    if len(rows) > 1:
        return {"status": "ambiguous", "customer": None, "candidates": rows}
    return {"status": "not_found", "customer": None, "candidates": []}


def _assistant_outbox_add(outbox, sender, text, *, list_payload=None):
    if outbox is None or not text:
        return
    item = {"sender": str(sender), "chat_id": str(sender) + "@c.us", "text": str(text)}
    if isinstance(list_payload, dict):
        item["message_kind"] = "list"
        item["list_payload"] = list_payload
    else:
        item["message_kind"] = "text"
    outbox.append(item)


def _order_question_payload(order_number, kind):
    if kind == "pickup":
        title = f"Pedido #{order_number} · Como o cliente vai receber?"
        description = "Escolha Retirada ou Uber."
        section_title = "Entrega"
        rows = [
            {"title": "Retirada", "description": "Cliente retira na loja", "rowId": "pickup_retirada"},
            {"title": "Uber", "description": "Entrega por Uber", "rowId": "pickup_uber"},
        ]
        text = f"Pedido #{order_number}: como o cliente vai receber? Opções: Retirada ou Uber."
    else:
        title = f"Pedido #{order_number} · Forma de pagamento?"
        description = "Pagamento já confirmado. Escolha Pix ou Dinheiro para registrar."
        section_title = "Pagamento"
        rows = [
            {"title": "Pix", "description": "Pago no Pix", "rowId": "payment_pix"},
            {"title": "Dinheiro", "description": "Pago em dinheiro", "rowId": "payment_dinheiro"},
        ]
        text = (
            f"Pedido #{order_number}: qual a forma de pagamento? "
            "Pagamento já confirmado. Opções: Pix ou Dinheiro."
        )
    return text, {
        "message": {
            "title": title,
            "description": description,
            "footer": "Atual Peças · WhatsApp 4",
            "button": "Escolher",
            "sections": [{"title": section_title, "rows": rows}],
        }
    }


def _assistant_order_question_add(outbox, sender, order_number, kind):
    text, payload = _order_question_payload(order_number, kind)
    _assistant_outbox_add(outbox, sender, text, list_payload=payload)


def _order_metadata_update(cur, order_id, patch):
    cur.execute("""UPDATE customer_orders SET metadata=coalesce(metadata,'{}'::jsonb) || %s::jsonb,
        updated_at=now() WHERE id=%s""", (json.dumps(patch), order_id))


def _pending_order_question(cur, sender, pending_key, sent_key):
    if pending_key not in {"wa4_pickup_pending", "wa4_payment_pending"}:
        raise ValueError("pending_key inválida")
    if sent_key not in {"wa4_pickup_question_sent", "wa4_payment_question_sent"}:
        raise ValueError("sent_key inválida")
    return cur.execute(f"""SELECT o.id,o.order_number,o.metadata,cc.payment_method,
            cc.total_paid,cc.wa4_queue_id
        FROM customer_orders o
        JOIN customer_order_checkouts cc ON cc.order_id=o.id
        JOIN print_agent_queue q ON q.id=cc.wa4_queue_id AND q.sender=%s
        WHERE o.metadata->>'wa4_sender'=%s
          AND COALESCE(o.metadata->>'{pending_key}','false')='true'
          AND COALESCE(o.metadata->>'{sent_key}','false')='true'
          AND o.status<>'cancelado'
        ORDER BY o.updated_at DESC, o.id DESC
        LIMIT 1 FOR UPDATE OF o, cc""", (sender, sender)).fetchone()


def _handle_order_question_reply(cur, sender, reply, outbox):
    norm = _normalize_customer_key(reply)
    if not norm:
        return False
    pickup = _pending_order_question(
        cur, sender, "wa4_pickup_pending", "wa4_pickup_question_sent")
    if pickup:
        if re.search(r"\b(?:retirada|retirar|retira)\b", norm) or "cliente retira" in norm:
            choice, label, pickup_method, notes = "retirada", "Retirada", "cliente", "Retirada na loja"
        elif re.search(r"\buber\b", norm):
            choice, label, pickup_method, notes = "uber", "Uber", "uber", "Entrega por Uber"
        else:
            choice = None
        if choice:
            cur.execute("""UPDATE customer_order_checkouts SET pickup_method=%s,pickup_notes=%s
                WHERE order_id=%s""", (pickup_method, notes, pickup["id"]))
            meta = pickup["metadata"] or {}
            payment_pending = meta.get("wa4_payment_pending") in (True, "true")
            patch = {
                "wa4_pickup_pending": False,
                "wa4_pickup_question_sent": False,
                "wa4_pickup_choice": choice,
                "wa4_pickup_label": label,
            }
            if payment_pending:
                patch["wa4_payment_question_sent"] = True
            _order_metadata_update(cur, pickup["id"], patch)
            cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                VALUES ('wa4_order_pickup_updated','customer_order',%s,%s::jsonb)""",
                (pickup["id"], json.dumps({
                    "pickup_method": pickup_method, "choice": choice,
                    "sender": sender, "source": "wa4_assistant"})))
            if payment_pending:
                _assistant_order_question_add(outbox, sender, pickup["order_number"], "payment")
            else:
                _assistant_outbox_add(
                    outbox, sender,
                    f"Pedido #{pickup['order_number']} · {label} registrada. "
                    f"Pagamento já confirmado ({_payment_method_label(pickup.get('payment_method'))}).")
            return True
    payment = _pending_order_question(
        cur, sender, "wa4_payment_pending", "wa4_payment_question_sent")
    if payment:
        if re.search(r"\bpix\b", norm):
            choice, label = "pix", "Pix"
        elif re.search(r"\b(?:dinheiro|din|especie)\b", norm):
            choice, label = "dinheiro", "Dinheiro"
        else:
            choice = None
        if choice:
            _order_metadata_update(cur, payment["id"], {
                "wa4_payment_pending": False,
                "wa4_payment_question_sent": False,
                "wa4_payment_question_answered": True,
                "wa4_payment_choice": choice,
                "wa4_payment_label": label,
            })
            if choice == "pix":
                cur.execute("""UPDATE customer_order_checkouts SET payment_method='pix',
                    cash_received=NULL,cash_change=NULL WHERE order_id=%s""", (payment["id"],))
            else:
                cur.execute("""UPDATE customer_order_checkouts SET payment_method='dinheiro',
                    cash_received=total_paid,cash_change=0 WHERE order_id=%s""", (payment["id"],))
            cur.execute("""UPDATE print_agent_queue SET payload_snapshot=CASE
                WHEN payload_snapshot IS NULL THEN NULL
                ELSE jsonb_set(payload_snapshot,'{order,payment_method}',to_jsonb(%s::text),true)
                END WHERE order_id=%s""", (choice, payment["id"]))
            cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                VALUES ('wa4_order_payment_updated','customer_order',%s,%s::jsonb)""",
                (payment["id"], json.dumps({
                    "payment_method": choice, "sender": sender,
                    "source": "wa4_assistant"})))
            _assistant_outbox_add(
                outbox, sender,
                f"Pedido #{payment['order_number']} · Pagamento registrado: {label} "
                "(já considerado pago).")
            return True
    return False


def _update_pending_order_reported(cur, session, *, reported_name=None, reported_phone=None):
    order_id = session.get("order_id") if isinstance(session, dict) else None
    if not order_id or (not reported_name and not reported_phone):
        return
    cur.execute("""UPDATE customer_orders SET
        customer_name_snapshot=COALESCE(%s,customer_name_snapshot),
        customer_phone_snapshot=COALESCE(%s,customer_phone_snapshot),
        metadata=coalesce(metadata,'{}'::jsonb) || jsonb_build_object(
          'wa4_reported_name',COALESCE(%s::text,metadata->>'wa4_reported_name'),
          'wa4_reported_phone',COALESCE(%s::text,metadata->>'wa4_reported_phone')),
        updated_at=now()
        WHERE id=%s AND COALESCE(metadata->>'wa4_pending_customer','false')='true'""",
        (reported_name, reported_phone, reported_name, reported_phone, order_id))


def _relink_pending_orders_for_customer(cur, sender, customer, reported_name, phone=None,
                                         current_order_id=None):
    contact_id = str(customer["id"])
    target_norm = _normalize_customer_key(reported_name)
    phone_digits = re.sub(r"[^0-9]", "", str(phone or ""))
    rows = cur.execute("""SELECT id,order_number,customer_id,metadata FROM customer_orders
        WHERE metadata->>'wa4_pending_customer'='true' AND metadata->>'wa4_sender'=%s
        ORDER BY id FOR UPDATE""", (sender,)).fetchall()
    linked = 0
    for order in rows:
        meta = order["metadata"] or {}
        if current_order_id and str(order["id"]) == str(current_order_id):
            continue
        order_norm = _normalize_customer_key(meta.get("wa4_reported_name"))
        order_phone = re.sub(r"[^0-9]", "", str(meta.get("wa4_reported_phone") or ""))
        matches = (target_norm and order_norm == target_norm) or (
            phone_digits and order_phone and order_phone == phone_digits)
        if not matches:
            continue
        cur.execute("""UPDATE customer_orders SET customer_id=%s, updated_at=now(),
            metadata=coalesce(metadata,'{}'::jsonb) || jsonb_build_object(
              'wa4_pending_customer',false,'wa4_resolved_customer_id',%s::text,
              'wa4_resolved_customer_name',%s::text,
              'wa4_reported_phone',COALESCE(%s::text,metadata->>'wa4_reported_phone'))
            WHERE id=%s""",
            (contact_id, contact_id, customer["name"], phone or None, order["id"]))
        detail = {
            "queue_id": None, "order_number": order["order_number"],
            "reported_name": meta.get("wa4_reported_name"), "phone": phone or meta.get("wa4_reported_phone"),
            "customer_id": contact_id, "customer_name": customer["name"],
            "was_technical": True, "previous_customer_id": str(order["customer_id"]),
            "resolved_by_new_order": True,
        }
        cur.execute("""INSERT INTO customer_order_events(order_id,event_type,description,metadata)
            VALUES (%s,'cliente_associado',%s,%s::jsonb)""",
            (order["id"], f"Pedido associado ao cliente {customer['name']}", json.dumps(detail)))
        cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
            VALUES ('wa4_customer_resolved','customer_order',%s,%s::jsonb)""",
            (order["id"], json.dumps(detail)))
        linked += 1
    if target_norm:
        sessions = cur.execute("""SELECT id,reported_name FROM wa4_assistant_sessions
            WHERE sender=%s AND stage NOT IN ('resolved','dismissed') AND expires_at>now()
            FOR UPDATE""", (sender,)).fetchall()
        for session in sessions:
            if _normalize_customer_key(session["reported_name"]) == target_norm:
                cur.execute("""UPDATE wa4_assistant_sessions SET stage='resolved', customer_id=%s,
                    updated_at=now() WHERE id=%s""", (contact_id, session["id"]))
    return linked


def _create_assistant_session(cur, sender, queue_id, order_id, reported_name, reported_phone,
                              stage, customer_id, candidate_ids, prompt, outbox):
    cur.execute("""UPDATE wa4_assistant_sessions SET stage='dismissed',
        last_reply=COALESCE(last_reply,'') || ' [substituída por novo pedido]', updated_at=now()
        WHERE sender=%s AND stage NOT IN ('resolved','dismissed') AND expires_at>now()""",
        (sender,))
    row = cur.execute("""INSERT INTO wa4_assistant_sessions
        (sender,queue_id,order_id,reported_name,reported_phone,customer_id,stage,
         candidate_ids,expires_at,last_prompt,updated_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,now()+(%s * interval '1 minute'),%s,now())
        RETURNING id""",
        (sender, queue_id, order_id, reported_name, reported_phone or None,
         customer_id, stage, json.dumps([str(item["id"]) for item in (candidate_ids or [])]),
         ASSISTANT_SESSION_MINUTES, prompt)).fetchone()
    session_id = row["id"] if row else None
    _assistant_outbox_add(outbox, sender, prompt)
    if outbox and session_id is not None:
        outbox[-1]["session_id"] = session_id
    return session_id


def _active_assistant_session(cur, sender):
    return cur.execute("""SELECT * FROM wa4_assistant_sessions
        WHERE sender=%s AND stage NOT IN ('resolved','dismissed') AND expires_at>now()
        ORDER BY id DESC LIMIT 1 FOR UPDATE""", (sender,)).fetchone()


def _update_session_reply(cur, session, stage, reply_text=None, reported_name=None, reported_phone=None):
    cur.execute("""UPDATE wa4_assistant_sessions SET
        stage=%s, attempts=attempts+1, last_reply=COALESCE(%s,last_reply),
        reported_name=COALESCE(%s,reported_name), reported_phone=COALESCE(%s,reported_phone),
        updated_at=now() WHERE id=%s""",
        (stage, (reply_text or "")[:500] or None, reported_name, reported_phone, session["id"]))
    _update_pending_order_reported(cur, session, reported_name=reported_name,
                                   reported_phone=reported_phone)


def _resolve_session_to_customer(cur, session, customer, outbox, *, phone=None, reply=None,
                                 prompt=None, reported_name=None):
    contact_id = str(customer["id"])
    original_name = str(session["reported_name"] or "").strip()
    effective_name = str(reported_name or original_name).strip()
    names = {name for name in (original_name, effective_name) if name}
    for name in names:
        _add_contact_alias(cur, contact_id, "nome", name, source="wa4", created_by="Assistente WA4")
    if phone:
        _add_contact_alias(cur, contact_id, "telefone", phone, source="wa4", created_by="Assistente WA4")
    _mark_contact_verified(cur, contact_id, session["sender"])
    resolved_phone = phone or None
    phone_digits = re.sub(r"[^0-9]", "", str(resolved_phone or ""))
    target_norms = {_normalize_customer_key(name) for name in names}
    target_norms.discard("")
    order_rows = {}
    current_order_id = str(session["order_id"]) if session.get("order_id") else None
    if session.get("order_id"):
        order = cur.execute("""SELECT id,order_number,customer_id,metadata FROM customer_orders
            WHERE id=%s FOR UPDATE""", (session["order_id"],)).fetchone()
        if order:
            order_rows[str(order["id"])] = order
    pending_rows = cur.execute("""SELECT id,order_number,customer_id,metadata FROM customer_orders
        WHERE metadata->>'wa4_pending_customer'='true' AND metadata->>'wa4_sender'=%s
        ORDER BY id FOR UPDATE""", (session["sender"],)).fetchall()
    for order in pending_rows:
        order_rows[str(order["id"])] = order
    for key, order in order_rows.items():
        meta = order["metadata"] or {}
        order_norm = _normalize_customer_key(meta.get("wa4_reported_name"))
        order_phone = re.sub(r"[^0-9]", "", str(meta.get("wa4_reported_phone") or ""))
        is_current = key == current_order_id
        matches_pending = (meta.get("wa4_pending_customer") is True and (
            (order_norm and order_norm in target_norms) or
            (phone_digits and order_phone and order_phone == phone_digits)))
        if not (is_current or matches_pending):
            continue
        was_technical = bool(meta.get("wa4_pending_customer") is True
                             or str(order["customer_id"]) != contact_id)
        if str(order["customer_id"]) != contact_id or meta.get("wa4_pending_customer") is True:
            cur.execute("""UPDATE customer_orders SET customer_id=%s, updated_at=now(),
                metadata=coalesce(metadata,'{}'::jsonb) || jsonb_build_object(
                  'wa4_pending_customer',false,'wa4_resolved_customer_id',%s::text,
                  'wa4_resolved_customer_name',%s::text,
                  'wa4_reported_name',COALESCE(%s::text,metadata->>'wa4_reported_name'),
                  'wa4_reported_phone',COALESCE(%s::text,metadata->>'wa4_reported_phone'))
                WHERE id=%s""",
                (contact_id, contact_id, customer["name"], reported_name, resolved_phone,
                 order["id"]))
        detail = {
            "queue_id": session["queue_id"], "order_number": order["order_number"],
            "reported_name": reported_name or original_name,
            "phone": resolved_phone or meta.get("wa4_reported_phone") or session.get("reported_phone"),
            "customer_id": contact_id, "customer_name": customer["name"],
            "was_technical": was_technical,
            "previous_customer_id": str(order["customer_id"]),
        }
        if was_technical:
            cur.execute("""INSERT INTO customer_order_events(order_id,event_type,description,metadata)
                VALUES (%s,'cliente_associado',%s,%s::jsonb)""",
                (order["id"], f"Pedido associado ao cliente {customer['name']}", json.dumps(detail)))
        cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
            VALUES ('wa4_customer_resolved','customer_order',%s,%s::jsonb)""",
            (order["id"], json.dumps(detail)))
    cur.execute("""UPDATE wa4_assistant_sessions SET stage='resolved', customer_id=%s,
        reported_name=COALESCE(%s,reported_name), reported_phone=COALESCE(%s,reported_phone),
        attempts=attempts+1, last_reply=COALESCE(%s,last_reply), updated_at=now() WHERE id=%s""",
        (contact_id, reported_name, resolved_phone, (reply or "")[:500] or None, session["id"]))
    if target_norms:
        others = cur.execute("""SELECT id,reported_name FROM wa4_assistant_sessions
            WHERE sender=%s AND id<>%s AND stage NOT IN ('resolved','dismissed') AND expires_at>now()
            FOR UPDATE""", (session["sender"], session["id"])).fetchall()
        for other in others:
            if _normalize_customer_key(other["reported_name"]) in target_norms:
                cur.execute("""UPDATE wa4_assistant_sessions SET stage='resolved', customer_id=%s,
                    updated_at=now() WHERE id=%s""", (contact_id, other["id"]))
    last4 = re.sub(r"[^0-9]", "", str(customer.get("phone") or resolved_phone or ""))[-4:]
    message = prompt or PROMPT_ASSOCIATED.format(name=customer["name"], last4=last4 or "----")
    _assistant_outbox_add(outbox, session["sender"], message)


def _handle_assistant_reply(cur, sender, text, outbox, now_ts=None, message_id=None):
    reply = str(text or "").strip()

    def handled(session_id=None):
        if message_id:
            cur.execute("""INSERT INTO wa4_assistant_messages
                (message_id,sender,session_id,reply_text) VALUES (%s,%s,%s,%s)
                ON CONFLICT (message_id) DO NOTHING""",
                (str(message_id)[:240], sender, session_id, reply[:500] or None))
        return True

    if not reply:
        return False
    if _handle_order_question_reply(cur, sender, reply, outbox):
        return handled(None)
    norm = _normalize_customer_key(reply)
    session = _active_assistant_session(cur, sender)
    if not session:
        if norm in {"1", "um"}:
            recent = cur.execute("""SELECT id FROM wa4_assistant_sessions
                WHERE sender=%s AND created_at > now() - interval '20 minutes'
                ORDER BY id DESC LIMIT 1""", (sender,)).fetchone()
            if recent:
                return handled(recent["id"])
        return False
    digits = re.sub(r"[^0-9]", "", reply)
    is_phone = (10 <= len(digits) <= 15 and
                bool(re.fullmatch(r"[0-9\s()+.-]+", reply)))
    is_one = norm in {"1", "sim", "s", "confirmar", "confirmo", "ok"}
    is_cancel = norm in {"cancelar", "cancela", "nao", "0"}
    stage = session["stage"]

    def dismiss_without_phone():
        _update_session_reply(cur, session, "dismissed", reply)
        return handled(session["id"])

    def handle_phone(value):
        rows = _find_contacts_by_phone(cur, value)
        if len(rows) == 1:
            _resolve_session_to_customer(cur, session, rows[0], outbox, phone=value, reply=reply)
        elif len(rows) > 1:
            _update_session_reply(cur, session, stage, reply, reported_phone=value)
            _assistant_outbox_add(outbox, sender, PROMPT_PHONE_MULTIPLE)
        else:
            _update_session_reply(cur, session, stage, reply, reported_phone=value)
            _assistant_outbox_add(outbox, sender,
                PROMPT_PHONE_NOT_FOUND if stage in {"not_found", "ambiguous"} else PROMPT_ASK_PHONE)
        return handled(session["id"])

    if stage in {"not_found", "ambiguous"}:
        if not is_one and (is_phone or 10 <= len(digits) <= 15):
            return handle_phone(digits)
        if is_one or is_cancel or norm in {"sem telefone", "imprimir"}:
            return dismiss_without_phone()
        return False

    if stage == "confirm_client":
        if is_one:
            customer = cur.execute("""SELECT id,name,phone,commercial_name,metadata FROM contacts
                WHERE id=%s AND active FOR SHARE""", (session["customer_id"],)).fetchone()
            if customer:
                _resolve_session_to_customer(cur, session, customer, outbox, reply=reply,
                                             prompt=PROMPT_CONFIRMED)
            else:
                _update_session_reply(cur, session, "dismissed", reply)
            return handled(session["id"])
        if norm in {"2", "corrigir", "alterar", "nome"}:
            _update_session_reply(cur, session, "awaiting_name", reply)
            _assistant_outbox_add(outbox, sender, PROMPT_ASK_NAME)
            return handled(session["id"])
        if norm in {"3", "telefone", "informar telefone"}:
            _update_session_reply(cur, session, "awaiting_phone", reply)
            _assistant_outbox_add(outbox, sender, PROMPT_ASK_PHONE)
            return handled(session["id"])
        if is_phone or 10 <= len(digits) <= 15:
            return handle_phone(digits)
        if is_cancel:
            return dismiss_without_phone()
        return False

    if stage in {"awaiting_phone", "awaiting_name"}:
        if is_cancel:
            return dismiss_without_phone()
        if is_one and (stage == "awaiting_phone" or norm == "1"):
            return dismiss_without_phone()
        if is_phone or (stage == "awaiting_phone" and 10 <= len(digits) <= 15):
            return handle_phone(digits)
        if stage == "awaiting_name":
            resolution = _resolve_wa4_customer(cur, reply, None)
            if resolution["status"] == "name":
                _resolve_session_to_customer(cur, session, resolution["customer"], outbox,
                                             reply=reply, reported_name=reply)
            elif resolution["status"] == "ambiguous":
                _update_session_reply(cur, session, "awaiting_phone", reply, reported_name=reply)
                _assistant_outbox_add(outbox, sender, PROMPT_NAME_MULTIPLE)
            else:
                _update_session_reply(cur, session, "awaiting_phone", reply, reported_name=reply)
                _assistant_outbox_add(outbox, sender, PROMPT_NAME_NOT_FOUND)
            return handled(session["id"])
        if stage == "awaiting_phone":
            _update_session_reply(cur, session, "awaiting_phone", reply)
            _assistant_outbox_add(outbox, sender, PROMPT_ASK_PHONE)
            return handled(session["id"])
        return False
    return False


def _require_wa4_intake(entry):
    # The database stamps provenance at insertion. Commercial origin is independent.
    key = entry.get("message_id")
    stamp = entry.get("message_occurred_at")
    if (entry.get("wa4_intake") is not True
            or not isinstance(key, str) or not key.strip() or len(key) >= 240
            or not re.fullmatch(r"[1-9][0-9]{9,14}", entry.get("sender") or "")
            or not isinstance(stamp, datetime) or stamp.utcoffset() is None
            or not (entry.get("message_text") or "").strip()
            or entry.get("wa4_review") not in {None, _MISSING_PRODUCT, "Conferir cliente, itens, preço ou vínculo"}):
        raise HTTPException(409, "Entrada WA4 sem prova suficiente. Mantenha em conferência na fila.")


def _customer_for_list(cur, literal, phone):
    wrapper = re.fullmatch(r"d[oa]\s+(.{2,150}?)\s+recebido\s+e\s+organizado", literal, re.I)
    name = wrapper[1].strip() if wrapper else literal
    key = _lookup_key('%s')
    rows = cur.execute(f"""SELECT id,
        ({_lookup_key('name')}={key} OR {_lookup_key('commercial_name')}={key}) AS target,
        ({_lookup_key('name')}={key} OR {_lookup_key('commercial_name')}={key}) AS literal,
        regexp_replace(coalesce(phone,''),'[^0-9]','','g') AS digits
        FROM contacts WHERE active AND contact_type='cliente'
        AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'
        AND ({_lookup_key('name')} IN ({key},{key}) OR
             {_lookup_key('commercial_name')} IN ({key},{key}))
        LIMIT 2 FOR SHARE""", (name,name,literal,literal,name,literal,name,literal)).fetchall()
    if (not re.search('[a-z0-9]', name, re.I) or len(rows) != 1 or not rows[0]['target']
            or (wrapper and rows[0]['literal'])
            or (phone and rows[0]['digits'] != phone)):
        raise HTTPException(409, "Conferir nome e telefone do cliente")
    return rows


def _variant(text):
    value = ' '.join(text.casefold().split())
    if re.match(r'^(frontal|tela) ', value):
        value = re.sub(r'^frontal ', 'tela ', value)
        value = re.sub(r'[/ ]([sc])\s*/\s*aro\b',
                       lambda m: ' sem aro' if m[1]=='s' else ' com aro', value)
        value = re.sub(r'^tela (?:mt|motorola(?: moto)?|moto) (?=[a-z]\d+\w*\b)',
                       'tela motorola ', value)
        return value
    if value.startswith('cabo '):
        # Keep connector, length and any other qualifiers in order.
        m = re.fullmatch(r'cabo (?:usb )?(?:(\w+) )?(tipo [a-z] \d+m)(?: (\w+))?', value)
        if m and bool(m[1]) != bool(m[3]) and (m[1] or m[3]) != 'usb':
            return 'cabo usb ' + m[2] + ' ' + (m[1] or m[3])
    return value


def _list_products(cur, lines):
    # One snapshot per list. Resolve ambiguity before price or availability.
    catalog = cur.execute("""SELECT id,name,sku,product_code,active FROM products""").fetchall()
    index = {}
    for row in catalog:
        for field in ('name','sku','product_code'):
            if row[field]:
                key = _variant(row[field]) if field=='name' else row[field].strip().casefold()
                index.setdefault(key, {})[row['id']] = row
                if field == 'name' and re.match(r'^tela \w+ a\d{2}s?\b', key):
                    short = 'tela ' + key.split(' ', 2)[2]
                    index.setdefault(short, {})[row['id']] = row
    result = []
    for _, description, _ in lines:
        matches = index.get(description.casefold(), {}) | index.get(_variant(description), {})
        if not matches:
            raise HTTPException(409, _MISSING_PRODUCT)
        if len(matches)!=1 or not next(iter(matches.values()))['active']:
            raise HTTPException(409, "Conferir variante e codigo ativo")
        row = next(iter(matches.values()))
        if (re.match(r'^tela a\d{2}s?\b', _variant(description))
                and _variant(row['name']) != _variant(description)
                and not _variant(row['name']).startswith('tela samsung ')
                and description.casefold() not in {(row[k] or '').casefold() for k in ('sku','product_code')}):
            raise HTTPException(409, _MISSING_PRODUCT)
        result.append(row)
    return result


def _guard_list(cur, entry, customer, items, lines, allow_repeat=False, customer_key=None):
    totals = {}
    for item, (quantity, _, price) in zip(items, lines, strict=True):
        key = str(item.product_id), int(price * 100)
        totals[key] = totals.get(key, 0) + quantity
    shape = sorted((sku, cents, qty) for (sku,cents),qty in totals.items())
    signature = _token_hash(json.dumps([str(customer_key or customer), shape]))
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (signature,))
    if not allow_repeat and cur.execute("""SELECT 1 FROM customer_orders WHERE customer_id=%s
        AND metadata->>'wa4_list_v1'=%s LIMIT 1""", (customer,signature)).fetchone():
        raise HTTPException(409, _REPEAT_LIST)
    # Include retained pre-upgrade messages, even unresolved ones.
    raw = ' '.join(entry['message_text'].split()).casefold()
    if not allow_repeat and cur.execute("""SELECT 1 FROM print_agent_queue WHERE id<>%s AND sender=%s
        AND wa4_review IS DISTINCT FROM %s AND wa4_review IS DISTINCT FROM %s
        AND lower(trim(regexp_replace(message_text,'[[:space:]]+',' ','g')))=%s LIMIT 1""",
        (entry['id'],entry['sender'],_TEST_REVIEW,_DUPLICATE_REVIEW,raw)).fetchone():
        raise HTTPException(409, _REPEAT_LIST)
    return signature


_REPEAT_LIST = "Possivel lista repetida. Conferir venda e usar pedido numerado."


def _mark_admin_test_order(cur, order_id, sender):
    if _is_admin_test_sender(sender):
        cur.execute("""UPDATE customer_orders SET metadata=coalesce(metadata,'{}'::jsonb)
            || jsonb_build_object('admin_test', true, 'admin_test_sender', %s::text) WHERE id=%s""",
            (phone_number(sender) or sender, order_id))


def _register_text_order(cur, queue_id, selected_origin, operator, automatic=False, selected_payment=None, *, proof=None, pending_intake=False, assistant_outbox=None):
    from .main import CustomerOrderIn, CustomerOrderItemIn, _create_customer_order, _wa4_linked
    from . import operational_catalog

    entry = cur.execute("""SELECT * FROM print_agent_queue
        WHERE id=%s AND message_id IS NOT NULL FOR UPDATE""", (queue_id,)).fetchone()
    if not entry:
        raise HTTPException(404, "Mensagem do WhatsApp 4 não encontrada")
    if entry["order_id"]:
        return {"order_id": entry["order_id"], "queue_id": queue_id}
    _require_wa4_intake(entry)
    if not automatic and (entry["sender"] in win.read(cur,win.SIMULATIONS) or entry["sender"] in _test_senders()):
        raise HTTPException(409, "Remetente exclusivo de teste")
    if not automatic and entry["sender"] not in load_settings(cur).senders:
        raise HTTPException(409, "Confirme o remetente autorizado na fila WA4")
    name, declared_origin, lines, customer_phone, order_number, declared_payment = parse_text_order(entry["message_text"])
    if not order_number and (not automatic or proof != (queue_id, entry["sender"], entry["message_id"])):
        raise HTTPException(409, "Conferir continuidade da entrada sem número")
    if selected_origin and declared_origin and selected_origin != declared_origin:
        raise HTTPException(422, "A origem escolhida difere da mensagem")
    origin = declared_origin or selected_origin
    if selected_payment and declared_payment and selected_payment != declared_payment:
        raise HTTPException(422, "A forma de pagamento escolhida difere da mensagem")
    # Em pedidos numerados já pagos, palavras de pagamento na mensagem são
    # apenas anotação da vendedora; não podem bloquear o vínculo do pedido.
    payment = selected_payment or (declared_payment if not (automatic and order_number) else None)
    if payment == "nao_informado" and (order_number or not automatic or not entry.get("wa4_key_hash")):
        raise HTTPException(409, "Conferir pagamento declarado")
    if not payment and not order_number and not pending_intake:
        raise HTTPException(409, "Confirme o pagamento")
    if pending_intake and (order_number or payment or not entry.get("wa4_key_hash")):
        raise HTTPException(409, "Conferir entrada")
    if operational_catalog.configured():
        raise HTTPException(409, "Confira o pedido manualmente no catálogo operacional")
    pending_customer = False
    assistant_stage = None
    assistant_candidates = []
    matched_by = None
    reported_name = _reported_customer_name(name)
    if order_number:
        customers = cur.execute(f"""SELECT id FROM contacts WHERE active AND contact_type='cliente'
            AND COALESCE(metadata->>'wa4_technical_customer','false')<>'true'
            AND (({_lookup_key('name')}={_lookup_key('%s')} OR
                  {_lookup_key('commercial_name')}={_lookup_key('%s')})
                 AND (%s::text IS NULL OR
                      right(regexp_replace(coalesce(phone,''), '[^0-9]', '', 'g'), 11)=right(%s,11)))
            LIMIT 2 FOR SHARE""", (name, name, customer_phone, customer_phone)).fetchall()
        if len(customers) != 1:
            raise HTTPException(409, "Confira o cliente no cadastro. O nome precisa identificar um único cliente ativo.")
    else:
        if automatic and not pending_intake:
            resolution = _resolve_wa4_customer(cur, name, customer_phone)
            assistant_candidates = resolution.get("candidates") or []
            if resolution["status"] in {"phone", "name"}:
                customers = [resolution["customer"]]
                matched_by = resolution["status"]
            else:
                customers = [_technical_customer(cur)]
                pending_customer = True
                assistant_stage = "ambiguous" if resolution["status"] == "ambiguous" else "not_found"
        else:
            customers = _customer_for_list(cur, name, customer_phone)
        resolved = _list_products(cur, lines)
    items = []
    for number, (quantity, description, price) in enumerate(lines, 1):
        if not order_number:
            products = [resolved[number-1]]
        else:
            products = cur.execute(f"""SELECT p.id,p.active FROM products p
                WHERE {_lookup_key('p.name')}={_lookup_key('%s')}
                   OR lower(p.product_code)=lower(%s) OR lower(p.sku)=lower(%s)
                ORDER BY p.id LIMIT 2""", (description, description, description)).fetchall()
        if len(products) > 1 or (products and not products[0]["active"]):
            raise HTTPException(409, f"Confira o item {number}. Use o código de um produto ativo do catálogo.")
        if products:
            items.append(CustomerOrderItemIn(product_id=products[0]["id"], quantity=quantity))
        elif entry["message_id"]:
            raise HTTPException(409, _MISSING_PRODUCT)
        elif len(description) > 220:
            raise HTTPException(422, f"A descrição do item {number} excede 220 caracteres.")
        else:
            items.append(CustomerOrderItemIn(product_name=description, quantity=quantity, unit_price=price))
    if not order_number:
        guard_key = (f"pending:{_normalize_customer_key(reported_name)}"
                     if pending_customer else None)
        signature = _guard_list(cur, entry, customers[0]["id"], items, lines,
                                allow_repeat=_is_admin_test_sender(entry["sender"]),
                                customer_key=guard_key)
        product_ids = sorted({str(item.product_id) for item in items if item.product_id})
        current_prices = {
            row["id"]: row["price"] for row in cur.execute("""SELECT id,price,name,sku,product_code FROM products
                WHERE id=ANY(%s::uuid[]) AND active AND (availability_label IS NULL OR lower(availability_label) IN ('disponível','disponivel')) ORDER BY id FOR NO KEY UPDATE""", (product_ids,)).fetchall()
            if any(all(old[k]==row[k] for k in ("id","name","sku","product_code")) for old in resolved)
        } if product_ids else {}
        for number, (item, (_, _, price)) in enumerate(zip(items, lines, strict=True), 1):
            if item.product_id and current_prices.get(item.product_id) != price:
                raise HTTPException(409, f"Confira o valor ou a situação do item {number} no catálogo.")
    if order_number:
        order = cur.execute("""SELECT id,status,sale_origin,metadata FROM customer_orders
            WHERE order_number=%s AND customer_id=%s FOR NO KEY UPDATE""",
            (order_number, customers[0]["id"])).fetchone()
        if order and not origin:
            origin = order["sale_origin"]
        if not order or order["status"] != "pronto" or order["sale_origin"] not in {None, origin}:
            raise HTTPException(409, "Confira o número do pedido, o cliente e a origem na fila")
        tracking = order["metadata"] or {}
        if (tracking.get("inventory_tracking_version") != 1
                or _wa4_linked(cur, order["id"], tracking)):
            raise HTTPException(409, "Confira o histórico de estoque e o vínculo anterior do pedido")
        checkout = cur.execute("SELECT payment_method,total_paid FROM customer_order_checkouts WHERE order_id=%s FOR UPDATE",
                               (order["id"],)).fetchone()
        if (not checkout or not checkout.get("payment_method")
                or checkout["total_paid"] != sum(quantity * price for quantity, _, price in lines)
                or (payment and checkout["payment_method"] != payment)):
            raise HTTPException(409, "O pedido existente precisa ter pagamento confirmado")
        # Validate and debit the same locked rows. A partial debit must never mark
        # the entire order as posted or consume the remaining reservations.
        paid_items = cur.execute("""SELECT id,product_id,quantity,status,unit_price_paid_snapshot
            FROM customer_order_items WHERE order_id=%s
            ORDER BY product_id,id FOR UPDATE""", (order["id"],)).fetchall()
        paid_items = [row for row in paid_items if row["status"] not in {"cancelado", "indisponivel"}]
        stored = {}
        for row in paid_items:
            if (row["status"] != "pronto" or not row["product_id"]
                    or row["unit_price_paid_snapshot"] is None or row["quantity"] <= 0):
                raise HTTPException(409, "Confira a liberação, o pagamento e o produto de todos os itens")
            key = (row["product_id"], row["unit_price_paid_snapshot"])
            stored[key] = stored.get(key, Decimal("0")) + row["quantity"]
        expected = {}
        for item, (_, _, price) in zip(items, lines, strict=True):
            key = (item.product_id, price)
            expected[key] = expected.get(key, Decimal("0")) + item.quantity
        if not stored or stored != expected:
            raise HTTPException(409, "Os itens da mensagem não coincidem com os itens registrados no pedido")
        if cur.execute("SELECT 1 FROM print_agent_queue WHERE order_id=%s", (order["id"],)).fetchone():
            raise HTTPException(409, "Esse pedido já foi vinculado na fila")
        if cur.execute(
                """SELECT 1 FROM audit_events WHERE event_type='order_stock_outflow'
                   AND payload->>'order_id'=%s LIMIT 1""", (str(order["id"]),)).fetchone():
            raise HTTPException(409, "Confira a baixa anterior antes de vincular o pedido")
        if not origin:
            raise HTTPException(409, "Confirme a origem comercial")
        associate_message(cur, queue_id, order["id"], origin, operator)
        _stage_whatsapp_stock(cur, order["id"], paid_items)
        _mark_admin_test_order(cur, order["id"], entry["sender"])
        entry.update(order_id=order["id"], sale_origin=origin)
        _save_coupon_snapshot(cur, entry, operator)
        return {"order_id": order["id"], "queue_id": queue_id}
    payload = CustomerOrderIn(customer_id=customers[0]["id"], source="whatsapp",
                              sale_origin=origin, **({"print_message_origin": origin} if origin else {}),
                              print_message_id=queue_id, items=items)
    flags = {"pending_intake": True} if pending_intake else {"paid_print_intake": True}
    order = _create_customer_order(payload, operator, connection=cur, **flags)
    cur.execute("""UPDATE customer_orders SET metadata=coalesce(metadata,'{}'::jsonb)
        || jsonb_build_object('wa4_list_v1',%s::text) WHERE id=%s""", (signature, order["id"]))
    if pending_customer:
        reported_phone_value = customer_phone or "Não informado"
        cur.execute("""UPDATE customer_orders SET customer_name_snapshot=%s, customer_phone_snapshot=%s,
            customer_commercial_name_snapshot=NULL,
            metadata=coalesce(metadata,'{}'::jsonb) || jsonb_build_object(
              'wa4_pending_customer',true,'wa4_reported_name',%s::text,
              'wa4_reported_phone',%s::text,'wa4_pending_reason',%s::text,
              'wa4_sender',%s::text,'wa4_sender_id',%s::text) WHERE id=%s""",
            (reported_name, reported_phone_value, reported_name, customer_phone,
             assistant_stage, entry["sender"], entry["sender"], order["id"]))
        order["customer_name_snapshot"] = reported_name
        order["customer_phone_snapshot"] = reported_phone_value
        order["customer_commercial_name_snapshot"] = None
    if pending_intake:
        return {"order_id": order["id"], "queue_id": queue_id}
    _confirm_paid_print_order(cur, order, payment, operator, automatic, queue_id)
    _mark_admin_test_order(cur, order["id"], entry["sender"])
    entry.update(order_id=order["id"], sale_origin=origin)
    _save_coupon_snapshot(cur, entry, operator)
    if automatic and assistant_outbox is not None:
        if pending_customer:
            _create_assistant_session(cur, entry["sender"], queue_id, order["id"],
                                      reported_name, customer_phone, assistant_stage,
                                      None, assistant_candidates, PROMPT_NOT_FOUND, assistant_outbox)
        elif matched_by == "name" and not _contact_is_verified(customers[0]):
            last4 = re.sub(r"[^0-9]", "", str(customers[0].get("phone") or ""))[-4:]
            prompt = PROMPT_CONFIRM_CLIENT.format(name=customers[0]["name"], last4=last4 or "----")
            _create_assistant_session(cur, entry["sender"], queue_id, order["id"],
                                      reported_name, customer_phone, "confirm_client",
                                      customers[0]["id"], assistant_candidates, prompt, assistant_outbox)
        elif matched_by in {"phone", "name"}:
            _add_contact_alias(cur, customers[0]["id"], "nome", reported_name)
            if matched_by == "phone":
                _mark_contact_verified(cur, customers[0]["id"], entry["sender"])
                if customer_phone:
                    _add_contact_alias(cur, customers[0]["id"], "telefone", customer_phone)
            _relink_pending_orders_for_customer(
                cur, entry["sender"], customers[0], reported_name, customer_phone, order["id"])
        if not order_number:
            payment_pending = payment not in {"pix", "dinheiro"}
            number_row = cur.execute(
                "SELECT order_number FROM customer_orders WHERE id=%s", (order["id"],)).fetchone()
            question_number = number_row["order_number"] if number_row else order.get("order_number")
            _order_metadata_update(cur, order["id"], {
                "wa4_sender": entry["sender"],
                "wa4_pickup_pending": True,
                "wa4_pickup_question_sent": True,
                "wa4_payment_pending": payment_pending,
                "wa4_payment_question_sent": False,
            })
            _assistant_order_question_add(
                assistant_outbox, entry["sender"], question_number, "pickup")
    return {"order_id": order["id"], "queue_id": queue_id}


@router.post("/queue/{queue_id}/register-text")
def register_text_order(queue_id: int, payload: TextOrderOrigin, request: Request):
    from .main import _invalidate_product_caches, _panel_has

    if not _panel_has(request, "orders:deliver"):
        raise HTTPException(403, "Esta ação exige acesso à confirmação de pagamento")
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        order = _register_text_order(cur, queue_id, payload.origin, actor(request),
                                     selected_payment=payload.payment_method)
    _invalidate_product_caches()
    return order


def _stage_whatsapp_stock(cur, order_id, items):
    """Post each paid WhatsApp 4 line to physical inventory once."""
    from .main import refresh_order_reservation_state

    row = cur.execute("SELECT metadata FROM customer_orders WHERE id=%s FOR UPDATE", (order_id,)).fetchone()
    if (row["metadata"] or {}).get("paid_print_stock_applied") is True:
        return []
    product_ids = sorted({str(item["product_id"]) for item in items if item["product_id"]})
    balances = {str(product["id"]): product for product in cur.execute(
        """SELECT id,stock_quantity,stock_counted_at FROM products
           WHERE id=ANY(%s::uuid[]) ORDER BY id FOR UPDATE""", (product_ids,)
    ).fetchall()} if product_ids else {}
    if len(balances) != len(product_ids):
        raise HTTPException(409, "Um produto do pedido não está no estoque")
    effects = []
    grouped = {}
    for line in items:
        sku = line["product_id"]
        if sku not in grouped:
            grouped[sku] = dict(line, quantity=Decimal("0"), line_ids=[])
        grouped[sku]["quantity"] += Decimal(str(line["quantity"]))
        grouped[sku]["line_ids"].append(str(line["id"]))
    for item in grouped.values():
        if item["product_id"] is None:
            continue
        product_id = str(item["product_id"])
        balance = balances[product_id]
        initialized = not balance["stock_counted_at"]
        previous = Decimal("0") if initialized else Decimal(str(balance["stock_quantity"] or 0))
        quantity = Decimal(str(item["quantity"]))
        remaining = previous - quantity
        balance.update(stock_quantity=remaining, stock_counted_at=True)
        cur.execute("""UPDATE products SET stock_quantity=%s,stock_counted_at=COALESCE(stock_counted_at,now()),
            updated_at=now() WHERE id=%s""", (remaining, item["product_id"]))
        effect = {"product_id": product_id, "order_id": str(order_id), "order_item_id": str(item["id"]),
                  "quantity": str(quantity), "previous_quantity": str(previous), "new_quantity": str(remaining),
                  "opening_balance_initialized": initialized, "order_item_ids": item["line_ids"], "source": "whatsapp4"}
        effects.append(effect)
        cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
            VALUES ('order_stock_outflow','product',%s,%s::jsonb)""", (item["product_id"], json.dumps(effect)))
    cur.execute("""UPDATE customer_order_stock_reservations SET status='consumed',consumed_at=now(),updated_at=now()
        WHERE order_id=%s AND status='active'""", (order_id,))
    refresh_order_reservation_state(cur, order_id)
    cur.execute("""UPDATE customer_orders SET updated_at=now(),
        metadata=metadata || '{"paid_print_stock_applied":true}'::jsonb WHERE id=%s""", (order_id,))
    return effects


def _confirm_paid_print_order(cur, order, payment, operator, automatic, queue_id):
    order_id = order["id"]
    items = cur.execute("""SELECT id,product_id,quantity,unit_price_snapshot FROM customer_order_items
        WHERE order_id=%s ORDER BY product_id,id FOR UPDATE""", (order_id,)).fetchall()
    total = sum((item["quantity"] * item["unit_price_snapshot"] for item in items), Decimal("0"))
    cash = total if payment == "dinheiro" else None
    cur.execute("""INSERT INTO customer_order_checkouts
        (order_id,pickup_method,recipient_name,pickup_notes,payment_method,total_paid,cash_received,cash_change,wa4_queue_id)
        VALUES (%s,'outro',%s,'Retirada/entrega a definir',%s,%s,%s,%s,%s)""",
        (order_id, order["customer_name_snapshot"], payment, total, cash, Decimal("0") if cash is not None else None, queue_id))
    effects = _stage_whatsapp_stock(cur, order_id, items)
    cur.execute("""UPDATE customer_order_items SET status='pronto',
        unit_price_paid_snapshot=unit_price_snapshot,updated_at=now() WHERE order_id=%s""", (order_id,))
    detail = {"payment_method": payment, "total_paid": str(total), "stock_outflows": effects,
              "confirmed_by": operator, "paid_message": automatic}
    cur.execute("UPDATE customer_orders SET status='pronto',updated_at=now() WHERE id=%s", (order_id,))
    cur.execute("""INSERT INTO customer_order_events(order_id,event_type,old_status,new_status,description,created_by,metadata)
        VALUES (%s,'pagamento_confirmado','solicitado','pronto',
        'Pagamento informado na fila do WhatsApp 4',%s,%s::jsonb)""", (order_id, operator, json.dumps(detail)))
    cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
        VALUES ('order_payment_confirmed','customer_order',%s,%s::jsonb)""", (order_id, json.dumps(detail)))


def _try_receiver_lock(conn):
    return conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (RECEIVER_SYNC_LOCK,)).fetchone()[0]


def _dispatch_assistant_outbox(limit=20):
    rows = []
    with _db() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            with conn.transaction():
                cur.execute("""UPDATE wa4_assistant_outbox SET status='pending', updated_at=now()
                    WHERE status='sending' AND updated_at < now() - interval '2 minutes'""")
                cur.execute("""UPDATE wa4_assistant_outbox SET status='failed',
                    last_error='expirada sem envio', updated_at=now()
                    WHERE status='pending' AND created_at <= now() - interval '20 minutes'""")
                rows = cur.execute("""SELECT id,sender,chat_id,text,attempts,message_kind,list_payload
                    FROM wa4_assistant_outbox
                    WHERE status='pending' ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED""",
                    (limit,)).fetchall()
                for row in rows:
                    cur.execute("""UPDATE wa4_assistant_outbox SET status='sending',
                        attempts=attempts+1, updated_at=now() WHERE id=%s""", (row["id"],))
            for row in rows:
                try:
                    sent = False
                    if row.get("message_kind") == "list" and isinstance(row.get("list_payload"), dict):
                        try:
                            waha_get("/api/sendList", RECEIVER_HOST, post=True, payload={
                                "session": SESSION, "chatId": row["chat_id"], **row["list_payload"]})
                            sent = True
                        except Exception as list_exc:
                            logger.warning(
                                "Falha ao enviar lista do assistente WA4; usando texto: %s",
                                type(list_exc).__name__)
                    if not sent:
                        waha_get("/api/sendText", RECEIVER_HOST, post=True, payload={
                            "session": SESSION, "chatId": row["chat_id"], "text": row["text"]})
                    with conn.transaction():
                        cur.execute("""UPDATE wa4_assistant_outbox SET status='sent',
                            sent_at=now(), last_error=NULL, updated_at=now() WHERE id=%s""",
                            (row["id"],))
                except Exception as exc:
                    attempts = int(row["attempts"] or 0) + 1
                    with conn.transaction():
                        cur.execute("""UPDATE wa4_assistant_outbox SET status=%s,
                            last_error=%s, updated_at=now() WHERE id=%s""",
                            ("failed" if attempts >= 5 else "pending",
                             type(exc).__name__, row["id"]))
                    logger.warning("Falha ao enviar mensagem do assistente WA4: %s", type(exc).__name__)
    return len(rows)


def synchronize_messages(*, receive_only=False):
    """Poll WAHA independently of the open UI and deduplicate with message IDs."""
    effective_receive_only = bool(receive_only)
    with _db() as lock_conn, lock_conn.transaction():
        locked = _try_receiver_lock(lock_conn)
        if not locked:
            return {"connected": True, "busy": True, "inserted": 0, "redacted": 0, "failed": 0}
        with lock_conn.cursor(row_factory=dict_row) as cur:
            effective_receive_only = bool(receive_only) or not collection_assistant_enabled(cur)
        result = _collect_locked(lock_conn, effective_receive_only)
    if isinstance(result, dict):
        result.pop("_assistant_outbox", None)
    if not effective_receive_only:
        try:
            _dispatch_assistant_outbox()
        except Exception:
            logger.exception("Falha ao despachar mensagens do assistente WA4")
    if result.pop("_invalidate", False):
        from .main import _invalidate_product_caches
        _invalidate_product_caches()
    return result


def _collect_locked(conn, receive_only):
    keys_ready = conn.execute("SELECT to_regclass('print_agent_expired_keys')").fetchone()[0] is not None
    return _sync_pages(conn, receive_only, keys_ready)


def _wa4_identity(message, row, *, verified_lid=None):
    """Only accept a canonical inbound ID, independent of delivery time."""
    raw = message.get("id")
    serial = raw.get("_serialized") if isinstance(raw, dict) else raw
    if not serial or serial != row[0] or len(serial) >= 240:
        return None
    origin = verified_lid or row[1] + "@c.us"
    if message.get("from") != origin or message.get("fromMe") is not False:
        return None
    match = re.fullmatch(r"false_" + re.escape(origin) + r"_([A-Za-z0-9]{12,160})", serial)
    if not match:
        return None
    if isinstance(raw, dict) and (raw.get("id", match[1]) != match[1]
            or raw.get("fromMe", False) is not False
            or raw.get("remote", message["from"]) != message["from"]):
        return None
    return match[1]


def _wa4_continuity(cur, receiver, host, cursors, eligible):
    """Never create evidence from the current poll. Only advance a verified chain."""
    if not eligible or not receiver or host != RECEIVER_HOST:
        return set()
    ready = cur.execute("""SELECT to_regclass('public.wa4_reconciled_sender') IS NOT NULL
        AND to_regclass('public.print_agent_expired_keys') IS NOT NULL
        AND to_regclass('public.wa4_expired_pair') IS NOT NULL
        AND to_regclass('public.wa4_stable_coverage') IS NOT NULL
        AND to_regclass('public.wa4_gap_origin') IS NOT NULL
        AND to_regclass('public.wa4_first_sender') IS NOT NULL
        AND to_regprocedure('public.wa4_lock_inventory()') IS NOT NULL AS ok""").fetchone()
    if not ready["ok"]:
        return set()
    from psycopg.errors import LockNotAvailable, InsufficientPrivilege
    try:
        with cur.connection.transaction():
            cur.execute("SELECT public.wa4_lock_inventory()")
    except (LockNotAvailable, InsufficientPrivilege):
        return set()
    # A digest of an empty set is not evidence. Compare the entire frozen ledger.
    proofs = cur.execute("""WITH ledger AS (
        SELECT count(*) AS n, sha256(string_agg(digest,''::bytea ORDER BY digest)) AS fingerprint
        FROM public.print_agent_expired_keys
        HAVING count(*)>0 AND bool_and(octet_length(digest)=32) AND count(*)=count(DISTINCT digest)
    ), covered AS (
        SELECT pair.sender, count(*) AS n,
               sha256(string_agg(pair.full_digest || pair.stable_digest,
                                 ''::bytea ORDER BY pair.full_digest)) AS fingerprint
        FROM public.wa4_expired_pair pair
        LEFT JOIN public.print_agent_expired_keys f ON f.digest=pair.full_digest
        LEFT JOIN public.print_agent_expired_keys k ON k.digest=pair.stable_digest
        GROUP BY pair.sender
        HAVING count(*)=count(f.digest) AND count(*)=count(k.digest)
           AND bool_and(pair.full_digest<>pair.stable_digest)
    )
    SELECT c.sender,c.last_timestamp,c.xmin::text AS revision
    FROM public.wa4_reconciled_sender p
    JOIN public.print_agent_receiver_sync_state c ON c.sender=p.sender
    LEFT JOIN public.wa4_stable_coverage a ON a.sender=p.sender
        AND a.reconciliation_id=p.reconciliation_id AND a.complete IS TRUE
    LEFT JOIN covered h ON h.sender=p.sender AND h.n=a.expected_pairs AND h.fingerprint=a.pair_sha256
    LEFT JOIN ledger l ON true
    LEFT JOIN public.wa4_first_sender b ON b.sender=p.sender
         AND b.reconciliation_id=p.reconciliation_id AND b.witness_digest=p.witness_digest
         AND b.receiver=p.receiver AND b.provider=p.provider AND b.session_name=p.session_name
         AND b.first_boundary<=p.watermark AND b.valid_until>clock_timestamp()
    WHERE p.receiver=%s AND p.provider=%s AND p.session_name=%s
      AND p.sender=ANY(%s) AND p.complete IS TRUE AND p.valid_until>clock_timestamp()
      -- Every orphan must have an independent, current attribution elsewhere.
      AND NOT EXISTS (SELECT 1 FROM public.print_agent_expired_keys e
          WHERE NOT EXISTS (SELECT 1 FROM public.wa4_expired_pair i
              WHERE i.full_digest=e.digest OR i.stable_digest=e.digest)
          AND NOT EXISTS (SELECT 1 FROM public.wa4_gap_origin g
              WHERE g.digest=e.digest AND g.sender<>p.sender AND g.receiver=p.receiver
                AND g.provider=p.provider AND g.session_name=p.session_name
                AND g.valid_until>clock_timestamp()))
      AND NOT EXISTS (SELECT 1 FROM public.wa4_gap_origin g WHERE g.sender=p.sender)
      AND (
          (h.sender IS NOT NULL AND p.ledger_count=l.n AND p.ledger_sha256=l.fingerprint
           AND EXISTS (SELECT 1 FROM public.wa4_expired_pair k
                       WHERE k.sender=p.sender AND k.stable_digest=p.witness_digest))
          OR
          (p.ledger_count=0 AND p.ledger_sha256 IS NULL AND b.sender IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM public.wa4_expired_pair x WHERE x.sender=p.sender)
           AND NOT EXISTS (SELECT 1 FROM public.wa4_stable_coverage x WHERE x.sender=p.sender)
           AND NOT EXISTS (SELECT 1 FROM public.print_agent_queue q
                 WHERE q.message_id IS NOT NULL AND (q.sender IS NULL OR
                     (q.sender=p.sender AND (q.message_occurred_at IS NULL OR
                      q.message_occurred_at<=to_timestamp(b.first_boundary))))))
      )
      AND p.cursor_revision=c.xmin::text AND p.cursor_time=c.updated_at
      AND p.watermark=c.last_timestamp AND c.last_timestamp>0
      AND c.scan_until IS NULL AND c.scan_since IS NULL AND c.scan_offset=0
    ORDER BY c.sender FOR UPDATE OF p,c""", (receiver,host,SESSION,sorted(eligible))).fetchall()
    return {r["sender"] for r in proofs if r["sender"] in cursors
            and cursors[r["sender"]]["revision"] == r["revision"]
            and cursors[r["sender"]]["last_timestamp"] == r["last_timestamp"]}


def _wa4_new_identity(cur, row, key):
    if not key:
        return False
    # Check legacy representations as well as the canonical serialized ID.
    aliases = [key, "false_" + row[1] + "@s.whatsapp.net_" + key]
    phone_id = "false_" + row[1] + "@c.us_" + key
    if phone_id != row[0]:
        aliases.append(phone_id)
    return not cur.execute("""SELECT 1 FROM public.print_agent_queue WHERE message_id=ANY(%s)
        OR (sender=%s AND message_id<>%s AND right(message_id,length(%s))=%s)
        UNION ALL SELECT 1 FROM public.print_agent_expired_keys WHERE digest=ANY(%s) LIMIT 1""",
        (aliases, row[1], row[0], "_" + key, "_" + key, [hashlib.sha256(s.encode()).digest() for s in aliases])).fetchone()


def _future_starts(cur, expected, host, cursors, eligible, now):
    # A prospective boundary is never a certificate for prior traffic.
    try:
        settings = json.loads(os.getenv("WA4_FUTURE_STARTS", "{}"))
    except ValueError:
        return {}, {}
    if not isinstance(settings, dict) or not expected or host != RECEIVER_HOST:
        return {}, {}
    ready, arm = {}, {}
    for sender in sorted(eligible & settings.keys()):
        start = settings[sender]
        if type(start) is not int or not 0 < start < 4102444800:
            continue
        old = cursors.get(sender)
        if old and (old["scan_until"] or old["scan_since"] or old["scan_offset"]):
            continue
        bound = cur.execute("""SELECT b.*,c.xmin::text AS rev,c.updated_at AS stamp
            FROM public.wa4_sender_start b LEFT JOIN public.print_agent_receiver_sync_state c USING(sender)
            WHERE b.sender=%s FOR UPDATE OF b""",(sender,)).fetchone()
        if old and not cur.execute("""SELECT 1 FROM public.print_agent_receiver_sync_state
                WHERE sender=%s AND xmin::text=%s FOR UPDATE""",(sender,old["revision"])).fetchone():
            continue
        if not bound:
            if start > now and (not old or old["last_timestamp"] <= now):
                arm[sender] = start
        elif (old and bound["receiver"] == expected and bound["provider"] == host
              and bound["session_name"] == SESSION and bound["start_epoch"] == start
              and bound["watermark"] == old["last_timestamp"] <= now
              and bound["cursor_revision"] == old["revision"] == bound["rev"]
              and bound["cursor_updated_at"] == bound["stamp"]):
            ready[sender] = start
    return ready, arm


def _fetch_one_sender(number, state, now_timestamp, host, session, tests, fresh):
    """Busca páginas do WAHA para um remetente. Retorna tupla para agregação segura."""
    last_timestamp = int(state["last_timestamp"]) if state else 0
    scan_until = int(state["scan_until"]) if state and state["scan_until"] else now_timestamp
    scan_since = (int(state["scan_since"]) if state and state["scan_until"] and state["scan_since"] is not None
                  else max(0, (last_timestamp or (now_timestamp - RECEIVER_SYNC_INITIAL_LOOKBACK_SECONDS)) - 10))
    if number in fresh:
        scan_since = now_timestamp
    if number in tests:
        scan_since = max(scan_since, tests[number])
        if scan_since > scan_until:
            return (number, [], None, 0, False, False, set())
    chat = quote(number + "@c.us", safe="")
    offset = int(state["scan_offset"] or 0) if state and state["scan_until"] else 0
    pages = 0
    complete = False
    unresolved = False
    page_failed = 0
    page_entries = []
    sender_gaps = False
    while pages < RECEIVER_SYNC_MAX_PAGES:
        path = (f"/api/{session}/chats/{chat}/messages?limit={RECEIVER_SYNC_PAGE_SIZE}"
                f"&offset={offset}&filter.timestamp.gte={scan_since}&filter.timestamp.lte={scan_until}"
                f"&filter.fromMe=false&downloadMedia=false")
        try:
            messages = waha_get(path, host)
            if not isinstance(messages, list):
                raise ValueError("Formato inesperado na lista de mensagens do WAHA")
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            page_failed = 1
            break
        pages += 1
        page = []
        aliases = {}
        unresolved = False
        for message in messages:
            envelope = message
            source = str(message.get("from") or "")
            if source.endswith("@lid"):
                if message.get("fromMe") is not False or message.get("participant"):
                    continue
                if not re.fullmatch(r"[0-9]{1,24}@lid", source):
                    unresolved = True
                    break
                if source not in aliases:
                    try:
                        pair = waha_get(f"/api/{session}/lids/{source[:-4]}", host)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
                        unresolved = True
                        break
                    if (not isinstance(pair, dict) or pair.get("lid") != source
                            or phone_number(pair.get("pn")) != number):
                        unresolved = True
                        break
                    aliases[source] = number + "@c.us"
                message = {**message, "from": aliases[source]}
            parsed = incoming_order_message(message, number)
            if parsed:
                stable = _wa4_identity(envelope, parsed, verified_lid=source if source in aliases else None)
                page.append((parsed, stable))
            elif message.get("body") and not message.get("fromMe"):
                sender_gaps = True
        if unresolved:
            sender_gaps = True
            page_failed = 1
            break
        page_entries.extend(page)
        if len(messages) < RECEIVER_SYNC_PAGE_SIZE:
            complete = True
            break
        offset += RECEIVER_SYNC_PAGE_SIZE
    if not complete and pages >= RECEIVER_SYNC_MAX_PAGES and not unresolved:
        return (number, [], {"last_timestamp": last_timestamp,
                             "scan_since": scan_since, "scan_until": scan_until,
                             "scan_offset": offset},
                page_failed, True, False, set())
    elif complete:
        return (number, page_entries, {"last_timestamp": scan_until,
                                       "scan_since": None, "scan_until": None,
                                       "scan_offset": 0},
                page_failed, False, sender_gaps, (set() if not sender_gaps else {number}))
    return (number, page_entries, None, page_failed, False, sender_gaps,
            (set() if not sender_gaps else {number}))


def _sync_pages(conn, receive_only, keys_ready):
    with conn.cursor(row_factory=dict_row) as cur:
        schema = cur.execute("""SELECT to_regclass('print_agent_queue') AS queue_table,
            to_regclass('print_agent_queue_events') AS events_table,
            to_regclass('print_agent_receiver_sync_state') AS sync_table""").fetchone()
        if not all(schema.values()):
            return {"ready": False, "connected": False, "inserted": 0, "redacted": 0,
                    "failed": 0, "detail": "Aplique as migrations do agente de impressão."}
        config = load_settings(cur)
        expected = receiver_number(cur)
        original_senders = set(config.senders)
        training = win.read(cur,win.SIMULATIONS)
        cursors = {row["sender"]: row for row in cur.execute(
            "SELECT sender,last_timestamp,scan_since,scan_until,scan_offset,xmin::text AS revision FROM print_agent_receiver_sync_state").fetchall()}
    sellers_only = orders_only_enabled()
    host, bots, checked, mismatch = discover(config.include_bot_numbers and not sellers_only, expected)
    if sellers_only:
        bots = []
    if not host:
        return {"connected": False, "inserted": 0, "redacted": 0, "bot_numbers": bots,
                "checked": checked, "mismatch": mismatch, "receiver": expected}

    tests = _test_senders()
    tests.update({n:t for n,t in training.items() if n in original_senders})
    tests.pop(expected, None)
    tests.pop(ADMIN_TEST_SENDER, None)
    senders = sorted((set(config.senders) | set(bots)) - tests.keys()) + sorted(tests)
    now_timestamp = int(datetime.now(timezone.utc).timestamp())
    fresh = set()
    if orders_only_enabled() and not receive_only and config.retention_days == 365:
        try:
            planned = json.loads(os.getenv("WA4_FUTURE_STARTS", "{}"))
        except ValueError:
            planned = {}
        if isinstance(planned, dict):
            fresh = {n for n, t in planned.items() if type(t) is int and now_timestamp < t < 4102444800
                     and n in original_senders and n not in cursors}

    # Coleta paralela de páginas do WAHA por remetente (HTTP independente).
    # O banco é usado só na gravação abaixo; o lock não fica segurado durante a rede.
    incoming = []
    gaps = set()
    cursor_updates = {}
    failed = 0
    truncated = []
    max_workers = max(1, min(len(senders), 8))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_to_number = {
            pool.submit(_fetch_one_sender, number, cursors.get(number), now_timestamp,
                        host, SESSION, tests, fresh): number
            for number in senders
        }
        for future in as_completed(future_to_number):
            number = future_to_number[future]
            try:
                num, page_entries, cursor, f, tr, unr, g = future.result()
            except Exception as exc:
                logger.exception("Falha ao coletar páginas do WAHA para %s", number)
                failed += 1
                continue
            failed += f
            if tr:
                truncated.append(num)
                cursor_updates[num] = cursor
            elif cursor is not None:
                cursor_updates[num] = cursor
            incoming.extend(page_entries)
            if unr or g:
                gaps.add(num)

    with conn.cursor(row_factory=dict_row) as cur:
        config = load_settings(cur)
        if (win.read(cur,win.SIMULATIONS) != training or receiver_number(cur) != expected
                or set(config.senders) != original_senders):
            return {"connected": False, "inserted": 0, "redacted": 0, "failed": 0}
        allowed_now = set(config.senders) | (set(bots) if config.include_bot_numbers else set()) | set(tests)
        redacted = 0
        cutoff = None
        restricted = not keys_ready or bool(cur.execute("SELECT 1 FROM app_settings WHERE chave='wa4_digest_history_incomplete'").fetchone())
        if config.retention_days is not None and "retention_days" in config.model_fields_set:
            cutoff = cur.execute("SELECT clock_timestamp() - %s * interval '1 day' AS ts",
                                 (config.retention_days,)).fetchone()["ts"]
        inserted = 0
        registered = False
        outbox = []
        has_boundary = cur.execute("SELECT to_regclass('public.wa4_activation') AS t").fetchone()["t"] is not None
        starts = {r["sender"]:r["started_at"].timestamp() for r in cur.execute(
            "SELECT sender,started_at FROM wa4_activation WHERE used_at IS NULL FOR UPDATE").fetchall()} if has_boundary else {}
        eligible = (set(config.senders) & set(cursor_updates)) - set(truncated) - gaps - set(starts) - tests.keys()
        verified = set() if not has_boundary or restricted or mismatch or receive_only else _wa4_continuity(
            cur, expected, host, cursors, eligible)
        future, arm = {}, {}
        if (orders_only_enabled() and not receive_only and not mismatch and not has_boundary
                and not keys_ready and (cutoff is None or config.retention_days == 365)
                and not cur.execute(
                    "SELECT 1 FROM app_settings WHERE chave='wa4_digest_history_incomplete'").fetchone()):
            future, arm = _future_starts(cur, expected, host, cursors, eligible & original_senders, now_timestamp)
        restricted = not verified and not future
        def pending(qid, reason):
            cur.execute("UPDATE print_agent_queue SET wa4_review=%s WHERE id=%s AND order_id IS NULL",(reason,qid))
            _record_event(cur, "wa4_review", queue_id=qid, operator="WA4", details={"reason":reason})
        for row, stable_id in incoming:
            if row[1] not in allowed_now:
                continue
            if row[1] in tests and (not row[4] or not tests[row[1]] <= row[4].timestamp() <= now_timestamp):
                continue
            if row[1] in fresh and row[4] and row[4].timestamp() < now_timestamp:
                continue
            if cutoff is not None:
                if row[4] and row[4] < cutoff:
                    continue
                if not row[4]:
                    cursor_updates.pop(row[1], None)
                    failed += 1
            if keys_ready and cur.execute("SELECT 1 FROM print_agent_expired_keys WHERE digest=%s",
                                          (hashlib.sha256(row[0].encode()).digest(),)).fetchone():
                continue
            if not receive_only:
                if cur.execute("SELECT 1 FROM wa4_assistant_messages WHERE message_id=%s",
                               (row[0],)).fetchone():
                    continue
                try:
                    parse_text_order(row[2])
                    is_order_message = True
                except HTTPException:
                    is_order_message = False
                if not is_order_message and _handle_assistant_reply(
                        cur, row[1], row[2], outbox, now_timestamp, message_id=row[0]):
                    continue
            entry = cur.execute("""INSERT INTO print_agent_queue
                (message_id,sender,message_text,suggested_order_number,message_occurred_at)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT (message_id) DO NOTHING RETURNING id""", row).fetchone()
            if not entry:
                continue
            inserted += 1
            if row[1] in tests:
                pending(entry["id"], _TEST_REVIEW)
                if not receive_only:
                    _prepare_training(cur,entry["id"],row[2],row[4])
                continue
            state = cursors.get(row[1])
            boundary = max(state["last_timestamp"] if state else 0, starts.get(row[1], 0))
            if receive_only:
                pending(entry["id"], "Somente recepção")
                continue
            if (not boundary or not row[4] or row[4].timestamp() <= boundary
                    or row[4].timestamp() > now_timestamp or len(row[0]) >= 240
                    or (cutoff and row[4] < cutoff)):
                pending(entry["id"], "Conferir novidade e vínculo anterior")
                continue
            try:
                numbered, declared = parse_text_order(row[2])[4:]
            except HTTPException:
                pending(entry["id"], "Conferir lista")
                continue
            proof = None
            selected_payment = None
            # Authorized salesperson order messages in WhatsApp 4 already mean payment received:
            # register automatically, confirm payment, debit stock once and prepare the coupon.
            trusted_seller = row[1] in config.senders and row[1] not in tests
            prospective = not numbered and row[1] in future
            if trusted_seller:
                if stable_id and not _wa4_new_identity(cur, row, stable_id):
                    pending(entry["id"], "Conferir histórico")
                    continue
                key = stable_id
                if not key:
                    suffix = re.search(r"_([A-Za-z0-9]{12,160})$", row[0])
                    key = suffix[1] if suffix else row[0]
                cur.execute("UPDATE print_agent_queue SET wa4_key_hash=%s WHERE id=%s",
                            (hashlib.sha256(key.encode()).digest(), entry["id"]))
                proof = (entry["id"], row[1], row[0])
                if declared is None and not numbered:
                    selected_payment = "nao_informado"
            elif prospective:
                if (declared not in (None, "nao_informado", "pix", "dinheiro") or not stable_id or row[4].timestamp() <= future[row[1]]
                        or cur.execute("""SELECT 1 FROM print_agent_queue WHERE id<>%s AND
                            (sender=%s OR sender IS NULL) AND (message_id=%s OR right(message_id,length(%s))=%s
                            OR wa4_key_hash=%s) LIMIT 1""",(entry["id"],row[1],stable_id,"_"+stable_id,
                            "_"+stable_id,hashlib.sha256(stable_id.encode()).digest())).fetchone()):
                    pending(entry["id"], "Conferir data, identidade ou pagamento")
                    continue
                cur.execute("UPDATE print_agent_queue SET wa4_key_hash=%s WHERE id=%s",
                            (hashlib.sha256(stable_id.encode()).digest(),entry["id"]))
                proof = (entry["id"], row[1], row[0])
                if declared is None:
                    selected_payment = "nao_informado"
            elif not numbered:
                if row[1] not in verified or not _wa4_new_identity(cur, row, stable_id):
                    pending(entry["id"], "Conferir histórico")
                    continue
                proof = (entry["id"], row[1], row[0])
            try:
                with conn.transaction():
                    registered = bool(_register_text_order(
                        cur, entry["id"], None, "Agente WhatsApp 4", automatic=True, proof=proof,
                        selected_payment=selected_payment, assistant_outbox=outbox)) or registered
            except HTTPException as exc:
                if exc.status_code not in {404, 409, 422}:
                    raise
                pending(entry["id"], exc.detail if exc.detail in (_MISSING_PRODUCT, _REPEAT_LIST) else "Conferir cliente, itens, preço ou vínculo")
        for sender, cursor in cursor_updates.items():
            if sender not in allowed_now:
                continue
            if sender in starts and sender not in tests:
                cur.execute("UPDATE wa4_activation SET used_at=clock_timestamp() WHERE sender=%s AND used_at IS NULL",(sender,))
            cur.execute("""INSERT INTO print_agent_receiver_sync_state
                (sender,last_timestamp,scan_since,scan_until,scan_offset,updated_at)
                VALUES (%s,%s,%s,%s,%s,now()) ON CONFLICT(sender) DO UPDATE SET
                last_timestamp=GREATEST(print_agent_receiver_sync_state.last_timestamp,EXCLUDED.last_timestamp),
                scan_since=EXCLUDED.scan_since,scan_until=EXCLUDED.scan_until,
                scan_offset=EXCLUDED.scan_offset,updated_at=now()""",
                (sender, cursor["last_timestamp"], cursor["scan_since"], cursor["scan_until"], cursor["scan_offset"]))
            if sender in arm:
                cur.execute("""INSERT INTO public.wa4_sender_start
                    (sender,receiver,provider,session_name,start_epoch,watermark,cursor_revision,cursor_updated_at)
                    SELECT sender,%s,%s,%s,%s,last_timestamp,xmin::text,updated_at
                    FROM public.print_agent_receiver_sync_state WHERE sender=%s AND to_timestamp(%s)>clock_timestamp()
                    ON CONFLICT DO NOTHING""",(expected,host,SESSION,arm[sender],sender,arm[sender]))
            elif sender in future:
                cur.execute("""UPDATE public.wa4_sender_start b SET watermark=c.last_timestamp,
                    cursor_revision=c.xmin::text,cursor_updated_at=c.updated_at
                    FROM public.print_agent_receiver_sync_state c WHERE c.sender=b.sender AND b.sender=%s""",(sender,))
            if sender in verified:
                # Only move an existing checkpoint, in the same transaction as the orders.
                cur.execute("""UPDATE public.wa4_reconciled_sender p SET
                    cursor_revision=c.xmin::text,cursor_time=c.updated_at,watermark=c.last_timestamp
                    FROM public.print_agent_receiver_sync_state c
                    WHERE p.sender=c.sender AND p.sender=%s""",(sender,))
        for item in outbox:
            cur.execute("""INSERT INTO wa4_assistant_outbox
                (sender,chat_id,text,message_kind,list_payload)
                VALUES (%s,%s,%s,%s,%s::jsonb)""",
                (item.get("sender") or str(item.get("chat_id") or "").split("@")[0],
                 item.get("chat_id"), item.get("text"),
                 item.get("message_kind") or "text",
                 json.dumps(item.get("list_payload")) if item.get("list_payload") is not None else None))
    return {"_invalidate": registered, "_assistant_outbox": outbox,
            "numbered_only": restricted, "ready": True, "connected": True, "busy": False, "inserted": inserted,
            "redacted": redacted, "bot_numbers": bots, "checked": checked, "failed": failed,
            "truncated_senders": truncated}


@router.post("/sync")
def synchronize():
    return synchronize_messages(receive_only=receiver_only_enabled())


# Read-only reason for unlinked legacy or redacted messages. Never backfill.
_WA4_REASON = """COALESCE(wa4_review, CASE WHEN order_id IS NULL AND message_id IS NOT NULL
    AND (wa4_intake IS NOT TRUE OR sender IS NULL OR message_text IS NULL)
    THEN 'Conferir origem ou conteúdo WA4'
    WHEN order_id IS NULL AND message_id IS NOT NULL AND suggested_order_number IS NULL
    THEN 'Conferir histórico' END)"""


@router.get("/wa4-review")
def pending_summary(request: Request):
    from .main import _panel_has
    if not _panel_has(request, "settings:manage"):
        raise HTTPException(403, "Acesso restrito")
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(f"""SELECT id,{_WA4_REASON} AS wa4_review,count(*) OVER () AS total
            FROM print_agent_queue WHERE order_id IS NULL AND message_id IS NOT NULL
            AND wa4_review IS DISTINCT FROM %s AND wa4_review IS DISTINCT FROM %s
            AND {_WA4_REASON} IS NOT NULL
            ORDER BY id DESC LIMIT 5""", (_TEST_REVIEW, _DUPLICATE_REVIEW)).fetchall()


@router.get("/queue")
def queue(wa4: bool = False, before: int | None = None, pending: bool = False, training: bool = False, linked: bool = False):
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        if training:
            entries = cur.execute("""SELECT q.id, q.message_text, q.message_occurred_at,
                q.payload_snapshot->>'training_state' AS training_state,
                (SELECT jsonb_agg(jsonb_build_object('id',e.id,'actor',e.actor,'at',e.created_at,
                   'action',e.details->>'action','text',e.details->>'text') ORDER BY e.id)
                 FROM print_agent_queue_events e WHERE e.queue_id=q.id AND e.event_type='wa4_review') AS history
                FROM print_agent_queue q WHERE q.wa4_review=%s AND q.order_id IS NULL
                AND (%s::bigint IS NULL OR q.id<%s) ORDER BY q.id DESC LIMIT 20""",
                (_TEST_REVIEW, before, before)).fetchall()
            for entry in entries:
                current = next((e['text'] for e in reversed(entry['history'] or [])
                                if e['action'] == 'alterar'), entry['message_text'])
                try:
                    items = parse_text_order(current)[2]
                    entry['units'] = sum(q for q, _, _ in items)
                    entry['amount'] = str(sum(q * price for q, _, price in items))
                except HTTPException:
                    entry['units'] = None
            return entries
        rows = cur.execute(f"""SELECT q.*,o.order_number,o.customer_id,o.customer_name_snapshot AS customer_name,
           o.status AS order_status,
           COALESCE(o.metadata->>'admin_test'='true', false) AS admin_test_order,
           (checkout.order_id IS NOT NULL) AS payment_confirmed,
           COALESCE((SELECT jsonb_agg(jsonb_build_object('event_type',h.event_type,'actor',h.actor,
               'created_at',h.created_at,'copies',h.copies,'details',h.details) ORDER BY h.created_at DESC)
               FROM (SELECT event_type,actor,created_at,copies,details FROM print_agent_queue_events
                     WHERE queue_id=q.id ORDER BY created_at DESC LIMIT 5) h),'[]'::jsonb) AS history
           FROM (SELECT src.*, {_WA4_REASON} AS review_reason FROM print_agent_queue src) q LEFT JOIN customer_orders o ON o.id=q.order_id
           LEFT JOIN customer_order_checkouts checkout ON checkout.order_id=o.id
           WHERE q.wa4_review IS DISTINCT FROM %s AND q.wa4_review IS DISTINCT FROM %s
             AND (NOT %s OR q.message_id IS NOT NULL)
             AND (NOT %s OR (q.order_id IS NULL AND q.review_reason IS NOT NULL AND q.message_id IS NOT NULL))
             AND (NOT %s OR q.order_id IS NOT NULL)
             AND (%s::bigint IS NULL OR q.id < %s)
           ORDER BY CASE WHEN %s THEN false ELSE q.issued_at IS NOT NULL END, q.id DESC
           LIMIT 60""", (_TEST_REVIEW, _DUPLICATE_REVIEW, wa4, pending, linked, before if wa4 else None, before if wa4 else None, wa4)).fetchall()
        for row in rows:
            # A chave binária de deduplicação é interna e não pertence ao JSON da fila.
            row.pop("wa4_key_hash", None)
            row["wa4_review"] = row.pop("review_reason")
        return rows


class TestReviewAction(BaseModel):
    version: int = Field(gt=0)
    action: Literal["alterar", "cancelar", "trocar", "devolver", "reimprimir"]
    text: str = Field(default="", max_length=2000)


@router.post("/queue/{queue_id}/training")
def review_test(queue_id: int, payload: TestReviewAction, request: Request):
    """Append an exercise to the original review. Never touch a sale or stock."""
    from .main import _panel_has
    if payload.action in {"trocar", "devolver"} and not _panel_has(request, "returns:create"):
        raise HTTPException(403, "Permissão de devolução necessária")
    text = payload.text.strip()
    if payload.action != "reimprimir" and not text:
        raise HTTPException(422, "Informe os dados da alteração ou o motivo")
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        if not cur.execute("""SELECT id FROM print_agent_queue WHERE id=%s
                AND wa4_review=%s AND order_id IS NULL FOR UPDATE""", (queue_id, _TEST_REVIEW)).fetchone():
            raise HTTPException(404, "Teste não encontrado")
        history = cur.execute("""SELECT id,details->>'action' AS action FROM print_agent_queue_events
            WHERE queue_id=%s AND event_type='wa4_review' ORDER BY id DESC""", (queue_id,)).fetchall()
        if not history or history[0]["id"] != payload.version:
            raise HTTPException(409, "O teste mudou. Atualize a lista antes de continuar.")
        if payload.action != "reimprimir" and any(e["action"] == "cancelar" for e in history):
            raise HTTPException(409, "Teste já cancelado")
        if payload.action in {"alterar","cancelar"}:
            cur.execute("""UPDATE print_agent_queue SET payload_snapshot=payload_snapshot ||
                '{"training_state":"cancelled"}'::jsonb WHERE id=%s
                AND payload_snapshot->>'training_state'='queued'""",(queue_id,))
        _record_event(cur, "wa4_review", queue_id=queue_id, operator=actor(request),
                      details={"reason": _TEST_REVIEW, "action": payload.action, "text": text})
    return {"ok": True}


def _cancel_admin_test_order(cur, entry, operator):
    from .main import refresh_order_reservation_state
    order = cur.execute("SELECT id,order_number,status,metadata FROM customer_orders WHERE id=%s FOR UPDATE",
                        (entry["order_id"],)).fetchone()
    if not order:
        raise HTTPException(404, "Pedido não encontrado")
    meta = order["metadata"] or {}
    if not _is_admin_test_sender(entry["sender"]) or not meta.get("admin_test"):
        raise HTTPException(403, "Cancelamento exclusivo do pedido de teste do número admin (final 666)")
    if order["status"] == "cancelado":
        if meta.get("stock_reversed") is True:
            return {"ok": True, "already_cancelled": True, "order_id": str(order["id"]),
                    "order_number": order["order_number"], "reversed": []}
        raise HTTPException(409, "Pedido já cancelado")
    if order["status"] == "entregue":
        raise HTTPException(409, "Pedido já entregue; use o fluxo de devolução")
    if meta.get("stock_reversed") is True:
        raise HTTPException(409, "Estoque deste pedido já foi estornado")
    outflows = cur.execute("""SELECT id,payload FROM audit_events
        WHERE event_type='order_stock_outflow' AND payload->>'order_id'=%s
        ORDER BY created_at,id""", (str(order["id"]),)).fetchall()
    reversed_items = []
    for event in outflows:
        payload = event["payload"] or {}
        product_id = payload.get("product_id")
        quantity = Decimal(str(payload.get("quantity") or 0))
        if not product_id or quantity <= 0:
            raise HTTPException(409, "Baixa de estoque do pedido inconsistente")
        product = cur.execute("SELECT id,stock_quantity FROM products WHERE id=%s FOR UPDATE",
                              (product_id,)).fetchone()
        if not product:
            raise HTTPException(409, "Produto do estorno não encontrado")
        previous = Decimal(str(product["stock_quantity"] or 0))
        new_balance = previous + quantity
        cur.execute("UPDATE products SET stock_quantity=%s, updated_at=now() WHERE id=%s",
                    (new_balance, product_id))
        reversal = {"product_id": product_id, "order_id": str(order["id"]),
                    "order_item_id": payload.get("order_item_id"), "quantity": str(quantity),
                    "previous_quantity": str(previous), "new_quantity": str(new_balance),
                    "source": "whatsapp4_admin_test_cancel", "reversal_of_event": str(event["id"])}
        cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
            VALUES ('order_stock_reversal','product',%s,%s::jsonb)""",
            (product_id, json.dumps(reversal)))
        reversed_items.append(reversal)
    cur.execute("""UPDATE customer_orders SET status='cancelado', updated_at=now(),
        metadata=coalesce(metadata,'{}'::jsonb) || jsonb_build_object(
            'stock_reversed', true, 'cancelled_admin_test', true,
            'cancelled_at', now(), 'cancelled_by', %s::text) WHERE id=%s""",
        (operator, order["id"]))
    cur.execute("""UPDATE customer_order_items SET status='cancelado', updated_at=now()
        WHERE order_id=%s AND status NOT IN ('entregue','cancelado')""", (order["id"],))
    cur.execute("""UPDATE print_agent_queue SET payload_snapshot = CASE
        WHEN payload_snapshot IS NULL THEN NULL
        ELSE payload_snapshot || '{"native_state":"cancelled"}'::jsonb END
        WHERE order_id=%s""", (order["id"],))
    try:
        refresh_order_reservation_state(cur, order["id"])
    except Exception:
        pass
    detail = {"order_number": order["order_number"], "reversed": reversed_items, "operator": operator}
    cur.execute("""INSERT INTO customer_order_events(order_id,event_type,description,metadata)
        VALUES (%s,'cancelamento_teste_admin','Pedido de teste administrativo cancelado com estorno de estoque',%s::jsonb)""",
        (order["id"], json.dumps(detail)))
    cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
        VALUES ('admin_test_order_cancelled','customer_order',%s,%s::jsonb)""",
        (order["id"], json.dumps(detail)))
    return {"ok": True, "order_id": str(order["id"]), "order_number": order["order_number"],
            "reversed": reversed_items}


@router.post("/queue/{queue_id}/cancel-admin-test")
def cancel_admin_test_order(queue_id: int, request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        entry = cur.execute("SELECT * FROM print_agent_queue WHERE id=%s FOR UPDATE",
                            (queue_id,)).fetchone()
        if not entry or not entry["order_id"]:
            raise HTTPException(404, "Mensagem de pedido de teste não encontrada")
        return _cancel_admin_test_order(cur, entry, actor(request))


@router.get("/orders")
def orders(search: str = Query(..., min_length=1, max_length=120)):
    term = search.strip()
    if not term:
        return []
    digits = re.sub(r"\D", "", term) if re.fullmatch(r"[+\d ().-]+", term) else ""
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        return cur.execute("""SELECT o.id,o.order_number,o.source,o.customer_id,o.customer_name_snapshot AS customer_name
            FROM customer_orders o JOIN contacts c ON c.id=o.customer_id
            JOIN customer_order_checkouts checkout ON checkout.order_id=o.id
            WHERE o.status<>'cancelado' AND (o.order_number::text=%s OR c.name ILIKE %s
                OR o.customer_name_snapshot ILIKE %s OR (%s <> '' AND
                   (regexp_replace(coalesce(c.phone,''), '[^0-9]', '', 'g') LIKE %s OR
                    regexp_replace(coalesce(o.customer_phone_snapshot,''), '[^0-9]', '', 'g') LIKE %s)))
            ORDER BY o.requested_at DESC LIMIT 20""",
            (term, f"%{term}%", f"%{term}%", digits, f"%{digits}%", f"%{digits}%")).fetchall()


def actor(request):
    user = getattr(request.state, "panel_user", {}) or {}
    return str(user.get("display_name") or user.get("username") or "Operador")[:180]


@router.get("/queue/{queue_id}/customers")
def search_queue_customers(queue_id: int, search: str = Query(..., min_length=3, max_length=120)):
    term = search.strip()
    digits = re.sub(r"\D", "", term) if re.fullmatch(r"[+\d ().-]+", term) else ""
    if len(term) < 3:
        return []
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        if not cur.execute("SELECT 1 FROM print_agent_queue WHERE id=%s AND order_id IS NOT NULL",
                           (queue_id,)).fetchone():
            raise HTTPException(404, "Pedido vinculado não encontrado")
        return cur.execute("""SELECT id,name,phone FROM contacts WHERE contact_type='cliente' AND active
            AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'
            AND nullif(trim(phone),'') IS NOT NULL AND (name ILIKE %s OR commercial_name ILIKE %s OR
                (%s <> '' AND regexp_replace(phone, '[^0-9]', '', 'g') LIKE %s)
                OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=contacts.id AND
                    (a.value ILIKE %s OR (%s <> '' AND regexp_replace(a.value,'[^0-9]','','g') LIKE %s))))
            ORDER BY name,id LIMIT 20""",
            (f"%{term}%", f"%{term}%", digits, f"%{digits}%", f"%{term}%", digits, f"%{digits}%")).fetchall()


@router.post("/queue/{queue_id}/customer")
def change_queue_customer(queue_id: int, payload: OrderCustomerChange, request: Request):
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        entry = cur.execute("""SELECT id,order_id,issued_at FROM print_agent_queue
            WHERE id=%s AND message_id IS NOT NULL FOR UPDATE""", (queue_id,)).fetchone()
        if not entry or not entry["order_id"]:
            raise HTTPException(404, "Pedido vinculado não encontrado")
        order = cur.execute("""SELECT id,customer_id,status FROM customer_orders
            WHERE id=%s FOR UPDATE""", (entry["order_id"],)).fetchone()
        if order["customer_id"] == payload.customer_id:
            return {"updated": False}
        if (entry["issued_at"] or order["status"] != "solicitado" or
                cur.execute("SELECT 1 FROM customer_order_checkouts WHERE order_id=%s",
                            (order["id"],)).fetchone()):
            raise HTTPException(409, "Edite o cliente antes de emitir o cupom ou confirmar o pedido")
        customer = cur.execute("""SELECT id,name,phone,commercial_name FROM contacts
            WHERE id=%s AND contact_type='cliente' AND active AND nullif(trim(phone),'') IS NOT NULL
              AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'
            FOR SHARE""", (payload.customer_id,)).fetchone()
        if not customer:
            raise HTTPException(404, "Selecione um cliente ativo com celular")
        cur.execute("""UPDATE customer_orders SET customer_id=%s,customer_name_snapshot=%s,
            customer_phone_snapshot=%s,customer_commercial_name_snapshot=%s,updated_at=now() WHERE id=%s""",
            (customer["id"], customer["name"], customer["phone"], customer["commercial_name"], order["id"]))
        cur.execute("UPDATE print_agent_queue SET payload_snapshot=NULL WHERE id=%s", (queue_id,))
        cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
            VALUES ('print_order_customer_reassigned','customer_order',%s,%s::jsonb)""",
            (order["id"], json.dumps({"queue_id": queue_id, "actor": actor(request),
                                      "previous_customer_id": str(order["customer_id"]),
                                      "customer_id": str(customer["id"])})))
        _record_event(cur, "customer_updated", queue_id=queue_id, order_id=order["id"],
                      operator=actor(request),
                      details={"customer_id": str(customer["id"]), "customer_name": customer["name"],
                               "customer_phone": customer["phone"],
                               "previous_customer_id": str(order["customer_id"])})
        return {"updated": True}


def lock_message(conn, queue_id, *, manual=False):
    row = conn.execute(
        "SELECT * FROM print_agent_queue WHERE id=%s AND message_id IS NOT NULL FOR UPDATE", (queue_id,)
    ).fetchone()
    if not row or row["order_id"]:
        raise HTTPException(409, "A mensagem já foi vinculada ou não existe")
    _require_wa4_intake(row)
    if row["sender"] in win.read(conn,win.SIMULATIONS) or row["sender"] in _test_senders():
        raise HTTPException(409, "Remetente exclusivo de teste")
    if manual and row["sender"] not in load_settings(conn).senders:
        raise HTTPException(409, "Confirme o remetente autorizado na fila WA4")


def associate_message(conn, queue_id, order_id, origin, operator):
    conn.execute(
        "UPDATE print_agent_queue SET order_id=%s,sale_origin=%s,linked_by=%s,wa4_review=NULL WHERE id=%s",
        (order_id, origin, operator, queue_id),
    )
    conn.execute(
        "UPDATE customer_orders SET sale_origin=COALESCE(sale_origin,%s) WHERE id=%s",
        (origin, order_id),
    )
    conn.execute(
        """INSERT INTO customer_order_events(order_id,event_type,description)
           VALUES (%s,'whatsapp_04_vinculado','Mensagem vinculada pelo Agente de impressão · WhatsApp 4')""",
        (order_id,),
    )
    _record_event(conn, "order_linked", queue_id=queue_id, order_id=order_id, operator=operator,
                  details={"sale_origin": origin, "channel": "whatsapp_04"})
    return {"id": queue_id}


@router.post("/queue")
def link_order(payload: OrderLink, request: Request):
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        order = cur.execute("""SELECT id,source,sale_origin FROM customer_orders WHERE id=%s
            AND customer_id IS NOT NULL AND status<>'cancelado' FOR NO KEY UPDATE""", (payload.order_id,)).fetchone()
        if not order:
            raise HTTPException(404, "Pedido com cliente não encontrado")
        if not cur.execute("SELECT 1 FROM customer_order_checkouts WHERE order_id=%s",
                           (payload.order_id,)).fetchone():
            raise HTTPException(409, "Vincule somente pedidos com pagamento confirmado")
        if order.get("sale_origin") and order["sale_origin"] != payload.origin:
            raise HTTPException(409, "A origem comercial informada difere da registrada no pedido")
        existing = cur.execute("SELECT id FROM print_agent_queue WHERE order_id=%s", (payload.order_id,)).fetchone()
        if existing:
            if not payload.queue_id or payload.queue_id == existing["id"]:
                return existing
            raise HTTPException(409, "Este pedido já está registrado na fila")
        if payload.queue_id:
            lock_message(cur, payload.queue_id, manual=True)
            row = associate_message(cur, payload.queue_id, payload.order_id, payload.origin, actor(request))
        else:
            row = cur.execute("""INSERT INTO print_agent_queue(order_id,sale_origin,linked_by)
                VALUES (%s,%s,%s) RETURNING id""",
                (payload.order_id, payload.origin, actor(request))).fetchone()
            cur.execute("UPDATE customer_orders SET sale_origin=COALESCE(sale_origin,%s) WHERE id=%s",
                        (payload.origin, payload.order_id))
            _record_event(cur, "order_linked", queue_id=row["id"], order_id=payload.order_id,
                          operator=actor(request), details={"sale_origin": payload.origin})
        return row


def _save_coupon_snapshot(cur, entry, operator):
    order = cur.execute("""SELECT o.order_number,o.customer_name_snapshot AS customer_name,o.requested_at,
            coalesce(s.seller_name_snapshot,o.metadata->>'seller_name') AS seller_name,
            checkout.payment_method
            FROM customer_orders o LEFT JOIN customer_order_sellers s ON s.order_id=o.id
            JOIN customer_order_checkouts checkout ON checkout.order_id=o.id
            WHERE o.id=%s AND o.status<>'cancelado'""", (entry["order_id"],)).fetchone()
    if not order:
        raise HTTPException(409, "O pedido precisa estar ativo e com pagamento confirmado")
    items = cur.execute("""SELECT product_name_snapshot AS name,quantity,unit_snapshot AS unit,
            coalesce(unit_price_paid_snapshot,unit_price_snapshot) AS price
            FROM customer_order_items WHERE order_id=%s AND status NOT IN ('cancelado','indisponivel')
            ORDER BY id""", (entry["order_id"],)).fetchall()
    if not items:
        raise HTTPException(409, "O pedido não possui itens ativos")
    copies = 2
    payload = {"queue_id": entry["id"], "copies": copies, "origin": entry["sale_origin"], "native_eligible": True,
               "order": order, "items": items}
    cur.execute("UPDATE print_agent_queue SET copies=%s,payload_snapshot=%s::jsonb WHERE id=%s",
                (copies, json.dumps(payload, default=str), entry["id"]))
    _record_event(cur, "coupon_prepared", queue_id=entry["id"], order_id=entry["order_id"],
                  operator=operator, copies=copies, details={"sale_origin": entry["sale_origin"]})
    return payload



NATIVE_HEARTBEAT_KEY = "native_printer_heartbeat"
NATIVE_TOKEN_PATH = "/run/secrets/native-printer-token"


class NativePrintResult(BaseModel):
    job_id: int = Field(gt=0)
    accepted: bool
    station: str = Field(default="", max_length=80)
    agent_version: str = Field(default="", max_length=40)
    printer_name: str = Field(default="", max_length=240)
    printer_port: str = Field(default="", max_length=240)
    printer_kind: str = Field(default="", max_length=40)
    printer_host: str = Field(default="", max_length=240)
    mode: str = Field(default="", max_length=40)
    elapsed_ms: int | None = Field(default=None, ge=0)
    detail: str = Field(default="", max_length=1200)
    order_number: str = Field(default="", max_length=40)


def _native_printer_token():
    from pathlib import Path

    try:
        token = Path(NATIVE_TOKEN_PATH).read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return token if len(token) >= 32 else ""


def _authorize_native_printer(request):
    expected = _native_printer_token()
    scheme, _, supplied = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not expected or not secrets.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(401, "Coletor de impressão não autorizado")


def native_printer_ready(conn):
    if not _native_printer_token():
        return False
    selection = win.read(conn, win.SELECTION)
    if not selection or selection.get("mode") == "paused":
        return False
    report = win.report_for(win.collectors(conn), selection.get("station"))
    if not report or not win.recent(report):
        return False
    row = conn.execute("SELECT valor FROM app_settings WHERE chave=%s", (NATIVE_HEARTBEAT_KEY,)).fetchone()
    try:
        heartbeat = datetime.fromisoformat(json.loads(row["valor"])) if row else None
    except (ValueError, TypeError):
        return False
    return bool(heartbeat and heartbeat.tzinfo and heartbeat >= datetime.now(timezone.utc) - timedelta(seconds=45))


class NetworkPrinterIn(BaseModel):
    host: str = Field(min_length=7, max_length=64)
    port: int = Field(default=9100, ge=1, le=65535)
    label: str = Field(default="", max_length=120)


class TestPrintIn(BaseModel):
    station: UUID
    name: str = Field(min_length=1, max_length=220)
    port: str = Field(min_length=1, max_length=240)
    kind: Literal["spooler", "serial", "network"]


_VIRTUAL_PRINTER_RE = re.compile(r"pdf|xps|onenote|fax|portprompt|file:|nul:", re.I)


def _test_print_public(data, now=None):
    if not isinstance(data, dict) or not data.get("id"):
        return None
    out = {key: data.get(key) for key in (
        "id", "station", "name", "port", "kind", "status", "requested_by",
        "requested_at", "claimed_at", "completed_at", "result",
    )}
    current = datetime.now(timezone.utc).timestamp() if now is None else float(now)
    try:
        requested = datetime.fromisoformat(str(data.get("requested_at") or ""))
        if requested.tzinfo is None:
            requested = requested.replace(tzinfo=timezone.utc)
        if (out.get("status") in {"pending", "claimed"}
                and current - requested.timestamp() > TEST_PRINT_TTL_SECONDS):
            out["status"] = "expired"
            out["result"] = out.get("result") or "Sem resposta do computador coletor dentro do tempo limite"
    except (ValueError, TypeError):
        pass
    return out


def _adaptive_poll_seconds(cur, station, now):
    selection = win.read(cur, win.SELECTION)
    if (selection and selection.get("mode") != "paused"
            and str(selection.get("station")) == str(station)):
        return 2
    online = sum(1 for report in win.collectors(cur, now).values() if win.recent(report, now))
    if online <= 3:
        return 2
    if online <= 9:
        return 4
    if online <= 19:
        return 8
    return 15


def _diag_pairs(rest):
    values = {}
    for token in str(rest or "").split("|"):
        if "=" in token:
            key, value = token.split("=", 1)
            values[key.strip().lower()] = value.strip()
    return values


def _station_checks(report, now):
    checks = []
    def add(key, label, status, detail):
        checks.append({"key": key, "label": label, "status": status, "detail": detail})

    seen = float(report.get("seen") or 0)
    online = win.recent(report, now)
    if online:
        age = max(0, int(now - seen)) if seen else 0
        add("online", "Comunicação com o painel", "ok", f"Online (último contato há {age} s)")
    else:
        if seen:
            add("online", "Comunicação com o painel", "fail",
                f"Sem comunicação com o painel há {int(max(0, now - seen))} s. O cupom fica aguardando a reconexão.")
        else:
            add("online", "Comunicação com o painel", "fail", "O computador ainda não se conectou ao painel.")

    version = str(report.get("agent_version") or "desconhecida")
    if version == AGENT_VERSION:
        add("agent", "Agente de impressão", "ok", f"Versão {version} compatível com o painel")
    else:
        add("agent", "Agente de impressão", "warn",
            f"Versão {version}; o painel está na {AGENT_VERSION} e envia a atualização automaticamente ao reconectar.")

    env_text = str(report.get("environment") or "")
    by_tag = {}
    for raw in env_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        tag, _, rest = line.partition("|")
        by_tag.setdefault(tag.upper(), []).append(rest)

    sys_vals = {}
    for rest in by_tag.get("SYS", []):
        sys_vals.update(_diag_pairs(rest))
    if sys_vals:
        ps_version = sys_vals.get("ps", "")
        match = re.match(r"(\d+)(?:\.(\d+))?", ps_version)
        supported = bool(match and (int(match.group(1)) > 5 or (
            int(match.group(1)) == 5 and int(match.group(2) or 0) >= 1)))
        if supported:
            add("powershell", "Windows e PowerShell", "ok",
                f"PowerShell {ps_version} · {sys_vals.get('os', 'Windows')} · {sys_vals.get('arch', 'arquitetura não informada')}")
        else:
            add("powershell", "Windows e PowerShell", "fail",
                f"PowerShell {ps_version or 'não informado'} abaixo do mínimo 5.1; instale uma versão compatível.")
    else:
        add("powershell", "Windows e PowerShell", "warn",
            "Diagnóstico de Windows/PowerShell ainda não enviado. O agente atualizado coleta esse dado automaticamente.")

    spooler_vals = {}
    for rest in by_tag.get("SPOOLER", []):
        spooler_vals.update(_diag_pairs(rest))
    if spooler_vals:
        sp_status = spooler_vals.get("status", "desconhecido")
        if sp_status.lower() == "running":
            add("spooler", "Serviço de impressão do Windows", "ok",
                f"Spooler {sp_status} (início {spooler_vals.get('start', 'não informado')})")
        else:
            add("spooler", "Serviço de impressão do Windows", "fail",
                f"Spooler {sp_status}; inicie o serviço Serviço de Impressão (Spooler) e tente novamente.")
    else:
        add("spooler", "Serviço de impressão do Windows", "warn",
            "Serviço Spooler ainda não relatado pelo agente; atualize o agente para conferir este pré-requisito.")

    temp_vals = {}
    for rest in by_tag.get("TEMP", []):
        temp_vals.update(_diag_pairs(rest))
    if temp_vals:
        if str(temp_vals.get("writable", "")).lower() == "true":
            add("temp", "Pasta temporária gravável", "ok", "O agente consegue criar arquivos temporários para imprimir com segurança.")
        else:
            add("temp", "Pasta temporária gravável", "fail",
                "A pasta temporária do Windows não permite gravação; verifique permissões ou espaço em disco.")
    else:
        add("temp", "Pasta temporária gravável", "warn",
            "Teste de gravação da pasta temporária ainda não enviado pelo agente.")

    printers = [p for p in (report.get("printers") or []) if isinstance(p, dict)]
    physical = [p for p in printers
                if not _VIRTUAL_PRINTER_RE.search(str(p.get("name") or "") + " " + str(p.get("port") or ""))]
    serial = [p for p in physical if p.get("kind") == "serial"]
    spoolers = [p for p in physical if p.get("kind") == "spooler"]
    networks = [p for p in physical if p.get("kind") == "network"]
    if not physical:
        add("printers", "Impressoras detectadas", "fail",
            "Nenhuma impressora física detectada. Conecte a impressora USB/rede e atualize o driver.")
    else:
        parts = []
        if serial:
            parts.append("USB/Serial: " + ", ".join(f"{p.get('name')} ({p.get('port')})" for p in serial))
        if spoolers:
            parts.append("Windows: " + ", ".join(str(p.get("name")) for p in spoolers))
        if networks:
            parts.append("Rede/IP: " + ", ".join(str(p.get("port")) for p in networks))
        add("printers", "Impressoras detectadas", "ok", " · ".join(parts)[:500])

    if serial:
        problems = []
        pnp_lines = by_tag.get("PNP", [])
        for printer in serial:
            port = str(printer.get("port") or "")
            port_name = str(printer.get("name") or "")
            matching = []
            for rest in pnp_lines:
                name_part, _, detail_part = rest.partition("|")
                if (f"({port})" in name_part or port and re.search(r"\b" + re.escape(port) + r"\b", name_part)
                        or port_name and port_name in name_part):
                    matching.append(_diag_pairs(detail_part))
            if not matching:
                problems.append(f"{port_name or port}: porta não encontrada no PnP do Windows")
                continue
            detail = matching[0]
            status = str(detail.get("status", "")).upper()
            error_code = str(detail.get("err", "0"))
            if status and status != "OK":
                problems.append(f"{port_name or port}: dispositivo com status {status}")
            if error_code not in {"", "0"}:
                problems.append(f"{port_name or port}: erro de dispositivo {error_code} (ciclo de energia/reconexão USB pode resolver)")
        if problems:
            add("usb", "Porta USB / Serial", "fail", "; ".join(problems)[:500])
        else:
            add("usb", "Porta USB / Serial", "ok",
                "Porta " + ", ".join(str(p.get("port")) for p in serial) + " reconhecida e sem erro de dispositivo.")
        driver_lines = by_tag.get("DRV", [])
        if driver_lines:
            add("driver", "Driver da impressora", "ok",
                "Driver instalado: " + "; ".join(line.split("|", 1)[0] for line in driver_lines[:3])[:300])
        elif any(re.search(r"bematech|mp-?4200", str(p.get("name") or ""), re.I) for p in serial):
            add("driver", "Driver da impressora", "warn",
                "Driver Bematech não confirmado no relatório; se a porta COM falhar, reinstale o driver.")
    elif spoolers:
        offline = [p for p in spoolers if p.get("offline")]
        if len(offline) == len(spoolers):
            add("spooler_queue", "Fila da impressora no Windows", "warn",
                "Todas as filas Windows detectadas estão marcadas como offline; verifique a impressora e a porta.")
        else:
            add("spooler_queue", "Fila da impressora no Windows", "ok",
                "Fila Windows disponível: " + ", ".join(str(p.get("name")) for p in spoolers)[:300])

    jobs = [rest for rest in by_tag.get("JOB", []) if rest and rest.strip().lower() not in {"nenhum"}]
    if jobs:
        add("jobs", "Fila de impressão do Windows", "warn",
            f"{len(jobs)} trabalho(s) pendente(s) na fila do Windows; cancele trabalhos presos se a impressão não sair.")
    elif "JOB" in by_tag:
        add("jobs", "Fila de impressão do Windows", "ok", "Nenhum trabalho preso na fila do Windows.")

    if networks:
        add("network", "Impressoras de rede / IP", "info",
            f"{len(networks)} impressora(s) cadastrada(s): " + ", ".join(str(p.get("port")) for p in networks)[:300]
            + ". Use Testar impressão para validar a comunicação.")

    if not env_text:
        add("environment", "Relatório de ambiente", "warn",
            "O computador ainda não enviou o relatório de ambiente; o agente coleta esse diagnóstico automaticamente.")
    return checks


def _normalize_private_ipv4(value):
    raw = str(value or "").strip()
    try:
        addr = ipaddress.IPv4Address(raw)
    except ValueError as exc:
        raise HTTPException(422, "Informe um IPv4 válido, por exemplo 192.168.0.31") from exc
    if (not addr.is_private or addr.is_loopback or addr.is_link_local
            or addr.is_multicast or addr.is_unspecified):
        raise HTTPException(422, "Use um IP privado da rede local (ex.: 192.168.x.x)")
    return str(addr)


def manual_network_printers(cur):
    raw = win.read(cur, NETWORK_MANUAL_SETTING)
    entries = raw.get("printers") if isinstance(raw, dict) else []
    if not isinstance(entries, list):
        return []
    out = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        try:
            host = str(ipaddress.IPv4Address(str(item.get("host") or "")))
            port = int(item.get("port") or 9100)
            name = str(item.get("name") or "").strip() or f"Impressora de rede {host}:{port}"
        except (ValueError, TypeError):
            continue
        out.append({"name": name[:120], "host": host, "port": port,
                    "added_by": str(item.get("added_by") or "")[:180],
                    "added_at": str(item.get("added_at") or "")})
    return out


def enqueue_counter_receipt(conn, order_id, operator):
    entry = conn.execute("""INSERT INTO print_agent_queue(order_id,sale_origin,linked_by)
        VALUES (%s,'presencial',%s) ON CONFLICT(order_id) DO NOTHING
        RETURNING id,order_id,sale_origin""", (order_id, operator)).fetchone()
    if entry:
        _save_coupon_snapshot(conn, entry, operator)
        return entry["id"]
    return conn.execute("SELECT id FROM print_agent_queue WHERE order_id=%s", (order_id,)).fetchone()["id"]


@router.post("/native/windows")
def windows_inventory(payload: win.Inventory, request: Request):
    _authorize_native_printer(request)
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        result = win.notify(cur,payload)
        report_tp = payload.test_print_result
        if report_tp is not None:
            tp = win.read(cur, TEST_PRINT_SETTING)
            if (isinstance(tp, dict) and str(tp.get("id")) == str(report_tp.id)
                    and str(tp.get("station")) == str(payload.station)
                    and tp.get("status") in {"claimed", "pending"}):
                detail = re.sub(r"\s+", " ", report_tp.detail or "").strip()[:600]
                tp["status"] = "done" if report_tp.ok else "failed"
                tp["result"] = detail or ("Impressão concluída" if report_tp.ok else "Falha na impressão")
                tp["completed_at"] = stamp
                win.save(cur, TEST_PRINT_SETTING, tp)
                _record_print_log(cur, "teste_impressao_resultado",
                                  actor=tp.get("requested_by") or "Coletor térmico",
                                  device_id=str(payload.station), copies=2,
                                  status="concluida" if report_tp.ok else "falha",
                                  printed=bool(report_tp.ok),
                                  printer={"name": tp.get("name"), "port": tp.get("port"),
                                           "kind": tp.get("kind"), "mode": tp.get("kind")},
                                  details={"test_id": tp.get("id"), "detail": detail or tp.get("result"),
                                           "station": str(payload.station),
                                           "agent_version": payload.agent_version,
                                           "ok": bool(report_tp.ok), "teste": True})
        scan = cur.execute("SELECT valor FROM app_settings WHERE chave=%s", (NETWORK_SCAN_SETTING,)).fetchone()
        try:
            scan_data = json.loads(scan["valor"]) if scan else {}
        except (TypeError, ValueError):
            scan_data = {}
        result["scan_request"] = scan_data.get("requested_at") if isinstance(scan_data, dict) else None
        result["manual_network_printers"] = [
            {"name": item["name"], "host": item["host"], "port": item["port"]}
            for item in manual_network_printers(cur)
        ]
        tp = win.read(cur, TEST_PRINT_SETTING)
        if (isinstance(tp, dict) and tp.get("status") == "pending"
                and str(tp.get("station")) == str(payload.station)
                and payload.agent_version == AGENT_VERSION):
            try:
                requested = datetime.fromisoformat(str(tp.get("requested_at") or ""))
                if requested.tzinfo is None:
                    requested = requested.replace(tzinfo=timezone.utc)
                if (now - requested).total_seconds() <= TEST_PRINT_TTL_SECONDS:
                    tp["status"] = "claimed"
                    tp["claimed_at"] = stamp
                    win.save(cur, TEST_PRINT_SETTING, tp)
                    result["test_print"] = {
                        "id": tp.get("id"), "name": tp.get("name"), "port": tp.get("port"),
                        "kind": tp.get("kind"), "payload": tp.get("payload"),
                    }
                else:
                    tp["status"] = "expired"
                    tp["result"] = "Sem resposta do computador coletor dentro do tempo limite"
                    tp["completed_at"] = stamp
                    win.save(cur, TEST_PRINT_SETTING, tp)
            except (ValueError, TypeError):
                pass
        result["poll_seconds"] = _adaptive_poll_seconds(cur, payload.station, now.timestamp())
    result["agent_version"] = AGENT_VERSION
    if payload.agent_version != AGENT_VERSION:
        from pathlib import Path
        script_path = Path(__file__).resolve().parent / "static" / "print-agent-windows.ps1"
        try:
            result["agent_update"] = base64.b64encode(
                gzip.compress(script_path.read_bytes(), mtime=0)).decode("ascii")
        except OSError:
            pass
    return result


@router.get("/printer/windows")
def windows_settings(request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        now = datetime.now(timezone.utc).timestamp()
        selection = win.read(cur, win.SELECTION)
        stations = win.collectors(cur, now)
        rows = []
        for report in sorted(stations.values(), key=lambda item: -(item.get("seen") or 0)):
            row = dict(report)
            row["online"] = win.recent(row, now)
            row["is_selected"] = bool(selection and str(selection.get("station")) == str(row.get("station")))
            row["checks"] = _station_checks(row, now)
            rows.append(row)
        latest = rows[0] if rows else win.read(cur, win.INVENTORY)
        if isinstance(latest, dict):
            latest = {**latest, "online": win.recent(latest, now), "checks": _station_checks(latest, now)}
        return {"inventory": latest, "online": win.recent(latest, now), "stations": rows,
                "selection": selection, "server_time": now,
                "agent_version": AGENT_VERSION,
                "test_print": _test_print_public(win.read(cur, TEST_PRINT_SETTING), now),
                "manual_network_printers": manual_network_printers(cur),
                "tests": sorted(set(_test_senders()) | set(win.read(cur,win.SIMULATIONS))),
                "senders": load_settings(cur).senders}


@router.put("/printer/windows")
def save_windows(payload: win.Selection, request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        selection = payload.model_dump(mode="json")
        win.validate(selection,win.collectors(cur))
        selection["revision"]=secrets.token_hex(16)
        win.save(cur,win.SELECTION,selection)
        return selection


@router.post("/printer/windows/scan-network")
def request_network_scan(request: Request):
    _require_printer_admin(request)
    stamp = datetime.now(timezone.utc).isoformat()
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        win.save(cur, NETWORK_SCAN_SETTING, {"requested_at": stamp, "requested_by": actor(request)})
    return {"requested": True, "requested_at": stamp}


@router.post("/printer/windows/test-print")
def request_test_print(payload: TestPrintIn, request: Request):
    _require_printer_admin(request)
    now = datetime.now(timezone.utc)
    now_ts = now.timestamp()
    stamp = now.isoformat()
    if _VIRTUAL_PRINTER_RE.search(payload.name + " " + payload.port):
        raise HTTPException(422, "Selecione uma impressora térmica física para o teste")
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        previous = _test_print_public(win.read(cur, TEST_PRINT_SETTING), now_ts)
        if previous and previous.get("status") in {"pending", "claimed"}:
            raise HTTPException(409, "Já existe um teste de impressão em andamento. Aguarde o resultado antes de solicitar outro.")
        report = win.report_for(win.collectors(cur, now_ts), payload.station)
        if not report or not win.recent(report, now_ts):
            raise HTTPException(409, "Computador sem comunicação. Atualize a lista e tente novamente quando ele estiver online.")
        matches = [item for item in report.get("printers", [])
                   if item.get("name") == payload.name and item.get("port") == payload.port
                   and item.get("kind") == payload.kind]
        if len(matches) != 1:
            raise HTTPException(409, "A impressora não está mais no inventário deste computador. Atualize a lista.")
        if matches[0].get("offline"):
            raise HTTPException(409, "A impressora está marcada como offline neste computador. Verifique antes de testar.")
        if str(report.get("agent_version") or "") != AGENT_VERSION:
            raise HTTPException(409, "O computador coletor ainda está com uma versão anterior do agente. A atualização automática para "
                                + AGENT_VERSION + " ocorre ao conectar; aguarde e tente novamente.")
        operator = actor(request)
        request_id = secrets.token_hex(12)
        test_payload = {
            "training": True, "copies": 2, "origin": "presencial", "test_print": True,
            "order": {
                "order_number": "TESTE", "customer_name": "SEM VALOR COMERCIAL",
                "requested_at": stamp, "seller_name": operator, "payment_method": "nao_informado",
            },
            "items": [{"quantity": 1, "name": "TESTE DE IMPRESSAO", "price": "0.00"}],
        }
        record = {
            "id": request_id, "station": str(payload.station), "name": payload.name,
            "port": payload.port, "kind": payload.kind, "status": "pending",
            "requested_by": operator, "requested_at": stamp, "payload": test_payload,
        }
        win.save(cur, TEST_PRINT_SETTING, record)
        _record_print_log(cur, "teste_impressao_solicitado", actor=operator,
                          device_id=str(payload.station), copies=2, status="pendente",
                          printer={"name": payload.name, "port": payload.port,
                                   "kind": payload.kind, "mode": payload.kind},
                          details={"test_id": request_id, "station": str(payload.station),
                                   "station_label": report.get("label"),
                                   "agent_version": report.get("agent_version"),
                                   "teste": True})
    return {"ok": True, "test_print": _test_print_public(record, now_ts)}


@router.post("/printer/windows/network-printers")
def add_manual_network_printer(payload: NetworkPrinterIn, request: Request):
    _require_printer_admin(request)
    host = _normalize_private_ipv4(payload.host)
    port = int(payload.port)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        items = manual_network_printers(cur)
        if any(item["host"] == host and item["port"] == port for item in items):
            raise HTTPException(409, "Este IP:porta já está cadastrado")
        if len(items) >= 30:
            raise HTTPException(409, "Limite de 30 impressoras IP cadastradas atingido")
        label = re.sub(r"\s+", " ", payload.label).strip()[:120]
        item = {"name": label or f"Impressora de rede {host}:{port}", "host": host,
                "port": port, "added_by": actor(request),
                "added_at": datetime.now(timezone.utc).isoformat()}
        items.append(item)
        win.save(cur, NETWORK_MANUAL_SETTING, {"printers": items})
    return {"ok": True, "printer": item, "printers": items}


@router.delete("/printer/windows/network-printers")
def remove_manual_network_printer(request: Request, host: str, port: int = 9100):
    _require_printer_admin(request)
    host = _normalize_private_ipv4(host)
    port = int(port)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        items = manual_network_printers(cur)
        item = next((entry for entry in items if entry["host"] == host and entry["port"] == port), None)
        if not item:
            raise HTTPException(404, "Impressora IP não encontrada no cadastro manual")
        selection = win.read(cur, win.SELECTION)
        if (selection and str(selection.get("mode") or "") != "paused"
                and str(selection.get("kind") or "") == "network"
                and str(selection.get("port") or "") == f"{host}:{port}"):
            raise HTTPException(409, "Esta impressora IP está em uso pelo coletor. Troque ou pause a impressão antes de remover.")
        remaining = [entry for entry in items if not (entry["host"] == host and entry["port"] == port)]
        win.save(cur, NETWORK_MANUAL_SETTING, {"printers": remaining})
    return {"ok": True, "printers": remaining}


@router.post("/printer/training-sender")
def enable_training(payload: win.TrainingSender, request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (RECEIVER_SYNC_LOCK,))
        if payload.sender == receiver_number(cur) or payload.sender not in load_settings(cur).senders:
            raise HTTPException(409,"Selecione um remetente autorizado, diferente do receptor.")
        if _is_admin_test_sender(payload.sender):
            raise HTTPException(409,"O número admin de testes (final 666) segue o fluxo real e pode ser cancelado com estorno de estoque.")
        tests = win.read(cur,win.SIMULATIONS)
        tests.setdefault(payload.sender, int(time.time())+1)
        win.save(cur,win.SIMULATIONS,tests)
        return {"ok":True}


@router.get("/queue-revision")
def queue_revision():
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        return cur.execute("SELECT COALESCE(max(id),0)::text AS revision FROM print_agent_queue").fetchone()


def _prepare_training(cur, qid, text, stamp):
    try:
        _, _, items, _, _, _ = parse_text_order(text)
    except HTTPException:
        return
    payload = {"training":True,"copies":2,"origin":"whatsapp","training_state":"queued",
               "order":{"order_number":"TESTE","customer_name":"SEM VALOR COMERCIAL",
                        "requested_at":stamp.isoformat(),"seller_name":"TESTE"},
               "items":[{"quantity":qty,"name":name,"price":str(price)} for qty,name,price in items]}
    cur.execute("""UPDATE print_agent_queue SET payload_snapshot=%s::jsonb, copies=2
        WHERE id=%s AND wa4_review=%s AND order_id IS NULL AND payload_snapshot IS NULL""",
        (json.dumps(payload),qid,_TEST_REVIEW))


def _claim_training(cur):
    return cur.execute("""WITH job AS (
        SELECT id FROM print_agent_queue WHERE order_id IS NULL AND wa4_review=%s
        AND payload_snapshot->>'training_state'='queued' AND payload_snapshot->>'training'='true'
        ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
        UPDATE print_agent_queue q SET payload_snapshot=jsonb_set(q.payload_snapshot,'{training_state}','"claimed"')
        FROM job WHERE q.id=job.id RETURNING q.id,q.payload_snapshot""",(_TEST_REVIEW,)).fetchone()


@router.post("/native/next")
def claim_native_receipt(request: Request):
    _authorize_native_printer(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        supports_tests = win.active(cur,request.query_params)
        cur.execute("""INSERT INTO app_settings(chave,valor,descricao) VALUES (%s,%s,%s)
            ON CONFLICT (chave) DO UPDATE SET valor=EXCLUDED.valor""",
            (NATIVE_HEARTBEAT_KEY, json.dumps(datetime.now(timezone.utc).isoformat()), "Última consulta do coletor térmico"))
        entry = cur.execute("""SELECT q.id,q.order_id,q.payload_snapshot
            FROM print_agent_queue q JOIN customer_orders o ON o.id=q.order_id
            JOIN customer_order_checkouts checkout ON checkout.order_id=o.id
            WHERE q.issued_at IS NULL AND q.payload_snapshot->>'native_eligible'='true' AND o.status<>'cancelado'
            AND (o.metadata->'paid_print_stock_applied'='true'::jsonb OR
                 (q.message_id IS NULL AND COALESCE(o.metadata->>'capture_channel','')<>'wa4'
                  AND NOT (COALESCE(o.metadata,'{}'::jsonb) ? 'paid_print_stock_applied')
                  AND NOT EXISTS (SELECT 1 FROM customer_order_events ev
                                  WHERE ev.order_id=o.id AND ev.event_type='whatsapp_04_vinculado')))
            ORDER BY q.id LIMIT 1 FOR UPDATE OF q SKIP LOCKED""").fetchone()
        if not entry and supports_tests:
            test = _claim_training(cur)
            if test:
                return {**test["payload_snapshot"],"queue_id":test["id"],"copies":2}
        if not entry:
            return None
        cur.execute("""UPDATE print_agent_queue SET issued_at=now(),issued_by='Coletor térmico',
            payload_snapshot=payload_snapshot || '{"native_state":"claimed"}'::jsonb WHERE id=%s""", (entry["id"],))
        _record_event(cur, "coupon_print_authorized", queue_id=entry["id"], order_id=entry["order_id"],
                      operator="Coletor térmico", copies=2, details={"channel": "thermal_spooler"})
        return {**entry["payload_snapshot"], "queue_id": entry["id"], "copies": 2}


@router.post("/native/result")
def record_native_print_result(payload: NativePrintResult, request: Request):
    _authorize_native_printer(request)
    state = "spooled" if payload.accepted else "needs_review"
    event_type = "native_print_spooled" if payload.accepted else "native_print_needs_review"
    printer = {
        "name": payload.printer_name or None, "port": payload.printer_port or None,
        "kind": payload.printer_kind or None, "host": payload.printer_host or None,
        "mode": payload.mode or payload.printer_kind or None,
    }
    log_details = payload.model_dump(exclude_none=True)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute("""UPDATE print_agent_queue SET payload_snapshot=payload_snapshot ||
            jsonb_build_object('native_state',%s::text)
            WHERE id=%s AND payload_snapshot->>'native_state'='claimed' RETURNING order_id""",
            (state, payload.job_id)).fetchone()
        if row:
            cur.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                VALUES (%s,'customer_order',%s,%s::jsonb)""",
                ("native_print_" + state, row["order_id"], json.dumps({"job_id": payload.job_id, "copies": 2})))
            _record_print_log(cur, event_type, queue_id=payload.job_id, order_id=row["order_id"],
                              actor="Coletor térmico", device_id=payload.station or None,
                              copies=2, job_id=payload.job_id,
                              status="concluida" if payload.accepted else "falha",
                              printed=bool(payload.accepted), printer=printer,
                              details=log_details, duration_ms=payload.elapsed_ms)
        else:
            row = cur.execute("""UPDATE print_agent_queue SET payload_snapshot=payload_snapshot ||
                jsonb_build_object('training_state',%s::text)
                WHERE id=%s AND order_id IS NULL AND wa4_review=%s AND payload_snapshot->>'training_state'='claimed'
                RETURNING id""",(state,payload.job_id,_TEST_REVIEW)).fetchone()
            if row:
                log_details["treinamento"] = True
                _record_print_log(cur, event_type, queue_id=payload.job_id, order_id=None,
                                  actor="Coletor térmico", device_id=payload.station or None,
                                  copies=2, job_id=payload.job_id,
                                  status="concluida" if payload.accepted else "falha",
                                  printed=bool(payload.accepted), printer=printer,
                                  details=log_details, duration_ms=payload.elapsed_ms)
    return {"recorded": bool(row)}


@router.get("/native/agent-installer")
def download_native_agent_installer(request: Request):
    _require_printer_admin(request)
    token = _native_printer_token()
    if not token:
        raise HTTPException(503, "Token do coletor nativo ainda não configurado no servidor")
    from pathlib import Path
    template = (Path(__file__).resolve().parent / "static" / "print-agent-windows.ps1").read_text(encoding="utf-8")
    base = os.getenv("PUBLIC_PANEL_BASE_URL", "https://atual.cloudhoster.app/painel-operacional").rstrip("/")
    config = json.dumps({"base_url": base, "token": token, "poll_seconds": 4, "label": ""}, ensure_ascii=False)
    instalar = r'''$ErrorActionPreference = 'Stop'
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
$dst = Join-Path $env:LOCALAPPDATA 'AtualPecas\Agente'
New-Item -ItemType Directory -Force -Path $dst | Out-Null
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like '*AtualPecas\Agente\agente.ps1*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 500
Copy-Item -Force (Join-Path $src 'agente.ps1') (Join-Path $dst 'agente.ps1')
Copy-Item -Force (Join-Path $src 'config.json') (Join-Path $dst 'config.json')
$startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
$vbs = Join-Path $startup 'AtualPecasAgente.vbs'
$ps1 = Join-Path $dst 'agente.ps1'
$line = 'CreateObject("WScript.Shell").Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""' + $ps1 + '""", 0, False'
Set-Content -Path $vbs -Value $line -Encoding ASCII
Start-Process wscript.exe -ArgumentList ('"' + $vbs + '"')
Write-Host 'Agente Atual Pecas instalado e iniciado.'
'''
    cmd = "@echo off\r\npowershell -NoProfile -ExecutionPolicy Bypass -File \"%~dp0instalar.ps1\"\r\npause\r\n"
    leia = ("Agente de impressao Atual Pecas - Windows\r\n\r\n"
            "1. Extraia todos os arquivos deste ZIP para uma pasta.\r\n"
            "2. Execute INSTALAR.cmd (duplo clique).\r\n"
            "3. O agente inicia com o Windows e aparece no painel em Agente de impressao > Computador coletor.\r\n"
            "4. No painel, clique em Usar como coletor na impressora desejada.\r\n"
            "5. Para desinstalar, apague a pasta %LOCALAPPDATA%\\AtualPecas\\Agente e o atalho AtualPecasAgente.vbs da pasta Inicializar.\r\n")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("agente.ps1", template)
        archive.writestr("config.json", config)
        archive.writestr("instalar.ps1", instalar)
        archive.writestr("INSTALAR.cmd", cmd)
        archive.writestr("LEIA-ME.txt", leia)
    return Response(content=buffer.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="Agente_AtualPecas_Windows.zip"',
                             "Cache-Control": "no-store"})


@router.post("/queue/{queue_id}/issue")
def prepare_print(queue_id: int, request: Request):
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        device_id = _require_printer_lease(cur, request)
        entry = cur.execute("SELECT * FROM print_agent_queue WHERE id=%s FOR UPDATE", (queue_id,)).fetchone()
        if not entry or not entry["order_id"]:
            raise HTTPException(409, "Vincule um pedido cadastrado antes de emitir o cupom")
        order = cur.execute("""SELECT status,metadata FROM customer_orders
            WHERE id=%s AND status<>'cancelado' FOR UPDATE""", (entry["order_id"],)).fetchone()
        if not order:
            raise HTTPException(409, "O pedido foi cancelado")
        if not cur.execute("SELECT 1 FROM customer_order_checkouts WHERE order_id=%s",
                           (entry["order_id"],)).fetchone():
            raise HTTPException(409, "O cupom só pode ser impresso após confirmar o pagamento")
        from .main import _guard_wa4
        _guard_wa4(cur, entry["order_id"], order["metadata"], dispatch=True)
        native = entry["payload_snapshot"] or {}
        if native_printer_ready(cur) and native.get("native_eligible") and (
                not entry["issued_at"] or native.get("native_state") == "claimed"):
            raise HTTPException(409, "O cupom está sob controle do coletor térmico")
        if entry["issued_at"] and entry["payload_snapshot"]:
            if entry["copies"] != 2:
                cur.execute("UPDATE print_agent_queue SET copies=2 WHERE id=%s", (queue_id,))
            _record_event(cur, "coupon_reprinted", queue_id=queue_id, order_id=entry["order_id"],
                          operator=actor(request), device_id=device_id, copies=2,
                          details={"sale_origin": entry["sale_origin"]})
            return {**entry["payload_snapshot"], "copies": 2, "reprint": True}
        # Rebuild at first issue in case an operator edited the order after intake.
        payload = _save_coupon_snapshot(cur, entry, actor(request))
        cur.execute("UPDATE print_agent_queue SET issued_at=now(),issued_by=%s WHERE id=%s",
                    (actor(request), queue_id))
        _record_event(cur, "coupon_print_authorized", queue_id=queue_id, order_id=entry["order_id"],
                      operator=actor(request), device_id=device_id, copies=payload["copies"])
        return payload


@router.post("/queue/{queue_id}/printed")
def print_dialog_closed(queue_id: int, request: Request):
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        device_id = _require_printer_lease(cur, request)
        entry = cur.execute("SELECT id,order_id,copies,issued_at,sale_origin FROM print_agent_queue WHERE id=%s FOR UPDATE",
                            (queue_id,)).fetchone()
        if not entry or not entry["issued_at"]:
            raise HTTPException(409, "Gere o cupom antes de registrar a impressão")
        _record_event(cur, "print_dialog_closed", queue_id=queue_id, order_id=entry["order_id"],
                      operator=actor(request), device_id=device_id, copies=entry["copies"],
                      details={"sale_origin": entry["sale_origin"], "meaning": "print_dialog_closed_not_hardware_confirmation"})
    return {"recorded": True, "physical_output_confirmed": False}


def _print_log_entry(row):
    local = row["created_at"].astimezone(ZoneInfo("America/Sao_Paulo")) if row.get("created_at") else None
    details = row.get("details")
    if isinstance(details, str):
        try:
            details = json.loads(details)
        except (TypeError, ValueError):
            details = {"raw": details}
    if not isinstance(details, dict):
        details = {}
    total_amount = row.get("total_amount")
    if total_amount is not None:
        try:
            total_amount = float(total_amount)
        except (TypeError, ValueError):
            total_amount = None
    def sn(value):
        return "Sim" if value else "Não"
    return {
        "id": row["id"],
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "data": local.strftime("%d/%m/%Y") if local else None,
        "hora": local.strftime("%H:%M:%S") if local else None,
        "data_hora": local.strftime("%d/%m/%Y %H:%M:%S") if local else None,
        "event_type": row.get("event_type"),
        "evento": row.get("event_label") or row.get("event_type"),
        "status": row.get("status"),
        "queue_id": row.get("queue_id"),
        "order_id": str(row["order_id"]) if row.get("order_id") else None,
        "pedido": row.get("order_number"),
        "status_pedido": row.get("order_status"),
        "cliente": row.get("customer_name"),
        "cliente_telefone": row.get("customer_phone"),
        "cliente_encontrado": bool(row.get("customer_found")),
        "cliente_encontrado_sn": sn(row.get("customer_found")),
        "operador": row.get("actor"),
        "operador_atuou": bool(row.get("operator_acted")),
        "operador_atuou_sn": sn(row.get("operator_acted")),
        "operador_atualizou": bool(row.get("operator_updated")),
        "operador_atualizou_sn": sn(row.get("operator_updated")),
        "impressao_concluida": bool(row.get("printed")),
        "impressao_concluida_sn": sn(row.get("printed")),
        "vias": row.get("copies"),
        "job_id": row.get("job_id"),
        "impressora": row.get("printer_name"),
        "porta": row.get("printer_port"),
        "tipo_impressora": row.get("printer_kind"),
        "host": row.get("printer_host"),
        "modo": row.get("print_mode"),
        "hardware_id": row.get("printer_hardware_id"),
        "estacao": row.get("station_label"),
        "device_id": row.get("device_id"),
        "agent_version": row.get("agent_version"),
        "canal": row.get("channel"),
        "origem_venda": row.get("sale_origin"),
        "message_id": row.get("message_id"),
        "remetente": row.get("sender"),
        "itens": row.get("total_items"),
        "valor_total": total_amount,
        "duracao_ms": row.get("duration_ms"),
        "detalhes": details,
    }


def _print_log_csv(entries):
    buffer = io.StringIO()
    headers = ["ID", "Data", "Hora", "Evento", "Status", "Pedido", "Status do pedido", "Fila",
               "Cliente", "Telefone", "Cliente encontrado (S/N)", "Operador",
               "Operador atuou (S/N)", "Operador atualizou (S/N)", "Impressão concluída (S/N)",
               "Vias", "Job ID", "Impressora", "Porta", "Tipo de impressora", "Host", "Modo",
               "Hardware ID", "Estação", "Device ID", "Versão do agente", "Canal",
               "Origem da venda", "Mensagem ID", "Remetente", "Itens", "Valor total (R$)",
               "Duração (ms)", "Detalhes (JSON)"]
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(headers)
    for e in entries:
        writer.writerow([
            e.get("id"), e.get("data"), e.get("hora"), e.get("evento"), e.get("status"),
            e.get("pedido"), e.get("status_pedido"), e.get("queue_id"), e.get("cliente"),
            e.get("cliente_telefone"), e.get("cliente_encontrado_sn"), e.get("operador"),
            e.get("operador_atuou_sn"), e.get("operador_atualizou_sn"), e.get("impressao_concluida_sn"),
            e.get("vias"), e.get("job_id"), e.get("impressora"), e.get("porta"),
            e.get("tipo_impressora"), e.get("host"), e.get("modo"), e.get("hardware_id"),
            e.get("estacao"), e.get("device_id"), e.get("agent_version"), e.get("canal"),
            e.get("origem_venda"), e.get("message_id"), e.get("remetente"), e.get("itens"),
            (f"{e['valor_total']:.2f}" if e.get("valor_total") is not None else ""),
            e.get("duracao_ms"), json.dumps(e.get("detalhes") or {}, ensure_ascii=False, default=str),
        ])
    return "\ufeff" + buffer.getvalue()


def _print_log_txt(entries, generated_at):
    lines = [f"Atual Peças — Logs de impressão — gerado em {generated_at}", ""]
    for e in entries:
        lines.append(f"[{e.get('data_hora') or ''}] {e.get('evento') or e.get('event_type')} ({e.get('status') or '-'}) · Log #{e.get('id')}")
        lines.append(f"  Data/Hora: {e.get('data') or '-'} {e.get('hora') or '-'}")
        lines.append(f"  Pedido: {e.get('pedido') or '-'} · Status do pedido: {e.get('status_pedido') or '-'} · Fila: {e.get('queue_id') or '-'}")
        lines.append(f"  Cliente: {e.get('cliente') or '-'} · Telefone: {e.get('cliente_telefone') or '-'} · Cliente encontrado (S/N): {e.get('cliente_encontrado_sn')}")
        lines.append(f"  Operador: {e.get('operador') or '-'} · Operador atuou (S/N): {e.get('operador_atuou_sn')} · Operador atualizou (S/N): {e.get('operador_atualizou_sn')}")
        lines.append(f"  Impressão concluída (S/N): {e.get('impressao_concluida_sn')} · Vias: {e.get('vias') if e.get('vias') is not None else '-'} · Job ID: {e.get('job_id') or '-'}")
        lines.append(f"  Impressora: {e.get('impressora') or '-'} · Porta: {e.get('porta') or '-'} · Tipo: {e.get('tipo_impressora') or '-'} · Modo: {e.get('modo') or '-'} · Host: {e.get('host') or '-'} · Hardware: {e.get('hardware_id') or '-'}")
        lines.append(f"  Estação: {e.get('estacao') or '-'} · Device: {e.get('device_id') or '-'} · Agente: {e.get('agent_version') or '-'}")
        lines.append(f"  Canal: {e.get('canal') or '-'} · Origem da venda: {e.get('origem_venda') or '-'} · Mensagem: {e.get('message_id') or '-'} · Remetente: {e.get('remetente') or '-'}")
        lines.append(f"  Itens: {e.get('itens') if e.get('itens') is not None else '-'} · Valor total: {e.get('valor_total') if e.get('valor_total') is not None else '-'} · Duração: {e.get('duracao_ms') if e.get('duracao_ms') is not None else '-'} ms")
        lines.append("  Detalhes: " + json.dumps(e.get("detalhes") or {}, ensure_ascii=False, default=str))
        lines.append("")
    return "\n".join(lines)


@router.get("/print-logs")
def list_print_logs(
    days: int | None = Query(default=None, ge=1, le=3650),
    status: str | None = Query(default=None, max_length=80),
    event_type: str | None = Query(default=None, max_length=80),
    order_number: int | None = Query(default=None, ge=1),
    limit: int = Query(default=500, ge=1, le=5000),
    format: str = Query(default="json", pattern="^(json|csv|txt)$"),
):
    where = ["1=1"]
    params = []
    if days is not None:
        where.append("created_at >= now() - (%s * interval '1 day')")
        params.append(days)
    if status:
        where.append("status=%s")
        params.append(status)
    if event_type:
        where.append("event_type=%s")
        params.append(event_type)
    if order_number is not None:
        where.append("order_number=%s")
        params.append(order_number)
    where_sql = " AND ".join(where)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        summary = cur.execute(f"""SELECT count(*)::int AS total,
            count(*) FILTER (WHERE printed)::int AS impressoes_concluidas,
            count(*) FILTER (WHERE status='falha')::int AS falhas,
            count(*) FILTER (WHERE event_type='coupon_reprinted')::int AS reimpressoes,
            count(*) FILTER (WHERE customer_found)::int AS clientes_encontrados,
            count(*) FILTER (WHERE operator_acted)::int AS operadores_atuaram,
            count(*) FILTER (WHERE operator_updated)::int AS operadores_atualizaram,
            coalesce(sum(copies),0)::int AS total_vias
            FROM print_agent_print_logs WHERE {where_sql}""", params).fetchone()
        rows = cur.execute(f"""SELECT * FROM print_agent_print_logs
            WHERE {where_sql} ORDER BY created_at DESC, id DESC LIMIT %s""", params + [limit]).fetchall()
    entries = [_print_log_entry(row) for row in rows]
    generated = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M:%S")
    if format == "csv":
        stamp = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y%m%d_%H%M%S")
        return Response(content=_print_log_csv(entries), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="logs_impressao_{stamp}.csv"',
                                 "Cache-Control": "no-store"})
    if format == "txt":
        stamp = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y%m%d_%H%M%S")
        return Response(content=_print_log_txt(entries, generated), media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="logs_impressao_{stamp}.txt"',
                                 "Cache-Control": "no-store"})
    return {"generated_at": generated, "filters": {"days": days, "status": status,
            "event_type": event_type, "order_number": order_number, "limit": limit},
            "summary": summary, "count": len(entries), "entries": entries}


@router.get("/print-logs/settings")
def get_print_log_settings():
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        model = load_print_log_settings(cur)
    return {"retention_days": model.retention_days, "options": list(PRINT_LOG_RETENTION_OPTIONS)}


@router.put("/print-logs/settings")
def save_print_log_settings(payload: PrintLogSettings, request: Request):
    _require_printer_admin(request)
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("""INSERT INTO app_settings(chave,valor,descricao) VALUES (%s,%s,%s)
            ON CONFLICT (chave) DO UPDATE SET valor=EXCLUDED.valor""",
            (PRINT_LOG_SETTING, payload.model_dump_json(),
             "Retenção automática dos logs de impressão"))
    return payload.model_dump()


@router.post("/print-logs/clear")
def clear_print_logs(payload: PrintLogClearIn, request: Request):
    _require_printer_admin(request)
    if not payload.clear_all and payload.older_than_days is None:
        raise HTTPException(422, "Informe clear_all ou older_than_days")
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        if payload.older_than_days is not None:
            result = cur.execute(
                "DELETE FROM print_agent_print_logs WHERE created_at < now() - (%s * interval '1 day')",
                (int(payload.older_than_days),))
        else:
            result = cur.execute("DELETE FROM print_agent_print_logs")
        deleted = max(0, result.rowcount or 0)
        cur.execute("""INSERT INTO audit_events(event_type,entity_type,payload)
            VALUES ('print_logs_cleared','print_agent',%s::jsonb)""",
            (json.dumps({"actor": actor(request), "deleted": deleted,
                         "clear_all": bool(payload.clear_all),
                         "older_than_days": payload.older_than_days}, ensure_ascii=False),))
    return {"ok": True, "deleted": deleted}


def backfill_print_logs():
    """Popula logs históricos a partir de eventos/auditoria (idempotente por source_key)."""
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        schema = cur.execute("SELECT to_regclass('print_agent_print_logs') AS table_name").fetchone()
        table = schema["table_name"] if isinstance(schema, dict) else schema[0]
        if not table:
            return {"ready": False, "processed": 0}
        processed = 0
        events = cur.execute("""SELECT id,queue_id,order_id,event_type,actor,device_id,copies,
            details,created_at FROM print_agent_queue_events ORDER BY id""").fetchall()
        for ev in events:
            _record_print_log(cur, ev["event_type"], queue_id=ev["queue_id"], order_id=ev["order_id"],
                              actor=ev["actor"], device_id=ev["device_id"], copies=ev["copies"],
                              details=ev["details"] if isinstance(ev["details"], dict) else {},
                              created_at=ev["created_at"], source_key=f"event:{ev['id']}")
            processed += 1
        audits = cur.execute("""SELECT id,event_type,entity_id,payload,created_at FROM audit_events
            WHERE event_type IN ('native_print_spooled','native_print_needs_review','print_order_customer_reassigned')
            ORDER BY id""").fetchall()
        for audit in audits:
            payload = audit["payload"] if isinstance(audit["payload"], dict) else {}
            if audit["event_type"] == "print_order_customer_reassigned":
                _record_print_log(cur, "customer_updated", queue_id=payload.get("queue_id"),
                                  order_id=audit["entity_id"], actor=payload.get("actor") or "Operador",
                                  details=payload, created_at=audit["created_at"],
                                  source_key=f"audit:{audit['id']}")
            else:
                accepted = audit["event_type"] == "native_print_spooled"
                _record_print_log(cur, "native_print_spooled" if accepted else "native_print_needs_review",
                                  queue_id=payload.get("job_id"), order_id=audit["entity_id"],
                                  actor="Coletor térmico", copies=payload.get("copies") or 2,
                                  job_id=payload.get("job_id"),
                                  status="concluida" if accepted else "falha",
                                  printed=accepted, details=payload,
                                  created_at=audit["created_at"], source_key=f"audit:{audit['id']}")
            processed += 1
        return {"ready": True, "processed": processed}


@router.get("/storage")
def storage_report():
    with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
        current = _record_storage_sample(cur)
        history = cur.execute("""SELECT sample_date,database_bytes,print_queue_bytes,queue_rows,message_bodies
            FROM print_agent_storage_samples ORDER BY sample_date DESC LIMIT 30""").fetchall()
        config = load_settings(cur)
    ascending = list(reversed(history))
    daily_growth = None
    if len(ascending) >= 2:
        first, last = ascending[0], ascending[-1]
        days = (last["sample_date"] - first["sample_date"]).days
        if days > 0:
            daily_growth = (last["database_bytes"] - first["database_bytes"]) / days
    return {**current, "retention_days": config.retention_days,
            "estimated_daily_growth_bytes": daily_growth,
            "projection_days": (history[0]["sample_date"] - history[-1]["sample_date"]).days if len(history) > 1 else 0,
            "samples": history,
            "host_free_space_bytes": None,
            "note": "A projeção estima o crescimento do banco. O espaço livre do disco do computador não é medido por este endpoint."}
