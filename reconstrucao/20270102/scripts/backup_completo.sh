#!/usr/bin/env bash
# Backup completo recomendado da stack atual-pecas-basic.
# REVISAR antes de executar. Gera arquivo com segredos/dados: manter em mídia
# cifrada/off-site, nunca commitar no GitHub. Execute no host wyse1 (master).
set -euo pipefail

STAMP=$(date +%Y%m%d-%H%M%S)
DEST="${1:-/home/backups/atualpecas/full-${STAMP}}"
mkdir -p "$DEST"/{db,volumes,secrets,images,config}
chmod 700 "$DEST"

echo "[1/7] Banco de dados (custom dump + schema)..."
docker exec atual-pecas-basic-bd-1 sh -c \
  'PGPASSWORD="$(cat /run/secrets/bd_postgres_password)" pg_dump -U painel -d atual_pecas_bd -Fc' \
  > "$DEST/db/atual_pecas_bd-${STAMP}.dump"
docker exec atual-pecas-basic-bd-1 sh -c \
  'PGPASSWORD="$(cat /run/secrets/bd_postgres_password)" pg_dump -U painel -d atual_pecas_bd --schema-only --no-owner --no-privileges' \
  > "$DEST/db/schema-${STAMP}.sql"

echo "[2/7] Volumes persistentes e dados de sessão..."
mkdir -p "$DEST/volumes/waha-sessions" "$DEST/volumes/admin-cards-data"
docker cp atual-waha-webjs-canais:/app/.sessions/. "$DEST/volumes/waha-sessions/"
docker cp atual-pecas-basic-admin-primary-1:/data/. "$DEST/volumes/admin-cards-data/"
docker exec atual-pecas-basic-redis-1 redis-cli BGSAVE >/dev/null || true
sleep 2
docker cp atual-pecas-basic-redis-1:/data/dump.rdb "$DEST/volumes/redis-dump.rdb"
if [ -d /home/master/recovery-atualpecas-20261105/contacts-collection ]; then
  cp /home/master/recovery-atualpecas-20261105/contacts-collection/whatsapp-directory.json \
     "$DEST/volumes/whatsapp-directory.json" 2>/dev/null || true
fi
chmod -R go-rwx "$DEST/volumes"

echo "[3/7] Segredos e configurações privadas..."
SECRET_PATHS=()
for p in \
  /home/master/projetos/AtualPecas/stack/secrets \
  /home/master/projetos/AtualPecas/stack/bd/secrets \
  /home/master/recovery-atualpecas-20261105/tunnel-runtime \
  /home/master/recovery-atualpecas-20261105/lab-private/admin.env \
  /home/master/recovery-atualpecas-20261105/private-release/bot-catalog-api-token; do
  [ -e "$p" ] && SECRET_PATHS+=("${p#/}")
done
if [ "${#SECRET_PATHS[@]}" -gt 0 ]; then
  tar -C / -czf "$DEST/secrets/segredos-host.tar.gz" "${SECRET_PATHS[@]}"
fi
# Cópia dos arquivos privados do bot-api usados em /app/.ops_identity_config.json e .atual_waha_api_key
docker cp atual-pecas-basic-bot-api-1:/app/.ops_identity_config.json "$DEST/secrets/ops_identity_config.json"
docker cp atual-pecas-basic-bot-api-1:/app/.atual_waha_api_key "$DEST/secrets/atual_waha_api_key"
chmod 600 "$DEST/secrets/"* 2>/dev/null || true

echo "[4/7] Imagens Docker locais (customizadas)..."
CUSTOM_IMAGES=(
  atualpecas-painel:wa4-fila-2cae790
  atualpecas-admin:wa4-869d864-1612-p1
  atual-bot-api-simple-query-rollback:20261117
  atual-linha3-filter:production
  atualpecas/filtro-eventos:20261105
)
IMAGES_PRESENT=()
for img in "${CUSTOM_IMAGES[@]}"; do
  docker image inspect "$img" >/dev/null 2>&1 && IMAGES_PRESENT+=("$img")
done
if [ "${#IMAGES_PRESENT[@]}" -gt 0 ]; then
  docker save "${IMAGES_PRESENT[@]}" | gzip > "$DEST/images/imagens-customizadas.tar.gz"
fi

echo "[5/7] Configurações de infraestrutura..."
cp /home/master/recovery-atualpecas-20261105/ingress-primary.conf "$DEST/config/ingress-primary.conf" 2>/dev/null || true
cp /home/master/recovery-atualpecas-20261105/bot-router.final.cfg "$DEST/config/bot-router.final.cfg" 2>/dev/null || true
cp /home/master/projetos/AtualPecas/stack/log-export/export_logs.py "$DEST/config/export_logs.py" 2>/dev/null || true
cp /etc/systemd/system/atualpecas-* "$DEST/config/" 2>/dev/null || true
docker inspect atual-pecas-basic-panel-primary-1 atual-pecas-basic-bd-1 atual-pecas-basic-bot-api-1 \
  atual-pecas-basic-admin-primary-1 atual-pecas-basic-ingress-primary-1 atual-waha-webjs-canais \
  > "$DEST/config/docker-inspect-completo.json"
chmod 600 "$DEST/config/docker-inspect-completo.json"

echo "[6/7] Manifesto de checksums..."
( cd "$DEST" && find . -type f ! -name MANIFEST_SHA256.txt -print0 | sort -z | xargs -0 sha256sum > MANIFEST_SHA256.txt )

echo "[7/7] Backup concluído em: $DEST"
echo "IMPORTANTE: copie $DEST para armazenamento externo cifrado e teste a restauração periodicamente."
