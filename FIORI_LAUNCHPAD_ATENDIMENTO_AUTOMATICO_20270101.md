# Fiori Launchpad — Página de Configurações do Atendimento Automático (revisão)

**Data:** 01/01/2027 (revisão no mesmo dia)  
**Escopo:** aba **Configurações → Atendimento Automático** inteira (todas as funções: Painel e respostas, Mensagens programadas, Fallbacks e atendimento, Categorias atendidas, Relacionamentos, Produtos exibidos, Testar conversa, Canais WhatsApp).  
**Correção da primeira versão:** o estilo havia sido aplicado apenas à sub-página "Mensagens programadas"; nesta revisão o Fiori Launchpad cobre a página de configurações do menu Atendimento Automático **como um todo**, e um atributo `alt` duplicado no `<img>` do card foi corrigido.

## 1. Como funciona

- Em `management-panel.js`, quando a aba ativa é `automatic`, o conteúdo da aba é envolvido no frame Fiori (shellbar + título da função selecionada + subtítulo + seletor de função restilizado) e o wrapper da aba recebe a classe `automatic-fiori-launchpad` **condicionalmente**:
  ```js
  '<div class="settings-workspace' + (settingsTab === 'automatic' ? ' automatic-fiori-launchpad' : '') + '" ...>'
  ```
  As demais abas de Configurações (Geral, Pedidos e devoluções, Catálogo e estoque, Backup) **não** recebem a classe.
- O CSS `fiori-launchpad-automatico.css` é todo escopo por `.automatic-fiori-launchpad` — nenhuma regra global. Fora dessa aba, nada muda.
- A view de Mensagens programadas (`bot-panel.js`) perdeu o frame próprio (que agora vem da aba) e mantém os tiles Fiori com todos os IDs (`botPromo{n}_*`) intactos — as funções `botPromoSalvar`, `botPromoAplicar`, `botPromoParar`, `botPromoImagem`, `botPromoStats` etc. continuam funcionando sem alteração.
- Bug corrigido: o `<img>` de pré-visualização tinha `alt` duplicado; agora tem um único `alt="Pré-visualização"`.

## 2. Como o CSS é carregado (verificado)

- O `index.html` referencia `/static/fiori-launchpad-automatico.css?rev=fiori-automatico-20270101`.
- A página é acessada por `/painel-operacional/`; o proxy do admin reescreve os caminhos estáticos, e o HTML servido traz `href="/painel-operacional/static/fiori-launchpad-automatico.css?rev=fiori-automatico-20270101"` — **200** nesse caminho exato.
- Observação: requisições diretas a `/static/...` na porta 8089 retornam 404 por design do ingress (nginx → admin-primary); isso vale para todos os estáticos do painel e não é um erro do deploy.

## 3. Reversibilidade

1. No `management-panel.js`, remover a classe condicional `automatic-fiori-launchpad` e o frame (`fiori-shellbar`/`fiori-content`/título) do ramo `settingsTab === 'automatic'`, voltando `page = picker + body` e o `<select>` com classes legadas.
2. Remover o link do CSS do `index.html` e o arquivo `fiori-launchpad-automatico.css`.
3. Restaurar `bot-panel.js` do backup (a view promos volta ao visual anterior).

Backups: `/home/backups/atualpecas/fiori-atendimento-automatico-20270101/` (`before/` com os 4 arquivos anteriores, inclusive o CSS da primeira versão; `after/` com os publicados).

## 4. Arquivos

| Arquivo | Conteúdo |
|---|---|
| `coletor-windows-20261231/static/management-panel.js` | Frame Fiori + classe condicional na aba Atendimento Automático |
| `coletor-windows-20261231/static/bot-panel.js` | View de Mensagens programadas sem frame próprio (tiles Fiori) + `alt` corrigido |
| `coletor-windows-20261231/static/fiori-launchpad-automatico.css` | Estilo Fiori escopo por `.automatic-fiori-launchpad` (substitui `fiori-launchpad-promos.css`) |
| `coletor-windows-20261231/static/bot-panel.css` | Inalterado |

## 5. Verificação executada

- `node --check` em `management-panel.js` e `bot-panel.js`: OK.
- Health após restart: `200 {"status":"ok","sessions":4}`.
- HTML servido traz o link com prefixo correto; CSS **200** no caminho exato usado pela página; CSS antigo **404** (removido do container).
- `management-panel.js` servido: classe aplicada **só** na aba automatic (linha 187 confirma a condicional).
- `bot-panel.js` servido: 0 ocorrências de `promos-fiori-launchpad`; `alt` único presente.
- Publicado somente em `atual-pecas-basic-panel-primary-1`; `bot-api` e demais stacks intocados.

## 6. Ajuste de cache dos scripts (verificação da tela)

Ao verificar a tela publicada, os arquivos JS no servidor já continham o Fiori, mas o `index.html` ainda referenciava os revs antigos (`management-panel.js?rev=promo-schedule-v1-20270101` e `bot-panel.js?rev=promo-schedule-v1-20270101`). Com isso o navegador/CDN podia continuar entregando o JS antigo (tela sem o frame Fiori). Os revs foram atualizados para `fiori-automatico-20270101` em `index.html`:

```html
<link rel="stylesheet" href="/static/fiori-launchpad-automatico.css?rev=fiori-automatico-20270101">
<script src="/static/management-panel.js?rev=fiori-automatico-20270101"></script>
<script src="/static/bot-panel.js?rev=fiori-automatico-20270101"></script>
```

Verificação após o ajuste: HTML servido em `/painel-operacional/` traz as três ocorrências de `fiori-automatico-20270101`; `management-panel.js` servido contém `automatic-fiori-launchpad` e `fiori-shellbar`; `bot-panel.js` servido contém `fiori-tile`; CSS em `/painel-operacional/static/fiori-launchpad-automatico.css` responde **200**; health `200 {"status":"ok","sessions":4}`. Se algum navegador ainda exibir a tela antiga, um recarregamento forçado (Ctrl+F5) resolve.

## 7. Navegação real pela tela (01/01/2027)

A tela foi navegada no navegador autenticado (login administrativo) por todas as funções do Atendimento Automático: Painel e respostas (abas Mensagens coletadas, Respostas, Apelidos de produtos, Resumo da coleta, Mensagens programadas, Rodapé), Mensagens programadas, Fallbacks e atendimento, Categorias atendidas, Relacionamentos, Produtos exibidos, Testar conversa e Canais WhatsApp.

Ajustes feitos a partir da observação:
1. O CSS Fiori era carregado antes de `uniform-fields.css`/`fichario.css`/`lookup-controls.css`, que limitavam os campos a 30ch; o link foi movido para o final do body (após `lookup-controls.css`) e foram adicionadas regras de alta especificidade (`#app#app#app#app .automatic-fiori-launchpad ...`) para inputs, selects, textareas e botões somente dentro do frame Fiori.
2. Rótulos dos campos passaram a ficar acima do campo (`display:flex; flex-direction:column`), campos com largura 100%, texto alinhado à esquerda e fonte herdada.
3. Botões do card de Mensagens programadas passaram a usar o azul/branco Fiori em vez do roxo do tema legado.
4. Títulos internos repetidos (ex.: "Painel e respostas" e "Testar conversa") passaram a ser ocultados quando iguais ao título da função, estendendo o seletor `management-repeated-heading` para `.automatic-fiori-launchpad .fiori-content h2`.
5. Revs atualizados (`fiori-automatico-20270101-v2/v3/v4` conforme ajuste) para evitar cache.

Observações sem impacto: `/favicon.ico` retorna 404 (global do painel); Categorias atendidas leva alguns segundos para carregar; Canais WhatsApp usa iframe com rolagem interna; houve um 502 transitório do Cloudflare durante o restart do painel, normalizado em seguida. Nenhum dado foi alterado durante a navegação.
