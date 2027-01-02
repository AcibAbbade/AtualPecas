# Bundle de reconstrução — Atual Peças — produção 02/01/2027

Este diretório guarda o **snapshot técnico de reconstrução** da stack `atual-pecas-basic` (código em execução, schema do banco, configurações de infraestrutura, inventário de containers e endpoints), sem dados pessoais e sem segredos.

## Conteúdo

| Arquivo | Conteúdo |
|---|---|
| `schema_atual_pecas_bd.sql` | Dump **schema-only** do banco `atual_pecas_bd` (tabelas, colunas, constraints, índices, views, funções, triggers e extensions; sem dados e sem dono/privilégios). |
| `panel-app.tar.gz` | `/app/app` do container do painel em produção (código Python, migrations e estáticos ativos; sem `__pycache__`, `.bak` e backups `.pre-*`). |
| `bot-api-app.tar.gz` | `/app` efetivo do `bot-api` (inclui módulos montados por bind no host em 02/01/2027; exclui `.atual_waha_api_key` e `.ops_identity_config.json`). |
| `admin-app.tar.gz` | `/app` do portal administrativo (`admin-primary`) em produção. |
| `filtro-eventos-03-app.tar.gz` | `/app` do container `atual-filtro-eventos-03`. |
| `filtro-eventos-corte-app.tar.gz` | `/app` do container `atual-pecas-basic-filtro-eventos-corte-1`. |
| `container_inventory.json` | Inventário sanitizado dos 12 containers ativos: imagens, comandos, portas, redes/aliases, mounts, políticas e **nomes** das variáveis de ambiente (sem valores). |
| `endpoints_painel.tsv` | 303 rotas HTTP do painel (método, caminho, handler). |
| `endpoints_admin.tsv` | Rotas do portal administrativo identificadas no `app.py`. |
| `inventario_tabelas_banco.tsv` | 261 relações (tabelas/views) nos schemas `public`, `ops`, `catalog`, `device_registry`, `purchasing`, `sales`, `staging`, com colunas, estimativa de linhas e tamanho. |
| `static_files_painel.tsv` | Arquivos estáticos do snapshot do painel, revisão no `index.html`, tamanho e SHA-256. |
| `config/` | `ingress-primary.conf`, `bot-router.final.cfg`, `export_logs.py`, scripts de coleta/backup de contatos, `collect_storage.py`, units/timers systemd e cron encontrados no host. |
| `requirements/*.txt` | `pip freeze` dos containers Python + versão do Python. |
| `Dockerfile.*` | Dockerfiles mínimos para reerguer painel, bot-api, admin e filtros a partir dos arquivos deste bundle. |
| `env/*.env.example` | Modelos de variáveis de ambiente (com placeholders de segredos). |
| `docker-compose.reconstrucao.yml` | Blueprint da stack (rede, volumes, serviços, mounts e aliases compatíveis com produção). |
| `scripts/backup_completo.sh` | Script de backup completo recomendado para produção (banco, volumes, segredos, imagens e configs), **revisar antes de executar**. |
| `MANIFEST_SHA256.txt` | Checksums de todos os arquivos do bundle. |

## O que NÃO entra no GitHub

- Senhas, tokens, chaves de API, hashes de senha, certificados e conteúdo de `/run/secrets`.
- Dados pessoais/comerciais do banco (`contacts`, pedidos, mensagens, `whatsapp-directory.json`, dumps de clientes, sessões WAHA).
- Esses itens precisam estar em **backup off-site criptografado** (ver `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md`, seção de recuperação de desastres).

## Uso rápido

O passo a passo completo está em `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md`, seção **“Reconstrução do zero / recuperação de desastre”**. Em resumo:

1. Restaurar segredos e dados a partir do backup off-site.
2. Copiar `env/*.env.example` para `env/*.env` e preencher segredos/URLs.
3. Subir `bd` e restaurar `schema_atual_pecas_bd.sql` + dump de dados (`pg_restore`/`psql`).
4. Subir `waha-canais` e reemparelhar as sessões (`atual`, `atual-02`, `atual-03`, `atual-04`) se o volume de sessões não tiver sido restaurado.
5. Buildar/subir painel, admin e ingress; validar `/health` e `/painel-operacional/health`.
6. Reconfigurar/validar o coletor Windows e a impressão térmica.
7. Executar a checklist de validação da documentação principal.
