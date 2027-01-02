"""Authenticated panel catalog reader with fresh database reads per message."""

from __future__ import annotations

import json
import os
import re
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from core_bot.modelos import formato_tela, sem_formato_tela, unir_formato_tela, normalizar_modelo_comparacao
from modules.atual_aliases import ALIASES_MARCA as _ALIASES_MARCA_ORIGINAIS
from modules.atual_config import ALIASES_MARCA, FALLBACK
from modules.atual_modelo_textual import (
    remover_atributos_modelo, expandir_partes_modelo, normalizar_atributos_comerciais,
    ALIASES_TIPO as _ALIASES_TIPO_LEGADOS, QUALIDADES as _QUALIDADES_LEGADAS,
)
from modules.atual_estilo import formatar_lista_catalogo, combinar_respostas_catalogo, aplicar_abertura_dock
from modules.panel_db_catalog import CatalogApiClient, CatalogApiError, product_has_current_quote_data
from modules.normalizacao import normalizar_texto


_REQUEST_TIMEOUT_SECONDS = 2.5
_CACHE_LOCK = threading.RLock()
_FRESH_CATALOG_READ = ContextVar("atual_catalog_fresh_read", default=False)


@contextmanager
def catalog_fresh_read_scope():
    token = _FRESH_CATALOG_READ.set(True)
    try:
        yield
    finally:
        _FRESH_CATALOG_READ.reset(token)

_MARKER_PATTERN_CACHE = {"signature": None, "patterns": (), "dock_id": ""}
_UNSET = object()
_ACTIVE_CATALOG_ROUTE = ContextVar("atual_catalog_route", default=None)
_NORMALIZATION_SCOPE = ContextVar("atual_catalog_normalization", default=None)
_NORMALIZATION_CACHE_LIMIT = 32768


@contextmanager
def normalizacao_por_consulta():
    """Memoize somente texto puro, limitado à consulta e isolado por contexto."""
    if _NORMALIZATION_SCOPE.get() is not None:
        yield
        return
    token = _NORMALIZATION_SCOPE.set({})
    try:
        yield
    finally:
        _NORMALIZATION_SCOPE.reset(token)


@contextmanager
def usar_cliente_catalogo(client, source: str):
    """Pin one source/client for the current message."""
    source = str(source or "").strip().lower()
    if source != "database":
        raise ValueError("fonte de catálogo inválida")
    token = _ACTIVE_CATALOG_ROUTE.set((client, source))
    try:
        yield
    finally:
        _ACTIVE_CATALOG_ROUTE.reset(token)


def criar_cliente_catalogo_database():
    """Build the panel client from protected runtime configuration."""
    base_url = os.getenv("ATUAL_PANEL_DATABASE_API_URL", "").strip()
    if not base_url:
        raise ValueError("ATUAL_PANEL_DATABASE_API_URL é obrigatório")
    token_file = os.getenv("BOT_CATALOG_API_TOKEN_FILE", "")
    return CatalogApiClient(base_url, token_file=token_file, timeout=_REQUEST_TIMEOUT_SECONDS)


def _cliente_e_fonte_atuais():
    route = _ACTIVE_CATALOG_ROUTE.get()
    if route is not None:
        return route
    try:
        client = criar_cliente_catalogo_database()
        # The bot is database-only; refuse to answer if the panel does not confirm the database cutover.
        client.require_database_source()
        return client, "database"
    except (CatalogApiError, ValueError):
        return None, None


def _fonte_database_ativa() -> bool:
    route = _ACTIVE_CATALOG_ROUTE.get()
    return bool(route and route[1] == "database")

_LEGACY_CATEGORY_NAMES = {
    "tela", "telas", "telas/frontais", "telas frontais", "frontal", "frontais",
    "display", "lcd", "touch", "modulo", "bateria", "baterias", "bat",
}
_RESERVED_LEGACY_ALIASES = {
    "tela", "telas", "frontal", "frontais", "display", "lcd", "touch",
    "modulo", "bateria", "baterias", "bat",
}

# A synonym identifies one family of phone parts, not one universal SKU.
# Brand/model compatibility, product code, price, and availability remain
# properties of the matching catalog record.
_DOCK_CATEGORY_NAME = "dock de carga"
_MODEL_DISAMBIGUATORS = {
    "core", "play", "plus", "pro", "ultra", "neo", "note",
    "fe", "lite", "mini", "max", "prime", "5g", "4g", "3g", "2g", "edge",
}
_DOCK_ALIASES = tuple(sorted({
    "dock", "docks", "dock de carga", "docks de carga",
    "dock de carregamento", "dock de carga do celular",
    "placa carga", "placas carga", "placa sub", "placas sub", "placa de carga", "placas de carga", "placa de carregamento",
    "placas de carregamento", "placa auxiliar de carga",
    "plaquinha", "plaquinhas", "plaquinha de carga", "plaquinhas de carga",
    "subplaca", "subplacas", "subplaca de carga", "subplacas de carga",
    "sub placa", "sub placas", "sub placa de carga", "sub placas de carga",
    "sub-placa", "sub-placas", "sub-placa de carga", "sub-placas de carga",
}, key=lambda value: (len(value.split()), len(value)), reverse=True))
_CATEGORY_ROOTS = {
    "acessorios", "eletronicos", "ferramentas", "informatica", "utilidades",
    "servicos", "insumos de bancada", "pecas", "pecas de celular",
}
_LEGACY_QUERY_ALIASES = {
    "screen": tuple(sorted(_ALIASES_TIPO_LEGADOS["tela"] | {"frontais", "displays", "modulos", "touc"})),
    "battery": tuple(sorted(_ALIASES_TIPO_LEGADOS["bateria"])),
}
_RESERVED_LEGACY_ALIASES.update(alias for aliases in _LEGACY_QUERY_ALIASES.values() for alias in aliases)

_STOP_WORDS = {
    "a", "as", "o", "os", "um", "uma", "uns", "umas", "de", "da",
    "das", "do", "dos", "em", "no", "na", "nos", "nas", "pra", "pro",
    "para", "por", "com", "sem", "e", "ou", "tem", "tenho", "teria",
    "teriam", "vende", "vendem", "quero", "queria", "preciso", "procuro",
    "busco", "gostaria", "poderia", "pode", "consegue", "qual", "quais",
    "quanto", "custa", "custe", "valor", "preco", "precos", "modelo",
    "modelos", "marca", "fabricante", "voce", "voces", "vcs", "me", "manda",
    "passa", "saber", "sobre", "favor", "porfavor", "pfv", "amg", "amiga",
    "amigo", "bom", "dia", "tarde", "noite", "disponivel", "disponibilidade",
    "boa", "oi", "ola", "opa", "vc", "gentileza", "obrigado", "obrigada",
    "ta", "esta", "sai", "saindo", "fica", "ficando", "ai", "aqui",
}


def limpar_cache_painel() -> None:
    """Limpa os caches locais, inclusive para testes."""
    with _CACHE_LOCK:
        _MARKER_PATTERN_CACHE.update(signature=None, patterns=(), dock_id="")
        _aliases_comparaveis.cache_clear()
        _aliases_produto_ordenados.cache_clear()


def carregar_indice():
    """Read categories exclusively from the verified panel database API."""
    client, source = _cliente_e_fonte_atuais()
    if source != "database":
        return None
    try:
        return client.list_categories()
    except CatalogApiError:
        return None


def carregar_produtos_categoria(category_id: str, search: str = ""):
    """Read current product data directly; never cache database results between messages."""
    client, source = _cliente_e_fonte_atuais()
    if source == "database":
        try:
            payload = client.search_products(str(category_id), search, limit=250, offset=0,
                                             require_stock_quantity=True)
            items = payload.get("items") or []
            total = payload.get("total")
            if type(total) is not int or total < len(items):
                raise CatalogApiError("total de produtos inválido")
            # Valide a primeira página mesmo quando ela for a única, curta
            # ou ampla demais para paginação. Nunca deduza identidade do SKU.
            seen = {str(item.get("id") or "") for item in items}
            if "" in seen or len(seen) != len(items):
                raise CatalogApiError("identidades ausentes ou duplicadas na paginação")
            # A short first page or an excessively broad search stays incomplete;
            # the existing resolver must clarify rather than quote that sample.
            if not 250 < total <= 5000 or len(items) != 250:
                return payload
            collected = list(items)
            while len(collected) < total:
                page = client.search_products(str(category_id), search, limit=250,
                    offset=len(collected), require_stock_quantity=True)
                rows = page.get("items") or []
                if page.get("total") != total or len(rows) != min(250, total-len(collected)):
                    raise CatalogApiError("catálogo alterado ou paginação incompleta")
                for item in rows:
                    identity = str(item.get("id") or "")
                    if not identity or identity in seen:
                        raise CatalogApiError("identidades duplicadas na paginação")
                    seen.add(identity)
                collected.extend(rows)
            return {**payload, "items": collected}
        except (CatalogApiError, ValueError):
            return None
    return None


def _contem_frase(texto: str, frase: str) -> bool:
    frase = _normalizar_consulta(frase)
    if not frase:
        return False
    return f" {frase} " in f" {_normalizar_consulta(texto)} "


def _normalizar_consulta(texto: object) -> str:
    """Normalize accents/case and a few verified transcription splits."""
    chave = str(texto or "")
    cache = _NORMALIZATION_SCOPE.get()
    if cache is not None and chave in cache:
        return cache[chave]
    valor = normalizar_texto(texto)
    # These exact forms appeared in the audited fallback messages. Avoid
    # fuzzy matching model identifiers or applying broad phonetic guesses.
    valor = re.sub(r"\bsam\s+ung\b", "samsung", valor)
    valor = re.sub(r"\btra\s+eira\b", "traseira", valor)
    valor = re.sub(r"\btrazeira\b", "traseira", valor)
    resultado = re.sub(r"\s+", " ", valor).strip()
    if cache is not None and len(cache) < _NORMALIZATION_CACHE_LIMIT and len(chave) <= 4096:
        cache[chave] = resultado
    return resultado


def extrair_codigo_isolado(mensagem: str) -> str | None:
    """Recognize a message that contains only one code and optional greeting/request words."""
    texto = str(mensagem or "").strip()
    texto = re.sub(
        r"^(?:(?:bom dia|boa tarde|boa noite|oi|ol[aá])(?:\s+|[,;:]\s*))+",
        "", texto, flags=re.IGNORECASE,
    )
    texto = re.sub(r"^(?:voc[eê]s?|tem)\s+tem\s+", "", texto, flags=re.IGNORECASE)
    texto = re.sub(
        r"^(?:(?:qual\s+(?:e\s+)?(?:o\s+)?(?:modelo|c[oó]digo)|modelo|c[oó]digo)"
        r"(?:\s+do\s+fabricante)?\s+)+",
        "", texto, flags=re.IGNORECASE,
    )
    texto = texto.strip(" \t,.:;!?()[]{}")
    if not re.fullmatch(
        r"[a-z]{1,6}(?:[-\s]?[a-z])?[\d]{1,5}[a-z]{0,3}(?:/[a-z]{1,4})?",
        texto, flags=re.IGNORECASE,
    ):
        return None
    return texto


def _separar_peca_modelo(mensagem: str) -> str:
    """Separe só peça conhecida colada a uma identidade alfanumérica."""
    # "bateria pro MotoG10" usa preposição; Pro depois do modelo continua
    # sendo variante distintiva e não é apagado.
    mensagem = re.sub(r"\b(tela|frontal|display|modulo|touch|touc|bateria|bat|dock|conector)\s+pro\s+",
                      r"\1 para o ", mensagem, flags=re.IGNORECASE)
    mensagem = re.sub(
        r"(?<![a-z0-9])(?!baterias?\b|telas\b|telaa\b|displays\b)"
        r"(tela|frontal|display|bateria|bat)"
        r"(?=[a-z]+(?:\s+[a-z]+){0,4}\s*\d)",
        r"\1 ", mensagem, flags=re.IGNORECASE,
    )
    return re.sub(r"(?<![a-z0-9])(samsung|galaxy)(?=[a-z]\s*\d)",
                  r"\1 ", mensagem, flags=re.IGNORECASE)


def _categoria_dock(indice: list[dict]) -> dict | None:
    candidatas = [categoria for categoria in indice if isinstance(categoria, dict)
                  and _normalizar_consulta(categoria.get("name")) == _DOCK_CATEGORY_NAME
                  and _roteamento_habilitada(categoria)]
    return max(candidatas, key=lambda categoria: len(str(categoria.get("path", ""))), default=None)


def _formas_categoria(aliases) -> set[str]:
    """Add conservative Portuguese singular/plural forms to taxonomy aliases."""
    formas = set()
    stopwords = {"a", "as", "o", "os", "de", "da", "do", "e", "para"}
    for alias in aliases:
        normalizado = _normalizar_consulta(alias)
        if not normalizado:
            continue
        formas.add(normalizado)
        tokens = normalizado.split()
        singulares = list(tokens)
        plurais = list(tokens)
        mudou_singular = False
        mudou_plural = False
        for index, token in enumerate(tokens):
            if token in stopwords or len(token) < 4:
                continue
            singular = token
            if token.endswith("oes"):
                singular = token[:-3] + "ao"
            elif token.endswith("ais"):
                singular = token[:-3] + "al"
            elif token.endswith(("ores", "ares", "eres")):
                singular = token[:-2]
            elif token.endswith("s"):
                singular = token[:-1]
            if singular != token:
                singulares[index] = singular
                mudou_singular = True

            plural = token
            if token.endswith("al"):
                plural = token[:-2] + "ais"
            elif token.endswith("el"):
                plural = token[:-2] + "eis"
            elif token.endswith("ol"):
                plural = token[:-2] + "ois"
            elif token.endswith("ul"):
                plural = token[:-2] + "uis"
            elif token.endswith("ao"):
                plural = token[:-2] + "oes"
            elif token.endswith(("r", "z")):
                plural = token + "es"
            elif not token.endswith("s"):
                plural = token + "s"
            if plural != token:
                plurais[index] = plural
                mudou_plural = True

            # Also accept one-word inflection differences in multiword names.
            if singular != token:
                individual = list(tokens)
                individual[index] = singular
                formas.add(" ".join(individual))
            if plural != token:
                individual = list(tokens)
                individual[index] = plural
                formas.add(" ".join(individual))
        if mudou_singular:
            formas.add(" ".join(singulares))
        if mudou_plural:
            formas.add(" ".join(plurais))
    return formas


@lru_cache(maxsize=256)
def _aliases_comparaveis(aliases: tuple[str, ...]) -> tuple:
    """Pré-calcule a mesma comparação textual usada por _contem_frase."""
    return tuple((alias, _normalizar_consulta(alias)) for alias in aliases)


def _categoria_legacy(categoria: dict) -> bool:
    nome = normalizar_texto(categoria.get("name", ""))
    segmentos = [normalizar_texto(segmento) for segmento in str(
        categoria.get("path", "")
    ).split(" / ")]
    # Protect only the actual legacy category identities. A new category such
    # as "Pilhas e baterias avulsas" may legitimately contain "bateria" in
    # its name or aliases without being the Sheets-backed phone-battery path.
    return nome in _LEGACY_CATEGORY_NAMES or any(
        segmento in _LEGACY_CATEGORY_NAMES for segmento in segmentos
    )


def _aliases_categoria(categoria: dict) -> list[str]:
    aliases = categoria.get("aliases") or categoria.get("normalization_tags") or []
    if isinstance(aliases, str):
        aliases = [aliases]
    nome = categoria.get("name") or str(categoria.get("path", "")).split("/")[-1]
    normalizados = _formas_categoria(value for value in [nome, *aliases] if value)
    nome_normalizado = _normalizar_consulta(nome)
    if nome_normalizado in _LEGACY_CATEGORY_NAMES:
        familia = "battery" if nome_normalizado in {"bateria", "baterias", "bat"} else "screen"
        normalizados.update(_LEGACY_QUERY_ALIASES[familia])
    if _normalizar_consulta(nome) == _DOCK_CATEGORY_NAME:
        # O cadastro histórico também atribuía aliases de conector avulso ao
        # Dock. Remova-os antes de acrescentar os aliases próprios da placa.
        normalizados = {
            alias for alias in normalizados
            if not re.search(r"\bconector(?:es)?\b", alias)
        }
        normalizados.update(_DOCK_ALIASES)
    if _normalizar_consulta(nome) in {"conector de carga avulso", "conector avulso"}:
        normalizados.update({
            "conector solto", "conectores soltos", "conector avulso",
            "conectores avulsos", "conector de carga solto",
            "conector de carga avulso",
        })
    return sorted((value for value in normalizados if value),
                  key=lambda value: (value not in _QUALIDADES_LEGADAS,
                                     len(value.split()), len(value)), reverse=True)


def _aliases_produto_categoria(categoria: dict) -> list[str]:
    """Aliases entered on products can identify their enabled category too."""
    aliases = categoria.get("product_aliases") or []
    if isinstance(aliases, str):
        aliases = [aliases]
    textos = tuple(str(value) for value in aliases if value)
    return list(_aliases_produto_ordenados(textos))


def _aliases_custom_categoria(categoria: dict) -> list[str]:
    """Operator-entered product aliases; safe to route legacy families too."""
    aliases = categoria.get("custom_aliases") or []
    if isinstance(aliases, str):
        aliases = [aliases]
    textos = tuple(str(value) for value in aliases if value)
    return list(_aliases_produto_ordenados(textos))


@lru_cache(maxsize=256)
def _aliases_produto_ordenados(aliases: tuple[str, ...]) -> tuple[str, ...]:
    """Memoize only ordering of exact text; never store commercial records."""
    normalizados = _formas_categoria(aliases)
    return tuple(sorted((value for value in normalizados if value),
                        key=lambda value: (len(value.split()), len(value)), reverse=True))


def _categoria_atributo_frontal(categoria: dict, indice: list[dict]) -> bool:
    """Aro qualifica a frontal; não é outra peça nem um frame avulso."""
    nome = _normalizar_consulta(categoria.get("name"))
    return bool(re.fullmatch(r"(?:(?:tela|frontal|display)\s+)?(?:com|sem)\s+aro", nome)) and any(
        categoria.get("parent_id") == pai.get("id")
        and _normalizar_consulta(pai.get("name")) in {"telas/frontais", "telas frontais", "telas", "frontais"}
        for pai in indice if isinstance(pai, dict)
    )


@normalizacao_por_consulta()
def _categorias_correspondentes(mensagem: str, indice: list[dict], *, include_legacy: bool = False):
    mensagem = _separar_peca_modelo(str(mensagem or ""))
    ocorrencias = _roteamento_ocorrencias(mensagem, indice)
    dock = _categoria_dock(indice)
    if not ocorrencias and dock and re.search(r"\bsub\s+[a-z]{1,10}\s*\d{1,4}[a-z]?\b", _normalizar_consulta(mensagem)):
        return [(dock, "sub")]
    candidatas = [item for item in ocorrencias if item["enabled"]
                  and (include_legacy or item["kind"] != "legacy")]
    if not candidatas:
        return []
    melhor = max((len(item["alias"].split()), len(item["alias"])) for item in candidatas)
    unicas = {}
    for item in candidatas:
        if (len(item["alias"].split()), len(item["alias"])) == melhor:
            categoria = item["category"]
            unicas[str(categoria.get("id") or categoria.get("canonical_key"))] = (categoria, item["alias"])
    return list(unicas.values())


# Grafia de carga ambigua: encaminhar sem inferir tela, flex ou subplaca.
_CARGA_AMBIGUA = re.compile(r"\b(?:conecto|doc)\s+(?:de\s+)?carga\b")


_OUTRA_PECA = re.compile(r"\b(?:(?:gavetas?|bandejas?)(?: de)? (?:chip|sim)|flex sub)\b")


def preparar_consulta_pecas(texto: str) -> str:
    # Remove only an adjacent inferred category, never a separate request.
    texto = re.sub(r"(?im)^([ \t]*)tela[ \t]+(?=(?:gavetas?|bandejas?)(?:[ \t]+de)?[ \t]+(?:chip|sim)\b|flex[ \t]+sub\b)",
                   r"\1", texto)
    # Share only an explicit handset, never attributes or a second model.
    par = re.fullmatch(
        r"\s*(?:(?:tem|valor|pre[c?]o)(?: da| de)?\s+)?(?:a\s+)?(bateria|tela|frontal)"
        r"(?:\s+e\s+|\s*[,;+]\s*|\s*\n\s*)(?:a\s+)?(bateria|tela|frontal)\s+"
        r"(?:(?:de|do|para)\s+)?(xr|iphone\s*(?:xr|xs(?: max)?|x|\d{1,2}(?: pro max| pro| plus| mini)?))[?!. ]*",
        texto, re.I)
    if par and (par[1].lower() == "bateria") != (par[2].lower() == "bateria"):
        return f"{par[1]} {par[3]}\n{par[2]} {par[3]}"
    return texto


def tem_categoria_painel(
    mensagem: str, *, indice=_UNSET, include_legacy: bool = False
) -> bool:
    """Check the current category index for a non-legacy category mention."""
    texto = str(mensagem or "")
    if not texto.strip():
        return False
    if indice is _UNSET:
        indice = carregar_indice()
    if not isinstance(indice, list):
        return False
    texto_normalizado = _normalizar_consulta(texto)
    if _CARGA_AMBIGUA.search(texto_normalizado) or _OUTRA_PECA.search(texto_normalizado):
        return True
    if (
        re.search(r"\bconector(?:es)?\b", texto_normalizado)
        and not re.search(
            r"\b(?:dock|soltos?|avulsos?|plaquinhas?|sub\s*placas?)\b",
            texto_normalizado,
        )
    ):
        return True
    return bool(_categorias_correspondentes(
        texto, indice, include_legacy=include_legacy
    ))


def tem_alias_produto_painel(texto: str) -> bool:
    """Check active operator-entered product aliases through the panel API."""
    if not isinstance(texto, str) or not texto.strip():
        return False
    try:
        from modules.panel_db_catalog import catalog_request_scope
        with catalog_request_scope():
            client, source = _cliente_e_fonte_atuais()
            if source != "database":
                return False
            return bool(client.match_product_alias(texto))
    except (CatalogApiError, ValueError):
        return False


def _comparacao_modelo_comercial(texto: object) -> str:
    """Reutilize a comparação final do legado sem consultar seu catálogo."""
    valor = _normalizar_consulta(normalizar_atributos_comerciais(texto))
    # Códigos explícitos do A12 identificam variantes distintas, não atributos
    # descartáveis. Não completar códigos nem remover zeros de outros literais.
    valor = re.sub(r"\ba\s*12[\s()-]+(?:a\s*)?(125|127)\b\)?", r"a\1", valor)
    # Hífen separa grafias do mesmo identificador; não apague letras, pontos
    # ou membros de compatibilidade separados por barra.
    valor = re.sub(r"(?<=[a-z0-9])-(?=[a-z0-9])", " ", valor)
    # c/aro e s/aro são atributos, não a letra final de A15C/A15S. Mantenha
    # também a distinção com/sem antes de aplicar as stopwords da consulta.
    valor = re.sub(r"\b([cs])\s*/\s*(aro|ci|flex|tv)\b",
                   lambda match: ("com" if match[1] == "c" else "sem") + match[2], valor)
    valor = re.sub(r"\b(com|sem|con)\s+(aro|ci|flex|tv)\b",
                   lambda match: ("sem" if match[1] == "sem" else "com") + match[2], valor)
    # IP13 já é convertido pelo normalizador original, mas o prefixo
    # iPhone13 ainda precisa de fronteira antes dos sufixos Pro/Pro Max.
    valor = re.sub(r"\biphone(?=\d)", "iphone ", valor)
    # Regras textuais de normalizar_base/canonizar_modelo do selecionador
    # original, sem suas buscas, pistas comerciais ou inferências de marca.
    valor = re.sub(r"\bmoto\s*(?=[eg]\s*\d)", "moto ", valor)
    valor = re.sub(r"\bmg\s*(\d)", r"g\1", valor)
    valor = re.sub(r"\bred\s+mi\b", "redmi", valor)
    valor = re.sub(r"\bedege\b", "edge", valor)
    # Regra de canonizar_modelo: SM é prefixo técnico, não a letra S/M
    # acrescentada ao código. A127 continua distinto de A127F.
    valor = re.sub(r"\bsm[-\s]*([a-z]\d{1,4}[a-z]?)\b", r"\1", valor)
    valor = re.sub(r"\b([a-z]{1,3})-([a-z]\d+[a-z0-9]*)\b", r"\1\2", valor)
    valor = re.sub(r"\bbt\s+(s\d+[a-z0-9]*)\b", r"bt\1", valor)
    valor = re.sub(r"(?<=[a-z0-9])(?=[45]g\b)", " ", valor)
    valor = re.sub(r"(?<=\d)\s*pro\s*max\b", " pro max", valor)
    valor = re.sub(
        r"\b(?=[a-z0-9]*\d)([a-z0-9]+?)(pro|max|plus|mini|power|play|core|lite|neo|ultra|fe|prime)\b",
        r"\1 \2", valor,
    )
    # A mesma equivalência Note10/Note 10 vale para Smart8, MS60, iPad9
    # e demais prefixos. Não descarte o prefixo nem a letra final.
    valor = re.sub(r"\b([a-z]{2,})(?=\d)", r"\1 ", valor)
    valor = normalizar_modelo_comparacao(valor)
    # A comparação legada separa a letra final. Aqui ela fica atômica para
    # não desaparecer nas stopwords: A52 S == A52S, mas A52 != A52S.
    return re.sub(r"(?<=\d)\s+([a-z])\b", r"\1", valor)


def _tokens_consulta_sem_saudacao(mensagem: str) -> list[str]:
    texto = _normalizar_consulta(mensagem)
    texto = re.sub(r"\b(?:bo+m|bo+a)\s+(?:di+a+|tarde+|noite+)\b", " ", texto)
    return texto.split()


def _termos_da_consulta(mensagem: str, alias_categoria: str) -> set[str]:
    tokens = _tokens_consulta_sem_saudacao(mensagem)
    alias_tokens = _normalizar_consulta(alias_categoria).split()
    if alias_tokens and alias_categoria not in _QUALIDADES_LEGADAS:
        for start in range(len(tokens) - len(alias_tokens) + 1):
            if tokens[start:start + len(alias_tokens)] == alias_tokens:
                del tokens[start:start + len(alias_tokens)]
                break
    tokens = _comparacao_modelo_comercial(" ".join(tokens)).split()
    # Um alias composto identifica a categoria, mas seus atributos explícitos
    # continuam filtros de SKU: "tela OLED" nunca equivale só a "tela".
    atributos = set(_comparacao_modelo_comercial(alias_categoria).split()) - set(
        _comparacao_modelo_comercial(remover_atributos_modelo(alias_categoria)).split()
    )
    return {token for token in tokens if token not in _STOP_WORDS} | atributos


def _termos_sem_aliases(mensagem: str, aliases: tuple[str, ...]) -> set[str]:
    tokens = _tokens_consulta_sem_saudacao(mensagem)
    for alias in aliases:
        alias_tokens = _normalizar_consulta(alias).split()
        start = 0
        while alias_tokens and start <= len(tokens) - len(alias_tokens):
            if tokens[start:start + len(alias_tokens)] == alias_tokens:
                del tokens[start:start + len(alias_tokens)]
            else:
                start += 1
    tokens = _comparacao_modelo_comercial(" ".join(tokens)).split()
    return {token for token in tokens if token not in _STOP_WORDS}


def _produto_pertence_a_categoria(produto: dict, categorias: list[dict]) -> bool:
    ids = {str(categoria.get("id") or categoria.get("canonical_key"))
           for categoria, _ in categorias}
    if str(produto.get("category_id") or "") in ids:
        return True
    secundarios = produto.get("secondary_category_ids") or []
    if isinstance(secundarios, str):
        try:
            secundarios = json.loads(secundarios)
        except ValueError:
            secundarios = [secundarios]
    if ids.intersection(str(value) for value in secundarios):
        return True
    def normalize_path(value):
        return " / ".join(
            _normalizar_consulta(segment)
            for segment in str(value or "").split(" / ")
            if _normalizar_consulta(segment)
        )

    product_path = normalize_path(produto.get("category_path", ""))
    category_paths = [normalize_path(categoria.get("path", "")) for categoria, _ in categorias]
    return any(
        product_path == path or product_path.startswith(path + " / ")
        for path in category_paths if path
    )


def _tokens_produto(produto: dict) -> set[str]:
    campos = (
        "name", "description", "sku", "product_code", "barcode", "manufacturer",
        "manufacturer_name", "device_brand", "brand_name", "quality", "quality_name",
        "model", "modelo", "descricao", "marca", "codigo",
    )
    valores = [produto.get(campo) for campo in campos]
    for campo_tags in (
        "search_tags", "tags", "bot_product_aliases",
        "product_aliases", "aliases", "normalization_tags",
    ):
        tags = produto.get(campo_tags) or []
        if isinstance(tags, str):
            tags = [tags]
        if isinstance(tags, (list, tuple, set)):
            valores.extend(tags)
    for campo in ("compatible_models", "device_models"):
        for modelo in produto.get(campo) or []:
            if isinstance(modelo, dict):
                valores.extend((modelo.get("brand"), modelo.get("model"),
                                modelo.get("brand_name"), modelo.get("name")))
                valores.extend(modelo.get("aliases") or [])
    for marca in _marcas_aparelho(produto):
        valores.extend((marca, *_aliases_marca_comerciais().get(marca, set())))
    for modelo in _modelos_compativeis(produto):
        for valor in _valores_modelo_vinculado(modelo):
            valores.extend(_identidades_modelo_vinculado(valor))
    return {token for valor in valores if valor
            for token in _comparacao_modelo_comercial(valor).split()}


def _marcas_aparelho(produto: dict) -> set[str]:
    # `brand_name` no catálogo do painel é marca/fabricante comercial da peça.
    # Fabricante do aparelho vem das compatibilidades do modelo.
    marcas = {str(produto["device_brand"]).strip()} if produto.get("device_brand") else set()
    for campo, brand_key in (("compatible_models", "brand"), ("device_models", "brand_name")):
        for modelo in produto.get(campo) or []:
            if isinstance(modelo, dict) and modelo.get(brand_key):
                marcas.add(str(modelo[brand_key]).strip())
    return {_marca_canonica(marca) for marca in marcas if marca}


def _aliases_marca_comerciais() -> dict[str, set[str]]:
    # Delta textual de atual_consulta_catalogo_final.ALIASES_MARCA. Não
    # importe aquele módulo: ele também carrega leitores SQL e contexto Redis.
    complementos = {
        "tablet samsung": {"tablet samsung", "tablet galaxy", "tablet"},
        "samsung": {"galaxy", "sm"}, "motorola": {"motorla"},
        "xiaomi": {"niaomi"}, "asus": {"zenfone", "rog"},
        "philco": {"phico"}, "ipad": {"ipad"},
        "multilaser": {"multilaser"}, "oppo": {"oppo"},
        "positivo": {"positivo"}, "sony": {"sony"},
    }
    resultado = {}
    for tabela in (_ALIASES_MARCA_ORIGINAIS, ALIASES_MARCA, complementos):
        for marca, aliases in tabela.items():
            resultado.setdefault(marca, {marca}).update(aliases)
    return resultado


def _marca_canonica(marca: object) -> str:
    valor = _normalizar_consulta(marca)
    for canonica, aliases in _aliases_marca_comerciais().items():
        if valor in aliases:
            return canonica
    return valor


def _modelos_compativeis(produto: dict) -> list[dict]:
    modelos = []
    for campo in ("compatible_models", "device_models"):
        valores = produto.get(campo) or []
        if isinstance(valores, dict):
            valores = [valores]
        modelos.extend(item for item in valores if isinstance(item, dict))
    ids = produto.get("device_model_ids") or []
    if isinstance(ids, (list, tuple, set)):
        modelos.extend({"id": value} for value in ids if value)
    return modelos


def _chave_familia_modelo(valor: object) -> str:
    """Separe atributos legados da identidade, preservando todas as variantes."""
    familia = remover_atributos_modelo(valor)
    familia = re.sub(r"^(?:vidro|display|frontal|tela)\s+", "", familia, flags=re.IGNORECASE)
    familia = re.sub(r"^galaxy\s+", "", familia, flags=re.IGNORECASE)
    return _normalizar_consulta(familia)


def _familia_modelo_canonica(marca: object, nome_modelo: object) -> str:
    """Normalize brand-prefixed aliases to one commercial handset family."""
    familia = _chave_familia_modelo(nome_modelo)
    marca_key = normalizar_texto(marca)
    prefixos = {
        "motorola": ("motorola ", "moto "),
        "samsung": ("samsung ",),
        "apple": ("apple ",),
        "xiaomi": ("xiaomi ",),
        "huawei": ("huawei ",),
        "oppo": ("oppo ",),
        "realme": ("realme ",),
        "nokia": ("nokia ",),
    }.get(marca_key, ())
    familia_key = normalizar_texto(familia)
    for prefixo in prefixos:
        prefixo_key = normalizar_texto(prefixo)
        if familia_key.startswith(prefixo_key):
            familia_key = normalizar_texto(familia[len(prefixo):].strip())
            break
    return familia_key


def _modelos_unicos_vinculados(produto: dict) -> list[dict]:
    """Deduplicate API projections and known commercial variants per device family."""
    unicos = {}
    for modelo in _modelos_compativeis(produto):
        marca = _marca_canonica(
            modelo.get("brand") or modelo.get("brand_name") or ""
        )
        nome = _comparacao_modelo_comercial(_chave_familia_modelo(
            modelo.get("model") or modelo.get("modelo") or modelo.get("name") or ""
        ))
        identificador = str(modelo.get("id") or "").strip()
        aliases = modelo.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        alias_key = tuple(sorted(_comparacao_modelo_comercial(alias) for alias in aliases
                                 if _comparacao_modelo_comercial(alias)))
        chave = ((marca, nome) if marca or nome else
                 ("id", identificador) if identificador else
                 ("aliases", alias_key))
        unicos.setdefault(chave, modelo)
    return list(unicos.values())


def _produto_tem_modelo_vinculado(produto: dict) -> bool:
    return any(
        any(modelo.get(chave) for chave in ("id", "model", "modelo", "name", "brand", "brand_name"))
        or modelo.get("aliases")
        for modelo in _modelos_compativeis(produto)
    )


def _categoria_exige_modelo(categoria: dict) -> bool:
    caminho = _normalizar_consulta(categoria.get("path", ""))
    return _categoria_legacy(categoria) or caminho.startswith("pecas de celular /")


def _valores_modelo_vinculado(modelo: dict) -> list:
    valores = [modelo.get(chave) for chave in ("model", "modelo", "name")]
    aliases = modelo.get("aliases") or []
    valores += [aliases] if isinstance(aliases, str) else list(aliases)
    if _marca_canonica(modelo.get("brand") or modelo.get("brand_name") or "") == "iphone":
        # The existing 5G..8G alias rule needs the separately stored iPhone brand.
        valores = [
            f"iphone {valor}" if re.match(r"^[5-8]\s*g\b", str(valor or "").strip(), re.I)
            else valor for valor in valores
        ]
    return valores


def _identidades_modelo_vinculado(valor: object) -> list[str]:
    # Retire c/aro etc. ANTES de separar barras, senão "c" vira aparelho.
    texto = remover_atributos_modelo(valor)
    # Product finish can be appended to the linked phone model by suppliers.
    texto = re.sub(r"\bcurvad[oa]s?\b", " ", texto)
    # Supplier quality/technology notes found in model-link fields are not
    # handset identities and must not block a compatible-model match.
    texto = re.sub(r"\(\s*prime\s*\)", " ", texto)
    texto = re.sub(
        r"\b(?:premium|genuina|soft|dr|jh)\b|\bnao precisa trocar eprom\b|"
        r"\bnao precisa trc eprom\b|"
        r"\b1(?:a|ª)?\s+geracao\b",
        " ", texto,
    )
    partes = [_comparacao_modelo_comercial(_chave_familia_modelo(parte))
              for parte in texto.split("/")]
    return [_comparacao_modelo_comercial(parte)
            for parte in expandir_partes_modelo(partes)]


def _modelo_vinculado_aparece_na_consulta(produto: dict, mensagem: str) -> bool:
    # Legacy supplier names call the 2020 iPhone SE "5SE 2020", while the
    # canonical product-device link is "iPhone SE 2 (2020)". Normalize this
    # exact alias before comparing linked models so the category lookup sees
    # the same handset identity as the canonical database relationship.
    mensagem = re.sub(
        r"(?i)(?<![a-z0-9])iphone\s+5se\s+2020(?![a-z0-9])",
        "iphone se 2 2020",
        str(mensagem or ""),
    )
    texto = _comparacao_modelo_comercial(mensagem)
    tokens_consulta = set(re.findall(r"[a-z0-9]+", texto))
    aliases_por_marca = _aliases_marca_comerciais()
    texto_marca = _normalizar_consulta(mensagem).replace("-", " ")
    marcas_explicitas = [(len(alias), marca) for marca, aliases in aliases_por_marca.items()
                        for alias in aliases if f" {alias} " in f" {texto} "
                        or f" {alias} " in f" {texto_marca} "]
    marca_explicita = max(marcas_explicitas)[1] if marcas_explicitas else ""
    identidades_consulta = _identidades_modelo_vinculado(mensagem)
    if len(identidades_consulta) > 1:
        if len({marca for _, marca in marcas_explicitas}) > 1:
            return False
        return any(
            _modelo_vinculado_aparece_na_consulta(produto, f"{marca_explicita} {identidade}".strip())
            for identidade in identidades_consulta
        )
    # Quality/finish notes must not act as model disambiguators. Keep exact
    # markers such as 4G/5G from the cleaned device identity.
    tokens_consulta = set().union(*(
        set(re.findall(r"[a-z0-9]+", identidade))
        for identidade in identidades_consulta
    )) if identidades_consulta else tokens_consulta
    submarcas_consulta = tokens_consulta & {"redmi", "poco", "mi"}
    for modelo in _modelos_compativeis(produto):
        marca = modelo.get("brand") or modelo.get("brand_name")
        marca_canonica = _marca_canonica(marca) if marca else ""
        # Marca e modelo devem vir do mesmo vínculo, não de duas
        # compatibilidades independentes presentes no mesmo SKU.
        if marca_explicita and marca_canonica and marca_explicita != marca_canonica:
            continue
        valores = _valores_modelo_vinculado(modelo)
        identidades = [identidade for valor in valores[:3]
                       for identidade in _identidades_modelo_vinculado(valor)]
        marcadores = _MODEL_DISAMBIGUATORS | {"power", "redmi", "poco", "mi"}
        # Marcadores e letras finais pertencem à identidade, não ao estoque.
        # Um código técnico alternativo pode ser alias, mas A52 não abrevia
        # A52S (nem 10 abrevia 10C) dentro da mesma família numérica.
        assinaturas = {}
        for identidade in identidades:
            assinatura = frozenset(identidade.split()) & marcadores
            codigos = assinaturas.setdefault(assinatura, {})
            for raiz, letra in re.findall(r"\b([a-z]*\d{1,4})([a-z]{0,3})\b", identidade):
                codigos.setdefault(raiz, set()).add(letra)
        for valor in valores[3:]:
            for identidade in _identidades_modelo_vinculado(valor):
                assinatura = frozenset(identidade.split()) & marcadores
                if assinaturas and assinatura not in assinaturas:
                    continue
                codigos = assinaturas.get(assinatura, {})
                if any(raiz in codigos and letra not in codigos[raiz]
                       for raiz, letra in re.findall(r"\b([a-z]*\d{1,4})([a-z]{0,3})\b", identidade)):
                    continue
                identidades.append(identidade)
        for normalizado in identidades:
            if not normalizado:
                continue
            tokens_modelo = set(re.findall(r"[a-z0-9]+", normalizado))
            # Cada membro/alias declara uma identidade. A01/A02 Core não
            # declara A01 Core; a união de tokens não pode autorizar o SKU.
            # Rede omitida abre somente variantes da mesma família exata.
            # Sufixos comerciais continuam obrigatórios; rede explícita filtra.
            redes = {"2g", "3g", "4g", "5g"}
            marcadores_exatos = (_MODEL_DISAMBIGUATORS | {"power"}) - redes
            if tokens_consulta & redes:
                marcadores_exatos |= redes
            if any((marker in tokens_consulta) != (marker in tokens_modelo)
                   for marker in marcadores_exatos):
                continue
            submarcas_modelo = tokens_modelo & {"redmi", "poco", "mi"}
            if submarcas_consulta and submarcas_modelo and submarcas_consulta.isdisjoint(submarcas_modelo):
                continue
            if _contem_frase(texto, normalizado):
                return True
            # Exact model codes (A01/G22/K41) can be used without repeating
            # the maker's full marketing name.
            codigos = re.findall(r"\b[a-z]{1,5}\d{1,4}[a-z]{0,3}\b", normalizado)
            if any(codigo in tokens_consulta for codigo in codigos):
                return True
            # A categoria + identidade exata pode omitir o fabricante. O
            # chamador ainda pede esclarecimento se houver mais de uma marca.
            if marca_canonica:
                aliases_marca = aliases_por_marca.get(marca_canonica, {marca_canonica})
                for alias in sorted(aliases_marca - {"redmi", "poco", "mi"}, key=len, reverse=True):
                    prefixo = _comparacao_modelo_comercial(alias) + " "
                    sem_marca = normalizado.removeprefix(prefixo)
                    if sem_marca != normalizado and sem_marca and _contem_frase(texto, sem_marca):
                        return True
    return False


def _formatar_preco(valor):
    if valor is None or isinstance(valor, bool):
        return None
    bruto = str(valor).strip()
    if bruto.startswith("R$"):
        bruto = bruto[2:].strip()
    if "," in bruto:
        if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:\.\d{3})+),\d+", bruto):
            return None
        bruto = bruto.replace(".", "").replace(",", ".")
    try:
        numero = Decimal(bruto)
    except (InvalidOperation, ValueError):
        return None
    if not numero.is_finite() or numero < 0:
        return None
    return f"R$ {numero:.2f}".replace(".", ",")


def _formatar_disponibilidade(produto: dict):
    valor = produto.get("availability_label")
    if valor is None:
        valor = produto.get("availability", produto.get("disponibilidade"))
    if isinstance(valor, bool):
        return "disponível" if valor else "indisponível"
    texto = normalizar_texto(valor)
    if texto in {"disponivel", "em estoque", "available", "true", "sim"}:
        return "disponível"
    if texto in {"indisponivel", "fora de estoque", "esgotado", "unavailable", "false", "nao"}:
        return "indisponível"
    return None


def _formatar_estoque(valor) -> str:
    """Exibe o saldo validado pelo cliente, sem inferir disponibilidade."""
    if isinstance(valor, bool) or not isinstance(valor, (int, Decimal)):
        return ""
    if isinstance(valor, Decimal) and not valor.is_finite():
        return ""
    texto = format(valor, "f") if isinstance(valor, Decimal) else str(valor)
    if "." in texto:
        texto = texto.rstrip("0").rstrip(".")
    return f" Estoque: {texto.replace('.', ',')}."


_TELAS = (_LEGACY_CATEGORY_NAMES - {"bateria", "baterias", "bat"}) | {"telas frontais"}


def _vidro_avulso(texto: object) -> bool:
    texto = re.sub(r"\b(?:com|sem|[cs]\s*/)\s*vidros?\b", "", _normalizar_consulta(texto))
    return bool(re.search(r"\bvidros?\b", texto))


def _produto_vidro(produto: dict) -> bool:
    return any(_vidro_avulso(produto.get(c)) for c in ("name", "description"))


def _disponivel_para_cotacao_database(produto: dict) -> bool:
    """Somente o rótulo comercial explícito autoriza oferecer o produto."""
    rotulo = produto.get("availability_label")
    return isinstance(rotulo, str) and _normalizar_consulta(rotulo) == "disponivel"


def _assinaturas_modelo_exibido(texto: str) -> set[frozenset[str]]:
    # A product-name comparison must extract the phone identity from a natural
    # question such as "voce tem a tela do A51?". Without filtering request
    # fillers and category words, the extra words make an exact model look
    # different from the same model in the catalog label.
    ignorados = (
        (_STOP_WORDS - {"pro"})
        | _RESERVED_LEGACY_ALIASES
        | {"moto", "galaxy", "redmi", "poco", "mi", "iphone", "ipad", "4g", "5g"}
    )
    for marca, aliases in _aliases_marca_comerciais().items():
        for alias in [marca] + list(aliases):
            ignorados.update(_normalizar_consulta(alias).split())
    identidades = _identidades_modelo_vinculado(
        remover_atributos_modelo(str(texto or ""))
    )
    return {
        assinatura
        for identidade in identidades
        if (assinatura := frozenset(token for token in identidade.split() if token not in ignorados))
    }


def _produto_nome_corresponde_modelo_consultado(produto: dict, mensagem: str) -> bool:
    consulta = _assinaturas_modelo_exibido(mensagem)
    nome = str(produto.get("name") or produto.get("description") or "")
    redes_consulta = set(re.findall(r"\b[45]g\b", _comparacao_modelo_comercial(mensagem)))
    redes_rotulo = set(re.findall(r"\b[45]g\b", _comparacao_modelo_comercial(nome)))
    if redes_consulta and not redes_consulta.issubset(redes_rotulo):
        return False
    rotulo = _assinaturas_modelo_exibido(nome)
    return not consulta or not rotulo or rotulo.issubset(consulta)


def _formatar_resposta_indisponivel(produtos: list[dict]) -> str:
    linhas = []
    for produto in produtos:
        nome = str(produto.get("name") or produto.get("description") or "").strip()
        if _produto_vidro(produto):
            nome = re.sub(r"^(?:tela|frontal)\s+", "", nome, flags=re.I)
        preco = _formatar_preco(produto.get("price"))
        if nome and preco:
            linhas.append(f"\u2022 {nome} \u2014 indispon\u00edvel \u2014 {preco}")
    if not linhas:
        return FALLBACK
    return (
        "No momento, estas op\u00e7\u00f5es est\u00e3o indispon\u00edveis, amg:\n"
        + "\n".join(linhas)
    )


_ROTULOS_QUALIDADE = (
    ("1\u00aa LINHA AK", re.compile(r"\b(?:1a?|primeira)\s+linha\s+ak\b")),
    ("1\u00aa LINHA", re.compile(r"\b(?:1a?|primeira)\s+linha\b")),
    ("MECANIC", re.compile(r"\b(?:mecanic|mechanic|mcanic)\b")),
    ("NACIONAL", re.compile(r"\bnacional\b")),
    ("ORIGINAL CHINA", re.compile(r"\boriginal\s+china\b")),
    ("WEFIX", re.compile(r"\bwefix\b")),
    ("VEZR", re.compile(r"\bvezr\b")),
    ("GOLD", re.compile(r"\bgold\b")),
    ("CHINA", re.compile(r"\b(?:china|uuf)\b")),
)
_ROTULOS_QUALIDADE_TELA = (
    ("MACAQUINHO VIVID", re.compile(r"\bmacaquinho\s+vivid\b")),
    ("VIVID HD", re.compile(r"\bvivid\s+hd\b")),
    ("DR FHD", re.compile(r"\bdr\s+fhd\b")),
    ("INCEL", re.compile(r"\bincel\b")),
    ("INCELL", re.compile(r"\bincell\b")),
    ("AMOLED", re.compile(r"\bamoled\b")),
    ("OLED", re.compile(r"\boled\b")),
    ("SEM CI", re.compile(r"\bsem\s+ci\b")),
    ("JK", re.compile(r"\bjk\b")),
    ("VIVID", re.compile(r"\bvivid\b")),
)
_MARCAS_MODELO_PREFIXOS = {
    "motorola": ("motorola ", "moto "),
    "samsung": ("samsung ", "galaxy "),
    "xiaomi": ("xiaomi ", "redmi "),
    "oppo": ("oppo ",),
    "realme": ("realme ",),
    "nokia": ("nokia ",),
    "huawei": ("huawei ",),
    "apple": ("apple ",),
}
_QUALIDADE_NO_MODELO = re.compile(
    r"\b(?:1a\s+linha(?:\s+ak)?|primeira\s+linha(?:\s+ak)?|"
    r"mecanic|mechanic|mcanic|nacional|original|china|uuf|wefix|vezr|gold|"
    r"incell|oled|amoled|premium|b\s+fina|b\s+grossa)\b"
)


def _texto_fornecedores(produto: dict) -> list[str]:
    fornecedores = produto.get("suppliers") or []
    if isinstance(fornecedores, (dict, str)):
        fornecedores = [fornecedores]
    nomes = []
    for fornecedor in fornecedores:
        nome = fornecedor.get("name") if isinstance(fornecedor, dict) else fornecedor
        nome = str(nome or "").strip()
        if nome and nome not in nomes:
            nomes.append(nome)
    return nomes


def _fornecedor_principal(produto: dict) -> str:
    fornecedores = produto.get("suppliers") or []
    if isinstance(fornecedores, (dict, str)):
        fornecedores = [fornecedores]
    for fornecedor in fornecedores:
        if isinstance(fornecedor, dict) and fornecedor.get("is_primary") is True:
            return str(fornecedor.get("name") or "").strip()
    return next(iter(_texto_fornecedores(produto)), "")


def _produto_e_bateria(produto: dict) -> bool:
    categoria = _normalizar_consulta(
        produto.get("category_path") or produto.get("category_name") or ""
    )
    return "bateria" in categoria


def _produto_e_tela(produto: dict) -> bool:
    return any(_normalizar_consulta(produto.get(campo)).split(" / ")[-1] in _TELAS
               for campo in ("category_name", "category_path"))


def _texto_tela(produto: dict) -> str:
    return " ".join(_normalizar_consulta(produto.get(c) or "")
                    for c in ("name", "description"))


def _cor_tela(produto: dict) -> str:
    cor = re.search(r"\b(?:preto|branco|azul|verde|cinza|prata|roxo|rosa|dourado|vermelho|violeta)"
                    r"(?:\s+(?:escuro|claro))?\b", _texto_tela(produto))
    return cor[0].upper() if cor else ""


def _qualidade_tela_no_nome(nome: str) -> str:
    encontrados = []
    for rotulo, padrao in (*_ROTULOS_QUALIDADE, *_ROTULOS_QUALIDADE_TELA):
        for match in padrao.finditer(nome):
            rotulo_encontrado = rotulo
            if rotulo == "CHINA" and match.group(0) == "uuf":
                rotulo_encontrado = "UUF"
            encontrados.append(
                (match.start(), match.end(), rotulo_encontrado)
            )

    selecionados = []
    for inicio, fim, rotulo in sorted(
        encontrados, key=lambda item: (item[0], -(item[1] - item[0]), item[2])
    ):
        if any(inicio < outro_fim and outro_inicio < fim
               for outro_inicio, outro_fim, _ in selecionados):
            continue
        selecionados.append((inicio, fim, rotulo))
    return " ".join(dict.fromkeys(rotulo for _, _, rotulo in sorted(selecionados)))


def _qualidade_comercial(produto: dict) -> str:
    nome = _normalizar_consulta(produto.get("name") or produto.get("description") or "")
    bateria = _produto_e_bateria(produto)
    tela = _produto_e_tela(produto)
    if tela:
        rotulos = _qualidade_tela_no_nome(_texto_tela(produto))
        for campo in ("brand_name", "manufacturer_name"):
            marca = _normalizar_consulta(produto.get(campo) or "")
            if marca in {"wefix", "vivid", "jk", "dr"} and marca.upper() not in rotulos.split():
                rotulos = (rotulos + " " + marca.upper()).strip()
        if _produto_vidro(produto):
            return ("VIDRO " + rotulos).strip()
        fornecedores = {_normalizar_consulta(nome) for nome in _texto_fornecedores(produto)}
        qualidade = str(produto.get("quality_name") or "").strip()
        if qualidade and _normalizar_consulta(qualidade) not in fornecedores:
            if _normalizar_consulta(qualidade) not in _normalizar_consulta(rotulos):
                rotulos = " ".join(parte for parte in (rotulos, qualidade.upper()) if parte)
        return rotulos
    for rotulo, padrao in _ROTULOS_QUALIDADE:
        match = padrao.search(nome)
        if match:
            if bateria and rotulo == "CHINA" and match.group(0) == "uuf":
                return "UUF"
            return rotulo
    fornecedores = {_normalizar_consulta(nome) for nome in _texto_fornecedores(produto)}
    qualidade = str(produto.get("quality_name") or "").strip()
    if qualidade and _normalizar_consulta(qualidade) not in fornecedores:
        return qualidade.upper()
    return ""


def _rotulos_qualidade_em_texto(texto: object) -> set[str]:
    """Return known battery labels while keeping supplier UUF distinct from China."""
    normalizado = _normalizar_consulta(texto)
    encontrados = []
    for rotulo, padrao in _ROTULOS_QUALIDADE:
        for match in padrao.finditer(normalizado):
            rotulo_encontrado = rotulo
            if rotulo == "CHINA" and match.group(0) == "uuf":
                rotulo_encontrado = "UUF"
            encontrados.append((match.start(), match.end(), rotulo_encontrado))
    # Prefer the longest exact label when labels overlap (for example,
    # "1a linha ak" also contains the shorter phrase "1a linha").
    selecionados = []
    for inicio, fim, rotulo in sorted(
        encontrados, key=lambda item: (item[0], -(item[1] - item[0]), item[2])
    ):
        if any(inicio < outro_fim and outro_inicio < fim
               for outro_inicio, outro_fim, _ in selecionados):
            continue
        selecionados.append((inicio, fim, rotulo))
    return {_normalizar_qualidade(rotulo) for _, _, rotulo in selecionados}


def _normalizar_qualidade(valor: object) -> str:
    normalizado = _normalizar_consulta(valor)
    if normalizado == "uuf":
        return "uuf"
    if normalizado == "china":
        return "china"
    if normalizado in {"mechanic", "mcanic"}:
        return "mecanic"
    if normalizado in {"1a linha ak", "1 linha ak", "primeira linha ak"}:
        return "1a linha ak"
    if normalizado in {"1a linha", "1 linha", "primeira linha"}:
        return "1a linha"
    return normalizado


def _qualidades_explicitas_da_consulta(mensagem: str, codigo: str) -> tuple[set[str], str]:
    """Extract known quality labels and any leftover qualifier text.

    The leftover is retained as a strict constraint. An unknown word after an
    exact battery code must never silently widen the answer to other qualities.
    """
    texto = _normalizar_consulta(mensagem)
    matches = []
    for rotulo, padrao in _ROTULOS_QUALIDADE:
        for match in padrao.finditer(texto):
            rotulo_encontrado = rotulo
            if rotulo == "CHINA" and match.group(0) == "uuf":
                rotulo_encontrado = "UUF"
            matches.append((match.start(), match.end(), rotulo_encontrado))
    selecionados = []
    for inicio, fim, rotulo in sorted(
        matches, key=lambda item: (item[0], -(item[1] - item[0]), item[2])
    ):
        if any(inicio < outro_fim and outro_inicio < fim
               for outro_inicio, outro_fim, _ in selecionados):
            continue
        selecionados.append((inicio, fim, rotulo))

    caracteres = list(texto)
    for inicio, fim, _ in selecionados:
        caracteres[inicio:fim] = " " * (fim - inicio)
    residual = "".join(caracteres)
    codigos = {codigo}
    codigos.update(_codigos_tecnicos_na_mensagem(mensagem))
    for valor in codigos:
        codigo_normalizado = _normalizar_consulta(valor)
        if not codigo_normalizado:
            continue
        residual = re.sub(
            r"(?<![a-z0-9])" + re.escape(codigo_normalizado) + r"(?![a-z0-9])",
            " ", residual,
        )

    ignorados = set(_STOP_WORDS) | {
        "bateria", "baterias", "bat", "battery", "batteries", "celula",
        "celulas", "codigo", "cod", "ref", "referencia", "peca", "pecas",
        "produto", "produtos", "item", "itens", "estoque", "saldo",
        "cotacao", "orcamento", "preco", "precos",
    }
    for marca, aliases in _aliases_marca_comerciais().items():
        ignorados.update(_normalizar_consulta(marca).split())
        for alias in aliases:
            ignorados.update(_normalizar_consulta(alias).split())
    for alias in _ALIASES_TIPO_LEGADOS.get("bateria", set()):
        ignorados.update(_normalizar_consulta(alias).split())

    tokens = [
        token for token in re.findall(r"[a-z0-9]+", residual)
        if token and token not in ignorados
    ]
    rotulos = {_normalizar_qualidade(rotulo) for _, _, rotulo in selecionados}
    return rotulos, " ".join(tokens)


def _qualidades_explicitas_do_produto(produto: dict) -> set[str]:
    rotulos = set()
    for campo in ("name", "description"):
        valor = produto.get(campo)
        if valor:
            # China and UUF are not interchangeable battery qualifiers, and a
            # free-text name is insufficient evidence for either one.
            rotulos.update(
                _rotulos_qualidade_em_texto(valor) - {"china", "uuf"}
            )
    for campo in ("quality", "quality_name"):
        valor = produto.get(campo)
        if valor:
            rotulos.update(_rotulos_qualidade_em_texto(valor))
            rotulo_exato = _normalizar_qualidade(valor)
            if rotulo_exato:
                rotulos.add(rotulo_exato)
    for campo in ("brand_name", "manufacturer_name"):
        rotulos.update(_rotulos_qualidade_em_texto(produto.get(campo) or ""))
    return rotulos


def _marcas_peca(produto: dict) -> set[str]:
    return {_normalizar_qualidade(produto[c]) for c in ("brand_name", "manufacturer_name")
            if produto.get(c)}


def _produto_tem_qualificadores_bateria(
    produto: dict, rotulos_solicitados: set[str], residual_solicitado: str,
) -> bool:
    if not rotulos_solicitados.issubset(_qualidades_explicitas_do_produto(produto)):
        return False
    # Nunca confirmar uma marca por fornecedor ou compatibilidade do aparelho.
    if not residual_solicitado:
        return True
    return _normalizar_qualidade(residual_solicitado) in _marcas_peca(produto)


def _variacao_aro(produto: dict) -> str:
    valor = _normalizar_consulta(produto.get("frame_type") or "")
    if valor in {"com aro", "com_aro"}:
        return "com_aro"
    if valor in {"sem aro", "sem_aro"}:
        return "sem_aro"
    nome = _normalizar_consulta(produto.get("name") or produto.get("description") or "")
    if _produto_e_tela(produto):
        texto = _texto_tela(produto)
        aro = re.search(r"\b(com|sem)\s+aro\b|\b([cs])\s*/\s*a(?:\s*/?\s*ro)?\b", texto)
        if aro:
            return "sem_aro" if (aro[1] == "sem" or aro[2] == "s") else "com_aro"
        if re.search(r"\baro\b", texto) and _cor_tela(produto):
            return "com_aro"
    compacto = re.sub(r"[\s/]+", "", nome)
    if compacto.endswith(("saro", "semaro")):
        return "sem_aro"
    if compacto.endswith(("caro", "comaro")):
        return "com_aro"
    return ""


def _assinatura_compatibilidade(produto: dict, mensagem: str = "") -> tuple[str, ...]:
    codigo_bateria = re.sub(
        r"[^a-z0-9]+", "", _normalizar_consulta(produto.get("battery_model_code") or "")
    )
    redes_solicitadas = set(re.findall(
        r"\b([2345]g)\b", _comparacao_modelo_comercial(mensagem)
    )) if mensagem else set()
    modelos = set()
    for modelo in _modelos_compativeis(produto):
        if mensagem and not _modelo_vinculado_aparece_na_consulta(
            {"compatible_models": [modelo]}, mensagem
        ):
            continue
        marca = _marca_canonica(modelo.get("brand") or modelo.get("brand_name") or "")
        nome = str(modelo.get("model") or modelo.get("modelo") or modelo.get("name") or "")
        nome = _normalizar_consulta(_chave_familia_modelo(nome))
        nome = _QUALIDADE_NO_MODELO.sub(" ", nome)
        nome = re.sub(r"\b(?:c\s+aro|s\s+aro|com\s+aro|sem\s+aro)\b", " ", nome)
        nome = re.sub(r"\s+", " ", nome).strip()
        rede = _normalizar_consulta(modelo.get("network_generation") or "")
        if rede not in {"2g", "3g", "4g", "5g"}:
            sufixo_rede = re.search(r"\b([2345]g)$", nome)
            rede = sufixo_rede.group(1) if sufixo_rede else ""
        nome = re.sub(r"\s+[2345]g$", "", nome).strip()
        # A network suffix in a catalog alias must not split the same
        # commercial phone when the customer asked only for its base model.
        # Keep the generation in the key only when the query states it.
        if redes_solicitadas:
            if rede not in redes_solicitadas:
                continue
        else:
            rede = ""
        for prefixo in _MARCAS_MODELO_PREFIXOS.get(marca, ()):
            if nome.startswith(prefixo):
                nome = nome[len(prefixo):].strip()
                break
        compacto = re.sub(r"[^a-z0-9]+", "", nome)
        if not nome or (codigo_bateria and compacto == codigo_bateria):
            continue
        identidade = f"{nome}:{rede}" if rede else nome
        modelos.add(f"{marca}:{identidade}" if marca else identidade)
    return tuple(sorted(modelos))


def _nome_produto_sem_modelos(produto: dict) -> str:
    nome = str(produto.get("name") or produto.get("description") or "").strip()
    valores = []
    for modelo in _modelos_compativeis(produto):
        marca = str(modelo.get("brand") or modelo.get("brand_name") or "").strip()
        nome_modelo = str(modelo.get("model") or modelo.get("modelo") or modelo.get("name") or "").strip()
        valores.extend((f"{marca} {nome_modelo}".strip(), nome_modelo))
    for valor in sorted(set(valores), key=len, reverse=True):
        if len(valor) < 2:
            continue
        nome = re.sub(
            r"(?<![a-z0-9])" + re.escape(valor) + r"(?![a-z0-9])",
            " ", nome, flags=re.IGNORECASE,
        )
    nome = re.sub(
        r"\b(?:motorola|moto|samsung|galaxy|xiaomi|redmi|oppo|realme|nokia|huawei|"
        r"apple|iphone|ipad|telas?|frontais?|baterias?)\b",
        " ", nome, flags=re.IGNORECASE,
    )
    nome = _QUALIDADE_NO_MODELO.sub(" ", nome)
    nome = re.sub(
        r"\b(?:c\s*/\s*aro|s\s*/\s*aro|com\s+aro|sem\s+aro|s\s*/\s*a\s*/\s*ro)\b",
        " ", nome, flags=re.IGNORECASE,
    )
    return re.sub(r"[\s/|?-]+", " ", nome).strip(" ,.;:").strip()


def _titulo_resposta_catalogo(produtos: list[dict], mensagem: str) -> str:
    categoria = "PRODUTO"
    for produto in produtos:
        caminho = str(produto.get("category_path") or produto.get("category_name") or "")
        normalizado = _normalizar_consulta(caminho)
        if "bateria" in normalizado:
            categoria = "BATERIA"
            break
        if "tela" in normalizado or "frontal" in normalizado:
            categoria = "VIDRO" if _produto_vidro(produto) else "FRONTAL"
            break
        if caminho:
            categoria = caminho.split("/")[-1].strip().upper()

    modelos = {}
    if mensagem:
        for produto in produtos:
            for modelo in _modelos_compativeis(produto):
                if not _modelo_vinculado_aparece_na_consulta(
                    {"compatible_models": [modelo]}, mensagem
                ):
                    continue
                marca = modelo.get("brand") or modelo.get("brand_name") or ""
                nome_modelo = str(
                    modelo.get("model") or modelo.get("modelo") or modelo.get("name") or ""
                ).strip()
                if not marca or not nome_modelo:
                    continue
                label = _formatar_identidade_modelo(
                    marca, _chave_familia_modelo(nome_modelo)
                )
                if _marca_canonica(marca) == "xiaomi":
                    consulta_modelo = _normalizar_consulta(mensagem)
                    for submarca in ("redmi", "poco"):
                        if (re.search(rf"\b{submarca}\b", consulta_modelo)
                                and not re.search(rf"\b{submarca}\b", _normalizar_consulta(label))):
                            label = re.sub(
                                r"^Xiaomi\s+", f"Xiaomi {submarca.title()} ", label,
                                count=1, flags=re.IGNORECASE,
                            )
                            break
                if not re.search(r"\b[45]g\b", _normalizar_consulta(mensagem)):
                    label = re.sub(r"\s+\([245]G\)$", "", label, flags=re.IGNORECASE)
                    label = re.sub(r"\s+[245]G$", "", label, flags=re.IGNORECASE)
                if label:
                    modelos.setdefault(normalizar_texto(label), label)
    modelo = min(modelos.values(), key=lambda item: (len(item), item), default="")
    titulo = " ".join(parte for parte in (categoria, modelo) if parte).strip()

    codigos_bateria = sorted({
        str(produto.get("battery_model_code") or "").strip().upper()
        for produto in produtos if str(produto.get("battery_model_code") or "").strip()
    })
    if categoria == "BATERIA" and codigos_bateria:
        titulo += f" ({'/'.join(codigos_bateria)})"

    resumo_codigo = _resumo_modelo_por_codigo(produtos, mensagem) if mensagem else ""
    codigo_tecnico = re.search(r"pelo c?digo\s+(.+?)\.$", resumo_codigo, flags=re.IGNORECASE)
    if codigo_tecnico and titulo:
        titulo += f" ({codigo_tecnico.group(1)})"
    return titulo


def _texto_bateria(valor: object) -> str:
    texto = _normalizar_consulta(valor or "")
    return re.sub(r"\b([cs])\s*/\s*flex\b",
                  lambda m: "com flex" if m[1] == "c" else "sem flex", texto)


def _marca_pedida(mensagem: str) -> str:
    match = re.search(r"\bmarca\s+(?:da\s+peca\s+)?([a-z0-9-]+)\b", _texto_bateria(mensagem))
    return _normalizar_qualidade(match[1]) if match else ""


def _atributos_bateria(campos) -> tuple[set[str], set[str], set[bool]]:
    """Conjuntos vazios significam ausência. Dois valores no mesmo eixo conflitam."""
    marcas, flex, origem = set(), set(), set()
    for campo in campos:
        texto = _texto_bateria(campo)
        marcas.update(re.findall(r"\b(?:wefix|gold|foxconn|vezr|mecanic|mechanic|mcanic|ak)\b", texto))
        flex.update(re.findall(r"\b(com|sem)\s+flex\b", texto))
        for match in re.finditer(r"\b(nao\s+)?genuina\b", texto):
            origem.add(not match.group(1))
    return {_normalizar_qualidade(m) for m in marcas}, flex, origem


def _variante_bateria(produto: dict, qualidade: str) -> tuple[str, str, bool | None] | None:
    campos = ("name", "description", "quality_name", "quality", "variant_label",
              "manufacturer_name", "brand_name")
    marcas, flex, origem = _atributos_bateria(produto.get(k) for k in campos)
    if any(len(valores) > 1 for valores in (marcas, flex, origem)):
        return None
    marca = next(iter(marcas), "")
    # Um campo estruturado pode incluir a variante no próprio rótulo.
    qualidade = re.sub(r"\b(?:(?:COM|SEM)\s+FLEX|(?:NÃO\s+|NAO\s+)?GENU[IÍ]NA)\b",
                       "", qualidade).strip()
    if marca and not qualidade:
        qualidade = marca.upper()
    elif marca and not _atributos_bateria([qualidade])[0]:
        qualidade = f"{qualidade} {marca.upper()}"
    return qualidade, next(iter(flex), ""), next(iter(origem), None)


def _bateria_segura(produto: dict, mensagem: str) -> bool:
    pedida = _marca_pedida(mensagem)
    if pedida and pedida not in _marcas_peca(produto):
        return False
    variante = _variante_bateria(produto, _qualidade_comercial(produto))
    if variante is None:
        return False
    qualidade, flex, origem = variante
    marcas, tipos, origens = _atributos_bateria([mensagem])
    return ((not marcas or marcas == _atributos_bateria([qualidade])[0])
            and (not tipos or tipos == {flex})
            and (not origens or origens == {origem}))


def _chave_produto_para_resposta(produto: dict, mensagem: str) -> tuple:
    compatibilidade = _assinatura_compatibilidade(produto, mensagem)
    if not compatibilidade:
        compatibilidade = _assinatura_compatibilidade(produto)
    if not compatibilidade:
        return ("id", str(produto.get("id") or produto.get("product_code") or id(produto)))
    categoria = _normalizar_consulta(
        produto.get("category_path") or produto.get("category_name") or ""
    )
    qualidade = _qualidade_comercial(produto)
    descriptor = ""
    if "bateria" in categoria:
        qualidade, flex, genuina = _variante_bateria(produto, qualidade)
        descriptor = (flex, genuina, _normalizar_qualidade(produto.get("brand_name") or ""))
    qualidade = _normalizar_consulta(qualidade)
    fornecedor = _normalizar_consulta(_fornecedor_principal(produto))
    if fornecedor == qualidade:
        fornecedor = ""
    aro = _variacao_aro(produto)
    codigo_bateria = _normalizar_consulta(produto.get("battery_model_code") or "")
    if _produto_e_tela(produto):
        descriptor = (_cor_tela(produto), formato_tela(produto.get("name"), produto.get("description")))
    elif "bateria" not in categoria:
        descriptor = _normalizar_consulta(_nome_produto_sem_modelos(produto))
    return (categoria, compatibilidade, codigo_bateria, qualidade, fornecedor, aro, descriptor)


def _rotulo_linha_produto(produto: dict) -> str:
    categoria = _normalizar_consulta(
        produto.get("category_path") or produto.get("category_name") or ""
    )
    qualidade = _qualidade_comercial(produto)
    aro = _variacao_aro(produto)
    if "bateria" in categoria:
        qualidade, flex, genuina = _variante_bateria(produto, qualidade)
        if genuina is not None:
            qualidade += " GENUÍNA" if genuina else " NÃO GENUÍNA"
        if flex:
            qualidade += f" {flex.upper()} FLEX"
        return qualidade or "Qualidade n\u00e3o informada"
    if _produto_e_tela(produto):
        variacao = {"com_aro": "com aro", "sem_aro": "sem aro"}.get(aro, "")
        return " ".join(parte for parte in (qualidade or "Qualidade n\u00e3o informada", variacao, _cor_tela(produto),
            formato_tela(produto.get("name"), produto.get("description"))) if parte)
    return _nome_produto_sem_modelos(produto) or qualidade or "Produto"


def _ordenar_grupos_resposta(item: tuple) -> tuple:
    produto, rotulo = item
    qualidade = _normalizar_consulta(_qualidade_comercial(produto))
    ordem_qualidade = {
        "china": 0, "uuf": 0, "1a linha ak": 1, "1a linha": 2,
        "mecanic": 3, "nacional": 4, "original china": 5,
        "vezr": 6, "gold": 7, "wefix": 8,
    }
    ordem_aro = {"com_aro": 0, "sem_aro": 1, "": 2}.get(_variacao_aro(produto), 3)
    return (ordem_qualidade.get(qualidade, 50), qualidade, ordem_aro, _normalizar_consulta(rotulo))


def _formatar_resposta(produtos: list[dict], mensagem: str = "", *, baterias=False) -> str:
    if baterias and mensagem and not _marca_pedida(mensagem):
        # Uma marca desconhecida pode aparecer só em outro candidato ou fornecedor.
        # Isso restringe a busca, nunca serve de prova positiva.
        texto = _texto_bateria(mensagem)
        solicitadas = set()
        for item in produtos:
            fornecedores = {_normalizar_qualidade(f) for f in _texto_fornecedores(item)}
            for marca in _marcas_peca(item) | fornecedores:
                if _contem_frase(texto, marca) and marca not in _marcas_aparelho(item):
                    solicitadas.add(marca)
        if solicitadas:
            produtos = [p for p in produtos if solicitadas <= (
                _marcas_peca(p) | _atributos_bateria(
                    [p.get("name"), p.get("quality_name"), p.get("description")]
                )[0]
            )]
    produtos = [p for p in produtos
                if not (baterias or _produto_e_bateria(p)) or _bateria_segura(p, mensagem)]
    if not produtos:
        return FALLBACK
    if _fonte_database_ativa():
        grupos = {}
        for produto in produtos:
            if not _disponivel_para_cotacao_database(produto):
                continue
            preco = _formatar_preco(produto.get("price"))
            if not preco:
                continue
            chave = _chave_produto_para_resposta(produto, mensagem)
            grupo = grupos.setdefault(chave, {
                "produto": produto,
                "rotulo": _rotulo_linha_produto(produto),
                "precos": set(),
            })
            grupo["precos"].add(preco)
        if not grupos:
            return FALLBACK

        ordenados = sorted(
            [
                (grupo["produto"], grupo["rotulo"], grupo["precos"])
                for grupo in grupos.values()
            ],
            key=lambda item: _ordenar_grupos_resposta((item[0], item[1])),
        )
        linhas = []
        titulo = _titulo_resposta_catalogo(produtos, mensagem)
        if titulo:
            linhas.extend((titulo, ""))
        for produto, rotulo, precos in ordenados:
            valores = sorted(
                precos,
                key=lambda valor: Decimal(
                    valor.removeprefix("R$").replace(".", "").replace(",", ".").strip()
                ),
            )
            linhas.append(f"\u2022 {rotulo} \u2014 {' / '.join(valores)}")
        return formatar_lista_catalogo(linhas)

    # Legacy source formatting remains available for isolated rollback only.
    linhas = []
    tem_indisponivel = False
    for produto in produtos:
        nome = str(produto.get("name") or produto.get("description") or "").strip()
        preco = _formatar_preco(produto.get("price", produto.get("preco")))
        disponibilidade = _formatar_disponibilidade(produto)
        if not nome or not preco or not disponibilidade:
            return FALLBACK
        tem_indisponivel |= disponibilidade == "indispon\u00edvel"
        sufixo = (_formatar_estoque(produto.get("stock_quantity"))
                  if _fonte_database_ativa() else "")
        linhas.append((f"{nome} \u2014 {preco} ({disponibilidade})", sufixo))
    if len(linhas) == 1:
        linha, sufixo = linhas[0]
        if tem_indisponivel:
            return f"{linha}, amg.{sufixo}"
        return f"Temos {linha} amg.{sufixo}"
    introducao = "Para esse item encontrei, amg:" if tem_indisponivel else "Para esse item vamos ter, amg:"
    return introducao + "\n" + "\n".join(
        f"\u2022 {linha}{'.' if sufixo else ''}{sufixo}" for linha, sufixo in linhas
    )


def _formatar_identidade_modelo(brand: object, model_name: object, network: object = None) -> str:
    marca = _marca_canonica(brand or "")
    identidades = _identidades_modelo_vinculado(model_name)
    identidade = next((value for value in identidades if value), "")
    if not identidade:
        return ""
    rede = str(network or "").strip().upper()
    # Catalog rows may encode the network generation in both the model label
    # and the structured field. Keep the structured value and show it once.
    if rede in {"2G", "3G", "4G", "5G"}:
        identidade = re.sub(rf"\s+{re.escape(rede.lower())}$", "", identidade).strip()
    for prefixo in _MARCAS_MODELO_PREFIXOS.get(marca, ()):
        if identidade.startswith(prefixo):
            # The maker or sub-brand is already written before the model in
            # the customer-facing title (for example, "Realme C55").
            identidade = identidade[len(prefixo):].strip()
            break
    modelo = " ".join(
        token.upper() if re.search(r"\d", token) else token.capitalize()
        for token in identidade.split()
    )
    marca_texto = {
        "samsung": "Samsung", "motorola": "MOTO", "xiaomi": "Xiaomi",
        "iphone": "iPhone", "apple": "Apple", "huawei": "Huawei",
        "oppo": "Oppo", "realme": "Realme", "nokia": "Nokia",
    }.get(marca, str(brand or "").strip().title())
    if marca in {"iphone", "ipad"} and modelo.lower().startswith(("iphone ", "ipad ")):
        label = modelo
    else:
        label = f"{marca_texto} {modelo}".strip()
    rede = str(network or "").strip().upper()
    if rede in {"2G", "3G", "4G", "5G"}:
        return f"{label} ({rede})"
    return label



def _resposta_bateria_com_cotacao(
    resumo: str,
    produtos: list[dict],
    mensagem: str = "",
) -> str:
    """Keep battery responses scoped to the requested phone or battery code."""
    cotacao = _formatar_resposta(produtos, mensagem=mensagem, baterias=True)
    if cotacao == FALLBACK:
        return FALLBACK
    cotacao = re.sub(
        r"^Tem Sim[,.!]?\s*\n\s*\n",
        "",
        cotacao,
        count=1,
        flags=re.IGNORECASE,
    )
    partes = ["Tem Sim"]
    if resumo.strip():
        partes.append(resumo.strip())
    partes.append(cotacao.strip())
    return "\n\n".join(partes)


def _modelos_exibidos_em_produtos(produtos: list[dict], *, battery_code: str = "") -> list[str]:
    codigo = re.sub(r"[^a-z0-9]+", "", _normalizar_consulta(battery_code))
    modelos = {}
    for produto in produtos:
        for modelo in _modelos_compativeis(produto):
            marca = modelo.get("brand") or modelo.get("brand_name")
            nome = modelo.get("model") or modelo.get("modelo") or modelo.get("name")
            identidades = _identidades_modelo_vinculado(nome)
            if not marca or not identidades:
                continue
            # Legacy imports occasionally put a battery code in the handset
            # model link. Do not report that code as a compatible phone.
            if codigo and all(codigo in re.sub(r"[^a-z0-9]+", "", value) for value in identidades):
                continue
            for identidade in identidades:
                label = _formatar_identidade_modelo(marca, identidade, modelo.get("network_generation"))
                if label:
                    modelos.setdefault(normalizar_texto(label), label)
    return [modelos[key] for key in sorted(modelos)]



def _raiz_alias_modelo(marca: object, valor: object) -> str:
    chave = _comparacao_modelo_comercial(_chave_familia_modelo(valor))
    marca_canonica = _marca_canonica(marca or "")
    for prefixo in _MARCAS_MODELO_PREFIXOS.get(marca_canonica, ()):
        prefixo_normalizado = _comparacao_modelo_comercial(prefixo)
        if chave.startswith(prefixo_normalizado):
            chave = chave[len(prefixo_normalizado):].strip()
            break
    return re.sub(r"\s+[245]g$", "", chave).strip()


def _resumo_modelo_por_codigo(produtos: list[dict], mensagem: str) -> str:
    consulta = _comparacao_modelo_comercial(mensagem)
    encontrados = {}
    codigos = {}
    for produto in produtos:
        for modelo in _modelos_compativeis(produto):
            aliases = modelo.get("aliases") or []
            if isinstance(aliases, str):
                aliases = [aliases]
            marca = modelo.get("brand") or modelo.get("brand_name") or ""
            nome_modelo = str(
                modelo.get("model") or modelo.get("modelo") or modelo.get("name") or ""
            ).strip()
            raiz_modelo = _raiz_alias_modelo(marca, nome_modelo)
            for alias in aliases:
                codigo = _comparacao_modelo_comercial(alias)
                if not codigo or not _contem_frase(consulta, codigo):
                    continue
                # Aparelhos como G45/A51 sao nomes comerciais, nao codigos
                # tecnicos para anexar entre parenteses.
                if _raiz_alias_modelo(marca, alias) == raiz_modelo:
                    continue
                rede = str(modelo.get("network_generation") or "").strip().upper()
                chave = (normalizar_texto(marca), raiz_modelo, rede)
                label = _formatar_identidade_modelo(marca, nome_modelo, rede)
                if label:
                    encontrados[chave] = label
                    codigos.setdefault(chave, set()).add(str(alias).strip())
    if len(encontrados) != 1:
        return ""
    chave = next(iter(encontrados))
    codigo_texto = ", ".join(sorted(codigos.get(chave) or []))
    return f"Identifiquei {encontrados[chave]} pelo c\u00f3digo {codigo_texto}."


def _identificar_payload_codigo(codigo: str, *, client) -> dict | None:
    """Retry compact alphanumeric spelling when a customer inserts separators."""
    original = str(codigo or "").strip()
    compacto = re.sub(r"[^a-z0-9]", "", original.casefold())
    candidatos = _variantes_codigo_lookup(original)
    payload = None
    for candidato in candidatos:
        payload = client.identify_code(candidato)
        if isinstance(payload, dict) and (payload.get("models") or payload.get("batteries")):
            return payload
    return payload if isinstance(payload, dict) else None


def _variantes_codigo_lookup(codigo: str) -> list[str]:
    original = str(codigo or "").strip()
    compacto = re.sub(r"[^a-z0-9]", "", original.casefold())
    candidatos = [original]
    prefixo_numero = re.fullmatch(
        r"([a-z]{1,3})[\s./-]+(\d+)([-./ ]+\d+[a-z0-9]*)?",
        original,
        flags=re.IGNORECASE,
    )
    if prefixo_numero:
        unido = f"{prefixo_numero.group(1)}{prefixo_numero.group(2)}{prefixo_numero.group(3) or ''}"
        if unido.casefold() not in {value.casefold() for value in candidatos}:
            candidatos.append(unido)
    if compacto and compacto.casefold() not in {value.casefold() for value in candidatos}:
        candidatos.append(compacto.upper())
    # Samsung technical model codes often append a regional/SIM suffix to
    # the base alias stored in the catalogue (for example SM-A315G/DS ->
    # SM-A315). Keep the exact code first and use this conservative candidate
    # only as a lookup aid; the caller still asks the customer to confirm the
    # commercial model before quoting anything.
    samsung_base = re.fullmatch(
        r"SM-([A-Z]\d{3})[A-Z](?:/[A-Z0-9]+)?",
        original,
        flags=re.IGNORECASE,
    )
    if samsung_base:
        base = f"SM-{samsung_base.group(1)}"
        if base.casefold() not in {value.casefold() for value in candidatos}:
            candidatos.append(base)
    return candidatos


def _codigo_externo_bateria_corresponde(produto: dict, codigo: str) -> bool:
    compactar = lambda valor: re.sub(
        r"[^a-z0-9]", "", _normalizar_consulta(str(valor or ""))
    )
    metadata = produto.get("metadata") if isinstance(produto.get("metadata"), dict) else {}
    aliases = produto.get("battery_model_code_aliases") or metadata.get("battery_model_code_aliases") or []
    codes = [produto.get("battery_model_code"), *aliases] if isinstance(aliases, list) else [produto.get("battery_model_code")]
    requested = compactar(codigo)
    return bool(requested) and any(compactar(value) == requested for value in codes)


def responder_codigo_catalogo_painel(codigo: str, *, client, payload=None) -> str | None:
    """Resolve exact manufacturer/model or external battery codes."""
    try:
        if payload is None:
            payload = _identificar_payload_codigo(codigo, client=client)
    except (CatalogApiError, ValueError, TypeError):
        return FALLBACK
    if not isinstance(payload, dict):
        return FALLBACK

    baterias = [
        item for item in payload.get("batteries", [])
        if isinstance(item, dict) and _codigo_externo_bateria_corresponde(item, codigo)
    ]
    if baterias:
        disponiveis = [
            item for item in baterias
            if item.get("active") is True
            and product_has_current_quote_data(item)
            and _disponivel_para_cotacao_database(item)
        ]
        if not disponiveis:
            return FALLBACK
        return _resposta_bateria_com_cotacao("", disponiveis)

    battery_compatibility = payload.get("battery_compatibility")
    if isinstance(battery_compatibility, dict):
        return FALLBACK

    modelos = [item for item in payload.get("models", []) if isinstance(item, dict)]
    if not modelos:
        return None
    por_familia = {}
    for modelo in modelos:
        marca = modelo.get("brand")
        nome_modelo = str(modelo.get("model") or "").strip()
        familia = _familia_modelo_canonica(marca, nome_modelo)
        if not familia:
            continue
        chave = (normalizar_texto(marca), familia)
        por_familia.setdefault(chave, []).append(modelo)

    unicos = {}
    for (marca_normalizada, familia), grupo in por_familia.items():
        redes = sorted({
            str(modelo.get("network_generation") or "").strip().upper()
            for modelo in grupo
            if str(modelo.get("network_generation") or "").strip()
        })
        # Exact technical aliases can return the same commercial handset from
        # the device registry and battery index. Let a confirmed network enrich
        # an otherwise duplicate row, while preserving multiple confirmed
        # generations as separate choices.
        redes_a_exibir = redes if len(redes) > 1 else [redes[0] if redes else ""]
        for rede in redes_a_exibir:
            candidatos = [
                modelo for modelo in grupo
                if str(modelo.get("network_generation") or "").strip().upper() == rede
            ]
            if not candidatos and not rede and redes:
                candidatos = [modelo for modelo in grupo if not str(modelo.get("network_generation") or "").strip()]
            if not candidatos:
                continue
            modelo_escolhido = min(
                candidatos,
                key=lambda modelo: (
                    0 if _familia_modelo_canonica(modelo.get("brand"), str(modelo.get("model") or "").strip()) == familia else 1,
                    len(str(modelo.get("model") or "")),
                ),
            )
            nome_modelo = str(modelo_escolhido.get("model") or "").strip()
            label = _formatar_identidade_modelo(
                modelo_escolhido.get("brand"), nome_modelo, rede
            )
            if label:
                unicos[(marca_normalizada, familia, rede)] = label

        # If confirmed 4G/5G generations conflict, retain a distinct choice for
        # an exact alias row whose generation is still unknown.
        if len(redes) > 1 and any(not str(modelo.get("network_generation") or "").strip() for modelo in grupo):
            desconhecidos = [modelo for modelo in grupo if not str(modelo.get("network_generation") or "").strip()]
            modelo_escolhido = min(
                desconhecidos,
                key=lambda modelo: (
                    0 if _familia_modelo_canonica(modelo.get("brand"), str(modelo.get("model") or "").strip()) == familia else 1,
                    len(str(modelo.get("model") or "")),
                ),
            )
            label = _formatar_identidade_modelo(
                modelo_escolhido.get("brand"), str(modelo_escolhido.get("model") or "").strip(), ""
            )
            if label:
                unicos[(marca_normalizada, familia, "")] = label
    if not unicos:
        return None
    if len(unicos) == 1:
        return f"Identifiquei {next(iter(unicos.values()))} pelo código {codigo}. Qual peça você procura, amg?"
    opcoes = ", ".join(unicos[key] for key in sorted(unicos))
    return f"Esse código aparece associado a mais de um modelo: {opcoes}. Qual deles você procura, amg?"


# Product-scoped PDM evidence is required for an explicit battery brand.
def _marcas_explicitas_codigo_bateria(mensagem: str, codigo: str) -> set[str]:
    texto = _normalizar_consulta(mensagem)
    compacto = re.sub(r"[^a-z0-9]", "", _normalizar_consulta(codigo))
    if compacto:
        padrao_codigo = r"(?<![a-z0-9])" + r"[\s.,-]*".join(re.escape(c) for c in compacto) + r"(?![a-z0-9])"
        texto = re.sub(padrao_codigo, " ", texto, flags=re.I)
    matches = []
    for canonica, aliases in _aliases_marca_comerciais().items():
        for alias in set(aliases) | {canonica}:
            alias = _normalizar_consulta(alias)
            if not alias:
                continue
            for match in re.finditer(r"(?<![a-z0-9])"+re.escape(alias)+r"(?![a-z0-9])", texto):
                # Preserve the explicitly generic manufacturer Apple, while
                # retaining iPhone/iPad as distinct declared device families.
                marca = "apple" if alias == "apple" else "tablet" if alias == "tablet" else _marca_canonica(canonica)
                matches.append((match.start(),match.end(),marca))
    selected = []
    for start,end,marca in sorted(matches,key=lambda x:(-(x[1]-x[0]),x[0],x[2])):
        if not any(start < other_end and other_start < end for other_start,other_end,_ in selected):
            selected.append((start,end,marca))
    marcas = {marca for _,_,marca in selected}
    if marcas & {"iphone", "ipad"}:
        marcas.discard("apple")
    if "tablet samsung" in marcas:
        marcas.discard("samsung")
    if "ipad" in marcas:
        marcas.discard("tablet")
    return marcas


def _marca_estruturada_bateria_corresponde(nome: str, solicitada: str) -> bool:
    # These are explicit existing manufacturer/family relationships, not
    # compatibility inferred from model or product titles.
    comprovada = "apple" if _normalizar_consulta(nome) == "apple" else _marca_canonica(nome)
    if solicitada == "apple":
        return comprovada in {"apple", "iphone", "ipad"}
    if solicitada == "samsung":
        return comprovada in {"samsung", "tablet samsung"}
    if solicitada == "tablet":
        return False  # No manufacturer/model was explicitly supplied.
    return comprovada == solicitada


def _bateria_tem_marca_pdm_comprovada(produto: dict, marca: str) -> bool:
    """Never use manufacturer_name/title/code-map as product compatibility."""
    from uuid import UUID
    try:
        UUID(str(produto.get("id") or ""))
    except (ValueError, TypeError, AttributeError):
        return False
    evidencia = produto.get("product_compatibility")
    if not isinstance(evidencia, dict) or evidencia.get("source") != "public.product_device_models" or evidencia.get("scope") != "direct_pdm_links" or evidencia.get("complete") is not True or evidencia.get("complete_scope") != "all_direct_pdm_links_for_product_uuid":
        return False
    proveniencia = evidencia.get("provenance")
    expected = {"public.product_device_models", "public.device_models", "public.brands", "public.device_model_aliases"}
    if not isinstance(proveniencia, list) or any(not isinstance(x, str) for x in proveniencia) or set(proveniencia) != expected:
        return False
    modelos = evidencia.get("models")
    if not isinstance(modelos, list) or not modelos:
        return False  # No authoritative primary device-brand fallback exists.
    for modelo in modelos:
        if not isinstance(modelo, dict):
            continue
        try:
            UUID(str(modelo.get("device_model_id") or ""))
        except (ValueError, TypeError, AttributeError):
            continue
        try:
            UUID(str(modelo.get("brand_id") or ""))
        except (ValueError, TypeError, AttributeError):
            continue  # A known link with an unknown brand cannot prove a match.
        nome = modelo.get("brand_name")
        if isinstance(nome, str) and nome.strip() and _marca_estruturada_bateria_corresponde(nome, marca):
            return True
    return False


def _perguntar_modelo_bateria_marca(marcas: set[str]) -> str:
    if len(marcas) == 1:
        marca = next(iter(marcas))
        if marca == "tablet":
            return "Qual é a marca e o modelo do tablet para consultar a bateria?"
        rotulo = "MOTO" if marca == "motorola" else marca.upper()
        return f"Qual é o modelo do aparelho da marca {rotulo} para consultar a bateria?"
    return "Qual é a marca e o modelo do aparelho para consultar a bateria?"



def responder_codigo_bateria_catalogo_painel(
    codigo: str, *, client, mensagem: str = "",
) -> str | None:
    """Resolve a battery code using part evidence, never a supplier as a brand."""
    try:
        payload = _identificar_payload_codigo(codigo, client=client)
    except (CatalogApiError, ValueError, TypeError):
        return FALLBACK
    if not isinstance(payload, dict):
        return None
    baterias = [
        item for item in payload.get("batteries", [])
        if isinstance(item, dict) and _codigo_externo_bateria_corresponde(item, codigo)
    ]
    if not baterias:
        return None

    filtro = re.sub(r"\bmarca\s+(?:da\s+peca\s+)?[a-z0-9-]+\b", " ", _texto_bateria(mensagem))
    marcas_solicitadas = _marcas_explicitas_codigo_bateria(filtro, codigo)
    if marcas_solicitadas:
        if len(marcas_solicitadas) != 1:
            return _perguntar_modelo_bateria_marca(marcas_solicitadas)
        marca = next(iter(marcas_solicitadas))
        baterias = [item for item in baterias if _bateria_tem_marca_pdm_comprovada(item, marca)]
        if not baterias:
            return _perguntar_modelo_bateria_marca(marcas_solicitadas)

    filtro = re.sub(r"\b(?:(?:com|sem)\s+flex|(?:nao\s+)?genuina)\b", " ", filtro)
    rotulos_solicitados, residual_solicitado = _qualidades_explicitas_da_consulta(
        filtro, codigo
    )

    filtradas = [
        item for item in baterias
        if _produto_tem_qualificadores_bateria(
            item, rotulos_solicitados, residual_solicitado
        ) and _bateria_segura(item, mensagem)
    ]
    if not filtradas:
        return FALLBACK
    payload_filtrado = dict(payload)
    payload_filtrado["batteries"] = filtradas
    return responder_codigo_catalogo_painel(
        codigo, client=client, payload=payload_filtrado
    )


def _codigos_tecnicos_na_mensagem(mensagem: str) -> list[str]:
    """Extrai tokens alfanuméricos de formato de código, sem adivinhar aliases."""
    texto = str(mensagem or "")
    tokens = re.findall(
        r"(?<![a-z0-9])[a-z0-9]+(?:[-.,][a-z0-9]+)*(?![a-z0-9])",
        texto,
        flags=re.IGNORECASE,
    )
    # Também reconhece grafias separadas como "SM A515F" e "XT 2027".
    compostos = []
    for anterior, atual in zip(tokens, tokens[1:]):
        if (
            anterior.isalpha()
            and len(anterior) <= 3
            and re.search(r"\d", atual)
        ):
            compostos.append(f"{anterior}-{atual}")
    candidatos = []
    for token in tokens + compostos:
        compacto = re.sub(r"[^a-z0-9]", "", token.casefold())
        if len(compacto) < 4 or not re.search(r"[a-z]", compacto) or not re.search(r"\d", compacto):
            continue
        if token not in candidatos:
            candidatos.append(token)
    return candidatos


def responder_consulta_codigo_bateria_painel(mensagem: str, *, client) -> str | None:
    """Find an exact external battery code inside a categorized customer message."""
    for codigo in _codigos_tecnicos_na_mensagem(mensagem):
        resposta = responder_codigo_bateria_catalogo_painel(
            codigo, client=client, mensagem=mensagem
        )
        if resposta is not None:
            return resposta
    return None


def _modelos_tecnicos_do_codigo(payload: dict, codigo: str) -> list[dict]:
    """Keep only exact model-code aliases, excluding product and battery codes."""
    if any(
        isinstance(item, dict) and _codigo_externo_bateria_corresponde(item, codigo)
        for item in payload.get("batteries", [])
    ):
        return []
    codigo_normalizado = _normalizar_consulta(codigo)
    codigo_compacto = re.sub(r"[^a-z0-9]", "", codigo_normalizado)
    unicos = {}
    for modelo in payload.get("models", []):
        if not isinstance(modelo, dict):
            continue
        aliases = modelo.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        if not any(_normalizar_consulta(alias) == codigo_normalizado for alias in aliases):
            continue
        nome = str(modelo.get("model") or "").strip()
        # Commercial shorthand such as A51/G22/S23 is not a technical-code
        # confirmation. The code must be distinct from the commercial name.
        nome_compacto = re.sub(r"[^a-z0-9]", "", _normalizar_consulta(nome))
        if not nome or codigo_compacto in nome_compacto:
            continue
        marca = str(modelo.get("brand") or modelo.get("brand_name") or "").strip()
        familia = _familia_modelo_canonica(marca, nome)
        rede = str(modelo.get("network_generation") or "").strip().upper()
        identidade = (normalizar_texto(marca), normalizar_texto(familia))
        anterior = unicos.get(identidade)
        if anterior is None or (not anterior.get("network_generation") and rede):
            label = _formatar_identidade_modelo(marca, familia, rede)
            unicos[identidade] = {
                "brand": marca,
                "model": familia,
                "network_generation": rede,
                "label": label,
            }
    return [unicos[key] for key in sorted(unicos)]


def _classificar_confirmacao_modelo(mensagem: str) -> tuple[str | None, str]:
    texto = _normalizar_consulta(mensagem).strip(" .,!?;:")
    afirmacoes = ("sim", "isso mesmo", "isso", "correto", "certinho", "exato", "exatamente", "confirmo", "pode ser", "é esse", "e esse")
    negacoes = ("não é esse", "nao e esse", "não", "nao", "n", "errado", "é outro", "e outro")
    for opcoes, decisao in ((afirmacoes, "sim"), (negacoes, "nao")):
        for opcao in sorted(opcoes, key=len, reverse=True):
            if texto == opcao:
                return decisao, ""
            if texto.startswith(opcao + " "):
                return decisao, texto[len(opcao):].strip(" .,!?;:")
    return None, ""


def _resultado_confirmacao_modelo(mensagem: str, resposta: str, *, acao: str, modelo: dict | None = None) -> dict:
    produto = {
        "tipo": None,
        "marca": (modelo or {}).get("brand"),
        "modelo": (modelo or {}).get("model"),
        "marcas_catalogo": [],
        "confirmar_marca": False,
    }
    return {
        "acao": acao,
        "resposta": resposta,
        "resultados": [],
        "interpretacao": {
            "mensagem_original": mensagem,
            "categoria": "modelo_aparelho",
            "intencao": "confirmar_modelo_por_codigo",
            "produto": produto,
        },
        "catalogo_final_v4": True,
        "dialogo_humano": {},
    }


def processar_confirmacao_codigo_modelo(
    mensagem: str,
    *,
    chat_id: str | None,
    contexto: dict,
    client=None,
    indice=None,
) -> dict | None:
    """Ask for model confirmation by technical alias, then continue exact lookup.

    The pending state stores the code and the original product query in the
    existing Redis conversation context. Battery/model-part codes are excluded
    from this confirmation path and remain handled by their own code resolver.
    """
    if not chat_id or not isinstance(contexto, dict):
        return None

    def persistir():
        from modules.contexto import salvar_contexto
        salvar_contexto(chat_id, contexto)

    pendente = contexto.get("codigo_modelo_pendente")
    if isinstance(pendente, dict):
        decisao, complemento = _classificar_confirmacao_modelo(mensagem)
        modelos_pendentes = pendente.get("models") or []
        selecionado = None
        if decisao == "sim" and len(modelos_pendentes) == 1:
            selecionado = modelos_pendentes[0]
        elif decisao is None and len(modelos_pendentes) > 1:
            consulta = _normalizar_consulta(mensagem)
            selecionado = next((
                item for item in modelos_pendentes
                if _contem_frase(consulta, item.get("label") or "")
                or _contem_frase(consulta, item.get("model") or "")
            ), None)

        if selecionado:
            contexto.pop("codigo_modelo_pendente", None)
            contexto["aguardando"] = None
            persistir()
            codigo = str(pendente.get("code") or "").strip()
            consulta_original = str(pendente.get("query") or "").strip()
            if pendente.get("has_category") and codigo:
                compact_code = re.sub(r"[^a-z0-9]", "", codigo.casefold())
                code_pattern = r"(?<![a-z0-9])" + r"[\s./-]*".join(
                    re.escape(char) for char in compact_code
                ) + r"(?![a-z0-9])"
                commercial_model = str(selecionado.get("label") or "").split(" (")[0]
                if commercial_model:
                    consulta_original = re.sub(
                        code_pattern,
                        lambda _match: commercial_model,
                        consulta_original,
                        flags=re.IGNORECASE,
                    )
            if not pendente.get("has_category") and complemento:
                try:
                    current_client = client or criar_cliente_catalogo_database()
                    current_index = indice if isinstance(indice, list) else current_client.list_categories()
                    if tem_categoria_painel(complemento, indice=current_index, include_legacy=True):
                        codigos_complemento = _codigos_tecnicos_na_mensagem(complemento)
                        if codigos_complemento and all(
                            _normalizar_consulta(item) != _normalizar_consulta(codigo)
                            for item in codigos_complemento
                        ):
                            consulta_original = complemento
                        else:
                            consulta_original = f"{complemento} {codigo}".strip()
                except (CatalogApiError, ValueError, TypeError):
                    pass
            if pendente.get("has_category") or (
                consulta_original != str(pendente.get("query") or "").strip()
            ):
                try:
                    current_client = client or criar_cliente_catalogo_database()
                    current_index = indice if isinstance(indice, list) else current_client.list_categories()
                    if current_client.effective_source() != "database":
                        return _resultado_confirmacao_modelo(
                            mensagem,
                            FALLBACK,
                            acao="aguardar_confirmacao_catalogo",
                            modelo=selecionado,
                        )
                    with usar_cliente_catalogo(current_client, "database"):
                        cotacao = responder_consulta_categoria_painel(
                            consulta_original,
                            indice=current_index,
                            include_legacy=True,
                        )
                except (CatalogApiError, ValueError, TypeError):
                    cotacao = FALLBACK
                if cotacao and cotacao != FALLBACK:
                    resposta = f"Perfeito, confirmado: {selecionado['label']}, amg.\n\n{cotacao}"
                elif cotacao == FALLBACK:
                    resposta = FALLBACK
                else:
                    resposta = f"Perfeito, confirmado: {selecionado['label']}, amg. Qual peça você procura?"
            else:
                resposta = f"Perfeito, confirmado: {selecionado['label']}, amg. Qual peça você procura?"
            return _resultado_confirmacao_modelo(
                mensagem,
                resposta,
                acao="continuar_consulta_modelo_confirmado",
                modelo=selecionado,
            )

        if decisao == "nao":
            contexto.pop("codigo_modelo_pendente", None)
            contexto["aguardando"] = None
            persistir()
            if complemento:
                return processar_confirmacao_codigo_modelo(
                    complemento,
                    chat_id=chat_id,
                    contexto=contexto,
                    client=client,
                    indice=indice,
                )
            return _resultado_confirmacao_modelo(
                mensagem,
                "Entendi, amg. Qual é o modelo correto ou o código da etiqueta?",
                acao="pedir_modelo_correto",
            )

        # Preserve the pending confirmation through a greeting; a new explicit
        # product/code query clears it and is processed normally below.
        normalized_message = _normalizar_consulta(mensagem)
        if normalized_message in {"bom dia", "boa tarde", "boa noite", "oi", "ola", "obrigado", "obrigada", "valeu"}:
            return None
        pending_labels = " ".join(str(item.get("label") or "") for item in modelos_pendentes)
        if (
            re.search(r"\b(?:tela|telas|frontal|display|bateria|bat)\b", normalized_message)
            and not _contem_frase(normalized_message, pending_labels)
        ) or _codigos_tecnicos_na_mensagem(mensagem):
            contexto.pop("codigo_modelo_pendente", None)
            contexto["aguardando"] = None
            persistir()
        else:
            labels = ", ".join(str(item.get("label") or "") for item in modelos_pendentes)
            if len(modelos_pendentes) > 1:
                resposta = f"Esse código pode corresponder a {labels}. Qual modelo é o seu, amg?"
            else:
                label = (modelos_pendentes[0].get("label") or "esse modelo") if modelos_pendentes else "esse modelo"
                resposta = f"Só para confirmar, amg: o código {pendente.get('code')} corresponde a {label}. É esse mesmo?"
            return _resultado_confirmacao_modelo(
                mensagem,
                resposta,
                acao="confirmar_modelo_por_codigo",
                modelo=modelos_pendentes[0] if len(modelos_pendentes) == 1 else None,
            )

    # Without a pending turn, only exact aliases distinct from the commercial
    # name can open a confirmation. Short commercial models (A51/G22/S23) pass.
    if not _codigos_tecnicos_na_mensagem(mensagem):
        return None
    try:
        current_client = client or criar_cliente_catalogo_database()
        if current_client.effective_source() != "database":
            return None
        current_index = indice if isinstance(indice, list) else current_client.list_categories()
        modelos_por_codigo = []
        codigo_escolhido = None
        for codigo in _codigos_tecnicos_na_mensagem(mensagem):
            for candidato in _variantes_codigo_lookup(codigo):
                payload = current_client.identify_code(candidato)
                modelos = _modelos_tecnicos_do_codigo(payload, candidato)
                if modelos:
                    modelos_por_codigo = modelos
                    # Present and persist the exact code the customer typed,
                    # not a normalized fallback candidate such as SM-A315.
                    codigo_escolhido = codigo
                    break
            if modelos_por_codigo:
                break
        if not modelos_por_codigo:
            return None
    except (CatalogApiError, ValueError, TypeError):
        return None

    has_category = tem_categoria_painel(mensagem, indice=current_index, include_legacy=True)
    pendente = {
        "code": codigo_escolhido,
        "query": str(mensagem or "").strip()[:500],
        "has_category": bool(has_category),
        "models": modelos_por_codigo,
    }
    contexto["codigo_modelo_pendente"] = pendente
    contexto["aguardando"] = "confirmar_modelo_codigo"
    persistir()

    if len(modelos_por_codigo) == 1:
        selecionado = modelos_por_codigo[0]
        resposta = (
            f"Só para confirmar, amg: o código {codigo_escolhido} corresponde a "
            f"{selecionado['label']}. É esse mesmo?"
        )
        modelo_resultado = selecionado
    else:
        labels = ", ".join(item["label"] for item in modelos_por_codigo)
        resposta = f"O código {codigo_escolhido} pode corresponder a {labels}. Qual modelo é o seu, amg?"
        modelo_resultado = None
    return _resultado_confirmacao_modelo(
        mensagem,
        resposta,
        acao="confirmar_modelo_por_codigo",
        modelo=modelo_resultado,
    )


def _termo_para_busca(termos: set[str]) -> str:
    if not termos:
        return ""
    aliases_marca = {token for aliases in _aliases_marca_comerciais().values()
                     for alias in aliases for token in alias.split()}
    candidatos = [termo for termo in termos if termo not in aliases_marca]
    if not candidatos:
        return ""
    com_digito = [termo for termo in candidatos if any(char.isdigit() for char in termo)]
    escolhido = sorted(com_digito or candidatos,
                       key=lambda termo: (len(termo), termo), reverse=True)[0]
    # Preserve exact database identities (G04S != G04). Only literal sources
    # need a broad prefix for spellings such as A52 S and A52S.
    if not _fonte_database_ativa():
        escolhido = re.sub(r"(?<=\d)[a-z]$", "", escolhido)
    # Canonical A125/A127 must also retrieve the catalog spelling "A12 127".
    return escolhido[1:] if escolhido in {"a125", "a127"} else escolhido


def _termo_busca_identidade_curta(mensagem: str, termos: set[str]) -> str:
    tokens = re.findall(r"red\s+mi|[^\W_]+(?:[./-][^\W_]+)*", str(mensagem or ""), re.I)
    identidade = []
    for token in tokens:
        comparaveis = _comparacao_modelo_comercial(token).split()
        if any(value in termos or value in _MODEL_DISAMBIGUATORS
               for value in comparaveis):
            identidade.append(token)
    return " ".join(identidade)


def _pergunta_codigo_modelo_bateria(mensagem: str) -> bool:
    texto = _normalizar_consulta(mensagem)
    return bool(
        re.search(r"\b(?:qual|quais|codigo|modelo|referencia)\b", texto)
        and re.search(r"\b(?:bateria|bat)\b", texto)
        and re.search(r"\b(?:codigo|modelo|referencia)\b", texto)
    )



def _responder_codigo_modelo_bateria(
    produtos: list[dict],
    mensagem: str = "",
) -> str:
    return _resposta_bateria_com_cotacao("", produtos, mensagem)


def _responder_consulta_categoria_painel_item(
    mensagem: str,
    *,
    indice=_UNSET,
    buscar_produtos=_UNSET,
    include_legacy: bool = False,
):
    """Resolve uma consulta individual pela fonte efetiva selecionada."""
    texto_bruto = str(mensagem or "")
    texto_normalizado = _normalizar_consulta(texto_bruto)
    if _CARGA_AMBIGUA.search(texto_normalizado):
        return FALLBACK
    if (
        re.search(r"\bconector(?:es)?\b", texto_normalizado)
        and not re.search(
            r"\b(?:dock|soltos?|avulsos?|plaquinhas?|sub\s*placas?)\b",
            texto_normalizado,
        )
    ):
        return (
            "Amg, você procura um Dock de carga (plaquinha) "
            "ou um conector de carga avulso?"
        )
    texto = _separar_peca_modelo(texto_bruto)
    if not texto.strip() or "\n" in texto or "\r" in texto:
        return None
    if indice is _UNSET:
        indice = carregar_indice()
    if not isinstance(indice, list):
        return None
    if any(not item["enabled"] for item in _roteamento_ocorrencias(texto, indice)):
        return FALLBACK
    correspondencias = _categorias_correspondentes(
        texto, indice, include_legacy=include_legacy
    )
    if (not correspondencias and include_legacy and _fonte_database_ativa()
            and re.match(r"^vidro\s+", _normalizar_consulta(texto))
            and not re.search(r"\b(?:camera|traseir[oa]|lente|pelicula|protetor)\b", _normalizar_consulta(texto))):
        correspondencias = [(cat, "vidro") for cat in indice
                            if _normalizar_consulta(cat.get("name")) in _TELAS
                            and _roteamento_habilitada(cat)]
    if _OUTRA_PECA.search(texto_normalizado) and (not correspondencias or any(
            _normalizar_consulta(cat.get("name")) in _TELAS for cat, _ in correspondencias)):
        return FALLBACK
    # Sem categoria própria reconhecida, protetor não pode herdar a frontal.
    if (correspondencias and re.search(r"\bprotetor(?:es)?\b", _normalizar_consulta(texto))
            and all(_normalizar_consulta(categoria.get("name")) in
                    {"telas/frontais", "telas frontais", "tela", "telas", "frontal", "frontais"}
                    for categoria, _ in correspondencias)):
        return FALLBACK
    if not correspondencias:
        if re.search(r"\b(?:protetor(?:es)?|fpc)\b", _normalizar_consulta(texto)):
            return FALLBACK
        if _fonte_database_ativa() and include_legacy:
            from modules import atual_pre_fluxo

            inferir = getattr(atual_pre_fluxo, "_consulta_sem_categoria_pede_tela", None)
            if callable(inferir) and inferir(texto):
                return _responder_consulta_categoria_painel_item(
                    "tela " + texto, indice=indice, buscar_produtos=buscar_produtos,
                    include_legacy=True,
                )
        return None
    # Keep disabled categories in the index so matching product requests are
    # consumed safely, but never quote products while the category is off.
    categorias = [
        (categoria, alias)
        for categoria, alias in correspondencias
        if categoria.get("bot_enabled", True) is not False
        and (not _fonte_database_ativa() or categoria.get("active") is True)
    ]
    if not categorias:
        return FALLBACK
    if len({alias for _, alias in categorias}) > 1:
        return FALLBACK

    forma = ""
    if all(_normalizar_consulta(c.get("name")) in _TELAS for c, _ in categorias):
        forma = formato_tela(texto_bruto)
        if forma is None:
            return FALLBACK
        if forma:
            texto = sem_formato_tela(texto).strip()

    termos = set()
    apelido_custom = False
    for categoria, alias in categorias:
        if _normalizar_consulta(categoria.get("name")) == _DOCK_CATEGORY_NAME:
            # All agreed Dock/subplate/charging-connector terms are one family
            # marker; none is a manufacturer, model, SKU, or product variant.
            aliases_dock = _DOCK_ALIASES + (("sub",) if alias == "sub" else ())
            termos.update(_termos_sem_aliases(texto, aliases_dock))
            continue
        custom_da_categoria = {
            _normalizar_consulta(valor)
            for valor in _aliases_custom_categoria(categoria)
        }
        alias_eh_custom = _normalizar_consulta(alias) in custom_da_categoria
        if alias_eh_custom:
            apelido_custom = True
        # A product alias identifies both the family and the specific item;
        # retain its tokens so they narrow the product result instead of being
        # discarded as though they were only a category label.
        if alias in _aliases_produto_categoria(categoria) or alias_eh_custom:
            termos.update(_termos_da_consulta(texto, ""))
        else:
            termos.update(_termos_da_consulta(texto, alias))
    if buscar_produtos is _UNSET:
        buscar_produtos = carregar_produtos_categoria

    tokens_genericos = set()
    if apelido_custom:
        for categoria, _ in categorias:
            valores = [categoria.get("name") or ""]
            aliases_cat = categoria.get("aliases") or []
            if isinstance(aliases_cat, str):
                aliases_cat = [aliases_cat]
            valores.extend(str(v) for v in aliases_cat if v)
            for valor in valores:
                tokens_genericos.update(_comparacao_modelo_comercial(valor).split())

    # Em peças com vínculo de aparelho, quem autoriza identidade é o vínculo
    # exato abaixo, não a presença da frase coloquial na descrição do SKU.
    # Qualidade/cor/aro explícitos continuam filtros obrigatórios do produto.
    termos_filtro = termos
    if any(_categoria_exige_modelo(categoria) for categoria, _ in categorias):
        termos_filtro = set(_comparacao_modelo_comercial(texto).split()) - set(
            _comparacao_modelo_comercial(remover_atributos_modelo(texto)).split()
        )
        if apelido_custom:
            termos_filtro = termos_filtro | (termos - tokens_genericos)
    # Vidro avulso não equivale ao conjunto frontal; atributo "com vidro"
    # não muda o tipo solicitado. A seleção continua exigindo o modelo exato.
    pedir_vidro_avulso = _vidro_avulso(texto)
    candidatos = []
    termos_busca = termos
    if any(_categoria_exige_modelo(categoria) for categoria, _ in categorias):
        # Qualidade/cor/aro continuam nos filtros do SKU, mas a pré-busca
        # literal precisa de identidade: "SE com aro" não busca "comaro".
        identidade = set(_comparacao_modelo_comercial(
            remover_atributos_modelo(texto)
        ).split())
        termos_busca = termos & identidade
        if apelido_custom:
            termos_busca = termos_busca - tokens_genericos
        # iPhone 5G/6G/7G/8G: o G e parte do modelo comercial, nao atributo.
        mg = re.search(r"(?i)\biphone\s+(\d{1,2})\s*g\b", str(texto or ""))
        if mg:
            termos_busca.add(mg.group(1).lower() + "g")
    termo_busca = _termo_para_busca(termos_busca)
    if (_fonte_database_ativa() and not termo_busca
            and any(_categoria_exige_modelo(categoria) for categoria, _ in categorias)):
        return "Pode informar o fabricante e o modelo exato do aparelho, amg?"
    if len(termo_busca) == 1 and any(
        _categoria_exige_modelo(categoria) for categoria, _ in categorias
    ):
        busca_identidade = _termo_busca_identidade_curta(texto, termos_busca)
        if len(busca_identidade.split()) > 1:
            termo_busca = busca_identidade
    for categoria, _ in categorias:
        category_id = str(categoria.get("id") or categoria.get("canonical_key"))
        pagina = buscar_produtos(category_id, termo_busca)
        if not isinstance(pagina, dict):
            return FALLBACK
        itens = pagina.get("items") or []
        if int(pagina.get("total") or 0) > len(itens):
            return "Encontrei várias opções, amg. Pode informar o modelo ou mais uma característica?"
        candidatos.extend(
            produto for produto in itens
            if isinstance(produto, dict)
            and (
                produto.get("active") is True
                if _fonte_database_ativa()
                else produto.get("active", True) is not False
            )
            and _produto_pertence_a_categoria(produto, [(categoria, "")])
            and (
                not _fonte_database_ativa()
                or _normalizar_consulta(categoria.get("name")) not in _TELAS
                or _produto_vidro(produto) == pedir_vidro_avulso
            )
            and (not forma or formato_tela(produto.get("name"), produto.get("description")) == forma)
            and (not termos_filtro or termos_filtro.issubset(_tokens_produto(produto)))
        )
    candidatos = list({str(item.get("id") or item.get("sku") or id(item)): item
                       for item in candidatos}.values())
    if not candidatos:
        return FALLBACK

    # Phone parts are model-specific, including categories migrated from the
    # old screen/battery lookup. A category synonym alone or an unlinked model
    # may never inherit a product's price/availability.
    relacao_com_varios_modelos = False
    if any(_categoria_exige_modelo(categoria) for categoria, _ in categorias):
        vinculados = [item for item in candidatos if _produto_tem_modelo_vinculado(item)]
        if not vinculados:
            return FALLBACK
        candidatos = [item for item in vinculados
                      if _modelo_vinculado_aparece_na_consulta(item, texto)]
        if not candidatos:
            # Um S20 Plus curvo não confirma o formato do S20 informado.
            if forma and any(re.search(r"\d", termo) for termo in termos):
                return FALLBACK
            if termos and not any(termos.issubset(_tokens_produto(item)) for item in vinculados):
                return FALLBACK
            return "Pode informar o fabricante e o modelo exato do aparelho, amg?"
        # The panel identifies one physical SKU with its own commercial fields;
        # several compatible phones do not turn it into several priced SKUs.
        # Preserve the legacy Sheets restriction outside the panel database route.
        relacao_com_varios_modelos = not _fonte_database_ativa() and any(
            len(_modelos_unicos_vinculados(item)) != 1 for item in candidatos
        )
    # The database compatible-model relation is authoritative for database
    # products. A screen label may append finish/quality or other compatible
    # models, and must not override an exact match against that relation.
    marcas = sorted({marca for produto in candidatos for marca in _marcas_aparelho(produto)})
    texto_norm = _normalizar_consulta(texto)
    if len(marcas) > 1 and not any(_contem_frase(texto_norm, marca) for marca in marcas):
        opcoes = f"{marcas[0]} ou {marcas[1]}" if len(marcas) == 2 else ", ".join(marcas[:-1]) + f" ou {marcas[-1]}"
        return f"Esse modelo aparece em mais de um fabricante: {opcoes}. Qual você procura, amg?"
    # Estoque não identifica o aparelho do cliente: resolva fabricante/modelo
    # com todos os vínculos elegíveis antes de escolher SKUs cotáveis.
    if _fonte_database_ativa():
        candidatos_com_dados = [
            item for item in candidatos if product_has_current_quote_data(item)
        ]
        candidatos_disponiveis = [
            item for item in candidatos_com_dados
            if _disponivel_para_cotacao_database(item)
        ]
        if not candidatos_disponiveis:
            return FALLBACK
        candidatos = candidatos_disponiveis
    if relacao_com_varios_modelos:
        return FALLBACK
    if not termos and len(candidatos) > 1:
        return "Qual item ou modelo você procura, amg?"

    if (_fonte_database_ativa()
            and any("bateria" in _normalizar_consulta(categoria.get("path") or categoria.get("name"))
                    for categoria, _ in categorias)):
        # Any battery lookup by handset should surface the printed battery
        # model code when the catalog has one, not only explicit "qual código"
        # questions. The same path also formats compatibility and availability.
        return _responder_codigo_modelo_bateria(candidatos, mensagem=texto)

    candidatos.sort(key=lambda item: (normalizar_texto(item.get("name") or item.get("description") or ""),
                                      str(item.get("id") or "")))
    modelo_confirmado_no_banco = _fonte_database_ativa() and any(
        _categoria_exige_modelo(categoria) for categoria, _ in categorias
    )
    # Muitas variantes do mesmo modelo confirmado não tornam o modelo desconhecido.
    # A página completa, disponibilidade e vínculo de modelo já foram verificados.
    if len(candidatos) > 5 and not modelo_confirmado_no_banco:
        return "Encontrei várias opções, amg. Pode informar o modelo ou mais uma característica?"
    resposta = _formatar_resposta(candidatos, mensagem=texto)
    if _fonte_database_ativa() and all(
        _normalizar_consulta(categoria.get("name")) == _DOCK_CATEGORY_NAME
        for categoria, _ in categorias
    ):
        return aplicar_abertura_dock(resposta)
    return resposta


_MAX_ITENS_LISTA_PAINEL = 8


def _frase_pattern(alias: str):
    partes = [_normalizar_consulta(parte) for parte in str(alias).split()]
    partes = [parte for parte in partes if parte]
    if not partes:
        return None
    corpo = r"\s+".join(re.escape(parte) for parte in partes)
    return re.compile(rf"(?<![a-z0-9]){corpo}(?![a-z0-9])")


def _marcadores_de_categoria(mensagem: str, indice: list[dict], *, include_blocked=False) -> list[dict]:
    return [{**{key: item[key] for key in ("start", "end", "kind", "family", "label", "alias")},
             "kind": item["kind"] if item["enabled"] else "blocked"}
            for item in _roteamento_ocorrencias(mensagem, indice)
            if item["enabled"] or include_blocked]


@normalizacao_por_consulta()
def dividir_consultas_por_categoria(
    mensagem: str,
    *,
    indice=_UNSET,
):
    """Split a mixed customer message only at explicit category mentions.

    Every returned segment has an independently recognized legacy (Sheets)
    or panel category. Unknown text is never partially quoted. Synonym chains
    in the same family remain one item unless the preceding segment already
    contains a distinct identifier/model.
    """
    texto_original = preparar_consulta_pecas(str(mensagem or ""))
    # Most inbound messages contain only one request. Avoid running the full
    # taxonomy matcher unless there is an explicit list/conjunction boundary.
    if not re.search(r"\r?\n|[,;]|\b(?:e|ou|tambem)\b", texto_original, re.IGNORECASE):
        return None
    texto_bruto = re.sub(
        r"(?m)^[ \t]*(?:[-*•][ \t]*|\d+[.)-][ \t]*)", "", texto_original
    )
    texto = _normalizar_consulta(texto_bruto)
    if not texto:
        return None
    if indice is _UNSET:
        indice = carregar_indice()
    if not isinstance(indice, list):
        return None
    dock = _categoria_dock(indice)
    dock_id = str((dock or {}).get("id") or (dock or {}).get("canonical_key") or "")
    marcadores = _marcadores_de_categoria(texto, indice, include_blocked=True)
    if len(marcadores) < 2 or len(marcadores) > _MAX_ITENS_LISTA_PAINEL:
        return None

    filtrados = []
    for marcador in marcadores:
        if filtrados and marcador["family"] == filtrados[-1]["family"]:
            entre = texto[filtrados[-1]["start"]:marcador["start"]]
            if (marcador["alias"] in _QUALIDADES_LEGADAS
                    and not re.search(r"\r?\n|[,;]|\b(?:e|ou|tambem)\b", entre)):
                # "tela A51 oled" é um item com qualidade, não duas telas.
                continue
            aliases = (_DOCK_ALIASES if marcador["family"] == dock_id else _LEGACY_QUERY_ALIASES.get(
                marcador["family"].removeprefix("legacy:"), ()
            ))
            meaningful = _termos_sem_aliases(entre, tuple(aliases))
            if not meaningful:
                # "dock e subplaca A01" names one item using two synonyms.
                continue
        filtrados.append(marcador)

    if len(filtrados) < 2:
        return None
    starts = []
    for index, marker in enumerate(filtrados):
        if index == 0:
            prefixo = texto[:marker["start"]]
            # Drop greetings and request framing before the first category;
            # retain a maker/model written before the part type.
            has_identifier = bool(re.search(r"\d", prefixo)) or any(
                _contem_frase(prefixo, alias)
                for aliases in ALIASES_MARCA.values() for alias in aliases
            )
            starts.append(0 if has_identifier else marker["start"])
            continue
        anterior = filtrados[index - 1]
        entre = texto[anterior["end"]:marker["start"]]
        separadores = list(re.finditer(
            r"\r?\n|[,;]|\b(?:e|ou|tambem)\b", entre
        ))
        # Keep a maker/model written before the next part marker, e.g.
        # "A01 dock e A02 dock". If there is no explicit list boundary,
        # start at the category marker so identifiers cannot leak across items.
        inicio = (anterior["end"] + separadores[-1].end()
                  if separadores else marker["start"])
        starts.append(inicio)

    items = []
    for index, marker in enumerate(filtrados):
        start = starts[index]
        end = starts[index + 1] if index + 1 < len(starts) else len(texto)
        trecho = texto[start:end].strip(" \t\r\n,;:.-")
        trecho = re.sub(r"(?:\s+|^)(?:e|ou|tambem|alem disso)$", "", trecho).strip()
        if not trecho:
            return None
        items.append({
            "kind": marker["kind"],
            "family": marker["family"],
            "label": marker["label"],
            "message": trecho,
        })

    if len(items) < 2 or len(items) > _MAX_ITENS_LISTA_PAINEL:
        return None
    unique = []
    seen = set()
    for item in items:
        if item["kind"] == "legacy":
            aliases = _LEGACY_QUERY_ALIASES.get(
                item["family"].removeprefix("legacy:"), ()
            )
        elif item["family"] == str((dock or {}).get("id")
                                   or (dock or {}).get("canonical_key") or ""):
            aliases = _DOCK_ALIASES
        else:
            category = next((candidate for candidate in indice
                             if isinstance(candidate, dict)
                             and str(candidate.get("id") or candidate.get("canonical_key"))
                             == item["family"]), {})
            aliases = tuple(_aliases_categoria(category)
                            + _aliases_produto_categoria(category))
        signature = (item["family"], tuple(sorted(
            _termos_sem_aliases(item["message"], tuple(aliases))
        )))
        if signature in seen:
            continue
        seen.add(signature)
        unique.append(item)
    return unique if len(unique) >= 2 else None


@normalizacao_por_consulta()
def responder_consulta_categoria_painel(
    mensagem: str,
    *,
    indice=_UNSET,
    buscar_produtos=_UNSET,
    include_legacy: bool = False,
):
    """Resolve catalog queries exclusively through the verified database API."""
    route = _ACTIVE_CATALOG_ROUTE.get()
    if route is None and indice is _UNSET and buscar_produtos is _UNSET:
        client, source = _cliente_e_fonte_atuais()
        if source is None:
            return None
        if source == "database":
            with usar_cliente_catalogo(client, "database"):
                indice_atual = carregar_indice()
                if indice_atual is None:
                    return FALLBACK
                return responder_consulta_categoria_painel(
                    mensagem, indice=indice_atual, include_legacy=True
                )
        return None

    texto = preparar_consulta_pecas(unir_formato_tela(str(mensagem or "")))
    partes_explicitas = re.split(r"\s+e\s+(?=(?:tela|frontal|bateria)\b)", texto, flags=re.I)
    if len(partes_explicitas) > 1 and all(
            re.search(r"\b(?:tela|frontal|bateria)\b", parte, re.I)
            and re.search(r"\d|\biphone\s*x[rs]?\b", parte, re.I) for parte in partes_explicitas):
        texto = "\n".join(partes_explicitas)
    if formato_tela(texto) != "":
        # Só separar pedidos com dois modelos e categorias explícitas.
        partes = re.split(r"\s+e\s+(?=(?:tela|frontal|display|m[oó]dulo)\b)", texto, flags=re.I)
        if len(partes) > 1 and all(re.search(r"\d", p) for p in partes):
            texto = "\n".join(partes)
    if "\n" not in texto and "\r" not in texto:
        return _responder_consulta_categoria_painel_item(
            texto, indice=indice, buscar_produtos=buscar_produtos,
            include_legacy=include_legacy,
        )

    linhas = []
    for linha in texto.splitlines():
        item = re.sub(r"^\s*(?:[-*•]\s*|\d+\s*[.)-]\s*)", "", linha).strip()
        if item:
            linhas.append(item)
    if len(linhas) < 2 or len(linhas) > _MAX_ITENS_LISTA_PAINEL:
        return None

    if indice is _UNSET:
        indice = carregar_indice()
    if not isinstance(indice, list):
        return None

    # Fail closed for mixed lists: unknown lines must be handled outside this
    # catalog path; never return partial prices.
    if any(
        not _categorias_correspondentes(linha, indice, include_legacy=include_legacy)
        for linha in linhas
    ):
        return None

    respostas = []
    for linha in linhas:
        resposta = _responder_consulta_categoria_painel_item(
            linha, indice=indice, buscar_produtos=buscar_produtos,
            include_legacy=include_legacy,
        )
        if resposta is None:
            return None
        respostas.append(resposta if _fonte_database_ativa() else f"- {linha}: {resposta}")
    if _fonte_database_ativa():
        return combinar_respostas_catalogo(respostas)
    return "\n".join(respostas)


def preaquecer_normalizacao_catalogo() -> bool:
    """Prepare texto antes do primeiro atendimento; não busque/cachê cotações."""
    try:
        client = criar_cliente_catalogo_database()
        if client.effective_source() != "database":
            return False
        indice = client.list_categories()
        if not isinstance(indice, list):
            return False
        with normalizacao_por_consulta():
            _categorias_correspondentes("", indice, include_legacy=True)
            _marcadores_de_categoria("", indice)
        return True
    except (CatalogApiError, ValueError, TypeError):
        # A consulta normal continua verificando a fonte e falhando fechada.
        return False


# Startup is invoked after every routing helper is defined.


def _roteamento_habilitada(categoria: dict) -> bool:
    # Missing DTO flags are unknown, not permission to change catalog policy.
    return not any(categoria.get(campo) is False for campo in ("active", "visible", "bot_enabled"))

def _roteamento_aliases(categoria: dict, indice: list[dict]) -> list[str]:
    nome = _normalizar_consulta(categoria.get("name"))
    if nome in _CATEGORY_ROOTS or _categoria_atributo_frontal(categoria, indice):
        return []
    # Generic chassis requests use the stocked sibling only when the dedicated
    # leaf is explicitly empty. A stocked or disabled leaf keeps its own route.
    chassis_vazio = any(
        _normalizar_consulta(irma.get("name")) == "chassis"
        and irma.get("parent_id") == categoria.get("parent_id")
        and irma.get("product_count") == 0 and _roteamento_habilitada(irma)
        for irma in indice if isinstance(irma, dict)
    ) if nome == "frames e aros" else False
    if (nome == "chassis" and categoria.get("product_count") == 0
            and _roteamento_habilitada(categoria) and any(
                _normalizar_consulta(irma.get("name")) == "frames e aros"
                and irma.get("parent_id") == categoria.get("parent_id")
                and (irma.get("product_count") or 0) > 0 and _roteamento_habilitada(irma)
                for irma in indice if isinstance(irma, dict))):
        return []
    aliases = _aliases_categoria(categoria)
    if not _categoria_legacy(categoria):
        # Aliases legados de produto incluem modelos e SKUs; nao podem engolir
        # a identidade depois da pista explicita de tela ou bateria.
        aliases += _aliases_produto_categoria(categoria)
    else:
        # Para telas/baterias, apenas apelidos cadastrados pelo operador
        # entram no roteamento; nomes/SKUs de produto continuam fora daqui.
        aliases += _aliases_custom_categoria(categoria)
    if chassis_vazio and (categoria.get("product_count") or 0) > 0:
        aliases += ["chassi", "chassis"]
    # These are part names, not attributes or inferred device compatibility.
    extras = {
        "conector de carga avulso": ("conector avulso", "conectores avulsos"),
        "conectores fpc": ("fpc", "conector fpc"),
        "camera frontal": ("camera da frente", "camera selfie"),
        "camera traseira": ("camera de tras",),
        "lentes e vidros de camera": ("lente camera", "lente de camera", "lente da camera", "vidro de camera", "vidro da camera"),
        "frames e aros": ("frame", "aro", "aro avulso"),
        "tampas traseiras": ("tampa", "tampa traseira", "vidro traseiro"),
        "touch e digitizer": ("touch avulso", "touch", "digitizer"),
        "vidro frontal": ("vidro da tela", "vidro frontal avulso"),
        "flex e conector de bateria": ("flex de bateria", "conector de bateria"),
        "flex e conector de tela": ("conector de tela", "flex de tela"),
        "flex de video/tela": ("flex de video",),
        "flex principal / main": ("flex principal", "flex main"),
        "flex power e volume": ("flex power", "flex de power", "flex de volume"),
        "cabos coaxiais": ("cabo coaxial", "coaxial"),
        "bandejas de sim e cartao": ("gaveta sim", "gaveta de chip", "bandeja sim", "bandeja de chip"),
        "falante auricular": ("falante auricular", "alto falante auricular", "alto-falante auricular", "auto falante auricular", "autofalante auricular", "auto falando auricular"),
        "falante de musica": ("falante musica", "falante de musica", "alto falante musica", "alto-falante musica", "auto falante musica", "autofalante musica", "auto falando musica", "falante campainha"),
        "microfones": ("microfone",),
        "malhas e telas acusticas": ("malha acustica", "tela acustica"),
        "adesivos e vedacao": ("adesivo de vedacao",),
        "espumas e isolantes": ("espuma isolante",),
        "parafusos e suportes": ("parafuso",),
    }
    aliases += list(extras.get(nome, ()))
    if nome == _DOCK_CATEGORY_NAME:
        aliases = [a for a in aliases if "fpc" not in _normalizar_consulta(a)
                   and "avulso" not in _normalizar_consulta(a)]
    if nome in {"telas/frontais", "telas frontais", "telas", "frontais"}:
        aliases = [a for a in aliases if _normalizar_consulta(a) != "touch"]
    if not _categoria_legacy(categoria):
        aliases = [a for a in aliases if _normalizar_consulta(a) not in _RESERVED_LEGACY_ALIASES]
    return sorted(set(aliases), key=lambda a: (-len(a.split()), -len(a), a))

def _roteamento_ocorrencias(mensagem: str, indice: list[dict]) -> list[dict]:
    texto = _normalizar_consulta(mensagem)
    # One bounded immutable text snapshot; no products, stock, prices or flags.
    # Full alias/name/path/parent inputs invalidate it, even if IDs are stable.
    assinatura = tuple(tuple(repr(categoria.get(campo)) for campo in (
        "id", "canonical_key", "name", "path", "parent_id", "aliases",
        "normalization_tags", "product_aliases", "custom_aliases",
        *(("product_count", "active", "visible", "bot_enabled")
          if _normalizar_consulta(categoria.get("name")) in {"chassis", "frames e aros"} else ()),
    )) if isinstance(categoria, dict) else () for categoria in indice)
    with _CACHE_LOCK:
        if _MARKER_PATTERN_CACHE["signature"] != assinatura:
            prepared = []
            for posicao, categoria in enumerate(indice):
                if not isinstance(categoria, dict):
                    continue
                identidade = str(categoria.get("id") or categoria.get("canonical_key") or "")
                if not identidade:
                    continue
                nome = _normalizar_consulta(categoria.get("name"))
                legado = nome in _LEGACY_CATEGORY_NAMES
                familia = ("legacy:battery" if nome in {"bateria", "baterias", "bat"}
                           else "legacy:screen") if legado else identidade
                aliases = _aliases_comparaveis(tuple(_roteamento_aliases(categoria, indice)))
                prepared.append((posicao, nome, legado, familia, aliases))
            _MARKER_PATTERN_CACHE.update(signature=assinatura, patterns=tuple(prepared))
        prepared = _MARKER_PATTERN_CACHE["patterns"]
    encontrados = []
    for posicao, nome, legado, familia, aliases in prepared:
        categoria = indice[posicao]
        for alias, comparavel in aliases:
            # Most full product aliases cannot occur in a short customer query.
            if not comparavel or comparavel not in texto:
                continue
            pattern = _frase_pattern(comparavel)
            if not pattern:
                continue
            for match in pattern.finditer(texto):
                if (nome == "touch e digitizer"
                        and _normalizar_consulta(alias) == "touch"
                        and re.search(r"\b(?:tela|telas|frontal|frontais|display|displays|modulo|modulos)\b",
                                      texto)):
                    continue
                # com/sem aro qualifies FRONTAL; it never requests a bare frame.
                if ((nome == "frames e aros" and _normalizar_consulta(alias) == "aro")
                        or (nome == "flex" and _normalizar_consulta(alias) == "flex")) and re.search(
                    r"(?:\b(?:com|sem|con|c|s)\s*[/ ]\s*)$", texto[:match.start()]
                ):
                    continue
                encontrados.append({"start": match.start(), "end": match.end(),
                    "kind": "legacy" if legado else "panel", "family": familia,
                    "label": str(categoria.get("name") or "Produto"), "alias": alias,
                    "category": categoria, "enabled": _roteamento_habilitada(categoria)})
    # An explicit absent subtype must not fall through to an overlapping alias.
    for match in re.finditer(r"(?<![a-z0-9])(?:conector(?:es)?(?:\s+de\s+(?:carga|tela|bateria))?\s+)?fpc(?:\s+de\s+(?:tela|bateria|carga))?(?![a-z0-9])", texto):
        if not any(item["start"] <= match.start() and item["end"] >= match.end()
                   and "fpc" in _normalizar_consulta(item["category"].get("name")) for item in encontrados):
            encontrados.append({"start":match.start(), "end":match.end(), "kind":"blocked",
                "family":"missing:fpc", "label":"FPC", "alias":match[0], "category":{}, "enabled":False})
    # Explicit protectors without their own available category shadow nested
    # screen aliases; absence is not permission to price a display module.
    for match in re.finditer(r"\bprotetor(?:es)?(?:\s+(?:para|de|da))?(?:\s+(?:telas?|frontais?|frontal|displays?))?\b", texto):
        if not any(item["start"] <= match.start() and item["end"] >= match.end()
                   and not item["family"].startswith("legacy:") for item in encontrados):
            encontrados.append({"start":match.start(), "end":match.end(), "kind":"blocked",
                "family":"missing:protector", "label":"Protetor", "alias":match[0], "category":{}, "enabled":False})
    encontrados.sort(key=lambda item: (-(item["end"]-item["start"]),
        -int(item["category"].get("depth") or 0), item["start"]))
    distintos = []
    for item in encontrados:
        if any(item["start"] < old["end"] and old["start"] < item["end"] for old in distintos):
            continue
        if item["alias"] in _QUALIDADES_LEGADAS and any(
            old["family"] == item["family"] for old in distintos
        ):
            continue
        distintos.append(item)
    return sorted(distintos, key=lambda item:item["start"])


if os.getenv("ATUAL_CATALOG_TEXT_PREWARM", "0") == "1":
    preaquecer_normalizacao_catalogo()

