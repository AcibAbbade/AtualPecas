#!/usr/bin/env bash
# Verificação somente leitura da stack atual-pecas-basic.
set -euo pipefail
echo "== Containers esperados =="
for c in atual-pecas-basic-panel-primary-1 atual-pecas-basic-bd-1 atual-pecas-basic-bot-api-1 \
         atual-pecas-basic-admin-primary-1 atual-pecas-basic-ingress-primary-1 atual-waha-webjs-canais \
         atual-pecas-basic-redis-1 atual-pecas-basic-bot-router-1 atual-pecas-basic-cloudflared-1 \
         atual-pecas-basic-log-exporter-1 atual-filtro-eventos-03 atual-pecas-basic-filtro-eventos-corte-1; do
  printf '%-48s ' "$c"
  docker inspect -f '{{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}n/a{{end}} image={{.Config.Image}}' "$c" 2>/dev/null || echo AUSENTE
done
echo "== Painel =="
docker exec atual-pecas-basic-panel-primary-1 python -c \
  "import urllib.request,json; print(json.load(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5)))"
echo "== Portal administrativo / ingress =="
docker exec atual-pecas-basic-admin-primary-1 python -c \
  "import urllib.request,json; print(json.load(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5)))"
docker exec atual-pecas-basic-ingress-primary-1 wget -qO- http://127.0.0.1:8080/painel-operacional/health 2>/dev/null || \
  docker exec atual-pecas-basic-admin-primary-1 python -c \
  "import urllib.request; print(urllib.request.urlopen('http://ingress-primary:8080/painel-operacional/health',timeout=5).read().decode()[:200])"
echo "== Bot-api =="
docker exec atual-pecas-basic-bot-api-1 python -c \
  "import urllib.request,json; print(json.load(urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=5)))"
docker exec atual-pecas-basic-bot-api-1 python -c \
  "import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=8); print(r.status, r.read().decode()[:300])"
echo "== Banco =="
docker exec atual-pecas-basic-bd-1 sh -c \
  'PGPASSWORD="$(cat /run/secrets/bd_postgres_password)" psql -U painel -d atual_pecas_bd -At -c "SELECT current_database(), pg_size_pretty(pg_database_size(current_database())), (SELECT count(*) FROM customer_returns), (SELECT count(*) FROM customer_orders)"'
echo "== WAHA sessoes =="
docker exec atual-pecas-basic-bot-api-1 python - <<'PY'
import os, json, urllib.request
url=os.environ.get('WAHA_URL','').rstrip('/'); key=os.environ.get('WAHA_API_KEY','')
req=urllib.request.Request(url+'/api/sessions?all=true', headers={'X-Api-Key':key})
with urllib.request.urlopen(req, timeout=10) as r:
    data=json.load(r)
for s in data:
    if s.get('status') == 'WORKING' or s.get('name','').startswith('atual'):
        me = s.get('me') or {}
        print(s.get('name'), s.get('status'), me.get('pushName') or '')
PY
echo "== Fila de impressao (ultimos 5) =="
docker exec atual-pecas-basic-panel-primary-1 python - <<'PY'
import sys
sys.path.insert(0,'/app')
from app.whatsapp_canais_ui import _db
from psycopg.rows import dict_row
with _db() as conn, conn.cursor(row_factory=dict_row) as cur:
    rows=cur.execute("SELECT id,order_id,sale_origin,channel,created_at FROM print_agent_queue ORDER BY id DESC LIMIT 5").fetchall()
    for r in rows: print(dict(r))
PY
