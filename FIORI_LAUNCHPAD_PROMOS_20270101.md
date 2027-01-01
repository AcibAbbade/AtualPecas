# Fiori Launchpad — Página de Mensagens Programadas (Atendimento Automático)

**Data:** 01/01/2027  
**Escopo:** tela de configurações do Atendimento Automático → Mensagens programadas (`views['promos']` em `bot-panel.js`), acessível via Configurações → Atendimento Automático → Mensagens programadas.  
**Aplicação:** somente nesta página; nenhuma outra tela do painel foi alterada.

## 1. O que foi feito

### 1.1 Estilo Fiori Launchpad (reversível)
Criado `coletor-windows-20261231/static/fiori-launchpad-promos.css` com variáveis, shellbar, título da página, grid de tiles e campos no padrão Fiori. O CSS é escopo pela classe `.promos-fiori-launchpad`, que existe **apenas** no container HTML da view de Mensagens programadas. Removendo a classe e o link do CSS, a página volta exatamente ao visual anterior.

### 1.2 Reorganização da tela
A view de Mensagens programadas foi reorganizada em:
- **Shellbar Fiori**: logo ATUAL PEÇAS + título "Atendimento Automático · Mensagens programadas".
- **Título e subtítulo da página** (`fiori-page-title` / `fiori-page-subtitle`).
- **Aviso introdutório** (`fiori-intro`) explicando Salvar / Salvar e programar / Pausar.
- **Grid de tiles** (`fiori-tile-grid`): um tile por programa (1 a 5), cada um com:
  - Número do programa e chip de status (ativo/inativo).
  - Título, mensagem, quando enviar, repetir a cada, enviar após/antes, início e fim do disparo.
  - Pré-visualização da imagem + upload + remover imagem.
  - Estatísticas (envios, clientes únicos, hoje, 7 dias, último envio).
  - Ações: Salvar, Salvar e programar, Pausar (botões Fiori primário/secundário).

Todo o HTML da view usa classes Fiori (`fiori-tile`, `fiori-field-label`, `fiori-input`, `fiori-select`, `fiori-textarea`, `fiori-btn`, `fiori-btn-primary`, `fiori-btn-secondary`, etc.), mantendo idênticos os IDs dos elementos (`botPromo{n}_*`) para que as funções JavaScript existentes (`botPromoSalvar`, `botPromoAplicar`, `botPromoParar`, `botPromoImagem`, etc.) continuem funcionando sem alteração.

### 1.3 Referência no index.html
Adicionado link para o CSS Fiori em `index.html`:
```html
<link rel="stylesheet" href="/static/fiori-launchpad-promos.css?rev=fiori-launchpad-promos-20270101">
```

## 2. Reversibilidade
A mudança é totalmente reversível:
1. Remover o link `<link rel="stylesheet" ... fiori-launchpad-promos.css>` do `index.html`.
2. Excluir o arquivo `fiori-launchpad-promos.css`.
3. Restaurar o `bot-panel.js` anterior (backup disponível).

Como o CSS é escopo por `.promos-fiori-launchpad`, nenhuma outra tela do painel é afetada mesmo que o arquivo permaneça publicado.

## 3. Arquivos
| Arquivo | Conteúdo |
|---|---|
| `coletor-windows-20261231/static/fiori-launchpad-promos.css` | Estilo Fiori Launchpad escopo à página de promos |
| `coletor-windows-20261231/static/bot-panel.js` | View de mensagens programadas reorganizada com tiles Fiori |
| `coletor-windows-20261231/static/bot-panel.css` | CSS existente do bot (inalterado) |
| `coletor-windows-20261231/MANIFEST_SHA256.txt` | Hashes atualizados |

## 4. Publicação
Publicado somente no container `atual-pecas-basic-panel-primary-1` (stack `atual-pecas-basic`). Nenhuma outra stack (`ponto7`, `servmil`, `abbade`, `logcol`, `portainer`) foi tocada. O `bot-api` não foi alterado.

Saúde do painel após deploy: `200 {"status":"ok","sessions":4}`.
