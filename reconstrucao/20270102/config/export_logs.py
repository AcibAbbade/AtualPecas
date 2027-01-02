#!/usr/bin/env python3
"""Exportador organizado de eventos operacionais da Atual Pecas."""
import csv
import json
import os
import re
import stat
import tempfile
import time
import unicodedata
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

OUT = Path(os.getenv('LOG_EXPORT_DIR', '/logs'))
STATE = OUT / '.state.json'
# O intervalo geral do servidor rege apenas os arquivos de pedidos.
INTERVALO_PEDIDOS = int(os.getenv('LOG_EXPORT_INTERVAL', '300'))
INTERVALO_FALLBACKS = 60 * 60
NOME_CSV = 'fallbacks_para_revisao.csv'

# O último texto do atendimento pode ter chegado DEPOIS do evento.
# Para a auditoria, só vale a entrada anterior no mesmo atendimento.
SQL_FALLBACKS = """
    SELECT m.id, m.occurred_at, i.message_text AS gatilho, m.message_text AS mensagem
    FROM ops.attendance_messages m
    LEFT JOIN LATERAL (
      SELECT entrada.message_text
      FROM ops.attendance_messages entrada
      WHERE entrada.attendance_id = m.attendance_id AND entrada.direction = 'IN'
        AND (entrada.occurred_at, entrada.id) < (m.occurred_at, m.id)
      ORDER BY entrada.occurred_at DESC, entrada.id DESC LIMIT 1
    ) i ON TRUE
    WHERE m.direction = 'OUT' AND m.message_kind = 'FALLBACK_HUMAN'
      AND m.occurred_at >= %s AND m.occurred_at < %s
    ORDER BY m.occurred_at, m.id
"""

CONSULTAS = {
  'fallbacks': ("select id,session,telefone,gatilho,mensagem,occurred_at from public.bot_fallback_audit where id>%s order by id", 'id', 0),
  'eventos_pedido': ("select session,message_id,outcome,order_id,created_at from public.bot_order_message_events where created_at>%s order by created_at", 'created_at', '1970-01-01'),
  'pedidos_whatsapp': ("select order_number,customer_name_snapshot,status,requested_at,created_at from public.customer_orders where source='whatsapp' and created_at>%s order by created_at", 'created_at', '1970-01-01'),
}

def carregar_estado():
  try:
    return json.loads(STATE.read_text(encoding='utf-8'))
  except FileNotFoundError:
    return {}

def salvar_estado(estado):
  temporario = tempfile.NamedTemporaryFile(mode='w', dir=OUT, encoding='utf-8', delete=False)
  try:
    with temporario:
      json.dump(estado, temporario, indent=2, ensure_ascii=False)
    os.replace(temporario.name, STATE)
  finally:
    Path(temporario.name).unlink(missing_ok=True)

def dia(valor):
  try:
    return valor.astimezone().strftime('%Y-%m-%d')
  except Exception:
    return datetime.now().strftime('%Y-%m-%d')

def serialize(linha):
  def conv(v):
    if isinstance(v, (datetime,)):
      return v.isoformat()
    if hasattr(v, 'hex'):
      return str(v)
    return v
  return {k: conv(v) for k, v in linha.items()}


def normalizar_frase(texto):
  texto = unicodedata.normalize('NFKD', str(texto or '').casefold())
  texto = ''.join(ch for ch in texto if not unicodedata.combining(ch))
  texto = re.sub(r'\bt\s+e\s+l\s+a\b', 'tela', texto)
  return re.sub(r'\s+', ' ', texto).strip()


def sugerir_solucao_fallback(gatilho):
  """Sugere uma verificação para revisão humana."""
  texto = normalizar_frase(gatilho)
  if not texto:
    return (
      'Recuperar a pergunta anterior à falha e confirmar a qual peça ela se refere '
      'antes de propor uma correção.'
    )

  palavras = set(re.findall(r'[a-z0-9]+', texto))
  saudacao = bool(re.match(
    r'^(?:oi+|ola+|bom diaa*|boa tardee*|boa noitee*)\b', texto
  ))
  categorias = {
    'tela/frontal': {'tela', 'frontal', 'froltal', 'display', 'displai', 'lcd', 'oled', 'touch', 'modulo'},
    'bateria': {'bateria', 'batt'},
    'camera': {'camera', 'cameria'},
    'conector/flex': {'conector', 'flex', 'carga', 'charging'},
  }
  categoria = next((nome for nome, termos in categorias.items() if palavras & termos), '')
  variantes = [
    termo for termo in ('4g', '5g', 'mini', 'pro', 'max', 'ultra', 'plus', 'fe', 'lite', 'neo')
    if re.search(rf'\b{termo}\b', texto)
  ]
  modelo = bool(re.search(
    r'\b(?:iphone|galaxy|redmi|poco|moto|motorola|infinix|tecno|realme|oppo|vivo|'
    r'a\s?\d{1,2}|j\s?\d{1,2}|m\s?\d{1,2}|s\s?\d{1,2}|'
    r'g\s?\d{1,3}|note\s?\d{1,3}[a-z]?|(?:bm|bn|bl|hc|jk|kg|gk)[0-9][a-z0-9]+)\b', texto
  ))

  if saudacao and not categoria and not modelo:
    return (
      'Conferir se o bot reconheceu a saudação e se também havia uma pergunta de preço.'
    )
  if not categoria and not modelo:
    return (
      'Verificar o contexto anterior. Se faltar a peça ou o modelo, pedir o dado '
      'que falta antes de cotar.'
    )
  if categoria and not modelo:
    return (
      f'Conferir se há um modelo ou código de {categoria} na conversa. '
      'Se ainda faltar, pedir o modelo e a marca antes de cotar.'
    )
  variante_texto = ', '.join(variantes) if variantes else 'variante a confirmar'
  return (
    f'Conferir {categoria or "a categoria"}, marca e modelo ({variante_texto}). '
    'Comparar os códigos (SKU), preços e disponibilidade com a planilha e o cadastro. '
    'Procurar ofertas omitidas e itens de outras famílias. Validar cada compatibilidade.'
  )


def proteger_celula_csv(valor):
  texto = str(valor or '')
  texto = re.sub(r'(?i)\b[\w.+-]+@[\w.-]+\.\w+\b', '[contato]', texto)
  texto = re.sub(r'(?<!\w)(?:\+?55[ .-]?)?(?:\(?\d{2}\)?[ .-]?)?9?[ .-]?\d{4}[- .]?\d{4}(?!\w)', '[contato]', texto)
  if texto.lstrip().startswith(('=', '+', '-', '@')) or texto.startswith(('\t', '\r', '\n')):
    return "'" + texto
  return texto


CAMPOS = ('evento_id', 'data_hora', 'frase_gatilho', 'resposta_bot',
          'possivel_solucao', 'validacao')


def ler_fallbacks(inicio, fim):
  import psycopg2
  with closing(psycopg2.connect(
      os.environ['DATABASE_URL'], connect_timeout=5,
      options='-c default_transaction_read_only=on -c statement_timeout=20000 -c lock_timeout=1000'
  )) as conn:
    with conn.cursor() as cur:
      cur.execute(SQL_FALLBACKS, (inicio, fim))
      return cur.fetchall()


def linha_csv(evento):
  codigo, horario, frase, resposta = evento
  return (f'ops:{int(codigo)}', horario.isoformat(),
          proteger_celula_csv(frase), proteger_celula_csv(resposta),
          sugerir_solucao_fallback(frase), 'Pendente de revisão humana')


def exportar_fallbacks_para_revisao(fim, pasta, consultar=ler_fallbacks):
  """Publica uma vez por hora fechada, mesmo após reinício. Horários UTC."""
  destino = pasta / NOME_CSV
  if destino.is_symlink():
    raise ValueError('Destino inválido para a revisão')
  if destino.exists():
    arquivo = destino.stat()
    if not stat.S_ISREG(arquivo.st_mode):
      raise ValueError('A revisão exige arquivo regular')
    if os.name == 'posix' and (arquivo.st_uid != os.geteuid() or arquivo.st_mode & 0o077):
      raise PermissionError('A revisão exige um arquivo privado do exportador')
    anterior = datetime.fromtimestamp(arquivo.st_mtime, timezone.utc)
    if anterior > fim:
      raise ValueError('O relógio do arquivo está adiantado')
    if anterior == fim and arquivo.st_size:
      return
    # Releia a última hora para incluir confirmações tardias e recupere pausas.
    inicio = min(fim - timedelta(days=1), anterior - timedelta(hours=1))
  else:
    inicio = fim - timedelta(days=1)

  eventos = consultar(inicio, fim)
  # O arquivo é exclusivo desta fonte. IDs e marcações de leitura legados
  # não são comparáveis aos de ops.attendance_messages.
  registros = {ev[0]: ev for ev in eventos}
  saida = tempfile.NamedTemporaryFile(
      mode='w', encoding='utf-8-sig', newline='', dir=pasta, delete=False
  )
  temporario = Path(saida.name)
  try:
    with saida:
      escritor = csv.writer(saida)
      escritor.writerow(CAMPOS)
      escritor.writerows(linha_csv(ev) for ev in registros.values())
      saida.flush()
      os.fsync(saida.fileno())
    # A marca da janela e o conteúdo são trocados na mesma operação.
    os.utime(temporario, (fim.timestamp(), fim.timestamp()))
    os.replace(temporario, destino)
  finally:
    temporario.unlink(missing_ok=True)
  print('[FALLBACKS]', inicio.isoformat(), fim.isoformat(), len(registros), flush=True)


def exportar_arquivos(nomes, hora_legado=None):
  import psycopg2.extras
  estado = carregar_estado()
  if hora_legado is not None and estado.get('hora_fallback_legado') == hora_legado:
    return
  resumo = {'gerado_em': datetime.now(timezone.utc).isoformat(), 'arquivos': {}}
  with closing(psycopg2.connect(os.environ['DATABASE_URL'], connect_timeout=5,
                               options='-c default_transaction_read_only=on -c statement_timeout=30000')) as conn:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
      for nome in nomes:
        sql, campo, inicial = CONSULTAS[nome]
        watermark = estado.get(nome, inicial)
        cur.execute(sql, (watermark,))
        linhas = [serialize(dict(r)) for r in cur.fetchall()]
        if linhas:
          destino = OUT / dia(linhas[-1].get('occurred_at') or linhas[-1].get('created_at'))
          destino.mkdir(parents=True, exist_ok=True)
          arquivo = destino / (nome + '.jsonl')
          with arquivo.open('a', encoding='utf-8') as f:
            for linha in linhas:
              f.write(json.dumps(linha, ensure_ascii=False, default=str) + '\n')
          estado[nome] = linhas[-1][campo]
        total = 0
        for pasta in OUT.glob('????-??-??'):
          alvo = pasta / (nome + '.jsonl')
          if alvo.exists():
            with alvo.open(encoding='utf-8') as entrada:
              total += sum(1 for _ in entrada)
        resumo['arquivos'][nome] = {'registros_acumulados': total, 'novos': len(linhas)}
  if hora_legado is not None:
    estado['hora_fallback_legado'] = hora_legado
    estado['resumo_fallback_legado'] = resumo['arquivos']['fallbacks']
  salvar_estado(estado)
  if hora_legado is not None:
    return
  if 'resumo_fallback_legado' in estado:
    resumo['arquivos']['fallbacks'] = estado['resumo_fallback_legado']
    resumo['hora_fallback_legado'] = estado['hora_fallback_legado']
  (OUT / 'resumo.json').write_text(json.dumps(resumo, indent=2, ensure_ascii=False), encoding='utf-8')
  print('[LOG EXPORT]', resumo['gerado_em'], resumo['arquivos'], flush=True)


def executar():
  if INTERVALO_PEDIDOS <= 0:
    raise ValueError('LOG_EXPORT_INTERVAL precisa ser positivo')
  OUT.mkdir(parents=True, exist_ok=True)
  proximo_pedido = 0
  # Uma inicialização às 10h58 não pode provocar duas coletas em dois minutos.
  # Se iniciar no primeiro segundo da hora, processe esse corte normalmente.
  inicio = int(time.time())
  proxima_coleta = ((inicio + INTERVALO_FALLBACKS - 1) // INTERVALO_FALLBACKS
                    * INTERVALO_FALLBACKS)
  while True:
    agora = time.time()
    if agora >= proxima_coleta:
      hora = int(agora) // INTERVALO_FALLBACKS * INTERVALO_FALLBACKS
      proxima_coleta = hora + INTERVALO_FALLBACKS
      try:
        exportar_fallbacks_para_revisao(datetime.fromtimestamp(hora, timezone.utc), OUT)
      except Exception as erro:
        print('[FALLBACKS] erro', type(erro).__name__, flush=True)
      try:
        exportar_arquivos(('fallbacks',), hora_legado=hora)
      except Exception as erro:
        print('[FALLBACKS LEGADO] erro', type(erro).__name__, flush=True)
    if time.monotonic() >= proximo_pedido:
      try:
        exportar_arquivos(('eventos_pedido', 'pedidos_whatsapp'))
      except Exception as erro:
        print('[LOG EXPORT] erro', type(erro).__name__, flush=True)
      proximo_pedido = time.monotonic() + INTERVALO_PEDIDOS
    espera = min(proximo_pedido - time.monotonic(), proxima_coleta - time.time())
    time.sleep(max(0, espera))


if __name__ == '__main__':
  executar()
