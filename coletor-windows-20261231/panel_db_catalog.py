"""Fail-closed client for the current Atual Pecas panel catalog API. GET memoization is restricted to one top-level message; the bot never falls back to Google Sheets."""

from __future__ import annotations

import json
import re
from time import sleep
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from pathlib import Path
from threading import RLock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


_REQUEST_CACHE = ContextVar("atual_catalog_api_request_cache", default=None)
_REQUEST_CACHE_MAX_ENTRIES = 32
_REQUEST_CACHE_MAX_ENTRY_BYTES = 1_000_000
_REQUEST_CACHE_MAX_BYTES = 4_000_000


@contextmanager
def catalog_request_scope():
    """Memoize identical catalog GETs only inside one top-level bot message."""
    if _REQUEST_CACHE.get() is not None:
        yield
        return
    token = _REQUEST_CACHE.set({
        "responses": {},
        "hits": 0,
        "misses": 0,
        "bytes": 0,
        "lock": RLock(),
    })
    try:
        yield
    finally:
        _REQUEST_CACHE.reset(token)


def _request_cache_key(base_url: str, path: str, params: Mapping[str, object] | None) -> str:
    query = urlencode({key: value for key, value in (params or {}).items() if value is not None})
    url = f"{base_url}{path}"
    return f"{url}?{query}" if query else url


def _cached_response(url: str):
    cache = _REQUEST_CACHE.get()
    if cache is None:
        return None
    with cache["lock"]:
        if url not in cache["responses"]:
            cache["misses"] += 1
            return None
        cache["hits"] += 1
        return deepcopy(cache["responses"][url])


def _store_cached_response(url: str, payload: dict) -> None:
    cache = _REQUEST_CACHE.get()
    if cache is None:
        return
    try:
        size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))
    except (TypeError, ValueError):
        return
    if size <= 0 or size > _REQUEST_CACHE_MAX_ENTRY_BYTES:
        return
    with cache["lock"]:
        if url in cache["responses"] or len(cache["responses"]) >= _REQUEST_CACHE_MAX_ENTRIES:
            return
        if cache["bytes"] + size > _REQUEST_CACHE_MAX_BYTES:
            return
        cache["responses"][url] = deepcopy(payload)
        cache["bytes"] += size


def _decode_object_preserving_stock(obj: dict) -> dict:
    # Preserve the received JSON numeric token for stock; precision already lost
    # by the producer cannot be recovered. Keep other fields' float representation.
    def restore(value):
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, list):
            return [restore(item) for item in value]
        return value
    return {key: value if key == 'stock_quantity' else restore(value)
            for key, value in obj.items()}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class CatalogApiError(RuntimeError):
    """The panel catalog API could not provide a valid current response."""


class CatalogAuthError(CatalogApiError):
    """The protected service token is absent or malformed."""


class SourceNotDatabase(CatalogApiError):
    """The panel has not explicitly enabled the database as effective source."""


class CatalogApiClient:
    """Uncached catalog reader plus the authenticated WhatsApp order intake."""

    def __init__(self, base_url: str, *, token: str | None = None, token_file: str | None = None, timeout: float = 2.5) -> None:
        base_url = str(base_url or "").strip().rstrip("/")
        parsed = urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("base_url precisa ser uma URL HTTP(S) válida")
        if timeout <= 0:
            raise ValueError("timeout deve ser positivo")
        self.base_url = base_url
        self.timeout = float(timeout)
        self._token = self._load_token(token, token_file)
        self._opener = None

    @staticmethod
    def _load_token(token: str | None, token_file: str | None) -> str:
        value = str(token or "")
        if not value and token_file:
            try:
                value = Path(token_file).read_text(encoding="ascii").rstrip("\r\n")
            except (OSError, UnicodeError, ValueError) as error:
                raise CatalogAuthError("token do catálogo indisponível") from error
        try:
            encoded = value.encode("ascii")
        except UnicodeEncodeError as error:
            raise CatalogAuthError("token do catálogo malformado") from error
        if not 32 <= len(encoded) <= 512 or any(byte < 0x21 or byte > 0x7E for byte in encoded):
            raise CatalogAuthError("token do catálogo malformado")
        return value

    def _get_json(self, path: str, params: Mapping[str, object] | None = None) -> dict:
        url = _request_cache_key(self.base_url, path, params)
        cached = _cached_response(url)
        if cached is not None:
            return cached
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self._token}",
                "Cache-Control": "no-cache",
            },
            method="GET",
        )
        try:
            if self._opener is None:
                self._opener = build_opener(_NoRedirect())
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise CatalogApiError(f"API do catálogo respondeu HTTP {response.status}")
                payload = json.loads(response.read().decode("utf-8"),
                                     parse_float=Decimal,
                                     object_hook=_decode_object_preserving_stock)
                if isinstance(payload, dict):
                    _store_cached_response(url, payload)
        except HTTPError as error:
            status = error.code
            error.close()
            raise CatalogApiError(f"API do catálogo respondeu HTTP {status}") from None
        except (URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError) as error:
            raise CatalogApiError(f"não foi possível ler a API do catálogo ({type(error).__name__})") from None
        if not isinstance(payload, dict):
            raise CatalogApiError("resposta inesperada da API do catálogo")
        return payload

    def _post_json_once(self, path: str, payload: Mapping[str, object]) -> dict:
        if path != "/api/bot/orders/separate":
            raise ValueError("rota de escrita do bot não permitida")
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > 4096:
            raise ValueError("requisição de separação excede o limite")
        request = Request(
            f"{self.base_url}{path}",
            data=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._token}",
            },
            method="POST",
        )
        try:
            if self._opener is None:
                self._opener = build_opener(_NoRedirect())
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise CatalogApiError(f"API de pedidos respondeu HTTP {response.status}")
                raw = response.read(65537)
                if len(raw) > 65536:
                    raise CatalogApiError("resposta da API de pedidos excede o limite")
                result = json.loads(raw.decode("utf-8"))
        except HTTPError as error:
            status = error.code
            error.close()
            raise CatalogApiError(f"API de pedidos respondeu HTTP {status}") from None
        except (URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError) as error:
            raise CatalogApiError(f"não foi possível registrar a reserva ({type(error).__name__})") from None
        if not isinstance(result, dict) or not isinstance(result.get("status"), str):
            raise CatalogApiError("resposta inesperada da API de pedidos")
        return result

    def _post_json(self, path: str, payload: Mapping[str, object]) -> dict:
        """Retries only transient failures; the panel intake is idempotent by message."""
        try:
            return self._post_json_once(path, payload)
        except CatalogApiError as error:
            if "HTTP " in str(error):
                raise
            sleep(0.6)
            return self._post_json_once(path, payload)

    def submit_order_separation(self, payload: Mapping[str, object]) -> dict:
        """Reserve one exact, recently quoted catalog product by WhatsApp."""
        if not isinstance(payload, Mapping):
            raise TypeError("payload de reserva inválido")
        required = {"session", "message_id", "phone", "product_id", "quantity", "quoted_price"}
        if not required.issubset(payload):
            raise ValueError("payload de reserva incompleto")
        return self._post_json("/api/bot/orders/separate", payload)

    def effective_source(self) -> str:
        payload = self._get_json("/api/bot/catalog-source")
        source = str(payload.get("effective_source") or payload.get("source") or "").strip().lower()
        if source == "database":
            if payload.get("cutover_enabled") is not True or payload.get("live_cutover_available") is not True:
                raise SourceNotDatabase("corte para banco não está habilitado e validado")
            return source
        if source == "sheets":
            raise SourceNotDatabase("as planilhas sao apenas referencias; o bot consulta o banco do painel")
        raise SourceNotDatabase("não há fonte comercial efetiva disponível")

    def require_database_source(self) -> None:
        if self.effective_source() != "database":
            raise SourceNotDatabase("fonte efetiva do bot precisa ser o banco do painel")

    def list_categories(self) -> list[dict]:
        payload = self._get_json("/api/bot/panel-catalog/categories")
        categories = payload.get("categories")
        if not isinstance(categories, list) or any(not isinstance(row, dict) for row in categories):
            raise CatalogApiError("índice de categorias inválido")
        return categories

    def match_product_alias(self, query: str) -> bool:
        query = str(query or "").strip()
        if not query or len(query) > 120:
            return False
        payload = self._get_json("/api/bot/panel-catalog/alias-match", {"q": query})
        if not isinstance(payload, dict) or not isinstance(payload.get("matched"), bool):
            raise CatalogApiError("resposta inesperada da API de apelidos")
        return payload["matched"]

    def identify_code(self, query: str) -> dict:
        query = str(query or "").strip()
        if not query or len(query) > 80:
            raise ValueError("código de fabricante inválido")
        payload = self._get_json("/api/bot/panel-catalog/identify-code", {"q": query})
        for key in ("models", "batteries"):
            items = payload.get(key)
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise CatalogApiError(f"projeção de {key} inválida")
        battery_ids = set()
        for item in payload["batteries"]:
            product_id = str(item.get("id") or item.get("canonical_key") or "").strip()
            if not product_id or product_id in battery_ids:
                raise CatalogApiError("produto de bateria sem identidade ou duplicado na resposta")
            battery_ids.add(product_id)
        return payload

    def search_products(self, category_id: str, query: str = "", *, limit: int = 50, offset: int = 0,
                        require_stock_quantity: bool = False) -> dict:
        category_id = str(category_id or "").strip()
        if not category_id:
            raise ValueError("category_id é obrigatório")
        if not 1 <= int(limit) <= 250:
            raise ValueError("limit precisa estar entre 1 e 250")
        if int(offset) < 0:
            raise ValueError("offset não pode ser negativo")
        payload = self._get_json("/api/bot/panel-catalog/products", {
            "category_id": category_id, "q": str(query or "").strip(),
            "limit": int(limit), "offset": int(offset),
        })
        items = payload.get("items")
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise CatalogApiError("lista de produtos inválida")
        product_ids = set()
        for item in items:
            product_id = str(item.get("id") or item.get("canonical_key") or "").strip()
            if not product_id or product_id in product_ids:
                raise CatalogApiError("produto sem identidade ou duplicado na resposta")
            product_ids.add(product_id)
            if not product_has_current_quote_data(item):
                raise CatalogApiError("API retornou produto fora da regra atual de disponibilidade/preço")
            if require_stock_quantity and "stock_quantity" not in item:
                raise CatalogApiError("quantidade de estoque ausente")
            quantity = item.get("stock_quantity")
            if isinstance(quantity, str):
                if not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', quantity):
                    raise CatalogApiError("quantidade de estoque inválida")
                try:
                    quantity = Decimal(quantity)
                except InvalidOperation:
                    raise CatalogApiError("quantidade de estoque inválida") from None
                item["stock_quantity"] = quantity
            if quantity is not None and (isinstance(quantity, bool)
                    or not isinstance(quantity, (int, Decimal))
                    or not Decimal(quantity).is_finite()):
                raise CatalogApiError("quantidade de estoque inválida")
        return payload


def product_has_current_quote_data(product: Mapping[str, object]) -> bool:
    """True only when an active product has both current commercial fields."""
    if not isinstance(product, Mapping) or product.get("active") is not True:
        return False
    price = product.get("price")
    availability = product.get("availability_label")
    if price is None or isinstance(price, bool):
        return False
    try:
        number = Decimal(str(price).strip())
    except (InvalidOperation, ValueError):
        return False
    status = str(availability or "").strip().casefold()
    return number.is_finite() and number > 0 and status in {"disponível", "disponivel"}
