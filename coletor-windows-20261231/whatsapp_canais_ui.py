"""Tela Canais WhatsApp (versao iPhone) com dados reais do banco unico."""
import os, json, re
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from urllib.request import Request as UrlRequest, urlopen
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

router = APIRouter()

WHATSAPP_SERVICE_RATE_BRL = Decimal("0.035")  # tarifa Brasil por mensagem de serviço (out/2026+)
WHATSAPP_SERVICE_FREE_MONTH = 1000  # mensagens de serviço grátis por mês por número
PERIODOS = {7: "7 dias", 30: "30 dias", 90: "90 dias", 180: "6 meses", 365: "1 ano"}

SESSOES = [
    (1, "atual", "Atual Peças Eduarda"),
    (2, "atual-02", "Atual Peças Jessica"),
    (3, "atual-03", "Atual Peças Eduarda"),
    (4, "atual-04", "Agente de impressão"),
]


@contextmanager
def _db():
    dsn = os.environ.get("DATABASE_URL") or ""
    if not dsn:
        pw = ""
        pf = os.environ.get("DATABASE_PASSWORD_FILE", "")
        if pf:
            with open(pf, encoding="utf-8") as f:
                pw = f.read().strip()
        dsn = "host=%s port=%s dbname=%s user=%s password=%s" % (
            os.environ.get("DATABASE_HOST", "bd"), os.environ.get("DATABASE_PORT", "5432"),
            os.environ.get("DATABASE_NAME", "atual_pecas_bd"),
            os.environ.get("DATABASE_USER", "painel"), pw)
    conn = psycopg.connect(dsn, connect_timeout=5)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _format_phone(raw):
    digits = re.sub(r"[^0-9]", "", str(raw or "").split("@")[0])
    if digits.startswith("55") and len(digits) in (12, 13):
        ddd, rest = digits[2:4], digits[4:]
        if len(rest) == 9:
            return f"+55 ({ddd}) {rest[:5]}-{rest[5:]}"
        if len(rest) == 8:
            return f"+55 ({ddd}) {rest[:4]}-{rest[4:]}"
    return ("+" + digits) if digits else "—"


def _session_statuses():
    """Consulta o status real das sessoes no WAHA/GOWS (somente leitura)."""
    try:
        with open("/run/secrets/waha-photo-access.json", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        return {}
    result = {}
    hosts = [("waha", cfg.get("waha"), cfg.get("key")),
             ("gows", cfg.get("gows_url"), cfg.get("gows_key") or cfg.get("key"))]
    for _host, base, key in hosts:
        if not base:
            continue
        try:
            req = UrlRequest(base.rstrip("/") + "/api/sessions?all=true",
                             headers={"X-Api-Key": key, "Accept": "application/json"})
            with urlopen(req, timeout=3) as resp:
                data = json.load(resp)
            for session in data or []:
                name = session.get("name")
                if name in ("atual", "atual-02", "atual-03"):
                    me = session.get("me") or {}
                    result[name] = {
                        "status": session.get("status"),
                        "connected": session.get("status") == "WORKING",
                        "me": me.get("id") or me.get("jid"),
                    }
        except Exception:
            continue
    return result


def _custos_servico(mensais):
    """Calcula serviço, franquias mensais de 1.000 grátis e custo API oficial (R$ 0,035/msg)."""
    servicos = [max(0, int(n or 0)) for n in mensais]
    total = sum(servicos)
    gratuitas = sum(min(n, WHATSAPP_SERVICE_FREE_MONTH) for n in servicos)
    cobradas = sum(max(0, n - WHATSAPP_SERVICE_FREE_MONTH) for n in servicos)
    custo = (Decimal(cobradas) * WHATSAPP_SERVICE_RATE_BRL).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return total, gratuitas, cobradas, custo


@router.get("/api/whatsapp-canais/metrics")
def metricas(dias: int = 30):
    from .print_agent import receiver_connection, receiver_number

    dias = int(dias)
    if dias not in PERIODOS:
        raise HTTPException(status_code=422, detail="Período inválido")
    periodo_label = PERIODOS[dias]
    tz = ZoneInfo("America/Sao_Paulo")
    hoje = datetime.now(tz).date()
    inicio_mes = hoje.replace(day=1)
    sessoes_atend = [sessao for slot, sessao, _nome in SESSOES if slot < 4]
    with _db() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT a.session, a.phone_e164,
                       m.direction, m.message_kind, m.message_text, m.occurred_at
                FROM ops.attendance_messages m
                JOIN ops.attendances a ON a.id = m.attendance_id
                WHERE m.occurred_at >= (%s::date::timestamp AT TIME ZONE 'America/Sao_Paulo')
            """, (inicio_mes.isoformat(),))
            linhas = cur.fetchall()
            cur.execute("""SELECT a.session,
                  count(*)::int AS total_periodo,
                  count(DISTINCT m.attendance_id) FILTER (WHERE m.direction='IN')::int AS conversas_cliente_periodo
                FROM ops.attendance_messages m
                JOIN ops.attendances a ON a.id = m.attendance_id
                WHERE a.session = ANY(%s) AND m.occurred_at >= now() - (%s * interval '1 day')
                GROUP BY a.session""", (sessoes_atend, dias))
            totais_sessao = {row["session"]: row for row in cur.fetchall()}
            cur.execute("""WITH msgs AS (
                  SELECT a.session, m.attendance_id, m.direction, m.occurred_at,
                    to_char(date_trunc('month', m.occurred_at AT TIME ZONE 'America/Sao_Paulo'), 'YYYY-MM') AS mes,
                    max(m.occurred_at) FILTER (WHERE m.direction='IN') OVER (
                      PARTITION BY m.attendance_id ORDER BY m.occurred_at, m.id
                      ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS ultimo_cliente
                  FROM ops.attendance_messages m
                  JOIN ops.attendances a ON a.id = m.attendance_id
                  WHERE a.session = ANY(%s) AND m.occurred_at >= now() - ((%s + 1) * interval '1 day')
                )
                SELECT session, mes,
                  count(*) FILTER (WHERE occurred_at >= now() - (%s * interval '1 day') AND direction='OUT'
                    AND ultimo_cliente IS NOT NULL AND occurred_at <= ultimo_cliente + interval '24 hours')::int AS servico
                FROM msgs GROUP BY session, mes""", (sessoes_atend, dias, dias))
            servico_mensal = {}
            for row in cur.fetchall():
                servico_mensal.setdefault(row["session"], []).append(int(row["servico"] or 0))
            cur.execute("""SELECT to_char(date_trunc('month', coalesce(sent_at,created_at) AT TIME ZONE 'America/Sao_Paulo'), 'YYYY-MM') AS mes,
                  count(*)::int AS n
                FROM wa4_assistant_outbox
                WHERE status='sent' AND coalesce(sent_at,created_at) >= now() - (%s * interval '1 day')
                GROUP BY mes""", (dias,))
            outbox_mensal = [int(row["n"] or 0) for row in cur.fetchall()]
            cur.execute("""WITH inicio AS (
                  SELECT (date_trunc('day', now() AT TIME ZONE 'America/Sao_Paulo')
                          AT TIME ZONE 'America/Sao_Paulo') AS hoje
                )
                SELECT count(*)::int AS total,
                count(*) FILTER (WHERE message_id IS NOT NULL)::int AS received,
                count(*) FILTER (WHERE message_id IS NOT NULL AND order_id IS NULL)::int AS unlinked,
                count(*) FILTER (WHERE order_id IS NOT NULL)::int AS registered,
                count(*) FILTER (WHERE issued_at IS NOT NULL)::int AS prepared,
                count(*) FILTER (WHERE message_id IS NOT NULL AND coalesce(message_occurred_at,created_at) >= (SELECT hoje FROM inicio))::int AS hoje_recebidas,
                count(*) FILTER (WHERE message_id IS NOT NULL AND order_id IS NULL AND coalesce(message_occurred_at,created_at) >= (SELECT hoje FROM inicio))::int AS hoje_unlinked,
                count(*) FILTER (WHERE message_id IS NOT NULL AND order_id IS NOT NULL AND coalesce(message_occurred_at,created_at) >= (SELECT hoje FROM inicio))::int AS hoje_registered,
                count(*) FILTER (WHERE issued_at IS NOT NULL AND coalesce(message_occurred_at,created_at) >= (SELECT hoje FROM inicio))::int AS hoje_prepared,
                count(*) FILTER (WHERE message_id IS NOT NULL AND coalesce(message_occurred_at,created_at) >= now() - (%s * interval '1 day'))::int AS total_periodo
                FROM print_agent_queue""", (dias,))
            print_queue = cur.fetchone()
            receiver = receiver_number(cur)

    receiver_connected, receiver_status = receiver_connection(receiver)
    session_status = _session_statuses()
    status_labels = {"WORKING": "Conectado", "SCAN_QR_CODE": "Aguardando QR",
                     "STARTING": "Iniciando", "FAILED": "Falha na sessão", "STOPPED": "Desconectado"}
    canais = []
    for slot, sessao, nome in SESSOES:
        linhas_canal = [r for r in linhas if r["session"] == sessao]
        hoje_linhas = [r for r in linhas_canal if r["occurred_at"].astimezone(tz).date() == hoje]
        recebidas_hoje = sum(1 for r in hoje_linhas if r["direction"] == "IN")
        mensagens_hoje = sum(1 for r in hoje_linhas if r["message_kind"] == "BOT_RESPONSE")
        total_hoje = len(hoje_linhas)
        ultima = max((r["occurred_at"] for r in linhas_canal), default=None)
        heuristico = bool(ultima and (datetime.now(tz) - ultima.astimezone(tz)) < timedelta(hours=6))
        info = session_status.get(sessao)
        amostras = []
        for r in sorted(linhas_canal, key=lambda x: x["occurred_at"], reverse=True)[:5]:
            amostras.append({
                "tipo": "Recebida" if r["direction"] == "IN" else (
                    "Fallback" if r["message_kind"] == "FALLBACK_HUMAN" else "Resposta"),
                "texto": (r["message_text"] or "")[:160],
                "quando": r["occurred_at"].astimezone(tz).strftime("%d/%m %H:%M"),
            })
        if slot == 4:
            conectado, status = receiver_connected, receiver_status
            numero = _format_phone(receiver)
            servico_mens = outbox_mensal
            servico_canal, gratuitas, cobradas, custo = _custos_servico(servico_mens)
            conversas_canal = 0
            total_canal = int(print_queue["total_periodo"] or 0)
            rec_hoje = int(print_queue["hoje_recebidas"] or 0)
            msg_hoje = rec_hoje
            tot_hoje = rec_hoje
        elif info:
            conectado = bool(info.get("connected"))
            status = status_labels.get(info.get("status"), info.get("status") or "Desconectado")
        else:
            conectado = heuristico
            status = "Conectado" if conectado else "Aguardando conexão"
        if slot != 4:
            numero = _format_phone((info or {}).get("me")) if info else "—"
            servico_mens = servico_mensal.get(sessao, [])
            servico_canal, gratuitas, cobradas, custo = _custos_servico(servico_mens)
            tudo = totais_sessao.get(sessao) or {}
            total_canal = int(tudo.get("total_periodo") or 0)
            conversas_canal = int(tudo.get("conversas_cliente_periodo") or 0)
            rec_hoje = recebidas_hoje
            msg_hoje = mensagens_hoje
            tot_hoje = total_hoje
        canais.append({
            "slot": slot, "session": sessao, "nome": nome,
            "conectado": conectado,
            "status": status,
            "recebidas": rec_hoje,
            "respostas": msg_hoje,
            "fallbacks": 0,
            "total": total_canal,
            "total_periodo": total_canal,
            "total_hoje": tot_hoje,
            "numero": numero,
            "servico_periodo": servico_canal,
            "conversas_cliente_periodo": conversas_canal,
            "gratuitas_periodo": gratuitas,
            "mensagens_cobradas_periodo": cobradas,
            "franquia_gratuita": WHATSAPP_SERVICE_FREE_MONTH,
            "tarifa_servico": float(WHATSAPP_SERVICE_RATE_BRL),
            "custo_estimado": float(custo),
            "hoje_recebidas": rec_hoje,
            "hoje_respostas": msg_hoje,
            "mensagens_hoje": msg_hoje,
            "print_unlinked": print_queue["unlinked"] if slot == 4 else 0,
            "print_registered": print_queue["registered"] if slot == 4 else 0,
            "print_prepared": print_queue["prepared"] if slot == 4 else 0,
            "print_hoje_recebidas": print_queue["hoje_recebidas"] if slot == 4 else 0,
            "print_hoje_unlinked": print_queue["hoje_unlinked"] if slot == 4 else 0,
            "print_hoje_registered": print_queue["hoje_registered"] if slot == 4 else 0,
            "print_hoje_prepared": print_queue["hoje_prepared"] if slot == 4 else 0,
            "amostras": amostras,
        })

    return {
        "hoje": hoje.isoformat(), "mes": inicio_mes.isoformat(),
        "periodo_dias": dias, "periodo_label": periodo_label,
        "atualizado": datetime.now(tz).strftime("%d/%m/%Y %H:%M:%S"),
        "canais": canais,
        "totais": {
            "recebidas": sum(c["recebidas"] for c in canais),
            "respostas": sum(c["respostas"] for c in canais),
            "fallbacks": sum(c["fallbacks"] for c in canais),
            "total": sum(c["total"] for c in canais),
            "total_periodo": sum(c["total_periodo"] for c in canais),
            "servico_periodo": sum(c["servico_periodo"] for c in canais),
            "gratuitas_periodo": sum(c["gratuitas_periodo"] for c in canais),
            "mensagens_cobradas_periodo": sum(c["mensagens_cobradas_periodo"] for c in canais),
            "custo_estimado": round(sum(float(c["custo_estimado"]) for c in canais), 2),
        },
    }

HTML = r"""<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Canais WhatsApp · Atual Peças</title>
<style>
:root{--accent:#713853;--ink:#202326;--muted:#515a60;--line:#b7bdc1;--surface:#f4f5f5;--gutter:clamp(8px,1.5vw,18px)}
body[data-theme="lime"]{--accent:#415d28}body[data-theme="violet"]{--accent:#604181}body[data-theme="neutral"]{--accent:#444444}body[data-theme="basic"]{--accent:#31556c}
*{box-sizing:border-box}
body{margin:0;background:#d7d9da;color:var(--ink);font:14px/1.35 system-ui,"Segoe UI",sans-serif}
header,.atualizado,.wrap,section.fallback{margin-inline:var(--gutter)}
header{padding:10px 0 0}header h1{margin:0;font-size:16px}body.embedded header{display:none}
.atualizado{color:var(--muted);font-size:12px;margin-block:8px}
.wrap{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,238px),1fr));gap:16px;padding:4px 0 16px;align-items:stretch}
.phone{display:flex;width:100%;max-width:246px;justify-self:center;position:relative;min-width:0;padding:4px;border:1px solid #242527;border-radius:27px;background:linear-gradient(104deg,#292a2c 0%,#93969a 2%,#3c4043 9%,#d7dadb 28%,#75787c 40%,#242629 68%,#b7babc 92%,#47494b 100%);box-shadow:inset 0 1px 1px #ffffffdb,inset 0 -2px 1px #202224,0 3px 4px #25272954}
.phone::before,.phone::after{content:"";position:absolute;width:2px;border-radius:1px;background:linear-gradient(90deg,#353739,#b8babc,#3a3c3d);pointer-events:none}
.phone::before{left:-3px;top:54px;height:19px;box-shadow:0 24px #545759}.phone::after{right:-3px;top:84px;height:30px}
.display{width:100%;border:4px solid #191b1c;border-radius:22px;background:linear-gradient(139deg,#fff 0,#eceff0 53%,#f7f8f8 100%);box-shadow:inset 0 0 0 1px #a6a9ac;min-width:0;padding:7px 10px 12px;display:flex;flex-direction:column;gap:5px;overflow-wrap:anywhere}
.notch{align-self:center;margin-bottom:3px;width:49px;height:9px;border:1px solid #191a1c;border-radius:8px;background:radial-gradient(circle at 86% 48%,#7686a0 0 1px,#242e3b 1.5px 2px,transparent 2.5px),linear-gradient(180deg,#0c0d0e,#383b3c);box-shadow:0 1px 0 #fff}
.tag{color:var(--accent);font-size:10px;font-weight:750;text-transform:uppercase;letter-spacing:.06em}
.nome{font-size:15px;font-weight:700;line-height:1.18}.telefone,.bubble small,.logtable td small{font-size:11px;color:var(--muted)}
.telefone:empty{display:none}.pill{display:inline-flex;gap:6px;align-items:center;font-size:11px;color:#175a36;font-weight:650}
.pill i{width:8px;height:8px;border-radius:50%;background:currentColor}.pill.off{color:#765611}
.avatar{width:48px;height:48px;align-self:center;border:1px solid #707477;background:linear-gradient(125deg,#484d51,#25292c);color:white;border-radius:50%;display:grid;place-items:center;box-shadow:0 1px 2px #0004;overflow:hidden}
.avatar img,.avatar .fallback{width:100%;height:100%;object-fit:cover}.avatar .fallback{display:grid;place-items:center}.avatar svg{stroke:#f3f3f3}.avatar [hidden]{display:none}
.bubble{padding:5px 8px;border-radius:7px;border:1px solid #c2c7c9;background:#fff;font-size:12px;display:grid;grid-template-columns:1fr auto;align-items:baseline;gap:1px 3px}
.bubble small{grid-column:1/-1}.bubble .n,.total strong{font-variant-numeric:tabular-nums;font-size:16px;font-weight:700}.bubble.resp{background:#e7eaec}
.total{margin-top:auto;display:flex;align-items:baseline;justify-content:space-between;gap:5px;border-top:1px solid var(--line);padding-top:4px}.total small{font-size:10px;min-width:0}.total strong,.bubble .n{white-space:nowrap;overflow-wrap:normal;flex-shrink:0}
.acoes{display:flex;flex-wrap:wrap;gap:4px}.acoes button,.limpar{border:1px solid #979ca0;border-radius:4px;background:linear-gradient(#fff,#d4d7d9);color:var(--ink);padding:5px 7px;font-weight:650;cursor:pointer}.acoes button{flex:1;font-size:11px}.acoes .des,.limpar{color:#812d2b}button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.receiver-actions{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:5px}
.receiver-actions button{min-height:32px}
.receiver-actions [data-receiver-settings]{grid-column:1/-1}
.receiver-pairing{margin:0;text-align:center;font-size:11px;color:var(--muted)}
.receiver-pairing:empty{display:none}
.receiver-pairing img{display:block;width:min(168px,100%);height:auto;aspect-ratio:1;margin:6px auto 0;padding:5px;background:#fff}
.display:has(.receiver-pairing img) .avatar{display:none}
section.fallback{margin-block:4px 12px;padding:10px;border:1px solid var(--line);border-radius:7px;background:var(--surface)}
/* Dimensões nominais de referência; o tamanho físico depende da escala do monitor. */
.phone{max-width:72mm;min-height:146mm;padding:5px;border-radius:36px;background:linear-gradient(112deg,#141719 1%,#c0c3c5 3%,#353a3c 8%,#8d9295 48%,#242729 85%,#c5c8ca 96%,#303436 99%);box-shadow:inset 0 0 0 1px #b1b4b6,inset 0 0 0 3px #17191a,0 5px 9px #1b20264a}
.display{border:4px solid #151617;border-radius:31px;padding:10px 13px 14px;gap:9px;box-shadow:inset 0 0 0 1px #909699}
.notch{width:59px;height:12px;margin-bottom:5px;background:radial-gradient(circle at 85% 50%,#667b92 0 1px,#172536 2px 3px,transparent 4px),linear-gradient(#060809,#26292b)}
.avatar{width:min(112px,100%);height:auto;aspect-ratio:1;margin:10px auto 16px}
.avatar svg{width:68px;height:68px;max-width:80%;max-height:80%}
.bubble{padding:8px;position:relative;max-width:88%;align-self:flex-start;border-radius:9px 9px 9px 2px}
.bubble.resp{align-self:flex-end;background:#dfeee1;border-radius:9px 9px 2px 9px}
.bubble:not(.resp)::before,.bubble.resp::after{content:"";position:absolute;bottom:-1px;width:8px;height:8px}
.bubble:not(.resp)::before{left:-5px;background:#fff;clip-path:polygon(100% 0,100% 100%,0 100%)}
.bubble.resp::after{right:-5px;background:#dfeee1;clip-path:polygon(0 0,100% 100%,0 100%)}
section.fallback{margin-block:0 12px}
section.fallback h2{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin:0 0 8px;font-size:14px}
section.fallback .fallback-tools{display:flex;flex-wrap:wrap;gap:6px}
section.fallback .fallback-tools button{min-height:32px;padding:6px 10px;border:1px solid #294b62;border-radius:4px;background:linear-gradient(#47728c,#31556c);color:#fff;font-weight:700;box-shadow:inset 0 1px #ffffff80,0 2px 3px #0003;cursor:pointer}
section.fallback .fallback-tools button:hover{filter:brightness(1.06);transform:translateY(-1px)}
section.fallback>label{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:6px 0}
section.fallback input{border:1px solid #92969a;border-radius:4px;padding:5px 8px;box-shadow:inset 0 2px 3px #0002}
.log{max-height:min(42vh,22rem);overflow:auto;border:1px solid var(--line);border-radius:4px}
.logtable{width:100%;border-collapse:collapse;font-size:12px;overflow-wrap:anywhere}
.logtable th,.logtable td{padding:6px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line)}
.logtable th{background:#e5e7e8;position:sticky;top:0;z-index:1}
.logtable td:last-child,.logtable th:last-child{white-space:nowrap}
.logtable tbody tr:nth-child(even){background:#e9ebec}
.channel-tabs{display:flex;gap:4px;margin:8px var(--gutter) 10px;border-bottom:3px solid #315a72}
.channel-tabs button{flex:1;min-height:36px;border:1px solid #aeb4b8;border-bottom:0;border-radius:5px 5px 0 0;background:linear-gradient(#f8f8f8,#d7d9da);color:var(--ink);font-weight:700;box-shadow:inset 0 1px #fff,0 2px 3px #0002;cursor:pointer}
.channel-tabs button[aria-pressed="true"]{background:linear-gradient(#3f6d88,#315a72);color:#fff;border-color:#25495e}
.channel-panel[hidden]{display:none}
.print-agent{width:min(72rem,calc(100% - 20px));max-height:calc(100dvh - 24px);overflow:auto;border:1px solid #888;border-radius:7px;background:linear-gradient(#e3e5e6,#c9ccce);padding:12px;color:var(--ink);box-shadow:inset 0 1px #fff,0 6px 18px #0005}
.print-agent::backdrop{background:#171819a0}
.print-agent header{display:flex!important;justify-content:space-between;align-items:center;gap:8px;padding:0;margin:0}

/* ==== 4 aparelhos iPhone integrados à página (modo embutido) ==== */
body.embedded{background:transparent!important}
body.embedded .channel-panel[data-channel-panel="channels"]{container-type:inline-size;background:transparent!important;width:100%;max-width:860px;margin-inline:auto}
body.embedded .wrap{
  grid-template-columns:repeat(4,minmax(0,1fr));
  gap:1.5cqw;
  padding:calc(.5cqw + 4em) 1cqw .7cqw;
  align-items:start;
}
body.embedded .phone{
  width:100%;max-width:none;min-height:0;aspect-ratio:9 / 18.5;
  padding:.35cqw;border-radius:14.5% / 7.2%;
  background:linear-gradient(105deg,#3b3f42 0%,#e2e5e7 5%,#8b9094 14%,#f7f9fa 32%,#9aa0a4 55%,#33373a 78%,#d8dbdd 94%,#4a4e51 100%);
  box-shadow:inset 0 0 0 .1cqw #ffffffcc,inset 0 0 0 .26cqw #101214,inset 0 0 0 .4cqw #3c4043,.55cqw .8cqw 1.25cqw #14181c55;
  display:flex;position:relative;justify-self:stretch;
}
body.embedded .phone::before,body.embedded .phone::after{display:none!important}
body.embedded .phone > .ip-btn{display:block;position:absolute;width:.38cqw;border-radius:.26cqw;border:.05cqw solid #1b1e20;
  background:linear-gradient(90deg,#2a2d30 0%,#8d9296 26%,#eef1f3 48%,#9da2a6 70%,#303437 100%);
  box-shadow:inset .04cqw 0 .08cqw #ffffff99,inset -.04cqw 0 .08cqw #00000055,.1cqw .14cqw .22cqw #00000055;
  pointer-events:none;z-index:2}
body.embedded .phone > .ip-btn.ip-action{left:-.46cqw;top:7.2%;height:1.9cqw}
body.embedded .phone > .ip-btn.ip-vol-up{left:-.46cqw;top:11.2%;height:4.1cqw}
body.embedded .phone > .ip-btn.ip-vol-down{left:-.46cqw;top:17.6%;height:4.1cqw}
body.embedded .phone > .ip-btn.ip-power{right:-.46cqw;top:14%;height:7.2cqw}
body.embedded .phone > .ip-btn.ip-camera{right:-.38cqw;top:39%;height:4.4cqw;width:.32cqw;
  background:linear-gradient(90deg,#232628,#a7acb0 35%,#e3e6e8 52%,#8b9094 72%,#2a2d30 100%)}
@media(max-width:520px){body.embedded .phone > .ip-btn.ip-camera{display:none}}
body.embedded .display{
  width:100%;border:.42cqw solid #08090a;border-radius:12% / 6%;
  padding:1cqw 1.2cqw 1.1cqw;gap:.45cqw;flex:1;min-width:0;min-height:0;overflow:hidden;
  box-shadow:inset 0 0 0 .1cqw #2a2c2e,inset 0 .2cqw .8cqw #00000022;
}
body.embedded .notch{
  width:5.8cqw;height:1.22cqw;margin:.1cqw auto .4cqw;border:.18cqw solid #050607;border-radius:5cqw;
  background:radial-gradient(circle at 86% 50%,#7188a2 0 .26cqw,#1a2838 .42cqw .72cqw,transparent 1.0cqw),linear-gradient(#050607,#202325);
  box-shadow:inset 0 .1cqw .15cqw #ffffff33,0 .16cqw 0 #ffffff55;
}
body.embedded .tag{font-size:1.05cqw;letter-spacing:.04em;line-height:1.15;display:flex;justify-content:space-between;align-items:baseline;gap:.35cqw}
body.embedded .nome{font-size:1.4cqw;line-height:1.15;font-weight:700}
body.embedded .telefone{font-size:1cqw}
body.embedded .pill{font-size:1.05cqw;gap:.45cqw;line-height:1.2}
body.embedded .pill i{width:.75cqw;height:.75cqw}
body.embedded .avatar{width:12.8cqw;height:12.8cqw;margin:.8cqw auto 1cqw;border:.2cqw solid #707477;box-shadow:0 .35cqw .8cqw #0000002e}
body.embedded .avatar svg,.body.embedded .avatar .fallback{width:7.8cqw;height:7.8cqw;max-width:80%;max-height:80%}
body.embedded .tag .numero{text-transform:none;letter-spacing:0;font-weight:600;font-size:.92cqw;color:#3d464c;white-space:nowrap}
body.embedded .cost{display:flex;align-items:baseline;justify-content:space-between;gap:.4cqw;border-top:1px solid var(--line);padding-top:.45cqw}
body.embedded .cost small{font-size:.6cqw;line-height:1.1}
body.embedded .cost strong{font-size:1.02cqw;white-space:nowrap;font-variant-numeric:tabular-nums}
body.embedded .bubble{padding:.75cqw .95cqw;font-size:1.02cqw;line-height:1.2;border-radius:1.15cqw;gap:.15cqw .5cqw;max-width:94%;border:1px solid #c9d6e0;background:linear-gradient(180deg,#ffffff,#f2f7fb);box-shadow:0 .22cqw .55cqw #12304b14}
body.embedded .bubble b{font-size:1.06cqw;color:#23435a;letter-spacing:.02em}
body.embedded .bubble small{font-size:.78cqw;line-height:1.1;color:#5d6b75;font-weight:700;text-transform:uppercase;letter-spacing:.05em}
body.embedded .bubble .n{font-size:1.68cqw}
body.embedded .total strong{font-size:1.4cqw;white-space:nowrap}
body.embedded .bubble .n{color:#0b5c8f}
body.embedded .bubble.resp{background:linear-gradient(180deg,#eaf7ec,#d6eed9);border-color:#a9d6ae;box-shadow:0 .22cqw .55cqw #1b5e2014}
body.embedded .bubble.resp b,body.embedded .bubble.resp .n{color:#1b5e20}
body.embedded .bubble::before,body.embedded .bubble::after{display:none!important}
body.embedded .total{padding-top:.4cqw;gap:.3cqw}
body.embedded .total small{font-size:.64cqw;line-height:1.15;white-space:nowrap}
body.embedded .acoes{gap:.35cqw}
body.embedded .acoes button{font-size:.9cqw;font-weight:700;padding:.55cqw .6cqw;min-height:2.55cqw;line-height:1.15;border-radius:.6cqw;border:1px solid #b8c4cc;background:linear-gradient(#fff,#eef2f4);color:#243b4c;box-shadow:0 .12cqw .25cqw #00000012;white-space:nowrap}
body.embedded .acoes button.des{color:#a52826;border-color:#e2bab9;background:linear-gradient(#fff,#fdf3f3)}
body.embedded .receiver-actions{gap:.35cqw;grid-template-columns:repeat(2,minmax(0,1fr))}
body.embedded .receiver-actions button{min-height:2.5cqw;font-size:.8cqw;padding:.35cqw .25cqw;line-height:1.1}
body.embedded .receiver-pairing{font-size:.9cqw}
body.embedded .receiver-pairing img{max-width:9cqw;margin:.5cqw auto 0;padding:.3cqw}
.period-bar{display:flex;align-items:center;gap:.5rem;flex-wrap:wrap;margin:.1rem .45rem .25rem}
.period-bar label{font-size:.68rem;font-weight:700;color:#4b555c}
.period-bar select{font-family:inherit;font-size:.68rem;font-weight:700;color:#0b5c8f;background:#fff;border:1px solid #b8cfe0;border-radius:14px;padding:.12rem .55rem;min-height:1.6rem;cursor:pointer}
body.embedded .atualizado{margin:1.5rem .35rem .25rem;font-size:.77rem;line-height:1.25;color:#3f4a52;display:flex;flex-direction:column;align-items:center;text-align:center;gap:2.4em}
body.embedded .atualizado .resumo{font-weight:700;color:#23435a;margin-bottom:2.4em}
body.embedded .atualizado .resumo b{color:#0b5c8f;font-variant-numeric:tabular-nums}
body.embedded .atualizado .resumo .custo{color:#1b5e20;font-variant-numeric:tabular-nums}
body.embedded .atualizado .explica{font-size:.75rem;font-weight:400;color:#5b666e;margin-bottom:2.4em}
body.embedded .channel-tabs{display:none}
body.embedded .channel-tabs button{min-height:1.7rem;font-size:.68rem;padding:.15rem .9rem;border:1px solid #b8cfe0;border-radius:16px;background:#fff;color:#0b5c8f;box-shadow:none}
body.embedded .channel-tabs button[aria-pressed="true"]{background:#0070b8;color:#fff;border-color:#0070b8}
body.embedded section.fallback{margin-block:0 .4rem;padding:.5rem}
body.embedded section.fallback h2{font-size:.78rem;margin-bottom:.3rem}
body.embedded .log{max-height:calc(100dvh - 250px)}
@media(max-width:520px){body.embedded .wrap{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-height:560px){
  body.embedded .wrap{padding-top:.5cqw}
  body.embedded .atualizado{gap:1em;font-size:.65rem;margin-top:.15rem}
  body.embedded .atualizado .resumo{margin-bottom:1em}
  body.embedded .atualizado .explica{font-size:.62rem;margin-bottom:1em}
}
.print-agent h2{font-size:17px;margin:0}.print-agent h3{font-size:14px;margin:10px 0 4px}
.print-agent button,.fallback button{cursor:pointer}
.print-agent .acoes{margin-block:6px}.print-agent textarea{display:block;width:100%;min-height:60px}
.print-agent [data-pair-qr] img{display:block;margin:6px auto;max-width:100%;height:auto}.print-agent label{display:flex;align-items:center;gap:6px;margin-block:5px}.print-agent .senders{display:block}
.print-agent article{margin-block:6px;padding:7px;background:#fff;border:1px solid var(--line);border-radius:5px}
.print-agent .acoes button{flex:0 1 auto}.print-agent .status{margin:4px 0}
.print-agent :is(.print-agent-printer,.print-agent-whatsapp,.print-agent-storage){margin-block:8px;padding:9px;border:1px solid #9ca2a6;border-radius:6px;background:linear-gradient(#f2f3f4,#dfe1e2);box-shadow:inset 0 1px #fff,0 2px 3px #0002}
.print-agent :is(input:not([type=checkbox]),select,textarea){min-height:34px;border:1px solid #8d9498;border-radius:4px;background:linear-gradient(#fff,#f7f8f8);box-shadow:inset 0 2px 3px #0002,0 1px #fff;padding:6px 8px;color:var(--ink);text-align:left}
.print-agent button{min-height:34px;border:1px solid #8d9498;border-radius:4px;background:linear-gradient(#fff,#cfd2d4);box-shadow:inset 0 1px #fff,0 2px 3px #0003;padding:6px 10px;color:var(--ink);font-weight:650}
.print-agent button:active{background:linear-gradient(#c9ccce,#f5f6f6);box-shadow:inset 0 2px 4px #0003}
.print-agent [data-settings]{display:grid;grid-template-columns:repeat(3,minmax(150px,1fr));gap:6px 10px}
.print-agent [data-settings] label{display:flex;flex-direction:column;align-items:stretch;min-width:0}
.print-agent [data-settings] label:has(input[type=checkbox]){flex-direction:row;align-items:center}
.print-agent [data-settings] .senders{grid-column:span 2}
.print-agent [data-settings] button[type=submit]{grid-column:1/-1;justify-self:end}
.print-agent [data-device-label]{width:min(100%,24rem)}
.print-agent [data-settings][hidden],.print-agent [data-session-controls][hidden]{display:none}
@media(max-width:720px){.print-agent{width:calc(100% - 12px);padding:8px}.print-agent [data-settings]{grid-template-columns:repeat(2,minmax(0,1fr))}.print-agent [data-settings] .senders{grid-column:1/-1}}
@media(max-width:460px){.print-agent [data-settings]{grid-template-columns:minmax(0,1fr)}.print-agent [data-settings] .senders,.print-agent [data-settings] button[type=submit]{grid-column:1}.print-agent .acoes button{flex:1 1 100%}}
</style><link rel="stylesheet" href="static/panel-notice.css?rev=1"><script src="static/panel-notice.js?rev=1"></script></head><body><div id="toast" class="toast" hidden><span role="status" aria-live="polite"></span><button type="button">Fechar</button></div>
<header><h1>Configurações e informações do atendimento dos canais por WhatsApp</h1></header>
<nav class="channel-tabs" aria-label="Funções do atendimento"><button type="button" data-channel-panel="channels" aria-pressed="true" onclick="switchChannelPanel('channels',this)">Canais</button><button type="button" data-channel-panel="fallbacks" aria-pressed="false" onclick="switchChannelPanel('fallbacks',this)">Fallback</button></nav>
<section class="channel-panel" data-channel-panel="channels"><div class="wrap" id="phones"></div>
<p class="atualizado" id="atualizado">Consultando contagens reais…</p></section>
<section class="channel-panel fallback" data-channel-panel="fallbacks" hidden><h2>Auditoria de fallbacks <span class="fallback-tools"><button type="button" onclick="abrirGestaoFallbacks()">Gerir respostas do bot</button><button class="limpar" onclick="limparFallbacks()">Limpar</button></span></h2>
<label>Buscar nos fallbacks recentes <input id="fallback-search" type="search" oninput="renderFallbacks()" placeholder="Gatilho, canal ou número"></label>
<div class="log"><table class="logtable"><thead><tr><th>Gatilho</th><th>Resposta / fallback</th><th>Canal</th><th>Data e hora</th></tr></thead><tbody id="log"></tbody></table></div></section>
<script>
document.body.dataset.theme=new URLSearchParams(location.search).get('theme')||'rose';
if(window.self!==window.top)document.body.classList.add('embedded');
const corpus=[
 {slot:1,classe:''},{slot:2,classe:'p2'},{slot:3,classe:'p3'},{slot:4,classe:'p4'}
];
function switchChannelPanel(name,button){
 document.querySelectorAll('[data-channel-panel]').forEach(panel=>panel.hidden=panel.dataset.channelPanel!==name);
 document.querySelectorAll('.channel-tabs button').forEach(tab=>tab.setAttribute('aria-pressed',String(button?tab===button:tab.dataset.channelPanel===name)));
}
function abrirGestaoFallbacks(){
 if(window.parent!==window&&typeof window.parent.openAutomaticService==='function')window.parent.openAutomaticService('bot');
 else showToast('Abra esta área pelo painel para gerir respostas e fallbacks.');
}
const receiverPairing=document.createElement('div');
receiverPairing.className='receiver-pairing';
receiverPairing.setAttribute('role','status');
let receiverTimer=null;
let receiverBusy=false;
let receiverPollingUntil=0;
function stopReceiverPolling(){
 clearTimeout(receiverTimer);
 receiverTimer=null;
}
function updateReceiverButtons(){
 document.querySelectorAll('[data-receiver-command]').forEach(button=>button.disabled=receiverBusy);
}
async function conectarReceptor(automatic=false){
 if(receiverBusy)return;
 stopReceiverPolling();
 if(!automatic)receiverPollingUntil=Date.now()+120000;
 if(Date.now()>=receiverPollingUntil){
   receiverPairing.textContent='O tempo de leitura terminou. Clique em Conectar para gerar outro QR.';
   return;
 }
 receiverBusy=true;
 updateReceiverButtons();
 if(!receiverPairing.querySelector('img'))receiverPairing.textContent='Preparando o QR Code…';
 try{
   const result=await printAgentApi('pair','POST',{retry_failed:!automatic});
   if(result.connected){
     receiverPairing.textContent='WhatsApp 4 conectado.';
     await carregar();
   }else if(result.failed){
     receiverPairing.textContent='A sessão falhou. Clique em Conectar para tentar gerar o QR novamente.';
   }else if(result.qr){
     const qr=document.createElement('img');
     qr.alt='QR Code do WhatsApp 4 para leitura no telefone receptor';
     qr.src='data:image/png;base64,'+result.qr;
     receiverPairing.replaceChildren(document.createTextNode('No telefone receptor, abra Aparelhos conectados e escaneie o QR Code.'),qr);
     receiverTimer=setTimeout(()=>conectarReceptor(true),20000);
   }else{
     receiverTimer=setTimeout(()=>conectarReceptor(true),4000);
   }
 }catch(error){receiverPairing.textContent=error.message;}
 finally{receiverBusy=false;updateReceiverButtons();}
}
async function desligarReceptor(){
 if(receiverBusy||!confirm('Desligar o WhatsApp 4? Para conectar novamente, será preciso ler outro QR Code.'))return;
 stopReceiverPolling();
 receiverBusy=true;
 updateReceiverButtons();
 receiverPairing.textContent='Desligando o WhatsApp 4…';
 try{
   await printAgentApi('disconnect','POST',{});
   receiverPairing.textContent='WhatsApp 4 desligado.';
   await carregar();
 }catch(error){receiverPairing.textContent=error.message;}
 finally{receiverBusy=false;updateReceiverButtons();}
}
let periodoAtual=30;
let periodoLabel='30 dias';
function mudarPeriodo(value){
 const n=Number(value);
 if([7,30,90,180,365].includes(n)){periodoAtual=n;carregar().catch(error=>showToast(error.message));}
}
async function carregar(){
 const r=await fetch('api/whatsapp-canais/metrics?dias='+periodoAtual,{cache:'no-store'});
 if(!r.ok)throw new Error('Não foi possível consultar os canais WhatsApp.');
 const d=await r.json();
 periodoAtual=Number(d.periodo_dias||periodoAtual);
 periodoLabel=String(d.periodo_label||periodoLabel);
 const tot=d.totais||{};
 document.getElementById('atualizado').innerHTML=
  '<span class="resumo">'+esc(periodoLabel)+' · Total dos 4 canais: <b>'+fmt(tot.total_periodo||0)+' mensagens</b> · Valor estimado para usar a API Oficial do WhatsApp: <span class="custo">'+brl(tot.custo_estimado||0)+'</span></span>'+
  '<span class="explica">Cálculo: mensagens de serviço (respostas em até 24h após o cliente escrever), 1.000 grátis/mês por número, R$ 0,035 por mensagem excedente; mensagens recebidas do cliente são gratuitas. Atualizado em '+esc(d.atualizado||'')+'.</span>';
 document.getElementById('phones').innerHTML=d.canais.map((c,i)=>{
  const cls=corpus[i]?.classe||'';
  const baloes=c.slot===4
   ? '<div class="bubble recv"><b>Pedidos recebidos</b><span class="n">'+fmt(c.print_hoje_recebidas)+'</span><small>'+fmt(c.print_hoje_unlinked)+' sem vínculo · '+fmt(c.print_hoje_registered)+' vinculados · '+fmt(c.print_hoje_prepared)+' cupons preparados hoje</small></div>'
   : '<div class="bubble recv"><b>Recebidas</b><span class="n">'+fmt(c.hoje_recebidas)+'</span><small>hoje</small></div>'+
     '<div class="bubble resp"><b>Mensagens</b><span class="n">'+fmt(c.hoje_respostas)+'</span><small>hoje</small></div>';
  return '<article class="phone"><span class="ip-btn ip-action" aria-hidden="true"></span><span class="ip-btn ip-vol-up" aria-hidden="true"></span><span class="ip-btn ip-vol-down" aria-hidden="true"></span><span class="ip-btn ip-power" aria-hidden="true"></span><span class="ip-btn ip-camera" aria-hidden="true"></span><div class="display"><div class="notch" aria-hidden="true"></div>'+
   '<div class="tag"><span>'+(c.slot===4?'Coletor':'WhatsApp '+c.slot)+'</span><span class="numero">'+esc(c.numero||'—')+'</span></div><div class="nome">'+esc(c.nome)+'</div>'+
   (c.conectado?'':'<span class="pill off"><i></i>'+esc(c.status)+'</span>')+
   '<div class="avatar '+cls+'">'+(c.slot===4?'<span class="fallback"><svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="#6b2e8c" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 6 2 18 2 18 9"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8"/></svg></span>':'<img src="api/whatsapp-canais/foto?session='+encodeURIComponent(c.session)+'" alt="Foto do WhatsApp" onerror="this.hidden=true;this.nextElementSibling.hidden=false"><span class="fallback" hidden>👑</span>')+'</div>'+
   (c.slot===4?'<div data-receiver-pairing-host></div>':'')+baloes+
   '<div class="total" title="Total de mensagens dos '+periodoLabel+'"><small>TOTAL DE MENSAGENS · '+periodoLabel.toUpperCase()+'</small><strong>'+fmt(c.total_periodo)+'</strong></div>'+
   '<div class="cost" title="Custos API Oficial estimados ('+periodoLabel+'): '+fmt(c.servico_periodo)+' mensagens de serviço em conversas iniciadas pelo cliente (janela de 24h); '+fmt(c.gratuitas_periodo)+' cobertas pelas franquias mensais de 1.000 grátis; '+fmt(c.mensagens_cobradas_periodo)+' cobradas × R$ 0,035. Mensagens recebidas do cliente são gratuitas. Tarifas oficiais podem variar."><small>CUSTOS API OFICIAL</small><strong>'+brl(c.custo_estimado)+'</strong></div>'+
   (c.slot<4?'<div class="acoes"><button class="des" onclick="acaoSessao(\''+esc(c.session)+'\',\'desligar\')">Desligar</button>'+
     '<button onclick="acaoSessao(\''+esc(c.session)+'\',\'conectar\')">Conectar</button></div>':
     '<div class="acoes receiver-actions">'+
     '<button type="button" class="des" data-receiver-command onclick="desligarReceptor()">Desligar</button>'+
     '<button type="button" data-receiver-command onclick="conectarReceptor()">Conectar QR</button>'+
     '<button type="button" data-receiver-settings onclick="openPrintAgent({initialPane:\'whatsapp\'})">Configurações</button></div>')+'</div></article>';
 }).join('');
 document.querySelector('[data-receiver-pairing-host]')?.append(receiverPairing);
 updateReceiverButtons();
 carregarFallbacks();
}
let fallbackItems=[];
async function carregarFallbacks(){
 const r=await fetch('api/whatsapp-canais/fallbacks',{cache:'no-store'});
 const d=await r.json();
 fallbackItems=d.items||[];
 renderFallbacks();
}
function renderFallbacks(){
 const term=document.getElementById('fallback-search').value.trim().toLocaleLowerCase('pt-BR');
 const rows=fallbackItems.filter(x=>[x.gatilho,x.mensagem,x.session,x.telefone].some(value=>String(value||'').toLocaleLowerCase('pt-BR').includes(term)));
 document.getElementById('log').innerHTML=rows.length
  ? rows.map(x=>'<tr><td>'+esc(x.gatilho||'—')+'</td><td>'+esc(x.mensagem||'—')+'</td><td>'+esc(x.session||'—')+'<br><small>'+esc(x.telefone||'')+'</small></td><td>'+esc(x.quando||'')+'</td></tr>').join('')
  : '<tr><td colspan="4">Nenhum fallback registrado.</td></tr>';
}
async function alterarCanal(path, method, data){
 const cookie=document.cookie.split(';').map(item=>item.trim())
   .find(item=>item.startsWith('atual_panel_csrf='));
 if(!cookie)throw new Error('Reabra o painel para renovar a sessão.');
 const headers={'X-CSRF-Token':decodeURIComponent(cookie.slice(cookie.indexOf('=')+1))};
 const options={method,headers,credentials:'same-origin'};
 if(data){
   headers['Content-Type']='application/json';
   options.body=JSON.stringify(data);
 }
 const response=await fetch('api/whatsapp-canais/'+path,options);
 if(!response.ok){
   const payload=await response.json().catch(()=>({}));
   throw new Error(payload.detail||'Falha ao executar a ação.');
 }
}
async function limparFallbacks(){
 if(!confirm('Limpar toda a auditoria de fallbacks?'))return;
 try{
   await alterarCanal('fallbacks','DELETE');
   showToast('Auditoria limpa.');
   await carregarFallbacks();
 }catch(error){showToast(error.message);}
}
async function acaoSessao(session,acao){
 if(!confirm((acao==='desligar'?'Desligar':'Conectar')+' a sessão '+session+'?'))return;
 try{
   await alterarCanal('sessao/acao','POST',{session,acao});
   showToast(acao==='desligar'?'Comando de desconexão aceito.':'Comando de conexão aceito.');
   await carregar();
 }catch(error){showToast(error.message);}
}
const fmt=n=>Number(n||0).toLocaleString('pt-BR');
const brl=n=>Number(n||0).toLocaleString('pt-BR',{style:'currency',currency:'BRL'});
const esc=s=>String(s??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
function atualizarCanais(){carregar().catch(error=>showToast(error.message));}
atualizarCanais(); setInterval(atualizarCanais,30000);
window.addEventListener('print-agent-connection-change',atualizarCanais);
</script><script src="static/receipt-two-copies.js?rev=20261207-cupom-v2"></script><script src="static/print-agent.js?rev=20261216-win"></script></body></html>"""


@router.get("/api/whatsapp-canais/fallbacks")
def listar_fallbacks():
    with _db() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT id, session, telefone, gatilho, mensagem,
                       to_char(occurred_at AT TIME ZONE 'America/Sao_Paulo',
                               'DD/MM HH24:MI') AS quando
                FROM public.bot_fallback_audit
                ORDER BY occurred_at DESC, id DESC LIMIT 100
            """)
            itens = cur.fetchall()
    return {"items": itens, "total": len(itens)}


@router.delete("/api/whatsapp-canais/fallbacks")
def limpar_fallbacks():
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE public.bot_fallback_audit RESTART IDENTITY")
    return {"ok": True}


@router.post("/api/whatsapp-canais/sessao/acao")
def acao_sessao(payload: dict):
    """Desligar (logout) ou conectar (start) uma sessao WAHA autorizada."""
    session = str(payload.get("session") or "").strip()
    acao = str(payload.get("acao") or "").strip().lower()
    if session not in ("atual", "atual-02", "atual-03"):
        raise HTTPException(status_code=400, detail="Sessao invalida")
    if acao not in ("desligar", "conectar"):
        raise HTTPException(status_code=400, detail="Acao invalida")
    with open("/run/secrets/waha-photo-access.json", encoding="utf-8") as f:
        cfg = json.load(f)
    gows = session == "atual-03"
    base = (cfg.get("gows_url") or cfg["waha"]) if gows else cfg["waha"]
    key = (cfg.get("gows_key") or cfg["key"]) if gows else cfg["key"]
    caminho = "/api/" + session + ("/logout" if acao == "desligar" else "/start")
    req = UrlRequest(base.rstrip("/") + caminho, data=b"{}", method="POST",
                     headers={"X-Api-Key": key, "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=20) as resp:
            return {"ok": True, "session": session, "acao": acao,
                    "status": resp.status}
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Falha ao acionar sessao: " + str(exc)[:160]) from exc


@router.get("/api/whatsapp-canais/foto")
def foto_whatsapp(session: str = ""):
    """Foto real do perfil WhatsApp conectado (somente leitura no WAHA)."""
    if session not in ("atual", "atual-02", "atual-03"):
        raise HTTPException(status_code=404, detail="Sessão inválida")
    try:
        with open("/run/secrets/waha-photo-access.json", encoding="utf-8") as f:
            cfg = json.load(f)
        gows = session == "atual-03"
        base = (cfg.get("gows_url") or cfg["waha"]) if gows else cfg["waha"]
        key = (cfg.get("gows_key") or cfg["key"]) if gows else cfg["key"]
        req = UrlRequest(base.rstrip("/") + "/api/" + session + "/profile",
                         headers={"X-Api-Key": key, "Accept": "application/json"})
        perfil = json.load(urlopen(req, timeout=8))
        foto = perfil.get("picture") if isinstance(perfil, dict) else None
        if not isinstance(foto, str) or not foto.startswith(("http://", "https://")):
            raise HTTPException(status_code=404, detail="Foto indisponível")
        return RedirectResponse(foto, status_code=302,
                                headers={"Cache-Control": "private, max-age=300"})
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=404, detail="Foto indisponível")


@router.get("/whatsapp-canais")
def pagina():
    return HTMLResponse(HTML, headers={"Cache-Control": "no-store"})
