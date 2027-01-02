import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from contextvars import ContextVar
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from modules.bot_console_preview_context import current_capture as _bot_console_capture


_AGRADECIMENTO_COM_CONSULTA = "Eu quem Agradeço Amg !"
_RESPOSTA_AGRADECIMENTO_ATUAL = ContextVar("atual_bot_ack_with_catalog", default="")
_RESPOSTA_CURTA_SEPARACAO = ContextVar("atual_bot_short_separation", default=False)


def _bot_console_handoff_decision(evento):
    """Keep preview requests out of operational human-handoff records."""
    if _bot_console_capture() is not None:
        return "CONTINUE", None
    from modules.pending_human_runtime import inbound_handoff_decision

    return inbound_handoff_decision(evento)


from modules.waha_session_routing import (
    parse_session_url_map as _parse_waha_session_url_map,
    resolve_waha_url_for_payload as _resolve_waha_url_for_payload,
)

from modules.atual_pre_fluxo import (
    tratar_classificacao_pre_fluxo,
)

from modules.atual_consulta_generica import (
    tratar_consulta_generica_modular,
)

from modules.atual_orcamento import (
    selecionar_por_mensagem as prd_selecionar_orcamento,
)
from modules.atual_classificacao import (
    classificar_pre_fluxo as atual_classificar_pre_fluxo,
    eh_continuacao_acessorio as atual_eh_continuacao_acessorio,
    resposta_catalogo as atual_resposta_catalogo,
)

from modules.atual_classificacao import (
    classificar_pre_fluxo as atual_classificar_pre_fluxo,
    resposta_catalogo as atual_resposta_catalogo,
)

from modules.atual_saudacoes import (
    analisar_saudacao as atual_analisar_saudacao,
    eh_saudacao_pura as atual_eh_saudacao_pura,
    resposta_saudacao_pura as atual_resposta_saudacao_pura,
    aplicar_saudacao_na_resposta as atual_aplicar_saudacao,
)
from modules.atual_descoberta import (
    detectar_tipo as atual_detectar_tipo,
    detectar_marca_flexivel as atual_detectar_marca_flexivel,
    extrair_modelo_curto as atual_extrair_modelo_curto,
    eh_consulta_modelos as atual_eh_consulta_modelos,
    eh_pergunta_trabalha_marca as atual_eh_pergunta_trabalha,
    resposta_modelos_marca as atual_resposta_modelos_marca,
    sugerir_modelo_aproximado as atual_sugerir_modelo_aproximado,
    nome_marca as atual_nome_marca,
)

from modules.atual_orcamento import selecionar_por_mensagem
from core_bot.confirmacoes import resposta_confirmacao
from modules.atual_aliases import (
    ALIASES_MARCA as ATUAL_ALIASES_CORRECAO,
)

from modules.atual_estilo import (
    PROMOCAO as ATUAL_PROMOCAO,
    perguntar_marca as atual_perguntar_marca,
    perguntar_modelo as atual_perguntar_modelo,
)

from core_bot.confirmacoes import (
    resolver_confirmacao_marca as core_resolver_confirmacao_marca,
    formatar_modelo_exibicao as core_formatar_modelo_exibicao,
)
from modules.atual_config import (
    ALIASES_MARCA as ATUAL_ALIASES_MARCA,
    TERMOS_CONFIRMACAO_SIM,
    TERMOS_CONFIRMACAO_NAO,
    NOMES_MARCAS,
)

from core_bot.contexto_consulta import (
    detectar_consulta_generica as core_detectar_consulta_generica,
    mensagem_continua_identificacao_pendente as core_mensagem_continua_identificacao_pendente,
    resetar_contexto_consulta as core_resetar_contexto_consulta,
    pode_iniciar_nova_consulta as core_pode_iniciar_nova_consulta,
)
from modules.atual_config import (
    ALIASES_CONSULTA as ATUAL_ALIASES_CONSULTA,
    ESTADOS_BLOQUEIAM_NOVA_CONSULTA,
)

from core_bot.respostas import normalizar_resposta_saida as core_normalizar_saida
from modules.atual_config import (
    FALLBACK as ATUAL_FALLBACK,
    TERMOS_PROIBIDOS_RESPOSTA as ATUAL_TERMOS_PROIBIDOS_RESPOSTA,
    RESPOSTAS_AUTOMATICAS_PROIBIDAS,
    SEPARATION_REPLY as ATUAL_SEPARATION_REPLY,
)

from modules.atendimento import atender_mensagem
from modules.contexto import (
    obter_contexto,
    salvar_contexto,
)
from modules.intervencoes import registrar_intervencao
from modules.normalizacao import normalizar_texto
from modules.respostas_produtos import (
    filtrar_disponiveis,
    formatar_preco,
)

from modules.atual_prioridade_pistas import (
    processar_consulta_prioritaria as atual_processar_consulta_prioritaria,
)




# PEDIDOS_DESATIVADOS
# O chatbot permanece disponível para consulta de catálogo e atendimento
# básico. Carrinho, seleção para pedido, fechamento e persistência de pedidos
# não fazem mais parte do runtime.
def atual_tratar_pedido_contextual(*_args, **_kwargs):
    return None


def atual_adicionar_ao_pedido(*_args, **_kwargs):
    return None


def atual_eh_intencao_pedido(*_args, **_kwargs):
    return False


def atual_extrair_quantidade(*_args, **_kwargs):
    return 1


def tratar_pedido_contextual_prd(*_args, **_kwargs):
    return None


def tratar_adicao_prd(*_args, **_kwargs):
    return None

from modules.atual_resiliencia import (
    processar_evento_resiliente,
    extrair_texto as resiliencia_extrair_texto,
)

from modules.atual_proxima_pergunta import (
    processar_proxima_pergunta as atual_processar_proxima_pergunta,
)

from modules.atual_entrada_consulta import (
    processar_entrada_consulta as atual_processar_entrada_consulta,
)

from modules.atual_saudacao_guard import (
    tratar_saudacao_pura as atual_tratar_saudacao_pura_guard,
)

from modules.atual_consulta_catalogo_final import (
    processar_consulta_catalogo_final as atual_processar_consulta_catalogo_final,
    detectar_tipo as core_detectar_tipo_contexto,
    _ESTADO_MODELO_NUMERICO_SEM_MARCA as CORE_MODELO_NUMERICO_SEM_MARCA,
)
from modules.runtime_guard import (
    conversation_gate as atual_conversation_gate,
    strip_emojis as atual_strip_emojis,
    is_non_text_media as atual_is_non_text_media,
)
from modules.atual_escopo_atendimento import (
    tem_pista_tela_ou_bateria,
)
from modules.atual_separacao import (
    candidatos_cotacao_reserva as atual_candidatos_cotacao_reserva,
    cotacoes_legadas_reserva as atual_cotacoes_legadas_reserva,
    eh_intencao_separacao as atual_eh_intencao_separacao,
    extrair_indice_opcao as atual_extrair_indice_opcao_separacao,
    extrair_quantidade_resposta as atual_extrair_quantidade_resposta,
    extrair_quantidade_separacao as atual_extrair_quantidade_separacao,
    resolver_cotacoes_legadas_reserva as atual_resolver_cotacoes_legadas_reserva,
    resposta_falha_separacao as atual_resposta_falha_separacao,
    resposta_intencao_separacao as atual_resposta_intencao_separacao,
    RESERVATION_REPLY as ATUAL_RESERVATION_REPLY,
    registrar_cotacao_reserva as atual_registrar_cotacao_reserva,
    solicitacao_separacao_multipla as atual_solicitacao_separacao_multipla,
    tipo_intencao_separacao as atual_tipo_intencao_separacao,
)

router = APIRouter()

WAHA_URL = os.getenv(
    "WAHA_URL",
    "http://waha:3000",
).rstrip("/")

WAHA_API_KEY = os.getenv(
    "WAHA_API_KEY",
    "",
)

WAHA_SESSION = os.getenv(
    "WAHA_SESSION",
    "atual",
)
WAHA_SESSION_URLS = _parse_waha_session_url_map(
    os.getenv("WAHA_SESSION_URLS_JSON", "")
)
if WAHA_SESSION_URLS:
    print(
        "[WAHA ROUTING] session overrides configured:",
        ",".join(sorted(WAHA_SESSION_URLS)),
        flush=True,
    )

OPERADOR_CHAT_ID = os.getenv(
    "WAHA_OPERADOR_CHAT_ID",
    "",
).strip()

_ATUAL_TYPING_STATE = threading.local()

# Eventos recebidos muito depois do momento original não devem disparar uma
# resposta fora de contexto. O limite é configurável e conservador.
def _atual_inbound_max_age_seconds():
    try:
        return max(30, int(os.getenv("ATUAL_INBOUND_MAX_AGE_SECONDS", "120")))
    except (TypeError, ValueError):
        return 120


def _atual_event_age_seconds(evento):
    """Retorna a idade do evento WAHA em segundos, quando disponível."""
    if not isinstance(evento, dict):
        return None
    payload = evento.get("payload") or {}
    raw = payload.get("timestamp") or evento.get("timestamp")
    if raw in (None, ""):
        return None
    try:
        timestamp = float(raw)
        if timestamp > 10_000_000_000:
            timestamp /= 1000.0
        return time.time() - timestamp
    except (TypeError, ValueError, OverflowError):
        return None


def _atual_event_is_stale(evento):
    age = _atual_event_age_seconds(evento)
    if age is None:
        return False
    return age > _atual_inbound_max_age_seconds()


def _atual_response_is_expired():
    """Impede saída se o processamento do webhook ultrapassar o limite."""
    state = getattr(_ATUAL_TYPING_STATE, "state", None)
    started = state.get("started_at") if isinstance(state, dict) else None
    if started is None:
        return False
    return (time.monotonic() - started) > _atual_inbound_max_age_seconds()


def _atual_test_mode_enabled():
    return os.getenv("ATUAL_TEST_MODE", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _post_waha_request(endpoint, dados, *, max_attempts):
    if _atual_test_mode_enabled():
        print(
            "[WAHA TEST] envio externo bloqueado",
            endpoint,
            flush=True,
        )
        return {
            "ok": True,
            "test_mode": True,
            "external_send": False,
            "endpoint": endpoint,
        }

    corpo = json.dumps(
        dados,
        ensure_ascii=False,
    ).encode("utf-8")

    request_waha_url = _resolve_waha_url_for_payload(
        dados,
        WAHA_URL,
        WAHA_SESSION_URLS,
        default_session=WAHA_SESSION,
    )

    req = urllib.request.Request(
        f"{request_waha_url}{endpoint}",
        data=corpo,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Api-Key": WAHA_API_KEY,
        },
    )

    from modules import continuidade as ap
    observe=endpoint=="/api/sendText" and ap.current.get() is not None
    if observe:
        ap.safe(ap.track,dados,None)
    attempts = max(1, int(max_attempts))
    for tentativa in range(attempts):
        try:
            with urllib.request.urlopen(
                req,
                timeout=15,
            ) as resposta:
                bruto = resposta.read().decode(
                    "utf-8"
                )

                if not bruto:
                    return {}

                result=json.loads(bruto)
                if observe and isinstance(result,dict):
                    ap.safe(ap.track,dados,result)
                return result

        except urllib.error.HTTPError as erro:
            detalhe = erro.read().decode(
                "utf-8",
                errors="replace",
            )

            transitivo = (
                erro.code in {408, 409, 425, 429, 502, 503, 504}
                or (
                    erro.code == 422
                    and "status is not as expected" in detalhe
                )
            )
            if transitivo and tentativa + 1 < attempts:
                time.sleep(0.75 * (tentativa + 1))
                continue

            raise RuntimeError(
                f"WAHA HTTP {erro.code}: {detalhe}"
            )

        except (TimeoutError, urllib.error.URLError) as erro:
            raise RuntimeError(
                f"WAHA transporte indisponivel: {type(erro).__name__}: {erro}"
            ) from erro


def post_waha(endpoint, dados):
    return _post_waha_request(endpoint, dados, max_attempts=3)


def _post_waha_once(endpoint, dados):
    """Send one request without retrying an ambiguous transport result."""
    return _post_waha_request(endpoint, dados, max_attempts=1)


def normalizar_resposta_saida(texto):
    texto = str(texto or "")
    if not texto.strip():
        return texto
    for termo in ATUAL_TERMOS_PROIBIDOS_RESPOSTA:
        partes = [re.escape(palavra) for palavra in str(termo).split()]
        if not partes:
            continue
        padrao = r"(?<!\w)" + r"[\s*_]+".join(partes) + r"(?!\w)"
        linhas = []
        for linha in texto.split("\n"):
            limpa, ocorrencias = re.subn(padrao, "", linha, flags=re.IGNORECASE)
            if not ocorrencias:
                linhas.append(linha)
                continue
            limpa = re.sub(r"^(\s*[*\u2022]\s*)?[\s:/|\u2013\u2014-]+(?=R\$)", lambda m: m[1] or "", limpa)
            limpa = re.sub(r"(?<=\S) {2,}", " ", limpa).strip()
            if limpa.strip("*_ :/|\u2013\u2014-"):
                linhas.append(limpa)
        texto = "\n".join(linhas)
    if not texto.strip():
        return ATUAL_FALLBACK

    normalizado = normalizar_texto(texto).strip()

    # Todos os caminhos legados podem produzir a variante com espaço antes
    # do ponto de exclamação. O contrato externo permanece único e exato.
    if normalizado == normalizar_texto(ATUAL_FALLBACK).strip():
        return ATUAL_FALLBACK

    if normalizado == normalizar_texto(ATUAL_SEPARATION_REPLY).strip():
        return ATUAL_SEPARATION_REPLY

    if normalizado == normalizar_texto(ATUAL_RESERVATION_REPLY).strip():
        return ATUAL_RESERVATION_REPLY

    return texto



# ATUAL_MULTISESSION_WAHA_V1
from modules.session_scope import (
    get_session as _atual_get_session,
    set_session as _atual_set_session,
    reset_session as _atual_reset_session,
)


# A abertura pertence à apresentação. A triagem e a fila de atendimento
# precisam receber o fallback canônico, inclusive quando a captura falha.
_ABERTURA_BOT_RE = re.compile(
    r"^\s*(?:bo+m+\s+di+a+|bo+a+\s+(?:ta+r+d+e+|no+i+t+e+)|o+i+|ol[aá]+)"
    r"\b(?:[ \t]*[,!]?[ \t]*amg\b)?[!.,?:\s]*",
    re.IGNORECASE,
)


_SEPARACAO_FECHADA = "Amg, a separação só consigo fazer no horário comercial, pode ser?"
_HORARIOS = (
    "De segunda a sexta, atendemos das 8h30 às 18h30, com almoço das 12h às 13h.\n"
    "Aos sábados, das 8h30 às 15h, com almoço das 12h às 12h30. Domingo não abrimos."
)
_AVISO_PEDIDO = ContextVar("aviso_pedido", default="")


def _agora_loja():
    from modules.atual_saudacoes import agora
    return agora()


def _aviso_loja(momento):
    try:
        from modules.atual_saudacoes import aviso_fechamento
        fechamento = aviso_fechamento(momento)
        if fechamento:
            return fechamento
    except Exception:
        pass
    dia = momento.weekday()
    minuto = momento.hour * 60 + momento.minute
    if dia < 6:
        retorno = 750 if dia == 5 else 780
        if 720 <= minuto < retorno:
            hora = "12h30" if dia == 5 else "13h"
            return f"Estamos fechados para almoço desde as 12h. Voltamos hoje às {hora}!"
        if 510 <= minuto < (900 if dia == 5 else 1110):
            return ""
    if dia < 6 and minuto < 510:
        quando = "hoje"
    elif dia >= 5:
        quando = "na segunda-feira"
    elif dia == 4:
        quando = "no sábado"
    else:
        quando = "amanhã"
    return f"A loja está fechada agora. Voltamos {quando} às 8h30!"


def _restricao_separacao(evento):
    # Uma mensagem que chegou no intervalo não vira pedido ao sair da fila.
    agora = _agora_loja()
    aviso = _aviso_loja(agora)
    if aviso:
        return aviso
    stamp = (evento.get("payload") or {}).get("timestamp") or evento.get("timestamp")
    if stamp:
        try:
            stamp = float(stamp)
            recebido = datetime.fromtimestamp(stamp / 1000 if stamp > 1e11 else stamp, agora.tzinfo)
            if recebido <= agora and _aviso_loja(recebido):
                return "Seu pedido chegou quando a loja estava fechada. Pode solicitar novamente agora?"
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    return ""


def _pergunta_horario(mensagem):
    texto = normalizar_texto(mensagem).strip(" ?!.,")
    return bool(re.fullmatch(
        r"(?:(?:oi|ola|bom dia|boa tarde|boa noite)[ ,!]+)?"
        r"(?:(?:qual|quais|como e|me passa) (?:e |sao )?(?:o |os )?(?:seu |seus |vosso )?)?"
        r"(?:horarios?(?: de (?:funcionamento|atendimento|almoco)| da loja| comercial)?"
        r"|(?:abre|abrem|funciona|funcionam|atendem|atende|fecha|fecham) (?:hoje|amanha|aos sabados|domingo|sabado)"
        r"|(?:que horas|a que horas|ate que horas|quando) (?:voces |a loja |[oa] senhor )?"
        r"(?:abrem?|fecham?|voltam?|funcionam?|atendem?)"
        r"(?: (?:do|para o|pro) almoco)?"
        r"|(?:voces |a loja )?(?:estao|esta|ta|tao) (?:abert[oa]s?|fechad[oa]s?))"
        r"(?: (?:hoje|agora|amanha|aos sabados|sabado|domingo|de voces))?", texto
    ))


def _consulta_sem_reserva(mensagem):
    # Preservar uma cotação junto do pedido sem reenviar o evento ao webhook.
    texto = re.sub(
        r"\b(?:e\s+)?(?:(?:pode|poderia|consegue|quero|me|ja|já)\s+){0,3}"
        r"(?:separ(?:a|ar|e|ação|acao|ando)|reserv(?:a|ar|e|o|acao|ando))"
        r"\b(?:\s+(?:pra mim|para mim|por favor|uma?|a|o|\d+)\b){0,3}",
        " ", mensagem, flags=re.I,
    ).strip(" ,.!?-")
    if atual_eh_intencao_separacao(texto):
        return ""
    if not _tem_pista_de_peca_conhecida(texto) or not re.search(r"\d|\b(?:preço|preco|quanto|valor|tem)\b", texto, re.I):
        return ""
    return texto


def _texto_para_cliente(texto, *, somente_texto=False):
    if somente_texto:
        return str(texto or "").strip()
    from modules.fallback_sjc import NOTICE
    if str(texto).strip().endswith(NOTICE):
        return NOTICE
    from modules.atual_saudacoes import periodo_atual

    texto = str(texto or "")
    if not texto.strip():
        return texto
    abertura = {
        "manha": "Bom diaa, amg!",
        "tarde": "Boa tarde, amg!",
        "noite": "Boa noite, amg!",
    }[periodo_atual()]
    from modules.saudacao_p0 import abertura_final
    abertura = abertura_final(abertura)
    if texto.strip() == ATUAL_SEPARATION_REPLY:
        return abertura + "\n" + texto.strip()
    corpo = texto.strip()
    while match := _ABERTURA_BOT_RE.match(corpo):
        corpo = corpo[match.end():]
    from modules.atual_saudacoes import AVISO_FORA_HORARIO
    corpo = corpo.replace(AVISO_FORA_HORARIO, "").strip()
    aviso = _aviso_loja(_agora_loja())
    if aviso and aviso.strip() and aviso.strip() in corpo:
        aviso = ""
    partes = [abertura, aviso]
    if _AVISO_PEDIDO.get():
        partes.append(_AVISO_PEDIDO.get())
    partes.append(corpo)
    return "\n".join(parte for parte in partes if parte)


def _aplicar_campanha_no_texto(chat_id, texto, session=None):
    """Garante a mensagem programada ativa em qualquer resposta enviada ao cliente.
    Cada canal (sessao WAHA) entrega uma vez por cliente conforme as regras."""
    try:
        from modules import atual_estilo as _est
        chat = str(chat_id or "").strip()
        try:
            sessao = str(session or _atual_get_session() or "atual")
        except Exception:
            sessao = "atual"
        info = _est._chat_promo.get()
        if (info is None
                or str(info.get("chat_id") or "") != chat
                or str(info.get("session") or "") != sessao):
            _est.iniciar_chat_atual(chat, session=sessao)
            info = _est._chat_promo.get()
        campanha = str(_est.campanha_atual(chat_id, session=sessao) or "").strip()
        base = str(texto or "").rstrip()
        if campanha and campanha not in base:
            rodape = str(_est.promocao_atual() or "").strip()
            if rodape and base.endswith(rodape):
                corpo = base[:-len(rodape)].rstrip()
                texto = (corpo + "\n\n" + campanha + "\n\n" + rodape) if corpo else (campanha + "\n\n" + rodape)
            else:
                texto = (base + "\n\n" + campanha) if base else campanha
        if info is not None:
            info.pop("promo_resolvido", None)
    except Exception:
        pass
    return texto


def _mensagem_fallback_temporaria():
    """Mensagem configurada de fechamento programado (ex.: Ano Novo) para
    substituir o fallback enquanto estiver vigente, seguindo a mesma regra.
    Retorna vazio quando expira, voltando ao fallback único e original."""
    try:
        from modules.atual_saudacoes import aviso_fechamento
        return str(aviso_fechamento(_agora_loja()) or "").strip()
    except Exception:
        return ""


def _enviar_imagem_promo_pendente(chat_id):
    try:
        from modules.atual_estilo import (
            promo_imagem_pendente,
            consumir_promo_imagem_pendente,
        )
        _promo_img = promo_imagem_pendente()
        if _promo_img:
            consumir_promo_imagem_pendente()
            post_waha(
                "/api/sendImage",
                {
                    "session": _atual_get_session(),
                    "chatId": chat_id,
                    "file": _promo_img,
                },
            )
    except Exception:
        pass


def enviar_texto(chat_id, texto):
    if _atual_response_is_expired():
        print("[WAHA] resposta atrasada descartada antes do envio", flush=True)
        return {
            "ok": False,
            "external_send": False,
            "motivo": "resposta_atrasada",
        }

    typing_state = getattr(_ATUAL_TYPING_STATE, "state", None)
    if typing_state is not None:
        with typing_state["lock"]:
            typing_state["response_sent"] = True

    preview_capture = _bot_console_capture()
    if preview_capture is not None:
        # Preserve the final customer-output guards without running observers,
        # fallback tracking, attendance writes, or a WAHA request.
        texto = core_normalizar_saida(
            texto,
            fallback=ATUAL_FALLBACK,
            respostas_proibidas=RESPOSTAS_AUTOMATICAS_PROIBIDAS,
        )
        texto = normalizar_resposta_saida(texto)
        from modules.pending_human_runtime import FALLBACK_TEXT, is_catalog_fallback

        fallback_temporario = False
        if is_catalog_fallback(texto) or _resposta_termina_com_fallback(texto):
            texto = FALLBACK_TEXT
            if str(chat_id).startswith("bot-console:"):
                from modules.fallback_sjc import NOTICE, digest, question
                simulado = obter_contexto(chat_id)
                key = digest(question.get())
                if simulado.get('ap_preview_question') == key:
                    texto = NOTICE
                simulado['ap_preview_question'] = key
                salvar_contexto(chat_id, simulado)
            if texto == FALLBACK_TEXT:
                temporaria = _mensagem_fallback_temporaria()
                if temporaria:
                    texto = temporaria
                    fallback_temporario = True
        preview_capture["messages"].append(_texto_para_cliente(texto, somente_texto=fallback_temporario))
        return {"ok": True, "external_send": False, "preview": True}

    if _atual_test_mode_enabled():
        print(
            "[WAHA TEST] mensagem bloqueada antes dos observadores",
            f"chat_id={chat_id}",
            flush=True,
        )
        return post_waha(
            "/api/sendText",
            {
                "session": _atual_get_session(),
                "chatId": chat_id,
                "text": _texto_para_cliente(texto),
            },
        )

    # Aplica a política final antes do envio. Um fallback registra a pendência
    # em segundo plano, sem bloquear a resposta ao cliente.
    texto = core_normalizar_saida(
        texto,
        fallback=ATUAL_FALLBACK,
        respostas_proibidas=RESPOSTAS_AUTOMATICAS_PROIBIDAS,
    )
    texto = normalizar_resposta_saida(texto)

    # Revalidar inclusive respostas que já estavam em processamento. Só o
    # vencedor da gravação atômica pode notificar o cliente e os observadores.
    from modules.pending_human_runtime import (
        FALLBACK_TEXT, authorize_automatic_reply, is_catalog_fallback,
    )
    fallback_envio = is_catalog_fallback(texto) or _resposta_termina_com_fallback(texto)
    if not authorize_automatic_reply(_atual_get_session(), chat_id, fallback=fallback_envio):
        return {"ok": False, "external_send": False, "motivo": "aguardando_intervencao"}
    fallback_temporario = False
    if fallback_envio:
        texto = FALLBACK_TEXT
        from modules import fallback_sjc as sjc, continuidade as audit
        if audit.safe(sjc.followup, _atual_get_session(), chat_id):
            texto = sjc.NOTICE
        else:
            temporaria = _mensagem_fallback_temporaria()
            if temporaria:
                texto = temporaria
                fallback_temporario = True

    if not fallback_temporario:
        texto = _aplicar_campanha_no_texto(chat_id, texto, session=_atual_get_session())

    # CORE_BOT_OUTPUT_GUARD
    # ATUAL_ATTENDANCE_OUTBOUND_WAHA_V1
    # MINI-PRD LOCAL: registra tentativa outbound.
    # ATUAL_HELP_OUTBOUND_OBSERVER_V1
    # MINI-PRD LOCAL: observa fallback sem atrasar o envio.
    try:
        from modules.ops_help import (
            observe_outbound_text as _observe_help_outbound
        )

        try:
            _help_session = _atual_get_session()
        except Exception:
            _help_session = "atual"

        from modules import fallback_sjc as sjc, continuidade as audit
        ctx = audit.current.get()
        _observe_help_outbound(
            session=_help_session, chat_id=chat_id,
            original=sjc.question.get(),
            contact=ctx[0] if sjc.private_context(ctx,_help_session,chat_id) else None,
            text=FALLBACK_TEXT if fallback_envio else texto,
        )

    except Exception as _help_observer_error:
        print(
            "[OPS HELP] outbound não observado:",
            repr(_help_observer_error),
            flush=True,
        )

    try:
        from modules.ops_attendance import (
            record_outbound_text as _attendance_record_outbound
        )

        try:
            _attendance_session = _atual_get_session()
        except Exception:
            _attendance_session = "atual"

        _attendance_record_outbound(
            _attendance_session,
            chat_id,
            FALLBACK_TEXT if fallback_temporario else texto,
        )

    except Exception as _attendance_error:
        print(
            "[OPS ATTENDANCE] outbound não registrou:",
            repr(_attendance_error),
            flush=True,
        )

    payload = {
        "session": _atual_get_session(),
        "chatId": chat_id,
        "text": _texto_para_cliente(texto, somente_texto=fallback_temporario),
    }

    from modules.saudacao_p0 import registrar_aceite, tentou
    tentou.set(True)
    if fallback_envio:
        def still_allowed():
            return (not _atual_response_is_expired()
                    and authorize_automatic_reply(payload['session'], chat_id))
        try:
            if not still_allowed():
                return {'ok':False,'external_send':False,'motivo':'aguardando_intervencao'}
            result = sjc.send_once_or_refused(_post_waha_once, payload, still_allowed)
            _enviar_imagem_promo_pendente(chat_id)
            return registrar_aceite(payload,result)
        except Exception as _fallback_send_error:
            print(
                "[FALLBACK] envio sem confirmação; nenhuma retentativa",
                f"erro={type(_fallback_send_error).__name__}",
                flush=True,
            )
            return {
                "ok": False,
                "external_send": False,
                "motivo": "fallback_envio_sem_confirmacao",
            }

    result = registrar_aceite(payload, post_waha("/api/sendText", payload))
    _enviar_imagem_promo_pendente(chat_id)
    return result


def iniciar_digitacao(chat_id, session=None):
    """Mostra o indicador sem bloquear a resposta do bot."""
    if _bot_console_capture() is not None:
        return {"ok": True, "external_send": False, "preview": True}
    try:
        return post_waha(
            "/api/startTyping",
            {
                "session": str(session or _atual_get_session() or "atual"),
                "chatId": chat_id,
            },
        )
    except Exception as exc:
        print("[WAHA TYPING] inicio nao enviado:", repr(exc), flush=True)
        return None


def parar_digitacao(chat_id, session=None):
    """Remove o indicador de digitacao mesmo quando o processamento falha."""
    if _bot_console_capture() is not None:
        return {"ok": True, "external_send": False, "preview": True}
    try:
        return post_waha(
            "/api/stopTyping",
            {
                "session": str(session or _atual_get_session() or "atual"),
                "chatId": chat_id,
            },
        )
    except Exception as exc:
        print("[WAHA TYPING] encerramento nao enviado:", repr(exc), flush=True)
        return None


def marcar_lida(chat_id):
    """Agenda a leitura sem bloquear a resposta comercial."""
    if _bot_console_capture() is not None:
        return {"ok": True, "external_send": False, "preview": True}
    session = str(_atual_get_session() or "atual")

    if _atual_test_mode_enabled():
        return post_waha(
            "/api/sendSeen",
            {
                "session": session,
                "chatId": chat_id,
            },
        )

    def _send_seen():
        try:
            post_waha(
                "/api/sendSeen",
                {
                    "session": session,
                    "chatId": chat_id,
                },
            )
        except Exception as exc:
            print("[WAHA SEEN] marcacao nao enviada:", repr(exc), flush=True)

    threading.Thread(
        target=_send_seen,
        name="atual-waha-seen",
        daemon=True,
    ).start()

    return {
        "ok": True,
        "scheduled": True,
    }


def inteiro(texto):
    texto = texto.strip()

    if re.fullmatch(r"\d+", texto):
        return int(texto)

    return None


def descricao_produto(produto):
    descricao = (
        produto.get("descricao")
        or produto.get("modelo")
        or "Produto"
    )

    preco = formatar_preco(
        produto.get("preco")
    )

    return f"{descricao} - {preco}"


def listar_opcoes(opcoes):
    def grupo_variante(produto):
        texto = normalizar_texto(str(produto.get("descricao") or produto.get("modelo") or ""))
        if re.search(r"(?<!\w)4\s*g(?!\w)", texto):
            return 0
        if re.search(r"(?<!\w)5\s*g(?!\w)", texto):
            return 1
        return 2

    ordenadas = sorted(list(opcoes), key=grupo_variante)
    linhas = []
    grupo_anterior = None
    for numero, produto in enumerate(ordenadas, start=1):
        grupo_atual = grupo_variante(produto)
        if grupo_anterior == 0 and grupo_atual == 1 and linhas:
            linhas.append("")
        linhas.append(
            f"{numero}    {descricao_produto(produto)}"
        )
        grupo_anterior = grupo_atual

    return "\n".join(linhas)


def limpar_comandos_pedido(mensagem):
    texto = mensagem.strip()

    padroes = [
        r"^adiciona(?:r)?\s+",
        r"^adicione\s+",
        r"^acrescenta(?:r)?\s+",
        r"^acrescente\s+",
        r"^inclui(?:r)?\s+",
        r"^inclua\s+",
        r"^coloca(?:r)?\s+",
        r"^coloque\s+",
        r"^bota(?:r)?\s+",
        r"^bote\s+",
        r"^separa(?:r)?\s+",
        r"^separe\s+",
        r"^reserva(?:r)?\s+",
        r"^reserve\s+",
        r"^manda(?:r)?\s+",
        r"^mande\s+",
        r"^pode\s+(?:por|pôr|colocar|adicionar|acrescentar|incluir|botar|separar|reservar|mandar)\s+",
        r"^quero\s+",
        r"^vou\s+querer\s+",
    ]

    alterado = True

    while alterado:
        alterado = False

        for padrao in padroes:
            novo = re.sub(
                padrao,
                "",
                texto,
                flags=re.IGNORECASE,
            ).strip()

            if novo != texto:
                texto = novo
                alterado = True

    texto = re.sub(
        r"^(uma|um)\s+",
        "",
        texto,
        flags=re.IGNORECASE,
    ).strip()

    return texto


def selecionar_opcao_por_texto(
    mensagem,
    opcoes,
):
    procurado = normalizar_texto(
        mensagem
    )

    palavras_ignorar = {
        "quero",
        "uma",
        "um",
        "vou",
        "querer",
        "opcao",
        "a",
        "o",
        "da",
        "do",
        "de",
    }

    tokens = [
        token
        for token in procurado.split()
        if token not in palavras_ignorar
    ]

    encontrados = []

    for produto in opcoes:
        descricao = normalizar_texto(
            str(
                produto.get("descricao")
                or produto.get("modelo")
                or ""
            )
        )

        preco = produto.get("preco")

        comparacao = descricao

        if preco is not None:
            try:
                valor = float(preco)
                comparacao += (
                    f" {int(valor)} "
                    f"{valor:.2f}"
                )
            except Exception:
                pass

        if (
            tokens
            and all(
                token in comparacao
                for token in tokens
            )
        ):
            encontrados.append(produto)

    if len(encontrados) == 1:
        return encontrados[0]

    return None


def alerta_humano(
    chat_id,
    mensagem,
    motivo,
):
    if _bot_console_capture() is not None:
        return None

    id_intervencao = registrar_intervencao(
        chat_id=chat_id,
        mensagem=mensagem,
        motivo=motivo,
    )

    return id_intervencao

    # ATUAL_LEGACY_OPERATOR_ALERT_DISABLED_FASE10_V1
    # O envio WhatsApp legado imediato foi desativado. A Fase 10
    # controla o alerta pelo grupo HELP com atraso e correlação.
    # O registro/log da intervenção acima permanece preservado.


def tratar_opcoes(
    chat_id,
    mensagem,
    contexto,
):
    opcoes = contexto.get(
        "opcoes",
        [],
    )

    if not opcoes:
        return None

    #
    # NÚMERO NÃO ESCOLHE PRODUTO.
    #
    if inteiro(mensagem) is not None:
        return ATUAL_FALLBACK

    resultado = selecionar_por_mensagem(
        mensagem,
        opcoes,
    )

    acao = resultado.get("acao")

    if acao == "sem_pista":
        return None

    if acao == "alternativas":
        contexto["aguardando"] = "opcao"

        salvar_contexto(
            chat_id,
            contexto,
        )

        return resultado["resposta"]

    if acao == "refinar":
        contexto["opcoes"] = resultado[
            "opcoes"
        ]

        contexto["aguardando"] = "opcao"

        salvar_contexto(
            chat_id,
            contexto,
        )

        return resultado["resposta"]

    if acao == "produto_foco":
        contexto["produto_em_foco"] = (
            resultado["produto"]
        )

        contexto["opcoes"] = []
        contexto["opcao_selecionada"] = None
        contexto["aguardando"] = None

        salvar_contexto(
            chat_id,
            contexto,
        )

        return resultado["resposta"]

    return None



def agora_local_iso():
    return datetime.now(
        ZoneInfo("America/Sao_Paulo")
    ).isoformat()


def pedido_eh_de_dia_anterior(contexto):
    pedido = contexto.get("pedido") or []

    if not pedido:
        return False

    if contexto.get("status_pedido") != "em_montagem":
        return False

    pedido_data = contexto.get("pedido_data")

    # Pedido legado sem data:
    # não presumimos que seja antigo.
    if not pedido_data:
        return False

    return pedido_data != data_hoje()


def mover_pedido_antigo(contexto):
    """
    Move um pedido em montagem de dia anterior
    para a área de pedido anterior.

    Nunca mistura automaticamente.
    """
    if not pedido_eh_de_dia_anterior(contexto):
        return False

    # Se já existe pedido anterior, não sobrescreve.
    # Mantém o mais antigo e deixa o atual intacto.
    if contexto.get("pedido_anterior"):
        return False

    contexto["pedido_anterior"] = list(
        contexto.get("pedido") or []
    )

    contexto["pedido_anterior_data"] = (
        contexto.get("pedido_data")
    )

    contexto["status_pedido_anterior"] = (
        "em_montagem"
    )

    contexto["pedido"] = []
    contexto["status_pedido"] = None
    contexto["pedido_data"] = None
    contexto["pedido_iniciado_em"] = None
    contexto["pedido_ultima_atividade_em"] = None

    return True


def listar_pedido_anterior(contexto):
    pedido = contexto.get(
        "pedido_anterior"
    ) or []

    if not pedido:
        return ""

    linhas = [
        "Amg, ficou um pedido anterior em aberto:",
    ]

    for numero, item in enumerate(
        pedido,
        start=1,
    ):
        linhas.append(
            f"{numero}    "
            f"{item.get('quantidade', 1)}x "
            f"{descricao_produto(item['produto'])}"
        )

    return "\n".join(linhas)


def juntar_pedidos(contexto):
    anterior = contexto.get(
        "pedido_anterior"
    ) or []

    atual = contexto.get(
        "pedido"
    ) or []

    # Consolidação simples por ID do produto.
    combinado = []

    for item in anterior + atual:
        produto = item.get("produto") or {}
        produto_id = produto.get("id")

        encontrado = None

        if produto_id is not None:
            for existente in combinado:
                if (
                    existente.get("produto", {}).get("id")
                    == produto_id
                ):
                    encontrado = existente
                    break

        if encontrado:
            encontrado["quantidade"] = (
                int(encontrado.get("quantidade", 1))
                + int(item.get("quantidade", 1))
            )
        else:
            combinado.append(
                {
                    "produto": produto,
                    "quantidade": int(
                        item.get("quantidade", 1)
                    ),
                }
            )

    contexto["pedido"] = combinado

    contexto["pedido_anterior"] = []
    contexto["pedido_anterior_data"] = None
    contexto["status_pedido_anterior"] = None
    contexto["decisao_pedido_anterior"] = "juntou"

    return contexto


def eh_manter_pedido_anterior(mensagem):
    texto = normalizar_texto(mensagem)

    termos = [
        "sim",
        "pode",
        "pode juntar",
        "junta",
        "juntar",
        "manda junto",
        "vai junto",
        "mantem",
        "manter",
        "quero os dois",
        "os dois",
    ]

    return any(
        termo == texto
        or termo in texto
        for termo in termos
    )


def eh_cancelar_pedido_anterior(mensagem):
    texto = normalizar_texto(mensagem)

    termos = [
        "so esse",
        "so esse de hoje",
        "so o de hoje",
        "cancela o anterior",
        "cancela aquele",
        "nao quero o anterior",
        "descarta o anterior",
        "pode cancelar",
    ]

    return any(
        termo == texto
        or termo in texto
        for termo in termos
    )


def eh_deixar_anterior_para_depois(mensagem):
    texto = normalizar_texto(mensagem)

    termos = [
        "deixa pra depois",
        "deixa para depois",
        "deixa aquele",
        "fica pra depois",
        "fica para depois",
        "amanha",
        "depois eu pego",
    ]

    return any(
        termo == texto
        or termo in texto
        for termo in termos
    )


def eh_pedido_anterior_retirado(mensagem):
    texto = normalizar_texto(mensagem)

    termos = [
        "ja retirei",
        "ja peguei",
        "aquele ja retirei",
        "aquele ja peguei",
        "pedido anterior ja retirei",
    ]

    return any(
        termo == texto
        or termo in texto
        for termo in termos
    )


def tratar_decisao_pedido_anterior(
    chat_id,
    mensagem,
    contexto,
):
    if eh_manter_pedido_anterior(mensagem):
        juntar_pedidos(contexto)

        contexto["aguardando"] = (
            "confirmar_fechamento"
        )

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            "Blzz amg, juntei os pedidos\n"
            + mostrar_pedido(contexto)
            + "\nPosso fechar o pedido, amg?"
        )

    if eh_cancelar_pedido_anterior(mensagem):
        contexto["pedido_anterior"] = []
        contexto["pedido_anterior_data"] = None
        contexto["status_pedido_anterior"] = "cancelado"
        contexto["decisao_pedido_anterior"] = "cancelou"

        contexto["aguardando"] = (
            "confirmar_fechamento"
        )

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            "Blzz amg, deixei só o pedido de hoje\n"
            + mostrar_pedido(contexto)
            + "\nPosso fechar o pedido, amg?"
        )

    if eh_deixar_anterior_para_depois(mensagem):
        contexto["decisao_pedido_anterior"] = (
            "manter_para_depois"
        )

        contexto["aguardando"] = (
            "confirmar_fechamento"
        )

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            "Blzz amg, aquele fica pra depois\n"
            + mostrar_pedido(contexto)
            + "\nPosso fechar esse pedido, amg?"
        )

    if eh_pedido_anterior_retirado(mensagem):
        contexto["pedido_anterior"] = []
        contexto["pedido_anterior_data"] = None
        contexto["status_pedido_anterior"] = "retirado"
        contexto["decisao_pedido_anterior"] = "retirado"

        contexto["aguardando"] = (
            "confirmar_fechamento"
        )

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            "Blzz amg\n"
            + mostrar_pedido(contexto)
            + "\nPosso fechar esse pedido, amg?"
        )

    return (
        listar_pedido_anterior(contexto)
        + "\nEsse pedido ainda vai também?"
    )


def tratar_quantidade(
    chat_id,
    mensagem,
    contexto,
):
    quantidade = inteiro(mensagem)

    if (
        quantidade is None
        or quantidade <= 0
    ):
        return (
            "Quantas, amg?\n"
            "Pode mandar só o número."
        )

    produto = contexto.get(
        "opcao_selecionada"
    )

    if not produto:
        contexto[
            "aguardando"
        ] = None

        salvar_contexto(
            chat_id,
            contexto,
        )

        return None

    # Antes de adicionar um novo item,
    # protege um eventual pedido não finalizado
    # de dia anterior.
    mover_pedido_antigo(contexto)

    pedido = contexto.setdefault(
        "pedido",
        [],
    )

    pedido.append(
        {
            "produto": produto,
            "quantidade": quantidade,
        }
    )

    agora_iso = agora_local_iso()

    if not contexto.get("pedido_data"):
        contexto["pedido_data"] = data_hoje()

    if not contexto.get("pedido_iniciado_em"):
        contexto["pedido_iniciado_em"] = agora_iso

    contexto["pedido_ultima_atividade_em"] = agora_iso

    contexto["opcoes"] = []
    contexto["opcao_selecionada"] = None
    contexto["aguardando"] = "mais_itens"
    contexto["status_pedido"] = "em_montagem"

    salvar_contexto(
        chat_id,
        contexto,
    )

    return (
        "Blzz amg\n"
        + mostrar_pedido(contexto)
        + "\nAlgo mais ?"
    )


def mostrar_pedido(contexto):
    pedido = contexto.get(
        "pedido",
        [],
    )

    if not pedido:
        return "Seu pedido está vazio, amg."

    nome = (
        contexto.get("nome_whatsapp")
        or contexto.get("pushName")
        or contexto.get("notifyName")
        or "Cliente"
    )
    nome = " ".join(str(nome).split()) or "Cliente"
    linhas = [f"Pedido {nome}:", ""]

    for numero, item in enumerate(
        pedido,
        start=1,
    ):
        produto = item["produto"]
        quantidade = item["quantidade"]

        descricao = (
            produto.get("descricao")
            or produto.get("nome")
            or produto.get("modelo")
            or "Produto"
        )
        linhas.append(
            f"{int(quantidade)}; {str(descricao).strip()}; "
            f"{formatar_preco(produto.get('preco'))}"
        )

    return "\n".join(linhas)


def menu_recuperacao_pedido():
    return (
        "Amg, não consegui entender certinho. "
        "O que você quer fazer?\n"
        "➕ Adicionar item\n"
        "🔄 Trocar item\n"
        "🗑️ Excluir item\n"
        "📋 Ver pedido\n"
        "✅ Fechar pedido"
    )

def tratar_menu_pedido(
    chat_id,
    mensagem,
    contexto,
):
    opcao = inteiro(mensagem)

    if opcao == 1:
        contexto["aguardando"] = None

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            "Blz, amg\n"
            "O que precisa?"
        )

    if opcao == 2:
        return mostrar_pedido(
            contexto
        )

    if opcao == 3:
        contexto[
            "aguardando"
        ] = "excluir_item"

        salvar_contexto(
            chat_id,
            contexto,
        )

        pedido = contexto.get(
            "pedido",
            [],
        )

        if not pedido:
            contexto[
                "aguardando"
            ] = "menu_pedido"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return "Seu pedido está vazio, amg."

        linhas = [
            "Qual item excluir?",
            "",
        ]

        for numero, item in enumerate(
            pedido,
            start=1,
        ):
            linhas.append(
                f"{numero} - "
                f"{item['quantidade']}x "
                f"{descricao_produto(item['produto'])}"
            )
            linhas.append("")

        return "\n".join(
            linhas
        ).rstrip()

    if opcao == 4:
        contexto[
            "aguardando"
        ] = "alterar_item"

        salvar_contexto(
            chat_id,
            contexto,
        )

        pedido = contexto.get(
            "pedido",
            [],
        )

        linhas = [
            "Qual item alterar?",
            "",
        ]

        for numero, item in enumerate(
            pedido,
            start=1,
        ):
            linhas.append(
                f"{numero} - "
                f"{item['quantidade']}x "
                f"{descricao_produto(item['produto'])}"
            )
            linhas.append("")

        return "\n".join(
            linhas
        ).rstrip()

    if opcao == 5:
        contexto[
            "aguardando"
        ] = "confirmar_fechamento"

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            mostrar_pedido(contexto)
            + "\nPosso fechar o pedido, amg?"
        )

    return None


def tratar_exclusao(
    chat_id,
    mensagem,
    contexto,
):
    numero = inteiro(mensagem)

    pedido = contexto.get(
        "pedido",
        [],
    )

    if (
        numero is None
        or numero < 1
        or numero > len(pedido)
    ):
        return (
            "Qual item, amg?\n"
            "Pode mandar só o número."
        )

    removido = pedido.pop(
        numero - 1
    )

    contexto[
        "pedido"
    ] = pedido

    contexto[
        "aguardando"
    ] = "mais_itens"

    salvar_contexto(
        chat_id,
        contexto,
    )

    return (
        "Blz, amg\n"
        f"Removi {descricao_produto(removido['produto'])}.\n\n"
        + mostrar_pedido(contexto)
        + "\nAlgo mais ?"
    )


def tratar_alteracao_item(
    chat_id,
    mensagem,
    contexto,
):
    numero = inteiro(mensagem)

    pedido = contexto.get(
        "pedido",
        [],
    )

    if (
        numero is None
        or numero < 1
        or numero > len(pedido)
    ):
        return (
            "Qual item, amg?\n"
            "Pode mandar só o número."
        )

    contexto[
        "item_alteracao"
    ] = numero - 1

    contexto[
        "aguardando"
    ] = "nova_quantidade"

    salvar_contexto(
        chat_id,
        contexto,
    )

    return (
        "Qual a nova quantidade, amg?"
    )


def tratar_nova_quantidade(
    chat_id,
    mensagem,
    contexto,
):
    quantidade = inteiro(mensagem)

    if (
        quantidade is None
        or quantidade <= 0
    ):
        return (
            "Pode mandar a quantidade "
            "só com número, amg."
        )

    indice = contexto.get(
        "item_alteracao"
    )

    pedido = contexto.get(
        "pedido",
        [],
    )

    if (
        indice is None
        or indice >= len(pedido)
    ):
        contexto[
            "aguardando"
        ] = "menu_pedido"

        salvar_contexto(
            chat_id,
            contexto,
        )

        return mostrar_pedido(
            contexto
        )

    pedido[indice][
        "quantidade"
    ] = quantidade

    contexto[
        "pedido"
    ] = pedido

    contexto[
        "item_alteracao"
    ] = None

    contexto[
        "aguardando"
    ] = "mais_itens"

    salvar_contexto(
        chat_id,
        contexto,
    )

    return (
        "Blz, amg\n"
        "Quantidade alterada.\n\n"
        + mostrar_pedido(contexto)
        + "\nAlgo mais ?"
    )


def eh_confirmacao_fechamento(mensagem):
    texto = normalizar_texto(mensagem)

    return texto in {
        "1",
        "sim",
        "s",
        "pode",
        "pode sim",
        "isso",
        "isso mesmo",
        "fecha",
        "fechar",
        "confirmo",
        "blz",
        "blzz",
        "ok",
    }


def eh_negacao_fechamento(mensagem):
    texto = normalizar_texto(mensagem)

    return texto in {
        "2",
        "nao",
        "n",
        "ainda nao",
        "nao ainda",
        "deixa aberto",
    }


def eh_intencao_finalizar(mensagem):
    texto = normalizar_texto(mensagem)

    termos = {
        "so",
        "so isso",
        "e so",
        "e so isso",
        "somente isso",
        "pode fechar",
        "fecha o pedido",
        "fechar pedido",
        "pode finalizar",
        "finaliza",
        "finalizar",
        "pode fechar",
        "fecha",
        "fechar",
        "pode lancar",
        "pode lançar",
        "lanca",
        "lancar",
        "lance",
        "soma pra mim",
        "soma para mim",
        "so isso",
        "só isso",
        "e so isso",
        "é só isso",
        "nao quero mais nada",
        "acabou",
    }

    return texto in termos


def tratar_fechamento(
    chat_id,
    mensagem,
    contexto,
):
    return "Pedidos pelo WhatsApp estão desativados. Posso consultar catálogo, disponibilidade e preços."

    numero = inteiro(mensagem)

    if numero == 1:
        pedido = contexto.get(
            "pedido",
            [],
        )

        if not pedido:
            contexto[
                "aguardando"
            ] = "menu_pedido"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return (
                "Seu pedido está vazio, amg."
            )

        #
        # Gera token antes de gravar no banco.
        # Isso impede pedido duplicado caso
        # a mesma mensagem seja processada
        # novamente.
        #
        if not contexto.get(
            "pdv_order_token"
        ):
            import uuid

            contexto[
                "pdv_order_token"
            ] = uuid.uuid4().hex

            salvar_contexto(
                chat_id,
                contexto,
            )

        try:
            persistido = (
                persistir_pedido_whatsapp(
                    chat_id,
                    contexto,
                )
            )

        except Exception as exc:
            print(
                "[BOT-PDV] "
                f"erro chat_id={chat_id} "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

            #
            # Mantém o cliente no fechamento.
            # Nada é perdido do carrinho.
            #
            contexto[
                "aguardando"
            ] = "confirmar_fechamento"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return (
                "Não consegui finalizar agora, amg.\n\n"
                + ATUAL_FALLBACK
            )

        contexto[
            "pdv_order_id"
        ] = persistido["id"]

        contexto[
            "pdv_order_number"
        ] = persistido[
            "order_number"
        ]

        contexto[
            "aguardando"
        ] = None

        contexto[
            "status_pedido"
        ] = (
            "aguardando_finalizacao_humana"
        )

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            "Pedido finalizado, amg.\n\n"
            f"Pedido #{persistido['order_number']}\n\n"
            "Aguardando finalização pela equipe."
        )

    if numero == 2:
        contexto[
            "aguardando"
        ] = "menu_pedido"

        salvar_contexto(
            chat_id,
            contexto,
        )

        return mostrar_pedido(
            contexto
        )

    return (
        "1 - Sim\n\n"
        "2 - Não"
    )

def tratar_estado(
    chat_id,
    mensagem,
    contexto,
):
    estado = contexto.get(
        "aguardando"
    )

    # MODELO_APROXIMADO_GERAL
    if estado == "confirmar_modelo_aproximado":
        return tratar_confirmacao_modelo_aproximado(
            chat_id,
            mensagem,
            contexto,
        )

    # PRD_ESTADO_HIPOTESE_MARCA
    if estado == "confirmar_hipotese_marca":
        return tratar_hipotese_marca(
            chat_id,
            mensagem,
            contexto,
        )

    # CORE_BOT_ESTADO_CONFIRMACAO_HIPOTESE
    if estado == "confirmar_hipotese_marca":
        return tratar_confirmacao_hipotese_marca(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "opcao":
        return tratar_opcoes(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "quantidade":
        return tratar_quantidade(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "decidir_pedido_anterior":
        return tratar_decisao_pedido_anterior(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "confirmar_fechamento":
        return tratar_fechamento(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "forma_retirada":
        return tratar_forma_retirada(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "menu_pedido":
        numero = inteiro(mensagem)

        #
        # Se não foi número de menu,
        # permitimos nova solicitação.
        #
        if numero is None:
            return None

        return tratar_menu_pedido(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "excluir_item":
        return tratar_exclusao(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "alterar_item":
        return tratar_alteracao_item(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "nova_quantidade":
        return tratar_nova_quantidade(
            chat_id,
            mensagem,
            contexto,
        )

    if estado == "confirmar_fechamento":
        return tratar_fechamento(
            chat_id,
            mensagem,
            contexto,
        )

    return None



FUSO_ATUAL = ZoneInfo("America/Sao_Paulo")


def agora_local():
    return datetime.now(FUSO_ATUAL)


def data_hoje():
    return agora_local().strftime("%Y-%m-%d")


def saudacao_do_horario():
    hora = agora_local().hour

    if 5 <= hora < 12:
        return "Booomm diaaa, amg"

    if 12 <= hora < 18:
        return "Boaaa tardeee, amg"

    return "Boaaa noiteee, amg"


def detectar_saudacao(mensagem):
    texto = normalizar_texto(mensagem).strip()

    if not texto:
        return None

    if texto.startswith(("bom dia", "bom diaa", "booom dia")):
        return "bom dia"

    if texto.startswith(("boa tarde", "boa tardee", "boaa tarde")):
        return "boa tarde"

    if texto.startswith((
        "boa noite",
        "boa noitee",
        "boaa noite",
        "voa noite",
        "voa noitee",
    )):
        return "boa noite"

    primeira = texto.split()[0]

    if primeira in {
        "oi",
        "oii",
        "oiii",
        "oie",
        "ola",
        "opa",
        "eai",
    }:
        return "oi"

    if texto.startswith("e ai"):
        return "oi"

    return None


def detectar_saudacao(mensagem):
    texto = normalizar_texto(mensagem).strip()

    if not texto:
        return None

    # Bom dia e variações
    if (
        texto.startswith("bom dia")
        or texto.startswith("bom diaa")
        or texto.startswith("booom dia")
        or texto.startswith("boomm dia")
    ):
        return "bom dia"

    # Boa tarde e variações
    if (
        texto.startswith("boa tarde")
        or texto.startswith("boa tardee")
        or texto.startswith("boaa tarde")
    ):
        return "boa tarde"

    # Boa noite e erros comuns
    if (
        texto.startswith("boa noite")
        or texto.startswith("boa noitee")
        or texto.startswith("boaa noite")
        or texto.startswith("voa noite")
        or texto.startswith("voa noitee")
    ):
        return "boa noite"

    # Cumprimentos informais
    primeira = texto.split()[0]

    if primeira in {
        "oi",
        "oii",
        "oiii",
        "oie",
        "ola",
        "opa",
        "eai",
    }:
        return "oi"

    if texto.startswith("e ai"):
        return "oi"

    return None


def detectar_saudacao(mensagem):
    tipo, _ = atual_analisar_saudacao(
        mensagem
    )

    return tipo


def eh_saudacao(mensagem):
    return atual_eh_saudacao_pura(
        mensagem
    )


def eh_pedido_generico_ajuda(mensagem):
    texto = normalizar_texto(mensagem)

    expressoes = [
        "me ajuda com uma informacao",
        "me ajuda com uma informação",
        "me ajuda",
        "preciso de uma informacao",
        "preciso de uma informação",
        "preciso de ajuda",
        "pode me ajudar",
        "consegue me ajudar",
    ]

    return any(
        normalizar_texto(expressao) in texto
        for expressao in expressoes
    )


def preparar_resposta_cliente(
    contexto,
    resposta,
):
    texto = str(resposta or "")
    if re.match(
        r"(?is)^\s*(?:bom\s+dia|boa\s+tarde|boa\s+noite|oi{1,3})\s*,?\s*amg\b",
        texto,
    ):
        return resposta
    return atual_aplicar_saudacao(
        contexto,
        resposta,
    )


def _resposta_termina_com_fallback(texto):
    linhas = [
        normalizar_texto(linha).strip()
        for linha in str(texto or "").splitlines()
        if normalizar_texto(linha).strip()
    ]
    return bool(linhas and linhas[-1] == normalizar_texto(ATUAL_FALLBACK).strip())



def responder_cliente(
    chat_id,
    contexto,
    resposta,
    incluir_saudacao=True,
):
    # O controle durável é por canal e conversa, fora do contexto de catálogo.
    if _RESPOSTA_CURTA_SEPARACAO.get() and resposta != _SEPARACAO_FECHADA:
        resposta = ATUAL_SEPARATION_REPLY
    else:
        resposta = normalizar_resposta_saida(resposta)
    contexto.pop("awaiting_safe_answer_after_fallback", None)
    if _resposta_e_fallback(resposta):
        from modules.pending_human_runtime import FALLBACK_TEXT
        resposta = FALLBACK_TEXT
    else:
        if resposta != ATUAL_SEPARATION_REPLY:
            resposta = preparar_resposta_cliente(contexto, resposta)
            agradecimento = _RESPOSTA_AGRADECIMENTO_ATUAL.get()
            if agradecimento and agradecimento.casefold() not in str(resposta or "").casefold():
                resposta = f"{str(resposta or '').rstrip()}\n\n{agradecimento}".strip()

    salvar_contexto(
        chat_id,
        contexto,
    )

    marcar_lida(chat_id)

    enviar_texto(
        chat_id,
        resposta,
    )

    return resposta


def _catalogo_compartilhado_quando_fallback(resultado, mensagem, chat_id):
    """Keep catalog misses on the verified panel-backed path.

    A second runtime returned free-form text without product IDs, so Waha
    could not validate family, category, availability, or price before
    showing it. Keep the original fallback until recovery can return
    structured panel product records that can be revalidated.
    """
    return resultado, False



MARCAS_CONHECIDAS = {
    "samsung": "samsung",
    "motorola": "motorola",
    "moto": "motorola",
    "iphone": "iphone",
    "apple": "iphone",
    "asus": "asus",
    "xiaomi": "xiaomi",
    "realme": "realme",
    "lg": "lg",
    "infinix": "infinix",
    "nokia": "nokia",
    "lenovo": "lenovo",
    "philco": "philco",
    "huawei": "huawei",
}


def reconhecer_marca_curta(mensagem):
    texto = normalizar_texto(mensagem).strip()

    # aceita também "e samsung", "é motorola", etc.
    for prefixo in ("e ", "é ", "eh "):
        if texto.startswith(prefixo):
            texto = texto[len(prefixo):].strip()

    return MARCAS_CONHECIDAS.get(texto)



def nome_modelo_produto(produto):
    return (
        produto.get("modelo")
        or produto.get("descricao")
        or "modelo"
    )


def modelos_unicos(produtos):
    vistos = set()
    lista = []

    for produto in produtos:
        nome = nome_modelo_produto(produto).strip()
        chave = normalizar_texto(nome)

        if chave in vistos:
            continue

        vistos.add(chave)
        lista.append(produto)

    return lista


def confirmar_modelo_encontrado(
    chat_id,
    contexto,
    resultado,
):
    resultados = resultado.get("resultados", [])

    disponiveis = filtrar_disponiveis(resultados)
    candidatos = modelos_unicos(disponiveis)

    if not candidatos:
        return None

    contexto["opcoes"] = candidatos

    if len(candidatos) == 1:
        contexto["aguardando"] = "confirmar_modelo"
        contexto["modelo_confirmacao"] = candidatos[0]

        salvar_contexto(
            chat_id,
            contexto,
        )

        nome = nome_modelo_produto(
            candidatos[0]
        )

        return (
            f'Seria "{nome}", amigo?\n\n'
            "1 - Sim\n\n"
            "2 - Não"
        )

    contexto["aguardando"] = "confirmar_modelo_lista"
    contexto["opcoes"] = candidatos

    salvar_contexto(
        chat_id,
        contexto,
    )

    linhas = [
        "Seria algum desses, amg?",
        "",
    ]

    for numero, produto in enumerate(
        candidatos,
        start=1,
    ):
        linhas.append(
            f"{numero}    {nome_modelo_produto(produto)}"
        )
        linhas.append("")

    return "\n".join(linhas).rstrip()


def tratar_confirmacao_modelo(
    chat_id,
    mensagem,
    contexto,
):
    estado = contexto.get("aguardando")
    numero = inteiro(mensagem)

    if estado == "confirmar_modelo":
        produto = contexto.get(
            "modelo_confirmacao"
        )

        if numero == 1 and produto:
            contexto["opcoes"] = [produto]
            contexto["aguardando"] = "opcao"
            contexto["modelo_confirmacao"] = None

            salvar_contexto(
                chat_id,
                contexto,
            )

            return (
                "Blz, amigo\n\n"
                "1    "
                + descricao_produto(produto)
                + "\n\nQual opção, amg?"
            )

        if numero == 2:
            contexto["aguardando"] = "modelo"
            contexto["modelo_confirmacao"] = None
            contexto["opcoes"] = []

            salvar_contexto(
                chat_id,
                contexto,
            )

            return "Qual o modelo, amg?"

        return (
            "1    Sim\n\n"
            "2    Não"
        )

    if estado == "confirmar_modelo_lista":
        opcoes = contexto.get(
            "opcoes",
            [],
        )

        if (
            numero is not None
            and 1 <= numero <= len(opcoes)
        ):
            produto = opcoes[numero - 1]

            contexto["opcoes"] = [produto]
            contexto["aguardando"] = "opcao"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return (
                "Blz, amigo\n\n"
                "1    "
                + descricao_produto(produto)
                + "\n\nQual opção, amg?"
            )

        return None

    return None


def tratar_consulta_marca_geral(
    chat_id,
    mensagem,
    contexto,
):
    tipo_msg = atual_detectar_tipo(
        mensagem
    )

    marca_msg = atual_detectar_marca_flexivel(
        mensagem
    )

    tipo = (
        tipo_msg
        or contexto.get("tipo")
    )

    marca = (
        marca_msg
        or contexto.get("marca")
    )

    #
    # "quais modelos vocês têm da Nokia?"
    # "quais vocês têm?"
    #
    if atual_eh_consulta_modelos(
        mensagem
    ):
        if not marca:
            return None

        if not tipo:
            contexto["marca"] = marca
            contexto["aguardando"] = "tipo"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return (
                "Amg, consegue confirmar "
                "se é tela ou bateria?"
            )

        resposta = atual_resposta_modelos_marca(
            marca=marca,
            tipo=tipo,
        )

        if resposta:
            contexto["tipo"] = tipo
            contexto["marca"] = marca
            contexto["modelo"] = None
            contexto["aguardando"] = "modelo"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return resposta

        return ATUAL_FALLBACK

    #
    # "tela phico"
    # "tem tela do nokia?"
    # "motorola vcs trabalham?"
    #
    if marca_msg:
        modelo = atual_extrair_modelo_curto(
            mensagem
        )

        if modelo:
            return None

        contexto["marca"] = marca_msg

        if tipo_msg:
            contexto["tipo"] = tipo_msg

        tipo = (
            tipo_msg
            or contexto.get("tipo")
        )

        if atual_eh_pergunta_trabalha(
            mensagem
        ):
            if tipo:
                contexto["aguardando"] = "modelo"

                salvar_contexto(
                    chat_id,
                    contexto,
                )

                return (
                    "Tenho sim amg\n"
                    "Amg, consegue confirmar "
                    "o modelo?"
                )

            contexto["aguardando"] = "tipo"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return (
                "Tenho sim amg\n"
                "Amg, consegue confirmar "
                "se é tela ou bateria e o modelo?"
            )

        if tipo:
            contexto["aguardando"] = "modelo"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return (
                "Amg, consegue confirmar "
                "o modelo?"
            )

    return None


def tratar_confirmacao_modelo_aproximado(
    chat_id,
    mensagem,
    contexto,
):
    texto_msg = normalizar_texto(
        mensagem
    )

    sugestao = contexto.get(
        "modelo_aproximado"
    )

    if not sugestao:
        contexto["aguardando"] = "modelo"

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            "Amg, consegue confirmar "
            "o modelo?"
        )

    if texto_msg in {
        "sim",
        "s",
        "isso",
        "isso mesmo",
        "pode",
        "pode ser",
        "esse",
        "essa",
        "correto",
        "certinho",
    }:
        tipo = contexto.get("tipo")
        marca = contexto.get("marca")

        modelo = sugestao.get(
            "modelo_consulta"
        )

        contexto["modelo"] = modelo
        contexto["modelo_aproximado"] = None
        contexto["aguardando"] = None

        salvar_contexto(
            chat_id,
            contexto,
        )

        consulta = " ".join(
            str(x)
            for x in [
                tipo,
                marca,
                modelo,
            ]
            if x
        )

        resultado = atender_mensagem(
            consulta,
            chat_id=chat_id,
        )

        return (
            resultado.get("resposta")
            or ATUAL_FALLBACK
        )

    if texto_msg in {
        "nao",
        "n",
        "nao e",
    }:
        contexto["modelo_aproximado"] = None
        contexto["modelo"] = None
        contexto["aguardando"] = "modelo"

        salvar_contexto(
            chat_id,
            contexto,
        )

        return (
            "Amg, consegue confirmar "
            "o modelo?"
        )

    #
    # Cliente respondeu outro modelo:
    # volta a tratar como modelo.
    #
    contexto["modelo_aproximado"] = None
    contexto["modelo"] = None
    contexto["aguardando"] = "modelo"

    salvar_contexto(
        chat_id,
        contexto,
    )

    return tratar_slots_pendentes(
        chat_id,
        mensagem,
        contexto,
    )["resposta"]


def tratar_slots_pendentes(
    chat_id,
    mensagem,
    contexto,
):
    """
    Prioridade de interpretação:

    1. saudação;
    2. acessórios / humano;
    3. gerenciamento de pedido;
    4. seleção do orçamento;
    5. catálogo por marca;
    6. marca/modelo pendente.

    Um estado antigo nunca pode aprisionar
    permanentemente a conversa.
    """

    texto_msg = normalizar_texto(
        mensagem
    )

    # --------------------------------------------------------
    # 1. SAUDAÇÃO
    # --------------------------------------------------------
    if eh_saudacao(mensagem):
        return None


    # --------------------------------------------------------
    # 2. ACESSÓRIO / PEÇA FORA DA BASE
    # --------------------------------------------------------
    if "tratar_classificacao_pre_fluxo" in globals():
        pre = tratar_classificacao_pre_fluxo(
            chat_id,
            mensagem,
            contexto,
        )

        if pre:
            return {
                "consumido": True,
                "resposta": pre["resposta"],
            }


    # --------------------------------------------------------
    # 3. "PEDIDO" / "VER PEDIDO"
    # --------------------------------------------------------
    if texto_msg in {
        "pedido",
        "meu pedido",
        "ver pedido",
        "ver meu pedido",
    }:
        pedido = contexto.get(
            "pedido"
        ) or []

        if not pedido:
            return {
                "consumido": True,
                "resposta": (
                    "Seu pedido está vazio, amg."
                ),
            }

        if "prd_mostrar_pedido" in globals():
            resposta = prd_mostrar_pedido(
                pedido
            )
        else:
            resposta = mostrar_pedido(
                contexto
            )

        return {
            "consumido": True,
            "resposta": resposta,
        }


    # --------------------------------------------------------
    # 4. PEDIDO TEM PRIORIDADE SOBRE "AGUARDANDO MODELO"
    # --------------------------------------------------------
    comando_adicionar = False

    if "prd_eh_comando_adicionar" in globals():
        comando_adicionar = (
            prd_eh_comando_adicionar(
                mensagem
            )
        )

    if comando_adicionar:
        if "tratar_pedido_contextual_prd" in globals():
            resposta = (
                tratar_pedido_contextual_prd(
                    chat_id,
                    mensagem,
                    contexto,
                )
            )

            if resposta:
                return {
                    "consumido": True,
                    "resposta": resposta,
                }


    estado = contexto.get(
        "aguardando"
    )


    # --------------------------------------------------------
    # 5. CLIENTE MANDOU ADICIONAR E AGORA ESTAMOS
    #    ESPERANDO PREÇO / QUALIDADE / VARIANTE.
    # --------------------------------------------------------
    if estado == "selecionar_produto_para_pedido":
        if "tratar_pedido_contextual_prd" in globals():
            resposta = (
                tratar_pedido_contextual_prd(
                    chat_id,
                    mensagem,
                    contexto,
                )
            )

            if resposta:
                return {
                    "consumido": True,
                    "resposta": resposta,
                }


    # --------------------------------------------------------
    # 6. SE EXISTEM OPÇÕES DO ORÇAMENTO, UMA PISTA
    #    COMO:
    #
    #    45
    #    de 45
    #    oled
    #    china
    #    incel
    #    com aro
    #
    #    TEM PRIORIDADE SOBRE O ESTADO ANTIGO.
    # --------------------------------------------------------
    opcoes = contexto.get(
        "opcoes"
    ) or []

    if (
        opcoes
        and "prd_selecionar_orcamento" in globals()
    ):
        selecao = (
            prd_selecionar_orcamento(
                mensagem,
                opcoes,
            )
        )

        acao = selecao.get(
            "acao"
        )

        if acao == "produto_foco":
            produto = selecao[
                "produto"
            ]

            contexto[
                "produto_em_foco"
            ] = produto

            contexto["opcoes"] = []
            contexto["aguardando"] = None

            salvar_contexto(
                chat_id,
                contexto,
            )

            return {
                "consumido": True,
                "resposta": selecao[
                    "resposta"
                ],
            }

        if acao == "refinar":
            contexto["opcoes"] = (
                selecao.get("opcoes")
                or opcoes
            )

            contexto["aguardando"] = (
                "opcao"
            )

            salvar_contexto(
                chat_id,
                contexto,
            )

            return {
                "consumido": True,
                "resposta": selecao[
                    "resposta"
                ],
            }

        if acao == "alternativas":
            contexto["opcoes"] = (
                selecao.get("opcoes")
                or opcoes
            )

            contexto["aguardando"] = (
                "opcao"
            )

            salvar_contexto(
                chat_id,
                contexto,
            )

            return {
                "consumido": True,
                "resposta": selecao[
                    "resposta"
                ],
            }


    # --------------------------------------------------------
    # 7. "QUAIS MODELOS VOCÊS TÊM?"
    # --------------------------------------------------------
    if (
        "atual_eh_consulta_modelos" in globals()
        and atual_eh_consulta_modelos(
            mensagem
        )
    ):
        marca = (
            atual_detectar_marca_flexivel(
                mensagem
            )
            or contexto.get("marca")
        )

        tipo = contexto.get(
            "tipo"
        )

        if marca and tipo:
            resposta = (
                atual_resposta_modelos_marca(
                    marca=marca,
                    tipo=tipo,
                )
            )

            if resposta:
                contexto["marca"] = marca
                contexto["modelo"] = None
                contexto["aguardando"] = "modelo"

                salvar_contexto(
                    chat_id,
                    contexto,
                )

                return {
                    "consumido": True,
                    "resposta": resposta,
                }


    tipo = contexto.get(
        "tipo"
    )

    marca_contexto = contexto.get(
        "marca"
    )


    # --------------------------------------------------------
    # 8. AGUARDANDO MARCA
    # --------------------------------------------------------
    if estado == "marca":
        from modules.interpretador import (
            interpretar_mensagem,
        )

        #
        # IMPORTANTE:
        # interpreta a nova mensagem SEM herdar
        # a marca antiga.
        #
        consulta_interp = " ".join(
            parte
            for parte in [
                tipo,
                mensagem,
            ]
            if parte
        )

        interpretacao = (
            interpretar_mensagem(
                consulta_interp,
                contexto={},
            )
        )

        produto = (
            interpretacao.get("produto")
            or {}
        )

        marca = (
            produto.get("marca")
            or atual_detectar_marca_flexivel(
                mensagem
            )
        )

        modelo = produto.get(
            "modelo"
        )

        if marca and modelo:
            contexto["tipo"] = (
                produto.get("tipo")
                or tipo
            )
            contexto["marca"] = marca
            contexto["modelo"] = modelo
            contexto["aguardando"] = None

            salvar_contexto(
                chat_id,
                contexto,
            )

            consulta = " ".join(
                parte
                for parte in [
                    contexto.get("tipo"),
                    marca,
                    modelo,
                ]
                if parte
            )

            resultado = atender_mensagem(
                consulta,
                chat_id=chat_id,
            )

            return {
                "consumido": True,
                "resposta": (
                    resultado.get("resposta")
                    or ATUAL_FALLBACK
                ),
                "resultado": resultado,
            }

        if marca:
            contexto["marca"] = marca
            contexto["modelo"] = None
            contexto["aguardando"] = "modelo"

            salvar_contexto(
                chat_id,
                contexto,
            )

            return {
                "consumido": True,
                "resposta": (
                    "Amg, consegue confirmar "
                    "o modelo?"
                ),
            }

        return {
            "consumido": True,
            "resposta": (
                "Amg, consegue confirmar "
                "a marca e o modelo?"
            ),
        }


    # --------------------------------------------------------
    # 9. AGUARDANDO MODELO
    # --------------------------------------------------------
    if estado == "modelo":
        from modules.interpretador import (
            interpretar_mensagem,
        )

        #
        # Primeiro interpreta o NOVO MODELO sem
        # forçar a marca antiga.
        #
        consulta_sem_marca = " ".join(
            parte
            for parte in [
                tipo,
                mensagem,
            ]
            if parte
        )

        interpretacao_nova = (
            interpretar_mensagem(
                consulta_sem_marca,
                contexto={},
            )
        )

        produto_novo = (
            interpretacao_nova.get(
                "produto"
            )
            or {}
        )

        modelo = produto_novo.get(
            "modelo"
        )

        marca_nova = (
            atual_detectar_marca_flexivel(
                mensagem
            )
            or produto_novo.get(
                "marca"
            )
            or marca_contexto
        )

        if not modelo:
            return {
                "consumido": True,
                "resposta": (
                    "Amg, consegue confirmar "
                    "o modelo?"
                ),
            }

        #
        # Se A31 indicou Samsung e antes estávamos
        # em Xiaomi, Samsung ganha.
        #
        contexto["marca"] = marca_nova
        contexto["modelo"] = modelo
        contexto["aguardando"] = None

        salvar_contexto(
            chat_id,
            contexto,
        )

        consulta = " ".join(
            parte
            for parte in [
                tipo,
                marca_nova,
                modelo,
            ]
            if parte
        )

        resultado = atender_mensagem(
            consulta,
            chat_id=chat_id,
        )

        resposta = (
            resultado.get("resposta")
            or ATUAL_FALLBACK
        )

        #
        # Se funcionou, acabou.
        #
        if (
            normalizar_texto(
                resposta
            )
            != "vou verificar"
        ):
            return {
                "consumido": True,
                "resposta": resposta,
                "resultado": resultado,
            }

        #
        # Antes de desistir, procura modelo próximo
        # dentro da nova marca inferida.
        #
        if (
            tipo
            and marca_nova
            and "atual_sugerir_modelo_aproximado"
               in globals()
        ):
            sugestao = (
                atual_sugerir_modelo_aproximado(
                    tipo=tipo,
                    marca=marca_nova,
                    solicitado=modelo,
                )
            )

            if sugestao:
                contexto[
                    "modelo_aproximado"
                ] = sugestao

                contexto[
                    "aguardando"
                ] = (
                    "confirmar_modelo_aproximado"
                )

                salvar_contexto(
                    chat_id,
                    contexto,
                )

                return {
                    "consumido": True,
                    "resposta": (
                        "Seria "
                        f"{sugestao['modelo_exibicao']}, "
                        "amg?"
                    ),
                }

        #
        # Ainda não chama humano imediatamente.
        #
        contexto["modelo"] = None
        contexto["aguardando"] = "modelo"

        salvar_contexto(
            chat_id,
            contexto,
        )

        return {
            "consumido": True,
            "resposta": (
                "Desculpe, não entendi amg"
            ),
        }

    return None


def _extrair_texto_mensagem_waha(payload):
    if not isinstance(payload, dict):
        return ""

    # Interpretar somente o corpo novo. O conteúdo de replyTo/mensagem
    # citada é contexto visual e não pode virar intenção ou produto.
    candidatos = [
        payload.get("body"),
        payload.get("text"),
    ]

    for chave in ("_data", "message"):
        aninhado = payload.get(chave)
        if isinstance(aninhado, dict):
            candidatos.extend(
                [
                    aninhado.get("body"),
                    aninhado.get("text"),
                ]
            )

    for candidato in candidatos:
        if isinstance(candidato, str) and candidato.strip():
            texto = atual_strip_emojis(candidato)
            if not texto:
                return ""
            if _mensagem_inteira_citada(texto):
                return ""
            return texto

    return ""


def _mensagem_inteira_citada(texto):
    texto = str(texto or "").strip()
    if len(texto) < 2:
        return False
    pares = (("\"", "\""), ("'", "'"), ("“", "”"), ("‘", "’"), ("(", ")"))
    return any(texto.startswith(abre) and texto.endswith(fecha) for abre, fecha in pares)


def _mensagem_e_status_retirada(texto):
    normalizado = normalizar_texto(texto)
    return normalizado in {
        "ja retirei",
        "ja retirei tambem",
        "retirei",
        "retirei tambem",
        "pedido retirado",
    }


# CONTEXTO_NOVA_CONSULTA_V2
# Uma nova pergunta explicita nao pode herdar as opcoes do aparelho anterior.
# O pedido em montagem permanece intacto; somente a consulta de produto e
# suas hipoteses sao reiniciadas.
_TERMOS_VARIANTE_CURTA = {
    "normal", "incell", "incel", "oled", "amoled", "original",
    "china", "wefix", "macaquinho", "com aro", "sem aro",
    "c/aro", "s/aro", "com ci", "sem ci", "c/ci", "s/ci",
    "4g", "5g",
}


def _mensagem_e_selecao_de_variante(mensagem):
    texto = normalizar_texto(mensagem).strip()

    if re.fullmatch(r"(?:opcao\s*)?\d{1,2}", texto):
        return True

    # Escolha por preço dentro da lista corrente: não é um novo modelo.
    if re.fullmatch(r"(?:a\s+de\s+)?(?:r\s*)?\d{1,6}(?:[.,]\d{1,2})?", texto):
        return True

    return (
        bool(texto)
        and texto in _TERMOS_VARIANTE_CURTA
    )


def _preserva_esclarecimento_rede(mensagem, contexto):
    """Allow only an exact 4G/5G answer to continue a pending network prompt."""
    return (
        isinstance(contexto, dict)
        and contexto.get("aguardando") == "rede_variante_catalogo"
        and normalizar_texto(mensagem).strip() in {"4g", "5g"}
    )


def _tem_pista_de_nova_consulta(mensagem):
    texto = normalizar_texto(mensagem)

    try:
        tipo = atual_detectar_tipo(mensagem)
    except Exception:
        tipo = None

    try:
        marca = atual_detectar_marca_flexivel(mensagem)
    except Exception:
        marca = None

    if tipo or marca:
        return True

    # Aceita modelos curtos como A20, G 24, 12 Pro e A30S.
    return bool(
        re.search(
            r"(?<![a-z0-9])[a-z]{0,10}\s*\d{1,4}[a-z]?(?![a-z0-9])",
            texto,
        )
    )


_TERMOS_PECA_CONHECIDA = {
    "tela", "telas", "display", "frontal", "front", "touch", "lcd", "oled",
    "modulo", "mod", "modu", "bateria", "baterias", "bat",
    "subplaca", "subplacas", "sub placa", "sub placas", "placa sub", "placas sub",
    "placa de carga", "placa carga", "plaquinha de carga", "plaquinha carga",
    "dock", "dock de carga", "base de carga", "placa mae", "placa mãe",
    "pelicula", "película", "tampa", "tampas", "antena", "carregador",
    "capinha", "capa", "capas", "case", "cabo", "conector", "flex", "camera",
    "aro", "aros", "carcaca", "carcaça", "chassi", "chassis", "frame", "frames",
    "lente", "lentes", "tampa traseira", "vidro traseiro",
    "botao", "botão", "botoes", "botoes externos",
    "biometria", "sensor", "cor", "cores",
    "suporte", "suportes", "suporte veicular", "suportes veiculares",
    "caixa de som", "caixa som", "caixa", "alto falante", "auto falante",
    "falante", "auricular", "microfone",
    "fone", "fones", "fone de ouvido", "fone bluetooth", "headset", "bluetooth",
    "acessorio", "acessório", "acessorios", "acessórios",
    "energia portatil", "energia portátil", "power bank", "powerbank",
    "portatil", "portátil", "carregador portatil", "carregador portátil",
}


def _tem_pista_de_peca_conhecida(mensagem):
    texto = normalizar_texto(mensagem)
    # "iPhone 6G/7G/8G" (ou qualquer {modelo}G) e uma geracao sem classe.
    if re.search(r"(?<![a-z0-9])iphone\s+\d{1,2}\s*g(?![a-z0-9])", texto):
        return True
    if any(re.search(rf"(?<![a-z0-9]){re.escape(termo)}(?![a-z0-9])", texto)
           for termo in _TERMOS_PECA_CONHECIDA):
        return True
    try:
        if atual_detectar_tipo(mensagem) or atual_detectar_marca_flexivel(mensagem):
            return True
    except Exception:
        pass
    # Consulta curta por modelo (A54, G54, A54 5G...) também é solicitação
    # identificável quando o modelo existe no catálogo. Mensagens sem modelo
    # cadastrado (socorro, qual a melhor?) continuam fora do escopo.
    try:
        from modules.atual_consulta_catalogo_final import (
            assinatura_modelo as _assinatura_pista,
            carregar_indice as _carregar_indice_pista,
            detectar_marca_explicita as _marca_pista,
            _marca_catalogo_canonica as _canonica_pista,
            _normalizar_modelo_solicitado as _normalizar_pista,
        )
        assinatura = _assinatura_pista(_normalizar_pista(mensagem))
        if assinatura:
            marca = _marca_pista(mensagem)
            marca = _canonica_pista(marca) if marca else None
            for entry in (_carregar_indice_pista().get("entries") or []):
                if entry.get("assinatura") != assinatura:
                    continue
                if marca and _canonica_pista(entry.get("marca")) != marca:
                    continue
                return True
    except Exception:
        pass
    # Apelidos de produtos cadastrados no painel podem identificar um item
    # mesmo sem termo de categoria/modelo conhecido pela lista fixa.
    try:
        from modules.atual_catalogo_painel import tem_alias_produto_painel
        if tem_alias_produto_painel(mensagem):
            return True
    except Exception:
        pass
    return False


_TERMOS_ENCERRAMENTO_INCLUSAO = {
    "so",
    "so isso",
    "e so",
    "e so isso",
    "apenas isso",
    "somente isso",
    "por enquanto so",
    "por enquanto so isso",
    "por enquanto so obrigado",
    "por enquanto so obrigada",
    "nao obrigado",
    "nao obrigada",
    "so obrigado",
    "so obrigada",
}


def _eh_encerramento_inclusao(mensagem):
    """Reconhece o fim da inclusão sem confundir atributos comerciais."""
    texto = normalizar_texto(mensagem).strip()
    texto = re.sub(r"[.!?,;:]+$", "", texto).strip()
    return texto in _TERMOS_ENCERRAMENTO_INCLUSAO


def _eh_consulta_de_pedido(mensagem):
    """Identifica consulta de pedido antes do seletor de produtos."""
    texto = normalizar_texto(mensagem).strip()
    texto = re.sub(r"[.!?,;:]+$", "", texto).strip()
    termos = (
        "ve pra mim se tem pedido",
        "ve se tem pedido",
        "ver meu pedido",
        "ve meu pedido",
        "mostrar meu pedido",
        "mostra meu pedido",
        "consultar meu pedido",
        "consulta meu pedido",
        "pedido meu",
    )
    return any(termo in texto for termo in termos)


def _eh_fechamento_explicito(mensagem):
    texto = normalizar_texto(mensagem).strip()
    texto = re.sub(r"[.!?,;:]+$", "", texto).strip()
    termos = (
        "pode fechar", "fecha o pedido", "fechar o pedido",
        "pode finalizar", "finaliza o pedido", "finalizar o pedido",
        "pode encerrar", "encerra o pedido", "pode lancar",
        "lanca o pedido", "soma pra mim", "soma para mim",
        "vou retirar", "vou buscar", "vou pedir uber", "manda pelo uber",
    )
    return any(texto == termo or texto.startswith(termo + " ") for termo in termos)


def _eh_consulta_explicita_categoria_modelo(mensagem):
    """Uma consulta completa sempre vence contexto/lista anteriores."""
    texto = normalizar_texto(mensagem).strip()
    if not texto:
        return False
    if not re.search(r"\b(tela|display|frontal|bateria|bat|modulo|módulo)\b", texto):
        return False
    # Aceita modelos curtos (A31, G04), iPhone 12/12 Pro e Poco X6.
    return bool(
        re.search(r"(?<![a-z0-9])[a-z]{0,12}\s*\d{1,4}[a-z]?(?![a-z0-9])", texto)
    )


def _nova_consulta_deve_vencer_selecao(mensagem, contexto):
    if not isinstance(contexto, dict):
        return False
    # Respostas de uma separacao em andamento (numero da opcao, quantidade,
    # nome ou retry) sao decididas por _executar_separacao_pendente. Um numero
    # isolado como "1" nao pode ser classificado como nova consulta.
    if isinstance(contexto.get("separacao_pendente"), dict):
        return False
    if contexto.get("aguardando") != "selecionar_produto_para_pedido":
        return _tem_pista_de_nova_consulta(mensagem)
    # Respostas curtas de escolha nunca iniciam outra consulta.
    if _mensagem_e_selecao_de_variante(mensagem):
        return False
    if _tem_pista_de_peca_conhecida(mensagem):
        return True
    texto = normalizar_texto(mensagem)
    if not re.search(r"(?<![a-z0-9])[a-z]{0,10}\s*\d{1,4}[a-z]?(?![a-z0-9])", texto):
        return False
    opcoes = contexto.get("opcoes") or contexto.get("ultimas_opcoes_orcamento") or []
    for produto in opcoes:
        campos = " ".join(str(produto.get(chave) or "") for chave in (
            "nome", "descricao", "modelo", "variant_label", "marca", "categoria"
        ))
        if all(token in normalizar_texto(campos) for token in texto.split()):
            return False
    return True


def _preparar_nova_consulta(mensagem, contexto):
    if not isinstance(contexto, dict):
        return

    possui_contexto = any(
        contexto.get(chave)
        for chave in (
            "tipo", "marca", "modelo", "mensagem_base", "opcoes",
            "hipotese_marca", "hipotese_modelo", "produto_em_foco",
        )
    )

    if not possui_contexto:
        return

    if _mensagem_e_selecao_de_variante(mensagem):
        return

    # A resposta do bot pode aparecer entre duas mensagens do cliente.
    # Enquanto a conversa aguarda marca/modelo, uma nova pista de
    # identificacao e continuacao da mesma consulta, nao uma nova consulta.
    # Ex.: "tem tela" -> "Samsung s22 ultra".
    if core_mensagem_continua_identificacao_pendente(
        mensagem,
        contexto,
        detectar_tipo=atual_detectar_tipo,
        detectar_marca=atual_detectar_marca_flexivel,
    ):
        try:
            sessao = _atual_get_session()
        except Exception:
            sessao = "atual"

        print(
            "[CONTEXTO] continuacao de identificacao preservada",
            f"session={sessao}",
            f"aguardando={contexto.get('aguardando')}",
            flush=True,
        )
        return

    if not _tem_pista_de_nova_consulta(mensagem):
        return

    if not core_pode_iniciar_nova_consulta(
        contexto,
        estados_bloqueados=ESTADOS_BLOQUEIAM_NOVA_CONSULTA,
    ):
        return

    core_resetar_contexto_consulta(contexto)
    contexto.pop("separacao_pendente", None)
    contexto.pop("cotacao_reserva", None)

    try:
        sessao = _atual_get_session()
    except Exception:
        sessao = "atual"

    print(
        "[CONTEXTO] nova consulta isolada",
        f"session={sessao}",
        flush=True,
    )


_SEPARATION_PENDING_TTL_SECONDS = 30 * 60


def _separacao_candidatos_contexto(contexto):
    return atual_candidatos_cotacao_reserva(contexto)


def _resolver_cotacoes_legadas_painel(contexto):
    """Resolve legacy quote IDs against one exact, current panel product."""
    rows = atual_cotacoes_legadas_reserva(contexto)
    if not rows:
        return []
    try:
        from modules.atual_catalogo_painel import criar_cliente_catalogo_database

        client = criar_cliente_catalogo_database()
        client.require_database_source()
        categories = client.list_categories()
        resolved = atual_resolver_cotacoes_legadas_reserva(
            rows,
            categories,
            lambda category_id, query: client.search_products(
                category_id,
                query,
                limit=250,
                offset=0,
                require_stock_quantity=False,
            ),
        )
    except Exception as error:
        print(
            "[SEPARACAO] resolucao canonica da cotacao indisponivel",
            type(error).__name__,
            flush=True,
        )
        return []

    if resolved:
        quote = contexto.get("cotacao_reserva")
        if isinstance(quote, dict):
            combined = []
            seen = set()
            for candidate in atual_candidatos_cotacao_reserva(contexto) + resolved:
                product_id = str(candidate.get("product_id") or "").strip()
                if not product_id or product_id in seen:
                    continue
                seen.add(product_id)
                combined.append(candidate)
            quote["candidates"] = combined
            quote.pop("legacy_candidates", None)
        print(
            "[SEPARACAO] cotacao legada conciliada com o catalogo do painel",
            f"candidates={len(quote.get('candidates') or resolved) if isinstance(quote, dict) else len(resolved)}",
            flush=True,
        )
        return quote.get("candidates") if isinstance(quote, dict) else resolved
    return atual_candidatos_cotacao_reserva(contexto)


def _registrar_cotacao_reserva_contexto(contexto, resultado):
    if not isinstance(resultado, dict):
        return []
    candidates = atual_registrar_cotacao_reserva(
        contexto,
        resultado.get("resultados") or [],
    )
    if candidates:
        print(
            "[SEPARACAO] cotacao recente preservada",
            f"candidates={len(candidates)}",
            flush=True,
        )
    elif atual_cotacoes_legadas_reserva(contexto):
        print(
            "[SEPARACAO] cotacao legada preservada para conciliacao exata",
            flush=True,
        )
    return candidates


def _separacao_evento_id(evento):
    payload = evento.get("payload") or {}
    value = payload.get("id")
    value = str(value or "").strip()
    if not value or len(value) > 255 or not re.fullmatch(r"[A-Za-z0-9_.:@-]+", value):
        return None
    return value


def _separacao_nome_valido(texto):
    raw = " ".join(str(texto or "").split()).strip()
    normalizado = normalizar_texto(raw).strip()
    if not 2 <= len(raw) <= 100 or any(char.isdigit() for char in raw) or any(mark in raw for mark in "?!"):
        return False
    if normalizado in {
        "sim", "nao", "ok", "okay", "oi", "ola", "bom dia", "boa tarde", "boa noite",
        "tentar novamente", "pode", "obrigado", "obrigada", "valeu",
    }:
        return False
    if re.search(r"\b(?:tem|quanto|qual|preco|valor|tela|bateria|frontal|display|separa|pedido)\b", normalizado):
        return False
    return True


def _formatar_moeda_separacao(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return None
        return "R$ " + format(number, ",.2f").replace(",", "X").replace(".", ",").replace("X", ".")
    except (InvalidOperation, ValueError, TypeError):
        return None


def _formatar_vencimento_reserva(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
        return parsed.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError, OverflowError):
        return None


def _itens_por_nome_sql(modelo):
    """Busca por nome no banco unico quando a API exata nao encontra."""
    try:
        import os as _os
        import io as _io
        import urllib.parse as _up
        import psycopg2
        dsn = _os.environ.get("DATABASE_URL", "")
        pwpath = "/run/secrets/db-password"
        with psycopg2.connect(dsn, connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT id::text, name, price::text
                    FROM public.products
                    WHERE active = TRUE
                      AND category_id = '612d6036-2927-48d7-a063-f0166d24ec01'::uuid
                      AND upper(btrim(availability_label)) LIKE %s
                      AND lower(name) LIKE %s
                    ORDER BY name LIMIT 50
                """, ("DISPON%VEL", "%" + modelo.casefold() + "%"))
                vistos=set(); out=[]
                for r in cur.fetchall():
                    _n = re.sub(r'[^a-z0-9]+', '', r[1].casefold()).replace('infinixinfinix', 'infinix')
                    ch=(_n, r[2])
                    if ch in vistos: continue
                    vistos.add(ch)
                    out.append({"id": r[0], "name": r[1], "price": r[2],
                                "availability_label": "DISPONÍVEL"})
                return out
    except Exception:
        return []


def _label_disponivel(valor):
    """Compara availability_label em qualquer caixa (com ou sem acento)."""
    return str(valor or "").strip().casefold().replace("í", "i") == "disponivel"


def _resposta_e_fallback(resposta):
    alvo = normalizar_texto(ATUAL_FALLBACK).strip()
    texto = normalizar_texto(resposta or "").strip()
    return bool(texto) and (
        texto == alvo or texto.startswith(alvo) or texto.endswith(alvo)
    )


def _item_marca_corresponde(item, marca_detectada):
    """Guarda de marca para os fallbacks diretos do catálogo."""
    try:
        from modules.atual_consulta_catalogo_final import (
            ALIASES_MARCA,
            _marca_catalogo_canonica,
        )
    except Exception:
        return True
    alvo = _marca_catalogo_canonica(marca_detectada)
    if alvo in {"huawey", "huawei"}:
        alvo = "huawei"
    if not alvo:
        return True
    valor = str(
        item.get("brand_name")
        or item.get("device_brand")
        or item.get("marca")
        or ""
    ).strip()
    if not valor:
        return True
    atual = _marca_catalogo_canonica(valor)
    if atual in {"huawey", "huawei"}:
        atual = "huawei"
    if not atual or atual == alvo:
        return True
    # "iPad" é a forma comercial de consulta da linha "Tablet Samsung".
    if {atual, alvo} == {"ipad", "tablet samsung"}:
        return True
    return atual in {
        _marca_catalogo_canonica(alias)
        for alias in ALIASES_MARCA.get(alvo, set())
    }


def _resposta_modelo_direto(mensagem, base):
    """Fallback util: consulta a API do painel quando o resolvedor nao acha."""
    import re as _re
    texto = str(mensagem or "").strip()
    if isinstance(base, dict) and base.get("_resposta_final"):
        return base
    resposta = str(base.get("resposta") or "") if isinstance(base, dict) else ""
    if "Tem Sim" in resposta and "Vou verificar" not in resposta:
        return base
    m = _re.match(r"(?i)^\s*tela\s+(?:samsung|lg|motorola|moto|xiaomi|redmi|poco|realme|oppo|asus|apple|iphone|infinix|nokia|lenovo|huawei|huawey|tecno|tablet\s+samsung)?\s*(.+?)\s*$", texto)
    if not m:
        return base
    modelo = _re.sub(r"\s+", " ", m.group(1)).strip()
    if not modelo or len(modelo) < 2:
        return base
    alias = {
        "j610": "J610/J410",
        "x689f": "X689f Hot 10T",
        "note 11 pro plus": "Note 11 Pro PLUS",
        "moto edge plus": "MOTO EDGE 20/MOTO EDGE 20 PRO/MOTO EDGE PLUS",
        "moto g8 power lite": "G8 power lite",
    }
    consulta = alias.get(modelo.casefold(), modelo)
    try:
        from modules.atual_catalogo_painel import criar_cliente_catalogo_database
        from modules.panel_db_catalog import catalog_request_scope
        with catalog_request_scope():
            cliente = criar_cliente_catalogo_database()
            pagina = cliente.search_products(
                "612d6036-2927-48d7-a063-f0166d24ec01", consulta, limit=250, offset=0)
        itens = [x for x in (pagina.get("items") or [])
                 if _label_disponivel(x.get("availability_label"))]
        if not itens:
            itens = _itens_por_nome_sql(modelo)
        # A marca informada pelo cliente é hard qualifier: se só existir
        # produto indisponível daquela marca, nunca oferecer outra marca.
        try:
            from modules.atual_consulta_catalogo_final import (
                detectar_marca_explicita as _detectar_marca_direta,
            )
            marca_direta = _detectar_marca_direta(texto)
        except Exception:
            marca_direta = None
        if marca_direta:
            itens = [
                item for item in itens
                if _item_marca_corresponde(item, marca_direta)
            ]
        # Regra de familia exata (01/12/2026): o atalho direto nao pode
        # reintroduzir variantes que o resolvedor eliminou (e6 -> e6 plus,
        # xs -> xs max, c75 -> c75x). Compatibilidade confirmada continua
        # valendo porque o indice registra uma entrada por modelo vinculado.
        try:
            from modules.atual_consulta_catalogo_final import (
                _filtrar_rows_assinatura_exata as _filtro_exato_direto,
            )
            itens = _filtro_exato_direto(itens, texto)
        except Exception:
            pass
        if not itens:
            return base
        linhas = []
        if _re.search(r"(?i)\biphone\b", texto) and not _re.search(r"(?i)\b(?:pro\s*max|pro|mini|plus|ultra|se)\b", texto):
            _classes = ("PRO", "PRO MAX", "MINI", "PLUS", "ULTRA", "SE")
            def _tem_classe(_item, _c):
                _alvo = _re.sub(r"[^A-Z0-9]+", " ", str(_item.get("name") or "").upper())
                return _re.search(r"(?<![A-Z0-9])" + _c + r"(?![A-Z0-9])", _alvo) is not None
            itens = [x for x in itens if not any(_tem_classe(x, _c) for _c in _classes)]
        for item in itens:
            nome = str(item.get("name") or "").strip()
            preco = item.get("price")
            preco_txt = ("R$ " + ("%.2f" % float(preco)).replace(".", ",")) if preco is not None else ""
            if preco_txt:
                linhas.append("* %s - %s" % (nome.replace("Tela ", ""), preco_txt))
        if not linhas:
            return base
        try:
            from modules.atual_estilo import promocao_atual
            promo = str(promocao_atual() or "").strip()
        except Exception:
            promo = ""
        resposta_final = "Tem Sim, FRONTAL " + modelo.upper() + "\n\n" + "\n".join(linhas)
        if promo:
            resposta_final += "\n\n" + promo
        out = dict(base) if isinstance(base, dict) else {}
        out.update({"resposta": resposta_final, "acao": "responder_produto", "humano": False})
        return out
    except Exception:
        return base


def _resposta_codigo_tela(mensagem, base):
    """Codigo tecnico de tela (ex.: ZC520KL): responde direto pelo catalogo."""
    import re as _re
    texto = str(mensagem or "").strip()
    m = _re.match(r"(?i)^(?:tela\s+)?([A-Z]{1,2}\d{3,5}[A-Z]*)$", texto)
    if not m:
        return base
    codigo = m.group(1).upper()
    resposta_atual = str(base.get("resposta") or "") if isinstance(base, dict) else ""
    if "Tem Sim" in resposta_atual and "Vou verificar" not in resposta_atual:
        return base
    try:
        from modules.atual_catalogo_painel import criar_cliente_catalogo_database
        from modules.panel_db_catalog import catalog_request_scope
        with catalog_request_scope():
            cliente = criar_cliente_catalogo_database()
            pagina = cliente.search_products(
                "612d6036-2927-48d7-a063-f0166d24ec01", codigo, limit=250, offset=0)
        itens = [x for x in (pagina.get("items") or [])
                 if _label_disponivel(x.get("availability_label"))]
        if not itens:
            return base
        linhas = []
        for item in itens:
            nome = str(item.get("name") or "").strip()
            preco = item.get("price")
            preco_txt = ("R$ " + ("%.2f" % float(preco)).replace(".", ",")) if preco is not None else ""
            if preco_txt:
                linhas.append("* %s - %s" % (nome.replace("Tela ", ""), preco_txt))
        if not linhas:
            return base
        try:
            from modules.atual_estilo import promocao_atual
            promo = str(promocao_atual() or "").strip()
        except Exception:
            promo = ""
        resposta = "Tem Sim, FRONTAL " + codigo + "\n\n" + "\n".join(linhas)
        if promo:
            resposta += "\n\n" + promo
        out = dict(base) if isinstance(base, dict) else {}
        out.update({"resposta": resposta, "acao": "responder_produto", "humano": False})
        return out
    except Exception:
        return base


def _resposta_cor_direta(mensagem, base):
    """Variantes de cor: consulta direta e mostra TODAS as opcoes disponiveis."""
    import re as _re
    texto = str(mensagem or "")
    cores = ("preto", "branco", "azul", "verde", "vermelho", "rosa",
             "dourado", "prata", "roxo", "cinza", "marrom", "amarelo")
    m = _re.search(r"(?i)\btela\s+(.+?)\s+(" + "|".join(cores) + r")\s*$", texto)
    if not m:
        return base
    modelo = m.group(1).strip()
    cor = m.group(2).casefold()
    resposta_atual = str(base.get("resposta") or "") if isinstance(base, dict) else ""
    linhas_atuais = [x for x in resposta_atual.splitlines()
                     if x.strip().startswith("* ") or x.strip().startswith("• ")]
    if len(linhas_atuais) > 1 and all(cor in linha.casefold() for linha in linhas_atuais):
        return base
    try:
        from modules.atual_catalogo_painel import criar_cliente_catalogo_database
        from modules.panel_db_catalog import catalog_request_scope
        with catalog_request_scope():
            cliente = criar_cliente_catalogo_database()
            pagina = cliente.search_products(
                "612d6036-2927-48d7-a063-f0166d24ec01",
                modelo + " " + cor, limit=250, offset=0)
        itens = pagina.get("items") or []
        itens = [x for x in itens
                 if cor in str(x.get("name") or "").casefold()
                 and _label_disponivel(x.get("availability_label"))]
        try:
            from modules.atual_consulta_catalogo_final import (
                detectar_marca_explicita as _detectar_marca_cor,
            )
            marca_cor = _detectar_marca_cor(texto)
        except Exception:
            marca_cor = None
        if marca_cor:
            itens = [
                item for item in itens
                if _item_marca_corresponde(item, marca_cor)
            ]
        if not itens:
            return base
        linhas = []
        for item in itens:
            nome = str(item.get("name") or "").strip()
            preco = item.get("price")
            preco_txt = ("R$ " + ("%.2f" % float(preco)).replace(".", ",")) if preco is not None else ""
            if preco_txt:
                linhas.append("* %s - %s" % (nome.replace("Tela ", ""), preco_txt))
        if not linhas:
            return base
        try:
            from modules.atual_estilo import promocao_atual
            promo = str(promocao_atual() or "").strip()
        except Exception:
            promo = ""
        resposta = "Tem Sim, FRONTAL " + modelo.upper() + " " + cor.upper() + "\n\n" + "\n".join(linhas)
        if promo:
            resposta += "\n\n" + promo
        out = dict(base) if isinstance(base, dict) else {}
        out.update({"resposta": resposta, "acao": "responder_produto", "humano": False})
        return out
    except Exception:
        return base


def _resposta_iphone_g(chat_id, mensagem, contexto, base):
    """Consulta direta para iPhone 5G/6G/7G/8G (com cor opcional)."""
    import re as _re
    texto = str(mensagem or "")
    # A categoria pedida vence: bateria, tampa, placa de carga, câmera, etc.
    # não podem cair neste resolutor, que responde somente telas/frontais.
    tipo_atual = contexto.get("tipo") or ""
    try:
        from modules.atual_consulta_catalogo_final import (
            detectar_tipo as _detectar_tipo_i,
        )
        tipo_atual = tipo_atual or (_detectar_tipo_i(mensagem) or "")
    except Exception:
        pass
    if tipo_atual and tipo_atual != "tela":
        return base
    # Modelos reais da linha iPhone: 5G/6G/7G/8G (geracoes classicas),
    # 11..17, X/XS/XR e SE. Cores continuam opcionais.
    m = _re.search(
        r"(?i)\b(?:tela\s+)?iphone\s+(?:(xr|xs|se|\d{1,2}\s*g|1[1-7]|\d{1,2})\s*)?"
        r"(?:(pro\s+max|pro|mini|plus|ultra|max))?"
        r"(?:\s*(20\d{2}))?"
        r"(?:\s+(preto|branco|azul|verde|vermelho|rosa|dourado|prata|roxo|cinza))?\b",
        texto)
    if not m or (not m.group(1) and not m.group(2)):
        return base
    modelo = _re.sub(r"\s+", "", m.group(1) or "").lower()
    sufixo = _re.sub(r"\s+", " ", (m.group(2) or "")).strip().lower()
    if sufixo:
        # 11, 11 Pro e 11 Pro Max sao modelos distintos: preservar o sufixo
        # na consulta ao catalogo para nao misturar variantes.
        modelo = (modelo + " " + sufixo).strip()
    ano = (m.group(3) or "").strip()
    cor = (m.group(4) or "").casefold()
    classes = {"pro max": "PRO MAX", "pro": "PRO", "mini": "MINI", "plus": "PLUS", "ultra": "ULTRA", "max": "MAX"}
    classe_desejada = classes.get(sufixo)
    if modelo == "se":
        classe_desejada = "SE"
    # "iPhone {modelo} G" indica o modelo Normal (sem classe). O G e apenas
    # notacao da consulta: sai da busca e do rotulo exibido ao cliente.
    com_g = bool(_re.search(r"(?i)\biphone\s+\d{1,2}\s*g\b", texto))
    if com_g:
        modelo = _re.sub(r"g$", "", modelo).strip()
        classe_desejada = "BASE"
    elif not sufixo and _re.fullmatch("[0-9]{1,2}[a-z]?", modelo or ""):
        # Consulta numerica sem classe (iphone 13) = modelo Normal.
        classe_desejada = "BASE"
    baixo = texto.casefold()
    qualidades = [tok.upper() for tok in ("macaquinho", "wefix", "vivid", "incell", "china", "oled")
                  if _re.search(r"(?<![a-z0-9])" + tok + r"(?![a-z0-9])", baixo)]
    detalhe = None
    if "sem flex" in baixo:
        detalhe = "SEM FLEX"
    elif "com flex" in baixo:
        detalhe = "COM FLEX"
    elif "sem ci" in baixo:
        detalhe = "SEM CI"
    elif "com ci" in baixo or "cim" in baixo:
        detalhe = "COM CI"
    try:
        from modules.atual_catalogo_painel import criar_cliente_catalogo_database
        from modules.panel_db_catalog import catalog_request_scope
        base_modelo = _re.sub(r"g$", "", modelo).strip()
        termos = []
        usou_g = False
        # Sem classe explicita, o modelo Normal da linha classica e "7G/8G".
        if (com_g or modelo.endswith("g")) and base_modelo:
            termos.append("iphone " + base_modelo + "g")
            usou_g = True
        elif _re.fullmatch(r"\d{1,2}", modelo or "") and not sufixo:
            termos.append("iphone " + modelo + "g")
        termos.append(("iphone " + modelo).strip())
        itens = []
        with catalog_request_scope():
            cliente = criar_cliente_catalogo_database()
            for termo in termos:
                pagina = cliente.search_products(
                    "612d6036-2927-48d7-a063-f0166d24ec01",
                    termo, limit=250, offset=0)
                candidatos = pagina.get("items") or []
                if candidatos:
                    itens = candidatos
                    break
        if sufixo and _re.fullmatch(r"\d{1,2}", base_modelo or ""):
            padrao_modelo = r"(?<![0-9])" + base_modelo + r"\s*" + _re.escape(sufixo).replace(r"\ ", r"\s+")
            itens = [x for x in itens
                     if _re.search(padrao_modelo, str(x.get("name") or ""), _re.I)]
        if cor:
            itens = [x for x in itens if cor in str(x.get("name") or "").casefold()]
        itens = [x for x in itens
                 if _label_disponivel(x.get("availability_label"))]
        # X, XR e XS são famílias distintas; XS também não inclui XS MAX.
        # A classe comercial BASE não separa esses modelos no banco.
        from modules.atual_consulta_catalogo_final import _filtrar_familia_iphone_exata
        itens = _filtrar_familia_iphone_exata(itens, modelo)
        if classe_desejada:
            # Classe e o criterio definitivo para modelos parecidos (11 / 11 Pro /
            # 11 Pro Max, SE 2020/2022 etc.), valido para TODOS os iPhones.
            filtrados = [x for x in itens
                         if str(x.get("classe") or "").strip().upper() == classe_desejada]
            if filtrados:
                itens = filtrados
            elif classe_desejada == "SE":
                # A API do catalogo nem sempre devolve "classe"; nesse caso usa
                # o padrao do nome da planilha (SE 2020 / SE 2022).
                itens = [x for x in itens
                         if _re.search(r"\bSE\s+20\d{2}\b", str(x.get("name") or ""), _re.I)]
            else:
                # Quando a API nao devolve "classe", usa o nome da planilha.
                # PRO nao pode incluir PRO MAX.
                def _tem(texto_item, token):
                    alvo = _re.sub(r"[^A-Z0-9]+", " ", str(texto_item or "").upper())
                    return _re.search(r"(?<![A-Z0-9])" + _re.escape(token) + r"(?![A-Z0-9])", alvo) is not None
                if classe_desejada == "PRO MAX":
                    itens = [x for x in itens if _tem(x.get("name"), "PRO MAX")]
                elif classe_desejada == "PRO":
                    itens = [x for x in itens
                             if _tem(x.get("name"), "PRO") and not _tem(x.get("name"), "PRO MAX")]
                elif classe_desejada == "BASE":
                    itens = [x for x in itens
                             if "/" in str(x.get("name") or "") or not any(_tem(x.get("name"), t)
                                        for t in ("PRO", "PLUS", "MINI", "ULTRA", "SE"))]
                else:
                    itens = [x for x in itens if _tem(x.get("name"), classe_desejada)]
        if qualidades:
            itens = [x for x in itens
                     if all(q in str(x.get("name") or "").upper() for q in qualidades)]
        if detalhe:
            itens = [x for x in itens
                     if detalhe in str(x.get("name") or "").upper()]
        if ano:
            itens = [x for x in itens if ano in str(x.get("name") or "")]
        if not itens:
            if sufixo or com_g or (m.group(1) and _re.match(r"\d", m.group(1))):
                out = dict(base) if isinstance(base, dict) else {}
                out.update({"resposta": "Não tem, amg!", "acao": "responder_produto", "humano": False, "_resposta_final": True})
                return out
            return base
        linhas = []
        for item in itens:
            nome = str(item.get("name") or "").strip()
            label = _re.sub(r"(?i)^tela\s+iphone\s+", "", nome)
            if com_g or usou_g:
                label = _re.sub(r"(?i)(?<=\d)g\b", "", label)
                label = _re.sub(r"(?i)\s+g\b", "", label)
            preco = item.get("price")
            try:
                preco_txt = ("R$ " + ("%.2f" % float(preco)).replace(".", ",")) if preco is not None else ""
            except Exception:
                preco_txt = str(preco or "")
            if preco_txt:
                linhas.append("* %s - %s" % (label, preco_txt))
        if not linhas:
            return base
        try:
            from modules.atual_estilo import promocao_atual
            promo = str(promocao_atual() or "").strip()
        except Exception:
            promo = ""
        resposta = "Tem Sim, FRONTAL iPhone %s\n\n%s" % (modelo.upper(), "\n".join(linhas))
        if promo:
            resposta += "\n\n" + promo
        out = dict(base) if isinstance(base, dict) else {}
        out.update({"resposta": resposta, "acao": "responder_produto", "humano": False})
        return out
    except Exception:
        return base


def _combinar_geracoes_catalogo(proc, chat_id, mensagem, contexto, base):
    """Never merge 4G/5G catalogs; the exact resolver owns family selection."""
    # The previous implementation queried both network variants and joined
    # their responses after the exact resolver had already asked the customer
    # to identify the device. That bypassed family isolation and could expose
    # duplicate or incompatible products. Keep the hook for old call sites,
    # but always preserve the exact resolver's result.
    return base


def _responder_separacao_persistida(chat_id, contexto, outcome, resposta_acao=ATUAL_SEPARATION_REPLY):
    order_number = outcome.get("order_number")
    quantity = str(outcome.get("quantity_added") or "")
    if "." in quantity:
        quantity = quantity.rstrip("0").rstrip(".")
    unit_price = _formatar_moeda_separacao(outcome.get("unit_price"))
    total = _formatar_moeda_separacao(outcome.get("order_total"))
    action = "Pedido iniciado" if outcome.get("order_created") else "Pedido atualizado"
    expiry = _formatar_vencimento_reserva(outcome.get("reservation_expires_at"))
    parts = [f"{resposta_acao}, amg! {action} #{order_number}."]
    parts.append(f"{quantity} × {outcome.get('product_name')}" + (f" — {unit_price} cada" if unit_price else ""))
    if total:
        parts.append(f"Total parcial do pedido: {total}.")
    if expiry:
        parts.append(f"A reserva fica válida até {expiry}.")
    contexto.pop("separacao_pendente", None)
    # Continua a montagem: cada reserva do dia acrescenta itens ao mesmo
    # pedido WhatsApp em PEDIDOS (customer_orders, source=whatsapp).
    contexto["aguardando"] = "mais_itens"
    salvar_contexto(chat_id, contexto)
    parts.append("Algo mais ?")
    return responder_cliente(chat_id, contexto, "\n".join(parts), incluir_saudacao=False)


def _registrar_separacao_waha(evento, chat_id, contexto, candidate, quantity, *, customer_name=None, message_id=None):
    event_id = message_id or _separacao_evento_id(evento)
    session = str(evento.get("session") or WAHA_SESSION or "atual").strip()
    if not event_id:
        return {"status": "invalid_message_id"}
    try:
        from modules.atual_catalogo_painel import criar_cliente_catalogo_database

        client = criar_cliente_catalogo_database()
        client.require_database_source()
        if _restricao_separacao(evento):
            return {"status": "closed"}
        return client.submit_order_separation({
            "session": session,
            "message_id": event_id,
            "phone": chat_id,
            "customer_name": customer_name,
            "product_id": candidate["product_id"],
            "quantity": quantity,
            "quoted_price": candidate["quoted_price"],
        })
    except Exception as error:
        print(
            "[WAHA SEPARATION] intake unavailable:",
            type(error).__name__,
            f"session={session}",
            flush=True,
        )
        return {"status": "request_uncertain"}


def _executar_separacao_pendente(evento, chat_id, mensagem, contexto):
    pending = contexto.get("separacao_pendente")
    if not isinstance(pending, dict):
        return None
    try:
        started = float(pending.get("started_at") or 0)
    except (TypeError, ValueError):
        started = 0
    if started <= 0 or time.time() - started > _SEPARATION_PENDING_TTL_SECONDS:
        contexto.pop("separacao_pendente", None)
        salvar_contexto(chat_id, contexto)
        return None

    stage = str(pending.get("stage") or "")
    candidates = pending.get("candidates")
    candidates = candidates if isinstance(candidates, list) else []
    quantity = pending.get("quantity")
    customer_name = pending.get("customer_name")

    option_answer = atual_extrair_indice_opcao_separacao(
        mensagem, permitir_numero_isolado=True
    ) is not None
    quantity_answer = atual_extrair_quantidade_resposta(mensagem) is not None
    is_price_question = bool(re.search(
        r"\b(?:quanto|preco|valor|custa|custa quanto)\b",
        normalizar_texto(mensagem),
    ))
    if stage != "retry" and (
        _eh_consulta_explicita_categoria_modelo(mensagem)
        or is_price_question
        or (_tem_pista_de_nova_consulta(mensagem) and not option_answer and not quantity_answer)
    ):
        contexto.pop("separacao_pendente", None)
        salvar_contexto(chat_id, contexto)
        return None

    if stage == "opcao":
        index = atual_extrair_indice_opcao_separacao(mensagem, permitir_numero_isolado=True)
        if index is None or not 0 <= index < len(candidates):
            answer = "Amg, responda com o número da opção que quer reservar."
            return responder_cliente(chat_id, contexto, answer, incluir_saudacao=False)
        pending["candidate"] = candidates[index]
        pending.pop("candidates", None)
        if quantity is None:
            pending["stage"] = "quantidade"
            contexto["separacao_pendente"] = pending
            salvar_contexto(chat_id, contexto)
            return responder_cliente(
                chat_id, contexto,
                f"Quantas unidades de {pending['candidate']['name']} quer separar, amg?",
                incluir_saudacao=False,
            )
        stage = "reservar"

    elif stage == "quantidade":
        quantity = atual_extrair_quantidade_resposta(mensagem)
        if quantity is None:
            return responder_cliente(
                chat_id, contexto,
                "Amg, me diga a quantidade em números, por exemplo: 1 ou 2.",
                incluir_saudacao=False,
            )
        pending["quantity"] = quantity
        pending["stage"] = "reservar"
        contexto["separacao_pendente"] = pending
        salvar_contexto(chat_id, contexto)
        stage = "reservar"

    elif stage == "nome":
        if not _separacao_nome_valido(mensagem):
            if (
                _eh_consulta_explicita_categoria_modelo(mensagem)
                or re.search(r"\b(?:quanto|preco|valor|tem|tela|bateria|frontal|display|modulo)\b", normalizar_texto(mensagem))
            ):
                contexto.pop("separacao_pendente", None)
                salvar_contexto(chat_id, contexto)
                return None
            return responder_cliente(
                chat_id, contexto,
                "Amg, para vincular o pedido ao cliente, me diga o nome que devo colocar.",
                incluir_saudacao=False,
            )
        customer_name = " ".join(str(mensagem).split()).strip()
        pending["customer_name"] = customer_name
        stage = "reservar"

    elif stage == "retry":
        if normalizar_texto(mensagem).strip() not in {"tentar novamente", "tenta novamente", "sim"}:
            if _eh_consulta_explicita_categoria_modelo(mensagem):
                contexto.pop("separacao_pendente", None)
                salvar_contexto(chat_id, contexto)
                return None
            return None
        stage = "reservar"

    if stage != "reservar":
        return None

    candidate = pending.get("candidate")
    quantity = pending.get("quantity")
    if not isinstance(candidate, dict) or not quantity:
        contexto.pop("separacao_pendente", None)
        salvar_contexto(chat_id, contexto)
        return responder_cliente(chat_id, contexto, ATUAL_FALLBACK, incluir_saudacao=False)

    if _restricao_separacao(evento):
        contexto.pop("separacao_pendente", None)
        return responder_cliente(chat_id, contexto, _SEPARACAO_FECHADA)
    outcome = _registrar_separacao_waha(
        evento,
        chat_id,
        contexto,
        candidate,
        quantity,
        customer_name=customer_name,
        message_id=pending.get("request_message_id"),
    )
    status = str(outcome.get("status") or "")
    if status == "closed":
        contexto.pop("separacao_pendente", None)
        return responder_cliente(chat_id, contexto, _SEPARACAO_FECHADA)
    if status == "reserved":
        return _responder_separacao_persistida(
            chat_id,
            contexto,
            outcome,
            pending.get("reply") or ATUAL_SEPARATION_REPLY,
        )
    if status == "need_customer_name":
        pending["stage"] = "nome"
        contexto["separacao_pendente"] = pending
        salvar_contexto(chat_id, contexto)
        return responder_cliente(
            chat_id, contexto,
            atual_resposta_falha_separacao(status, pending.get("reply")),
            incluir_saudacao=False,
        )
    if status == "price_changed":
        contexto.pop("separacao_pendente", None)
        salvar_contexto(chat_id, contexto)
        return responder_cliente(
            chat_id, contexto,
            atual_resposta_falha_separacao(status, pending.get("reply")),
            incluir_saudacao=False,
        )
    if status == "request_uncertain":
        pending["stage"] = "retry"
        contexto["separacao_pendente"] = pending
        salvar_contexto(chat_id, contexto)
        return responder_cliente(
            chat_id, contexto,
            atual_resposta_falha_separacao(status, pending.get("reply")),
            incluir_saudacao=False,
        )

    contexto.pop("separacao_pendente", None)
    salvar_contexto(chat_id, contexto)
    return responder_cliente(
        chat_id,
        contexto,
        atual_resposta_falha_separacao(status, pending.get("reply")),
        incluir_saudacao=False,
    )


def _iniciar_separacao_waha(evento, chat_id, mensagem, contexto):
    resposta_acao = atual_resposta_intencao_separacao(mensagem)
    if atual_solicitacao_separacao_multipla(mensagem):
        return responder_cliente(
            chat_id, contexto,
            resposta_acao,
            incluir_saudacao=False,
        )
    candidates = _separacao_candidatos_contexto(contexto)
    if atual_cotacoes_legadas_reserva(contexto):
        candidates = _resolver_cotacoes_legadas_painel(contexto)
        if candidates:
            salvar_contexto(chat_id, contexto)
    if not candidates:
        contexto.pop("separacao_pendente", None)
        return responder_cliente(
            chat_id, contexto,
            f"{resposta_acao}, amg! Qual produto você quer reservar? Vou conferir a opção no catálogo antes de registrar.",
            incluir_saudacao=False,
        )
    message_id = _separacao_evento_id(evento)
    if not message_id:
        return responder_cliente(chat_id, contexto, ATUAL_FALLBACK, incluir_saudacao=False)
    quantity = atual_extrair_quantidade_separacao(mensagem)
    pending = {
        "request_message_id": message_id,
        "started_at": time.time(),
        "quantity": quantity,
        "reply": resposta_acao,
        "candidates": candidates,
    }
    if len(candidates) > 1:
        pending["stage"] = "opcao"
        contexto["separacao_pendente"] = pending
        salvar_contexto(chat_id, contexto)
        options = [
            f"{index}. {candidate['name']} — {_formatar_moeda_separacao(candidate['quoted_price'])}"
            for index, candidate in enumerate(candidates, start=1)
        ]
        return responder_cliente(
            chat_id, contexto,
            f"{resposta_acao}, amg! Encontrei mais de uma opção na cotação. Qual deseja reservar? Responda com o número:\n"
            + "\n".join(options),
            incluir_saudacao=False,
        )
    pending["candidate"] = candidates[0]
    pending.pop("candidates", None)
    if quantity is None:
        pending["stage"] = "quantidade"
        contexto["separacao_pendente"] = pending
        salvar_contexto(chat_id, contexto)
        return responder_cliente(
            chat_id, contexto,
            f"{resposta_acao}, amg! Quantas unidades de {candidates[0]['name']} quer separar?",
            incluir_saudacao=False,
        )
    pending["stage"] = "reservar"
    contexto["separacao_pendente"] = pending
    salvar_contexto(chat_id, contexto)
    return _executar_separacao_pendente(evento, chat_id, mensagem, contexto)


def _processar_evento_waha_impl_core_inner(evento):
    if evento.get("event") != "message":
        return {
            "ok": True,
            "ignorado": True,
            "motivo": "evento_nao_message",
        }

    payload = evento.get(
        "payload"
    ) or {}

    if payload.get("fromMe"):
        return {
            "ok": True,
            "ignorado": True,
            "motivo": "mensagem_propria",
        }

    chat_id = payload.get(
        "from"
    )

    mensagem = _extrair_texto_mensagem_waha(payload)
    # Route the verified shorthand through the same full catalog lookup.
    if re.fullmatch(
        r"(?:tela|frontal)\s+14\s+pro\s*max[?!.]*",
        (mensagem or "").strip(),
        flags=re.IGNORECASE,
    ):
        mensagem = "tela iPhone 14 Pro Max"

    if not chat_id:
        return {
            "ok": True,
            "ignorado": True,
            "motivo": "sem_chat_id",
        }

    if chat_id == "status@broadcast":
        return {
            "ok": True,
            "ignorado": True,
            "motivo": "status_broadcast",
        }

    if chat_id.endswith(
        "@g.us"
    ):
        return {
            "ok": True,
            "ignorado": True,
            "motivo": "grupo",
        }

    if atual_is_non_text_media(payload):
        print(
            "[WAHA] midia nao textual ignorada",
            f"session={evento.get('session') or 'atual'}",
            f"tipo={payload.get('type') or payload.get('event') or 'desconhecido'}",
            flush=True,
        )
        return {
            "ok": True,
            "ignorado": True,
            "motivo": "midia_nao_textual",
        }

    if not mensagem:
        print(
            "[WAHA] mensagem sem texto",
            f"session={evento.get('session') or 'atual'}",
            f"tipo={payload.get('type') or payload.get('event') or 'desconhecido'}",
            f"media={bool(payload.get('hasMedia') or payload.get('media'))}",
            flush=True,
        )
        return {
            "ok": True,
            "ignorado": True,
            "motivo": "sem_texto",
        }

    # A prévia usa seu próprio contexto. Em atendimento real não há
    # retomada por intenção, troca de produto, passagem de tempo ou nova sessão HTTP.
    try:
        decision, _ = _bot_console_handoff_decision(evento)
    except Exception as error:
        print("[HUMAN GATE] decisão indisponível", type(error).__name__, flush=True)
        decision = "HUMAN_LOCK"
    if decision != "CONTINUE":
        return {"ok": True, "ignorado": True, "motivo": "human_handoff_human_lock", "resposta": None}

    modo_somente_catalogo = True
    contexto = obter_contexto(
        chat_id
    )


    from modules.fallback_sjc import asks_for_update, pending_update, NOTICE
    if asks_for_update(mensagem):
        from modules.continuidade import safe
        pending = (contexto.get("ap_preview_question") if _bot_console_capture() is not None
                   else safe(pending_update, _atual_get_session(), chat_id))
        if pending:
            return {"ok":True, "tipo":"retorno_pendente",
                    "resposta": responder_cliente(chat_id, contexto, NOTICE)}
    if _pergunta_horario(mensagem):
        return {"ok": True, "tipo": "horarios",
                "resposta": responder_cliente(chat_id, contexto, _HORARIOS)}

    restricao = _restricao_separacao(evento)
    if restricao:
        pendente = contexto.pop("separacao_pendente", None)
        if pendente:
            salvar_contexto(chat_id, contexto)
        pedido = atual_eh_intencao_separacao(mensagem)
        if pedido or (pendente and (mensagem.strip().isdigit() or not _tem_pista_de_peca_conhecida(mensagem))):
            consulta = _consulta_sem_reserva(mensagem) if pedido else ""
            if not consulta or _AVISO_PEDIDO.get():
                return {"ok": True, "tipo": "separacao_fora_horario",
                        "resposta": responder_cliente(chat_id, contexto, _SEPARACAO_FECHADA)}
            # Executar apenas a parte comercial de leitura. Não duplicar entradas.
            token = _AVISO_PEDIDO.set(_SEPARACAO_FECHADA)
            try:
                revisado = dict(evento, payload=dict(payload, body=consulta))
                return _processar_evento_waha_impl_core_inner(revisado)
            finally:
                _AVISO_PEDIDO.reset(token)

    if _bot_console_capture() is not None:
        preview_context = contexto
        if preview_context.get("separacao_pendente"):
            preview_context.pop("separacao_pendente", None)
            salvar_contexto(chat_id, preview_context)
        if atual_tipo_intencao_separacao(mensagem) == "separa":
            return {"ok": True, "tipo": "separacao_confirmada",
                    "resposta": responder_cliente(chat_id, preview_context, ATUAL_SEPARATION_REPLY)}
        if atual_eh_intencao_separacao(mensagem):
            # With no quote, the live handler only acknowledges and asks for
            # the product. Reuse that conversational path without permitting
            # any reservation or resolving legacy quotes in the console.
            if (not _separacao_candidatos_contexto(preview_context)
                    and not atual_cotacoes_legadas_reserva(preview_context)):
                resposta_preview = _iniciar_separacao_waha(
                    evento, chat_id, mensagem, preview_context
                )
                return {
                    "ok": True,
                    "tipo": "preview_separacao_conversacional",
                    "resposta": resposta_preview,
                }
            resposta_preview = responder_cliente(
                chat_id,
                preview_context,
                "Este chat permite consultar o catálogo. Para reservar um produto, use o atendimento oficial.",
                incluir_saudacao=False,
            )
            return {
                "ok": True,
                "tipo": "preview_catalogo_only",
                "resposta": resposta_preview,
            }

    # Remover qualquer estado antigo de pedido da conversa sem tocar no
    # banco comercial nem no catálogo.
    estado_pedido_antigo = any(
        contexto.get(chave)
        for chave in (
            "pedido", "pedido_anterior", "pdv_order_token", "pdv_order_id",
            "pdv_order_number", "status_pedido", "forma_retirada",
            "forma_pagamento", "quantidade_pendente_pedido",
            "decisao_pedido_anterior",
        )
    )
    if estado_pedido_antigo:
        for chave in (
            "pedido", "pedido_anterior",
        ):
            contexto[chave] = []
        for chave in (
            "pdv_order_token", "pdv_order_id", "pdv_order_number",
            "status_pedido", "forma_retirada", "forma_pagamento",
            "quantidade_pendente_pedido", "decisao_pedido_anterior",
            "opcao_selecionada", "aguardando",
        ):
            contexto[chave] = None
        salvar_contexto(chat_id, contexto)

    # Mantém o nome exibido pelo WhatsApp para o renderer do pedido.
    dados_contato = payload.get("_data") or payload.get("data") or {}
    nome_whatsapp = (
        payload.get("notifyName")
        or payload.get("pushName")
        or dados_contato.get("notifyName")
        or dados_contato.get("pushName")
        or (dados_contato.get("_data") or {}).get("notifyName")
    )
    if nome_whatsapp:
        contexto["nome_whatsapp"] = str(nome_whatsapp).strip()

    # Status de retirada não é escolha de produto. Em respostas a mensagens
    # citadas, somente o corpo novo deve chegar ao interpretador.
    if (not modo_somente_catalogo) and _mensagem_e_status_retirada(mensagem):
        contexto["aguardando"] = "aguardando_fechamento"
        salvar_contexto(chat_id, contexto)
        return {
            "ok": True,
            "tipo": "pedido_status_retirada",
            "resposta": "Entendido, amg.",
        }

    # CONSULTA_PEDIDO_ANTES_DO_SELETOR_V1
    if (not modo_somente_catalogo) and _eh_consulta_de_pedido(mensagem):
        if contexto.get("pedido"):
            resposta_pedido = mostrar_pedido(contexto)
        else:
            resposta_pedido = "Não encontrei pedido aberto para esta conversa, amg."
        return {
            "ok": True,
            "tipo": "consulta_pedido",
            "resposta": responder_cliente(chat_id, contexto, resposta_pedido),
        }

    # ENCERRAMENTO_DA_INCLUSAO_V1
    # Depois de "Algo mais?", respostas como "Por enquanto só. Obrigado"
    # encerram apenas a inclusão. Elas nunca são seleção de produto.
    estado_atual = contexto.get("aguardando")
    estados_de_fechamento = {
        "confirmar_fechamento", "forma_retirada", "forma_pagamento",
        "decidir_pedido_anterior",
    }
    texto_normalizado = normalizar_texto(mensagem).strip()
    negacao_de_mais_itens = (
        texto_normalizado in {"nao", "n"}
        and estado_atual not in estados_de_fechamento
    )
    if (not modo_somente_catalogo) and (
        (
            contexto.get("pedido")
            or contexto.get("opcoes")
            or estado_atual in {
                "opcao", "selecionar_produto_para_pedido", "mais_itens"
            }
        )
        and
        (_eh_encerramento_inclusao(mensagem) or negacao_de_mais_itens)
        and estado_atual not in estados_de_fechamento
    ):
        for chave in ("opcoes", "ultimas_opcoes_orcamento", "opcao_selecionada", "produto_em_foco"):
            contexto[chave] = [] if chave in {"opcoes", "ultimas_opcoes_orcamento"} else None
        contexto["aguardando"] = "confirmar_fechamento"
        contexto["status_pedido"] = "aguardando_fechamento"
        salvar_contexto(chat_id, contexto)
        resposta_encerramento = (
            mostrar_pedido(contexto)
            + "\nPosso fechar o pedido, amg?"
            if contexto.get("pedido")
            else "Certo, amg. Quando quiser, diga: pode fechar o pedido."
        )
        return {
            "ok": True,
            "tipo": "aguardando_fechamento",
            "resposta": responder_cliente(chat_id, contexto, resposta_encerramento),
        }

    # FECHAMENTO_EXPLICITO_V1: deve vencer o conversation_gate.
    if (not modo_somente_catalogo) and contexto.get("pedido") and _eh_fechamento_explicito(mensagem):
        contexto["aguardando"] = "confirmar_fechamento"
        contexto["status_pedido"] = "aguardando_fechamento"
        salvar_contexto(chat_id, contexto)
        resposta_fechamento = (
            "Fecho sim, amg!\n\n"
            + mostrar_pedido(contexto)
            + "\nPosso finalizar o pedido?"
        )
        return {
            "ok": True,
            "tipo": "confirmar_fechamento",
            "resposta": responder_cliente(chat_id, contexto, resposta_fechamento),
        }

    # Categoria + modelo explícitos nunca são resposta da lista anterior.
    # Isso evita, por exemplo, responder A15 para "Bateria iPhone 12".
    if _eh_consulta_explicita_categoria_modelo(mensagem):
        if core_pode_iniciar_nova_consulta(
            contexto,
            estados_bloqueados=ESTADOS_BLOQUEIAM_NOVA_CONSULTA,
        ):
            core_resetar_contexto_consulta(contexto)
            contexto.pop("separacao_pendente", None)
            contexto.pop("cotacao_reserva", None)
            salvar_contexto(chat_id, contexto)
            print("[CONTEXTO] categoria+modelo explícitos venceram contexto", flush=True)

    # Uma nova peça/modelo abandona imediatamente a seleção anterior.
    # Preço, qualidade, variante ou número continuam sendo escolha apenas
    # quando já existe um pedido em separação.
    preserva_esclarecimento_numerico = (
        contexto.get("aguardando") == CORE_MODELO_NUMERICO_SEM_MARCA
        and not core_detectar_tipo_contexto(mensagem)
    )
    preserva_esclarecimento_rede = _preserva_esclarecimento_rede(
        mensagem,
        contexto,
    )
    if not preserva_esclarecimento_numerico and not preserva_esclarecimento_rede and _nova_consulta_deve_vencer_selecao(mensagem, contexto):
        if core_pode_iniciar_nova_consulta(
            contexto,
            estados_bloqueados=ESTADOS_BLOQUEIAM_NOVA_CONSULTA,
        ):
            core_resetar_contexto_consulta(contexto)
            contexto.pop("separacao_pendente", None)
            contexto.pop("cotacao_reserva", None)
            salvar_contexto(chat_id, contexto)
            print("[CONTEXTO] nova peça venceu seleção anterior", flush=True)

    # Remove somente o marcador Redis legado. A tomada humana explícita é
    # determinada pela flag persistida consultada no gate acima; um marcador
    # antigo deixado por um fallback nunca deve silenciar o próximo texto.
    if contexto.pop("human_mode", None):
        salvar_contexto(chat_id, contexto)

    if atual_tipo_intencao_separacao(mensagem) == "separa":
        token_separacao = _RESPOSTA_CURTA_SEPARACAO.set(True)
        try:
            resposta_separacao = _iniciar_separacao_waha(evento, chat_id, mensagem, contexto)
        finally:
            _RESPOSTA_CURTA_SEPARACAO.reset(token_separacao)
        return {"ok": True, "tipo": "separacao_pedido", "resposta": resposta_separacao}

    # Respostas a uma pergunta pendente (opção, quantidade, nome ou repetição
    # segura) são resolvidas antes do filtro conversacional do catálogo.
    if isinstance(contexto.get("separacao_pendente"), dict):
        resposta_pendente_separacao = _executar_separacao_pendente(
            evento, chat_id, mensagem, contexto
        )
        if resposta_pendente_separacao is not None:
            return {
                "ok": True,
                "tipo": "separacao_pendente",
                "resposta": resposta_pendente_separacao,
            }

    # Uma separação só é confirmada depois de persistir a reserva no pedido.
    if atual_eh_intencao_separacao(mensagem):
        resposta_separacao = _iniciar_separacao_waha(
            evento, chat_id, mensagem, contexto
        )
        return {
            "ok": True,
            "tipo": "separacao_pedido",
            "resposta": resposta_separacao,
        }

    # A intenção explícita de pedido precisa passar antes do conversation_gate.
    # Frases como "separa uma" não repetem tela/bateria e, se o gate rodar
    # primeiro, são classificadas como desconhecidas e caem no fallback.
    intencao_compra_pre = False if modo_somente_catalogo else atual_eh_intencao_pedido(mensagem)
    selecao_pendente_pre = (
        contexto.get("aguardando") in {
            "opcao",
            "selecionar_produto_para_pedido",
        }
        and bool(
            contexto.get("opcoes")
            or contexto.get("ultimas_opcoes_orcamento")
        )
    )

    # Conversas conhecidas precisam ser respondidas antes do filtro de
    # catalogo. Assim cumprimentos, agradecimentos e cortesia nao caem no
    # escopo restrito de telas/baterias.
    gate_conversacional = atual_conversation_gate(
        mensagem,
        contexto,
    )
    if not preserva_esclarecimento_rede and gate_conversacional and gate_conversacional.get("suppress"):
        print(
            "[WAHA] eco do fallback do cliente silenciado",
            f"session={evento.get('session') or 'atual'}",
            flush=True,
        )
        return {
            "ok": True,
            "tipo": gate_conversacional.get("kind"),
            "ignorado": True,
            "motivo": "eco_de_fallback_do_cliente",
            "resposta": None,
        }
    if not preserva_esclarecimento_rede and gate_conversacional and gate_conversacional.get("response") and gate_conversacional.get("kind") not in {
        "CONTEXT_PRICE",
        "CONTEXT_CONTINUATION",
        "PURE_GREETING",
        "INCOMPLETE_AVAILABILITY",
    }:
        tipo_gate = gate_conversacional.get("kind")
        resposta_gate = gate_conversacional.get("response") or ATUAL_FALLBACK
        resposta_gate = responder_cliente(
            chat_id,
            contexto,
            resposta_gate,
            incluir_saudacao=tipo_gate not in {
                "THANKS",
                "KEYWORD_REACTION",
                "NO_RESPONSE",
                "CONFIRMATION",
                "CASUAL_CONVERSATION",
                "STATUS_QUERY",
                "LOGISTICS",
            },
        )
        return {
            "ok": True,
            "tipo": gate_conversacional.get("kind"),
            "resposta": resposta_gate,
        }

    if not preserva_esclarecimento_rede and gate_conversacional and gate_conversacional.get("kind") == "INCOMPLETE_AVAILABILITY":
        print(
            "[WAHA] disponibilidade incompleta pedindo esclarecimento",
            f"session={evento.get('session') or 'atual'}",
            flush=True,
        )
        resposta_incompleta = responder_cliente(
            chat_id,
            contexto,
            "Claro! Qual peça você procura e para qual marca e modelo?",
        )
        return {
            "ok": True,
            "tipo": "disponibilidade_incompleta",
            "resposta": resposta_incompleta,
        }

    # SAUDACAO_PRIORIDADE_ABSOLUTA_V2
    # Saudacao pura e respondida antes do catalogo e do fallback.
    resultado_saudacao_guard = (
        atual_tratar_saudacao_pura_guard(
            chat_id,
            mensagem,
            contexto,
        )
    )

    if resultado_saudacao_guard:
        resposta_guard = resultado_saudacao_guard.get("resposta")
        if resposta_guard:
            enviar_texto(
                chat_id,
                resposta_guard,
            )

        return {
            "ok": True,
            "tipo": resultado_saudacao_guard.get("tipo"),
            "resposta": resposta_guard,
        }

    # PEDIDO_APOS_LISTA_V1
    # Seleções curtas reutilizam as opções da consulta anterior antes do
    # filtro de escopo, pois o cliente não precisa repetir tela/bateria.
    if (not modo_somente_catalogo) and (intencao_compra_pre or selecao_pendente_pre) and (
        contexto.get("aguardando") == "selecionar_produto_para_pedido"
        or contexto.get("opcoes")
        or contexto.get("ultimas_opcoes_orcamento")
        or contexto.get("produto_em_foco")
    ):
        resposta_pedido_pre = atual_tratar_pedido_contextual(
            chat_id,
            mensagem,
            contexto,
        )
        if resposta_pedido_pre:
            resposta_pedido_pre = responder_cliente(
                chat_id,
                contexto,
                resposta_pedido_pre,
            )
            return {
                "ok": True,
                "tipo": "pedido_contextual",
                "resposta": resposta_pedido_pre,
            }

    # CONTEXT_PRICE: reutiliza as opcoes da ultima consulta em vez de fallback.
    if not preserva_esclarecimento_rede and (gate_conversacional or {}).get("kind") == "CONTEXT_PRICE":
        opcoes_preco = contexto.get("opcoes") or contexto.get("ultimas_opcoes_orcamento") or []
        linhas_preco = []
        for opcao in opcoes_preco[:20]:
            nome = str(
                opcao.get("nome_produto") or opcao.get("descricao")
                or opcao.get("modelo") or opcao.get("name") or ""
            ).strip()
            if not nome:
                continue
            preco = opcao.get("preco") or opcao.get("price")
            if preco not in (None, "", 0):
                try:
                    valor = f"{float(preco):.2f}".replace(".", ",")
                except (TypeError, ValueError):
                    valor = str(preco)
                linhas_preco.append(f"* {nome} - R$ {valor}")
            else:
                linhas_preco.append(f"* {nome}")
        if linhas_preco:
            texto_preco = "Segue o valor das opcoes anteriores:\n" + "\n".join(linhas_preco)
            resposta_preco = responder_cliente(chat_id, contexto, texto_preco)
            return {"ok": True, "tipo": "context_price", "resposta": resposta_preco}

    # ATUAL_SCOPE_SCREEN_BATTERY_V3
    # Somente a consulta comercial exige pista de tela/bateria. Uma mensagem
    # desconhecida ja foi respondida pelo guard com o fallback seguro.
    if not preserva_esclarecimento_numerico and not preserva_esclarecimento_rede and not intencao_compra_pre and not _tem_pista_de_peca_conhecida(mensagem):
        resposta_escopo = ATUAL_FALLBACK
        resposta_escopo = responder_cliente(
            chat_id,
            contexto,
            resposta_escopo,
        )

        return {
            "ok": True,
            "tipo": "esclarecimento_escopo",
            "resposta": resposta_escopo,
        }

    if not preserva_esclarecimento_numerico and not preserva_esclarecimento_rede:
        _preparar_nova_consulta(
            mensagem,
            contexto,
        )

    # Saudação pura é tratada antes de
    # produto, pistas, pedido ou fallback.
    # CONSULTA_CATALOGO_AUTORIDADE_FINAL_V4
    # Tela/bateria são resolvidas aqui antes dos wrappers legados.
    # Saudação composta é separada sem perder a consulta.
    mensagem_catalogo_final = mensagem
    tipo_saudacao_catalogo_final, restante_catalogo_final = (
        atual_analisar_saudacao(mensagem)
    )

    if tipo_saudacao_catalogo_final and restante_catalogo_final:
        contexto["saudacao_pendente_tipo"] = tipo_saudacao_catalogo_final
        mensagem_catalogo_final = restante_catalogo_final
        salvar_contexto(chat_id, contexto)

    # DESAMBIGUACAO_DE_MODELO_COMPARTILHADO: modelos com o mesmo token em
    # mais de uma marca devem ser confirmados antes de responder.
    try:
        from modules.atual_consulta_catalogo_final import (
            _assinatura_modelo_compartilhada as ap_modelo_compartilhado,
            _marcas_para_assinatura as ap_marcas_assinatura,
        )
        assinatura_compartilhada = ap_modelo_compartilhado(mensagem_catalogo_final)
        if assinatura_compartilhada and contexto.get("aguardando") != CORE_MODELO_NUMERICO_SEM_MARCA:
            marcas_candidatas = ap_marcas_assinatura(assinatura_compartilhada)
            if len(marcas_candidatas) > 1:
                contexto["tipo"] = atual_detectar_tipo(mensagem_catalogo_final) or "tela"
                contexto["marca"] = None
                contexto["modelo"] = assinatura_compartilhada
                contexto["modelo_chave_pendente"] = assinatura_compartilhada
                contexto["modelo_exibicao_pendente"] = assinatura_compartilhada.upper()
                contexto["marcas_candidatas"] = marcas_candidatas
                contexto["mensagem_consulta_pendente"] = mensagem_catalogo_final
                contexto["aguardando"] = CORE_MODELO_NUMERICO_SEM_MARCA
                from modules.atual_saudacoes import (
                    marcar_boas_vindas as ap_marcar_boas_vindas,
                    periodo_atual as ap_periodo_atual,
                )
                ap_marcar_boas_vindas(contexto, ap_periodo_atual())
                salvar_contexto(chat_id, contexto)
                nomes = [marca.title() for marca in marcas_candidatas]
                lista = ", ".join(nomes[:-1]) + " ou " + nomes[-1]
                pergunta = f"de Qual Marca amg ? {lista} ?"
                salvar_contexto(chat_id, contexto)
                marcar_lida(chat_id)
                enviar_texto(chat_id, pergunta)
                return pergunta
    except Exception:
        pass

    resultado_catalogo_final = atual_processar_consulta_catalogo_final(
        chat_id,
        mensagem_catalogo_final,
        contexto,
    )
    resultado_catalogo_final = _combinar_geracoes_catalogo(
        atual_processar_consulta_catalogo_final,
        chat_id,
        mensagem_catalogo_final,
        contexto,
        resultado_catalogo_final,
    )
    resultado_catalogo_final = _resposta_iphone_g(
        chat_id,
        mensagem_catalogo_final,
        contexto,
        resultado_catalogo_final,
    )
    resultado_catalogo_final = _resposta_cor_direta(
        mensagem_catalogo_final,
        resultado_catalogo_final,
    )
    resultado_catalogo_final = _resposta_codigo_tela(
        mensagem_catalogo_final,
        resultado_catalogo_final,
    )
    resultado_catalogo_final = _resposta_modelo_direto(
        mensagem_catalogo_final,
        resultado_catalogo_final,
    )

    if resultado_catalogo_final:
        resultado_catalogo_final, saudacao_aplicada_runtime = (
            _catalogo_compartilhado_quando_fallback(
                resultado_catalogo_final,
                mensagem,
                chat_id,
            )
        )
        resposta_catalogo_final = resultado_catalogo_final.get("resposta")
        if resposta_catalogo_final and re.search(r"(?i)\biphone\b", mensagem) and not re.search(r"(?i)\b(?:pro\s*max|pro|mini|plus|ultra|se)\b", mensagem):
            _cls = ("PRO", "PRO MAX", "MINI", "PLUS", "ULTRA", "SE")
            def _tem_classe_linha(_linha, _c):
                _alvo = re.sub(r"[^A-Z0-9]+", " ", _linha.upper())
                return re.search(r"(?<![A-Z0-9])" + _c + r"(?![A-Z0-9])", _alvo) is not None
            resposta_catalogo_final = "\n".join(
                l for l in resposta_catalogo_final.splitlines()
                if not (l.startswith("* ") and "/" not in l and any(_tem_classe_linha(l, _c) for _c in _cls))
            )

        if resultado_catalogo_final.get("humano"):
            try:
                alerta_humano(
                    chat_id,
                    mensagem,
                    "consulta de catálogo não resolvida automaticamente",
                )
            except Exception as erro_alerta_catalogo:
                print(
                    "[CATALOGO_FINAL] falha no alerta:",
                    erro_alerta_catalogo,
                    flush=True,
                )

        if resposta_catalogo_final:
            if saudacao_aplicada_runtime:
                # The DB runtime already applied/persisted the greeting. Use a
                # fresh context and avoid applying a second greeting here.
                contexto = obter_contexto(chat_id)
            _registrar_cotacao_reserva_contexto(contexto, resultado_catalogo_final)
            resposta_catalogo_final = responder_cliente(
                chat_id,
                contexto,
                resposta_catalogo_final,
                incluir_saudacao=not saudacao_aplicada_runtime,
            )

        return {
            "ok": True,
            "tipo": "consulta_catalogo_final",
            "acao": resultado_catalogo_final.get("acao"),
            "resposta": resposta_catalogo_final,
        }

    # PROXIMA_PERGUNTA_SEMPRE_PRONTA_V1
    # Nova consulta ganha prioridade sobre
    # marca/modelo/opções antigas.
    try:
        resultado_nova_consulta = (
            atual_processar_proxima_pergunta(
                chat_id,
                mensagem,
                contexto,
            )
        )
    except Exception as erro_nova_consulta:
        print(
            '[PROXIMA_PERGUNTA] erro:',
            type(erro_nova_consulta).__name__,
            str(erro_nova_consulta),
            flush=True,
        )
        resultado_nova_consulta = None

    if resultado_nova_consulta:
        resposta_nova_consulta = (
            resultado_nova_consulta.get('resposta')
            or ATUAL_FALLBACK
        )


        resposta_nova_consulta = responder_cliente(
            chat_id,
            contexto,
            resposta_nova_consulta,
        )

        return {
            'ok': True,
            'tipo': 'nova_consulta',
            'acao': resultado_nova_consulta.get('acao'),
            'resposta': resposta_nova_consulta,
        }


    # PRIORIDADE_PISTAS_ATENDIMENTO_V2
    # A mensagem atual é interpretada antes
    # de qualquer estado antigo da consulta.
    resultado_pistas = (
        atual_processar_consulta_prioritaria(
            chat_id,
            mensagem,
            contexto,
        )
    )

    if resultado_pistas:
        resposta_pistas = (
            resultado_pistas.get('resposta')
            or ATUAL_FALLBACK
        )


        resposta_pistas = responder_cliente(
            chat_id,
            contexto,
            resposta_pistas,
        )

        return {
            'ok': True,
            'tipo': 'consulta_prioritaria',
            'acao': resultado_pistas.get('acao'),
            'resposta': resposta_pistas,
        }


    # SAUDACAO_COMPOSTA_GERAL
    tipo_saudacao_msg, restante_msg = (
        atual_analisar_saudacao(
            mensagem
        )
    )

    if (
        tipo_saudacao_msg
        and restante_msg
    ):
        contexto[
            "saudacao_pendente_tipo"
        ] = tipo_saudacao_msg

        mensagem = restante_msg

        salvar_contexto(
            chat_id,
            contexto,
        )

    # CORE_BOT_CONSULTA_GENERICA
    resposta_consulta_generica = (
        tratar_consulta_generica_modular(
            chat_id,
            mensagem,
            contexto,
        )
    )

    if resposta_consulta_generica:
        resposta_consulta_generica = (
            responder_cliente(
                chat_id,
                contexto,
                resposta_consulta_generica,
            )
        )

        return {
            "ok": True,
            "tipo": "consulta_generica",
            "resposta": resposta_consulta_generica,
        }    # PEDIDO_CONTEXTUAL_INDEPENDENTE_PRD
    # Fluxo de pedidos removido: não interpretar nem persistir carrinho.
    # PEDIDO_INTELIGENTE_LISTA_PRD_REMOVIDO_V4
    # Segunda chamada idêntica removida.

    slot = tratar_slots_pendentes(
        chat_id,
        mensagem,
        contexto,
    )

    if slot and slot.get("consumido"):
        resposta_slot = slot.get("resposta")

        if resposta_slot:
            resposta_slot = preparar_resposta_cliente(
                contexto,
                resposta_slot,
            )

            salvar_contexto(
                chat_id,
                contexto,
            )

            marcar_lida(chat_id)

            enviar_texto(
                chat_id,
                resposta_slot,
            )

        return {
            "ok": True,
            "tipo": "contexto_slot",
            "resposta": resposta_slot,
        }

    #
    # SAUDAÇÕES
    #
    # Nunca devem cair no fallback sem registro humano.
    #
    if eh_saudacao(mensagem):
        resposta = atual_resposta_saudacao_pura(
            contexto,
            mensagem,
        )

        salvar_contexto(
            chat_id,
            contexto,
        )

        marcar_lida(
            chat_id
        )

        enviar_texto(
            chat_id,
            resposta,
        )

        return {
            "ok": True,
            "tipo": "saudacao",
            "resposta": resposta,
        }


    # CONSULTA_MARCA_GERAL
    resposta_marca_geral = tratar_consulta_marca_geral(
        chat_id,
        mensagem,
        contexto,
    )

    if resposta_marca_geral:
        resposta_marca_geral = responder_cliente(
            chat_id,
            contexto,
            resposta_marca_geral,
        )

        return {
            "ok": True,
            "tipo": "consulta_marca",
            "resposta": resposta_marca_geral,
        }

    # CLASSIFICACAO_PRE_FLUXO_ATUAL
    classificacao_pre = tratar_classificacao_pre_fluxo(
        chat_id,
        mensagem,
        contexto,
    )

    if classificacao_pre:
        resposta_pre = responder_cliente(
            chat_id,
            contexto,
            classificacao_pre["resposta"],
        )

        return {
            "ok": True,
            "tipo": (
                "intervencao_humana"
                if classificacao_pre.get("humano")
                else "acessorio"
            ),
            "resposta": resposta_pre,
        }


    #
    # PEDIDO GENÉRICO DE AJUDA
    #
    if eh_pedido_generico_ajuda(mensagem):
        resposta = preparar_resposta_cliente(
            contexto,
            "Clarooo, amg. O que precisa?"
        )

        salvar_contexto(
            chat_id,
            contexto,
        )

        marcar_lida(chat_id)

        enviar_texto(
            chat_id,
            resposta,
        )

        return {
            "ok": True,
            "tipo": "ajuda",
            "resposta": resposta,
        }

    # CONSULTA_GENERICA_TELA_BATERIA_STARK
    texto_generico = normalizar_texto(
        mensagem
    ).strip()

    consultas_tela = {
        "tela",
        "tem tela",
        "tela tem",
        "tela nao tem",
        "nao tem tela",
        "terla",
        "trla",
        "telaa",
        "telq",
        "telas",
        "display",
        "frontal",
        "front",
        "touch",
        "modulo",
        "mod",
        "modu",
        "lcd",
        "oled",
    }

    consultas_bateria = {
        "bateria",
        "baterias",
        "tem bateria",
        "bateria tem",
        "bateria nao tem",
        "nao tem bateria",
        "bat",
    }

    tipo_generico = None

    if texto_generico in consultas_tela:
        tipo_generico = "tela"

    elif texto_generico in consultas_bateria:
        tipo_generico = "bateria"

    if tipo_generico:
        # Limpa somente a consulta de produto anterior.
        # O carrinho continua intacto.
        contexto["tipo"] = tipo_generico
        contexto["marca"] = None
        contexto["modelo"] = None
        contexto["mensagem_base"] = tipo_generico
        contexto["opcoes"] = []
        contexto["opcao_selecionada"] = None
        contexto["aguardando"] = "marca"

        resposta = preparar_resposta_cliente(
            contexto,
            "É de qual marca, amg?"
        )

        salvar_contexto(
            chat_id,
            contexto,
        )

        marcar_lida(chat_id)

        enviar_texto(
            chat_id,
            resposta,
        )

        return {
            "ok": True,
            "tipo": f"consulta_generica_{tipo_generico}",
            "resposta": resposta,
        }


    # Uma mensagem de compra completa precisa passar primeiro pelo
    # interpretador do catálogo. O fluxo contextual antigo respondia
    # "Qual produto?" antes de identificar frases como "coloca tela A30".
    intencao_compra_atual = False

    # PISTAS_ATUAIS_ANTES_ESTADO_V1
    #
    # A frase atual é interpretada ANTES
    # de confirmação/opções/modelo antigos.
    #
    # O verbo de compra e a quantidade nao fazem parte do nome do produto.
    # Limpar a acao antes da interpretacao evita que frases como
    # "coloca tela Samsung A30" sejam descartadas como contexto insuficiente.
    mensagem_para_consulta = (
        limpar_comandos_pedido(mensagem)
        if atual_eh_intencao_pedido(mensagem)
        else mensagem
    )

    resultado_entrada_atual = (
        atual_processar_entrada_consulta(
            chat_id,
            mensagem_para_consulta,
            contexto,
        )
    )

    if resultado_entrada_atual:
        _registrar_cotacao_reserva_contexto(contexto, resultado_entrada_atual)
        # Compra + produto único: converte a consulta em item do rascunho
        # somente quando o catálogo devolve uma única opção inequívoca.
        resultados_compra = resultado_entrada_atual.get("resultados") or []
        if intencao_compra_atual and len(resultados_compra) == 1:
            resposta_compra = atual_adicionar_ao_pedido(
                chat_id,
                contexto,
                resultados_compra[0],
                atual_extrair_quantidade(mensagem),
            )
            resposta_compra = responder_cliente(
                chat_id,
                contexto,
                resposta_compra,
            )
            return {
                "ok": True,
                "tipo": "pedido_adicionado",
                "resposta": resposta_compra,
            }

        if intencao_compra_atual and len(resultados_compra) > 1:
            contexto["opcoes"] = list(resultados_compra)
            contexto["ultimas_opcoes_orcamento"] = list(resultados_compra)
            contexto["quantidade_pendente_pedido"] = atual_extrair_quantidade(mensagem)
            contexto["aguardando"] = "selecionar_produto_para_pedido"
            salvar_contexto(chat_id, contexto)
            resposta_opcoes = ATUAL_SEPARATION_REPLY
            resposta_opcoes = responder_cliente(chat_id, contexto, resposta_opcoes)
            return {"ok": True, "tipo": "selecionar_produto_pedido", "resposta": resposta_opcoes}

        resposta_entrada_atual = (
            resultado_entrada_atual.get(
                "resposta"
            )
            or ATUAL_FALLBACK
        )

        resposta_entrada_atual = (
            responder_cliente(
                chat_id,
                contexto,
                resposta_entrada_atual,
            )
        )

        return {
            "ok": True,
            "tipo": "entrada_consulta",
            "acao": (
                resultado_entrada_atual.get(
                    "acao"
                )
            ),
            "resposta": (
                resposta_entrada_atual
            ),
        }


    resposta_confirmacao = tratar_confirmacao_modelo(
        chat_id,
        mensagem,
        contexto,
    )

    if resposta_confirmacao:
        resposta_confirmacao = responder_cliente(
            chat_id,
            contexto,
            resposta_confirmacao,
        )

        return {
            "ok": True,
            "tipo": "confirmacao_modelo",
            "resposta": resposta_confirmacao,
        }

    #
    # INTENÇÃO NATURAL DE FECHAR PEDIDO
    #
    resposta_mais_itens = normalizar_texto(mensagem) in {
        "nao", "não", "n", "so isso", "só isso", "e so isso", "é só isso",
    }
    if (not modo_somente_catalogo) and contexto.get("aguardando") == "mais_itens" and resposta_mais_itens:
        contexto["aguardando"] = "confirmar_fechamento"
        salvar_contexto(chat_id, contexto)
        resposta = mostrar_pedido(contexto) + "\nPosso fechar o pedido, amg?"
        resposta = responder_cliente(chat_id, contexto, resposta)
        return {"ok": True, "tipo": "confirmar_fechamento", "resposta": resposta}

    if (
        (not modo_somente_catalogo)
        and
        eh_intencao_finalizar(mensagem)
        and contexto.get("pedido")
        and contexto.get("aguardando")
        not in {
            "confirmar_fechamento",
            "forma_retirada",
            "decidir_pedido_anterior",
        }
    ):
        contexto["status_pedido"] = "em_montagem"

        # Se existe um pedido antigo pendente,
        # resolve isso antes de fechar o pedido atual.
        if contexto.get("pedido_anterior"):
            contexto["aguardando"] = (
                "decidir_pedido_anterior"
            )

            salvar_contexto(
                chat_id,
                contexto,
            )

            resposta = (
                listar_pedido_anterior(contexto)
                + "\nEsse pedido ainda vai também?"
            )

        else:
            contexto["aguardando"] = (
                "confirmar_fechamento"
            )

            salvar_contexto(
                chat_id,
                contexto,
            )

            resposta = (
                mostrar_pedido(contexto)
                + "\nPosso fechar o pedido, amg?"
            )

        resposta = responder_cliente(
            chat_id,
            contexto,
            resposta,
        )

        return {
            "ok": True,
            "tipo": "confirmar_fechamento",
            "resposta": resposta,
        }

    resposta_estado = None
    if not modo_somente_catalogo:
        resposta_estado = tratar_estado(
            chat_id,
            mensagem,
            contexto,
        )

    if resposta_estado:
        resposta_estado = responder_cliente(
            chat_id,
            contexto,
            resposta_estado,
        )

        return {
            "ok": True,
            "resposta": resposta_estado,
        }

    # PRD_ADICAO_EXPLICITA
    resposta_adicao_prd = None

    if resposta_adicao_prd:
        resposta_adicao_prd = responder_cliente(
            chat_id,
            contexto,
            resposta_adicao_prd,
        )

        return {
            "ok": True,
            "tipo": "pedido_adicionado",
            "resposta": resposta_adicao_prd,
        }

    mensagem_limpa = limpar_comandos_pedido(
        mensagem
    )

    #
    # Completa respostas curtas usando
    # o contexto anterior.
    #
    aguardando = contexto.get(
        "aguardando"
    )

    if aguardando == "marca":
        base = contexto.get(
            "mensagem_base"
        )

        if base:
            mensagem_limpa = (
                f"{base} {mensagem_limpa}"
            )

    elif aguardando == "modelo":
        tipo = contexto.get(
            "tipo"
        )

        marca = contexto.get(
            "marca"
        )

        partes = [
            parte
            for parte in [
                tipo,
                marca,
                mensagem_limpa,
            ]
            if parte
        ]

        mensagem_limpa = " ".join(
            partes
        )

    resultado = atender_mensagem(
        mensagem_limpa,
        chat_id=chat_id,
    )

    resposta = resultado.get(
        "resposta"
    )

    interpretacao = resultado.get(
        "interpretacao"
    ) or {}

    produto = interpretacao.get(
        "produto"
    ) or {}

    tipo = produto.get(
        "tipo"
    )

    marca = produto.get(
        "marca"
    )

    modelo = produto.get(
        "modelo"
    )

    if tipo:
        contexto["tipo"] = tipo

    if marca:
        contexto["marca"] = marca

    if modelo:
        contexto["modelo"] = modelo

    #
    # Pergunta de marca
    #
    if (
        resposta
        and resposta.startswith(
            "É de qual marca"
        )
    ):
        contexto[
            "aguardando"
        ] = "marca"

        contexto[
            "mensagem_base"
        ] = mensagem_limpa

    #
    # Pergunta de modelo
    #
    elif (
        resposta
        and resposta.startswith(
            "Qual o modelo"
        )
    ):
        contexto[
            "aguardando"
        ] = "modelo"

        contexto[
            "mensagem_base"
        ] = mensagem_limpa

    else:
        contexto[
            "mensagem_base"
        ] = None

    resultados = resultado.get(
        "resultados",
        [],
    )

    disponiveis = filtrar_disponiveis(
        resultados
    )

    if disponiveis:
        contexto[
            "opcoes"
        ] = disponiveis

        contexto[
            "aguardando"
        ] = "opcao"

    elif resposta not in {
        "É de qual marca, amg?",
        "Qual o modelo, amg?",
    }:
        contexto[
            "opcoes"
        ] = []

        if resposta != ATUAL_FALLBACK:
            contexto[
                "aguardando"
            ] = None

    if resposta == ATUAL_FALLBACK:
        alerta_humano(
            chat_id,
            mensagem,
            "solicitação não resolvida automaticamente",
        )

    salvar_contexto(
        chat_id,
        contexto,
    )

    if resposta:
        resposta = responder_cliente(
            chat_id,
            contexto,
            resposta,
        )

    return {
        "ok": True,
        "acao": resultado.get(
            "acao"
        ),
        "resposta": resposta,
    }


_AGRADECIMENTO_RE = re.compile(
    r"(?:muito\s+)?(?:obrigad[oa]s?|obg(?:d)?|valeu|vlw|grato|grata)"
    r"(?:\s+(?:amg|amigo|amiga))?",
    re.IGNORECASE,
)
_SAUDACAO_INICIAL_RE = re.compile(
    r"^\s*(?P<greeting>ol[aá]{1,3}\s+(?:muito\s+)?boa\s+(?:manh[aã]|tarde|noite)"
    r"|bom\s+dia|boa\s+tarde|boa\s+noite|oi{1,3}|ol[aá]{1,3})"
    r"(?:\s+(?:amg|amigo|amiga))?\s*[,!?.;:]+\s*",
    re.IGNORECASE,
)


def _remover_agradecimento_de_consulta(mensagem):
    """Remove only a leading/trailing courtesy token around a real query."""
    original = str(mensagem or "").strip()
    if not original:
        return None

    greeting = ""
    greeting_match = _SAUDACAO_INICIAL_RE.match(original)
    if greeting_match:
        greeting = original[:greeting_match.end()].strip()
        remainder = original[greeting_match.end():].strip()
    else:
        remainder = original

    # A courtesy marker is accepted only at the edge of the remaining query.
    # This avoids rewriting phrases in the middle of a product request.
    leading = re.match(rf"^\s*{_AGRADECIMENTO_RE.pattern}\s*[,;:!?-]*\s*", remainder, re.IGNORECASE)
    trailing = re.search(
        rf"\s*[,;:-]*\s*{_AGRADECIMENTO_RE.pattern}[,;:!?-]*\s*$",
        remainder,
        re.IGNORECASE,
    )
    if leading:
        stripped = remainder[leading.end():]
    elif trailing:
        stripped = remainder[:trailing.start()]
    else:
        return None

    stripped = str(stripped or "").strip(" \t\r\n,;:-")
    stripped = re.sub(r"^(?:e|ent[aã]o)\s+", "", stripped, flags=re.IGNORECASE)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    if greeting:
        stripped = f"{greeting} {stripped}".strip()
    if not stripped or not _tem_pista_de_peca_conhecida(stripped):
        return None
    if not _tem_pista_de_nova_consulta(stripped):
        return None
    return stripped


def _processar_evento_waha_impl_core_sem_escopo_catalogo(evento):
    payload = (evento or {}).get("payload") or {}
    mensagem = _extrair_texto_mensagem_waha(payload)
    consulta = _remover_agradecimento_de_consulta(mensagem)
    if not consulta:
        return _processar_evento_waha_impl_core_inner(evento)

    evento_consulta = dict(evento)
    payload_consulta = dict(payload)
    payload_consulta["body"] = consulta
    evento_consulta["payload"] = payload_consulta
    token_agradecimento = _RESPOSTA_AGRADECIMENTO_ATUAL.set(
        _AGRADECIMENTO_COM_CONSULTA
    )
    try:
        return _processar_evento_waha_impl_core_inner(evento_consulta)
    finally:
        _RESPOSTA_AGRADECIMENTO_ATUAL.reset(token_agradecimento)



def _processar_evento_waha_impl_core(evento):
    """Share identical GETs across this message's core and canonical fallback."""
    from modules.panel_db_catalog import catalog_request_scope
    from modules.atual_catalogo_painel import normalizacao_por_consulta
    with catalog_request_scope(), normalizacao_por_consulta():
        return _processar_evento_waha_impl_core_sem_escopo_catalogo(evento)


def _chat_id_para_digitacao(evento):
    """Identifica somente mensagens textuais individuais para o typing."""
    if not isinstance(evento, dict) or evento.get("event") != "message":
        return None

    payload = evento.get("payload") or {}

    if payload.get("fromMe") or atual_is_non_text_media(payload):
        return None

    chat_id = str(payload.get("from") or "").strip()
    if (
        not chat_id
        or chat_id == "status@broadcast"
        or chat_id.endswith(("@g.us", "@newsletter"))
        or not _extrair_texto_mensagem_waha(payload)
    ):
        return None

    return chat_id


def _processar_evento_waha_impl(evento):
    """Process the message without waiting on a remote typing indicator."""
    if _bot_console_capture() is not None:
        # The same customer core/compositor runs in the operator preview, but
        # no typing thread is started and session "atual" remains canonical.
        session = str((evento or {}).get("session") or "atual")
        token_session = _atual_set_session(session)
        from modules.fallback_sjc import question
        token_question=question.set(str((evento.get("payload") or {}).get("body") or ""))
        try:
            return _processar_evento_waha_impl_core(evento)
        finally:
            question.reset(token_question)
            _atual_reset_session(token_session)

    chat_id = _chat_id_para_digitacao(evento)

    if not chat_id:
        return _processar_evento_waha_impl_core(evento)

    session = str((evento or {}).get("session") or "atual")
    token_session = _atual_set_session(session)
    typing_state = {
        "lock": threading.Lock(),
        "started_at": time.monotonic(),
        "finished": False,
        "response_sent": False,
        "typing_started": False,
    }
    previous_state = getattr(_ATUAL_TYPING_STATE, "state", None)
    _ATUAL_TYPING_STATE.state = typing_state
    try:
        # Do not start/stop typing through WAHA in this request path. Those
        # endpoints have network timeouts and retries; they must not delay the
        # customer's actual reply.
        return _processar_evento_waha_impl_core(evento)
    finally:
        with typing_state["lock"]:
            typing_state["finished"] = True
        _atual_reset_session(token_session)

        if previous_state is None:
            try:
                del _ATUAL_TYPING_STATE.state
            except AttributeError:
                pass
        else:
            _ATUAL_TYPING_STATE.state = previous_state


# RESILIENCIA_WAHA_V1

def _erro_isolado_waha(
    chat_id,
    evento,
    erro,
):
    """
    Uma falha de um atendimento não derruba
    os demais clientes.

    A falha gera alerta operacional interno, sem expor detalhes técnicos
    nem enviar uma resposta secundária ao cliente.
    """
    mensagem = (
        resiliencia_extrair_texto(
            evento
        )
        or "[mensagem não extraída]"
    )

    # A technical failure must never convert a recognized greeting into
    # the commercial fallback or an internal-status message to the client.
    # The retry layer already handles safe lock/session-start failures.
    if atual_eh_saudacao_pura(mensagem):
        from modules.saudacao_p0 import tentou, em_pausa
        if not tentou.get() and not _atual_response_is_expired():
            em_pausa(evento)
        print(
            "[RESILIENCIA] saudacao sem fallback comercial",
            "erro tecnico registrado; consultar resultado da saudacao",
            flush=True,
        )
        return {
            "ok": False,
            "tipo": "erro_tecnico_saudacao",
            "resposta": "",
            "erro": (
                f"{type(erro).__name__}: "
                f"{erro}"
            ),
        }

    try:
        alerta_humano(
            chat_id=chat_id,
            mensagem=mensagem,
            motivo=(
                "erro interno isolado: "
                f"{type(erro).__name__}: "
                f"{erro}"
            ),
        )

    except Exception as erro_alerta:
        print(
            "[RESILIENCIA] "
            "falha ao registrar alerta:",
            erro_alerta,
            flush=True,
        )

    # Uma excecao pode acontecer depois de o fluxo comercial ja ter enviado
    # uma resposta. Nao envie um segundo texto/promocao ao cliente aqui;
    # a falha continua registrada e encaminhada para revisao interna acima.
    return {
        "ok": False,
        "tipo": "erro_isolado",
        "resposta": "",
        "erro": (
            f"{type(erro).__name__}: "
            f"{erro}"
        ),
    }


def processar_evento_waha(
    evento,
):
    from modules.saudacao_p0 import entrada, detectar
    payload = (evento or {}).get("payload") or {}
    from modules.saudacao_p0 import tentou
    from modules.fallback_sjc import question
    question_token=question.set(str(payload.get('body') or '').strip())
    token = entrada.set(detectar(str(payload.get("body") or "")))
    tentativa = tentou.set(False)
    try:
        outcome=processar_evento_resiliente(
            evento=evento,
            processador=(
                _processar_evento_waha_impl
            ),
            ao_erro=_erro_isolado_waha,
        )
        from modules import continuidade as ap
        from modules.ops_human_bridge import _external_send_block_reason
        ctx=ap.current.get()
        if (ctx and not tentou.get() and not _atual_response_is_expired()
                and not _atual_test_mode_enabled() and _bot_console_capture() is None
                and not _external_send_block_reason()
                and not payload.get('hasMedia') and not atual_eh_saudacao_pura(str(payload.get('body') or ''))
                and not (isinstance(outcome,dict) and (outcome.get('duplicada') or outcome.get('ignorado') or outcome.get('tipo') in ('mensagem_reagendada','mensagem_duplicada')))
                and ap.safe(ap.query,"SELECT 1 FROM ops.ap_contacts WHERE id=%s AND route='BOT' AND attempted IS NULL",(ctx[0],))):
            enviar_texto(ctx[2], "Vou Verificar")
        return outcome
    finally:
        question.reset(question_token)
        tentou.reset(tentativa)
        entrada.reset(token)


@router.post("/webhooks/waha")
def webhook_waha(evento: dict):
    payload_entrada = (evento or {}).get("payload") or {}
    if atual_is_non_text_media(payload_entrada):
        print("[WAHA] mídia ignorada na entrada, antes de identidade/catalogo", flush=True)
        return {"ok": True, "ignorado": True, "motivo": "midia_nao_textual"}
    # ATUAL_OPS_IDENTITY_CAPTURE_WEBHOOK_V1
    # Segunda camada de captura. A deduplicação do banco impede
    # que o mesmo evento seja contado duas vezes.
    # ATUAL_ATTENDANCE_INBOUND_WAHA_V1
    # MINI-PRD LOCAL: segunda captura inbound.
    try:
        from modules.ops_attendance import (
            record_inbound_event as _attendance_record_inbound
        )

        _attendance_record_inbound(
            evento
        )

    except Exception as _attendance_error:
        print(
            "[OPS ATTENDANCE] webhook não registrou:",
            repr(_attendance_error),
            flush=True,
        )

    try:
        from modules.ops_identity import (
            enqueue_identity_capture as _ops_enqueue_identity_capture
        )

        _ops_enqueue_identity_capture(evento)

    except Exception as _ops_identity_error:
        print(
            "[OPS IDENTITY] webhook não capturou:",
            repr(_ops_identity_error),
            flush=True,
        )
    # ATUAL_MULTISESSION_WAHA_V1
    session = (
        (evento or {}).get("session")
        or "atual"
    )

    token_session = _atual_set_session(
        session
    )

    try:
        print(
            "[MULTI-WAHA] recebendo "
            f"session={session}",
            flush=True,
        )

        try:
            resultado = processar_evento_waha(
                evento
            )
            return resultado

        except Exception as erro:
            print(
                f"[WAHA] erro: {erro}",
                flush=True,
            )

            return {
                "ok": False,
                "erro": str(erro),
            }

    finally:
        _atual_reset_session(
            token_session
        )
