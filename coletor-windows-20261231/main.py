import json
import asyncio
import base64
import binascii
import hashlib
import io
import logging
import os
import re
import secrets
import shutil
import threading
import time as system_time
import unicodedata
import zipfile
from contextlib import asynccontextmanager, contextmanager, nullcontext
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql as psycopg_sql
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .sheets_catalog import (
    BATTERY_MAX_ROW,
    BATTERY_SHEET_NAME,
    BATTERY_SPREADSHEET_ID,
    SCREEN_RANGE,
    SCREEN_SPREADSHEET_ID,
    parse_battery_grid,
    parse_screen_rows,
)
from . import customer_credits, operational_catalog
from .product_codes import category_product_code
from .product_dimensions import (
    CLONE_PRODUCT_UNCHANGED, PANEL_PRODUCT_COLOR_SQL, clone_product_identity,
    frame_type_sql, save_panel_product_color,
)
from .product_merge_rules import evaluate_merge_candidates
from .panel_auth import (
    ALL_PERMISSION_KEYS,
    COMBINED_ALLOWED_PERMISSION_KEYS,
    MOBILE_STOCK_ALLOWED_PERMISSION_KEYS,
    SELLER_ALLOWED_PERMISSION_KEYS,
    SESSION_TTL_SECONDS,
    check_csrf,
    cookie_secure,
    hash_password,
    new_session_token,
    permissions_allow,
    route_policy,
    token_digest,
    validate_level_permissions,
    verify_panel_proxy_request,
    verify_password,
)
from .shopping_list import build_shopping_items
from .commercial_backup import BackupError, make_database_backup

from .catalog_global_sql import VISIBLE_CTES, VISIBLE_PRODUCT

from .catalog_service_auth import (
    AUTHENTICATED,
    LEGACY_GET_COMPAT,
    NOT_CONFIGURED,
    catalog_service_request_status,
)

from .panel_bot_catalog_api import (
    _catalog_ready as panel_bot_catalog_ready,
    create_panel_bot_catalog_router,
    panel_catalog_preflight,
    panel_catalog_source_admin_state,
)

PANEL_FRAME_TYPE_SQL = frame_type_sql("p.frame_type", "p.name")
PANEL_CATEGORY_ID_SQL = """CASE WHEN COALESCE((SELECT profile.category_override FROM product_management_profiles profile
    WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.category_id FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE p.category_id END"""
PANEL_BRAND_ID_SQL = """CASE WHEN COALESCE((SELECT profile.brand_override FROM product_management_profiles profile
    WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.brand_id FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE p.brand_id END"""
PANEL_MANUFACTURER_ID_SQL = """CASE WHEN COALESCE((SELECT profile.manufacturer_override FROM product_management_profiles profile
    WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.manufacturer_id FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE p.manufacturer_id END"""
PANEL_QUALITY_ID_SQL = """CASE WHEN COALESCE((SELECT profile.quality_override FROM product_management_profiles profile
    WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.quality_level_id FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE p.quality_level_id END"""
PANEL_EFFECTIVE_FRAME_SQL = f"""CASE WHEN COALESCE((SELECT profile.frame_type_override FROM product_management_profiles profile
    WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.frame_type FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE {PANEL_FRAME_TYPE_SQL} END"""

try:
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build
except ImportError:  # keeps the API usable without the optional Sheets client
    Credentials = None
    build = None


DATABASE_URL = os.getenv("DATABASE_URL", "")
APP_NAME = os.getenv("APP_NAME", "Painel operacional")
# O catálogo comercial é mantido no banco do painel. A importação por Sheets
# permanece desativada em código para impedir entrada direta ou sincronização
# automática de planilhas no catálogo atendido pelo bot.
GOOGLE_SHEETS_IMPORT_ENABLED = False
STATIC_DIR = Path(__file__).parent / "static"

logger = logging.getLogger(__name__)


def _panel_catalog_source(conn, *, lock: bool = False) -> str:
    """Authority for this panel only; never changes the WhatsApp catalog."""
    suffix = " FOR SHARE" if lock else ""
    row = conn.execute(
        "SELECT source FROM panel_catalog_authority WHERE singleton=TRUE" + suffix
    ).fetchone()
    if not row:
        raise HTTPException(status_code=503, detail="Autoridade do catálogo não configurada")
    return row["source"]


def _panel_database_authoritative(conn) -> bool:
    return _panel_catalog_source(conn) == "database"


def _require_bot_database_authority(conn) -> None:
    if not _panel_database_authoritative(conn):
        raise HTTPException(status_code=503, detail="Catálogo do bot bloqueado: a fonte precisa ser o banco de dados")


async def automatic_sync_loop(interval_minutes: int):
    while True:
        await asyncio.sleep(interval_minutes * 60)
        try:
            with db() as conn:
                if _panel_database_authoritative(conn):
                    continue
            await asyncio.to_thread(sync_google_sheets)
        except Exception:
            logger.exception("Falha na sincronização automática do Google Sheets")


async def order_reservation_expiry_loop():
    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(expire_order_reservations)
        except Exception:
            logger.exception("Falha ao liberar reservas expiradas de pedidos")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        interval = max(0, int(os.getenv("GOOGLE_SYNC_INTERVAL_MINUTES", "30")))
    except ValueError:
        interval = 0
        logger.warning("GOOGLE_SYNC_INTERVAL_MINUTES inválido; sincronização automática desativada")
    try:
        has_sources = bool(_sheets_sources())
    except (ValueError, json.JSONDecodeError):
        has_sources = False
    credentials_path = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "")
    has_credentials = bool(credentials_path and Path(credentials_path).is_file())
    background_enabled = os.getenv("PANEL_BACKGROUND_TASKS", "true").strip().lower() not in {"0", "false", "no"}
    task = asyncio.create_task(automatic_sync_loop(interval)) if GOOGLE_SHEETS_IMPORT_ENABLED and background_enabled and interval and has_sources and has_credentials and not operational_catalog.configured() else None
    reservation_task = asyncio.create_task(order_reservation_expiry_loop()) if background_enabled else None
    print_agent_task = None
    if background_enabled:
        print_agent_task = asyncio.create_task(print_agent.maintenance_loop())
    elif print_agent.receiver_only_enabled():
        print_agent_task = asyncio.create_task(print_agent.receive_only_loop())
    elif print_agent.orders_only_enabled():
        print_agent_task = asyncio.create_task(print_agent.orders_only_loop())
    if task:
        logger.info("Sincronização automática habilitada; intervalo=%s minutos", interval)
    try:
        yield
    finally:
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if reservation_task:
            reservation_task.cancel()
            try:
                await reservation_task
            except asyncio.CancelledError:
                pass
        if print_agent_task:
            print_agent_task.cancel()
            try:
                await print_agent_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title=APP_NAME, version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@contextmanager
def db():
    password_file = os.getenv("DATABASE_PASSWORD_FILE")
    if password_file:
        connection = {
            "host": os.getenv("DATABASE_HOST", "bd"),
            "port": int(os.getenv("DATABASE_PORT", "5432")),
            "dbname": os.getenv("DATABASE_NAME", "painel_atual_pecas"),
            "user": os.getenv("DATABASE_USER", "painel"),
            "password": Path(password_file).read_text(encoding="utf-8").strip(),
        }
        connector = psycopg.connect(**connection, row_factory=dict_row)
    else:
        if not DATABASE_URL:
            raise RuntimeError("Configure DATABASE_URL or DATABASE_PASSWORD_FILE")
        connector = psycopg.connect(DATABASE_URL, row_factory=dict_row)
    with connector as conn:
        yield conn


PANEL_SESSION_COOKIE = "atual_panel_session"
PANEL_CSRF_COOKIE = "atual_panel_csrf"
PANEL_OPEN_AUTH_PATHS = {
    "/api/auth/status",
    "/api/auth/csrf",
    "/api/auth/login",
}
PANEL_PROXY_NONCES: dict[str, int] = {}
PANEL_PROXY_NONCES_LOCK = threading.Lock()
PANEL_PROXY_HEADER_NAMES = (
    "x-atual-panel-proxy-ts",
    "x-atual-panel-proxy-nonce",
    "x-atual-panel-proxy-signature",
)


def _read_panel_proxy_secret() -> bytes:
    secret_path = os.getenv("PANEL_PROXY_HMAC_FILE", "").strip()
    if not secret_path:
        return b""
    try:
        return Path(secret_path).read_bytes().strip()
    except OSError:
        return b""


async def _panel_proxy_admin(request: Request) -> tuple[dict[str, Any] | None, bool]:
    supplied = any(request.headers.get(name) for name in PANEL_PROXY_HEADER_NAMES)
    if not supplied:
        return None, False

    body = await request.body()
    secret = _read_panel_proxy_secret()
    timestamp = request.headers.get(PANEL_PROXY_HEADER_NAMES[0])
    nonce = request.headers.get(PANEL_PROXY_HEADER_NAMES[1])
    signature = request.headers.get(PANEL_PROXY_HEADER_NAMES[2])
    query = request.scope.get("query_string", b"").decode("latin-1")
    if not verify_panel_proxy_request(
        secret,
        timestamp,
        nonce,
        signature,
        request.method,
        request.url.path,
        query,
        body,
    ):
        return None, True

    # The proxy runs as one panel-admin instance. Reject assertion replay and
    # keep only recent nonces in memory; signing also binds the body and route.
    now = int(system_time.time())
    with PANEL_PROXY_NONCES_LOCK:
        expired = [key for key, seen_at in PANEL_PROXY_NONCES.items() if now - seen_at > 120]
        for key in expired:
            PANEL_PROXY_NONCES.pop(key, None)
        if nonce in PANEL_PROXY_NONCES:
            return None, True
        PANEL_PROXY_NONCES[nonce] = now

    # Preserve the body for FastAPI after verification by the outer middleware.
    request._body = body
    body_sent = False

    async def replay_body():
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    request._receive = replay_body
    return {
        "username": "silvana-master",
        "display_name": "Silvana",
        "login_mode": "admin",
        "access_level_name": "Proprietária",
        "access_level_code": "owner-master",
        "permissions": [],
        "external_admin": True,
    }, False


def _panel_session(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    with db() as conn:
        row = conn.execute(
            """SELECT s.id AS session_id,s.csrf_digest,u.id AS user_id,u.username,u.display_name,
                      l.id AS access_level_id,l.code AS access_level_code,l.name AS access_level_name,
                      l.login_mode,
                      (l.login_mode='delegated_admin' AND EXISTS (
                        SELECT 1 FROM panel_owner_equivalences oe
                         WHERE oe.user_id=u.id AND oe.revoked_at IS NULL
                      )) AS owner_equivalent,
                      COALESCE((SELECT array_agg(q.permission_key ORDER BY q.permission_key) FROM (
                        SELECT p.permission_key FROM panel_access_permissions p
                        WHERE p.access_level_id=l.id AND NOT EXISTS (
                          SELECT 1 FROM panel_user_permissions o WHERE o.user_id=u.id
                          AND o.permission_key=p.permission_key AND o.enabled=FALSE)
                        UNION
                        SELECT o.permission_key FROM panel_user_permissions o
                        WHERE o.user_id=u.id AND o.enabled=TRUE
                      ) q),ARRAY[]::text[]) AS permissions
               FROM panel_sessions s
               JOIN panel_users u ON u.id=s.user_id
               JOIN panel_access_levels l ON l.id=u.access_level_id
               LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
               WHERE s.token_digest=%s AND s.revoked_at IS NULL AND s.expires_at>now()
                 AND u.active=TRUE AND l.active=TRUE AND cp.archived_at IS NULL AND cp.deleted_at IS NULL""",
            (token_digest(token),),
        ).fetchone()
        if row:
            row['permanent_permissions'] = list(row['permissions'])
            temporary = conn.execute("""SELECT unnest(permissions) AS permission_key FROM panel_user_temporary_permissions
                WHERE user_id=%s AND expires_at>now()""",(str(row['user_id']),)).fetchall()
            row['permissions'] = sorted(set(row['permissions']) | {item['permission_key'] for item in temporary})
            if row['owner_equivalent']:
                # A identidade e a sessão continuam sendo as do colaborador.
                row['login_mode'] = 'admin'
    return row


@app.middleware("http")
async def enforce_panel_access(request: Request, call_next):
    # Parametros numericos vindos do cliente podem chegar como "NaN" e
    # causar 422 antes de qualquer handler. Normalizar antes do roteamento.
    try:
        qs = request.scope.get("query_string", b"")
        if b"NaN" in qs or b"undefined" in qs:
            qs = re.sub(
                rb"([?&](?:offset|limit|page|productPage)=)(?:NaN|undefined)\b",
                rb"\g<1>0", qs, flags=re.IGNORECASE)
            request.scope["query_string"] = qs
    except Exception:
        pass
    path = request.url.path
    service_auth_path = (
        "/api/bot/panel-catalog/products"
        if path == "/api/bot/panel-catalog/identify-code"
        else path
    )
    auth_status = catalog_service_request_status(
        service_auth_path,
        request.method,
        request.headers.get("authorization"),
        os.getenv("BOT_CATALOG_API_TOKEN_FILE"),
        legacy_get_compat_enabled=(
            path != "/api/bot/panel-catalog/identify-code"
            and os.getenv("BOT_CATALOG_LEGACY_GET_COMPAT", "").strip() == "1"
        ),
    )
    if auth_status == LEGACY_GET_COMPAT:
        # Explicitly opted-in legacy GETs bypass only this new service-token
        # gate; do not mark them as token-authenticated or alter browser state.
        return await call_next(request)
    if auth_status is not None:
        if auth_status == NOT_CONFIGURED:
            return JSONResponse(
                {"detail": "Integração de catálogo indisponível"},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        if auth_status != AUTHENTICATED:
            return JSONResponse(
                {"detail": "Credencial de serviço inválida"},
                status_code=401,
                headers={"Cache-Control": "no-store", "WWW-Authenticate": "Bearer"},
            )
        request.state.catalog_service_authenticated = True
        return await call_next(request)

    try:
        external_admin, invalid_assertion = await _panel_proxy_admin(request)
    except Exception:
        logger.exception("Falha ao validar identidade administrativa do proxy")
        return JSONResponse({"detail": "Autenticação temporariamente indisponível"}, status_code=503)
    if invalid_assertion:
        return JSONResponse({"detail": "Identidade administrativa inválida"}, status_code=401)
    if external_admin:
        request.state.panel_user = external_admin

    if not path.startswith("/api/") or path in PANEL_OPEN_AUTH_PATHS:
        if path == "/api/auth/login" and request.method.upper() == "POST":
            csrf_cookie = request.cookies.get(PANEL_CSRF_COOKIE)
            csrf_header = request.headers.get("x-csrf-token")
            if not csrf_cookie or not csrf_header or not secrets_compare(csrf_cookie, csrf_header):
                return JSONResponse({"detail": "Token de segurança da sessão inválido"}, status_code=403)
        return await call_next(request)

    if request.method.upper() == "OPTIONS":
        return await call_next(request)

    if route_policy(path, request.method).public:
        return await call_next(request)

    if external_admin:
        session = external_admin
    else:
        try:
            session = _panel_session(request.cookies.get(PANEL_SESSION_COOKIE))
        except Exception:
            logger.exception("Falha ao validar sessão do painel")
            return JSONResponse({"detail": "Autenticação temporariamente indisponível"}, status_code=503)
    if not session:
        return JSONResponse({"detail": "Faça login para continuar"}, status_code=401)

    if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        csrf_cookie = request.cookies.get(PANEL_CSRF_COOKIE)
        csrf_header = request.headers.get("x-csrf-token")
        valid_csrf = (
            bool(csrf_cookie and csrf_header and secrets_compare(csrf_cookie, csrf_header))
            if external_admin
            else check_csrf(csrf_cookie, csrf_header, session["csrf_digest"].strip())
        )
        if not valid_csrf:
            return JSONResponse({"detail": "Token de segurança da sessão inválido"}, status_code=403)

    request.state.panel_user = session
    if path not in {"/api/auth/session", "/api/auth/logout"}:
        policy = route_policy(path, request.method)
        if not permissions_allow(policy, login_mode=session["login_mode"], permissions=session["permissions"]):
            return JSONResponse({"detail": "Seu nível de acesso não permite esta operação"}, status_code=403)
    return await call_next(request)


def secrets_compare(left: str, right: str) -> bool:
    import hmac
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _set_panel_cookies(response: JSONResponse, session_token: str, csrf_token: str) -> None:
    response.set_cookie(
        PANEL_SESSION_COOKIE, session_token, max_age=SESSION_TTL_SECONDS,
        httponly=True, secure=cookie_secure(), samesite="lax", path="/",
    )
    response.set_cookie(
        PANEL_CSRF_COOKIE, csrf_token, max_age=SESSION_TTL_SECONDS,
        httponly=False, secure=cookie_secure(), samesite="lax", path="/",
    )


def _renew_panel_session_csrf(request: Request, csrf_token: str) -> bool:
    """Bind a freshly issued browser CSRF token to the existing panel session.

    The login screen needs a CSRF token before a user has a session, while a
    signed-in browser needs that token to match the digest stored for its
    current session.  Refreshing the browser cookie without refreshing this
    digest made a valid session fail on its first write after a page reload.
    """
    if getattr(request.state, "panel_user", {}).get("external_admin"):
        return False
    session = _panel_session(request.cookies.get(PANEL_SESSION_COOKIE))
    if not session:
        return False
    with db() as conn:
        row = conn.execute(
            """UPDATE panel_sessions
               SET csrf_digest=%s
               WHERE id=%s AND revoked_at IS NULL AND expires_at>now()
               RETURNING id""",
            (token_digest(csrf_token), str(session["session_id"])),
        ).fetchone()
    return bool(row)


def _issue_panel_session(conn, user_id: UUID) -> tuple[str, str]:
    session_token = new_session_token()
    csrf_token = new_session_token()
    conn.execute(
        """INSERT INTO panel_sessions(user_id,token_digest,csrf_digest,expires_at)
           VALUES (%s,%s,%s,now()+(%s * interval '1 second'))""",
        (str(user_id), token_digest(session_token), token_digest(csrf_token), SESSION_TTL_SECONDS),
    )
    return session_token, csrf_token


def row_values(payload: dict[str, Any], names: list[str]) -> tuple[Any, ...]:
    return tuple(payload.get(name) for name in names)


# Toda categoria ativa participa da busca em Produtos. Os sinonimos permitem
# digitar "frontal", "tela", "bateria", "gaveta" ou "sub placa" + modelo.
CATEGORY_SEARCH_SYNONYMS = {
    "tela": (
        "tela", "telas", "frontal", "frontais", "front", "display",
        "displays", "lcd", "oled", "modulo", "modulos", "touch",
    ),
    "bateria": ("bateria", "baterias", "bat"),
    "pilha": ("pilha", "pilhas", "bateria tipo botão", "baterias tipo botão"),
    "gaveta": (
        "gaveta", "gavetas", "bandeja", "bandejas", "sim", "slot",
        "slots", "cartao", "chip",
    ),
    "subplaca": (
        "subplaca", "subplacas", "sub placa", "sub placas", "placa sub", "placas sub",
        "placa auxiliar", "auxiliar", "secundaria",
    ),
    "camera": (
        "camera", "cameras", "cam", "câmera", "câmeras",
    ),
    "camera_frontal": ("camera frontal", "câmera frontal", "câmara frontal", "camaras frontais", "camera frontais", "cam frontal", "camera selfie", "camera da frente", "selfie"),
    "camera_traseira": ("camera traseira", "câmera traseira", "câmara traseira", "cameras traseiras", "camera traseiras", "cam traseira"),
    "camera_lente": ("lente", "lentes", "lente de camera", "lente da camera", "lentes de camera", "vidro de camera", "vidro de câmera", "vidros de camera", "vidros de câmera", "lentes e vidros de câmera", "lentes e vidros de camera"),
    "botao": (
        "botao", "botoes", "power", "volume", "tecla", "teclas",
        "botão", "botões",
    ),
    "botao_externo": ("botões externos", "botoes externos"),
    "conector": (
        "conector", "conectores", "entrada de carga", "porta de carga",
        "flex de carga", "fpc", "coaxial",
    ),
    "conector_carga": ("conector de carga avulso",),
    "flex_conector_bateria": ("flex e conector de bateria",),
    "flex_conector_tela": ("flex e conector de tela",),
    "dock": ("dock", "dock de carga", "base de carga", "placa de carga", "plaquinha de carga", "plaquinha"),
    "antena": ("antena", "antenas"),
    "antena_interna": ("antenas internas",),
    "cabo": ("cabo", "cabos", "coaxial", "cabos e adaptadores", "cabos e conectividade"),
    "frame": ("frame", "frames", "aro", "aros", "moldura", "chassis", "chassi", "estrutura", "frames e aros"),
    "pelicula": ("pelicula", "peliculas", "protetor de tela", "película", "películas"),
    "capa": ("capa", "capas", "case", "capas e proteção", "capas e protecao"),
    "tampa": ("tampa", "tampas", "vidro traseiro", "tampas e vidros traseiros"),
    "tampas_traseiras": ("tampas traseiras",),
    "falante": ("falante", "falantes", "alto falante"),
    "falante_auricular": ("falante auricular", "auricular"),
    "falante_musica": ("falante de música", "falante de musica", "alto falante", "auto falante"),
    "caixa_som": ("caixa som", "caixa de som", "caixa de som bluetooth", "fone", "fones", "fone de ouvido", "fone bluetooth", "headset", "speaker"),
    "microfone": ("microfone", "microfones", "audio"),
    "flex": ("flex", "flex principal", "flex de video", "flex de vídeo/tela", "flex power e volume", "flex principal / main"),
    "memoria": ("memoria", "armazenamento", "memoria interna"),
    "carregador": ("carregador", "carregadores", "fonte", "carregadores e fontes", "fontes e carregadores"),
    "carregador_pilha": ("carregador de pilhas", "carregadores de pilhas"),
    "suporte": ("suporte", "suportes", "suportes e acessórios veiculares", "suportes e acessorios veiculares"),
    "acessorio": ("acessorio", "acessorios", "acessório", "acessórios"),
    "gadget": ("gadget", "gadgets", "gadgets e conveniência", "gadgets e conveniencia"),
    "energia": ("energia portátil", "energia portatil", "portatil", "portátil", "carregador portatil", "carregador portátil", "power bank", "powerbank", "bateria portatil", "bateria portátil"),
    "eletronico": ("eletrônico", "eletrônicos", "eletronico", "eletronicos", "eletrônicos diversos", "eletronicos diversos"),
    "audio_som": ("áudio e som", "audio e som"),
    "medicao": ("medição e diagnóstico", "medicao e diagnostico"),
    "maquinas": ("máquinas, estações e equipamentos", "maquinas, estacoes e equipamentos"),
    "periferico": ("periférico", "periféricos", "periferico", "perifericos"),
    "consumivel": ("consumível", "consumíveis", "consumiveis diversos", "consumíveis diversos"),
    "limpeza": ("limpeza",),
    "solda": ("solda e fluxo",),
    "casa": ("casa e ambiente",),
    "tv": ("tv", "televisao"),
    "sensor": ("sensor", "sensores", "biometria", "face id", "impressao digital"),
    "ferramenta": ("ferramenta", "ferramentas", "kit"),
    "insumo": ("insumo", "insumos", "cola", "adesivo", "fita", "fluxo"),
}

# These names were verified against the live product_categories hierarchy on
# 2026-11-25. Free-text category aliases resolve to these exact nodes; fuzzy
# category-name matches can otherwise pull products from neighboring trees.
CATEGORY_SEARCH_CANONICAL_NAMES = {
    "tela": ("telas/frontais",),
    "bateria": ("baterias",),
    "pilha": ("pilhas e baterias avulsas",),
    "gaveta": ("gavetas sim e slots",),
    "subplaca": ("subplacas e conectores",),
    "camera": ("câmeras",),
    "camera_frontal": ("câmera frontal",),
    "camera_traseira": ("câmera traseira",),
    "camera_lente": ("lentes e vidros de câmera",),
    "botao": ("botões e vibração",),
    "botao_externo": ("botões externos",),
    "conector": ("conector de carga avulso", "flex e conector de bateria", "flex e conector de tela"),
    "conector_carga": ("conector de carga avulso",),
    "flex_conector_bateria": ("flex e conector de bateria",),
    "flex_conector_tela": ("flex e conector de tela",),
    "dock": ("subplaca de carga",),
    "antena": ("antenas",),
    "antena_interna": ("antenas internas",),
    "cabo": ("cabos e adaptadores", "cabos e conectividade"),
    "frame": ("frames e aros",),
    "pelicula": ("películas",),
    "capa": ("capas e proteção",),
    "tampa": ("tampas e vidros traseiros",),
    "tampas_traseiras": ("tampas traseiras",),
    "falante": ("áudio e microfones",),
    "falante_auricular": ("falante auricular",),
    "falante_musica": ("falante de música", "alto falante"),
    "caixa_som": ("caixa som",),
    "microfone": ("áudio e microfones",),
    "flex": ("flex",),
    "acessorio": ("acessórios",),
    "gadget": ("gadgets e conveniência",),
    "energia": ("energia portátil",),
    "eletronico": ("eletrônicos diversos",),
    "audio_som": ("áudio e som",),
    "tv": ("tv",),
    "sensor": ("biometria",),
    "ferramenta": ("ferramentas",),
    "insumo": ("insumos de bancada",),
    "medicao": ("medição e diagnóstico",),
    "maquinas": ("máquinas, estações e equipamentos",),
    "memoria": ("armazenamento",),
    "periferico": ("periféricos",),
    "carregador": ("carregadores e fontes", "fontes e carregadores"),
    "carregador_pilha": ("carregadores de pilhas",),
    "suporte": ("suportes e acessórios veiculares",),
    "consumivel": ("consumíveis diversos",),
    "limpeza": ("limpeza",),
    "solda": ("solda e fluxo",),
    "casa": ("casa e ambiente",),
}

MODEL_QUALITY_OR_FINISH_RE = (
    r"(^|[^a-z0-9])(?:1\s*(?:a|ª)?\s*linha|mecanic|mechanic|nacional|vezr|wefix|uuf|china|gold|"
    r"incell|oled|amoled|nn|preto|branco|azul|vermelho|verde|c\s*/\s*aro|s\s*/\s*aro|"
    r"com\s+aro|sem\s+aro|sem\s+flex)([^a-z0-9]|$)"
)
MODEL_VARIANT_TOKENS = frozenset({
    "4g", "5g", "pro", "plus", "ultra", "mini", "lite", "max", "neo", "fe", "se",
    "play", "power", "prime", "core", "edge", "active", "go",
})
STRICT_QUALITY_SEARCH_TERMS = frozenset({
    "mecanic", "mechanic", "vezr", "wefix", "uuf", "nacional", "china", "gold",
    "incell", "oled", "amoled", "nn", "1", "linha",
})

EXACT_CODE_MATCH_CTES = r"""
requested_code AS (
    SELECT regexp_replace(lower(%s),'[^a-z0-9]','','g') AS code
), exact_code_matches AS (
    SELECT candidate.id AS product_id
    FROM products candidate CROSS JOIN requested_code requested
    WHERE requested.code <> '' AND requested.code = ANY(ARRAY[
        regexp_replace(lower(COALESCE(candidate.product_code,'')),'[^a-z0-9]','','g'),
        regexp_replace(lower(COALESCE(candidate.barcode,'')),'[^a-z0-9]','','g'),
        regexp_replace(lower(COALESCE(candidate.sku,'')),'[^a-z0-9]','','g'),
        regexp_replace(lower(COALESCE(candidate.manufacturer_code,'')),'[^a-z0-9]','','g'),
        regexp_replace(lower(COALESCE(candidate.supplier_code,'')),'[^a-z0-9]','','g'),
        regexp_replace(lower(COALESCE(candidate.metadata->>'battery_model_code','')),'[^a-z0-9]','','g'),
        regexp_replace(lower(COALESCE(candidate.metadata->>'battery_model_code_normalized','')),'[^a-z0-9]','','g')
    ]::text[])
    UNION
    SELECT identifier.product_id FROM product_identifiers identifier
    CROSS JOIN requested_code requested
    WHERE requested.code <> '' AND requested.code = ANY(ARRAY[
        regexp_replace(lower(COALESCE(identifier.code_value,'')),'[^a-z0-9]','','g'),
        regexp_replace(lower(COALESCE(identifier.normalized_value,'')),'[^a-z0-9]','','g')
    ]::text[])
    UNION
    SELECT supplier_link.product_id FROM product_suppliers supplier_link
    CROSS JOIN requested_code requested
    WHERE requested.code <> ''
      AND requested.code = regexp_replace(lower(COALESCE(supplier_link.supplier_sku,'')),'[^a-z0-9]','','g')
)
"""


def _category_synonym_terms(value: str) -> list[str]:
    normalizado = normalize_model_alias(value)
    termos: list[str] = []
    for sinonimos in CATEGORY_SEARCH_SYNONYMS.values():
        for sinonimo in sinonimos:
            if re.search(
                r"(?<![a-z0-9])" + re.escape(sinonimo) + r"(?![a-z0-9])",
                normalizado,
            ):
                termos.extend(sinonimos)
                break
    return list(dict.fromkeys(f"%{termo}%" for termo in termos))


def _category_search_key(value: str) -> str | None:
    """Prefer the most specific named category in a category/model query."""
    normalized = normalize_model_alias(value)
    matches = []
    for key, synonyms in CATEGORY_SEARCH_SYNONYMS.items():
        for synonym in synonyms:
            normalized_synonym = normalize_model_alias(synonym)
            match = re.search(r"(?<![a-z0-9])" + re.escape(normalized_synonym) + r"(?![a-z0-9])", normalized)
            if match:
                matches.append((match.start(), -len(normalized_synonym), key))
    return min(matches)[2] if matches else None


def _search_model_parts(value: str) -> tuple[str, list[str]]:
    """Extract a model token and retain other search words as qualifiers."""
    normalized = normalize_model_alias(value)
    # Remove whole category phrases first, longest first; this avoids treating
    # words such as "de" in "flex de carga" as independent qualifiers.
    category = _category_search_key(value)
    synonyms = sorted({normalize_model_alias(s) for s in CATEGORY_SEARCH_SYNONYMS.get(category, ())}, key=len, reverse=True)
    for synonym in synonyms:
        normalized = re.sub(r"(?<![a-z0-9])" + re.escape(synonym) + r"(?![a-z0-9])", " ", normalized)
    tokens = [t for t in normalized.split() if t not in {"de", "do", "da", "para", "com", "sem", "e", "a", "o", "boa", "bom", "tarde", "dia", "noite", "voces", "voce", "tem"}]
    model_index = next((i for i, token in enumerate(tokens)
                        if (re.search(r"[0-9]", token) or token == "xr") and token not in {"2g", "3g", "4g", "5g"}), None)
    if model_index is None:
        return "", []
    return tokens[model_index], tokens[:model_index] + tokens[model_index + 1:]


def _search_model_term(value: str) -> tuple[str, str]:
    model, _ = _search_model_parts(value)
    return (f"%{model}%", f"%{model}%") if model else ("%%", "%%")


def _brand_identity_patterns(tokens: list[str], canonical: str | None) -> list[str]:
    """Name patterns that recognize a brand even when the brand_id is wrong.

    Some device models are titled with the commercial brand (for example
    "OPPO A5") but are linked to a different brand row (Realme).  Searching by
    brand must therefore accept the brand in the device/product name too.
    """
    names = {token for token in tokens if token}
    if canonical:
        names.add(canonical)
    if canonical == "apple":
        names.update(("iphone", "ipad"))
    if canonical == "motorola":
        names.add("moto")
    if canonical == "xiaomi":
        names.update(("redmi", "poco"))
    return [f"%{name}%" for name in sorted(names)]


def _management_model_family(search: str):
    """Expand only branded commercial model searches. Exact identifiers retain their existing path."""
    model, qualifiers = _search_model_parts(search)
    brands = {"iphone", "apple", "ipad", "samsung", "motorola", "moto", "xiaomi", "redmi",
              "poco", "realme", "oppo", "lg", "huawei", "asus"}
    if not model:
        return search, "", []
    variants = sorted(MODEL_VARIANT_TOKENS.intersection(qualifiers))
    if not brands.intersection(qualifiers):
        # Common short commercial models (A51, G20). Keep the original filter,
        # including its exact-code branch and its cross-brand ambiguity check.
        if re.fullmatch(r"[a-z]{1,2}[0-9]{1,3}[a-z]?", model):
            return search, model, variants
        return search, "", []
    family = normalize_model_alias(search)
    for variant in variants:
        family = re.sub(r"(?<![a-z0-9])" + re.escape(variant) + r"(?![a-z0-9])", " ", family)
    family = " ".join(family.split())
    return family if variants else search, model, variants


def _management_model_rank(model, variants, search):
    """Rank a canonical model first, then extended names, then other family variants."""
    boundary = r"(^|[^a-z0-9]){}([^a-z0-9]|$)"
    identifier = r"[^a-z0-9]*".join(map(re.escape, model))
    unwanted = sorted(MODEL_VARIANT_TOKENS.difference(variants))
    unwanted_pattern = boundary.format("(?:" + "|".join(unwanted) + ")") if unwanted else "a^"
    # Only prefixes requested by name (and their commercial equivalents) count.
    # A multi-model product may have links to unrelated makers with similar model numbers.
    tokens = normalize_model_alias(search).split()
    families = [
        ({"iphone", "apple"}, {"iphone", "apple"}), ({"ipad"}, {"ipad", "apple"}),
        ({"samsung"}, {"samsung", "galaxy"}), ({"motorola", "moto"}, {"motorola", "moto"}),
        ({"xiaomi", "redmi", "poco"}, {"xiaomi", "redmi", "poco"}),
        ({"lg"}, {"lg"}), ({"realme"}, {"realme"}), ({"asus"}, {"asus"}),
        ({"oppo"}, {"oppo"}), ({"huawei"}, {"huawei"})
    ]
    requested_prefixes = next((names for keys, names in families if keys.intersection(tokens)), set())
    brand_pattern = boundary.format("(?:" + "|".join(sorted(requested_prefixes)) + ")") if requested_prefixes else ".*"
    prefixes = requested_prefixes or set().union(*(names for _, names in families))
    prefixes = prefixes.union({"note"} if "note" in tokens else set())
    prefix_pattern = "(?:" + "|".join(sorted(prefixes)) + ")"
    suffix = "".join(r"[^a-z0-9]+" + re.escape(v) for v in tokens if v in variants)
    canonical = "^(" + prefix_pattern + r"[^a-z0-9]+)*" + identifier + suffix + "$"
    sql = """CASE WHEN %s IN (lower(p.product_code),lower(p.sku),lower(p.barcode),lower(p.manufacturer_code))
        THEN 0 ELSE COALESCE((SELECT min(CASE WHEN lower(trim(dm.name)) ~ %s THEN 0 ELSE 1 END)
        FROM product_device_models link JOIN device_models dm ON dm.id=link.device_model_id
        LEFT JOIN brands maker ON maker.id=dm.brand_id
        WHERE link.product_id=p.id AND dm.active AND lower(dm.name) ~ %s
          AND lower(concat_ws(' ',dm.name,maker.name)) ~ %s
          AND lower(dm.name) !~ %s AND lower(dm.name) ~ ALL(%s::text[])
    ),2) END"""
    return sql, [search.strip().lower(), canonical, boundary.format(identifier), brand_pattern, unwanted_pattern,
                 [boundary.format(v) for v in variants]]


NON_DEVICE_SEARCH_CATEGORY_KEYS = frozenset({
    "capa", "pelicula", "cabo", "carregador", "suporte", "energia", "acessorio",
    "caixa_som", "gadget", "eletronico", "audio_som", "casa", "limpeza", "insumo",
    "ferramenta", "medicao", "maquinas", "periferico", "tv",
})


def _fold_search_text(value) -> str:
    import unicodedata as _ud
    text = _ud.normalize("NFD", str(value or "").lower())
    text = "".join(c for c in text if _ud.category(c) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _search_word_patterns(search: str) -> list[str]:
    ignorar = {"de", "do", "da", "das", "dos", "para", "com", "sem", "e", "a", "o",
               "os", "as", "um", "uma", "uns", "umas", "the", "por", "pra", "pro"}
    words = [w for w in _fold_search_text(search).split() if w and w not in ignorar]
    return [f"%{w}%" for w in dict.fromkeys(words)]


def _product_text_search_clause(search: str) -> tuple[str, list[str]]:
    patterns = _search_word_patterns(search)
    if not patterns:
        return "", []
    regexes = [r"(^|[^a-z0-9])" + re.escape(p[1:-1]) + r"([^a-z0-9]|$)" for p in patterns]
    clause = """p.id IN (
        SELECT p.id FROM products p
        WHERE NOT EXISTS (
            SELECT 1 FROM unnest(%s::text[]) required_word
            WHERE translate(lower(concat_ws(' ', p.name, p.description, p.product_code,
                  p.sku, p.manufacturer_code, p.commercial_name,
                  COALESCE(p.metadata->'search_tags','[]'::jsonb)::text,
                  COALESCE((SELECT string_agg(a.alias,' ') FROM bot_product_aliases a
                            WHERE a.product_id=p.id AND a.active),'')
              )),'áàâãéêíóôõúç','aaaaeeiooouc') !~ required_word
        )
    )"""
    return clause, [regexes]


def _product_alias_search_clause(search: str) -> tuple[str, list[str]]:
    patterns = _search_word_patterns(search)
    if not patterns:
        return "", []
    clause = """p.id IN (
        SELECT p.id FROM products p
        WHERE EXISTS (
            SELECT 1 FROM bot_product_aliases a
            WHERE a.product_id=p.id AND a.active
              AND NOT EXISTS (
                  SELECT 1 FROM unnest(%s::text[]) required_word
                  WHERE translate(lower(a.alias),'áàâãéêíóôõúç','aaaaeeiooouc') NOT LIKE required_word
              )
        )
    )"""
    return clause, [patterns]


def _product_search_clause(search: str) -> tuple[str, list[str]]:
    category = _category_search_key(search)
    if category in NON_DEVICE_SEARCH_CATEGORY_KEYS:
        return _product_text_search_clause(search)
    clause, params = _product_identity_search_clause(search)
    alias_clause, alias_params = _product_alias_search_clause(search)
    if alias_clause:
        clause = f"(({clause}) OR ({alias_clause}))"
        params = params + alias_params
    normalized_category = "translate(lower(search_category.name),'áàâãéêíóôõúç','aaaaeeiooouc')"
    if category in {"camera", "camera_frontal", "camera_traseira"}:
        condition = f"{normalized_category} !~ '(lente|vidro|pelicula)'"
    elif category == "camera_lente":
        condition = f"{normalized_category} ~ '(lente|vidro)'"
    else:
        return clause, params
    return f"""({clause}) AND EXISTS (
        SELECT 1 FROM product_categories search_category
        WHERE search_category.id=({PANEL_CATEGORY_ID_SQL}) AND {condition}
    )""", params


def _product_identity_search_clause(search: str) -> tuple[str, list[str]]:
    """Search exact catalog identities; category/model queries never fall back to names."""
    value = str(search or "").strip()
    term = f"%{value}%"
    compact = re.sub(r"[^a-z0-9]+", "", normalize_model_alias(value))
    compact_term = f"%{compact}%" if compact else term
    synonym_terms = _category_synonym_terms(value)
    category_key = _category_search_key(value)
    model, qualifiers = _search_model_parts(value)
    # Free-text searches are tokenized on whitespace only, so catalog codes
    # such as "TSAM-00007510" stay a single token and keep exact-code matching.
    search_words = []
    for part in value.split():
        word = re.sub(r"[^a-z0-9]+", "", normalize_model_alias(part))
        if word and word not in {"de", "do", "da", "para", "com", "sem", "e", "a", "o", "the", "por"}:
            search_words.append(word)
    search_words = list(dict.fromkeys(search_words))
    multi_word_search = len(search_words) > 1
    word_patterns = [f"%{word}%" for word in search_words]
    generic_brand_aliases = {
        "samsung": "samsung", "motorola": "motorola", "moto": "motorola",
        "apple": "apple", "iphone": "apple", "ipad": "apple",
        "xiaomi": "xiaomi", "redmi": "xiaomi", "poco": "xiaomi",
        "realme": "realme", "oppo": "oppo", "lg": "lg", "huawei": "huawei",
        "infinix": "infinix", "lenovo": "lenovo", "nokia": "nokia",
        "asus": "asus",
    }
    brand_words = [word for word in search_words if word in generic_brand_aliases]
    generic_brand_patterns = (
        _brand_identity_patterns(brand_words, generic_brand_aliases[brand_words[0]])
        if brand_words else []
    )
    if model and not category_key:
        # A model-only query can span categories, but it still needs an exact
        # device-model link/alias or an exact catalog identifier. Never fall
        # back to product-name substrings (G20 must not pull G200).
        brand_aliases = {
            "samsung": "samsung", "motorola": "motorola", "moto": "motorola",
            "apple": "iphone", "iphone": "iphone", "ipad": "ipad",
            "xiaomi": "xiaomi", "redmi": "xiaomi", "poco": "xiaomi",
            "realme": "realme", "oppo": "oppo", "lg": "lg",
        }
        brand_tokens = [token for token in qualifiers if token in brand_aliases]
        requested_brands = {brand_aliases[token] for token in brand_tokens}
        if len(requested_brands) > 1:
            return "FALSE", []
        brand = next(iter(requested_brands), None)
        qualifiers = [token for token in qualifiers if token not in brand_tokens]
        requested_variants = sorted(MODEL_VARIANT_TOKENS.intersection(qualifiers))
        qualifiers = [token for token in qualifiers if token not in requested_variants]
        quality_qualifiers = [token for token in qualifiers if token in STRICT_QUALITY_SEARCH_TERMS]
        qualifiers = [token for token in qualifiers if token not in quality_qualifiers]
        missing_variants = sorted(MODEL_VARIANT_TOKENS.difference(requested_variants)) if requested_variants else []
        variant_exclusion_pattern = (
            r"(^|[^a-z0-9])(?:" + "|".join(map(re.escape, missing_variants)) + r")([^a-z0-9]|$)"
            if missing_variants else r"a^"
        )
        required_variant_patterns = [
            r"(^|[^a-z0-9])" + re.escape(variant) + r"([^a-z0-9]|$)"
            for variant in requested_variants
        ]
        model_pattern = r"(^|[^a-z0-9])" + r"[^a-z0-9]*".join(map(re.escape, model)) + r"([^a-z0-9]|$)"
        brand_name_sql = (
            "AND (lower(COALESCE(b.name,''))=%s "
            "OR lower(concat_ws(' ',dm.name,dm.normalized_name)) LIKE ANY(%s::text[]))"
        ) if brand else ""
        brand_alias_name_sql = (
            "AND (lower(COALESCE(alias_brand.name,''))=%s "
            "OR lower(concat_ws(' ',alias.alias,alias.normalized_alias)) LIKE ANY(%s::text[]))"
        ) if brand else ""
        brand_name_params = [brand, _brand_identity_patterns(brand_tokens, brand)] if brand else []
        # An explicit brand cannot be bypassed by an unrelated catalog code.
        exact_code_union = "" if brand else "UNION SELECT exact_code.product_id,NULL::uuid,TRUE FROM exact_code_matches exact_code"
        model_ambiguity_sql = "" if brand else """
              AND (
                  model.exact_code_match
                  OR (
                      (SELECT count(DISTINCT COALESCE(device_model.brand_id::text,'unknown'))
                       FROM matched_device_models device_model)=1
                      AND NOT EXISTS (SELECT 1 FROM matched_device_models unknown_model
                                      WHERE unknown_model.brand_id IS NULL)
                  )
              )
        """
        return (f"""p.id IN (
            WITH {EXACT_CODE_MATCH_CTES}, matched_device_models AS (
                SELECT dm.id,dm.brand_id
                FROM device_models dm
                LEFT JOIN brands b ON b.id=dm.brand_id
                WHERE dm.active=TRUE
                  AND lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) ~ %s
                  AND lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) !~ %s
                  AND NOT EXISTS (SELECT 1 FROM unnest(%s::text[]) required_variant
                                  WHERE lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) !~ required_variant)
                  {brand_name_sql}
                UNION
                SELECT dm.id,dm.brand_id
                FROM device_models dm
                JOIN device_model_aliases alias ON alias.device_model_id=dm.id
                LEFT JOIN brands alias_brand ON alias_brand.id=dm.brand_id
                WHERE dm.active=TRUE
                  AND lower(concat_ws(' ',alias.alias,alias.normalized_alias,alias_brand.name)) ~ %s
                  AND lower(concat_ws(' ',alias.alias,alias.normalized_alias,alias_brand.name)) !~ %s
                  AND NOT EXISTS (SELECT 1 FROM unnest(%s::text[]) required_variant
                                  WHERE lower(concat_ws(' ',alias.alias,alias.normalized_alias,alias_brand.name)) !~ required_variant)
                  {brand_alias_name_sql}
            ), model_matches AS (
                SELECT pdm.product_id,exact_model.id AS matched_device_model_id,FALSE AS exact_code_match
                FROM product_device_models pdm
                JOIN matched_device_models exact_model ON exact_model.id=pdm.device_model_id
                {exact_code_union}
            )
            SELECT matched.id FROM products matched
            JOIN model_matches model ON model.product_id=matched.id
             WHERE (model.matched_device_model_id IS NOT NULL OR model.exact_code_match
                   OR lower(concat_ws(' ',matched.name,matched.description,matched.product_code,
                                      matched.sku,matched.manufacturer_code)) ~ %s)
               AND (model.matched_device_model_id IS NOT NULL OR model.exact_code_match
                   OR lower(concat_ws(' ',matched.name,matched.description,matched.product_code,
                                      matched.sku,matched.manufacturer_code)) !~ %s)
              {model_ambiguity_sql}
              AND NOT EXISTS (
                SELECT 1 FROM unnest(%s::text[]) qualifier
                WHERE NOT (
                    lower(concat_ws(' ',matched.name,matched.description,matched.product_code,
                                    matched.sku,matched.manufacturer_code)) LIKE ('%%' || qualifier || '%%')
                    OR EXISTS (SELECT 1 FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                               WHERE ps.product_id=matched.id AND lower(s.name) LIKE ('%%' || qualifier || '%%'))
                    OR EXISTS (SELECT 1 FROM product_device_models pdm
                               JOIN device_models dm ON dm.id=pdm.device_model_id
                               LEFT JOIN brands b ON b.id=dm.brand_id
                               WHERE pdm.product_id=matched.id
                                 AND lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) LIKE ('%%' || qualifier || '%%'))
                    OR EXISTS (SELECT 1 FROM quality_levels q
                               WHERE q.id=({PANEL_QUALITY_ID_SQL.replace('p.', 'matched.')})
                                 AND lower(q.name) LIKE ('%%' || qualifier || '%%'))
                )
            )
              AND NOT EXISTS (
                SELECT 1 FROM unnest(%s::text[]) requested_quality
                WHERE NOT (
                    EXISTS (
                        SELECT 1 FROM quality_levels q
                        WHERE q.id=({PANEL_QUALITY_ID_SQL.replace('p.', 'matched.')})
                          AND lower(q.name) LIKE ('%%' || requested_quality || '%%')
                    )
                    OR (
                        lower(requested_quality)='wefix'
                        AND EXISTS (
                            SELECT 1 FROM product_suppliers wefix_link
                            JOIN suppliers wefix_supplier ON wefix_supplier.id=wefix_link.supplier_id
                            WHERE wefix_link.product_id=matched.id
                              AND lower(btrim(wefix_supplier.name))='wefix'
                        )
                    )
                    OR (
                        ({PANEL_QUALITY_ID_SQL.replace('p.', 'matched.')}) IS NULL
                        AND lower(concat_ws(' ',matched.name,matched.description))
                            LIKE ('%%' || requested_quality || '%%')
                    )
                )
              )
        )""", [value, model_pattern, variant_exclusion_pattern,
                required_variant_patterns, *brand_name_params,
                model_pattern, variant_exclusion_pattern,
                required_variant_patterns, *brand_name_params,
                model_pattern, variant_exclusion_pattern, qualifiers, quality_qualifiers])
    if model:
        canonical_categories = CATEGORY_SEARCH_CANONICAL_NAMES.get(category_key)
        if not canonical_categories:
            # The text names an ambiguous or unmapped category. Require an
            # explicit category selection rather than broadening the search.
            return "FALSE", []
        category_terms = list(canonical_categories)
        brand_aliases = {"samsung": "samsung", "motorola": "motorola", "moto": "motorola", "apple": "iphone", "iphone": "iphone", "ipad": "ipad", "xiaomi": "xiaomi", "redmi": "xiaomi", "realme": "realme", "oppo": "oppo", "lg": "lg"}
        brand_tokens = [q for q in qualifiers if q in brand_aliases]
        brand = brand_aliases[brand_tokens[0]] if brand_tokens else None
        qualifiers = [q for q in qualifiers if q not in brand_tokens]
        requested_variants = sorted(MODEL_VARIANT_TOKENS.intersection(qualifiers))
        missing_variants = sorted(MODEL_VARIANT_TOKENS.difference(requested_variants)) if requested_variants else []
        quality_qualifiers = [q for q in qualifiers if q in STRICT_QUALITY_SEARCH_TERMS]
        qualifiers = [q for q in qualifiers if q not in quality_qualifiers]
        variant_exclusion_pattern = (
            r"(^|[^a-z0-9])(?:" + "|".join(map(re.escape, missing_variants)) + r")([^a-z0-9]|$)"
            if missing_variants else r"a^"
        )
        required_variant_patterns = [
            r"(^|[^a-z0-9])" + re.escape(variant) + r"([^a-z0-9]|$)"
            for variant in requested_variants
        ]
        compact_model = model
        # Match the complete model token, allowing punctuation and spacing in
        # codes (SM-A515F / SMA515F) without G20 also matching G200 or G20S.
        model_pattern = r"(^|[^a-z0-9])" + r"[^a-z0-9]*".join(map(re.escape, compact_model)) + r"([^a-z0-9]|$)"
        iphone14pro_request = category_key == "bateria" and model == "14" and "pro" in qualifiers
        if iphone14pro_request:
            qualifiers.remove("pro")
            model_pattern = (r"(^|[^a-z0-9])14[^a-z0-9]+pro"
                             r"(?!(?:[^a-z0-9]+)max(?:[^a-z0-9]|$))"
                             r"([^a-z0-9]|$)")
        note11_request = category_key == "bateria" and model == "11" and "note" in qualifiers
        if note11_request:
            qualifiers.remove("note")
            # Keep the full Note 11 identity, excluding unspecified derivatives.
            model_pattern = (r"(^|[^a-z0-9])note[^a-z0-9]*11"
                             r"(?!(?:[^a-z0-9]+)(?:pro|plus|lite|5g|4g)(?:[^a-z0-9]|$))"
                             r"([^a-z0-9]|$)")
        # "Câmera frontal" and "película para tela" are not screen assemblies.
        explicit_glass_request = bool(re.search(
            r"(?<![a-z0-9])(?:vidro|vidros|glass)(?![a-z0-9])",
            normalize_model_alias(value),
        ))
        category_exclusion = ("AND translate(lower(c.name),'áàâãéêíóôõúç','aaaaeeiooouc') !~ '(camera|pelicula|vidro)'"
                              if category_key == "tela" else "")
        if category_key == "camera":
            category_exclusion = ("AND translate(lower(c.name),'áàâãéêíóôõúç','aaaaeeiooouc') ~ '(camera|lente)'")
        descendant_exclusion = category_exclusion.replace("c.name", "child.name")
        if category_key == "tela" and explicit_glass_request:
            category_exclusion = category_exclusion.replace("|vidro", "")
            descendant_exclusion = descendant_exclusion.replace("|vidro", "")
        if category_key == "camera":
            # A child can simply be called "Frontal" beneath a camera parent.
            descendant_exclusion = "AND translate(lower(child.name),'áàâãéêíóôõúç','aaaaeeiooouc') !~ '(tela|pelicula)'"
        model_glass_exclusion = (
            "AND lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) !~ '(^|[^a-z0-9])(vidro|glass)([^a-z0-9]|$)'"
            if category_key == "tela" and not explicit_glass_request else ""
        )
        alias_glass_exclusion = (
            "AND lower(concat_ws(' ',a.alias,a.normalized_alias,b.name)) !~ '(^|[^a-z0-9])(vidro|glass)([^a-z0-9]|$)'"
            if category_key == "tela" and not explicit_glass_request else ""
        )
        product_glass_exclusion = (
            "AND lower(concat_ws(' ',matched.name,matched.description)) !~ '(^|[^a-z0-9])(vidro|glass)([^a-z0-9]|$)'"
            if category_key == "tela" and not explicit_glass_request else ""
        )
        # A secondary category is a deliberate assignment in the panel. Reject
        # it only when the effective category's ancestry is explicitly at odds.
        conflicts = {"tela": "camera|pelicula|vidro", "camera": "tela|pelicula", "bateria": "tela|camera|pelicula", "subplaca": "tela|camera|pelicula|vidro|bateria"}.get(category_key)
        conflict_condition = ("translate(lower(c.name),'áàâãéêíóôõúç','aaaaeeiooouc') ~ '" + conflicts + "'") if conflicts else "FALSE"
        model_ambiguity_sql = "" if brand else """
              AND (
                  EXISTS (SELECT 1 FROM exact_code_matches exact_code WHERE exact_code.product_id=matched.id)
                  OR (
                      (SELECT count(DISTINCT device_model.brand_id)
                       FROM matched_device_models device_model
                       WHERE device_model.brand_id IS NOT NULL)=1
                      AND NOT EXISTS (SELECT 1 FROM matched_device_models unknown_model
                                      WHERE unknown_model.brand_id IS NULL)
                  )
              )
        """
        battery_sql = """
                UNION
                SELECT candidate.id FROM products candidate
                WHERE NOT EXISTS (SELECT 1 FROM matched_device_models)
                  AND (lower(COALESCE(candidate.metadata->>'battery_model_code','')) ~ %s
                   OR lower(COALESCE(candidate.metadata->>'battery_model_code_normalized','')) ~ %s)
                UNION
                SELECT candidate.id FROM products candidate
                JOIN catalog.battery_model_code_compatibility mapping
                  ON mapping.battery_code_normalized=upper(COALESCE(NULLIF(candidate.metadata->>'battery_model_code_normalized',''),
                      regexp_replace(COALESCE(candidate.metadata->>'battery_model_code',''),'[^a-zA-Z0-9]','','g')))
                WHERE NOT EXISTS (SELECT 1 FROM matched_device_models)
                  AND mapping.validation_status IN ('REGISTRADO_NA_LISTA_LOCAL', 'CODIGO_LOCAL_CORROBORADO_EM_FONTE_WEB',
                      'CODIGO_CORROBORADO_EM_FONTE_WEB', 'CODIGO_CONFIRMADO_FONTE_FABRICANTE')
                  AND (lower(mapping.commercial_model) ~ %s OR EXISTS (
                      SELECT 1 FROM jsonb_array_elements_text(mapping.technical_model_codes) code
                      WHERE lower(code) ~ %s))
                UNION
                -- A battery code can be mapped to compatible devices even if
                -- no product has that code in its metadata. Keep every linked
                -- product/quality/supplier variant, within the category filter.
                SELECT pdm.product_id FROM catalog.battery_model_code_compatibility mapping
                JOIN device_models dm ON (
                    regexp_replace(lower(COALESCE(dm.name,'')),'[^a-z0-9]','','g') IN (
                        regexp_replace(lower(COALESCE(mapping.commercial_model,'')),'[^a-z0-9]','','g'),
                        regexp_replace(lower(COALESCE(mapping.manufacturer,'') || COALESCE(mapping.commercial_model,'')),'[^a-z0-9]','','g'),
                        CASE WHEN lower(mapping.manufacturer)='motorola' THEN
                          'moto' || regexp_replace(lower(COALESCE(mapping.commercial_model,'')),'[^a-z0-9]','','g') END)
                    OR (lower(mapping.manufacturer)='motorola' AND
                        regexp_replace(lower(COALESCE(mapping.commercial_model,'')),'[^a-z0-9]','','g') =
                          'moto' || regexp_replace(lower(COALESCE(dm.name,'')),'[^a-z0-9]','','g'))
                    OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(mapping.technical_model_codes) technical(code)
                        JOIN device_model_aliases alias ON alias.device_model_id=dm.id
                        WHERE regexp_replace(lower(technical.code),'[^a-z0-9]','','g') <> ''
                          AND regexp_replace(lower(alias.normalized_alias),'[^a-z0-9]','','g') =
                              regexp_replace(lower(technical.code),'[^a-z0-9]','','g'))
                )
                JOIN brands b ON b.id=dm.brand_id
                JOIN product_device_models pdm ON pdm.device_model_id=dm.id
                WHERE NOT EXISTS (SELECT 1 FROM matched_device_models)
                  AND mapping.battery_code_normalized=%s
                  AND mapping.validation_status IN ('REGISTRADO_NA_LISTA_LOCAL', 'CODIGO_LOCAL_CORROBORADO_EM_FONTE_WEB',
                      'CODIGO_CORROBORADO_EM_FONTE_WEB', 'CODIGO_CONFIRMADO_FONTE_FABRICANTE')
                  AND regexp_replace(lower(mapping.manufacturer),'[^a-z0-9]','','g') =
                      regexp_replace(lower(b.name),'[^a-z0-9]','','g')
                  AND (
                      regexp_replace(lower(COALESCE(dm.name,'')),'[^a-z0-9]','','g') IN (
                          regexp_replace(lower(COALESCE(mapping.commercial_model,'')),'[^a-z0-9]','','g'),
                          regexp_replace(lower(COALESCE(mapping.manufacturer,'') || COALESCE(mapping.commercial_model,'')),'[^a-z0-9]','','g'),
                          CASE WHEN lower(mapping.manufacturer)='motorola' THEN
                              'moto' || regexp_replace(lower(COALESCE(mapping.commercial_model,'')),'[^a-z0-9]','','g') END)
                      OR (lower(mapping.manufacturer)='motorola' AND
                          regexp_replace(lower(COALESCE(mapping.commercial_model,'')),'[^a-z0-9]','','g') =
                              'moto' || regexp_replace(lower(COALESCE(dm.name,'')),'[^a-z0-9]','','g'))
                      OR EXISTS (
                          SELECT 1 FROM jsonb_array_elements_text(mapping.technical_model_codes) technical(code)
                          WHERE regexp_replace(lower(technical.code),'[^a-z0-9]','','g') <> ''
                            AND (regexp_replace(lower(COALESCE(dm.name,'')),'[^a-z0-9]','','g') =
                                 regexp_replace(lower(technical.code),'[^a-z0-9]','','g')
                                 OR EXISTS (SELECT 1 FROM device_model_aliases alias
                                     WHERE alias.device_model_id=dm.id
                                       AND regexp_replace(lower(alias.normalized_alias),'[^a-z0-9]','','g') =
                                           regexp_replace(lower(technical.code),'[^a-z0-9]','','g')))
                      )
                  )
        """ if category_key == "bateria" else ""
        battery_params = [model_pattern] * 4 + [model.upper()] if category_key == "bateria" else []
        brand_sql = """
              AND EXISTS (
                  SELECT 1 FROM product_device_models brand_link
                  JOIN device_models brand_model ON brand_model.id=brand_link.device_model_id
                  LEFT JOIN brands model_brand ON model_brand.id=brand_model.brand_id
                  WHERE brand_link.product_id=matched.id
                    AND (lower(COALESCE(model_brand.name,''))=%s
                      OR lower(concat_ws(' ',brand_model.name,brand_model.normalized_name)) LIKE ANY(%s::text[]))
                    AND (lower(concat_ws(' ',brand_model.name,brand_model.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases brand_alias
                          WHERE brand_alias.device_model_id=brand_model.id
                            AND lower(concat_ws(' ',brand_alias.alias,brand_alias.normalized_alias)) ~ %s))
              )
        """ if brand else ""
        brand_params = (
            [brand, _brand_identity_patterns(brand_tokens, brand), model_pattern, model_pattern]
            if brand else []
        )
        # For an unbranded sub-board request, require an explicit model or
        # alias link. Product titles alone do not establish compatibility.
        sub_link_sql = """
              AND EXISTS (SELECT 1 FROM product_device_models sub_link
                  JOIN device_models sub_model ON sub_model.id=sub_link.device_model_id
                  WHERE sub_link.product_id=matched.id
                    AND (lower(concat_ws(' ',sub_model.name,sub_model.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases sub_alias
                          WHERE sub_alias.device_model_id=sub_model.id
                            AND lower(concat_ws(' ',sub_alias.alias,sub_alias.normalized_alias)) ~ %s)))
        """ if category_key == "subplaca" and not brand else ""
        sub_link_params = [model_pattern, model_pattern] if sub_link_sql else []
        # XR is an alphabetic commercial identity. Only return a linked Apple
        # model when all exact XR model/alias records resolve to one brand.
        xr_sql = """
              AND EXISTS (SELECT 1 FROM product_device_models xr_link
                  JOIN device_models xr_model ON xr_model.id=xr_link.device_model_id
                  JOIN brands xr_brand ON xr_brand.id=xr_model.brand_id
                  WHERE xr_link.product_id=matched.id AND lower(xr_brand.name)='apple'
                    AND (lower(concat_ws(' ',xr_model.name,xr_model.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases xr_alias
                          WHERE xr_alias.device_model_id=xr_model.id
                            AND lower(concat_ws(' ',xr_alias.alias,xr_alias.normalized_alias)) ~ %s)))
              AND (SELECT count(DISTINCT COALESCE(ambiguous.brand_id::text,'unknown'))
                   FROM device_models ambiguous
                   WHERE lower(concat_ws(' ',ambiguous.name,ambiguous.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases ambiguous_alias
                          WHERE ambiguous_alias.device_model_id=ambiguous.id
                            AND lower(concat_ws(' ',ambiguous_alias.alias,ambiguous_alias.normalized_alias)) ~ %s))=1
        """ if category_key == "tela" and model == "xr" and not brand else ""
        xr_params = [model_pattern] * 4 if xr_sql else []
        note_sql = """
              AND EXISTS (SELECT 1 FROM product_device_models note_link
                  JOIN device_models note_model ON note_model.id=note_link.device_model_id
                  JOIN brands note_brand ON note_brand.id=note_model.brand_id
                  WHERE note_link.product_id=matched.id AND lower(note_brand.name)='xiaomi'
                    AND (lower(concat_ws(' ',note_model.name,note_model.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases note_alias
                          WHERE note_alias.device_model_id=note_model.id
                            AND lower(concat_ws(' ',note_alias.alias,note_alias.normalized_alias)) ~ %s)))
              AND (SELECT count(DISTINCT COALESCE(ambiguous.brand_id::text,'unknown'))
                   FROM device_models ambiguous
                   WHERE lower(concat_ws(' ',ambiguous.name,ambiguous.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases ambiguous_alias
                          WHERE ambiguous_alias.device_model_id=ambiguous.id
                            AND lower(concat_ws(' ',ambiguous_alias.alias,ambiguous_alias.normalized_alias)) ~ %s))=1
        """ if note11_request and not brand else ""
        note_params = [model_pattern] * 4 if note_sql else []
        a31_sql = """
              AND EXISTS (SELECT 1 FROM product_device_models a31_link
                  JOIN device_models a31_model ON a31_model.id=a31_link.device_model_id
                  JOIN brands a31_brand ON a31_brand.id=a31_model.brand_id
                  WHERE a31_link.product_id=matched.id AND lower(a31_brand.name)='samsung'
                    AND (lower(concat_ws(' ',a31_model.name,a31_model.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases a31_alias
                          WHERE a31_alias.device_model_id=a31_model.id
                            AND lower(concat_ws(' ',a31_alias.alias,a31_alias.normalized_alias)) ~ %s)))
              AND (SELECT count(DISTINCT COALESCE(ambiguous.brand_id::text,'unknown'))
                   FROM device_models ambiguous
                   WHERE lower(concat_ws(' ',ambiguous.name,ambiguous.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases ambiguous_alias
                          WHERE ambiguous_alias.device_model_id=ambiguous.id
                            AND lower(concat_ws(' ',ambiguous_alias.alias,ambiguous_alias.normalized_alias)) ~ %s))=1
        """ if category_key == "subplaca" and model == "a31" and not brand else ""
        a31_params = [model_pattern] * 4 if a31_sql else []
        iphone_sql = """
              AND EXISTS (SELECT 1 FROM product_device_models iphone_link
                  JOIN device_models iphone_model ON iphone_model.id=iphone_link.device_model_id
                  JOIN brands iphone_brand ON iphone_brand.id=iphone_model.brand_id
                  WHERE iphone_link.product_id=matched.id AND lower(iphone_brand.name)='apple'
                    AND (lower(concat_ws(' ',iphone_model.name,iphone_model.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases iphone_alias
                          WHERE iphone_alias.device_model_id=iphone_model.id
                            AND lower(concat_ws(' ',iphone_alias.alias,iphone_alias.normalized_alias)) ~ %s)))
              AND (SELECT count(DISTINCT COALESCE(ambiguous.brand_id::text,'unknown'))
                   FROM device_models ambiguous
                   WHERE lower(concat_ws(' ',ambiguous.name,ambiguous.normalized_name)) ~ %s
                      OR EXISTS (SELECT 1 FROM device_model_aliases ambiguous_alias
                          WHERE ambiguous_alias.device_model_id=ambiguous.id
                            AND lower(concat_ws(' ',ambiguous_alias.alias,ambiguous_alias.normalized_alias)) ~ %s))=1
        """ if iphone14pro_request and not brand else ""
        iphone_params = [model_pattern] * 4 if iphone_sql else []
        # Restrict the category before matching any linked model. The former
        # correlated category recursion scanned the complete product table.
        return (f"""p.id IN (
            WITH RECURSIVE category_matches AS (
                SELECT c.id FROM product_categories c
                WHERE lower(c.name) = ANY(%s::text[]) AND c.active=TRUE {category_exclusion}
                UNION
                SELECT child.id FROM product_categories child
                JOIN category_matches parent ON child.parent_id=parent.id
                WHERE child.active=TRUE {descendant_exclusion}
            ), conflicting_categories AS (
                SELECT c.id FROM product_categories c WHERE {conflict_condition}
                UNION
                SELECT child.id FROM product_categories child
                JOIN conflicting_categories parent ON child.parent_id=parent.id
            ), {EXACT_CODE_MATCH_CTES}, matched_device_models AS (
                SELECT dm.id, dm.brand_id
                FROM device_models dm
                LEFT JOIN brands b ON b.id=dm.brand_id
                WHERE dm.active=TRUE
                  AND lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) ~ %s
                  AND lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) !~ %s
                  {model_glass_exclusion}
                  AND NOT EXISTS (
                      SELECT 1 FROM unnest(%s::text[]) required_variant
                      WHERE lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) !~ required_variant
                  )
                UNION
                SELECT dm.id, dm.brand_id
                FROM device_models dm
                JOIN device_model_aliases a ON a.device_model_id=dm.id
                LEFT JOIN brands b ON b.id=dm.brand_id
                WHERE dm.active=TRUE
                  AND lower(concat_ws(' ',a.alias,a.normalized_alias,b.name)) ~ %s
                  AND lower(concat_ws(' ',a.alias,a.normalized_alias,b.name)) !~ %s
                  {alias_glass_exclusion}
                  AND NOT EXISTS (
                      SELECT 1 FROM unnest(%s::text[]) required_variant
                      WHERE lower(concat_ws(' ',a.alias,a.normalized_alias,b.name)) !~ required_variant
                  )
            ), model_matches AS (
                SELECT pdm.product_id FROM product_device_models pdm
                JOIN matched_device_models exact_model ON exact_model.id=pdm.device_model_id
                UNION
                SELECT exact_code.product_id FROM exact_code_matches exact_code
                {battery_sql}
            )
            SELECT matched.id FROM products matched
            JOIN model_matches model ON model.product_id=matched.id
            LEFT JOIN product_management_profiles profile ON profile.product_id=matched.id
            WHERE ((CASE WHEN COALESCE(profile.category_override,FALSE)
                         THEN profile.category_id ELSE matched.category_id END) IN (SELECT id FROM category_matches)
                   OR (NOT COALESCE((CASE WHEN COALESCE(profile.category_override,FALSE)
                         THEN profile.category_id ELSE matched.category_id END) IN (SELECT id FROM conflicting_categories), FALSE)
                       AND EXISTS (SELECT 1 FROM product_category_links pc
                                   WHERE pc.product_id=matched.id AND pc.category_id IN (SELECT id FROM category_matches))))
              {brand_sql}
              {model_ambiguity_sql}
              {sub_link_sql}
              {xr_sql}
              {note_sql}
              {a31_sql}
              {iphone_sql}
              {product_glass_exclusion}
              AND NOT EXISTS (
                  SELECT 1 FROM unnest(%s::text[]) qualifier
                  WHERE NOT (
                      lower(concat_ws(' ',matched.name,matched.description,matched.product_code,
                                      matched.sku,matched.manufacturer_code)) LIKE ('%%' || qualifier || '%%')
                      OR EXISTS (SELECT 1 FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                                 WHERE ps.product_id=matched.id AND lower(s.name) LIKE ('%%' || qualifier || '%%'))
                      OR EXISTS (SELECT 1 FROM product_device_models pdm
                                 JOIN device_models dm ON dm.id=pdm.device_model_id
                                 LEFT JOIN brands b ON b.id=dm.brand_id
                                 WHERE pdm.product_id=matched.id
                                   AND lower(concat_ws(' ',dm.name,dm.normalized_name,b.name)) LIKE ('%%' || qualifier || '%%'))
                      OR EXISTS (SELECT 1 FROM brands b WHERE b.id=({PANEL_BRAND_ID_SQL.replace('p.', 'matched.')})
                                 AND lower(b.name) LIKE ('%%' || qualifier || '%%'))
                      OR EXISTS (SELECT 1 FROM quality_levels q
                                 WHERE q.id=({PANEL_QUALITY_ID_SQL.replace('p.', 'matched.')})
                                   AND lower(q.name) LIKE ('%%' || qualifier || '%%'))
                  )
              )
              AND NOT EXISTS (
                  SELECT 1 FROM unnest(%s::text[]) requested_quality
                  WHERE NOT (
                      EXISTS (
                          SELECT 1 FROM quality_levels q
                          WHERE q.id=({PANEL_QUALITY_ID_SQL.replace('p.', 'matched.')})
                            AND lower(q.name) LIKE ('%%' || requested_quality || '%%')
                      )
                       OR (
                           lower(requested_quality)='wefix'
                           AND EXISTS (
                               SELECT 1 FROM product_suppliers wefix_link
                               JOIN suppliers wefix_supplier ON wefix_supplier.id=wefix_link.supplier_id
                               WHERE wefix_link.product_id=matched.id
                                 AND lower(btrim(wefix_supplier.name))='wefix'
                           )
                       )
                      OR (
                          ({PANEL_QUALITY_ID_SQL.replace('p.', 'matched.')}) IS NULL
                          AND lower(concat_ws(' ',matched.name,matched.description))
                              LIKE ('%%' || requested_quality || '%%')
                      )
                  )
              )
        )""", [category_terms, model, model_pattern, variant_exclusion_pattern,
                  required_variant_patterns, model_pattern, variant_exclusion_pattern,
                  required_variant_patterns, *battery_params, *brand_params, *sub_link_params, *xr_params,
                  *note_params, *a31_params, *iphone_params, qualifiers, quality_qualifiers])
    # Build matching product IDs once for each searchable relation. In
    # particular, walk the category tree once instead of once per product.
    # Technical configuration stored in metadata (frame_edge, colors, ...) is
    # deliberately excluded: it must never create a text false positive.
    def _gather_like(expression: str) -> str:
        if multi_word_search:
            return f"{expression} ILIKE ANY(%s::text[])"
        return f"{expression} ILIKE %s"

    like_category = _gather_like("concat_ws(' ',c.name,c.description)")
    like_product = _gather_like(
        "concat_ws(' ',p.name,p.product_code,p.barcode,p.manufacturer_code,p.sku,p.description,"
        "p.frame_type,p.availability_label,p.unit,p.price::text,p.cost::text,"
        "p.stock_quantity::text,p.minimum_stock::text,p.active::text)"
    )
    like_code = _gather_like("regexp_replace(lower(COALESCE(product_code,'')),'[^a-z0-9]','','g')")
    like_barcode = _gather_like("regexp_replace(lower(COALESCE(barcode,'')),'[^a-z0-9]','','g')")
    like_sku = _gather_like("regexp_replace(lower(COALESCE(sku,'')),'[^a-z0-9]','','g')")
    like_supplier = _gather_like("s.name")
    like_supplier_sku = _gather_like("sl.supplier_sku")
    like_supplier_sku_compact = _gather_like("regexp_replace(lower(COALESCE(sl.supplier_sku,'')),'[^a-z0-9]','','g')")
    like_brand = _gather_like("b.name")
    like_manufacturer = _gather_like("m.name")
    like_quality = _gather_like("q.name")
    like_model = _gather_like("concat_ws(' ',dm.name,dm.normalized_name,b.name)")
    like_alias = _gather_like("a.alias")
    like_alias_compact = _gather_like("regexp_replace(lower(a.normalized_alias),'[^a-z0-9]','','g')")
    like_source = _gather_like("concat_ws(' ',ps.source_name,ps.external_key)")
    like_related = _gather_like("concat_ws(' ',related.product_code,related.name,related.description)")
    if multi_word_search:
        gather_params = [word_patterns, synonym_terms] + [word_patterns] * 16
    else:
        gather_params = [term, synonym_terms, term, compact_term, compact_term, compact_term, term, term, compact_term,
                         term, term, term, term, term, compact_term, term, term, term]
    brand_document_sql = ""
    brand_document_params: list[list[str]] = []
    if generic_brand_patterns:
        brand_document_sql = f""",
        (
            EXISTS (SELECT 1 FROM brands b WHERE b.id=({PANEL_BRAND_ID_SQL}) AND lower(b.name) LIKE ANY(%s::text[]))
            OR EXISTS (SELECT 1 FROM manufacturers m WHERE m.id=({PANEL_MANUFACTURER_ID_SQL}) AND lower(m.name) LIKE ANY(%s::text[]))
            OR EXISTS (SELECT 1 FROM product_device_models pdm
                       JOIN device_models dm ON dm.id=pdm.device_model_id
                       LEFT JOIN brands db ON db.id=dm.brand_id
                       WHERE pdm.product_id=p.id AND lower(db.name) LIKE ANY(%s::text[]))
            OR lower(concat_ws(' ',p.name,p.commercial_name,p.description)) LIKE ANY(%s::text[])
        ) AS brand_ok"""
        brand_document_params = [generic_brand_patterns] * 4
    token_condition_sql = (
        "AND NOT EXISTS (SELECT 1 FROM unnest(%s::text[]) required_word "
        "WHERE document NOT LIKE required_word)"
    ) if multi_word_search else ""
    brand_condition_sql = "AND brand_ok" if generic_brand_patterns else ""
    final_params = [word_patterns] if multi_word_search else []
    return (f"""p.id IN (
        WITH RECURSIVE category_matches AS (
            SELECT c.id FROM product_categories c
            WHERE {like_category}
            UNION
            SELECT child.id FROM product_categories child
            JOIN category_matches parent ON child.parent_id=parent.id
        ), category_synonym_matches AS (
            SELECT c.id FROM product_categories c
            WHERE concat_ws(' ',c.name,c.description) ILIKE ANY(%s::text[])
            UNION
            SELECT child.id FROM product_categories child
            JOIN category_synonym_matches parent ON child.parent_id=parent.id
        ), matching_ids AS (
            SELECT p.id FROM products p
            WHERE {like_product}
            UNION
            SELECT id FROM products WHERE {like_code}
            UNION
            SELECT id FROM products WHERE {like_barcode}
            UNION
            SELECT id FROM products WHERE {like_sku}
            UNION
            SELECT sl.product_id FROM product_suppliers sl JOIN suppliers s ON s.id=sl.supplier_id
            WHERE {like_supplier}
            UNION
            SELECT sl.product_id FROM product_suppliers sl JOIN suppliers s ON s.id=sl.supplier_id
            WHERE lower(btrim(s.name))='wefix' AND ({like_supplier_sku}
                  OR {like_supplier_sku_compact})
            UNION
            SELECT p.id FROM products p WHERE ({PANEL_CATEGORY_ID_SQL}) IN (SELECT id FROM category_matches)
            UNION
            SELECT pcl.product_id FROM product_category_links pcl WHERE pcl.category_id IN (SELECT id FROM category_matches)
            UNION
            SELECT p.id FROM products p WHERE ({PANEL_CATEGORY_ID_SQL}) IN (SELECT id FROM category_synonym_matches)
            UNION
            SELECT pcl.product_id FROM product_category_links pcl WHERE pcl.category_id IN (SELECT id FROM category_synonym_matches)
            UNION
            SELECT p.id FROM products p JOIN brands b ON b.id=({PANEL_BRAND_ID_SQL}) WHERE {like_brand}
            UNION
            SELECT p.id FROM products p JOIN manufacturers m ON m.id=({PANEL_MANUFACTURER_ID_SQL}) WHERE {like_manufacturer}
            UNION
            SELECT p.id FROM products p JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL}) WHERE {like_quality}
            UNION
            SELECT pdm.product_id FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
            LEFT JOIN brands b ON b.id=dm.brand_id WHERE {like_model}
            UNION
            SELECT pdm.product_id FROM product_device_models pdm JOIN device_model_aliases a ON a.device_model_id=pdm.device_model_id
            WHERE {like_alias}
            UNION
            SELECT pdm.product_id FROM product_device_models pdm JOIN device_model_aliases a ON a.device_model_id=pdm.device_model_id
            WHERE {like_alias_compact}
            UNION
            SELECT ps.product_id FROM product_sources ps WHERE {like_source}
            UNION
            SELECT r.product_id FROM product_relations r JOIN products related ON related.id=r.related_product_id
            WHERE {like_related}
            UNION
            SELECT r.related_product_id FROM product_relations r JOIN products related ON related.id=r.product_id
            WHERE {like_related}
        ), product_search_document AS (
            SELECT p.id, lower(concat_ws(' ',
                p.name,p.commercial_name,p.product_code,p.barcode,p.manufacturer_code,p.sku,p.description,p.classe,
                (SELECT b.name FROM brands b WHERE b.id=({PANEL_BRAND_ID_SQL})),
                (SELECT m.name FROM manufacturers m WHERE m.id=({PANEL_MANUFACTURER_ID_SQL})),
                (SELECT c.name FROM product_categories c WHERE c.id=({PANEL_CATEGORY_ID_SQL})),
                (SELECT string_agg(concat_ws(' ',dm.name,dm.normalized_name,db.name),' ')
                   FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                   LEFT JOIN brands db ON db.id=dm.brand_id WHERE pdm.product_id=p.id),
                (SELECT string_agg(concat_ws(' ',a.alias,a.normalized_alias),' ')
                   FROM product_device_models pdm JOIN device_model_aliases a ON a.device_model_id=pdm.device_model_id
                  WHERE pdm.product_id=p.id),
                (SELECT string_agg(s.name,' ') FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                  WHERE ps.product_id=p.id)
            )) AS document{brand_document_sql}
            FROM products p WHERE p.id IN (SELECT id FROM matching_ids)
        ) SELECT id FROM product_search_document
          WHERE TRUE {token_condition_sql} {brand_condition_sql}
    )""", gather_params + brand_document_params + final_params)


PRODUCT_FACET_CTES = f"""
WITH RECURSIVE category_tree AS (
    SELECT id, name, parent_id, name::text AS path, id AS root_id, 0 AS depth,
           ARRAY[id] AS id_path
    FROM product_categories
    WHERE parent_id IS NULL AND active=TRUE
    UNION ALL
    SELECT c.id, c.name, c.parent_id, (t.path || ' / ' || c.name)::text,
           t.root_id, t.depth + 1, t.id_path || c.id
    FROM product_categories c
    JOIN category_tree t ON c.parent_id=t.id
    WHERE c.active=TRUE
), product_category_assignments AS (
    SELECT p.id AS product_id, ({PANEL_CATEGORY_ID_SQL}) AS category_id
    FROM products p WHERE ({PANEL_CATEGORY_ID_SQL}) IS NOT NULL
    UNION
    SELECT pcl.product_id, pcl.category_id FROM product_category_links pcl
), category_coverage AS (
    SELECT DISTINCT assignment.product_id, ancestor.category_id
    FROM product_category_assignments assignment
    JOIN category_tree assigned ON assigned.id=assignment.category_id
    CROSS JOIN LATERAL unnest(assigned.id_path) AS ancestor(category_id)
)
""" + VISIBLE_CTES


def product_filter_parts(filters: dict[str, Any], excluded: set[str] | None = None) -> tuple[list[str], list[Any]]:
    excluded = excluded or set()
    clauses: list[str] = [VISIBLE_PRODUCT]
    params: list[Any] = []
    search = str(filters.get("search") or "").strip()
    if search:
        clause, search_params = _product_search_clause(search)
        clauses.append(clause)
        params.extend(search_params)
    active = filters.get("active", True)
    if active is not None:
        clauses.append("p.active=%s")
        params.append(active)
    catalog_category_ids = [value for value in (filters.get("catalog_category_ids") or []) if value]
    if filters.get("visible_in_panel_only"):
        clauses.append("p.metadata->>'visible_in_panel' IS DISTINCT FROM 'false'")
    catalog_selection_enabled = bool(filters.get("catalog_category_selection_enabled"))
    category_id = filters.get("category_id")
    if "category_id" not in excluded and category_id:
        category_already_scoped = catalog_selection_enabled and str(category_id) in {str(value) for value in catalog_category_ids}
        if not category_already_scoped:
            clauses.append("EXISTS (SELECT 1 FROM category_coverage cc WHERE cc.product_id=p.id AND cc.category_id=%s)")
            params.append(category_id)
    if "catalog_category_ids" not in excluded and catalog_selection_enabled:
        if catalog_category_ids:
            clauses.append("EXISTS (SELECT 1 FROM category_coverage cc WHERE cc.product_id=p.id AND cc.category_id=ANY(%s::uuid[]))")
            params.append(catalog_category_ids)
        else:
            clauses.append("FALSE")
    supplier_id = filters.get("supplier_id")
    if "supplier_id" not in excluded and supplier_id:
        clauses.append("EXISTS (SELECT 1 FROM product_suppliers ps WHERE ps.product_id=p.id AND ps.supplier_id=%s)")
        params.append(supplier_id)
    brand_id = filters.get("brand_id")
    if "brand_id" not in excluded and brand_id:
        clauses.append(f"""(({PANEL_BRAND_ID_SQL})=%s OR EXISTS (
            SELECT 1 FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
            WHERE pdm.product_id=p.id AND dm.brand_id=%s))""")
        params.extend([brand_id, brand_id])
        clauses.append("EXISTS (SELECT 1 FROM catalog_visible_product_brands visible_brand WHERE visible_brand.product_id=p.id AND visible_brand.brand_id=%s)")
        params.append(brand_id)
    model_ids = [value for value in (filters.get("model_ids") or []) if value]
    model_id = filters.get("model_id")
    if not ({"model_id", "model_ids"} & excluded):
        if model_ids:
            clauses.append("EXISTS (SELECT 1 FROM product_device_models pdm WHERE pdm.product_id=p.id AND pdm.device_model_id=ANY(%s::uuid[]))")
            params.append(model_ids)
        elif model_id:
            clauses.append("EXISTS (SELECT 1 FROM product_device_models pdm WHERE pdm.product_id=p.id AND pdm.device_model_id=%s)")
            params.append(model_id)
    manufacturer_id = filters.get("manufacturer_id")
    if "manufacturer_id" not in excluded and manufacturer_id:
        clauses.append(f"({PANEL_MANUFACTURER_ID_SQL})=%s")
        params.append(manufacturer_id)
    quality_level_id = filters.get("quality_level_id")
    if "quality_level_id" not in excluded and quality_level_id:
        clauses.append(f"({PANEL_QUALITY_ID_SQL})=%s")
        params.append(quality_level_id)
    frame_type = filters.get("frame_type")
    if "frame_type" not in excluded and frame_type:
        clauses.append(f"({PANEL_EFFECTIVE_FRAME_SQL})=%s")
        params.append(frame_type)
    return clauses, params


class _ProductFacetBatch:
    """Request-local facet SQL builder; no persistent cache or product writes."""
    def __init__(self, conn, common):
        self.conn = conn
        self.common = common
        # Uma unica consulta agrega todas as facetas (antes eram 3 consultas
        # recursivas pesadas por renderizacao da tela de gestao).
        self.shared_search_base = True
        self.specs = []

    def execute(self, sql, params=None):
        if not sql.startswith(PRODUCT_FACET_CTES):
            raise ValueError("Unexpected facet SQL prefix")
        body = sql[len(PRODUCT_FACET_CTES):]
        if body.count("FROM products p") != 1:
            raise ValueError("Unexpected facet product source")
        base_name = "search_base_products" if self.shared_search_base else "facet_base_products"
        self.specs.append((body.replace("FROM products p", f"FROM {base_name} p", 1), list(params or []), []))
        return self

    def fetchall(self):
        return self.specs[-1][2]

    def run(self):
        if not self.specs:
            return
        if self.shared_search_base:
            # Compartilha somente o custo comum da busca textual. Cada faceta
            # aplica seus próprios filtros para preservar as alternativas.
            shared_keys = ("search", "active", "catalog_category_ids", "catalog_category_selection_enabled", "visible_in_panel_only")
            base_name = "search_base_products"
        else:
            # Sem texto, mantém o plano original, já mais seletivo.
            shared_keys = ("search", "active", "catalog_category_ids", "catalog_category_selection_enabled", "visible_in_panel_only",
                           "supplier_id", "brand_id", "model_ids")
            base_name = "facet_base_products"
        shared = {key: self.common[key] for key in shared_keys if key in self.common}
        if not self.shared_search_base and self.common.get("has_models_facet"):
            shared.pop("model_ids", None)
        shared.pop("has_models_facet", None)
        clauses, params = product_filter_parts(shared)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        ctes = PRODUCT_FACET_CTES + f", {base_name} AS MATERIALIZED (SELECT p.* FROM products p" + where + ")"
        projections = []
        for index, (sql, values, rows) in enumerate(self.specs):
            projections.append("(SELECT COALESCE(jsonb_agg(to_jsonb(facet_row)), '[]'::jsonb) FROM (" + sql + ") facet_row) AS facet_" + str(index))
            params.extend(values)
        result = self.conn.execute(ctes + " SELECT " + ", ".join(projections), params).fetchone()
        for index, (sql, values, rows) in enumerate(self.specs):
            rows.extend(result["facet_" + str(index)] or [])


def product_facet_rows(conn, select_from: str, filters: dict[str, Any], excluded: set[str] | None = None,
                       extra_clauses: list[str] | None = None, extra_params: list[Any] | None = None):
    batched = isinstance(conn, _ProductFacetBatch)
    if batched:
        shared_keys = ("search", "active", "catalog_category_ids", "catalog_category_selection_enabled", "visible_in_panel_only",
                       "supplier_id", "brand_id")
        if not conn.common.get("has_models_facet"):
            shared_keys += ("model_ids",)
        for key in shared_keys:
            if filters.get(key) != conn.common.get(key):
                raise ValueError("Facet universal scope changed")
        # Somente os filtros realmente compartilhados sobem para a base comum.
        filters = {**filters, "search": "", "active": None, "catalog_category_selection_enabled": False}
        if not conn.shared_search_base:
            filters["supplier_id"] = None
            filters["brand_id"] = None
            if not conn.common.get("has_models_facet"):
                filters["model_ids"] = []
    clauses, params = product_filter_parts(filters, excluded)
    if batched:
        if not clauses or clauses[0] != VISIBLE_PRODUCT:
            raise ValueError("Unexpected shared visibility predicate")
        clauses = clauses[1:]
    clauses = [*(extra_clauses or []), *clauses]
    params = [*(extra_params or []), *params]
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return conn.execute(f"{PRODUCT_FACET_CTES}\n{select_from}{where}", params).fetchall()


# Device models imported from the sheets are not guaranteed to arrive in an
# operator-friendly order.  Keeping the model-line grouping here (instead of
# relying on a database collation) makes every inventory facet deterministic:
# Samsung A01/A02/... stays together before J/M/S, and the number inside each
# line is compared numerically rather than as text (A9 before A10).
_DEVICE_MODEL_LINE_ORDER = {
    "a": 10,
    "j": 20,
    "m": 30,
    "s": 40,
    "note": 50,
    "z": 60,
    "fold": 70,
    "flip": 80,
    "c": 90,
    "e": 100,
    "g": 110,
    "edge": 120,
    "x": 130,
    "redmi": 140,
    "poco": 150,
}


def _natural_model_tokens(value: Any) -> tuple[tuple[int, Any], ...]:
    """Return accent-insensitive natural tokens without assuming a DB extension."""
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    folded = "".join(char for char in normalized if not unicodedata.combining(char)).casefold()
    return tuple(
        (0, int(token)) if token.isdecimal() else (1, token)
        for token in re.findall(r"\d+|[a-z]+", folded)
    )


def _device_model_sort_key(model: dict[str, Any]) -> tuple[Any, ...]:
    """Group familiar phone lines, then order their model numbers naturally."""
    name = str(model.get("name") or "")
    tokens = _natural_model_tokens(name)
    line_order = 900
    line_tail: tuple[tuple[int, Any], ...] = tokens
    for index, token in enumerate(tokens[:-1]):
        # A model line is meaningful only when it is followed by its number;
        # this prevents arbitrary words such as "macaquinho" from becoming M.
        if token[0] == 1 and tokens[index + 1][0] == 0 and token[1] in _DEVICE_MODEL_LINE_ORDER:
            line_order = _DEVICE_MODEL_LINE_ORDER[token[1]]
            line_tail = tokens[index + 1:]
            break
    return (_natural_model_tokens(model.get("brand_name")), line_order, line_tail, tokens)


def sort_device_models_for_inventory(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expose a stable, human-oriented order for all inventory model selects."""
    return sorted(models, key=_device_model_sort_key)


# Imported model names often include a commercial variation after the handset
# identity (for example ``A01 China/c/aro``).  The physical count starts at a
# shelf/family level, therefore only *known variation suffixes* are removed.
# Do not collapse meaningful versions such as A06 4G and A06 5G, or A01 and
# A01 Core: those remain distinct families and must be selected separately.
_INVENTORY_MODEL_VARIATION_MARKER_RE = re.compile(
    r"\b(?:china|wefix|wayfix|nn|in[\s-]?cell|oled|tft|lcd|ips|"
    r"macaquinho|mec[aâ]nica|mechanic|original|premium|prime|"
    r"service[\s-]?pack|importada|nacional)\b",
    re.IGNORECASE,
)
_INVENTORY_MODEL_FRAME_SUFFIX_RE = re.compile(
    r"\b(?:com|sem)\s+aro\b|\b[cs]\s*/\s*aro\b",
    re.IGNORECASE,
)
_INVENTORY_MODEL_COLOR_SUFFIX_RE = re.compile(
    r"\s+\b(?:preto|branco|azul|verde|dourado|prata|rosa|roxo|vermelho)\b\s*$",
    re.IGNORECASE,
)


def inventory_model_family_name(value: Any) -> str:
    """Return the conservative handset family used to start a physical count."""
    raw = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not raw:
        return ""
    without_frame = _INVENTORY_MODEL_FRAME_SUFFIX_RE.sub(" ", raw)
    marker = _INVENTORY_MODEL_VARIATION_MARKER_RE.search(without_frame)
    if marker:
        without_frame = without_frame[:marker.start()]
    without_color = _INVENTORY_MODEL_COLOR_SUFFIX_RE.sub("", without_frame)
    cleaned = re.sub(r"\s*/\s*", " / ", without_color)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_/,;")
    return cleaned or raw


def inventory_model_family_key(value: Any) -> str:
    """Make a stable, URL-safe selector without relying on a database collation."""
    folded = unicodedata.normalize("NFKD", inventory_model_family_name(value))
    folded = "".join(char for char in folded if not unicodedata.combining(char)).casefold()
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")


def group_inventory_model_families(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group only safe commercial variations under their handset model family."""
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for model in models:
        model_id = str(model.get("id") or "").strip()
        brand_id = str(model.get("brand_id") or "").strip()
        family_name = inventory_model_family_name(model.get("name"))
        family_key = inventory_model_family_key(family_name)
        if not model_id or not brand_id or not family_name or not family_key:
            continue
        identity = (brand_id, family_key)
        try:
            variation_count = max(1, int(model.get("variation_count") or 1))
        except (TypeError, ValueError):
            variation_count = 1
        family = grouped.setdefault(identity, {
            "key": family_key,
            "name": family_name,
            "brand_id": brand_id,
            "brand_name": model.get("brand_name") or "",
            "variation_count": 0,
            "raw_model_count": 0,
            "model_ids": [],
        })
        if model_id not in family["model_ids"]:
            family["model_ids"].append(model_id)
            family["raw_model_count"] += 1
            family["variation_count"] += variation_count
    return sort_device_models_for_inventory(list(grouped.values()))


class OptionIn(BaseModel):
    name: str = Field(min_length=1, max_length=180)
    description: str | None = None
    parent_id: str | None = None
    bot_enabled: bool | None = None
    normalization_tags: list[str] = Field(default_factory=list)
    minimum_stock_default: float | None = Field(default=None, ge=0)
    monitor_stock: bool | None = None


class PanelLoginIn(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=1, max_length=256)
    login_mode: Literal["seller", "mobile_stock", "delegated_admin"]


class PanelBootstrapIn(BaseModel):
    setup_token: str = Field(min_length=20, max_length=256)
    username: str = Field(min_length=3, max_length=80)
    display_name: str = Field(min_length=2, max_length=160)
    password: str = Field(min_length=12, max_length=256)


class PanelAccessLevelIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    login_mode: Literal["admin", "seller", "mobile_stock", "combined", "delegated_admin"] = "seller"
    permissions: list[str] = Field(default_factory=list, max_length=100)


class PanelUserIn(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    display_name: str = Field(min_length=2, max_length=160)
    access_level_id: UUID
    password: str = Field(min_length=8, max_length=256)
    active: bool = True
    permissions: list[str] | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)


class PanelUserUpdateIn(BaseModel):
    display_name: str = Field(min_length=2, max_length=160)
    access_level_id: UUID
    active: bool = True
    password: str | None = Field(default=None, min_length=8, max_length=256)
    permissions: list[str] | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)


class PanelUserPasswordIn(BaseModel):
    password: str = Field(min_length=8, max_length=256)


class PanelUserActiveIn(BaseModel):
    active: bool


class PanelOwnerEquivalenceIn(BaseModel):
    enabled: bool


class PanelUserLifecycleIn(BaseModel):
    action: Literal['archive','delete','restore']


class PanelUserTemporaryPermissionsIn(BaseModel):
    permissions: list[str] = Field(min_length=1, max_length=100)
    expires_at: datetime


class StatisticsPasswordIn(BaseModel):
    password: str = Field(min_length=8, max_length=256)
    current_password: str | None = Field(default=None, max_length=256)
    activate: bool = False


class StatisticsUnlockIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class StatisticsProtectionIn(BaseModel):
    enabled: bool
    password: str = Field(min_length=1, max_length=256)


class SalesStaffIn(BaseModel):
    display_name: str = Field(min_length=2, max_length=160)


class SalesStaffUpdateIn(SalesStaffIn):
    active: bool


class PanelAccessPermissionsIn(BaseModel):
    permissions: list[str] = Field(default_factory=list, max_length=100)


class CategoryTermsIn(BaseModel):
    normalization_tags: list[str]


class BotCategoryStatusIn(BaseModel):
    bot_enabled: bool


class CategoryActiveIn(BaseModel):
    active: bool


class ShoppingCategoryConfigItemIn(BaseModel):
    category_id: UUID
    monitor_stock: bool
    minimum_stock_default: float | None = Field(default=None, ge=0)


class ShoppingListConfigIn(BaseModel):
    categories: list[ShoppingCategoryConfigItemIn] = Field(default_factory=list, max_length=500)


class MinimumStockBulkIn(BaseModel):
    category_id: UUID
    supplier_id: UUID | None = None
    device_brand_id: UUID | None = None
    piece_brand: str = Field(default="", max_length=80)
    minimum_stock: Decimal = Field(ge=0, max_digits=14, decimal_places=3)


class MinimumStockBulkApplyIn(MinimumStockBulkIn):
    expected_count: int = Field(ge=1, le=10000)


class MinimumStockRuleIn(BaseModel):
    category_id: UUID
    supplier_id: UUID | None = None
    device_brand_id: UUID | None = None
    part_manufacturer_id: UUID | None = None
    quality_level_id: UUID | None = None
    minimum_stock: Decimal = Field(gt=0, max_digits=14, decimal_places=3)


class ShoppingProductInventoryIn(BaseModel):
    stock_quantity: float = Field(ge=0)
    minimum_stock: float = Field(default=0, ge=0)
    expected_updated_at: datetime | None = None
    wefix_code_review_status: Literal['confirmed', 'pending'] | None = None
    wefix_supplier_sku_reviewed: str | None = Field(default=None, max_length=120)


class ProductStockMovementIn(BaseModel):
    action: Literal["entry", "set_balance"]
    quantity: Decimal = Field(ge=0, max_digits=14, decimal_places=3)
    reason: str | None = Field(default=None, max_length=1000)


class AdminConfirmedStockCountIn(BaseModel):
    model_config = {"extra": "forbid"}

    action: Literal["set"]
    quantity: Decimal = Field(ge=0, max_digits=14, decimal_places=3)
    reason: str | None = Field(default=None, max_length=1000)
    admin_username: str = Field(min_length=3, max_length=80)
    admin_password: SecretStr


class PhysicalInventorySessionIn(BaseModel):
    idempotency_key: UUID | None = None
    responsible: str = Field(min_length=2, max_length=180)
    responsible_user_id: UUID | None = None
    supervisor_user_id: UUID | None = None
    supplier_id: UUID | None = None
    all_products: bool = False
    scheduled_for: date | None = None
    title: str | None = Field(default=None, max_length=180)
    source_session_id: UUID | None = None
    recount_mode: Literal["all", "category", "brand", "model_family"] | None = None
    category_id: UUID | None = None
    handset_brand_id: UUID | None = None
    handset_model_id: UUID | None = None
    handset_model_family: str | None = Field(default=None, max_length=180)
    quality_level_id: UUID | None = None
    frame_type: Literal["com_aro", "sem_aro"] | None = None
    product_ids: list[UUID] = Field(default_factory=list, max_length=1000)


class ProductPhotoIn(BaseModel):
    image_data_url: str = Field(min_length=1, max_length=140_000)


class PhysicalInventoryScanIn(BaseModel):
    product_id: UUID
    identifier_type: Literal["barcode", "qr_code"]
    code_value: str = Field(min_length=1, max_length=500)
    quantity: Decimal = Field(default=Decimal("1"), gt=0, max_digits=14, decimal_places=3)
    confirm_code_link: bool = False
    packaging_note: str | None = Field(default=None, max_length=180)


class PhysicalInventoryCountIn(BaseModel):
    counted_quantity: Decimal = Field(ge=0, max_digits=14, decimal_places=3)
    note: str | None = Field(default=None, max_length=1000)
    wefix_code_review_status: Literal["confirmed", "pending"] | None = None
    wefix_supplier_sku_reviewed: str | None = Field(default=None, max_length=120)


class WefixSupplierCodeIn(BaseModel):
    supplier_sku: str | None = Field(default=None, max_length=120)
    reason: str = Field(default="Revisão durante conferência manual", min_length=3, max_length=1000)
    confirm_shared_code: bool = False
    confirmed_matches_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class PhysicalInventoryMinimumStockIn(BaseModel):
    """A per-product reorder point; deliberately separate from the physical count."""
    expected_updated_at: datetime | None = None
    minimum_stock: Decimal = Field(ge=0, max_digits=14, decimal_places=3)


class PhysicalInventorySettingsIn(BaseModel):
    mobile_requires_approval: bool = False


class PhysicalInventorySessionStatusIn(BaseModel):
    status: Literal["cancelled"]
    reason: str | None = Field(default=None, max_length=1000)


class PhysicalInventorySessionReviewIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class BotCategoryBulkIn(BaseModel):
    bot_enabled: bool
    category_id: str | None = None
    all_categories: bool = False


class ProductRelationIn(BaseModel):
    product_id: str
    relation_type: Literal["same_specification", "variant", "similar"] = "similar"


class ProductMergePreviewIn(BaseModel):
    target_product_id: UUID
    source_product_ids: list[UUID] = Field(min_length=1, max_length=10)


class ProductIn(BaseModel):
    create_shopping_monitored: bool | None = None
    create_bot_enabled: bool = True
    visible_in_panel: bool | None = None
    sku: str | None = None
    barcode: str | None = Field(default=None, max_length=80)
    manufacturer_code: str | None = Field(default=None, max_length=120)
    battery_model_code: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=220)
    commercial_name: str | None = Field(default=None, max_length=220)
    classe: str | None = Field(default=None, max_length=40)
    supplier_code: str | None = Field(default=None, max_length=80)
    search_tags: list[str] | None = Field(default=None, max_length=30)
    description: str | None = None
    category_id: str = Field(min_length=1)
    brand_id: str | None = None
    manufacturer_id: str | None = None
    manufacturer_name: str | None = Field(default=None, max_length=180)
    quality_level_id: str | None = None
    quality_name: str | None = Field(default=None, max_length=180)
    device_model_ids: list[str] = Field(default_factory=list)
    secondary_category_ids: list[str] = Field(default_factory=list)
    frame_type: str | None = None
    color: str | None = Field(default=None, max_length=80)
    frame_color: str | None = Field(default=None, max_length=80)
    frame_edge: str | None = Field(default=None, max_length=40)
    availability_label: Literal["Disponível", "Indisponível"] | None = None
    unit: str = "unidade"
    cost: float | None = Field(default=None, ge=0)
    price: float | None = Field(default=None, ge=0)
    stock_quantity: float | None = Field(default=None, allow_inf_nan=False)
    minimum_stock: float = Field(default=0, ge=0)
    default_warranty_days: int | None = Field(default=None, ge=0, le=3650)
    active: bool = True
    related_products: list[ProductRelationIn] = Field(default_factory=list, max_length=30)
    supplier_ids: list[UUID] | None = Field(default=None, max_length=20)
    primary_supplier_id: UUID | None = None
    compatibility_notes: str | None = Field(default=None, max_length=4000)
    short_description: str | None = Field(default=None, max_length=500)
    application: str | None = Field(default=None, max_length=1000)
    other_costs_percent: float | None = Field(default=None, ge=0, le=1000)
    stock_location_label: str | None = Field(default=None, max_length=120)
    unit_conversion_factor: float | None = Field(default=None, gt=0, le=1000000000)
    measurement_unit: str | None = Field(default=None, max_length=40)
    max_discount_percent: float | None = Field(default=None, ge=0, le=100)
    commission_percent: float | None = Field(default=None, ge=0, le=100)
    weight_kg: float | None = Field(default=None, ge=0, le=10000)
    weighed_at_checkout: bool = False
    has_surcharge: bool = False
    own_production: bool = False
    is_scale_product: bool = False
    received_on_consignment: bool = False
    is_marker: bool = False


class ProductCreateIn(ProductIn):
    clone_source_id: str | None = Field(default=None, min_length=1, max_length=80)


class MobileProductPatchIn(BaseModel):
    """Only fields exposed by the mobile edit form; omitted fields are untouched."""
    model_config = ConfigDict(extra="forbid")

    expected_updated_at: datetime
    color: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, min_length=1, max_length=220)
    barcode: str | None = Field(default=None, max_length=80)
    price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    availability_label: Literal["Dispon\u00edvel", "Indispon\u00edvel"] | None = None
    description: str | None = None
    unit: str | None = Field(default=None, min_length=1, max_length=40)
    default_warranty_days: int | None = Field(default=None, ge=0, le=3650)


PRODUCT_MANAGEMENT_DETAIL_FIELDS = (
    "short_description", "application", "other_costs_percent", "stock_location_label",
    "unit_conversion_factor", "measurement_unit", "max_discount_percent",
    "commission_percent", "weight_kg", "weighed_at_checkout", "has_surcharge",
    "own_production", "is_scale_product", "received_on_consignment", "is_marker",
)


def _product_management_fields_requested(payload: ProductIn) -> bool:
    if str(payload.manufacturer_code or "").strip():
        return True
    for field_name in PRODUCT_MANAGEMENT_DETAIL_FIELDS:
        value = getattr(payload, field_name, None)
        if isinstance(value, str):
            if value.strip():
                return True
        elif isinstance(value, bool):
            if value:
                return True
        elif value is not None:
            return True
    return False


def _extract_product_management_details(
    data: dict[str, Any], *, supplied: set[str] | None = None,
) -> dict[str, Any]:
    """Move first-screen management fields into the existing product metadata JSONB."""
    details: dict[str, Any] = {}
    for field_name in PRODUCT_MANAGEMENT_DETAIL_FIELDS:
        value = data.pop(field_name, None)
        if supplied is None or field_name in supplied:
            if isinstance(value, str):
                value = " ".join(value.split()) or None
            details[field_name] = value
    return details


class SupplierIn(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    contact_name: str | None = Field(default=None, max_length=180)
    contato: str | None = Field(default=None, max_length=180)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    address: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)
    active: bool = True


class ProductAssociationsIn(BaseModel):
    supplier_ids: list[UUID] = Field(default_factory=list, max_length=20)
    primary_supplier_id: UUID | None = None
    device_model_ids: list[UUID] = Field(default_factory=list, max_length=100)
    compatibility_notes: str | None = Field(default=None, max_length=4000)
    category_id: UUID | None = None
    brand_id: UUID | None = None
    manufacturer_id: UUID | None = None
    quality_level_id: UUID | None = None
    frame_type: Literal["com_aro", "sem_aro", "nao_aplica"] | None = None
    frame_color: str | None = Field(default=None, max_length=80)
    default_warranty_days: int | None = Field(default=None, ge=0, le=3650)


class WarrantyClaimIn(BaseModel):
    supplier_id: UUID
    defect_description: str = Field(min_length=2, max_length=4000)
    supplier_protocol: str | None = Field(default=None, max_length=180)
    created_by: str | None = Field(default=None, max_length=180)


class WarrantyClaimStatusIn(BaseModel):
    status: Literal["em_analise", "enviada_fornecedor", "aprovada", "recusada", "trocada", "reparada", "encerrada", "cancelada"]
    description: str = Field(min_length=2, max_length=4000)
    supplier_protocol: str | None = Field(default=None, max_length=180)
    created_by: str | None = Field(default=None, max_length=180)


def normalize_frame_edge(value: Any) -> str | None:
    normalized = " ".join(str(value or "").split()).lower()
    return normalized if normalized in {"borda fina", "borda grossa"} else None


def normalize_product_search_tags(values: list[str] | None, *, required: bool = False) -> list[str]:
    """Clean product aliases while retaining the first user-facing spelling."""
    tags: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        clean = " ".join(str(value or "").split())
        if not clean:
            continue
        if len(clean) > 100:
            raise HTTPException(status_code=422, detail="Cada tag pode ter no máximo 100 caracteres")
        key = normalize_model_alias(clean)
        if key and key not in seen:
            seen.add(key)
            tags.append(clean)
    if len(tags) > 30:
        raise HTTPException(status_code=422, detail="Informe no máximo 30 tags por produto")
    if required and len(tags) < 2:
        raise HTTPException(status_code=422, detail="Informe pelo menos duas tags de referência para o produto")
    return tags


class DeviceModelIn(BaseModel):
    brand_id: str
    name: str = Field(min_length=1, max_length=180)
    aliases: list[str] = Field(default_factory=list, max_length=40)
    network_generation: Literal["2G", "3G", "4G", "5G"] | None = None


def normalize_model_alias(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", " ".join(value.split()).casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", normalized).strip()


def normalize_battery_model_code(value: str | None) -> str | None:
    clean = " ".join(str(value or "").split()).upper()
    if not clean:
        return None
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9./-]{0,79}", clean):
        raise HTTPException(status_code=422, detail="Código externo de bateria inválido")
    return clean


def is_screen_category_name(value: str | None) -> bool:
    return bool(re.search(r"\b(tela|telas|frontal|frontais|display|displays|lcd)\b", normalize_model_alias(value or "")))


def device_model_family_key(value: str) -> str:
    """Collapse only known commercial part/finish suffixes, not arbitrary words."""
    family = " ".join(str(value or "").split())
    family = re.sub(r"^(?:vidro|display|frontal|tela)\s+", "", family, flags=re.IGNORECASE)
    family = re.sub(r"^galaxy\s+", "", family, flags=re.IGNORECASE)
    marker = re.search(
        r"\s+(?:1\s*[ªa]?\s*linha|mechanic|vezr|wefix|incell?|nacional|original|china|oled|amoled|nn)\b",
        family,
        flags=re.IGNORECASE,
    )
    if marker:
        family = family[:marker.start()]
    family = re.sub(r"\s*(?:/\s*)?(?:c\s*/\s*aro|s\s*/\s*aro|com\s+aro|sem\s+aro)(?:\s*/.*)?$", "", family, flags=re.IGNORECASE)
    family = re.sub(r"(?:\s+|/)b\.?\s*(?:fina|grossa)$", "", family, flags=re.IGNORECASE)
    return normalize_model_alias(family)


def validate_dock_product_data(conn, data: dict[str, Any], category_name: str) -> None:
    """Validate explicit device links; one physical board may serve several models."""
    if normalize_model_alias(category_name) not in {"dock de carga", "subplacas e conectores"}:
        return

    # A charging board has no part manufacturer. `brand_id` is the phone maker.
    data["manufacturer_id"] = None
    data["manufacturer_name"] = None

    if data.get("active", True):
        if data.get("availability_label") not in {"Disponível", "Indisponível"}:
            raise HTTPException(status_code=422, detail="Selecione a disponibilidade desta plaquinha")

    brand_id = str(data.get("brand_id") or "")
    model_ids = list(dict.fromkeys(str(value) for value in data.get("device_model_ids") or [] if value))
    if not brand_id or not model_ids:
        raise HTTPException(status_code=422, detail="Vincule a plaquinha ao fabricante e modelo do aparelho")

    models = conn.execute(
        """SELECT id::text AS id,brand_id::text AS brand_id,name
           FROM device_models WHERE id::text=ANY(%s) AND active=TRUE""",
        (model_ids,),
    ).fetchall()
    if len(models) != len(model_ids):
        raise HTTPException(status_code=422, detail="Um dos modelos selecionados não existe ou está inativo")
    if any(str(model["brand_id"]) != brand_id for model in models):
        raise HTTPException(status_code=422, detail="O fabricante do aparelho não corresponde ao modelo selecionado")

    # Price and availability belong to the physical product, not each compatible
    # phone. All IDs above are explicit, active device-model links of this brand;
    # do not split a single board into duplicate product records by model family.


class CustomerIn(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    phone: str = Field(min_length=10, max_length=30)
    commercial_name: str | None = Field(default=None, max_length=180)
    email: str | None = Field(default=None, max_length=254)
    address: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=1000)


class CustomerLifecycleIn(BaseModel):
    action: Literal["block", "archive", "reactivate"]
    reason: str | None = Field(default=None, max_length=500)


class MergeCustomerIn(BaseModel):
    secondary_id: UUID


class InteractionIn(BaseModel):
    contact_id: str | None = None
    case_id: str | None = None
    channel: str = "manual"
    direction: str = "inbound"
    message: str = Field(min_length=1)
    classification: str | None = None
    status: str = "registered"


class CustomerOrderItemIn(BaseModel):
    product_id: UUID | None = None
    allow_negative_stock: bool = False
    supplier_id: UUID | None = None
    product_name: str | None = Field(default=None, max_length=220)
    sku: str | None = Field(default=None, max_length=120)
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    unit: str = Field(default="unidade", min_length=1, max_length=40)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    attributes: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=2000)


class CustomerOrderIn(BaseModel):
    customer_id: UUID
    request_idempotency_key: UUID | None = None
    source: Literal["painel", "whatsapp", "bot", "balcao", "outro"] = "painel"
    sale_origin: Literal["presencial", "whatsapp"] | None = None
    needed_by: datetime | None = None
    notes: str | None = Field(default=None, max_length=4000)
    # Explicit true/false remains supported for existing callers. Only callers
    # opting into apply_reservation_policy use the server's current setting.
    reserve_stock: bool | None = None
    apply_reservation_policy: bool = False
    credit_requested: bool = False
    print_message_id: int | None = Field(default=None, gt=0)
    print_message_origin: Literal["presencial", "whatsapp"] = "whatsapp"
    items: list[CustomerOrderItemIn] = Field(min_length=1, max_length=100)


class SalesQuoteIn(BaseModel):
    customer_id: UUID
    seller_id: UUID
    request_idempotency_key: UUID
    notes: str | None = Field(default=None,max_length=4000)
    items: list[CustomerOrderItemIn] = Field(min_length=1,max_length=100)


class OrderNumberReservationIn(BaseModel):
    customer_id: UUID
    request_idempotency_key: UUID


class CustomerOrderStatusIn(BaseModel):
    status: Literal["solicitado", "confirmado", "separando", "pronto", "entregue", "cancelado"]
    description: str | None = Field(default=None, max_length=1000)
    finance_password: str | None = Field(default=None, max_length=256)


class OrderReservationSettingsIn(BaseModel):
    enabled: bool
    expiration_days: int = Field(ge=1, le=30)
    catalog_category_ids: list[UUID] = Field(default_factory=list, max_length=200)
    catalog_brand_ids: list[UUID] = Field(default_factory=list, max_length=200)
    catalog_category_selection_enabled: bool = False


class PanelAutoRefreshSettingsIn(BaseModel):
    interval_seconds: Literal[0, 15, 30, 60, 120, 300]


class CustomerOrderItemStatusIn(BaseModel):
    status: Literal["reservado", "separando", "pronto", "entregue", "indisponivel", "cancelado"]
    notes: str | None = Field(default=None, max_length=2000)
    unit_price_paid: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)


class OrderCheckoutItemIn(BaseModel):
    item_id: UUID
    unit_price_paid: Decimal = Field(ge=0, max_digits=14, decimal_places=2)


class OrderCheckoutIn(BaseModel):
    pickup_method: Literal["cliente", "terceiro", "uber", "motoboy", "taxi", "outro"]
    recipient_name: str = Field(min_length=1, max_length=180)
    pickup_notes: str | None = Field(default=None, max_length=1000)
    payment_method: Literal["pix", "dinheiro", "credito"]
    credit_decision: Literal["usar", "recusado"] | None = None
    credit_used: Decimal = Field(default=Decimal("0"), ge=0, max_digits=14, decimal_places=2)
    credit_notice_acknowledged: bool = False
    cash_received: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    cashier_reference: str | None = Field(default=None, max_length=120)
    payment_confirmed: bool
    items: list[OrderCheckoutItemIn] = Field(min_length=1, max_length=100)


class OrderPaymentVoucherItemIn(BaseModel):
    item_id: UUID
    unit_price: Decimal = Field(ge=0, max_digits=14, decimal_places=2)


class OrderPaymentVoucherIn(BaseModel):
    items: list[OrderPaymentVoucherItemIn] = Field(min_length=1, max_length=100)
    seller_id: UUID | None = None


class OrderDispatchIn(BaseModel):
    confirmed: bool
    notes: str | None = Field(default=None, max_length=1000)


class WarrantyIn(BaseModel):
    coverage_days: int = Field(gt=0, le=3650)
    starts_at: datetime | None = None
    serial_number: str | None = Field(default=None, max_length=180)
    terms: str | None = Field(default=None, max_length=4000)


class WarrantyEventIn(BaseModel):
    event_type: Literal["acionada", "em_analise", "aprovada", "recusada", "substituida", "reparada", "encerrada", "nota"]
    description: str = Field(min_length=1, max_length=4000)
    created_by: str | None = Field(default=None, max_length=180)


class CustomerReturnIn(BaseModel):
    credit_consent: str | None = Field(default=None, min_length=5, max_length=500)
    credit_request_id: UUID | None = None
    expected_refund: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    expected_charge: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    return_type: Literal["devolucao", "troca"]
    seller_id: UUID | None = None
    exchange_resolution: Literal["cash_refund", "same_product", "different_product_credit"] | None = None
    order_item_id: UUID
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    unit_price_paid: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    replacement_product_id: UUID | None = None
    supplier_id: UUID | None = None
    screen_film_returned: bool | None = None
    film_product_id: UUID | None = None
    film_charge: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    difference_payment_confirmed: bool = False
    difference_payment_method: Literal["pix", "dinheiro", "cartao"] | None = None
    # Accepted for older clients, but visual reminders are not submitted or persisted as a checklist.
    triage_checks: dict[str, bool] = Field(default_factory=dict)
    reason: str = Field(min_length=2, max_length=2000)


class CreditWithdrawalIn(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    request_id: UUID


class CustomerReturnStatusIn(BaseModel):
    status: Literal["em_analise", "aprovada", "recusada", "concluida", "cancelada"]
    resolution: str = Field(min_length=2, max_length=2000)
    created_by: str | None = Field(default=None, max_length=180)


class SupplierExchangeQueueStatusIn(BaseModel):
    status: Literal["enviada_fornecedor", "resolvida", "cancelada"]
    description: str = Field(min_length=2, max_length=2000)
    created_by: str | None = Field(default=None, max_length=180)


class CustomerReturnRefundVoucherIn(BaseModel):
    """A signed correction is allowed, but it must always be explained."""

    adjustment_amount: Decimal = Field(default=Decimal("0"), max_digits=14, decimal_places=2)
    adjustment_reason: str | None = Field(default=None, max_length=2000)


class CustomerReturnRefundVoidIn(BaseModel):
    reason: str = Field(min_length=2, max_length=2000)


class CustomerReturnRefundRedeemIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class SystemRequirementIn(BaseModel):
    text: str = Field(min_length=3, max_length=4000)


class CustomerReturnRefundSettingsIn(BaseModel):
    refund_requires_manager_approval: bool
    screen_film_charge_default: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)


class CatalogSourceSettingsIn(BaseModel):
    requested_source: Literal["sheets", "database", "both"]
    activate: bool = False


def calculate_return_difference(
    quantity: Decimal,
    paid_unit_price: Decimal,
    replacement_unit_price: Decimal = Decimal("0"),
    film_unit_price: Decimal = Decimal("0"),
) -> tuple[Decimal, Decimal]:
    """Return total film charge and net customer/store difference for the item quantity."""
    film_total = film_unit_price * quantity
    difference = (replacement_unit_price - paid_unit_price) * quantity + film_total
    return film_total, difference


def calculate_return_refund_amount(
    quantity: Decimal,
    paid_unit_price: Decimal,
    film_total: Decimal = Decimal("0"),
    adjustment_amount: Decimal = Decimal("0"),
) -> tuple[Decimal, Decimal]:
    """Return the historic cash-refund base and final amount.

    Current catalog prices must never influence this calculation. A screen-film
    charge, if any, is already part of the return record and is deducted first.
    """

    base_amount = (paid_unit_price * quantity) - film_total
    return base_amount, base_amount + adjustment_amount


def requires_screen_film(category_name: str | None, product_name: str | None) -> bool:
    category = str(category_name or "")
    name = str(product_name or "")
    if is_screen_protector(category, name):
        return False
    camera_context = re.search(r"\b(c[âa]meras?|lentes?)\b", category, re.IGNORECASE)
    if camera_context:
        return bool(re.search(r"\b(telas?|displays?|lcd)\b", category, re.IGNORECASE))
    if re.search(r"\b(telas?|front(?:al|ais)|displays?|lcd)\b", category, re.IGNORECASE):
        return True
    if re.search(r"\b(c[âa]meras?|lentes?)\b", name, re.IGNORECASE):
        return False
    return bool(re.search(r"\b(telas?|front(?:al|ais)|displays?|lcd)\b", name, re.IGNORECASE))


def is_screen_protector(category_name: str | None, product_name: str | None) -> bool:
    category = str(category_name or "")
    name = str(product_name or "")
    pattern = r"\b(pel[ií]culas?|protetor(?:a)?s?\s+de\s+tela)\b"
    if re.search(pattern, category, re.IGNORECASE):
        return True
    if re.search(r"\b(telas?|front(?:al|ais)|displays?|lcd)\b", category, re.IGNORECASE):
        return False
    return bool(re.search(pattern, name, re.IGNORECASE))


def return_cash_due(return_type: str, exchange_resolution: str | None, financial_difference: Any) -> Decimal:
    """Positive amount the store still owes in cash after film deductions."""
    if return_type != "devolucao" and exchange_resolution not in {"cash_refund", "different_product_credit"}:
        return Decimal("0")
    return max(-Decimal(str(financial_difference or 0)), Decimal("0"))


BRAZIL_TZ = ZoneInfo("America/Sao_Paulo")
ORDER_STATUSES = {"rascunho", "solicitado", "confirmado", "separando", "pronto", "entregue", "cancelado"}
ORDER_TRANSITIONS = {
    "rascunho": {"solicitado", "cancelado"},
    "solicitado": {"confirmado", "cancelado"},
    "confirmado": {"separando", "cancelado"},
    "separando": {"pronto", "cancelado"},
    "pronto": {"entregue", "cancelado"},
    "entregue": set(),
    "cancelado": set(),
}
ITEM_TRANSITIONS = {
    "solicitado": {"separando", "indisponivel", "cancelado"},
    "reservado": {"separando", "pronto", "indisponivel", "cancelado"},
    "separando": {"pronto", "indisponivel", "cancelado"},
    "pronto": {"entregue", "cancelado"},
    "entregue": set(),
    "indisponivel": set(),
    "cancelado": set(),
}


_WA4_LINK_SQL = """(COALESCE(o.metadata->>'capture_channel','')='wa4'
    OR COALESCE(o.metadata,'{}'::jsonb) ? 'paid_print_stock_applied'
    OR EXISTS (SELECT 1 FROM print_agent_queue q WHERE q.order_id=o.id AND q.message_id IS NOT NULL)
    OR EXISTS (SELECT 1 FROM customer_order_events ev
               WHERE ev.order_id=o.id AND ev.event_type='whatsapp_04_vinculado'))"""


def expire_order_reservations(limit: int = 100) -> int:
    """Release expired holds in bounded, idempotent transactions."""
    if operational_catalog.configured():
        return 0
    changed = 0
    with db() as conn:
        orders = conn.execute(
            f"""SELECT id,reservation_status,metadata FROM customer_orders o
               WHERE NOT {_WA4_LINK_SQL} AND reservation_status IN ('active','partial')
                 AND reservation_expires_at<=now()
                 AND NOT EXISTS (SELECT 1 FROM customer_order_checkouts paid WHERE paid.order_id=o.id)
               ORDER BY reservation_expires_at,id
               LIMIT %s FOR UPDATE SKIP LOCKED""",
            (max(1, min(int(limit), 1000)),),
        ).fetchall()
        for order in orders:
            # Recheck after acquiring the order lock, with a fresh statement snapshot.
            if _wa4_linked(conn, order["id"], order["metadata"] or {}):
                continue
            released = conn.execute(
                """UPDATE customer_order_stock_reservations
                   SET status='expired',released_at=now(),updated_at=now()
                   WHERE order_id=%s AND status='active'""",
                (order["id"],),
            )
            if not released.rowcount:
                continue
            conn.execute(
                """UPDATE customer_order_items SET status='solicitado',updated_at=now()
                   WHERE order_id=%s AND status='reservado'""",
                (order["id"],),
            )
            refresh_order_reservation_state(conn, order["id"])
            conn.execute(
                """INSERT INTO customer_order_events(order_id,event_type,description,metadata)
                   VALUES (%s,'reserva_expirada','Reserva liberada automaticamente após o prazo configurado',%s::jsonb)""",
                (order["id"], json.dumps({"released_items": released.rowcount})),
            )
            conn.execute(
                """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                   VALUES ('order_reservation_expired','customer_order',%s,%s::jsonb)""",
                (order["id"], json.dumps({"released_items": released.rowcount})),
            )
            changed += released.rowcount
        conn.commit()
    return changed


def refresh_order_reservation_state(conn, order_id: UUID | str) -> str:
    counts = conn.execute(
        """SELECT count(*) FILTER (WHERE status='active') AS active,
                  count(*) FILTER (WHERE status='released') AS released,
                  count(*) FILTER (WHERE status='expired') AS expired,
                  count(*) FILTER (WHERE status='consumed') AS consumed
           FROM customer_order_stock_reservations WHERE order_id=%s""",
        (str(order_id),),
    ).fetchone()
    active = int(counts["active"] or 0)
    terminal = sum(int(counts[key] or 0) for key in ("released", "expired", "consumed"))
    if active:
        state = "partial" if terminal else "active"
    elif counts["expired"] and (counts["released"] or counts["consumed"]):
        state = "partial"
    elif counts["expired"]:
        state = "expired"
    elif counts["consumed"] and counts["released"]:
        state = "partial"
    elif counts["consumed"]:
        state = "consumed"
    elif counts["released"]:
        state = "released"
    else:
        state = "none"
    conn.execute(
        "UPDATE customer_orders SET reservation_status=%s,updated_at=now() WHERE id=%s",
        (state, str(order_id)),
    )
    return state


def _active_reserved_quantity(conn, product_id: UUID | str, *, excluding_item_id: UUID | str | None = None) -> Decimal:
    row = conn.execute(
        """SELECT COALESCE(sum(r.quantity),0) AS quantity
           FROM customer_order_stock_reservations r
           LEFT JOIN customer_order_checkouts paid ON paid.order_id=r.order_id
           WHERE r.product_id=%s AND r.status='active'
             AND (r.expires_at>now() OR paid.order_id IS NOT NULL)
             AND (%s::uuid IS NULL OR r.order_item_id<>%s::uuid)""",
        (str(product_id), str(excluding_item_id) if excluding_item_id else None,
         str(excluding_item_id) if excluding_item_id else None),
    ).fetchone()
    return Decimal(str(row["quantity"] or 0))


def _available_sales_quantity(on_hand: Any, reserved: Any = 0, open_orders: Any = 0) -> Decimal | None:
    """Return counted stock left after active reservations and saved open orders."""
    if on_hand is None:
        return None
    available = (Decimal(str(on_hand or 0)) - Decimal(str(reserved or 0))
                 - Decimal(str(open_orders or 0)))
    return max(available, Decimal("0"))


def _order_stock_availability(
    conn,
    product_ids: list[str],
    *,
    lock_products: bool = False,
    excluding_order_id: UUID | str | None = None,
    excluding_reservation_item_id: UUID | str | None = None,
) -> dict[str, dict[str, Any]]:
    """Read the saleable balance, including stock already allocated to other orders."""
    normalized_ids = sorted({str(product_id) for product_id in product_ids if product_id})
    if not normalized_ids:
        return {}
    lock_clause = " FOR UPDATE" if lock_products else ""
    products = conn.execute(
        """SELECT id,name,active,stock_quantity,stock_counted_at
           FROM products WHERE id=ANY(%s::uuid[]) ORDER BY id""" + lock_clause,
        (normalized_ids,),
    ).fetchall()
    reserved_rows = conn.execute(
        """SELECT r.product_id::text AS product_id,COALESCE(sum(r.quantity),0) AS quantity
           FROM customer_order_stock_reservations r
           LEFT JOIN customer_order_checkouts paid ON paid.order_id=r.order_id
           WHERE r.product_id=ANY(%s::uuid[]) AND r.status='active'
             AND (r.expires_at>now() OR paid.order_id IS NOT NULL)
             AND (%s::uuid IS NULL OR r.order_item_id<>%s::uuid)
           GROUP BY r.product_id""",
        (normalized_ids,
         str(excluding_reservation_item_id) if excluding_reservation_item_id else None,
         str(excluding_reservation_item_id) if excluding_reservation_item_id else None),
    ).fetchall()
    open_order_rows = conn.execute(
        """SELECT i.product_id::text AS product_id,COALESCE(sum(i.quantity),0) AS quantity
           FROM customer_order_items i
           JOIN customer_orders o ON o.id=i.order_id
           WHERE i.product_id=ANY(%s::uuid[])
             AND i.status NOT IN ('entregue','cancelado','indisponivel')
             AND o.status NOT IN ('entregue','cancelado')
             AND COALESCE(o.metadata->>'reserve_stock','false')<>'true'
             AND COALESCE(o.metadata->>'paid_print_stock_applied','false')<>'true'
             AND (%s::uuid IS NULL OR o.id<>%s::uuid)
           GROUP BY i.product_id""",
        (normalized_ids, str(excluding_order_id) if excluding_order_id else None,
         str(excluding_order_id) if excluding_order_id else None),
    ).fetchall()
    reserved_by_id = {str(row["product_id"]): Decimal(str(row["quantity"] or 0))
                      for row in reserved_rows}
    open_by_id = {str(row["product_id"]): Decimal(str(row["quantity"] or 0))
                  for row in open_order_rows}
    result = {}
    for product in products:
        product_id = str(product["id"])
        reserved = reserved_by_id.get(product_id, Decimal("0"))
        open_orders = open_by_id.get(product_id, Decimal("0"))
        counted = bool(product["stock_counted_at"])
        result[product_id] = {
            "id": product_id,
            "name": product["name"],
            "active": bool(product["active"]),
            "stock_counted_at": product["stock_counted_at"],
            "stock_quantity": product["stock_quantity"],
            "stock_reserved_for_orders": reserved,
            "stock_open_orders_quantity": open_orders,
            "stock_available_for_sale": (
                _available_sales_quantity(product["stock_quantity"], reserved, open_orders)
                if counted else None
            ),
        }
    return result


def _release_order_reservations(conn, order_id: UUID | str) -> int:
    released = conn.execute(
        """UPDATE customer_order_stock_reservations
           SET status='released',released_at=now(),updated_at=now()
           WHERE order_id=%s AND status='active'""",
        (str(order_id),),
    ).rowcount
    refresh_order_reservation_state(conn, order_id)
    return released


def _allows_negative_stock(metadata, product_id, quantity, on_hand):
    approved = metadata.get("negative_stock_approval", {})
    return (isinstance(approved, dict) and on_hand <= 0 and
            Decimal(str(approved.get(str(product_id), "0"))) >= Decimal(str(quantity)))


def _apply_order_item_stock_outflow(conn, *, order_id, order_number, item_id, product_id, quantity, metadata,
                                    counter_order: bool = False):
    """Convert a new order's reservation to a physical stock outflow exactly once."""
    if not product_id or not isinstance(metadata, dict) or metadata.get("inventory_tracking_version") != 1:
        return None
    if metadata.get("paid_print_stock_applied") is True:
        return None
    product = conn.execute(
        "SELECT id,name,stock_quantity,stock_counted_at FROM products WHERE id=%s FOR UPDATE",
        (product_id,),
    ).fetchone()
    if not product:
        raise HTTPException(status_code=409, detail="Produto do pedido não existe mais; não foi feita baixa de estoque")
    counted = bool(product["stock_counted_at"])
    uncounted_counter = not counted and counter_order
    if not counted and not uncounted_counter:
        # uncounted-available-20261124: sem saldo conferido não há baixa de estoque.
        return None

    reservation = conn.execute(
        """SELECT id,status,quantity,expires_at FROM customer_order_stock_reservations
           WHERE order_item_id=%s FOR UPDATE""",
        (item_id,),
    ).fetchone()
    reserved_order = bool(metadata.get("reserve_stock"))
    if reserved_order:
        paid_order = conn.execute(
            "SELECT 1 FROM customer_order_checkouts WHERE order_id=%s", (str(order_id),)
        ).fetchone()
        if (not reservation or reservation["status"] != "active"
                or (reservation["expires_at"] <= datetime.now(timezone.utc) and not paid_order)):
            raise HTTPException(status_code=409, detail="A reserva deste item expirou ou foi liberada. Refaça a reserva antes de entregar")
        if Decimal(str(reservation["quantity"])) != Decimal(str(quantity)):
            raise HTTPException(status_code=409, detail="A quantidade reservada não corresponde ao item; revise o pedido")

    availability = _order_stock_availability(
        conn, [str(product_id)], excluding_order_id=order_id,
        excluding_reservation_item_id=item_id if reserved_order else None,
    ).get(str(product_id))
    on_hand = Decimal(str(product["stock_quantity"] or 0))
    amount = Decimal(str(quantity))
    if uncounted_counter:
        # Venda presencial de balcão sem contagem prévia: a própria entrega
        # inicia o saldo (0 → -1 etc.) e marca a contagem para as próximas saídas.
        available_for_this_sale = Decimal("0")
        deficit_approved = True
    else:
        if not availability or availability["stock_available_for_sale"] is None:
            raise HTTPException(status_code=409, detail="Não é possível finalizar: o estoque físico deste produto ainda não foi contado")
        available_for_this_sale = Decimal(str(availability["stock_available_for_sale"]))
        deficit_approved = amount > available_for_this_sale and _allows_negative_stock(
            metadata, product_id, amount, on_hand
        )
        if amount > available_for_this_sale and not deficit_approved:
            raise HTTPException(
                status_code=409,
                detail=f"Estoque disponível insuficiente para finalizar {product['name']}: disponível {available_for_this_sale}.",
            )
    new_balance = on_hand - amount
    conn.execute(
        """UPDATE products SET stock_quantity=%s,
                  stock_counted_at=COALESCE(stock_counted_at,now()),updated_at=now()
           WHERE id=%s""",
        (new_balance, product_id),
    )
    if reserved_order:
        conn.execute(
            """UPDATE customer_order_stock_reservations
               SET status='consumed',consumed_at=now(),updated_at=now()
               WHERE id=%s AND status='active'""",
            (reservation["id"],),
        )
        refresh_order_reservation_state(conn, order_id)
    conn.execute(
        """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
           VALUES ('order_stock_outflow','product',%s,%s::jsonb)""",
        (product_id, json.dumps({
            "order_id": str(order_id), "order_number": order_number,
            "order_item_id": str(item_id), "quantity": str(amount),
            "previous_quantity": str(on_hand), "new_quantity": str(new_balance),
            "reservation_consumed": reserved_order,
            "negative_stock_approved": deficit_approved,
            "uncounted_counter_outflow": uncounted_counter,
        })),
    )
    return {"product_id": str(product_id), "quantity": str(amount), "stock_quantity": str(new_balance),
            "stock_counted_at_assigned": uncounted_counter}


def _day_bound(day: date, *, next_day: bool = False) -> datetime:
    if next_day:
        day += timedelta(days=1)
    return datetime.combine(day, time.min, tzinfo=BRAZIL_TZ)


def _aware_datetime(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(BRAZIL_TZ)
    if value.tzinfo is None:
        return value.replace(tzinfo=BRAZIL_TZ)
    return value


def _normalize_panel_username(username: str) -> str:
    value = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,80}", value):
        raise HTTPException(status_code=422, detail="Use de 3 a 80 caracteres: letras sem acento, números, ponto, hífen ou sublinhado")
    return value


def _panel_permissions(conn, level_id: UUID) -> list[str]:
    rows = conn.execute(
        "SELECT permission_key FROM panel_access_permissions WHERE access_level_id=%s ORDER BY permission_key",
        (str(level_id),),
    ).fetchall()
    return [row["permission_key"] for row in rows]


def _panel_permanent_permissions(conn, user_id: UUID, level_id: UUID) -> list[str]:
    base = set(_panel_permissions(conn, level_id))
    overrides = conn.execute(
        "SELECT permission_key,enabled FROM panel_user_permissions WHERE user_id=%s",
        (str(user_id),),
    ).fetchall()
    for item in overrides:
        if item["enabled"]:
            base.add(item["permission_key"])
        else:
            base.discard(item["permission_key"])
    return sorted(base)


def _panel_effective_permissions(conn, user_id: UUID, level_id: UUID) -> list[str]:
    base = set(_panel_permanent_permissions(conn,user_id,level_id))
    temporary = conn.execute("""SELECT unnest(permissions) AS permission_key FROM panel_user_temporary_permissions
        WHERE user_id=%s AND expires_at>now()""",(str(user_id),)).fetchall()
    return sorted(base | {item['permission_key'] for item in temporary})


def _set_panel_user_permissions(conn, user_id: UUID, level_id: UUID, desired: list[str]) -> None:
    base = set(_panel_permissions(conn, level_id))
    wanted = set(desired)
    conn.execute("DELETE FROM panel_user_permissions WHERE user_id=%s", (str(user_id),))
    changes = [(str(user_id), key, key in wanted) for key in sorted(base ^ wanted)]
    if changes:
        with conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO panel_user_permissions(user_id,permission_key,enabled) VALUES (%s,%s,%s)",
                changes,
            )


def _panel_user_public(conn, user_id: UUID) -> dict[str, Any]:
    user = conn.execute(
        """SELECT u.id::text AS id,u.username,u.display_name,u.active,s.id::text AS sales_staff_id,
                  COALESCE(cp.notes,'') AS notes,cp.archived_at,cp.deleted_at,
                  l.id::text AS access_level_id,l.code AS access_level_code,l.name AS access_level_name,
                  l.login_mode,l.description AS access_level_description,
                  (l.login_mode='delegated_admin' AND EXISTS (
                    SELECT 1 FROM panel_owner_equivalences oe
                     WHERE oe.user_id=u.id AND oe.revoked_at IS NULL
                  )) AS owner_equivalent
           FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
           LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
           LEFT JOIN sales_staff s ON s.collaborator_id=u.id
           WHERE u.id=%s""",
        (str(user_id),),
    ).fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="Colaborador não encontrado")
    level_id = UUID(user["access_level_id"])
    return {**user, "permissions": _panel_effective_permissions(conn,user_id,level_id),
            "permanent_permissions": _panel_permanent_permissions(conn,user_id,level_id)}


def _panel_has(request: Request, permission: str) -> bool:
    user = getattr(request.state, "panel_user", {})
    login_mode = user.get("login_mode")
    if login_mode == "admin":
        return True
    allowed = {
        "seller": SELLER_ALLOWED_PERMISSION_KEYS,
        "mobile_stock": MOBILE_STOCK_ALLOWED_PERMISSION_KEYS,
        "combined": COMBINED_ALLOWED_PERMISSION_KEYS,
        "delegated_admin": ALL_PERMISSION_KEYS,
    }.get(login_mode, frozenset())
    if permission not in allowed:
        return False
    return permission in user.get("permissions", [])


def _panel_can_manage_products(request: Request) -> bool:
    return _panel_has(request, "inventory:products.manage")


def _panel_can_manage_stock(request: Request) -> bool:
    return _panel_has(request, "inventory:stock.manage")


@app.get("/api/auth/status")
def panel_auth_status(request: Request):
    return {
        "ready": True,
        "bootstrap_configured": False,
        "external_admin": bool(getattr(request.state, "panel_user", {}).get("external_admin")),
    }


@app.get("/api/auth/csrf")
def panel_csrf(request: Request):
    token = new_session_token()
    try:
        # For a signed-in panel account, rotate the server-side digest together
        # with the readable cookie.  For the login screen (no session yet) and
        # the separately asserted master session, a cookie alone is sufficient.
        _renew_panel_session_csrf(request, token)
    except Exception:
        logger.exception("Falha ao renovar token de segurança da sessão do painel")
        return JSONResponse({"detail": "Não foi possível renovar a sessão com segurança"}, status_code=503)
    response = JSONResponse({"status": "ok"})
    response.set_cookie(PANEL_CSRF_COOKIE, token, max_age=SESSION_TTL_SECONDS,
                        httponly=False, secure=cookie_secure(), samesite="lax", path="/")
    return response


@app.post("/api/auth/bootstrap", status_code=201)
def bootstrap_panel_admin(payload: PanelBootstrapIn):
    raise HTTPException(status_code=410, detail="A conta mestre é mantida no portal Administração; cadastre vendedores em Colaboradores.")


_PANEL_LOGIN_FAILURES: dict[str, list[float]] = {}
_PANEL_DUMMY_PASSWORD_HASH = hash_password("not a real panel password")


def _admin_confirmation_attempt_context(request: Request, username: str) -> tuple[str, list[float], float, str | None]:
    now = datetime.now(timezone.utc).timestamp()
    address = request.client.host if request.client else "unknown"
    try:
        normalized = _normalize_panel_username(username)
    except HTTPException:
        normalized = None
    key_username = normalized if normalized is not None else f"invalid:{hashlib.sha256(username.encode('utf-8')).hexdigest()}"
    attempt_key = hashlib.sha256(f"{address}|{key_username}".encode("utf-8")).hexdigest()
    recent = [stamp for stamp in _PANEL_LOGIN_FAILURES.get(attempt_key, []) if now - stamp < 900]
    if len(recent) >= 10:
        raise HTTPException(status_code=429, detail="Muitas tentativas. Aguarde 15 minutos e tente novamente.")
    return attempt_key, recent, now, normalized


def _remember_admin_confirmation_failure(attempt_key: str, recent: list[float], now: float) -> None:
    _PANEL_LOGIN_FAILURES[attempt_key] = [*recent, now]
    if len(_PANEL_LOGIN_FAILURES) > 5000:
        for key, stamps in list(_PANEL_LOGIN_FAILURES.items()):
            if not any(now - stamp < 900 for stamp in stamps):
                _PANEL_LOGIN_FAILURES.pop(key, None)
        while len(_PANEL_LOGIN_FAILURES) > 5000:
            _PANEL_LOGIN_FAILURES.pop(next(iter(_PANEL_LOGIN_FAILURES)))


def _verify_admin_confirmation_credentials(conn, request: Request, username: str, password: str) -> dict[str, str]:
    attempt_key, recent, now, normalized = _admin_confirmation_attempt_context(request, username)
    admin = None
    if normalized is not None:
        admin = conn.execute(
            """SELECT u.id::text AS id,u.password_hash,u.active,l.login_mode,l.active AS level_active,
                      EXISTS(SELECT 1 FROM panel_collaborator_profiles cp
                             WHERE cp.user_id=u.id AND (cp.archived_at IS NOT NULL OR cp.deleted_at IS NOT NULL)) AS archived
                 FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
                WHERE lower(btrim(u.username))=%s
                FOR SHARE OF u,l""",
            (normalized,),
        ).fetchone()
    password_ok = verify_password(password, admin["password_hash"] if admin else _PANEL_DUMMY_PASSWORD_HASH, min_length=8)
    valid = bool(admin and admin["active"] and admin["level_active"] and not admin["archived"]
                 and admin["login_mode"] == "admin" and password_ok)
    if not valid:
        _remember_admin_confirmation_failure(attempt_key, recent, now)
        raise HTTPException(status_code=401, detail="Credenciais administrativas inválidas.")
    _PANEL_LOGIN_FAILURES.pop(attempt_key, None)
    return {"id": str(admin["id"])}


@app.post("/api/auth/login")
def panel_login(payload: PanelLoginIn, request: Request):
    now = datetime.now(timezone.utc).timestamp()
    address = request.client.host if request.client else "unknown"
    username = _normalize_panel_username(payload.username)
    attempt_key = hashlib.sha256(f"{address}|{username}".encode("utf-8")).hexdigest()
    recent = [stamp for stamp in _PANEL_LOGIN_FAILURES.get(attempt_key, []) if now - stamp < 900]
    if len(recent) >= 10:
        raise HTTPException(status_code=429, detail="Muitas tentativas. Aguarde 15 minutos e tente novamente.")
    with db() as conn:
        user = conn.execute(
            """SELECT u.id,u.password_hash,u.active,l.login_mode,l.active AS level_active,cp.archived_at,cp.deleted_at
               FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
               LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
               WHERE lower(btrim(u.username))=%s""",
            (username,),
        ).fetchone()
        password_ok = verify_password(payload.password, user["password_hash"] if user else _PANEL_DUMMY_PASSWORD_HASH, min_length=8)
        mode_matches = bool(user and (
            user["login_mode"] == payload.login_mode
            or (user["login_mode"] == "combined" and payload.login_mode in {"seller", "mobile_stock"})
        ))
        valid = bool(user and user["active"] and user["level_active"] and not user["archived_at"] and not user["deleted_at"] and mode_matches and password_ok)
        if not valid:
            _PANEL_LOGIN_FAILURES[attempt_key] = [*recent, now]
            if len(_PANEL_LOGIN_FAILURES) > 5000:
                for key, stamps in list(_PANEL_LOGIN_FAILURES.items()):
                    if not any(now - stamp < 900 for stamp in stamps):
                        _PANEL_LOGIN_FAILURES.pop(key, None)
                while len(_PANEL_LOGIN_FAILURES) > 5000:
                    _PANEL_LOGIN_FAILURES.pop(next(iter(_PANEL_LOGIN_FAILURES)))
            raise HTTPException(status_code=401, detail="Usuário, senha ou tipo de acesso inválido")
        _PANEL_LOGIN_FAILURES.pop(attempt_key, None)
        session_token, csrf_token = _issue_panel_session(conn, user["id"])
        public_user = _panel_user_public(conn, user["id"])
        if public_user.get("owner_equivalent"):
            public_user["login_mode"] = "admin"
    response = JSONResponse({"user": public_user})
    _set_panel_cookies(response, session_token, csrf_token)
    return response


@app.get("/api/auth/session")
def panel_session(request: Request):
    session = request.state.panel_user
    return {"user": {key: value for key, value in session.items() if key not in {"csrf_digest", "session_id"}}}


@app.post("/api/auth/logout")
def panel_logout(request: Request):
    if getattr(request.state, "panel_user", {}).get("external_admin"):
        raise HTTPException(status_code=409, detail="Use Sair na Administração para encerrar a sessão mestre.")
    token = request.cookies.get(PANEL_SESSION_COOKIE)
    if token:
        with db() as conn:
            conn.execute("UPDATE panel_sessions SET revoked_at=now() WHERE token_digest=%s AND revoked_at IS NULL", (token_digest(token),))
    response = JSONResponse({"status": "logged_out"})
    response.delete_cookie(PANEL_SESSION_COOKIE, path="/", secure=cookie_secure(), httponly=True, samesite="lax")
    response.delete_cookie(PANEL_CSRF_COOKIE, path="/", secure=cookie_secure(), httponly=False, samesite="lax")
    return response


def _validated_level_permissions(login_mode: str, permissions: list[str]) -> list[str]:
    try:
        return validate_level_permissions(login_mode, permissions)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _check_delegated_grant(request: Request, login_mode: str, permissions: list[str]) -> None:
    caller = request.state.panel_user
    if caller.get("login_mode") == "admin":
        return
    if not set(permissions).issubset(set(caller.get("permanent_permissions",caller.get("permissions", [])))):
        raise HTTPException(status_code=403, detail="Não é permitido conceder permissões acima das suas")


def _validated_user_grant(request: Request, mode: str, permissions: list[str]) -> list[str]:
    if mode == "admin":
        raise HTTPException(status_code=403, detail="A conta mestre não pode ser editada nesta tela")
    validated = _validated_level_permissions(mode, permissions)
    _check_delegated_grant(request, mode, validated)
    return validated


@app.get("/api/admin/levels")
def list_panel_access_levels():
    with db() as conn:
        levels = conn.execute(
            """SELECT l.id::text AS id,l.code,l.name,l.login_mode,l.description,l.is_system,l.active,
                      COALESCE(array_agg(p.permission_key) FILTER (WHERE p.permission_key IS NOT NULL),ARRAY[]::text[]) AS permissions,
                      (SELECT count(*)::int FROM panel_users u WHERE u.access_level_id=l.id AND u.active=TRUE) AS assigned_users
               FROM panel_access_levels l LEFT JOIN panel_access_permissions p ON p.access_level_id=l.id
               GROUP BY l.id ORDER BY CASE l.login_mode WHEN 'admin' THEN 0 ELSE 1 END,l.name"""
        ).fetchall()
    return levels


@app.post("/api/admin/levels", status_code=201)
def create_panel_access_level(payload: PanelAccessLevelIn, request: Request):
    if payload.login_mode not in {"seller", "mobile_stock", "combined", "delegated_admin"}:
        raise HTTPException(status_code=422, detail="A conta mestre Administrativa é mantida no portal existente.")
    permissions = _validated_level_permissions(payload.login_mode, payload.permissions)
    _check_delegated_grant(request, payload.login_mode, permissions)
    code = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", payload.name.casefold()).encode("ascii", "ignore").decode("ascii")).strip("-")
    if not code:
        raise HTTPException(status_code=422, detail="Informe um nome válido para o nível")
    with db() as conn:
        try:
            level = conn.execute(
                """INSERT INTO panel_access_levels(code,name,login_mode,description,is_system)
                   VALUES (%s,%s,%s,%s,FALSE) RETURNING id::text AS id,code,name,login_mode,description,is_system,active""",
                (code, " ".join(payload.name.split()), payload.login_mode, payload.description),
            ).fetchone()
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Já existe um nível com esse nome") from exc
        with conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO panel_access_permissions(access_level_id,permission_key) VALUES (%s,%s)",
                [(level["id"], permission) for permission in permissions],
            )
    return {**level, "permissions": permissions, "assigned_users": 0}


@app.put("/api/admin/levels/{level_id}")
def update_panel_access_level(level_id: UUID, payload: PanelAccessLevelIn, request: Request):
    if payload.login_mode not in {"seller", "mobile_stock", "combined", "delegated_admin"}:
        raise HTTPException(status_code=422, detail="A conta mestre Administrativa é mantida no portal existente.")
    permissions = _validated_level_permissions(payload.login_mode, payload.permissions)
    _check_delegated_grant(request, payload.login_mode, permissions)
    with db() as conn:
        current = conn.execute("SELECT code,is_system,login_mode FROM panel_access_levels WHERE id=%s FOR UPDATE", (str(level_id),)).fetchone()
        if not current:
            raise HTTPException(status_code=404, detail="Nível de acesso não encontrado")
        _check_delegated_grant(request, current["login_mode"], _panel_permissions(conn, level_id))
        if current["is_system"] and payload.login_mode != current["login_mode"]:
            raise HTTPException(status_code=409, detail="O tipo dos níveis padrão não pode ser alterado")
        if current["login_mode"] == "admin" and payload.login_mode != "admin":
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('atual-pecas-panel-last-admin',0))")
            remaining_admins = conn.execute(
                """SELECT count(*)::int AS count FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
                   WHERE u.active=TRUE AND l.active=TRUE AND l.login_mode='admin' AND l.id<>%s""",
                (str(level_id),),
            ).fetchone()["count"]
            if remaining_admins == 0:
                raise HTTPException(status_code=409, detail="Não é permitido remover o último nível Administrativo ativo")
        previous_permissions = _panel_permissions(conn, level_id)
        revoke_sessions = current["login_mode"] != payload.login_mode or previous_permissions != permissions
        conn.execute(
            "UPDATE panel_access_levels SET name=%s,login_mode=%s,description=%s,updated_at=now() WHERE id=%s",
            (" ".join(payload.name.split()), payload.login_mode, payload.description, str(level_id)),
        )
        conn.execute("DELETE FROM panel_access_permissions WHERE access_level_id=%s", (str(level_id),))
        with conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO panel_access_permissions(access_level_id,permission_key) VALUES (%s,%s)",
                [(str(level_id), permission) for permission in permissions],
            )
        if revoke_sessions:
            conn.execute("UPDATE panel_sessions SET revoked_at=now() WHERE user_id IN (SELECT id FROM panel_users WHERE access_level_id=%s) AND revoked_at IS NULL", (str(level_id),))
        return _panel_user_level(conn, level_id)


def _panel_user_level(conn, level_id: UUID) -> dict[str, Any]:
    level = conn.execute(
        """SELECT id::text AS id,code,name,login_mode,description,is_system,active FROM panel_access_levels WHERE id=%s""",
        (str(level_id),),
    ).fetchone()
    return {**level, "permissions": _panel_permissions(conn, level_id)}


@app.get("/api/admin/users")
def list_panel_users():
    with db() as conn:
        users = conn.execute(
            """SELECT u.id::text AS id,u.username,u.display_name,u.active,u.created_at,
                      (SELECT max(ps.last_seen_at) FROM panel_sessions ps WHERE ps.user_id=u.id) AS last_access_at,
                      s.id::text AS sales_staff_id,
                      COALESCE(cp.notes,'') AS notes,cp.archived_at,cp.deleted_at,
                      l.id::text AS access_level_id,l.name AS access_level_name,l.login_mode,
                      (l.login_mode='delegated_admin' AND EXISTS (
                        SELECT 1 FROM panel_owner_equivalences oe
                         WHERE oe.user_id=u.id AND oe.revoked_at IS NULL
                      )) AS owner_equivalent
               FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
               LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
               LEFT JOIN sales_staff s ON s.collaborator_id=u.id
               ORDER BY lower(u.display_name),u.id"""
        ).fetchall()
        return [{**user, "permissions": _panel_effective_permissions(conn, UUID(user["id"]), UUID(user["access_level_id"])),
                 "permanent_permissions": _panel_permanent_permissions(conn, UUID(user["id"]), UUID(user["access_level_id"]))}
                for user in users]


class PanelQuickRoleIn(BaseModel):
    role: Literal["sales", "stock"]
    enabled: bool


@app.patch("/api/admin/users/{user_id}/quick-role")
def set_panel_user_quick_role(user_id: UUID, payload: PanelQuickRoleIn, request: Request):
    caller = request.state.panel_user
    if str(caller.get("user_id") or "") == str(user_id):
        raise HTTPException(status_code=409, detail="Use outra conta para alterar seu próprio acesso")
    with db() as conn:
        user = conn.execute("""SELECT u.id,u.active,u.access_level_id,l.login_mode,cp.archived_at,cp.deleted_at,
            EXISTS(SELECT 1 FROM panel_owner_equivalences oe WHERE oe.user_id=u.id AND oe.revoked_at IS NULL) AS owner_equivalent
            FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
            LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
            WHERE u.id=%s FOR UPDATE OF u""", (str(user_id),)).fetchone()
        if not user:
            raise HTTPException(status_code=404, detail="Colaborador não encontrado")
        if not user["active"] or user["archived_at"] or user["deleted_at"] or user["login_mode"] == "admin" or user["owner_equivalent"]:
            raise HTTPException(status_code=409, detail="Conta protegida ou inativa; use a gestão detalhada")
        current_effective = _panel_effective_permissions(conn, user_id, user["access_level_id"])
        _validated_user_grant(request, user["login_mode"], current_effective)
        current = set(_panel_permanent_permissions(conn, user_id, user["access_level_id"]))
        desired = set(current)
        stock_permissions = {"inventory:products.view", "inventory:stock.manage", "inventory:catalog.view", "inventory:inventory.manage", "inventory:shopping.view"}
        if payload.role == "sales":
            if payload.enabled: desired.add("orders:create")
            else: desired.discard("orders:create")
        else:
            if payload.enabled: desired.update(stock_permissions)
            else: desired.difference_update(MOBILE_STOCK_ALLOWED_PERMISSION_KEYS)
        mode = user["login_mode"]
        level_id = user["access_level_id"]
        if payload.enabled and ((mode == "seller" and payload.role == "stock") or (mode == "mobile_stock" and payload.role == "sales")):
            level = conn.execute("SELECT id FROM panel_access_levels WHERE login_mode='combined' AND active=TRUE AND is_system=TRUE ORDER BY id LIMIT 1").fetchone()
            if not level: raise HTTPException(status_code=409, detail="Nível multifunção indisponível")
            mode, level_id = "combined", level["id"]
        desired = _validated_user_grant(request, mode, sorted(desired))
        if set(desired) == current and str(level_id) == str(user["access_level_id"]):
            return _panel_user_public(conn, user_id)
        conn.execute("UPDATE panel_users SET access_level_id=%s,updated_at=now() WHERE id=%s", (str(level_id),str(user_id)))
        _set_panel_user_permissions(conn, user_id, level_id, desired)
        conn.execute("UPDATE panel_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL", (str(user_id),))
        conn.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                       VALUES ('panel_user_quick_role_changed','panel_user',%s,%s::jsonb)""",
                     (str(user_id),json.dumps({"role":payload.role,"enabled":payload.enabled,"actor":str(caller.get("username") or "administracao")[:160]})))
        return _panel_user_public(conn, user_id)


@app.post("/api/admin/users", status_code=201)
def create_panel_user(payload: PanelUserIn, request: Request):
    username = _normalize_panel_username(payload.username)
    try:
        password_hash = hash_password(payload.password, min_length=8)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with db() as conn:
        level = conn.execute("SELECT id,login_mode FROM panel_access_levels WHERE id=%s AND active=TRUE", (str(payload.access_level_id),)).fetchone()
        if not level:
            raise HTTPException(status_code=422, detail="Selecione um nível de acesso ativo")
        if level["login_mode"] not in {"seller", "mobile_stock", "combined", "delegated_admin"}:
            raise HTTPException(status_code=422, detail="Selecione um nível configurável.")
        desired = _validated_user_grant(request, level["login_mode"],
            payload.permissions if payload.permissions is not None else _panel_permissions(conn, payload.access_level_id))
        try:
            user = conn.execute(
                """INSERT INTO panel_users(username,display_name,password_hash,access_level_id,active)
                   VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                (username, " ".join(payload.display_name.split()), password_hash, str(payload.access_level_id), payload.active),
            ).fetchone()
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Este nome de usuário já está cadastrado") from exc
        _set_panel_user_permissions(conn, user["id"], payload.access_level_id, desired)
        conn.execute("INSERT INTO sales_staff(display_name,collaborator_id) VALUES (%s,%s) ON CONFLICT(collaborator_id) DO NOTHING",
                     (" ".join(payload.display_name.split()),str(user["id"])))
        if payload.notes:
            conn.execute("INSERT INTO panel_collaborator_profiles(user_id,notes) VALUES (%s,%s)", (str(user["id"]),payload.notes.strip()))
        return _panel_user_public(conn, user["id"])


@app.put("/api/admin/users/{user_id}/owner-equivalence")
def set_panel_owner_equivalence(user_id: UUID, payload: PanelOwnerEquivalenceIn, request: Request):
    actor = request.state.panel_user
    if actor.get("login_mode") != "admin":
        raise HTTPException(status_code=403, detail="Somente quem possui acesso equivalente à titular pode concedê-lo.")
    with db() as conn:
        target = conn.execute(
            """SELECT u.id,u.active,l.login_mode,l.active AS level_active,cp.archived_at,cp.deleted_at
                 FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
                 LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
                WHERE u.id=%s FOR UPDATE OF u""", (str(user_id),)
        ).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Colaborador não encontrado")
        if payload.enabled and (not target['active'] or not target['level_active'] or
                                target['login_mode'] != 'delegated_admin' or target['archived_at'] or target['deleted_at']):
            raise HTTPException(status_code=409, detail="A conta deve estar ativa como administradora delegada.")
        actor_name = str(actor.get('username') or 'administracao')[:160]
        if payload.enabled:
            conn.execute("""INSERT INTO panel_owner_equivalences(user_id,granted_by)
                 VALUES (%s,%s) ON CONFLICT(user_id) DO UPDATE SET granted_at=now(),
                 granted_by=EXCLUDED.granted_by,revoked_at=NULL,revoked_by=NULL""",
                 (str(user_id), actor_name))
        else:
            conn.execute("""UPDATE panel_owner_equivalences SET revoked_at=now(),revoked_by=%s
                              WHERE user_id=%s AND revoked_at IS NULL""", (actor_name,str(user_id)))
        conn.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
             VALUES ('panel_owner_equivalence_changed','panel_user',%s,%s::jsonb)""",
             (str(user_id), json.dumps({'enabled': payload.enabled, 'actor': actor_name})))
        conn.commit()
    return {'user_id': str(user_id), 'owner_equivalent': payload.enabled}


@app.put("/api/admin/users/{user_id}/password")
def update_panel_user_password(user_id: UUID, payload: PanelUserPasswordIn, request: Request):
    """Atualiza somente a senha, sem regravar permissões ou dados do colaborador."""
    with db() as conn:
        user = conn.execute(
            """SELECT u.id,u.access_level_id,l.login_mode,cp.deleted_at,cp.archived_at FROM panel_users u
               JOIN panel_access_levels l ON l.id=u.access_level_id LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
               WHERE u.id=%s FOR UPDATE OF u""", (str(user_id),),
        ).fetchone()
        if not user:
            raise HTTPException(status_code=404, detail="Colaborador não encontrado")
        if user['login_mode'] == 'admin':
            raise HTTPException(status_code=403, detail="A conta mestre não pode ser editada nesta tela")
        if user['deleted_at'] or user['archived_at']:
            raise HTTPException(status_code=409, detail="Restaure o colaborador antes de alterar a senha")
        _check_delegated_grant(request, user['login_mode'], _panel_effective_permissions(conn, user_id, user['access_level_id']))
        password_hash = hash_password(payload.password, min_length=8)
        conn.execute("UPDATE panel_users SET password_hash=%s,updated_at=now() WHERE id=%s", (password_hash, str(user_id)))
        conn.execute("UPDATE panel_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL", (str(user_id),))
    return {'status': 'updated'}


@app.put("/api/admin/users/{user_id}")
def update_panel_user(user_id: UUID, payload: PanelUserUpdateIn, request: Request):
    with db() as conn:
        current = conn.execute(
            """SELECT u.id,u.active,u.access_level_id,l.login_mode,cp.archived_at,cp.deleted_at FROM panel_users u
               JOIN panel_access_levels l ON l.id=u.access_level_id LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
               WHERE u.id=%s FOR UPDATE OF u""",
            (str(user_id),),
        ).fetchone()
        target_level = conn.execute("SELECT id,login_mode FROM panel_access_levels WHERE id=%s AND active=TRUE", (str(payload.access_level_id),)).fetchone()
        if not current or not target_level:
            raise HTTPException(status_code=404, detail="Colaborador ou nível de acesso não encontrado")
        if current["deleted_at"]:
            raise HTTPException(status_code=409, detail="Restaure o colaborador antes de editar")
        if current["archived_at"] and payload.active:
            raise HTTPException(status_code=409, detail="Restaure o colaborador antes de ativá-lo")
        if target_level["login_mode"] not in {"seller", "mobile_stock", "combined", "delegated_admin"}:
            raise HTTPException(status_code=422, detail="Selecione um nível configurável.")
        old_grants = _panel_effective_permissions(conn, user_id, current["access_level_id"])
        old_permanent = _panel_permanent_permissions(conn,user_id,current["access_level_id"])
        _validated_user_grant(request, current["login_mode"], old_grants)
        desired = _validated_user_grant(request, target_level["login_mode"],
            payload.permissions if payload.permissions is not None else
            (old_permanent if current["access_level_id"] == payload.access_level_id else _panel_permissions(conn, payload.access_level_id)))
        remains_admin = current["login_mode"] == "admin" and current["active"] and payload.active and target_level["login_mode"] == "admin"
        if current["login_mode"] == "admin" and not remains_admin:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('atual-pecas-panel-last-admin',0))")
            count = conn.execute(
                """SELECT count(*)::int AS count FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
                   WHERE u.active=TRUE AND l.login_mode='admin'"""
            ).fetchone()["count"]
            if count <= 1:
                raise HTTPException(status_code=409, detail="Não é permitido remover ou rebaixar o último acesso Administrativo")
        password_hash = None
        if payload.password:
            try:
                password_hash = hash_password(payload.password, min_length=8)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        conn.execute(
            """UPDATE panel_users SET display_name=%s,access_level_id=%s,active=%s,
                      password_hash=COALESCE(%s,password_hash),updated_at=now() WHERE id=%s""",
            (" ".join(payload.display_name.split()), str(payload.access_level_id), payload.active, password_hash, str(user_id)),
        )
        conn.execute("UPDATE sales_staff SET display_name=%s,updated_at=now() WHERE collaborator_id=%s",
                     (" ".join(payload.display_name.split()),str(user_id)))
        _set_panel_user_permissions(conn, user_id, payload.access_level_id, desired)
        if payload.notes is not None:
            conn.execute("""INSERT INTO panel_collaborator_profiles(user_id,notes) VALUES (%s,%s)
                         ON CONFLICT (user_id) DO UPDATE SET notes=EXCLUDED.notes,updated_at=now()""",
                         (str(user_id),payload.notes.strip()))
        security_changed = (current["active"] != payload.active
                            or str(current["access_level_id"]) != str(payload.access_level_id)
                            or password_hash is not None or old_permanent != desired)
        if security_changed:
            conn.execute("UPDATE panel_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL", (str(user_id),))
        return _panel_user_public(conn, user_id)


@app.patch("/api/admin/users/{user_id}/active")
def set_panel_user_active(user_id: UUID, payload: PanelUserActiveIn, request: Request):
    """Change only account status, preserving any concurrent permission edits."""
    caller = request.state.panel_user
    if caller.get("user_id") and str(caller["user_id"]) == str(user_id):
        raise HTTPException(status_code=409, detail="Não é permitido alterar a própria conta por este atalho")
    with db() as conn:
        current = conn.execute(
            """SELECT u.id,u.active,u.access_level_id,l.login_mode,l.active AS level_active,cp.archived_at,cp.deleted_at
               FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
               LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
               WHERE u.id=%s FOR UPDATE OF u""", (str(user_id),),
        ).fetchone()
        if not current:
            raise HTTPException(status_code=404, detail="Colaborador não encontrado")
        if current["login_mode"] == "admin":
            raise HTTPException(status_code=403, detail="A conta mestre é protegida")
        _check_delegated_grant(request, current["login_mode"], _panel_effective_permissions(conn, user_id, current["access_level_id"]))
        if payload.active and not current["level_active"]:
            raise HTTPException(status_code=409, detail="O nível de acesso deste colaborador está desativado")
        if payload.active and (current["archived_at"] or current["deleted_at"]):
            raise HTTPException(status_code=409, detail="Restaure o colaborador antes de ativá-lo")
        if current["active"] != payload.active:
            conn.execute("UPDATE panel_users SET active=%s,updated_at=now() WHERE id=%s", (payload.active,str(user_id)))
            if not payload.active:
                conn.execute("UPDATE panel_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL", (str(user_id),))
        return _panel_user_public(conn, user_id)


@app.patch("/api/admin/users/{user_id}/lifecycle")
def manage_panel_user_lifecycle(user_id: UUID, payload: PanelUserLifecycleIn, request: Request):
    """Archive or remove from the list reversibly, preserving history and identity."""
    caller = request.state.panel_user
    if caller.get("user_id") and str(caller["user_id"]) == str(user_id):
        raise HTTPException(status_code=409, detail="Não é permitido alterar a própria conta por este atalho")
    with db() as conn:
        current = conn.execute(
            """SELECT u.id,u.access_level_id,l.login_mode,cp.archived_at,cp.deleted_at
               FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
               LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
               WHERE u.id=%s FOR UPDATE OF u""", (str(user_id),),
        ).fetchone()
        if not current:
            raise HTTPException(status_code=404, detail="Colaborador não encontrado")
        if current["login_mode"] == "admin":
            raise HTTPException(status_code=403, detail="A conta mestre é protegida")
        _check_delegated_grant(request,current["login_mode"],_panel_effective_permissions(conn,user_id,current["access_level_id"]))
        if payload.action == 'archive' and current["deleted_at"]:
            raise HTTPException(status_code=409, detail="Restaure o colaborador excluído antes de arquivá-lo")
        if payload.action == 'restore' and not (current["archived_at"] or current["deleted_at"]):
            raise HTTPException(status_code=409, detail="O colaborador não está arquivado ou excluído")
        conn.execute("UPDATE panel_users SET active=FALSE,updated_at=now() WHERE id=%s", (str(user_id),))
        conn.execute("""INSERT INTO panel_collaborator_profiles(user_id,archived_at,deleted_at)
                     VALUES (%s,CASE WHEN %s='archive' THEN now() END,CASE WHEN %s='delete' THEN now() END)
                     ON CONFLICT (user_id) DO UPDATE SET archived_at=EXCLUDED.archived_at,
                       deleted_at=EXCLUDED.deleted_at,updated_at=now()""",
                     (str(user_id),payload.action,payload.action))
        conn.execute("UPDATE panel_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL", (str(user_id),))
        return _panel_user_public(conn,user_id)


def _panel_temporary_target(conn, user_id: UUID, request: Request):
    caller = request.state.panel_user
    if caller.get('user_id') and str(caller['user_id']) == str(user_id):
        raise HTTPException(status_code=409,detail='Não é permitido alterar as próprias permissões')
    target = conn.execute("""SELECT u.id,u.access_level_id,l.login_mode,cp.archived_at,cp.deleted_at
        FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
        LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
        WHERE u.id=%s FOR UPDATE OF u""",(str(user_id),)).fetchone()
    if not target:
        raise HTTPException(status_code=404,detail='Colaborador não encontrado')
    if target['login_mode']=='admin':
        raise HTTPException(status_code=403,detail='A conta mestre é protegida')
    if target['deleted_at'] or target['archived_at']:
        raise HTTPException(status_code=409,detail='Restaure o colaborador para gerenciar permissões')
    _check_delegated_grant(request,target['login_mode'],_panel_effective_permissions(conn,user_id,target['access_level_id']))
    return target


@app.get('/api/admin/users/{user_id}/temporary-permissions')
def list_temporary_permissions(user_id: UUID, request: Request):
    with db() as conn:
        _panel_temporary_target(conn,user_id,request)
        return conn.execute("""SELECT id::text AS id,permissions,expires_at,granted_at
            FROM panel_user_temporary_permissions WHERE user_id=%s AND expires_at>now()
            ORDER BY expires_at,id""",(str(user_id),)).fetchall()


@app.post('/api/admin/users/{user_id}/temporary-permissions',status_code=201)
def grant_temporary_permissions(user_id: UUID,payload: PanelUserTemporaryPermissionsIn,request: Request):
    expires = payload.expires_at if payload.expires_at.tzinfo else payload.expires_at.replace(tzinfo=BRAZIL_TZ)
    now = datetime.now(timezone.utc)
    if expires <= now or expires > now+timedelta(days=366):
        raise HTTPException(status_code=422,detail='Escolha uma validade futura de até 366 dias')
    with db() as conn:
        target = _panel_temporary_target(conn,user_id,request)
        permissions = _validated_user_grant(request,target['login_mode'],payload.permissions)
        permanent = set(_panel_permanent_permissions(conn,user_id,target['access_level_id']))
        if set(payload.permissions).issubset(permanent):
            raise HTTPException(status_code=409,detail='As permissões selecionadas já são permanentes')
        caller = request.state.panel_user
        grantor = str(caller['user_id']) if caller.get('user_id') else None
        result = conn.execute("""INSERT INTO panel_user_temporary_permissions(user_id,permissions,expires_at,granted_by)
            VALUES (%s,%s,%s,%s) RETURNING id::text AS id,permissions,expires_at,granted_at""",
            (str(user_id),permissions,expires,grantor)).fetchone()
        conn.execute('UPDATE panel_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL',(str(user_id),))
        return result


@app.delete('/api/admin/users/{user_id}/temporary-permissions/{grant_id}')
def revoke_temporary_permissions(user_id: UUID,grant_id: UUID,request: Request):
    with db() as conn:
        _panel_temporary_target(conn,user_id,request)
        row = conn.execute("DELETE FROM panel_user_temporary_permissions WHERE id=%s AND user_id=%s RETURNING id",
                           (str(grant_id),str(user_id))).fetchone()
        if not row:
            raise HTTPException(status_code=404,detail='Permissão temporária não encontrada')
        conn.execute('UPDATE panel_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL',(str(user_id),))
        return {'revoked':True}


def _active_sales_staff(conn, seller_id: UUID):
    return conn.execute("""SELECT s.id,s.display_name FROM sales_staff s
        LEFT JOIN panel_users u ON u.id=s.collaborator_id
        LEFT JOIN panel_access_levels l ON l.id=u.access_level_id
        LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
        WHERE s.id=%s AND s.active AND (s.collaborator_id IS NULL OR
            (u.active AND l.active AND cp.archived_at IS NULL AND cp.deleted_at IS NULL))
        FOR SHARE OF s""",(str(seller_id),)).fetchone()


@app.get('/api/sales-staff')
def list_sales_staff():
    with db() as conn:
        return conn.execute("""SELECT s.id::text AS id,s.display_name,s.collaborator_id::text AS collaborator_id
            FROM sales_staff s LEFT JOIN panel_users u ON u.id=s.collaborator_id
            LEFT JOIN panel_access_levels l ON l.id=u.access_level_id
            LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
            WHERE s.active AND (s.collaborator_id IS NULL OR
                (u.active AND l.active AND cp.archived_at IS NULL AND cp.deleted_at IS NULL))
            ORDER BY lower(s.display_name),s.id""").fetchall()


@app.post('/api/sales-staff',status_code=201)
def create_quick_sales_staff(payload: SalesStaffIn):
    name = ' '.join(payload.display_name.split())
    if len(name)<2:
        raise HTTPException(status_code=422,detail='Informe o nome do vendedor')
    with db() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('sales-staff:'+name.casefold(),))
        if conn.execute('SELECT 1 FROM sales_staff WHERE lower(btrim(display_name))=lower(%s) AND active LIMIT 1',(name,)).fetchone():
            raise HTTPException(status_code=409,detail='Já existe um vendedor com esse nome; selecione-o ou informe o nome completo')
        return conn.execute("""INSERT INTO sales_staff(display_name) VALUES (%s)
            RETURNING id::text AS id,display_name,collaborator_id::text AS collaborator_id""",(name,)).fetchone()


@app.get('/api/admin/sales-staff')
def list_quick_sales_staff():
    with db() as conn:
        return conn.execute("""SELECT id::text AS id,display_name,active FROM sales_staff
            WHERE collaborator_id IS NULL ORDER BY lower(display_name),id""").fetchall()


@app.put('/api/admin/sales-staff/{staff_id}')
def update_quick_sales_staff(staff_id: UUID,payload: SalesStaffUpdateIn):
    name = ' '.join(payload.display_name.split())
    if len(name)<2:
        raise HTTPException(status_code=422,detail='Informe o nome do vendedor')
    with db() as conn:
        row = conn.execute("""UPDATE sales_staff SET display_name=%s,active=%s,updated_at=now()
            WHERE id=%s AND collaborator_id IS NULL RETURNING id::text AS id,display_name,active""",
            (name,payload.active,str(staff_id))).fetchone()
        if not row:
            raise HTTPException(status_code=404,detail='Cadastro rápido não encontrado')
        return row


@app.post('/api/sales-quotes',status_code=201)
def create_sales_quote(payload: SalesQuoteIn,request: Request):
    request_hash=hashlib.sha256(payload.model_dump_json().encode('utf-8')).hexdigest()
    with db() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('quote:'+str(payload.request_idempotency_key),))
        previous = conn.execute("SELECT * FROM sales_quotes WHERE request_idempotency_key=%s",(str(payload.request_idempotency_key),)).fetchone()
        if previous:
            if previous['request_hash'] != request_hash:
                raise HTTPException(status_code=409,detail='O identificador do orçamento já foi usado com outros dados')
            return previous
        customer = conn.execute("SELECT id,name,phone FROM contacts WHERE id=%s AND contact_type='cliente' AND active=TRUE",
                                (str(payload.customer_id),)).fetchone()
        if not customer:
            raise HTTPException(status_code=422,detail='Selecione um cliente ativo')
        seller = _active_sales_staff(conn,payload.seller_id)
        if not seller:
            raise HTTPException(status_code=422,detail='Selecione um vendedor ativo')
        items=[]
        for item in payload.items:
            if item.product_id:
                product=conn.execute('SELECT name FROM products WHERE id=%s AND active=TRUE',(str(item.product_id),)).fetchone()
                if not product:
                    raise HTTPException(status_code=422,detail='Um produto do orçamento não está ativo')
                name=product['name']
            else:
                name=' '.join((item.product_name or '').split())
                if not name:
                    raise HTTPException(status_code=422,detail='Informe a descrição do item manual')
            items.append({'product_id':str(item.product_id) if item.product_id else None,'product_name_snapshot':name,
                'sku_snapshot':item.sku,'quantity':str(item.quantity),'unit_snapshot':item.unit,
                'unit_price_snapshot':str(item.unit_price) if item.unit_price is not None else None})
        actor=str(request.state.panel_user.get('display_name') or request.state.panel_user.get('username') or 'Operador')[:180]
        return conn.execute("""INSERT INTO sales_quotes(request_idempotency_key,request_hash,customer_id,customer_name_snapshot,
            customer_phone_snapshot,seller_id,seller_name_snapshot,items,notes,created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *""",
            (str(payload.request_idempotency_key),request_hash,str(customer['id']),customer['name'],customer['phone'],str(seller['id']),
             seller['display_name'],json.dumps(items,ensure_ascii=False),payload.notes,actor)).fetchone()


@app.get("/healthz")
def healthz():
    with db() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok", "service": APP_NAME}


@app.get("/health")
def panel_health():
    return healthz()


@app.get("/api/runtime")
def runtime_config():
    operational = operational_catalog.configured()
    reachable, schema_ready, writable = operational_catalog.write_access_state() if operational else (False, False, False)
    with db() as conn:
        panel_catalog_source = _panel_catalog_source(conn)
    return {
        "catalog_backend": "operational" if operational else "panel",
        "panel_catalog_source": panel_catalog_source,
        "operational_catalog_connected": reachable,
        "operational_catalog_schema_ready": schema_ready,
        "catalog_writes_enabled": operational and writable,
        "sheets_sync_owner": "existing_operational_sync" if operational else "reference_only",
        "sheets_are_read_only_sources": True,
        "bot_catalog_view": "catalog.v_bot_products" if operational else "panel:/api/bot/catalog",
        "category_bot_toggles_supported": not operational,
        "operational_relation_tables_supported": schema_ready if operational else True,
    }


@app.get("/api/dashboard")
def dashboard():
    if operational_catalog.configured():
        with db() as conn:
            totals = conn.execute(
                """SELECT (SELECT count(*) FROM contacts WHERE active
                              AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true') AS contacts,
                          (SELECT count(*) FROM cases WHERE status NOT IN ('concluido','cancelado')) AS open_cases,
                          (SELECT count(*) FROM interactions WHERE created_at >= current_date) AS today_interactions"""
            ).fetchone()
        with operational_catalog.connect() as conn:
            totals["products"] = conn.execute("SELECT count(*) FROM catalog.v_products_effective WHERE active=TRUE").fetchone()["count"]
            totals["last_sync"] = conn.execute(
                "SELECT max(last_synced_at) FROM catalog.product_sources WHERE source_type IN ('GOOGLE_SHEETS_TELAS','GOOGLE_SHEETS_BATERIAS')"
            ).fetchone()["max"]
        return totals
    with db() as conn:
        totals = conn.execute(
            """SELECT
                 (SELECT count(*) FROM contacts WHERE active
                    AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true') AS contacts,
                 (SELECT count(*) FROM cases WHERE status NOT IN ('concluido','cancelado')) AS open_cases,
                 (SELECT count(*) FROM interactions WHERE created_at >= current_date) AS today_interactions,
                 (SELECT count(*) FROM products WHERE active) AS products,
                 (SELECT max(finished_at) FROM sync_runs WHERE status IN ('success','partial')) AS last_sync"""
        ).fetchone()
    return totals


@app.get("/api/sync/status")
def sync_status():
    if operational_catalog.configured():
        try:
            with operational_catalog.connect() as conn:
                runs = conn.execute(
                    """SELECT source_type AS source_name,max(last_synced_at) AS started_at,
                              max(last_synced_at) AS finished_at,count(*)::int AS rows_written,
                              count(*)::int AS rows_seen
                       FROM catalog.product_sources
                       WHERE source_type IN ('GOOGLE_SHEETS_TELAS','GOOGLE_SHEETS_BATERIAS')
                       GROUP BY source_type ORDER BY source_type"""
                ).fetchall()
            return {"configured": True, "panel_sync_enabled": False, "automatic_interval_minutes": 60,
                    "sources": [row["source_name"] for row in runs], "latest_runs": runs,
                    "message": "A sincronização oficial existente grava diretamente no catálogo operacional; o sincronizador duplicado do painel está desativado."}
        except (OSError, psycopg.Error, RuntimeError):
            logger.exception("Não foi possível consultar o estado do catálogo operacional")
            return {"configured": False, "panel_sync_enabled": False, "automatic_interval_minutes": 0, "sources": [], "latest_runs": [],
                    "message": "Falha ao consultar a sincronização operacional."}
    try:
        sources = _sheets_sources()
        config_error = None
    except (ValueError, json.JSONDecodeError):
        sources = []
        config_error = "Configuração de fontes inválida"
    try:
        interval = max(0, int(os.getenv("GOOGLE_SYNC_INTERVAL_MINUTES", "30")))
    except ValueError:
        interval = 0
    with db() as conn:
        runs = conn.execute(
            """SELECT id,source_name,status,rows_seen,rows_written,error_message,started_at,finished_at
               FROM sync_runs ORDER BY started_at DESC LIMIT 10"""
        ).fetchall()
        panel_catalog_source = _panel_catalog_source(conn)
    credentials = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "")
    configured = bool(sources and credentials and Path(credentials).is_file() and Credentials and build)
    sync_enabled = configured and panel_catalog_source == "sheets"
    return {
        "configured": sync_enabled,
        "panel_sync_enabled": sync_enabled,
        "panel_catalog_source": panel_catalog_source,
        "automatic_interval_minutes": interval if sync_enabled else 0,
        "sources": [source.get("source_name", "Google Sheets") for source in sources],
        "latest_runs": runs,
        "configuration_error": config_error,
        "message": ("Banco do painel é a fonte comercial; importação de planilhas desativada."
                    if panel_catalog_source == "database" else
                    None if configured else "Planilhas ainda não configuradas neste contêiner."),
    }


@app.get("/api/sync/runs/{run_id}/products")
def sync_run_products(
    run_id: UUID,
    limit: int = Query(default=100, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
):
    with db() as conn:
        run = conn.execute(
            """SELECT id, source_name, status, rows_seen, rows_written, started_at, finished_at
               FROM sync_runs WHERE id=%s""",
            (run_id,),
        ).fetchone()
        if not run:
            raise HTTPException(status_code=404, detail="Sincronização não encontrada")
        if not run["finished_at"]:
            return {"run": run, "items": [], "total": 0, "limit": limit, "offset": offset}
        time_filter = "ps.last_seen_at >= %s AND ps.last_seen_at <= %s"
        parameters = (run["started_at"], run["finished_at"])
        total = conn.execute(
            f"""SELECT count(*) AS total FROM product_sources ps
                WHERE {time_filter}""",
            parameters,
        ).fetchone()["total"]
        items = conn.execute(
            f"""SELECT p.id, p.name, p.sku, p.availability_label, p.price,
                       c.name AS category_name, ps.source_name, ps.last_seen_at AS synced_at
                FROM product_sources ps
                JOIN products p ON p.id=ps.product_id
                LEFT JOIN product_categories c ON c.id=p.category_id
                WHERE {time_filter}
                ORDER BY ps.last_seen_at DESC, p.name
                LIMIT %s OFFSET %s""",
            (*parameters, limit, offset),
        ).fetchall()
    return {"run": run, "items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/contacts")
def contacts():
    with db() as conn:
        return conn.execute(
            """SELECT id, name, phone, commercial_name, email, contact_type, active FROM contacts
               WHERE COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'
               ORDER BY name"""
        ).fetchall()


def _customer_values(payload: CustomerIn) -> tuple[str, str, str, str | None, str | None, str | None]:
    name = " ".join(payload.name.split())
    phone = payload.phone.strip()
    commercial_name = " ".join((payload.commercial_name or "").split()) or None
    email = (payload.email or "").strip().casefold() or None
    address = " ".join((payload.address or "").split()) or None
    digits = re.sub(r"[^0-9]", "", phone)
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Informe o nome do cliente como ele o forneceu")
    if not 10 <= len(digits) <= 15:
        raise HTTPException(status_code=422, detail="Informe um WhatsApp com DDD e número válidos")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=422, detail="Informe um e-mail válido ou deixe o campo vazio")
    return name, phone, digits, commercial_name, email, address


def _customer_duplicate_fields(
    customer: dict[str, Any], name: str, digits: str, commercial_name: str | None,
) -> list[str]:
    """Return the exact identifiers shared with a possible duplicate.

    Name and commercial name are advisory matches: only the phone remains a
    hard uniqueness rule when creating a customer. This keeps distinct people
    with a similar name from being silently blocked at the sales counter.
    """
    matches: list[str] = []
    customer_phone = re.sub(r"[^0-9]", "", str(customer.get("phone") or ""))
    if digits and customer_phone == digits:
        matches.append("telefone")
    if name and " ".join(str(customer.get("name") or "").split()).casefold() == name.casefold():
        matches.append("nome")
    current_commercial = " ".join(str(customer.get("commercial_name") or "").split())
    if commercial_name and current_commercial and current_commercial.casefold() == commercial_name.casefold():
        matches.append("nome comercial")
    return matches


def _customer_alias_norm(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char)).casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _insert_customer_alias(conn, contact_id, kind, value, *, source="merge", actor=None):
    if kind == "telefone":
        text = re.sub(r"[^0-9]", "", str(value or ""))
        norm = text if 10 <= len(text) <= 15 else ""
    else:
        text = " ".join(str(value or "").split())
        norm = _customer_alias_norm(text)
    if not norm:
        return False
    row = conn.execute(
        """INSERT INTO contact_aliases(contact_id,kind,value,normalized,source,created_by)
           VALUES (%s,%s,%s,%s,%s,%s)
           ON CONFLICT (contact_id,kind,normalized) DO NOTHING RETURNING id""",
        (contact_id, kind, text[:220], norm, source, actor),
    ).fetchone()
    return row["id"] if row else None


@app.get("/api/customers")
def customers(
    request: Request,
    search: str = Query(default="", max_length=180),
    limit: int | None = Query(default=None, ge=1, le=100),
    include_inactive: bool = False,
    customer_id: UUID | None = None,
):
    term = search.strip()
    digits = re.sub(r"[^0-9]", "", term)
    normalized_term = _customer_alias_norm(term)
    seller = not _panel_has(request, "customers:view")
    if include_inactive and not _panel_has(request, "customers:update"):
        raise HTTPException(status_code=403, detail="Somente a administração pode consultar clientes bloqueados ou arquivados")
    if seller and len(term) < 2:
        return []
    row_limit = min(limit if limit is not None else 20, 20) if seller else limit
    limit_sql = "LIMIT %s" if row_limit is not None else ""
    params: list[Any] = [
        include_inactive, term,
        f"%{term}%", f"%{term}%", f"%{term}%", f"%{term}%", f"%{term}%",
        digits, f"%{digits}%",
        f"%{term}%", f"%{normalized_term}%", digits, f"%{digits}%",
    ]
    id_filter = "AND id=%s" if customer_id is not None else ""
    tech_filter = "" if customer_id is not None else "AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'"
    if customer_id is not None:
        params.append(customer_id)
    if row_limit is not None:
        params.append(row_limit)
    credit_column = (
        "COALESCE((SELECT e.balance_after > 0 FROM customer_credit_entries e "
        "WHERE e.customer_id=contacts.id ORDER BY e.id DESC LIMIT 1),false)" if _panel_has(request, "orders:create")
        else "false"
    )
    with db() as conn:
        rows = conn.execute(
            f"""SELECT id, customer_code, name, phone, commercial_name, email, address, active, created_at,
                      {credit_column} AS has_credit,
                      (metadata ? 'whatsapp_collection') AS whatsapp_collected,
                      COALESCE((metadata->'whatsapp_collection'->>'linked_existing')='true',false) AS whatsapp_linked_existing,
                      metadata->>'customer_notes' AS notes,
                      COALESCE((metadata->>'bot_atendimento')='true',false) AS bot_atendimento,
                      COALESCE(metadata->'customer_lifecycle'->>'status',
                               CASE WHEN active THEN 'active' ELSE 'archived' END) AS lifecycle_status,
                      metadata->'customer_lifecycle'->>'reason' AS lifecycle_reason,
                      metadata->>'merged_into' AS merged_into,
                      COALESCE((SELECT jsonb_agg(jsonb_build_object('kind',a.kind,'value',a.value)
                                                 ORDER BY a.kind,a.value)
                                FROM contact_aliases a WHERE a.contact_id=contacts.id),'[]'::jsonb) AS aliases
               FROM contacts
               WHERE contact_type='cliente' AND (%s OR active=TRUE)
                 {tech_filter}
                 AND (%s='' OR name ILIKE %s OR COALESCE(commercial_name,'') ILIKE %s
                      OR COALESCE(email,'') ILIKE %s OR COALESCE(address,'') ILIKE %s
                      OR customer_code::text ILIKE %s
                      OR (%s<>'' AND regexp_replace(COALESCE(phone,''),'[^0-9]','','g') LIKE %s)
                      OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=contacts.id AND
                          (a.value ILIKE %s OR a.normalized ILIKE %s
                           OR (%s<>'' AND regexp_replace(a.value,'[^0-9]','','g') LIKE %s))))
               {id_filter}
               ORDER BY lower(name), phone {limit_sql}""",
            params,
        ).fetchall()
    if seller:
        return [{key: row[key] for key in ("id", "customer_code", "name", "phone", "commercial_name", "active", "has_credit")} for row in rows]
    return rows


@app.get("/api/customers/possible-duplicates")
def customer_possible_duplicates(
    request: Request,
    name: str = Query(default="", max_length=180),
    phone: str = Query(default="", max_length=30),
    commercial_name: str = Query(default="", max_length=180),
):
    """Find exact customer identifiers already in use before a counter save.

    The result is informational. It never exposes address/email to seller
    logins and does not turn name/shop similarity into a registration block.
    """
    normalized_name = " ".join(name.split())
    normalized_commercial = " ".join(commercial_name.split()) or None
    digits = re.sub(r"[^0-9]", "", phone)
    if len(digits) < 10 and len(normalized_name) < 4 and len(normalized_commercial or "") < 4:
        return []
    clauses: list[str] = []
    params: list[Any] = []
    if len(digits) >= 10:
        clauses.append("""(regexp_replace(COALESCE(phone,''),'[^0-9]','','g')=%s
            OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=contacts.id
              AND a.kind='telefone' AND (a.normalized=%s OR right(a.normalized,11)=right(%s,11))))""")
        params.extend([digits, digits, digits])
    if len(normalized_name) >= 4:
        clauses.append("lower(name)=lower(%s)")
        params.append(normalized_name)
    if normalized_commercial and len(normalized_commercial) >= 4:
        clauses.append("lower(COALESCE(commercial_name,''))=lower(%s)")
        params.append(normalized_commercial)
    with db() as conn:
        rows = conn.execute(
            f"""SELECT id,customer_code,name,phone,commercial_name,active,
                       EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=contacts.id
                         AND a.kind='telefone' AND (%s='' OR a.normalized=%s
                           OR right(a.normalized,11)=right(%s,11))) AS alias_phone_match
                FROM contacts
                WHERE contact_type='cliente' AND active=TRUE
                  AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'
                  AND ({' OR '.join(clauses)})
                ORDER BY lower(name),phone LIMIT 12""",
            [digits, digits, digits, *params],
        ).fetchall()
    seller = not _panel_has(request, "customers:view")
    result = []
    for row in rows:
        item = dict(row)
        item["match_fields"] = _customer_duplicate_fields(item, normalized_name, digits, normalized_commercial)
        if item.get("alias_phone_match") and digits and "telefone" not in item["match_fields"]:
            item["match_fields"].append("telefone")
        if seller:
            item = {key: item[key] for key in ("id", "customer_code", "name", "phone", "commercial_name", "active", "match_fields")}
        result.append(item)
    return result


@app.get("/api/customers/merge-candidates")
def customer_merge_candidates(
    request: Request,
    search: str = Query(default="", max_length=180),
    exclude_id: UUID | None = Query(default=None),
):
    if not _panel_has(request, "customers:update"):
        raise HTTPException(status_code=403, detail="Permissão de alteração de clientes necessária")
    term = search.strip()
    if not term:
        return []
    digits = re.sub(r"[^0-9]", "", term)
    normalized = _customer_alias_norm(term)
    params: list[Any] = [
        f"%{term}%", f"%{term}%", f"%{term}%", f"%{term}%",
        f"%{term}%", f"%{normalized}%", digits, f"%{digits}%",
    ]
    exclude_sql = ""
    if exclude_id is not None:
        exclude_sql = "AND c.id<>%s"
        params.append(exclude_id)
    with db() as conn:
        rows = conn.execute(
            f"""SELECT c.id,c.customer_code,c.name,c.phone,c.commercial_name,c.email,c.address,
                       c.metadata->>'customer_notes' AS notes,
                       COALESCE((SELECT jsonb_agg(jsonb_build_object('kind',a.kind,'value',a.value)
                                                  ORDER BY a.kind,a.value)
                                 FROM contact_aliases a WHERE a.contact_id=c.id),'[]'::jsonb) AS aliases,
                       (SELECT count(*)::int FROM customer_orders o WHERE o.customer_id=c.id) AS orders_count,
                       (SELECT count(*)::int FROM customer_credit_entries e WHERE e.customer_id=c.id) AS credits_count
                FROM contacts c
                WHERE c.contact_type='cliente' AND c.active=TRUE
                  AND COALESCE(c.metadata->>'wa4_technical_customer','false') <> 'true'
                  AND (c.name ILIKE %s OR COALESCE(c.commercial_name,'') ILIKE %s
                       OR COALESCE(c.phone,'') ILIKE %s OR c.customer_code::text ILIKE %s
                       OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=c.id AND
                           (a.value ILIKE %s OR a.normalized ILIKE %s
                            OR (%s<>'' AND regexp_replace(a.value,'[^0-9]','','g') LIKE %s))))
                  {exclude_sql}
                ORDER BY lower(c.name), c.id LIMIT 20""",
            params,
        ).fetchall()
    return rows


_CUSTOMER_MERGE_MOVES = (
    ("cases", "contact_id", "id", "uuid"),
    ("customer_credit_entries", "customer_id", "id", "bigint"),
    ("customer_orders", "customer_id", "id", "uuid"),
    ("customer_returns", "customer_id", "id", "uuid"),
    ("customer_order_number_reservations", "customer_id", "request_idempotency_key", "uuid"),
    ("interactions", "contact_id", "id", "uuid"),
    ("sales_quotes", "customer_id", "id", "uuid"),
    ("supplier_exchange_queue", "customer_id", "id", "uuid"),
    ("warranty_claims", "customer_id", "id", "uuid"),
    ("wa4_assistant_sessions", "customer_id", "id", "bigint"),
)


@app.put("/api/customers/{primary_id}/merge")
def merge_customers(primary_id: UUID, payload: MergeCustomerIn, request: Request):
    if not _panel_has(request, "customers:update"):
        raise HTTPException(status_code=403, detail="Permissão de alteração de clientes necessária")
    if primary_id == payload.secondary_id:
        raise HTTPException(status_code=422, detail="Selecione dois clientes diferentes para mesclar")
    actor = print_agent.actor(request)
    with db() as conn:
        rows = conn.execute(
            """SELECT id,customer_code,name,phone,commercial_name,email,address,active,metadata
               FROM contacts WHERE id IN (%s,%s) AND contact_type='cliente'
               ORDER BY id FOR UPDATE""",
            (str(primary_id), str(payload.secondary_id)),
        ).fetchall()
        by_id = {str(row["id"]): row for row in rows}
        primary = by_id.get(str(primary_id))
        secondary = by_id.get(str(payload.secondary_id))
        if not primary or not secondary:
            raise HTTPException(status_code=404, detail="Cliente não encontrado")
        for person in (primary, secondary):
            if not person["active"]:
                raise HTTPException(status_code=409, detail="Os dois clientes precisam estar ativos para mesclar")
            if (person["metadata"] or {}).get("wa4_technical_customer") is True:
                raise HTTPException(status_code=422, detail="O cliente técnico do WA4 não pode ser mesclado")
        secondary_aliases = conn.execute(
            """SELECT kind,value,normalized FROM contact_aliases WHERE contact_id=%s""",
            (secondary["id"],),
        ).fetchall()
        phones = set()
        if secondary["phone"]:
            digits = re.sub(r"[^0-9]", "", secondary["phone"])
            if digits:
                phones.add(digits)
        for alias in secondary_aliases:
            if alias["kind"] == "telefone" and alias["normalized"]:
                phones.add(alias["normalized"])
        for digits in phones:
            conflict = conn.execute(
                """SELECT c.id,c.name FROM contacts c
                   WHERE c.active AND c.contact_type='cliente'
                     AND c.id NOT IN (%s,%s)
                     AND COALESCE(c.metadata->>'wa4_technical_customer','false') <> 'true'
                     AND (regexp_replace(coalesce(c.phone,''),'[^0-9]','','g')=%s
                       OR right(regexp_replace(coalesce(c.phone,''),'[^0-9]','','g'),11)=right(%s,11)
                       OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=c.id AND a.kind='telefone'
                         AND (a.normalized=%s OR right(a.normalized,11)=right(%s,11))))
                   LIMIT 1""",
                (primary["id"], secondary["id"], digits, digits, digits, digits),
            ).fetchone()
            if conflict:
                raise HTTPException(status_code=409, detail=f"O telefone {digits} também pertence a {conflict['name']}; resolva esse vínculo antes de mesclar.")
        primary_id_s = str(primary["id"])
        secondary_id_s = str(secondary["id"])
        # Preserva todos os nomes, nomes comerciais e telefones como aliases do principal.
        copied_alias_ids = []
        def copy_secondary_alias(kind, value):
            alias_id = _insert_customer_alias(conn, primary["id"], kind, value, actor=actor)
            if alias_id is not None:
                copied_alias_ids.append(str(alias_id))
        copy_secondary_alias("nome", secondary["name"])
        if secondary["commercial_name"]:
            copy_secondary_alias("comercial", secondary["commercial_name"])
        if secondary["phone"]:
            copy_secondary_alias("telefone", secondary["phone"])
        for alias in secondary_aliases:
            copy_secondary_alias(alias["kind"], alias["value"])
        moved = {}
        moved_ids = {"contact_aliases": copied_alias_ids}
        moved["contact_aliases"] = len(copied_alias_ids)
        for table, column, key_column, _key_type in _CUSTOMER_MERGE_MOVES:
            ids = [str(row["id"]) for row in conn.execute(
                f"SELECT {key_column} AS id FROM {table} WHERE {column}=%s ORDER BY {key_column} FOR UPDATE",
                (secondary["id"],),
            ).fetchall()]
            moved_ids[table] = ids
            moved[table] = len(ids)
            if ids:
                conn.execute(
                    f"UPDATE {table} SET {column}=%s WHERE {column}=%s",
                    (primary["id"], secondary["id"]),
                )
        if moved.get("customer_credit_entries"):
            # O extrato é uma sequência de saldo por id; após unir os históricos,
            # recalcula o saldo executado preservando a ordem original dos lançamentos.
            running = Decimal("0.00")
            entries = conn.execute(
                """SELECT id,kind,amount FROM customer_credit_entries
                   WHERE customer_id=%s ORDER BY id FOR UPDATE""",
                (primary["id"],),
            ).fetchall()
            for entry in entries:
                amount = Decimal(str(entry["amount"]))
                running = running + amount if entry["kind"] == "credito" else running - amount
                if running < 0:
                    raise HTTPException(status_code=409, detail="Os históricos de crédito não podem ser unidos com saldo negativo; revise os lançamentos.")
                conn.execute(
                    "UPDATE customer_credit_entries SET balance_after=%s WHERE id=%s",
                    (running, entry["id"]),
                )
        detail = {
            "primary_id": primary_id_s, "primary_code": primary["customer_code"],
            "secondary_id": secondary_id_s, "secondary_code": secondary["customer_code"],
            "secondary_name": secondary["name"], "moved": moved,
            "moved_ids": moved_ids, "merged_by": actor,
        }
        audit_id = conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('customer_merged','contact',%s,%s::jsonb) RETURNING id""",
            (primary["id"], json.dumps(detail)),
        ).fetchone()["id"]
        detail["audit_event_id"] = str(audit_id)
        conn.execute(
            """UPDATE contacts SET active=FALSE, updated_at=now(),
                      metadata=COALESCE(metadata,'{}'::jsonb) || jsonb_build_object(
                        'merged_into',%s::text,'merged_at',now(),
                        'merged_audit_event_id',%s::text,
                        'customer_lifecycle',COALESCE(metadata->'customer_lifecycle','{}'::jsonb)
                          || jsonb_build_object('status','merged','reason',%s::text,'changed_at',now()))
               WHERE id=%s""",
            (primary_id_s, str(audit_id),
             f"Mesclado ao cliente {primary['customer_code']} — {primary['name']}", secondary["id"]),
        )
        alias_count = conn.execute(
            "SELECT count(*)::int AS c FROM contact_aliases WHERE contact_id=%s",
            (primary["id"],),
        ).fetchone()["c"]
        detail["aliases_total"] = alias_count
        conn.execute(
            """UPDATE audit_events SET payload=payload || %s::jsonb WHERE id=%s""",
            (json.dumps({"aliases_total": alias_count}), audit_id),
        )
        conn.commit()
    return {"ok": True, **detail}


def _recompute_customer_credit_balance(conn, customer_id):
    running = Decimal("0.00")
    entries = conn.execute(
        """SELECT id,kind,amount FROM customer_credit_entries
           WHERE customer_id=%s ORDER BY id FOR UPDATE""",
        (customer_id,),
    ).fetchall()
    for entry in entries:
        amount = Decimal(str(entry["amount"]))
        running = running + amount if entry["kind"] == "credito" else running - amount
        if running < 0:
            raise HTTPException(status_code=409, detail="Os lançamentos de crédito resultariam em saldo negativo; revise o extrato.")
        conn.execute(
            "UPDATE customer_credit_entries SET balance_after=%s WHERE id=%s",
            (running, entry["id"]),
        )
    return running


@app.put("/api/customers/{primary_id}/merge/{secondary_id}/rollback")
def rollback_customer_merge(primary_id: UUID, secondary_id: UUID, request: Request):
    if not _panel_has(request, "customers:update"):
        raise HTTPException(status_code=403, detail="Permissão de alteração de clientes necessária")
    if primary_id == secondary_id:
        raise HTTPException(status_code=422, detail="Selecione dois clientes diferentes")
    actor = print_agent.actor(request)
    with db() as conn:
        rows = conn.execute(
            """SELECT id,customer_code,name,phone,active,metadata FROM contacts
               WHERE id IN (%s,%s) AND contact_type='cliente' ORDER BY id FOR UPDATE""",
            (str(primary_id), str(secondary_id)),
        ).fetchall()
        by_id = {str(row["id"]): row for row in rows}
        primary = by_id.get(str(primary_id))
        secondary = by_id.get(str(secondary_id))
        if not primary or not secondary:
            raise HTTPException(status_code=404, detail="Cliente não encontrado")
        meta = secondary["metadata"] or {}
        if meta.get("merged_into") != str(primary_id):
            raise HTTPException(status_code=409, detail="Este cliente não está mesclado ao cliente informado")
        if secondary["active"]:
            raise HTTPException(status_code=409, detail="O cliente secundário já está ativo")
        audit_id = meta.get("merged_audit_event_id")
        audit_row = conn.execute(
            """SELECT id,payload FROM audit_events
               WHERE id=%s AND event_type='customer_merged' FOR SHARE""",
            (audit_id,),
        ).fetchone() if audit_id else None
        if not audit_row:
            raise HTTPException(status_code=409, detail="Registro de auditoria da mesclagem não encontrado")
        moved_ids = (audit_row["payload"] or {}).get("moved_ids") or {}
        restored = {}
        alias_ids = moved_ids.get("contact_aliases") or []
        restored["contact_aliases"] = 0
        if alias_ids:
            restored["contact_aliases"] = conn.execute(
                "DELETE FROM contact_aliases WHERE contact_id=%s AND id=ANY(%s::bigint[])",
                (primary["id"], [int(item) for item in alias_ids]),
            ).rowcount
        digits = re.sub(r"[^0-9]", "", secondary["phone"] or "")
        if digits:
            conflict = conn.execute(
                """SELECT c.id,c.name FROM contacts c
                   WHERE c.active AND c.contact_type='cliente' AND c.id<>%s
                     AND COALESCE(c.metadata->>'wa4_technical_customer','false') <> 'true'
                     AND (regexp_replace(coalesce(c.phone,''),'[^0-9]','','g')=%s
                       OR right(regexp_replace(coalesce(c.phone,''),'[^0-9]','','g'),11)=right(%s,11)
                       OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=c.id AND a.kind='telefone'
                         AND (a.normalized=%s OR right(a.normalized,11)=right(%s,11))))
                   LIMIT 1""",
                (secondary["id"], digits, digits, digits, digits),
            ).fetchone()
            if conflict:
                raise HTTPException(status_code=409, detail=f"O telefone {digits} está em uso por {conflict['name']}; ajuste antes de desfazer a mesclagem.")
        for table, column, key_column, key_type in _CUSTOMER_MERGE_MOVES:
            ids = moved_ids.get(table) or []
            count = 0
            if ids:
                values = [int(item) for item in ids] if key_type == "bigint" else ids
                count = conn.execute(
                    f"""UPDATE {table} SET {column}=%s
                        WHERE {column}=%s AND {key_column}=ANY(%s::{key_type}[])""",
                    (secondary["id"], primary["id"], values),
                ).rowcount
            restored[table] = count
        if restored.get("customer_credit_entries"):
            _recompute_customer_credit_balance(conn, primary["id"])
            _recompute_customer_credit_balance(conn, secondary["id"])
        detail = {
            "primary_id": str(primary["id"]), "primary_code": primary["customer_code"],
            "secondary_id": str(secondary["id"]), "secondary_code": secondary["customer_code"],
            "secondary_name": secondary["name"], "restored": restored,
            "original_audit_event_id": str(audit_row["id"]), "rolled_back_by": actor,
        }
        rollback_audit_id = conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('customer_merge_rolled_back','contact',%s,%s::jsonb) RETURNING id""",
            (primary["id"], json.dumps(detail)),
        ).fetchone()["id"]
        conn.execute(
            """UPDATE contacts SET active=TRUE, updated_at=now(),
                      metadata=(COALESCE(metadata,'{}'::jsonb)
                        - 'merged_into' - 'merged_at' - 'merged_audit_event_id')
                        || jsonb_build_object(
                          'last_unmerge_audit_id',%s::text,'last_unmerged_at',now(),
                          'customer_lifecycle',jsonb_build_object(
                            'status','active','reason','Mesclagem desfeita','changed_at',now()))
               WHERE id=%s""",
            (str(rollback_audit_id), secondary["id"]),
        )
        conn.commit()
    return {"ok": True, **detail}

@app.post("/api/customers", status_code=201)
def create_customer(payload: CustomerIn, request: Request):
    name, phone, digits, commercial_name, email, address = _customer_values(payload)
    notes = " ".join((payload.notes or "").split()) or None
    with db() as conn:
        duplicate = conn.execute(
            """SELECT id FROM contacts
               WHERE contact_type='cliente'
                 AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'
                 AND (active=TRUE OR metadata->'customer_lifecycle'->>'status' IN ('blocked','archived'))
                 AND (regexp_replace(COALESCE(phone,''),'[^0-9]','','g')=%s
                   OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=contacts.id
                     AND a.kind='telefone' AND (a.normalized=%s OR right(a.normalized,11)=right(%s,11))))
               LIMIT 1""",
            (digits, digits, digits),
        ).fetchone()
        if duplicate:
            raise HTTPException(status_code=409, detail="Já existe um cadastro com este telefone; reative-o se estiver bloqueado ou arquivado")
        row = conn.execute(
            """INSERT INTO contacts(name,phone,commercial_name,email,address,contact_type,metadata)
               VALUES (%s,%s,%s,%s,%s,'cliente',jsonb_build_object('customer_notes',%s::text))
               RETURNING id,customer_code,name,phone,commercial_name,email,address,active,created_at,
                         metadata->>'customer_notes' AS notes""",
            (name, phone, commercial_name, email, address, notes),
        ).fetchone()
        conn.commit()
    if not _panel_has(request, "customers:view"):
        return {key: row[key] for key in ("id", "customer_code", "name", "phone", "commercial_name", "active", "created_at")}
    return row


@app.put("/api/customers/{customer_id}")
def update_customer(customer_id: UUID, payload: CustomerIn, request: Request):
    name, phone, digits, commercial_name, email, address = _customer_values(payload)
    notes = " ".join((payload.notes or "").split()) or None
    actor = print_agent.actor(request)
    with db() as conn:
        customer = conn.execute(
            """SELECT id,name,phone,commercial_name FROM contacts
               WHERE id=%s AND contact_type='cliente' AND active=TRUE FOR UPDATE""",
            (customer_id,),
        ).fetchone()
        if not customer:
            raise HTTPException(status_code=404, detail="Cliente não encontrado")
        duplicate = conn.execute(
            """SELECT id FROM contacts
               WHERE contact_type='cliente' AND active=TRUE AND id<>%s
                 AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'
                 AND (regexp_replace(COALESCE(phone,''),'[^0-9]','','g')=%s
                   OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=contacts.id
                     AND a.kind='telefone' AND (a.normalized=%s OR right(a.normalized,11)=right(%s,11))))
               LIMIT 1""",
            (customer_id, digits, digits, digits),
        ).fetchone()
        if duplicate:
            raise HTTPException(status_code=409, detail="Já existe um cliente ativo com este telefone")
        row = conn.execute(
            """UPDATE contacts SET name=%s,phone=%s,commercial_name=%s,email=%s,address=%s,
                      metadata=jsonb_set(COALESCE(metadata,'{}'::jsonb),'{customer_notes}',COALESCE(to_jsonb(%s::text),'null'::jsonb),true),updated_at=now()
               WHERE id=%s RETURNING id,customer_code,name,phone,commercial_name,email,address,active,created_at,
                                      metadata->>'customer_notes' AS notes""",
            (name, phone, commercial_name, email, address, notes, customer_id),
        ).fetchone()
        # Preserva os dados anteriores como aliases para reconhecimento futuro.
        _insert_customer_alias(conn, customer_id, "nome", customer["name"], source="update", actor=actor)
        if customer["commercial_name"]:
            _insert_customer_alias(conn, customer_id, "comercial", customer["commercial_name"], source="update", actor=actor)
        if customer["phone"]:
            _insert_customer_alias(conn, customer_id, "telefone", customer["phone"], source="update", actor=actor)
        conn.commit()
    return row


@app.patch("/api/customers/{customer_id}/lifecycle")
def change_customer_lifecycle(customer_id: UUID, payload: CustomerLifecycleIn):
    """Block/archive without deleting sales history; restore under the same code."""
    target = {"block": "blocked", "archive": "archived", "reactivate": "active"}[payload.action]
    reason = " ".join((payload.reason or "").split()) or None
    with db() as conn:
        customer = conn.execute(
            """SELECT id,phone,active,metadata,customer_code FROM contacts
               WHERE id=%s AND contact_type='cliente' FOR UPDATE""",
            (customer_id,),
        ).fetchone()
        if not customer:
            raise HTTPException(status_code=404, detail="Cliente não encontrado")
        metadata = customer["metadata"] or {}
        current = metadata.get("customer_lifecycle", {}).get("status") or (
            "active" if customer["active"] else "archived"
        )
        if current == target:
            raise HTTPException(status_code=409, detail="O cliente já está nessa situação")
        if metadata.get("merged_into") and target == "active":
            raise HTTPException(status_code=409, detail=f"Cliente mesclado ao cadastro {metadata.get('merged_into')}; altere o cadastro principal")
        if target == "active":
            digits = re.sub(r"[^0-9]", "", customer["phone"] or "")
            duplicate = conn.execute(
                """SELECT id FROM contacts WHERE contact_type='cliente' AND active=TRUE AND id<>%s
                   AND COALESCE(metadata->>'wa4_technical_customer','false') <> 'true'
                   AND (regexp_replace(COALESCE(phone,''),'[^0-9]','','g')=%s
                     OR EXISTS (SELECT 1 FROM contact_aliases a WHERE a.contact_id=contacts.id
                       AND a.kind='telefone' AND (a.normalized=%s OR right(a.normalized,11)=right(%s,11))))
                   LIMIT 1""",
                (customer_id, digits, digits, digits),
            ).fetchone()
            if duplicate:
                raise HTTPException(status_code=409, detail="Já existe outro cliente ativo com este telefone")
        updated = conn.execute(
            """UPDATE contacts SET active=%s,
                      metadata=jsonb_set(COALESCE(metadata,'{}'::jsonb),'{customer_lifecycle}',
                        jsonb_build_object('status',%s::text,'reason',%s::text,'changed_at',now()),true),
                      updated_at=now()
               WHERE id=%s
               RETURNING id,customer_code,active,
                         metadata->'customer_lifecycle'->>'status' AS lifecycle_status,
                         metadata->'customer_lifecycle'->>'reason' AS lifecycle_reason""",
            (target == "active", target, reason, customer_id),
        ).fetchone()
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('customer_lifecycle_changed','customer',%s,
                       jsonb_build_object('customer_code',%s::bigint,'from',%s::text,
                                          'to',%s::text,'reason',%s::text))""",
            (customer_id, customer["customer_code"], current, target, reason),
        )
        conn.commit()
    return updated


@app.get("/api/shopping-list")
def shopping_list(
    search: str = Query(default="", max_length=180),
    category_id: str = "",
    category_ids: str = Query(default="", max_length=5000),
    supplier_id: UUID | None = None,
    manufacturer_id: UUID | None = None,
    below_minimum: bool = False,
    stock_below: int | None = None,
    sort_by: str = Query(default="category", max_length=20),
    limit: int = Query(default=100, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
):
    return _shopping_list_rows(search, category_id, category_ids, supplier_id, manufacturer_id,
                               below_minimum, stock_below, sort_by, limit, offset)


def _shopping_list_rows(search="", category_id="", category_ids="", supplier_id=None, manufacturer_id=None,
                        below_minimum=False, stock_below=None, sort_by="category", limit=None, offset=0):
    """Read-only restocking view; sheet-sourced stock is intentionally not inferred.

    ``category_ids`` is a temporary, comma-separated scope for one generated
    list. It never changes the persistent category monitoring configuration.
    """
    if stock_below is not None and not 0 <= stock_below <= 1000000:
        raise HTTPException(status_code=422, detail="Quantidade de estoque inválida")
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="A lista de compras ainda depende do estoque do banco do painel")
    if sort_by not in {"supplier", "category"}:
        raise HTTPException(status_code=422, detail="Ordenação da lista de compras inválida")

    selected_category_ids = []
    for raw_id in category_ids.split(","):
        value = raw_id.strip()
        if not value:
            continue
        try:
            normalized_id = str(UUID(value))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Categoria inválida na seleção desta lista") from exc
        if normalized_id not in selected_category_ids:
            selected_category_ids.append(normalized_id)

    # The complete ancestry is needed only for category-scoped requests. The
    # default list used to recalculate it for every product, dominating latency.
    scoped_categories = bool(category_id or selected_category_ids)
    category_paths_cte = """, monitored_category_paths AS (
                   SELECT assigned.product_id,
                          array_agg(DISTINCT ancestor_id.category_id::text) AS category_path_ids
                   FROM monitored_product_categories assigned
                   CROSS JOIN LATERAL unnest(assigned.category_path_ids) AS ancestor_id(category_id)
                   JOIN category_tree monitored_ancestor ON monitored_ancestor.id=ancestor_id.category_id
                   WHERE assigned.individually_monitored OR monitored_ancestor.effective_monitor_stock=TRUE
                   GROUP BY assigned.product_id
               )""" if scoped_categories else ""
    category_paths_select = "paths.category_path_ids" if scoped_categories else "c.category_path_ids::text[]"
    category_paths_join = "JOIN monitored_category_paths paths ON paths.product_id=p.id" if scoped_categories else ""

    # Apply exact filters before loading reservations and supplier details.
    # The Python checks below remain as a defensive contract and preserve
    # the existing normalized sorting, counts and pagination semantics.
    product_filters = ["p.active=TRUE"]
    product_filter_params: list[Any] = []
    if supplier_id:
        product_filters.append("""EXISTS (
            SELECT 1 FROM product_suppliers supplier_filter
            JOIN suppliers selected_supplier ON selected_supplier.id=supplier_filter.supplier_id
            WHERE supplier_filter.product_id=p.id AND selected_supplier.id=%s
        )""")
        product_filter_params.append(str(supplier_id))
    if manufacturer_id:
        product_filters.append(f"({PANEL_MANUFACTURER_ID_SQL})::text=%s")
        product_filter_params.append(str(manufacturer_id))
    product_where = " AND ".join(product_filters)

    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        rows = conn.execute(
            f"""WITH RECURSIVE category_tree AS (
                   SELECT c.id,c.parent_id,c.name,c.minimum_stock_default,c.monitor_stock,
                          c.minimum_stock_default AS inherited_minimum_stock,
                          c.monitor_stock AS effective_monitor_stock,
                          c.name::text AS category_path,ARRAY[c.id] AS category_path_ids
                   FROM product_categories c
                   WHERE c.parent_id IS NULL AND c.active=TRUE
                   UNION ALL
                   SELECT child.id,child.parent_id,child.name,child.minimum_stock_default,child.monitor_stock,
                          COALESCE(child.minimum_stock_default,parent.inherited_minimum_stock),
                          (child.monitor_stock OR parent.effective_monitor_stock),
                          (parent.category_path || ' / ' || child.name)::text,
                          parent.category_path_ids || child.id
                   FROM product_categories child JOIN category_tree parent ON child.parent_id=parent.id
                   WHERE child.active=TRUE
               )
               , product_category_assignments AS (
                   SELECT p.id AS product_id,({PANEL_CATEGORY_ID_SQL}) AS category_id
                   FROM products p WHERE ({PANEL_CATEGORY_ID_SQL}) IS NOT NULL
                   UNION
                   SELECT pcl.product_id,pcl.category_id FROM product_category_links pcl
               ), monitored_product_categories AS (
                   SELECT DISTINCT assignment.product_id,assigned.id AS category_id,
                          assigned.name AS category_name,assigned.minimum_stock_default,
                          assigned.inherited_minimum_stock,assigned.category_path,
                          assigned.category_path_ids,p.shopping_monitored IS TRUE AS individually_monitored,
                          (assignment.category_id=({PANEL_CATEGORY_ID_SQL})) AS is_primary
                   FROM product_category_assignments assignment
                   JOIN products p ON p.id=assignment.product_id
                   JOIN category_tree assigned ON assigned.id=assignment.category_id
                   WHERE COALESCE(p.shopping_monitored,assigned.effective_monitor_stock)=TRUE
               ){category_paths_cte}
               SELECT p.id::text AS id,p.product_code,p.barcode,p.sku,p.name,p.unit,
                      ({PANEL_MANUFACTURER_ID_SQL})::text AS manufacturer_id,
                      m.name AS manufacturer_name,
                      p.stock_quantity::text AS stock_quantity,
                      p.minimum_stock::text AS minimum_stock,
                      p.stock_counted_at::text AS stock_counted_at,p.updated_at,
                      'approved_stock' AS stock_source,
                      NULL::text AS physical_inventory_session_code,
                      COALESCE((SELECT sum(reservation.quantity)
                                FROM customer_order_stock_reservations reservation
                                LEFT JOIN customer_order_checkouts paid ON paid.order_id=reservation.order_id
                                WHERE reservation.product_id=p.id AND reservation.status='active'
                                  AND (reservation.expires_at>now() OR paid.order_id IS NOT NULL)),0)::text AS reserved_quantity,
                      COALESCE(c.minimum_stock_default::text,'') AS category_minimum_stock,
                      COALESCE(c.inherited_minimum_stock::text,'') AS inherited_category_minimum_stock,
                      c.category_id::text AS category_id,COALESCE(c.category_name,'Sem categoria') AS category_name,
                      COALESCE(c.category_path,'Sem categoria') AS category_path,
                      {category_paths_select} AS category_path_ids,
                      TRUE AS monitor_stock_effective,
                      EXISTS(SELECT 1 FROM product_sources ps WHERE ps.product_id=p.id) AS source_managed,
                      COALESCE((SELECT json_agg(json_build_object('id',s.id::text,'name',s.name,
                          'is_primary',ps.is_primary,'supplier_sku',ps.supplier_sku) ORDER BY ps.is_primary DESC,lower(s.name))
                          FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                          WHERE ps.product_id=p.id),'[]'::json) AS suppliers
               FROM products p
               LEFT JOIN manufacturers m ON m.id=({PANEL_MANUFACTURER_ID_SQL})
               JOIN LATERAL (
                   SELECT monitored.* FROM monitored_product_categories monitored
                   WHERE monitored.product_id=p.id
                   ORDER BY monitored.is_primary DESC,monitored.category_path
                   LIMIT 1
               ) c ON TRUE
               {category_paths_join}
               WHERE {product_where}
               ORDER BY COALESCE(c.category_path,'Sem categoria'),p.name,p.product_code""",
            product_filter_params,
        ).fetchall()

    items = build_shopping_items([
        {**item, "category_minimum_stock": item.get("inherited_category_minimum_stock") or item.get("category_minimum_stock")}
        for item in rows
    ])
    if supplier_id:
        supplier_key = str(supplier_id)
        items = [item for item in items if any(str(supplier.get("id")) == supplier_key for supplier in item.get("suppliers", []))]
    if manufacturer_id:
        manufacturer_key = str(manufacturer_id)
        items = [item for item in items if str(item.get("manufacturer_id") or "") == manufacturer_key]
    if category_id:
        items = [item for item in items if category_id == item.get("category_id") or category_id in item.get("category_path_ids", [])]
    if selected_category_ids:
        items = [
            item for item in items
            if any(category_id in item.get("category_path_ids", []) for category_id in selected_category_ids)
        ]
    term = normalize_model_alias(search)
    if term:
        items = [
            item for item in items
            if term in normalize_model_alias(" ".join(str(item.get(key) or "") for key in (
                "name", "product_code", "barcode", "sku", "category_path"
            )))
        ]
    if below_minimum:
        items = [item for item in items if item["below_minimum"]]
    if stock_below is not None:
        items = [item for item in items if item.get("stock_counted_at") and item["stock_quantity"] < stock_below]

    def normalized_sort_value(value: Any) -> str:
        return normalize_model_alias(str(value or ""))

    if sort_by == "supplier":
        def supplier_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
            suppliers = item.get("suppliers") or []
            primary_supplier = next((supplier for supplier in suppliers if supplier.get("is_primary")), None)
            supplier_name = str((primary_supplier or (suppliers[0] if suppliers else {})).get("name") or "").strip()
            return (
                not bool(supplier_name),
                normalized_sort_value(supplier_name),
                normalized_sort_value(item.get("category_path") or item.get("category_name")),
                normalized_sort_value(item.get("name")),
                normalized_sort_value(item.get("product_code") or item.get("sku") or item.get("barcode")),
            )

        items.sort(key=supplier_sort_key)
    else:
        items.sort(key=lambda item: (
            normalized_sort_value(item.get("category_path") or item.get("category_name")),
            normalized_sort_value(item.get("name")),
            normalized_sort_value(item.get("product_code") or item.get("sku") or item.get("barcode")),
        ))

    total = len(items)
    below_count = sum(1 for item in items if item["below_minimum"])
    total_to_buy = sum((Decimal(str(item["quantity_to_buy"])) for item in items), Decimal("0"))
    page_items = items[offset:] if limit is None else items[offset:offset + limit]
    for item in page_items:
        item.pop("category_path_ids", None)
        item.pop("inherited_category_minimum_stock", None)
        item.pop("monitor_stock_effective", None)
    return {
        "items": page_items,
        "total": total,
        "below_minimum": below_count,
        "total_to_buy": float(total_to_buy),
        "limit": limit,
        "offset": offset,
    }


@app.put("/api/shopping-list/config")
def save_shopping_list_config(payload: ShoppingListConfigIn):
    """Save monitored categories and their default stock thresholds atomically."""
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="A configuração de estoque não pode alterar o catálogo operacional")

    category_ids = [str(item.category_id) for item in payload.categories]
    if len(category_ids) != len(set(category_ids)):
        raise HTTPException(status_code=422, detail="A mesma categoria foi enviada mais de uma vez")

    with db() as conn:
        for item in payload.categories:
            category_id = str(item.category_id)
            updated = conn.execute(
                """UPDATE product_categories
                   SET monitor_stock=%s,minimum_stock_default=%s
                   WHERE id=%s AND active=TRUE
                   RETURNING id""",
                (item.monitor_stock, item.minimum_stock_default, category_id),
            ).fetchone()
            if not updated:
                raise HTTPException(status_code=404, detail="Categoria ativa não encontrada; nenhuma alteração foi aplicada")
            conn.execute(
                """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                   VALUES ('shopping_list_config_updated','product_category',%s,%s)""",
                (category_id, json.dumps({
                    "monitor_stock": item.monitor_stock,
                    "minimum_stock_default": item.minimum_stock_default,
                })),
            )
        conn.commit()
    return {"updated_count": len(payload.categories)}


def _minimum_rule_lock(conn):
    # Serialize rule changes and new-product classification inside each transaction.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('atual-minimum-rules',0))")


def _minimum_rule_match_signature(conn, product_id):
    """Capture only the product attributes used to match automatic minimum rules."""
    row = conn.execute(
        f"""SELECT ({PANEL_CATEGORY_ID_SQL}) AS category_id,
                  ({PANEL_BRAND_ID_SQL}) AS brand_id,
                  ({PANEL_MANUFACTURER_ID_SQL}) AS manufacturer_id,
                  ({PANEL_QUALITY_ID_SQL}) AS quality_level_id,
                  ARRAY(SELECT DISTINCT ps.supplier_id::text FROM product_suppliers ps
                        WHERE ps.product_id=p.id ORDER BY ps.supplier_id::text) AS supplier_ids,
                  ARRAY(SELECT DISTINCT dm.brand_id::text FROM product_device_models pdm
                        JOIN device_models dm ON dm.id=pdm.device_model_id
                        WHERE pdm.product_id=p.id AND dm.brand_id IS NOT NULL
                        ORDER BY dm.brand_id::text) AS model_brand_ids
           FROM products p WHERE p.id=%s""", (product_id,),
    ).fetchone()
    return (row["category_id"], row["brand_id"], row["manufacturer_id"],
            row["quality_level_id"], tuple(row["supplier_ids"]), tuple(row["model_brand_ids"]))


def _refresh_automatic_product_minimum(conn, product_id):
    """Only products enrolled at creation follow a rule; never change physical stock."""
    assignment = conn.execute(
        """SELECT a.last_applied,p.minimum_stock FROM minimum_stock_rule_assignments a
           JOIN products p ON p.id=a.product_id WHERE a.product_id=%s FOR UPDATE OF p,a""",
        (str(product_id),),
    ).fetchone()
    if not assignment:
        return None
    if Decimal(str(assignment['minimum_stock'] or 0)) != Decimal(str(assignment['last_applied'])):
        conn.execute("DELETE FROM minimum_stock_rule_assignments WHERE product_id=%s", (str(product_id),))
        return None
    rule = conn.execute(
        f"""WITH RECURSIVE ancestry AS (
            SELECT c.id,c.parent_id,0 AS distance FROM products p
            JOIN product_categories c ON c.id=({PANEL_CATEGORY_ID_SQL}) WHERE p.id=%s
            UNION ALL SELECT c.id,c.parent_id,a.distance+1 FROM product_categories c
            JOIN ancestry a ON a.parent_id=c.id
        )
        SELECT r.id,r.minimum_stock FROM minimum_stock_rules r
        JOIN ancestry a ON a.id=r.category_id JOIN products p ON p.id=%s
        WHERE r.enabled
          AND (r.supplier_id IS NULL OR EXISTS (SELECT 1 FROM product_suppliers ps
                   WHERE ps.product_id=p.id AND ps.supplier_id=r.supplier_id))
          AND (r.device_brand_id IS NULL OR r.device_brand_id=({PANEL_BRAND_ID_SQL}) OR EXISTS (
                   SELECT 1 FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                   WHERE pdm.product_id=p.id AND dm.brand_id=r.device_brand_id))
          AND (r.part_manufacturer_id IS NULL OR r.part_manufacturer_id=({PANEL_MANUFACTURER_ID_SQL}))
          AND (r.quality_level_id IS NULL OR r.quality_level_id=({PANEL_QUALITY_ID_SQL}))
        ORDER BY ((r.supplier_id IS NOT NULL)::int+(r.device_brand_id IS NOT NULL)::int+
                  (r.part_manufacturer_id IS NOT NULL)::int+(r.quality_level_id IS NOT NULL)::int) DESC,
                 a.distance,r.updated_at DESC,r.id DESC LIMIT 1""",
        (str(product_id), str(product_id)),
    ).fetchone()
    target = rule['minimum_stock'] if rule else Decimal('0')
    if Decimal(str(assignment['last_applied'])) != target:
        conn.execute("UPDATE products SET minimum_stock=%s,updated_at=now() WHERE id=%s", (target, str(product_id)))
    conn.execute("UPDATE minimum_stock_rule_assignments SET rule_id=%s,last_applied=%s WHERE product_id=%s",
                 (rule['id'] if rule else None, target, str(product_id)))
    return target


@app.get("/api/inventory/minimum-rules")
def list_minimum_stock_rules():
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Regras de mínimo disponíveis somente no catálogo do painel")
    with db() as conn:
        return conn.execute("""SELECT r.id::text,r.category_id::text,c.name AS category_name,
            r.supplier_id::text,s.name AS supplier_name,r.device_brand_id::text,b.name AS device_brand_name,
            r.part_manufacturer_id::text,m.name AS part_manufacturer_name,
            r.quality_level_id::text,q.name AS quality_name,r.minimum_stock::text,r.enabled
            FROM minimum_stock_rules r JOIN product_categories c ON c.id=r.category_id
            LEFT JOIN suppliers s ON s.id=r.supplier_id LEFT JOIN brands b ON b.id=r.device_brand_id
            LEFT JOIN manufacturers m ON m.id=r.part_manufacturer_id
            LEFT JOIN quality_levels q ON q.id=r.quality_level_id
            WHERE r.enabled ORDER BY c.name,s.name,b.name,m.name,q.name""").fetchall()


@app.post("/api/inventory/minimum-rules")
def save_minimum_stock_rule(payload: MinimumStockRuleIn):
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Regras de mínimo disponíveis somente no catálogo do painel")
    with db() as conn:
        _minimum_rule_lock(conn)
        for field, table in (("category_id", "product_categories"), ("supplier_id", "suppliers"),
                             ("device_brand_id", "brands"), ("part_manufacturer_id", "manufacturers"),
                             ("quality_level_id", "quality_levels")):
            value = getattr(payload, field)
            if value and not conn.execute(f"SELECT id FROM {table} WHERE id=%s AND active=TRUE", (value,)).fetchone():
                raise HTTPException(status_code=422, detail="Selecione opções ativas do cadastro")
        row = conn.execute("""INSERT INTO minimum_stock_rules
            (category_id,supplier_id,device_brand_id,part_manufacturer_id,quality_level_id,minimum_stock)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (category_id,supplier_id,device_brand_id,part_manufacturer_id,quality_level_id)
            DO UPDATE SET minimum_stock=EXCLUDED.minimum_stock,enabled=TRUE,updated_at=now()
            RETURNING id::text,minimum_stock::text""", (payload.category_id,payload.supplier_id,
            payload.device_brand_id,payload.part_manufacturer_id,payload.quality_level_id,payload.minimum_stock)).fetchone()
        conn.execute("""INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
            VALUES ('minimum_stock_rule_saved','minimum_stock_rule',%s,%s::jsonb)""",
            (row['id'],json.dumps(payload.model_dump(mode='json'))))
        conn.commit()
    return row


@app.delete("/api/inventory/minimum-rules/{rule_id}")
def disable_minimum_stock_rule(rule_id: UUID):
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Regras de mínimo disponíveis somente no catálogo do painel")
    with db() as conn:
        _minimum_rule_lock(conn)
        row = conn.execute("UPDATE minimum_stock_rules SET enabled=FALSE,updated_at=now() WHERE id=%s AND enabled RETURNING id::text", (rule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Regra não encontrada")
        conn.execute("INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('minimum_stock_rule_disabled','minimum_stock_rule',%s,'{}'::jsonb)", (rule_id,))
        conn.commit()
    return {"id": row['id'], "enabled": False}


def _minimum_bulk_rows(conn, payload: MinimumStockBulkIn, *, lock: bool = False):
    term = " ".join(payload.piece_brand.split())
    if term and len(term) < 2:
        raise HTTPException(status_code=422, detail="Informe ao menos duas letras da marca da peça")
    filters = ["p.active=TRUE"]
    params: list[Any] = [str(payload.category_id)]
    if payload.supplier_id:
        filters.append("EXISTS (SELECT 1 FROM product_suppliers ps WHERE ps.product_id=p.id AND ps.supplier_id=%s)")
        params.append(str(payload.supplier_id))
    if payload.device_brand_id:
        filters.append(f"({PANEL_BRAND_ID_SQL})=%s")
        params.append(str(payload.device_brand_id))
    if term:
        if normalize_model_alias(term) in {"mechanic", "mecanic"}:
            filters.append("p.name ~* %s")
            params.append("mechanic|mecanic")
        else:
            filters.append("p.name ILIKE %s")
            params.append("%" + term.replace("%", "\\%").replace("_", "\\_") + "%")
    rows = conn.execute(
        f"""WITH RECURSIVE category_scope AS (
               SELECT id FROM product_categories WHERE id=%s AND active=TRUE
               UNION ALL
               SELECT child.id FROM product_categories child
               JOIN category_scope parent ON child.parent_id=parent.id WHERE child.active=TRUE
           )
           SELECT p.id,p.minimum_stock FROM products p
           JOIN category_scope scope ON scope.id=({PANEL_CATEGORY_ID_SQL})
           WHERE {' AND '.join(filters)} ORDER BY p.id {'FOR UPDATE OF p' if lock else ''}""",
        params,
    ).fetchall()
    return rows


@app.post("/api/inventory/minimum-bulk/preview")
def preview_minimum_stock_bulk(payload: MinimumStockBulkIn):
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Ajuste em lote ainda não disponível no catálogo operacional")
    with db() as conn:
        rows = _minimum_bulk_rows(conn, payload)
    target = payload.minimum_stock
    return {"matched_count": len(rows),
            "change_count": sum(Decimal(str(row["minimum_stock"] or 0)) != target for row in rows),
            "minimum_stock": str(target)}


@app.post("/api/inventory/minimum-bulk/apply")
def apply_minimum_stock_bulk(payload: MinimumStockBulkApplyIn):
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Ajuste em lote ainda não disponível no catálogo operacional")
    with db() as conn:
        rows = _minimum_bulk_rows(conn, payload, lock=True)
        if len(rows) != payload.expected_count:
            raise HTTPException(status_code=409, detail="O conjunto mudou desde a prévia. Revise antes de aplicar.")
        changed = [row for row in rows if Decimal(str(row["minimum_stock"] or 0)) != payload.minimum_stock]
        if changed:
            conn.execute(
                "UPDATE products SET minimum_stock=%s,updated_at=now() WHERE id=ANY(%s::uuid[])",
                (payload.minimum_stock, [str(row["id"]) for row in changed]),
            )
            for row in changed:
                conn.execute(
                    """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                       VALUES ('minimum_stock_bulk_updated','product',%s,%s::jsonb)""",
                    (row["id"], json.dumps({
                        "previous_minimum_stock": str(row["minimum_stock"]),
                        "new_minimum_stock": str(payload.minimum_stock),
                        "category_id": str(payload.category_id),
                        "supplier_id": str(payload.supplier_id) if payload.supplier_id else None,
                        "device_brand_id": str(payload.device_brand_id) if payload.device_brand_id else None,
                        "piece_brand": payload.piece_brand,
                    })),
                )
        if rows:
            # A deliberate bulk choice becomes individual, even when its value was already equal.
            conn.execute("DELETE FROM minimum_stock_rule_assignments WHERE product_id=ANY(%s::uuid[])",
                         ([str(row["id"]) for row in rows],))
        category_default_updated = not (payload.supplier_id or payload.device_brand_id or payload.piece_brand.strip())
        if category_default_updated:
            conn.execute(
                "UPDATE product_categories SET minimum_stock_default=%s WHERE id=%s AND active=TRUE",
                (payload.minimum_stock, str(payload.category_id)),
            )
            conn.execute(
                """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                   VALUES ('category_minimum_stock_updated','product_category',%s,%s::jsonb)""",
                (str(payload.category_id), json.dumps({"minimum_stock_default": str(payload.minimum_stock),
                                                       "source": "bulk_minimum_configuration"})),
            )
        conn.commit()
    return {"matched_count": len(rows), "updated_count": len(changed),
            "category_default_updated": category_default_updated,
            "minimum_stock": str(payload.minimum_stock)}


@app.patch("/api/shopping-list/products/{product_id}/inventory")
def update_shopping_product_inventory(product_id: UUID, payload: ShoppingProductInventoryIn, request: Request = None):
    """Record the physical count and optional product-specific reorder point."""
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="A contagem física ainda não está habilitada no catálogo operacional")

    with db() as conn:
        product = conn.execute(
            "SELECT id,name,stock_quantity,minimum_stock,stock_counted_at,updated_at FROM products WHERE id=%s AND active=TRUE FOR UPDATE",
            (str(product_id),),
        ).fetchone()
        if not product:
            raise HTTPException(status_code=404, detail="Produto ativo não encontrado")
        if payload.expected_updated_at is not None and product["updated_at"] != payload.expected_updated_at:
            raise HTTPException(status_code=409, detail="Este produto mudou durante a contagem. Atualize a ficha e confira a quantidade novamente.")
        if payload.wefix_code_review_status == 'confirmed':
            codes = conn.execute("""SELECT ps.supplier_sku FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                WHERE ps.product_id=%s AND lower(btrim(s.name))='wefix'""", (str(product_id),)).fetchall()
            reviewed = ' '.join((payload.wefix_supplier_sku_reviewed or '').split())
            current = ' '.join((codes[0]['supplier_sku'] or '').split()) if len(codes) == 1 else ''
            if not current or reviewed != current:
                raise HTTPException(status_code=409, detail="O código WEFIX mudou ou está indefinido. Confira o código novamente.")
        reserved = _active_reserved_quantity(conn, product_id)
        if Decimal(str(payload.stock_quantity)) < reserved:
            raise HTTPException(
                status_code=409,
                detail=f"A contagem não pode ficar abaixo das {reserved} unidade(s) já reservadas para pedidos.",
            )
        minimum_changed = "minimum_stock" in payload.model_fields_set
        minimum = payload.minimum_stock if minimum_changed else product["minimum_stock"]
        row = conn.execute(
            """UPDATE products
               SET stock_quantity=%s,minimum_stock=%s,stock_counted_at=now(),updated_at=now()
               WHERE id=%s AND active=TRUE
               RETURNING id,product_code,name,stock_quantity,minimum_stock,stock_counted_at,updated_at""",
            (payload.stock_quantity, minimum, str(product_id)),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Produto ativo não encontrado")
        if minimum_changed:
            conn.execute("DELETE FROM minimum_stock_rule_assignments WHERE product_id=%s", (str(product_id),))
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_stock_counted','product',%s,%s)""",
            (str(product_id), json.dumps({
                "stock_quantity": payload.stock_quantity,
                "previous_quantity": str(product["stock_quantity"]) if product.get("stock_counted_at") else None,
                "new_quantity": str(payload.stock_quantity),
                "minimum_stock": str(minimum),
                "actor": _return_refund_actor_name(request) if request else None,
                "actor_user_id": str(request.state.panel_user.get("user_id")) if request and request.state.panel_user.get("user_id") else None,
                "wefix_code_review_status": payload.wefix_code_review_status,
                "wefix_supplier_sku_reviewed": payload.wefix_supplier_sku_reviewed,
                "source_sync_keeps_inventory_fields": True,
            })),
        )
        conn.commit()
    return row


@app.get("/api/inventory/updates")
def list_inventory_updates(
    search: str = Query(default="", max_length=120),
    supplier: str = Query(default="", max_length=120),
    category: str = Query(default="", max_length=120),
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """Stock history from recorded events, without fabricating missing historical values."""
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="A data inicial deve ser anterior à data final")
    filters = ["TRUE"]
    params: list[Any] = []
    if search.strip():
        filters.append("(p.name ILIKE %s OR COALESCE(p.product_code,'') ILIKE %s)")
        pattern = f"%{search.strip()}%"
        params.extend([pattern, pattern])
    if supplier.strip():
        filters.append("EXISTS (SELECT 1 FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id WHERE ps.product_id=p.id AND s.name ILIKE %s)")
        params.append(f"%{supplier.strip()}%")
    if category.strip():
        filters.append("COALESCE(pc.name,'') ILIKE %s")
        params.append(f"%{category.strip()}%")
    if from_date:
        filters.append("h.created_at >= %s")
        params.append(_day_bound(from_date))
    if to_date:
        filters.append("h.created_at < %s")
        params.append(_day_bound(to_date, next_day=True))
    params.extend([limit, offset])
    with db() as conn:
        rows = conn.execute(
            f"""WITH history AS (
              SELECT a.id::text AS id,a.entity_id AS product_id,a.created_at,a.event_type AS kind,
                     COALESCE(a.payload->>'previous_quantity',a.payload->>'previous_stock_quantity') AS previous_quantity,
                     COALESCE(a.payload->>'new_quantity',a.payload->>'stock_quantity',a.payload->>'new_stock_quantity') AS new_quantity,
                     COALESCE(a.payload->>'responsible',a.payload->>'actor',a.payload->>'created_by') AS actor
              FROM audit_events a WHERE a.entity_type='product'
                AND a.event_type IN ('stock_entry_recorded','stock_balance_adjusted','physical_stock_counted',
                  'physical_inventory_count_applied','owner_declared_battery_stock_set','order_stock_outflow')
              UNION ALL
              SELECT r.id::text,COALESCE(r.replacement_product_id,r.product_id),r.stock_effect_applied_at,
                     CASE WHEN r.return_type='devolucao' THEN 'return_stock_in' ELSE 'exchange_stock_out' END,
                     CASE WHEN r.stock_effect_snapshot->>'new_stock_quantity' IS NOT NULL THEN
                       ((r.stock_effect_snapshot->>'new_stock_quantity')::numeric +
                         CASE WHEN r.return_type='devolucao' THEN -r.quantity ELSE r.quantity END)::text END,
                     r.stock_effect_snapshot->>'new_stock_quantity',r.stock_effect_by
              FROM customer_returns r WHERE r.stock_effect_applied_at IS NOT NULL
                AND r.stock_effect_snapshot->>'action' IN ('returned_to_available_stock','replacement_removed_from_available_stock')
            )
            SELECT h.id,h.product_id::text AS product_id,h.created_at,h.kind,h.previous_quantity,h.new_quantity,h.actor,
                   p.product_code,p.name AS product_name,pc.name AS category_name,
                   (SELECT s.name FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                    WHERE ps.product_id=p.id ORDER BY ps.is_primary DESC,s.name LIMIT 1) AS supplier_name,
                   count(*) OVER() AS total
            FROM history h JOIN products p ON p.id=h.product_id
            LEFT JOIN product_categories pc ON pc.id=p.category_id
            WHERE {' AND '.join(filters)} ORDER BY h.created_at DESC,h.id DESC LIMIT %s OFFSET %s""",
            params,
        ).fetchall()
    return {"items": rows, "total": rows[0]["total"] if rows else 0, "limit": limit, "offset": offset}


def _apply_panel_stock_movement(
    conn, *, product_id: UUID | str, action: str, quantity: Decimal, reason: str,
    request: Request | None, admin_confirmation: dict[str, str] | None = None,
):
    """Shared locked stock update and audit path for ordinary and confirmed counts."""
    current = conn.execute(
        "SELECT id,stock_quantity,minimum_stock,stock_counted_at FROM products WHERE id=%s FOR UPDATE",
        (str(product_id),),
    ).fetchone()
    if not current:
        raise HTTPException(status_code=404, detail="Produto não encontrado")
    previous = Decimal(str(current["stock_quantity"] or 0))
    target = previous + quantity if action == "entry" else quantity
    reserved = _active_reserved_quantity(conn, product_id)
    if target < reserved:
        raise HTTPException(
            status_code=409,
            detail=f"O saldo não pode ficar abaixo das {reserved} unidade(s) já reservadas para pedidos.",
        )
    updated = conn.execute(
        """UPDATE products SET stock_quantity=%s,stock_counted_at=now(),updated_at=now()
           WHERE id=%s RETURNING id::text AS id,product_code,name,stock_quantity,minimum_stock,stock_counted_at""",
        (target, str(product_id)),
    ).fetchone()
    audit_payload = {
        "action": action,
        "quantity": str(quantity),
        "previous_quantity": str(previous) if current.get("stock_counted_at") else None,
        "new_quantity": str(target),
        "actor": _return_refund_actor_name(request) if request else None,
        "actor_user_id": str(request.state.panel_user.get("user_id")) if request and request.state.panel_user.get("user_id") else None,
        "reason": reason,
        "commercial_fields_unchanged": True,
    }
    if admin_confirmation:
        audit_payload.update({
            "admin_confirmed": True,
            "admin_user_id": admin_confirmation["id"],
        })
    conn.execute(
        """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
           VALUES (%s,'product',%s,%s::jsonb)""",
        (
            "stock_entry_recorded" if action == "entry" else "stock_balance_adjusted",
            str(product_id),
            json.dumps(audit_payload, ensure_ascii=False),
        ),
    )
    return updated


@app.post("/api/products/{product_id}/stock-movements")
def record_product_stock_movement(product_id: str, payload: ProductStockMovementIn, request: Request = None):
    _invalidate_product_caches()
    """Change only internal inventory; this endpoint never changes price or availability."""
    quantity = payload.quantity
    if payload.action == "entry" and quantity <= 0:
        raise HTTPException(status_code=422, detail="A quantidade da entrada deve ser maior que zero")
    reason = " ".join((payload.reason or "").split()) or (
        "Entrada de estoque pelo painel" if payload.action == "entry" else "Atualização de saldo pelo painel"
    )

    if operational_catalog.configured():
        try:
            return operational_catalog.record_stock_movement(
                product_id, action=payload.action, quantity=quantity, reason=reason
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Código de produto inválido") from exc

    with db() as conn:
        updated = _apply_panel_stock_movement(
            conn, product_id=product_id, action=payload.action, quantity=quantity,
            reason=reason, request=request,
        )
        conn.commit()
    return updated


@app.post("/api/products/{product_id}/stock-movements/admin-confirmed")
def admin_confirmed_product_stock_count(
    product_id: UUID, payload: AdminConfirmedStockCountIn, request: Request,
):
    _invalidate_product_caches()
    """Count one product after one-shot admin reauthentication; no session/permission mutation."""
    if not (_panel_has(request, "orders:create") or _panel_can_manage_stock(request)):
        raise HTTPException(status_code=403, detail="Seu nível de acesso não permite esta operação")
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="A contagem confirmada deve usar a fonte de estoque do painel")
    reason = " ".join((payload.reason or "").split()) or "Contagem conferida na Venda Rápida"
    with db() as conn:
        admin_confirmation = _verify_admin_confirmation_credentials(
            conn, request, payload.admin_username, payload.admin_password.get_secret_value(),
        )
        updated = _apply_panel_stock_movement(
            conn, product_id=product_id, action="set_balance", quantity=payload.quantity,
            reason=reason, request=request, admin_confirmation=admin_confirmation,
        )
        availability = _order_stock_availability(conn, [str(product_id)]).get(str(product_id))
        if not availability or availability["stock_available_for_sale"] is None:
            raise HTTPException(status_code=409, detail="Não foi possível confirmar o saldo disponível")
        conn.commit()
    return {
        "product_id": str(product_id),
        "stock_quantity": str(updated["stock_quantity"]),
        "stock_counted_at": updated["stock_counted_at"],
        "available_for_sale": str(availability["stock_available_for_sale"]),
    }

def normalize_inventory_code(value: str, identifier_type: str) -> tuple[str, str]:
    """Keep QR payloads case-sensitive; normalize scanner whitespace on barcodes."""
    raw = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not raw or len(raw) > 500:
        raise HTTPException(status_code=422, detail="Informe um código de barras ou QR válido")
    normalized = raw.casefold() if identifier_type == "barcode" else raw
    if not normalized:
        raise HTTPException(status_code=422, detail="Informe um código de barras ou QR válido")
    return raw, normalized


def _physical_inventory_block_operational_catalog() -> None:
    """Keep physical counts on the panel database even when the catalog adapter is enabled.

    The operational catalog is consulted for catalog-facing views only. Physical
    counts, their approval workflow and audit trail are intentionally stored in
    the dedicated panel database; enabling the read-only catalog adapter must
    not disable stock work on a phone.
    """
    return None


def _update_wefix_code(
    session_id: UUID | None,
    product_id: UUID,
    payload: WefixSupplierCodeIn,
    request: Request,
):
    """Manage only the WEFIX supplier code for an item in an open count; never changes stock."""
    _physical_inventory_block_operational_catalog()
    if not any(_panel_has(request, permission) for permission in (
        "inventory:stock.manage", "inventory:inventory.manage", "inventory:products.manage", "inventory:suppliers.manage"
    )):
        raise HTTPException(status_code=403, detail="Sem permissão para gerenciar códigos de fornecedor")

    supplier_sku = " ".join((payload.supplier_sku or "").split()) or None
    normalized_sku = re.sub(r"[^A-Z0-9]", "", supplier_sku.upper()) if supplier_sku else ""
    with db() as conn:
        session = {"responsible": ""}
        if session_id is not None:
            session = conn.execute(
            "SELECT id,status,responsible FROM physical_inventory_sessions WHERE id=%s FOR UPDATE",
            (str(session_id),),
            ).fetchone()
            if not session:
                raise HTTPException(status_code=404, detail="Conferência física não encontrada")
            if session["status"] != "open":
                raise HTTPException(status_code=409, detail="O código só pode ser gerenciado durante uma conferência aberta")
            item = conn.execute(
            "SELECT 1 FROM physical_inventory_session_items WHERE session_id=%s AND product_id=%s FOR UPDATE",
            (str(session_id), str(product_id)),
            ).fetchone()
            if not item:
                raise HTTPException(status_code=404, detail="Produto não pertence a esta conferência")
        product = conn.execute(
            """SELECT p.id::text AS id,p.product_code,p.name,
                      (EXISTS(SELECT 1 FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                              WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix')
                       OR p.name ILIKE '%%wefix%%'
                       OR EXISTS(SELECT 1 FROM quality_levels q WHERE q.id=p.quality_level_id AND q.name ILIKE '%%wefix%%')
                       OR EXISTS(SELECT 1 FROM manufacturers m WHERE m.id=p.manufacturer_id AND m.name ILIKE '%%wefix%%')) AS is_wefix,
                      (SELECT count(*)::int FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                       WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix') AS wefix_supplier_link_count,
                      CASE WHEN (SELECT count(*) FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                                 WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix')=1
                           THEN (SELECT ps.supplier_sku FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                                 WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix' LIMIT 1)
                           ELSE NULL END AS old_supplier_sku,
                      (SELECT ps.supplier_id::text FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                       WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix' ORDER BY ps.is_primary DESC LIMIT 1) AS existing_supplier_id
               FROM products p WHERE p.id=%s AND p.active=TRUE FOR UPDATE""",
            (str(product_id),),
        ).fetchone()
        if not product:
            raise HTTPException(status_code=404, detail="Produto ativo não encontrado")
        if not product["is_wefix"]:
            raise HTTPException(status_code=409, detail="Este produto não está identificado como WEFIX; confira o fornecedor na ficha antes de alterar o código")
        if product["wefix_supplier_link_count"] > 1:
            raise HTTPException(status_code=409, detail="O produto tem vários vínculos WEFIX. Revise os vínculos na ficha do produto antes de gerenciar o código.")

        if product["existing_supplier_id"]:
            supplier_id = str(product["existing_supplier_id"])
        else:
            supplier_rows = conn.execute(
                "SELECT id::text AS id FROM suppliers WHERE lower(btrim(name))='wefix' AND active=TRUE ORDER BY id LIMIT 2"
            ).fetchall()
            if len(supplier_rows) != 1:
                raise HTTPException(status_code=409, detail="Não foi possível identificar um único fornecedor WEFIX ativo no cadastro")
            supplier_id = str(supplier_rows[0]["id"])

        matches = []
        matches_fingerprint = None
        if normalized_sku:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s),hashtext(%s))",
                ("wefix", normalized_sku),
            )
            matches = conn.execute(
                """SELECT DISTINCT p.id::text AS id,p.product_code,p.name
                   FROM product_suppliers ps JOIN products p ON p.id=ps.product_id
                   JOIN suppliers s ON s.id=ps.supplier_id
                   WHERE lower(btrim(s.name))='wefix' AND ps.product_id<>%s
                     AND regexp_replace(upper(btrim(COALESCE(ps.supplier_sku,''))),'[^A-Z0-9]','','g')=%s
                   ORDER BY p.name,p.product_code LIMIT 20""",
                (str(product_id), normalized_sku),
            ).fetchall()
            if matches:
                matches_fingerprint = hashlib.sha256(
                    ",".join(sorted(str(match["id"]) for match in matches)).encode("utf-8")
                ).hexdigest()
            if matches and (not payload.confirm_shared_code or payload.confirmed_matches_fingerprint != matches_fingerprint):
                return {"requires_confirmation": True, "supplier_sku": supplier_sku,
                        "matches": matches, "matches_fingerprint": matches_fingerprint, "stock_changed": False}

        actor, actor_id, actor_verified = _inventory_count_actor(request, session["responsible"])
        if product["existing_supplier_id"]:
            conn.execute(
                "UPDATE product_suppliers SET supplier_sku=%s,updated_at=now() WHERE product_id=%s AND supplier_id=%s",
                (supplier_sku, str(product_id), supplier_id),
            )
        elif supplier_sku:
            conn.execute(
                """INSERT INTO product_suppliers(product_id,supplier_id,is_primary,supplier_sku)
                   SELECT %s,%s,NOT EXISTS(SELECT 1 FROM product_suppliers current
                     WHERE current.product_id=%s AND current.is_primary),%s
                   ON CONFLICT(product_id,supplier_id) DO UPDATE SET supplier_sku=EXCLUDED.supplier_sku""",
                (str(product_id), supplier_id, str(product_id), supplier_sku),
            )
        event_type = "wefix_supplier_code_updated" if (product["old_supplier_sku"] or None) != supplier_sku else "wefix_supplier_code_reviewed"
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES (%s,'product',%s,%s::jsonb)""",
            (event_type, str(product_id), json.dumps({
                "session_id": str(session_id) if session_id else None, "product_code": product["product_code"],
                "supplier_id": supplier_id, "old_supplier_sku": product["old_supplier_sku"],
                "new_supplier_sku": supplier_sku, "reason": payload.reason,
                "actor": actor, "actor_user_id": actor_id, "actor_authenticated": actor_verified,
                "stock_changed": False,
            })),
        )
        conn.commit()
    return {"product_id": str(product_id), "supplier_sku": supplier_sku,
            "shared_code_matches": len(matches), "stock_changed": False}


@app.patch("/api/inventory/sessions/{session_id}/items/{product_id}/wefix-code")
def update_physical_inventory_wefix_code(session_id: UUID, product_id: UUID, payload: WefixSupplierCodeIn, request: Request):
    return _update_wefix_code(session_id, product_id, payload, request)


@app.patch("/api/inventory/products/{product_id}/wefix-code")
def update_direct_wefix_code(product_id: UUID, payload: WefixSupplierCodeIn, request: Request):
    return _update_wefix_code(None, product_id, payload, request)


@app.get("/api/inventory/products/{product_id}/wefix-code")
def get_direct_wefix_code(product_id: UUID, request: Request):
    if not any(_panel_has(request, permission) for permission in (
        "inventory:stock.manage", "inventory:inventory.manage", "inventory:products.manage", "inventory:suppliers.manage"
    )):
        raise HTTPException(status_code=403, detail="Sem permissão para consultar o código")
    with db() as conn:
        row = conn.execute("""SELECT p.id::text AS id,p.name,p.product_code,
          (EXISTS(SELECT 1 FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
             WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix') OR p.name ILIKE '%%wefix%%'
           OR EXISTS(SELECT 1 FROM quality_levels q WHERE q.id=p.quality_level_id AND q.name ILIKE '%%wefix%%')
           OR EXISTS(SELECT 1 FROM manufacturers m WHERE m.id=p.manufacturer_id AND m.name ILIKE '%%wefix%%')) AS is_wefix,
          (SELECT count(*)::int FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
             WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix') AS link_count,
          CASE WHEN (SELECT count(*) FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
             WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix')=1 THEN
             (SELECT ps.supplier_sku FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
              WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix' LIMIT 1) ELSE NULL END AS supplier_sku
          FROM products p WHERE p.id=%s AND p.active=TRUE""", (str(product_id),)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Produto ativo não encontrado")
    return {**row, "can_manage": any(_panel_has(request, permission) for permission in (
        "inventory:stock.manage", "inventory:inventory.manage", "inventory:products.manage", "inventory:suppliers.manage"))}


@app.patch("/api/inventory/products/{product_id}/minimum-stock")
def update_physical_inventory_minimum_stock(product_id: UUID, payload: PhysicalInventoryMinimumStockIn):
    """Save only the individual reorder point; counted stock still needs review."""
    _physical_inventory_block_operational_catalog()
    with db() as conn:
        row = conn.execute(
            """UPDATE products
               SET minimum_stock=%s,updated_at=now()
               WHERE id=%s AND active=TRUE AND (%s::timestamptz IS NULL OR updated_at=%s)
               RETURNING id::text AS id,product_code,name,minimum_stock::text AS minimum_stock,updated_at""",
            (payload.minimum_stock, str(product_id), payload.expected_updated_at, payload.expected_updated_at),
        ).fetchone()
        if not row:
            if payload.expected_updated_at and conn.execute("SELECT 1 FROM products WHERE id=%s AND active", (product_id,)).fetchone():
                raise HTTPException(status_code=409, detail="O estoque mudou. Reabra a lista e confira o mínimo.")
            raise HTTPException(status_code=404, detail="Produto ativo não encontrado")
        conn.execute("DELETE FROM minimum_stock_rule_assignments WHERE product_id=%s", (str(product_id),))
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_minimum_updated','product',%s,%s::jsonb)""",
            (str(product_id), json.dumps({
                "minimum_stock": str(payload.minimum_stock),
                "stock_quantity_unchanged": True,
                "commercial_fields_unchanged": True,
            })),
        )
        conn.commit()
    return row


@app.get("/api/inventory/staff")
def physical_inventory_staff():
    with db() as conn:
        return conn.execute("""SELECT u.id::text AS id,u.display_name
            FROM panel_users u JOIN panel_access_levels l ON l.id=u.access_level_id
            LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
            WHERE u.active AND l.active AND cp.archived_at IS NULL AND cp.deleted_at IS NULL
            ORDER BY lower(u.display_name),u.id""").fetchall()


@app.get("/api/inventory/suppliers")
def physical_inventory_suppliers():
    with db() as conn:
        return conn.execute("""SELECT DISTINCT s.id::text AS id,s.name FROM suppliers s
            JOIN product_suppliers ps ON ps.supplier_id=s.id
            JOIN products p ON p.id=ps.product_id
            WHERE s.active AND p.active ORDER BY s.name""").fetchall()


@app.get("/api/inventory/overview")
def physical_inventory_overview(group_by: Literal["category", "supplier", "brand", "quality", "model"] = "category"):
    """Summarize active catalog stock, without presenting uncounted products as confirmed zero."""
    _physical_inventory_block_operational_catalog()
    dimensions = {
        "category": "base.category", "supplier": "base.supplier", "brand": "base.brand",
        "quality": "base.quality", "model": "COALESCE(dm.name,'Não informado')",
    }
    model_join = "LEFT JOIN product_device_models pdm ON pdm.product_id=base.id LEFT JOIN device_models dm ON dm.id=pdm.device_model_id" if group_by == "model" else ""
    base = f"""WITH RECURSIVE category_tree AS (
        SELECT id,parent_id,name,name::text AS path FROM product_categories WHERE parent_id IS NULL
        UNION ALL SELECT c.id,c.parent_id,c.name,(t.path || ' / ' || c.name)::text
        FROM product_categories c JOIN category_tree t ON t.id=c.parent_id
    ), base AS (
        SELECT p.id,p.stock_quantity,p.stock_counted_at,
               COALESCE(ct.path,'Não informado') AS category,COALESCE(b.name,'Não informado') AS brand,
               COALESCE(q.name,'Não informado') AS quality,COALESCE(s.name,'Não informado') AS supplier
        FROM products p LEFT JOIN category_tree ct ON ct.id=({PANEL_CATEGORY_ID_SQL})
        LEFT JOIN brands b ON b.id=({PANEL_BRAND_ID_SQL})
        LEFT JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL})
        LEFT JOIN LATERAL (SELECT s.name FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
            WHERE ps.product_id=p.id ORDER BY ps.is_primary DESC,lower(s.name) LIMIT 1) s ON TRUE
        WHERE p.active=TRUE
    )"""
    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        totals = conn.execute(base + """ SELECT count(*)::int AS products,
            count(*) FILTER (WHERE stock_counted_at IS NULL)::int AS uncounted,
            COALESCE(sum(stock_quantity) FILTER (WHERE stock_counted_at IS NOT NULL),0)::text AS known_units
            FROM base""").fetchone()
        rows = conn.execute(base + f""" SELECT label,count(*)::int AS products,
            count(*) FILTER (WHERE stock_counted_at IS NULL)::int AS uncounted,
            COALESCE(sum(stock_quantity) FILTER (WHERE stock_counted_at IS NOT NULL),0)::text AS known_units
            FROM (SELECT DISTINCT base.id,base.stock_quantity,base.stock_counted_at,
                         {dimensions[group_by]} AS label FROM base {model_join}) grouped
            GROUP BY label ORDER BY lower(label)""").fetchall()
    return {"group_by": group_by, "totals": totals, "groups": rows}


@app.get("/api/inventory/items")
def physical_inventory_items(
    search: str = Query(default="", max_length=180),
    category_id: UUID | None = None,
    supplier_id: UUID | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    group_by: Literal["", "category", "supplier", "brand", "quality", "model"] = "",
    group_label: str = Query(default="", max_length=250),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """Browse products and their latest recorded count without changing a session or balance."""
    _physical_inventory_block_operational_catalog()
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="A data inicial deve ser anterior à data final")
    filters = ["p.active=TRUE"]
    params: list[Any] = []
    if search.strip():
        filters.append("(p.name ILIKE %s OR COALESCE(p.product_code,'') ILIKE %s)")
        params.extend([f"%{search.strip()}%", f"%{search.strip()}%"])
    if category_id:
        filters.append("(%s::uuid=ANY(ct.path_ids) OR EXISTS (SELECT 1 FROM product_category_links pcl JOIN category_tree secondary ON secondary.id=pcl.category_id WHERE pcl.product_id=p.id AND %s::uuid=ANY(secondary.path_ids)))")
        params.extend([category_id, category_id])
    if supplier_id:
        filters.append("EXISTS (SELECT 1 FROM product_suppliers ps WHERE ps.product_id=p.id AND ps.supplier_id=%s)")
        params.append(supplier_id)
    labels = {"category": "COALESCE(ct.path,'Não informado')", "supplier": "COALESCE(s.name,'Não informado')",
              "brand": "COALESCE(b.name,'Não informado')", "quality": "COALESCE(q.name,'Não informado')"}
    if group_by and group_label:
        if group_by == 'model':
            filters.append("""(EXISTS (SELECT 1 FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                              WHERE pdm.product_id=p.id AND dm.name=%s) OR
                              (%s='Não informado' AND NOT EXISTS (SELECT 1 FROM product_device_models pdm WHERE pdm.product_id=p.id)))""")
            params.extend([group_label, group_label])
        else:
            filters.append(f"{labels[group_by]}=%s")
            params.append(group_label)
    if from_date:
        filters.append("last_count.counted_at >= %s")
        params.append(_day_bound(from_date))
    if to_date:
        filters.append("last_count.counted_at < %s")
        params.append(_day_bound(to_date, next_day=True))
    base = f"""WITH RECURSIVE category_tree AS (
        SELECT id,parent_id,name,name::text AS path,ARRAY[id] AS path_ids FROM product_categories WHERE parent_id IS NULL
        UNION ALL SELECT c.id,c.parent_id,c.name,(t.path || ' / ' || c.name)::text,t.path_ids || c.id
        FROM product_categories c JOIN category_tree t ON t.id=c.parent_id
    )
    SELECT p.id::text AS id,p.product_code,p.name,COALESCE(ct.path,'Não informado') AS category,
        COALESCE(s.name,'Não informado') AS supplier,
        COALESCE((SELECT string_agg(supplier.name, ', ' ORDER BY ps.is_primary DESC,lower(supplier.name))
            FROM product_suppliers ps JOIN suppliers supplier ON supplier.id=ps.supplier_id
            WHERE ps.product_id=p.id),'Não informado') AS supplier_names,
        CASE WHEN p.stock_counted_at IS NOT NULL THEN p.stock_quantity::text END AS stock_quantity,
        p.stock_counted_at::text AS stock_counted_at,last_count.counted_quantity::text AS counted_quantity,
        last_count.counted_at::text AS counted_at,last_count.counted_by,last_count.session_code,last_count.session_status
    FROM products p LEFT JOIN category_tree ct ON ct.id=({PANEL_CATEGORY_ID_SQL})
    LEFT JOIN brands b ON b.id=({PANEL_BRAND_ID_SQL}) LEFT JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL})
    LEFT JOIN LATERAL (SELECT supplier.name FROM product_suppliers ps JOIN suppliers supplier ON supplier.id=ps.supplier_id
        WHERE ps.product_id=p.id ORDER BY ps.is_primary DESC,lower(supplier.name) LIMIT 1) s ON TRUE
    LEFT JOIN LATERAL (SELECT i.counted_quantity,i.counted_at,i.counted_by,session.session_code,session.status AS session_status
        FROM physical_inventory_session_items i JOIN physical_inventory_sessions session ON session.id=i.session_id
        WHERE i.product_id=p.id AND i.counted_at IS NOT NULL
        ORDER BY i.counted_at DESC,i.session_id DESC LIMIT 1) last_count ON TRUE
    WHERE {' AND '.join(filters)}"""
    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        total = conn.execute("SELECT count(*)::int AS total FROM (" + base + ") matching", params).fetchone()['total']
        rows = conn.execute(base + " ORDER BY last_count.counted_at DESC NULLS LAST,p.name,p.id LIMIT %s OFFSET %s", [*params, limit, offset]).fetchall()
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


@app.get("/api/inventory/sessions/setup-facets")
def get_physical_inventory_setup_facets(
    category_id: UUID | None = None,
    handset_brand_id: UUID | None = None,
    handset_model_id: UUID | None = None,
    handset_model_family: str | None = Query(default=None, max_length=180),
    quality_level_id: UUID | None = None,
    frame_type: Literal["com_aro", "sem_aro"] | None = None,
    supplier_id: UUID | None = None,
):
    """Return only options represented by active products in the chosen count scope."""
    _physical_inventory_block_operational_catalog()
    # FastAPI resolves Query to a string at runtime. Keeping the direct-call
    # fallback explicit lets the focused route tests exercise the same default
    # path without treating FastAPI's Query metadata as a model family.
    family_key = inventory_model_family_key(handset_model_family if isinstance(handset_model_family, str) else None)
    if handset_model_id and family_key:
        raise HTTPException(status_code=422, detail="Escolha um modelo exato ou uma faixa de modelo, não os dois")
    if family_key and not handset_brand_id:
        raise HTTPException(status_code=422, detail="Escolha o fabricante antes de selecionar a faixa de modelo")
    scope = {
        "active": True,
        "category_id": str(category_id) if category_id else None,
        "brand_id": str(handset_brand_id) if handset_brand_id else None,
        "model_id": str(handset_model_id) if handset_model_id else None,
        "quality_level_id": str(quality_level_id) if quality_level_id else None,
        "frame_type": frame_type,
        "supplier_id": str(supplier_id) if supplier_id else None,
    }
    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        available_categories = product_facet_rows(
            conn,
            """SELECT DISTINCT c.id
               FROM products p
               JOIN category_coverage cc ON cc.product_id=p.id
               JOIN category_tree c ON c.id=cc.category_id""",
            {"active": True},
            extra_clauses=["c.depth>0"],
        )
        brands = product_facet_rows(
            conn,
            f"""SELECT DISTINCT b.id,b.name
               FROM products p
               JOIN brands b ON b.active=TRUE AND (({PANEL_BRAND_ID_SQL})=b.id OR EXISTS (
                   SELECT 1 FROM product_device_models pdm
                   JOIN device_models dm ON dm.id=pdm.device_model_id
                   WHERE pdm.product_id=p.id AND dm.brand_id=b.id))""",
            scope,
            excluded={"brand_id"},
        )
        models = sort_device_models_for_inventory(product_facet_rows(
            conn,
            """SELECT DISTINCT dm.id,dm.name,b.id AS brand_id,b.name AS brand_name,
                       count(*) OVER (PARTITION BY dm.id)::int AS variation_count,
                      COALESCE((SELECT jsonb_agg(a.alias ORDER BY a.alias)
                                FROM device_model_aliases a WHERE a.device_model_id=dm.id),'[]'::jsonb) AS aliases
               FROM products p
               JOIN product_device_models pdm ON pdm.product_id=p.id
               JOIN device_models dm ON dm.id=pdm.device_model_id AND dm.active=TRUE
               JOIN brands b ON b.id=dm.brand_id AND b.active=TRUE""",
            scope,
            excluded={"model_id", "model_ids"},
        ))
        model_families = group_inventory_model_families(models)
        if family_key:
            selected_family = next((item for item in model_families
                                    if item["key"] == family_key and item["brand_id"] == str(handset_brand_id)), None)
            if not selected_family:
                raise HTTPException(status_code=422, detail="A faixa de modelo não existe para o fabricante selecionado")
            scope["model_id"] = None
            scope["model_ids"] = selected_family["model_ids"]
        quality_levels = product_facet_rows(
            conn,
            f"""SELECT DISTINCT q.id,q.name
               FROM products p
               JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL}) AND q.active=TRUE""",
            scope,
            excluded={"quality_level_id"},
        )
        frame_types = product_facet_rows(
            conn,
            f"SELECT DISTINCT {PANEL_EFFECTIVE_FRAME_SQL} AS value FROM products p",
            scope,
            excluded={"frame_type"},
            extra_clauses=[f"({PANEL_EFFECTIVE_FRAME_SQL}) IN ('com_aro','sem_aro')"],
        )
        clauses, params = product_filter_parts(scope)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        total = conn.execute(
            f"{PRODUCT_FACET_CTES}\nSELECT count(DISTINCT p.id)::int AS total FROM products p{where}",
            params,
        ).fetchone()
    return {
        "available_category_ids": [str(item["id"]) for item in available_categories],
        "brands": brands,
        "models": models,
        "model_families": [{
            "value": item["key"],
            "name": item["name"],
            "brand_id": item["brand_id"],
            "brand_name": item["brand_name"],
            "variation_count": item["variation_count"],
            "raw_model_count": item["raw_model_count"],
        } for item in model_families],
        "quality_levels": quality_levels,
        "frame_types": frame_types,
        "total": int((total or {}).get("total") or 0),
    }


@app.get("/api/inventory/physical-count-settings")
def get_physical_inventory_settings():
    with db() as conn:
        settings = conn.execute(
            """SELECT mobile_requires_approval,updated_at::text AS updated_at,updated_by
               FROM panel_physical_inventory_settings WHERE singleton=TRUE"""
        ).fetchone()
    if not settings:
        raise HTTPException(status_code=503, detail="A configuração da contagem móvel ainda não foi instalada")
    return settings


@app.put("/api/inventory/physical-count-settings")
def save_physical_inventory_settings(payload: PhysicalInventorySettingsIn, request: Request):
    if payload.mobile_requires_approval:
        raise HTTPException(status_code=422, detail="A contagem agora atualiza o estoque ao concluir; aprovação adicional não está disponível")
    user = getattr(request.state, "panel_user", {}) or {}
    actor = str(user.get("display_name") or user.get("username") or "Administração")[:180]
    with db() as conn:
        settings = conn.execute(
            """UPDATE panel_physical_inventory_settings
               SET mobile_requires_approval=%s,updated_by=%s,updated_at=now()
               WHERE singleton=TRUE
               RETURNING mobile_requires_approval,updated_at::text AS updated_at,updated_by""",
            (payload.mobile_requires_approval, actor),
        ).fetchone()
        if not settings:
            raise HTTPException(status_code=503, detail="A configuração da contagem móvel ainda não foi instalada")
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_settings_updated','panel_physical_inventory_settings','default',%s::jsonb)""",
            (json.dumps({"mobile_requires_approval": payload.mobile_requires_approval, "updated_by": actor}),),
        )
        conn.commit()
    return settings


@app.post("/api/inventory/sessions")
def create_physical_inventory_session(payload: PhysicalInventorySessionIn, request: Request):
    """Create a count scope; applying a completed count needs no second approval."""
    _physical_inventory_block_operational_catalog()
    responsible = " ".join(payload.responsible.split())
    if len(responsible) < 2:
        raise HTTPException(status_code=422, detail="Informe o nome de quem fará a conferência")
    panel_user = getattr(request.state, "panel_user", {}) or {}
    key_digest = request_digest = None
    if payload.idempotency_key:
        actor = panel_user.get("user_id") or panel_user.get("username")
        if not actor:
            raise HTTPException(status_code=403, detail="Identidade do usu\u00e1rio indispon\u00edvel para criar confer\u00eancia")
        key_digest = hashlib.sha256(str(payload.idempotency_key).encode("utf8")).hexdigest()
        canonical = {"actor": str(actor), "payload": payload.model_dump(mode="json", exclude={"idempotency_key"})}
        request_digest = hashlib.sha256(str(payload.idempotency_key).encode("utf8") + b"\0" + json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf8")).hexdigest()
    requires_approval = False
    selected_ids = list(dict.fromkeys(str(item) for item in payload.product_ids))
    if not any((payload.all_products, payload.category_id, payload.supplier_id, payload.handset_brand_id, payload.handset_model_id, payload.handset_model_family,
                payload.quality_level_id, payload.frame_type, selected_ids, payload.source_session_id)):
        raise HTTPException(status_code=422, detail="Escolha uma categoria, fabricante, modelo, qualidade ou produtos para inventariar")

    category_id = str(payload.category_id) if payload.category_id else None
    brand_id = str(payload.handset_brand_id) if payload.handset_brand_id else None
    model_id = str(payload.handset_model_id) if payload.handset_model_id else None
    model_family_key = inventory_model_family_key(payload.handset_model_family)
    model_family: str | None = None
    if model_id and model_family_key:
        raise HTTPException(status_code=422, detail="Escolha um modelo exato ou uma faixa de modelo, não os dois")
    if model_family_key and not brand_id:
        raise HTTPException(status_code=422, detail="Escolha o fabricante antes de selecionar a faixa de modelo")
    quality_id = str(payload.quality_level_id) if payload.quality_level_id else None
    supplier_id = str(payload.supplier_id) if payload.supplier_id else None
    frame_type = payload.frame_type
    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('atual-pecas-inventory-session-create',0))")
        if key_digest:
            existing = conn.execute(
                """SELECT s.id::text AS id,s.session_code,s.title,s.status,s.responsible,
                          s.scheduled_for::text AS scheduled_for,s.created_at::text AS created_at,
                          s.started_at::text AS started_at,s.requires_approval,s.scope,
                          (SELECT count(*)::int FROM physical_inventory_session_items i WHERE i.session_id=s.id) AS item_count,
                          (SELECT count(*)::int FROM physical_inventory_session_items i WHERE i.session_id=s.id AND i.counted_quantity IS NOT NULL) AS counted_count,
                          (SELECT count(*)::int FROM physical_inventory_session_items i WHERE i.session_id=s.id AND i.counted_quantity IS NULL) AS pending_count
                   FROM physical_inventory_sessions s
                   WHERE s.scope->'creation_idempotency'->>'key_sha256'=%s LIMIT 2""", (key_digest,),
            ).fetchall()
            if len(existing) > 1:
                raise HTTPException(status_code=409, detail="Identificador de tentativa amb\u00edguo; contate o administrador")
            if existing:
                replay = existing[0]
                recorded = (replay.get("scope") or {}).get("creation_idempotency") or {}
                if not secrets_compare(str(recorded.get("request_sha256") or ""), request_digest):
                    raise HTTPException(status_code=409, detail="Identificador de tentativa j\u00e1 usado com outros dados")
                return {**replay, "source_session_code": recorded.get("source_session_code"), "idempotency_replayed": True}
        staff_names: dict[str, str] = {}
        for role, user_id in (("responsible", payload.responsible_user_id), ("supervisor", payload.supervisor_user_id)):
            if user_id:
                member = conn.execute("""SELECT u.display_name FROM panel_users u
                    JOIN panel_access_levels l ON l.id=u.access_level_id
                    LEFT JOIN panel_collaborator_profiles cp ON cp.user_id=u.id
                    WHERE u.id=%s AND u.active AND l.active AND cp.archived_at IS NULL AND cp.deleted_at IS NULL""", (str(user_id),)).fetchone()
                if not member:
                    raise HTTPException(status_code=422, detail="Colaborador selecionado não está ativo")
                staff_names[role] = member["display_name"]
        if payload.responsible_user_id:
            responsible = staff_names["responsible"]
        source_session_id = str(payload.source_session_id) if payload.source_session_id else None
        source_session_code: str | None = None
        source_product_ids: list[str] | None = None
        source_scope: dict[str, Any] = {}
        if source_session_id:
            source_session = conn.execute(
                "SELECT session_code,status,scope FROM physical_inventory_sessions WHERE id=%s FOR SHARE",
                (source_session_id,),
            ).fetchone()
            if not source_session:
                raise HTTPException(status_code=404, detail="A conferência de origem não foi encontrada")
            if source_session["status"] not in ("approved", "rejected", "cancelled", "completed"):
                raise HTTPException(status_code=409, detail="Só é possível recontar uma conferência encerrada")
            if not payload.recount_mode:
                raise HTTPException(status_code=422, detail="Escolha o escopo da recontagem")
            source_session_code = source_session["session_code"]
            source_scope = source_session.get("scope") or {}
            if isinstance(source_scope, str):
                try:
                    source_scope = json.loads(source_scope)
                except (TypeError, ValueError):
                    source_scope = {}
            source_product_ids = [
                str(item["product_id"])
                for item in conn.execute(
                    "SELECT product_id::text AS product_id FROM physical_inventory_session_items WHERE session_id=%s",
                    (source_session_id,),
                ).fetchall()
            ]
            if not source_product_ids:
                raise HTTPException(status_code=409, detail="A conferência de origem não contém itens para recontar")
            if payload.recount_mode == "all":
                # The source session's product IDs are the exact frozen scope.
                # Do not re-evaluate its old category/model filters against today's catalog.
                category_id = brand_id = model_id = None
                model_family_key = ""
                quality_id = None
                supplier_id = None
                frame_type = None
                selected_ids = []
            elif payload.recount_mode == "category" and not category_id:
                raise HTTPException(status_code=422, detail="Selecione a família de peças para recontar")
            elif payload.recount_mode == "brand" and not brand_id:
                raise HTTPException(status_code=422, detail="Selecione o fabricante para recontar")
            elif payload.recount_mode == "model_family" and not (brand_id and model_family_key):
                raise HTTPException(status_code=422, detail="Selecione a família e o fabricante do aparelho")
        model_ids: list[str] = []
        if model_id:
            model = conn.execute(
                "SELECT id,brand_id FROM device_models WHERE id=%s AND active=TRUE",
                (model_id,),
            ).fetchone()
            if not model or (brand_id and str(model["brand_id"]) != brand_id):
                raise HTTPException(status_code=422, detail="O modelo não existe ou não corresponde ao fabricante selecionado")
            model_ids = [model_id]
        elif model_family_key:
            family_models = conn.execute(
                "SELECT id::text AS id,brand_id::text AS brand_id,name FROM device_models WHERE brand_id=%s AND active=TRUE",
                (brand_id,),
            ).fetchall()
            family = next((item for item in group_inventory_model_families(family_models)
                           if item["key"] == model_family_key), None)
            if not family:
                raise HTTPException(status_code=422, detail="A faixa de modelo não existe para o fabricante selecionado")
            model_ids = family["model_ids"]
            model_family = family["name"]
        products = conn.execute(
            f"""WITH RECURSIVE category_scope(id) AS (
                   SELECT id FROM product_categories WHERE id=%s::uuid AND active=TRUE
                   UNION ALL
                   SELECT child.id FROM product_categories child
                   JOIN category_scope parent ON child.parent_id=parent.id WHERE child.active=TRUE
               ), category_tree AS (
                   SELECT id,parent_id,name,name::text AS path FROM product_categories WHERE parent_id IS NULL
                   UNION ALL
                   SELECT child.id,child.parent_id,child.name,(parent.path || ' / ' || child.name)::text
                   FROM product_categories child JOIN category_tree parent ON child.parent_id=parent.id
               ), product_category_assignments AS (
                   SELECT p.id AS product_id,({PANEL_CATEGORY_ID_SQL}) AS category_id
                   FROM products p WHERE ({PANEL_CATEGORY_ID_SQL}) IS NOT NULL
                   UNION
                   SELECT pcl.product_id,pcl.category_id FROM product_category_links pcl
               )
               SELECT p.id,p.stock_quantity,p.stock_counted_at,
                      jsonb_build_object(
                        'inventory_snapshot_version',2,'id',p.id::text,'product_code',p.product_code,'barcode',p.barcode,'sku',p.sku,
                        'name',p.name,'description',p.description,'unit',p.unit,'category_id',({PANEL_CATEGORY_ID_SQL})::text,
                        'category_path',COALESCE(ct.path,'Sem categoria'),'brand_id',({PANEL_BRAND_ID_SQL})::text,'phone_brand',b.name,
                        'part_manufacturer',m.name,'quality',q.name,'frame_type',({PANEL_EFFECTIVE_FRAME_SQL}),
                         'availability_label',p.availability_label,'price',p.price::text,'minimum_stock',p.minimum_stock::text,
                        'stock_previously_counted',p.stock_counted_at IS NOT NULL,
                        'models',COALESCE((SELECT jsonb_agg(jsonb_build_object('id',dm.id::text,'brand_id',dm.brand_id::text,'brand',mb.name,'model',dm.name)
                            ORDER BY mb.name,dm.name)
                            FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                            JOIN brands mb ON mb.id=dm.brand_id WHERE pdm.product_id=p.id),'[]'::jsonb),
                        'metadata',p.metadata) AS product_snapshot
               FROM products p
               LEFT JOIN category_tree ct ON ct.id=({PANEL_CATEGORY_ID_SQL})
               LEFT JOIN brands b ON b.id=({PANEL_BRAND_ID_SQL})
               LEFT JOIN manufacturers m ON m.id=p.manufacturer_id
               LEFT JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL})
               WHERE p.active=TRUE
                 AND (%s::uuid IS NULL OR EXISTS (
                      SELECT 1 FROM product_category_assignments assignment
                      WHERE assignment.product_id=p.id AND assignment.category_id IN (SELECT id FROM category_scope)))
                 AND (%s::uuid IS NULL OR ({PANEL_BRAND_ID_SQL})=%s::uuid OR EXISTS (
                     SELECT 1 FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                     WHERE pdm.product_id=p.id AND dm.brand_id=%s::uuid))
                  AND (cardinality(%s::uuid[])=0 OR EXISTS (
                     SELECT 1 FROM product_device_models pdm
                      WHERE pdm.product_id=p.id AND pdm.device_model_id=ANY(%s::uuid[])))
                 AND (%s::uuid IS NULL OR ({PANEL_QUALITY_ID_SQL})=%s::uuid)
                  AND (%s::uuid IS NULL OR EXISTS (SELECT 1 FROM product_suppliers ps WHERE ps.product_id=p.id AND ps.supplier_id=%s::uuid))
                 AND (%s::text IS NULL OR ({PANEL_EFFECTIVE_FRAME_SQL})=%s::text)
                 AND (cardinality(%s::uuid[])=0 OR p.id=ANY(%s::uuid[]))
                 AND (%s::uuid[] IS NULL OR p.id=ANY(%s::uuid[]))
               ORDER BY COALESCE(ct.path,''),p.name,p.product_code""",
             (category_id, category_id, brand_id, brand_id, brand_id, model_ids, model_ids,
              quality_id, quality_id, supplier_id, supplier_id, frame_type, frame_type, selected_ids, selected_ids,
             source_product_ids, source_product_ids),
        ).fetchall()
        if not products:
            raise HTTPException(status_code=422, detail="Não há produtos ativos nesse escopo para conferir")
        product_ids = [str(row["id"]) for row in products]
        overlapping = conn.execute(
            """SELECT s.session_code FROM physical_inventory_session_items i
               JOIN physical_inventory_sessions s ON s.id=i.session_id
               WHERE s.status IN ('open','pending_review') AND i.product_id=ANY(%s::uuid[]) LIMIT 1""",
            (product_ids,),
        ).fetchone()
        if overlapping:
            raise HTTPException(status_code=409, detail=f"Há produtos desse escopo em outra conferência aberta ({overlapping['session_code']})")

        scope = dict(source_scope) if source_session_id and payload.recount_mode == "all" else {
            "category_id": category_id,
            "handset_brand_id": brand_id,
            "handset_model_id": model_id,
            "handset_model_family": model_family,
            "quality_level_id": quality_id,
            "supplier_id": supplier_id,
            "all_products": payload.all_products,
            "frame_type": frame_type,
            "product_ids": selected_ids,
        }
        # Recounts may copy an earlier scope; never inherit another attempt key.
        scope.pop("creation_idempotency", None)
        if key_digest:
            scope["creation_idempotency"] = {"key_sha256": key_digest, "request_sha256": request_digest,
                                              "source_session_code": source_session_code}
        scope["responsible_user_id"] = str(payload.responsible_user_id) if payload.responsible_user_id else None
        scope["supervisor_user_id"] = str(payload.supervisor_user_id) if payload.supervisor_user_id else None
        scope["supervisor_name"] = staff_names.get("supervisor")
        scope["require_completion"] = True
        if source_session_id:
            scope["source_session_id"] = source_session_id
            scope["recount_mode"] = payload.recount_mode
        session = conn.execute(
            """INSERT INTO physical_inventory_sessions
                 (title,responsible,scheduled_for,scope,requires_approval)
               VALUES (%s,%s,%s,%s::jsonb,%s)
               RETURNING id::text AS id,session_code,title,status,responsible,scheduled_for::text AS scheduled_for,
                         created_at::text AS created_at,started_at::text AS started_at,requires_approval""",
            (payload.title, responsible, payload.scheduled_for or datetime.now(BRAZIL_TZ).date(), json.dumps(scope), requires_approval),
        ).fetchone()
        snapshot_rows = [{
            "id": str(row["id"]),
            "expected_quantity": str(row.get("stock_quantity") or 0),
            "stock_previously_counted": bool(row.get("stock_counted_at")),
            "product_snapshot": row["product_snapshot"],
        } for row in products]
        conn.execute(
            """INSERT INTO physical_inventory_session_items
                 (session_id,product_id,product_snapshot,expected_quantity)
               SELECT %s::uuid,x.id,x.product_snapshot,x.expected_quantity
               FROM jsonb_to_recordset(%s::jsonb) AS x(id uuid,product_snapshot jsonb,expected_quantity numeric)""",
            (session["id"], json.dumps(snapshot_rows, ensure_ascii=False)),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_session_created','physical_inventory_session',%s,%s::jsonb)""",
            (session["id"], json.dumps({"responsible": responsible, "scope": scope, "item_count": len(products)})),
        )
        conn.commit()
    return {
        **session,
        "item_count": len(products),
        "counted_count": 0,
        "pending_count": len(products),
        "scope": scope,
        "source_session_code": source_session_code,
        "requires_approval": requires_approval,
        "idempotency_replayed": False,
    }


@app.get("/api/inventory/sessions")
def list_physical_inventory_sessions(limit: int = Query(default=20, ge=1, le=100)):
    _physical_inventory_block_operational_catalog()
    with db() as conn:
        return conn.execute(
            """SELECT s.id::text AS id,s.session_code,s.title,s.status,s.responsible,s.scope->>'supervisor_name' AS supervisor_name,s.requires_approval,
                      s.scheduled_for::text AS scheduled_for,s.created_at::text AS created_at,
                      s.completed_at::text AS completed_at,s.reviewed_at::text AS reviewed_at,
                      s.reviewed_by,s.review_note,
                      count(i.product_id)::int AS item_count,
                      count(i.product_id) FILTER (WHERE i.counted_quantity IS NOT NULL)::int AS counted_count,
                      count(i.product_id) FILTER (WHERE i.counted_quantity IS NULL)::int AS pending_count
               FROM physical_inventory_sessions s
               LEFT JOIN physical_inventory_session_items i ON i.session_id=s.id
               GROUP BY s.id ORDER BY CASE WHEN s.status='open' THEN 0 ELSE 1 END,s.created_at DESC LIMIT %s""",
            (limit,),
        ).fetchall()


@app.get("/api/inventory/sessions/{session_id}")
def get_physical_inventory_session(
    session_id: UUID,
    search: str = Query(default="", max_length=180),
    brand_id: UUID | None = None,
    model_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
    request: Request = None,
):
    _physical_inventory_block_operational_catalog()
    term = f"%{search.strip()}%"
    with db() as conn:
        session = conn.execute(
            """SELECT s.id::text AS id,s.session_code,s.title,s.status,s.responsible,s.requires_approval,
                      s.scheduled_for::text AS scheduled_for,s.scope,s.created_at::text AS created_at,
                      s.started_at::text AS started_at,s.completed_at::text AS completed_at,
                      s.reviewed_at::text AS reviewed_at,s.reviewed_by,s.review_note,
                      count(i.product_id)::int AS item_count,
                      count(i.product_id) FILTER (WHERE i.counted_quantity IS NOT NULL)::int AS counted_count,
                      count(i.product_id) FILTER (WHERE i.counted_quantity IS NULL)::int AS pending_count
               FROM physical_inventory_sessions s
               LEFT JOIN physical_inventory_session_items i ON i.session_id=s.id
               WHERE s.id=%s GROUP BY s.id""",
            (str(session_id),),
        ).fetchone()
        if not session:
            raise HTTPException(status_code=404, detail="Conferência física não encontrada")
        item_filters = """
            AND (%s::uuid IS NULL OR COALESCE(NULLIF(i.product_snapshot->>'brand_id','')::uuid=%s::uuid,FALSE)
                 OR EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(i.product_snapshot->'models','[]'::jsonb)) model
                            WHERE NULLIF(model->>'brand_id','')::uuid=%s::uuid)
                 OR (COALESCE(i.product_snapshot->>'inventory_snapshot_version','') <> '2' AND EXISTS (SELECT 1 FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                            WHERE pdm.product_id=i.product_id AND dm.brand_id=%s::uuid)))
            AND (%s::uuid IS NULL OR EXISTS (
                 SELECT 1 FROM jsonb_array_elements(COALESCE(i.product_snapshot->'models','[]'::jsonb)) model
                 WHERE model->>'id'=%s::text) OR (COALESCE(i.product_snapshot->>'inventory_snapshot_version','') <> '2' AND EXISTS (
                 SELECT 1 FROM product_device_models pdm WHERE pdm.product_id=i.product_id AND pdm.device_model_id=%s::uuid)))
        """
        where_search = "" if not search.strip() else "AND concat_ws(' ',i.product_snapshot::text,p.product_code,p.barcode,p.sku) ILIKE %s"
        params: tuple[Any, ...] = (
            str(session_id), brand_id, brand_id, brand_id, brand_id, model_id, model_id, model_id,
            *((term,) if where_search else ()),
        )
        count = conn.execute(
            """SELECT count(*)::int AS total FROM physical_inventory_session_items i
               JOIN products p ON p.id=i.product_id WHERE i.session_id=%s """ + item_filters + where_search,
            params,
        ).fetchone()["total"]
        items = conn.execute(
            """SELECT i.product_id::text AS product_id,
                      i.product_snapshot || jsonb_build_object(
                        'minimum_stock',p.minimum_stock::text,
                        'frame_color',COALESCE(p.metadata->>'frame_color',i.product_snapshot->>'frame_color',''),
                        'wefix_supplier_link_count',(SELECT count(*)::int FROM product_suppliers ps
                          JOIN suppliers supplier ON supplier.id=ps.supplier_id
                          WHERE ps.product_id=p.id AND lower(btrim(supplier.name))='wefix'),
                        'wefix_supplier_sku',CASE WHEN (SELECT count(*) FROM product_suppliers ps
                          JOIN suppliers supplier ON supplier.id=ps.supplier_id
                          WHERE ps.product_id=p.id AND lower(btrim(supplier.name))='wefix')=1
                          THEN COALESCE((SELECT NULLIF(btrim(ps.supplier_sku),'')
                            FROM product_suppliers ps JOIN suppliers supplier ON supplier.id=ps.supplier_id
                            WHERE ps.product_id=p.id AND lower(btrim(supplier.name))='wefix' LIMIT 1),'')
                          ELSE '' END,
                        'is_wefix_product',(
                          EXISTS(SELECT 1 FROM product_suppliers ps JOIN suppliers supplier ON supplier.id=ps.supplier_id
                            WHERE ps.product_id=p.id AND lower(btrim(supplier.name))='wefix')
                          OR p.name ILIKE '%%wefix%%'
                          OR EXISTS(SELECT 1 FROM quality_levels quality WHERE quality.id=p.quality_level_id AND quality.name ILIKE '%%wefix%%')
                          OR EXISTS(SELECT 1 FROM manufacturers manufacturer WHERE manufacturer.id=p.manufacturer_id AND manufacturer.name ILIKE '%%wefix%%')
                        )
                      ) AS product_snapshot,
                      i.expected_quantity::text AS expected_quantity,
                      i.counted_quantity::text AS counted_quantity,i.counted_at::text AS counted_at,
                      i.counted_by,i.count_note
               FROM physical_inventory_session_items i JOIN products p ON p.id=i.product_id
               WHERE i.session_id=%s """ + item_filters + where_search + " ORDER BY i.product_snapshot->>'category_path',i.product_snapshot->>'name' LIMIT %s OFFSET %s",
            (*params, limit, offset),
        ).fetchall()
    can_manage_wefix_code = bool(request and any(
        _panel_has(request, permission)
        for permission in ("inventory:inventory.manage", "inventory:products.manage", "inventory:suppliers.manage")
    ))
    return {"session": session, "items": items, "total": count, "limit": limit, "offset": offset,
            "can_manage_wefix_code": can_manage_wefix_code}


@app.get("/api/inventory/sessions/{session_id}/items/{product_id}/wefix-code")
def get_physical_inventory_wefix_code(session_id: UUID, product_id: UUID, request: Request):
    _physical_inventory_block_operational_catalog()
    if not any(_panel_has(request, permission) for permission in (
        "inventory:inventory.manage", "inventory:products.manage", "inventory:suppliers.manage"
    )):
        raise HTTPException(status_code=403, detail="Sem permissão para consultar códigos de fornecedor")
    with db() as conn:
        item = conn.execute(
            """SELECT s.status,p.id::text AS id,p.product_code,p.name,p.description,
                      p.frame_type,COALESCE(p.metadata->>'frame_color','') AS frame_color,
                      c.name AS category_name,m.name AS part_manufacturer,q.name AS quality,
                      COALESCE((SELECT jsonb_agg(jsonb_build_object('brand',b.name,'model',dm.name)
                        ORDER BY b.name,dm.name) FROM product_device_models pdm
                        JOIN device_models dm ON dm.id=pdm.device_model_id JOIN brands b ON b.id=dm.brand_id
                        WHERE pdm.product_id=p.id),'[]'::jsonb) AS models,
                      (SELECT count(*)::int FROM product_suppliers ps JOIN suppliers supplier ON supplier.id=ps.supplier_id
                       WHERE ps.product_id=p.id AND lower(btrim(supplier.name))='wefix') AS wefix_supplier_link_count,
                      CASE WHEN (SELECT count(*) FROM product_suppliers ps JOIN suppliers supplier ON supplier.id=ps.supplier_id
                                 WHERE ps.product_id=p.id AND lower(btrim(supplier.name))='wefix')=1
                           THEN (SELECT ps.supplier_sku FROM product_suppliers ps JOIN suppliers supplier ON supplier.id=ps.supplier_id
                                 WHERE ps.product_id=p.id AND lower(btrim(supplier.name))='wefix' LIMIT 1)
                           ELSE NULL END AS supplier_sku,
                      (EXISTS(SELECT 1 FROM product_suppliers ps JOIN suppliers supplier ON supplier.id=ps.supplier_id
                              WHERE ps.product_id=p.id AND lower(btrim(supplier.name))='wefix')
                       OR p.name ILIKE '%%wefix%%'
                       OR q.name ILIKE '%%wefix%%'
                       OR m.name ILIKE '%%wefix%%') AS is_wefix
               FROM physical_inventory_sessions s
               JOIN physical_inventory_session_items i ON i.session_id=s.id AND i.product_id=%s
               JOIN products p ON p.id=i.product_id
               LEFT JOIN product_categories c ON c.id=p.category_id
               LEFT JOIN manufacturers m ON m.id=p.manufacturer_id
               LEFT JOIN quality_levels q ON q.id=p.quality_level_id
               WHERE s.id=%s""",
            (str(product_id), str(session_id)),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="Produto não pertence a esta conferência")
        if item["status"] != "open":
            raise HTTPException(status_code=409, detail="A conferência não está aberta")
        if not item["is_wefix"]:
            raise HTTPException(status_code=409, detail="Este produto não está identificado como WEFIX")
        if item["wefix_supplier_link_count"] > 1:
            raise HTTPException(status_code=409, detail="O produto tem vários vínculos com o fornecedor WEFIX. Corrija os vínculos na ficha do produto antes de gerenciar o código.")
    return item


@app.get("/api/inventory/sessions/{session_id}/facets")
def get_physical_inventory_session_facets(session_id: UUID):
    """Return only manufacturers and models represented in this category snapshot."""
    _physical_inventory_block_operational_catalog()
    with db() as conn:
        exists = conn.execute(
            "SELECT id FROM physical_inventory_sessions WHERE id=%s",
            (str(session_id),),
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Conferência física não encontrada")
        brands = conn.execute(
            """WITH snapshot_brands AS (
                 SELECT NULLIF(i.product_snapshot->>'brand_id','') AS brand_id,
                        NULLIF(i.product_snapshot->>'phone_brand','') AS brand_name
                 FROM physical_inventory_session_items i WHERE i.session_id=%s
                 UNION
                 SELECT model->>'brand_id',model->>'brand'
                 FROM physical_inventory_session_items i
                 CROSS JOIN LATERAL jsonb_array_elements(COALESCE(i.product_snapshot->'models','[]'::jsonb)) model
                 WHERE i.session_id=%s AND COALESCE(i.product_snapshot->>'inventory_snapshot_version','') <> '2'
                 UNION
                 SELECT dm.brand_id::text,b.name
                 FROM physical_inventory_session_items i
                 JOIN product_device_models pdm ON pdm.product_id=i.product_id
                 JOIN device_models dm ON dm.id=pdm.device_model_id JOIN brands b ON b.id=dm.brand_id
                 WHERE i.session_id=%s AND COALESCE(i.product_snapshot->>'inventory_snapshot_version','') <> '2'
               ) SELECT DISTINCT brand_id,brand_name FROM snapshot_brands
                 WHERE brand_id IS NOT NULL AND brand_name IS NOT NULL
                 ORDER BY brand_name""",
            (str(session_id), str(session_id), str(session_id)),
        ).fetchall()
        models = sort_device_models_for_inventory(conn.execute(
            """WITH snapshot_models AS (
                 SELECT model->>'id' AS id,model->>'brand_id' AS brand_id,
                        model->>'brand' AS brand_name,model->>'model' AS name
                 FROM physical_inventory_session_items i
                 CROSS JOIN LATERAL jsonb_array_elements(COALESCE(i.product_snapshot->'models','[]'::jsonb)) model
                 WHERE i.session_id=%s
                 UNION
                 SELECT dm.id::text,dm.brand_id::text,b.name,dm.name
                 FROM physical_inventory_session_items i
                 JOIN product_device_models pdm ON pdm.product_id=i.product_id
                 JOIN device_models dm ON dm.id=pdm.device_model_id JOIN brands b ON b.id=dm.brand_id
                 WHERE i.session_id=%s AND COALESCE(i.product_snapshot->>'inventory_snapshot_version','') <> '2'
               ) SELECT DISTINCT id,brand_id,brand_name,name FROM snapshot_models
                 WHERE id IS NOT NULL AND name IS NOT NULL
                 ORDER BY brand_name,name""",
            (str(session_id), str(session_id)),
        ).fetchall())
        categories = conn.execute(
            """SELECT DISTINCT NULLIF(i.product_snapshot->>'category_id','') AS category_id,
                      NULLIF(i.product_snapshot->>'category_path','') AS category_path
               FROM physical_inventory_session_items i
               WHERE i.session_id=%s
                 AND NULLIF(i.product_snapshot->>'category_id','') IS NOT NULL
               ORDER BY category_path""",
            (str(session_id),),
        ).fetchall()
    normalized_categories = []
    for item in categories:
        path = str(item.get("category_path") or "").strip()
        normalized_categories.append({
            "id": item["category_id"],
            "path": path,
            "name": path.rsplit(" / ", 1)[-1] if path else "Categoria",
        })
    return {"brands": brands, "models": models,
            "model_families": group_inventory_model_families(models),
            "categories": normalized_categories}


@app.get("/api/inventory/sessions/{session_id}/identify")
def identify_physical_inventory_code(
    session_id: UUID,
    code: str = Query(min_length=1, max_length=500),
    identifier_type: Literal["barcode", "qr_code"] = "barcode",
):
    _physical_inventory_block_operational_catalog()
    raw, normalized = normalize_inventory_code(code, identifier_type)
    with db() as conn:
        session = conn.execute("SELECT id,status FROM physical_inventory_sessions WHERE id=%s", (str(session_id),)).fetchone()
        if not session:
            raise HTTPException(status_code=404, detail="Conferência física não encontrada")
        product = conn.execute(
            """SELECT p.id::text AS id,p.product_code,p.barcode,p.sku,p.name,p.description,p.unit,
                      p.frame_type,p.availability_label,p.price::text AS price,p.stock_quantity::text AS stock_quantity,
                      (p.stock_counted_at IS NOT NULL) AS stock_previously_counted,
                      p.minimum_stock::text AS minimum_stock,c.name AS category_name,
                      m.name AS part_manufacturer,q.name AS quality,
                      COALESCE((SELECT jsonb_agg(jsonb_build_object('brand',b.name,'model',dm.name) ORDER BY b.name,dm.name)
                                FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                                JOIN brands b ON b.id=dm.brand_id WHERE pdm.product_id=p.id),'[]'::jsonb) AS models,
                      COALESCE((SELECT jsonb_agg(jsonb_build_object('id',pi.id::text,'type',pi.identifier_type,
                                  'code',pi.code_value,'packaging_note',pi.packaging_note) ORDER BY pi.created_at)
                                FROM product_identifiers pi WHERE pi.product_id=p.id),'[]'::jsonb) AS identifiers,
                      EXISTS(SELECT 1 FROM physical_inventory_session_items i
                             WHERE i.session_id=%s AND i.product_id=p.id) AS in_session
               FROM products p LEFT JOIN product_categories c ON c.id=p.category_id
               LEFT JOIN manufacturers m ON m.id=p.manufacturer_id LEFT JOIN quality_levels q ON q.id=p.quality_level_id
               WHERE ((%s='barcode' AND lower(btrim(COALESCE(p.barcode,'')))=%s)
                   OR (%s='qr_code' AND btrim(COALESCE(p.barcode,''))=%s)
                   OR EXISTS(SELECT 1 FROM product_identifiers pi WHERE pi.product_id=p.id AND pi.normalized_value=%s))
               ORDER BY p.active DESC LIMIT 1""",
            (str(session_id), identifier_type, normalized, identifier_type, raw, normalized),
        ).fetchone()
    return {"matched": bool(product), "code": raw, "identifier_type": identifier_type, "product": product}


def _inventory_count_actor(request: Request | None, fallback: str) -> tuple[str, str | None, bool]:
    user = (getattr(request.state, "panel_user", {}) or {}) if request else {}
    name = str(user.get("display_name") or user.get("username") or "").strip()[:180]
    return (name or fallback, str(user["user_id"]) if user.get("user_id") else None, bool(name))


@app.post("/api/inventory/sessions/{session_id}/scan")
def register_physical_inventory_scan(session_id: UUID, payload: PhysicalInventoryScanIn, request: Request = None):
    _physical_inventory_block_operational_catalog()
    raw, normalized = normalize_inventory_code(payload.code_value, payload.identifier_type)
    product_id = str(payload.product_id)
    with db() as conn:
        session = conn.execute(
            "SELECT id::text AS id,status,responsible FROM physical_inventory_sessions WHERE id=%s FOR UPDATE",
            (str(session_id),),
        ).fetchone()
        if not session:
            raise HTTPException(status_code=404, detail="Conferência física não encontrada")
        if session["status"] != "open":
            raise HTTPException(status_code=409, detail="Esta conferência não está aberta")
        actor, actor_id, actor_verified = _inventory_count_actor(request, session["responsible"])
        item = conn.execute(
            """SELECT product_id::text AS product_id FROM physical_inventory_session_items
               WHERE session_id=%s AND product_id=%s FOR UPDATE""",
            (str(session_id), product_id),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=409, detail="O produto não pertence ao escopo desta conferência")

        canonical = conn.execute(
            """SELECT id::text AS product_id FROM products
               WHERE ((%s='barcode' AND lower(btrim(COALESCE(barcode,'')))=%s)
                   OR (%s='qr_code' AND btrim(COALESCE(barcode,''))=%s)) LIMIT 1""",
            (payload.identifier_type, normalized, payload.identifier_type, raw),
        ).fetchone()
        identifier = conn.execute(
            "SELECT id::text AS id,product_id::text AS product_id FROM product_identifiers WHERE normalized_value=%s FOR UPDATE",
            (normalized,),
        ).fetchone()
        owners = {owner["product_id"] for owner in (canonical, identifier) if owner}
        if owners and owners != {product_id}:
            raise HTTPException(status_code=409, detail="Este código já está associado a outro produto")

        identifier_id = identifier["id"] if identifier else None
        if not canonical and not identifier:
            if not payload.confirm_code_link:
                raise HTTPException(status_code=422, detail="Confirme visualmente o produto antes de associar este código de embalagem")
            try:
                created = conn.execute(
                    """INSERT INTO product_identifiers(product_id,identifier_type,code_value,normalized_value,packaging_note,created_by)
                       VALUES (%s,%s,%s,%s,%s,%s) RETURNING id::text AS id""",
                    (product_id, payload.identifier_type, raw, normalized, payload.packaging_note, actor),
                ).fetchone()
            except psycopg.errors.UniqueViolation as exc:
                raise HTTPException(status_code=409, detail="Este código já está cadastrado em outro produto") from exc
            identifier_id = created["id"]

        item = conn.execute(
            """UPDATE physical_inventory_session_items
               SET counted_quantity=COALESCE(counted_quantity,0)+%s,counted_at=now(),counted_by=%s,
                   counted_by_user_id=%s,counted_by_authenticated=%s,count_note=NULL
               WHERE session_id=%s AND product_id=%s
               RETURNING counted_quantity::text AS counted_quantity,counted_at::text AS counted_at""",
            (payload.quantity, actor, actor_id, actor_verified, str(session_id), product_id),
        ).fetchone()
        conn.execute(
            """INSERT INTO physical_inventory_scans
                 (session_id,product_id,identifier_id,identifier_type,code_value,quantity,packaging_note,scanned_by,scanned_by_user_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (str(session_id), product_id, identifier_id, payload.identifier_type, raw,
             payload.quantity, payload.packaging_note, actor, actor_id),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_scanned','product',%s,%s::jsonb)""",
            (product_id, json.dumps({"session_id": str(session_id), "code_type": payload.identifier_type,
                                     "quantity": str(payload.quantity), "code_linked": bool(identifier_id),
                                     "actor": actor, "actor_user_id": actor_id, "actor_authenticated": actor_verified})),
        )
        conn.commit()
    return {"product_id": product_id, **item, "identifier_id": identifier_id}


@app.put("/api/inventory/sessions/{session_id}/items/{product_id}/count")
def set_physical_inventory_count(
    session_id: UUID,
    product_id: UUID,
    payload: PhysicalInventoryCountIn,
    request: Request = None,
):
    _physical_inventory_block_operational_catalog()
    with db() as conn:
        session = conn.execute(
            "SELECT status,responsible FROM physical_inventory_sessions WHERE id=%s FOR UPDATE",
            (str(session_id),),
        ).fetchone()
        if not session:
            raise HTTPException(status_code=404, detail="Conferência física não encontrada")
        if session["status"] != "open":
            raise HTTPException(status_code=409, detail="Esta conferência não está aberta")
        product = conn.execute(
            """SELECT p.id::text AS id,
                      (EXISTS(SELECT 1 FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                              WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix')
                       OR p.name ILIKE '%%wefix%%'
                       OR EXISTS(SELECT 1 FROM quality_levels q WHERE q.id=p.quality_level_id AND q.name ILIKE '%%wefix%%')
                       OR EXISTS(SELECT 1 FROM manufacturers m WHERE m.id=p.manufacturer_id AND m.name ILIKE '%%wefix%%')) AS is_wefix,
                      (SELECT count(*)::int FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                       WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix') AS wefix_supplier_link_count,
                      CASE WHEN (SELECT count(*) FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                                 WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix')=1
                           THEN (SELECT NULLIF(btrim(ps.supplier_sku),'') FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                                 WHERE ps.product_id=p.id AND lower(btrim(s.name))='wefix' LIMIT 1)
                           ELSE NULL END AS wefix_supplier_sku
               FROM products p JOIN physical_inventory_session_items i ON i.product_id=p.id
               WHERE p.id=%s AND i.session_id=%s FOR SHARE OF p""",
            (str(product_id), str(session_id)),
        ).fetchone()
        if not product:
            raise HTTPException(status_code=404, detail="Produto não pertence a esta conferência")
        review_status = payload.wefix_code_review_status or "pending"
        if product["is_wefix"]:
            if review_status == "confirmed":
                if product["wefix_supplier_link_count"] > 1:
                    raise HTTPException(status_code=409, detail="Há vários vínculos WEFIX neste produto. Revise os fornecedores na ficha antes de confirmar o código.")
                reviewed_sku = " ".join((payload.wefix_supplier_sku_reviewed or "").split()) or None
                current_sku = " ".join((product["wefix_supplier_sku"] or "").split()) or None
                if not current_sku:
                    raise HTTPException(status_code=422, detail="Sem código WEFIX cadastrado: gerencie o código ou registre a contagem como pendente de identificação")
                if reviewed_sku != current_sku:
                    raise HTTPException(status_code=409, detail="O código WEFIX mudou desde a conferência; confira novamente antes de salvar")
        elif payload.wefix_code_review_status is not None or payload.wefix_supplier_sku_reviewed is not None:
            raise HTTPException(status_code=409, detail="A revisão de código WEFIX não se aplica a este produto")
        actor, actor_id, actor_verified = _inventory_count_actor(request, session["responsible"])
        row = conn.execute(
            """UPDATE physical_inventory_session_items
               SET counted_quantity=%s,counted_at=now(),counted_by=%s,counted_by_user_id=%s,
                   counted_by_authenticated=%s,count_note=%s
               WHERE session_id=%s AND product_id=%s
               RETURNING counted_quantity::text AS counted_quantity,counted_at::text AS counted_at,counted_by,count_note""",
            (payload.counted_quantity, actor, actor_id, actor_verified, payload.note, str(session_id), str(product_id)),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Produto não pertence a esta conferência")
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_count_set','product',%s,%s::jsonb)""",
            (str(product_id), json.dumps({"session_id": str(session_id), "counted_quantity": str(payload.counted_quantity),
             "note": payload.note, "actor": actor, "actor_user_id": actor_id, "actor_authenticated": actor_verified})),
        )
        if product["is_wefix"]:
            conn.execute(
                """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                   VALUES ('wefix_supplier_code_reviewed','product',%s,%s::jsonb)""",
                (str(product_id), json.dumps({
                    "session_id": str(session_id), "review_status": review_status,
                    "supplier_sku": product["wefix_supplier_sku"],
                    "reviewed_supplier_sku": payload.wefix_supplier_sku_reviewed,
                    "stock_changed": False,
                    "actor": actor, "actor_user_id": actor_id, "actor_authenticated": actor_verified,
                })),
            )
        conn.commit()
    return row


@app.post("/api/inventory/sessions/{session_id}/complete", include_in_schema=False)
@app.post("/api/inventory/sessions/{session_id}/submit")
def submit_physical_inventory_session(session_id: UUID, request: Request = None):
    _physical_inventory_block_operational_catalog()
    with db() as conn:
        session = conn.execute(
            "SELECT id::text AS id,session_code,status,responsible,requires_approval FROM physical_inventory_sessions WHERE id=%s FOR UPDATE",
            (str(session_id),),
        ).fetchone()
        if not session:
            raise HTTPException(status_code=404, detail="Conferência física não encontrada")
        if session["status"] != "open":
            raise HTTPException(status_code=409, detail="Esta conferência não está aberta")
        pending = conn.execute(
            """SELECT count(*)::int AS total FROM physical_inventory_session_items
               WHERE session_id=%s AND counted_quantity IS NULL""",
            (str(session_id),),
        ).fetchone()["total"]
        if pending:
            raise HTTPException(status_code=409, detail=f"Ainda faltam {pending} produto(s); registre também quantidade zero para os que não existem fisicamente")
        counted_products = conn.execute(
            """SELECT i.product_id::text AS product_id,i.counted_quantity,i.counted_by,
                      i.counted_by_user_id::text AS counted_by_user_id,i.counted_by_authenticated,p.name,p.stock_quantity,p.stock_counted_at,
                      COALESCE(p.updated_at > i.counted_at,FALSE) AS changed_after_count
               FROM physical_inventory_session_items i JOIN products p ON p.id=i.product_id
               WHERE i.session_id=%s ORDER BY p.id FOR UPDATE OF p""",
            (str(session_id),),
        ).fetchall()
        product_ids = [row["product_id"] for row in counted_products]
        reserved_rows = conn.execute(
            """SELECT r.product_id::text AS product_id,COALESCE(sum(r.quantity),0) AS quantity
               FROM customer_order_stock_reservations r
               LEFT JOIN customer_order_checkouts paid ON paid.order_id=r.order_id
               WHERE r.product_id=ANY(%s::uuid[]) AND r.status='active'
                 AND (r.expires_at>now() OR paid.order_id IS NOT NULL)
               GROUP BY r.product_id""",
            (product_ids,),
        ).fetchall() if product_ids else []
        reserved_by_product = {row["product_id"]: Decimal(str(row["quantity"] or 0)) for row in reserved_rows}
        for row in counted_products:
            if row.get("changed_after_count"):
                raise HTTPException(status_code=409, detail=f"O cadastro ou estoque de {row['name']} mudou depois da contagem. Conte esse item novamente antes de concluir.")
            if Decimal(str(row["counted_quantity"])) < reserved_by_product.get(row["product_id"], Decimal("0")):
                raise HTTPException(
                    status_code=409,
                    detail=f"A contagem de {row['name']} ficaria abaixo da quantidade já reservada em pedidos. Revise a contagem antes de concluir.",
                )
        for row in counted_products:
            previous = Decimal(str(row["stock_quantity"] or 0))
            counted = Decimal(str(row["counted_quantity"]))
            conn.execute(
                """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                   VALUES ('physical_inventory_count_applied','product',%s,%s::jsonb)""",
                (row["product_id"], json.dumps({
                    "session_id": str(session_id), "session_code": session["session_code"],
                    "previous_quantity": str(previous) if row.get("stock_counted_at") else None, "new_quantity": str(counted),
                    "difference": str(counted - previous) if row.get("stock_counted_at") else None,
                    "responsible": row.get("counted_by") if row.get("counted_by_authenticated") else session["responsible"],
                    "actor_user_id": row.get("counted_by_user_id") if row.get("counted_by_authenticated") else None,
                    "responsible_source": "authenticated" if row.get("counted_by_authenticated") else "session_designation",
                    "session_responsible": session["responsible"],
                    "applied_by": _return_refund_actor_name(request) if request else None,
                    "commercial_fields_unchanged": True,
                })),
            )
        updated_products = conn.execute(
            """UPDATE products p SET stock_quantity=i.counted_quantity,stock_counted_at=now(),updated_at=now()
               FROM physical_inventory_session_items i
               WHERE i.session_id=%s AND i.product_id=p.id""",
            (str(session_id),),
        ).rowcount
        conn.execute(
            "UPDATE physical_inventory_sessions SET status='completed',completed_at=now() WHERE id=%s AND status='open'",
            (str(session_id),),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_session_completed','physical_inventory_session',%s,%s::jsonb)""",
            (str(session_id), json.dumps({"session_code": session["session_code"], "stock_updated": True,
                                          "updated_products": updated_products, "approval_required": False})),
        )
        next_status = "completed"
        conn.commit()
    return {"id": str(session_id), "session_code": session["session_code"], "status": next_status,
            "updated_products": updated_products}


@app.post("/api/inventory/sessions/{session_id}/approve")
def approve_physical_inventory_session(session_id: UUID, request: Request):
    _physical_inventory_block_operational_catalog()
    user = getattr(request.state, "panel_user", {})
    reviewer = str(user.get("display_name") or user.get("username") or "Administração").strip()[:180]
    with db() as conn:
        session = conn.execute(
            "SELECT id::text AS id,session_code,status,requires_approval FROM physical_inventory_sessions WHERE id=%s FOR UPDATE",
            (str(session_id),),
        ).fetchone()
        if not session:
            raise HTTPException(status_code=404, detail="Conferência física não encontrada")
        if session["status"] != "pending_review":
            raise HTTPException(status_code=409, detail="A conferência não está aguardando aprovação")
        if not session["requires_approval"]:
            raise HTTPException(status_code=409, detail="Esta conferência foi configurada para atualizar o estoque ao concluir e não requer aprovação.")
        pending = conn.execute(
            "SELECT count(*)::int AS total FROM physical_inventory_session_items WHERE session_id=%s AND counted_quantity IS NULL",
            (str(session_id),),
        ).fetchone()["total"]
        if pending:
            raise HTTPException(status_code=409, detail=f"Ainda faltam {pending} contagem(ns); não é possível aprovar")
        counted_products = conn.execute(
            """SELECT i.product_id::text AS product_id,i.counted_quantity,p.name
               FROM physical_inventory_session_items i JOIN products p ON p.id=i.product_id
               WHERE i.session_id=%s ORDER BY p.id FOR UPDATE OF p""",
            (str(session_id),),
        ).fetchall()
        product_ids = [row["product_id"] for row in counted_products]
        reserved_rows = conn.execute(
            """SELECT product_id::text AS product_id,COALESCE(sum(quantity),0) AS quantity
               FROM customer_order_stock_reservations
               WHERE product_id=ANY(%s::uuid[]) AND status='active' AND expires_at>now()
               GROUP BY product_id""",
            (product_ids,),
        ).fetchall() if product_ids else []
        reserved_by_product = {row["product_id"]: Decimal(str(row["quantity"] or 0)) for row in reserved_rows}
        for row in counted_products:
            if Decimal(str(row["counted_quantity"])) < reserved_by_product.get(row["product_id"], Decimal("0")):
                raise HTTPException(
                    status_code=409,
                    detail=f"A contagem aprovada para {row['name']} ficaria abaixo de pedidos já reservados. Revise a contagem ou libere os pedidos primeiro.",
                )
        updated = conn.execute(
            """UPDATE products p SET stock_quantity=i.counted_quantity,stock_counted_at=now(),updated_at=now()
               FROM physical_inventory_session_items i
               WHERE i.session_id=%s AND i.product_id=p.id""",
            (str(session_id),),
        )
        conn.execute(
            """UPDATE physical_inventory_sessions SET status='approved',reviewed_at=now(),reviewed_by=%s,review_note=NULL
               WHERE id=%s AND status='pending_review'""",
            (reviewer, str(session_id)),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_session_approved','physical_inventory_session',%s,%s::jsonb)""",
            (str(session_id), json.dumps({"session_code": session["session_code"], "reviewed_by": reviewer,
                                          "updated_products": updated.rowcount,
                                          "commercial_availability_unchanged": True, "bot_catalog_unchanged": True})),
        )
        conn.commit()
    return {"id": str(session_id), "session_code": session["session_code"], "status": "approved", "updated_products": updated.rowcount}


@app.post("/api/inventory/sessions/{session_id}/reject")
def reject_physical_inventory_session(session_id: UUID, payload: PhysicalInventorySessionReviewIn, request: Request):
    _physical_inventory_block_operational_catalog()
    reason = " ".join(payload.reason.split())
    if len(reason) < 3:
        raise HTTPException(status_code=422, detail="Informe o motivo da rejeição")
    user = getattr(request.state, "panel_user", {})
    reviewer = str(user.get("display_name") or user.get("username") or "Administração").strip()[:180]
    with db() as conn:
        row = conn.execute(
            """UPDATE physical_inventory_sessions SET status='rejected',reviewed_at=now(),reviewed_by=%s,review_note=%s
               WHERE id=%s AND status='pending_review'
               RETURNING id::text AS id,session_code,status""",
            (reviewer, reason, str(session_id)),
        ).fetchone()
        if not row:
            exists = conn.execute("SELECT id FROM physical_inventory_sessions WHERE id=%s", (str(session_id),)).fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail="Conferência física não encontrada")
            raise HTTPException(status_code=409, detail="A conferência não está aguardando aprovação")
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_session_rejected','physical_inventory_session',%s,%s::jsonb)""",
            (str(session_id), json.dumps({"session_code": row["session_code"], "reviewed_by": reviewer,
                                          "reason": reason, "stock_updated": False})),
        )
        conn.commit()
    return row


@app.post("/api/inventory/sessions/{session_id}/cancel")
def cancel_physical_inventory_session(session_id: UUID, payload: PhysicalInventorySessionStatusIn):
    _physical_inventory_block_operational_catalog()
    with db() as conn:
        row = conn.execute(
            """UPDATE physical_inventory_sessions SET status='cancelled',cancelled_at=now()
               WHERE id=%s AND status='open' AND COALESCE(scope->>'require_completion','false')<>'true'
               RETURNING id::text AS id,session_code,status""",
            (str(session_id),),
        ).fetchone()
        if not row:
            exists = conn.execute("SELECT id,status,scope FROM physical_inventory_sessions WHERE id=%s", (str(session_id),)).fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail="Conferência física não encontrada")
            if exists["status"] == "open" and (exists.get("scope") or {}).get("require_completion"):
                raise HTTPException(status_code=409, detail="Esta conferência permanece aberta até que todos os itens sejam contados e concluídos")
            raise HTTPException(status_code=409, detail="Esta conferência não está aberta")
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('physical_inventory_session_cancelled','physical_inventory_session',%s,%s::jsonb)""",
            (str(session_id), json.dumps({"reason": payload.reason})),
        )
        conn.commit()
    return row


@app.get("/api/orders/settings")
def get_order_reservation_settings():
    with db() as conn:
        settings = conn.execute(
            "SELECT enabled,expiration_days,catalog_category_ids,catalog_brand_ids,catalog_category_selection_enabled,updated_at,updated_by FROM order_reservation_settings WHERE singleton=TRUE"
        ).fetchone()
        category_rows = conn.execute('''WITH RECURSIVE category_tree AS (
            SELECT id,parent_id,id AS root_id,ARRAY[id] AS id_path
            FROM product_categories WHERE parent_id IS NULL AND active=TRUE
            UNION ALL
            SELECT child.id,child.parent_id,parent.root_id,parent.id_path || child.id
            FROM product_categories child JOIN category_tree parent ON child.parent_id=parent.id
            WHERE child.active=TRUE
        ) SELECT id::text,root_id::text,id_path FROM category_tree''').fetchall() if settings else []
        overrides = conn.execute('''SELECT category_id::text,is_visible
            FROM order_catalog_category_visibility_overrides''').fetchall() if settings else []
    if not settings:
        raise HTTPException(status_code=503, detail="A configuração de reservas ainda não foi instalada")
    available = not operational_catalog.configured()
    root_ids = {str(value) for value in (settings['catalog_category_ids'] or [])}
    override_by_id = {row['category_id']: bool(row['is_visible']) for row in overrides}
    visible_category_ids = []
    for category in category_rows:
        enabled = True
        if settings['catalog_category_selection_enabled']:
            enabled = category['root_id'] in root_ids
            for category_id in reversed(category['id_path']):
                if str(category_id) in override_by_id:
                    enabled = override_by_id[str(category_id)]
                    break
        if enabled:
            visible_category_ids.append(category['id'])
    return {
        **settings,
        "catalog_visible_category_ids": visible_category_ids,
        "reservation_backend_available": available,
        "block_reason": None if available else "Reservas temporárias aguardam integrar o catálogo operacional; nenhuma reserva foi simulada nesta fonte.",
    }


class CatalogVisibilityGroupIn(BaseModel):
    category_id: UUID
    disabled_brand_ids: list[UUID] = Field(default_factory=list, max_length=1000)


class CatalogVisibilityIn(BaseModel):
    expected_updated_at: datetime
    category_ids: list[UUID] = Field(default_factory=list, max_length=2000)
    category_states: list[dict[str, Any]] | None = Field(default=None, max_length=2000)
    groups: list[CatalogVisibilityGroupIn] = Field(default_factory=list, max_length=2000)


@app.get('/api/admin/catalog-visibility')
def catalog_visibility_settings():
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail='O catálogo operacional ainda não suporta a configuração global de visibilidade')
    with db() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        settings = conn.execute('''SELECT catalog_category_ids,catalog_category_selection_enabled,updated_at
            FROM order_reservation_settings WHERE singleton=TRUE''').fetchone()
        if not settings:
            raise HTTPException(status_code=503, detail='Configuração do catálogo indisponível')
        categories = conn.execute('''WITH RECURSIVE category_tree AS (
            SELECT id,parent_id,name,name::text AS path,id AS root_id,0 AS depth
            FROM product_categories WHERE parent_id IS NULL AND active=TRUE
            UNION ALL
            SELECT child.id,child.parent_id,child.name,(parent.path || ' / ' || child.name)::text,
                   parent.root_id,parent.depth+1
            FROM product_categories child JOIN category_tree parent ON child.parent_id=parent.id
            WHERE child.active=TRUE
        ) SELECT id::text,parent_id::text,name,path,root_id::text,depth
          FROM category_tree ORDER BY path''').fetchall()
        overrides = conn.execute('''SELECT category_id::text,is_visible
            FROM order_catalog_category_visibility_overrides''').fetchall()
        brand_rows = conn.execute(f'''{PRODUCT_FACET_CTES}
            SELECT DISTINCT coverage.category_id::text AS category_id,brand.id::text AS brand_id,brand.name
            FROM category_coverage coverage
            JOIN product_categories category ON category.id=coverage.category_id AND category.active=TRUE
            JOIN products p ON p.id=coverage.product_id AND p.active=TRUE
            JOIN catalog_product_brands pb ON pb.product_id=p.id
            JOIN brands brand ON brand.id=pb.brand_id AND brand.active=TRUE
            UNION
            SELECT exclusion.category_id::text AS category_id,brand.id::text AS brand_id,brand.name
            FROM order_catalog_category_brand_exclusions exclusion
            JOIN product_categories category ON category.id=exclusion.category_id AND category.active=TRUE
            JOIN brands brand ON brand.id=exclusion.brand_id AND brand.active=TRUE
            ORDER BY category_id,name,brand_id''').fetchall()
        exclusions = conn.execute('''SELECT category_id::text,brand_id::text
            FROM order_catalog_category_brand_exclusions''').fetchall()
        policy_rows = conn.execute('''SELECT category_id::text
            FROM order_catalog_category_brand_policies''').fetchall()
    selected = {str(value) for value in (settings['catalog_category_ids'] or [])}
    categories_by_id = {row['id']: row for row in categories}
    category_overrides = {row['category_id']: bool(row['is_visible']) for row in overrides}
    disabled = {(row['category_id'],row['brand_id']) for row in exclusions}
    explicit_brand_policy = {row['category_id'] for row in policy_rows}
    category_items = []
    for row in categories:
        cursor = row
        enabled = True
        if settings['catalog_category_selection_enabled']:
            enabled = row['root_id'] in selected
            while cursor:
                if cursor['id'] in category_overrides:
                    enabled = category_overrides[cursor['id']]
                    break
                cursor = categories_by_id.get(cursor['parent_id']) if cursor['parent_id'] else None
        cursor = row
        effective_brand_policy_id = None
        while cursor:
            if cursor['id'] in explicit_brand_policy:
                effective_brand_policy_id = cursor['id']
                break
            cursor = categories_by_id.get(cursor['parent_id']) if cursor['parent_id'] else None
        brands = [{'id': brand['brand_id'], 'name': brand['name'],
                   'enabled': (effective_brand_policy_id or row['id'], brand['brand_id']) not in disabled}
                  for brand in brand_rows if brand['category_id'] == row['id']]
        category_items.append({**row,'enabled':enabled,'brands':brands})
    return {'updated_at': settings['updated_at'], 'categories': category_items}


@app.put('/api/admin/catalog-visibility')
def save_catalog_visibility(payload: CatalogVisibilityIn, request: Request):
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail='O catálogo operacional ainda não suporta a configuração global de visibilidade')
    selected = [str(value) for value in payload.category_ids]
    group_ids = [str(group.category_id) for group in payload.groups]
    if len(selected) != len(set(selected)) or len(group_ids) != len(set(group_ids)):
        raise HTTPException(status_code=422, detail='Categoria repetida na configuração')
    actor = str((request.state.panel_user or {}).get('username') or '').strip()[:160]
    if not actor:
        raise HTTPException(status_code=403, detail='Responsável indisponível')
    with db() as conn:
        settings = conn.execute('SELECT updated_at FROM order_reservation_settings WHERE singleton=TRUE FOR UPDATE').fetchone()
        if not settings:
            raise HTTPException(status_code=503, detail='Configuração do catálogo indisponível')
        if settings['updated_at'] != payload.expected_updated_at:
            raise HTTPException(status_code=409, detail='Configuração alterada em outra sessão; atualize a tela')
        categories = conn.execute('''WITH RECURSIVE category_tree AS (
            SELECT id,parent_id FROM product_categories WHERE parent_id IS NULL AND active=TRUE
            UNION ALL SELECT child.id,child.parent_id FROM product_categories child
              JOIN category_tree parent ON child.parent_id=parent.id WHERE child.active=TRUE
        ) SELECT id::text,parent_id::text FROM category_tree''').fetchall()
        category_by_id = {row['id']: row for row in categories}
        roots = {row['id'] for row in categories if row['parent_id'] is None}
        states = payload.category_states
        state_map = None
        if states is not None:
            state_ids = [str(item.get('category_id') or '') for item in states]
            if len(state_ids) != len(set(state_ids)) or set(state_ids) != set(category_by_id):
                raise HTTPException(status_code=409, detail='Categorias alteradas; atualize a tela')
            if any(type(item.get('enabled')) is not bool for item in states):
                raise HTTPException(status_code=422, detail='Estado de visibilidade inválido')
            state_map = {str(item['category_id']): item['enabled'] for item in states}
            if set(selected) != {category_id for category_id, enabled in state_map.items() if enabled}:
                raise HTTPException(status_code=422, detail='A seleção de categorias está inconsistente')
        if set(group_ids) != set(category_by_id) or not set(selected).issubset(category_by_id):
            raise HTTPException(status_code=409, detail='Categorias alteradas; atualize a tela')
        brands = {str(row['id']) for row in conn.execute('SELECT id FROM brands WHERE active=TRUE').fetchall()}
        for group in payload.groups:
            disabled = [str(value) for value in group.disabled_brand_ids]
            if len(disabled) != len(set(disabled)) or not set(disabled).issubset(brands):
                raise HTTPException(status_code=409, detail='Fabricantes alterados; atualize a tela')
            conn.execute('''INSERT INTO order_catalog_category_brand_policies(category_id,updated_at)
                VALUES (%s,now()) ON CONFLICT(category_id) DO UPDATE SET updated_at=now()''',
                (str(group.category_id),))
            conn.execute('''DELETE FROM order_catalog_category_brand_exclusions WHERE category_id=%s
                AND brand_id IN (SELECT id FROM brands WHERE active=TRUE)''', (str(group.category_id),))
            for brand_id in disabled:
                conn.execute('''INSERT INTO order_catalog_category_brand_exclusions(category_id,brand_id)
                    VALUES (%s,%s)''', (str(group.category_id), brand_id))
        if state_map is not None:
            for category_id, enabled in state_map.items():
                conn.execute('''INSERT INTO order_catalog_category_visibility_overrides(category_id,is_visible,updated_at)
                    VALUES (%s,%s,now()) ON CONFLICT(category_id) DO UPDATE
                    SET is_visible=EXCLUDED.is_visible,updated_at=now()''', (category_id, enabled))
        # The legacy selection stores only active roots. Per-subcategory state
        # and manufacturer exclusions are stored by exact category in overrides.
        visible_roots = sorted(root_id for root_id in roots if state_map is None and root_id in selected
                               or state_map is not None and state_map.get(root_id, False))
        updated = conn.execute('''UPDATE order_reservation_settings SET catalog_category_ids=%s::uuid[],
            catalog_category_selection_enabled=TRUE,catalog_brand_ids=ARRAY[]::uuid[],updated_at=now(),updated_by=%s
            WHERE singleton=TRUE RETURNING updated_at''', (visible_roots, actor)).fetchone()
        conn.execute('''INSERT INTO audit_events(event_type,entity_type,payload)
            VALUES ('catalog_visibility_updated','catalog',%s::jsonb)''',
            (json.dumps({'actor': actor, 'visible_categories': len(selected), 'visible_roots': len(visible_roots), 'groups': len(group_ids)}),))
    return {'updated_at': updated['updated_at']}



@app.get("/api/settings/auto-refresh")
def get_panel_auto_refresh_settings():
    with db() as conn:
        row = conn.execute("SELECT interval_seconds,updated_at,updated_by FROM panel_auto_refresh_settings WHERE singleton=TRUE").fetchone()
    if not row:
        raise HTTPException(status_code=503, detail="Configuração de atualização não instalada")
    return row


@app.put("/api/settings/auto-refresh")
def save_panel_auto_refresh_settings(payload: PanelAutoRefreshSettingsIn, request: Request):
    actor = str(request.state.panel_user.get("display_name") or request.state.panel_user.get("username") or "Operador")[:180]
    with db() as conn:
        row = conn.execute(
            """UPDATE panel_auto_refresh_settings SET interval_seconds=%s,updated_by=%s,updated_at=now()
               WHERE singleton=TRUE RETURNING interval_seconds,updated_at,updated_by""",
            (payload.interval_seconds, actor),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=503, detail="Configuração de atualização não instalada")
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,payload)
               VALUES ('panel_auto_refresh_settings_updated','panel_auto_refresh_settings',%s::jsonb)""",
            (json.dumps({"interval_seconds": payload.interval_seconds, "updated_by": actor}),),
        )
        conn.commit()
    return row


@app.put("/api/orders/settings")
def save_order_reservation_settings(payload: OrderReservationSettingsIn, request: Request):
    if payload.enabled and operational_catalog.configured():
        raise HTTPException(status_code=409, detail="As reservas não estão integradas ao catálogo operacional; a configuração não foi ativada")
    actor = str(request.state.panel_user.get("display_name") or request.state.panel_user.get("username") or "Operador")[:180]
    with db() as conn:
        existing = conn.execute('''SELECT catalog_category_ids,catalog_brand_ids,catalog_category_selection_enabled
            FROM order_reservation_settings WHERE singleton=TRUE FOR UPDATE''').fetchone()
        if not existing:
            raise HTTPException(status_code=503, detail="A configuração de reservas ainda não foi instalada")
        for name in ('catalog_category_ids', 'catalog_brand_ids', 'catalog_category_selection_enabled'):
            if name not in payload.model_fields_set:
                continue
            before = existing[name]
            after = getattr(payload, name)
            if isinstance(after, list):
                before, after = {str(value) for value in (before or [])}, {str(value) for value in after}
            if before != after:
                raise HTTPException(status_code=409, detail='Catálogo alterado; atualize a tela e use a configuração de exibição')
        row = conn.execute(
            """UPDATE order_reservation_settings
               SET enabled=%s,expiration_days=%s,updated_by=%s,updated_at=now()
               WHERE singleton=TRUE
               RETURNING enabled,expiration_days,catalog_category_ids,catalog_brand_ids,catalog_category_selection_enabled,updated_at,updated_by""",
            (payload.enabled, payload.expiration_days, actor),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=503, detail="A configuração de reservas ainda não foi instalada")
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,payload)
               VALUES ('order_reservation_settings_updated','order_reservation_settings',%s::jsonb)""",
            (json.dumps({"enabled": payload.enabled, "expiration_days": payload.expiration_days, "catalog_category_ids": [str(value) for value in (row['catalog_category_ids'] or [])], "catalog_brand_ids": [str(value) for value in (row['catalog_brand_ids'] or [])], "catalog_category_selection_enabled": row['catalog_category_selection_enabled'], "updated_by": actor}),),
        )
        conn.commit()
    return {**row, "reservation_backend_available": not operational_catalog.configured()}


@app.get("/api/orders")
def list_customer_orders(request: Request,
    search: str = Query(default="", max_length=200),
    customer_id: UUID | None = None,
    product_id: UUID | None = None,
    status: str | None = None,
    lifecycle: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    summary: bool = Query(default=False),
):
    expire_order_reservations()
    if status and status not in ORDER_STATUSES:
        raise HTTPException(status_code=422, detail="Situação de pedido inválida")
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="A data inicial deve ser anterior à data final")
    where = ["TRUE"]
    params: list[Any] = []
    from .orders_lifecycle import lifecycle_condition
    condition = lifecycle_condition(lifecycle)
    if condition: where.append(condition)
    if customer_id:
        where.append("o.customer_id=%s")
        params.append(customer_id)
    if product_id:
        where.append("EXISTS (SELECT 1 FROM customer_order_items fi WHERE fi.order_id=o.id AND fi.product_id=%s)")
        params.append(product_id)
    if status:
        where.append("o.status=%s")
        params.append(status)
    if from_date:
        where.append("o.requested_at >= %s")
        params.append(_day_bound(from_date))
    if to_date:
        where.append("o.requested_at < %s")
        params.append(_day_bound(to_date, next_day=True))
    term = search.strip()
    if term:
        pattern = f"%{term}%"
        where.append("""(o.customer_name_snapshot ILIKE %s OR o.customer_phone_snapshot ILIKE %s
                    OR COALESCE(o.customer_commercial_name_snapshot,c.commercial_name,'') ILIKE %s
                    OR o.order_number::text ILIKE %s OR EXISTS (
                      SELECT 1 FROM customer_order_items si WHERE si.order_id=o.id
                      AND (si.product_name_snapshot ILIKE %s OR COALESCE(si.sku_snapshot,'') ILIKE %s)))""")
        params.extend([pattern, pattern, pattern, pattern, pattern, pattern])
    clause = " AND ".join(where)
    with db() as conn:
        total = conn.execute(f"SELECT count(*) AS total FROM customer_orders o LEFT JOIN contacts c ON c.id=o.customer_id WHERE {clause}", params).fetchone()["total"]
        if summary:
            rows = conn.execute(
                f"""SELECT o.id,o.order_number, {_WA4_LINK_SQL} AS wa4_linked,
                       COALESCE(o.metadata->'paid_print_stock_applied'='true'::jsonb,false) AS wa4_stock_applied,
                      o.customer_name_snapshot,o.customer_phone_snapshot,
                          o.status,o.source,o.sale_origin,o.requested_at,o.reservation_status,o.reservation_expires_at,
                          print_message.id AS print_message_id,print_message.sale_origin AS print_message_sale_origin,
                          EXISTS (SELECT 1 FROM customer_order_events ve WHERE ve.order_id=o.id
                                  AND ve.event_type='comprovante_pagamento_emitido') AS payment_voucher_issued,
                          EXISTS (SELECT 1 FROM customer_order_checkouts co WHERE co.order_id=o.id) AS payment_confirmed,
                          COALESCE((SELECT json_agg(json_build_object(
                            'name',i.product_name_snapshot,'quantity',i.quantity)
                            ORDER BY i.created_at,i.id)
                            FROM customer_order_items i WHERE i.order_id=o.id),'[]'::json) AS items
                   FROM customer_orders o LEFT JOIN contacts c ON c.id=o.customer_id
                   LEFT JOIN print_agent_queue print_message ON print_message.order_id=o.id AND print_message.message_id IS NOT NULL
                   WHERE {clause}
                   ORDER BY o.requested_at DESC,o.order_number DESC LIMIT %s OFFSET %s""",
                [*params, limit, offset],
            ).fetchall()
        else:
            rows = conn.execute(
                f"""SELECT o.id,o.order_number, {_WA4_LINK_SQL} AS wa4_linked,
                       COALESCE(o.metadata->'paid_print_stock_applied'='true'::jsonb,false) AS wa4_stock_applied,
                      o.customer_id,o.customer_name_snapshot,o.customer_phone_snapshot,
                       o.customer_commercial_name_snapshot,o.status,o.source,o.sale_origin,o.requested_at,o.delivered_at,
                       o.needed_by,o.notes,o.created_at,o.updated_at,o.metadata,print_message.id AS print_message_id,
                       print_message.sale_origin AS print_message_sale_origin,
                       o.reservation_status,o.reservation_expires_at,
                        EXISTS (SELECT 1 FROM customer_order_events ve WHERE ve.order_id=o.id
                                AND ve.event_type='comprovante_pagamento_emitido') AS payment_voucher_issued,
                        EXISTS (SELECT 1 FROM customer_order_checkouts co WHERE co.order_id=o.id) AS payment_confirmed,
                       COALESCE((SELECT json_agg(json_build_object(
                         'id',i.id,'product_id',i.product_id,'name',i.product_name_snapshot,
                         'sku',i.sku_snapshot,'quantity',i.quantity,'unit',i.unit_snapshot,
                         'unit_price',i.unit_price_snapshot,'unit_price_paid',i.unit_price_paid_snapshot,
                         'delivered_at',i.delivered_at,'current_price',p.price,'category_name',pc.name,'status',i.status)
                         ORDER BY i.created_at,i.id) FROM customer_order_items i
                         LEFT JOIN products p ON p.id=i.product_id
                         LEFT JOIN product_categories pc ON pc.id=p.category_id WHERE i.order_id=o.id),'[]'::json) AS items
                FROM customer_orders o LEFT JOIN contacts c ON c.id=o.customer_id
                LEFT JOIN print_agent_queue print_message ON print_message.order_id=o.id AND print_message.message_id IS NOT NULL
                WHERE {clause}
                ORDER BY o.requested_at DESC,o.order_number DESC LIMIT %s OFFSET %s""",
                [*params, limit, offset],
            ).fetchall()
    return redact_cost({"items": rows, "total": total, "limit": limit, "offset": offset}, request)


def _next_customer_order_number_5digits(conn) -> int:
    row = conn.execute(
        "SELECT public.next_customer_order_number_5digits() AS number"
    ).fetchone()
    return int(row["number"])


@app.post("/api/orders/next-number")
def reserve_customer_order_number(payload: OrderNumberReservationIn):
    with db() as conn:
        customer = conn.execute(
            "SELECT id FROM contacts WHERE id=%s AND contact_type='cliente' AND active=TRUE FOR SHARE",
            (payload.customer_id,),
        ).fetchone()
        if not customer:
            raise HTTPException(status_code=404, detail="Cliente ativo não encontrado")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(payload.request_idempotency_key),))
        existing = conn.execute(
            """SELECT customer_id,order_number FROM customer_order_number_reservations
               WHERE request_idempotency_key=%s""",
            (payload.request_idempotency_key,),
        ).fetchone()
        if existing:
            if existing["customer_id"] != payload.customer_id:
                raise HTTPException(status_code=409, detail="Esta numeração pertence a outro cliente")
            number = int(existing["order_number"])
            if not 10000 <= number <= 99999:
                number = _next_customer_order_number_5digits(conn)
                conn.execute(
                    """UPDATE customer_order_number_reservations SET order_number=%s
                       WHERE request_idempotency_key=%s""",
                    (number, payload.request_idempotency_key),
                )
            return {"order_number": number, "credit_balance": customer_credits.balance(conn, payload.customer_id)}
        number = _next_customer_order_number_5digits(conn)
        conn.execute(
            """INSERT INTO customer_order_number_reservations
               (request_idempotency_key,customer_id,order_number) VALUES (%s,%s,%s)""",
            (payload.request_idempotency_key, payload.customer_id, number),
        )
        credit_balance = customer_credits.balance(conn, payload.customer_id)
        conn.commit()
    return {"order_number": number, "credit_balance": credit_balance}


@app.post("/api/orders", status_code=201)
def create_customer_order(payload: CustomerOrderIn, request: Request):
    print_agent_capture = bool(payload.print_message_id and payload.source == "whatsapp")
    if (request.state.panel_user.get("login_mode") != "admin"
            and payload.source not in {"painel", "balcao"}
            and not print_agent_capture):
        raise HTTPException(status_code=403, detail="O acesso Vendedor só pode registrar pedidos do painel ou venda avulsa")
    if payload.print_message_id and payload.source != "whatsapp":
        raise HTTPException(422, "Selecione WhatsApp para registrar a mensagem do agente de impressão")
    if payload.print_message_id:
        raise HTTPException(409, "Confirme o pagamento e registre a mensagem pela fila do WhatsApp 4")
    return redact_cost(_create_customer_order(payload, print_agent.actor(request)), request)


def _create_customer_order(payload: CustomerOrderIn, operator: str, connection=None, *, paid_print_intake=False, pending_intake=False):
    if pending_intake and (paid_print_intake or connection is None or not payload.print_message_id
            or payload.source != "whatsapp" or payload.reserve_stock or payload.apply_reservation_policy):
        raise ValueError("Invalid pending intake")
    if paid_print_intake and (connection is None or not payload.print_message_id or
                              payload.source != "whatsapp" or payload.reserve_stock or payload.apply_reservation_policy):
        raise ValueError("O registro pago do WhatsApp 4 exige transação e mensagem vinculada")
    reserve_stock = payload.reserve_stock
    reservation_settings = None
    if reserve_stock is None and payload.apply_reservation_policy:
        with db() as settings_conn:
            reservation_settings = settings_conn.execute(
                "SELECT enabled,expiration_days FROM order_reservation_settings WHERE singleton=TRUE"
            ).fetchone()
        if not reservation_settings:
            raise HTTPException(status_code=503, detail="A configuração de reservas ainda não foi instalada")
        reserve_stock = bool(reservation_settings["enabled"] and not operational_catalog.configured())
    elif reserve_stock is None:
        reserve_stock = False
    if reserve_stock:
        if operational_catalog.configured():
            raise HTTPException(status_code=409, detail="A reserva não está habilitada para o catálogo operacional. Nenhuma quantidade foi retida.")
        expire_order_reservations()
    with (db() if connection is None else nullcontext(connection)) as conn:
        if payload.request_idempotency_key:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(payload.request_idempotency_key),))
            existing = conn.execute(
                """SELECT id,order_number,customer_id,customer_name_snapshot,customer_phone_snapshot,
                          customer_commercial_name_snapshot,status,source,requested_at,delivered_at,
                          needed_by,notes,created_at,updated_at,metadata,reservation_status,reservation_expires_at
                   FROM customer_orders WHERE request_idempotency_key=%s""",
                (payload.request_idempotency_key,),
            ).fetchone()
            if existing:
                if str(existing["customer_id"]) != str(payload.customer_id):
                    raise HTTPException(status_code=409, detail="Esta chave de envio já foi usada por outro cliente")
                return existing
        if payload.print_message_id:
            print_agent.lock_message(conn, payload.print_message_id)
        if reserve_stock:
            reservation_settings = conn.execute(
                "SELECT enabled,expiration_days FROM order_reservation_settings WHERE singleton=TRUE FOR SHARE"
            ).fetchone()
            if not reservation_settings:
                raise HTTPException(status_code=503, detail="A configuração de reservas ainda não foi instalada")
            if not reservation_settings["enabled"]:
                raise HTTPException(status_code=409, detail="As reservas estão desativadas em Configurações > Pedidos")
        product_ids = sorted({str(item.product_id) for item in payload.items if item.product_id})
        requested_by_product: dict[str, Decimal] = {}
        approvals: dict[str, Decimal] = {}
        for item in payload.items:
            if item.allow_negative_stock:
                if payload.source != "balcao" or not item.product_id or payload.print_message_id:
                    raise HTTPException(422, "Estoque negativo exige confirmação em um item de balcão")
                key = str(item.product_id)
                approvals[key] = approvals.get(key, Decimal("0")) + item.quantity
            if item.product_id:
                key = str(item.product_id)
                requested_by_product[key] = requested_by_product.get(key, Decimal("0")) + item.quantity
        stock_by_product = _order_stock_availability(conn, product_ids, lock_products=True)
        if len(stock_by_product) != len(product_ids) or any(not product["active"] for product in stock_by_product.values()):
            raise HTTPException(status_code=422, detail="Um produto não existe ou foi desativado; atualize o pedido")
        # uncounted-available-20261124: somente itens com saldo conferido podem ser reservados.
        counted_product_ids = {str(pid) for pid, product in stock_by_product.items() if product["stock_counted_at"]}
        tracking_approval = {"negative_stock_approval": {
            key: str(value) for key, value in approvals.items()
            if key in counted_product_ids and Decimal(str(stock_by_product[key]["stock_quantity"] or 0)) <= 0
        }}
        for product_id, requested in requested_by_product.items():
            product = stock_by_product[product_id]
            # uncounted-available-20261124: sem saldo conferido a venda é permitida,
            # mas não gera reserva nem baixa de estoque.
            if not product["stock_counted_at"]:
                continue
            if product["stock_available_for_sale"] is None:
                raise HTTPException(
                    status_code=409,
                    detail=f"Estoque físico não conferido para {product['name']}. Faça a conferência antes de vender.",
                )
            available = Decimal(str(product["stock_available_for_sale"]))
            if not paid_print_intake and requested > available and not _allows_negative_stock(
                tracking_approval, product_id, requested, Decimal(str(product["stock_quantity"] or 0))
            ):
                raise HTTPException(
                    status_code=409,
                    detail=f"Estoque disponível insuficiente para {product['name']}: disponível {available}.",
                )
        customer = conn.execute(
            """SELECT id,name,phone,commercial_name FROM contacts
               WHERE id=%s AND contact_type='cliente' AND active=TRUE FOR SHARE""",
            (payload.customer_id,),
        ).fetchone()
        if not customer:
            raise HTTPException(status_code=404, detail="Cliente ativo não encontrado")
        if not customer["phone"]:
            raise HTTPException(status_code=422, detail="Atualize o telefone do cliente antes de abrir um pedido")
        reserved_number = None
        if payload.request_idempotency_key:
            number_reservation = conn.execute(
                """SELECT customer_id,order_number,used_at FROM customer_order_number_reservations
                   WHERE request_idempotency_key=%s FOR UPDATE""",
                (payload.request_idempotency_key,),
            ).fetchone()
            if number_reservation:
                if number_reservation["customer_id"] != payload.customer_id or number_reservation["used_at"]:
                    raise HTTPException(status_code=409, detail="Numeração do pedido inválida ou já utilizada")
                reserved_number = int(number_reservation["order_number"])
                if not 10000 <= reserved_number <= 99999:
                    reserved_number = _next_customer_order_number_5digits(conn)
                    conn.execute(
                        """UPDATE customer_order_number_reservations SET order_number=%s
                           WHERE request_idempotency_key=%s""",
                        (reserved_number, payload.request_idempotency_key),
                    )
        customer_name_snapshot = customer["name"]
        customer_phone_snapshot = customer["phone"]
        customer_commercial_name_snapshot = customer["commercial_name"]
        order_source = payload.source
        order_sale_origin = payload.sale_origin
        if order_sale_origin is None and not (paid_print_intake or pending_intake):
            order_sale_origin = "presencial" if order_source == "balcao" else (
                "whatsapp" if order_source in {"whatsapp", "bot"} else None
            )
        if payload.print_message_id and not ((paid_print_intake or pending_intake) and order_sale_origin is None) and order_sale_origin != payload.print_message_origin:
            raise HTTPException(status_code=422, detail="A origem comercial precisa coincidir com a opção escolhida para a mensagem do WhatsApp 4")
        order_metadata = {
            **({"capture_channel": "wa4"} if paid_print_intake or pending_intake else {}),
            "customer_mode": "cadastrado",
            "credit_requested": payload.credit_requested,
            "inventory_tracking_version": 1,
            "reserve_stock": reserve_stock and any(
                item.product_id and str(item.product_id) in counted_product_ids for item in payload.items
            ),
        }
        has_reservations = bool(order_metadata["reserve_stock"])
        if tracking_approval["negative_stock_approval"]:
            order_metadata.update(tracking_approval, negative_stock_approved_by=operator)
        if payload.needed_by and _aware_datetime(payload.needed_by) < datetime.now(BRAZIL_TZ):
            raise HTTPException(status_code=422, detail="O prazo desejado não pode estar no passado")
        resolved_items = []
        for item in payload.items:
            if item.product_id:
                product = conn.execute(
                    "SELECT id,name,sku,unit,price,active FROM products WHERE id=%s FOR SHARE",
                    (item.product_id,),
                ).fetchone()
                if not product or not product["active"]:
                    raise HTTPException(status_code=422, detail="Produto não encontrado ou inativo")
                supplier = conn.execute(
                    """SELECT s.id,s.name FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                       WHERE ps.product_id=%s AND s.active=TRUE
                       ORDER BY (ps.supplier_id=%s) DESC,ps.is_primary DESC,lower(s.name) LIMIT 1""",
                    (product["id"], item.supplier_id),
                ).fetchone()
                if item.supplier_id and (not supplier or str(supplier["id"]) != str(item.supplier_id)):
                    raise HTTPException(status_code=422, detail="O fornecedor escolhido não está vinculado ao produto")
                resolved_items.append((item, product["id"], product["name"], product["sku"], product["unit"], product["price"],
                                       supplier["id"] if supplier else None, supplier["name"] if supplier else None))
            else:
                product_name = " ".join((item.product_name or "").split())
                if not product_name:
                    raise HTTPException(status_code=422, detail="Selecione um produto ou informe a descrição do item solicitado")
                unit = " ".join(item.unit.split())
                if not unit:
                    raise HTTPException(status_code=422, detail="Informe a unidade do item solicitado")
                if item.supplier_id:
                    raise HTTPException(status_code=422, detail="Vincule um produto do catálogo antes de selecionar fornecedor")
                resolved_items.append((item, None, product_name, item.sku, unit, item.unit_price, None, None))
        order = conn.execute(
            """INSERT INTO customer_orders
               (order_number,customer_id,customer_name_snapshot,customer_phone_snapshot,customer_commercial_name_snapshot,source,sale_origin,needed_by,notes,metadata,
                reservation_status,reservation_expires_at,request_idempotency_key)
               VALUES (COALESCE(%s,public.next_customer_order_number_5digits()),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                       CASE WHEN %s THEN now() + (%s * interval '1 day') ELSE NULL END,%s)
               RETURNING id,order_number,customer_id,customer_name_snapshot,customer_phone_snapshot,
                         customer_commercial_name_snapshot,status,source,sale_origin,requested_at,delivered_at,needed_by,notes,created_at,updated_at,metadata,
                         reservation_status,reservation_expires_at""",
            (reserved_number, customer["id"], customer_name_snapshot, customer_phone_snapshot,
             customer_commercial_name_snapshot, order_source, order_sale_origin,
             _aware_datetime(payload.needed_by) if payload.needed_by else None, payload.notes,
             json.dumps(order_metadata), "active" if has_reservations else "none", has_reservations,
             reservation_settings["expiration_days"] if has_reservations else 0,
             payload.request_idempotency_key),
        ).fetchone()
        if reserved_number is not None:
            conn.execute(
                """UPDATE customer_order_number_reservations SET used_at=now()
                   WHERE request_idempotency_key=%s""",
                (payload.request_idempotency_key,),
            )
        for item, product_id, name, sku, unit, price, supplier_id, supplier_name in resolved_items:
            reservar_item = bool(has_reservations and product_id and str(product_id) in counted_product_ids)
            inserted_item = conn.execute(
                """INSERT INTO customer_order_items
                   (order_id,product_id,product_name_snapshot,sku_snapshot,quantity,unit_snapshot,
                    unit_price_snapshot,product_attributes,notes,supplier_id,supplier_name_snapshot,status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (order["id"], product_id, name, sku, item.quantity, unit, price,
                 json.dumps(item.attributes), item.notes, supplier_id, supplier_name,
                 "reservado" if reservar_item else "solicitado"),
            ).fetchone()
            if reservar_item:
                conn.execute(
                    """INSERT INTO customer_order_stock_reservations
                       (order_id,order_item_id,product_id,quantity,expires_at)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (order["id"], inserted_item["id"], product_id, item.quantity, order["reservation_expires_at"]),
                )
        conn.execute(
            """INSERT INTO customer_order_events(order_id,event_type,new_status,description,metadata)
               VALUES (%s,%s,'solicitado',%s,%s::jsonb)""",
            (order["id"], "pedido_criado_reserva" if has_reservations else "pedido_criado",
             "Pedido registrado e estoque reservado" if has_reservations else "Pedido registrado sem reserva temporária",
             json.dumps({"reservation_status": "active" if has_reservations else "none",
                         "capture_source": order_source, "sale_origin": order_sale_origin,
                         "reservation_expires_at": (order["reservation_expires_at"].isoformat() if order.get("reservation_expires_at") else None)})),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES (%s,'customer_order',%s,%s::jsonb)""",
            ("created_with_stock_reservation" if has_reservations else "created", order["id"],
             json.dumps({"order_number": order["order_number"], "items": len(resolved_items),
                         "capture_source": order_source, "sale_origin": order_sale_origin,
                         "customer_mode": "cadastrado", "reserve_stock": has_reservations})),
        )
        if payload.print_message_id:
            print_agent.associate_message(conn, payload.print_message_id, order["id"],
                                          order_sale_origin, operator)
        if connection is None:
            conn.commit()
    return order



def _wa4_linked(conn, order_id, metadata):
    # Mutations hold the order lock. Detail reads are informational. A print job alone can be a counter sale.
    return (metadata.get("capture_channel") == "wa4"
            or "paid_print_stock_applied" in metadata
            or bool(conn.execute("""SELECT 1 FROM print_agent_queue
                   WHERE order_id=%s AND message_id IS NOT NULL
                   UNION ALL SELECT 1 FROM customer_order_events
                   WHERE order_id=%s AND event_type='whatsapp_04_vinculado' LIMIT 1""",
                   (order_id, order_id)).fetchone()))


def _guard_wa4(conn, order_id, metadata, *, dispatch=False):
    metadata = metadata or {}
    if _wa4_linked(conn, order_id, metadata):
        if dispatch and metadata.get("paid_print_stock_applied") is True:
            return  # Checkout, tracking and ready status are checked by dispatch.
        raise HTTPException(409, "WA4 em conferência. Verifique pagamento e baixa no histórico.")


@app.get("/api/orders/direct-print-status")
def counter_sale_print_status(request: Request):
    if not (_panel_has(request, "orders:create") and _panel_has(request, "orders:deliver")):
        return {"ready": False}
    with db() as conn:
        return {"ready": print_agent.native_printer_ready(conn)}


@app.get("/api/orders/{order_id}")
def get_customer_order(order_id: UUID, request: Request):
    expire_order_reservations()
    with db() as conn:
        order = conn.execute(
            """SELECT id,order_number,customer_id,customer_name_snapshot,customer_phone_snapshot,
                      customer_commercial_name_snapshot,status,source,sale_origin,requested_at,delivered_at,
                      needed_by,notes,created_at,updated_at,metadata,reservation_status,reservation_expires_at
               FROM customer_orders WHERE id=%s""",
            (order_id,),
        ).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Pedido não encontrado")
        order["items"] = conn.execute(
            """SELECT i.*,p.price AS current_unit_price,pc.name AS category_name,
                      reservation.status AS reservation_status,reservation.expires_at AS reservation_expires_at,
                      COALESCE(NULLIF(p.metadata->>'default_warranty_days','')::integer,90) AS default_warranty_days,
                      COALESCE((SELECT json_agg(json_build_object(
                       'id',w.id,'warranty_number',w.warranty_number,'status',w.status,
                       'coverage_days',w.coverage_days,'starts_at',w.starts_at,'expires_at',w.expires_at)
                       ORDER BY w.created_at DESC) FROM warranties w WHERE w.order_item_id=i.id),'[]'::json) AS warranties
               FROM customer_order_items i
               LEFT JOIN products p ON p.id=i.product_id
               LEFT JOIN product_categories pc ON pc.id=p.category_id
               LEFT JOIN customer_order_stock_reservations reservation ON reservation.order_item_id=i.id
               WHERE i.order_id=%s ORDER BY i.created_at,i.id""",
            (order_id,),
        ).fetchall()
        order["events"] = conn.execute(
            "SELECT * FROM customer_order_events WHERE order_id=%s ORDER BY created_at DESC,id DESC",
            (order_id,),
        ).fetchall()
        order["checkout"] = conn.execute(
            "SELECT pickup_method,recipient_name,pickup_notes,payment_method,total_paid,cash_received,cash_change,credit_used,confirmed_at FROM customer_order_checkouts WHERE order_id=%s",
            (order_id,),
        ).fetchone()
        print_message = conn.execute("SELECT id,sale_origin FROM print_agent_queue WHERE order_id=%s AND message_id IS NOT NULL", (order_id,)).fetchone()
        order["print_message_id"] = print_message["id"] if print_message else None
        order["print_message_sale_origin"] = print_message["sale_origin"] if print_message else None
        order["wa4_linked"] = bool(print_message) or _wa4_linked(conn, order_id, order["metadata"] or {})
        order["wa4_stock_applied"] = (order["metadata"] or {}).get("paid_print_stock_applied") is True
        if not print_message and order["wa4_linked"]:
            order["metadata"] = {**(order["metadata"] or {}), "capture_channel": "wa4"}
        order["credit_balance"] = customer_credits.balance(conn, order["customer_id"]) if order.get("customer_id") else 0
    return redact_cost(order, request)


@app.post("/api/orders/{order_id}/payment-voucher")
def issue_customer_order_payment_voucher(order_id: UUID, payload: OrderPaymentVoucherIn, request: Request):
    return _issue_payment_voucher(order_id, payload, request)


def _issue_payment_voucher(order_id: UUID, payload: OrderPaymentVoucherIn, request: Request, connection=None):
    """Issue/reissue an 80 mm cashier voucher and reserve known catalog stock, without taking payment or stock out."""
    if not payload.seller_id:
        raise HTTPException(status_code=422,detail='Selecione o vendedor antes de emitir o comprovante; atualize a tela se a opção não aparecer')
    if connection is None:
        expire_order_reservations()
    actor = str(request.state.panel_user.get("display_name") or request.state.panel_user.get("username") or "Operador")[:180]
    supplied = {item.item_id: item.unit_price for item in payload.items}
    if len(supplied) != len(payload.items):
        raise HTTPException(status_code=422, detail="O mesmo item foi informado mais de uma vez")
    with (db() if connection is None else nullcontext(connection)) as conn:
        order = conn.execute(
            "SELECT id,order_number,status,metadata FROM customer_orders WHERE id=%s FOR UPDATE", (order_id,)
        ).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Pedido não encontrado")
        _guard_wa4(conn, order_id, order["metadata"])
        seller = _active_sales_staff(conn,payload.seller_id)
        if not seller:
            raise HTTPException(status_code=422,detail="Selecione um vendedor ativo antes de emitir o comprovante")
        if order["status"] in {"cancelado", "entregue"}:
            raise HTTPException(status_code=409, detail="Pedido cancelado ou entregue não pode gerar comprovante de pagamento")
        if conn.execute("SELECT 1 FROM customer_order_checkouts WHERE order_id=%s", (order_id,)).fetchone():
            raise HTTPException(status_code=409, detail="Pagamento já confirmado; consulte o comprovante registrado")
        rows = conn.execute(
            """SELECT id,product_id,product_name_snapshot,sku_snapshot,quantity,unit_snapshot,
                      unit_price_snapshot,status
               FROM customer_order_items WHERE order_id=%s ORDER BY created_at,id FOR UPDATE""",
            (order_id,),
        ).fetchall()
        active_rows = [row for row in rows if row["status"] not in {"entregue", "cancelado", "indisponivel"}]
        if not active_rows:
            raise HTTPException(status_code=409, detail="O pedido não tem itens disponíveis para emitir o comprovante")
        expected_ids = {row["id"] for row in active_rows}
        if set(supplied) != expected_ids:
            raise HTTPException(status_code=422, detail="Atualize os itens do pedido antes de emitir o comprovante")
        for row in active_rows:
            price = row["unit_price_snapshot"]
            if price is None:
                raise HTTPException(status_code=409, detail=f"Informe o preço de {row['product_name_snapshot']} antes de emitir o comprovante")
            if supplied[row["id"]] != Decimal(str(price)):
                raise HTTPException(status_code=409, detail="O preço do pedido mudou. Atualize a tela e emita um comprovante novo")

        product_ids = sorted({str(row["product_id"]) for row in active_rows if row["product_id"]})
        if product_ids and operational_catalog.configured():
            raise HTTPException(status_code=409, detail="A reserva de estoque ainda não está integrada ao catálogo operacional; o pedido não foi enviado ao caixa")
        settings = conn.execute(
            "SELECT expiration_days FROM order_reservation_settings WHERE singleton=TRUE FOR SHARE"
        ).fetchone()
        if not settings:
            raise HTTPException(status_code=503, detail="A configuração de prazo de reserva ainda não foi instalada")
        expiration_days = int(settings["expiration_days"])
        expires_at = conn.execute(
            "SELECT now() + (%s * interval '1 day') AS expires_at", (expiration_days,)
        ).fetchone()["expires_at"]

        products = conn.execute(
            """SELECT id,stock_quantity,stock_counted_at,active,name
               FROM products WHERE id=ANY(%s::uuid[]) ORDER BY id FOR UPDATE""",
            (product_ids,),
        ).fetchall() if product_ids else []
        product_by_id = {str(product["id"]): product for product in products}
        if len(product_by_id) != len(product_ids) or any(not product["active"] for product in products):
            raise HTTPException(status_code=409, detail="Um produto do pedido foi desativado ou removido; revise o pedido")
        # uncounted-available-20261124: itens sem saldo conferido seguem no pedido,
        # porém não são reservados nem baixados do estoque.
        counted_product_ids = sorted({str(product["id"]) for product in products if product["stock_counted_at"]})
        product_ids = counted_product_ids

        reserved_rows = conn.execute(
            """SELECT r.product_id::text AS product_id,COALESCE(sum(r.quantity),0) AS quantity,
                      COALESCE(sum(r.quantity) FILTER (WHERE r.order_id=%s),0) AS this_order_quantity
               FROM customer_order_stock_reservations r
               LEFT JOIN customer_order_checkouts paid ON paid.order_id=r.order_id
               WHERE r.product_id=ANY(%s::uuid[]) AND r.status='active'
                 AND (r.expires_at>now() OR paid.order_id IS NOT NULL)
               GROUP BY r.product_id""",
            (str(order_id), product_ids),
        ).fetchall() if product_ids else []
        reserved_by_product = {str(row["product_id"]): Decimal(str(row["quantity"] or 0)) for row in reserved_rows}
        this_order_by_product = {str(row["product_id"]): Decimal(str(row["this_order_quantity"] or 0)) for row in reserved_rows}
        requested_by_product: dict[str, Decimal] = {}
        for row in active_rows:
            if row["product_id"]:
                key = str(row["product_id"])
                requested_by_product[key] = requested_by_product.get(key, Decimal("0")) + Decimal(str(row["quantity"]))
        for product_id, requested in requested_by_product.items():
            product = product_by_id[product_id]
            if not product["stock_counted_at"]:
                continue
            other_reserved = reserved_by_product.get(product_id, Decimal("0")) - this_order_by_product.get(product_id, Decimal("0"))
            available = Decimal(str(product["stock_quantity"] or 0)) - other_reserved
            if requested > available and not _allows_negative_stock(
                order["metadata"] or {}, product_id, requested, Decimal(str(product["stock_quantity"] or 0))
            ):
                raise HTTPException(status_code=409, detail=f"Estoque disponível insuficiente para {product['name']}: disponível {max(available, Decimal('0'))}.")

        for row in active_rows:
            if not row["product_id"] or str(row["product_id"]) not in set(product_ids):
                continue
            conn.execute(
                """INSERT INTO customer_order_stock_reservations
                   (order_id,order_item_id,product_id,quantity,status,expires_at,released_at,consumed_at)
                   VALUES (%s,%s,%s,%s,'active',%s,NULL,NULL)
                   ON CONFLICT (order_item_id) DO UPDATE SET
                     quantity=EXCLUDED.quantity,status='active',expires_at=EXCLUDED.expires_at,
                     released_at=NULL,consumed_at=NULL,updated_at=now()""",
                (order_id, row["id"], row["product_id"], row["quantity"], expires_at),
            )
            conn.execute(
                """UPDATE customer_order_items SET status='reservado',updated_at=now()
                   WHERE id=%s AND status='solicitado'""",
                (row["id"],),
            )
        tracking = dict(order["metadata"] or {})
        tracking.update({"inventory_tracking_version": 1, "reserve_stock": bool(product_ids),
                         "seller_name":seller['display_name'],"seller_id":str(seller['id'])})
        conn.execute("""INSERT INTO customer_order_sellers(order_id,seller_id,seller_name_snapshot)
            VALUES (%s,%s,%s) ON CONFLICT(order_id) DO UPDATE SET seller_id=EXCLUDED.seller_id,
            seller_name_snapshot=EXCLUDED.seller_name_snapshot,updated_at=now()""",
            (str(order_id),str(seller['id']),seller['display_name']))
        if order["status"] == "solicitado":
            conn.execute(
                "UPDATE customer_orders SET status='confirmado',metadata=%s::jsonb,updated_at=now(),reservation_expires_at=%s WHERE id=%s",
                (json.dumps(tracking), expires_at if product_ids else None, order_id),
            )
            new_status = "confirmado"
        else:
            conn.execute(
                "UPDATE customer_orders SET metadata=%s::jsonb,updated_at=now(),reservation_expires_at=%s WHERE id=%s",
                (json.dumps(tracking), expires_at if product_ids else None, order_id),
            )
            new_status = order["status"]
        if product_ids:
            refresh_order_reservation_state(conn, order_id)
        voucher_items = []
        total = Decimal("0.00")
        for row in active_rows:
            price = Decimal(str(row["unit_price_snapshot"]))
            line_total = price * Decimal(str(row["quantity"]))
            total += line_total
            voucher_items.append({
                "item_id": str(row["id"]), "product_name": row["product_name_snapshot"],
                "sku": row["sku_snapshot"], "quantity": str(row["quantity"]),
                "unit": row["unit_snapshot"], "unit_price": str(price), "line_total": str(line_total),
            })
        if total != total.quantize(Decimal("0.01")):
            raise HTTPException(status_code=422, detail="Os itens geraram fração de centavo; revise os preços")
        voucher_metadata = {
            "voucher_version": 1, "items": voucher_items, "total": str(total),
            "seller_id":str(seller['id']),"seller_name":seller['display_name'],
            "reservation_expires_at": expires_at.isoformat() if product_ids else None,
            "stock_reserved": bool(product_ids),
        }
        event = conn.execute(
            """INSERT INTO customer_order_events
               (order_id,event_type,old_status,new_status,description,created_by,metadata)
               VALUES (%s,'comprovante_pagamento_emitido',%s,%s,
                       %s,%s,%s::jsonb)
               RETURNING id,created_at""",
            (order_id, order["status"], new_status,
             "Valores do balcão conferidos na finalização" if connection is not None else
             "Comprovante para pagamento emitido; aguardando retorno carimbado do caixa", actor, json.dumps(voucher_metadata)),
        ).fetchone()
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('order_payment_voucher_issued','customer_order',%s,%s::jsonb)""",
            (order_id, json.dumps({"order_number": order["order_number"], "total": str(total),
                                   "stock_reserved": bool(product_ids), "expires_at": voucher_metadata["reservation_expires_at"]})),
        )
        if connection is None:
            conn.commit()
    return {"order_id": order_id, "order_number": order["order_number"], "status": new_status,
            "voucher_event_id": event["id"], "issued_at": event["created_at"], "total": total,
            "payment_confirmed": False, "stock_outflows": 0, "reservation_expires_at": voucher_metadata["reservation_expires_at"]}


@app.post("/api/orders/{order_id}/checkout")
def checkout_customer_order(order_id: UUID, payload: OrderCheckoutIn, request: Request):
    return _checkout_order(order_id, payload, request)


def _checkout_order(order_id: UUID, payload: OrderCheckoutIn, request: Request, connection=None):
    """Record cashier-confirmed payment and authorize dispatch, without delivering or reducing stock."""
    if not payload.payment_confirmed:
        raise HTTPException(status_code=422, detail="Confirme que verificou o carimbo e o pagamento no caixa")
    recipient = payload.recipient_name.strip()
    if not recipient:
        raise HTTPException(status_code=422, detail="Informe quem receberá ou retirará o pedido")
    if payload.payment_method != "dinheiro" and payload.cash_received is not None:
        raise HTTPException(status_code=422, detail="Valor recebido em dinheiro só se aplica ao pagamento em espécie")
    if payload.payment_method == "dinheiro" and payload.cash_received is None:
        raise HTTPException(status_code=422, detail="Informe o valor recebido em dinheiro")
    actor = str(request.state.panel_user.get("display_name") or request.state.panel_user.get("username") or "Operador")[:180]
    supplied = {item.item_id: item.unit_price_paid for item in payload.items}
    if len(supplied) != len(payload.items):
        raise HTTPException(status_code=422, detail="O mesmo item foi informado mais de uma vez")
    with (db() if connection is None else nullcontext(connection)) as conn:
        order = conn.execute(
            "SELECT id,order_number,status,metadata,customer_id,source FROM customer_orders WHERE id=%s FOR UPDATE", (order_id,)
        ).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Pedido não encontrado")
        _guard_wa4(conn, order_id, order["metadata"])
        if conn.execute("SELECT 1 FROM customer_order_checkouts WHERE order_id=%s", (order_id,)).fetchone():
            raise HTTPException(status_code=409, detail="Pedido já efetivado; consulte o recebimento registrado")
        if order["status"] in {"cancelado", "entregue"}:
            raise HTTPException(status_code=409, detail="Este pedido não pode receber pagamento")
        voucher = conn.execute(
            """SELECT id,metadata,created_at FROM customer_order_events
               WHERE order_id=%s AND event_type='comprovante_pagamento_emitido'
               ORDER BY created_at DESC,id DESC LIMIT 1""",
            (order_id,),
        ).fetchone()
        if not voucher:
            raise HTTPException(status_code=409, detail="Emita o comprovante de pagamento antes de registrar o caixa")
        voucher_metadata = voucher["metadata"] if isinstance(voucher["metadata"], dict) else json.loads(voucher["metadata"] or "{}")
        voucher_items = voucher_metadata.get("items") or []
        voucher_by_id = {str(item.get("item_id")): item for item in voucher_items}
        rows = conn.execute(
            "SELECT id,product_id,quantity,status FROM customer_order_items WHERE order_id=%s ORDER BY id FOR UPDATE",
            (order_id,),
        ).fetchall()
        active_rows = [row for row in rows if row["status"] not in {"entregue", "cancelado", "indisponivel"}]
        if not active_rows or {str(row["id"]) for row in active_rows} != set(voucher_by_id):
            raise HTTPException(status_code=409, detail="Os itens mudaram após a emissão; gere um comprovante atualizado")
        if set(supplied) != {row["id"] for row in active_rows}:
            raise HTTPException(status_code=422, detail="Confira o valor de todos os itens ativos do comprovante")
        tracking = order["metadata"] or {}
        if tracking.get("inventory_tracking_version") != 1:
            raise HTTPException(status_code=409, detail="Rastreamento de estoque do pedido inválido; revise antes de registrar o caixa")
        total = Decimal("0.00")
        paid_prices = {}
        for row in active_rows:
            voucher_item = voucher_by_id[str(row["id"])]
            voucher_price = Decimal(str(voucher_item["unit_price"]))
            if Decimal(str(voucher_item["quantity"])) != Decimal(str(row["quantity"])):
                raise HTTPException(status_code=409, detail="A quantidade de um item mudou; emita outro comprovante")
            if supplied[row["id"]] != voucher_price:
                raise HTTPException(status_code=409, detail="O valor informado não corresponde ao comprovante carimbado")
            paid_prices[row["id"]] = voucher_price
            total += voucher_price * Decimal(str(row["quantity"]))
        if total != total.quantize(Decimal("0.01")):
            raise HTTPException(status_code=422, detail="A quantidade e os preços geraram fração de centavo; revise os itens")
        credit_notice = order["source"] == "whatsapp" and payload.pickup_method == "motoboy"
        if credit_notice and not payload.credit_notice_acknowledged:
            raise HTTPException(status_code=422, detail="Informe ao cliente a opção de crédito em devoluções com reembolso em espécie e confirme o aviso")
        credit_used = payload.credit_used
        if order["customer_id"] and total > 0:
            conn.execute("SELECT id FROM contacts WHERE id=%s FOR NO KEY UPDATE", (order["customer_id"],))
            if customer_credits.balance(conn, order["customer_id"]) > 0:
                if not credit_used and payload.credit_decision != "recusado":
                    raise HTTPException(422, "Ofereça o saldo ao cliente e registre se ele recusou o uso.")
                if credit_used and payload.credit_decision == "recusado":
                    raise HTTPException(422, "A decisão sobre o crédito não corresponde ao valor aplicado.")
        due = total - credit_used
        if due < 0 or (payload.payment_method == "credito" and (credit_used <= 0 or due != 0)):
            raise HTTPException(status_code=422, detail="Confira o crédito aplicado e o complemento do pedido")
        if credit_used and due == 0 and payload.payment_method != "credito":
            raise HTTPException(status_code=422, detail="Selecione Crédito quando ele cobrir todo o pedido")
        if payload.payment_method == "dinheiro" and payload.cash_received < due:
            raise HTTPException(status_code=422, detail="Valor em dinheiro insuficiente para o complemento do pedido")
        change = payload.cash_received - due if payload.payment_method == "dinheiro" else None
        if credit_used:
            if not order["customer_id"]:
                raise HTTPException(status_code=422, detail="Selecione o titular do crédito antes de registrar o pagamento")
            customer_credits.record(conn, order["customer_id"], "compra", credit_used, actor, order_id=order_id)
        for row in active_rows:
            if row["product_id"] and tracking.get("reserve_stock"):
                reservation = conn.execute(
                    "SELECT status,expires_at FROM customer_order_stock_reservations WHERE order_item_id=%s FOR UPDATE",
                    (row["id"],),
                ).fetchone()
                if not reservation or reservation["status"] != "active" or reservation["expires_at"] <= datetime.now(timezone.utc):
                    raise HTTPException(status_code=409, detail="A reserva venceu. Reemita o comprovante e confira o estoque antes de registrar o pagamento")
            conn.execute(
                "UPDATE customer_order_items SET status='pronto',unit_price_paid_snapshot=%s,updated_at=now() WHERE id=%s",
                (paid_prices[row["id"]], row["id"]),
            )
        conn.execute(
            """INSERT INTO customer_order_checkouts
               (order_id,pickup_method,recipient_name,pickup_notes,payment_method,total_paid,cash_received,cash_change,
                credit_used,credit_notice_at,credit_notice_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN now() END,%s)""",
            (order_id, payload.pickup_method, recipient, payload.pickup_notes, payload.payment_method,
             total, payload.cash_received, change, credit_used, credit_notice, actor if credit_notice else None),
        )
        conn.execute(
            "UPDATE customer_orders SET status='pronto',metadata=%s::jsonb,updated_at=now() WHERE id=%s",
            (json.dumps(tracking), order_id),
        )
        conn.execute(
            """INSERT INTO customer_order_events(order_id,event_type,old_status,new_status,description,created_by,metadata)
               VALUES (%s,'pagamento_confirmado',%s,'pronto','Pagamento conferido com comprovante carimbado; pedido liberado para expedição',%s,%s::jsonb)""",
            (order_id, order["status"], actor, json.dumps({"payment_method": payload.payment_method,
             "pickup_method": payload.pickup_method, "total_paid": str(total), "cash_change": str(change) if change is not None else None,
              "cashier_reference": (payload.cashier_reference or "").strip() or None,
              "voucher_event_id": str(voucher["id"]), "stock_outflows": 0, "dispatch_authorized": True,
              "credit_used": str(credit_used), "credit_decision": payload.credit_decision or ("usar" if credit_used else None), "credit_notice": "credito_whatsapp_motoboy_v1" if credit_notice else None})),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('order_payment_confirmed','customer_order',%s,%s::jsonb)""",
            (order_id, json.dumps({"order_number": order["order_number"], "total_paid": str(total),
                                   "payment_method": payload.payment_method, "cash_change": str(change) if change is not None else None,
                                   "dispatch_authorized": True, "stock_outflows": 0})),
        )
        if connection is None:
            conn.commit()
    return {"order_id": order_id, "order_number": order["order_number"], "status": "pronto",
            "total_paid": total, "credit_used": credit_used, "cash_change": change,
            "dispatch_authorized": True, "stock_outflows": 0}


@app.post("/api/orders/{order_id}/dispatch")
def dispatch_customer_order(order_id: UUID, payload: OrderDispatchIn, request: Request):
    return _dispatch_order(order_id, payload, request)


def _dispatch_order(order_id: UUID, payload: OrderDispatchIn, request: Request, connection=None):
    """Register the physical hand-off and inventory outflow after cashier confirmation."""
    if not payload.confirmed:
        raise HTTPException(status_code=422, detail="Confirme a retirada ou entrega física antes de registrar a saída")
    actor = str(request.state.panel_user.get("display_name") or request.state.panel_user.get("username") or "Operador")[:180]
    with (db() if connection is None else nullcontext(connection)) as conn:
        order = conn.execute(
            "SELECT id,order_number,status,source,sale_origin,metadata FROM customer_orders WHERE id=%s FOR UPDATE", (order_id,)
        ).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Pedido não encontrado")
        _guard_wa4(conn, order_id, order["metadata"], dispatch=True)
        checkout = conn.execute(
            "SELECT 1 FROM customer_order_checkouts WHERE order_id=%s FOR SHARE", (order_id,)
        ).fetchone()
        if not checkout:
            raise HTTPException(status_code=409, detail="O pagamento do caixa ainda não foi confirmado")
        if order["status"] == "entregue":
            raise HTTPException(status_code=409, detail="A saída deste pedido já foi registrada")
        if order["status"] != "pronto":
            raise HTTPException(status_code=409, detail="O pedido não está liberado para expedição")
        tracking = order["metadata"] or {}
        if tracking.get("inventory_tracking_version") != 1:
            raise HTTPException(status_code=409, detail="Rastreamento de estoque inválido; não foi feita saída")
        rows = conn.execute(
            """SELECT id,product_id,quantity,status,unit_price_paid_snapshot
               FROM customer_order_items WHERE order_id=%s ORDER BY created_at,id FOR UPDATE""",
            (order_id,),
        ).fetchall()
        active_rows = [row for row in rows if row["status"] not in {"entregue", "cancelado", "indisponivel"}]
        if not active_rows or any(row["status"] != "pronto" for row in active_rows):
            raise HTTPException(status_code=409, detail="Há itens sem pagamento ou não liberados; revise o pedido antes da saída")
        effects = []
        counter_order = order["source"] == "balcao" or order["sale_origin"] == "presencial"
        for row in active_rows:
            effect = _apply_order_item_stock_outflow(
                conn, order_id=order_id, order_number=order["order_number"], item_id=row["id"],
                product_id=row["product_id"], quantity=row["quantity"], metadata=tracking,
                counter_order=counter_order,
            )
            if effect:
                effects.append(effect)
            conn.execute(
                """UPDATE customer_order_items SET status='entregue',delivered_at=now(),
                   unit_cost_reference_snapshot=(SELECT cost FROM products WHERE id=customer_order_items.product_id),
                   updated_at=now() WHERE id=%s""",
                (row["id"],),
            )
        conn.execute(
            "UPDATE customer_orders SET status='entregue',delivered_at=now(),updated_at=now() WHERE id=%s",
            (order_id,),
        )
        event_metadata = {"stock_outflows": effects, "dispatch_notes": (payload.notes or "").strip() or None}
        conn.execute(
            """INSERT INTO customer_order_events(order_id,event_type,old_status,new_status,description,created_by,metadata)
               VALUES (%s,'pedido_entregue','pronto','entregue','Retirada/entrega confirmada; saída física registrada',%s,%s::jsonb)""",
            (order_id, actor, json.dumps(event_metadata)),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('order_dispatch_confirmed','customer_order',%s,%s::jsonb)""",
            (order_id, json.dumps({"order_number": order["order_number"], "stock_outflows": effects,
                                   "dispatch_notes": event_metadata["dispatch_notes"]})),
        )
        if connection is None:
            conn.commit()
    return {"order_id": order_id, "order_number": order["order_number"], "status": "entregue",
            "stock_outflows": len(effects)}



class CounterSaleIn(BaseModel):
    order: CustomerOrderIn
    seller_id: UUID
    payment_confirmed: bool
    payment_method: Literal["pix", "dinheiro", "credito"]
    cash_received: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    credit_decision: Literal["usar", "recusado"] | None = None
    credit_used: Decimal = Field(default=Decimal("0"), ge=0, max_digits=14, decimal_places=2)


@app.post("/api/orders/counter-sale")
def finalize_counter_sale(payload: CounterSaleIn, request: Request):
    if not (_panel_has(request, "orders:create") and _panel_has(request, "orders:deliver")):
        raise HTTPException(403, "Permissão necessária para vender e entregar pedidos")
    sale = payload.order
    if sale.source != "balcao" or sale.print_message_id or not sale.request_idempotency_key:
        raise HTTPException(422, "Informe uma venda de balcão identificada")
    if not payload.payment_confirmed or any(not item.product_id for item in sale.items):
        raise HTTPException(422, "Confirme o pagamento e vincule os itens ao catálogo")
    expire_order_reservations()
    operator = print_agent.actor(request)
    with db() as conn:
        order = _create_customer_order(sale.model_copy(update={"reserve_stock": False, "apply_reservation_policy": False,
                                                                 "sale_origin": "presencial"}), operator, connection=conn)
        order_id = order["id"]
        prior = conn.execute("SELECT id FROM print_agent_queue WHERE order_id=%s", (order_id,)).fetchone()
        if prior and order["status"] == "entregue":
            return {"order_number": order["order_number"], "print_queue_id": prior["id"]}
        if not print_agent.native_printer_ready(conn):
            raise HTTPException(409, "O coletor térmico está indisponível. Confira a conexão antes de finalizar.")
        if order["status"] != "solicitado" or order["source"] != "balcao":
            raise HTTPException(409, "O pedido já está em processamento. Consulte em Pedidos.")
        items = conn.execute("""SELECT id,unit_price_snapshot FROM customer_order_items
            WHERE order_id=%s ORDER BY id FOR UPDATE""", (order_id,)).fetchall()
        if any(item["unit_price_snapshot"] is None for item in items):
            raise HTTPException(422, "Informe o valor de venda de todos os itens")
        _issue_payment_voucher(order_id, OrderPaymentVoucherIn(
            seller_id=payload.seller_id, items=[OrderPaymentVoucherItemIn(
                item_id=item["id"], unit_price=item["unit_price_snapshot"]) for item in items]),
            request, connection=conn)
        _checkout_order(order_id, OrderCheckoutIn(
            pickup_method="cliente", recipient_name=order["customer_name_snapshot"],
            payment_confirmed=True, payment_method=payload.payment_method, cash_received=payload.cash_received,
            credit_decision=payload.credit_decision, credit_used=payload.credit_used,
            items=[OrderCheckoutItemIn(item_id=item["id"],unit_price_paid=item["unit_price_snapshot"]) for item in items]),
            request, connection=conn)
        _dispatch_order(order_id, OrderDispatchIn(confirmed=True), request, connection=conn)
        queue_id = print_agent.enqueue_counter_receipt(conn, order_id, operator)
        conn.commit()
    _invalidate_product_caches()
    return {"order_number": order["order_number"], "print_queue_id": queue_id}


@app.patch("/api/orders/{order_id}/status")
def set_customer_order_status(order_id: UUID, payload: CustomerOrderStatusIn, request: Request):
    expire_order_reservations()
    with db() as conn:
        order = conn.execute("SELECT id,order_number,status,reservation_status,metadata FROM customer_orders WHERE id=%s FOR UPDATE", (order_id,)).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Pedido não encontrado")
        if payload.status == "cancelado":
            _verify_finance_password_for_action(conn, request, payload.finance_password, action="o cancelamento do pedido")
        _guard_wa4(conn, order_id, order["metadata"])
        old_status = order["status"]
        if payload.status == old_status:
            return {"id": order_id, "status": old_status}
        payment = conn.execute("SELECT 1 FROM customer_order_checkouts WHERE order_id=%s", (order_id,)).fetchone()
        if payment:
            raise HTTPException(status_code=409, detail="Pagamento já registrado; use Registrar retirada/entrega ou o fluxo de devolução")
        if payload.status not in ORDER_TRANSITIONS.get(old_status, set()):
            raise HTTPException(status_code=409, detail=f"Transição não permitida: {old_status} → {payload.status}")
        if payload.status == "entregue":
            raise HTTPException(status_code=409, detail="Confirme primeiro o pagamento e depois use Registrar retirada/entrega")
        if payload.status == "pronto":
            raise HTTPException(status_code=409, detail="Somente a confirmação do pagamento pode liberar o pedido para expedição")
        row = conn.execute(
            """UPDATE customer_orders SET status=%s,
                      delivered_at=CASE WHEN %s='entregue' THEN COALESCE(delivered_at,now()) ELSE delivered_at END,
                      updated_at=now()
               WHERE id=%s RETURNING id,status,delivered_at,updated_at""",
            (payload.status, payload.status, order_id),
        ).fetchone()
        released = 0
        if payload.status == "cancelado":
            released = _release_order_reservations(conn, order_id)
            conn.execute(
                """UPDATE customer_order_items SET status='cancelado',updated_at=now()
                   WHERE order_id=%s AND status NOT IN ('entregue','cancelado')""",
                (order_id,),
            )
            refresh_order_reservation_state(conn, order_id)
            if released:
                conn.execute(
                    """INSERT INTO customer_order_events(order_id,event_type,description,metadata)
                       VALUES (%s,'reserva_liberada','Reserva liberada pelo cancelamento do pedido',%s::jsonb)""",
                    (order_id, json.dumps({"released_items": released})),
                )
            conn.execute(
                """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                   VALUES ('order_cancelled_with_finance_password','customer_order',%s,%s::jsonb)""",
                (order_id, json.dumps({"order_number": order["order_number"], "old_status": old_status,
                                       "actor": print_agent.actor(request), "finance_password_verified": True,
                                       "description": payload.description})),
            )
        conn.execute(
            """INSERT INTO customer_order_events(order_id,event_type,old_status,new_status,description)
               VALUES (%s,'status_alterado',%s,%s,%s)""",
            (order_id, old_status, payload.status, payload.description),
        )
        conn.commit()
    return row


@app.patch("/api/orders/{order_id}/items/{item_id}/status")
def set_customer_order_item_status(order_id: UUID, item_id: UUID, payload: CustomerOrderItemStatusIn):
    expire_order_reservations()
    with db() as conn:
        row = conn.execute(
            """SELECT i.id,i.status,i.product_id,i.quantity,o.status AS order_status,o.order_number,o.metadata,
                      i.unit_price_snapshot,i.unit_price_paid_snapshot
               FROM customer_order_items i JOIN customer_orders o ON o.id=i.order_id
               WHERE i.id=%s AND i.order_id=%s FOR UPDATE OF i,o""",
            (item_id, order_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Item do pedido não encontrado")
        _guard_wa4(conn, order_id, row["metadata"])
        if conn.execute("SELECT 1 FROM customer_order_checkouts WHERE order_id=%s", (order_id,)).fetchone():
            raise HTTPException(status_code=409, detail="O pagamento já foi registrado; não altere os itens. Use o fluxo de devolução se necessário")
        old_status = row["status"]
        if payload.status == old_status:
            return {"id": item_id, "status": old_status}
        if payload.status not in ITEM_TRANSITIONS.get(old_status, set()):
            raise HTTPException(status_code=409, detail=f"Transição não permitida para o item: {old_status} → {payload.status}")
        if payload.status == "entregue":
            raise HTTPException(status_code=409, detail="Use Registrar retirada/entrega para baixar o estoque após a saída física")
        if payload.status == "pronto":
            raise HTTPException(status_code=409, detail="O item só fica pronto para expedição após confirmar o pagamento do pedido")
        paid_price = payload.unit_price_paid if payload.unit_price_paid is not None else row["unit_price_paid_snapshot"]
        if payload.status == "entregue" and paid_price is None:
            raise HTTPException(status_code=422, detail="Confirme o valor efetivamente pago por unidade antes de entregar o item")
        if payload.status == "reservado":
            reservation = conn.execute(
                """SELECT status,expires_at FROM customer_order_stock_reservations
                   WHERE order_item_id=%s FOR UPDATE""",
                (item_id,),
            ).fetchone()
            if not reservation or reservation["status"] != "active" or reservation["expires_at"] <= datetime.now(timezone.utc):
                raise HTTPException(status_code=409, detail="O item só pode ser marcado reservado quando existe uma reserva ativa de estoque")
        stock_effect = None
        if payload.status == "entregue":
            stock_effect = _apply_order_item_stock_outflow(
                conn, order_id=order_id, order_number=row["order_number"], item_id=item_id,
                product_id=row["product_id"], quantity=row["quantity"], metadata=row["metadata"],
            )
        if payload.status in {"cancelado", "indisponivel"}:
            conn.execute(
                """UPDATE customer_order_stock_reservations
                   SET status='released',released_at=now(),updated_at=now()
                   WHERE order_item_id=%s AND status='active'""",
                (item_id,),
            )
        updated = conn.execute(
            """UPDATE customer_order_items SET status=%s,notes=COALESCE(%s,notes),
                      unit_price_paid_snapshot=CASE WHEN %s='entregue' THEN %s ELSE unit_price_paid_snapshot END,
                      delivered_at=CASE WHEN %s='entregue' THEN COALESCE(delivered_at,now()) ELSE delivered_at END,
                      updated_at=now()
               WHERE id=%s RETURNING id,status,unit_price_paid_snapshot,delivered_at,updated_at""",
            (payload.status, payload.notes, payload.status, paid_price, payload.status, item_id),
        ).fetchone()
        conn.execute(
            """INSERT INTO customer_order_events(order_id,event_type,description,metadata)
               VALUES (%s,'item_status_alterado',%s,%s)""",
            (order_id, f"Item {item_id}: {old_status} → {payload.status}", json.dumps({"item_id": str(item_id), "old_status": old_status, "new_status": payload.status})),
        )
        if payload.status in {"cancelado", "indisponivel"}:
            refresh_order_reservation_state(conn, order_id)
        if stock_effect:
            conn.execute(
                """INSERT INTO customer_order_events(order_id,event_type,description,metadata)
                   VALUES (%s,'estoque_baixado_na_entrega','Saída do estoque registrada ao confirmar a entrega',%s::jsonb)""",
                (order_id, json.dumps(stock_effect)),
            )
        if payload.status == "entregue":
            counts = conn.execute(
                """SELECT count(*) AS total,count(*) FILTER (WHERE status='entregue') AS delivered
                   FROM customer_order_items WHERE order_id=%s""",
                (order_id,),
            ).fetchone()
            if counts["total"] == counts["delivered"] and row["order_status"] == "pronto":
                conn.execute("UPDATE customer_orders SET status='entregue',delivered_at=COALESCE(delivered_at,now()),updated_at=now() WHERE id=%s", (order_id,))
                conn.execute(
                    """INSERT INTO customer_order_events(order_id,event_type,old_status,new_status,description)
                       VALUES (%s,'status_alterado','pronto','entregue','Todos os itens foram entregues')""",
                    (order_id,),
                )
        conn.commit()
    return updated


@app.get("/api/warranties")
def list_warranties(
    search: str = Query(default="", max_length=200),
    status: str | None = None,
    product_id: UUID | None = None,
    customer_id: UUID | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    valid_statuses = {"ativa", "acionada", "encerrada", "expirada", "cancelada"}
    if status and status not in valid_statuses:
        raise HTTPException(status_code=422, detail="Situação de garantia inválida")
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="A data inicial deve ser anterior à data final")
    where = ["TRUE"]
    params: list[Any] = []
    if status == "expirada":
        where.append("(w.status='expirada' OR (w.status='ativa' AND w.expires_at < now()))")
    elif status == "ativa":
        where.append("w.status='ativa' AND w.expires_at >= now()")
    elif status:
        where.append("w.status=%s")
        params.append(status)
    if product_id:
        where.append("i.product_id=%s")
        params.append(product_id)
    if customer_id:
        where.append("o.customer_id=%s")
        params.append(customer_id)
    if from_date:
        where.append("w.starts_at >= %s")
        params.append(_day_bound(from_date))
    if to_date:
        where.append("w.starts_at < %s")
        params.append(_day_bound(to_date, next_day=True))
    term = search.strip()
    if term:
        pattern = f"%{term}%"
        where.append("""(o.customer_name_snapshot ILIKE %s OR o.customer_phone_snapshot ILIKE %s
                    OR i.product_name_snapshot ILIKE %s OR w.warranty_number::text ILIKE %s
                    OR o.order_number::text ILIKE %s OR COALESCE(i.sku_snapshot,'') ILIKE %s
                    OR COALESCE(i.supplier_name_snapshot,'') ILIKE %s)""")
        params.extend([pattern] * 7)
    clause = " AND ".join(where)
    from_sql = """FROM warranties w JOIN customer_order_items i ON i.id=w.order_item_id
                    JOIN customer_orders o ON o.id=i.order_id"""
    with db() as conn:
        total = conn.execute(f"SELECT count(*) AS total {from_sql} WHERE {clause}", params).fetchone()["total"]
        rows = conn.execute(
            f"""SELECT w.id,w.warranty_number,w.order_item_id,w.status,
                       CASE WHEN w.status='ativa' AND w.expires_at < now() THEN 'expirada' ELSE w.status END AS effective_status,
                       w.coverage_days,w.starts_at,w.expires_at,
                       w.serial_number,w.terms,w.created_at,i.product_id,i.product_name_snapshot,i.sku_snapshot,
                       o.id AS order_id,o.order_number,o.customer_id,o.customer_name_snapshot,o.customer_phone_snapshot,
                       COALESCE(i.delivered_at,o.delivered_at,o.requested_at) AS purchase_date,
                       i.supplier_id,i.supplier_name_snapshot,
                       (SELECT count(*)::int FROM warranty_claims wc WHERE wc.warranty_id=w.id) AS claim_count
                {from_sql} WHERE {clause} ORDER BY w.created_at DESC,w.warranty_number DESC
                LIMIT %s OFFSET %s""",
            [*params, limit, offset],
        ).fetchall()
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


@app.post("/api/orders/{order_id}/items/{item_id}/warranties", status_code=201)
def create_warranty(order_id: UUID, item_id: UUID, payload: WarrantyIn):
    starts_at = _aware_datetime(payload.starts_at)
    expires_at = starts_at + timedelta(days=payload.coverage_days)
    with db() as conn:
        row = conn.execute(
            """SELECT i.id,i.status AS item_status,o.status AS order_status
               FROM customer_order_items i JOIN customer_orders o ON o.id=i.order_id
               WHERE i.id=%s AND i.order_id=%s FOR UPDATE OF i,o""",
            (item_id, order_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Item do pedido não encontrado")
        if row["item_status"] != "entregue" or row["order_status"] != "entregue":
            raise HTTPException(status_code=409, detail="A garantia só pode ser emitida para item de pedido entregue")
        existing = conn.execute(
            "SELECT id FROM warranties WHERE order_item_id=%s AND status IN ('ativa','acionada') AND expires_at>=now() LIMIT 1",
            (item_id,),
        ).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Este item já possui uma garantia ativa")
        warranty = conn.execute(
            """INSERT INTO warranties(order_item_id,coverage_days,starts_at,expires_at,serial_number,terms)
               VALUES (%s,%s,%s,%s,%s,%s)
               RETURNING id,warranty_number,order_item_id,status,coverage_days,starts_at,expires_at,serial_number,terms,created_at""",
            (item_id, payload.coverage_days, starts_at, expires_at, payload.serial_number, payload.terms),
        ).fetchone()
        conn.execute(
            "INSERT INTO warranty_events(warranty_id,event_type,description) VALUES (%s,'criada','Garantia emitida pelo painel')",
            (warranty["id"],),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('created','warranty',%s,%s)""",
            (warranty["id"], json.dumps({"warranty_number": warranty["warranty_number"], "order_id": str(order_id), "item_id": str(item_id)})),
        )
        conn.commit()
    return warranty


@app.get("/api/warranties/{warranty_id}")
def get_warranty(warranty_id: UUID):
    with db() as conn:
        warranty = conn.execute(
            """SELECT w.*,
                      CASE WHEN w.status='ativa' AND w.expires_at < now() THEN 'expirada' ELSE w.status END AS effective_status,
                      i.product_id,i.product_name_snapshot,i.sku_snapshot,o.id AS order_id,
                      o.order_number,o.customer_id,o.customer_name_snapshot,o.customer_phone_snapshot,
                      COALESCE(i.delivered_at,o.delivered_at,o.requested_at) AS purchase_date,
                      i.supplier_id,i.supplier_name_snapshot
               FROM warranties w JOIN customer_order_items i ON i.id=w.order_item_id
               JOIN customer_orders o ON o.id=i.order_id WHERE w.id=%s""",
            (warranty_id,),
        ).fetchone()
        if not warranty:
            raise HTTPException(status_code=404, detail="Garantia não encontrada")
        warranty["events"] = conn.execute(
            "SELECT * FROM warranty_events WHERE warranty_id=%s ORDER BY created_at DESC,id DESC",
            (warranty_id,),
        ).fetchall()
        warranty["claims"] = conn.execute(
            """SELECT wc.*,wc.purchase_date::text AS purchase_date,s.name AS current_supplier_name
               FROM warranty_claims wc LEFT JOIN suppliers s ON s.id=wc.supplier_id
               WHERE wc.warranty_id=%s ORDER BY wc.created_at DESC,wc.request_number DESC""",
            (warranty_id,),
        ).fetchall()
        warranty["suppliers"] = conn.execute(
            """SELECT s.id::text AS id,s.name,ps.is_primary
               FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
               WHERE ps.product_id=%s AND s.active=TRUE ORDER BY ps.is_primary DESC,lower(s.name)""",
            (warranty["product_id"],),
        ).fetchall()
    return warranty


@app.get("/api/warranty-claims")
def list_warranty_claims(
    search: str = Query(default="", max_length=200),
    supplier_id: UUID | None = None,
    status: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = Query(default=100, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
):
    valid = {"registrada","em_analise","enviada_fornecedor","aprovada","recusada","trocada","reparada","encerrada","cancelada"}
    if status and status not in valid:
        raise HTTPException(status_code=422, detail="Situação de solicitação inválida")
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="A data inicial deve ser anterior à data final")
    where = ["TRUE"]
    params: list[Any] = []
    if supplier_id:
        where.append("wc.supplier_id=%s")
        params.append(supplier_id)
    if status:
        where.append("wc.status=%s")
        params.append(status)
    if from_date:
        where.append("wc.created_at >= %s")
        params.append(_day_bound(from_date))
    if to_date:
        where.append("wc.created_at < %s")
        params.append(_day_bound(to_date, next_day=True))
    if search.strip():
        pattern = f"%{search.strip()}%"
        where.append("""(wc.request_number::text ILIKE %s OR w.warranty_number::text ILIKE %s
                         OR wc.customer_name_snapshot ILIKE %s OR wc.customer_phone_snapshot ILIKE %s
                         OR wc.product_name_snapshot ILIKE %s OR wc.supplier_name_snapshot ILIKE %s
                         OR wc.defect_description ILIKE %s OR COALESCE(wc.supplier_protocol,'') ILIKE %s)""")
        params.extend([pattern] * 8)
    clause = " AND ".join(where)
    joins = "FROM warranty_claims wc JOIN warranties w ON w.id=wc.warranty_id LEFT JOIN suppliers s ON s.id=wc.supplier_id"
    with db() as conn:
        total = conn.execute(f"SELECT count(*)::int AS total {joins} WHERE {clause}", params).fetchone()["total"]
        rows = conn.execute(
            f"""SELECT wc.id::text AS id,wc.request_number,wc.warranty_id::text AS warranty_id,w.warranty_number,
                       wc.order_item_id::text AS order_item_id,wc.customer_id::text AS customer_id,
                       wc.customer_name_snapshot,wc.customer_phone_snapshot,wc.purchase_date::text AS purchase_date,
                       wc.product_name_snapshot,wc.supplier_id::text AS supplier_id,wc.supplier_name_snapshot,
                       s.name AS current_supplier_name,wc.defect_description,wc.supplier_protocol,wc.status,
                       wc.created_by,wc.sent_to_supplier_at,wc.resolved_at,wc.created_at,wc.updated_at
                {joins} WHERE {clause}
                ORDER BY wc.created_at DESC,wc.request_number DESC LIMIT %s OFFSET %s""",
            [*params, limit, offset],
        ).fetchall()
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


@app.get("/api/supplier-exchange-queue")
def list_supplier_exchange_queue(
    search: str = Query(default="", max_length=200),
    supplier_id: UUID | None = None,
    category_id: UUID | None = None,
    brand_id: UUID | None = None,
    manufacturer_id: UUID | None = None,
    quality_level_id: UUID | None = None,
    status: str | None = None,
    sort_by: str = Query(default="supplier", max_length=20),
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    valid_statuses = {"aguardando_envio", "enviada_fornecedor", "resolvida", "cancelada"}
    if status and status not in valid_statuses:
        raise HTTPException(status_code=422, detail="Situação da lista de trocas inválida")
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="A data inicial deve ser anterior à data final")
    sort_sql = {
        "supplier": "lower(q.supplier_name_snapshot),lower(q.product_name_snapshot),q.queue_number",
        "product": "lower(q.product_name_snapshot),lower(q.supplier_name_snapshot),q.queue_number",
        "category": "lower(category.name) NULLS LAST,lower(q.product_name_snapshot),q.queue_number",
        "newest": "q.created_at DESC,q.queue_number DESC",
    }.get(sort_by)
    if sort_sql is None:
        raise HTTPException(status_code=422, detail="Ordenação da lista de trocas inválida")
    where = ["TRUE"]
    params: list[Any] = []
    if supplier_id:
        where.append("q.supplier_id=%s")
        params.append(supplier_id)
    if status:
        where.append("q.status=%s")
        params.append(status)
    if from_date:
        where.append("q.created_at >= %s")
        params.append(_day_bound(from_date))
    if to_date:
        where.append("q.created_at < %s")
        params.append(_day_bound(to_date, next_day=True))
    if category_id:
        where.append(f"""(({PANEL_CATEGORY_ID_SQL})=%s OR EXISTS (
            SELECT 1 FROM product_category_links linked_category
            WHERE linked_category.product_id=p.id AND linked_category.category_id=%s))""")
        params.extend([category_id, category_id])
    if brand_id:
        where.append(f"({PANEL_BRAND_ID_SQL})=%s")
        params.append(brand_id)
    if manufacturer_id:
        where.append(f"({PANEL_MANUFACTURER_ID_SQL})=%s")
        params.append(manufacturer_id)
    if quality_level_id:
        where.append(f"({PANEL_QUALITY_ID_SQL})=%s")
        params.append(quality_level_id)
    term = search.strip()
    if term:
        pattern = f"%{term}%"
        searchable = [
            "q.queue_number::text ILIKE %s", "q.order_number_snapshot::text ILIKE %s",
            "q.customer_name_snapshot ILIKE %s", "q.customer_phone_snapshot ILIKE %s",
            "q.product_name_snapshot ILIKE %s", "q.defect_description ILIKE %s",
            "q.supplier_name_snapshot ILIKE %s",
        ]
        params.extend([pattern] * len(searchable))
        digits = re.sub(r"[^0-9]", "", term)
        if digits:
            searchable.append("regexp_replace(q.customer_phone_snapshot,'[^0-9]','','g') LIKE %s")
            params.append(f"%{digits}%")
        where.append("(" + " OR ".join(searchable) + ")")
    clause = " AND ".join(where)
    joins = f"""FROM supplier_exchange_queue q
        JOIN customer_returns r ON r.id=q.return_id
        JOIN customer_order_items order_item ON order_item.id=q.order_item_id
        LEFT JOIN products p ON p.id=r.product_id
        LEFT JOIN product_categories category ON category.id=({PANEL_CATEGORY_ID_SQL})
        LEFT JOIN brands brand ON brand.id=({PANEL_BRAND_ID_SQL})
        LEFT JOIN manufacturers manufacturer ON manufacturer.id=({PANEL_MANUFACTURER_ID_SQL})
        LEFT JOIN quality_levels quality ON quality.id=({PANEL_QUALITY_ID_SQL})"""
    with db() as conn:
        total = conn.execute(
            f"SELECT count(*)::int AS total {joins} WHERE {clause}", params
        ).fetchone()["total"]
        rows = conn.execute(
            f"""SELECT q.id::text AS id,q.queue_number,q.return_id::text AS return_id,
                       q.order_item_id::text AS order_item_id,q.customer_id::text AS customer_id,
                       order_item.order_id::text AS order_id,
                       q.status,q.supplier_id::text AS supplier_id,
                       q.supplier_name_snapshot,q.customer_name_snapshot,q.customer_phone_snapshot,
                       q.order_number_snapshot,q.product_name_snapshot,q.quantity,q.defect_description,
                       r.purchased_at_snapshot AS sale_date,
                       COALESCE(r.stock_effect_applied_at,q.created_at) AS exchanged_at,
                       r.unit_price_paid_snapshot AS paid_unit_price,
                       (q.quantity*r.unit_price_paid_snapshot) AS total_paid_snapshot,
                       COALESCE(p.product_code,order_item.sku_snapshot) AS product_code,
                       COALESCE(p.unit,order_item.unit_snapshot) AS unit,
                       {a4_exchange_minimum_sql(PANEL_CATEGORY_ID_SQL)} AS effective_minimum_stock,
                       (SELECT ps.supplier_sku FROM product_suppliers ps
                        WHERE ps.product_id=p.id AND ps.supplier_id=q.supplier_id) AS supplier_sku,
                       category.id::text AS category_id,category.name AS category_name,
                       brand.id::text AS brand_id,brand.name AS brand_name,
                       manufacturer.id::text AS manufacturer_id,manufacturer.name AS manufacturer_name,
                       quality.id::text AS quality_level_id,quality.name AS quality_name,
                       q.created_at,q.sent_to_supplier_at,q.resolved_at
                {joins} WHERE {clause}
                ORDER BY {sort_sql} LIMIT %s OFFSET %s""",
            [*params, limit, offset],
        ).fetchall()
        summary = conn.execute(
            f"""SELECT
                    count(*) FILTER (WHERE q.status IN ('aguardando_envio','enviada_fornecedor'))::int AS open_count,
                    COALESCE(sum(q.quantity) FILTER (WHERE q.status IN ('aguardando_envio','enviada_fornecedor')),0) AS open_quantity,
                    count(*) FILTER (WHERE q.status='aguardando_envio')::int AS awaiting_count,
                    count(*) FILTER (WHERE q.status='enviada_fornecedor')::int AS sent_count,
                    count(*) FILTER (WHERE q.status='resolvida')::int AS resolved_count,
                    count(*) FILTER (WHERE q.status='cancelada')::int AS cancelled_count
                {joins} WHERE {clause}""",
            params,
        ).fetchone()
        by_supplier = conn.execute(
            f"""SELECT q.supplier_id::text AS supplier_id,q.supplier_name_snapshot AS supplier_name,
                       count(*) FILTER (WHERE q.status IN ('aguardando_envio','enviada_fornecedor'))::int AS open_count,
                       COALESCE(sum(q.quantity) FILTER (WHERE q.status IN ('aguardando_envio','enviada_fornecedor')),0) AS open_quantity
                {joins} WHERE {clause}
                GROUP BY q.supplier_id,q.supplier_name_snapshot ORDER BY lower(q.supplier_name_snapshot)""",
            params,
        ).fetchall()
    return {"items": rows, "total": total, "limit": limit, "offset": offset,
            "summary": summary, "by_supplier": by_supplier}


@app.get("/api/supplier-exchange-queue/filter-options")
def supplier_exchange_queue_filter_options():
    joins = f"""FROM supplier_exchange_queue q
        JOIN customer_returns r ON r.id=q.return_id
        JOIN customer_order_items order_item ON order_item.id=q.order_item_id
        LEFT JOIN products p ON p.id=r.product_id
        LEFT JOIN product_categories category ON category.id=({PANEL_CATEGORY_ID_SQL})
        LEFT JOIN brands brand ON brand.id=({PANEL_BRAND_ID_SQL})
        LEFT JOIN manufacturers manufacturer ON manufacturer.id=({PANEL_MANUFACTURER_ID_SQL})
        LEFT JOIN quality_levels quality ON quality.id=({PANEL_QUALITY_ID_SQL})"""
    with db() as conn:
        categories = conn.execute(
            f"""SELECT category.id::text AS id,category.name {joins}
                WHERE category.id IS NOT NULL GROUP BY category.id,category.name ORDER BY lower(category.name)"""
        ).fetchall()
        brands = conn.execute(
            f"""SELECT brand.id::text AS id,brand.name {joins}
                WHERE brand.id IS NOT NULL GROUP BY brand.id,brand.name ORDER BY lower(brand.name)"""
        ).fetchall()
        manufacturers = conn.execute(
            f"""SELECT manufacturer.id::text AS id,manufacturer.name {joins}
                WHERE manufacturer.id IS NOT NULL GROUP BY manufacturer.id,manufacturer.name ORDER BY lower(manufacturer.name)"""
        ).fetchall()
        qualities = conn.execute(
            f"""SELECT quality.id::text AS id,quality.name {joins}
                WHERE quality.id IS NOT NULL GROUP BY quality.id,quality.name ORDER BY lower(quality.name)"""
        ).fetchall()
        suppliers = conn.execute(
            """SELECT supplier.id::text AS id,supplier.name
                 FROM suppliers supplier
                WHERE supplier.active=TRUE
                GROUP BY supplier.id,supplier.name ORDER BY lower(supplier.name)"""
        ).fetchall()
    return {"categories": categories, "brands": brands, "manufacturers": manufacturers,
            "qualities": qualities, "suppliers": suppliers}


@app.patch("/api/supplier-exchange-queue/{queue_id}")
def update_supplier_exchange_queue_status(
    queue_id: UUID, payload: SupplierExchangeQueueStatusIn, request: Request
):
    actor = _return_refund_actor_name(request)
    with db() as conn:
        row = conn.execute(
            """SELECT id,return_id,status FROM supplier_exchange_queue WHERE id=%s FOR UPDATE""",
            (queue_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Registro não encontrado na lista de trocas")
        allowed = {
            "aguardando_envio": {"enviada_fornecedor", "cancelada"},
            "enviada_fornecedor": {"resolvida"},
        }
        if payload.status not in allowed.get(row["status"], set()):
            raise HTTPException(status_code=409, detail="Etapa inválida para a situação atual desta troca")
        updated = conn.execute(
            """UPDATE supplier_exchange_queue
               SET status=%s,
                   sent_to_supplier_at=CASE WHEN %s='enviada_fornecedor' THEN now() ELSE sent_to_supplier_at END,
                   resolved_at=CASE WHEN %s='resolvida' THEN now() ELSE resolved_at END,
                   updated_at=now()
               WHERE id=%s RETURNING id::text AS id,queue_number,status,sent_to_supplier_at,resolved_at,updated_at""",
            (payload.status, payload.status, payload.status, queue_id),
        ).fetchone()
        description = " ".join(payload.description.split())
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('supplier_exchange_queue_updated','supplier_exchange_queue',%s,%s::jsonb)""",
            (queue_id, json.dumps({"status": payload.status, "description": description,
                                   "created_by": actor or payload.created_by}, ensure_ascii=False)),
        )
        conn.execute(
            """INSERT INTO customer_return_events(return_id,event_type,description,created_by)
               VALUES (%s,%s,%s,%s)""",
            (row["return_id"], payload.status, description, actor or payload.created_by),
        )
        conn.commit()
    return updated


@app.post("/api/warranties/{warranty_id}/claims", status_code=201)
def create_warranty_claim(warranty_id: UUID, payload: WarrantyClaimIn):
    defect = " ".join(payload.defect_description.split())
    if not defect:
        raise HTTPException(status_code=422, detail="Descreva o defeito reclamado pelo cliente")
    with db() as conn:
        item = conn.execute(
            """SELECT w.id AS warranty_id,w.warranty_number,w.order_item_id,w.status,w.expires_at,
                      (w.status='ativa' AND w.expires_at<now()) AS is_expired,
                      i.product_id,i.product_name_snapshot,i.supplier_id AS purchase_supplier_id,
                      i.supplier_name_snapshot AS purchase_supplier_name,
                      COALESCE(i.delivered_at,o.delivered_at,o.requested_at)::date AS purchase_date,
                      o.customer_id,o.customer_name_snapshot,o.customer_phone_snapshot
               FROM warranties w JOIN customer_order_items i ON i.id=w.order_item_id
               JOIN customer_orders o ON o.id=i.order_id WHERE w.id=%s FOR UPDATE OF w""",
            (warranty_id,),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="Garantia/compra não encontrada")
        if item["is_expired"] or item["status"] not in {"ativa", "acionada"}:
            raise HTTPException(status_code=409, detail="A garantia está expirada ou encerrada e não pode receber nova solicitação")
        supplier = conn.execute(
            """SELECT s.id,s.name FROM suppliers s WHERE s.id=%s AND s.active=TRUE
               AND (s.id=%s OR EXISTS (
                   SELECT 1 FROM product_suppliers ps WHERE ps.product_id=%s AND ps.supplier_id=s.id))""",
            (payload.supplier_id,item["purchase_supplier_id"],item["product_id"]),
        ).fetchone()
        if not supplier:
            raise HTTPException(status_code=422, detail="Selecione um fornecedor vinculado à peça ou ao item comprado")
        claim = conn.execute(
            """INSERT INTO warranty_claims
                 (warranty_id,order_item_id,customer_id,supplier_id,supplier_name_snapshot,purchase_date,
                  customer_name_snapshot,customer_phone_snapshot,product_name_snapshot,defect_description,
                  supplier_protocol,created_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               RETURNING id::text AS id,request_number,warranty_id::text AS warranty_id,
                         purchase_date::text AS purchase_date,supplier_name_snapshot,status,created_at""",
            (warranty_id,item["order_item_id"],item["customer_id"],supplier["id"],supplier["name"],
             item["purchase_date"],item["customer_name_snapshot"],item["customer_phone_snapshot"],
             item["product_name_snapshot"],defect,payload.supplier_protocol,payload.created_by),
        ).fetchone()
        conn.execute(
            "INSERT INTO warranty_claim_events(claim_id,event_type,description,created_by) VALUES (%s,'registrada',%s,%s)",
            (claim["id"],defect,payload.created_by),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('warranty_claim_created','warranty_claim',%s,%s::jsonb)""",
            (claim["id"],json.dumps({"request_number":claim["request_number"],"warranty_number":item["warranty_number"],
                                     "supplier_id":str(supplier["id"]),"purchase_date":str(item["purchase_date"])})),
        )
        conn.commit()
    return claim


@app.patch("/api/warranty-claims/{claim_id}/status")
def update_warranty_claim_status(claim_id: UUID, payload: WarrantyClaimStatusIn):
    final = {"recusada","trocada","reparada","encerrada","cancelada"}
    with db() as conn:
        claim = conn.execute("SELECT id,status FROM warranty_claims WHERE id=%s FOR UPDATE", (claim_id,)).fetchone()
        if not claim:
            raise HTTPException(status_code=404, detail="Solicitação de garantia não encontrada")
        if claim["status"] in final:
            raise HTTPException(status_code=409, detail="Esta solicitação já foi encerrada")
        resolved = payload.status in final
        updated = conn.execute(
            """UPDATE warranty_claims SET status=%s,
                   supplier_protocol=COALESCE(%s,supplier_protocol),
                   sent_to_supplier_at=CASE WHEN %s='enviada_fornecedor' THEN COALESCE(sent_to_supplier_at,now()) ELSE sent_to_supplier_at END,
                   resolved_at=CASE WHEN %s THEN COALESCE(resolved_at,now()) ELSE resolved_at END,
                   updated_at=now() WHERE id=%s
               RETURNING id::text AS id,request_number,warranty_id::text AS warranty_id,status,supplier_protocol,
                         sent_to_supplier_at,resolved_at,updated_at""",
            (payload.status,payload.supplier_protocol,payload.status,resolved,claim_id),
        ).fetchone()
        conn.execute(
            "INSERT INTO warranty_claim_events(claim_id,event_type,description,created_by) VALUES (%s,%s,%s,%s)",
            (claim_id,payload.status,payload.description.strip(),payload.created_by),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('warranty_claim_status_updated','warranty_claim',%s,%s::jsonb)""",
            (claim_id,json.dumps({"status":payload.status,"has_supplier_protocol":bool(payload.supplier_protocol)})),
        )
        conn.commit()
    return updated


@app.post("/api/warranties/{warranty_id}/events", status_code=201)
def create_warranty_event(warranty_id: UUID, payload: WarrantyEventIn):
    with db() as conn:
        warranty = conn.execute(
            """SELECT id,status,(status='ativa' AND expires_at<now()) AS is_expired
               FROM warranties WHERE id=%s FOR UPDATE""",
            (warranty_id,),
        ).fetchone()
        if not warranty:
            raise HTTPException(status_code=404, detail="Garantia não encontrada")
        new_status = "expirada" if warranty["is_expired"] else warranty["status"]
        if payload.event_type == "acionada":
            if warranty["is_expired"]:
                raise HTTPException(status_code=409, detail="O prazo desta garantia já expirou")
            if warranty["status"] not in {"ativa", "acionada"}:
                raise HTTPException(status_code=409, detail="Esta garantia não pode mais ser acionada")
            new_status = "acionada"
        elif payload.event_type == "encerrada":
            if warranty["status"] in {"encerrada", "cancelada"}:
                raise HTTPException(status_code=409, detail="Esta garantia já foi encerrada")
            new_status = "encerrada"
        event = conn.execute(
            """INSERT INTO warranty_events(warranty_id,event_type,description,created_by)
               VALUES (%s,%s,%s,%s) RETURNING *""",
            (warranty_id, payload.event_type, payload.description.strip(), payload.created_by),
        ).fetchone()
        if new_status != warranty["status"]:
            conn.execute("UPDATE warranties SET status=%s,updated_at=now() WHERE id=%s", (new_status, warranty_id))
        conn.commit()
    return event


@app.get("/api/returns/purchases")
def returnable_purchases(
    search: str = Query(default="", max_length=200),
    customer_id: UUID | None = None,
    order_number: int | None = Query(default=None, ge=1),
    from_date: date | None = None,
    to_date: date | None = None,
    include_all_items: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="A data inicial deve ser anterior à data final")
    where = ["o.status='entregue'", "i.status='entregue'"]
    params: list[Any] = []
    if customer_id:
        where.append("o.customer_id=%s")
        params.append(customer_id)
    if order_number:
        where.append("o.order_number=%s")
        params.append(order_number)
    if from_date:
        where.append("COALESCE(i.delivered_at,o.delivered_at) >= %s")
        params.append(_day_bound(from_date))
    if to_date:
        where.append("COALESCE(i.delivered_at,o.delivered_at) < %s")
        params.append(_day_bound(to_date, next_day=True))
    term = search.strip()
    if term:
        pattern = f"%{term}%"
        phone_digits = re.sub(r"[^0-9]", "", term)
        searchable = [
            "c.name ILIKE %s", "COALESCE(c.commercial_name,'') ILIKE %s",
            "o.customer_name_snapshot ILIKE %s", "COALESCE(o.customer_commercial_name_snapshot,'') ILIKE %s",
            "o.customer_phone_snapshot ILIKE %s", "o.order_number::text ILIKE %s",
            "i.product_name_snapshot ILIKE %s", "COALESCE(i.sku_snapshot,'') ILIKE %s",
        ]
        params.extend([pattern] * len(searchable))
        if phone_digits:
            searchable.extend([
                "regexp_replace(COALESCE(c.phone,''),'[^0-9]','','g') LIKE %s",
                "regexp_replace(o.customer_phone_snapshot,'[^0-9]','','g') LIKE %s",
            ])
            params.extend([f"%{phone_digits}%", f"%{phone_digits}%"])
        where.append("(" + " OR ".join(searchable) + ")")
    clause = " AND ".join(where)
    joins = """FROM customer_order_items i JOIN customer_orders o ON o.id=i.order_id
               JOIN contacts c ON c.id=o.customer_id
               LEFT JOIN products p ON p.id=i.product_id
               LEFT JOIN product_categories pc ON pc.id=p.category_id
               LEFT JOIN LATERAL (
                 SELECT ps.supplier_id,s.name FROM product_suppliers ps
                 JOIN suppliers s ON s.id=ps.supplier_id
                 WHERE ps.product_id=i.product_id AND s.active=TRUE
                 ORDER BY ps.is_primary DESC,lower(s.name) LIMIT 1
               ) product_supplier ON TRUE"""
    returnable_clause = "" if include_all_items else """ AND i.quantity > COALESCE((SELECT sum(r.quantity) FROM customer_returns r
                   WHERE r.order_item_id=i.id AND r.status NOT IN ('recusada','cancelada')),0)"""
    with db() as conn:
        total = conn.execute(
            f"""SELECT count(*) AS total {joins} WHERE {clause}{returnable_clause}""",
            params,
        ).fetchone()["total"]
        rows = conn.execute(
            f"""SELECT i.id AS order_item_id,i.order_id,o.order_number,o.customer_id,
                      COALESCE(o.customer_name_snapshot,c.name) AS customer_name,
                      COALESCE(o.customer_phone_snapshot,c.phone) AS customer_phone,
                      COALESCE(o.customer_commercial_name_snapshot,c.commercial_name) AS customer_commercial_name,
                      o.status AS order_status,o.requested_at,
                      (o.source='whatsapp' AND EXISTS (
                      SELECT 1 FROM customer_order_checkouts cc WHERE cc.order_id=o.id
                        AND cc.pickup_method='motoboy' AND cc.credit_notice_at IS NOT NULL
                  )) AS credit_eligible,
                      COALESCE(i.delivered_at,o.delivered_at) AS purchased_at,
                      i.product_id,i.product_name_snapshot,i.sku_snapshot,i.quantity,i.unit_snapshot,
                      i.unit_price_snapshot,i.unit_price_paid_snapshot,p.price AS current_unit_price,
                      p.stock_quantity::text AS current_stock_quantity,
                      p.stock_counted_at::text AS current_stock_counted_at,
                      COALESCE((SELECT sum(reservation.quantity)
                                FROM customer_order_stock_reservations reservation
                                LEFT JOIN customer_order_checkouts paid ON paid.order_id=reservation.order_id
                                WHERE reservation.product_id=p.id AND reservation.status='active'
                                  AND (reservation.expires_at>now() OR paid.order_id IS NOT NULL)),0)::text AS current_reserved_quantity,
                      COALESCE(NULLIF(p.metadata->>'default_warranty_days','')::int,0) AS default_warranty_days,
                      pc.name AS category_name,
                      COALESCE(i.supplier_id,product_supplier.supplier_id) AS supplier_id,
                      COALESCE(i.supplier_name_snapshot,product_supplier.name) AS supplier_name,
                      i.quantity-COALESCE((SELECT sum(r.quantity) FROM customer_returns r
                        WHERE r.order_item_id=i.id AND r.status NOT IN ('recusada','cancelada')),0) AS returnable_quantity
               {joins} WHERE {clause}{returnable_clause}
               ORDER BY COALESCE(i.delivered_at,o.delivered_at,o.requested_at) DESC,o.order_number DESC,i.created_at DESC
               LIMIT %s OFFSET %s""",
            [*params, limit, offset],
        ).fetchall()
    for row in rows:
        row["screen_film_required"] = requires_screen_film(row.get("category_name"), row.get("product_name_snapshot"))
        if row.get("product_id") and row.get("current_stock_counted_at"):
            on_hand = Decimal(str(row.get("current_stock_quantity") or 0))
            reserved = Decimal(str(row.get("current_reserved_quantity") or 0))
            row["available_stock_quantity"] = str(max(Decimal("0"), on_hand - reserved))
        else:
            row["available_stock_quantity"] = None
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


@app.get("/api/returns")
def list_customer_returns(
    search: str = Query(default="", max_length=200),
    customer_id: UUID | None = None,
    order_number: int | None = Query(default=None, ge=1),
    return_type: str | None = None,
    status: str | None = None,
    supplier_id: UUID | None = None,
    category_id: UUID | None = None,
    brand_id: UUID | None = None,
    quality_level_id: UUID | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    valid_statuses = {"registrada", "em_analise", "aprovada", "recusada", "concluida", "cancelada"}
    if status and status not in valid_statuses:
        raise HTTPException(status_code=422, detail="Situação de devolução inválida")
    if return_type and return_type not in {"devolucao", "troca"}:
        raise HTTPException(status_code=422, detail="Tipo de processo inválido")
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="A data inicial deve ser anterior à data final")
    where = ["TRUE"]
    params: list[Any] = []
    if customer_id:
        where.append("r.customer_id=%s")
        params.append(customer_id)
    if order_number:
        where.append("r.order_number_snapshot=%s")
        params.append(order_number)
    if status:
        where.append("r.status=%s")
        params.append(status)
    if return_type:
        where.append("r.return_type=%s")
        params.append(return_type)
    if supplier_id:
        where.append("""(
            r.exchange_supplier_id=%s
            OR EXISTS (SELECT 1 FROM customer_order_items ordered_item
                       WHERE ordered_item.id=r.order_item_id AND ordered_item.supplier_id=%s)
            OR EXISTS (SELECT 1 FROM product_suppliers product_supplier
                       WHERE product_supplier.product_id=r.product_id AND product_supplier.supplier_id=%s)
        )""")
        params.extend([supplier_id, supplier_id, supplier_id])
    if category_id:
        where.append(f"""(
            ({PANEL_CATEGORY_ID_SQL})=%s
            OR EXISTS (SELECT 1 FROM product_category_links linked_category
                       WHERE linked_category.product_id=r.product_id AND linked_category.category_id=%s)
        )""")
        params.extend([category_id, category_id])
    if brand_id:
        where.append(f"({PANEL_BRAND_ID_SQL})=%s")
        params.append(brand_id)
    if quality_level_id:
        where.append(f"({PANEL_QUALITY_ID_SQL})=%s")
        params.append(quality_level_id)
    if from_date:
        where.append("r.created_at >= %s")
        params.append(_day_bound(from_date))
    if to_date:
        where.append("r.created_at < %s")
        params.append(_day_bound(to_date, next_day=True))
    term = search.strip()
    if term:
        pattern = f"%{term}%"
        digits = re.sub(r"[^0-9]", "", term)
        searchable = [
            "r.return_number::text ILIKE %s", "r.order_number_snapshot::text ILIKE %s",
            "r.customer_name_snapshot ILIKE %s", "COALESCE(r.customer_commercial_name_snapshot,'') ILIKE %s",
            "r.customer_phone_snapshot ILIKE %s", "r.product_name_snapshot ILIKE %s",
            "COALESCE(r.sku_snapshot,'') ILIKE %s",
        ]
        params.extend([pattern] * len(searchable))
        if digits:
            searchable.append("regexp_replace(r.customer_phone_snapshot,'[^0-9]','','g') LIKE %s")
            params.append(f"%{digits}%")
        where.append("(" + " OR ".join(searchable) + ")")
    clause = " AND ".join(where)
    joins = f"""
        LEFT JOIN products p ON p.id=r.product_id
        LEFT JOIN product_categories category ON category.id=({PANEL_CATEGORY_ID_SQL})
        LEFT JOIN brands brand ON brand.id=({PANEL_BRAND_ID_SQL})
        LEFT JOIN quality_levels quality ON quality.id=({PANEL_QUALITY_ID_SQL})
        LEFT JOIN suppliers exchange_supplier ON exchange_supplier.id=r.exchange_supplier_id
        LEFT JOIN customer_order_items original_item ON original_item.id=r.order_item_id
        LEFT JOIN suppliers original_supplier ON original_supplier.id=original_item.supplier_id
    """
    with db() as conn:
        total = conn.execute(f"SELECT count(*) AS total FROM customer_returns r {joins} WHERE {clause}", params).fetchone()["total"]
        rows = conn.execute(
            f"""SELECT r.*,w.warranty_number,w.status AS warranty_status,
                      category.name AS category_name,brand.name AS brand_name,quality.name AS quality_name,
                      COALESCE(exchange_supplier.name,original_supplier.name) AS supplier_name,
                      (SELECT count(*)::int FROM warranty_claims wc WHERE wc.warranty_id=w.id) AS warranty_claim_count,
                      CASE WHEN w.status='ativa' AND w.expires_at<now() THEN 'expirada' ELSE w.status END AS warranty_effective_status
               FROM customer_returns r
               LEFT JOIN warranties w ON w.id=r.warranty_id
               {joins}
               WHERE {clause}
               ORDER BY r.created_at DESC,r.return_number DESC LIMIT %s OFFSET %s""",
            [*params, limit, offset],
        ).fetchall()
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


@app.get("/api/returns/filter-options")
def customer_return_filter_options():
    """Only return classifications already represented by return records."""
    with db() as conn:
        categories = conn.execute(
            f"""SELECT category.id::text AS id,category.name
                   FROM customer_returns r
                   JOIN products p ON p.id=r.product_id
                   JOIN product_categories category ON category.id=({PANEL_CATEGORY_ID_SQL})
                  GROUP BY category.id,category.name
                  ORDER BY lower(category.name)"""
        ).fetchall()
        brands = conn.execute(
            f"""SELECT brand.id::text AS id,brand.name
                   FROM customer_returns r
                   JOIN products p ON p.id=r.product_id
                   JOIN brands brand ON brand.id=({PANEL_BRAND_ID_SQL})
                  GROUP BY brand.id,brand.name
                  ORDER BY lower(brand.name)"""
        ).fetchall()
        qualities = conn.execute(
            f"""SELECT quality.id::text AS id,quality.name
                   FROM customer_returns r
                   JOIN products p ON p.id=r.product_id
                   JOIN quality_levels quality ON quality.id=({PANEL_QUALITY_ID_SQL})
                  GROUP BY quality.id,quality.name
                  ORDER BY lower(quality.name)"""
        ).fetchall()
        suppliers = conn.execute(
            """SELECT supplier.id::text AS id,supplier.name
                 FROM suppliers supplier
                WHERE EXISTS (SELECT 1 FROM customer_returns r WHERE r.exchange_supplier_id=supplier.id)
                   OR EXISTS (SELECT 1 FROM customer_returns r
                              JOIN customer_order_items ordered_item ON ordered_item.id=r.order_item_id
                              WHERE ordered_item.supplier_id=supplier.id)
                   OR EXISTS (SELECT 1 FROM customer_returns r
                              JOIN product_suppliers product_supplier ON product_supplier.product_id=r.product_id
                              WHERE product_supplier.supplier_id=supplier.id)
                GROUP BY supplier.id,supplier.name
                ORDER BY lower(supplier.name)"""
        ).fetchall()
    return {"categories": categories, "brands": brands, "qualities": qualities, "suppliers": suppliers}


@app.post("/api/returns", status_code=201)
def create_customer_return(payload: CustomerReturnIn, request: Request):
    if not payload.seller_id:
        raise HTTPException(status_code=422,detail='Selecione o vendedor antes de registrar a devolução ou troca; atualize a tela se a opção não aparecer')
    reason = " ".join(payload.reason.split())
    if not reason:
        raise HTTPException(status_code=422, detail="Informe o motivo da devolução ou troca")
    with db() as conn:
        actor = _return_refund_actor_name(request)
        seller = _active_sales_staff(conn,payload.seller_id)
        if not seller:
            raise HTTPException(status_code=422,detail='Selecione um vendedor ativo')
        item = conn.execute(
            """SELECT i.id,i.order_id,i.product_id,i.product_name_snapshot,i.sku_snapshot,
                      i.quantity,i.unit_snapshot,i.status AS item_status,i.unit_price_paid_snapshot,
                      i.unit_price_snapshot,i.delivered_at,o.order_number,o.customer_id,o.status AS order_status,
                      o.delivered_at AS order_delivered_at,o.requested_at,
                      (o.source='whatsapp' AND EXISTS (
                      SELECT 1 FROM customer_order_checkouts cc WHERE cc.order_id=o.id
                        AND cc.pickup_method='motoboy' AND cc.credit_notice_at IS NOT NULL
                  )) AS credit_eligible,
                      o.customer_name_snapshot,o.customer_phone_snapshot,o.customer_commercial_name_snapshot,
                      c.name AS current_customer_name,c.phone AS current_customer_phone,c.commercial_name,
                      i.supplier_id AS purchase_supplier_id,i.supplier_name_snapshot AS purchase_supplier_name,
                      p.price AS current_unit_price,pc.name AS category_name,
                      warranty.id AS warranty_id,warranty.warranty_number AS warranty_number,
                      warranty.expires_at AS warranty_expires_at,warranty.status AS warranty_status
               FROM customer_order_items i JOIN customer_orders o ON o.id=i.order_id
               JOIN contacts c ON c.id=o.customer_id
               LEFT JOIN products p ON p.id=i.product_id
               LEFT JOIN product_categories pc ON pc.id=p.category_id
               LEFT JOIN LATERAL (SELECT w.id,w.warranty_number,w.expires_at,w.status
                                  FROM warranties w WHERE w.order_item_id=i.id
                                  ORDER BY w.created_at DESC LIMIT 1) warranty ON TRUE
               WHERE i.id=%s FOR UPDATE OF i""",
            (payload.order_item_id,),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="Item da compra não encontrado")
        credit_digest = None
        if payload.credit_consent is not None:
            if not payload.credit_request_id:
                raise HTTPException(status_code=422, detail="Atualize o formulário para registrar a escolha pelo crédito")
            credit_digest = hashlib.sha256(payload.model_dump_json().encode()).hexdigest()
            previous = conn.execute(
                "SELECT * FROM customer_returns WHERE credit_request_id=%s", (payload.credit_request_id,)
            ).fetchone()
            if previous:
                if previous["credit_request_digest"] != credit_digest:
                    raise HTTPException(status_code=409, detail="A solicitação de crédito já foi registrada com outros dados")
                return {**previous, "credit": customer_credits.return_entry(conn, previous["id"]),
                        "seller_id": str(seller["id"]), "seller_name": seller["display_name"]}
        category_name = str(item.get("category_name") or "")
        if item["item_status"] != "entregue" or item["order_status"] != "entregue":
            raise HTTPException(status_code=409, detail="Só é possível registrar devolução para item de pedido entregue")
        prior = conn.execute(
            """SELECT COALESCE(sum(quantity),0) AS quantity FROM customer_returns
               WHERE order_item_id=%s AND status NOT IN ('recusada','cancelada')""",
            (payload.order_item_id,),
        ).fetchone()["quantity"]
        if payload.quantity > item["quantity"] - prior:
            raise HTTPException(status_code=409, detail="A quantidade excede o saldo ainda não devolvido")
        paid_price = item["unit_price_paid_snapshot"]
        legacy_price_confirmation = paid_price is None
        if legacy_price_confirmation:
            paid_price = payload.unit_price_paid
        elif payload.unit_price_paid is not None and payload.unit_price_paid != paid_price:
            raise HTTPException(status_code=409, detail="O valor pago confirmado na entrega não pode ser alterado no registro de devolução")
        if paid_price is None:
            raise HTTPException(status_code=422, detail="Informe o valor efetivamente pago na compra; o preço atual do catálogo não será usado como histórico")
        if legacy_price_confirmation:
            conn.execute(
                """UPDATE customer_order_items
                   SET unit_price_paid_snapshot=%s,updated_at=now()
                   WHERE id=%s AND unit_price_paid_snapshot IS NULL""",
                (paid_price, payload.order_item_id),
            )

        exchange_resolution = payload.exchange_resolution or ("cash_refund" if payload.return_type == "devolucao" else "same_product")
        if payload.return_type == "devolucao" and exchange_resolution != "cash_refund":
            raise HTTPException(status_code=422, detail="Devolução simples só pode gerar reembolso em dinheiro")
        replacement = None
        exchange_supplier = None
        if payload.return_type == "troca":
            if exchange_resolution == "same_product":
                if not item["product_id"]:
                    raise HTTPException(status_code=409, detail="A peça original não está vinculada ao catálogo; não é seguro trocar pela mesma peça")
                replacement = conn.execute(
                    """SELECT id,name,price,COALESCE(stock_quantity,0) AS stock_quantity,stock_counted_at
                       FROM products WHERE id=%s AND active=TRUE FOR UPDATE""",
                    (item["product_id"],),
                ).fetchone()
                if not replacement:
                    raise HTTPException(status_code=422, detail="A mesma peça não está ativa no catálogo para reposição")
                if not replacement.get("stock_counted_at"):
                    raise HTTPException(status_code=409, detail="O estoque desta peça ainda não foi conferido. Confira o saldo antes de prometer a substituição; se o cliente aceitar, selecione a devolução do valor pago.")
                availability = _order_stock_availability(conn, [str(item["product_id"])])
                available_quantity = availability[str(item["product_id"])]["stock_available_for_sale"]
                if available_quantity < payload.quantity:
                    raise HTTPException(status_code=409, detail=f"Não há saldo livre suficiente de {replacement['name']} para a troca. Converse com o cliente; se ele aceitar receber o valor pago, selecione devolução em dinheiro.")
            elif exchange_resolution == "different_product_credit":
                if not payload.replacement_product_id:
                    raise HTTPException(status_code=422, detail="Selecione a peça substituta para a troca por outro modelo")
                if payload.replacement_product_id == item["product_id"]:
                    raise HTTPException(status_code=422, detail="Use a troca pela mesma peça para o produto original")
                replacement = conn.execute(
                    """SELECT id,name,price,stock_counted_at FROM products WHERE id=%s AND active=TRUE FOR UPDATE""",
                    (payload.replacement_product_id,),
                ).fetchone()
                if not replacement or not replacement["stock_counted_at"] or replacement["price"] is None or replacement["price"] <= 0:
                    raise HTTPException(status_code=422, detail="A substituta precisa de cadastro ativo, preço positivo e estoque conferido")
            elif exchange_resolution == "cash_refund":
                replacement = {"id": None, "name": "Reembolso integral — sem peça substituta", "price": Decimal("0")}
            else:
                raise HTTPException(status_code=422, detail="Defina se a troca será pela mesma peça ou por reembolso integral")

            supplier_id = payload.supplier_id or item.get("purchase_supplier_id")
            if not supplier_id:
                raise HTTPException(status_code=422, detail="Associe o fornecedor responsável antes de registrar a peça para envio")
            exchange_supplier = conn.execute(
                """SELECT s.id,s.name FROM suppliers s WHERE s.id=%s AND s.active=TRUE
                   AND (s.id=%s OR EXISTS (
                     SELECT 1 FROM product_suppliers ps WHERE ps.product_id=%s AND ps.supplier_id=s.id))""",
                (supplier_id, item.get("purchase_supplier_id"), item["product_id"]),
            ).fetchone()
            if not exchange_supplier:
                raise HTTPException(status_code=422, detail="Selecione um fornecedor ativo vinculado à peça ou à compra original")
        elif payload.replacement_product_id:
            raise HTTPException(status_code=422, detail="Produto substituto só se aplica a uma troca")

        needs_film = requires_screen_film(item.get("category_name"), item["product_name_snapshot"])
        film_price = Decimal("0")
        film_name = None
        if needs_film:
            if payload.screen_film_returned is None:
                raise HTTPException(status_code=422, detail="Confirme se o cliente devolveu a película")
            if not payload.screen_film_returned:
                if payload.film_product_id:
                    film = conn.execute(
                        """SELECT p.id,p.name,p.price,pc.name AS category_name
                           FROM products p LEFT JOIN product_categories pc ON pc.id=p.category_id
                           WHERE p.id=%s AND p.active=TRUE""",
                        (payload.film_product_id,),
                    ).fetchone()
                    if not film or film["price"] is None or film["price"] <= 0:
                        raise HTTPException(status_code=422, detail="Película sem preço positivo cadastrado")
                    if not is_screen_protector(film.get("category_name"), film["name"]):
                        raise HTTPException(status_code=422, detail="Selecione um produto cadastrado como película")
                    if payload.film_charge is not None and payload.film_charge <= 0:
                        raise HTTPException(status_code=422, detail="Informe um valor positivo para a película")
                    film_price = payload.film_charge if payload.film_charge is not None else film["price"]
                    film_name = film["name"]
                elif payload.film_charge is not None and payload.film_charge > 0:
                    film_price, film_name = payload.film_charge, "Película (valor confirmado manualmente)"
                else:
                    raise HTTPException(status_code=422, detail="Informe o valor da película não devolvida")
        elif payload.screen_film_returned is not None or payload.film_product_id or payload.film_charge is not None:
            raise HTTPException(status_code=422, detail="A pergunta sobre película só se aplica à devolução ou troca de tela")

        # A warranty exchange for the same SKU never recalculates against the
        # current catalog price. The customer receives the same item and owes
        # no price difference; only an explicit cash-refund path uses zero.
        replacement_price = (
            Decimal("0") if exchange_resolution == "cash_refund"
            else paid_price if exchange_resolution == "same_product"
            else replacement["price"] if replacement else Decimal("0")
        )
        film_total, financial_difference = calculate_return_difference(
            payload.quantity, paid_price, replacement_price, film_price
        )
        if payload.return_type == "devolucao" and financial_difference > 0:
            raise HTTPException(status_code=422, detail="O valor da película não pode ultrapassar o valor pago na devolução")
        if payload.expected_refund is not None and payload.expected_refund != -financial_difference:
            raise HTTPException(status_code=409, detail="O valor a devolver mudou. Atualize a compra e confira a diferença novamente.")
        if payload.expected_charge is not None and payload.expected_charge != financial_difference:
            raise HTTPException(status_code=409, detail="O valor da diferença mudou. Atualize a compra e confira o valor novamente.")
        customer_payment_due = payload.return_type == "troca" and financial_difference > 0
        if customer_payment_due:
            if not payload.difference_payment_confirmed or payload.difference_payment_method not in {"pix", "dinheiro", "cartao"}:
                raise HTTPException(status_code=422, detail="Confirme o recebimento da diferença e a forma de pagamento antes de concluir a troca")
            payment_method = payload.difference_payment_method
            payment_confirmed_at = datetime.now(timezone.utc)
            payment_confirmed_by = actor or seller["display_name"]
        else:
            payment_method = None
            payment_confirmed_at = None
            payment_confirmed_by = None
        consent = payload.credit_consent.strip() if payload.credit_consent else None
        if payload.credit_consent is not None and (
            not consent or len(consent) < 5 or not item["credit_eligible"]
            or exchange_resolution not in {"cash_refund", "different_product_credit"} or financial_difference >= 0
        ):
            raise HTTPException(status_code=422, detail="Crédito exige pedido elegível, reembolso positivo em espécie e escolha expressa do cliente")
        if needs_film and not payload.screen_film_returned and film_price > 0:
            conn.execute(
                """UPDATE panel_return_settings
                   SET screen_film_charge_default=%s,updated_at=now(),updated_by=%s
                   WHERE singleton=TRUE""",
                (film_price, payment_confirmed_by if customer_payment_due else (actor or seller["display_name"])),
            )
        row = conn.execute(
            """INSERT INTO customer_returns(
                 return_type,customer_id,customer_name_snapshot,customer_phone_snapshot,customer_commercial_name_snapshot,
                 order_id,order_item_id,order_number_snapshot,purchased_at_snapshot,warranty_id,
                 warranty_number_snapshot,warranty_expires_at_snapshot,product_id,product_name_snapshot,
                 sku_snapshot,quantity,unit_snapshot,unit_price_paid_snapshot,current_unit_price_snapshot,
                 replacement_product_id,replacement_product_name_snapshot,replacement_unit_price_snapshot,
                 screen_film_required,screen_film_returned,film_product_id,film_name_snapshot,film_charge_snapshot,
                 financial_difference_snapshot,reason,triage_checks,triage_completed_at,
                 exchange_resolution,exchange_supplier_id,exchange_supplier_name_snapshot,
                 difference_payment_method,difference_payment_confirmed_at,difference_payment_confirmed_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,NULL,%s,%s,%s,%s,%s,%s)
               RETURNING *""",
            (payload.return_type,item["customer_id"],item["customer_name_snapshot"],item["customer_phone_snapshot"],
             item["customer_commercial_name_snapshot"] or item["commercial_name"],item["order_id"],item["id"],
             item["order_number"],item["delivered_at"] or item["order_delivered_at"],item.get("warranty_id"),
             item.get("warranty_number"),item.get("warranty_expires_at"),item["product_id"],
             item["product_name_snapshot"],item["sku_snapshot"],payload.quantity,item["unit_snapshot"],paid_price,item["current_unit_price"],
             replacement["id"] if replacement else None,replacement["name"] if replacement else None,
             replacement_price if replacement else None,needs_film,payload.screen_film_returned if needs_film else None,
             payload.film_product_id if film_name and payload.film_product_id else None,film_name,film_total,
             financial_difference,reason,json.dumps({}, ensure_ascii=False),exchange_resolution,
             exchange_supplier["id"] if exchange_supplier else None,exchange_supplier["name"] if exchange_supplier else None,
             payment_method,payment_confirmed_at,payment_confirmed_by),
        ).fetchone()
        conn.execute("INSERT INTO customer_return_sellers(return_id,seller_id,seller_name_snapshot) VALUES (%s,%s,%s)",
                     (str(row['id']),str(seller['id']),seller['display_name']))
        stock_effect = _apply_customer_return_stock_effect(conn, row, actor)
        resolution = "Processo registrado no balcão; estoque atualizado automaticamente"
        if customer_payment_due:
            method_labels = {"pix": "Pix", "dinheiro": "Dinheiro", "cartao": "Cartão"}
            resolution = f"{resolution} · Diferença de R$ {financial_difference:.2f} recebida via {method_labels[payment_method]}"
        row = conn.execute(
            """UPDATE customer_returns
               SET status='aprovada',resolution=%s,stock_effect_applied_at=now(),stock_effect_by=%s,
                   stock_effect_snapshot=%s::jsonb,updated_at=now()
               WHERE id=%s RETURNING *""",
            (resolution, actor, json.dumps(stock_effect, ensure_ascii=False), row["id"]),
        ).fetchone()
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('customer_return_stock_effect','customer_return',%s,%s::jsonb)""",
            (row["id"], json.dumps(stock_effect, ensure_ascii=False)),
        )
        conn.execute(
            "INSERT INTO customer_return_events(return_id,event_type,description,created_by) VALUES (%s,'aprovada',%s,%s)",
            (row["id"], resolution, actor),
        )
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('created','customer_return',%s,%s)",
            (row["id"], json.dumps({"return_number": row["return_number"], "order_number": row["order_number_snapshot"], "type": row["return_type"]})),
        )
        credit = None
        if consent:
            if _return_refund_settings(conn)["refund_requires_manager_approval"] and not _panel_has(request, "returns:refund.authorize"):
                raise HTTPException(status_code=403, detail="A configuração exige que uma gerente autorize o crédito")
            credit = customer_credits.record(
                conn, row["customer_id"], "credito", -financial_difference, actor,
                return_id=row["id"], order_id=row["order_id"], consent=consent,
            )
            row = conn.execute(
                """UPDATE customer_returns SET status='concluida',credit_request_id=%s,credit_request_digest=%s,
                          updated_at=now() WHERE id=%s RETURNING *""",
                (payload.credit_request_id, credit_digest, row["id"]),
            ).fetchone()
            conn.execute(
                """INSERT INTO customer_return_events(return_id,event_type,description,created_by)
                   VALUES (%s,'credito_cliente_gerado',%s,%s)""",
                (row["id"], f"Crédito #{credit['id']} de R$ {credit['amount']} escolhido pelo cliente", actor),
            )
        conn.commit()
    return {**row,'seller_id':str(seller['id']),'seller_name':seller['display_name'],'credit':credit}


def _apply_customer_return_stock_effect(conn, row: dict[str, Any], actor: str | None) -> dict[str, Any]:
    """Apply the return/exchange stock effect and supplier queue atomically."""
    stock_effect: dict[str, Any] = {}
    if row["return_type"] == "devolucao":
        if not row["product_id"]:
            raise HTTPException(status_code=409, detail="A peça original não está vinculada ao estoque; não é seguro aprovar esta devolução")
        product = conn.execute(
            """UPDATE products SET stock_quantity=COALESCE(stock_quantity,0)+%s,updated_at=now()
               WHERE id=%s RETURNING id,product_code,name,stock_quantity""",
            (row["quantity"], row["product_id"]),
        ).fetchone()
        if not product:
            raise HTTPException(status_code=409, detail="Produto original não encontrado; a devolução não alterou estoque")
        stock_effect = {"action": "returned_to_available_stock", "product_id": str(product["id"]), "product_code": product["product_code"], "quantity": str(row["quantity"]), "new_stock_quantity": str(product["stock_quantity"])}
    elif row.get("exchange_resolution") in {"same_product", "different_product_credit"}:
        if not row.get("replacement_product_id"):
            raise HTTPException(status_code=409, detail="A troca não possui produto substituto; não é seguro aprovar")
        replacement = conn.execute(
            "SELECT id,product_code,name,COALESCE(stock_quantity,0) AS stock_quantity,stock_counted_at FROM products WHERE id=%s FOR UPDATE",
            (row["replacement_product_id"],),
        ).fetchone()
        if replacement and not replacement.get("stock_counted_at"):
            raise HTTPException(status_code=409, detail="O estoque desta peça ainda não foi conferido. Confira o saldo antes de concluir a troca; se o cliente aceitar, selecione a devolução do valor pago.")
        availability = _order_stock_availability(conn, [str(row["replacement_product_id"])]) if replacement else {}
        available_quantity = availability.get(str(row["replacement_product_id"]), {}).get("stock_available_for_sale") or Decimal("0")
        if not replacement or available_quantity < Decimal(str(row["quantity"])):
            raise HTTPException(status_code=409, detail="Não há saldo livre suficiente da peça para a troca. Nenhum estoque foi alterado. Converse com o cliente; se ele aceitar receber o valor pago, registre a devolução em dinheiro. As reservas de pedidos foram preservadas.")
        product = conn.execute(
            """UPDATE products SET stock_quantity=COALESCE(stock_quantity,0)-%s,updated_at=now()
               WHERE id=%s AND COALESCE(stock_quantity,0)>=%s
               RETURNING id,product_code,name,stock_quantity""",
            (row["quantity"], row["replacement_product_id"], row["quantity"]),
        ).fetchone()
        if not product:
            raise HTTPException(status_code=409, detail="Estoque insuficiente da peça de troca; nada foi alterado")
        stock_effect = {"action": "replacement_removed_from_available_stock", "product_id": str(product["id"]), "product_code": product["product_code"], "quantity": str(row["quantity"]), "new_stock_quantity": str(product["stock_quantity"]), "returned_defective_piece": "queued_for_supplier"}
    elif row.get("exchange_resolution") == "cash_refund":
        stock_effect = {"action": "defective_piece_queued_for_supplier", "quantity": str(row["quantity"])}
    else:
        raise HTTPException(status_code=409, detail="A troca não tem uma resolução válida; revise o registro antes de atualizar o estoque")

    if row["return_type"] == "troca":
        if not row.get("exchange_supplier_id") or not row.get("exchange_supplier_name_snapshot"):
            raise HTTPException(status_code=409, detail="A troca precisa de fornecedor responsável antes de atualizar o estoque")
        queue = conn.execute(
            """INSERT INTO supplier_exchange_queue(
                 return_id,order_item_id,customer_id,supplier_id,supplier_name_snapshot,
                 customer_name_snapshot,customer_phone_snapshot,order_number_snapshot,
                 product_name_snapshot,quantity,defect_description,created_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (return_id) DO NOTHING
               RETURNING id,queue_number""",
            (row["id"],row["order_item_id"],row["customer_id"],row["exchange_supplier_id"],row["exchange_supplier_name_snapshot"],
             row["customer_name_snapshot"],row["customer_phone_snapshot"],row["order_number_snapshot"],
             row["product_name_snapshot"],row["quantity"],row["reason"],actor),
        ).fetchone()
        stock_effect["supplier_queue"] = str(queue["queue_number"]) if queue else "already_registered"
    return stock_effect


def _return_refund_actor_name(request: Request) -> str | None:
    user = getattr(request.state, "panel_user", {}) or {}
    value = user.get("display_name") or user.get("username")
    return str(value).strip() or None


def _return_refund_voucher_expired(voucher: dict[str, Any]) -> bool:
    expires_at = voucher.get("expires_at")
    if not expires_at:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


def _expire_return_refund_voucher(conn, voucher: dict[str, Any], actor: str | None) -> None:
    updated = conn.execute(
        """UPDATE customer_return_refund_vouchers
           SET status='expirado',voided_by=%s,voided_at=now(),
               void_reason='Prazo de retirada no caixa encerrado',updated_at=now()
           WHERE id=%s AND status IN ('pendente_autorizacao','emitido')
           RETURNING id""",
        (actor, voucher["id"]),
    ).fetchone()
    if updated:
        conn.execute(
            """INSERT INTO customer_return_events(return_id,event_type,description,created_by)
               VALUES (%s,'cupom_reembolso_expirado',%s,%s)""",
            (voucher["return_id"], f"Cupom #{voucher['voucher_number']} expirou sem retirada no caixa", actor),
        )


@app.get("/api/requirements")
def list_system_requirements():
    """Persistent, administration-only backlog supplied from the panel itself."""
    with db() as conn:
        return conn.execute(
            """SELECT id::text AS id,text,status,created_by,created_at,updated_at
                 FROM system_requirements
                ORDER BY created_at DESC,id DESC
                LIMIT 1000"""
        ).fetchall()


@app.post("/api/requirements", status_code=201)
def create_system_requirement(payload: SystemRequirementIn, request: Request):
    text = " ".join(payload.text.split())
    if len(text) < 3:
        raise HTTPException(status_code=422, detail="Descreva o requisito com pelo menos 3 caracteres")
    actor = _return_refund_actor_name(request)
    with db() as conn:
        row = conn.execute(
            """INSERT INTO system_requirements(text,status,created_by)
               VALUES (%s,'registrado',%s)
               RETURNING id::text AS id,text,status,created_by,created_at,updated_at""",
            (text, actor),
        ).fetchone()
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('created','system_requirement',%s,%s::jsonb)""",
            (row["id"], json.dumps({"status": row["status"], "characters": len(text)})),
        )
        conn.commit()
    return row


def _return_refund_settings(conn) -> dict[str, Any]:
    row = conn.execute(
        """SELECT refund_requires_manager_approval,screen_film_charge_default,updated_at,updated_by
           FROM panel_return_settings WHERE singleton=TRUE"""
    ).fetchone()
    return row or {
        "refund_requires_manager_approval": False,
        "screen_film_charge_default": Decimal("0"),
        "updated_at": None,
        "updated_by": None,
    }


def _catalog_source_settings(conn) -> dict[str, Any]:
    row = conn.execute(
        """SELECT requested_source,last_preflight_status,last_preflight_at,last_preflight_summary,
                  panel_preflight_status,panel_preflight_at,panel_preflight_summary,
                  cutover_enabled,applied_at,applied_by
           FROM panel_catalog_source_settings WHERE singleton=TRUE"""
    ).fetchone()
    if not row:
        raise HTTPException(status_code=409, detail="Configuração de fonte do catálogo ainda não foi inicializada")
    try:
        # A failed catalog check must leave the outer transaction usable
        # for an operator switching back to the legacy source.
        with conn.transaction():
            catalog_api_ready = panel_bot_catalog_ready(conn)
    except (psycopg.Error, RuntimeError):
        catalog_api_ready = False
    deployment_gate = str(os.getenv("BOT_CATALOG_LIVE_CUTOVER", "")).strip().lower() in {"1", "true", "yes", "on"}
    requested = str(row["requested_source"] or "sheets")
    cutover_persisted = bool(row["cutover_enabled"])
    source_state = panel_catalog_source_admin_state(
        requested, cutover_persisted, deployment_gate,
        str(row["panel_preflight_status"] or "not_run"), catalog_api_ready,
    )
    cutover_effective = source_state["cutover_enabled"]
    row["requested_source"] = requested
    row.update(source_state)
    effective = source_state["effective_source"]
    row["live_chatbot_source"] = effective
    row["live_chatbot_source_label"] = (
        "Banco comercial do painel" if effective == "database" else
        "Indisponível; respostas suspensas" if effective == "unavailable" else
        "Planilhas → catálogo operacional"
    )
    row["catalog_api_ready"] = catalog_api_ready
    row["deployment_gate_enabled"] = deployment_gate
    row["cutover_persisted"] = cutover_persisted
    row["cutover_enabled"] = cutover_effective
    # Keep the legacy Sheets preflight separately named. UI and consumers must
    # use the panel-specific readiness for this source transition.
    row["legacy_operational_preflight_status"] = row["last_preflight_status"]
    row["last_preflight_status"] = row["panel_preflight_status"]
    row["last_preflight_at"] = row["panel_preflight_at"]
    row["last_preflight_summary"] = row["panel_preflight_summary"]
    row["cutover_note"] = (
        "A fonte efetiva é Banco somente quando o consumidor está habilitado no ambiente, o pré-flight da projeção passou e o corte foi ativado. "
        "Ambos mantém Planilhas como resposta e usa o painel em comparação sombra."
    )
    return row


def _catalog_source_preflight() -> dict[str, Any]:
    """Read-only readiness check for the future DB-authority cutover.

    It intentionally does not invoke Sheets, change the chatbot, or update
    catalog records. The result only establishes whether the operational
    catalog exposes both current Sheets source types and active bot rows.
    """
    if not operational_catalog.configured():
        return {
            "status": "unavailable",
            "summary": {"reason": "Catálogo operacional não configurado neste painel."},
        }
    try:
        with operational_catalog.connect() as conn:
            source_rows = conn.execute(
                """SELECT source_type,count(*)::int AS products,max(last_synced_at) AS last_synced_at
                   FROM catalog.product_sources
                   WHERE source_type IN ('GOOGLE_SHEETS_TELAS','GOOGLE_SHEETS_BATERIAS')
                   GROUP BY source_type ORDER BY source_type"""
            ).fetchall()
            bot_rows = conn.execute(
                """SELECT count(*)::int AS active_products
                   FROM catalog.v_bot_products WHERE ativo=TRUE"""
            ).fetchone()
    except (OSError, psycopg.Error, RuntimeError):
        logger.exception("Pré-validação da transição de fonte não pôde consultar o catálogo operacional")
        return {
            "status": "unavailable",
            "summary": {"reason": "Não foi possível consultar o catálogo operacional em modo somente leitura."},
        }
    by_source = {row["source_type"]: {"products": row["products"], "last_synced_at": row["last_synced_at"]} for row in source_rows}
    required = {"GOOGLE_SHEETS_TELAS", "GOOGLE_SHEETS_BATERIAS"}
    sources_ready = required.issubset(by_source) and all(by_source[name]["products"] > 0 for name in required)
    active_products = int((bot_rows or {}).get("active_products") or 0)
    status = "passed" if sources_ready and active_products > 0 else "failed"
    return {
        "status": status,
        "summary": {
            "source_products": by_source,
            "active_bot_products": active_products,
            "sources_ready": sources_ready,
            "scope": "Leitura de fontes espelhadas e produtos ativos; não prova ainda a paridade campo a campo nem altera o bot.",
        },
    }


@app.get("/api/returns/settings")
def get_return_refund_settings():
    with db() as conn:
        return _return_refund_settings(conn)


@app.put("/api/returns/settings")
def update_return_refund_settings(payload: CustomerReturnRefundSettingsIn, request: Request):
    actor = _return_refund_actor_name(request)
    with db() as conn:
        current = _return_refund_settings(conn)
        film_default = (
            payload.screen_film_charge_default
            if payload.screen_film_charge_default is not None
            else current.get("screen_film_charge_default", Decimal("0"))
        )
        row = conn.execute(
            """UPDATE panel_return_settings
               SET refund_requires_manager_approval=%s,screen_film_charge_default=%s,
                   updated_at=now(),updated_by=%s
               WHERE singleton=TRUE
               RETURNING refund_requires_manager_approval,screen_film_charge_default,updated_at,updated_by""",
            (payload.refund_requires_manager_approval, film_default, actor),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=409, detail="Configuração de reembolso ainda não foi inicializada")
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('updated','return_refund_settings',%s,%s)""",
            (
                UUID("20270102-0001-4000-8000-000000000001"),
                json.dumps({
                    "refund_requires_manager_approval": payload.refund_requires_manager_approval,
                    "screen_film_charge_default": str(film_default),
                    "updated_by": actor,
                }),
            ),
        )
        conn.commit()
    return row


@app.post("/api/returns/{return_id}/refund-voucher", status_code=201)
def issue_customer_return_refund_voucher(
    return_id: UUID,
    payload: CustomerReturnRefundVoucherIn,
    request: Request,
):
    """Issue a cash-refund voucher from an approved return, never a store credit."""

    actor = _return_refund_actor_name(request)
    adjustment = payload.adjustment_amount or Decimal("0")
    adjustment_reason = " ".join((payload.adjustment_reason or "").split()) or None
    if adjustment != 0 and not adjustment_reason:
        raise HTTPException(status_code=422, detail="Explique o abatimento ou acréscimo aplicado ao reembolso")
    if adjustment == 0:
        adjustment_reason = None

    with db() as conn:
        returned = conn.execute(
            """SELECT id,return_number,return_type,exchange_resolution,status,quantity,unit_price_paid_snapshot,
                      film_charge_snapshot,financial_difference_snapshot,customer_id,customer_name_snapshot,customer_phone_snapshot,
                      customer_commercial_name_snapshot,order_number_snapshot,product_name_snapshot,unit_snapshot
               FROM customer_returns WHERE id=%s FOR UPDATE""",
            (return_id,),
        ).fetchone()
        if not returned:
            raise HTTPException(status_code=404, detail="Registro de devolução não encontrado")
        if returned["return_type"] != "devolucao" and returned.get("exchange_resolution") not in {"cash_refund", "different_product_credit"}:
            raise HTTPException(status_code=409, detail="Cupom em dinheiro exige devolução ou troca com valor a favor do cliente")
        if returned.get("exchange_resolution") == "different_product_credit" and returned["financial_difference_snapshot"] >= 0:
            raise HTTPException(status_code=409, detail="Esta troca não possui valor em dinheiro a devolver; a diferença é paga pelo cliente")
        if customer_credits.return_entry(conn, return_id):
            raise HTTPException(status_code=409, detail="A devolução já foi liquidada em crédito do cliente")
        if returned["status"] != "aprovada":
            raise HTTPException(status_code=409, detail="Aprove a devolução antes de emitir o cupom de reembolso")
        active_voucher = conn.execute(
            """SELECT id,voucher_number,status FROM customer_return_refund_vouchers
               WHERE return_id=%s AND status NOT IN ('cancelado','expirado')
               ORDER BY voucher_number DESC LIMIT 1 FOR UPDATE""",
            (return_id,),
        ).fetchone()
        if active_voucher:
            raise HTTPException(
                status_code=409,
                detail=f"Já existe o cupom #{active_voucher['voucher_number']} com situação {active_voucher['status']}",
            )

        base_amount, final_amount = calculate_return_refund_amount(
            returned["quantity"],
            returned["unit_price_paid_snapshot"],
            returned["film_charge_snapshot"] or Decimal("0"),
            adjustment,
        )
        if returned["exchange_resolution"] == "different_product_credit":
            base_amount = -returned["financial_difference_snapshot"]
            final_amount = base_amount + adjustment
        if base_amount <= 0:
            raise HTTPException(status_code=409, detail="Esta devolução não possui valor em dinheiro a devolver após os abatimentos registrados")
        if final_amount <= 0:
            raise HTTPException(status_code=422, detail="O valor final do cupom precisa ser maior que zero")
        settings = _return_refund_settings(conn)
        voucher_status = "pendente_autorizacao" if settings["refund_requires_manager_approval"] else "emitido"
        voucher = conn.execute(
            """INSERT INTO customer_return_refund_vouchers(
                 return_id,status,base_amount,adjustment_amount,adjustment_reason,final_amount,
                 requires_manager_approval,issued_by,issued_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,now())
               RETURNING *""",
            (
                return_id,
                voucher_status,
                base_amount,
                adjustment,
                adjustment_reason,
                final_amount,
                settings["refund_requires_manager_approval"],
                actor,
            ),
        ).fetchone()
        conn.execute(
            """INSERT INTO customer_return_events(return_id,event_type,description,created_by)
               VALUES (%s,'cupom_reembolso_emitido',%s,%s)""",
            (
                return_id,
                f"Cupom #{voucher['voucher_number']} emitido para pagamento no balcão: R$ {final_amount:.2f}",
                actor,
            ),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('created','customer_return_refund_voucher',%s,%s)""",
            (
                voucher["id"],
                json.dumps(
                    {
                        "return_number": returned["return_number"],
                        "voucher_number": voucher["voucher_number"],
                        "base_amount": str(base_amount),
                        "adjustment_amount": str(adjustment),
                        "final_amount": str(final_amount),
                        "status": voucher_status,
                    }
                ),
            ),
        )
        conn.commit()
    return voucher


@app.post("/api/returns/refund-vouchers/{voucher_id}/authorize")
def authorize_customer_return_refund_voucher(voucher_id: UUID, request: Request):
    actor = _return_refund_actor_name(request)
    with db() as conn:
        voucher = conn.execute(
            """SELECT rv.*,r.id AS return_id,r.return_number
               FROM customer_return_refund_vouchers rv
               JOIN customer_returns r ON r.id=rv.return_id
               WHERE rv.id=%s FOR UPDATE""",
            (voucher_id,),
        ).fetchone()
        if not voucher:
            raise HTTPException(status_code=404, detail="Cupom de reembolso não encontrado")
        if _return_refund_voucher_expired(voucher):
            _expire_return_refund_voucher(conn, voucher, actor)
            conn.commit()
            raise HTTPException(status_code=409, detail="O cupom venceu; a retirada em dinheiro só é válida no dia da emissão")
        if voucher["status"] != "pendente_autorizacao":
            raise HTTPException(status_code=409, detail="Este cupom não está aguardando autorização")
        updated = conn.execute(
            """UPDATE customer_return_refund_vouchers
               SET status='emitido',authorized_by=%s,authorized_at=now(),updated_at=now()
               WHERE id=%s RETURNING *""",
            (actor, voucher_id),
        ).fetchone()
        conn.execute(
            """INSERT INTO customer_return_events(return_id,event_type,description,created_by)
               VALUES (%s,'cupom_reembolso_autorizado',%s,%s)""",
            (voucher["return_id"], f"Cupom #{voucher['voucher_number']} autorizado para pagamento no balcão", actor),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('authorized','customer_return_refund_voucher',%s,%s)""",
            (voucher_id, json.dumps({"voucher_number": voucher["voucher_number"], "authorized_by": actor})),
        )
        conn.commit()
    return updated


@app.post("/api/returns/refund-vouchers/{voucher_id}/print")
def mark_customer_return_refund_voucher_printed(voucher_id: UUID, request: Request):
    actor = _return_refund_actor_name(request)
    with db() as conn:
        voucher = conn.execute(
            """SELECT rv.*,r.id AS return_id,r.return_number
               FROM customer_return_refund_vouchers rv
               JOIN customer_returns r ON r.id=rv.return_id
               WHERE rv.id=%s FOR UPDATE""",
            (voucher_id,),
        ).fetchone()
        if not voucher:
            raise HTTPException(status_code=404, detail="Cupom de reembolso não encontrado")
        if _return_refund_voucher_expired(voucher):
            _expire_return_refund_voucher(conn, voucher, actor)
            conn.commit()
            raise HTTPException(status_code=409, detail="O cupom venceu; a retirada em dinheiro só é válida no dia da emissão")
        if voucher["status"] != "emitido":
            raise HTTPException(status_code=409, detail="Somente cupom autorizado pode ser impresso")
        updated = conn.execute(
            """UPDATE customer_return_refund_vouchers
               SET printed_at=COALESCE(printed_at,now()),printed_by=COALESCE(printed_by,%s),updated_at=now()
               WHERE id=%s RETURNING *""",
            (actor, voucher_id),
        ).fetchone()
        conn.execute(
            """INSERT INTO customer_return_events(return_id,event_type,description,created_by)
               VALUES (%s,'cupom_reembolso_impresso',%s,%s)""",
            (voucher["return_id"], f"Impressão do cupom #{voucher['voucher_number']} solicitada", actor),
        )
        conn.commit()
    return updated


@app.post("/api/returns/refund-vouchers/{voucher_id}/redeem")
def redeem_customer_return_refund_voucher(
    voucher_id: UUID,
    payload: CustomerReturnRefundRedeemIn,
    request: Request,
):
    """Validate the one-time cash payout at the counter."""

    actor = _return_refund_actor_name(request)
    note = " ".join((payload.note or "").split()) or None
    with db() as conn:
        voucher = conn.execute(
            """SELECT rv.*,r.id AS return_id,r.return_number,r.status AS return_status
               FROM customer_return_refund_vouchers rv
               JOIN customer_returns r ON r.id=rv.return_id
               WHERE rv.id=%s FOR UPDATE""",
            (voucher_id,),
        ).fetchone()
        if not voucher:
            raise HTTPException(status_code=404, detail="Cupom de reembolso não encontrado")
        if _return_refund_voucher_expired(voucher):
            _expire_return_refund_voucher(conn, voucher, actor)
            conn.commit()
            raise HTTPException(status_code=409, detail="O cupom venceu; a retirada em dinheiro só é válida no dia da emissão")
        if voucher["status"] != "emitido":
            raise HTTPException(status_code=409, detail="Este cupom não está disponível para pagamento no balcão")
        updated = conn.execute(
            """UPDATE customer_return_refund_vouchers
               SET status='pago',paid_by=%s,paid_at=now(),payment_note=%s,updated_at=now()
               WHERE id=%s AND status='emitido' RETURNING *""",
            (actor, note, voucher_id),
        ).fetchone()
        if not updated:
            raise HTTPException(status_code=409, detail="O cupom já foi alterado por outro atendimento; atualize a tela")
        resolution = f"Reembolso do cupom #{voucher['voucher_number']} validado no balcão"
        conn.execute(
            """UPDATE customer_returns
               SET status='concluida',resolution=COALESCE(NULLIF(resolution,''),%s),updated_at=now()
               WHERE id=%s""",
            (resolution, voucher["return_id"]),
        )
        conn.execute(
            """INSERT INTO customer_return_events(return_id,event_type,description,created_by)
               VALUES (%s,'cupom_reembolso_pago',%s,%s)""",
            (voucher["return_id"], f"Cupom #{voucher['voucher_number']} pago no balcão: R$ {voucher['final_amount']:.2f}", actor),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('paid','customer_return_refund_voucher',%s,%s)""",
            (voucher_id, json.dumps({"voucher_number": voucher["voucher_number"], "paid_by": actor, "amount": str(voucher["final_amount"])})),
        )
        conn.commit()
    return updated


@app.post("/api/returns/refund-vouchers/{voucher_id}/void")
def void_customer_return_refund_voucher(voucher_id: UUID, payload: CustomerReturnRefundVoidIn, request: Request):
    actor = _return_refund_actor_name(request)
    reason = " ".join(payload.reason.split())
    with db() as conn:
        voucher = conn.execute(
            """SELECT rv.*,r.id AS return_id,r.return_number
               FROM customer_return_refund_vouchers rv
               JOIN customer_returns r ON r.id=rv.return_id
               WHERE rv.id=%s FOR UPDATE""",
            (voucher_id,),
        ).fetchone()
        if not voucher:
            raise HTTPException(status_code=404, detail="Cupom de reembolso não encontrado")
        if voucher["status"] == "pago":
            raise HTTPException(status_code=409, detail="Cupom já pago não pode ser cancelado")
        if voucher["status"] == "cancelado":
            raise HTTPException(status_code=409, detail="Este cupom já foi cancelado")
        updated = conn.execute(
            """UPDATE customer_return_refund_vouchers
               SET status='cancelado',voided_by=%s,voided_at=now(),void_reason=%s,updated_at=now()
               WHERE id=%s RETURNING *""",
            (actor, reason, voucher_id),
        ).fetchone()
        conn.execute(
            """INSERT INTO customer_return_events(return_id,event_type,description,created_by)
               VALUES (%s,'cupom_reembolso_cancelado',%s,%s)""",
            (voucher["return_id"], f"Cupom #{voucher['voucher_number']} cancelado: {reason}", actor),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('voided','customer_return_refund_voucher',%s,%s)""",
            (voucher_id, json.dumps({"voucher_number": voucher["voucher_number"], "reason": reason, "voided_by": actor})),
        )
        conn.commit()
    return updated


@app.get("/api/returns/{return_id}")
def get_customer_return(return_id: UUID):
    with db() as conn:
        row = conn.execute(
            """SELECT r.*,rs.seller_id::text AS seller_id,rs.seller_name_snapshot AS seller_name,w.status AS warranty_status,
                      CASE WHEN w.status='ativa' AND w.expires_at<now() THEN 'expirada' ELSE w.status END AS warranty_effective_status,
                      (SELECT count(*)::int FROM warranty_claims wc WHERE wc.warranty_id=w.id) AS warranty_claim_count
               FROM customer_returns r LEFT JOIN warranties w ON w.id=r.warranty_id
               LEFT JOIN customer_return_sellers rs ON rs.return_id=r.id WHERE r.id=%s""",
            (return_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Registro de devolução não encontrado")
        row["events"] = conn.execute(
            "SELECT * FROM customer_return_events WHERE return_id=%s ORDER BY created_at DESC,id DESC",
            (return_id,),
        ).fetchall()
        row["credit"] = customer_credits.return_entry(conn, return_id)
        row["refund_vouchers"] = conn.execute(
            """SELECT * FROM customer_return_refund_vouchers
               WHERE return_id=%s ORDER BY voucher_number DESC""",
            (return_id,),
        ).fetchall()
        row["warranty_claims"] = conn.execute(
            """SELECT wc.request_number,wc.status,wc.supplier_name_snapshot,wc.defect_description,wc.created_at
               FROM warranty_claims wc WHERE wc.warranty_id=%s ORDER BY wc.created_at DESC,wc.request_number DESC""",
            (row["warranty_id"],),
        ).fetchall() if row.get("warranty_id") else []
    return row


@app.patch("/api/returns/{return_id}/status")
def set_customer_return_status(return_id: UUID, payload: CustomerReturnStatusIn, request: Request):
    final_statuses = {"recusada", "concluida", "cancelada"}
    actor = _return_refund_actor_name(request)
    with db() as conn:
        row = conn.execute(
            """SELECT id,status,return_type,exchange_resolution,product_id,replacement_product_id,quantity,
                      order_item_id,customer_id,customer_name_snapshot,customer_phone_snapshot,
                      order_number_snapshot,product_name_snapshot,reason,exchange_supplier_id,
                      exchange_supplier_name_snapshot,stock_effect_applied_at,financial_difference_snapshot
               FROM customer_returns WHERE id=%s FOR UPDATE""",
            (return_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Registro de devolução não encontrado")
        if row["status"] in final_statuses:
            raise HTTPException(status_code=409, detail="Este registro já foi encerrado")
        if row["status"] == "aprovada" and payload.status not in {"concluida"}:
            raise HTTPException(status_code=409, detail="Uma devolução aprovada não pode voltar de etapa; conclua o cupom ou abra um novo processo")
        active_voucher = conn.execute(
            """SELECT status FROM customer_return_refund_vouchers
               WHERE return_id=%s AND status <> 'cancelado'
               ORDER BY voucher_number DESC LIMIT 1""",
            (return_id,),
        ).fetchone()
        needs_cash_voucher = return_cash_due(
            row["return_type"], row.get("exchange_resolution"), row.get("financial_difference_snapshot")
        ) > 0
        if payload.status == "concluida" and needs_cash_voucher:
            if not active_voucher or active_voucher["status"] != "pago":
                raise HTTPException(status_code=409, detail="Para concluir a devolução, emita e valide o cupom de reembolso no balcão")
        if payload.status in {"recusada", "cancelada"} and active_voucher and active_voucher["status"] != "pago":
            raise HTTPException(status_code=409, detail="Cancele o cupom de reembolso antes de encerrar esta devolução")

        stock_effect: dict[str, Any] = {}
        if payload.status == "aprovada" and row["stock_effect_applied_at"] is None:
            stock_effect = _apply_customer_return_stock_effect(conn, row, actor)

        if stock_effect:
            updated = conn.execute(
                """UPDATE customer_returns
                   SET status=%s,resolution=%s,stock_effect_applied_at=now(),stock_effect_by=%s,
                       stock_effect_snapshot=%s::jsonb,updated_at=now()
                   WHERE id=%s RETURNING *""",
                (payload.status, payload.resolution.strip(), actor, json.dumps(stock_effect, ensure_ascii=False), return_id),
            ).fetchone()
            conn.execute(
                """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
                   VALUES ('customer_return_stock_effect','customer_return',%s,%s::jsonb)""",
                (return_id, json.dumps(stock_effect, ensure_ascii=False)),
            )
        else:
            updated = conn.execute(
                "UPDATE customer_returns SET status=%s,resolution=%s,updated_at=now() WHERE id=%s RETURNING *",
                (payload.status,payload.resolution.strip(),return_id),
            ).fetchone()
        conn.execute(
            "INSERT INTO customer_return_events(return_id,event_type,description,created_by) VALUES (%s,%s,%s,%s)",
            (return_id,payload.status,payload.resolution.strip(),actor or payload.created_by),
        )
        conn.commit()
    return updated


@app.get("/api/cases")
def cases():
    with db() as conn:
        return conn.execute(
            """SELECT c.id, c.code, c.title, c.status, c.current_stage, c.due_date,
                      c.contact_id, co.name AS contact_name
               FROM cases c LEFT JOIN contacts co ON co.id=c.contact_id
               ORDER BY c.updated_at DESC LIMIT 500"""
        ).fetchall()


@app.get("/api/interactions")
def interactions():
    with db() as conn:
        return conn.execute(
            """SELECT i.id, i.created_at, i.channel, i.direction, i.message,
                      i.classification, i.status, co.name AS contact_name
               FROM interactions i LEFT JOIN contacts co ON co.id=i.contact_id
               ORDER BY i.created_at DESC LIMIT 500"""
        ).fetchall()


@app.post("/api/interactions")
def create_interaction(payload: InteractionIn):
    with db() as conn:
        row = conn.execute(
            """INSERT INTO interactions
               (contact_id, case_id, channel, direction, message, classification, status)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            row_values(payload.model_dump(), ["contact_id", "case_id", "channel", "direction", "message", "classification", "status"]),
        ).fetchone()
        conn.commit()
    return row


def _individual_shopping_category_ids(conn):
    # Older installations can serve the catalog while the additive migration is pending.
    available = conn.execute("""SELECT EXISTS (
        SELECT 1 FROM pg_attribute WHERE attrelid='products'::regclass
          AND attname='shopping_monitored' AND NOT attisdropped) AS available""").fetchone()
    if not available["available"]:
        return set()
    rows = conn.execute(f"""WITH RECURSIVE monitored AS (
            SELECT p.id,({PANEL_CATEGORY_ID_SQL}) AS category_id
            FROM products p WHERE p.active AND p.shopping_monitored IS TRUE
        ), assigned AS (
            SELECT category_id FROM monitored UNION
            SELECT link.category_id FROM product_category_links link
            JOIN monitored ON monitored.id=link.product_id
        ), ancestry AS (
            SELECT c.id,c.parent_id FROM product_categories c
            JOIN assigned ON assigned.category_id=c.id WHERE c.active
            UNION
            SELECT parent.id,parent.parent_id FROM product_categories parent
            JOIN ancestry child ON child.parent_id=parent.id WHERE parent.active
        ) SELECT id FROM ancestry""").fetchall()
    return {row["id"] for row in rows}


@app.get("/api/catalog")
def catalog():
    if operational_catalog.configured():
        try:
            reachable, schema_ready, _writable = operational_catalog.write_access_state()
            if reachable and schema_ready:
                return operational_catalog.get_catalog()
            logger.warning("Catálogo operacional sem extensões do painel; usando catálogo dedicado do painel")
        except psycopg.Error as exc:
            logger.warning("Falha ao consultar catálogo operacional; usando catálogo dedicado do painel: %s", exc.__class__.__name__)
    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        categories = conn.execute(
                """WITH RECURSIVE tree AS (
                       SELECT id, name, parent_id, description, active, bot_enabled, normalization_tags,
                              monitor_stock,monitor_stock AS monitor_stock_effective,
                              minimum_stock_default,minimum_stock_default AS inherited_minimum_stock,
                              name::text AS path, 0 AS depth
                       FROM product_categories WHERE parent_id IS NULL AND active=TRUE
                       UNION ALL
                       SELECT c.id, c.name, c.parent_id, c.description, c.active, c.bot_enabled,
                              c.normalization_tags, c.monitor_stock,
                              (c.monitor_stock OR t.monitor_stock_effective),
                              c.minimum_stock_default,COALESCE(c.minimum_stock_default,t.inherited_minimum_stock),
                              (t.path || ' / ' || c.name)::text, t.depth + 1
                       FROM product_categories c JOIN tree t ON c.parent_id=t.id WHERE c.active=TRUE
                   ) SELECT tree.*,
                            (SELECT count(DISTINCT p.id)::int FROM products p
                             WHERE p.category_id=tree.id OR EXISTS (
                                 SELECT 1 FROM product_category_links pcl
                                 WHERE pcl.product_id=p.id AND pcl.category_id=tree.id
                             )) AS product_count
                     FROM tree ORDER BY path"""
            ).fetchall()
        settings = conn.execute("SELECT catalog_category_ids,catalog_category_selection_enabled FROM order_reservation_settings WHERE singleton=TRUE").fetchone()
        if not settings:
            raise HTTPException(status_code=503, detail="Configuração do catálogo indisponível")
        selected_roots = {str(value) for value in (settings['catalog_category_ids'] or [])}
        visibility_overrides = conn.execute('''SELECT category_id::text,is_visible
            FROM order_catalog_category_visibility_overrides''').fetchall()
        override_by_id = {row['category_id']: bool(row['is_visible']) for row in visibility_overrides}
        by_id = {str(item['id']): item for item in categories}
        individual_categories = _individual_shopping_category_ids(conn)
        for category in categories:
            category["has_individually_monitored_products"] = category["id"] in individual_categories
            root = category
            seen = set()
            lineage = [str(category['id'])]
            while root.get('parent_id'):
                parent = str(root['parent_id'])
                if parent in seen or parent not in by_id:
                    root = None
                    break
                seen.add(parent)
                root = by_id[parent]
                lineage.append(parent)
            enabled = bool(root and (not settings['catalog_category_selection_enabled'] or str(root['id']) in selected_roots))
            if root and settings['catalog_category_selection_enabled']:
                for ancestor_id in lineage:
                    if ancestor_id in override_by_id:
                        enabled = override_by_id[ancestor_id]
                        break
            category['catalog_visible'] = enabled
        return {
            "categories": categories,
            "brands": conn.execute("SELECT * FROM brands ORDER BY name").fetchall(),
            "manufacturers": conn.execute("SELECT * FROM manufacturers ORDER BY name").fetchall(),
            "quality_levels": conn.execute("SELECT * FROM quality_levels ORDER BY name").fetchall(),
            "device_models": conn.execute(
            """SELECT dm.id,dm.brand_id,dm.name,b.name AS brand_name,dm.network_generation,
                      COALESCE((SELECT json_agg(a.alias ORDER BY a.alias)
                                FROM device_model_aliases a WHERE a.device_model_id=dm.id),'[]'::json) AS aliases
                   FROM device_models dm JOIN brands b ON b.id=dm.brand_id
                   WHERE dm.active=TRUE ORDER BY b.name,dm.name"""
            ).fetchall(),
        }


@app.get("/api/catalog/categories/archived")
def archived_catalog_categories():
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Arquivamento de categorias indisponível no catálogo operacional")
    with db() as conn:
        return conn.execute(
            """WITH RECURSIVE tree AS (
                   SELECT id,name,parent_id,active,bot_enabled,normalization_tags,name::text AS path
                   FROM product_categories WHERE parent_id IS NULL
                   UNION ALL
                   SELECT child.id,child.name,child.parent_id,child.active,child.bot_enabled,
                          child.normalization_tags,(parent.path || ' / ' || child.name)::text
                   FROM product_categories child JOIN tree parent ON child.parent_id=parent.id
               ) SELECT id,name,parent_id,active,bot_enabled,normalization_tags,path
                 FROM tree WHERE active=FALSE ORDER BY path"""
        ).fetchall()


_FACET_HTTP_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_FACET_HTTP_TTL = 30.0
_PRODUCTS_HTTP_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_PRODUCTS_HTTP_TTL = 15.0


def _invalidate_product_caches():
    # Qualquer escrita de produto/estoque invalida faces e listas em cache.
    _FACET_HTTP_CACHE.clear()
    _PRODUCTS_HTTP_CACHE.clear()


@app.get("/api/product-filter-options")
def product_filter_options(
    request: Request,
    search: str = Query(default="", max_length=200),
    category_root_id: str = "",
    subcategory_id: str = "",
    brand_id: str = "",
    supplier_id: str = "",
    model_id: str = "",
    model_ids: list[str] = Query(default=[]),
    manufacturer_id: str = "",
    quality_level_id: str = "",
    frame_type: str = "",
    catalog_category_ids: list[UUID] = Query(default=[]),
    catalog_category_selection_enabled: bool = False,
    visible_in_panel_only: bool = False,
    scope_brands_to_category: bool = False,
    status: str = "active",
    model_family_results: bool = False,
):
    """Return only facet values represented by products in the current selection path."""
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="O catálogo operacional ainda não suporta o filtro global de exibição")
    if not _panel_can_manage_products(request):
        status = "active"
    if model_family_results and not (model_id or model_ids):
        search = _management_model_family(search)[0]
    cache_chave = json.dumps({
        "search": search, "category_root_id": category_root_id, "subcategory_id": subcategory_id,
        "brand_id": brand_id, "supplier_id": supplier_id, "model_id": model_id,
        "model_ids": model_ids, "manufacturer_id": manufacturer_id,
        "quality_level_id": quality_level_id, "frame_type": frame_type,
        "catalog_category_ids": [str(v) for v in catalog_category_ids],
        "catalog_category_selection_enabled": catalog_category_selection_enabled,
        "visible_in_panel_only": visible_in_panel_only,
        "scope_brands_to_category": scope_brands_to_category, "status": status,
    }, sort_keys=True, default=str)
    agora_cache = system_time.monotonic()
    em_cache = _FACET_HTTP_CACHE.get(cache_chave)
    if em_cache and agora_cache - em_cache[0] < _FACET_HTTP_TTL:
        return em_cache[1]
    if operational_catalog.configured():
        try:
            options = operational_catalog.filter_options({
                "search": search, "category_root_id": category_root_id,
                "subcategory_id": subcategory_id, "brand_id": brand_id, "supplier_id": supplier_id,
                "model_id": model_id, "model_ids": model_ids, "manufacturer_id": manufacturer_id,
                "quality_level_id": quality_level_id, "frame_type": frame_type,
                "scope_brands_to_category": scope_brands_to_category,
                "active": True if status == "active" else False if status == "inactive" else None,
            })
            # The separate operational catalog currently has no supplier link table.
            # Do not invent brand options from its device-maker dimension.
            options.setdefault("suppliers", [])
            return options
        except psycopg.Error as exc:
            # The optional catalog is allowed to be partially installed or
            # read-restricted. The panel's own catalog remains a safe, local
            # read fallback; this never changes the chatbot data source.
            logger.warning("Filtros do catálogo operacional indisponíveis; usando catálogo do painel: %s", exc.__class__.__name__)
    active = True if status == "active" else False if status == "inactive" else None
    common = {"search": search, "active": active, "supplier_id": supplier_id or None,
              "brand_id": brand_id or None, "model_ids": model_ids or ([model_id] if model_id else []),
              "has_models_facet": bool(brand_id),
              "catalog_category_ids": [str(value) for value in catalog_category_ids],
              "catalog_category_selection_enabled": catalog_category_selection_enabled,
              "visible_in_panel_only": visible_in_panel_only}
    brand_scope = common
    brand_excluded = {"brand_id", "model_id", "model_ids", "category_id", "manufacturer_id", "quality_level_id", "frame_type"}
    if scope_brands_to_category:
        brand_scope = {**common, "category_id": subcategory_id or category_root_id or None}
        brand_excluded.discard("category_id")
    device_scope = {**common, "brand_id": brand_id or None}
    selected_model_ids = model_ids or ([model_id] if model_id else [])
    model_scope = {**device_scope, "model_ids": selected_model_ids}
    # Default catalog facets keep manufacturer-first behavior; quick-sale can
    # explicitly scope manufacturer options by the selected category.
    category_scope = {**model_scope, "category_id": subcategory_id or category_root_id or None}
    root_scope = model_scope
    manufacturer_scope = {**category_scope, "manufacturer_id": manufacturer_id or None}
    quality_scope = {**manufacturer_scope, "quality_level_id": quality_level_id}

    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        facet_batch = _ProductFacetBatch(conn, common)
        brands = product_facet_rows(
            facet_batch if facet_batch.shared_search_base else conn,
            f"""SELECT DISTINCT b.id,b.name
               FROM products p JOIN brands b ON b.active=TRUE AND (({PANEL_BRAND_ID_SQL})=b.id OR EXISTS (
                   SELECT 1 FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                   WHERE pdm.product_id=p.id AND dm.brand_id=b.id))""",
            brand_scope,
            excluded=brand_excluded,
            extra_clauses=["EXISTS (SELECT 1 FROM catalog_visible_product_brands visible_brand WHERE visible_brand.product_id=p.id AND visible_brand.brand_id=b.id)"],
        )
        categories = product_facet_rows(
            facet_batch,
            """SELECT DISTINCT c.id,c.name,c.parent_id,c.path,c.root_id,c.depth
               FROM products p JOIN category_coverage cc ON cc.product_id=p.id
               JOIN category_tree c ON c.id=cc.category_id""",
            root_scope,
            excluded={"category_id", "manufacturer_id", "quality_level_id", "frame_type"},
            extra_clauses=["c.depth=0"],
        )

        subcategories = []
        if category_root_id:
            sub_scope = {**model_scope, "category_id": category_root_id}
            subcategories = product_facet_rows(
                facet_batch,
                """SELECT DISTINCT c.id,c.name,c.parent_id,c.path,c.root_id,c.depth
                   FROM products p JOIN category_coverage cc ON cc.product_id=p.id
                   JOIN category_tree c ON c.id=cc.category_id""",
                sub_scope,
                excluded={"category_id", "manufacturer_id", "quality_level_id", "frame_type"},
                extra_clauses=["c.depth>0", "c.root_id=%s"],
                extra_params=[category_root_id],
            )

        models = product_facet_rows(
            facet_batch,
            """SELECT DISTINCT dm.id,dm.name,b.id AS brand_id,b.name AS brand_name,
                      COALESCE((SELECT jsonb_agg(a.alias ORDER BY a.alias)
                                FROM device_model_aliases a WHERE a.device_model_id=dm.id),'[]'::jsonb) AS aliases
               FROM products p JOIN product_device_models pdm ON pdm.product_id=p.id
               JOIN device_models dm ON dm.id=pdm.device_model_id AND dm.active=TRUE
               JOIN brands b ON b.id=dm.brand_id AND b.active=TRUE""",
            {**device_scope, "category_id": subcategory_id or category_root_id or None},
            excluded={"model_id", "model_ids", "manufacturer_id", "quality_level_id", "frame_type"},
            extra_clauses=["EXISTS (SELECT 1 FROM catalog_visible_product_brands visible_brand WHERE visible_brand.product_id=p.id AND visible_brand.brand_id=b.id)"],
        ) if brand_id else []
        manufacturers = product_facet_rows(
            facet_batch,
            f"""SELECT DISTINCT m.id,m.name
               FROM products p JOIN manufacturers m ON m.id=({PANEL_MANUFACTURER_ID_SQL}) AND m.active=TRUE""",
            category_scope,
            excluded={"manufacturer_id"},
        )
        quality_levels = product_facet_rows(
            facet_batch,
            f"""SELECT DISTINCT q.id,q.name
               FROM products p JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL}) AND q.active=TRUE""",
            manufacturer_scope,
            excluded={"quality_level_id"},
        )
        frame_types = product_facet_rows(
            facet_batch,
            f"SELECT DISTINCT {PANEL_EFFECTIVE_FRAME_SQL} AS value FROM products p",
            quality_scope,
            excluded={"frame_type"},
            extra_clauses=[f"({PANEL_EFFECTIVE_FRAME_SQL}) IN ('com_aro','sem_aro')"],
        )
        suppliers = product_facet_rows(
            facet_batch if facet_batch.shared_search_base else conn,
            """SELECT DISTINCT s.id::text AS id,s.name
               FROM products p JOIN product_suppliers ps ON ps.product_id=p.id
               JOIN suppliers s ON s.id=ps.supplier_id AND s.active=TRUE""",
            {**quality_scope, "supplier_id": supplier_id or None},
            excluded={"supplier_id"},
        )

        facet_batch.run()

    resultado_facets = {
        "categories": categories,
        "subcategories": subcategories,
        "brands": brands,
        "models": models,
        "manufacturers": manufacturers,
        "quality_levels": quality_levels,
        "frame_types": frame_types,
        "suppliers": suppliers,
    }
    agora_cache = system_time.monotonic()
    if len(_FACET_HTTP_CACHE) > 300:
        for chave_antiga in [k for k, v in _FACET_HTTP_CACHE.items() if agora_cache - v[0] > _FACET_HTTP_TTL]:
            _FACET_HTTP_CACHE.pop(chave_antiga, None)
    _FACET_HTTP_CACHE[cache_chave] = (agora_cache, resultado_facets)
    return resultado_facets


def _replace_product_relations(conn, product_id: UUID, related_products: list[dict[str, Any]]) -> None:
    selected: dict[UUID, str] = {}
    for relation in related_products:
        related_id = UUID(str(relation["product_id"]))
        if related_id == product_id:
            raise HTTPException(status_code=422, detail="Um produto não pode ser relacionado a si mesmo")
        selected[related_id] = relation["relation_type"]

    if selected:
        found = conn.execute("SELECT id FROM products WHERE id=ANY(%s)", (list(selected),)).fetchall()
        if len(found) != len(selected):
            raise HTTPException(status_code=422, detail="Um ou mais produtos relacionados não existem")

    conn.execute(
        "DELETE FROM product_relations WHERE product_id=%s OR related_product_id=%s",
        (product_id, product_id),
    )
    for related_id, relation_type in selected.items():
        left_id, right_id = sorted((product_id, related_id), key=lambda value: value.int)
        conn.execute(
            """INSERT INTO product_relations(product_id,related_product_id,relation_type)
               VALUES (%s,%s,%s) ON CONFLICT(product_id,related_product_id)
               DO UPDATE SET relation_type=EXCLUDED.relation_type""",
            (left_id, right_id, relation_type),
        )


def _category_family_id(conn, category_id: UUID | str) -> str | None:
    """Return the product family; children of the generic Peças root are distinct families."""
    rows = conn.execute(
        """WITH RECURSIVE ancestors AS (
               SELECT id,parent_id,name,ARRAY[id] AS visited,0 AS depth
               FROM product_categories WHERE id=%s AND active=TRUE
               UNION ALL
               SELECT parent.id,parent.parent_id,parent.name,child.visited || parent.id,child.depth+1
               FROM product_categories parent JOIN ancestors child ON parent.id=child.parent_id
               WHERE parent.active=TRUE AND NOT parent.id=ANY(child.visited)
           )
           SELECT id::text AS id,parent_id::text AS parent_id,name,depth
           FROM ancestors ORDER BY depth DESC""",
        (str(category_id),),
    ).fetchall()
    if not rows:
        return None
    root = rows[0]
    if normalize_model_alias(root["name"]) == "pecas":
        family = next((row for row in rows[1:] if row["parent_id"] == root["id"]), None)
        return str(family["id"] if family else root["id"])
    return str(root["id"])


def _validate_product_category_family(
    conn, primary_category_id: UUID | str, secondary_category_ids: list[UUID | str]
) -> None:
    primary_family = _category_family_id(conn, primary_category_id)
    if primary_family is None:
        raise HTTPException(status_code=422, detail="Selecione uma categoria ativa")
    for category_id in dict.fromkeys(str(value) for value in secondary_category_ids):
        if category_id == str(primary_category_id):
            continue
        family_id = _category_family_id(conn, category_id)
        if family_id is None:
            raise HTTPException(status_code=422, detail="Uma categoria secundária não existe ou está inativa")
        if family_id != primary_family:
            raise HTTPException(
                status_code=422,
                detail="Categorias secundárias precisam pertencer à mesma família do produto",
            )


def _replace_product_suppliers(
    conn,
    product_id: UUID,
    supplier_ids: list[UUID] | None,
    primary_supplier_id: UUID | None = None,
) -> None:
    if supplier_ids is None:
        return
    selected = list(dict.fromkeys(UUID(str(value)) for value in supplier_ids))
    if primary_supplier_id and primary_supplier_id not in selected:
        raise HTTPException(status_code=422, detail="O fornecedor principal precisa estar selecionado para este produto")
    if selected:
        found = conn.execute(
            "SELECT id FROM suppliers WHERE id=ANY(%s::uuid[]) AND active=TRUE",
            (selected,),
        ).fetchall()
        if len(found) != len(selected):
            raise HTTPException(status_code=422, detail="Um ou mais fornecedores não existem ou estão inativos")
    existing_details = {}
    if selected:
        existing_rows = conn.execute(
            """SELECT supplier_id,supplier_sku,purchase_cost
               FROM product_suppliers WHERE product_id=%s AND supplier_id=ANY(%s::uuid[])""",
            (product_id, selected),
        ).fetchall()
        existing_details = {UUID(str(row["supplier_id"])): row for row in existing_rows}
    conn.execute("DELETE FROM product_suppliers WHERE product_id=%s", (product_id,))
    for supplier_id in selected:
        detail = existing_details.get(supplier_id)
        conn.execute(
            """INSERT INTO product_suppliers(
                   product_id,supplier_id,is_primary,supplier_sku,purchase_cost)
               VALUES (%s,%s,%s,%s,%s)""",
            (
                product_id,
                supplier_id,
                supplier_id == primary_supplier_id,
                detail["supplier_sku"] if detail else None,
                detail["purchase_cost"] if detail else None,
            ),
        )


def _save_product_management_profile(
    conn,
    product_id: UUID,
    compatibility_notes: str | None = None,
    classification: dict[str, Any] | None = None,
) -> None:
    classification = classification or {}
    cleaned = None
    if compatibility_notes is not None:
        cleaned = "\n".join(line.rstrip() for line in compatibility_notes.splitlines()).strip() or None
    fields = {
        "category_id": "category",
        "brand_id": "brand",
        "manufacturer_id": "manufacturer",
        "quality_level_id": "quality",
        "frame_type": "frame_type",
    }
    supplied = {name: name in classification for name in fields}
    if compatibility_notes is None and not any(supplied.values()):
        return
    conn.execute(
        """INSERT INTO product_management_profiles(
               product_id,category_id,category_override,brand_id,brand_override,
               manufacturer_id,manufacturer_override,quality_level_id,quality_override,
               frame_type,frame_type_override,compatibility_notes,updated_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
           ON CONFLICT(product_id) DO UPDATE SET
             category_id=CASE WHEN %s THEN EXCLUDED.category_id ELSE product_management_profiles.category_id END,
             category_override=CASE WHEN %s THEN TRUE ELSE product_management_profiles.category_override END,
             brand_id=CASE WHEN %s THEN EXCLUDED.brand_id ELSE product_management_profiles.brand_id END,
             brand_override=CASE WHEN %s THEN TRUE ELSE product_management_profiles.brand_override END,
             manufacturer_id=CASE WHEN %s THEN EXCLUDED.manufacturer_id ELSE product_management_profiles.manufacturer_id END,
             manufacturer_override=CASE WHEN %s THEN TRUE ELSE product_management_profiles.manufacturer_override END,
             quality_level_id=CASE WHEN %s THEN EXCLUDED.quality_level_id ELSE product_management_profiles.quality_level_id END,
             quality_override=CASE WHEN %s THEN TRUE ELSE product_management_profiles.quality_override END,
             frame_type=CASE WHEN %s THEN EXCLUDED.frame_type ELSE product_management_profiles.frame_type END,
             frame_type_override=CASE WHEN %s THEN TRUE ELSE product_management_profiles.frame_type_override END,
             compatibility_notes=CASE WHEN %s THEN EXCLUDED.compatibility_notes ELSE product_management_profiles.compatibility_notes END,
             updated_at=now()""",
        (product_id,
         classification.get("category_id"), supplied["category_id"],
         classification.get("brand_id"), supplied["brand_id"],
         classification.get("manufacturer_id"), supplied["manufacturer_id"],
         classification.get("quality_level_id"), supplied["quality_level_id"],
         classification.get("frame_type"), supplied["frame_type"], cleaned,
         supplied["category_id"], supplied["category_id"],
         supplied["brand_id"], supplied["brand_id"],
         supplied["manufacturer_id"], supplied["manufacturer_id"],
         supplied["quality_level_id"], supplied["quality_level_id"],
         supplied["frame_type"], supplied["frame_type"], compatibility_notes is not None),
    )


def _replace_product_device_models(conn, product_id: UUID, model_ids: list[UUID]) -> None:
    selected = list(dict.fromkeys(UUID(str(value)) for value in model_ids))
    if selected:
        found = conn.execute(
            "SELECT id FROM device_models WHERE id=ANY(%s::uuid[]) AND active=TRUE",
            (selected,),
        ).fetchall()
        if len(found) != len(selected):
            raise HTTPException(status_code=422, detail="Um ou mais modelos compatíveis não existem ou estão inativos")
    conn.execute("DELETE FROM product_device_models WHERE product_id=%s", (product_id,))
    for model_id in selected:
        conn.execute(
            "INSERT INTO product_device_models(product_id,device_model_id) VALUES (%s,%s)",
            (product_id, model_id),
        )


def _product_unique_conflict(error: psycopg.errors.UniqueViolation) -> HTTPException:
    constraint = error.diag.constraint_name if error.diag else None
    messages = {
        "products_barcode_unique_idx": "Este código de barras já está vinculado a outro produto",
        "products_sku_key": "Este SKU já está cadastrado",
        "products_product_code_unique_idx": "Não foi possível gerar um código interno único; tente novamente",
    }
    return HTTPException(status_code=409, detail=messages.get(constraint, "Já existe um produto com um desses códigos"))


@app.get("/api/product-relation-options")
def product_relation_options(
    search: str = Query(min_length=2, max_length=160),
    exclude_id: str | None = None,
    limit: int = Query(default=20, ge=1, le=50),
):
    if operational_catalog.configured():
        try:
            return operational_catalog.relation_options(search, exclude_id, limit)
        except (ValueError, psycopg.Error) as exc:
            raise HTTPException(status_code=400, detail="Não foi possível pesquisar as relações do catálogo") from exc
    term = f"%{search.strip()}%"
    with db() as conn:
        return conn.execute(
            """SELECT p.id,p.product_code,p.barcode,p.sku,p.name,c.name AS category_name
               FROM products p LEFT JOIN product_categories c ON c.id=p.category_id
               WHERE p.active=TRUE AND (%s::uuid IS NULL OR p.id<>%s::uuid)
                 AND (p.name ILIKE %s OR p.product_code ILIKE %s OR COALESCE(p.barcode,'') ILIKE %s
                      OR COALESCE(p.sku,'') ILIKE %s OR COALESCE(p.description,'') ILIKE %s)
               ORDER BY p.name,p.product_code LIMIT %s""",
            (exclude_id, exclude_id, term, term, term, term, term, limit),
        ).fetchall()


@app.post("/api/products/merge-preview")
def preview_product_merge(payload: ProductMergePreviewIn, request: Request):
    """Admin-only, read-only identity and dependency review; it never consolidates rows."""
    if request.state.panel_user.get("login_mode") != "admin":
        raise HTTPException(status_code=403, detail="Somente a administração pode revisar uma proposta de mesclagem")
    if operational_catalog.configured():
        raise HTTPException(
            status_code=409,
            detail="A prévia de mesclagem ainda não foi habilitada para o schema do catálogo operacional.",
        )
    target_id = payload.target_product_id
    source_ids = list(dict.fromkeys(payload.source_product_ids))
    if target_id in source_ids:
        raise HTTPException(status_code=422, detail="O produto principal não pode também ser produto de origem")

    requested_ids = [target_id, *source_ids]
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        rows = conn.execute(
            f"""SELECT p.id::text AS id,p.product_code,p.name,p.sku,p.barcode,p.manufacturer_code,
                       COALESCE(p.metadata->>'battery_model_code','') AS battery_model_code,
                       p.active,p.stock_quantity::text AS stock_quantity,p.cost::text AS cost,p.price::text AS price,
                       p.availability_label,p.unit,p.category_id::text AS stored_category_id,
                       ({PANEL_CATEGORY_ID_SQL})::text AS effective_category_id,
                       ({PANEL_BRAND_ID_SQL})::text AS effective_brand_id,
                       ({PANEL_MANUFACTURER_ID_SQL})::text AS effective_manufacturer_id,
                       ({PANEL_QUALITY_ID_SQL})::text AS effective_quality_level_id,
                       ({PANEL_EFFECTIVE_FRAME_SQL}) AS effective_frame_type,
                       COALESCE(p.metadata->>'frame_color','') AS frame_color,
                       COALESCE(p.metadata->>'frame_edge','') AS frame_edge,
                       c.name AS category_name,b.name AS device_brand_name,
                       m.name AS manufacturer_name,q.name AS quality_name,
                       COALESCE((SELECT json_agg(json_build_object(
                           'id',dm.id::text,'name',dm.name,'brand_id',dm.brand_id::text,'brand_name',db.name,
                           'aliases',COALESCE((SELECT json_agg(dma.alias ORDER BY dma.alias)
                                                FROM device_model_aliases dma WHERE dma.device_model_id=dm.id),'[]'::json))
                           ORDER BY db.name,dm.name)
                           FROM product_device_models pdm
                           JOIN device_models dm ON dm.id=pdm.device_model_id
                           LEFT JOIN brands db ON db.id=dm.brand_id
                           WHERE pdm.product_id=p.id),'[]'::json) AS device_models,
                       (SELECT ps.source_name FROM product_sources ps WHERE ps.product_id=p.id
                        ORDER BY ps.source_name LIMIT 1) AS source_name,
                       COALESCE((SELECT json_agg(json_build_object(
                           'id',s.id::text,'name',s.name,'is_primary',ps.is_primary,
                           'supplier_sku',ps.supplier_sku,'purchase_cost',ps.purchase_cost::text)
                           ORDER BY ps.is_primary DESC,lower(s.name))
                           FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                           WHERE ps.product_id=p.id),'[]'::json) AS suppliers
                FROM products p
                LEFT JOIN product_categories c ON c.id=({PANEL_CATEGORY_ID_SQL})
                LEFT JOIN brands b ON b.id=({PANEL_BRAND_ID_SQL})
                LEFT JOIN manufacturers m ON m.id=({PANEL_MANUFACTURER_ID_SQL})
                LEFT JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL})
                WHERE p.id=ANY(%s::uuid[])""",
            (requested_ids,),
        ).fetchall()
        products_by_id = {str(row["id"]): dict(row) for row in rows}
        missing_ids = [str(product_id) for product_id in requested_ids if str(product_id) not in products_by_id]
        if missing_ids:
            raise HTTPException(status_code=404, detail="Um ou mais produtos não foram encontrados")

        products = [products_by_id[str(product_id)] for product_id in requested_ids]
        blockers = []
        if any(not product["active"] for product in products):
            blockers.append("Todos os produtos precisam estar ativos para entrar nesta proposta.")
        if any(product.get("source_name") for product in products):
            blockers.append("Há produto controlado por fonte sincronizada; a consolidação precisa ser feita na fonte oficial.")

        category_ids = {product.get("effective_category_id") for product in products}
        if len(category_ids) == 1 and None not in category_ids:
            category_families = {
                _category_family_id(conn, next(iter(category_ids)))
            }
            if None in category_families:
                blockers.append("A categoria precisa estar ativa e pertencer a uma família válida.")
        else:
            blockers.append("Categoria da peça: os produtos precisam pertencer à mesma categoria exata.")

        rule_result = evaluate_merge_candidates(products)
        blockers.extend(rule_result["blockers"])

        reference_rows = conn.execute(
            """SELECT child_ns.nspname AS table_schema,child.relname AS table_name,
                      fk.conname AS constraint_name,child_col.attname AS column_name,
                      array_length(fk.conkey,1) AS child_column_count,
                      array_length(fk.confkey,1) AS parent_column_count
               FROM pg_constraint fk
               JOIN pg_class child ON child.oid=fk.conrelid
               JOIN pg_namespace child_ns ON child_ns.oid=child.relnamespace
               JOIN LATERAL unnest(fk.conkey) WITH ORDINALITY AS child_key(attnum,key_ord) ON TRUE
               JOIN LATERAL unnest(fk.confkey) WITH ORDINALITY AS parent_key(attnum,key_ord)
                    ON parent_key.key_ord=child_key.key_ord
               JOIN pg_attribute child_col
                    ON child_col.attrelid=child.oid AND child_col.attnum=child_key.attnum
               JOIN pg_attribute parent_col
                    ON parent_col.attrelid=fk.confrelid AND parent_col.attnum=parent_key.attnum
               WHERE fk.contype='f' AND fk.confrelid='public.products'::regclass
                 AND parent_col.attname='id'
               ORDER BY child_ns.nspname,child.relname,fk.conname,child_key.key_ord"""
        ).fetchall()
        references = []
        unresolved_composite_references = []
        seen_composite_constraints = set()
        for reference in reference_rows:
            reference_count = conn.execute(
                psycopg_sql.SQL("SELECT count(*)::int AS n FROM {}.{} WHERE {}=ANY(%s::uuid[])").format(
                    psycopg_sql.Identifier(reference["table_schema"]),
                    psycopg_sql.Identifier(reference["table_name"]),
                    psycopg_sql.Identifier(reference["column_name"]),
                ),
                (source_ids,),
            ).fetchone()["n"]
            if reference["child_column_count"] != 1 or reference["parent_column_count"] != 1:
                constraint_key = (
                    reference["table_schema"],
                    reference["table_name"],
                    reference["constraint_name"],
                )
                if reference_count and constraint_key not in seen_composite_constraints:
                    seen_composite_constraints.add(constraint_key)
                    item = {
                        "table": f"{reference['table_schema']}.{reference['table_name']}",
                        "constraint": reference["constraint_name"],
                        "column": reference["column_name"],
                        "source_reference_count": reference_count,
                    }
                    unresolved_composite_references.append(item)
                    blockers.append(
                        f"Referência composta: {item['table']} ({item['constraint']}) tem {reference_count} vínculo(s) de origem; mapeie a dependência antes de consolidar."
                    )
                continue
            if reference_count:
                item = {
                    "table": f"{reference['table_schema']}.{reference['table_name']}",
                    "column": reference["column_name"],
                    "constraint": reference["constraint_name"],
                    "source_reference_count": reference_count,
                }
                references.append(item)
                blockers.append(
                    f"Histórico/referências: {item['table']} possui {reference_count} vínculo(s) de origem e exige migração auditada."
                )

    record_parity_passed = not blockers
    identity_checks_passed = record_parity_passed and not rule_result["compatibility_review_required"]
    physical_stocks = {
        str(product["id"]): product.get("stock_quantity")
        for product in products
    }
    blockers.append("Estoque: faça contagem física e conciliação antes de qualquer consolidação; saldos não serão somados automaticamente.")
    return {
        "preview_only": True,
        "merge_allowed": False,
        "identity_checks_passed": identity_checks_passed,
        "identity_checks_scope": "Paridade cadastral somente; esta prévia nunca confirma compatibilidade técnica externa.",
        "compatibility_review_required": rule_result["compatibility_review_required"],
        "compatibility_source_verified": False,
        "shared_identity_fields": rule_result["shared_identity_fields"],
        "target_product_id": str(target_id),
        "source_product_ids": [str(product_id) for product_id in source_ids],
        "products": products,
        "family_keys": rule_result["family_keys"],
        "references": references,
        "unresolved_composite_references": unresolved_composite_references,
        "physical_stocks_for_reconciliation": physical_stocks,
        "blockers": blockers,
        "message": "Prévia somente leitura. Nenhum produto, compatibilidade, status ou saldo foi alterado.",
    }


def _require_panel_supplier_catalog() -> None:
    if operational_catalog.configured():
        raise HTTPException(
            status_code=409,
            detail="Fornecedores e vínculos gerenciais estão habilitados somente no catálogo próprio do painel.",
        )


@app.get("/api/suppliers")
def list_suppliers(
    request: Request,
    search: str = Query(default="", max_length=180),
    include_inactive: bool = False,
):
    _require_panel_supplier_catalog()
    term = f"%{search.strip()}%"
    with db() as conn:
        rows = conn.execute(
            """SELECT s.id::text AS id,s.name,s.contact_name,s.contato,s.phone,s.email,s.address,s.notes,
                      s.active,s.created_at,s.updated_at,count(ps.product_id)::int AS product_count
               FROM suppliers s LEFT JOIN product_suppliers ps ON ps.supplier_id=s.id
               WHERE (%s OR s.active=TRUE)
                 AND (%s='' OR concat_ws(' ',s.name,s.contact_name,s.phone,s.email,s.address) ILIKE %s)
               GROUP BY s.id ORDER BY s.active DESC,lower(s.name)""",
            (include_inactive, search.strip(), term),
        ).fetchall()
    seller_shopping_only = request.state.panel_user.get("login_mode") != "admin" and not any(
        _panel_has(request, permission) for permission in ("inventory:suppliers.manage", "inventory:products.manage")
    )
    if seller_shopping_only:
        return [{key: row[key] for key in ("id", "name", "active", "product_count")} for row in rows]
    return rows


@app.get("/api/suppliers/coverage")
def supplier_coverage():
    """Small login-time reminder: only editable panel products are evaluated."""
    _require_panel_supplier_catalog()
    with db() as conn:
        row = conn.execute(
            """SELECT
                    (SELECT count(*)::int FROM suppliers WHERE active=TRUE) AS active_supplier_count,
                    count(*) FILTER (
                        WHERE p.active=TRUE
                          AND NOT EXISTS (SELECT 1 FROM product_sources source WHERE source.product_id=p.id)
                          AND NOT EXISTS (SELECT 1 FROM product_suppliers ps WHERE ps.product_id=p.id)
                    )::int AS products_without_supplier
               FROM products p"""
        ).fetchone()
    return dict(row)


@app.post("/api/suppliers", status_code=201)
def create_supplier(payload: SupplierIn):
    _require_panel_supplier_catalog()
    name = " ".join(payload.name.split())
    contato = payload.contato if payload.contato is not None else payload.contact_name
    with db() as conn:
        try:
            row = conn.execute(
                """INSERT INTO suppliers(name,contact_name,contato,phone,email,address,notes,active)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   RETURNING id::text AS id,name,contact_name,contato,phone,email,address,notes,active,created_at,updated_at""",
                (name,contato,contato,payload.phone,payload.email,payload.address,payload.notes,payload.active),
            ).fetchone()
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Já existe um fornecedor com este nome") from exc
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('created','supplier',%s,%s::jsonb)",
            (row["id"], json.dumps({"name": row["name"]})),
        )
        conn.commit()
    return row


@app.put("/api/suppliers/{supplier_id}")
def update_supplier(supplier_id: UUID, payload: SupplierIn):
    _require_panel_supplier_catalog()
    name = " ".join(payload.name.split())
    contato = payload.contato if payload.contato is not None else payload.contact_name
    with db() as conn:
        try:
            row = conn.execute(
                """UPDATE suppliers SET name=%s,contact_name=%s,contato=%s,phone=%s,email=%s,address=%s,notes=%s,
                          active=%s,updated_at=now() WHERE id=%s
                   RETURNING id::text AS id,name,contact_name,contato,phone,email,address,notes,active,created_at,updated_at""",
                (name,contato,contato,payload.phone,payload.email,payload.address,payload.notes,payload.active,supplier_id),
            ).fetchone()
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Já existe um fornecedor com este nome") from exc
        if not row:
            raise HTTPException(status_code=404, detail="Fornecedor não encontrado")
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('updated','supplier',%s,%s::jsonb)",
            (supplier_id, json.dumps({"name": row["name"], "active": row["active"]})),
        )
        conn.commit()
    return row


@app.patch("/api/products/{product_id}/associations")
def update_product_associations(product_id: UUID, payload: ProductAssociationsIn, request: Request):
    """Save panel-only compatibility/vendor metadata, including for Sheets-backed products."""
    _require_panel_supplier_catalog()
    with db() as conn:
        _minimum_rule_lock(conn)
        product = conn.execute(
            "SELECT id,product_code,name FROM products WHERE id=%s FOR UPDATE",
            (product_id,),
        ).fetchone()
        if not product:
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        classification = {
            field: getattr(payload, field)
            for field in ("category_id", "brand_id", "manufacturer_id", "quality_level_id", "frame_type")
            if field in payload.model_fields_set
        }
        references = (
            ("category_id", "product_categories", "Categoria/subcategoria"),
            ("brand_id", "brands", "Fabricante do aparelho"),
            ("manufacturer_id", "manufacturers", "Marca/fabricante da peça"),
            ("quality_level_id", "quality_levels", "Qualidade/marca"),
        )
        if "category_id" in classification and classification["category_id"] is None:
            raise HTTPException(status_code=422, detail="Selecione uma categoria ou subcategoria")
        for field, table, label in references:
            value = classification.get(field)
            if value is not None:
                found = conn.execute(f"SELECT id FROM {table} WHERE id=%s AND active=TRUE", (value,)).fetchone()
                if not found:
                    raise HTTPException(status_code=422, detail=f"{label} não encontrada ou inativa")
        if "category_id" in classification:
            linked_categories = conn.execute(
                "SELECT category_id::text AS category_id FROM product_category_links WHERE product_id=%s",
                (product_id,),
            ).fetchall()
            _validate_product_category_family(
                conn, classification["category_id"],
                [row["category_id"] for row in linked_categories],
            )
        rule_fields = {"category_id", "brand_id", "manufacturer_id", "quality_level_id", "supplier_ids", "device_model_ids"}
        rule_inputs_supplied = bool(rule_fields & payload.model_fields_set)
        rule_signature_before = _minimum_rule_match_signature(conn, product_id) if rule_inputs_supplied else None
        if "frame_color" in payload.model_fields_set:
            target_category_id = classification.get("category_id")
            if target_category_id is None:
                target_category_id = conn.execute(
                    f"SELECT ({PANEL_CATEGORY_ID_SQL}) AS category_id FROM products p WHERE p.id=%s",
                    (product_id,),
                ).fetchone()["category_id"]
            category_row = conn.execute(
                "SELECT name FROM product_categories WHERE id=%s", (target_category_id,)
            ).fetchone() if target_category_id else None
            frame_color = " ".join((payload.frame_color or "").split()) or None
            if frame_color and not is_screen_category_name(category_row["name"] if category_row else None):
                raise HTTPException(status_code=422, detail="A cor do aro só se aplica a produtos da categoria de telas")
            frame_type = classification.get("frame_type")
            if "frame_type" not in classification:
                frame_type = conn.execute(
                    f"SELECT ({PANEL_EFFECTIVE_FRAME_SQL}) AS frame_type FROM products p WHERE p.id=%s",
                    (product_id,),
                ).fetchone()["frame_type"]
            if frame_color and frame_type != "com_aro":
                raise HTTPException(status_code=422, detail="Informe a variação Com aro antes de cadastrar a cor do aro")
            conn.execute(
                """UPDATE products SET metadata=COALESCE(metadata,'{}'::jsonb)
                       || jsonb_build_object('frame_color',%s),updated_at=now() WHERE id=%s""",
                (frame_color, product_id),
            )
        if "device_model_ids" in payload.model_fields_set:
            _replace_product_device_models(conn, product_id, payload.device_model_ids)
        if "supplier_ids" in payload.model_fields_set:
            _replace_product_suppliers(conn, product_id, payload.supplier_ids, payload.primary_supplier_id)
        if "default_warranty_days" in payload.model_fields_set:
            conn.execute(
                """UPDATE products SET metadata=COALESCE(metadata,'{}'::jsonb)
                       || jsonb_build_object('default_warranty_days',%s),updated_at=now() WHERE id=%s""",
                (payload.default_warranty_days, product_id),
            )
        _save_product_management_profile(conn, product_id, payload.compatibility_notes, classification)
        if rule_inputs_supplied and rule_signature_before != _minimum_rule_match_signature(conn, product_id):
            _refresh_automatic_product_minimum(conn, product_id)
        audit_payload = {
            "source_commercial_fields_unchanged": True,
            "frame_color_managed_by_panel": "frame_color" in payload.model_fields_set,
        }
        if "device_model_ids" in payload.model_fields_set:
            audit_payload["compatible_model_count"] = len(set(payload.device_model_ids))
        if "supplier_ids" in payload.model_fields_set:
            audit_payload["supplier_count"] = len(set(payload.supplier_ids))
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('product_associations_updated','product',%s,%s::jsonb)""",
            (product_id, json.dumps(audit_payload)),
        )
        conn.commit()
    return get_product(str(product_id), request)


@app.get("/api/products")
def products(
    request: Request,
    search: str = Query(default="", max_length=200),
    category_id: str = "",
    manufacturer_id: str = "",
    brand_id: str = "",
    supplier_id: str = "",
    model_id: str = "",
    model_ids: list[str] = Query(default=[]),
    quality_level_id: str = "",
    frame_type: str = "",
    catalog_category_ids: list[UUID] = Query(default=[]),
    catalog_category_selection_enabled: bool = False,
    visible_in_panel_only: bool = False,
    active: bool | None = True,
    include_inactive: bool = False,
    exclude_unavailable: bool = False,
    limit: int = Query(default=100, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
    model_family_results: bool = False,
    template_lookup: bool = False,
):
    if template_lookup and not _panel_can_manage_products(request):
        raise HTTPException(status_code=403, detail="A seleção de modelo exige permissão para cadastrar produtos")
    if operational_catalog.configured():
        if template_lookup:
            for identifier in (category_id, brand_id):
                if identifier and not re.fullmatch(r"[1-9]\d*", identifier):
                    raise HTTPException(status_code=422, detail="Filtro de modelo inválido")
            result = operational_catalog.list_products({"search":search, "brand_id":brand_id, "category_id":category_id, "active":True}, limit, offset)
            return {**result, "items":[{k:item[k] for k in ("id","product_code","name")} for item in result["items"]]}
        raise HTTPException(status_code=409, detail="O catálogo operacional ainda não suporta o filtro global de exibição")
    restricted_seller = not _panel_can_manage_products(request)
    if restricted_seller:
        active = True
    elif include_inactive:
        active = None
    if operational_catalog.configured() and supplier_id:
        raise HTTPException(status_code=409, detail="A busca por marca/fornecedor exige o catálogo do painel, que mantém os vínculos comerciais dos produtos.")
    cache_chave_produtos = json.dumps({
        "search": search, "category_id": category_id, "manufacturer_id": manufacturer_id,
        "brand_id": brand_id, "supplier_id": supplier_id, "model_id": model_id,
        "model_ids": model_ids, "quality_level_id": quality_level_id, "frame_type": frame_type,
        "catalog_category_ids": [str(v) for v in catalog_category_ids],
        "catalog_category_selection_enabled": catalog_category_selection_enabled,
        "visible_in_panel_only": visible_in_panel_only,
        "active": active, "exclude_unavailable": exclude_unavailable,
        "include_inactive": include_inactive,
        "limit": limit, "offset": offset,
        "restricted": restricted_seller, "model_family_results": model_family_results,
        "stock": _panel_can_manage_stock(request),
        "orders": _panel_has(request, "orders:create"),
    }, sort_keys=True, default=str)
    agora_produtos = system_time.monotonic()
    em_cache_produtos = _PRODUCTS_HTTP_CACHE.get(cache_chave_produtos)
    if em_cache_produtos and agora_produtos - em_cache_produtos[0] < _PRODUCTS_HTTP_TTL:
        return em_cache_produtos[1]
    if operational_catalog.configured():
        try:
            # The filtering UI passes a selected root or leaf ID through category_id.
            result = operational_catalog.list_products({
                "search": search, "category_id": category_id,
                "manufacturer_id": manufacturer_id, "brand_id": brand_id,
                "supplier_id": supplier_id,
                "model_id": model_id, "model_ids": model_ids, "quality_level_id": quality_level_id,
                "frame_type": frame_type, "active": active, "exclude_unavailable": exclude_unavailable,
            }, limit, offset)
            for item in result.get("items", []):
                if "battery_model_code" not in item:
                    metadata = item.get("metadata") or {}
                    if isinstance(metadata, str):
                        try:
                            metadata = json.loads(metadata)
                        except (TypeError, ValueError):
                            metadata = {}
                    item["battery_model_code"] = (metadata.get("battery_model_code") or "") if isinstance(metadata, dict) else ""
            if restricted_seller:
                result["items"] = [_seller_product_summary(item, include_stock=_panel_can_manage_stock(request)) for item in result.get("items", [])]
            return redact_cost(result, request)
        except psycopg.Error as exc:
            logger.warning("Produtos do catálogo operacional indisponíveis; usando catálogo do painel: %s", exc.__class__.__name__)
    filters = [VISIBLE_PRODUCT]
    params: list[Any] = []
    if exclude_unavailable:
        filters.append("translate(lower(coalesce(p.availability_label::text,'')), 'áàâãéêíóôõúç', 'aaaaeeiooouc') !~ '(indisponivel|nao disponivel|unavailable)'")
    rank_sql, rank_params = "0", []
    if model_family_results and not (model_id or model_ids):
        family_search, family_model, variants = _management_model_family(search)
        if family_model:
            rank_sql, rank_params = _management_model_rank(family_model, variants, search)
            if variants:
                # An explicit variant constrains results instead of only ordering them.
                filters.append(f"({rank_sql}) < 2")
                params.extend(rank_params)
            search = family_search
    if visible_in_panel_only:
        filters.append("p.metadata->>'visible_in_panel' IS DISTINCT FROM 'false'")
    if search.strip():
        clause, search_params = _product_search_clause(search)
        filters.append(clause)
        params.extend(search_params)
    category_already_scoped = catalog_category_selection_enabled and str(category_id) in {
        str(value) for value in catalog_category_ids
    }
    if category_id and not category_already_scoped:
        filters.append(f"""EXISTS (
            WITH RECURSIVE category_tree AS (
                SELECT id FROM product_categories WHERE id=%s
                UNION ALL
                SELECT child.id FROM product_categories child
                JOIN category_tree parent ON child.parent_id=parent.id
            ) SELECT 1 FROM category_tree t WHERE t.id=({PANEL_CATEGORY_ID_SQL})
              OR EXISTS (SELECT 1 FROM product_category_links pcl
                         WHERE pcl.product_id=p.id AND pcl.category_id=t.id)
        )""")
        params.append(category_id)
    if brand_id:
        filters.append(f"""(({PANEL_BRAND_ID_SQL})=%s OR EXISTS (
            SELECT 1 FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
            WHERE pdm.product_id=p.id AND dm.brand_id=%s))""")
        params.extend([brand_id, brand_id])
        filters.append("EXISTS (SELECT 1 FROM catalog_visible_product_brands visible_brand WHERE visible_brand.product_id=p.id AND visible_brand.brand_id=%s)")
        params.append(brand_id)
    if supplier_id:
        filters.append("EXISTS (SELECT 1 FROM product_suppliers ps WHERE ps.product_id=p.id AND ps.supplier_id=%s)")
        params.append(supplier_id)
    selected_model_ids = model_ids or ([model_id] if model_id else [])
    if selected_model_ids:
        filters.append("EXISTS (SELECT 1 FROM product_device_models pdm WHERE pdm.product_id=p.id AND pdm.device_model_id=ANY(%s::uuid[]))")
        params.append(selected_model_ids)
    if manufacturer_id:
        filters.append(f"({PANEL_MANUFACTURER_ID_SQL}) = %s")
        params.append(manufacturer_id)
    if quality_level_id:
        filters.append(f"({PANEL_QUALITY_ID_SQL}) = %s")
        params.append(quality_level_id)
    if frame_type:
        filters.append(f"({PANEL_EFFECTIVE_FRAME_SQL}) = %s")
        params.append(frame_type)
    if active is not None:
        filters.append("p.active = %s")
        params.append(active)
    if catalog_category_selection_enabled:
        if catalog_category_ids:
            filters.append(f"""EXISTS (
                WITH RECURSIVE category_scope AS (
                    SELECT unnest(%s::uuid[]) AS id
                    UNION
                    SELECT child.id FROM product_categories child
                    JOIN category_scope parent ON child.parent_id=parent.id
                ) SELECT 1 FROM category_scope scope
                WHERE scope.id=({PANEL_CATEGORY_ID_SQL}) OR EXISTS (
                    SELECT 1 FROM product_category_links pcl
                    WHERE pcl.product_id=p.id AND pcl.category_id=scope.id
                )
            )""")
            params.append([str(value) for value in catalog_category_ids])
        else:
            filters.append("FALSE")
    where = " WHERE " + " AND ".join(filters) if filters else ""
    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        result_rows = conn.execute(
            f"""{PRODUCT_FACET_CTES}, matching_products AS MATERIALIZED (
                SELECT p.id,p.name,{rank_sql} AS model_rank FROM products p{where}
            ), matching_page AS MATERIALIZED (
                SELECT id,model_rank FROM matching_products ORDER BY model_rank,name,id LIMIT %s OFFSET %s
            )
            SELECT totals.__matching_total,selected_page.model_rank AS __model_rank, p.*, p.classe AS classe, COALESCE(p.metadata->'search_tags','[]'::jsonb) AS search_tags,
                       COALESCE(p.metadata->>'battery_model_code','') AS battery_model_code,
                       catalog.product_compatibilidades_expandidas(p.id) AS compatibilidades,
                       ({PANEL_CATEGORY_ID_SQL})::text AS effective_category_id,
                       ({PANEL_BRAND_ID_SQL})::text AS effective_brand_id,
                       ({PANEL_MANUFACTURER_ID_SQL})::text AS effective_manufacturer_id,
                       ({PANEL_QUALITY_ID_SQL})::text AS effective_quality_level_id,
                       ({PANEL_EFFECTIVE_FRAME_SQL}) AS resolved_frame_type,
                       c.name AS category_name, cp.name AS parent_category_name,
                       b.name AS brand_name,
                      m.name AS manufacturer_name, q.name AS quality_name,
                      COALESCE((SELECT json_agg(json_build_object('id',dm.id,'name',dm.name,'brand_id',dm.brand_id,'brand_name',db.name,
                          'aliases',COALESCE((SELECT json_agg(dma.alias ORDER BY dma.alias) FROM device_model_aliases dma WHERE dma.device_model_id=dm.id),'[]'::json)) ORDER BY db.name,dm.name)
                                FROM product_device_models pdm JOIN device_models dm ON dm.id=pdm.device_model_id
                                JOIN brands db ON db.id=dm.brand_id WHERE pdm.product_id=p.id),'[]'::json) AS device_models,
                      COALESCE((SELECT json_agg(pcl.category_id)
                                FROM product_category_links pcl WHERE pcl.product_id=p.id),'[]'::json) AS secondary_category_ids,
                      COALESCE((SELECT json_agg(json_build_object(
                          'id',related.id,'product_code',related.product_code,'name',related.name,
                          'relation_type',pr.relation_type) ORDER BY related.name)
                          FROM product_relations pr
                          JOIN products related ON related.id=CASE WHEN pr.product_id=p.id
                              THEN pr.related_product_id ELSE pr.product_id END
                          WHERE (pr.product_id=p.id OR pr.related_product_id=p.id)
                            AND EXISTS (SELECT 1 FROM catalog_visible_products related_visible WHERE related_visible.product_id=related.id)),'[]'::json) AS related_products
                      ,(SELECT ps.source_name FROM product_sources ps WHERE ps.product_id=p.id ORDER BY ps.source_name LIMIT 1) AS source_name
                      ,COALESCE((SELECT json_agg(json_build_object('id',s.id::text,'name',s.name,
                          'is_primary',ps.is_primary,'supplier_sku',ps.supplier_sku,
                          'purchase_cost',ps.purchase_cost::text) ORDER BY ps.is_primary DESC,lower(s.name))
                          FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                          WHERE ps.product_id=p.id),'[]'::json) AS suppliers
                      ,COALESCE((SELECT profile.compatibility_notes FROM product_management_profiles profile
                          WHERE profile.product_id=p.id),'') AS compatibility_notes
               FROM (SELECT count(*) AS __matching_total FROM matching_products) totals
               LEFT JOIN matching_page selected_page ON TRUE
               LEFT JOIN products p ON p.id=selected_page.id
               LEFT JOIN product_categories c ON c.id=({PANEL_CATEGORY_ID_SQL})
               LEFT JOIN product_categories cp ON cp.id=c.parent_id
               LEFT JOIN brands b ON b.id=({PANEL_BRAND_ID_SQL})
               LEFT JOIN manufacturers m ON m.id=({PANEL_MANUFACTURER_ID_SQL})
               LEFT JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL})
               ORDER BY selected_page.model_rank,p.name,p.id""",
            [*rank_params, *params, limit, offset],
        ).fetchall()
        total = result_rows[0]["__matching_total"] if result_rows else 0
        items = []
        for row in result_rows:
            row.pop("__matching_total", None)
            rank = row.pop("__model_rank", None)
            if rank_params:
                row["model_match"] = ("exact", "extended", "family")[rank] if rank is not None else None
            if row.get("id") is not None:
                items.append(row)
        if _panel_database_authoritative(conn):
            for item in items:
                item["historical_source_name"] = item.get("source_name")
                item["source_name"] = None
        can_read_stock = _panel_can_manage_stock(request) or _panel_has(request, "orders:create")
        if can_read_stock:
            stock = _order_stock_availability(conn, [str(item["id"]) for item in items])
            for item in items:
                balance = stock.get(str(item["id"]))
                if balance is not None:
                    item["stock_reserved_for_orders"] = balance["stock_reserved_for_orders"]
        if restricted_seller:
            items = [_seller_product_summary(item, include_stock=can_read_stock) for item in items]
        resultado_produtos = redact_cost({"items": items, "total": total, "limit": limit, "offset": offset}, request)
        agora_produtos = system_time.monotonic()
        if len(_PRODUCTS_HTTP_CACHE) > 400:
            for chave_antiga in [k for k, v in _PRODUCTS_HTTP_CACHE.items() if agora_produtos - v[0] > _PRODUCTS_HTTP_TTL]:
                _PRODUCTS_HTTP_CACHE.pop(chave_antiga, None)
        _PRODUCTS_HTTP_CACHE[cache_chave_produtos] = (agora_produtos, resultado_produtos)
        return resultado_produtos


def _seller_product_summary(product: dict[str, Any], *, include_stock: bool = False) -> dict[str, Any]:
    product = dict(product)
    suppliers = product.get("suppliers") or []
    wefix = next((item for item in suppliers if str(item.get("name") or "").strip().casefold() == "wefix" and str(item.get("supplier_sku") or "").strip()), None)
    if wefix:
        product["wefix_supplier_code"] = str(wefix["supplier_sku"]).strip()
    primary_supplier = next((item for item in suppliers if item.get("is_primary")), None) or (suppliers[0] if suppliers else None)
    if primary_supplier:
        # In sales, the supplier name is the customer-facing brand for the part.
        product["supplier_brand_id"] = str(primary_supplier.get("id") or "")
        product["supplier_brand_name"] = primary_supplier.get("name") or ""
    private_fields = {
        "cost", "metadata",
        "suppliers", "supplier_id", "supplier_name_snapshot", "purchase_cost",
        "compatibility_notes", "management_profile", "related_products",
        "minimum_stock_effective", "stock_is_counted", "expected_stock", "minimum_stock",
    }
    if not include_stock:
        private_fields.update({
            "stock_quantity", "stock_counted_at", "stock_reserved_for_orders",
            "stock_open_orders_quantity", "stock_available_for_sale",
        })
    return {key: value for key, value in product.items() if key not in private_fields}


def _reject_duplicate_product(conn, product_id):
    """Compare catalog identity in the creation transaction, including linked models."""
    query = rf"""
        WITH candidates AS (
            SELECT p.id, lower(regexp_replace(trim(p.name), '[[:space:]]+', ' ', 'g')) AS name,
               ({PANEL_CATEGORY_ID_SQL}) AS category, ({PANEL_BRAND_ID_SQL}) AS brand,
               ({PANEL_MANUFACTURER_ID_SQL}) AS manufacturer, ({PANEL_QUALITY_ID_SQL}) AS quality,
               lower(trim(coalesce(p.classe,''))) AS version,
               lower(trim(coalesce(p.supplier_code,''))) AS supplier_code,
               lower(trim(coalesce(p.manufacturer_code,''))) AS mpn,
               lower(trim(coalesce(p.metadata->>'battery_model_code',''))) AS battery,
               {PANEL_EFFECTIVE_FRAME_SQL} AS frame,
               lower(trim(coalesce(p.metadata->>'frame_edge',''))) AS edge,
               lower(trim(coalesce(p.metadata->>'frame_color',''))) AS frame_color,
               lower(trim({PANEL_PRODUCT_COLOR_SQL})) AS color,
               ARRAY(SELECT device_model_id FROM product_device_models WHERE product_id=p.id ORDER BY device_model_id) AS models,
               ARRAY(SELECT supplier_id FROM product_suppliers WHERE product_id=p.id ORDER BY supplier_id) AS suppliers
            FROM products p
            WHERE lower(regexp_replace(trim(p.name), '[[:space:]]+', ' ', 'g')) =
                  (SELECT lower(regexp_replace(trim(name), '[[:space:]]+', ' ', 'g')) FROM products WHERE id=%s)
        )
        SELECT 1 FROM candidates a JOIN candidates b
          ON (to_jsonb(a) - 'id') = (to_jsonb(b) - 'id') AND a.id <> b.id
        WHERE a.id=%s LIMIT 1
    """
    if conn.execute(query, (product_id, product_id)).fetchone():
        raise HTTPException(status_code=409, detail="Não é permitida a duplicação de produtos.")


def _clone_catalog_identity(conn, product_id):
    return conn.execute(
        f"""SELECT p.name,p.manufacturer_code,{PANEL_PRODUCT_COLOR_SQL} AS color,
            {PANEL_EFFECTIVE_FRAME_SQL} AS frame_type,
            p.metadata->>'frame_edge' AS frame_edge,p.metadata->>'frame_color' AS frame_color,
            ARRAY(SELECT device_model_id FROM product_device_models WHERE product_id=p.id) AS device_model_ids
            FROM products p WHERE p.id=%s FOR SHARE OF p""",
        (product_id,),
    ).fetchone()


@app.post("/api/products")
def create_product(payload: ProductCreateIn, request: Request):
    data = payload.model_dump()
    clone_source_id = data.get("clone_source_id")
    if clone_source_id and (payload.stock_quantity is None or "minimum_stock" not in payload.model_fields_set):
        raise HTTPException(status_code=422, detail="Informe o estoque inicial e o estoque mínimo da cópia.")
    data["clone_source_id"] = clone_source_id
    data["name"] = " ".join(data["name"].split())
    if not data["name"]:
        raise HTTPException(status_code=422, detail="Informe o nome do produto")
    if not data.get("price"):
        data["availability_label"] = "Indisponível"
    bot_enabled = data.pop("create_bot_enabled")
    data["color_supplied"] = "color" in payload.model_fields_set
    data["cost_supplied"] = cost_supplied_for_write(payload, request)
    if "stock_quantity" not in payload.model_fields_set or "minimum_stock" not in payload.model_fields_set:
        raise HTTPException(status_code=422, detail="Informe a quantidade em estoque e o estoque mínimo")
    data["stock_quantity"] = data.get("stock_quantity") if data.get("stock_quantity") is not None else 0
    data["barcode"] = (data.get("barcode") or "").strip() or None
    data["manufacturer_code"] = (data.get("manufacturer_code") or "").strip() or None
    data["commercial_name"] = (data.get("commercial_name") or "").strip() or None
    data["classe"] = (data.get("classe") or "").strip() or None
    data["supplier_code"] = (data.get("supplier_code") or "").strip() or None
    data["battery_model_code"] = normalize_battery_model_code(data.get("battery_model_code"))
    data["frame_color"] = " ".join((data.get("frame_color") or "").split()) or None
    data["frame_edge"] = normalize_frame_edge(data.get("frame_edge"))
    data["search_tags"] = normalize_product_search_tags(data.get("search_tags"), required=False)
    management_details = _extract_product_management_details(data)
    if operational_catalog.configured():
        if payload.create_shopping_monitored is not None:
            raise HTTPException(status_code=409, detail="O monitoramento individual exige o catálogo do painel")
        if not bot_enabled:
            raise HTTPException(status_code=409, detail="A exclusão individual do bot exige o catálogo do painel")
        if _product_management_fields_requested(payload):
            raise HTTPException(status_code=409, detail="Os novos campos gerenciais exigem o catálogo do banco do painel")
        if data.get("supplier_ids") is not None or data.get("compatibility_notes"):
            raise HTTPException(status_code=409, detail="Os vínculos de fornecedores deste painel não estão disponíveis no catálogo operacional")
        try:
            created = operational_catalog.create_product(data)
            _invalidate_product_caches()
            return redact_cost(created, request)
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Código de barras, SKU ou identificador já cadastrado") from exc
    search_tags = data.pop("search_tags")
    default_warranty_days = data.pop("default_warranty_days")
    with_relations = data.pop("related_products")
    try:
        with db() as conn:
            _minimum_rule_lock(conn)
            original = None
            if clone_source_id:
                try:
                    origin_id = UUID(clone_source_id)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail="Identificador de origem inválido.") from exc
                original = _clone_catalog_identity(conn, origin_id)
                if original is None:
                    raise HTTPException(status_code=404, detail="Produto de origem não encontrado.")
            category = conn.execute(
                "SELECT name FROM product_categories WHERE id=%s AND active=TRUE",
                (data["category_id"],),
            ).fetchone()
            if not category:
                raise HTTPException(status_code=422, detail="Selecione uma categoria principal ativa")
            if data["battery_model_code"] and not re.search(r"\bbaterias?\b", normalize_model_alias(category["name"])):
                raise HTTPException(status_code=422, detail="O código externo só pode ser cadastrado em produtos da categoria Baterias")
            if data["frame_color"] and not is_screen_category_name(category["name"]):
                raise HTTPException(status_code=422, detail="A cor do aro só se aplica a produtos da categoria de telas")
            if data["frame_color"] and data.get("frame_type") != "com_aro":
                raise HTTPException(status_code=422, detail="Informe a variação Com aro antes de cadastrar a cor do aro")
            if data["frame_edge"] and not is_screen_category_name(category["name"]):
                raise HTTPException(status_code=422, detail="A borda da tela só se aplica a produtos da categoria de telas")
            category_key = normalize_model_alias(category["name"])
            requires_model = (
                is_screen_category_name(category["name"])
                or category_key in {"cameras", "camera frontal", "camera traseira", "baterias"}
            )
            if requires_model:
                model_ids = sorted(set(data["device_model_ids"]))
                if not data["brand_id"] or not model_ids:
                    raise HTTPException(status_code=422, detail="Informe o fabricante e vincule pelo menos um modelo compatível")
                valid_models = conn.execute(
                    "SELECT count(*) AS total FROM device_models WHERE id=ANY(%s::uuid[]) AND brand_id=%s AND active=TRUE",
                    (model_ids, data["brand_id"]),
                ).fetchone()["total"]
                if valid_models != len(model_ids):
                    raise HTTPException(status_code=422, detail="Vincule apenas modelos ativos do fabricante selecionado")
                data["device_model_ids"] = model_ids
            validate_dock_product_data(conn, data, category["name"])
            model_ids = data.pop("device_model_ids")
            secondary_category_ids = data.pop("secondary_category_ids")
            _validate_product_category_family(conn, data["category_id"], secondary_category_ids)
            device_brand = None
            if data.get("brand_id"):
                device_brand = conn.execute(
                    "SELECT name FROM brands WHERE id=%s",
                    (data["brand_id"],),
                ).fetchone()
            elif model_ids:
                device_brand = conn.execute(
                    """SELECT b.name FROM device_models dm
                       JOIN brands b ON b.id=dm.brand_id WHERE dm.id=%s""",
                    (model_ids[0],),
                ).fetchone()
            sequence = conn.execute("SELECT nextval('products_product_code_seq') AS value").fetchone()["value"]
            data["product_code"] = category_product_code(
                category["name"], sequence,
                brand_name=device_brand["name"] if device_brand else None,
                product_name=data["name"],
            )
            row = conn.execute(
                """INSERT INTO products
                   (product_code,sku,barcode,manufacturer_code,name,commercial_name,classe,supplier_code,description,category_id,brand_id,manufacturer_id,quality_level_id,
                    frame_type,availability_label,unit,cost,price,stock_quantity,minimum_stock,active,shopping_monitored,stock_counted_at,metadata)
                   VALUES (%(product_code)s,%(sku)s,%(barcode)s,%(manufacturer_code)s,%(name)s,%(commercial_name)s,%(classe)s,%(supplier_code)s,%(description)s,%(category_id)s,%(brand_id)s,
                           %(manufacturer_id)s,%(quality_level_id)s,%(frame_type)s,%(availability_label)s,%(unit)s,%(cost)s,%(price)s,
                           %(stock_quantity)s,%(minimum_stock)s,%(active)s,%(create_shopping_monitored)s,
                           CASE WHEN %(clone_source_id)s::text IS NOT NULL THEN now() END,%(metadata)s::jsonb)
                   RETURNING *""",
                 {**data, "metadata": json.dumps({"search_tags": search_tags, "default_warranty_days": default_warranty_days, "visible_in_panel": payload.visible_in_panel is not False, "management_details": management_details, **({"frame_color": data["frame_color"]} if data["frame_color"] else {}), **({"frame_edge": data["frame_edge"]} if data["frame_edge"] else {}), **({"battery_model_code": data["battery_model_code"]} if data["battery_model_code"] else {})}, ensure_ascii=False)},
            ).fetchone()
            if data["color_supplied"]:
                row["color"] = (data["color"] or "").strip()
                save_panel_product_color(conn, row["id"], row["category_id"], row["color"])
            for model_id in model_ids:
                conn.execute("INSERT INTO product_device_models(product_id,device_model_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (row["id"], model_id))
            _replace_product_suppliers(conn, row["id"], data.get("supplier_ids"), data.get("primary_supplier_id"))
            _save_product_management_profile(conn, row["id"], data.get("compatibility_notes"))
            for category_id in secondary_category_ids:
                if category_id != str(row["category_id"]):
                    conn.execute("INSERT INTO product_category_links(product_id,category_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (row["id"], category_id))
            _replace_product_relations(conn, row["id"], with_relations)
            if original is not None:
                clone = _clone_catalog_identity(conn, row["id"])
                if clone_product_identity(original) == clone_product_identity(clone):
                    raise HTTPException(status_code=409, detail=CLONE_PRODUCT_UNCHANGED)
            _reject_duplicate_product(conn, row["id"])
            if not bot_enabled:
                conn.execute(
                    """INSERT INTO public.bot_catalog_visibility_rules(dimension,ref_id,mode,enabled,descricao)
                       VALUES ('product',%s,'exclude',TRUE,'Excluído do atendimento no cadastro do produto')""",
                    (row["id"],),
                )
            if not clone_source_id and Decimal(str(row.get("minimum_stock") or 0)) == 0:
                conn.execute("INSERT INTO minimum_stock_rule_assignments(product_id,last_applied) VALUES (%s,0)", (row["id"],))
                applied_minimum = _refresh_automatic_product_minimum(conn, row["id"])
                if applied_minimum is not None:
                    row["minimum_stock"] = applied_minimum
            audit = {key: row[key] for key in ("product_code", "barcode", "sku", "name")}
            if clone_source_id:
                audit.update(cloned_from=str(origin_id), initial_stock=str(row["stock_quantity"]),
                             minimum_stock=str(row["minimum_stock"]))
            conn.execute(
                "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('created','product',%s,%s)",
                (row["id"], json.dumps(audit)),
            )
            conn.commit()
    except psycopg.errors.UniqueViolation as exc:
        raise _product_unique_conflict(exc) from exc
    _invalidate_product_caches()
    row["search_tags"] = search_tags
    return redact_cost(row, request)


@app.get("/api/products/{product_id}")
def get_product(product_id: str, request: Request):
    restricted_seller = not _panel_can_manage_products(request)
    if operational_catalog.configured():
        try:
            row = operational_catalog.get_product(product_id)
        except (ValueError, psycopg.Error) as exc:
            raise HTTPException(status_code=400, detail="Código de produto inválido") from exc
        if row is None:
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        if restricted_seller and not row.get("active", False):
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        row["manufacturer_id"] = operational_catalog._attribute_option_id(row.get("manufacturer_name")) if row.get("manufacturer_name") else None
        row["quality_level_id"] = operational_catalog._attribute_option_id(row.get("quality_name")) if row.get("quality_name") else None
        if restricted_seller:
            return _seller_product_summary(row, include_stock=_panel_can_manage_stock(request) or _panel_has(request, "orders:create"))
        return redact_cost(row, request)
    with db() as conn:
        row = conn.execute(
            f"""SELECT p.*,p.classe AS classe,COALESCE(p.metadata->'search_tags','[]'::jsonb) AS search_tags,
                      {PANEL_PRODUCT_COLOR_SQL} AS color,
                      COALESCE(p.metadata->>'frame_color','') AS frame_color,
                      COALESCE(p.metadata->>'battery_model_code','') AS battery_model_code,
                       catalog.product_compatibilidades_expandidas(p.id) AS compatibilidades,
                      ({PANEL_CATEGORY_ID_SQL})::text AS effective_category_id,
                      ({PANEL_BRAND_ID_SQL})::text AS effective_brand_id,
                      ({PANEL_MANUFACTURER_ID_SQL})::text AS effective_manufacturer_id,
                      ({PANEL_QUALITY_ID_SQL})::text AS effective_quality_level_id,
                      ({PANEL_EFFECTIVE_FRAME_SQL}) AS resolved_frame_type,
                      COALESCE((SELECT json_agg(pdm.device_model_id) FROM product_device_models pdm WHERE pdm.product_id=p.id),'[]'::json) AS device_model_ids,
                      COALESCE((SELECT json_agg(json_build_object('id',dm.id::text,'name',dm.name,
                          'brand_id',b.id::text,'brand_name',b.name,'network_generation',dm.network_generation,
                          'aliases',COALESCE((SELECT json_agg(dma.alias ORDER BY dma.alias) FROM device_model_aliases dma WHERE dma.device_model_id=dm.id),'[]'::json))
                          ORDER BY b.name,dm.name) FROM product_device_models pdm
                          JOIN device_models dm ON dm.id=pdm.device_model_id
                          LEFT JOIN brands b ON b.id=dm.brand_id WHERE pdm.product_id=p.id),'[]'::json) AS device_models,
                      COALESCE((SELECT json_agg(pcl.category_id) FROM product_category_links pcl WHERE pcl.product_id=p.id),'[]'::json) AS secondary_category_ids,
                      COALESCE((SELECT json_agg(json_build_object(
                          'id',related.id,'product_code',related.product_code,'name',related.name,
                          'relation_type',pr.relation_type) ORDER BY related.name)
                          FROM product_relations pr
                          JOIN products related ON related.id=CASE WHEN pr.product_id=p.id
                              THEN pr.related_product_id ELSE pr.product_id END
                          WHERE pr.product_id=p.id OR pr.related_product_id=p.id),'[]'::json) AS related_products,
                      (SELECT ps.source_name FROM product_sources ps WHERE ps.product_id=p.id ORDER BY ps.source_name LIMIT 1) AS source_name,
                      c.name AS category_name,cp.name AS parent_category_name,b.name AS brand_name,
                      u.nome AS unified_name,u.modelos AS unified_models,u.acabamento AS unified_frame,
                      m.name AS manufacturer_name,q.name AS quality_name,
                      COALESCE((SELECT json_agg(json_build_object('id',s.id::text,'name',s.name,
                          'is_primary',ps.is_primary,'supplier_sku',ps.supplier_sku,
                          'purchase_cost',ps.purchase_cost::text) ORDER BY ps.is_primary DESC,lower(s.name))
                          FROM product_suppliers ps JOIN suppliers s ON s.id=ps.supplier_id
                          WHERE ps.product_id=p.id),'[]'::json) AS suppliers,
                      COALESCE((SELECT profile.compatibility_notes FROM product_management_profiles profile
                          WHERE profile.product_id=p.id),'') AS compatibility_notes,
                      COALESCE((SELECT json_build_object(
                          'category_override',profile.category_override,'brand_override',profile.brand_override,
                          'manufacturer_override',profile.manufacturer_override,'quality_override',profile.quality_override,
                          'frame_type_override',profile.frame_type_override)
                          FROM product_management_profiles profile WHERE profile.product_id=p.id),'{{}}'::json) AS management_profile
               FROM products p LEFT JOIN product_categories c ON c.id=({PANEL_CATEGORY_ID_SQL})
               LEFT JOIN product_categories cp ON cp.id=c.parent_id LEFT JOIN brands b ON b.id=({PANEL_BRAND_ID_SQL})
               LEFT JOIN manufacturers m ON m.id=({PANEL_MANUFACTURER_ID_SQL}) LEFT JOIN quality_levels q ON q.id=({PANEL_QUALITY_ID_SQL})
               CROSS JOIN LATERAL catalog.produto_unificado_dados(p.id) u
               WHERE p.id=%s""", (product_id,)
        ).fetchone()
        if row and (_panel_has(request, "orders:create") or _panel_can_manage_stock(request)):
            availability = _order_stock_availability(conn, [str(row["id"])]).get(str(row["id"]))
            if availability:
                for key in ("stock_reserved_for_orders", "stock_open_orders_quantity", "stock_available_for_sale"):
                    row[key] = availability[key]
        if row and _panel_database_authoritative(conn):
            row["historical_source_name"] = row.get("source_name")
            row["source_name"] = None
    if row is None:
        raise HTTPException(status_code=404, detail="Produto não encontrado")
    if restricted_seller and not row.get("active", False):
        raise HTTPException(status_code=404, detail="Produto não encontrado")
    if restricted_seller:
            return _seller_product_summary(row, include_stock=_panel_can_manage_stock(request) or _panel_has(request, "orders:create"))
    return redact_cost(row, request)


@app.patch("/api/products/{product_id}/mobile")
def patch_mobile_product(product_id: UUID, payload: MobileProductPatchIn, request: Request):
    """Update only mobile fields, with an atomic version check and source authority."""
    if not _panel_can_manage_products(request):
        raise HTTPException(status_code=403, detail="Seu acesso n\u00e3o permite editar produtos")
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Edi\u00e7\u00e3o m\u00f3vel n\u00e3o dispon\u00edvel para o cat\u00e1logo operacional")
    expected = payload.expected_updated_at
    if expected.tzinfo is None or expected.utcoffset() is None:
        raise HTTPException(status_code=422, detail="Informe a vers\u00e3o com fuso hor\u00e1rio")
    data = payload.model_dump(exclude_unset=True)
    data.pop("expected_updated_at", None)
    for key in ("name", "unit"):
        if key in data:
            if data[key] is None or not data[key].strip():
                raise HTTPException(status_code=422, detail=f"{key} n\u00e3o pode estar vazio")
            data[key] = data[key].strip()
    if "barcode" in data:
        data["barcode"] = (data["barcode"] or "").strip() or None
    try:
        with db() as conn:
            authority = _panel_catalog_source(conn, lock=True)
            row = conn.execute(
                "SELECT p.* FROM products p WHERE p.id=%s FOR UPDATE OF p", (product_id,),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Produto n\u00e3o encontrado")
            if row["updated_at"] != expected:
                raise HTTPException(status_code=409, detail="CONFLITO_VERSAO: produto alterado por outro usu\u00e1rio; reabra a ficha")
            source = conn.execute(
                "SELECT source_name FROM product_sources WHERE product_id=%s LIMIT 1", (product_id,),
            ).fetchone()
            if source and authority != "database":
                raise HTTPException(status_code=409, detail="Produto gerenciado por fonte sincronizada; altere a fonte oficial")
            if not data:
                return redact_cost(row, request)
            # Read effective overrides after the product lock, so a profile update
            # that committed while this transaction waited cannot leave a stale snapshot.
            effective = conn.execute(
                f"""SELECT c.name AS category_name, ({PANEL_BRAND_ID_SQL}) AS brand_id
                    FROM products p LEFT JOIN product_categories c ON c.id=({PANEL_CATEGORY_ID_SQL})
                    WHERE p.id=%s""", (product_id,),
            ).fetchone()
            if normalize_model_alias(effective["category_name"] or "") in {"dock de carga", "subplacas e conectores"}:
                final = dict(row)
                final.update(data)
                final["brand_id"] = effective["brand_id"]
                links = conn.execute(
                    "SELECT device_model_id FROM product_device_models WHERE product_id=%s", (product_id,),
                ).fetchall()
                final["device_model_ids"] = [item["device_model_id"] for item in links]
                validate_dock_product_data(conn, final, effective["category_name"])
            warranty = data.pop("default_warranty_days", None) if "default_warranty_days" in data else None
            warranty_supplied = "default_warranty_days" in payload.model_fields_set
            if "color" in data:
                save_panel_product_color(conn, product_id, row["category_id"], data.pop("color"))
            assignments = [psycopg_sql.SQL("{}=%s").format(psycopg_sql.Identifier(key)) for key in data]
            params = list(data.values())
            if warranty_supplied:
                assignments.append(psycopg_sql.SQL("metadata=COALESCE(metadata,'{}'::jsonb) || jsonb_build_object('default_warranty_days',%s::integer)"))
                params.append(warranty)
            assignments.append(psycopg_sql.SQL("updated_at=now()"))
            params.extend((product_id, expected))
            result = conn.execute(
                psycopg_sql.SQL("UPDATE products SET {} WHERE id=%s AND updated_at=%s RETURNING *").format(
                    psycopg_sql.SQL(",").join(assignments)
                ), params,
            ).fetchone()
            if not result:
                raise HTTPException(status_code=409, detail="CONFLITO_VERSAO: produto alterado por outro usu\u00e1rio; reabra a ficha")
            conn.execute(
                "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('mobile_updated','product',%s,%s::jsonb)",
                (str(product_id), json.dumps({"fields": sorted(payload.model_fields_set - {"expected_updated_at"})})),
            )
            conn.commit()
    except psycopg.errors.UniqueViolation as exc:
        raise _product_unique_conflict(exc) from exc
    _invalidate_product_caches()
    return redact_cost(result, request)


def _panel_product_photo_id(product_id: str) -> UUID:
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Fotos gerenciais estão disponíveis somente no banco próprio do painel")
    try:
        return UUID(product_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Produto não encontrado") from exc


@app.get("/api/products/{product_id}/photo")
def get_product_photo(product_id: str):
    photo_id = _panel_product_photo_id(product_id)
    with db() as conn:
        row = conn.execute(
            "SELECT image_bytes FROM product_photos WHERE product_id=%s",
            (str(photo_id),),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Este produto ainda não tem foto")
    return Response(content=bytes(row["image_bytes"]), media_type="image/jpeg", headers={
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
    })


@app.put("/api/products/{product_id}/photo")
def save_product_photo(product_id: str, payload: ProductPhotoIn):
    _invalidate_product_caches()
    photo_id = _panel_product_photo_id(product_id)
    match = re.fullmatch(r"data:image/jpeg;base64,([A-Za-z0-9+/]+={0,2})", payload.image_data_url)
    if not match:
        raise HTTPException(status_code=422, detail="A foto deve ser enviada como JPEG reduzido pelo painel")
    try:
        image_bytes = base64.b64decode(match.group(1), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(status_code=422, detail="Arquivo de foto inválido") from exc
    if not image_bytes.startswith(b"\xff\xd8\xff") or len(image_bytes) > 96 * 1024:
        raise HTTPException(status_code=422, detail="A foto precisa ser JPEG válido de até 96 KB")
    with db() as conn:
        exists = conn.execute("SELECT id FROM products WHERE id=%s", (str(photo_id),)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        conn.execute(
            """INSERT INTO product_photos(product_id,image_bytes,byte_size,updated_at)
               VALUES (%s,%s,%s,now())
               ON CONFLICT(product_id) DO UPDATE SET image_bytes=EXCLUDED.image_bytes,
                 byte_size=EXCLUDED.byte_size,updated_at=now()""",
            (str(photo_id), image_bytes, len(image_bytes)),
        )
        conn.execute(
            """INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
               VALUES ('product_photo_saved','product',%s,%s::jsonb)""",
            (str(photo_id), json.dumps({"byte_size": len(image_bytes), "format": "jpeg"})),
        )
        conn.commit()
    return {"product_id": str(photo_id), "byte_size": len(image_bytes), "format": "jpeg"}


@app.put("/api/products/{product_id}")
def update_product(product_id: str, payload: ProductIn, request: Request):
    _invalidate_product_caches()
    data = payload.model_dump()
    if not data.get("price"):
        data["availability_label"] = "Indisponível"
    data.pop("create_bot_enabled", None)
    data.pop("create_shopping_monitored", None)
    data["description_supplied"] = "description" in payload.model_fields_set
    if "related_products" not in payload.model_fields_set:
        data.pop("related_products", None)
    data["color_supplied"] = "color" in payload.model_fields_set
    data["cost_supplied"] = cost_supplied_for_write(payload, request)
    if "secondary_category_ids" not in payload.model_fields_set:
        data.pop("secondary_category_ids", None)
    data["id"] = product_id
    if "minimum_stock" not in payload.model_fields_set:
        raise HTTPException(status_code=422, detail="Informe o estoque mínimo")
    data["minimum_stock_supplied"] = True
    data["barcode"] = (data.get("barcode") or "").strip() or None
    data["manufacturer_code"] = (data.get("manufacturer_code") or "").strip() or None
    data["manufacturer_code_supplied"] = "manufacturer_code" in payload.model_fields_set
    data["commercial_name"] = (data.get("commercial_name") or "").strip() or None
    data["classe"] = (data.get("classe") or "").strip() or None
    data["classe_supplied"] = "classe" in payload.model_fields_set
    data["supplier_code"] = (data.get("supplier_code") or "").strip() or None
    data["commercial_name_supplied"] = "commercial_name" in payload.model_fields_set
    data["supplier_code_supplied"] = "supplier_code" in payload.model_fields_set
    data["battery_model_code"] = normalize_battery_model_code(data.get("battery_model_code"))
    data["battery_model_code_supplied"] = "battery_model_code" in payload.model_fields_set
    data["frame_color"] = " ".join((data.get("frame_color") or "").split()) or None
    data["frame_color_supplied"] = "frame_color" in payload.model_fields_set
    data["frame_edge"] = normalize_frame_edge(data.get("frame_edge"))
    data["frame_edge_supplied"] = "frame_edge" in payload.model_fields_set
    management_details = _extract_product_management_details(data, supplied=payload.model_fields_set)
    data["management_details_json"] = json.dumps(management_details, ensure_ascii=False)
    data["manufacturer_id_supplied"] = "manufacturer_id" in payload.model_fields_set
    data["manufacturer_name_supplied"] = "manufacturer_name" in payload.model_fields_set
    search_tags = data.get("search_tags")
    default_warranty_days = data.get("default_warranty_days")
    if search_tags is not None:
        search_tags = normalize_product_search_tags(search_tags)
        data["search_tags_json"] = json.dumps(search_tags, ensure_ascii=False)
    else:
        data["search_tags_json"] = None
    if operational_catalog.configured():
        if _product_management_fields_requested(payload):
            raise HTTPException(status_code=409, detail="Os novos campos gerenciais exigem o catálogo do banco do painel")
        if data.get("supplier_ids") is not None or data.get("compatibility_notes"):
            raise HTTPException(status_code=409, detail="Os vínculos de fornecedores deste painel não estão disponíveis no catálogo operacional")
        data["search_tags"] = search_tags
        try:
            return redact_cost(operational_catalog.update_product(product_id, data), request)
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Código de barras, SKU ou identificador já cadastrado") from exc
    data.pop("search_tags", None)
    data["default_warranty_days"] = default_warranty_days
    with_relations = data.pop("related_products", None)
    try:
        with db() as conn:
            _minimum_rule_lock(conn)
            source = conn.execute("SELECT source_name FROM product_sources WHERE product_id=%s LIMIT 1", (product_id,)).fetchone()
            if source and not _panel_database_authoritative(conn):
                raise HTTPException(status_code=409, detail=f"Produto gerenciado por {source['source_name']}; altere a fonte oficial")
            # The edit form may submit its readonly balance; stock changes use the audited movement endpoint.
            data["stock_quantity"] = None
            category = conn.execute(
                "SELECT name FROM product_categories WHERE id=%s AND active=TRUE",
                (data["category_id"],),
            ).fetchone()
            if category:
                validate_dock_product_data(conn, data, category["name"])
                if data["battery_model_code"] and not re.search(r"\bbaterias?\b", normalize_model_alias(category["name"])):
                    raise HTTPException(status_code=422, detail="O código externo só pode ser cadastrado em produtos da categoria Baterias")
                if data["frame_color"] and not is_screen_category_name(category["name"]):
                    raise HTTPException(status_code=422, detail="A cor do aro só se aplica a produtos da categoria de telas")
                if data["frame_color"] and data.get("frame_type") != "com_aro":
                    raise HTTPException(status_code=422, detail="Informe a variação Com aro antes de cadastrar a cor do aro")
                if data["frame_edge"] and not is_screen_category_name(category["name"]):
                    raise HTTPException(status_code=422, detail="A borda da tela só se aplica a produtos da categoria de telas")
            model_ids = data.pop("device_model_ids")
            secondary_category_ids = data.pop("secondary_category_ids", None)
            links_to_validate = secondary_category_ids or []
            if secondary_category_ids is None:
                previous = conn.execute("SELECT category_id FROM products WHERE id=%s FOR UPDATE", (product_id,)).fetchone()
                if previous and str(previous["category_id"]) != str(data["category_id"]):
                    links_to_validate = [entry["category_id"] for entry in conn.execute(
                        "SELECT category_id FROM product_category_links WHERE product_id=%s", (product_id,)
                    ).fetchall()]
            _validate_product_category_family(conn, data["category_id"], links_to_validate)
            row = conn.execute(
                """UPDATE products SET sku=%(sku)s,barcode=%(barcode)s,manufacturer_code=CASE WHEN %(manufacturer_code_supplied)s THEN %(manufacturer_code)s ELSE manufacturer_code END,name=%(name)s,commercial_name=CASE WHEN %(commercial_name_supplied)s THEN %(commercial_name)s ELSE commercial_name END,supplier_code=CASE WHEN %(supplier_code_supplied)s THEN %(supplier_code)s ELSE supplier_code END,description=CASE WHEN %(description_supplied)s THEN %(description)s ELSE description END,
                       category_id=%(category_id)s,brand_id=%(brand_id)s,
                        classe=CASE WHEN %(classe_supplied)s THEN %(classe)s ELSE classe END,
                       manufacturer_id=CASE WHEN %(manufacturer_id_supplied)s THEN %(manufacturer_id)s ELSE manufacturer_id END,
                       quality_level_id=%(quality_level_id)s,frame_type=%(frame_type)s,
                       availability_label=%(availability_label)s,
                       unit=%(unit)s,cost=CASE WHEN %(cost_supplied)s THEN %(cost)s ELSE cost END,price=%(price)s,
                       stock_quantity=COALESCE(%(stock_quantity)s,stock_quantity),
                       minimum_stock=CASE WHEN %(minimum_stock_supplied)s THEN COALESCE(%(minimum_stock)s,0) ELSE minimum_stock END,
                       active=%(active)s,
                       metadata=COALESCE(metadata,'{}'::jsonb)
                           || jsonb_build_object('default_warranty_days',%(default_warranty_days)s::integer)
                           || CASE WHEN %(visible_in_panel)s::boolean IS NULL THEN '{}'::jsonb
                                   ELSE jsonb_build_object('visible_in_panel',%(visible_in_panel)s::boolean) END
                           || CASE WHEN %(frame_color_supplied)s THEN jsonb_build_object('frame_color',%(frame_color)s::text)
                                   ELSE '{}'::jsonb END
                           || CASE WHEN %(search_tags_json)s::jsonb IS NULL THEN '{}'::jsonb
                                   ELSE jsonb_build_object('search_tags',%(search_tags_json)s::jsonb) END
                           || CASE WHEN %(frame_edge_supplied)s THEN jsonb_build_object('frame_edge',%(frame_edge)s::text)
                                   ELSE '{}'::jsonb END
                           || CASE WHEN %(battery_model_code_supplied)s THEN jsonb_build_object('battery_model_code',%(battery_model_code)s::text)
                                    ELSE '{}'::jsonb END
                            || jsonb_build_object('management_details',COALESCE(metadata->'management_details','{}'::jsonb) || %(management_details_json)s::jsonb),
                       updated_at=now() WHERE id=%(id)s RETURNING *""",
                data,
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Produto não encontrado")
            conn.execute("DELETE FROM product_device_models WHERE product_id=%s", (product_id,))
            if data["color_supplied"]:
                row["color"] = (data["color"] or "").strip()
                save_panel_product_color(conn, row["id"], row["category_id"], row["color"])
            for model_id in model_ids:
                conn.execute("INSERT INTO product_device_models(product_id,device_model_id) VALUES (%s,%s)", (product_id, model_id))
            if secondary_category_ids is not None:
                conn.execute("DELETE FROM product_category_links WHERE product_id=%s", (product_id,))
                for category_id in secondary_category_ids:
                    if category_id != str(row["category_id"]):
                        conn.execute("INSERT INTO product_category_links(product_id,category_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (product_id, category_id))
            _replace_product_suppliers(conn, UUID(str(product_id)), data.get("supplier_ids"), data.get("primary_supplier_id"))
            _save_product_management_profile(conn, UUID(str(product_id)), data.get("compatibility_notes"))
            if with_relations is not None:
                _replace_product_relations(conn, product_id, with_relations)
            conn.execute("DELETE FROM minimum_stock_rule_assignments WHERE product_id=%s AND last_applied<>%s",
                         (product_id, row["minimum_stock"]))
            applied_minimum = _refresh_automatic_product_minimum(conn, product_id)
            if applied_minimum is not None:
                row["minimum_stock"] = applied_minimum
            conn.execute(
                "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('updated','product',%s,%s)",
                (row["id"], json.dumps({"product_code": row["product_code"], "barcode": row["barcode"], "sku": row["sku"], "name": row["name"]})),
            )
            conn.commit()
    except psycopg.errors.UniqueViolation as exc:
        raise _product_unique_conflict(exc) from exc
    _invalidate_product_caches()
    row["search_tags"] = search_tags if search_tags is not None else (row.get("metadata") or {}).get("search_tags", [])
    return redact_cost(row, request)


@app.delete("/api/products/{product_id}")
def deactivate_product(product_id: str):
    _invalidate_product_caches()
    if operational_catalog.configured():
        return operational_catalog.set_product_active(product_id, False)
    with db() as conn:
        source = conn.execute("SELECT source_name FROM product_sources WHERE product_id=%s LIMIT 1", (product_id,)).fetchone()
        database_authoritative = _panel_database_authoritative(conn)
        if source and not database_authoritative:
            raise HTTPException(status_code=409, detail=f"Produto gerenciado por {source['source_name']}; altere a fonte oficial")
        row = conn.execute(
            """UPDATE products SET active=FALSE,updated_at=now() WHERE id=%s AND active=TRUE
               AND (%s OR NOT EXISTS (SELECT 1 FROM product_sources ps WHERE ps.product_id=products.id))
               RETURNING id,sku,name""",
            (product_id, database_authoritative),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Produto ativo não encontrado")
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('deactivated','product',%s,%s)",
            (row["id"], json.dumps({"sku": row["sku"], "name": row["name"]})),
        )
        conn.commit()
    return {"status": "deactivated", "id": row["id"]}


class ProductStatusIn(BaseModel):
    active: bool


@app.patch("/api/products/{product_id}/status")
def set_product_status(product_id: str, payload: ProductStatusIn):
    _invalidate_product_caches()
    if operational_catalog.configured():
        return operational_catalog.set_product_active(product_id, payload.active)
    with db() as conn:
        source = conn.execute("SELECT source_name FROM product_sources WHERE product_id=%s LIMIT 1", (product_id,)).fetchone()
        if source and not _panel_database_authoritative(conn):
            raise HTTPException(status_code=409, detail=f"Produto gerenciado por {source['source_name']}; altere a fonte oficial")
        row = conn.execute(
            "UPDATE products SET active=%s,updated_at=now() WHERE id=%s RETURNING id,name,active",
            (payload.active, product_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES (%s,'product',%s,%s)",
            ("reactivated" if payload.active else "deactivated", row["id"], json.dumps({"name": row["name"]})),
        )
        conn.commit()
    return row


@app.post("/api/catalog/{kind}")
def create_catalog_option(kind: str, payload: OptionIn):
    tables = {
        "categories": "product_categories",
        "brands": "brands",
        "manufacturers": "manufacturers",
        "quality-levels": "quality_levels",
    }
    table = tables.get(kind)
    if not table:
        raise HTTPException(status_code=404, detail="Cadastro não encontrado")
    if operational_catalog.configured():
        if kind == "categories":
            if payload.minimum_stock_default is not None:
                raise HTTPException(status_code=409, detail="Mínimo padrão por categoria ainda não está habilitado no catálogo operacional")
            return operational_catalog.save_category(payload.model_dump())
        if kind == "brands":
            return operational_catalog.save_brand(payload.model_dump())
        raise HTTPException(status_code=409, detail="Fabricante da peça e qualidade são atributos informados no cadastro do produto no catálogo operacional.")
    with db() as conn:
        if table == "quality_levels":
            row = conn.execute(
                "INSERT INTO quality_levels (name, description) VALUES (%s,%s) RETURNING *",
                (payload.name, payload.description),
            ).fetchone()
        elif table == "product_categories":
            tags = list(dict.fromkeys(tag.strip() for tag in payload.normalization_tags if tag.strip()))
            row = conn.execute(
                "INSERT INTO product_categories (name,description,parent_id,bot_enabled,normalization_tags,minimum_stock_default,monitor_stock) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (payload.name.strip(), payload.description, payload.parent_id or None,
                 payload.bot_enabled if payload.bot_enabled is not None else True, tags,
                 payload.minimum_stock_default, payload.monitor_stock if payload.monitor_stock is not None else False),
            ).fetchone()
        else:
            row = conn.execute(
                f"INSERT INTO {table} (name) VALUES (%s) RETURNING *", (payload.name,)
            ).fetchone()
        conn.commit()
    return row


@app.get("/api/bot/categories")
def bot_categories():
    """Operational view for deciding which product families the bot may answer."""
    if operational_catalog.configured():
        return operational_catalog.bot_categories()
    with db() as conn:
        return conn.execute(
            """WITH RECURSIVE tree AS (
                   SELECT id,name,parent_id,active,bot_enabled,normalization_tags,
                          COALESCE(active,FALSE) AS effective_active,
                          COALESCE(active,FALSE) AND COALESCE(bot_enabled,FALSE) AS effective_bot_enabled,
                          name::text AS path
                   FROM product_categories WHERE parent_id IS NULL
                   UNION ALL
                   SELECT c.id,c.name,c.parent_id,c.active,c.bot_enabled,c.normalization_tags,
                          t.effective_active AND COALESCE(c.active,FALSE),
                          t.effective_bot_enabled AND COALESCE(c.active,FALSE) AND COALESCE(c.bot_enabled,FALSE),
                          (t.path || ' / ' || c.name)::text
                   FROM product_categories c JOIN tree t ON c.parent_id=t.id
               )
               SELECT t.id,t.name,t.parent_id,t.path,t.active,t.bot_enabled,
                      t.effective_active,t.effective_bot_enabled,t.normalization_tags,
                      (SELECT count(DISTINCT p.id) FROM products p
                       WHERE p.active=TRUE AND p.price IS NOT NULL AND p.price > 0
                         AND upper(btrim(COALESCE(p.availability_label::text,''))) IN ('DISPONÍVEL','DISPONIVEL')
                         AND (p.category_id=t.id OR EXISTS (
                           SELECT 1 FROM product_category_links pcl
                           WHERE pcl.product_id=p.id AND pcl.category_id=t.id
                       ))) AS product_count
               FROM tree t ORDER BY t.path"""
        ).fetchall()


@app.get("/api/bot/normalization-index")
def bot_normalization_index():
    """Return active taxonomy aliases, including disabled and empty categories.

    The bot uses ``bot_enabled`` to distinguish lookup from fallback. Keeping
    empty/disabled categories in this small index lets it consume a known
    product request safely without ever quoting a category that is off or has
    no matching product.
    """
    if operational_catalog.configured():
        return [{"id": row["id"], "canonical_key": row["id"], "name": row["name"],
                 "path": row["path"], "aliases": row["aliases"], "product_count": row["product_count"]}
                for row in operational_catalog.bot_categories() if row["product_count"]]
    with db() as conn:
        return conn.execute(
            """WITH RECURSIVE tree AS (
                   SELECT id,name,parent_id,active,bot_enabled,normalization_tags,
                          COALESCE(active,FALSE) AS effective_active,
                          COALESCE(active,FALSE) AND COALESCE(bot_enabled,FALSE) AS effective_bot_enabled,
                          name::text AS path
                   FROM product_categories WHERE parent_id IS NULL
                   UNION ALL
                   SELECT c.id,c.name,c.parent_id,c.active,c.bot_enabled,c.normalization_tags,
                          t.effective_active AND COALESCE(c.active,FALSE),
                          t.effective_bot_enabled AND COALESCE(c.active,FALSE) AND COALESCE(c.bot_enabled,FALSE),
                          (t.path || ' / ' || c.name)::text
                   FROM product_categories c JOIN tree t ON c.parent_id=t.id
                   WHERE t.effective_active
               )
               SELECT t.id,
                      t.id::text AS canonical_key,
                      t.name,t.path,t.active,t.effective_bot_enabled AS bot_enabled,
                      t.normalization_tags AS aliases,
                      COALESCE(
                          array_agg(DISTINCT product_alias.tag)
                              FILTER (WHERE product_alias.tag IS NOT NULL AND btrim(product_alias.tag) <> ''),
                          ARRAY[]::text[]
                      ) AS product_aliases,
                      count(DISTINCT p.id)::int AS product_count
               FROM tree t LEFT JOIN products p ON p.active=TRUE
                 AND p.price IS NOT NULL AND p.price > 0
                 AND upper(btrim(COALESCE(p.availability_label::text,''))) IN ('DISPONÍVEL','DISPONIVEL')
                 AND (
                   p.category_id=t.id OR EXISTS (
                       SELECT 1 FROM product_category_links pcl
                       WHERE pcl.product_id=p.id AND pcl.category_id=t.id
                   )
               )
               LEFT JOIN LATERAL (
                   SELECT NULLIF(BTRIM(p.name),'') AS tag
                   WHERE t.effective_bot_enabled
                   UNION ALL
                   SELECT NULLIF(BTRIM(tags.tag),'') AS tag
                   FROM jsonb_array_elements_text(
                       CASE WHEN jsonb_typeof(p.metadata->'search_tags')='array'
                            THEN p.metadata->'search_tags' ELSE '[]'::jsonb END
                   ) AS tags(tag)
                   WHERE t.effective_bot_enabled
               ) AS product_alias ON TRUE
               WHERE t.active=TRUE
               GROUP BY t.id,t.name,t.path,t.normalization_tags,t.active,t.effective_bot_enabled
               ORDER BY t.path"""
        ).fetchall()


def _is_legacy_bot_category(category: dict[str, Any]) -> bool:
    """All product families, including screens and batteries, use the panel database."""
    return False


def _panel_bot_category_tree(conn) -> list[dict[str, Any]]:
    """Read category paths for safe, tree-aware bot toggles."""
    return conn.execute(
        """WITH RECURSIVE tree AS (
               SELECT id,name,parent_id,active,bot_enabled,normalization_tags,
                      active AS effective_active,
                      COALESCE(active,FALSE) AND COALESCE(bot_enabled,FALSE) AS effective_bot_enabled,
                      name::text AS path
               FROM product_categories WHERE parent_id IS NULL
               UNION ALL
               SELECT child.id,child.name,child.parent_id,child.active,child.bot_enabled,
                      child.normalization_tags,parent.effective_active AND child.active,
                      parent.effective_bot_enabled AND COALESCE(child.active,FALSE)
                        AND COALESCE(child.bot_enabled,FALSE),
                      (parent.path || ' / ' || child.name)::text
               FROM product_categories child JOIN tree parent ON child.parent_id=parent.id
           )
           SELECT id::text AS id,name,parent_id::text AS parent_id,path,active,bot_enabled,
                  effective_active,effective_bot_enabled
           FROM tree ORDER BY path"""
    ).fetchall()


@app.get("/api/bot/category-products")
def bot_category_products(
    category_id: str = Query(min_length=1, max_length=80),
    search: str = Query(default="", max_length=100),
    limit: int = Query(default=50, ge=1, le=250),
):
    """Fast, read-only lookup for one bot-enabled panel category.

    This intentionally avoids the general management search, whose many
    catalog-wide facets and relationship aggregates are unnecessary to the
    WhatsApp runtime. Screens, batteries, and every other family use the same panel database.
    """
    if operational_catalog.configured():
        raise HTTPException(
            status_code=409,
            detail="Consulta dinâmica do bot ainda não foi habilitada para o catálogo operacional; nenhuma alteração foi feita.",
        )
    try:
        category_uuid = str(UUID(category_id))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Identificador de categoria inválido")

    with db() as conn:
        categories = _panel_bot_category_tree(conn)
        category = next((item for item in categories if item["id"] == category_uuid), None)
        if (not category or not category.get("effective_active", category["active"])
                or not category.get("effective_bot_enabled", category["bot_enabled"])):
            raise HTTPException(status_code=404, detail="Categoria não habilitada para o atendimento")
        if _is_legacy_bot_category(category):
            raise HTTPException(status_code=409, detail="Todas as famílias são consultadas no banco do painel")

        category_path = category["path"]
        descendants = [
            item for item in categories
            if (item["path"] == category_path
                 or item["path"].startswith(category_path + " / "))
        ]
        category_ids = list(dict.fromkeys(
            str(item["id"]) for item in descendants
            if item.get("effective_bot_enabled", item["bot_enabled"])
            and item.get("effective_active", item["active"])
            and not _is_legacy_bot_category(item)
        ))
        blocked_category_ids = list(dict.fromkeys(
            str(item["id"]) for item in descendants
            if (not item.get("effective_bot_enabled", item["bot_enabled"])
                or not item.get("effective_active", item["active"]))
            and not _is_legacy_bot_category(item)
        ))
        legacy_category_ids = list(dict.fromkeys(
            str(item["id"]) for item in categories
            if _is_legacy_bot_category(item)
        ))
        if not category_ids:
            return {"items": [], "total": 0, "limit": limit, "offset": 0}

        filters = [
            "p.active=TRUE",
            "p.price IS NOT NULL AND p.price > 0",
            "upper(btrim(COALESCE(p.availability_label::text,''))) IN ('DISPONÍVEL','DISPONIVEL')",
            "(p.category_id::text=ANY(%s) OR EXISTS ("
            "SELECT 1 FROM product_category_links pcl "
            "WHERE pcl.product_id=p.id AND pcl.category_id::text=ANY(%s)))",
            "NOT COALESCE(p.category_id::text=ANY(%s),FALSE)",
            "NOT (COALESCE(p.category_id::text=ANY(%s),FALSE) OR EXISTS ("
            "SELECT 1 FROM product_category_links legacy_link "
            "WHERE legacy_link.product_id=p.id "
            "AND legacy_link.category_id::text=ANY(%s)))",
        ]
        params: list[Any] = [category_ids, category_ids, blocked_category_ids,
                             legacy_category_ids, legacy_category_ids]
        termo = search.strip()
        if termo:
            padrao = f"%{termo}%"
            filters.append(
                """(
                    concat_ws(' ',p.name,p.product_code,p.sku,p.barcode,p.description,
                              p.metadata->>'search_tags',p.frame_type,p.availability_label,
                              b.name,m.name,q.name) ILIKE %s
                    OR EXISTS (
                        SELECT 1 FROM product_device_models pdm
                        JOIN device_models dm ON dm.id=pdm.device_model_id
                        LEFT JOIN brands model_brand ON model_brand.id=dm.brand_id
                        WHERE pdm.product_id=p.id
                          AND concat_ws(' ',dm.name,model_brand.name) ILIKE %s
                    )
                )"""
            )
            params.extend([padrao, padrao])

        where = " AND ".join(filters)
        rows = conn.execute(
            f"""SELECT p.id::text AS id,p.product_code,p.sku,p.barcode,p.name,p.description,
                       p.price,p.availability_label,p.active,p.category_id::text AS category_id,
                       c.name AS category_name,%s::text AS category_path,
                       b.name AS brand_name,m.name AS device_brand,m.name AS manufacturer_name,
                       q.name AS quality_name,
                       COALESCE(p.metadata->'search_tags','[]'::jsonb) AS search_tags,
                       COALESCE((SELECT json_agg(json_build_object(
                           'id',dm.id::text,'name',dm.name,'brand_id',dm.brand_id::text,
                           'brand_name',model_brand.name) ORDER BY model_brand.name,dm.name)
                           FROM product_device_models pdm
                           JOIN device_models dm ON dm.id=pdm.device_model_id
                           LEFT JOIN brands model_brand ON model_brand.id=dm.brand_id
                           WHERE pdm.product_id=p.id),'[]'::json) AS device_models,
                       COALESCE((SELECT json_agg(json_build_object(
                           'brand',model_brand.name,'model',dm.name) ORDER BY model_brand.name,dm.name)
                           FROM product_device_models pdm
                           JOIN device_models dm ON dm.id=pdm.device_model_id
                           LEFT JOIN brands model_brand ON model_brand.id=dm.brand_id
                           WHERE pdm.product_id=p.id),'[]'::json) AS compatible_models,
                       COALESCE((SELECT json_agg(pcl.category_id::text)
                           FROM product_category_links pcl WHERE pcl.product_id=p.id
                             AND pcl.category_id::text=ANY(%s)),'[]'::json)
                           AS secondary_category_ids
               FROM products p
                       LEFT JOIN product_categories c ON c.id=p.category_id
               LEFT JOIN brands b ON b.id=p.brand_id
               LEFT JOIN manufacturers m ON m.id=p.manufacturer_id
               LEFT JOIN quality_levels q ON q.id=p.quality_level_id
               WHERE {where}
               ORDER BY p.name,p.id LIMIT %s""",
            [category_path, category_ids, *params, min(limit, 250) + 1],
        ).fetchall()
    page = rows[:limit]
    return {"items": page, "total": len(rows), "limit": limit, "offset": 0}


@app.patch("/api/bot/categories/{category_id}")
def set_bot_category(category_id: str, payload: BotCategoryStatusIn):
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="O schema operacional ainda não possui configuração por categoria para ativar/desativar o bot; nenhuma alteração foi feita.")
    with db() as conn:
        categories = _panel_bot_category_tree(conn)
        target = next((item for item in categories if item["id"] == category_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Categoria não encontrada")
        if _is_legacy_bot_category(target):
            raise HTTPException(status_code=409, detail="Todas as famílias de produto são gerenciadas no banco do painel")
        row = conn.execute(
            "UPDATE product_categories SET bot_enabled=%s WHERE id=%s RETURNING id,name,bot_enabled",
            (payload.bot_enabled, category_id),
        ).fetchone()
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('bot_category_updated','product_category',%s,%s)",
            (category_id, json.dumps({"name": row["name"], "bot_enabled": row["bot_enabled"]})),
        )
        conn.commit()
    return row


@app.post("/api/bot/categories/bulk")
def set_bot_categories_bulk(payload: BotCategoryBulkIn):
    """Toggle bot visibility for product categories stored in the panel database."""
    if payload.all_categories == bool(payload.category_id):
        raise HTTPException(status_code=422, detail="Informe uma categoria ou selecione todas as categorias.")
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="O schema operacional ainda não possui configuração por categoria para o bot; nenhuma alteração foi feita.")

    with db() as conn:
        categories = _panel_bot_category_tree(conn)
        if payload.all_categories:
            targets = [item for item in categories if not _is_legacy_bot_category(item)]
            if not targets:
                raise HTTPException(status_code=409, detail="Nenhuma categoria fora de Telas/Baterias está disponível")
            rows = conn.execute(
                """UPDATE product_categories SET bot_enabled=%s
                   WHERE id::text=ANY(%s) RETURNING id,name,bot_enabled""",
                (payload.bot_enabled, [str(item["id"]) for item in targets]),
            ).fetchall()
            scope = "all"
            audit_id = None
        else:
            try:
                category_id = str(UUID(payload.category_id))
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail="Identificador de categoria inválido")
            target = next((item for item in categories if item["id"] == category_id), None)
            if target is None:
                raise HTTPException(status_code=404, detail="Categoria não encontrada")
            if _is_legacy_bot_category(target):
                raise HTTPException(status_code=409, detail="Todas as famílias de produto são gerenciadas no banco do painel")
            target_path = target["path"]
            targets = [
                item for item in categories
                if (item["path"] == target_path or item["path"].startswith(target_path + " / "))
                and not _is_legacy_bot_category(item)
            ]
            rows = conn.execute(
                """UPDATE product_categories SET bot_enabled=%s
                   WHERE id::text=ANY(%s) RETURNING id,name,bot_enabled""",
                (payload.bot_enabled, [str(item["id"]) for item in targets]),
            ).fetchall()
            scope = "category_tree"
            audit_id = category_id

        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('bot_categories_bulk_updated','product_category',%s,%s)",
            (audit_id, json.dumps({"scope": scope, "bot_enabled": payload.bot_enabled,
                                   "updated_count": len(rows),
                                   "legacy_sheets_branches_excluded": True})),
        )
        conn.commit()
    return {"scope": scope, "bot_enabled": payload.bot_enabled,
            "updated_count": len(rows), "categories": rows}


@app.get("/api/bot/catalog")
def bot_catalog(response: Response):
    """Read-only live catalog contract for a bot consumer on the private stack network.

    Only active, explicitly available products with a valid price in active, bot-enabled categories are returned.
    A category with no active products is omitted from the category list.
    """
    response.headers["Cache-Control"] = "no-store"
    if operational_catalog.configured():
        with db() as conn:
            _require_bot_database_authority(conn)
        return operational_catalog.bot_catalog()
    with db() as conn:
        _require_bot_database_authority(conn)
        categories = conn.execute(
            """WITH RECURSIVE tree AS (
                   SELECT id,name,parent_id,active,bot_enabled,normalization_tags,name::text AS path,
                          COALESCE(active,FALSE) AND COALESCE(bot_enabled,FALSE) AS effective_bot_enabled
                   FROM product_categories WHERE parent_id IS NULL
                   UNION ALL
                   SELECT c.id,c.name,c.parent_id,c.active,c.bot_enabled,c.normalization_tags,
                          (t.path || ' / ' || c.name)::text,
                          t.effective_bot_enabled AND COALESCE(c.active,FALSE) AND COALESCE(c.bot_enabled,FALSE)
                   FROM product_categories c JOIN tree t ON c.parent_id=t.id
               )
               SELECT t.id, t.name, t.path, t.normalization_tags,
                      count(DISTINCT p.id)::int AS product_count
               FROM tree t JOIN products p ON p.active=TRUE
                 AND p.price IS NOT NULL AND p.price > 0
                 AND upper(btrim(COALESCE(p.availability_label::text,''))) IN ('DISPONÍVEL','DISPONIVEL')
                 AND (
                   p.category_id=t.id OR EXISTS (
                       SELECT 1 FROM product_category_links pcl
                       WHERE pcl.product_id=p.id AND pcl.category_id=t.id
                   )
               )
               WHERE t.effective_bot_enabled
               GROUP BY t.id,t.name,t.path,t.normalization_tags ORDER BY t.path"""
        ).fetchall()
        products = conn.execute(
            """WITH RECURSIVE tree AS (
                   SELECT id,name,parent_id,active,bot_enabled,normalization_tags,name::text AS path,
                          COALESCE(active,FALSE) AND COALESCE(bot_enabled,FALSE) AS effective_bot_enabled
                   FROM product_categories WHERE parent_id IS NULL
                   UNION ALL
                   SELECT c.id,c.name,c.parent_id,c.active,c.bot_enabled,c.normalization_tags,
                          (t.path || ' / ' || c.name)::text,
                          t.effective_bot_enabled AND COALESCE(c.active,FALSE) AND COALESCE(c.bot_enabled,FALSE)
                   FROM product_categories c JOIN tree t ON c.parent_id=t.id
               )
               SELECT p.id,p.sku,p.name,p.description,p.price,p.availability_label,
                      COALESCE(p.metadata->'search_tags','[]'::jsonb) AS search_tags,
                      p.unit,p.frame_type,c.id AS category_id,c.name AS category_name,
                      c.path AS category_path,m.name AS manufacturer,q.name AS quality,
                      b.name AS device_brand,
                      COALESCE((SELECT json_agg(json_build_object('id',eligible.id,'canonical_key',eligible.id::text,
                                'name',eligible.name,'path',eligible.path,'aliases',eligible.normalization_tags)
                                ORDER BY eligible.path)
                                FROM tree eligible
                                WHERE eligible.effective_bot_enabled AND (
                                    eligible.id=p.category_id OR EXISTS (
                                        SELECT 1 FROM product_category_links pcl
                                        WHERE pcl.product_id=p.id AND pcl.category_id=eligible.id
                                    )
                                )),'[]'::json) AS bot_categories,
                      COALESCE((SELECT json_agg(json_build_object('brand',db.name,'model',dm.name)
                                ORDER BY db.name,dm.name)
                                FROM product_device_models pdm
                                JOIN device_models dm ON dm.id=pdm.device_model_id
                                JOIN brands db ON db.id=dm.brand_id
                                WHERE pdm.product_id=p.id),'[]'::json) AS compatible_models
               FROM products p
               JOIN tree c ON c.id=p.category_id AND c.effective_bot_enabled
               LEFT JOIN manufacturers m ON m.id=p.manufacturer_id
               LEFT JOIN quality_levels q ON q.id=p.quality_level_id
               LEFT JOIN brands b ON b.id=p.brand_id
               WHERE p.active=TRUE
                 AND p.price IS NOT NULL AND p.price > 0
                 AND upper(btrim(COALESCE(p.availability_label::text,''))) IN ('DISPONÍVEL','DISPONIVEL')
                 AND EXISTS (
                   SELECT 1 FROM tree eligible
                   WHERE eligible.effective_bot_enabled AND (
                       eligible.id=p.category_id OR EXISTS (
                           SELECT 1 FROM product_category_links pcl
                           WHERE pcl.product_id=p.id AND pcl.category_id=eligible.id
                       )
                   )
               )
               ORDER BY c.path,p.name"""
        ).fetchall()
    return {"categories": categories, "products": products}


@app.patch("/api/catalog/categories/{category_id}/normalization-tags")
def update_category_terms(category_id: str, payload: CategoryTermsIn):
    tags = list(dict.fromkeys(tag.strip() for tag in payload.normalization_tags if tag.strip()))
    if operational_catalog.configured():
        return operational_catalog.update_category_terms(category_id, tags)
    with db() as conn:
        row = conn.execute(
            "UPDATE product_categories SET normalization_tags=%s WHERE id=%s RETURNING normalization_tags",
            (tags, category_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Categoria não encontrada")
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('updated','catalog_option',%s,%s)",
            (category_id, json.dumps({"kind": "categories", "normalization_tags": tags})),
        )
        conn.commit()
    return row


@app.put("/api/catalog/{kind}/{option_id}")
def update_catalog_option(kind: str, option_id: str, payload: OptionIn):
    tables = {"categories": "product_categories", "brands": "brands",
              "manufacturers": "manufacturers", "quality-levels": "quality_levels"}
    table = tables.get(kind)
    if not table:
        raise HTTPException(status_code=404, detail="Cadastro não encontrado")
    if operational_catalog.configured():
        if kind == "categories":
            if payload.minimum_stock_default is not None:
                raise HTTPException(status_code=409, detail="Mínimo padrão por categoria ainda não está habilitado no catálogo operacional")
            return operational_catalog.save_category(payload.model_dump(exclude_unset=True), option_id)
        if kind == "brands":
            return operational_catalog.save_brand(payload.model_dump(), option_id)
        raise HTTPException(status_code=409, detail="Fabricante da peça e qualidade são atributos por produto no catálogo operacional.")
    with db() as conn:
        if table == "product_categories":
            tags = list(dict.fromkeys(tag.strip() for tag in payload.normalization_tags if tag.strip()))
            if 'normalization_tags' not in payload.model_fields_set:
                tags = None
            if payload.parent_id:
                cycle = conn.execute(
                    """WITH RECURSIVE descendants AS (
                         SELECT id FROM product_categories WHERE id=%s
                         UNION ALL SELECT child.id FROM product_categories child
                         JOIN descendants parent ON child.parent_id=parent.id
                       ) SELECT 1 FROM descendants WHERE id=%s""",
                    (option_id, payload.parent_id),
                ).fetchone()
                if cycle:
                    raise HTTPException(status_code=409, detail="Uma categoria não pode ser subordinada a si mesma ou a uma descendente")
            row = conn.execute(
                """UPDATE product_categories SET name=%s,description=%s,parent_id=%s,
                   bot_enabled=COALESCE(%s,bot_enabled),normalization_tags=COALESCE(%s,normalization_tags),minimum_stock_default=%s,
                   monitor_stock=COALESCE(%s,monitor_stock)
                   WHERE id=%s RETURNING *""",
                (payload.name.strip(), payload.description, payload.parent_id or None,
                 payload.bot_enabled, tags, payload.minimum_stock_default, payload.monitor_stock, option_id),
            ).fetchone()
        elif table == "quality_levels":
            row = conn.execute(
                "UPDATE quality_levels SET name=%s,description=%s WHERE id=%s RETURNING *",
                (payload.name.strip(), payload.description, option_id),
            ).fetchone()
        else:
            row = conn.execute(
                f"UPDATE {table} SET name=%s WHERE id=%s RETURNING *",
                (payload.name.strip(), option_id),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cadastro não encontrado")
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('updated','catalog_option',%s,%s)",
            (option_id, json.dumps({"kind": kind, "name": payload.name.strip()})),
        )
        conn.commit()
    return row


@app.patch("/api/catalog/categories/{category_id}/status")
def set_catalog_category_active(category_id: str, payload: CategoryActiveIn):
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="Arquivamento de categorias indisponível no catálogo operacional")
    try:
        category_uuid = str(UUID(category_id))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Identificador de categoria inválido")

    with db() as conn:
        category = conn.execute(
            """SELECT id,name,parent_id,active,bot_enabled,normalization_tags
               FROM product_categories WHERE id=%s FOR UPDATE""",
            (category_uuid,),
        ).fetchone()
        if not category:
            raise HTTPException(status_code=404, detail="Categoria não encontrada")
        if category["active"] == payload.active:
            return category

        path_row = conn.execute(
            """WITH RECURSIVE tree AS (
                   SELECT id,name,parent_id,name::text AS path FROM product_categories WHERE parent_id IS NULL
                   UNION ALL
                   SELECT child.id,child.name,child.parent_id,(parent.path || ' / ' || child.name)::text
                   FROM product_categories child JOIN tree parent ON child.parent_id=parent.id
               ) SELECT path FROM tree WHERE id=%s""",
            (category_uuid,),
        ).fetchone()
        path = path_row["path"] if path_row else category["name"]
        if _is_legacy_bot_category({"id": category_uuid, "name": category["name"], "path": path}):
            raise HTTPException(status_code=409, detail="As categorias de Telas e Baterias não podem ser arquivadas por este painel")

        if payload.active:
            if category["parent_id"]:
                parent = conn.execute(
                    "SELECT active FROM product_categories WHERE id=%s",
                    (category["parent_id"],),
                ).fetchone()
                if not parent or not parent["active"]:
                    raise HTTPException(status_code=409, detail="Reative primeiro a categoria pai")
            row = conn.execute(
                "UPDATE product_categories SET active=TRUE,bot_enabled=FALSE WHERE id=%s AND active=FALSE RETURNING *",
                (category_uuid,),
            ).fetchone()
            event = "reactivated"
        else:
            if category["bot_enabled"]:
                raise HTTPException(status_code=409, detail="Desative o atendimento da categoria antes de arquivá-la")
            children = conn.execute(
                "SELECT count(*)::int AS total FROM product_categories WHERE parent_id=%s",
                (category_uuid,),
            ).fetchone()["total"]
            if children:
                raise HTTPException(status_code=409, detail="Mova ou arquive as subcategorias antes de arquivar esta categoria")
            products = conn.execute(
                """SELECT count(DISTINCT p.id)::int AS total FROM products p
                   WHERE p.category_id=%s OR EXISTS (
                       SELECT 1 FROM product_category_links pcl
                       WHERE pcl.product_id=p.id AND pcl.category_id=%s
                   )""",
                (category_uuid, category_uuid),
            ).fetchone()["total"]
            if products:
                raise HTTPException(status_code=409, detail="A categoria ainda está vinculada a produtos; nenhum registro foi alterado")
            row = conn.execute(
                "UPDATE product_categories SET active=FALSE,bot_enabled=FALSE WHERE id=%s AND active=TRUE RETURNING *",
                (category_uuid,),
            ).fetchone()
            event = "archived"
        if not row:
            raise HTTPException(status_code=409, detail="O estado da categoria mudou; atualize a página e tente novamente")
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES (%s,'catalog_category',%s,%s)",
            (event, category_uuid, json.dumps({"name": category["name"], "path": path})),
        )
        conn.commit()
    return row


@app.post("/api/device-models")
def create_device_model(payload: DeviceModelIn):
    normalized = " ".join(payload.name.split()).casefold()
    if operational_catalog.configured():
        return operational_catalog.save_device_model(payload.model_dump())
    with db() as conn:
        brand = conn.execute("SELECT id FROM brands WHERE id=%s AND active=TRUE", (payload.brand_id,)).fetchone()
        if not brand:
            raise HTTPException(status_code=404, detail="Fabricante do aparelho não encontrado")
        row = conn.execute(
            """INSERT INTO device_models(brand_id,name,normalized_name,network_generation) VALUES (%s,%s,%s,%s)
               ON CONFLICT(brand_id,normalized_name) DO UPDATE SET
                   active=TRUE,
                   network_generation=COALESCE(EXCLUDED.network_generation,device_models.network_generation)
               RETURNING id,brand_id,name,normalized_name,network_generation,active""",
            (payload.brand_id, payload.name.strip(), normalized, payload.network_generation),
        ).fetchone()
        family_key = device_model_family_key(payload.name)
        model_rows = conn.execute(
            "SELECT id,name FROM device_models WHERE brand_id=%s AND active=TRUE",
            (payload.brand_id,),
        ).fetchall()
        alias_targets = [item["id"] for item in model_rows if device_model_family_key(item["name"]) == family_key]
        if row["id"] not in alias_targets:
            alias_targets.append(row["id"])
        if payload.network_generation:
            conn.execute("UPDATE device_models SET network_generation=%s WHERE id=ANY(%s::uuid[])",
                         (payload.network_generation, alias_targets))
        for alias in payload.aliases:
            clean_alias = " ".join(alias.split())
            normalized_alias = normalize_model_alias(clean_alias)
            if not normalized_alias:
                continue
            conflicts = conn.execute(
                """SELECT dm.name FROM device_model_aliases a
                   JOIN device_models dm ON dm.id=a.device_model_id
                   WHERE dm.brand_id=%s AND a.normalized_alias=%s""",
                (payload.brand_id, normalized_alias),
            ).fetchall()
            conflict = next((item for item in conflicts if device_model_family_key(item["name"]) != family_key), None)
            if conflict:
                raise HTTPException(status_code=409, detail=f"O código/alias {clean_alias} já está associado a {conflict['name']} neste fabricante")
            for model_id in alias_targets:
                conn.execute(
                    """INSERT INTO device_model_aliases(device_model_id,alias,normalized_alias)
                       VALUES (%s,%s,%s) ON CONFLICT(device_model_id,normalized_alias)
                       DO UPDATE SET alias=EXCLUDED.alias""",
                    (model_id, clean_alias, normalized_alias),
                )
        conn.execute(
            "INSERT INTO audit_events(event_type,entity_type,entity_id,payload) VALUES ('created','device_model',%s,%s)",
            (row["id"], json.dumps({"brand_id": payload.brand_id, "name": row["name"], "network_generation": payload.network_generation})),
        )
        conn.commit()
    return row


def _sheets_sources() -> list[dict[str, Any]]:
    if not GOOGLE_SHEETS_IMPORT_ENABLED:
        return []
    raw = os.getenv("GOOGLE_SHEETS_SOURCES_JSON", "").strip()
    if raw:
        sources = json.loads(raw)
        if not isinstance(sources, list):
            raise ValueError("GOOGLE_SHEETS_SOURCES_JSON deve conter uma lista")
        if sources:
            return sources
    credentials_file = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE")
    spreadsheet_id = os.getenv("GOOGLE_SPREADSHEET_ID")
    sheet_range = os.getenv("GOOGLE_SHEETS_RANGE")
    if spreadsheet_id and sheet_range:
        return [{"source_name": "google_sheets", "spreadsheet_id": spreadsheet_id, "range": sheet_range}]
    if os.getenv("GOOGLE_SHEETS_DISABLE_OFFICIAL_SOURCES", "").lower() in {"1", "true", "yes"}:
        return []
    return [
        {"source_name": "google_sheets_telas", "mode": "screen_matrix", "category": "Telas/Frontais",
         "spreadsheet_id": os.getenv("GOOGLE_SCREEN_SPREADSHEET_ID", SCREEN_SPREADSHEET_ID),
         "range": os.getenv("GOOGLE_SCREEN_RANGE", SCREEN_RANGE)},
        {"source_name": "google_sheets_baterias", "mode": "battery_matrix", "category": "Baterias",
         "spreadsheet_id": os.getenv("GOOGLE_BATTERY_SPREADSHEET_ID", BATTERY_SPREADSHEET_ID),
         "range": f"'{os.getenv('GOOGLE_BATTERY_SHEET_NAME', BATTERY_SHEET_NAME)}'!1:{max(100, int(os.getenv('GOOGLE_BATTERY_MAX_ROW', str(BATTERY_MAX_ROW))))}"},
    ]


def _cell_text(row: dict[str, Any], columns: dict[str, str], field: str) -> str:
    column = columns.get(field)
    return str(row.get(column, "") or "").strip() if column else ""


def _money(value: str) -> float | None:
    raw = re.sub(r"[^0-9,.-]", "", value)
    if not raw:
        return None
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    try:
        return float(Decimal(raw))
    except InvalidOperation:
        return None


def _parse_generic_source(service, source: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int]:
    spreadsheet_id = str(source.get("spreadsheet_id") or "").strip()
    sheet_range = str(source.get("range") or "").strip()
    columns = source.get("columns") or {}
    if not spreadsheet_id or not sheet_range or not columns:
        raise ValueError(f"Fonte {source.get('source_name', 'sheets')}: configure ID, faixa e mapeamento de colunas")
    values = service.spreadsheets().values().get(spreadsheetId=spreadsheet_id, range=sheet_range).execute().get("values", [])
    if not values:
        return [], 0, 0
    headers = [str(item).strip() or f"coluna_{index + 1}" for index, item in enumerate(values[0])]
    items: list[dict[str, Any]] = []
    skipped = 0
    source_name = str(source.get("source_name") or spreadsheet_id)
    for row_number, raw_row in enumerate(values[1:], start=2):
        payload = {headers[pos]: raw_row[pos] if pos < len(raw_row) else None for pos in range(len(headers))}
        brand = _cell_text(payload, columns, "brand")
        model = _cell_text(payload, columns, "model")
        price = _money(_cell_text(payload, columns, "price"))
        if not brand or not model or price is None or not source.get("category"):
            skipped += 1
            continue
        frame = _cell_text(payload, columns, "frame").casefold().replace(" ", "_")
        frame_type = "com_aro" if frame in {"com_aro", "com_aro_sim", "aro", "sim"} else "sem_aro" if frame in {"sem_aro", "sem_aro_sim", "sem_aro_nao", "sem"} else None
        external_key = _cell_text(payload, columns, "key") or "|".join((brand.casefold(), model.casefold(), _cell_text(payload, columns, "quality").casefold(), frame)) or str(row_number)
        items.append({
            "brand": brand, "model": model, "price": Decimal(str(price)),
            "availability": _cell_text(payload, columns, "availability") or None,
            "category": str(source["category"]), "source": source_name,
            "external_key": external_key, "source_row": row_number,
            "quality": _cell_text(payload, columns, "quality") or None,
            "frame_type": frame_type,
            "description": _cell_text(payload, columns, "description") or None,
            "name": _cell_text(payload, columns, "name") or None,
        })
    return items, len(values) - 1, skipped


@app.post("/api/sync/google-sheets")
def sync_google_sheets():
    if not GOOGLE_SHEETS_IMPORT_ENABLED:
        raise HTTPException(
            status_code=410,
            detail="Importação do Google Sheets desativada; cadastre e atualize produtos no banco do painel.",
        )
    with db() as conn:
        if _panel_database_authoritative(conn):
            raise HTTPException(status_code=409, detail="O banco do painel é a fonte comercial; sincronização da planilha desativada")
    if operational_catalog.configured():
        raise HTTPException(status_code=409, detail="A sincronização oficial existente já grava no catálogo operacional. A importação paralela do painel foi bloqueada para evitar divergências.")
    credentials_file = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE")
    try:
        sources = _sheets_sources()
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="A configuração das fontes Google Sheets é inválida") from exc
    if not credentials_file or not sources:
        raise HTTPException(status_code=400, detail="Configure credenciais e as fontes/faixas das planilhas")
    if not Credentials or not build:
        raise HTTPException(status_code=500, detail="Bibliotecas do Google Sheets não instaladas")
    started = datetime.now(timezone.utc)
    scopes = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
    try:
        credentials = Credentials.from_service_account_file(credentials_file, scopes=scopes)
        service = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Não foi possível autenticar no Google Sheets") from exc
    try:
        fetched: list[tuple[dict[str, Any], list[dict[str, Any]], int, int]] = []
        for source in sources:
            mode = source.get("mode")
            if mode == "screen_matrix":
                values = service.spreadsheets().values().get(
                    spreadsheetId=source["spreadsheet_id"], range=source["range"]
                ).execute().get("values", [])
                items = parse_screen_rows(values)
            elif mode == "battery_matrix":
                response = service.spreadsheets().get(
                    spreadsheetId=source["spreadsheet_id"], ranges=[source["range"]], includeGridData=True
                ).execute()
                items = parse_battery_grid(response)
            else:
                items, source_seen, source_skipped = _parse_generic_source(service, source)
                fetched.append((source, items, source_seen, source_skipped))
                continue
            fetched.append((source, items, len(items), 0))

        seen = sum(source_seen for _, _, source_seen, _ in fetched)
        skipped = sum(source_skipped for _, _, _, source_skipped in fetched)
        run_id = None
        with db() as conn:
            if _panel_catalog_source(conn, lock=True) == "database":
                raise HTTPException(status_code=409, detail="O banco do painel é a fonte comercial; nenhuma linha foi importada")
            locked = conn.execute("SELECT pg_try_advisory_xact_lock(hashtext('atual-pecas-sheets-sync')) AS locked").fetchone()["locked"]
            if not locked:
                raise HTTPException(status_code=409, detail="Já existe uma sincronização em andamento")
            run = conn.execute(
                "INSERT INTO sync_runs (source_name,status,started_at) VALUES (%s,%s,%s) RETURNING id",
                ("google_sheets_catalog", "running", started),
            ).fetchone()
            run_id = run["id"]
            imported = 0
            for source, items, _, _ in fetched:
                category_names = {item["category"] for item in items}
                if len(category_names) > 1:
                    raise ValueError(f"A fonte {source['source_name']} aponta para múltiplas categorias")
                category_name = next(iter(category_names), str(source.get("category") or ""))
                category = conn.execute(
                    "SELECT id FROM product_categories WHERE lower(name)=lower(%s) AND active=TRUE LIMIT 1",
                    (category_name,),
                ).fetchone()
                if not category:
                    raise ValueError(f"Categoria oficial ausente no painel: {category_name}")
                for item in items:
                    brand = conn.execute(
                        "SELECT id,name FROM brands WHERE lower(name)=lower(%s) ORDER BY active DESC LIMIT 1",
                        (item["brand"],),
                    ).fetchone()
                    if not brand:
                        brand = conn.execute("INSERT INTO brands(name) VALUES (%s) RETURNING id,name", (item["brand"],)).fetchone()
                    normalized_model = " ".join(item["model"].split()).casefold()
                    model = conn.execute(
                        """INSERT INTO device_models(brand_id,name,normalized_name) VALUES (%s,%s,%s)
                           ON CONFLICT(brand_id,normalized_name) DO UPDATE SET name=EXCLUDED.name,active=TRUE RETURNING id""",
                        (brand["id"], item["model"], normalized_model),
                    ).fetchone()
                    quality_id = None
                    if item.get("quality"):
                        quality = conn.execute(
                            "SELECT id FROM quality_levels WHERE lower(name)=lower(%s) ORDER BY active DESC LIMIT 1",
                            (item["quality"],),
                        ).fetchone()
                        if not quality:
                            quality = conn.execute("INSERT INTO quality_levels(name) VALUES (%s) RETURNING id", (item["quality"],)).fetchone()
                        quality_id = quality["id"]
                    key = item["external_key"]
                    existing = conn.execute(
                        "SELECT product_id FROM product_sources WHERE source_name=%s AND external_key=%s",
                        (item["source"], key),
                    ).fetchone()
                    product_name = item.get("name") or f"{'Tela' if category_name == 'Telas/Frontais' else 'Bateria' if category_name == 'Baterias' else category_name} {item['brand']} {item['model']}"
                    if existing:
                        product_id = existing["product_id"]
                        conn.execute(
                            """UPDATE products SET name=%s,description=%s,category_id=%s,brand_id=%s,
                               quality_level_id=%s,frame_type=%s,price=%s,availability_label=%s,
                               active=TRUE,updated_at=now() WHERE id=%s""",
                            (product_name, item.get("description"), category["id"], brand["id"], quality_id, item.get("frame_type"), item["price"], item["availability"], product_id),
                        )
                    else:
                        sequence = conn.execute("SELECT nextval('products_product_code_seq') AS value").fetchone()["value"]
                        product_code = category_product_code(
                            category_name, sequence,
                            brand_name=brand["name"],
                            product_name=product_name,
                        )
                        product = conn.execute(
                            """INSERT INTO products(product_code,name,description,category_id,brand_id,quality_level_id,
                               frame_type,price,availability_label) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                            (product_code, product_name, item.get("description"), category["id"], brand["id"], quality_id,
                             item.get("frame_type"), item["price"], item["availability"]),
                        ).fetchone()
                        product_id = product["id"]
                        conn.execute(
                            "INSERT INTO product_sources(source_name,external_key,product_id) VALUES (%s,%s,%s)",
                            (item["source"], key, product_id),
                        )
                    conn.execute(
                        """INSERT INTO source_records(source_name,entity_type,external_key,payload,synced_at)
                           VALUES (%s,'sheet_row',%s,%s,now())
                           ON CONFLICT(source_name,entity_type,external_key)
                           DO UPDATE SET payload=EXCLUDED.payload,synced_at=now()""",
                        (item["source"], key, json.dumps({k: str(v) if isinstance(v, Decimal) else v for k, v in item.items()}, ensure_ascii=False)),
                    )
                    conn.execute(
                        "UPDATE product_sources SET last_seen_at=now() WHERE source_name=%s AND external_key=%s",
                        (item["source"], key),
                    )
                    # These known battery references are parts, not phone models.
                    # Other sync fields and all pre-existing links remain unchanged.
                    if not (item.get("source") == "google_sheets_baterias" and
                            re.match(r"^\s*(?:HG30|JG30|JK50|BN59|BLP877)\b", item["model"], re.IGNORECASE)):
                        conn.execute(
                            "INSERT INTO product_device_models(product_id,device_model_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                            (product_id, model["id"]),
                        )
                    imported += 1
            run_status = "success"
            conn.execute(
                "UPDATE sync_runs SET status=%s,rows_seen=%s,rows_written=%s,finished_at=now() WHERE id=%s",
                (run_status, seen, imported, run_id),
            )
            conn.commit()
        if imported:
            _invalidate_product_caches()
        return {"status": "partial" if skipped else "success", "rows_seen": seen, "rows_written": imported, "rows_skipped_unmapped": skipped}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Sincronização de catálogo falhou")
        if run_id:
            try:
                with db() as conn:
                    conn.execute(
                        "UPDATE sync_runs SET status='failed',error_message=%s,finished_at=now() WHERE id=%s",
                        (str(exc)[:1000], run_id),
                    )
                    conn.commit()
            except Exception:
                logger.exception("Não foi possível registrar falha da sincronização")
        raise HTTPException(status_code=502, detail="Falha na sincronização do catálogo. Nenhum dado parcial foi aplicado.") from exc


# These endpoints fall under /api/admin/ and therefore require an administrator
# in panel_auth.route_policy. They never expose credentials or chatbot messages.
STATISTICS_COOKIE = 'atual_statistics_unlock'
STATISTICS_UNLOCK_SECONDS = 1800


def _statistics_principal(request: Request) -> str:
    user = request.state.panel_user
    identity = str(user.get('session_id') or ('external:' + str(user.get('username',''))))
    return hashlib.sha256(identity.encode('utf-8')).hexdigest()


def _statistics_unlocked(conn, request: Request) -> bool:
    token = request.cookies.get(STATISTICS_COOKIE)
    if not token:
        return False
    return bool(conn.execute("""SELECT 1 FROM panel_statistics_unlocks
        WHERE token_digest=%s AND principal_digest=%s AND expires_at>now()""",
        (token_digest(token),_statistics_principal(request))).fetchone())


def _statistics_grant(conn, request: Request) -> str:
    token = new_session_token()
    conn.execute("DELETE FROM panel_statistics_unlocks WHERE expires_at<=now()")
    conn.execute("""INSERT INTO panel_statistics_unlocks(token_digest,principal_digest,expires_at)
        VALUES (%s,%s,now()+(%s * interval '1 second'))""",
        (token_digest(token),_statistics_principal(request),STATISTICS_UNLOCK_SECONDS))
    return token


def _statistics_cookie_response(token: str) -> JSONResponse:
    response = JSONResponse({'configured':True,'unlocked':True})
    response.set_cookie(STATISTICS_COOKIE,token,max_age=STATISTICS_UNLOCK_SECONDS,httponly=True,
                        secure=cookie_secure(),samesite='strict',path='/')
    return response


def _statistics_check_attempts(conn, principal: str) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('statistics:' + principal,))
    row = conn.execute("""SELECT failure_count,last_failure>now()-interval '15 minutes' AS recent
        FROM panel_statistics_attempts WHERE principal_digest=%s""",(principal,)).fetchone()
    if row and row['recent'] and row['failure_count']>=5:
        raise HTTPException(status_code=429,detail='Muitas tentativas. Aguarde 15 minutos e tente novamente.')


def _statistics_failed_attempt(conn, principal: str) -> None:
    conn.execute("""INSERT INTO panel_statistics_attempts(principal_digest,failure_count,last_failure)
        VALUES (%s,1,now()) ON CONFLICT (principal_digest) DO UPDATE SET
        failure_count=CASE WHEN panel_statistics_attempts.last_failure>now()-interval '15 minutes'
                           THEN panel_statistics_attempts.failure_count+1 ELSE 1 END,last_failure=now()""",(principal,))


@app.get('/api/admin/statistics/password')
def statistics_password_status(request: Request):
    with db() as conn:
        security = conn.execute('SELECT password_hash IS NOT NULL AS configured,protection_enabled AS enabled FROM panel_statistics_security WHERE singleton=TRUE').fetchone()
        if not security:
            raise HTTPException(status_code=503,detail='Proteção das estatísticas indisponível')
        return {'configured':security['configured'],'enabled':security['enabled'],
                'unlocked':bool(not security['enabled'] or (security['configured'] and _statistics_unlocked(conn,request)))}


@app.post('/api/admin/statistics/password')
def set_statistics_password(payload: StatisticsPasswordIn, request: Request):
    new_hash = hash_password(payload.password,min_length=8)
    principal = _statistics_principal(request)
    failed = False
    with db() as conn:
        _statistics_check_attempts(conn,principal)
        row = conn.execute('SELECT password_hash FROM panel_statistics_security WHERE singleton=TRUE FOR UPDATE').fetchone()
        if not row:
            raise HTTPException(status_code=503,detail='Proteção das estatísticas indisponível')
        if row['password_hash'] and not verify_password(payload.current_password or '',row['password_hash'],min_length=8):
            _statistics_failed_attempt(conn,principal)
            failed = True
        else:
            conn.execute('UPDATE panel_statistics_security SET password_hash=%s,protection_enabled=CASE WHEN %s THEN TRUE ELSE protection_enabled END,updated_at=now() WHERE singleton=TRUE',(new_hash,payload.activate))
            conn.execute('DELETE FROM panel_statistics_unlocks')
            conn.execute('DELETE FROM panel_statistics_attempts WHERE principal_digest=%s',(principal,))
            token = _statistics_grant(conn,request)
    if failed:
        raise HTTPException(status_code=403,detail='Senha atual inválida')
    return _statistics_cookie_response(token)


@app.post('/api/admin/statistics/unlock')
def unlock_statistics(payload: StatisticsUnlockIn, request: Request):
    principal = _statistics_principal(request)
    failed = False
    with db() as conn:
        _statistics_check_attempts(conn,principal)
        row = conn.execute('SELECT password_hash FROM panel_statistics_security WHERE singleton=TRUE FOR SHARE').fetchone()
        if not row or not row['password_hash']:
            raise HTTPException(status_code=409,detail='Defina primeiro a senha das estatísticas')
        if not verify_password(payload.password,row['password_hash'],min_length=8):
            _statistics_failed_attempt(conn,principal)
            failed = True
        else:
            conn.execute('DELETE FROM panel_statistics_attempts WHERE principal_digest=%s',(principal,))
            token = _statistics_grant(conn,request)
    if failed:
        raise HTTPException(status_code=403,detail='Senha das estatísticas inválida')
    return _statistics_cookie_response(token)


@app.post('/api/admin/statistics/protection')
def set_statistics_protection(payload: StatisticsProtectionIn, request: Request):
    principal = _statistics_principal(request)
    failed = False
    with db() as conn:
        _statistics_check_attempts(conn,principal)
        row = conn.execute('SELECT password_hash FROM panel_statistics_security WHERE singleton=TRUE FOR UPDATE').fetchone()
        if not row or not row['password_hash']:
            raise HTTPException(status_code=409,detail='Defina primeiro a senha das estatísticas')
        if not verify_password(payload.password,row['password_hash'],min_length=8):
            _statistics_failed_attempt(conn,principal)
            failed = True
        else:
            conn.execute('UPDATE panel_statistics_security SET protection_enabled=%s,updated_at=now() WHERE singleton=TRUE',(payload.enabled,))
            conn.execute('DELETE FROM panel_statistics_unlocks')
            conn.execute('DELETE FROM panel_statistics_attempts WHERE principal_digest=%s',(principal,))
            token = _statistics_grant(conn,request) if payload.enabled else None
    if failed:
        raise HTTPException(status_code=403,detail='Senha das estatísticas inválida')
    if token:
        return _statistics_cookie_response(token)
    response=JSONResponse({'configured':True,'enabled':False,'unlocked':True})
    response.delete_cookie(STATISTICS_COOKIE,path='/',secure=cookie_secure(),httponly=True,samesite='strict')
    return response


@app.post('/api/admin/statistics/lock')
def lock_statistics(request: Request):
    token = request.cookies.get(STATISTICS_COOKIE)
    if token:
        with db() as conn:
            conn.execute('DELETE FROM panel_statistics_unlocks WHERE token_digest=%s AND principal_digest=%s',
                         (token_digest(token),_statistics_principal(request)))
    response = JSONResponse({'unlocked':False})
    response.delete_cookie(STATISTICS_COOKIE,path='/',secure=cookie_secure(),httponly=True,samesite='strict')
    return response


FINANCE_COOKIE = 'atual_finance_unlock'
FINANCE_UNLOCK_SECONDS = 1800


def _finance_allowed(conn, request: Request) -> bool:
    user = getattr(request.state, 'panel_user', {}) or {}
    # Only the trusted, signed proxy assertion represents the owner account.
    if user.get('external_admin') is True and user.get('username') == 'silvana-master':
        return True
    user_id = user.get('user_id')
    if not user_id:
        return False
    return bool(conn.execute('SELECT 1 FROM panel_finance_users WHERE user_id=%s', (user_id,)).fetchone())


def _finance_require(conn, request: Request, unlocked: bool = False):
    if not _finance_allowed(conn, request):
        raise HTTPException(status_code=403, detail='Acesso ao financeiro não autorizado')
    if unlocked:
        token = request.cookies.get(FINANCE_COOKIE)
        if not token or not conn.execute('''SELECT 1 FROM panel_finance_unlocks
            WHERE token_digest=%s AND principal_digest=%s AND expires_at>now()''',
            (token_digest(token), _statistics_principal(request))).fetchone():
            raise HTTPException(status_code=403, detail='Desbloqueie o financeiro com a senha')


def _finance_response(token: str):
    response = JSONResponse({'configured': True, 'unlocked': True})
    response.set_cookie(FINANCE_COOKIE, token, max_age=FINANCE_UNLOCK_SECONDS, httponly=True,
                        secure=cookie_secure(), samesite='strict', path='/')
    return response


def _finance_grant(conn, request: Request):
    token = new_session_token()
    conn.execute('DELETE FROM panel_finance_unlocks WHERE expires_at<=now()')
    conn.execute('''INSERT INTO panel_finance_unlocks(token_digest,principal_digest,expires_at)
                    VALUES (%s,%s,now()+interval '30 minutes')''',
                 (token_digest(token), _statistics_principal(request)))
    return token


def _finance_check_attempts(conn, principal: str):
    conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('finance:' + principal,))
    row = conn.execute('''SELECT failure_count,last_failure>now()-interval '15 minutes' AS recent
                          FROM panel_finance_attempts WHERE principal_digest=%s''', (principal,)).fetchone()
    if row and row['recent'] and row['failure_count'] >= 5:
        raise HTTPException(status_code=429, detail='Muitas tentativas. Aguarde 15 minutos.')


def _finance_failure(conn, principal: str):
    conn.execute('''INSERT INTO panel_finance_attempts(principal_digest,failure_count,last_failure)
      VALUES (%s,1,now()) ON CONFLICT(principal_digest) DO UPDATE SET
      failure_count=CASE WHEN panel_finance_attempts.last_failure>now()-interval '15 minutes'
      THEN panel_finance_attempts.failure_count+1 ELSE 1 END,last_failure=now()''', (principal,))


def _verify_finance_password_for_action(conn, request: Request, password: str | None, *, action: str):
    """Reuse the finance password hash, attempt limit and lockout for sensitive order actions."""
    if not password:
        raise HTTPException(status_code=422, detail=f"Informe a senha do financeiro para autorizar {action}")
    principal = _statistics_principal(request)
    _finance_check_attempts(conn, principal)
    row = conn.execute('SELECT password_hash FROM panel_finance_security WHERE singleton FOR SHARE').fetchone()
    if not row or not row['password_hash']:
        raise HTTPException(status_code=409, detail='Crie primeiro a senha do financeiro')
    if not verify_password(password, row['password_hash'], min_length=8):
        _finance_failure(conn, principal)
        conn.commit()
        raise HTTPException(status_code=403, detail='Senha do financeiro inválida')
    conn.execute('DELETE FROM panel_finance_attempts WHERE principal_digest=%s', (principal,))


@app.get("/api/admin/finance/credits")
def search_finance_credits(request: Request, search: str = Query("", max_length=120),
                           positive: bool = False, offset: int = Query(0, ge=0)):
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        pattern = f"%{search.strip()}%"
        return conn.execute(
            """SELECT c.id,c.name,c.phone,entry.balance_after AS balance
               FROM contacts c
               JOIN LATERAL (SELECT balance_after FROM customer_credit_entries
                   WHERE customer_id=c.id ORDER BY id DESC LIMIT 1) entry ON TRUE
               WHERE c.contact_type='cliente'
               AND COALESCE(c.metadata->>'wa4_technical_customer','false') <> 'true'
               AND (c.name ILIKE %s OR c.phone ILIKE %s)
               AND (NOT %s OR entry.balance_after>0)
               ORDER BY c.name,c.id LIMIT 50 OFFSET %s""",
            (pattern, pattern, positive, offset),
        ).fetchall()


@app.get("/api/admin/finance/credits/report")
def finance_credit_report(
    request: Request, customer_id: UUID | None = None, start: date | None = None,
    end: date | None = None, kind: Literal["credito", "compra", "retirada"] | None = None,
    search: str = Query("", max_length=120), positive: bool = False,
):
    if start and end and start > end:
        raise HTTPException(422, "O período inicial deve vir antes do final")
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        customer = None
        if customer_id:
            customer = conn.execute(
                "SELECT id,name FROM contacts WHERE id=%s AND contact_type='cliente'", (customer_id,)
            ).fetchone()
            if not customer:
                raise HTTPException(404, "Cliente não encontrado")
        rows = finance_credit_entries(conn, customer_id, start, end, kind, search=search, positive=positive, limit=5001)
        if len(rows) > 5000:
            raise HTTPException(422, "Há mais de 5.000 lançamentos neste relatório. Reduza o período ou filtre por cliente.")
        totals = {key: Decimal(0) for key in ("credito", "compra", "retirada")}
        for row in rows:
            totals[row["kind"]] += row["amount"]
        return {"customer": customer, "items": rows, "totals": totals,
                "generated_at": datetime.now(BRAZIL_TZ)}


def finance_credit_entries(conn, customer_id, start, end, kind, *, before=None, search="", positive=False, limit=51):
    pattern = f"%{search.strip()}%"
    since = _day_bound(start) if start else None
    until = _day_bound(end,next_day=True) if end else None
    return conn.execute("""
        SELECT e.id, e.kind, e.amount, e.balance_after, e.created_at, e.actor, e.consent,
               c.name AS customer_name,
               COALESCE(o.order_number, r.order_number_snapshot) AS order_number,
               o.requested_at AS order_date, o.source AS order_source, print_message.id AS print_message_id,
               r.return_number, r.return_type, r.created_at AS return_date,
               r.stock_effect_applied_at AS return_processed_at,
               r.product_name_snapshot AS product_name,
               r.replacement_product_name_snapshot AS replacement_name,
               r.financial_difference_snapshot AS return_difference,
               checkout.pickup_method, checkout.confirmed_at AS payment_date,
               checkout.credit_used AS order_credit_used
        FROM customer_credit_entries e
        JOIN contacts c ON c.id=e.customer_id
        LEFT JOIN customer_returns r ON r.id=e.return_id
        LEFT JOIN customer_orders o ON o.id=COALESCE(e.order_id,r.order_id)
        LEFT JOIN customer_order_checkouts checkout ON checkout.order_id=o.id
        LEFT JOIN print_agent_queue print_message ON print_message.order_id=o.id AND print_message.message_id IS NOT NULL
        WHERE (%s::uuid IS NULL OR e.customer_id=%s)
            AND (%s::text IS NULL OR e.kind=%s)
            AND (%s::timestamptz IS NULL OR e.created_at >= %s)
            AND (%s::timestamptz IS NULL OR e.created_at < %s)
            AND (%s::bigint IS NULL OR e.id<%s)
            AND (%s='' OR c.name ILIKE %s OR c.phone ILIKE %s)
            AND (NOT %s OR (SELECT last.balance_after FROM customer_credit_entries last
                            WHERE last.customer_id=e.customer_id ORDER BY last.id DESC LIMIT 1)>0)
        ORDER BY e.id DESC LIMIT %s
    """, (customer_id,customer_id,kind,kind,
          since,since,until,until,
          before,before,search.strip(),pattern,pattern,positive,limit)).fetchall()


@app.get("/api/admin/finance/credits/{customer_id}")
def finance_credit_statement(
    customer_id: UUID, request: Request, start: date | None = None, end: date | None = None,
    kind: Literal["credito", "compra", "retirada"] | None = None,
    before: int | None = Query(None, gt=0),
):
    if start and end and start > end:
        raise HTTPException(status_code=422, detail="O período inicial deve vir antes do final")
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        customer = conn.execute("SELECT id,name,phone FROM contacts WHERE id=%s AND contact_type='cliente'", (customer_id,)).fetchone()
        if not customer:
            raise HTTPException(status_code=404, detail="Cliente não encontrado")
        rows = finance_credit_entries(conn, customer_id, start, end, kind, before=before)
        return {"customer":customer, "balance":customer_credits.balance(conn, customer_id),
                "items":rows[:50], "next_before":rows[49]["id"] if len(rows)>50 else None}


@app.get("/api/admin/finance/credits/{customer_id}/orders")
def finance_credit_orders(customer_id: UUID, request: Request):
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        return conn.execute(
            """SELECT o.id,o.order_number FROM customer_orders o
               WHERE o.customer_id=%s AND o.status NOT IN ('cancelado','entregue')
                 AND NOT EXISTS (SELECT 1 FROM customer_order_checkouts cc WHERE cc.order_id=o.id)
               ORDER BY o.requested_at DESC LIMIT 50""", (customer_id,),
        ).fetchall()


@app.post("/api/admin/finance/credits/{customer_id}/withdraw")
def finance_credit_withdraw(customer_id: UUID, payload: CreditWithdrawalIn, request: Request):
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        entry = customer_credits.record(
            conn, customer_id, "retirada", payload.amount, _return_refund_actor_name(request),
            request_id=payload.request_id,
        )
        conn.commit()
        return entry


@app.get("/api/admin/finance/credits/{customer_id}/withdraw/{entry_id}")
def finance_credit_withdraw_receipt(customer_id: UUID, entry_id: int, request: Request):
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        row = conn.execute(
            """SELECT e.*,c.name AS customer_name FROM customer_credit_entries e JOIN contacts c ON c.id=e.customer_id
               WHERE e.customer_id=%s AND e.id=%s AND e.kind='retirada'""",
            (customer_id, entry_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cupom de retirada não encontrado")
        return row


@app.get('/api/admin/finance/status')
def finance_status(request: Request):
    with db() as conn:
        if not _finance_allowed(conn, request):
            return {'allowed': False}
        security = conn.execute('SELECT password_hash IS NOT NULL AS configured FROM panel_finance_security WHERE singleton').fetchone()
        if not security:
            raise HTTPException(status_code=503, detail='Proteção financeira indisponível')
        token = request.cookies.get(FINANCE_COOKIE)
        unlocked = bool(token and conn.execute('''SELECT 1 FROM panel_finance_unlocks
            WHERE token_digest=%s AND principal_digest=%s AND expires_at>now()''',
            (token_digest(token), _statistics_principal(request))).fetchone())
        return {'allowed': True, 'configured': security['configured'], 'unlocked': unlocked}


@app.post('/api/admin/finance/password')
def finance_password(payload: StatisticsPasswordIn, request: Request):
    principal = _statistics_principal(request)
    new_hash = hash_password(payload.password, min_length=8)
    failed = False
    with db() as conn:
        _finance_require(conn, request)
        _finance_check_attempts(conn, principal)
        row = conn.execute('SELECT password_hash FROM panel_finance_security WHERE singleton FOR UPDATE').fetchone()
        if not row:
            raise HTTPException(status_code=503, detail='Proteção financeira indisponível')
        if row['password_hash'] and not verify_password(payload.current_password or '', row['password_hash'], min_length=8):
            _finance_failure(conn, principal)
            failed = True
        else:
            conn.execute('UPDATE panel_finance_security SET password_hash=%s,updated_at=now() WHERE singleton', (new_hash,))
            conn.execute('DELETE FROM panel_finance_unlocks')
            conn.execute('DELETE FROM panel_finance_attempts WHERE principal_digest=%s', (principal,))
            token = _finance_grant(conn, request)
    if failed:
        raise HTTPException(status_code=403, detail='Senha atual inválida')
    return _finance_response(token)


@app.post('/api/admin/finance/unlock')
def finance_unlock(payload: StatisticsUnlockIn, request: Request):
    principal = _statistics_principal(request)
    failed = False
    with db() as conn:
        _finance_require(conn, request)
        _finance_check_attempts(conn, principal)
        row = conn.execute('SELECT password_hash FROM panel_finance_security WHERE singleton FOR SHARE').fetchone()
        if not row or not row['password_hash']:
            raise HTTPException(status_code=409, detail='Crie primeiro a senha do financeiro')
        if not verify_password(payload.password, row['password_hash'], min_length=8):
            _finance_failure(conn, principal)
            failed = True
        else:
            conn.execute('DELETE FROM panel_finance_attempts WHERE principal_digest=%s', (principal,))
            token = _finance_grant(conn, request)
    if failed:
        raise HTTPException(status_code=403, detail='Senha do financeiro inválida')
    return _finance_response(token)


@app.post('/api/admin/finance/lock')
def finance_lock(request: Request):
    with db() as conn:
        _finance_require(conn, request)
        token = request.cookies.get(FINANCE_COOKIE)
        if token:
            conn.execute('DELETE FROM panel_finance_unlocks WHERE token_digest=%s AND principal_digest=%s',
                         (token_digest(token), _statistics_principal(request)))
    response = JSONResponse({'unlocked': False})
    response.delete_cookie(FINANCE_COOKIE, path='/', secure=cookie_secure(), httponly=True, samesite='strict')
    return response


class FinanceProductCostIn(BaseModel):
    cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    expected_updated_at: datetime


@app.get('/api/admin/finance/products')
def finance_products(request: Request, search: str = Query(min_length=2, max_length=120)):
    search = search.strip()
    if len(search) < 2:
        raise HTTPException(status_code=422, detail='Digite pelo menos dois caracteres')
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        rows = conn.execute('''SELECT id::text,product_code,name,cost,price,updated_at FROM products
            WHERE active AND (name ILIKE %s OR product_code ILIKE %s)
            ORDER BY name,id LIMIT 30''', (f'%{search}%', f'%{search}%')).fetchall()
    return {'products': rows}


@app.patch('/api/admin/finance/products/{product_id}/cost')
def finance_product_cost(product_id: UUID, payload: FinanceProductCostIn, request: Request):
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        row = conn.execute('SELECT cost,updated_at FROM products WHERE id=%s FOR UPDATE', (product_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Produto não encontrado')
        if row['updated_at'] != payload.expected_updated_at:
            raise HTTPException(status_code=409, detail='Produto atualizado por outra pessoa. Pesquise novamente.')
        result = conn.execute('UPDATE products SET cost=%s,updated_at=now() WHERE id=%s RETURNING updated_at',
                              (payload.cost, product_id)).fetchone()
        conn.execute('''INSERT INTO audit_events(event_type,entity_type,entity_id,payload)
            VALUES ('product_cost_changed','product',%s,%s::jsonb)''',
            (product_id, json.dumps({'old_cost': str(row['cost']) if row['cost'] is not None else None,
             'new_cost': str(payload.cost) if payload.cost is not None else None,
             'actor': str((request.state.panel_user or {}).get('username') or '')[:160]})))
    return {'updated_at': result['updated_at']}


def finance_movement_rankings(conn, bounds, product_filter, values, return_seller, seller_id):
    rows = conn.execute(fr"""
        WITH movements AS (
            SELECT r.return_type, r.quantity,
                   COALESCE(r.product_id::text, r.product_name_snapshot) AS product_key,
                   COALESCE(p.product_code, '—') AS code,
                   COALESCE(p.name, r.product_name_snapshot, 'Produto não registrado') AS product_name,
                   r.customer_id::text AS customer_key,
                   COALESCE(c.name, r.customer_name_snapshot, 'Cliente não registrado') AS customer_name
            FROM customer_returns r
            LEFT JOIN products p ON p.id=r.product_id
            LEFT JOIN contacts c ON c.id=r.customer_id
            LEFT JOIN customer_return_sellers rs ON rs.return_id=r.id
            WHERE r.return_type IN ('devolucao','troca') AND r.status IN ('aprovada','concluida')
              AND r.stock_effect_applied_at >= %s AND r.stock_effect_applied_at < %s
              AND ({product_filter}) {return_seller}
        ), grouped AS (
            SELECT return_type, 'products' AS dimension, max(code) AS code,
                   max(product_name) AS name, sum(quantity) AS units, count(*) AS operations
            FROM movements GROUP BY return_type, product_key
            UNION ALL
            SELECT return_type, 'customers', NULL, max(customer_name), sum(quantity), count(*)
            FROM movements WHERE customer_key IS NOT NULL GROUP BY return_type, customer_key
        ), ranked AS (
            SELECT *, row_number() OVER (
                PARTITION BY return_type, dimension
                ORDER BY CASE WHEN dimension='products' THEN units ELSE operations END DESC, name, code, units DESC, operations DESC
            ) AS rank
            FROM grouped
        )
        SELECT return_type,dimension,code,name,units,operations FROM ranked WHERE rank<=30
        ORDER BY return_type, dimension, rank
    """, [*bounds, *values, *([seller_id] if seller_id else [])]).fetchall()
    rankings = {f"{dimension}_{kind}": [] for dimension in ("products", "customers")
                for kind in ("devolucao", "troca")}
    for row in rows:
        rankings[f"{row['dimension']}_{row['return_type']}"].append(row)
    return rankings


def finance_bot_rankings(conn, bounds):
    # As respostas comerciais registram a linha/modelo no cabeçalho, sem identificar variantes por SKU.
    return conn.execute(r"""
        WITH quotes AS (
            SELECT upper(regexp_replace(btrim((regexp_match(message_text,
                '^[^\r\n]*\mTem Sim(?:,\s*|[\r\n]+)([^\r\n]{1,160})', 'i'))[1]), '\s+', ' ', 'g')) AS name
            FROM ops.attendance_messages
            WHERE direction='OUT' AND message_kind='BOT_RESPONSE' AND occurred_at >= %s AND occurred_at < %s
              AND position('R$' in message_text)>0
        )
        SELECT name,count(*) AS operations FROM quotes
        WHERE name IS NOT NULL AND name<>'' AND position('R$' in name)=0
        GROUP BY name ORDER BY operations DESC,name LIMIT 30
    """, bounds).fetchall()


def finance_period(from_date, to_date):
    today = datetime.now(BRAZIL_TZ).date()
    start, end = from_date or today.replace(day=1), to_date or today
    if start > end or (end-start).days > 365:
        raise HTTPException(status_code=422, detail='Escolha um período válido de até 366 dias')
    return start, end


@app.get('/api/admin/finance/bot-ranking')
def finance_bot_ranking(request: Request, from_date: date | None = None, to_date: date | None = None):
    start, end = finance_period(from_date, to_date)
    bounds = [_day_bound(start), _day_bound(end, next_day=True)]
    with db() as conn:
        _finance_require(conn, request, unlocked=True)
        return finance_bot_rankings(conn, bounds)


@app.get('/api/admin/finance/report')
def finance_report(request: Request, from_date: date | None = None, to_date: date | None = None,
                   category_id: UUID | None = None, supplier_id: UUID | None = None,
                   brand_id: UUID | None = None, manufacturer_id: UUID | None = None,
                   quality_level_id: UUID | None = None, seller_id: UUID | None = None):
    start, end = finance_period(from_date, to_date)
    bounds = [_day_bound(start), _day_bound(end, next_day=True)]
    filters, values = [], []
    for column, value in (('category_id',category_id),('brand_id',brand_id),
                          ('manufacturer_id',manufacturer_id),('quality_level_id',quality_level_id)):
        if value:
            filters.append(f'p.{column}=%s'); values.append(value)
    if supplier_id:
        filters.append('EXISTS (SELECT 1 FROM product_suppliers ps WHERE ps.product_id=p.id AND ps.supplier_id=%s)')
        values.append(supplier_id)
    product_filter = ' AND '.join(filters) or 'TRUE'
    sale_seller = ' AND s.seller_id=%s' if seller_id else ''
    return_seller = ' AND rs.seller_id=%s' if seller_id else ''
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _finance_require(conn, request, unlocked=True)
        rows = conn.execute(f'''SELECT i.id AS item_id, i.product_id, o.customer_id, s.seller_id,
            p.product_code,
            i.product_name_snapshot AS product, i.quantity,
            i.unit_price_paid_snapshot AS price, i.unit_cost_reference_snapshot AS cost,
            o.customer_name_snapshot AS customer, COALESCE(s.seller_name_snapshot,'Não registrado') AS seller
            FROM customer_order_items i JOIN customer_orders o ON o.id=i.order_id
            LEFT JOIN customer_order_sellers s ON s.order_id=o.id
            LEFT JOIN products p ON p.id=i.product_id
            WHERE i.status='entregue' AND i.delivered_at >= %s AND i.delivered_at < %s
              AND ({product_filter}) {sale_seller} LIMIT 100001''', [*bounds,*values,*([seller_id] if seller_id else [])]).fetchall()
        if len(rows) > 100000:
            raise HTTPException(status_code=422, detail='Período muito amplo; reduza a consulta')
        catalog = conn.execute(f'''SELECT p.id,p.product_code,p.name FROM products p
            WHERE p.active AND ({product_filter}) ORDER BY p.name LIMIT 20001''', values).fetchall()
        if len(catalog) > 20000:
            raise HTTPException(status_code=422, detail='Muitos produtos; aplique um filtro')
        returns = conn.execute(f'''SELECT count(*) AS count, COALESCE(sum(r.quantity * r.unit_price_paid_snapshot),0) AS value
            FROM customer_returns r LEFT JOIN products p ON p.id=r.product_id
            LEFT JOIN customer_return_sellers rs ON rs.return_id=r.id
            WHERE r.return_type='devolucao' AND r.stock_effect_applied_at >= %s
              AND r.stock_effect_applied_at < %s AND r.stock_effect_snapshot->>'action'='returned_to_available_stock'
              AND ({product_filter}) {return_seller}''', [*bounds,*values,*([seller_id] if seller_id else [])]).fetchone()
        movement_rankings = finance_movement_rankings(conn, bounds, product_filter, values, return_seller, seller_id)
        credits = conn.execute("""
            WITH latest AS (
                SELECT DISTINCT ON (customer_id) balance_after
                FROM customer_credit_entries
                ORDER BY customer_id, id DESC
            )
            SELECT COALESCE(sum(balance_after),0) AS balance,
                   count(*) FILTER (WHERE balance_after>0) AS positive_customers,
                   (SELECT COALESCE(sum(amount),0) FROM customer_credit_entries
                    WHERE kind='credito' AND created_at >= %s AND created_at < %s) AS generated
            FROM latest
        """, bounds).fetchone()
        options = {
            'categories': conn.execute('SELECT id::text,name FROM product_categories ORDER BY name').fetchall(),
            'suppliers': conn.execute('SELECT id::text,name FROM suppliers WHERE active ORDER BY name').fetchall(),
            'brands': conn.execute('SELECT id::text,name FROM brands ORDER BY name').fetchall(),
            'manufacturers': conn.execute('SELECT id::text,name FROM manufacturers ORDER BY name').fetchall(),
            'qualities': conn.execute('SELECT id::text,name FROM quality_levels ORDER BY name').fetchall(),
            'sellers': conn.execute('SELECT id::text,display_name AS name FROM sales_staff ORDER BY display_name').fetchall(),
        }
    gross = Decimal(0); cost = Decimal(0); unpriced = 0; uncosted = 0
    products, sellers, customers = {}, {}, {}
    for product in catalog:
        products[str(product['id'])] = {'name':product['name'],'code':product['product_code'] or '—',
                                        'units':Decimal(0),'gross':Decimal(0)}
    for row in rows:
        qty = Decimal(str(row['quantity']))
        if row['price'] is None:
            unpriced += 1
            value = Decimal(0)
        else:
            value = qty * Decimal(str(row['price']))
            gross += value
        if row['cost'] is None:
            uncosted += 1
        else:
            cost += qty * Decimal(str(row['cost']))
        for bucket, key, label in ((products, row['product_id'] or row['item_id'], row['product']),
                                    (sellers, row['seller_id'], row['seller']),
                                    (customers, row['customer_id'], row['customer'])):
            entry = bucket.setdefault(str(key or 'unknown'), {'name': label or 'Não registrado', 'units': Decimal(0), 'gross': Decimal(0)})
            if bucket is products:
                entry.setdefault('code', row['product_code'] or '—')
            entry['units'] += qty; entry['gross'] += value
    rank = lambda bucket: sorted(bucket.values(), key=lambda x: x['gross'], reverse=True)[:30]
    return {'from_date': start, 'to_date': end, 'gross': gross, 'known_cost': cost,
            'uncosted_items': uncosted, 'unpriced_items': unpriced, 'returns': returns,
            'products': sorted(products.values(), key=lambda x: (-x['units'], x['name']))[:30],
            'least_products': sorted((products[str(p['id'])] for p in catalog), key=lambda x: (x['units'], x['name']))[:30],
            'sellers': rank(sellers), 'customers': rank(customers), 'options': options,
            'credits': credits, 'movement_rankings': movement_rankings, 'gross_products': rank(products), 'net_profit': None}


@app.get("/api/admin/commercial-statistics")
def commercial_statistics(
    request: Request,
    from_date: date | None = None, to_date: date | None = None,
    category_id: UUID | None = None, supplier_id: UUID | None = None,
    seller: str = Query(default="", max_length=180),
    search: str = Query(default="", max_length=120),
    offset: int = Query(default=0, ge=0, le=100000),
):
    with db() as conn:
        security=conn.execute('SELECT protection_enabled FROM panel_statistics_security WHERE singleton=TRUE').fetchone()
        if not security:
            raise HTTPException(status_code=503,detail='Proteção das estatísticas indisponível')
        if security['protection_enabled'] and not _statistics_unlocked(conn,request):
            raise HTTPException(status_code=403,detail='Desbloqueie as estatísticas com a senha')
    today = datetime.now(BRAZIL_TZ).date()
    start = from_date or today.replace(day=1)
    end = to_date or today
    if start > end or (end - start).days > 365:
        raise HTTPException(status_code=422, detail="Escolha um período válido de até 366 dias")
    days = (end-start).days+1
    previous_start = start-timedelta(days=days)
    args: list[Any] = [_day_bound(previous_start), _day_bound(end, next_day=True)]
    clauses = ["i.status='entregue'", "i.delivered_at >= %s", "i.delivered_at < %s"]
    product_filters, product_args = [], []
    if category_id:
        product_filters.append("p.category_id=%s"); product_args.append(category_id)
    if supplier_id:
        product_filters.append("EXISTS (SELECT 1 FROM product_suppliers ps WHERE ps.product_id=p.id AND ps.supplier_id=%s)"); product_args.append(supplier_id)
    if search.strip():
        product_filters.append("(p.name ILIKE %s OR COALESCE(p.product_code,'') ILIKE %s)")
        product_args.extend([f"%{search.strip()}%"]*2)
    product_clause = " AND ".join(product_filters) or "TRUE"
    args.extend(product_args)
    with db() as conn:
        # One consistent snapshot for all rankings and the prior period.
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        items = conn.execute(f"""
            SELECT i.id,i.order_id,i.product_id,i.product_name_snapshot,i.quantity,
                   i.unit_price_paid_snapshot,i.delivered_at,p.product_code,p.category_id,
                   pc.name AS category_name,o.customer_id,o.customer_name_snapshot,
                   os.seller_id::text AS seller_id,COALESCE(os.seller_name_snapshot,
                            NULLIF(btrim(o.metadata->>'seller_name'),''),NULLIF(btrim(o.metadata->>'vendedor'),'')) AS seller_name
            FROM customer_order_items i JOIN customer_orders o ON o.id=i.order_id
            LEFT JOIN customer_order_sellers os ON os.order_id=o.id
            LEFT JOIN products p ON p.id=i.product_id
            LEFT JOIN product_categories pc ON pc.id=p.category_id
            WHERE {' AND '.join(clauses)} AND ({product_clause}) LIMIT 100001
        """, args).fetchall()
        if len(items) > 100000:
            raise HTTPException(status_code=422, detail="Período muito amplo; reduza o intervalo para consultar todas as vendas")
        returns_args: list[Any] = [_day_bound(start), _day_bound(end, next_day=True), *product_args]
        returns = conn.execute(f"""
            SELECT r.product_id,r.product_name_snapshot,r.quantity,r.return_type,
                   r.stock_effect_applied_at,p.product_code,
                   rs.seller_id::text AS seller_id,rs.seller_name_snapshot AS seller_name
            FROM customer_returns r LEFT JOIN customer_orders o ON o.id=r.order_id
            LEFT JOIN customer_return_sellers rs ON rs.return_id=r.id
            LEFT JOIN products p ON p.id=r.product_id
            WHERE r.stock_effect_applied_at >= %s AND r.stock_effect_applied_at < %s
              AND r.stock_effect_snapshot->>'action' IN ('returned_to_available_stock','replacement_removed_from_available_stock')
              AND ({product_clause}) LIMIT 100001
        """, returns_args).fetchall()
        if len(returns) > 100000:
            raise HTTPException(status_code=422, detail="Período muito amplo; reduza o intervalo para consultar trocas e devoluções")
        products = conn.execute(f"""SELECT p.id,p.product_code,p.name,pc.name AS category_name
            FROM products p LEFT JOIN product_categories pc ON pc.id=p.category_id
            WHERE p.active AND ({product_clause}) ORDER BY p.name LIMIT 20001""", product_args).fetchall()
        if len(products) > 20000:
            raise HTTPException(status_code=422, detail="Muitos produtos; use um filtro de categoria ou fornecedor")
        categories = conn.execute("""SELECT DISTINCT c.id::text AS id,c.name FROM product_categories c
            JOIN products p ON p.category_id=c.id WHERE p.active ORDER BY c.name""").fetchall()
        suppliers = conn.execute("""SELECT DISTINCT s.id::text AS id,s.name FROM suppliers s
            JOIN product_suppliers ps ON ps.supplier_id=s.id JOIN products p ON p.id=ps.product_id
            WHERE p.active AND s.active ORDER BY s.name""").fetchall()
        seller_options = conn.execute("""SELECT 'id:'||s.id::text AS id,s.display_name AS name
            FROM sales_staff s UNION SELECT DISTINCT 'name:'||COALESCE(NULLIF(btrim(o.metadata->>'seller_name'),''),
            NULLIF(btrim(o.metadata->>'vendedor'),'')),COALESCE(NULLIF(btrim(o.metadata->>'seller_name'),''),NULLIF(btrim(o.metadata->>'vendedor'),''))
            FROM customer_orders o LEFT JOIN customer_order_sellers os ON os.order_id=o.id WHERE os.order_id IS NULL
            AND COALESCE(NULLIF(btrim(o.metadata->>'seller_name'),''),NULLIF(btrim(o.metadata->>'vendedor'),'')) IS NOT NULL ORDER BY name""").fetchall()

    product_map = {str(p['id']): {'id':str(p['id']),'code':p['product_code'] or '—',
        'name':p['name'],'category':p['category_name'] or '—','units':Decimal(0),
        'gross':Decimal(0),'unpriced':0,'returns':Decimal(0),'exchanges':Decimal(0)} for p in products}
    staff: dict[str, dict[str, Any]] = {}
    clients: dict[str, dict[str, Any]] = {}
    daily: dict[str, Decimal] = {}
    order_ids, unpriced = set(), 0
    for item in items:
        who = item['seller_name'] or 'Não registrado'
        who_key = 'id:'+item['seller_id'] if item['seller_id'] else ('name:'+who if item['seller_name'] else 'none')
        if seller and seller not in {who,who_key}:
            continue
        day = item['delivered_at'].astimezone(BRAZIL_TZ).date()
        cid = str(item['customer_id'] or 'sem-cliente')
        client = clients.setdefault(cid, {'name':item['customer_name_snapshot'] or 'Não registrado','current':set(),'previous':set()})
        client['current' if day >= start else 'previous'].add(str(item['order_id']))
        if day < start:
            continue
        qty = Decimal(str(item['quantity']))
        order_ids.add(str(item['order_id']))
        daily[day.isoformat()] = daily.get(day.isoformat(), Decimal(0)) + qty
        employee = staff.setdefault(who_key, {'id':who_key,'name':who,'orders':set(),'units':Decimal(0),'gross':Decimal(0),'unpriced':0,'returns':Decimal(0),'exchanges':Decimal(0)})
        employee['orders'].add(str(item['order_id'])); employee['units'] += qty
        key = str(item['product_id'] or ('manual:'+str(item['id'])))
        product = product_map.setdefault(key, {'id':key,'code':item['product_code'] or '—','name':item['product_name_snapshot'],
            'category':item['category_name'] or '—','units':Decimal(0),'gross':Decimal(0),'unpriced':0,'returns':Decimal(0),'exchanges':Decimal(0)})
        product['units'] += qty
        if item['unit_price_paid_snapshot'] is None:
            product['unpriced'] += 1; unpriced += 1; employee['unpriced'] += 1
        else:
            product['gross'] += qty*Decimal(str(item['unit_price_paid_snapshot'])); employee['gross'] += qty*Decimal(str(item['unit_price_paid_snapshot']))
    for item in returns:
        who = item['seller_name'] or 'Não registrado'
        who_key = 'id:'+item['seller_id'] if item['seller_id'] else ('name:'+who if item['seller_name'] else 'none')
        if seller and seller not in {who,who_key}:
            continue
        qty = Decimal(str(item['quantity']))
        key = str(item['product_id'] or '')
        product = product_map.get(key)
        if not product and key:
            product = product_map.setdefault(key, {'id':key,'code':item['product_code'] or '—',
                'name':item['product_name_snapshot'],'category':'—','units':Decimal(0),'gross':Decimal(0),
                'unpriced':0,'returns':Decimal(0),'exchanges':Decimal(0)})
        kind = 'returns' if item['return_type']=='devolucao' else 'exchanges'
        if product:
            product[kind] += qty
        employee = staff.setdefault(who_key, {'id':who_key,'name':who,'orders':set(),'units':Decimal(0),'gross':Decimal(0),'unpriced':0,'returns':Decimal(0),'exchanges':Decimal(0)})
        employee[kind] += qty
    product_list = list(product_map.values())
    sold_products = [item for item in product_list if item["units"] > 0]
    employees = [{**entry,'orders':len(entry['orders'])} for entry in staff.values()]
    customers = [{'name':entry['name'],'current':len(entry['current']),'previous':len(entry['previous']),
        'difference':len(entry['current'])-len(entry['previous'])} for entry in clients.values()]
    return_products = [x for x in product_list if x['returns'] or x['exchanges']]
    declining = [x for x in customers if x['difference'] < 0]
    total_units=sum((item['units'] for item in product_list),Decimal(0))
    total_gross=sum((item['gross'] for item in product_list),Decimal(0))
    return {'from_date':start,'to_date':end,'previous_from':previous_start,'previous_to':start-timedelta(days=1),
        'summary':{'orders':len(order_ids),'units':total_units,'gross':total_gross,'unpriced_items':unpriced,
                   'returns':sum((x['returns'] for x in employees),Decimal(0)),
                   'exchanges':sum((x['exchanges'] for x in employees),Decimal(0))},
        'best_products':sorted(sold_products,key=lambda x:(-x['units'],x['name'].casefold()))[offset:offset+30],
        'least_products':sorted(product_list,key=lambda x:(x['units'],x['name'].casefold()))[offset:offset+30],
        'return_products':sorted(return_products,key=lambda x:(-(x['returns']+x['exchanges']),x['name'].casefold()))[offset:offset+30],
        'daily':[{'date':d,'units':daily[d]} for d in sorted(daily)],
        'sellers':sorted(employees,key=lambda x:(-x['units'],x['name'].casefold()))[offset:offset+30],
        'frequent_clients':sorted(customers,key=lambda x:(-x['current'],x['name'].casefold()))[offset:offset+30],
        'declining_clients':sorted(declining,key=lambda x:(x['difference'],x['name'].casefold()))[offset:offset+30],
        'totals':{'products':len(product_list),'best_products':len(sold_products),'return_products':len(return_products),'sellers':len(employees),
                  'clients':len(customers),'declining_clients':len(declining)},'offset':offset,
        'categories':categories,'suppliers':suppliers,'seller_options':seller_options}


_COMMERCIAL_BACKUP_LOCK = threading.Lock()

from .customer_directory_api import make_customer_directory_router
app.include_router(make_customer_directory_router(db, _COMMERCIAL_BACKUP_LOCK))


@app.get("/api/admin/commercial-backup/{kind}")
def download_commercial_backup(kind: Literal['sales','products','full']):
    """Exports parciais em JSON ou backup nativo do banco completo autorizado."""
    if kind == 'full':
        password_path = os.getenv('DATABASE_PASSWORD_FILE', '').strip()
        if not password_path:
            raise HTTPException(status_code=503, detail='A configuração segura de backup não está disponível')
        settings = {'host': os.getenv('DATABASE_HOST', 'bd'), 'port': os.getenv('DATABASE_PORT', '5432'),
                    'dbname': os.getenv('DATABASE_NAME', 'painel_atual_pecas'), 'user': os.getenv('DATABASE_USER', 'painel')}
        if not _COMMERCIAL_BACKUP_LOCK.acquire(blocking=False):
            raise HTTPException(status_code=409, detail='Já existe um backup em andamento; aguarde a conclusão')
        try:
            directory, archive = make_database_backup(settings, Path(password_path))
        except BackupError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        finally:
            _COMMERCIAL_BACKUP_LOCK.release()
        filename = f"atual-pecas-comercial-{datetime.now(BRAZIL_TZ).strftime('%Y%m%d-%H%M%S')}.dump"
        return FileResponse(archive, media_type='application/octet-stream', filename=filename,
                            headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'},
                            background=BackgroundTask(shutil.rmtree, directory, ignore_errors=True))
    sections = {
        'sales': ('contacts','customer_orders','customer_order_items','customer_order_checkouts','customer_credit_entries','sales_staff','customer_order_sellers','sales_quotes',
                  'customer_order_events','customer_order_stock_reservations','customer_order_number_reservations',
                  'customer_returns','customer_return_sellers','customer_return_events','customer_return_refund_vouchers',
                  'supplier_exchange_queue','warranties','warranty_events','warranty_claims','warranty_claim_events'),
        'products': ('products','product_categories','brands','manufacturers','quality_levels','suppliers',
                     'product_suppliers','product_category_links','product_device_models','device_models',
                     'device_model_aliases','product_identifiers','product_relations','product_management_profiles',
                     'product_sources','product_photos'),
    }
    def encode(value):
        if isinstance(value, (datetime,date)): return value.isoformat()
        if isinstance(value, (Decimal,UUID)): return str(value)
        if isinstance(value, (bytes,bytearray,memoryview)): return {'encoding':'base64','data':base64.b64encode(bytes(value)).decode('ascii')}
        raise TypeError(f'Tipo não suportado: {type(value).__name__}')
    buffer=io.BytesIO()
    with db() as conn, zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        manifest={'version':1,'scope':kind,'created_at':datetime.now(BRAZIL_TZ).isoformat(),
                  'source':'painel comercial','tables':{},'note':'Arquivo de dados comerciais; não inclui contas, senhas, serviços ou restauração automática.'}
        for table_name in sections[kind]:
            # Names come only from the fixed allowlist above, never user input.
            condition = " WHERE contact_type='cliente'" if table_name=='contacts' else ''
            records=conn.execute(f'SELECT * FROM "{table_name}"{condition}').fetchall()
            payload=json.dumps(records,ensure_ascii=False,default=encode,separators=(',',':')).encode('utf-8')
            archive.writestr(f'{table_name}.json',payload)
            manifest['tables'][table_name]={'rows':len(records),'sha256':hashlib.sha256(payload).hexdigest()}
        archive.writestr('manifesto.json',json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf-8'))
    filename=f"atual-pecas-{kind}-{datetime.now(BRAZIL_TZ).strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(content=buffer.getvalue(),media_type='application/zip',headers={
        'Content-Disposition':f'attachment; filename="{filename}"','Cache-Control':'no-store',
        'X-Content-Type-Options':'nosniff'})


@app.middleware("http")
async def static_asset_cache_policy(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path.lower()
    if path.startswith("/static/") and path.endswith((".js", ".css")):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


from .cost_guard import redact_cost, cost_supplied_for_write
from .replenishment_api import make_replenishment_router
app.include_router(make_replenishment_router(db, shopping_list, list_supplier_exchange_queue, _return_refund_actor_name, requires_screen_film))
from .supplier_screen_refund_api import make_supplier_screen_refund_router
app.include_router(make_supplier_screen_refund_router(db, requires_screen_film))


@app.get("/api/admin/system-storage")
def system_storage():
    from .about_storage import read_storage_metrics
    try:
        return read_storage_metrics()
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(status_code=503, detail="Métricas de armazenamento indisponíveis")


app.include_router(
    create_panel_bot_catalog_router(
        db,
        search_clause_builder=_product_search_clause,
        text_search_clause_builder=_product_text_search_clause,
    )
)

# Operator-only preview proxy. The existing panel middleware enforces the
# session, CSRF token and inventory:bot.manage permission for this route.
from .bot_console_api import router as bot_console_router
from .atributos_api import router as atributos_router
app.include_router(atributos_router)
from .whatsapp_canais_ui import router as whatsapp_canais_router
app.include_router(whatsapp_canais_router)
from . import print_agent
app.include_router(print_agent.router)
app.include_router(bot_console_router)




# ---------------------------------------------------------------------------
# Editor da lista de compras: itens manuais, quantidade a comprar e minimos
# em lote por fornecedor / categoria (incluindo subcategorias) / marca.
# ---------------------------------------------------------------------------

class ShoppingManualItemIn(BaseModel):
    supplier_id: UUID
    product_id: UUID
    quantity_to_buy: int = Field(gt=0, le=1000000)
    notes: str | None = Field(default=None, max_length=500)


class ShoppingManualItemPatch(BaseModel):
    expected_updated_at: datetime | None = None
    quantity_to_buy: int | None = Field(default=None, gt=0, le=1000000)
    notes: str | None = Field(default=None, max_length=500)
    active: bool | None = None


class ShoppingQuantityOverrideIn(BaseModel):
    expected_quantity_to_buy: int | None = Field(default=None, gt=0, le=1000000)
    quantity_to_buy: int | None = Field(default=None, gt=0, le=1000000)


class ShoppingBulkMinimumIn(BaseModel):
    supplier_id: UUID | None = None
    category_ids: list[UUID] = Field(default_factory=list, max_length=200)
    brand_ids: list[UUID] = Field(default_factory=list, max_length=200)
    search: str = Field(default="", max_length=180)
    minimum_stock: int = Field(ge=0, le=1000000)


def _shopping_manual_rows(conn, supplier_id: UUID | None) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT mi.id::text AS id, mi.supplier_id::text AS supplier_id,
                  s.name AS supplier_name, mi.product_id::text AS product_id,
                  p.name AS product_name, COALESCE(p.product_code,p.sku,'') AS product_code,
                  mi.quantity_to_buy::int AS quantity_to_buy,
                  COALESCE(mi.notes,'') AS notes, mi.active, mi.updated_at
           FROM shopping_manual_items mi
           JOIN products p ON p.id=mi.product_id
           JOIN suppliers s ON s.id=mi.supplier_id
           WHERE mi.active=TRUE AND (%s::uuid IS NULL OR mi.supplier_id=%s::uuid)
           ORDER BY lower(s.name), lower(p.name)""",
        (str(supplier_id) if supplier_id else None, str(supplier_id) if supplier_id else None),
    ).fetchall()


@app.get("/api/shopping-list/manual-items")
def shopping_manual_items(supplier_id: UUID | None = None):
    _require_panel_supplier_catalog()
    with db() as conn:
        return _shopping_manual_rows(conn, supplier_id)


def _automatic_purchase_ids():
    return [row["id"] for row in _shopping_list_rows(below_minimum=True)["items"]]


@app.get("/api/shopping-list/inclusion-candidates")
def shopping_inclusion_candidates(search: str = Query(min_length=1, max_length=180)):
    _require_panel_supplier_catalog()
    words = search.lower().split()
    if not words:
        return {"items": []}
    conditions = ["strpos(lower(concat_ws(' ',p.name,p.product_code,p.sku,p.barcode)), %s) > 0"] * len(words)
    existing = _automatic_purchase_ids()
    with db() as conn:
        rows = conn.execute(
            f"""SELECT p.id::text AS id,p.name,p.product_code,p.sku FROM products p
                WHERE p.active AND NOT (p.id = ANY(%s::uuid[]))
                AND NOT EXISTS (SELECT 1 FROM shopping_manual_items mi WHERE mi.active AND mi.product_id=p.id)
                AND {" AND ".join(conditions)}
                ORDER BY lower(p.name),p.id LIMIT 31""", [existing, *words]).fetchall()
    return {"items": rows[:30], "more": len(rows) > 30}


@app.post("/api/shopping-list/manual-items", status_code=201)
def create_shopping_manual_item(payload: ShoppingManualItemIn):
    _require_panel_supplier_catalog()
    notes = (payload.notes or "").strip() or None
    if str(payload.product_id) in _automatic_purchase_ids():
        raise HTTPException(409, "O produto já consta na reposição automática")
    with db() as conn:
        if not conn.execute("SELECT id FROM products WHERE id=%s AND active FOR UPDATE", (str(payload.product_id),)).fetchone():
            raise HTTPException(409, "O produto não está ativo no catálogo")
        if conn.execute("SELECT 1 FROM shopping_manual_items WHERE product_id=%s AND active", (str(payload.product_id),)).fetchone():
            raise HTTPException(409, "O produto já foi incluído na lista de compras")
        row = conn.execute(
            """INSERT INTO shopping_manual_items(supplier_id,product_id,quantity_to_buy,notes,active)
               VALUES (%s::uuid,%s::uuid,%s,%s,TRUE)
               ON CONFLICT (supplier_id,product_id) DO UPDATE
                 SET quantity_to_buy=EXCLUDED.quantity_to_buy,
                     notes=EXCLUDED.notes, active=TRUE, updated_at=now()
               RETURNING id::text AS id""",
            (str(payload.supplier_id), str(payload.product_id), payload.quantity_to_buy, notes),
        ).fetchone()
        conn.commit()
    return {"id": row["id"], "produto": str(payload.product_id)}


@app.patch("/api/shopping-list/manual-items/{item_id}")
def update_shopping_manual_item(item_id: UUID, payload: ShoppingManualItemPatch):
    _require_panel_supplier_catalog()
    with db() as conn:
        atual = conn.execute(
            "SELECT quantity_to_buy,notes,active,updated_at FROM shopping_manual_items WHERE id=%s::uuid FOR UPDATE",
            (str(item_id),),
        ).fetchone()
        if not atual:
            raise HTTPException(status_code=404, detail="Item manual não encontrado")
        if payload.expected_updated_at is not None and atual["updated_at"] != payload.expected_updated_at:
            raise HTTPException(status_code=409, detail="O item manual mudou. Reabra a lista e confira a quantidade.")
        quantidade = payload.quantity_to_buy if payload.quantity_to_buy is not None else int(atual["quantity_to_buy"])
        notes = payload.notes if payload.notes is not None else (atual["notes"] or "")
        active = payload.active if payload.active is not None else bool(atual["active"])
        saved = conn.execute(
            """UPDATE shopping_manual_items
                  SET quantity_to_buy=%s, notes=%s, active=%s, updated_at=now()
                WHERE id=%s::uuid RETURNING updated_at""",
            (quantidade, (notes.strip() or None), active, str(item_id)),
        ).fetchone()
        conn.commit()
    return {"ok": True, "updated_at": saved["updated_at"]}


@app.delete("/api/shopping-list/manual-items/{item_id}")
def remove_shopping_manual_item(item_id: UUID):
    _require_panel_supplier_catalog()
    with db() as conn:
        conn.execute(
            "UPDATE shopping_manual_items SET active=FALSE, updated_at=now() WHERE id=%s::uuid",
            (str(item_id),),
        )
        conn.commit()
    return {"ok": True}


@app.get("/api/shopping-list/quantity-overrides")
def shopping_quantity_overrides():
    _require_panel_supplier_catalog()
    with db() as conn:
        rows = conn.execute(
            "SELECT product_id::text AS product_id, quantity_to_buy::int AS quantity_to_buy FROM shopping_quantity_overrides"
        ).fetchall()
    return {row["product_id"]: row["quantity_to_buy"] for row in rows}


@app.patch("/api/shopping-list/quantity-overrides/{product_id}")
def set_shopping_quantity_override(product_id: UUID, payload: ShoppingQuantityOverrideIn):
    _require_panel_supplier_catalog()
    with db() as conn:
        if not conn.execute("SELECT id FROM products WHERE id=%s FOR UPDATE", (product_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        if "expected_quantity_to_buy" in payload.model_fields_set:
            current = conn.execute("SELECT quantity_to_buy FROM shopping_quantity_overrides WHERE product_id=%s", (product_id,)).fetchone()
            if (current["quantity_to_buy"] if current else None) != payload.expected_quantity_to_buy:
                raise HTTPException(status_code=409, detail="A quantidade a comprar mudou. Reabra a lista e confira o valor.")
        if payload.quantity_to_buy is None:
            conn.execute("DELETE FROM shopping_quantity_overrides WHERE product_id=%s::uuid", (str(product_id),))
        else:
            conn.execute(
                """INSERT INTO shopping_quantity_overrides(product_id,quantity_to_buy)
                   VALUES (%s::uuid,%s)
                   ON CONFLICT (product_id) DO UPDATE
                     SET quantity_to_buy=EXCLUDED.quantity_to_buy, updated_at=now()""",
                (str(product_id), payload.quantity_to_buy),
            )
        conn.commit()
    return {"ok": True}


@app.post("/api/shopping-list/bulk-minimum")
def bulk_update_shopping_minimum(payload: ShoppingBulkMinimumIn):
    """Aplica um minimo individual a todos os produtos do filtro informado."""
    _require_panel_supplier_catalog()
    categorias = [str(value) for value in payload.category_ids]
    marcas = [str(value) for value in payload.brand_ids]
    termo = f"%{payload.search.strip()}%"
    with db() as conn:
        conn.execute("SET LOCAL jit=off")
        resultado = conn.execute(
            f"""WITH RECURSIVE selected_categories AS (
                    SELECT id FROM product_categories WHERE id = ANY(%s::uuid[])
                    UNION
                    SELECT child.id FROM product_categories child
                    JOIN selected_categories parent ON child.parent_id=parent.id
                )
                UPDATE products p SET minimum_stock=%s, updated_at=now()
                 WHERE p.active=TRUE
                   AND (%s::uuid IS NULL OR EXISTS (
                       SELECT 1 FROM product_suppliers ps
                       WHERE ps.product_id=p.id AND ps.supplier_id=%s::uuid))
                   AND (%s::uuid[] = '{{}}'::uuid[] OR
                        ({PANEL_CATEGORY_ID_SQL}) = ANY(%s::uuid[]) OR
                        EXISTS (SELECT 1 FROM product_category_links pcl
                                WHERE pcl.product_id=p.id AND pcl.category_id IN (SELECT id FROM selected_categories)))
                   AND (%s::uuid[] = '{{}}'::uuid[] OR ({PANEL_MANUFACTURER_ID_SQL}) = ANY(%s::uuid[]))
                   AND (%s='' OR concat_ws(' ',p.name,p.product_code,p.sku,p.description) ILIKE %s)
                RETURNING p.id""",
            (
                categorias, payload.minimum_stock,
                str(payload.supplier_id) if payload.supplier_id else None,
                str(payload.supplier_id) if payload.supplier_id else None,
                categorias, categorias,
                marcas, marcas,
                payload.search.strip(), termo,
            ),
        ).fetchall()
        conn.commit()
    return {"updated_count": len(resultado)}



# ---------------------------------------------------------------------------
# Painel do BOT: normalizacao, fallbacks e configuracoes essenciais.
# ---------------------------------------------------------------------------

class BotAliasIn(BaseModel):
    product_id: UUID
    aliases: list[str] = Field(default_factory=list, max_length=50)


class BotSettingsIn(BaseModel):
    fallback_coleta: bool


def _bot_alias_norm(valor: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(valor or "").casefold())


@app.get("/api/bot/dashboard")
def bot_dashboard():
    with db() as conn:
        produtos = conn.execute("SELECT count(*) AS total FROM products WHERE active=TRUE").fetchone()["total"]
        telas = conn.execute(
            "SELECT count(*) AS total FROM products p JOIN product_categories c ON c.id=p.category_id "
            "WHERE p.active=TRUE AND c.name='Telas/Frontais'"
        ).fetchone()["total"]
        baterias = conn.execute(
            "SELECT count(*) AS total FROM products p JOIN product_categories c ON c.id=p.category_id "
            "WHERE p.active=TRUE AND c.name='Baterias'"
        ).fetchone()["total"]
        fallbacks = conn.execute("SELECT count(*) AS total FROM bot_fallback_audit").fetchone()["total"]
        fallbacks_24h = conn.execute(
            "SELECT count(*) AS total FROM bot_fallback_audit WHERE occurred_at>now()-interval '24 hours'"
        ).fetchone()["total"]
        aliases = conn.execute(
            "SELECT count(*) AS total FROM bot_product_aliases WHERE active=TRUE"
        ).fetchone()["total"]
        coleta = conn.execute(
            "SELECT valor FROM app_settings WHERE chave='bot_fallback_coleta'"
        ).fetchone()
    return {
        "produtos_ativos": int(produtos), "telas_ativas": int(telas),
        "baterias_ativas": int(baterias), "fallbacks_total": int(fallbacks),
        "fallbacks_24h": int(fallbacks_24h), "aliases_ativos": int(aliases),
        "fallback_coleta": str(coleta["valor"] if coleta else "true").casefold() != "false",
    }


@app.get("/api/bot/product-aliases")
def bot_product_aliases(search: str = "", limit: int = 300):
    termo = f"%{search.strip()}%"
    with db() as conn:
        rows = conn.execute(
            """SELECT a.id::text AS id, a.alias, a.normalized_alias, a.active,
                      p.id::text AS product_id, p.name AS product_name, p.product_code,
                      a.created_at::text AS created_at
               FROM bot_product_aliases a JOIN products p ON p.id=a.product_id
               WHERE (%s='' OR a.alias ILIKE %s OR p.name ILIKE %s OR p.product_code ILIKE %s)
               ORDER BY p.name, a.alias LIMIT %s""",
            (search.strip(), termo, termo, termo, min(max(limit, 1), 500)),
        ).fetchall()
    return rows


@app.post("/api/bot/product-aliases", status_code=201)
def bot_create_product_alias(payload: BotAliasIn):
    gravados = 0
    with db() as conn:
        for apelido in payload.aliases:
            texto = str(apelido or "").strip()
            normalizado = _bot_alias_norm(texto)
            if len(texto) < 2 or not normalizado:
                continue
            conn.execute(
                """INSERT INTO bot_product_aliases(product_id,alias,normalized_alias,active)
                   VALUES (%s::uuid,%s,%s,TRUE)
                   ON CONFLICT (product_id,normalized_alias) DO UPDATE
                     SET alias=EXCLUDED.alias, active=TRUE""",
                (str(payload.product_id), texto, normalizado),
            )
            gravados += 1
        conn.commit()
    return {"gravados": gravados}


@app.delete("/api/bot/product-aliases/{alias_id}")
def bot_delete_product_alias(alias_id: int):
    with db() as conn:
        conn.execute("DELETE FROM bot_product_aliases WHERE id=%s", (alias_id,))
        conn.commit()
    return {"ok": True}


def _keyword_text(value):
    text = unicodedata.normalize("NFD", str(value or "").lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9\s/+.-]", " ", text).split())


def _matching_keyword_rules(rules, trigger, message=""):
    key, sample = _keyword_text(trigger), _keyword_text(message or trigger)
    matching = []
    for rule in rules:
        terms = [_keyword_text(k) for k in rule["chaves"]]
        if any(term and (term == key or (term == sample if rule["match_mode"] == "exato" else term in sample)) for term in terms):
            matching.append(rule["id"])
    return matching


def _keyword_index(conn):
    return conn.execute("""SELECT id::text, chaves, match_mode, enabled
                           FROM bot_keyword_rules ORDER BY prioridade,created_at,id""").fetchall()


@app.get("/api/bot/fallbacks")
def bot_fallbacks(limit: int = 100, offset: int = 0):
    with db() as conn:
        total = conn.execute("SELECT count(*) AS total FROM bot_fallback_audit").fetchone()["total"]
        rows = conn.execute(
            """SELECT id,session,telefone,gatilho,mensagem,occurred_at::text
               FROM bot_fallback_audit ORDER BY occurred_at DESC LIMIT %s OFFSET %s""",
            (min(max(limit, 1), 500), max(offset, 0)),
        ).fetchall()
        rules = _keyword_index(conn) if rows else []
        for row in rows:
            row["regras_associadas"] = _matching_keyword_rules(rules, row["gatilho"], row["mensagem"])
    return {"total": int(total), "items": rows}


@app.delete("/api/bot/fallbacks")
def bot_clear_fallbacks():
    with db() as conn:
        removidos = conn.execute("DELETE FROM bot_fallback_audit").rowcount
        conn.commit()
    return {"removidos": removidos}


@app.get("/api/bot/fallbacks/export")
def bot_export_fallbacks():
    with db() as conn:
        rows = conn.execute(
            "SELECT id,session,telefone,gatilho,mensagem,occurred_at FROM bot_fallback_audit ORDER BY occurred_at DESC"
        ).fetchall()
    linhas = ["id;session;telefone;gatilho;mensagem;occurred_at"]
    for r in rows:
        valores = [str(r[k] or "").replace(";", ",").replace("\n", " ") for k in
                   ("id", "session", "telefone", "gatilho", "mensagem", "occurred_at")]
        linhas.append(";".join(valores))
    return Response(
        content="\n".join(linhas), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="fallbacks_bot.csv"'},
    )


@app.get("/api/bot/settings")
def bot_settings():
    with db() as conn:
        row = conn.execute(
            "SELECT valor FROM app_settings WHERE chave='bot_fallback_coleta'"
        ).fetchone()
    return {"fallback_coleta": str(row["valor"] if row else "true").casefold() != "false"}


@app.patch("/api/bot/settings")
def bot_update_settings(payload: BotSettingsIn):
    with db() as conn:
        conn.execute(
            """INSERT INTO app_settings(chave,valor,descricao)
               VALUES ('bot_fallback_coleta',%s,'Coleta de auditoria de fallbacks do bot')
               ON CONFLICT (chave) DO UPDATE SET valor=EXCLUDED.valor, atualizado_em=now()""",
            ("true" if payload.fallback_coleta else "false",),
        )
        conn.commit()
    return {"fallback_coleta": payload.fallback_coleta}








@app.get("/api/bot/model-codes")
def bot_model_codes():
    with db() as conn:
        rows = conn.execute(
            """SELECT id::text AS id, code, brand, COALESCE(model,'') AS model,
                      active, COALESCE(note,'') AS note
                 FROM bot_model_code_brands
                ORDER BY brand, code"""
        ).fetchall()
    return {"items": rows}


@app.post("/api/bot/model-codes", status_code=201)
def bot_create_model_code(payload: dict[str, Any]):
    code = str(payload.get("code") or "").strip()
    brand = str(payload.get("brand") or "").strip()
    if not code or not brand:
        raise HTTPException(status_code=422, detail="Informe código e marca")
    with db() as conn:
        conn.execute(
            """INSERT INTO bot_model_code_brands(code,brand,model,note)
               VALUES (%s,%s,%s,%s)""",
            (code, brand, str(payload.get("model") or "").strip() or None,
             str(payload.get("note") or "").strip() or None),
        )
        conn.commit()
    return {"ok": True}


@app.patch("/api/bot/model-codes/{code_id}")
def bot_update_model_code(code_id: UUID, payload: dict[str, Any]):
    campos, params = [], []
    for chave in ("code", "brand", "model", "note"):
        if chave in payload:
            campos.append(f"{chave}=%s")
            params.append(str(payload.get(chave) or "").strip() or None)
    if "active" in payload:
        campos.append("active=%s")
        params.append(bool(payload.get("active")))
    if not campos:
        raise HTTPException(status_code=422, detail="Nada para atualizar")
    params.append(str(code_id))
    with db() as conn:
        conn.execute(
            f"UPDATE bot_model_code_brands SET {','.join(campos)},updated_at=now() WHERE id=%s::uuid",
            tuple(params),
        )
        conn.commit()
    return {"ok": True}


@app.delete("/api/bot/model-codes/{code_id}")
def bot_delete_model_code(code_id: UUID):
    with db() as conn:
        conn.execute("DELETE FROM bot_model_code_brands WHERE id=%s::uuid", (str(code_id),))
        conn.commit()
    return {"ok": True}


@app.get("/api/bot/keyword-rules")
def bot_keyword_rules(tipo: str = ""):
    """Reacoes e agradecimentos por palavra-chave usados pelo bot."""
    filtro = ""
    params: tuple = ()
    if tipo in {"reacao", "agradecimento"}:
        filtro = "WHERE tipo=%s"
        params = (tipo,)
    with db() as conn:
        rows = conn.execute(
            f"""SELECT id::text AS id, tipo, chaves, resposta, match_mode,
                       prioridade, enabled, COALESCE(descricao,'') AS descricao,
                       updated_at::text AS atualizado_em
                FROM bot_keyword_rules {filtro}
                ORDER BY CASE tipo WHEN 'agradecimento' THEN 0 ELSE 1 END,
                         prioridade, created_at""",
            params,
        ).fetchall()
    return {"items": rows}


def _bot_keyword_chaves(valor):
    if isinstance(valor, list):
        itens = valor
    else:
        itens = re.split(r"[\n,;]+", str(valor or ""))
    return [x.strip() for x in itens if str(x or "").strip()][:50]


@app.post("/api/bot/keyword-rules", status_code=201)
def bot_create_keyword_rule(payload: dict[str, Any]):
    tipo = str(payload.get("tipo") or "").strip()
    chaves = _bot_keyword_chaves(payload.get("chaves"))
    resposta = str(payload.get("resposta") or "").strip()
    modo = str(payload.get("match_mode") or "exato").strip()
    if tipo not in {"reacao", "agradecimento"}:
        raise HTTPException(status_code=422, detail="Tipo inválido")
    if not chaves or not resposta:
        raise HTTPException(status_code=422, detail="Informe palavras-chave e resposta")
    if modo not in {"exato", "contem"}:
        raise HTTPException(status_code=422, detail="Modo de correspondência inválido")
    try:
        prioridade = int(payload.get("prioridade") or 100)
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Prioridade inválida")
    if not 1 <= prioridade <= 999:
        raise HTTPException(status_code=422, detail="A prioridade deve estar entre 1 e 999")
    with db() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('atual-bot-keywords',0))")
        trigger = str(payload.get("fallback_gatilho") or "").strip()
        if trigger and _matching_keyword_rules(_keyword_index(conn), trigger, str(payload.get("fallback_mensagem") or "")):
            raise HTTPException(status_code=409, detail="Este registro já tem uma regra. Reabra o painel para editá-la.")
        conn.execute(
            """INSERT INTO bot_keyword_rules
                   (tipo,chaves,resposta,match_mode,prioridade,descricao)
               VALUES (%s,%s::text[],%s,%s,%s,%s)""",
            (tipo, chaves, resposta, modo, prioridade,
             str(payload.get("descricao") or "").strip() or None),
        )
        conn.commit()
    return {"ok": True}


@app.patch("/api/bot/keyword-rules/{rule_id}")
def bot_update_keyword_rule(rule_id: UUID, payload: dict[str, Any]):
    campos, params = [], []
    if "resposta" in payload:
        valor = str(payload.get("resposta") or "").strip()
        if not valor:
            raise HTTPException(status_code=422, detail="Resposta não pode ser vazia")
        campos.append("resposta=%s")
        params.append(valor)
    if "chaves" in payload:
        chaves = _bot_keyword_chaves(payload.get("chaves"))
        if not chaves:
            raise HTTPException(status_code=422, detail="Informe ao menos uma palavra-chave")
        campos.append("chaves=%s::text[]")
        params.append(chaves)
    if "enabled" in payload:
        campos.append("enabled=%s")
        params.append(bool(payload.get("enabled")))
    if "match_mode" in payload:
        modo = str(payload.get("match_mode") or "")
        if modo not in {"exato", "contem"}:
            raise HTTPException(status_code=422, detail="Modo inválido")
        campos.append("match_mode=%s")
        params.append(modo)
    if "prioridade" in payload:
        try:
            prioridade = int(payload["prioridade"])
        except (ValueError, TypeError):
            raise HTTPException(status_code=422, detail="Prioridade inválida")
        if not 1 <= prioridade <= 999:
            raise HTTPException(status_code=422, detail="A prioridade deve estar entre 1 e 999")
        campos.append("prioridade=%s")
        params.append(prioridade)
    if not campos:
        raise HTTPException(status_code=422, detail="Nada para atualizar")
    with db() as conn:
        row = conn.execute("SELECT updated_at::text AS version FROM bot_keyword_rules WHERE id=%s::uuid FOR UPDATE", (str(rule_id),)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Regra não encontrada")
        if payload.get("if_updated_at") and payload["if_updated_at"] != row["version"]:
            raise HTTPException(status_code=409, detail="A regra mudou. Reabra o painel e confira a versão atual.")
        params.append(str(rule_id))
        conn.execute(
            f"UPDATE bot_keyword_rules SET {','.join(campos)},updated_at=clock_timestamp() WHERE id=%s::uuid",
            tuple(params),
        )
        conn.commit()
    return {"ok": True}


@app.delete("/api/bot/keyword-rules/{rule_id}")
def bot_delete_keyword_rule(rule_id: UUID):
    with db() as conn:
        conn.execute("DELETE FROM bot_keyword_rules WHERE id=%s::uuid", (str(rule_id),))
        conn.commit()
    return {"ok": True}


@app.get("/api/bot/fallbacks/analysis")
def bot_fallback_analysis(days: int = 7):
    """Resumo diario do coletor e sugestoes de respostas personalizadas."""
    dias = min(max(int(days or 7), 1), 90)
    intervalo = f"{dias} days"
    with db() as conn:
        diarios = conn.execute(
            """SELECT to_char(date(occurred_at AT TIME ZONE 'America/Sao_Paulo'),
                              'YYYY-MM-DD') AS dia,
                      count(*)::int AS total,
                      count(DISTINCT COALESCE(telefone, session))::int AS clientes
                 FROM bot_fallback_audit
                WHERE occurred_at >= now() - %s::interval
                GROUP BY 1 ORDER BY 1 DESC""",
            (intervalo,),
        ).fetchall()
        gatilhos = conn.execute(
            """SELECT lower(btrim(COALESCE(gatilho,''))) AS gatilho,
                      count(*)::int AS total,
                      count(DISTINCT COALESCE(telefone, session))::int AS clientes,
                      max(occurred_at)::text AS ultimo
                 FROM bot_fallback_audit
                WHERE occurred_at >= now() - %s::interval
                  AND NULLIF(btrim(COALESCE(gatilho,'')),'') IS NOT NULL
                GROUP BY 1 ORDER BY total DESC, gatilho LIMIT 25""",
            (intervalo,),
        ).fetchall()
        regras = _keyword_index(conn)
    pecas = ("tela", "bateria", "capa", "pelicula", "dock", "camera",
             "falante", "conector", "modulo", "frontal", "lente")
    sugestoes = []
    for item in gatilhos:
        gatilho = str(item["gatilho"] or "")
        associadas = _matching_keyword_rules(regras, gatilho)
        coberto = any(rule["enabled"] and rule["id"] in associadas for rule in regras)
        if coberto:
            categoria, sugestao = "agradecimento", ""
        elif any(palavra in gatilho for palavra in pecas):
            categoria = "produto"
            sugestao = "Verificar produto ou apelido no catálogo (não criar reação)"
        elif "foto" in gatilho or "imagem" in gatilho:
            categoria = "foto"
            sugestao = "Criar resposta para solicitação de foto"
        else:
            categoria = "conversa"
            sugestao = f'Adicionar reação curta para "{gatilho}"'
        sugestoes.append({
            "gatilho": gatilho,
            "total": int(item["total"]),
            "categoria": categoria,
            "coberto": coberto,
            "regras_associadas": associadas,
            "sugestao": sugestao,
        })
    return {
        "dias": dias,
        "total_periodo": sum(int(x["total"]) for x in diarios),
        "diarios": diarios,
        "gatilhos": gatilhos,
        "sugestoes": sugestoes,
    }


@app.get("/api/product-audit")
def product_audit(
    search: str = "", event_type: str = "",
    from_date: str = "", to_date: str = "",
    limit: int = 50, offset: int = 0,
):
    """Histórico de alterações de produtos para auditoria."""
    clauses = ["e.entity_type='product'"]
    params: list[Any] = []
    termo = f"%{search.strip()}%"
    if search.strip():
        clauses.append("(p.name ILIKE %s OR p.product_code ILIKE %s OR e.payload::text ILIKE %s)")
        params.extend([termo, termo, termo])
    if event_type.strip():
        clauses.append("e.event_type=%s")
        params.append(event_type.strip())
    if from_date.strip():
        clauses.append("e.created_at>=%s::date")
        params.append(from_date.strip())
    if to_date.strip():
        clauses.append("e.created_at<(%s::date+interval '1 day')")
        params.append(to_date.strip())
    where = " AND ".join(clauses)
    with db() as conn:
        total = conn.execute(
            f"SELECT count(*) AS total FROM audit_events e LEFT JOIN products p ON p.id=e.entity_id WHERE {where}",
            params,
        ).fetchone()["total"]
        rows = conn.execute(
            f"""SELECT e.id::text AS id, e.event_type, e.entity_id::text AS product_id,
                       COALESCE(p.name, e.payload->>'name') AS product_name,
                       COALESCE(p.product_code, e.payload->>'product_code') AS product_code,
                       c.name AS category_name, e.payload, e.created_at::text AS created_at
                FROM audit_events e
                LEFT JOIN products p ON p.id=e.entity_id
                LEFT JOIN product_categories c ON c.id=p.category_id
                WHERE {where}
                ORDER BY e.created_at DESC LIMIT %s OFFSET %s""",
            list(params) + [min(max(limit, 1), 250), max(offset, 0)],
        ).fetchall()
    return {"total": int(total), "items": rows}




@app.get("/api/quality-suppliers")
def quality_suppliers():
    """Pares qualidade × fornecedor (relação N:N)."""
    with db() as conn:
        rows = conn.execute(
            """SELECT q.id::text AS quality_id, q.name AS quality,
                      s.id::text AS supplier_id, s.name AS supplier, qs.is_default
               FROM quality_suppliers qs
               JOIN quality_levels q ON q.id=qs.quality_id
               JOIN suppliers s ON s.id=qs.supplier_id
               ORDER BY q.name, s.name"""
        ).fetchall()
    return rows


@app.post("/api/quality-suppliers", status_code=201)
def create_quality_supplier(payload: dict[str, Any]):
    quality_id = str(payload.get("quality_id") or "")
    supplier_id = str(payload.get("supplier_id") or "")
    is_default = bool(payload.get("is_default", False))
    with db() as conn:
        if is_default:
            conn.execute(
                "UPDATE quality_suppliers SET is_default=FALSE, updated_at=now() WHERE quality_id=%s::uuid",
                (quality_id,),
            )
        conn.execute(
            """INSERT INTO quality_suppliers(quality_id,supplier_id,is_default)
               VALUES (%s::uuid,%s::uuid,%s)
               ON CONFLICT (quality_id,supplier_id) DO UPDATE
                 SET is_default=EXCLUDED.is_default, updated_at=now()""",
            (quality_id, supplier_id, is_default),
        )
        conn.commit()
    return {"ok": True}


@app.delete("/api/quality-suppliers/{quality_id}/{supplier_id}")
def delete_quality_supplier(quality_id: UUID, supplier_id: UUID):
    with db() as conn:
        conn.execute(
            "DELETE FROM quality_suppliers WHERE quality_id=%s::uuid AND supplier_id=%s::uuid",
            (str(quality_id), str(supplier_id)),
        )
        conn.commit()
    return {"ok": True}




@app.get("/api/qualities")
def list_qualities():
    with db() as conn:
        rows = conn.execute(
            """SELECT q.id::text AS id, q.name, q.active,
                      (SELECT count(*) FROM products p WHERE p.quality_level_id=q.id AND p.active)::int AS products
               FROM quality_levels q ORDER BY lower(q.name)"""
        ).fetchall()
    return rows


@app.post("/api/qualities", status_code=201)
def create_quality(payload: dict[str, Any]):
    nome = str(payload.get("name") or "").strip()
    if len(nome) < 2:
        raise HTTPException(status_code=422, detail="Informe um nome válido para a qualidade")
    with db() as conn:
        row = conn.execute(
            "INSERT INTO quality_levels(name,active) VALUES (%s,TRUE) RETURNING id::text AS id,name",
            (nome,),
        ).fetchone()
        conn.commit()
    return row




@app.get("/api/bot/visibility/entities")
def bot_visibility_entities():
    """Entidades disponíveis para montar regras de visibilidade."""
    with db() as conn:
        suppliers = conn.execute("SELECT id::text AS id,name FROM suppliers WHERE active ORDER BY lower(name)").fetchall()
        categorias = conn.execute(
            "SELECT id::text AS id,name FROM product_categories WHERE active ORDER BY lower(name)"
        ).fetchall()
        marcas = conn.execute("SELECT id::text AS id,name FROM brands WHERE active ORDER BY lower(name)").fetchall()
        qualidades = conn.execute("SELECT id::text AS id,name FROM quality_levels WHERE active ORDER BY lower(name)").fetchall()
        fabricantes = conn.execute("SELECT id::text AS id,name FROM manufacturers WHERE active ORDER BY lower(name)").fetchall()
    return {
        "supplier": suppliers, "category": categorias, "brand": marcas,
        "quality": qualidades, "manufacturer": fabricantes,
    }


@app.get("/api/bot/visibility")
def bot_visibility_rules():
    with db() as conn:
        rows = conn.execute(
            """SELECT r.id::text AS id, r.dimension, r.ref_id::text AS ref_id, r.mode,
                      r.enabled, COALESCE(r.descricao,'') AS descricao,
                      CASE r.dimension
                        WHEN 'supplier' THEN (SELECT name FROM suppliers WHERE id=r.ref_id)
                        WHEN 'category' THEN (SELECT name FROM product_categories WHERE id=r.ref_id)
                        WHEN 'brand' THEN (SELECT name FROM brands WHERE id=r.ref_id)
                        WHEN 'quality' THEN (SELECT name FROM quality_levels WHERE id=r.ref_id)
                        WHEN 'manufacturer' THEN (SELECT name FROM manufacturers WHERE id=r.ref_id)
                        WHEN 'product' THEN (SELECT name FROM products WHERE id=r.ref_id)
                      END AS referencia
               FROM bot_catalog_visibility_rules r
               ORDER BY r.dimension, referencia"""
        ).fetchall()
        total = conn.execute("SELECT count(*) AS total FROM products WHERE active").fetchone()["total"]
        visiveis = conn.execute("SELECT count(*) AS total FROM catalog.v_bot_products_live WHERE ativo").fetchone()["total"]
    return {"items": rows, "total_produtos": int(total), "produtos_visiveis": int(visiveis)}


@app.post("/api/bot/visibility", status_code=201)
def bot_create_visibility_rule(payload: dict[str, Any]):
    dim = str(payload.get("dimension") or "").strip()
    ref = str(payload.get("ref_id") or "").strip()
    modo = str(payload.get("mode") or "").strip()
    if dim not in {"supplier", "category", "brand", "quality", "manufacturer", "product"} or modo not in {"include", "exclude"}:
        raise HTTPException(status_code=422, detail="Dimensão ou modo inválido")
    try:
        UUID(ref)
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Identificador inválido")
    with db() as conn:
        conn.execute(
            """INSERT INTO bot_catalog_visibility_rules(dimension,ref_id,mode,descricao)
               VALUES (%s,%s::uuid,%s,%s)
               ON CONFLICT (dimension,ref_id,mode) DO UPDATE
                 SET enabled=TRUE, descricao=EXCLUDED.descricao""",
            (dim, ref, modo, str(payload.get("descricao") or "").strip() or None),
        )
        conn.commit()
    return {"ok": True}


@app.delete("/api/bot/visibility/{rule_id}")
def bot_delete_visibility_rule(rule_id: UUID):
    with db() as conn:
        conn.execute("DELETE FROM bot_catalog_visibility_rules WHERE id=%s::uuid", (str(rule_id),))
        conn.commit()
    return {"ok": True}



# ---- Mensagens Promocionais (5 programas) ----

_PROMO_SEND_WHEN = {"first_contact", "first_morning", "first_afternoon", "first_night", "all_messages"}
_PROMO_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def _promo_admin(request: Request):
    usuario = getattr(request.state, "panel_user", {}) or {}
    if usuario.get("login_mode") != "admin":
        raise HTTPException(status_code=403, detail="Somente administrador gerencia mensagens promocionais")


def _promo_limpa(valor):
    texto = (valor or "").strip() if isinstance(valor, str) else None
    return texto or None


def _promo_data_brasil(valor, *, fim=False):
    """Aceita AAAA-MM-DD ou ISO; datas puras viram início/fim do dia em Brasília."""
    texto = _promo_limpa(valor)
    if not texto:
        return None
    try:
        if (len(texto) == 10 and texto[4] == "-" and texto[7] == "-"
                and texto.replace("-", "").isdigit()):
            dt = datetime.strptime(texto, "%Y-%m-%d")
            if fim:
                dt = dt.replace(hour=23, minute=59, second=59)
            return dt.replace(tzinfo=BRAZIL_TZ)
        if texto.endswith("Z"):
            texto = texto[:-1] + "+00:00"
        dt = datetime.fromisoformat(texto)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=BRAZIL_TZ)
        return dt.astimezone(BRAZIL_TZ)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Data inválida; use AAAA-MM-DD") from exc


@app.get("/api/promotional-programs")
def promo_listar(request: Request):
    with db() as conn:
        rows = conn.execute(
            """SELECT program_number, title, message_text, image_url,
                      active,
                      to_char(start_date AT TIME ZONE 'America/Sao_Paulo', 'YYYY-MM-DD"T"HH24:MI:SS') || '-03:00' AS start_date,
                      to_char(end_date AT TIME ZONE 'America/Sao_Paulo', 'YYYY-MM-DD"T"HH24:MI:SS') || '-03:00' AS end_date,
                      send_when, repeat_every_days,
                      send_after_time::text AS send_after_time,
                      send_before_time::text AS send_before_time,
                      (image_base64 IS NOT NULL) AS tem_imagem,
                      created_at, updated_at
               FROM promotional_programs ORDER BY program_number"""
        ).fetchall()
    return [dict(r) for r in rows]


@app.put("/api/promotional-programs/{program_number}")
def promo_atualizar(program_number: int, payload: dict, request: Request):
    _promo_admin(request)
    send_when = str(payload.get("send_when") or "first_contact")
    if send_when not in _PROMO_SEND_WHEN:
        raise HTTPException(status_code=422, detail="send_when inválido")
    inicio = _promo_data_brasil(payload.get("start_date"))
    fim = _promo_data_brasil(payload.get("end_date"), fim=True)
    if inicio and fim and fim < inicio:
        raise HTTPException(status_code=422, detail="A data final do disparo deve ser igual ou posterior à data inicial")
    try:
        repeat = max(1, min(365, int(payload.get("repeat_every_days") or 1)))
    except (TypeError, ValueError):
        repeat = 1
    with db() as conn:
        row = conn.execute(
            """UPDATE promotional_programs SET
                   title=%s, message_text=%s, image_url=%s, active=%s,
                   start_date=%s, end_date=%s, send_when=%s, repeat_every_days=%s,
                   send_after_time=%s, send_before_time=%s, updated_at=NOW()
               WHERE program_number=%s
               RETURNING program_number, title, active, send_when""",
            (
                (payload.get("title") or "").strip()[:200],
                (payload.get("message_text") or "").strip()[:2000],
                _promo_limpa(payload.get("image_url")),
                bool(payload.get("active")),
                inicio,
                fim,
                send_when,
                repeat,
                _promo_limpa(payload.get("send_after_time")),
                _promo_limpa(payload.get("send_before_time")),
                program_number,
            ),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Programa não encontrado")
    return dict(row)


@app.post("/api/promotional-programs/{program_number}/apply")
def promo_aplicar(program_number: int, request: Request):
    _promo_admin(request)
    with db() as conn:
        row = conn.execute(
            "UPDATE promotional_programs SET active=TRUE, updated_at=NOW() "
            "WHERE program_number=%s RETURNING program_number, active",
            (program_number,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Programa não encontrado")
    return dict(row)


@app.post("/api/promotional-programs/{program_number}/stop")
def promo_parar(program_number: int, request: Request):
    _promo_admin(request)
    with db() as conn:
        row = conn.execute(
            "UPDATE promotional_programs SET active=FALSE, updated_at=NOW() "
            "WHERE program_number=%s RETURNING program_number, active",
            (program_number,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Programa não encontrado")
    return dict(row)


@app.get("/api/promotional-programs/{program_number}/stats")
def promo_stats(program_number: int, request: Request):
    with db() as conn:
        prog = conn.execute(
            "SELECT id FROM promotional_programs WHERE program_number=%s", (program_number,)
        ).fetchone()
        if not prog:
            raise HTTPException(status_code=404, detail="Programa não encontrado")
        pid = prog["id"]

        def _conta(sql, *args):
            return conn.execute(sql, args).fetchone()["c"]

        total = _conta("SELECT count(*) AS c FROM promotional_sent_log WHERE program_id=%s", pid)
        unicos = _conta("SELECT count(DISTINCT client_phone) AS c FROM promotional_sent_log WHERE program_id=%s", pid)
        hoje = _conta(
            "SELECT count(*) AS c FROM promotional_sent_log WHERE program_id=%s "
            "AND (sent_at AT TIME ZONE 'America/Sao_Paulo')::date = (now() AT TIME ZONE 'America/Sao_Paulo')::date",
            pid,
        )
        semana = _conta(
            "SELECT count(*) AS c FROM promotional_sent_log WHERE program_id=%s "
            "AND sent_at >= (now() AT TIME ZONE 'America/Sao_Paulo') - interval '7 days'",
            pid,
        )
        ultimo = conn.execute(
            "SELECT max(sent_at) AS u FROM promotional_sent_log WHERE program_id=%s", (pid,)
        ).fetchone()["u"]
    return {
        "total_envios": total,
        "clientes_unicos": unicos,
        "envios_hoje": hoje,
        "envios_7d": semana,
        "ultimo_envio": ultimo.isoformat() if ultimo else None,
    }


@app.get("/api/promotional-programs/{program_number}/log")
def promo_log(program_number: int, request: Request, limit: int = 50):
    limit = max(1, min(200, limit))
    with db() as conn:
        prog = conn.execute(
            "SELECT id FROM promotional_programs WHERE program_number=%s", (program_number,)
        ).fetchone()
        if not prog:
            raise HTTPException(status_code=404, detail="Programa não encontrado")
        rows = conn.execute(
            """SELECT client_phone, period,
                      (sent_at AT TIME ZONE 'America/Sao_Paulo') AS sent_at_brasilia
               FROM promotional_sent_log WHERE program_id=%s
               ORDER BY sent_at DESC LIMIT %s""",
            (prog["id"], limit),
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/promotional-programs/{program_number}/image")
def promo_imagem_upload(program_number: int, payload: dict, request: Request):
    _promo_admin(request)
    data = (payload.get("data_base64") or "").strip()
    if data.startswith("data:"):
        partes = data.split(",", 1)
        if len(partes) == 2:
            data = partes[1]
    content_type = (payload.get("content_type") or "image/jpeg").strip().lower().split(";")[0]
    if content_type not in _PROMO_IMAGE_TYPES:
        raise HTTPException(status_code=422, detail="Tipo de imagem não suportado (use JPEG, PNG, WebP ou GIF)")
    if not data or len(data) > 4_200_000:
        raise HTTPException(status_code=422, detail="Imagem inválida ou maior que ~3MB")
    import base64 as _b64
    try:
        _b64.b64decode(data, validate=True)
    except Exception:
        raise HTTPException(status_code=422, detail="base64 inválido")
    with db() as conn:
        row = conn.execute(
            "UPDATE promotional_programs SET image_base64=%s, image_content_type=%s, updated_at=NOW() "
            "WHERE program_number=%s RETURNING program_number",
            (data, content_type, program_number),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Programa não encontrado")
    return {"ok": True, "program_number": program_number, "tem_imagem": True}


@app.get("/api/promotional-programs/{program_number}/image")
def promo_imagem_servir(program_number: int, request: Request):
    with db() as conn:
        row = conn.execute(
            "SELECT image_base64, image_content_type FROM promotional_programs WHERE program_number=%s",
            (program_number,),
        ).fetchone()
    if not row or not row["image_base64"]:
        raise HTTPException(status_code=404, detail="Sem imagem")
    import base64 as _b64
    dados = _b64.b64decode(row["image_base64"])
    return Response(content=dados, media_type=row["image_content_type"] or "image/jpeg")


@app.delete("/api/promotional-programs/{program_number}/image")
def promo_imagem_remover(program_number: int, request: Request):
    _promo_admin(request)
    with db() as conn:
        conn.execute(
            "UPDATE promotional_programs SET image_base64=NULL, image_content_type=NULL, updated_at=NOW() "
            "WHERE program_number=%s",
            (program_number,),
        )
    return {"ok": True, "tem_imagem": False}

# ---- Fim Mensagens Promocionais ----

# ---- Rodapé permanente das respostas encontradas ----

_FOOTER_KEY = "mensagem_promocional"
_FOOTER_DEFAULT = (
    "Encontrou preço mais baixo em outro lugar? "
    "Envie o print e analisaremos para igualar ou superar a oferta!\n"
    "*Aqui na Atual Peças o foco é elevar o seu negócio  👑*"
)


@app.get("/api/bot/footer")
def bot_footer_get(request: Request):
    with db() as conn:
        row = conn.execute(
            "SELECT valor FROM app_settings WHERE chave=%s", (_FOOTER_KEY,)
        ).fetchone()
    texto = str((row["valor"] if row else "") or "").strip()
    if not texto:
        texto = _FOOTER_DEFAULT
    return {"texto": texto, "padrao": _FOOTER_DEFAULT, "fixo": True}


@app.put("/api/bot/footer")
def bot_footer_put(payload: dict, request: Request):
    texto = str(payload.get("texto") or "").strip()[:2000]
    if not texto:
        raise HTTPException(
            status_code=422,
            detail="O rodapé é obrigatório e não pode ser removido",
        )
    with db() as conn:
        conn.execute(
            """INSERT INTO app_settings (chave, valor, descricao, atualizado_em)
               VALUES (%s, %s, %s, NOW())
               ON CONFLICT (chave) DO UPDATE
               SET valor=EXCLUDED.valor, atualizado_em=NOW()""",
            (_FOOTER_KEY, texto, "Rodapé permanente das respostas encontradas (gerenciado no painel)"),
        )
        conn.commit()
    return {"texto": texto, "padrao": _FOOTER_DEFAULT, "fixo": True}


@app.get("/{path:path}")
def frontend(path: str = ""):
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store, max-age=0"})

from .catalog_settings_atomic import make_router as make_catalog_settings_atomic_router
app.include_router(make_catalog_settings_atomic_router(db, operational_catalog))

from .a4_exchange_minimum_sql import expression as a4_exchange_minimum_sql


# Diagnostico seguro de erros HTTP.
from .error_audit import ErrorAuditMiddleware
app.add_middleware(ErrorAuditMiddleware)

@app.patch("/api/customers/{customer_id}/bot-atendimento")
def set_customer_bot_atendimento(customer_id: UUID, request: Request, payload: dict):
    """Habilita ou desabilita o atendimento autonomo pelo bot para o cliente."""
    if not _panel_has(request, "customers:update"):
        raise HTTPException(status_code=403, detail="Sem permissão para alterar atendimento BOT")
    ativo = bool(payload.get("ativo"))
    with db() as conn:
        row = conn.execute(
            """UPDATE contacts
               SET metadata=jsonb_set(jsonb_set(COALESCE(metadata,'{}'::jsonb),
                       '{bot_atendimento}',%s::jsonb,true),
                       '{bot_atendimento_at}',CASE WHEN %s THEN to_jsonb(now()::text) ELSE 'null'::jsonb END,true),
                   updated_at=now()
               WHERE id=%s AND contact_type='cliente'
               RETURNING id, COALESCE((metadata->>'bot_atendimento')='true',false) AS bot_atendimento""",
            ('true' if ativo else 'false', ativo, customer_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cliente não encontrado")
        conn.commit()
    return dict(row)

