# Mini Git do Projeto — Atual Peças

**Versão do repositório:** 1.5.5  
**Data:** 02/01/2027  
**Repositório oficial:** `git@github.com:AcibAbbade/AtualPecas.git` (branch `master`)  
**Workspace local:** `/home/master/Documentos/Projeto Padrão`  
**Cópia no servidor:** `/home/master/Documentos/Projeto Padrão` (host `wyse1`, usuário `master`)

Este é o guia rápido e obrigatório de Git, versionamento, deploy e rollback da stack `atual-pecas-basic`. Ele existe para que qualquer pessoa consiga entender o histórico, publicar uma correção com segurança e restaurar uma versão anterior.

## 1. Ideia em 1 minuto

- **Git** guarda fotografias (commits) do projeto ao longo do tempo. Cada commit tem um identificador (hash), autor, data e mensagem.
- **Working tree** = arquivos que você está editando.
- **Stage/index** = arquivos selecionados para o próximo commit (`git add`).
- **Commit** = registro local da mudança (`git commit`).
- **Branch** = linha de desenvolvimento; aqui usamos a principal `master`.
- **Remote/origin** = GitHub (`origin`); `git push` envia commits e tags.
- **Tag** = marca de uma versão/release; usamos tags anotadas `vX.Y.Z`.
- **Patch** = arquivo `.patch` com a diferença de código de uma entrega, guardado em `coletor-windows-20261231/` para consulta/rollback.
- **Manifesto** = `coletor-windows-20261231/MANIFEST_SHA256.txt` com hashes SHA-256 dos arquivos versionados importantes.
- **VERSION** e **CHANGELOG.md** = versão atual e histórico legível de cada release.

## 2. Regras de ouro do projeto

1. **Escopo isolado:** só alterar a stack `atual-pecas-basic` (painel, banco, bot-api quando necessário). Nunca tocar em `ponto7`, `servmil`, `abbade`, `logcol`, `portainer` ou outras stacks.
2. **Backup antes de mudar produção:** arquivos e tabelas envolvidas em `/home/backups/atualpecas/<slug>-<data>/` (`.before` + eventuais dumps/JSON).
3. **Teste antes de publicar:** `ast.parse`/`py_compile` em Python, `node --check` em JS, testes de banco em transação com **ROLLBACK**, validação no navegador quando houver UI, sempre sem deixar dados de teste.
4. **R-40:** se houver risco de falha (trocar módulos/versões, recriar container, mexer em human gate/pausa, montar volume como bind de arquivo), parar e confirmar com o proprietário.
5. **Nada de segredos/PII no Git:** nunca commitar senhas, tokens, chaves, hashes de senha, `.env` reais, dumps de dados, contatos, mensagens ou sessões WAHA. Só caminhos e exemplos sanitizados.
6. **Não commitar arquivos não rastreados de outros projetos:** `ponto7/`, `Organizacional/`, `README_organizacional.md` etc. podem aparecer como `??` no `git status`; usar `git add` sempre com caminhos explícitos.
7. **Versionamento agressivo e documentado:** toda alteração relevante atualiza `VERSION`, `CHANGELOG.md`, `INDICE_DOCUMENTOS.md`, documentação específica (`documentacao/` e docs de release), patch, `MANIFEST_SHA256.txt` e, quando muda código de produção, o snapshot de reconstrução.
8. **Produção reconciliada com Git:** o estado publicado no container deve ter cópia/hash conferido no repositório e o deploy deve ser registrado em commit/tag/push.
9. **Nunca reescrever histórico compartilhado:** não usar `push --force` na `master` nem `reset --hard` em branch publicada; para desfazer algo já publicado, usar `git revert` ou novo commit.
10. **Cada release tem tag anotada** `vX.Y.Z` e push da branch + tag; conferir com `git ls-remote`.

## 3. Fluxo padrão de uma alteração (passo a passo)

### 3.1 Antes de editar
```bash
cd "/home/master/Documentos/Projeto Padrão"
git status --short
git log --oneline -5
git pull --ff-only origin master
```
- Conferir se `master` está limpa em relação aos arquivos rastreados; arquivos `??` de outros projetos ficam intocados.
- Criar backup no host de produção (quando houver):
```bash
SSH="ssh -i ~/.ssh/ssh-key-wyse-152 -o ConnectTimeout=8 -o BatchMode=yes master@192.168.0.152"
$SSH "mkdir -p /home/backups/atualpecas/<slug>-<data>"
$SSH "docker cp atual-pecas-basic-panel-primary-1:/app/app/<arquivo> /home/backups/atualpecas/<slug>-<data>/<arquivo>.before"
# Se envolver banco: gerar dump/JSON das tabelas envolvidas no backup.
```

### 3.2 Editar e testar localmente
- Manter os fontes versionados em `coletor-windows-20261231/` (cópias integrais dos arquivos do painel relevantes) e os estáticos em `coletor-windows-20261231/static/`.
- Exemplos de validação:
```bash
python3 - <<'PY'
import ast
ast.parse(open('coletor-windows-20261231/main.py', encoding='utf-8').read())
print('py ok')
PY
node --check coletor-windows-20261231/static/orders-panel.js
```
- Banco: rodar o script de teste dentro do container do painel em transação com `ROLLBACK` (ou backup/restauração quando inevitável), sem criar dados reais/permanentes.
- UI: validar em navegador autenticado (recarga com `ignoreCache`/Ctrl+F5) e conferir ausência de rolagem/corte/erros de console relevantes.

### 3.3 Publicar somente na stack correta
```bash
# Enviar cópias para o host remoto (backup + staging)
scp -i ~/.ssh/ssh-key-wyse-152 \
  coletor-windows-20261231/whatsapp_canais_ui.py \
  coletor-windows-20261231/static/orders-panel.js \
  coletor-windows-20261231/static/index.html \
  master@192.168.0.152:/home/backups/atualpecas/<slug>-<data>/

# Copiar ao container e ajustar dono
$SSH "docker cp /home/backups/atualpecas/<slug>-<data>/whatsapp_canais_ui.py atual-pecas-basic-panel-primary-1:/app/app/whatsapp_canais_ui.py"
$SSH "docker cp /home/backups/atualpecas/<slug>-<data>/orders-panel.js atual-pecas-basic-panel-primary-1:/app/app/static/orders-panel.js"
$SSH "docker cp /home/backups/atualpecas/<slug>-<data>/index.html atual-pecas-basic-panel-primary-1:/app/app/static/index.html"
$SSH "docker exec atual-pecas-basic-panel-primary-1 chown 1000:1000 /app/app/whatsapp_canais_ui.py /app/app/static/orders-panel.js /app/app/static/index.html"
$SSH "docker restart atual-pecas-basic-panel-primary-1"
```
- Bot-api: quando necessário, alterar o arquivo no caminho de bind correto no host e reiniciar somente `atual-pecas-basic-bot-api-1`; conferir `/health` e `/readyz`.
- **Nunca** reiniciar outras stacks/containers.
- Conferir health:
```bash
$SSH "docker exec atual-pecas-basic-panel-primary-1 python -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5).read().decode())\""
$SSH "docker exec atual-pecas-basic-bot-api-1 python -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=10).read().decode())\""
```
- Se alterou JS/CSS, atualizar o `?rev=` em `static/index.html` e copiar o `index.html`.

### 3.4 Gerar patch e atualizar documentação/versão
```bash
# Exemplo de patch contra o HEAD atual (antes de commitar)
git show HEAD:coletor-windows-20261231/static/orders-panel.js > /tmp/orders_head.js
diff -u --label a/static/orders-panel.js --label b/static/orders-panel.js \
  /tmp/orders_head.js coletor-windows-20261231/static/orders-panel.js \
  > coletor-windows-20261231/orders_panel_<assunto>_<data>.patch || true
```
Atualizar:
- `VERSION` (SemVer: `patch` para correção, `minor` para recurso compatível, `major` para quebra);
- `CHANGELOG.md` com seção `## [X.Y.Z] - AAAA-MM-DD` (Added/Changed/Fixed/Removed, testes, backup, patch);
- `INDICE_DOCUMENTOS.md` (versão atual + novo documento);
- documentação do assunto em `documentacao/` e/ou doc de release;
- `coletor-windows-20261231/MANIFEST_SHA256.txt` (recalcular SHA-256 dos arquivos alterados/novos);
- snapshot `reconstrucao/20270102/` quando houver mudança de código/config:
  - `docker exec atual-pecas-basic-panel-primary-1 tar --exclude='__pycache__' --exclude='*.pyc' --exclude='*.bak' --exclude='*.pre-*' -C /app -czf - app > reconstrucao/20270102/panel-app.tar.gz`
  - atualizar `static_files_painel.tsv` e `reconstrucao/20270102/MANIFEST_SHA256.txt`.
- Sincronizar docs/arquivos versionados no host remoto (ex.: `/home/master/Documentos/Projeto Padrão/`) com `scp`.

### 3.5 Commit, tag e push
```bash
git status --short
# Adicionar somente os caminhos desta entrega:
git add VERSION CHANGELOG.md INDICE_DOCUMENTOS.md documentacao/ \
  coletor-windows-20261231/<arquivos alterados> \
  coletor-windows-20261231/<patch>.patch \
  coletor-windows-20261231/MANIFEST_SHA256.txt \
  reconstrucao/20270102
git commit -m "fix(canais): limita os 4 iPhones a 860px em monitores largos - 20270102" \
  -m "- descreve a causa e a correção
- lista validação, backup, patch e docs"
git tag -a v1.5.3 -m "Release v1.5.3 - 20270102 - limite de tamanho dos iPhones"
git push origin master
git push origin v1.5.3
git ls-remote origin master refs/tags/v1.5.3
git rev-parse HEAD
```
- Conferir que o hash do `HEAD` local é igual ao `refs/heads/master` do `origin` e que a tag aponta para o commit (tag anotada tem objeto próprio; `git ls-remote` mostra o objeto da tag).
- Prefixos de commit usados no projeto: `feat(scope):`, `fix(scope):`, `style(scope):`, `docs(scope):`, `chore(scope):`, com descrição curta em português e data quando o padrão recente pedir.

## 4. Comandos essenciais

| Objetivo | Comando |
|---|---|
| Ver situação | `git status --short` |
| Ver diferenças não staged / staged | `git diff` / `git diff --staged` |
| Ver histórico resumido | `git log --oneline --decorate -10` |
| Ver um commit/arquivo | `git show <hash>` / `git show <hash>:caminho` |
| Baixar atualizações sem merge | `git pull --ff-only origin master` |
| Selecionar arquivos específicos | `git add caminho1 caminho2` |
| Descartar alteração local de um arquivo rastreado | `git restore caminho` (cuidado: perde edição não salva) |
| Tirar arquivo do stage | `git restore --staged caminho` |
| Commitar | `git commit -m "tipo(escopo): resumo"` |
| Criar tag anotada | `git tag -a v1.5.5 -m "Release v1.5.5 - 20270102 - ..."` |
| Enviar branch/tag | `git push origin master` / `git push origin v1.5.5` |
| Conferir remoto | `git ls-remote origin master refs/tags/v1.5.5` |
| Listar tags locais | `git tag -n --sort=-v:refname` |
| Desfazer commit já publicado (seguro) | `git revert <hash>` → commit → push |
| Voltar arquivo para versão do commit | `git show <hash>:caminho > caminho` |
| Gerar patch simples | `git format-patch -1 <hash>` ou `diff -u` (como acima) |
| Verificar hash de arquivo | `sha256sum arquivo` |

## 5. Versionamento e tags

- **SemVer:** `MAJOR.MINOR.PATCH`. Exemplos reais: `1.5.0` (regras de película/trocas/créditos/lista negativa), `1.5.1` (entrega de balcão sem reimpressão), `1.5.2` (raio X + bundle de reconstrução), `1.5.3` (limite dos 4 iPhones), `1.5.4` (rótulo “Entregar Pedido”), `1.5.5` (documentação completa).
- **Arquivo `VERSION`** contém apenas a versão atual (ex.: `1.5.5`).
- **`CHANGELOG.md`** é a fonte legível das releases; a entrada mais recente fica no topo.
- **Tags** são anotadas (`git tag -a vX.Y.Z -m "..."`), nunca movidas/reescritas depois de publicadas.
- **Patch** de cada entrega fica versionado em `coletor-windows-20261231/` com nome descritivo (`<assunto>_<data>.patch`), e SQL/migrações relacionados também (`*.sql`).
- **Manifesto** deve ser regenerado após mudanças: o script usado nas entregas recalcula hashes dos arquivos alterados/novos e mantém a ordem existente.

## 6. Rollback

### 6.1 Rollback de código no container (rápido, sem Git)
```bash
BK=/home/backups/atualpecas/<slug>-<data>
C=atual-pecas-basic-panel-primary-1
$SSH "docker cp $BK/<arquivo>.before $C:/app/app/<caminho>"
$SSH "docker exec $C chown 1000:1000 /app/app/<caminho>"
$SSH "docker restart $C"
# Conferir /health (e /readyz do bot quando aplicável)
```
### 6.2 Rollback de dados
- Preferir o SQL de rollback versionado da release (ex.: `returns_film_default_payment_rollback_20270102.sql`).
- Se não houver SQL de rollback, restaurar as tabelas/estado do backup (`tables.sql`, dump/JSON), em transação, conferindo contagens e constraints.
- Nunca apagar/restaurar dados de produção sem backup prévio e validação.

### 6.3 Rollback via Git
```bash
# Reverter uma release inteira preservando histórico
git revert --no-edit <hash>
git push origin master
# Criar nova tag de correção (ex.: v1.5.6) após validar
```
- Não usar `git reset --hard` para “voltar” a `master` publicada; isso reescreve histórico e pode perder trabalho. Use `git revert`.
- Em caso de desastre total do host, seguir a reconstrução em `documentacao/CONSTRUCAO_SISTEMA.md` e `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md`.

## 7. Checklist rápido antes de qualquer push

- [ ] `git status --short` revisado; nenhum segredo/PII/arquivo não rastreado de outro projeto no stage.
- [ ] Backup prévio existe em `/home/backups/atualpecas/<slug>-<data>/`.
- [ ] Testes de sintaxe/transacionais/navegador passaram (sem dados de teste remanescentes).
- [ ] Deploy feito apenas na stack `atual-pecas-basic` e health/readyz conferidos.
- [ ] `VERSION` e `CHANGELOG.md` atualizados; `INDICE_DOCUMENTOS.md` e `documentacao/` atualizados.
- [ ] Patch e SQL (se houver) salvos em `coletor-windows-20261231/`.
- [ ] `MANIFEST_SHA256.txt` e snapshot de reconstrução atualizados quando aplicável.
- [ ] Docs/arquivos sincronizados no host remoto, se aplicável.
- [ ] Commit com mensagem clara, tag anotada `vX.Y.Z`, push de `master` + tag e `git ls-remote` conferido.
