import re
import time
import unicodedata
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from contextvars import ContextVar

_VIDRO_AVULSO = ContextVar("vidro_avulso", default=False)
_QUERY_LOCAL_INDEX = ContextVar("atual_query_local_index", default=None)
_QUERY_FRESH_READ_REQUIRED = ContextVar("atual_query_fresh_read_required", default=False)

from psycopg2.extras import RealDictCursor

from modules.consulta_produtos import conectar
from modules.contexto import salvar_contexto
from modules.respostas_produtos import formatar_preco
from modules.atual_estilo import PROMOCAO, promocao_atual
from modules.atual_aliases import NOMES_MARCAS
from modules.atual_config import FALLBACK as ATUAL_FALLBACK
from core_bot.modelos import formato_tela, sem_formato_tela, unir_formato_tela, normalizar_aliases_modelo
from core_bot.variantes import detectar_pistas, filtrar_por_pistas
from modules.normalizacao import normalizar_tipo as normalizar_tipo_canonico


# O índice é carregado do banco e a montagem leva dezenas de segundos. O TTL
# precisa ser longo para não reconstruir a cada poucas mensagens; o cache é
# invalidado manualmente quando o bot reinicia ou quando carregar_indice(force=True).
CACHE_SEGUNDOS = 300

# ---------------------------------------------------------------------------
# LISTEN/NOTIFY: o banco notifica o bot sempre que algo muda (canal
# 'atual_catalog_changed'). A invalidação do cache acontece imediatamente,
# sem esperar o TTL. Thread daemon, resiliente a quedas de conexão.
# ---------------------------------------------------------------------------
import os as _os
import threading as _threading


def _iniciar_listener_catalog_changed():
    def _loop():
        while True:
            try:
                import psycopg2
                dsn = _os.getenv("DATABASE_URL") or _os.getenv("DB_URL")
                if not dsn:
                    return
                conn = psycopg2.connect(dsn)
                conn.set_isolation_level(
                    psycopg2.extensions.ISOLATION_LEVEL_AUTOCOMMIT
                )
                import select as _select
                cur = conn.cursor()
                cur.execute("LISTEN atual_catalog_changed;")
                try:
                    # The connection may have missed catalog notifications while
                    # offline; rebuild the row/model/code index after every LISTEN.
                    invalidar_cache()
                except Exception:
                    pass
                while True:
                    readable, _, _ = _select.select([conn], [], [], 30)
                    if not readable:
                        continue
                    conn.poll()
                    while conn.notifies:
                        conn.notifies.pop(0)
                        try:
                            invalidar_cache()
                        except Exception:
                            pass
                try:
                    cur.close()
                except Exception:
                    pass
                try:
                    conn.close()
                except Exception:
                    pass
            except Exception:
                pass
            # Reconnect após falha.
            try:
                _threading.Event().wait(5)
            except Exception:
                pass

    try:
        t = _threading.Thread(target=_loop, name="catalog-listen", daemon=True)
        t.start()
    except Exception:
        pass


_CACHE = {"expira": 0.0, "rows": [], "entries": []}
_CACHE_GENERATION = 0
_CACHE_LOCK = _threading.RLock()
_CACHE_BUILD_LOCK = _threading.Lock()

# Quando a marca não é informada, G22 identifica o Motorola G22 nesta loja.
# Uma marca escrita pelo cliente continua tendo prioridade sobre este padrão.
MARCAS_PADRAO_POR_MODELO = {
    "g22": "motorola",
}

# Identidades que ainda precisam de desambiguação explícita entre marcas.
MARCAS_AMBIGUAS_POR_MODELO = {}

# Toda categoria ativa do catalogo participa da pesquisa do bot. Os aliases
# ficam neste arquivo porque ele e montado no container (o normalizacao.py da
# imagem nao e persistente). O cliente pode digitar Frontal/Tela/Bateria/
# Gaveta/Sub placa + modelo, ou qualquer outra categoria cadastrada.
ALIASES_TIPO = {
    "tela": {
        "tela", "telas", "terla", "trla", "telaa", "telq",
        "display", "displays", "frontal", "frontais", "front",
        "lcd", "modulo", "modulos", "módulo", "mod", "modu",
        "touch", "oled", "telas frontais", "tela com aro",
        "tela sem aro", "touch e digitizer",
    },
    "bateria": {"bateria", "baterias", "bat", "pilha", "pilhas"},
    "gaveta": {
        "gaveta", "gavetas", "gaveta sim", "gavetas sim",
        "gaveta de sim", "gaveta de cartao", "bandeja", "bandejas",
        "bandeja sim", "bandeja de sim", "slot", "slots", "slots sim",
        "porta sim", "porta chip", "gavetas sim e slots",
        "bandejas de sim e cartao",
    },
    "subplaca": {
        "sub placa", "sub placas", "subplaca", "subplacas",
        "sub placa de carga", "subplaca de carga", "placa auxiliar",
        "placa sub", "placas sub", "placa de carga", "placa carga",
        "plaquinha de carga", "plaquinha carga", "plaquinha", "plaquinhas", "plaquinhas de carga",
        "dock", "docks", "dock de carga", "docks de carga", "base de carga",
        "placa secundaria", "auxiliar", "placa auxiliar de audio",
        "subplacas e conectores", "placas mae",
    },
    "camera_frontal": {
        "camera frontal", "camara frontal", "cam frontal",
        "camera frontais", "camaras frontais",
    },
    "camera_traseira": {
        "camera traseira", "camara traseira", "cam traseira",
        "camaras traseiras",
    },
    "camera": {"camera", "cameras", "camara", "camaras", "cam"},
    "lente_camera": {
        "lente", "lentes", "lente de camera", "lente da camera", "lente da camara",
        "lente de camara", "vidro de camera", "vidro de camara",
        "vidros de camera", "vidros de camara", "lentes e vidros de camera",
        "lentes e vidros de camara",
    },
    "botao": {
        "botao", "botoes", "botao power", "botao volume", "botao home",
        "tecla", "teclas", "power", "volume", "botoes externos",
        "botoes power volume e home", "botoes e vibracao",
    },
    "conector": {
        "conector", "conectores", "conector de carga", "entrada de carga",
        "porta de carga", "flex de carga", "conector fpc", "conector coaxial",
        "conector de carga avulso", "cabos e conectividade",
    },
    "dock": {"dock e conector de carga"},
    "antena": {"antena", "antenas", "antena interna", "antenas internas"},
    "aro": {"aro", "aros", "aro avulso", "frame", "frames", "frames e aros", "chassi", "chassis"},
    "cabo": {"cabo", "cabos", "cabo coaxial", "cabo flat", "cabos e adaptadores"},
    "pelicula": {"pelicula", "peliculas", "protetor de tela", "pelicula protetora"},
    "capa": {"capa", "capas", "case", "capa protetora", "capas e protecao"},
    "tampa": {"tampa", "tampas", "tampa traseira", "vidro traseiro", "tampas e vidros traseiros"},
    "falante": {"falante", "falantes", "alto falante", "auricular", "speaker", "caixa som"},
    "microfone": {"microfone", "microfones", "mic", "audio e microfones"},
    "flex": {"flex", "flex principal", "flex principal main", "flex de video/tela", "flex de biometria"},
    "memoria": {"memoria", "armazenamento", "memoria interna", "memoria e armazenamento"},
    "carregador": {"carregador", "carregadores", "fonte", "fontes e carregadores"},
    "suporte": {"suporte", "suportes", "moldura", "suporte veicular", "suportes e acessorios veiculares"},
    "acessorio": {"acessorio", "acessorios", "gadget", "gadgets", "gadgets e conveniencia"},
    "tv": {"tv", "televisao"},
    "pilha": {"pilha", "pilhas", "bateria botao", "pilhas e baterias avulsas"},
    "sensor": {"sensor", "sensores", "biometria", "leitor biometrico", "impressao digital", "face id"},
    "ferramenta": {"ferramenta", "ferramentas", "kit", "alinhador", "ferramentas manuais"},
    "insumo": {"insumo", "insumos", "cola", "adesivo", "fita", "fluxo", "solva", "consumiveis"},
    "casa": {"casa e ambiente", "utilidades domesticas", "utilidades"},
    "servico": {"servico", "servicos", "servicos tecnicos"},
}

TIPOS = set(ALIASES_TIPO)

# "câmera" sozinho abrange as categorias específicas do cadastro; pedir
# "câmara frontal" continua restrito à categoria frontal.
TIPO_FAMILIAS = {
    "camera": {"camera", "camera_frontal", "camera_traseira"},
}


def _tipo_compativel(tipo_entry, tipo_pedido):
    if not tipo_pedido:
        return True
    if tipo_entry == tipo_pedido:
        return True
    return tipo_entry in TIPO_FAMILIAS.get(tipo_pedido, ())

# Rotulo comercial de cada categoria no cabecalho da resposta.
ROTULOS_CATEGORIA = {
    "tela": "FRONTAL",
    "bateria": "BATERIA",
    "gaveta": "GAVETA",
    "subplaca": "SUB PLACA",
    "camera": "CÂMERA",
    "camera_frontal": "CÂMERA FRONTAL",
    "camera_traseira": "CÂMERA TRASEIRA",
    "lente_camera": "LENTE DE CÂMERA",
    "botao": "BOTÃO",
    "conector": "CONECTOR",
    "dock": "DOCK",
    "antena": "ANTENA",
    "aro": "ARO",
    "cabo": "CABO",
    "pelicula": "PELÍCULA",
    "capa": "CAPA",
    "tampa": "TAMPA",
    "falante": "FALANTE",
    "microfone": "MICROFONE",
    "flex": "FLEX",
    "memoria": "MEMÓRIA",
    "carregador": "CARREGADOR",
    "suporte": "SUPORTE",
    "acessorio": "ACESSÓRIO",
    "tv": "TV",
    "pilha": "PILHA",
    "sensor": "SENSOR",
    "ferramenta": "FERRAMENTA",
    "insumo": "INSUMO",
    "casa": "CASA E AMBIENTE",
    "servico": "SERVIÇO",
}


@lru_cache(maxsize=1)
def _aliases_tipo_ordenados():
    """Aliases normalizados, do mais especifico para o mais curto."""
    pares = []
    for canonico, aliases in ALIASES_TIPO.items():
        for alias in aliases:
            normalizado = normalizar_base(alias)
            if normalizado:
                pares.append((len(normalizado), normalizado, canonico))
    return tuple(
        (alias, canonico)
        for _, alias, canonico in sorted(pares, reverse=True)
    )


@lru_cache(maxsize=256)
def normalizar_tipo_local(texto):
    """Normaliza categoria com aliases cacheados por r?tulo do banco."""
    valor = normalizar_base(texto)
    if not valor:
        return ""
    for alias, canonico in _aliases_tipo_ordenados():
        if re.search(
            r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])",
            valor,
        ):
            return canonico
    return valor


@lru_cache(maxsize=256)
def _tipo_categoria_por_nome(categoria):
    bruto = normalizar_base(categoria)
    canonico = normalizar_tipo_local(bruto)
    return canonico if canonico in TIPOS else bruto


def _tipo_categoria(row):
    """Tipo can?nico da categoria real do banco, para todas as categorias."""
    return _tipo_categoria_por_nome(str((row or {}).get("categoria") or ""))


ALIASES_MARCA = {
    "tablet samsung": {
        "tablet samsung", "tablet galaxy", "tablet",
    },
    "samsung": {
        "samsung", "galaxy", "samung", "samsumg", "sansung",
        "samsug", "samsum", "sm",
    },
    "motorola": {"motorola", "moto", "motorla"},
    "iphone": {"iphone", "ifone", "apple"},
    "xiaomi": {
        "xiaomi", "xiomi", "xiaome", "niaomi", "redimi", "remi", "xioami", "redmi", "poco",
    },
    "lg": {"lg"},
    "asus": {"asus", "zenfone", "rog"},
    "realme": {"realme"},
    "infinix": {"infinix"},
    "nokia": {"nokia"},
    "lenovo": {"lenovo"},
    "philco": {"philco", "phico"},
    "huawei": {"huawei"},
    "ipad": {"ipad"},
    "multilaser": {"multilaser"},
    "oppo": {"oppo"},
    "positivo": {"positivo"},
    "sony": {"sony"},
}

SUBMARCAS_XIAOMI = {"redmi", "poco", "mi"}

# "Xiaomi 13" e linha propria: nao pode colapsar em "13" e casar com Redmi 13.
XIAOMI_NUMERICO_RE = re.compile(r"^xiaomi\s*\d{1,3}$")

# Grafias comerciais que identificam o mesmo aparelho nesta loja.
EQUIVALENCIAS_MODELO = {
    "c34": "g34",  # Moto C34 e o Moto G34.
}

QUALIDADES = {
    "china", "incel", "incell", "oled", "old", "oledd", "wefix",
    "vivid", "jk", "nn", "macaquinho", "nacional", "original",
    "gold", "foxxcon", "foxconn", "foxcon", "foxcoon", "foxcoom",
    "mecanic", "mechanic", "mcanic", "genuina", "genuino",
    "vezr", "ak",
    # Supplier labels are not handset-model tokens. Their meaning is checked
    # separately against structured supplier links during variant selection.
    # "O Engenheiro" é um rótulo interno de busca e nunca deve ser exibido ao cliente.
    "uuf", "polvo", "wan", "o engenheiro",
    "verz", "antigo", "antiga", "novo", "nova",
    "1 linha", "1a linha", "primeira linha",
    "1alinha", "1\u00aa linha", "1\u00aalinha",
    "1 linha ak", "1a linha ak", "primeira linha ak",
}

CORES = {
    "preto", "preta", "branco", "branca", "azul", "verde",
    "vermelho", "vermelha", "rosa", "rose", "pink", "roxo", "roxa",
    "dourado", "dourada", "prata", "cinza",
}

ATRIBUTOS_FRASE = {
    "com aro", "con aro", "sem aro", "c/aro", "s/aro", "c aro", "s aro",
    "com ci", "sem ci", "c/ci", "s/ci",
    "com flex", "sem flex", "c/flex", "s/flex",
    "borda fina", "borda grossa", "b fina", "b grossa",
    "b.fina", "b.grossa", "b/fina", "b/grossa", "s/a/ro",
}

ATRIBUTOS_BARRA = {
    "c/aro", "s/aro", "c/a", "s/a", "c/ci", "s/ci",
    "c/flex", "s/flex", "c/tv", "s/tv",
}

SUFIXOS_DERIVACAO = {
    "pro", "pro max", "plus", "max", "mini", "power", "power lite",
    "play", "core", "lite", "neo", "ultra", "fe", "prime",
}

PALAVRAS_RUIDO = {
    "tem", "teria", "quanto", "custa", "preco", "valor", "quero",
    "queria", "preciso", "manda", "mandar", "ver", "do", "da", "de",
    "com", "voces", "trabalha", "trabalham",
    "passa", "passar", "fica",
    "um", "uma", "o", "a", "os", "as", "para", "pra", "por", "favor",
    "pfv", "pfvr", "amg", "amigo", "amiga", "voce", "voces", "vcs", "trabalha",
    "trabalham", "e", "eh", "seria", "me", "mostra", "mostrar",
    "consegue", "conseguir", "qual", "modelo", "marca",
    "tela", "telas", "display", "frontal", "front", "lcd", "modulo", "módulo",
    "mod", "modu", "touch", "oled", "frontais", "displays",
    "baterias", "bat", "pilha", "pilhas",
    # Todas as categorias precisam sair da assinatura do modelo para que
    # "câmara frontal G34", "gaveta G34" etc. encontrem apenas "g34".
    "camera", "cameras", "camara", "camaras", "cam", "traseira", "lente",
    "lentes", "vidro", "vidros", "gaveta", "gavetas", "bandeja", "bandejas",
    "sim", "slot", "slots", "cartao", "chip", "sub", "placa", "placas",
    "auxiliar", "secundaria", "botao", "botoes", "tecla", "teclas", "power",
    "volume", "home", "conector", "conectores", "entrada", "porta", "carga",
    "fpc", "coaxial", "dock", "base", "antena", "antenas", "interna",
    "internas", "cabo", "cabos", "pelicula", "peliculas", "protetor", "capa",
    "capas", "case", "tampa", "tampas", "falante", "falantes", "auricular",
    "speaker", "microfone", "microfones", "mic", "audio", "memoria",
    "armazenamento", "carregador", "carregadores", "fonte", "suporte",
    "suportes", "moldura", "acessorio", "acessorios", "gadget", "gadgets",
    "tv", "televisao", "sensor", "sensores", "biometria", "ferramenta",
    "ferramentas", "kit", "insumo", "insumos", "cola", "adesivo", "fita",
    "fluxo", "solva", "casa", "ambiente", "servico", "servicos",
    "antigo", "antiga", "novo", "nova", "verz", "versao", "geracao",
}

PALAVRAS_PEDIDO = {
    "quero", "queremos", "vou querer", "separa", "separar", "separe",
    "reserva", "reserve", "reservar", "pedido", "pedir", "fecha",
    "fechar", "coloca", "colocar", "poe", "põe", "adiciona",
    "adicionar", "acrescenta", "acrescentar", "inclui", "incluir",
    "manda", "mandar", "pode separar", "pode colocar", "quero adicionar",
    "quero incluir", "quero colocar",
}

PADROES_SAUDACAO = [
    r"\bbom+\s+di+a*\b",
    r"\bboa+\s+tard+e*\b",
    r"\bboa+\s+noit+e*\b",
    r"\bol+a+\b",
    r"\boi+\b",
    r"\boie+\b",
    r"\bopa+\b",
    r"\be\s+ai\b",
    r"\beai\b",
    # Intenção comercial não é identidade do aparelho.
    r"\bor[cç]amento\b",
    r"\borcamento\b",
]


# ---------------------------------------------------------------------------
# Normalização segura: corrige escrita/espaço, nunca muda identidade.
# ---------------------------------------------------------------------------

def _sem_acento(texto):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in texto if not unicodedata.combining(c))


@lru_cache(maxsize=8192)
def normalizar_base(texto):
    texto = _sem_acento(texto).lower().replace("\\", "/").replace("_", " ")
    texto = normalizar_aliases_modelo(texto)
    # Variantes frequentes de escrita observadas em consultas reais.
    texto = re.sub(r"\bvamor\b", "valor", texto)
    texto = re.sub(r"\bedege\b", "edge", texto)
    texto = re.sub(r"\bmoto\s*(?=[eg]\s*\d)", "moto ", texto)
    # A anotacao de geracao e comum em nomes de catalogo (ex.: "2a geracao")
    # e nao deve virar parte da identidade comercial.
    texto = re.sub(r"\b\d+\s*[aoºª]?\s+geracao\b", " ", texto)
    # A planilha usa tanto ``c/aro`` quanto ``c/ aro``. Unificar a forma
    # permite que o filtro de atributos remova o sufixo sem deixar ``aro``
    # contaminando a identidade do modelo.
    texto = re.sub(
        r"\b([cs])\s*/\s*",
        r"\1/",
        texto,
    )
    # Corrige atributos colados em nomes antigos da planilha, por exemplo
    # ``WEFIXc/aro`` e ``CHINAs/aro``.
    texto = re.sub(
        r"\b(china|incel|incell|oled|wefix|vivid|nacional|nn)([cs])(?=/|\b)",
        r"\1 \2",
        texto,
    )
    # Clientes às vezes digitam "m o d" letra por letra em listas.
    texto = re.sub(r"\bm\s+o\s+d\b", "mod", texto)
    texto = re.sub(r"\b([a-z])\s+(\d)\s+(\d)\b", r"\1\2\3", texto)
    texto = re.sub(r"\bred\s+mi\b", "redmi", texto)

    # 14ProMax / 14 promax / 14pro max -> 14 pro max
    texto = re.sub(r"(?<=\d)\s*pro\s*max\b", " pro max", texto)

    # 14Pro / G24Power etc.
    texto = re.sub(
        r"(?<=\d)\s*(pro|plus|mini|max|power|play|core|lite|neo|ultra|fe|prime)\b",
        r" \1",
        texto,
    )

    # 5 G -> 5g
    texto = re.sub(r"\b([45])\s+g\b", r"\1g", texto)
    texto = re.sub(r"\s+", " ", texto)
    # Remove only peripheral punctuation. Internal dots remain valid, e.g. Nokia 1.3.
    partes = [parte.strip(" .,!?;:") for parte in texto.split()]
    return " ".join(parte for parte in partes if parte)


def _normalizar_parenteses_modelo(texto, aliases=None):
    """Remove notas de catalogo; preserva sufixos e indexa aliases explicitos."""
    aliases = aliases if aliases is not None else None
    anotacoes = {
        "antigo", "antiga", "novo", "nova", "verz", "versao", "geracao",
    }
    sufixos = SUFIXOS_DERIVACAO | {"4g", "5g"}

    def substituir(match):
        interior = normalizar_base(match.group(1)).strip()
        if not interior:
            return " "
        if interior in anotacoes or re.fullmatch(
            r"\d+\s*[aoºª]?\s+geracao", interior
        ):
            return " "
        if interior in sufixos:
            return f" {interior} "
        if aliases is not None and (
            re.search(r"\d", interior) or interior == "win duos"
        ):
            alias = canonizar_modelo(interior)
            if alias:
                aliases.append(alias)
        # Parentheses with another model code are catalog aliases, not a
        # concatenation of two models. Real suffixes (Pro/Plus/5G) stay above.
        return " "

    return re.sub(r"\(([^()]*)\)", substituir, str(texto or ""))


@lru_cache(maxsize=8192)
def canonizar_modelo(texto):
    texto = _normalizar_parenteses_modelo(normalizar_base(texto))

    # Codigos tecnicos Samsung tambem identificam o aparelho: SM-A127,
    # SM A127 e SM-A127F devem chegar ao catalogo como A127/A127F.
    texto = re.sub(
        r"\bsm[-\s]*([a-z]\d{1,4}[a-z]?)\b",
        r"\1",
        texto,
    )

    # Hifens e espacos em codigos de bateria sao apenas variacao de escrita:
    # BL-5C/BL 5C e BT-S405/BT S405 devem compartilhar uma chave.
    texto = re.sub(r"\b([a-z]{1,3})-(\d+[a-z0-9]*)\b", r"\1\2", texto)
    texto = re.sub(r"\b([a-z]{1,3})-([a-z]\d+[a-z0-9]*)\b", r"\1\2", texto)
    texto = re.sub(r"\bbt\s+(s\d+[a-z0-9]*)\b", r"bt\1", texto)

    # MG 04 / MG04 -> G04
    texto = re.sub(r"\bmg\s*(\d)", r"g\1", texto)

    # G 04 -> G04; A 51 -> A51; Note 10 -> Note10; X 5 -> X5
    texto = re.sub(r"\b([a-z]+)\s+(\d)", r"\1\2", texto)

    # A30 S -> A30S; Redmi10 C -> Redmi10C; Mi11 T -> Mi11T
    texto = re.sub(r"(?<=\d)\s+([a-z])\b", r"\1", texto)

    # Mi11TPro -> Mi11T Pro
    # Separate suffixes only when the token already contains a digit.
    # This prevents the alias ``display`` from becoming ``dis play``.
    texto = re.sub(
        r"\b(?=[a-z0-9]*\d)([a-z0-9]+?)(pro|max|plus|mini|power|play|core|lite|neo|ultra|fe|prime)\b",
        r"\1 \2",
        texto,
    )

    # Mantem a rede separada quando a planilha usa formas coladas, como
    # ``M4 Pro4G`` ou ``M4 Pro5G``. A consulta do cliente trata 4G/5G como
    # variante de rede; sem este espaco o indice criava chaves diferentes.
    texto = re.sub(
        r"(?<=[a-z0-9])(?=[45]g\b)",
        " ",
        texto,
    )

    texto = re.sub(r"\bpro\s*max\b", "pro max", texto)
    texto = re.sub(r"\s+", " ", texto)
    return texto.strip(" /-,")


def detectar_tipo(mensagem):
    """Categoria pedida pelo cliente, pelo alias mais específico.

    "câmara frontal" é câmera, não tela: o alias composto vence o aliases
    isolado "frontal" para não trocar a categoria solicitada.
    """
    # A handset suffix is not a part category (G7 Power versus botao power).
    category_text = normalizar_base(mensagem)
    category_text = re.sub(
        r"(?<![a-z0-9])([a-z]{0,8}\d{1,4}[a-z]?)\s+power(?![a-z0-9])",
        r"\1", category_text,
    )
    category_text = re.sub(
        r"(?<![a-z0-9])(?:com|con|sem|[cs]\s*/?)\s*a\s*/?\s*ro(?![a-z0-9])",
        " ", category_text,
    )
    tipo = normalizar_tipo_local(category_text)
    return tipo if tipo in TIPOS else None


def detectar_marca_explicita(mensagem):
    texto = normalizar_base(mensagem)

    # "IP 12"/"IP12" e abreviacoes frequentes de iPhone em pedidos de peca.
    # A regra exige numero imediatamente depois para nao capturar "IP" de rede.
    if re.search(r"(?<![a-z0-9])(?:ip|iphone)\s*\d", texto):
        return "iphone"

    # Submarcas Xiaomi são pistas fortes.
    if re.search(r"(?<![a-z0-9])redmi(?![a-z])", texto):
        return "xiaomi"
    if re.search(r"(?<![a-z0-9])poco(?![a-z])", texto):
        return "xiaomi"

    # Mi só é marca quando acompanhado de um modelo.
    if re.search(r"(?<![a-z0-9])mi\s*(?:\d|[a-z]\s*\d|note\s*\d)", texto):
        return "xiaomi"

    for marca, aliases in ALIASES_MARCA.items():
        for alias in sorted(aliases, key=len, reverse=True):
            if re.search(
                r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])",
                texto,
            ):
                return marca

    return None


def _todos_aliases_marca():
    # Redmi, Poco e Mi sao linhas comerciais da Xiaomi, nao ruido.
    # Retira-los da chave fazia Redmi 9T e Mi 9T virarem somente "9t".
    # A normalizacao pode corrigir espacos e hifens, mas nao pode apagar a
    # linha comercial que diferencia dois modelos.
    retorno = set()
    for aliases in ALIASES_MARCA.values():
        retorno.update(aliases)
    retorno.difference_update(SUBMARCAS_XIAOMI)
    return retorno


@lru_cache(maxsize=1)
def _aliases_marca_ordenados():
    return tuple(
        sorted(
            _todos_aliases_marca(),
            key=len,
            reverse=True,
        )
    )


@lru_cache(maxsize=1)
def _aliases_marca_canonizados():
    return tuple(
        sorted(
            {
                canonizar_modelo(alias)
                for alias in _todos_aliases_marca()
            },
            key=len,
            reverse=True,
        )
    )


@lru_cache(maxsize=8192)
def assinatura_modelo(texto):
    """
    Assinatura usada para comparar a mesma identidade entre marcas.

    Redmi Note 10 -> note10
    Infinix Note 10 -> note10
    Samsung Note10 -> note10

    Note10 != Note10S != Note10 Pro != Note10 5G
    """
    texto = canonizar_modelo(texto)

    # 4G/5G sao atributos comerciais selecionaveis, nao parte da identidade
    # conceitual do modelo. As demais diferencas continuam significativas:
    # letra, numero, sufixo ou token adicional nunca sao descartados.
    texto = re.sub(
        r"(?<![a-z0-9])[45]g(?![a-z0-9])",
        " ",
        texto,
    )
    texto = re.sub(r"\s+", " ", texto).strip()

    # Xiaomi puro seguido de numero (Xiaomi 13) e identidade própria. Sem isso
    # a marca era removida pelo loop abaixo e "13" casava com "Redmi 13".
    preservar_xiaomi = bool(XIAOMI_NUMERICO_RE.fullmatch(texto))

    alterou = True
    while alterou and texto:
        alterou = False
        for prefixo in _aliases_marca_canonizados():

            if preservar_xiaomi and prefixo == "xiaomi":
                continue

            if texto == prefixo:
                texto = ""
                alterou = True
                break

            if texto.startswith(prefixo + " "):
                texto = texto[len(prefixo):].strip()
                alterou = True
                break

            # Redmi10C / Mi11T
            if (
                texto.startswith(prefixo)
                and len(texto) > len(prefixo)
                and texto[len(prefixo)].isdigit()
            ):
                texto = texto[len(prefixo):].strip()
                alterou = True
                break

    return texto


def _rede_explicita_modelo(texto):
    """Return only an explicit 4G/5G suffix; never infer one from a family."""
    canonical = canonizar_modelo(str(texto or ""))
    variants = set(re.findall(
        r"(?<![a-z0-9])([45]g)(?![a-z0-9])",
        canonical,
        flags=re.IGNORECASE,
    ))
    return next(iter(variants)).lower() if len(variants) == 1 else ""


def _mensagem_rede_curta(mensagem):
    texto = re.sub(r"[^a-z0-9]", "", normalizar_base(mensagem))
    return texto in {"4g", "5g", "e4g", "e5g", "versao4g", "versao5g", "rede4g", "rede5g"}


def _filtrar_entries_variante_rede(entries, mensagem):
    """Require an explicit network variant to match its exact DB segment."""
    pedido_rede = _rede_explicita_modelo(mensagem)
    if pedido_rede:
        return [
            entry for entry in entries
            if (
                _rede_explicita_modelo(entry.get("modelo_canonico")) == pedido_rede
                or (
                    not _rede_explicita_modelo(entry.get("modelo_canonico"))
                    and _entry_declara_rede_compativel(entry, pedido_rede)
                )
            )
        ]
    # The indexer creates one entry per compatible model. Group by the physical
    # product ID so a single SKU linked to both networks remains one shared
    # offer, while separate 4G and 5G product records fail closed.
    por_produto = {}
    chaves = {}
    for entry in entries:
        row = entry.get("row") or {}
        product_id = row.get("id")
        if product_id is None:
            product_id = entry.get("product_id") or entry.get("id")
        chave = ("id", str(product_id)) if product_id is not None else ("obj", id(row or entry))
        chaves[id(entry)] = chave
        por_produto.setdefault(chave, []).append(entry)

    variantes = {
        _rede_explicita_modelo(entry.get("modelo_canonico"))
        for entry in entries
    }
    if len(variantes) > 1:
        produtos_compartilhados = {
            chave
            for chave, grupo in por_produto.items()
            if {"4g", "5g"}.issubset({
                _rede_explicita_modelo(entry.get("modelo_canonico"))
                for entry in grupo
            })
        }
        if not produtos_compartilhados:
            return []
        return [entry for entry in entries if chaves[id(entry)] in produtos_compartilhados]
    return list(entries)


def _entry_declara_rede_compativel(entry, rede_pedida):
    """Keep a generic index entry only when its product row explicitly links the requested network."""
    row = (entry or {}).get("row") or {}
    marca = normalizar_base(row.get("marca") or row.get("brand") or "")
    assinatura_base = assinatura_modelo(entry.get("modelo_canonico") or "")
    for modelo in _modelos_compatibilidades_segmentadas(
        str(row.get("compatibilidades") or ""), marca
    ):
        if _rede_explicita_modelo(modelo) != rede_pedida:
            continue
        if assinatura_modelo(modelo) == assinatura_base:
            return True
    return False


def extrair_modelo_mensagem(mensagem):
    texto = _normalizar_parenteses_modelo(normalizar_base(mensagem))
    if formato_tela(texto) != "" and detectar_tipo(mensagem) == "tela":
        texto = sem_formato_tela(texto)
    marca_mensagem = detectar_marca_explicita(mensagem)

    if marca_mensagem == "iphone":
        texto = re.sub(
            r"(?<![a-z0-9])(?:ip|iphone)(?=\s*\d)",
            "iphone ",
            texto,
        )

    # Preserva letras de modelos escritas com espaco: A 16/A 1 6 -> A16.
    # Esta etapa ocorre antes de remover artigos, tipo e marca. Assim, o
    # artigo em "me passa a tela iPhone 11" nunca vira um falso "A11".
    texto = re.sub(
        r"(?<![a-z0-9])a(?:\s*\d){1,3}(?![a-z0-9])",
        lambda achou: re.sub(r"\s+", "", achou.group(0)),
        texto,
    )

    for padrao in PADROES_SAUDACAO:
        texto = re.sub(padrao, " ", texto)

    # Características da tela não fazem parte da identidade do aparelho.
    for termo in sorted(ATRIBUTOS_FRASE, key=len, reverse=True):
        termo = normalizar_base(termo)
        texto = re.sub(
            r"(?<![a-z0-9])" + re.escape(termo) + r"(?![a-z0-9])",
            " ",
            texto,
        )

    for termo in QUALIDADES | CORES:
        texto = re.sub(
            r"(?<![a-z0-9])" + re.escape(termo) + r"(?![a-z0-9])",
            " ",
            texto,
        )

    # A rede e filtrada separadamente no catalogo. Portanto A16 4G e A16 5G
    # compartilham a chave conceitual A16, sem aproximar A30 de A30S.
    for termo in ("4g", "5g"):
        texto = re.sub(
            r"(?<![a-z0-9])" + termo + r"(?![a-z0-9])",
            " ",
            texto,
        )

    for aliases in ALIASES_TIPO.values():
        for termo in aliases:
            # Keep "power" only as a suffix immediately after a model token.
            if termo == "power" and re.search(
                r"(?<![a-z0-9])(?:[a-z]{1,8}\d{1,4}[a-z]?|\d{1,4}[a-z]?)\s+power(?![a-z0-9])",
                texto,
            ):
                continue
            # ``Touch T110`` e ``Touch iPad 2`` sao nomes comerciais reais
            # da coluna de tablets; nessa marca o termo nao e apenas o tipo
            # da peca.
            if marca_mensagem == "tablet samsung" and termo == "touch":
                continue
            texto = re.sub(
                r"(?<![a-z0-9])" + re.escape(termo) + r"(?![a-z0-9])",
                " ",
                texto,
            )

    # Remove marca/submarca da frase; ela é guardada separadamente.
    # Remove somente aliases da marca detectada. Alias de outra marca pode
    # ser parte real do modelo, como em "Tablet Samsung Touch iPad Mini".
    aliases_marca = (
        tuple(
            sorted(
                ALIASES_MARCA.get(marca_mensagem, set()),
                key=len,
                reverse=True,
            )
        )
        if marca_mensagem
        else _aliases_marca_ordenados()
    )
    for termo in aliases_marca:
        # Em Xiaomi, a submarca faz parte do modelo comercial:
        # "Redmi 9T" nao e a mesma identidade que "Mi 9T".
        if marca_mensagem == "xiaomi" and termo in SUBMARCAS_XIAOMI:
            continue
        texto = re.sub(
            r"(?<![a-z0-9])" + re.escape(termo) + r"(?![a-z0-9])",
            " ",
            texto,
        )

    # Equivalência comercial: Moto C34 é o mesmo aparelho do Moto G34.
    canon_atual = canonizar_modelo(texto)
    if marca_mensagem == "motorola" and canon_atual in EQUIVALENCIAS_MODELO:
        texto = EQUIVALENCIAS_MODELO[canon_atual]

    # "Xiaomi 13" precisa preservar a linha comercial explícita. Caso contrário
    # vira somente "13" e é casado com "Redmi 13" pelo atalho numérico.
    if re.search(r"(?<![a-z0-9])xiaomi(?![a-z0-9])", normalizar_base(mensagem)):
        canon_atual = canonizar_modelo(texto)
        if re.fullmatch(r"\d{1,3}", canon_atual):
            texto = "xiaomi " + canon_atual

    # O ponto faz parte de modelos como Nokia 1.3; demais pontuacoes seguem
    # separando palavras normalmente.
    tokens_brutos = [
        token for token in re.split(r"[^a-z0-9/.]+", texto) if token
    ]
    tokens = []
    for indice, token in enumerate(tokens_brutos):
        # Power is both a noise word in "botao power" and a real suffix in
        # handset models such as Moto G7 Power. Keep it only immediately after
        # a model-like numeric token, so a part/category mention cannot create
        # a false model signature.
        power_suffix = (
            token == "power"
            and indice > 0
            and re.fullmatch(r"(?:[a-z]{1,8}\d{1,4}[a-z]?|\d{1,4}[a-z]?)", tokens_brutos[indice - 1])
        )
        if token in PALAVRAS_RUIDO and not power_suffix:
            if token == "touch" and marca_mensagem == "tablet samsung":
                tokens.append(token)
            continue
        tokens.append(token)

    return canonizar_modelo(" ".join(tokens))


# ---------------------------------------------------------------------------
# Parser de modelos cadastrados e compatibilidades explícitas.
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8192)
def _regex_termos_corte_modelo():
    """Compila uma vez os termos que encerram o nome do aparelho."""
    termos = {
        normalizar_base(termo)
        for termo in (set(ATRIBUTOS_BARRA) | set(QUALIDADES) | set(CORES) | set(ATRIBUTOS_FRASE))
    }
    termos = sorted((termo for termo in termos if termo), key=lambda termo: (-len(termo), termo))
    return re.compile(
        r"(?<![a-z0-9])(?:" + "|".join(re.escape(termo) for termo in termos) + r")(?![a-z0-9])",
        flags=re.IGNORECASE,
    )


@lru_cache(maxsize=8192)
def _zona_modelo_produto(texto_produto, marca):
    texto = _normalizar_parenteses_modelo(normalizar_base(texto_produto))

    for alias in _aliases_marca_para_corte(marca):
        if alias in SUBMARCAS_XIAOMI:
            continue
        if texto.startswith(alias + " "):
            texto = texto[len(alias):].strip()
            break

    achou = _regex_termos_corte_modelo().search(texto)
    corte = achou.start() if achou else len(texto)
    return texto[:corte].strip(" /-,")


def _raiz_sem_derivacao(modelo):
    modelo = canonizar_modelo(modelo)

    for sufixo in sorted(
        SUFIXOS_DERIVACAO | {"4g", "5g"},
        key=len,
        reverse=True,
    ):
        termo = " " + sufixo
        if modelo.endswith(termo):
            return modelo[:-len(termo)].strip()

    return modelo


def _prefixo_familia(modelo_raiz):
    """Família comercial de um modelo, sem confundir código técnico com família.

    O formato antigo ``X689f Hot 10T/10S`` precisava virar ``Hot 10S`` na
    segunda parte da lista; usar o ``X`` do código gerava a identidade falsa
    ``X10S`` e a consulta ``Hot 10S`` nunca encontrava o produto.
    """
    texto = canonizar_modelo(modelo_raiz)
    tokens = texto.split()
    if not tokens:
        return ""

    indice_numerico = next(
        (posicao for posicao, token in enumerate(tokens) if re.search(r"\d", token)),
        None,
    )
    if indice_numerico is None:
        return ""

    anteriores = [token for token in tokens[:indice_numerico] if token.isalpha()]
    if anteriores:
        return " ".join(anteriores).strip()

    token = tokens[indice_numerico]
    achou = re.match(r"^([a-z]+)", token)
    familia = achou.group(1) if achou else ""
    # Código técnico curto (X689f, X6812...) não é família. Quando há um
    # segundo token com letra + número, a família real vem depois dele.
    if len(familia) <= 1 and indice_numerico + 1 < len(tokens):
        proximo = re.match(r"^([a-z]{2,})\d", tokens[indice_numerico + 1])
        if proximo:
            return proximo.group(1)
    return familia


def modelos_compativeis_produto(texto_produto, marca):
    aliases_parenteticos = []
    _normalizar_parenteses_modelo(
        normalizar_base(texto_produto),
        aliases=aliases_parenteticos,
    )
    zona = _zona_modelo_produto(texto_produto, marca)

    if not zona:
        return []

    partes = [
        parte.strip(" ()")
        for parte in zona.split("/")
        if parte.strip(" ()")
    ]

    if not partes:
        return []

    primeiro = canonizar_modelo(partes[0])
    resultado = [primeiro]
    raiz = _raiz_sem_derivacao(primeiro)
    prefixo = _prefixo_familia(raiz)

    for parte in partes[1:]:
        atual = canonizar_modelo(parte)
        if not atual:
            continue

        if atual in SUFIXOS_DERIVACAO:
            candidato = canonizar_modelo(raiz + " " + atual)

        elif atual in {"4g", "5g"}:
            candidato = canonizar_modelo(raiz + " " + atual)

        elif atual[0].isdigit() and prefixo:
            # Mi11 Lite/11T/11T Pro -> Mi11T / Mi11T Pro
            # Redmi6/6A -> Redmi6A
            # Smart8/8 Pro -> Smart8 Pro
            candidato = canonizar_modelo(prefixo + atual)

        else:
            # G04/E14, A04S/A13 5G, M30/M31...
            candidato = atual

        if candidato and candidato not in resultado:
            resultado.append(candidato)

    for alias in aliases_parenteticos:
        if alias and alias not in resultado:
            resultado.append(alias)

    return resultado


# ---------------------------------------------------------------------------
# Índice da base viva.
# ---------------------------------------------------------------------------

def invalidar_cache():
    global _CACHE, _CACHE_GENERATION
    with _CACHE_LOCK:
        _CACHE_GENERATION += 1
        # Replace the snapshot: readers already holding one are not mutated.
        _CACHE = {"expira": 0.0, "rows": [], "entries": []}
    from modules.atual_catalogo_painel import limpar_cache_painel

    limpar_cache_painel()


# Start only after both the index cache and its invalidation function exist.
_iniciar_listener_catalog_changed()


def _produto_permitido(row):
    tipo = _tipo_categoria(row)
    texto = normalizar_base(
        f"{row.get('modelo') or ''} {row.get('descricao') or ''}"
    )

    if _VIDRO_AVULSO.get() and tipo != "tela":
        return False
    if tipo == "tela":
        texto += " " + normalizar_base(row.get("nome_produto") or "")
        vidro = re.search(r"\bvidros?\b", re.sub(r"\b(?:com |sem |[cs]/)vidro\b", "", texto))
        if bool(vidro) != _VIDRO_AVULSO.get():
            return False

    return tipo in TIPOS


@lru_cache(maxsize=1)
def _termos_corte_compat_regex():
    """ Uma única regex substitui milhares de substituições por produto. """
    termos = sorted(
        {
            normalizar_base(termo)
            for termo in set(QUALIDADES) | set(CORES) | set(ATRIBUTOS_FRASE)
            if normalizar_base(termo)
        },
        key=len,
        reverse=True,
    )
    return re.compile(
        r"(?<![a-z0-9])(?:"
        + "|".join(re.escape(termo) for termo in termos)
        + r")(?![a-z0-9])",
        flags=re.IGNORECASE,
    )


@lru_cache(maxsize=None)
def _aliases_marca_para_corte(marca):
    return tuple(sorted(ALIASES_MARCA.get(marca, set()), key=len, reverse=True))


def _partes_compatibilidades(texto):
    """Split model lists without cutting slash-based frame labels."""
    return [
        parte.strip()
        for parte in re.split(r"\s+/\s+", str(texto or "").strip())
        if parte.strip()
    ]


# "aro preto" é acabamento, inclusive quando consta no vínculo explícito.
_ARO_COR = re.compile(
    r"\baro[ /]+(?=(?:" + "|".join(sorted(map(re.escape, CORES))) + r")\b)"
)


def _modelos_compatibilidades_segmentadas(texto, marca):
    """Parse explicit DB compatibility segments independently and exactly."""
    regex_corte = _termos_corte_compat_regex()
    aliases_corte = _aliases_marca_para_corte(marca)
    modelos_por_identidade = {}

    for parte in _partes_compatibilidades(texto):
        nome = str(parte or "").strip()
        # O cadastro contém nomes como "Infinix Infinix X689f Hot 10T": a
        # marca repetida não é parte da identidade do aparelho e não pode
        # gerar assinaturas duplicadas ou com o apelido colado no modelo.
        while True:
            removeu = False
            for alias in aliases_corte:
                if alias in SUBMARCAS_XIAOMI:
                    continue
                if nome.lower().startswith(alias.lower() + " "):
                    nome = nome[len(alias):].strip()
                    removeu = True
                    break
            if not removeu:
                break

        # A standalone year in parentheses is part of the model, not another
        # compatibility, e.g. G Power (2022).
        nome = re.sub(r"\((20\d{2})\)", r" \1", nome)
        nome = normalizar_base(nome)
        # Normalize ordinal first-line spellings before stripping quality.
        # Each segment is isolated, so its quality cannot truncate neighbors.
        nome = re.sub(
            r"(?<![a-z0-9])1\s*[ao]?\s*linha(?![a-z0-9])",
            " ",
            nome,
            flags=re.IGNORECASE,
        )
        nome = regex_corte.sub(" ", nome)
        if re.search(r"\d", nome):
            nome = re.sub(r"\baro\b", " ", nome)
        nome = " ".join(nome.split())
        if not nome:
            continue

        for modelo in modelos_compativeis_produto(nome, marca):
            identidade = canonizar_modelo(modelo)
            if identidade:
                modelos_por_identidade.setdefault(identidade, modelo)

    return list(modelos_por_identidade.values())


def _modelo_e_codigo_bateria(modelo, row):
    codigo = assinatura_modelo(_codigo_bateria_row([row]))
    return bool(codigo and assinatura_modelo(modelo) == codigo)


def _assinaturas_modelo_catalogo(modelo, marca):
    """Return exact registered model spellings plus verified Xiaomi sub-brand alias.

    Redmi is a commercial prefix under Xiaomi in this catalog. Removing that
    prefix is permitted only as a lookup alias for an explicit DB model link;
    suffixes such as 4G/5G/Pro/S remain part of the exact model identity.
    """
    texto = str(modelo or "").strip()
    assinaturas = []
    assinatura = assinatura_modelo(texto)
    if assinatura:
        assinaturas.append(assinatura)
    texto_normalizado = normalizar_base(texto)
    if marca == "xiaomi" and texto_normalizado.startswith("redmi "):
        assinatura_sem_prefixo = assinatura_modelo(texto_normalizado[len("redmi "):])
        if assinatura_sem_prefixo and assinatura_sem_prefixo not in assinaturas:
            assinaturas.append(assinatura_sem_prefixo)

    # Infinix cadastra "X689f Hot 10T/10S": o código técnico e o nome
    # comercial são duas formas válidas de pedir o mesmo aparelho. Indexar
    # também as duas partes permite "Hot 10T" e "X689f" encontrarem o vínculo
    # exato sem aproximar modelos diferentes.
    if marca == "infinix" and assinatura:
        codigo_e_modelo = re.fullmatch(
            r"([a-z]\d{3,5}[a-z]?)\s+(.+)", assinatura
        )
        if codigo_e_modelo:
            codigo, resto = codigo_e_modelo.groups()
            for alias in (resto, codigo):
                if alias and alias not in assinaturas:
                    assinaturas.append(alias)
    return assinaturas


def carregar_indice(force=False):
    scoped = _QUERY_LOCAL_INDEX.get()
    if scoped is not None:
        return scoped
    if _QUERY_FRESH_READ_REQUIRED.get():
        # Each new customer message reads a new database snapshot. The
        # request-local index above remains reusable only inside this message.
        snapshot = _construir_indice()
        _QUERY_LOCAL_INDEX.set(snapshot)
        return snapshot
    global _CACHE
    with _CACHE_LOCK:
        if not force and _CACHE["entries"] and time.time() < _CACHE["expira"]:
            return _CACHE
    # Only one expensive build at a time; notifications never wait for SQL.
    with _CACHE_BUILD_LOCK:
        for _attempt in range(3):
            with _CACHE_LOCK:
                if not force and _CACHE["entries"] and time.time() < _CACHE["expira"]:
                    return _CACHE
                generation = _CACHE_GENERATION
            snapshot = _construir_indice()
            with _CACHE_LOCK:
                if generation == _CACHE_GENERATION:
                    _CACHE = snapshot
                    return snapshot
        # Never cache/serve a build invalidated while it was being assembled.
        raise RuntimeError("Catálogo atualizado durante a consulta; tente novamente.")


def _familia_apple_explicita(*fontes, marca_raw=""):
    """Familia somente por texto explicito; conflito/ausencia e desconhecida."""
    texto = normalizar_base(" ".join(str(x or "") for x in fontes))
    iphone = bool(re.search(r"(?<![a-z0-9])(?:iphone|ifone)(?![a-z])", texto))
    ipad = bool(re.search(r"(?<![a-z0-9])ipad(?![a-z])", texto))
    marca = normalizar_base(marca_raw)
    iphone = iphone or marca in {"iphone", "ifone"}
    ipad = ipad or marca == "ipad"
    if iphone == ipad:
        return None
    return "iphone" if iphone else "ipad"


def _construir_indice():
    with conectar() as conexao:
        # These SELECTs build one catalog snapshot across the live product
        # view, model-code map, names and suppliers. Keep them in one read-only
        # transaction so concurrent catalog edits cannot mix generations.
        conexao.set_session(
            isolation_level="REPEATABLE READ",
            readonly=True,
            autocommit=False,
        )
        with conexao.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT
                    v.id,
                    v.categoria,
                    v.marca,
                    v.modelo,
                    v.descricao,
                    v.compatibilidades,
                    v.manufacturer_code,
                    v.preco,
                    v.disponibilidade,
                    v.ativo
                FROM catalog.v_bot_products_live v
                WHERE v.ativo = true
                ORDER BY v.categoria, v.marca, v.modelo, v.id
                """
            )
            rows = [dict(item) for item in cursor.fetchall()]

            # Mapa modelo -> código do fabricante, com marca conhecida. Uma
            # única consulta set-based evita buscar código por resposta.
            cursor.execute(
                """
                SELECT origem, texto_modelo, codigo, marca
                FROM catalog.bot_model_code_map()
                """
            )
            codigos = defaultdict(list)
            for item in cursor.fetchall():
                codigo = str(item["codigo"] or "").strip()
                if not codigo or codigo.casefold() in {"não localizado", "nao localizado"}:
                    continue
                chave = assinatura_modelo(item["texto_modelo"])
                if not chave:
                    continue
                codigos[chave].append({
                    "codigo": codigo,
                    "marca": normalizar_base(item["marca"] or ""),
                    "origem": str(item["origem"] or "").strip().casefold(),
                    "modelo": str(item["texto_modelo"] or "").strip(),
                })

            # Nomes dos produtos: a view não expõe essa coluna e o role do bot
            # não lê public.products. A função SECURITY DEFINER devolve o nome
            # para o filtro de modelo pedido distinguir qualidade de modelo.
            cursor.execute("SELECT id, nome FROM catalog.bot_product_names()")
            nomes_produtos = {
                str(item["id"]): str(item["nome"] or "")
                for item in cursor.fetchall()
            }

            # Fornecedores vêm do vínculo real em public.product_suppliers.
            cursor.execute("SELECT id, fornecedores FROM catalog.bot_product_suppliers()")
            fornecedores = {
                str(item["id"]): str(item["fornecedores"] or "")
                for item in cursor.fetchall()
            }

    return _indexar_rows_catalogo(rows, codigos, nomes_produtos, fornecedores)


def _indexar_rows_catalogo(rows, codigos, nomes_produtos, fornecedores):
    entries = []

    for row in rows:
        row["nome_produto"] = nomes_produtos.get(str(row.get("id")), "")
        row["fornecedores"] = fornecedores.get(str(row.get("id")), "")
        if not _produto_permitido(row):
            continue

        tipo = _tipo_categoria(row)
        marca = normalizar_base(row.get("marca"))
        # Modelo e descrição formam a fonte completa de pistas do registro.
        # A descrição pode conter códigos técnicos, apelidos e referências
        # comerciais; o parser mantém cada identidade exata separada.
        modelo_fonte = str(row.get("modelo") or "").strip()
        descricao_fonte = str(row.get("descricao") or "").strip()
        compatibilidades = str(row.get("compatibilidades") or "").strip()
        if tipo in {"tela", "bateria", "subplaca"} and marca in {"apple", "iphone", "ipad"}:
            # Apple e fabricante guarda-chuva: o modelo vinculado e o nome
            # precisam indicar familia, sem inferi-la por numero ou qualidade.
            familia = _familia_apple_explicita(compatibilidades, modelo_fonte, row.get("nome_produto"), marca_raw=marca)
            if not familia:
                continue
            marca = familia
        # Vinculos explicitos (telas e baterias) sao a fonte exata das consultas:
        # cada modelo compativel entra no indice como uma entrada independente.
        if compatibilidades:
            modelos_para_indexar = _modelos_compatibilidades_segmentadas(
                compatibilidades,
                marca,
            )
        elif tipo in {"tela", "bateria", "subplaca"}:
            # These handset-part categories require an explicit DB relationship
            # (PDM, or the exact structured battery-code mapping resolved by the
            # dedicated code route). A product title/description is not proof of
            # device compatibility and must not create model-index entries.
            modelos_para_indexar = []
        elif (
            modelo_fonte
            and descricao_fonte
            and normalizar_base(modelo_fonte)
            == normalizar_base(descricao_fonte)
        ):
            texto_modelo = modelo_fonte
        else:
            texto_modelo = " ".join(
                valor
                for valor in (modelo_fonte, descricao_fonte)
                if valor
            )

        if not compatibilidades and tipo not in {"tela", "bateria", "subplaca"}:
            modelos_para_indexar = modelos_compativeis_produto(texto_modelo, marca)

        for modelo in modelos_para_indexar:
            # A battery model code identifies the part, not a phone. Keep it
            # for the reply heading, but never index it as compatibility.
            if tipo == "bateria" and _modelo_e_codigo_bateria(modelo, row):
                continue

            # "Moto C" é um modelo real da Motorola. A normalização remove
            # "Moto" por ser alias de marca e a identidade vira somente "c".
            # O bloqueio genérico de tokens curtos não pode eliminar esse caso.
            for assinatura in _assinaturas_modelo_catalogo(modelo, marca):
                if assinatura in {
                    "a", "s", "c", "aro", "ci", "tv", "flex",
                }:
                    if not (marca == "motorola" and assinatura == "c"):
                        continue

                entries.append(
                    {
                        "tipo": tipo,
                        "marca": marca,
                        "modelo_canonico": modelo,
                        "assinatura": assinatura,
                        "row": row,
                    }
                )

    return {
            # A montagem pode levar varios segundos. O TTL deve comecar
            # depois que o indice terminou de ser construido; caso contrario
            # uma carga lenta nasce expirada e cada mensagem reconstrói tudo.
            "expira": time.time() + CACHE_SEGUNDOS,
            "rows": rows,
            "entries": entries,
            "codigos": dict(codigos),
        }


def _unicos_rows(entries):
    vistos = set()
    retorno = []

    for entry in entries:
        row = entry["row"]
        chave = row.get("id")
        if chave is None:
            chave = (
                row.get("categoria"),
                row.get("marca"),
                row.get("modelo"),
                row.get("descricao"),
                str(row.get("preco")),
            )

        if chave in vistos:
            continue

        vistos.add(chave)
        retorno.append(row)

    return retorno


def _filtrar_familia_iphone_exata(itens, modelo):
    """Isola iPhone X/XR/XS por identidade exata, nunca por substring."""
    itens = list(itens or [])
    familia = canonizar_modelo(modelo)
    if familia not in {"x", "xr", "xs"}:
        return itens
    filtrados = []
    for item in itens:
        nome = normalizar_base((item or {}).get("name") or (item or {}).get("nome_produto"))
        if not re.search(rf"(?<![a-z0-9])iphone\s+{re.escape(familia)}(?![a-z0-9])", nome):
            continue
        if familia in {"x", "xs"} and re.search(
            rf"(?<![a-z0-9])iphone\s+{re.escape(familia)}\s+max(?![a-z0-9])", nome
        ):
            continue
        filtrados.append(item)
    return filtrados


def _esta_disponivel(row):
    """Somente DISPONÍVEL com preço positivo vira opção do bot.

    A comparação é case-insensitive: a base pode conter ``Indisponível``
    com qualquer caixa, que continua sendo claramente excluída.
    """
    if normalizar_base(row.get("disponibilidade")).casefold() != "disponivel":
        return False
    try:
        price = Decimal(str(row.get("preco")))
    except (InvalidOperation, TypeError, ValueError):
        return False
    return price.is_finite() and price > 0


# ---------------------------------------------------------------------------
# Exibição e respostas.
# ---------------------------------------------------------------------------

def nome_marca(marca):
    return NOMES_MARCAS.get(marca, str(marca or "").title())


def formatar_modelo(modelo):
    modelo = canonizar_modelo(modelo)

    if not modelo:
        return "modelo"

    palavras = []
    for token in modelo.split():
        if token in {"pro", "max", "plus", "mini", "power", "play", "core", "lite", "neo", "ultra", "prime"}:
            palavras.append(token.title())
        elif token == "fe":
            palavras.append("FE")
        elif token in {"4g", "5g"}:
            palavras.append(token.upper())
        else:
            # Note10 -> Note 10; Edge20 -> Edge 20; Hot50i -> Hot 50i.
            # As linhas Xiaomi tambem devem continuar legiveis no diagnostico.
            achou = re.match(r"^(note|edge|hot|smart|redmi|poco|mi)(\d.*)$", token)
            if achou:
                palavras.append(achou.group(1).title() + " " + achou.group(2).upper())
            elif re.match(r"^[a-z]+\d", token):
                palavras.append(token.upper())
            else:
                palavras.append(token.upper() if len(token) <= 5 else token.title())

    return " ".join(palavras)


def mensagem_pede_preco(mensagem):
    """Identifica consulta de valor sem transformar a frase em dado comercial."""
    texto = normalizar_base(mensagem or "")
    return bool(
        re.search(
            r"\b(preco|precos|valor|valores|quanto|cust[aou]|cotacao)\b",
            texto,
        )
    )


def _juntar_opcoes(opcoes):
    opcoes = list(opcoes)
    if not opcoes:
        return ""
    if len(opcoes) == 1:
        return opcoes[0]
    if len(opcoes) == 2:
        return f"{opcoes[0]} ou {opcoes[1]}"
    return ", ".join(opcoes[:-1]) + f" ou {opcoes[-1]}"


def pergunta_marcas(marcas):
    nomes = [nome_marca(marca) for marca in marcas]
    return f"Qual a marca do aparelho, amg? {_juntar_opcoes(nomes)}?"


def pergunta_tipos(modelo_exibicao, tipos):
    nomes = [
        "tela" if tipo == "tela"
        else ROTULOS_CATEGORIA.get(tipo, tipo).lower()
        for tipo in tipos
    ]
    return f"Seria {_juntar_opcoes(nomes)} do {modelo_exibicao}, amg?"


def pergunta_variantes(modelos):
    nomes = [formatar_modelo(modelo) for modelo in modelos]
    return f"Seria {_juntar_opcoes(nomes)}, amg?"


def _rotulo_variante_catalogo(row):
    """Usa somente uma descricao existente no catalogo para desambiguar."""
    if not isinstance(row, dict):
        return ""
    for campo in ("descricao", "modelo", "nome", "produto"):
        valor = str(row.get(campo) or "").strip()
        if valor:
            return valor
    return ""


def pergunta_opcoes_variantes(modelo_exibicao, rows):
    """Pede a variante comercial e mostra somente dados do catalogo."""
    labels = []
    for row in rows:
        label = _rotulo_variante_catalogo(row)
        if not label:
            continue
        disponibilidade = (
            "Disponivel"
            if _esta_disponivel(row)
            else "Indisponivel"
        )
        label_comercial = (
            f"{label} - {formatar_preco(row.get('preco'))} - "
            f"{disponibilidade}"
        )
        if label_comercial not in labels:
            labels.append(label_comercial)

    titulo = str(modelo_exibicao or "este modelo").strip()
    linhas = [
        f"Encontrei mais de uma tela para {titulo}, amg.",
        "Qual variante voce precisa?",
    ]
    linhas.extend(
        f"{indice}. {label}"
        for indice, label in enumerate(labels, 1)
    )
    linhas.append("Responda com o numero da opcao ou escreva a variante.")
    return "\n".join(linhas)



BATERIA_QUALIDADES_ALIASES = {
    "1_linha_ak": {
        "1 linha ak", "1a linha ak", "primeira linha ak",
    },
    "1_linha": {
        "1 linha", "1a linha", "primeira linha",
    },
    "gold": {"gold"},
    "vezr": {"vezr"},
    "mecanic": {"mecanic", "mechanic", "mcanic"},
    "foxconn": {"foxconn", "foxcon", "foxxcon"},
    "wefix": {"wefix"},
    "nacional": {"nacional", "original"},
}


def _detectar_qualidade_bateria(texto):
    texto = normalizar_base(texto)

    # Mais específico primeiro para "1 linha ak" não virar "1 linha".
    ordem = (
        "1_linha_ak",
        "1_linha",
        "gold",
        "vezr",
        "mecanic",
        "foxconn",
        "wefix",
        "nacional",
    )

    for chave in ordem:
        for alias in sorted(
            BATERIA_QUALIDADES_ALIASES[chave],
            key=len,
            reverse=True,
        ):
            if re.search(
                r"(?<![a-z0-9])"
                + re.escape(alias)
                + r"(?![a-z0-9])",
                texto,
            ):
                return chave

    return None


def _texto_produto_row(row):
    return normalizar_base(
        f"{row.get('modelo') or ''} {row.get('descricao') or ''}"
    )


def _pistas_consulta(mensagem_original):
    pistas = detectar_pistas(mensagem_original or "")
    # For batteries, this phrase identifies a quality, not a supplier.
    if (detectar_tipo(mensagem_original or "") == "bateria"
            and pistas.get("fornecedor") == "1 linha ak"):
        pistas.pop("fornecedor", None)
    # Rede é um filtro comercial opcional: só restringe quando o cliente a
    # informou. Quando ausente, o modelo já confirmado mantém todas as redes
    # disponíveis no catálogo.
    return dict(pistas)


def _extrair_pistas_bateria(mensagem, contexto=None):
    """Extrai somente as duas pistas mínimas do fluxo de bateria.

    A bateria precisa de tipo + modelo. A marca pode ser uma terceira pista,
    confirmada pelo texto ou pelo catálogo. Qualidade de bateria é filtro
    opcional; atributos próprios de tela não entram neste fluxo.
    """
    contexto = contexto if isinstance(contexto, dict) else {}
    tipo = detectar_tipo(mensagem)

    # Uma continuação pode trazer somente a qualidade, rede ou outra pista
    # residual. Só permitimos essa herança quando o contexto já é bateria;
    # um contexto de tela jamais pode alimentar esta consulta.
    if tipo not in {None, "bateria"}:
        return None
    if tipo is None and contexto.get("tipo") != "bateria":
        return None

    modelo = extrair_modelo_mensagem(mensagem)
    assinatura = assinatura_modelo(modelo)
    marca = detectar_marca_explicita(mensagem)

    # Continuação só reutiliza contexto da mesma categoria. Nunca usa tela
    # como modelo implícito para uma pesquisa de bateria.
    if not assinatura and contexto.get("tipo") == "bateria":
        assinatura = assinatura_modelo(contexto.get("modelo"))
        modelo = contexto.get("modelo") or modelo
        marca = marca or contexto.get("marca")

    if not assinatura:
        return None

    return {
        "tipo": "bateria",
        "marca": marca,
        "modelo": modelo,
        "assinatura": assinatura,
        "quantidade": 2 + int(bool(marca)),
    }


def _tecnologia_tela_pedida(mensagem_original):
    """Return an explicit screen technology requested by the customer."""
    texto = normalizar_base(mensagem_original or "")
    patterns = (
        ("incell", r"(?<![a-z0-9])(?:incell?|in[- ]cell)(?![a-z0-9])"),
        ("amoled", r"(?<![a-z0-9])amoled(?![a-z0-9])"),
        ("oled", r"(?<![a-z0-9])oled(?![a-z0-9])"),
        ("lcd", r"(?<![a-z0-9])lcd(?![a-z0-9])"),
    )
    encontrados = [
        tecnologia
        for tecnologia, pattern in patterns
        if re.search(pattern, texto)
    ]
    if not encontrados:
        return None
    if len(encontrados) != 1:
        return "ambigua"
    return encontrados[0]


def _titulo_tem_tecnologia_tela(row, tecnologia):
    """Trust only the catalog product title; compatibility text is not evidence."""
    if tecnologia == "ambigua":
        return False
    titulo = normalizar_base(str((row or {}).get("nome_produto") or ""))
    if tecnologia == "incell":
        return bool(re.search(r"(?<![a-z0-9])(?:incell?|in[- ]cell)(?![a-z0-9])", titulo))
    if tecnologia == "amoled":
        return bool(re.search(r"(?<![a-z0-9])amoled(?![a-z0-9])", titulo))
    if tecnologia == "oled":
        return bool(re.search(r"(?<![a-z0-9])(?:amoled|oled)(?![a-z0-9])", titulo))
    if tecnologia == "lcd":
        return bool(re.search(r"(?<![a-z0-9])lcd(?![a-z0-9])", titulo))
    return False


def _bateria_declara_rede_para_modelo(row, mensagem_original, rede_pedida):
    """Require the catalog compatibility link to declare the requested network."""
    modelo_pedido = extrair_modelo_mensagem(mensagem_original or "")
    assinatura_pedida = assinatura_modelo(modelo_pedido)
    if not assinatura_pedida:
        return False
    marca = normalizar_base((row or {}).get("marca") or "")
    compatibilidades = _modelos_compatibilidades_segmentadas(
        str((row or {}).get("compatibilidades") or ""), marca
    )
    return any(
        assinatura_modelo(modelo) == assinatura_pedida
        and _rede_explicita_modelo(modelo) == rede_pedida
        for modelo in compatibilidades
    )


def _peca_bateria(row):
    # A marca em v_bot_products_live identifica o aparelho. Não projetar
    # marca de peça a partir da compatibilidade ou dos fornecedores.
    return dict(row, name=row.get("nome_produto"), description=row.get("descricao"),
                category_name="Baterias")


def _selecionar_rows_consulta(rows, mensagem_original):
    """
    Retorna (rows_finais, abertura).

    Regras:
    - nunca mantém indisponíveis quando há alternativas disponíveis;
    - se a variante pedida existe mas está indisponível, retorna somente
      essa variante para produzir "Não tem";
    - se a característica pedida não existe para o modelo, mantém as
      alternativas disponíveis do mesmo modelo;
    - em bateria, trata explicitamente 1ª LINHA/AK/GOLD/VEZR/MECANIC etc.
    """
    rows = list(rows or [])
    forma = formato_tela(mensagem_original)
    if forma != "" and any(_tipo_categoria(r) == "tela" for r in rows):
        # Sem prova de formato a peça não sustenta preço nem negativa de estoque.
        rows = [r for r in rows if forma and _tipo_categoria(r) == "tela"
                and formato_tela(r.get("nome_produto"), r.get("descricao")) == forma
                and _esta_disponivel(r)]

    if not rows:
        return [], ATUAL_FALLBACK

    disponiveis = [
        row for row in rows
        if _esta_disponivel(row)
    ]

    tipos = {
        _tipo_categoria(row)
        for row in rows
    }

    # Bateria: qualidade faz parte da variante comercial, mas não da
    # identidade do aparelho/modelo.
    if tipos == {"bateria"}:
        rede_pedida = _rede_explicita_modelo(mensagem_original or "")
        if rede_pedida:
            rows = [
                row for row in rows
                if _bateria_declara_rede_para_modelo(row, mensagem_original, rede_pedida)
            ]
            if not rows:
                return [], ATUAL_FALLBACK
            disponiveis = [row for row in rows if _esta_disponivel(row)]

        from modules.atual_catalogo_painel import _bateria_segura
        rows = [row for row in rows if _bateria_segura(_peca_bateria(row), mensagem_original or "")]
        if not rows:
            return [], ATUAL_FALLBACK
        disponiveis = [row for row in rows if _esta_disponivel(row)]
        fornecedor_pistas = {
            chave: valor
            for chave, valor in _pistas_consulta(mensagem_original or "").items()
            if chave == "fornecedor"
        }
        if fornecedor_pistas:
            rows = filtrar_por_pistas(rows, fornecedor_pistas)
            if not rows:
                return [], ATUAL_FALLBACK
            disponiveis = [row for row in rows if _esta_disponivel(row)]

        qualidade = _detectar_qualidade_bateria(
            mensagem_original or ""
        )

        if qualidade:
            alvo = [
                row for row in rows
                if _detectar_qualidade_bateria(
                    _texto_produto_row(row)
                ) == qualidade
            ]

            if alvo:
                alvo_disponivel = [
                    row for row in alvo
                    if _esta_disponivel(row)
                ]

                if alvo_disponivel:
                    return alvo_disponivel, "Tem Sim"

                # Variante existe na base, mas está indisponível.
                return alvo, "Não tem"

            # A qualidade foi pedida explicitamente. Do not substitute a
            # different battery quality when the catalog has no exact match.
            return [], ATUAL_FALLBACK

        # A rede explícita já foi validada contra o vínculo de compatibilidade
        # acima. Aro, borda e tecnologias de tela não são variantes de bateria;
        # somente a qualidade de bateria é tratada como filtro comercial aqui.
        if disponiveis:
            return disponiveis, "Tem Sim"

        return rows, "Não tem"

    tecnologia = _tecnologia_tela_pedida(mensagem_original)
    if tecnologia and tipos == {"tela"}:
        # Technology is a hard qualifier. Only an explicit literal in the
        # catalog product title can support it; compatibility/PDM text,
        # suppliers, and similar technology names are not evidence.
        rows = [
            row for row in rows
            if _titulo_tem_tecnologia_tela(row, tecnologia)
        ]
        if not rows:
            return [], ATUAL_FALLBACK
        disponiveis = [row for row in rows if _esta_disponivel(row)]
        if not disponiveis:
            return rows, "Não tem"

    pistas = _pistas_consulta(
        mensagem_original
    )

    if pistas:
        filtrados_todos = filtrar_por_pistas(
            rows,
            pistas,
        )

        if filtrados_todos:
            filtrados_disponiveis = [
                row for row in filtrados_todos
                if _esta_disponivel(row)
            ]

            if filtrados_disponiveis:
                return filtrados_disponiveis, "Tem Sim"

            # A característica/variante existe, mas somente indisponível.
            return filtrados_todos, "Não tem"

        # Any explicit variant facet is a hard qualifier. If no row satisfies
        # the complete requested combination, do not substitute an available
        # row with a different quality, supplier, frame, color, or network.
        if pistas:
            return [], ATUAL_FALLBACK

    if disponiveis:
        return disponiveis, "Tem Sim"

    return rows, "Não tem"


def _compatibilidade_abreviada(nome):
    """Remove marca genérica, qualidade e acabamento de um modelo compatível."""
    # Mantém a grafia original (G13, Redmi Note 13) para a leitura do cliente.
    texto = str(nome).strip()
    # Submarcas Xiaomi (Redmi/Poco/Mi) permanecem: elas diferenciam modelos.
    for alias in sorted(_todos_aliases_marca(), key=len, reverse=True):
        texto = re.sub(
            r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])",
            " ",
            texto,
            flags=re.IGNORECASE,
        )
    texto = _termos_corte_compat_regex().sub(" ", texto)
    # Variantes de "1ª linha" não são modelo e não podem poluir a lista.
    texto = re.sub(
        r"(?<![a-z0-9])1\s*[ªa]?\s*linha(?![a-z0-9])",
        " ",
        texto,
        flags=re.IGNORECASE,
    )
    return " ".join(texto.split()).strip(" /")


def _compatibilidades_do_row(row):
    """Compatibilidade lida somente do banco (produto unificado)."""
    nomes = []
    vistos = set()
    unificado = str(row.get("modelos_unificados") or "").strip()
    # Nenhuma lista do sistema, heurística de nome ou fonte externa entra aqui.
    # Se o banco não declarou compatibilidade, a resposta não inventa uma.
    for parte in unificado.split(" / "):
        nome = " ".join(parte.split()).upper()
        if not nome:
            continue
        chave = assinatura_modelo(nome)
        if not chave or chave in vistos:
            continue
        vistos.add(chave)
        nomes.append(nome)
    return nomes


_ROTULO_PARAR = {
    "china", "incel", "incell", "oled", "wefix", "original", "nacional",
    "premium", "prime", "gold", "vezr", "mecanic", "mechanic", "macaquinho",
    "vivid", "nn", "uuf", "com", "sem", "c", "s", "1a", "1",
    "preto", "preta", "branco", "branca", "azul", "verde", "vermelho",
    "rosa", "dourado", "prata", "roxo", "cinza", "borda",
}


def _prefixo_modelo_tela(row):
    """Modelo/geracao no inicio do rotulo, sem perder a qualidade simplificada."""
    nome = re.sub(r"(?i)^tela\s+", "", str(row.get("nome_produto") or "").strip())
    partes = []
    for token in nome.split():
        chave = token.split("/")[0].strip().lower().strip("([])")
        if not chave:
            continue
        if chave in _todos_aliases_marca():
            continue
        if chave in _ROTULO_PARAR:
            break
        if (
            re.search(r"\d", token)
            or (partes and len(chave) <= 4)
            or (not partes and re.fullmatch(r"[a-z]{1,4}\d{0,3}[a-z]{0,2}", chave))
        ):
            partes.append(token.strip())
            continue
        break
    return " ".join(partes)


def _qualidade_resumida(row, *, incluir_modelo_prefixo=True):
    """Rotulo comercial derivado da descricao e do nome da peca."""
    tipo = _tipo_categoria(row)
    texto_fisico = normalizar_base(
        " ".join(str(row.get(chave) or "") for chave in ("nome_produto", "descricao"))
    )
    texto_modelo = normalizar_base(str(row.get("modelo") or ""))
    texto_fisico = re.sub(r"(?<![a-z0-9])([cs])/a/ro", r"\1/aro", texto_fisico)
    texto_modelo = re.sub(r"(?<![a-z0-9])([cs])/a/ro", r"\1/aro", texto_modelo)
    texto = normalizar_base(f"{texto_fisico} {texto_modelo}")
    texto = re.sub(r"(?<![a-z0-9])([cs])/a/ro", r"\1/aro", texto)
    marcas = []
    padroes = [
        ("china", "CHINA"), ("incel", "INCEL"), ("incell", "INCELL"), ("oled", "OLED"),
        ("foxcoon", "FOXCOON"), ("foxcoom", "FOXCOOM"),
        ("foxconn", "FOXCONN"), ("foxxcon", "FOXXCON"), ("foxcon", "FOXCON"),
        ("wefix", "WEFIX"), ("original", "ORIGINAL"), ("nacional", "NACIONAL"),
        ("genuina", "GENUÍNA"), ("genuino", "GENUÍNA"),
        ("premium", "PREMIUM"), ("prime", "PRIME"), ("gold", "GOLD"),
        ("vezr", "VEZR"), ("mecanic", "MECANIC"), ("mechanic", "MECANIC"),
        ("macaquinho", "MACAQUINHO"), ("vivid", "VIVID"),
        ("nn", "NN"), ("hd", "HD"),
    ]
    if tipo == "tela":
        for pattern, label in ((r"\bdr[\s/]+fhd\b", "DR FHD"), (r"\bjk\b", "JK")):
            if re.search(pattern, texto_fisico):
                marcas.append(label)
    for token, rotulo in padroes:
        if rotulo not in marcas and re.search(
            rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", texto
        ):
            marcas.append(rotulo)

    tem_1linha = bool(re.search(r"(?<![a-z0-9])1a?\s*linha(?![a-z0-9])", texto))
    tem_ak = bool(re.search(r"(?<![a-z0-9])ak(?![a-z0-9])", texto))
    if tipo == "bateria":
        if tem_1linha:
            marcas.append("1 LINHA AK" if tem_ak else "1 LINHA")
        elif tem_ak:
            marcas.append("AK")
        from modules.atual_catalogo_painel import _variante_bateria
        variante = _variante_bateria(_peca_bateria(row), "")
        if variante is not None:
            _, flex, genuina = variante
            if flex:
                marcas.append(f"{flex.upper()} FLEX")
            if genuina is not None:
                marcas = [v for v in marcas if v != "GENUÍNA"]
                marcas.append("GENUÍNA" if genuina else "NÃO GENUÍNA")
    elif tem_1linha:
        marcas.append("1 LINHA")

    # Subplacas/dock sao identificadas pelo modelo que o cliente pediu; o nome
    # do fornecedor nunca entra no rotulo comercial dessas pecas.
    if tipo in {"dock", "subplaca"}:
        try:
            cabecalho = _cabecalho_front([row], mensagem=None)
        except Exception:
            cabecalho = ""
        return (
            cabecalho
            or str(row.get("modelo") or "").strip()
            or str(row.get("nome_produto") or "").strip()
            or "DOCK"
        )

    if tipo == "tela":
        def normalizar_aro(valor):
            valor = re.sub(r"\b([cs])/a\b", r"\1/aro", valor)
            return _ARO_COR.sub("c/aro ", valor) if not re.search(
                r"\b(?:sem |com |[cs][ /]?)aro\b", valor
            ) else valor
        texto_fisico = normalizar_aro(texto_fisico)
        texto_modelo = normalizar_aro(texto_modelo)

    # A compatibilidade PDM pode trazer um rótulo de aro desatualizado. Use
    # primeiro o texto físico do produto; consulte o modelo compatível somente
    # quando título/descrição não informarem acabamento.
    texto_acabamento = texto_fisico if re.search(
        r"(?<![a-z0-9])(c\s*/?\s*aro|s\s*/?\s*aro|com\s+aro|sem\s+aro)(?![a-z0-9])",
        texto_fisico,
    ) else texto_modelo
    texto_acabamento = re.sub(r"(?<![a-z0-9])([cs])/a/ro", r"\1/aro", texto_acabamento)
    acabamento = ""
    if re.search(r"(?<![a-z0-9])(c\s*/?\s*aro|com\s+aro)(?![a-z0-9])", texto_acabamento):
        acabamento = "C/ARO"
    elif re.search(r"(?<![a-z0-9])(s\s*/?\s*aro|sem\s+aro)(?![a-z0-9])", texto_acabamento):
        acabamento = "S/ARO"
    if "borda fina" in texto_acabamento:
        acabamento = f"{acabamento}/BORDA FINA" if acabamento else "BORDA FINA"
    elif "borda grossa" in texto_acabamento:
        acabamento = f"{acabamento}/BORDA GROSSA" if acabamento else "BORDA GROSSA"

    # A cor e parte da identidade comercial da tela: duas variantes com a
    # mesma qualidade/aro mas cores diferentes sao produtos diferentes.
    cores_encontradas = re.findall(
        r"(?<![a-z0-9])(preto|preta|branco|branca|azul escuro|azul|verde claro|"
        r"verde|vermelho|rosa|dourado|prata|roxo|cinza|marrom|amarelo)(?![a-z0-9])",
        texto_fisico, re.IGNORECASE,
    )
    rotulo_cor = ""
    if cores_encontradas:
        cor = cores_encontradas[-1].casefold()
        rotulo_cor = {
            "preta": "PRETO", "branca": "BRANCO", "vermelho": "VERMELHO",
            "azul escuro": "AZUL ESCURO", "verde claro": "VERDE CLARO",
        }.get(cor, cor.upper())

    partes = marcas + ([acabamento] if acabamento else [])
    if tipo == "tela":
        forma = formato_tela(row.get("nome_produto"), row.get("descricao"))
        if forma:
            partes.append(forma)
    if rotulo_cor and rotulo_cor not in partes:
        partes.append(rotulo_cor)
    if partes:
        rotulo = "/".join(partes)
        if tipo == "tela" and incluir_modelo_prefixo:
            prefixo = _prefixo_modelo_tela(row)
            if prefixo and not rotulo.upper().startswith(prefixo.upper()):
                rotulo = prefixo + " " + rotulo
        return rotulo
    if not incluir_modelo_prefixo:
        # The heading already identifies the requested product and model.
        # Returning the raw title here could expose secondary compatible models
        # (for example, "Tela Motorola Moto E7 Power * E7"). Recognized
        # quality, frame, and color attributes are retained above.
        return "Produto"
    return str(row.get("nome_produto") or row.get("modelo") or row.get("descricao") or "Produto").strip()


def _modelo_cabecalho_front(row):
    """Modelo solicitado em maiusculas, sem qualidade, aro ou marca generica."""
    texto = normalizar_base(str(row.get("modelo") or ""))
    texto = re.sub(r"(?<![a-z0-9])(?:c|s)\s*/?\s*aro(?![a-z0-9])", " ", texto, flags=re.I)
    termos = sorted(
        set(QUALIDADES) | set(CORES) | set(ATRIBUTOS_FRASE),
        key=len,
        reverse=True,
    )
    for termo in termos:
        texto = re.sub(
            r"(?<![a-z0-9])" + re.escape(normalizar_base(termo)) + r"(?![a-z0-9])",
            " ",
            texto,
            flags=re.I,
        )
    termos_tipo = set()
    for aliases in ALIASES_TIPO.values():
        termos_tipo.update(aliases)
    termos_tipo.update({"camera", "cameras", "cam", "frontal", "traseira"})
    for termo in sorted(termos_tipo, key=len, reverse=True):
        texto = re.sub(
            r"(?<![a-z0-9])" + re.escape(termo) + r"(?![a-z0-9])",
            " ",
            texto,
            flags=re.I,
        )
    # Marcas genericas saem; submarcas que fazem parte do modelo ficam.
    marcas = set()
    for alias in ALIASES_MARCA.get("motorola", set()):
        if alias != "moto":
            marcas.add(alias)
    for alias in ALIASES_MARCA.get("samsung", set()):
        if alias not in {"sm"}:
            marcas.add(alias)
    for marca in ("iphone", "xiaomi", "lg", "asus", "realme", "infinix", "nokia",
                  "lenovo", "philco", "huawei", "ipad", "multilaser", "oppo",
                  "positivo", "sony"):
        marcas.update(ALIASES_MARCA.get(marca, set()))
    for termo in sorted(marcas, key=len, reverse=True):
        texto = re.sub(
            r"(?<![a-z0-9])" + re.escape(normalizar_base(termo)) + r"(?![a-z0-9])",
            " ",
            texto,
            flags=re.I,
        )
    tokens = [token for token in re.split(r"[^a-z0-9]+", texto) if token]
    return " ".join(token.upper() for token in tokens)


def _codigo_fabricante_row(row):
    return str(row.get("manufacturer_code") or "").strip()


def _codigo_bateria_row(rows):
    codigos = []
    for row in rows or []:
        for chave in ("battery_model_code", "codigo_bateria", "descricao"):
            valor = str(row.get(chave) or "").strip()
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{1,23}", valor):
                codigos.append(valor.upper())
                break
    unicos = list(dict.fromkeys(codigos))
    return unicos[0] if len(unicos) == 1 else ""


def _normalizar_modelo_solicitado(mensagem):
    """Modelo canônico do que o cliente pediu, não do primeiro produto casado."""
    if not mensagem:
        return ""
    bruto_modelo = extrair_modelo_mensagem(mensagem)
    texto = canonizar_modelo(bruto_modelo)
    marca = detectar_marca_explicita(mensagem)
    # No cadastro legado, iPhone 5G/6G/7G/8G sao aliases dos iPhones 5/6/7/8.
    # Limitar a regra a 5-8 evita confundir "iPhone 12 5G" com um iPhone 12G.
    if marca == "iphone":
        m = re.search(r"(?i)\biphone\s+([5-8])\s*g\b", str(mensagem or ""))
        if m:
            texto = m.group(1)
        if re.search(r"(?i)\biphone\s+5se\s+2020\b", str(mensagem or "")):
            # 5SE 2020 e o alias comercial cadastrado para iPhone SE 2 (2020).
            # O indice preserva o ano como parte da assinatura explicita:
            # "iPhone SE 2 (2020)" -> "se2 2020".
            texto = "se2 2020"
    if marca == "motorola" and texto in EQUIVALENCIAS_MODELO:
        texto = EQUIVALENCIAS_MODELO[texto]
    # "iPhone 12" e "Xiaomi 13" chegam ao parser como somente "12"/"13".
    # A marca explícita do cliente precisa voltar ao cabeçalho.
    if re.fullmatch(r"\d{1,3}", texto) and marca in {"iphone", "xiaomi"}:
        texto = f"{marca} {texto}"
    # A marca NÃO entra na assinatura de busca: o índice do banco indexa o
    # modelo sem alias de marca. Ela é reposta somente no cabeçalho comercial.
    return texto


def _modelo_solicitado_front(mensagem):
    texto = _normalizar_modelo_solicitado(mensagem)
    rede_pedida = _rede_explicita_modelo(mensagem)
    if rede_pedida and not re.search(
        r"(?<![a-z0-9])" + re.escape(rede_pedida) + r"(?![a-z0-9])",
        texto,
    ):
        texto = f"{texto} {rede_pedida}"
    # canonizar_modelo cola prefixos comerciais: xiaomi13 -> "XIAOMI 13".
    for prefixo in ("xiaomi", "redmi", "poco", "iphone", "galaxy", "note", "mi"):
        texto = re.sub(
            rf"(?<![a-z0-9]){prefixo}(?=\d)", prefixo + " ", texto
        )
    tokens = [token for token in re.split(r"[^a-z0-9]+", texto) if token]
    modelo = " ".join(token.upper() for token in tokens)
    # Realme/Oppo precisam aparecer no cabeçalho, mas não podem entrar na
    # assinatura usada para localizar o produto no índice do banco.
    marca = detectar_marca_explicita(mensagem)
    if marca in {"realme", "oppo"} and modelo and not modelo.startswith(
        marca.upper() + " "
    ):
        modelo = f"{marca.upper()} {modelo}"
    return modelo


def _marca_corresponde(marca_detectada, marca_codigo):
    if not marca_detectada or not marca_codigo:
        return True
    if marca_detectada == marca_codigo:
        return True
    return (
        marca_detectada in ALIASES_MARCA.get(marca_codigo, set())
        or marca_codigo in ALIASES_MARCA.get(marca_detectada, set())
    )


def _codigo_modelo_solicitado(mensagem):
    """Código do fabricante do modelo pedido, com guarda de marca."""
    if not mensagem:
        return ""
    indice = carregar_indice()
    texto = _normalizar_modelo_solicitado(mensagem)
    if not texto:
        return ""
    candidatos = indice.get("codigos", {}).get(assinatura_modelo(texto)) or []
    if not candidatos:
        return ""
    marca = detectar_marca_explicita(mensagem)
    rede_pedida = _rede_explicita_modelo(mensagem)
    validos = []
    for candidato in candidatos:
        if not isinstance(candidato, dict):
            continue
        codigo = str(candidato.get("codigo") or "").strip()
        marca_codigo = str(candidato.get("marca") or "").strip()
        origem = str(candidato.get("origem") or "").strip().casefold()
        modelo_mapeado = str(candidato.get("modelo") or "")
        # Only the brand-qualified normalization inventory is authoritative
        # for a handset header. Generic lookup keys have no brand provenance.
        if origem != "inventory" or not codigo or not marca_codigo:
            continue
        if not _marca_corresponde(marca, marca_codigo):
            continue
        # The catalog search key intentionally collapses 4G/5G. Header codes
        # must still match the exact network variant the customer requested.
        if _rede_explicita_modelo(modelo_mapeado) != rede_pedida:
            continue
        validos.append((codigo, _marca_catalogo_canonica(marca_codigo)))

    codigos_unicos = {codigo for codigo, _marca in validos}
    marcas_unicas = {marca for _codigo, marca in validos}
    if len(codigos_unicos) == 1 and len(marcas_unicas) == 1:
        return next(iter(codigos_unicos))
    return ""


def _cabecalho_front(rows, mensagem=None):
    categoria = _tipo_categoria(rows[0]) if rows else ""
    modelo_solicitado = _modelo_solicitado_front(mensagem) if mensagem else ""
    modelo = modelo_solicitado
    if categoria == "bateria":
        codigo = _codigo_bateria_row(rows)
    else:
        codigo = _codigo_modelo_solicitado(mensagem) if mensagem else ""
    for row in rows:
        modelo = modelo or _modelo_cabecalho_front(row)
        # When the customer supplied a model, only the exact, brand-qualified
        # inventory lookup may add a handset code. A compatible product's
        # manufacturer_code can belong to a different model in a group.
        if categoria != "bateria" and not modelo_solicitado:
            codigo = codigo or _codigo_fabricante_row(row)
        if modelo and (codigo or categoria == "bateria"):
            break
    rotulo_categoria = ROTULOS_CATEGORIA.get(
        categoria,
        " ".join(categoria.split()).upper() if categoria else "PRODUTO",
    )
    if categoria == "tela" and _VIDRO_AVULSO.get():
        rotulo_categoria = "VIDRO"
    marca_detectada = detectar_marca_explicita(mensagem) if mensagem else None
    marca_por_modelo = normalizar_base(rows[0].get("marca") or "") if rows else ""
    marca_display = {
        "motorola": "MOTO", "samsung": "SAMSUNG", "iphone": "IPHONE",
        "xiaomi": "XIAOMI", "realme": "REALME", "oppo": "OPPO",
        "lg": "LG", "asus": "ASUS", "infinix": "INFINIX", "nokia": "NOKIA",
        "lenovo": "LENOVO", "huawei": "HUAWEI", "tablet samsung": "SAMSUNG",
    }.get(marca_detectada or marca_por_modelo, "")
    if modelo and marca_display and not modelo.upper().startswith(marca_display + " "):
        # MOTOROLA ? abreviado para MOTO conforme o padr?o solicitado.
        modelo = f"{marca_display} {modelo}"
    partes = [rotulo_categoria]
    if modelo:
        partes.append(modelo)
    if codigo:
        partes.append(f"({codigo})")
    return " ".join(partes)


def _separar_qualidade_aro(rotulo):
    """Divide o rótulo em (qualidade base, aro) para montar os pares."""
    texto = str(rotulo or "").strip()
    encontrado = re.search(
        r"(?<![a-z0-9])([cs])/aro(?:/[a-z ]+)?$",
        texto,
        flags=re.IGNORECASE,
    )
    if not encontrado:
        return texto, ""
    return texto[:encontrado.start()].strip(" /"), encontrado.group(1).upper()


def _sufixo_modelo_rotulo(row):
    """Sufixo comercial curto para distinguir produtos com mesmo preço."""
    texto = normalizar_base(str(row.get("nome_produto") or ""))
    texto = re.sub(r"(?i)^tela\s+", "", texto)
    for alias in sorted(_todos_aliases_marca(), key=len, reverse=True):
        texto = re.sub(
            r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])",
            " ",
            texto,
            flags=re.IGNORECASE,
        )
    texto = _termos_corte_compat_regex().sub(" ", texto)
    return " ".join(
        token.upper()
        for token in texto.split()
        if token in SUFIXOS_DERIVACAO
    )


def _linhas_resposta_reduzida(rows, abertura=None, mensagem=None):
    """Cabeçalho pela solicitação + pares C/ARO e S/ARO por qualidade."""
    linhas = [_cabecalho_front(rows, mensagem=mensagem), ""]

    # O bot não publica compatibilidade derivada de listas externas. Atendimento,
    # captura de pistas e perguntas continuam lendo somente o banco (índice
    # carregado de catalog.v_bot_products_live + funções catalog.*).
    grupos = {}
    for row in rows:
        chave_grupo = (_rede_produto_linha(row), str(row.get("produto_grupo") or id(row)))
        grupos.setdefault(chave_grupo, []).append(row)

    # Cada grupo comercial mantém um único cabeçalho; o acabamento passa a
    # aparecer em cada linha de qualidade, permitindo o par com aro / sem aro.
    por_prefixo = {}
    for grupo_rows in grupos.values():
        prefixo = re.sub(
            r"\s*\([^)]*\)\s*$",
            "",
            _cabecalho_front(grupo_rows, mensagem=mensagem),
        )
        por_prefixo.setdefault(prefixo.strip(), []).extend(grupo_rows)

    vistos = set()
    for prefixo, grupo_rows in por_prefixo.items():
        pares = {}
        ordem_qualidades = []
        ofertas = []
        for row in grupo_rows:
            preco = row.get("preco")
            if preco is None or not _esta_disponivel(row):
                continue
            # The heading identifies the exact requested model. Do not copy
            # compatible model names from the product title into the offer.
            rotulo = _qualidade_resumida(row, incluir_modelo_prefixo=False)
            base, aro = _separar_qualidade_aro(rotulo)
            # Collapse only records with an explicit shared product identity.
            # Similar labels/prices alone are not evidence of the same piece.
            identidade = next(
                (
                    campo + ":" + str(row.get(campo)).casefold()
                    for campo in (
                        "produto_grupo", "id", "product_code", "codigo", "sku"
                    )
                    if row.get(campo) not in (None, "")
                ),
                "row:" + str(id(row)),
            )
            # Ofertas de bateria indistinguiveis para este modelo aparecem
            # uma vez. A identidade e o estoque de cada cadastro sao preservados.
            if _tipo_categoria(row) == "bateria":
                identidade = "bateria"
            chave = (prefixo, base.casefold(), aro, rotulo.casefold(), str(preco), identidade)
            if chave in vistos:
                continue
            vistos.add(chave)
            ofertas.append({
                "base": base,
                "aro": aro,
                "preco": preco,
                "rotulo": rotulo,
                "chave_rotulo": (base.casefold(), aro, rotulo.casefold(), str(preco)),
                # product_code is the stable catalog ID; manufacturer/model
                # codes are never exposed as offer suffixes.
                "codigo": str(row.get("product_code") or "").strip(),
            })

        frequencia_rotulos = {}
        frequencia_codigos = {}
        for oferta in ofertas:
            chave_rotulo = oferta["chave_rotulo"]
            frequencia_rotulos[chave_rotulo] = frequencia_rotulos.get(chave_rotulo, 0) + 1
            codigo = oferta["codigo"]
            if codigo:
                chave_codigo = codigo.casefold()
                frequencia_codigos[chave_codigo] = frequencia_codigos.get(chave_codigo, 0) + 1

        ordens_rotulos = {}
        for oferta in ofertas:
            base = oferta["base"]
            aro = oferta["aro"]
            preco = oferta["preco"]
            rotulo_exibicao = oferta["rotulo"]
            if frequencia_rotulos[oferta["chave_rotulo"]] > 1:
                chave_rotulo = oferta["chave_rotulo"]
                ordens_rotulos[chave_rotulo] = ordens_rotulos.get(chave_rotulo, 0) + 1
                rotulo_exibicao += f" (opção {ordens_rotulos[chave_rotulo]})"
            if base not in pares:
                pares[base] = {"C": [], "S": [], "": []}
                ordem_qualidades.append(base)
            pares[base][aro].append(f"* {rotulo_exibicao} - {formatar_preco(preco)}")

        itens = []
        for base in ordem_qualidades:
            # A qualidade com aro vem primeiro; a sem aro fica logo abaixo.
            # Se só uma variante existe, ela é exibida sozinha.
            itens.extend(pares[base]["C"])
            itens.extend(pares[base]["S"])
            itens.extend(pares[base][""])
        if not itens:
            continue
        # Evita cabeçalho repetido: se o prefixo do grupo é o mesmo do
        # cabeçalho principal (sem código), não repete a linha.
        cabecalho_principal = re.sub(
            r"\s*\([^)]*\)\s*$", "", linhas[0]
        ).strip().casefold()
        if prefixo.strip().casefold() != cabecalho_principal:
            linhas.append(prefixo)
        linhas.extend(itens)

    while len(linhas) > 1 and linhas[-1] == "":
        linhas.pop()
    linhas.extend(["", promocao_atual()])
    return linhas


def _prefixo_familia_consulta(mensagem):
    """Prefixo do modelo pedido, usado para separar familia e variante."""
    try:
        prefixo = _prefixo_modelo_tela({"nome_produto": str(mensagem or "")})
    except Exception:
        return ""
    return re.sub(r"[^a-z0-9]", "", prefixo.casefold())


def _rotulo_normalizado_familia(row):
    try:
        rotulo = _qualidade_resumida(row)
    except Exception:
        rotulo = ""
    modelo = str(row.get("modelo") or "")
    return re.sub(r"[^a-z0-9]", "", f"{rotulo} {modelo}".casefold())


def _assinatura_exata_consulta(mensagem):
    """Assinatura canonica do pedido, sem abrir variantes por sufixo."""
    try:
        return assinatura_modelo(_normalizar_modelo_solicitado(mensagem or ""))
    except Exception:
        return ""


def _chaves_row_catalogo(row):
    """Chaves estaveis da linha do catalogo para correspondencia exata."""
    row = row or {}
    chaves = set()
    for valor in (row.get("id"), row.get("product_code"), row.get("codigo")):
        if valor:
            chaves.add(str(valor).casefold())
    nome = str(row.get("nome_produto") or row.get("name") or "").strip().casefold()
    if nome:
        chaves.add("nome:" + nome)
    return chaves


def _chave_dedup_row(row):
    """Uma chave por produto fisico, mesmo com varios modelos compativeis."""
    for campo in ("id", "product_code", "codigo"):
        valor = (row or {}).get(campo)
        if valor:
            return campo + ":" + str(valor).casefold()
    nome = str((row or {}).get("nome_produto") or (row or {}).get("name") or "").strip().casefold()
    return "nome:" + nome


def _chaves_assinatura_exata(assinatura):
    """Chaves de todas as linhas indexadas exatamente sob a assinatura.

    O indice registra uma entrada por par (produto, modelo compativel).
    Uma tela fisica compativel com varios modelos aparece em todas as
    assinaturas correspondentes, sem inferencia por prefixo ou sufixo.
    """
    if not assinatura:
        return set()
    chaves = set()
    for entry in (carregar_indice() or {}).get("entries", []):
        if str(entry.get("assinatura") or "") != assinatura:
            continue
        chaves.update(_chaves_row_catalogo(entry.get("row") or {}))
    return chaves


def _filtrar_rows_assinatura_exata(rows, mensagem):
    """Mantem somente produtos da assinatura exata pedida.

    Substitui a antiga correspondencia por substring, que misturava familias
    e variantes (e6 -> e6i, xs -> xs max, c75 -> c75x). Produtos fisicos
    repetidos por compatibilidade aparecem uma unica vez.
    """
    assinatura = _assinatura_exata_consulta(mensagem)
    if not assinatura:
        return list(rows or [])
    permitidas = _chaves_assinatura_exata(assinatura)
    if not permitidas:
        return []
    filtradas = []
    vistas = set()
    for row in rows or []:
        if not _chaves_row_catalogo(row).intersection(permitidas):
            continue
        chave = _chave_dedup_row(row)
        if chave in vistas:
            continue
        vistas.add(chave)
        filtradas.append(row)
    return filtradas


def _eh_variacao_maior_iphone_xs(row):
    """Detecta XS Max mesmo quando a linha de produto omite a marca no campo modelo."""
    texto = normalizar_base(" ".join(
        str((row or {}).get(chave) or "")
        for chave in ("name", "nome_produto", "modelo", "descricao")
    ))
    return bool(re.search(r"(?<![a-z0-9])xs\s+max(?![a-z0-9])", texto))


def montar_resposta_produtos(rows, mensagem_original):
    escolhidos, abertura = _selecionar_rows_consulta(
        rows,
        mensagem_original,
    )

    # Regra de familia exata (01/12/2026): familias nao se misturam com
    # variantes. O filtro usa a assinatura canonica do indice, que ja inclui
    # as compatibilidades declaradas no banco para cada modelo.
    escolhidos = _filtrar_rows_assinatura_exata(escolhidos, mensagem_original)

    if not escolhidos:
        return ATUAL_FALLBACK

    if abertura == "Não tem":
        return ATUAL_FALLBACK

    rede = _rede_produto_linha

    # Regra comercial: somente produtos marcados como DISPONÍVEL são
    # respondidos pelo bot, em qualquer categoria. A CONFIRMAR e
    # INDISPONÍVEL não viram opção de compra (quando não há disponível, a
    # seleção anterior já devolve "Não tem").
    exibidos = [row for row in escolhidos if _esta_disponivel(row)]
    if not exibidos:
        return ATUAL_FALLBACK

    # Exibição comercial padronizada: primeiro 4G, depois 5G.
    ordenados = sorted(
        exibidos,
        # Modelos sem anotacao de rede (ex.: A54 INCEL) sao a variante basica
        # e devem vir antes dos modelos explicitamente 5G.
        key=lambda row: (1 if rede(row) == "5g" else 0),
    )
    return "\n".join(_linhas_resposta_reduzida(ordenados, mensagem=mensagem_original))


def _resposta_nao_encontrado(tipo, marca, modelo):
    # O catálogo não publica mensagens de erro próprias para o cliente.
    # Toda ausência de resposta segura usa o único fallback autorizado.
    return ATUAL_FALLBACK


# ---------------------------------------------------------------------------
# Resolução dinâmica de ambiguidades.
# ---------------------------------------------------------------------------

def _entries_exatas(assinatura, tipo=None, marca=None):
    indice = carregar_indice()
    retorno = []

    for entry in indice["entries"]:
        if entry["assinatura"] != assinatura:
            continue
        if tipo and not _tipo_compativel(entry["tipo"], tipo):
            continue
        if marca and entry["marca"] != marca:
            continue
        retorno.append(entry)

    return retorno


def _assinatura_sem_submarca_xiaomi(assinatura):
    """Retorna uma raiz de descoberta sem perder a identidade exata."""
    texto = canonizar_modelo(assinatura)

    for submarca in sorted(SUBMARCAS_XIAOMI, key=len, reverse=True):
        if texto == submarca:
            return ""
        if texto.startswith(submarca + " "):
            return texto[len(submarca):].strip()
        if texto.startswith(submarca) and len(texto) > len(submarca):
            proximo = texto[len(submarca)]
            if proximo.isdigit():
                return texto[len(submarca):].strip()

    return texto


def _entries_xiaomi_por_raiz(assinatura, tipo=None):
    """Localiza linhas Xiaomi parecidas somente para pedir a pista faltante."""
    raiz = _assinatura_sem_submarca_xiaomi(assinatura)
    if not raiz:
        return []

    indice = carregar_indice()
    retorno = []
    for entry in indice["entries"]:
        if entry["marca"] != "xiaomi":
            continue
        if tipo and not _tipo_compativel(entry["tipo"], tipo):
            continue
        if _assinatura_sem_submarca_xiaomi(entry["assinatura"]) != raiz:
            continue
        retorno.append(entry)
    return retorno


def _entries_xiaomi_por_familia(assinatura, tipo=None):
    """Resolve nomes comerciais incompletos sem misturar fabricantes.

    A planilha possui registros como ``M4 Pro 5G`` e ``Poco M4 Pro 4G``;
    clientes também costumam escrever apenas ``M4 Pro``. O indice exato
    preserva Poco/Redmi para evitar colisões, mas esta ponte controlada só é
    usada quando a consulta não informa uma submarca e todos os candidatos
    pertencem à Xiaomi.
    """
    consulta = canonizar_modelo(assinatura)
    consulta = re.sub(r"(?:^|\s)(?:4g|5g)(?=$|\s)", " ", consulta)
    consulta = re.sub(r"\s+", " ", consulta).strip()

    if not consulta or consulta.startswith(("poco ", "redmi ", "mi ")):
        return []

    candidatos = []
    for entry in carregar_indice()["entries"]:
        if entry["marca"] != "xiaomi":
            continue
        if tipo and not _tipo_compativel(entry["tipo"], tipo):
            continue

        identidade = canonizar_modelo(entry["assinatura"])
        identidade = re.sub(r"^poco\s+", "", identidade)
        identidade = re.sub(r"(?:^|\s)(?:4g|5g)(?=$|\s)", " ", identidade)
        identidade = re.sub(r"\s+", " ", identidade).strip()

        if identidade == consulta:
            candidatos.append(entry)

    return candidatos


def _entries_xiaomi_por_abreviacao(assinatura, tipo=None):
    """Encontra um nome Xiaomi abreviado somente para pedir confirmacao.

    Exemplos: "Redmi 12S" pode apontar para o nome cadastrado "Note 12S";
    "Xiaomi 9S" pode apontar para "Note 9S". Essa ponte nunca responde com
    produto/preco sem que a pessoa confirme o nome completo.
    """
    consulta = canonizar_modelo(assinatura)
    alvo = None

    if consulta.startswith("redmi") and not consulta.startswith("redmi note"):
        restante = consulta[len("redmi"):].strip()
        if restante and re.search(r"\d", restante):
            alvo = "note" + restante
    elif re.fullmatch(r"\d+[a-z]", consulta):
        # ``Xiaomi 9S`` e uma abreviacao plausivel de Note 9S; um numero
        # isolado como ``Xiaomi 13`` tambem pode ser a linha flagship Xiaomi
        # 13, entao nao se deve sugerir Redmi Note 13 automaticamente.
        alvo = "note" + consulta

    if not alvo:
        return []

    return [
        entry
        for entry in carregar_indice()["entries"]
        if entry["marca"] == "xiaomi"
        and _tipo_compativel(entry["tipo"], tipo)
        and entry["assinatura"] == alvo
    ]


def _entries_xiaomi_por_submarca(assinatura, tipo=None):
    """Une a submarca informada ao cadastro equivalente sem prefixo.

    Algumas linhas da planilha registram o mesmo aparelho como ``Poco X5
    Pro`` e outras somente como ``X5 Pro``. A consulta precisa aceitar as duas
    formas, mas nunca pode transformar Redmi, Poco e Mi em uma mesma
    identidade. Por isso só removemos a submarca explicitamente informada e
    aceitamos a forma sem prefixo; outras submarcas continuam separadas.
    """
    consulta = canonizar_modelo(assinatura)
    submarca = next(
        (
            prefixo
            for prefixo in sorted(SUBMARCAS_XIAOMI, key=len, reverse=True)
            if consulta == prefixo or consulta.startswith(prefixo + " ")
        ),
        None,
    )
    if not submarca:
        return []

    raiz = consulta[len(submarca):].strip()
    if not raiz:
        return []

    retorno = []
    for entry in carregar_indice()["entries"]:
        if entry["marca"] != "xiaomi":
            continue
        if tipo and not _tipo_compativel(entry["tipo"], tipo):
            continue

        identidade = canonizar_modelo(entry["assinatura"])
        if identidade == consulta or identidade == raiz:
            retorno.append(entry)

    return retorno


def _rotulo_modelo_candidato(marca, assinatura):
    modelo = formatar_modelo(assinatura)
    if marca == "xiaomi":
        identidade = canonizar_modelo(assinatura)
        if identidade.startswith("note"):
            return f"Redmi {modelo}"
        return modelo
    return f"{nome_marca(marca)} {modelo}".strip()


def _pedir_confirmacao_modelo(
    chat_id,
    contexto,
    tipo,
    marca_atual,
    assinatura,
    modelo_exibicao,
    mensagem_original,
    entries,
):
    """Persiste uma unica escolha oficial ou variantes exatas do catalogo."""
    marcas = {entry["marca"] for entry in entries}
    if marca_atual:
        marcas = {marca_atual} if marca_atual in marcas else set()
    if len(marcas) != 1:
        return None

    marca = next(iter(marcas))
    identidades = sorted({entry["assinatura"] for entry in entries})
    if not identidades:
        return None

    contexto["tipo"] = tipo
    contexto["marca"] = marca
    contexto["modelo"] = assinatura
    contexto["modelo_base_variante"] = assinatura
    contexto["variantes_candidatas"] = identidades
    contexto["modelo_chave_pendente"] = assinatura
    contexto["modelo_exibicao_pendente"] = modelo_exibicao
    contexto["mensagem_consulta_pendente"] = mensagem_original
    contexto["aguardando"] = "modelo_variante_catalogo"
    _salvar(chat_id, contexto)

    rotulos = [_rotulo_modelo_candidato(marca, item) for item in identidades]
    resposta = (
        f"Você quis dizer {rotulos[0]}, amg?"
        if len(rotulos) == 1
        else f"Seria {_juntar_opcoes(rotulos)}, amg?"
    )
    return {
        "consumido": True,
        "acao": "confirmar_modelo_variante",
        "resposta": resposta,
        "tipo": tipo,
        "marca": marca,
        "modelo": assinatura,
        "resultados": [],
        "humano": False,
    }


def _parece_mensagem_de_pedido(mensagem):
    texto = normalizar_base(mensagem)
    return any(termo in texto for termo in PALAVRAS_PEDIDO)


def _somente_numero(mensagem):
    return bool(re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*", str(mensagem or "")))


def _limpar_estado_consulta(contexto):
    for chave in (
        "tipo", "marca", "modelo", "mensagem_base", "opcoes",
        "ultimas_opcoes_orcamento", "opcao_selecionada", "produto_em_foco",
        "hipotese_marca", "hipotese_modelo", "marcas_candidatas",
        "modelo_chave_pendente", "modelo_exibicao_pendente",
        "mensagem_consulta_pendente", "tipos_candidatos",
        "variantes_candidatas", "modelo_base_variante",
    ):
        if chave in {"opcoes", "ultimas_opcoes_orcamento", "marcas_candidatas", "tipos_candidatos", "variantes_candidatas"}:
            contexto[chave] = []
        else:
            contexto[chave] = None

    contexto["aguardando"] = None


def _salvar(chat_id, contexto):
    if chat_id:
        salvar_contexto(chat_id, contexto)


def _assinaturas_texto_produto(texto):
    """Identidades canônicas presentes em modelo/descrição do produto."""
    limpo = _termos_corte_compat_regex().sub(" ", str(texto or ""))
    tokens = limpo.split()
    vistas = set()
    for tamanho in range(1, min(4, len(tokens)) + 1):
        for inicio in range(len(tokens) - tamanho + 1):
            assinatura = assinatura_modelo(
                " ".join(tokens[inicio:inicio + tamanho])
            )
            if assinatura:
                vistas.add(assinatura)
    return vistas


def _rede_produto_linha(row):
    """Geração declarada no proprio produto (nao na compatibilidade)."""
    variantes = set()
    for chave in ("descricao", "nome_produto", "modelo"):
        texto = str(row.get(chave) or "")
        variantes.update(
            valor.lower()
            for valor in re.findall(
                r"(?<![a-z0-9])([45]g)(?![a-z0-9])",
                texto,
                re.IGNORECASE,
            )
        )
    return next(iter(variantes)) if len(variantes) == 1 else ""


def _rede_modelo_estruturado_produto(row):
    """Network variant from structured model fields, excluding display title."""
    variantes_por_campo = {}
    for chave in ("modelo", "descricao"):
        variantes_por_campo[chave] = {
            valor.lower()
            for valor in re.findall(
                r"(?<![a-z0-9])([45]g)(?![a-z0-9])",
                str((row or {}).get(chave) or ""),
                re.IGNORECASE,
            )
        }
    variantes = set().union(*variantes_por_campo.values())
    if len(variantes) > 1:
        campo_pareado = any(
            conjunto == {"4g", "5g"}
            and re.search(
                r"(?<![a-z0-9])(?:4g\s*/\s*5g|5g\s*/\s*4g|4g\s+5g|5g\s+4g)(?![a-z0-9])",
                str((row or {}).get(chave) or ""),
                re.IGNORECASE,
            )
            for chave, conjunto in variantes_por_campo.items()
        )
        somente_pareado_ou_neutro = all(
            not conjunto or conjunto == {"4g", "5g"}
            for conjunto in variantes_por_campo.values()
        )
        if campo_pareado and somente_pareado_ou_neutro:
            return ""
        return "__rede_conflitante__"
    return next(iter(variantes)) if variantes else ""


def _assinaturas_variantes_sem_sufixo(assinatura, mensagem):
    """Never expand an exact family request into a suffix or year variant."""
    return set()


def _posicoes_tokens_modelo_no_titulo(tokens_titulo, tokens_modelo):
    """Find model token sequences in product titles, allowing part attributes between tokens."""
    return [
        inicio
        for inicio, _ in _matches_tokens_modelo_no_titulo(tokens_titulo, tokens_modelo)
    ]


def _matches_tokens_modelo_no_titulo(tokens_titulo, tokens_modelo):
    """Return contiguous start/end positions for model tokens in a product title."""
    posicoes = []
    for inicio, token in enumerate(tokens_titulo):
        if token != tokens_modelo[0]:
            continue
        fim = inicio + len(tokens_modelo)
        if tokens_titulo[inicio:fim] == tokens_modelo:
            posicoes.append((inicio, fim))
    return posicoes


def _assinatura_familia_modelo(modelo):
    assinatura = assinatura_modelo(modelo)
    rede = _rede_explicita_modelo(modelo)
    iphone_5g_legacy = bool(
        detectar_marca_explicita(modelo) == "iphone"
        and re.search(
            r"(?<![a-z0-9])iphone\s+5g(?![a-z0-9])",
            canonizar_modelo(modelo),
        )
    )
    if rede and not iphone_5g_legacy and not assinatura.endswith(" " + rede):
        assinatura = f"{assinatura} {rede}".strip()
    return assinatura


def _raiz_sufixo_letra_compacta(assinatura):
    """Split compact sibling names such as A52/A52s or C75/C75x."""
    partes = str(assinatura or "").split()
    if not partes:
        return ""
    rede = partes[-1] if partes[-1] in {"4g", "5g"} else ""
    partes_modelo = partes[:-1] if rede else partes
    if not partes_modelo:
        return ""
    match = re.fullmatch(r"([a-z]+\d+)([a-z])", partes_modelo[-1])
    if not match:
        return ""
    raiz = partes_modelo[:-1] + [match.group(1)]
    if rede:
        raiz.append(rede)
    return " ".join(raiz)


def _familia_primaria_produto(row):
    """Identify the family named by a title; leave explicitly shared titles neutral."""
    row = row or {}
    marca = normalizar_base(row.get("marca") or row.get("brand") or "")
    modelos = _modelos_compatibilidades_segmentadas(
        str(row.get("compatibilidades") or ""), marca
    )
    assinaturas_vinculadas = set()
    anos = {str(ano) for ano in range(2019, 2031)}
    sufixos_familia = sorted(
        SUFIXOS_DERIVACAO | {"4g", "5g"} | anos,
        key=lambda sufixo: (len(sufixo.split()), len(sufixo)),
        reverse=True,
    )
    assinaturas_compativeis = []
    for modelo in modelos:
        assinatura = _assinatura_familia_modelo(modelo)
        if assinatura:
            assinaturas_vinculadas.add(assinatura)
            assinaturas_compativeis.append(assinatura)

    def analisar_texto(titulo):
        tokens_titulo = canonizar_modelo(str(titulo).replace("/", " ")).split()
        if not tokens_titulo:
            return None
        posicoes_por_assinatura = {}

        # Catalogue titles often abbreviate one shared SKU as "G50 4G/5G".
        # Canonicalization turns the slash into adjacent tokens, so preserve
        # both explicitly named network variants as a shared identity.
        for assinatura in assinaturas_compativeis:
            if not assinatura.endswith((" 4g", " 5g")):
                continue
            base = assinatura.rsplit(" ", 1)[0]
            for inicio, fim in _matches_tokens_modelo_no_titulo(
                tokens_titulo, base.split()
            ):
                redes = tokens_titulo[fim:fim + 2]
                if redes in (["4g", "5g"], ["5g", "4g"]):
                    posicoes_por_assinatura.setdefault(
                        f"{base} 4g", set()
                    ).add(inicio)
                    posicoes_por_assinatura.setdefault(
                        f"{base} 5g", set()
                    ).add(inicio)

        for assinatura in assinaturas_compativeis:
            tokens_modelo = assinatura.split()
            if not tokens_modelo:
                continue
            matches = _matches_tokens_modelo_no_titulo(tokens_titulo, tokens_modelo)
            for inicio, fim in matches:
                posicoes_por_assinatura.setdefault(assinatura, set()).add(inicio)
                for sufixo in sufixos_familia:
                    tokens_sufixo = sufixo.split()
                    if (
                        _rede_explicita_modelo(assinatura)
                        and sufixo in {"4g", "5g"}
                    ):
                        continue
                    if tokens_titulo[fim:fim + len(tokens_sufixo)] == tokens_sufixo:
                        derivada = f"{assinatura} {sufixo}".strip()
                        posicoes_por_assinatura.setdefault(derivada, set()).add(inicio)
                        break

            # Detect a title that names a sibling while this DB link names its
            # base/ancestor, e.g. title E7 Power linked only to E7, or A52s
            # linked only to A52. The suffix must be adjacent to the model.
            raiz_compacta = _raiz_sufixo_letra_compacta(assinatura)
            if raiz_compacta:
                for inicio, _ in _matches_tokens_modelo_no_titulo(
                    tokens_titulo, raiz_compacta.split()
                ):
                    posicoes_por_assinatura.setdefault(raiz_compacta, set()).add(inicio)
            else:
                partes = assinatura.split()
                rede_assinatura = (
                    partes[-1]
                    if partes and partes[-1] in {"4g", "5g"}
                    else ""
                )
                partes_modelo = partes[:-1] if rede_assinatura else partes
                token_raiz = partes_modelo[-1] if partes_modelo else ""
                if re.fullmatch(r"[a-z]+\d+", token_raiz):
                    prefixo = partes_modelo[:-1]
                    for indice, token in enumerate(tokens_titulo):
                        raiz_token = _raiz_sufixo_letra_compacta(token)
                        if raiz_token != token_raiz:
                            continue
                        if prefixo and tokens_titulo[max(0, indice-len(prefixo)):indice] != prefixo:
                            continue
                        if (
                            rede_assinatura
                            and tokens_titulo[indice + 1:indice + 2]
                            != [rede_assinatura]
                        ):
                            continue
                        inicio = indice - len(prefixo)
                        posicoes_por_assinatura.setdefault(
                            " ".join(
                                prefixo + [token]
                                + ([rede_assinatura] if rede_assinatura else [])
                            ).strip(),
                            set(),
                        ).add(inicio)

            assinatura_sufixada = next(
                (
                    sufixo
                    for sufixo in sufixos_familia
                    if assinatura.endswith(" " + sufixo)
                ),
                None,
            )
            if assinatura_sufixada:
                base = assinatura[:-(len(assinatura_sufixada) + 1)].strip()
                for inicio, fim in _matches_tokens_modelo_no_titulo(
                    tokens_titulo, base.split()
                ):
                    # If the title explicitly names another sibling, record
                    # that sibling instead of collapsing it to the base.
                    sufixo_titulo = next(
                        (
                            sufixo
                            for sufixo in sufixos_familia
                            if tokens_titulo[fim:fim + len(sufixo.split())]
                            == sufixo.split()
                        ),
                        None,
                    )
                    familia = (
                        f"{base} {sufixo_titulo}".strip()
                        if sufixo_titulo
                        else base
                    )
                    posicoes_por_assinatura.setdefault(familia, set()).add(inicio)

        # A base E7 also matches E7 in E7 Power. At the same start position,
        # keep only the longer family; a separate mention remains detectable.
        for assinatura in list(posicoes_por_assinatura):
            for assinatura_longa, posicoes_longas in posicoes_por_assinatura.items():
                if assinatura_longa.startswith(assinatura + " "):
                    posicoes_por_assinatura[assinatura].difference_update(posicoes_longas)
            if not posicoes_por_assinatura[assinatura]:
                del posicoes_por_assinatura[assinatura]

        if not posicoes_por_assinatura:
            return None
        familias_no_titulo = set(posicoes_por_assinatura)
        if len(familias_no_titulo) > 1:
            if familias_no_titulo.issubset(assinaturas_vinculadas):
                return ""
            return "__familia_conflitante__"
        return next(iter(familias_no_titulo))

    # Check every family-bearing field. A generic display name may rely on
    # structured fields, but contradictory model/description values must fail
    # closed instead of being hidden by whichever field happens to be first.
    analises = {}
    for campo in ("nome_produto", "name", "modelo", "descricao"):
        texto = str(row.get(campo) or "").strip()
        if not texto:
            continue
        familia = analisar_texto(texto)
        if familia is not None:
            analises[campo] = familia

    familias_explicitas = {
        familia
        for familia in analises.values()
        if familia and familia != "__familia_conflitante__"
    }
    if "__familia_conflitante__" in analises.values():
        return "__familia_conflitante__"

    def raiz_rede(familia):
        match = re.fullmatch(r"(.+?)\s+(4g|5g)", familia)
        return (match.group(1), match.group(2)) if match else (familia, "")

    def campos_coerentes(familia_a, familia_b):
        if familia_a == familia_b:
            return True
        raiz_a, rede_a = raiz_rede(familia_a)
        raiz_b, rede_b = raiz_rede(familia_b)
        redes_vinculadas = {
            rede
            for vinculada in assinaturas_vinculadas
            if (rede := _rede_explicita_modelo(vinculada))
        }
        variantes_vinculadas = {
            canonizar_modelo(vinculada)
            for vinculada in assinaturas_vinculadas
        }
        variantes_compartilhadas = (
            familia_a in variantes_vinculadas
            and familia_b in variantes_vinculadas
            and len(variantes_vinculadas) > 1
        )
        redes_compartilhadas = (
            {"4g", "5g"}.issubset(redes_vinculadas)
            or variantes_compartilhadas
        )
        # A generic G50 field can coexist with a network-specific field only
        # when the database explicitly declares one SKU for both networks.
        return (
            raiz_a == raiz_b
            and (not rede_a or not rede_b)
            and redes_compartilhadas
        )

    familias_lista = list(familias_explicitas)
    if any(
        not campos_coerentes(familias_lista[i], familias_lista[j])
        for i in range(len(familias_lista))
        for j in range(i + 1, len(familias_lista))
    ):
        return "__familia_conflitante__"

    # An explicitly multi-family title stays neutral when its structured
    # fields are consistent; otherwise use the first specific field.
    if analises.get("nome_produto") == "":
        return ""
    if analises.get("name") == "":
        return ""
    for campo in ("nome_produto", "name", "modelo", "descricao"):
        familia = analises.get(campo)
        if familia is not None:
            return familia
    return ""


def _familias_vinculadas_produto(row):
    row = row or {}
    marca = normalizar_base(row.get("marca") or row.get("brand") or "")
    return {
        assinatura
        for modelo in _modelos_compatibilidades_segmentadas(
            str(row.get("compatibilidades") or ""), marca
        )
        if (assinatura := _assinatura_familia_modelo(modelo))
    }


def _variantes_rede_distintas(entries, assinatura):
    """Find separate 4G/5G product records for the exact requested family."""
    raiz = assinatura_modelo(assinatura)
    redes_por_produto = {}

    for entry in entries or []:
        row = (entry or {}).get("row") or {}
        product_id = row.get("id")
        if product_id is None:
            product_id = entry.get("product_id") or entry.get("id")
        chave = str(product_id) if product_id is not None else ("obj", id(row or entry))

        familia = _familia_primaria_produto(row)
        if familia == "__familia_conflitante__":
            continue
        familia_base = assinatura_modelo(familia) if familia else ""
        rede_familia = _rede_explicita_modelo(familia)

        if familia_base != raiz:
            continue
        if rede_familia in {"4g", "5g"}:
            redes_por_produto.setdefault(chave, set()).add(rede_familia)
            continue

        # A neutral product explicitly linked to both network versions is one
        # shared SKU. Count it on both branches so the selected branch can show
        # it once alongside that network's dedicated SKU, if any.
        redes_vinculadas = {
            _rede_explicita_modelo(modelo)
            for modelo in _familias_vinculadas_produto(row)
            if assinatura_modelo(modelo) == raiz
        }
        redes_vinculadas.intersection_update({"4g", "5g"})
        if redes_vinculadas == {"4g", "5g"}:
            redes_por_produto.setdefault(chave, set()).update(redes_vinculadas)

    ids_por_rede = {
        rede: {
            product_id
            for product_id, redes in redes_por_produto.items()
            if rede in redes
        }
        for rede in ("4g", "5g")
    }
    if not all(ids_por_rede.values()):
        return []
    # Shared SKUs can coexist with network-specific products. Ask for the
    # network only when each side also has a dedicated SKU; after the choice,
    # the exact-network filter keeps the shared SKU plus that side's SKU.
    ids_compartilhados = ids_por_rede["4g"].intersection(ids_por_rede["5g"])
    if not (
        ids_por_rede["4g"] - ids_compartilhados
        and ids_por_rede["5g"] - ids_compartilhados
    ):
        return []
    return ["4g", "5g"]


def _filtrar_rows_modelo_pedido(rows, mensagem):
    """Mostra somente produtos cujo vínculo no banco atende ao modelo pedido.

    Nenhuma heurística sobre nome/modelo/descrição participa desta decisão:
    a lista de compatíveis vem de catalog.produto_unificado_dados() e da
    compatibilidade resolvida, ambas lidas do banco. Assim uma frontal
    cadastrada como "G34" também atende G45/G53 quando o banco declara o
    vínculo, inclusive na variante C/ARO.
    """
    pedido = list(rows or [])
    assinatura = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))
    if not assinatura or not pedido:
        return []
    # Regra de familia exata (01/12/2026): sufixos derivados (plus, max,
    # pro, fe, ...) e anos nao abrem variantes. A compatibilidade real
    # continua sendo respeitada pelos vinculos de product_device_models.
    assinaturas_alvo = {assinatura}
    pedido_rede = _rede_explicita_modelo(mensagem)
    diretos = []
    marca_solicitada = detectar_marca_explicita(mensagem)
    for row in pedido:
        if pedido_rede:
            rede_produto = _rede_produto_linha(row)
            rede_estruturada = _rede_modelo_estruturado_produto(row)
            if rede_estruturada == "__rede_conflitante__":
                continue
            redes_vinculadas = {
                _rede_explicita_modelo(modelo)
                for modelo in _modelos_compatibilidades_segmentadas(
                    str(row.get("compatibilidades") or ""),
                    normalizar_base(row.get("marca") or row.get("brand") or ""),
                )
            }
            # Broad network links alone do not prove that the physical SKU is
            # shared when structured model fields identify one network. A
            # display title may name only one of several explicitly compatible
            # networks; preserve that single product if model/description stay
            # network-neutral and both compatibility links exist.
            produto_compartilhado_rede = (
                {"4g", "5g"}.issubset(redes_vinculadas)
                and not rede_estruturada
            )
            if (
                rede_produto not in {"", pedido_rede}
                and not produto_compartilhado_rede
            ):
                continue
        marca = normalizar_base(row.get("marca") or row.get("brand") or "")
        if _tipo_categoria(row) in {"tela", "bateria", "subplaca"} and marca in {"apple", "iphone", "ipad"}:
            familia = _familia_apple_explicita(
                row.get("compatibilidades"), row.get("modelo"), row.get("nome_produto"), marca_raw=marca
            )
            if not familia or (marca_solicitada in {"iphone", "ipad"} and familia != marca_solicitada):
                continue
        modelos_db = _modelos_compatibilidades_segmentadas(
            str(row.get("compatibilidades") or ""),
            marca,
        )
        for modelo_db in modelos_db:
            assinaturas_modelo = _assinaturas_modelo_catalogo(modelo_db, marca)
            if not assinaturas_alvo.intersection(assinaturas_modelo):
                # iPhone 5G/6G/7G/8G com cor: a assinatura do pedido e "7g",
                # mas o catalogo indexa "7g preto", "7g branco", etc.
                if not (assinatura in {"5g", "6g", "7g", "8g"}
                        and any(a.startswith(assinatura) for a in assinaturas_modelo)):
                    continue
            rede_modelo = _rede_explicita_modelo(modelo_db)
            if pedido_rede and rede_modelo != pedido_rede:
                continue
            diretos.append(row)
            break
    # The explicit compatibility relation is authoritative after exact model,
    # brand, family and network filtering above. A title match is not a reason
    # to hide a second physical SKU that is also explicitly linked to the
    # requested device.
    return diretos


def _deduplicar_opcoes_bateria(rows):
    """Remove only repeated rows for the same identifiable catalog product."""
    resultado = []
    identidades = set()
    for row in rows or []:
        identidade = next(
            (
                campo + ":" + str(row.get(campo)).strip().casefold()
                for campo in ("id", "product_code", "codigo", "sku")
                if row.get(campo) not in (None, "")
            ),
            None,
        )
        if not identidade:
            resultado.append(row)
            continue
        if identidade in identidades:
            continue
        identidades.add(identidade)
        resultado.append(row)
    return resultado


def _finalizar_consulta(
    chat_id,
    contexto,
    tipo,
    marca,
    assinatura,
    rows,
    mensagem_original,
):
    rows_pedido = _filtrar_rows_modelo_pedido(rows, mensagem_original)
    rows_finais, _ = _selecionar_rows_consulta(
        rows_pedido,
        mensagem_original,
    )
    if tipo == "bateria":
        rows_finais = _deduplicar_opcoes_bateria(rows_finais)

    resposta = montar_resposta_produtos(
        rows_pedido,
        mensagem_original,
    )

    disponiveis = [
        row for row in rows_finais
        if _esta_disponivel(row)
    ]

    contexto["tipo"] = tipo
    contexto["marca"] = marca
    contexto["modelo"] = assinatura
    contexto["marcas_candidatas"] = []
    contexto["tipos_candidatos"] = []
    contexto["modelo_chave_pendente"] = None
    contexto["modelo_exibicao_pendente"] = None
    contexto["mensagem_consulta_pendente"] = None

    contexto["opcoes"] = list(disponiveis)
    contexto["ultimas_opcoes_orcamento"] = list(
        disponiveis
    )

    # Tela e bateria usam exatamente o mesmo formato de resposta: cabeçalho,
    # lista de produtos com preço e rodapé promocional. A ausência de uma
    # qualidade de bateria não é ambiguidade; mostra todas as disponíveis.

    if len(disponiveis) > 1:
        contexto["aguardando"] = "opcao"
        contexto["produto_em_foco"] = None
    elif len(disponiveis) == 1:
        contexto["aguardando"] = None
        contexto["produto_em_foco"] = (
            disponiveis[0]
        )
    else:
        contexto["aguardando"] = None
        contexto["produto_em_foco"] = None

    _salvar(chat_id, contexto)

    return {
        "consumido": True,
        "acao": "responder_produto",
        "resposta": resposta,
        "tipo": tipo,
        "marca": marca,
        "modelo": assinatura,
        # Nunca devolve variantes descartadas para atendimento/contexto.
        "resultados": disponiveis,
        "humano": resposta == ATUAL_FALLBACK,
    }


def _resolver_assinatura(
    chat_id,
    contexto,
    assinatura,
    modelo_exibicao,
    mensagem_original,
    tipo=None,
    marca_explicita=None,
    permitir_contexto=True,
):
    if not assinatura:
        return None

    if not marca_explicita:
        marca_explicita = MARCAS_PADRAO_POR_MODELO.get(assinatura)
    if marca_explicita:
        marca_explicita = _marca_catalogo_canonica(marca_explicita)

    # Primeiro procura em todas as marcas; a mensagem atual vence contexto antigo.
    entries = _entries_exatas(assinatura, tipo=tipo)

    if marca_explicita:
        entries = [
            entry for entry in entries
            if _marca_catalogo_canonica(entry.get("marca")) == marca_explicita
        ]

    # A assinatura conceitual remove 4G/5G para comparar o mesmo nome de
    # modelo. Quando o banco possui dois SKUs físicos distintos para essas
    # variantes, peça confirmação antes de responder; isso também impede que
    # o dispatcher tente recuperar uma lista ampla pelo caminho legado.
    marcas_entries = {
        _marca_catalogo_canonica(entry.get("marca"))
        for entry in entries
        if entry.get("marca")
    }
    if (
        tipo
        and not _rede_explicita_modelo(mensagem_original)
        and (marca_explicita or len(marcas_entries) <= 1)
    ):
        redes = _variantes_rede_distintas(entries, assinatura)
        if redes:
            contexto["tipo"] = tipo
            contexto["marca"] = marca_explicita or (next(iter(marcas_entries)) if marcas_entries else None)
            contexto["modelo"] = assinatura
            contexto["modelo_base_rede"] = assinatura
            contexto["modelo_exibicao_pendente"] = modelo_exibicao
            contexto["mensagem_consulta_pendente"] = mensagem_original
            contexto["redes_candidatas"] = redes
            contexto["aguardando"] = "rede_variante_catalogo"
            _salvar(chat_id, contexto)

            marca_label = contexto["marca"] or ""
            marca_label = {"motorola": "Moto", "iphone": "iPhone"}.get(
                marca_label, nome_marca(marca_label) if marca_label else ""
            )
            aparelho = " ".join(
                parte for parte in (marca_label, modelo_exibicao) if parte
            )
            return {
                "consumido": True,
                "acao": "confirmar_rede_variante",
                "resposta": f"Seu {aparelho} é 4G ou 5G, amg?",
                "tipo": tipo,
                "marca": contexto["marca"],
                "modelo": assinatura,
                "resultados": [],
                "humano": False,
            }

    entries = _filtrar_entries_variante_rede(entries, mensagem_original)

    # O cadastro guarda variações com ano/sufixo no texto da compatibilidade
    # (ex.: "C11 2021 s/aro", "Smart 8 PRO"). Sem sufixo explícito na
    # mensagem, essas variantes pertencem ao mesmo modelo pedido.
    variantes = _assinaturas_variantes_sem_sufixo(assinatura, mensagem_original)
    if variantes:
        for entry in carregar_indice()["entries"]:
            if entry in entries:
                continue
            if str(entry.get("assinatura") or "") not in variantes:
                continue
            if tipo and not _tipo_compativel(entry["tipo"], tipo):
                continue
            if marca_explicita and _marca_catalogo_canonica(entry.get("marca")) != marca_explicita:
                continue
            entries.append(entry)

    # Alguns registros antigos usam ``Touch`` como prefixo do modelo, mas
    # ``touch`` tambem e uma pista de tipo. Se a chave normalizada nao achou
    # nada, tenta somente essa variante, respeitando tipo e fabricante.
    if not entries and assinatura:
        entries_touch = _entries_exatas(
            f"touch {assinatura}",
            tipo=tipo,
        )
        entries_touch = _filtrar_entries_variante_rede(
            entries_touch,
            mensagem_original,
        )
        if marca_explicita:
            entries_touch = [
                entry
                for entry in entries_touch
                if _marca_catalogo_canonica(entry.get("marca")) == marca_explicita
            ]
        if entries_touch:
            entries = entries_touch

    # Ponte segura para nomes Xiaomi sem a submarca comercial. Ela cobre, por
    # exemplo, ``M5s`` -> ``Poco M5s`` e ``M4 Pro`` -> registros 4G/5G,
    # mantendo a regra de nunca cruzar para outra fabricante.
    if not marca_explicita:
        familia_xiaomi = _entries_xiaomi_por_familia(
            assinatura,
            tipo=tipo,
        )
        familia_xiaomi = _filtrar_entries_variante_rede(
            familia_xiaomi,
            mensagem_original,
        )
        marcas_familia = {entry["marca"] for entry in familia_xiaomi}
        marcas_exatas = {entry["marca"] for entry in entries}

        if (
            familia_xiaomi
            and marcas_familia == {"xiaomi"}
            and (not marcas_exatas or marcas_exatas == {"xiaomi"})
        ):
            rows = _unicos_rows(entries + familia_xiaomi)
            return _finalizar_consulta(
                chat_id,
                contexto,
                tipo or familia_xiaomi[0]["tipo"],
                "xiaomi",
                assinatura,
                rows,
                mensagem_original,
            )

    # A planilha pode misturar ``Poco X5 Pro`` com ``X5 Pro``. Quando a
    # submarca foi informada, aceita somente a forma exata e a forma sem
    # prefixo da mesma linha comercial; nunca cruza Redmi/Poco/Mi.
    if marca_explicita == "xiaomi":
        equivalentes_xiaomi = _entries_xiaomi_por_submarca(
            assinatura,
            tipo=tipo,
        )
        equivalentes_xiaomi = _filtrar_entries_variante_rede(
            equivalentes_xiaomi,
            mensagem_original,
        )
        if equivalentes_xiaomi:
            rows = _unicos_rows(equivalentes_xiaomi)
            return _finalizar_consulta(
                chat_id,
                contexto,
                tipo or equivalentes_xiaomi[0]["tipo"],
                "xiaomi",
                assinatura,
                rows,
                mensagem_original,
            )

    # Se o tipo não foi informado, tenta descobri-lo pela própria base.
    if entries and not tipo:
        tipos = sorted({entry["tipo"] for entry in entries})

        if len(tipos) == 1:
            tipo = tipos[0]
        else:
            contexto["tipo"] = None
            contexto["marca"] = marca_explicita
            contexto["modelo"] = assinatura
            contexto["tipos_candidatos"] = tipos
            contexto["modelo_chave_pendente"] = assinatura
            contexto["modelo_exibicao_pendente"] = modelo_exibicao
            contexto["mensagem_consulta_pendente"] = mensagem_original
            contexto["aguardando"] = "tipo_ambiguo_catalogo"
            _salvar(chat_id, contexto)

            return {
                "consumido": True,
                "acao": "confirmar_tipo_ambiguo",
                "resposta": pergunta_tipos(modelo_exibicao, tipos),
                "tipo": None,
                "marca": marca_explicita,
                "modelo": assinatura,
                "resultados": [],
                "humano": False,
            }

    if tipo:
        entries = [
            entry for entry in entries
            if _tipo_compativel(entry["tipo"], tipo)
        ]

    # Marca explícita tem prioridade absoluta e nunca é trocada por outra.
    if marca_explicita:
        entries_marca = [
            entry for entry in entries
            if _marca_catalogo_canonica(entry.get("marca")) == marca_explicita
        ]

        if entries_marca:
            rows = _unicos_rows(entries_marca)
            return _finalizar_consulta(
                chat_id, contexto, tipo, marca_explicita, assinatura, rows, mensagem_original
            )

        # "Xiaomi 9T" nao informa se a linha comercial e Redmi ou Mi.
        # Usa a raiz apenas para encontrar a pista faltante; nunca para responder
        # como se as identidades fossem iguais.
        if marca_explicita == "xiaomi":
            abreviacoes = _entries_xiaomi_por_abreviacao(
                assinatura,
                tipo=tipo,
            )
            abreviacoes = _filtrar_entries_variante_rede(
                abreviacoes,
                mensagem_original,
            )
            if abreviacoes:
                confirmacao = _pedir_confirmacao_modelo(
                    chat_id,
                    contexto,
                    tipo,
                    marca_explicita,
                    assinatura,
                    modelo_exibicao,
                    mensagem_original,
                    abreviacoes,
                )
                if confirmacao:
                    return confirmacao

            semelhantes = _entries_xiaomi_por_raiz(assinatura, tipo=tipo)
            semelhantes = _filtrar_entries_variante_rede(
                semelhantes,
                mensagem_original,
            )
            identidades = sorted({entry["assinatura"] for entry in semelhantes})
            if len(identidades) == 1:
                rows = _unicos_rows(semelhantes)
                return _finalizar_consulta(
                    chat_id,
                    contexto,
                    tipo,
                    marca_explicita,
                    identidades[0],
                    rows,
                    mensagem_original,
                )

            if len(identidades) > 1:
                contexto["tipo"] = tipo
                contexto["marca"] = marca_explicita
                contexto["modelo"] = assinatura
                contexto["modelo_base_variante"] = assinatura
                contexto["variantes_candidatas"] = identidades
                contexto["mensagem_consulta_pendente"] = mensagem_original
                contexto["aguardando"] = "modelo_variante_catalogo"
                _salvar(chat_id, contexto)

                return {
                    "consumido": True,
                    "acao": "confirmar_modelo_variante",
                    "resposta": pergunta_variantes(identidades),
                    "tipo": tipo,
                    "marca": marca_explicita,
                    "modelo": assinatura,
                    "resultados": [],
                    "humano": False,
                }

        # Uma consulta que pede rede explicitamente nao deve sugerir modelos
        # apenas parecidos por prefixo (ex.: G20 5G -> G200/G2021).
        if _rede_explicita_modelo(mensagem_original) and not entries:
            return {
                "consumido": True,
                "acao": "nao_encontrado_exato",
                "resposta": ATUAL_FALLBACK,
                "tipo": tipo,
                "marca": marca_explicita,
                "modelo": assinatura,
                "resultados": [],
                "humano": True,
            }

        # O cliente disse a marca, mas essa combinação exata não está na base.
        return {
            "consumido": True,
            "acao": "nao_encontrado_exato",
            "resposta": ATUAL_FALLBACK,
            "tipo": tipo,
            "marca": marca_explicita,
            "modelo": assinatura,
            "resultados": [],
            "humano": True,
        }

    if entries:
        marcas = {entry["marca"] for entry in entries}
        if not marca_explicita:
            marcas.update(MARCAS_AMBIGUAS_POR_MODELO.get(assinatura, set()))
        marcas = sorted(marcas)

        if len(marcas) == 1:
            marca = marcas[0]
            rows = _unicos_rows(entries)
            return _finalizar_consulta(
                chat_id, contexto, tipo, marca, assinatura, rows, mensagem_original
            )

        # Contexto só completa o que falta. Só vale se estamos aguardando modelo
        # e a marca anterior ainda é uma das candidatas reais.
        marca_contexto = contexto.get("marca") if permitir_contexto else None
        if (
            contexto.get("aguardando") == "modelo"
            and marca_contexto in marcas
        ):
            entries_ctx = [
                entry for entry in entries
                if _marca_catalogo_canonica(entry.get("marca"))
                == _marca_catalogo_canonica(marca_contexto)
            ]
            rows = _unicos_rows(entries_ctx)
            return _finalizar_consulta(
                chat_id, contexto, tipo, marca_contexto, assinatura, rows, mensagem_original
            )

        contexto["tipo"] = tipo
        contexto["marca"] = None
        contexto["modelo"] = assinatura
        contexto["marcas_candidatas"] = marcas
        contexto["modelo_chave_pendente"] = assinatura
        contexto["modelo_exibicao_pendente"] = modelo_exibicao
        contexto["mensagem_consulta_pendente"] = mensagem_original
        contexto["aguardando"] = "marca_ambigua_catalogo"
        _salvar(chat_id, contexto)

        return {
            "consumido": True,
            "acao": "confirmar_marca_ambigua",
            "resposta": pergunta_marcas(marcas),
            "tipo": tipo,
            "marca": None,
            "modelo": assinatura,
            "marcas_candidatas": marcas,
            "resultados": [],
            "humano": False,
        }

    # Sem marca explicita, so pergunta por uma extensao literal se todos os
    # candidatos oficiais forem da mesma fabricante. Nunca auto-substitui.
    # Nenhum modelo exato. Só então verifica derivações da mesma família.
    # Nao oferece derivacoes automaticas. A30 nao pode retornar A30S.
    # Compatibilidades como 12/12 Pro so entram quando declaradas no cadastro.
    return {
        "consumido": True,
        "acao": "nao_encontrado_exato",
        "resposta": ATUAL_FALLBACK,
        "tipo": tipo,
        "marca": marca_explicita,
        "modelo": assinatura,
        "resultados": [],
        "humano": True,
    }


def _resolver_estado_pendente(chat_id, mensagem, contexto):
    estado = contexto.get("aguardando")

    if estado == "rede_variante_catalogo":
        rede = _rede_explicita_modelo(mensagem)
        candidatas = contexto.get("redes_candidatas") or []
        if rede in candidatas and _mensagem_rede_curta(mensagem):
            assinatura = contexto.get("modelo_base_rede") or contexto.get("modelo") or ""
            modelo_exibicao = contexto.get("modelo_exibicao_pendente") or formatar_modelo(assinatura)
            mensagem_original = contexto.get("mensagem_consulta_pendente") or ""
            mensagem_com_rede = f"{mensagem_original} {rede.upper()}".strip()
            resultado = _resolver_assinatura(
                chat_id,
                contexto,
                assinatura,
                f"{modelo_exibicao} {rede.upper()}".strip(),
                mensagem_com_rede,
                tipo=contexto.get("tipo"),
                marca_explicita=contexto.get("marca"),
                permitir_contexto=False,
            )
            if resultado and resultado.get("resposta") == ATUAL_FALLBACK:
                resultado["resposta"] = ATUAL_FALLBACK
                resultado["acao"] = "nao_encontrado_exato"
                resultado["resultados"] = []
                resultado["humano"] = True
            return resultado

        modelo_exibicao = contexto.get("modelo_exibicao_pendente") or formatar_modelo(
            contexto.get("modelo")
        )
        marca = contexto.get("marca") or ""
        marca_label = {"motorola": "Moto", "iphone": "iPhone"}.get(
            marca, nome_marca(marca) if marca else ""
        )
        aparelho = " ".join(parte for parte in (marca_label, modelo_exibicao) if parte)
        return {
            "consumido": True,
            "acao": "confirmar_rede_variante",
            "resposta": f"Seu {aparelho} é 4G ou 5G, amg?",
            "tipo": contexto.get("tipo"),
            "marca": marca or None,
            "modelo": contexto.get("modelo"),
            "resultados": [],
            "humano": False,
        }

    if estado == "marca_ambigua_catalogo":
        marca = detectar_marca_explicita(mensagem)
        candidatas = contexto.get("marcas_candidatas") or []

        if marca and marca in candidatas:
            assinatura = contexto.get("modelo_chave_pendente") or contexto.get("modelo")
            modelo_exibicao = contexto.get("modelo_exibicao_pendente") or formatar_modelo(assinatura)
            mensagem_original = contexto.get("mensagem_consulta_pendente") or mensagem
            tipo = contexto.get("tipo")

            resultado = _resolver_assinatura(
                chat_id,
                contexto,
                assinatura,
                modelo_exibicao,
                mensagem_original,
                tipo=tipo,
                marca_explicita=marca,
                permitir_contexto=False,
            )
            return _encadear_pendencia_lista(chat_id, contexto, resultado)

        # Resposta curta inválida: repete somente as opções reais.
        if not re.search(r"\d", normalizar_base(mensagem)):
            modelo_exibicao = contexto.get("modelo_exibicao_pendente") or formatar_modelo(contexto.get("modelo"))
            return {
                "consumido": True,
                "acao": "confirmar_marca_ambigua",
                "resposta": pergunta_marcas(candidatas),
                "tipo": contexto.get("tipo"),
                "marca": None,
                "modelo": contexto.get("modelo"),
                "resultados": [],
                "humano": False,
            }

    if estado == "tipo_ambiguo_catalogo":
        texto = normalizar_base(mensagem)
        tipo = detectar_tipo(mensagem)
        if not tipo:
            if texto in {"tela", "display", "frontal"}:
                tipo = "tela"
            elif texto in {"bateria", "bat"}:
                tipo = "bateria"

        candidatas = contexto.get("tipos_candidatos") or []
        if tipo and tipo in candidatas:
            assinatura = contexto.get("modelo_chave_pendente") or contexto.get("modelo")
            modelo_exibicao = contexto.get("modelo_exibicao_pendente") or formatar_modelo(assinatura)
            mensagem_original = contexto.get("mensagem_consulta_pendente") or mensagem
            marca = contexto.get("marca")

            return _resolver_assinatura(
                chat_id,
                contexto,
                assinatura,
                modelo_exibicao,
                mensagem_original,
                tipo=tipo,
                marca_explicita=marca,
                permitir_contexto=False,
            )

        if not re.search(r"\d", texto):
            modelo_exibicao = contexto.get("modelo_exibicao_pendente") or formatar_modelo(contexto.get("modelo"))
            return {
                "consumido": True,
                "acao": "confirmar_tipo_ambiguo",
                "resposta": pergunta_tipos(modelo_exibicao, candidatas),
                "tipo": None,
                "marca": contexto.get("marca"),
                "modelo": contexto.get("modelo"),
                "resultados": [],
                "humano": False,
            }

    if estado == "modelo_variante_catalogo":
        base = contexto.get("modelo_base_variante") or contexto.get("modelo") or ""
        resposta_modelo = extrair_modelo_mensagem(mensagem) or canonizar_modelo(mensagem)
        composto = canonizar_modelo(f"{base} {resposta_modelo}")
        candidatas = contexto.get("variantes_candidatas") or []
        resposta_curta = normalizar_base(mensagem)

        escolhida = None
        if len(candidatas) == 1 and resposta_curta in {
            "sim", "isso", "exato", "exatamente", "pode ser", "isso mesmo",
        }:
            escolhida = candidatas[0]
        elif resposta_modelo in candidatas:
            escolhida = resposta_modelo
        elif composto in candidatas:
            escolhida = composto
        elif len(candidatas) == 1 and contexto.get("marca") == "xiaomi":
            identidade_resposta = _assinatura_sem_submarca_xiaomi(resposta_modelo)
            if identidade_resposta == candidatas[0]:
                escolhida = candidatas[0]
        if not escolhida:
            # Permite "5g", "pro", "s" etc. quando só uma candidata termina assim.
            termina = [
                modelo
                for modelo in candidatas
                if modelo.endswith(" " + resposta_modelo) or modelo.endswith(resposta_modelo)
            ]
            if len(termina) == 1:
                escolhida = termina[0]

        if escolhida:
            return _resolver_assinatura(
                chat_id,
                contexto,
                escolhida,
                formatar_modelo(escolhida),
                contexto.get("mensagem_consulta_pendente") or mensagem,
                tipo=contexto.get("tipo"),
                marca_explicita=contexto.get("marca"),
                permitir_contexto=False,
            )

        if not detectar_tipo(mensagem) and not detectar_marca_explicita(mensagem):
            return {
                "consumido": True,
                "acao": "confirmar_modelo_variante",
                "resposta": pergunta_variantes(candidatas),
                "tipo": contexto.get("tipo"),
                "marca": contexto.get("marca"),
                "modelo": base,
                "resultados": [],
                "humano": False,
            }

    return None


_ESTADO_MODELO_NUMERICO_SEM_MARCA = "modelo_numerico_sem_marca"
_PERGUNTA_MODELO_NUMERICO_SEM_MARCA = (
    "Amg, consegue confirmar a marca e o modelo completo do aparelho? "
    "Se for Apple, diga se é iPhone ou iPad."
)


def _assinatura_numerica_curta(mensagem):
    assinatura = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))
    return assinatura if re.fullmatch(r"\d{1,2}", assinatura or "") else ""


def _marcas_para_assinatura(assinatura):
    marcas = set()
    for entry in (carregar_indice() or {}).get("entries", []):
        sig = str(entry.get("assinatura") or "")
        if re.search(r"(^|\s)" + re.escape(assinatura) + r"($|\s)", sig):
            marca = str(entry.get("marca") or "").strip()
            if marca:
                marcas.add(marca)
    return sorted(marcas)


def _assinatura_modelo_compartilhada(mensagem):
    if detectar_marca_explicita(mensagem):
        return ""
    assinatura = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))
    if not assinatura or len(assinatura) < 3 or not re.search(r"\d", assinatura):
        return ""
    if re.fullmatch(r"\d{1,2}", assinatura):
        return ""
    return assinatura if len(_marcas_para_assinatura(assinatura)) > 1 else ""


def _pergunta_modelo_compartilhado(assinatura, marcas):
    if not marcas:
        return _PERGUNTA_MODELO_NUMERICO_SEM_MARCA
    nomes = [marca.title() for marca in marcas]
    if len(nomes) == 1:
        return _PERGUNTA_MODELO_NUMERICO_SEM_MARCA
    lista = ", ".join(nomes[:-1]) + " ou " + nomes[-1]
    return f"de Qual Marca amg ? {lista} ?"


def _consulta_numerica_sem_marca(mensagem, contexto):
    if detectar_marca_explicita(mensagem):
        return ""
    if contexto.get("aguardando") == _ESTADO_MODELO_NUMERICO_SEM_MARCA:
        return ""
    if contexto.get("opcoes") or contexto.get("pedido") or contexto.get("status_pedido"):
        return ""
    tipo = detectar_tipo(mensagem)
    texto = normalizar_base(mensagem)
    possui_intencao_consulta = bool(
        re.search(r"\b(?:tem|teria|vende|vendem|procuro|preciso|quero|busco)\b", texto)
    )
    if not tipo and not possui_intencao_consulta:
        return ""
    numerica = _assinatura_numerica_curta(mensagem)
    if numerica:
        return numerica
    return _assinatura_modelo_compartilhada(mensagem)


def _pedir_marca_modelo_numerico(chat_id, mensagem, contexto, assinatura):
    tipo = detectar_tipo(mensagem) or contexto.get("tipo")
    contexto["tipo"] = tipo
    contexto["marca"] = None
    contexto["modelo"] = assinatura
    contexto["marcas_candidatas"] = _marcas_para_assinatura(assinatura)
    contexto["modelo_chave_pendente"] = assinatura
    contexto["modelo_exibicao_pendente"] = formatar_modelo(assinatura)
    contexto["mensagem_consulta_pendente"] = mensagem
    contexto["aguardando"] = _ESTADO_MODELO_NUMERICO_SEM_MARCA
    _salvar(chat_id, contexto)
    return {
        "consumido": True,
        "acao": "confirmar_marca_modelo_numerico",
        "resposta": _pergunta_modelo_compartilhado(assinatura, contexto.get("marcas_candidatas") or []),
        "tipo": tipo,
        "marca": None,
        "modelo": assinatura,
        "resultados": [],
        "humano": False,
    }


def _limpar_estado_modelo_numerico(contexto):
    contexto["aguardando"] = None
    contexto["marca"] = None
    contexto["modelo"] = None
    contexto["marcas_candidatas"] = []
    contexto["modelo_chave_pendente"] = None
    contexto["modelo_exibicao_pendente"] = None
    contexto["mensagem_consulta_pendente"] = None
    contexto.pop("confirmacao_marca_modelo_numerico_pendente", None)


def _sufixo_apple_colapsado(mensagem, assinatura_pendente):
    """Detecta sufixo Apple que a normalização legada colapsa ao número base.

    O catálogo atual possui um alias legado que transforma grafias como
    ``iPhone 6G`` em ``iPhone 6``. Durante uma confirmação de modelo numérico,
    isso não pode fazer o sufixo explícito confirmar silenciosamente o número.
    O helper limita a proteção à mensagem original e não altera aliases globais.
    """
    numero = str(assinatura_pendente or "").strip()
    if not re.fullmatch(r"\d{1,2}", numero):
        return False
    bruto = _sem_acento(str(mensagem or "")).lower().replace("-", " ")
    if not re.search(
        rf"\b(?:iphone|ipad|apple)\s*{re.escape(numero)}\s*[a-z]\b",
        bruto,
    ):
        return False
    # Só bloquear o alias quando a normalização legada realmente o reduziu ao
    # número pendente. Sufixos preservados (por exemplo, 6s ou Pro) continuam
    # sendo tratados pelo fluxo normal como modelos distintos.
    normalizada = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))
    return normalizada == numero


def _resolver_modelo_numerico_pendente(chat_id, mensagem, contexto):
    if contexto.get("aguardando") != _ESTADO_MODELO_NUMERICO_SEM_MARCA:
        return None

    assinatura_pendente = str(contexto.get("modelo_chave_pendente") or "")
    marca = detectar_marca_explicita(mensagem)

    marca_apple_confirmacao = contexto.get(
        "confirmacao_marca_modelo_numerico_pendente"
    )
    if (
        marca_apple_confirmacao
        and normalizar_base(mensagem) in {
            "sim", "isso", "isso mesmo", "exatamente", "correto", "pode ser",
        }
    ):
        tipo = contexto.get("tipo")
        consulta_exata = " ".join(
            parte for parte in (tipo, marca_apple_confirmacao, assinatura_pendente)
            if parte
        )
        modelo_exibicao = formatar_modelo(
            f"{marca_apple_confirmacao} {assinatura_pendente}"
        )
        _limpar_estado_modelo_numerico(contexto)
        return _resolver_assinatura(
            chat_id,
            contexto,
            assinatura_pendente,
            modelo_exibicao,
            consulta_exata,
            tipo=tipo,
            marca_explicita=marca_apple_confirmacao,
            permitir_contexto=False,
        )

    if marca and _sufixo_apple_colapsado(mensagem, assinatura_pendente):
        contexto["confirmacao_marca_modelo_numerico_pendente"] = marca
        _salvar(chat_id, contexto)
        return {
            "consumido": True,
            "acao": "confirmar_modelo_numerico_apple",
            "resposta": (
                f"Amg, para não confundir os modelos: você procura "
                f"{formatar_modelo(f'{marca} {assinatura_pendente}')}? "
                "Se for outro modelo, me diga o nome completo."
            ),
            "tipo": contexto.get("tipo"),
            "marca": marca,
            "modelo": assinatura_pendente,
            "resultados": [],
            "humano": False,
        }

    assinatura_resposta = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))

    if marca and (not assinatura_resposta or assinatura_resposta == assinatura_pendente):
        tipo = detectar_tipo(mensagem) or contexto.get("tipo")
        consulta_exata = " ".join(
            parte for parte in (tipo, marca, assinatura_pendente) if parte
        )
        modelo_exibicao = formatar_modelo(f"{marca} {assinatura_pendente}")
        _limpar_estado_modelo_numerico(contexto)
        return _resolver_assinatura(
            chat_id,
            contexto,
            assinatura_pendente,
            modelo_exibicao,
            consulta_exata,
            tipo=tipo,
            marca_explicita=marca,
            permitir_contexto=False,
        )

    # Uma consulta nova e completa substitui a pergunta pendente. A resposta
    # curta sem marca mantém o estado e repete a solicitação de identificação.
    if marca or (assinatura_resposta and assinatura_resposta != assinatura_pendente):
        _limpar_estado_modelo_numerico(contexto)
        return None

    return {
        "consumido": True,
        "acao": "confirmar_marca_modelo_numerico",
        "resposta": _PERGUNTA_MODELO_NUMERICO_SEM_MARCA,
        "tipo": contexto.get("tipo"),
        "marca": None,
        "modelo": assinatura_pendente,
        "resultados": [],
        "humano": False,
    }


def processar_consulta_catalogo_final(chat_id, mensagem, contexto=None):
    """
    Camada principal de consulta de telas/baterias.

    Intercepta apenas consultas de produto. Pedido, opção de orçamento,
    acessórios e outros fluxos continuam no código legado.
    """
    contexto = contexto if isinstance(contexto, dict) else {}
    texto = normalizar_base(mensagem)

    if not texto:
        return None

    # Não rouba comandos de pedido nem seleção de preço/opção.
    if _parece_mensagem_de_pedido(mensagem):
        return None

    if contexto.get("opcoes") and _somente_numero(mensagem):
        return None

    tipo_atual = detectar_tipo(mensagem)
    marca_atual = detectar_marca_explicita(mensagem)
    modelo_atual = extrair_modelo_mensagem(mensagem)
    assinatura = assinatura_modelo(modelo_atual)

    pistas_bateria = None
    if tipo_atual == "bateria":
        pistas_bateria = _extrair_pistas_bateria(
            mensagem,
            contexto,
        )
        if not pistas_bateria:
            return None
        marca_atual = pistas_bateria["marca"] or marca_atual
        modelo_atual = pistas_bateria["modelo"]
        assinatura = pistas_bateria["assinatura"]

    # Acessórios citados junto de um modelo curto não podem transformar uma
    # consulta com produto real em fallback: quando não há oferta cadastrada
    # para essa categoria, usa-se o tipo implícito do catálogo (tela).
    if (
        assinatura
        and tipo_atual in {"capa", "pelicula", "capinha", "acessorio", "suporte"}
        and not _entries_exatas(assinatura, tipo=tipo_atual)
    ):
        tipo_atual = None

    # Sem categoria explícita, qualquer modelo identificado consulta tela.
    # Bateria só é selecionada quando o cliente informa bateria/bat.
    if not tipo_atual and assinatura:
        tipo_atual = "tela"

    # Mensagem nova e completa sempre vence um estado antigo.
    parece_nova = bool(
        tipo_atual
        or (marca_atual and assinatura)
        or (assinatura and re.search(r"\d", assinatura) and any(
            termo in texto
            for termo in {"tem", "teria", "preco", "valor", "quanto", "preciso", "quero"}
        ))
    )

    if contexto.get("lista_consultas_pendentes"):
        responde_marca_pendente = (
            contexto.get("aguardando") == "marca_ambigua_catalogo"
            and marca_atual in (contexto.get("marcas_candidatas") or [])
            and not assinatura
        )
        responde_modelo_pendente = (
            contexto.get("aguardando") == "modelo"
            and bool(assinatura)
            and (not tipo_atual or tipo_atual == contexto.get("tipo"))
        )
        if parece_nova and not (responde_marca_pendente or responde_modelo_pendente):
            contexto["lista_consultas_pendentes"] = []

    if not parece_nova:
        pendente = _resolver_estado_pendente(chat_id, mensagem, contexto)
        if pendente:
            return pendente

    # Continuação de "qual o modelo?"
    if not tipo_atual and contexto.get("aguardando") == "modelo":
        tipo_atual = contexto.get("tipo")

    # Continuação de "qual a marca?"
    if not tipo_atual and contexto.get("aguardando") == "marca":
        tipo_atual = contexto.get("tipo")

    # Modelo curto depois de uma consulta pode reutilizar apenas o tipo, nunca
    # forçar marca se o modelo atual aponta unicamente para outra marca.
    if not tipo_atual and assinatura and contexto.get("tipo"):
        tipo_atual = contexto.get("tipo")

    relevante = bool(
        tipo_atual
        or (marca_atual and assinatura)
        or (assinatura and contexto.get("aguardando") in {"modelo", "marca"})
    )

    if not relevante:
        return None

    # Tipo + marca, mas faltou modelo: não chama humano.
    if tipo_atual and marca_atual and not assinatura:
        _limpar_estado_consulta(contexto)
        contexto["tipo"] = tipo_atual
        contexto["marca"] = marca_atual
        contexto["aguardando"] = "modelo"
        _salvar(chat_id, contexto)

        return {
            "consumido": True,
            "acao": "perguntar_modelo",
            "resposta": "Amg, consegue confirmar o modelo?",
            "tipo": tipo_atual,
            "marca": marca_atual,
            "modelo": None,
            "resultados": [],
            "humano": False,
        }

    # "tela" sozinha continua no fluxo genérico antigo.
    if tipo_atual and not assinatura:
        return None

    if not assinatura:
        return None

    modelo_exibicao = formatar_modelo(modelo_atual or assinatura)

    resultado = _resolver_assinatura(
        chat_id,
        contexto,
        assinatura,
        modelo_exibicao,
        mensagem,
        tipo=tipo_atual,
        marca_explicita=marca_atual,
        permitir_contexto=True,
    )

    if resultado and pistas_bateria:
        resultado["pistas_bateria"] = pistas_bateria

    return _encadear_pendencia_lista(chat_id, contexto, resultado)


# ---------------------------------------------------------------------------
# Diagnóstico / documentação automática.
# ---------------------------------------------------------------------------

def ambiguidades_entre_marcas(tipo=None):
    indice = carregar_indice()
    mapa = defaultdict(set)

    for entry in indice["entries"]:
        if tipo and not _tipo_compativel(entry["tipo"], tipo):
            continue
        mapa[(entry["tipo"], entry["assinatura"])].add(entry["marca"])

    retorno = []
    for (tipo_item, assinatura), marcas in mapa.items():
        if len(marcas) > 1:
            retorno.append(
                {
                    "tipo": tipo_item,
                    "modelo": assinatura,
                    "marcas": sorted(marcas),
                }
            )

    return sorted(retorno, key=lambda x: (x["tipo"], x["modelo"]))


def tokens_ambiguos_entre_marcas(tipo="tela"):
    indice = carregar_indice()
    mapa = defaultdict(set)

    for entry in indice["entries"]:
        if tipo and not _tipo_compativel(entry["tipo"], tipo):
            continue

        assinatura = entry["assinatura"]
        achou = re.match(r"^([a-z]+)", assinatura)
        token = achou.group(1) if achou else "<numero>"
        mapa[token].add(entry["marca"])

    retorno = []
    for token, marcas in mapa.items():
        if len(marcas) > 1:
            retorno.append({"token": token, "marcas": sorted(marcas)})

    return sorted(retorno, key=lambda x: x["token"])


def gerar_relatorio_ambiguidades(caminho):
    ambiguidades = ambiguidades_entre_marcas()
    tokens = tokens_ambiguos_entre_marcas()

    linhas = [
        "# Ambiguidades automáticas do catálogo — Atual Peças",
        "",
        "Gerado a partir da base viva. Não é uma lista manual.",
        "",
        "## Mesma identidade de modelo em mais de uma marca",
        "",
    ]

    if not ambiguidades:
        linhas.append("Nenhuma ambiguidade cruzada encontrada.")
    else:
        for item in ambiguidades:
            marcas = ", ".join(nome_marca(m) for m in item["marcas"])
            linhas.append(
                f"- {item['tipo']}: {formatar_modelo(item['modelo'])} -> {marcas}"
            )

    linhas.extend([
        "",
        "## Tokens/famílias que aparecem em mais de uma marca",
        "",
        "Esses tokens são pistas condicionais; nunca definem marca sozinhos.",
        "",
    ])

    for item in tokens:
        marcas = ", ".join(nome_marca(m) for m in item["marcas"])
        linhas.append(f"- {item['token']}: {marcas}")

    with open(caminho, "w", encoding="utf-8") as arquivo:
        arquivo.write("\n".join(linhas) + "\n")

    return {"ambiguidades": len(ambiguidades), "tokens": len(tokens)}


def diagnostico():
    indice = carregar_indice(force=True)
    return {
        "produtos_lidos": len(indice["rows"]),
        "identidades_indexadas": len(indice["entries"]),
        "ambiguidades": len(ambiguidades_entre_marcas()),
        "tokens_ambiguos": len(tokens_ambiguos_entre_marcas()),
    }

# BOT_HARDENING_CATALOG_GATE_V1
from modules.runtime_guard import conversation_gate as _bot_conversation_gate
from modules.runtime_guard import normalize as _bot_normalize

_bot_processar_catalogo_base = processar_consulta_catalogo_final


def _bot_context_quote(chat_id, contexto, mensagem):
    opcoes = list(contexto.get("opcoes") or [])
    if not opcoes:
        return None
    resposta = montar_resposta_produtos(opcoes, mensagem)
    return {
        "consumido": True,
        "acao": "responder_contexto",
        "resposta": resposta,
        "tipo": contexto.get("tipo"),
        "marca": contexto.get("marca"),
        "modelo": contexto.get("modelo"),
        "resultados": opcoes,
        "humano": resposta == ATUAL_FALLBACK,
    }


def _encadear_pendencia_lista(chat_id, contexto, resultado):
    """Pergunta o próximo dado faltante depois de concluir um item da lista."""
    pendencias = contexto.get("lista_consultas_pendentes") or []
    if not resultado or not pendencias:
        return resultado
    if resultado.get("resposta") == ATUAL_FALLBACK:
        # Mantém o fallback exato para não interferir no handoff humano.
        contexto["lista_consultas_pendentes"] = []
        _salvar(chat_id, contexto)
        return resultado

    proxima = pendencias.pop(0)
    contexto["lista_consultas_pendentes"] = pendencias
    tipo = proxima["tipo"]
    contexto["tipo"] = tipo
    contexto["marca"] = None
    contexto["modelo"] = None
    contexto["aguardando"] = "modelo"
    contexto["mensagem_consulta_pendente"] = proxima.get("texto") or tipo
    _salvar(chat_id, contexto)

    prompt = f"{tipo.title()}:\nAmg, consegue confirmar o modelo?"
    resposta = str(resultado.get("resposta") or "").strip()
    promocao = str(promocao_atual() or "").strip()
    if promocao and resposta.endswith(promocao):
        resposta = resposta[: -len(promocao)].rstrip()
    resultado["resposta"] = "\n\n".join(parte for parte in (resposta, prompt) if parte)
    if promocao:
        resultado["resposta"] = f"{resultado['resposta']}\n\n{promocao}"
    return resultado


def _bot_multi_piece(chat_id, mensagem, contexto):
    text = _bot_normalize(mensagem)
    def type_in(piece):
        # Um único pedido pode conter aliases encadeados ("câmara frontal").
        # O alias mais específico define a categoria; não pode virar dois
        # produtos diferentes só porque "frontal" também é alias de tela.
        tipo = normalizar_tipo_local(piece)
        return [tipo] if tipo in TIPOS else []

    # Alguns canais ou etapas intermediarias achatam quebras de linha em
    # espacos. Quando cada categoria ainda vem imediatamente antes de seu
    # modelo ("tela K41 bat G04 frontal A14"), recupere os limites por alias
    # sem espalhar todos os modelos por todas as categorias. A inferencia e
    # conservadora: exige ao menos dois itens com modelo e so permite que o
    # ultimo item esteja incompleto (ex.: a linha final "bateria").
    type_aliases = {}
    for tipo, aliases in ALIASES_TIPO.items():
        for alias in aliases:
            type_aliases[normalizar_base(alias)] = tipo
    ordered_aliases = sorted(type_aliases, key=len, reverse=True)
    compact_type_pattern = re.compile(
        r"(?<![a-z0-9])(?:"
        + "|".join(re.escape(alias) for alias in ordered_aliases)
        + r")(?![a-z0-9])",
        re.IGNORECASE,
    )

    def compact_items(piece):
        normalized_piece = normalizar_base(_bot_normalize(piece))
        matches = list(compact_type_pattern.finditer(normalized_piece))
        if len(matches) < 2:
            return None

        parsed = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(normalized_piece)
            item_text = normalized_piece[match.start():end].strip()
            item_type = type_aliases.get(normalizar_base(match.group(0)))
            has_model = bool(assinatura_modelo(extrair_modelo_mensagem(item_text)))
            if (not has_model and item_type == "tela" and formato_tela(item_text) != ""
                    and parsed and parsed[-1][1:] == ("tela", True)):
                parsed[-1] = (parsed[-1][0] + " " + item_text, "tela", True)
                continue
            parsed.append((item_text, item_type, has_model))

        if sum(1 for _text, _tipo, has_model in parsed if has_model) < 2:
            return None
        if any(not has_model for _text, _tipo, has_model in parsed[:-1]):
            return None

        return [(item_text, item_type) for item_text, item_type, _has_model in parsed]

    # O caso mais comum de múltiplos itens usa a mesma categoria repetida:
    # "tela iPhone XR e tela iPhone 11". A implementação anterior só
    # guardava categorias únicas e, por isso, deixava esse pedido cair no
    # fallback. Separe somente conectivos de lista explícitos; não altere o
    # texto das respostas padrão.
    raw_pieces = re.split(
        r"(?:[ \t]*(?:,|;|\be\b)[ \t]*|[ \t]*\r?\n[ \t]*)",
        str(mensagem or ""),
        flags=re.IGNORECASE,
    )
    pieces = []
    for raw_piece in raw_pieces:
        piece = normalizar_base(_bot_normalize(raw_piece))
        if not piece:
            continue
        recovered = compact_items(piece)
        if recovered:
            pieces.extend(recovered)
        else:
            pieces.append((piece, None))

    typed_pieces = [
        (piece, [forced_type] if forced_type else type_in(piece))
        for piece, forced_type in pieces
    ]
    explicit = [(piece, types[0]) for piece, types in typed_pieces if len(types) == 1]

    # Listas de orçamento normalmente declaram a peça uma única vez:
    # "orçamento tela A51, A52 e J7". A inferência é conservadora: exige uma
    # categoria única entre as peças tipadas, modelo explícito em pelo menos
    # uma delas e modelo identificável na peça sem tipo.
    tipos_explicitos = {tipo for _, tipo in explicit}
    pode_inferir = (
        len(tipos_explicitos) == 1
        and any(
            assinatura_modelo(extrair_modelo_mensagem(piece))
            for piece, _ in explicit
        )
    )
    tipo_inferido = next(iter(tipos_explicitos)) if pode_inferir else None
    prefixo_marca = None
    if pode_inferir:
        for piece, _types in typed_pieces:
            marca = detectar_marca_explicita(piece)
            if marca and marca != "tablet samsung":
                prefixo_marca = {
                    "iphone": "iPhone",
                    "samsung": "Samsung",
                    "motorola": "Motorola",
                    "xiaomi": "Redmi",
                    "tablet samsung": "Tablet Samsung",
                }.get(marca, marca)
                break

    inferred = []
    for piece, types in typed_pieces:
        if len(types) == 1:
            inferred.append((piece, types[0]))
            continue
        if (
            tipo_inferido
            and len(types) == 0
            and assinatura_modelo(extrair_modelo_mensagem(piece))
        ):
            if detectar_marca_explicita(piece):
                inferred.append((piece, tipo_inferido))
            elif prefixo_marca:
                inferred.append((f"{prefixo_marca} {piece}", tipo_inferido))
            else:
                inferred.append((piece, tipo_inferido))
    explicit = inferred
    incomplete = [
        (piece, tipo)
        for piece, tipo in explicit
        if not assinatura_modelo(extrair_modelo_mensagem(piece))
    ]

    requested = []
    work_items = []
    if len(explicit) >= 2:
        requested = [tipo for _, tipo in explicit]
        work_items = explicit
    else:
        # Mantém o comportamento existente para frases mistas que não podem
        # ser separadas com segurança (por exemplo, "módulo e bateria do G22").
        model = extrair_modelo_mensagem(mensagem)
        if not assinatura_modelo(model):
            return None
        tipo_unico = normalizar_tipo_local(text)
        if tipo_unico in TIPOS:
            requested.append(tipo_unico)
        if len(requested) < 2:
            return None
        work_items = [(text, tipo) for tipo in requested]

    signatures = []
    normalized_items = []
    seen_items = set()
    for piece, piece_type in work_items:
        piece_model = assinatura_modelo(extrair_modelo_mensagem(piece))
        if not piece_model:
            continue
        item_key = (piece_type, piece_model, formato_tela(piece) if piece_type == "tela" else "")
        if item_key in seen_items:
            continue
        seen_items.add(item_key)
        signatures.append(piece_model)
        normalized_items.append((piece, piece_type, piece_model))
    if not signatures:
        return None

    # Preserve a ordem original. O item ambiguo recebe o contexto real; os
    # demais usam copias, para que uma resposta posterior nao apague a
    # confirmacao de marca pendente.
    known_ambiguous = []
    for item in normalized_items:
        piece, piece_type, piece_model = item
        brand = detectar_marca_explicita(piece)
        known_brands = MARCAS_AMBIGUAS_POR_MODELO.get(piece_model, set())
        if known_brands and not brand:
            known_ambiguous.append(item)

    responses = []
    results = []
    unresolved = []
    promocao_encontrada = False
    for piece, piece_type, piece_model in normalized_items:
        # Cada resolução deve enxergar somente o tipo que está sendo tratado.
        # Sem esta limpeza, "modulo e bateria do G22" era detectado como tela
        # nas duas passagens, duplicando o primeiro resultado.
        effective_message = str(piece or mensagem or "")
        for other_type, aliases in ALIASES_TIPO.items():
            if other_type == piece_type:
                continue
            for alias in sorted(aliases, key=len, reverse=True):
                effective_message = re.sub(
                    r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])",
                    " ",
                    effective_message,
                    flags=re.IGNORECASE,
                )
        effective = f"{piece_type} {effective_message}".strip()
        item_context = (
            contexto
            if (piece, piece_type, piece_model) in known_ambiguous
            else dict(contexto)
        )
        # Cada item da lista pode ser um código técnico isolado (BL270,
        # GK50). Dentro de uma lista esses códigos não podem ser capturados
        # pelo atalho global, então resolve-se item por item.
        result = _resolver_codigo_catalogo_runtime(
            chat_id, effective, item_context
        )
        if result is None:
            result = _bot_processar_catalogo_base(
                chat_id, effective, item_context
            )
        if not result:
            continue
        if result.get("resultados"):
            results.extend(result.get("resultados") or [])
        response = result.get("resposta")
        if response and response != ATUAL_FALLBACK:
            response_text = str(response).strip()
            promo_text = str(promocao_atual()).strip()
            if promo_text and response_text.endswith(promo_text):
                promocao_encontrada = True
                response_text = response_text[: -len(promo_text)].rstrip()
            responses.append(f"{piece_type.title()}:\n{response_text}")
        elif response == ATUAL_FALLBACK:
            unresolved.append({"tipo": piece_type, "modelo": piece_model})
            # Não descartar silenciosamente um item da lista. Reutiliza o
            # fallback oficial sem criar um novo texto padrão.
            responses.append(
                f"{piece_type.title()} {piece_model.upper()}:\n{ATUAL_FALLBACK}"
            )

    if incomplete:
        pendencias = [{"tipo": tipo, "texto": piece} for piece, tipo in incomplete]
        if contexto.get("aguardando") == "marca_ambigua_catalogo" and known_ambiguous:
            # Primeiro conclui a ambiguidade de fabricante; depois solicita os
            # modelos que faltaram, um por vez, sem perder o estado da conversa.
            contexto["lista_consultas_pendentes"] = pendencias
            tipos_pendentes = ", ".join(tipo.title() for _, tipo in incomplete)
            modelo_ambiguo = known_ambiguous[-1][2].upper()
            responses.append(
                f"{tipos_pendentes}:\nVou pedir o modelo depois de confirmar "
                f"a marca do {modelo_ambiguo}, amg."
            )
        else:
            primeira = pendencias.pop(0)
            contexto["lista_consultas_pendentes"] = pendencias
            contexto["tipo"] = primeira["tipo"]
            contexto["marca"] = None
            contexto["modelo"] = None
            contexto["aguardando"] = "modelo"
            contexto["mensagem_consulta_pendente"] = primeira["texto"]
            _salvar(chat_id, contexto)
            responses.append(
                f"{primeira['tipo'].title()}:\nAmg, consegue confirmar o modelo?"
            )
    if not responses:
        return None
    resposta_final = "\n\n".join(responses)
    if promocao_encontrada:
        resposta_final = f"{resposta_final}\n\n{promocao_atual()}"
    return {
        "consumido": True,
        "acao": "responder_multiplos_produtos",
        "resposta": resposta_final,
        "tipo": "multi",
        "marca": contexto.get("marca"),
        "modelo": " | ".join(signatures),
        "resultados": results,
        "itens_sem_correspondencia": unresolved,
        "humano": bool(unresolved),
    }


def _mensagem_tem_lista_modelos(mensagem):
    """Detecta listas antes do atalho de código técnico.

    O resolvedor de códigos é necessário para consultas isoladas como
    ``BL270``, mas não pode capturar uma lista como ``tela A51 e A52`` e
    respondê-la como se fosse um único código.
    """
    texto = str(mensagem or "")
    if not re.search(r"(?:,|;|\be\b|\n)", texto, re.IGNORECASE):
        return False
    partes = re.split(
        r"(?:[ \t]*(?:,|;|\be\b)[ \t]*|[ \t]*\r?\n[ \t]*)",
        texto,
        flags=re.IGNORECASE,
    )
    modelos = 0
    for parte in partes:
        if assinatura_modelo(extrair_modelo_mensagem(parte)):
            modelos += 1
            if modelos >= 2:
                return True
    return False


def _mensagem_tem_vinculo_exato_no_indice(mensagem):
    """Prefer a known commercial model link over the code-shaped-token route.

    Short handset names such as K41S and 14 Pro can look like codes to the
    generic extractor. If the live product index already contains that exact
    model under the requested category, let the normal model resolver handle
    it. Battery/manufacturer codes remain on the code path because they are
    deliberately not inserted as handset compatibility entries.
    """
    tipo = detectar_tipo(mensagem)
    assinatura = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))
    if tipo not in TIPOS or not assinatura:
        return False

    marca = detectar_marca_explicita(mensagem)
    for entry in (carregar_indice().get("entries") or []):
        if entry.get("tipo") != tipo or entry.get("assinatura") != assinatura:
            continue
        if marca and not _marca_corresponde(marca, entry.get("marca")):
            continue
        if _filtrar_entries_variante_rede([entry], mensagem):
            return True
    return False


def processar_consulta_catalogo_final(chat_id, mensagem, contexto=None):
    contexto = contexto if isinstance(contexto, dict) else {}
    # A resposta curta da pergunta 4G/5G é dado de catálogo mesmo quando o
    # guard de conversa a classifica como continuação curta.
    if (
        contexto.get("aguardando") == "rede_variante_catalogo"
        and _mensagem_rede_curta(mensagem)
    ):
        pendente = _resolver_estado_pendente(chat_id, mensagem, contexto)
        if pendente:
            return pendente
    gate = _bot_conversation_gate(mensagem, contexto)
    # O guard conversa ignora "sim/isso" quando chegam isolados. Se o bot
    # acabou de perguntar uma variante do catalogo, essa resposta e dado da
    # consulta e precisa chegar ao resolvedor pendente.
    confirmacoes_curtas = {
        "sim", "isso", "exato", "exatamente", "pode ser", "isso mesmo",
    }
    if (
        contexto.get("aguardando") == "modelo_variante_catalogo"
        and gate.get("suppress")
        and _bot_normalize(mensagem) in confirmacoes_curtas
    ):
        pendente = _resolver_estado_pendente(chat_id, mensagem, contexto)
        if pendente:
            return pendente
    if gate.get("suppress"):
        return {
            "consumido": True,
            "acao": "ignorar_conversa",
            "resposta": None,
            "tipo": contexto.get("tipo"),
            "marca": contexto.get("marca"),
            "modelo": contexto.get("modelo"),
            "resultados": [],
            "humano": False,
            "guard": gate,
        }
    if gate.get("response") is not None:
        return {
            "consumido": True,
            "acao": f"responder_{str(gate.get('kind') or 'conversa').lower()}",
            "resposta": gate["response"],
            "tipo": contexto.get("tipo"),
            "marca": contexto.get("marca"),
            "modelo": contexto.get("modelo"),
            "resultados": [],
            "humano": False,
            "guard": gate,
        }
    if gate.get("kind") == "CONTEXT_PRICE":
        quote = _bot_context_quote(chat_id, contexto, mensagem)
        if quote:
            return quote
    multi = _bot_multi_piece(chat_id, mensagem, contexto)
    if multi:
        return multi
    if gate.get("kind") == "CONTEXT_CONTINUATION" and contexto.get("modelo"):
        text = _bot_normalize(mensagem)
        has_model = bool(re.search(r"\b[a-z]{1,12}\s*\d{1,4}[a-z]?\b", text))
        if not has_model:
            prefix = " ".join(str(value) for value in (contexto.get("marca"), contexto.get("modelo")) if value)
            if contexto.get("tipo") and text in {"normal", "incell", "oled", "amoled", "original", "china", "wefix", "olex", "macaquinho", "com aro", "sem aro", "s aro", "s aro", "s/aro", "c/aro"}:
                prefix = " ".join(value for value in (prefix, contexto.get("tipo")) if value)
            mensagem = f"{prefix} {mensagem}".strip()
    return _bot_processar_catalogo_base(chat_id, mensagem, contexto)


# BOT_HARDENING_CATALOG_SAFE_FALLBACK_V1
_bot_processar_catalogo_hardened = processar_consulta_catalogo_final


def processar_consulta_catalogo_final(chat_id, mensagem, contexto=None):
    result = _bot_processar_catalogo_hardened(chat_id, mensagem, contexto)
    if result and result.get("resposta") == ATUAL_FALLBACK:
        result["resposta"] = ATUAL_FALLBACK
        result["acao"] = "aguardar_confirmacao_catalogo"
        result["humano"] = True
    return result


# BOT_LISTA_PRECOS_MODELO_EXATO_V1
_processar_consulta_catalogo_com_fallback = processar_consulta_catalogo_final


def _resposta_lista_precos_exatos(result, mensagem):
    """Lista variantes do modelo exato somente quando o cliente pede valor."""
    if not result or not mensagem_pede_preco(mensagem):
        return result

    if result.get("acao") not in {"confirmar_variante_catalogo", "responder_produto"}:
        return result

    # A seleção anterior já aplica a regra comercial, mas esta camada
    # reconstrói a resposta. Reaplicar o filtro aqui evita que uma variante
    # indisponível volte a ser oferecida somente porque possui preço.
    if result.get("resposta") == "Não tem":
        result["resposta"] = ATUAL_FALLBACK
        result["humano"] = True
        return result

    resultados_disponiveis = _filtrar_rows_modelo_pedido(
        [
            row
            for row in (result.get("resultados") or [])
            if _esta_disponivel(row)
        ],
        mensagem,
    )
    resultados_disponiveis = _filtrar_rows_assinatura_exata(
        resultados_disponiveis,
        mensagem,
    )
    if not resultados_disponiveis:
        result["resposta"] = ATUAL_FALLBACK
        result["humano"] = True
        return result

    linhas = _linhas_resposta_reduzida(resultados_disponiveis, mensagem=mensagem)
    if not any(linha.startswith("* ") for linha in linhas):
        return result

    # O rodape promocional oficial encerra a resposta. Nunca acrescentar
    # pergunta ou outro texto depois dele.
    result["resposta"] = "\n".join(linhas)
    result["acao"] = "responder_lista_precos"
    result["humano"] = False
    return result


def _compor_abertura_catalogo_sucesso(result):
    """Add the affirmative opening only to a quoted, eligible catalog result.

    The shared greeting module joins this first line with the greeting, e.g.
    ``Boa tarde amg, Temos sim! FRONTAL ...``. This is gated by the final
    action and the same DISPONÍVEL + positive-price predicate used by the
    product formatter. Fallbacks, clarifications and unpriced rows stay as-is.
    """
    if not isinstance(result, dict):
        return result
    if result.get("acao") not in {
        "responder_produto",
        "responder_lista_precos",
        "responder_contexto",
    }:
        return result

    resposta = str(result.get("resposta") or "").strip()
    if not resposta or resposta == ATUAL_FALLBACK:
        return result
    if re.match(
        r"(?is)^temos\s+sim(?:\s+amg)?\s*[!?.:,]?(?:\s|$)",
        resposta,
    ):
        return result

    rows = result.get("resultados")
    if not isinstance(rows, list) or not any(
        isinstance(row, dict) and _esta_disponivel(row)
        for row in rows
    ):
        return result

    atualizado = dict(result)
    atualizado["resposta"] = f"Tem Sim\n\n{resposta}"
    return atualizado


def _marca_catalogo_canonica(valor):
    marca = normalizar_base(valor)
    if not marca:
        return ""
    for canonica, aliases in ALIASES_MARCA.items():
        if marca == normalizar_base(canonica) or marca in {
            normalizar_base(alias) for alias in aliases
        }:
            return canonica
    return marca


def _resolver_subplaca_categoria_api(chat_id, mensagem, contexto):
    """Use explicit category ancestry and explicit device links for subplates.

    The bot's SQL view exposes the leaf category only. The panel API also
    exposes its authoritative parent path. A dock or subplate quote requires
    an exact structured compatible-model link.
    """
    if detectar_tipo(mensagem) != "subplaca":
        return None
    assinatura = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))
    if not assinatura:
        return {
            "consumido": True,
            "acao": "perguntar_modelo",
            "resposta": "Qual é o modelo do aparelho?",
            "tipo": "subplaca",
            "marca": detectar_marca_explicita(mensagem),
            "modelo": "",
            "resultados": [],
            "humano": False,
        }
    marca_pedida = detectar_marca_explicita(mensagem)

    try:
        from modules import atual_catalogo_painel as panel_catalog

        categories = panel_catalog.carregar_indice()
        if not isinstance(categories, list):
            return None
        target_path = "pecas / subplacas e conectores"

        def normalized_path(value):
            return " / ".join(
                normalizar_base(part)
                for part in str(value or "").split("/")
                if normalizar_base(part)
            )

        targets = [
            category for category in categories
            if isinstance(category, dict)
            and normalizar_base(category.get("name")) == "subplacas e conectores"
            and normalized_path(category.get("path")) == target_path
            and category.get("active") is True
            and category.get("bot_enabled", True) is not False
        ]
        if len(targets) != 1:
            return None
        target = targets[0]
        category_path = normalized_path(target.get("path"))
        page = panel_catalog.carregar_produtos_categoria(
            str(target.get("id") or target.get("canonical_key") or ""),
            assinatura,
        )
    except Exception:
        return None

    # `carregar_indice()` above is database-only (`_cliente_e_fonte_atuais`
    # requires the live source endpoint to confirm database cutover). The
    # products endpoint labels its API projection `panel`, even when the rows
    # came from the database; do not mistake that transport label for Sheets.
    if not isinstance(page, dict) or page.get("source") not in {"database", "panel"}:
        return None
    items = page.get("items")
    total = page.get("total")
    if not isinstance(items, list) or type(total) is not int or total != len(items):
        return None

    candidate_rows = []
    matched_brands = set()
    seen_product_ids = set()
    requested_network = _rede_explicita_modelo(mensagem)

    def link_signature(value):
        return re.sub(r"^redmi (?=note[0-9])", "", assinatura_modelo(value))

    def exact_model_match(link):
        if not isinstance(link, dict):
            return False
        values = [link.get("model"), link.get("name"), link.get("modelo")]
        aliases = link.get("aliases") or []
        values.extend([aliases] if isinstance(aliases, str) else aliases)
        identities = {
            link_signature(value)
            for value in values
            if str(value or "").strip()
        }
        if link_signature(assinatura) not in identities:
            return False
        network = normalizar_base(link.get("network_generation"))
        if not network:
            for value in values:
                network = _rede_explicita_modelo(str(value or ""))
                if network:
                    break
        if requested_network:
            return network == requested_network
        return not network

    for item in items:
        if not isinstance(item, dict):
            continue
        product_id = str(item.get("id") or item.get("product_id") or "").strip()
        if not product_id or product_id in seen_product_ids:
            continue
        item_path = normalized_path(item.get("category_path"))
        if item_path != category_path and not item_path.startswith(category_path + " / "):
            continue
        if item.get("active") is not True:
            continue
        if normalizar_base(item.get("availability_label")) != "disponivel":
            continue
        try:
            price = Decimal(str(item.get("price")))
        except (InvalidOperation, TypeError, ValueError):
            continue
        if not price.is_finite() or price <= 0:
            continue

        links = item.get("compatible_models")
        if not isinstance(links, list) or not links:
            links = item.get("device_models")
        if not isinstance(links, list):
            continue
        exact_links = []
        for link in links:
            if not exact_model_match(link):
                continue
            brand = _marca_catalogo_canonica(
                link.get("brand") or link.get("brand_name")
            )
            if brand in {"iphone", "ipad"}:
                brand = _familia_apple_explicita(
                    link.get("model"), link.get("name"), link.get("modelo"),
                    item.get("name"), item.get("product_name"),
                    marca_raw=link.get("brand") or link.get("brand_name"),
                )
            if not brand or (marca_pedida and brand != marca_pedida):
                continue
            exact_links.append((brand, str(
                link.get("model") or link.get("name") or link.get("modelo") or ""
            ).strip()))
        if not exact_links:
            continue
        for brand, _model in exact_links:
            matched_brands.add(brand)

        suppliers = item.get("suppliers") or []
        if isinstance(suppliers, str):
            supplier_names = [suppliers.strip()] if suppliers.strip() else []
        elif isinstance(suppliers, list):
            supplier_names = [
                str(supplier.get("name") or supplier.get("supplier_name") or "").strip()
                if isinstance(supplier, dict) else str(supplier or "").strip()
                for supplier in suppliers
            ]
            supplier_names = [name for name in supplier_names if name]
        else:
            supplier_names = []

        exact_compatibilities = list(dict.fromkeys(
            f"{brand} {model}".strip()
            for brand, model in exact_links if model
        ))
        row = {
            "id": product_id,
            "product_code": str(item.get("product_code") or ""),
            "categoria": str(target.get("name") or "Subplacas e conectores"),
            "category_leaf": str(item.get("category_name") or ""),
            "category_path": str(item.get("category_path") or ""),
            "marca": exact_links[0][0],
            "modelo": str(item.get("model") or item.get("name") or ""),
            "nome_produto": str(item.get("name") or ""),
            "descricao": str(item.get("quality_name") or ""),
            "manufacturer_code": str(item.get("manufacturer_code") or ""),
            "preco": price,
            "disponibilidade": str(item.get("availability_label") or ""),
            "ativo": True,
            "compatibilidades": " / ".join(exact_compatibilities),
            "fornecedores": " / ".join(dict.fromkeys(supplier_names)),
            "produto_grupo": product_id,
            "battery_model_code": str(item.get("battery_model_code") or ""),
        }
        candidate_rows.append(row)
        seen_product_ids.add(product_id)

    if not candidate_rows or len(matched_brands) != 1:
        return None
    marca = next(iter(matched_brands))
    redmi_note = marca == "xiaomi" and assinatura.startswith("redmi note")
    consulta = re.sub(r"\b(?:xiaomi\s+)?redmi(?=\s+note\b)", "Xiaomi", mensagem, flags=re.I) if redmi_note else mensagem
    result = _finalizar_consulta(chat_id, contexto, "subplaca", marca, link_signature(assinatura), candidate_rows, consulta)
    if redmi_note and result.get("resposta"):
        result["resposta"] = re.sub(r"\bXIAOMI NOTE", "XIAOMI REDMI NOTE", result["resposta"])
    return result


def _resolver_codigo_catalogo_runtime(chat_id, mensagem, contexto):
    """Route exact battery/model codes through the live shared catalog path."""
    from modules.atual_catalogo_painel import (
        FALLBACK as CATALOG_FALLBACK,
        _codigos_tecnicos_na_mensagem,
        _codigo_externo_bateria_corresponde,
        _identificar_payload_codigo,
        _modelos_tecnicos_do_codigo,
        criar_cliente_catalogo_database,
        processar_confirmacao_codigo_modelo,
        responder_codigo_catalogo_painel,
        responder_codigo_bateria_catalogo_painel,
        usar_cliente_catalogo,
    )

    candidatos = _codigos_tecnicos_na_mensagem(mensagem)
    rede_explicita = _rede_explicita_modelo(mensagem)
    texto_mensagem = normalizar_base(mensagem)

    # ``Pro 4G``/``Pro 5G`` is a handset variant, not a technical part code.
    # The low-level extractor can join these adjacent words with a hyphen.
    if rede_explicita and re.search(
        rf"(?<![a-z0-9])pro\s+{re.escape(rede_explicita)}(?![a-z0-9])",
        texto_mensagem,
    ):
        candidatos = [
            codigo for codigo in candidatos
            if re.sub(r"[^a-z0-9]+", "", normalizar_base(codigo))
            != f"pro{rede_explicita}"
        ]

    # A Portuguese preposition immediately before a phone model ("do M6")
    # can also be mistaken for a code such as ``do-m6``. Drop it only when
    # removing that preposition yields the exact model signature and the
    # request is for a non-battery handset part; battery codes remain routed
    # through the exact-code resolver.
    model_signature = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))
    if detectar_tipo(mensagem) != "bateria" and model_signature:
        model_codes = []
        for codigo in candidatos:
            tokens_codigo = re.findall(r"[a-z0-9]+", normalizar_base(codigo))
            if len(tokens_codigo) >= 2 and tokens_codigo[0] in {
                "do", "da", "de", "dos", "das", "no", "na", "nos", "nas",
            }:
                sufixo_modelo = assinatura_modelo(" ".join(tokens_codigo[1:]))
                if sufixo_modelo == model_signature:
                    continue
            model_codes.append(codigo)
        candidatos = model_codes

    # Commercial short models (G20/A51) are handled by the normal resolver.
    # Do not fetch the category API for an unrelated technical-code route.
    if not candidatos and not (
        isinstance(contexto, dict)
        and isinstance(contexto.get("codigo_modelo_pendente"), dict)
    ):
        return None

    consulta_bateria = detectar_tipo(mensagem) == "bateria"
    pendencia_codigo = (
        isinstance(contexto, dict)
        and isinstance(contexto.get("codigo_modelo_pendente"), dict)
    )

    def _resultado_codigo(resposta, *, code, humano=False):
        return {
            "consumido": True,
            "acao": "aguardar_confirmacao_catalogo" if humano else "responder_codigo_catalogo",
            "resposta": resposta or CATALOG_FALLBACK,
            "resultados": [],
            "tipo": "bateria" if consulta_bateria else None,
            "marca": None,
            "modelo": code,
            "humano": bool(humano),
        }

    try:
        client = criar_cliente_catalogo_database()
        if client.effective_source() != "database":
            if candidatos:
                return {
                    "consumido": True,
                    "acao": "aguardar_confirmacao_catalogo",
                    "resposta": CATALOG_FALLBACK,
                    "resultados": [],
                    "tipo": "bateria" if consulta_bateria else None,
                    "humano": True,
                }
            return None
        with usar_cliente_catalogo(client, "database"):
            if chat_id and pendencia_codigo:
                indice = client.list_categories()
                confirmacao = processar_confirmacao_codigo_modelo(
                    mensagem,
                    chat_id=chat_id,
                    contexto=contexto,
                    client=client,
                    indice=indice,
                )
                if confirmacao:
                    confirmacao["humano"] = (
                        confirmacao.get("resposta") == CATALOG_FALLBACK
                    )
                    return confirmacao

            for candidato in candidatos:
                payload = _identificar_payload_codigo(candidato, client=client)
                if not isinstance(payload, dict):
                    continue

                bateria_exata = any(
                    isinstance(item, dict)
                    and _codigo_externo_bateria_corresponde(item, candidato)
                    for item in payload.get("batteries", [])
                )
                modelos_exatos = _modelos_tecnicos_do_codigo(payload, candidato)
                compatibilidade_bateria_exata = (
                    isinstance(payload.get("battery_compatibility"), dict)
                    and normalizar_base(
                        payload["battery_compatibility"].get("battery_model_code")
                    ) == normalizar_base(candidato)
                )

                tipo_explicito = detectar_tipo(mensagem)
                if tipo_explicito and tipo_explicito != "bateria":
                    guarded = _resultado_categoria_por_codigo_exato(chat_id, mensagem, contexto, tipo_explicito, candidato, payload)
                    if guarded is not None:
                        return guarded

                # Reuse this exact identifier response in the formatter. That
                # preserves IDs/status/prices and avoids a second code lookup.
                if (not tipo_explicito or tipo_explicito == "bateria") and (bateria_exata or compatibilidade_bateria_exata):
                    if bateria_exata:
                        resposta = responder_codigo_bateria_catalogo_painel(
                            candidato,
                            client=client,
                            mensagem=mensagem,
                        )
                    else:
                        resposta = responder_codigo_catalogo_painel(
                            candidato,
                            client=client,
                            payload=payload,
                        )
                    if resposta is not None:
                        return _resultado_codigo(
                            resposta,
                            code=candidato,
                            humano=resposta == CATALOG_FALLBACK,
                        )

                if modelos_exatos:
                    return _resultado_codigo(
                        CATALOG_FALLBACK,
                        code=candidato,
                        humano=True,
                    )

                # An explicit battery query with a code-shaped token but no
                # exact battery/model mapping must not fall through to nearby
                # names or handset guesses. This result lives only for this
                # request; the next message performs a fresh API lookup.
                if consulta_bateria and not bateria_exata and not compatibilidade_bateria_exata and not modelos_exatos:
                    return _resultado_codigo(
                        CATALOG_FALLBACK,
                        code=candidato,
                        humano=True,
                    )
        return None
    except Exception as error:
        print(
            "[CATALOG CODE] exact lookup failed:",
            type(error).__name__,
            flush=True,
        )
        if consulta_bateria and candidatos:
            return _resultado_codigo(
                CATALOG_FALLBACK,
                code=candidatos[0],
                humano=True,
            )
        return None


def processar_consulta_catalogo_final(chat_id, mensagem, contexto=None):
    contexto = contexto if isinstance(contexto, dict) else {}
    from modules.panel_db_catalog import catalog_request_scope

    with catalog_request_scope():
        pendente = _resolver_modelo_numerico_pendente(
            chat_id,
            mensagem,
            contexto,
        )
        if pendente is not None:
            pendente = _resposta_lista_precos_exatos(pendente, mensagem)
            if (pendente.get("resposta") == "Vou verificar"
                    and str(pendente.get("marca") or "").strip()):
                marca_confirmada = str(pendente["marca"]).strip()
                modelo_confirmado = str(pendente.get("modelo") or "").strip()
                consulta_confirmada = f"tela {marca_confirmada} {modelo_confirmado}"
                return _resolver_assinatura(
                    chat_id,
                    contexto,
                    assinatura_modelo(_normalizar_modelo_solicitado(consulta_confirmada)),
                    formatar_modelo(f"{marca_confirmada} {modelo_confirmado}"),
                    consulta_confirmada,
                    tipo=pendente.get("tipo") or "tela",
                    marca_explicita=marca_confirmada,
                    permitir_contexto=False,
                )
            return _compor_abertura_catalogo_sucesso(pendente)

        assinatura_numerica = _consulta_numerica_sem_marca(
            mensagem,
            contexto,
        )
        if assinatura_numerica:
            resultado = _pedir_marca_modelo_numerico(
                chat_id,
                mensagem,
                contexto,
                assinatura_numerica,
            )
            return _compor_abertura_catalogo_sucesso(resultado)

        # An explicit category + model query has precedence over technical-code
        # parsing. In phrases such as "placa sub do A31", the preposition "do"
        # must not turn the commercial model into the synthetic code "do-A31".
        subplaca = _resolver_subplaca_categoria_api(
            chat_id,
            mensagem,
            contexto,
        )
        if subplaca is not None:
            result = subplaca
            result = _resposta_lista_precos_exatos(result, mensagem)
            return _compor_abertura_catalogo_sucesso(result)

        if (
            not _mensagem_tem_lista_modelos(mensagem)
            and not _mensagem_tem_vinculo_exato_no_indice(mensagem)
        ):
            codigo = _resolver_codigo_catalogo_runtime(chat_id, mensagem, contexto)
            if codigo is not None:
                return codigo

        result = _processar_consulta_catalogo_com_fallback(
            chat_id,
            mensagem,
            contexto,
        )
        result = _resposta_lista_precos_exatos(result, mensagem)
        return _compor_abertura_catalogo_sucesso(result)


# Pre-aquece o indice em background no startup para evitar cold start lento.
def _preaquecer_indice():
    def _run():
        try:
            carregar_indice(force=True)
        except Exception:
            pass
    try:
        import threading as _t
        _t.Thread(target=_run, name='index-prewarm', daemon=True).start()
    except Exception:
        pass

# Fresh per-message snapshots supersede the unused global prewarming.


# PERF_SCOPED_API_INDEX_CANDIDATE_V1
# One message-local snapshot, never a second persistent catalog/cache.
# Exact code evidence never overrides an explicit requested category.
_CATEGORY_CODE_PHONE_RESOLVED = ContextVar("atual_category_code_phone_resolved", default=False)


def _pedir_modelo_categoria_codigo(chat_id, mensagem, contexto, tipo):
    _limpar_estado_consulta(contexto)
    contexto["tipo"] = tipo
    contexto["marca"] = detectar_marca_explicita(mensagem)
    contexto["aguardando"] = "modelo"
    _salvar(chat_id, contexto)
    label = ROTULOS_CATEGORIA.get(tipo, tipo.replace("_", " ").upper())
    return {"consumido": True, "acao": "perguntar_modelo", "resposta": f"Amg, qual é o modelo do aparelho para consultar {label}?",
            "tipo": tipo, "marca": contexto.get("marca"), "modelo": None, "resultados": [], "humano": False}


def _identidades_phone_codigo_exatas(payload, codigo):
    """Use literal structured model records; never clean dirty names into phones."""
    from modules import atual_catalogo_painel as panel
    compact = re.sub(r"[^a-z0-9]", "", normalizar_base(codigo))
    identities = {}
    for item in payload.get("models", []):
        if not isinstance(item, dict):
            continue
        aliases = item.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        if not any(re.sub(r"[^a-z0-9]", "", normalizar_base(alias)) == compact for alias in aliases):
            continue
        brand = str(item.get("brand") or item.get("brand_name") or "").strip()
        model = str(item.get("model") or "").strip()
        network = str(item.get("network_generation") or "").strip().upper()
        if not brand or not model:
            return None
        if compact in re.sub(r"[^a-z0-9]", "", normalizar_base(model)):
            continue  # Commercial shorthand is not a technical-code alias.
        if "/" in model or _regex_termos_corte_modelo().search(normalizar_base(model)):
            return None  # Preserve dirty/compound ambiguity; do not strip quality/aro.
        embedded = _rede_explicita_modelo(model)
        if network and embedded and normalizar_base(network) != embedded:
            return None
        key = (normalizar_base(brand), normalizar_base(model), network)
        identities[key] = {"brand": brand, "model": model, "network": network}
    return list(identities.values())


def _resultado_categoria_por_codigo_exato(chat_id, mensagem, contexto, tipo, codigo, payload):
    from modules import atual_catalogo_painel as panel
    physical = any(isinstance(x, dict) and panel._codigo_externo_bateria_corresponde(x, codigo) for x in payload.get("batteries", []))
    mapping = payload.get("battery_compatibility")
    physical = physical or (isinstance(mapping, dict) and normalizar_base(mapping.get("battery_model_code")) == normalizar_base(codigo))
    phones = _identidades_phone_codigo_exatas(payload, codigo)
    if physical:  # Includes battery/phone collisions: never infer handset compatibility.
        return _pedir_modelo_categoria_codigo(chat_id, mensagem, contexto, tipo)
    if phones is None:
        return _pedir_modelo_categoria_codigo(chat_id, mensagem, contexto, tipo)
    if not phones:
        return None
    if len(phones) != 1:
        return _pedir_modelo_categoria_codigo(chat_id, mensagem, contexto, tipo)
    phone = phones[0]
    requested_brand = detectar_marca_explicita(mensagem)
    if requested_brand and not _marca_corresponde(requested_brand, normalizar_base(phone["brand"])):
        return _pedir_modelo_categoria_codigo(chat_id, mensagem, contexto, tipo)
    requested_network = _rede_explicita_modelo(mensagem)
    proven_network = normalizar_base(phone["network"]) or _rede_explicita_modelo(phone["model"])
    if requested_network and proven_network and requested_network != proven_network:
        return _pedir_modelo_categoria_codigo(chat_id, mensagem, contexto, tipo)
    identity = " ".join(x for x in (phone["brand"], phone["model"], phone["network"] if not _rede_explicita_modelo(phone["model"]) else "") if x)
    compact = re.sub(r"[^a-z0-9]", "", normalizar_base(codigo))
    pattern = r"(?<![a-z0-9])" + r"[\s.,-]*".join(re.escape(c) for c in compact) + r"(?![a-z0-9])"
    rewritten, count = re.subn(pattern, identity, mensagem, flags=re.I)
    if count != 1 or detectar_tipo(rewritten) != tipo:
        return _pedir_modelo_categoria_codigo(chat_id, mensagem, contexto, tipo)
    token = _CATEGORY_CODE_PHONE_RESOLVED.set(True)
    try:
        return processar_consulta_catalogo_final(chat_id, rewritten, contexto)
    finally:
        _CATEGORY_CODE_PHONE_RESOLVED.reset(token)


def _resolver_categoria_explicita_por_codigo(chat_id, mensagem, contexto):
    tipo = detectar_tipo(mensagem)
    if _CATEGORY_CODE_PHONE_RESOLVED.get() or tipo is None or tipo == "bateria" or _mensagem_tem_lista_modelos(mensagem) or _parece_mensagem_de_pedido(mensagem):
        return None
    from modules import atual_catalogo_painel as panel
    candidates = panel._codigos_tecnicos_na_mensagem(mensagem)
    network = _rede_explicita_modelo(mensagem)
    signature = assinatura_modelo(_normalizar_modelo_solicitado(mensagem))
    commercial_brand_words = {"lg", "moto", "motorola", "samsung", "galaxy", "apple", "iphone", "xiaomi", "redmi", "poco", "nokia", "realme", "oppo", "infinix", "huawei", "honor", "asus", "sony", "lenovo", "zte", "oneplus", "mi"}
    filtered = []
    for code in candidates:
        compact = re.sub(r"[^a-z0-9]", "", normalizar_base(code))
        if network and compact == "pro"+network:
            continue
        tokens = re.findall(r"[a-z0-9]+", normalizar_base(code))
        # The extractor manufactures LG-K12 from the words "LG K12".
        # Skip only that exact brand+requested-commercial-model compound.
        # Factory prefixes SM/XT and all network suffixes remain untouched.
        if len(tokens) >= 2 and tokens[0] in commercial_brand_words and assinatura_modelo(" ".join(tokens[1:])) == signature:
            continue
        if len(tokens) >= 2 and tokens[0] in {"do","da","de","dos","das","no","na","nos","nas"} and assinatura_modelo(" ".join(tokens[1:])) == signature:
            continue
        filtered.append(code)
    if not filtered:
        return None
    try:
        client = panel.criar_cliente_catalogo_database()
        client.require_database_source()
        proven = []
        for code in filtered:
            payload = panel._identificar_payload_codigo(code, client=client)
            if not isinstance(payload, dict):
                continue
            physical = any(isinstance(x, dict) and panel._codigo_externo_bateria_corresponde(x, code) for x in payload.get("batteries", []))
            mapping = payload.get("battery_compatibility")
            physical = physical or (isinstance(mapping, dict) and normalizar_base(mapping.get("battery_model_code")) == normalizar_base(code))
            phones = _identidades_phone_codigo_exatas(payload, code)
            if physical or phones is None or phones:
                proven.append((code,payload))
        if len(proven) > 1:
            return _pedir_modelo_categoria_codigo(chat_id, mensagem, contexto, tipo)
        if proven:
            return _resultado_categoria_por_codigo_exato(chat_id, mensagem, contexto, tipo, *proven[0])
    except Exception:
        return None  # Original resolver retains its existing failure policy.
    return None


def _codigo_bateria_api_comprovado(chat_id, mensagem, contexto):
    """Avoid a handset prefetch only after exact physical-code proof in the API."""
    if detectar_tipo(mensagem) != "bateria" or detectar_marca_explicita(mensagem):
        return None
    if _mensagem_tem_lista_modelos(mensagem) or _parece_mensagem_de_pedido(mensagem):
        return None
    from modules import atual_catalogo_painel as panel
    codes = panel._codigos_tecnicos_na_mensagem(mensagem)
    if len(codes) != 1:
        return None
    client = panel.criar_cliente_catalogo_database()
    client.require_database_source()
    payload = panel._identificar_payload_codigo(codes[0], client=client)
    if not isinstance(payload, dict):
        return None
    exact = any(isinstance(item, dict) and panel._codigo_externo_bateria_corresponde(item,codes[0]) for item in payload.get("batteries",[]))
    mapping = payload.get("battery_compatibility")
    exact = exact or (isinstance(mapping,dict) and normalizar_base(mapping.get("battery_model_code")) == normalizar_base(codes[0]))
    if exact:
        # The original code route reads the same request-local GET payload;
        # handset-looking codes without physical proof never take this route.
        return _resolver_codigo_catalogo_runtime(chat_id,mensagem,contexto)
    return None


def _carregar_indice_consulta_api(mensagem, contexto):
    # Candidate IDs are also refreshed for every message; caching them across
    # messages can hide category, model, code, or availability changes.
    return _carregar_indice_consulta_api_real(mensagem, contexto)

def _carregar_indice_consulta_api_real(mensagem, contexto):
    """API candidate IDs plus a bounded live-view complement for group links.

    The API is a hint, not an alternative price/compatibility authority. All
    formatter rows and inventory codes come from one RR READ ONLY snapshot.
    Broad/unsupported requests retain the original resolver unchanged.
    """
    gate = _bot_conversation_gate(mensagem, contexto)
    if gate.get("suppress") or gate.get("response") is not None or gate.get("kind") == "CONTEXT_PRICE":
        return None
    tipo = detectar_tipo(mensagem)
    if tipo not in {"tela", "bateria", "botao", "tampa", "sensor", "aro", "cor"} or _parece_mensagem_de_pedido(mensagem):
        return None
    if _mensagem_tem_lista_modelos(mensagem) or "/" in str(mensagem) or contexto.get("lista_consultas_pendentes"):
        return None
    if _consulta_numerica_sem_marca(mensagem, contexto):
        return None
    modelo = _normalizar_modelo_solicitado(mensagem)
    assinatura = assinatura_modelo(modelo)
    marca = detectar_marca_explicita(mensagem)
    if marca == "tablet samsung":
        return None
    needle = re.sub(r"[^a-z0-9]+", "", assinatura)
    for prefix in ("motorola", "samsung", "xiaomi", "iphone", "galaxy", "redmi", "poco", "moto", "ipad", "mi"):
        if needle.startswith(prefix) and len(needle) > len(prefix):
            needle = needle[len(prefix):]
            break
    if len(needle) < 2 or not re.search(r"[a-z0-9]", needle):
        return None
    started = time.monotonic()
    try:
        from modules import atual_catalogo_painel as panel
        from modules.panel_db_catalog import catalog_request_scope
        from uuid import UUID
        from concurrent.futures import ThreadPoolExecutor
        from contextvars import copy_context
        with catalog_request_scope():
            client = panel.criar_cliente_catalogo_database()
            metadata_client = panel.criar_cliente_catalogo_database()
            # Independent authenticated GETs; each client owns its opener.
            # The copied contexts share only this message's locked GET memo.
            with ThreadPoolExecutor(max_workers=2,thread_name_prefix="catalog-api-meta") as pool:
                source_future = pool.submit(copy_context().run,client.require_database_source)
                categories_future = pool.submit(copy_context().run,metadata_client.list_categories)
                source_future.result()
                categories = categories_future.result()
            category_names = {
                "tela": {"telas/frontais", "telas", "tela", "frontais"},
                "bateria": {"baterias", "bateria"},
                "botao": {"botoes externos", "botoes", "botoes power, volume e home", "baterias tipo botao"},
                "tampa": {"tampas traseiras", "tampas e vidros traseiros", "tampas", "tampa traseira"},
                "sensor": {"biometria", "biometria e sensores", "sensores", "face id e biometria facial"},
                "aro": {"frames e aros", "aros", "aro"},
                "cor": {"cor", "cores"},
            }[tipo]
            targets = [c for c in categories if normalizar_base(c.get("name")) in category_names
                       and c.get("active") is True and c.get("bot_enabled", True) is not False]
            if len(targets) != 1:
                return None
            query = " ".join(x for x in (marca, modelo, _rede_explicita_modelo(mensagem)) if x)
            api_ids = set()
            api_codes = {}
            offset = 0
            total = None
            while True:
                page = client.search_products(str(targets[0]["id"]), query, limit=250, offset=offset)
                items = page.get("items"); page_total = page.get("total")
                if not isinstance(items, list) or type(page_total) is not int or page_total < 0 or page_total > 1000:
                    return None
                if total is None:
                    total = page_total
                if page_total != total or len(items) != min(250, total-offset):
                    return None
                for item in items:
                    identity = str(item.get("id") or "")
                    UUID(identity)
                    if identity in api_ids:
                        return None
                    api_ids.add(identity)
                    api_codes[identity] = str(item.get("product_code") or "")
                offset += len(items)
                if offset == total:
                    break
                if not items:
                    return None
        api_elapsed = time.monotonic()-started
        brand_values = sorted({normalizar_base(x) for x in (ALIASES_MARCA.get(marca, set()) | {marca}) if x}) if marca else []
        with conectar() as connection:
            connection.set_session(isolation_level="REPEATABLE READ", readonly=True, autocommit=False)
            with connection.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute("SET LOCAL statement_timeout='1500ms'")
                cursor.execute(r"""
                    SELECT v.id,v.categoria,v.marca,v.modelo,v.descricao,
                           v.compatibilidades,v.manufacturer_code,v.preco,
                           v.disponibilidade,v.ativo
                    FROM catalog.v_bot_products_live v
                    WHERE v.ativo=true AND upper(btrim(v.disponibilidade)) IN ('DISPONÍVEL','DISPONIVEL')
                      AND (%s::text[]='{}'::text[] OR lower(v.marca)=ANY(%s::text[]))
                      AND (v.id::text=ANY(%s::text[]) OR
                        regexp_replace(regexp_replace(replace(lower(COALESCE(v.compatibilidades,'')),'+',' plus '), '\m[45]g\M',' ','g'),'[^a-z0-9]+','','g') LIKE %s)
                    ORDER BY v.categoria,v.marca,v.modelo,v.id LIMIT 601
                    """, (brand_values,brand_values,sorted(api_ids),'%'+needle+'%'))
                rows = [dict(x) for x in cursor.fetchall()]
                if len(rows) > 600:
                    return None
                # product_code é a identidade comercial do cadastro e entra na
                # deduplicação do renderizador; a view não expõe essa coluna.
                for linha in rows:
                    linha["product_code"] = api_codes.get(str(linha["id"]), "")
                ids = [str(x["id"]) for x in rows]
                names = {};suppliers = {};codigos = defaultdict(list)
                if ids:
                    cursor.execute("SELECT id,nome FROM catalog.bot_product_names() WHERE id::text=ANY(%s::text[])", (ids,))
                    names = {str(x["id"]):str(x["nome"] or "") for x in cursor.fetchall()}
                    cursor.execute("SELECT id,fornecedores FROM catalog.bot_product_suppliers() WHERE id::text=ANY(%s::text[])", (ids,))
                    suppliers = {str(x["id"]):str(x["fornecedores"] or "") for x in cursor.fetchall()}
                    cursor.execute(r"""SELECT origem,texto_modelo,codigo,marca FROM catalog.bot_model_code_map()
                        WHERE lower(btrim(origem))='inventory' AND
                        regexp_replace(regexp_replace(replace(lower(COALESCE(texto_modelo,'')),'+',' plus '), '\m[45]g\M',' ','g'),'[^a-z0-9]+','','g') LIKE %s""", ('%'+needle+'%',))
                    for item in cursor.fetchall():
                        code = str(item["codigo"] or "").strip()
                        key = assinatura_modelo(item["texto_modelo"])
                        if code and code.casefold() not in {"não localizado", "nao localizado"} and key:
                            codigos[key].append({"codigo":code,"marca":normalizar_base(item["marca"] or ""),"origem":str(item["origem"] or "").strip().casefold(),"modelo":str(item["texto_modelo"] or "").strip()})
        index = _indexar_rows_catalogo(rows,codigos,names,suppliers)
        index["_scoped_profile"] = {"api_ms":round(api_elapsed*1000,3),"total_load_ms":round((time.monotonic()-started)*1000,3),"api_products":len(api_ids),"view_rows":len(rows),"entries":len(index["entries"]),"persistent_cache":False}
        return index
    except Exception:
        # Do not serve a partial scope on API/SQL/source failure.
        return None


_processar_catalogo_sem_escopo_api = processar_consulta_catalogo_final

PANEL_PRIORITY_CATEGORY_NAMES = frozenset({
    "Acessórios", "Capas e proteção", "Películas", "caixa som", "Carregadores e fontes",
    "Cabos e adaptadores", "Energia portátil", "Suportes e acessórios veiculares",
    "Memória e armazenamento", "Subplacas e conectores", "Subplaca de carga",
    "Dock de carga", "Conector de carga avulso", "Chassis e estrutura", "Frames e aros",
    "Câmeras", "Câmera frontal", "Câmera traseira", "Lentes e vidros de câmera",
    "Tampas e vidros traseiros", "Tampas traseiras",
})


def _resolver_categoria_painel_prioritaria(chat_id, mensagem, contexto, gate):
    """Resolve explicit non-legacy categories through the database catalog API first.

    Accessories, charging boards/connectors, frames/aros, cameras/lenses and
    back covers have their own taxonomy aliases and product aliases in the
    panel. The legacy type index cannot express all of them safely, so the
    panel resolver is authoritative for these families while tela/bateria keep
    the legacy path unchanged, except when a custom operator product alias is
    explicitly present in the message.
    """
    if (not isinstance(mensagem, str) or not mensagem.strip()
            or gate.get("suppress") or gate.get("response") is not None
            or gate.get("kind") == "CONTEXT_PRICE"
            or _parece_mensagem_de_pedido(mensagem)):
        return None
    try:
        from modules import atual_catalogo_painel as panel
        if detectar_tipo(mensagem) in {"tela", "bateria"}:
            if not panel.tem_alias_produto_painel(mensagem):
                return None
        with panel.catalog_fresh_read_scope():
            indice = panel.carregar_indice()
            if not isinstance(indice, list):
                return None
            corr = panel._categorias_correspondentes(mensagem, indice, include_legacy=True)
            if not corr:
                return None
            nomes = [str(categoria.get("name") or "") for categoria, _alias in corr
                     if isinstance(categoria, dict)]
            if not nomes or any(not isinstance(categoria, dict) for categoria, _alias in corr):
                return None
            prioritarias = True
            for categoria, _alias in corr:
                if not isinstance(categoria, dict):
                    prioritarias = False
                    break
                nome = str(categoria.get("name") or "")
                if nome not in PANEL_PRIORITY_CATEGORY_NAMES and panel._categoria_legacy(categoria):
                    prioritarias = False
                    break
            apenas_apelido_custom = all(
                panel._normalizar_consulta(alias) in {
                    panel._normalizar_consulta(valor)
                    for valor in panel._aliases_custom_categoria(categoria)
                }
                for categoria, alias in corr
                if isinstance(categoria, dict)
            )
            if not (prioritarias or apenas_apelido_custom):
                return None
            resposta = panel.responder_consulta_categoria_painel(
                mensagem, indice=indice, include_legacy=True,
            )
        if not isinstance(resposta, str) or not resposta.strip():
            return None
        clean = resposta.strip()
        if clean == getattr(panel, "FALLBACK", "Vou verificar !") or clean == ATUAL_FALLBACK:
            return None
        return {
            "consumido": True,
            "acao": "responder_catalogo_painel",
            "resposta": clean,
            "tipo": None,
            "marca": None,
            "modelo": None,
            "resultados": [],
            "humano": False,
        }
    except Exception as exc:
        print("[CATALOG PANEL] consulta não resolvida:", type(exc).__name__, flush=True)
        return None


def processar_consulta_catalogo_final(chat_id, mensagem, contexto=None):
    if isinstance(mensagem, str) and re.fullmatch(
        r"\s*bateria\s+(?:(?:do|da|de|para)\s+)?(?:(?:motorola|moto)\s+)?g64[?!.\s]*",
        mensagem, re.IGNORECASE,
    ):
        mensagem = "bateria Moto G64 5G"
    contexto = contexto if isinstance(contexto, dict) else {}
    from modules.panel_db_catalog import catalog_request_scope
    from modules.atual_catalogo_painel import catalog_fresh_read_scope, preparar_consulta_pecas
    mensagem = preparar_consulta_pecas(unir_formato_tela(str(mensagem or "")))
    texto_pedido = normalizar_base(mensagem)
    vidro = bool(re.search(r"\bvidros?\b", texto_pedido)
                 and not re.search(r"\b(?:com |sem |[cs]/)vidro\b", texto_pedido)
                 and detectar_tipo(mensagem) in (None, "tela"))
    vidro_token = _VIDRO_AVULSO.set(vidro)
    _ja_no_escopo = _QUERY_FRESH_READ_REQUIRED.get()
    index_token = None if _ja_no_escopo else _QUERY_LOCAL_INDEX.set(None)
    fresh_token = None if _ja_no_escopo else _QUERY_FRESH_READ_REQUIRED.set(True)
    try:
        with catalog_request_scope(), catalog_fresh_read_scope():
            gate = _bot_conversation_gate(mensagem,contexto)
            if not gate.get("suppress") and gate.get("response") is None and gate.get("kind") != "CONTEXT_PRICE":
                try:
                    code = _codigo_bateria_api_comprovado(chat_id,mensagem,contexto)
                except Exception:
                    code = None
                if code is not None:
                    return code
            if (detectar_tipo(mensagem) == "subplaca"
                    and not gate.get("suppress") and gate.get("response") is None
                    and gate.get("kind") != "CONTEXT_PRICE"
                    and not _mensagem_tem_lista_modelos(mensagem)
                    and not _parece_mensagem_de_pedido(mensagem)):
                subplate = _resolver_subplaca_categoria_api(chat_id, mensagem, contexto)
                if (subplate is not None and subplate.get("acao") == "responder_produto"
                        and not subplate.get("humano")):
                    return _compor_abertura_catalogo_sucesso(subplate)
            panel_category = _resolver_categoria_painel_prioritaria(
                chat_id, mensagem, contexto, gate,
            )
            if panel_category is not None:
                return panel_category
            category_code = _resolver_categoria_explicita_por_codigo(chat_id, mensagem, contexto)
            if category_code is not None:
                return category_code
            snapshot = _carregar_indice_consulta_api(mensagem, contexto)
            if snapshot is not None:
                _QUERY_LOCAL_INDEX.set(snapshot)
            return _processar_catalogo_sem_escopo_api(chat_id,mensagem,contexto)
    finally:
        _VIDRO_AVULSO.reset(vidro_token)
        if fresh_token is not None:
            _QUERY_FRESH_READ_REQUIRED.reset(fresh_token)
        if index_token is not None:
            _QUERY_LOCAL_INDEX.reset(index_token)
