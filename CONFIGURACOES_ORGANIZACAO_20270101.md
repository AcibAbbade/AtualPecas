# Organização da tela de Configurações (01/01/2027)

## Análise prévia (navegação real no painel)
- **Geral:** cartões largos empilhados (`Ações do painel`, `WhatsApp 4`, `Atualização das telas`, `Sobre`), com muito espaço vazio e alturas desiguais.
- **Pedidos e devoluções:** já em duas colunas, mas sem alinhamento de altura e sem botões no rodapé do cartão.
- **Catálogo e estoque:** grave estouro horizontal — o editor `Pedidos · catálogo exibido` ocupava metade do cartão enquanto sua grade interna de categorias/fabricantes tinha largura mínima de 552px, empurrando o conteúdo para fora da tela (barra de rolagem horizontal); cartão informativo alto e vazio ao lado.
- **Backup:** ações misturadas numa única linha, com dois botões de rótulos parecidos e o pacote de contatos sem separação visual.
- **Atendimento Automático:** mantido como estava (Fiori Launchpad, já validado), incluindo a tela Canais WhatsApp com os 4 aparelhos na mesma tela.

## Melhorias propostas e aplicadas
Tudo em um único CSS novo, carregado por último: `coletor-windows-20261231/static/settings-organize.css` (escopo apenas nas abas `general`, `orders`, `catalog` e `backup`; **não** usa `.automatic-fiori-launchpad`, portanto o Atendimento Automático não é afetado).
1. **Geral:** grade de 2 colunas (Ações do painel + WhatsApp 4 / Atualização das telas + Sobre), cartões com altura igual e botões alinhados.
2. **Pedidos e devoluções:** duas colunas com cartões de mesma altura e botões no rodapé.
3. **Catálogo e estoque:** uma coluna em largura total; `Ações do catálogo`, aviso `Catálogo comercial do painel` e `Pedidos · catálogo exibido` empilhados; grade interna do editor em 2 colunas responsivas dentro da largura disponível — **sem rolagem horizontal**.
4. **Backup:** dois blocos claros lado a lado — **Banco comercial completo** (backup recuperável, vendas/clientes, produtos) e **Pacote de vendas e clientes** (pacote recuperável).
5. Responsivo: abaixo de 760px todas as grades voltam para uma coluna.

## Verificação no navegador (login administrativo)
- **Geral:** 2 colunas `341px 341px`, 4 cartões alinhados, `overflow=0`.
- **Pedidos e devoluções:** 2 colunas, cartões 210px/210px na mesma linha, `overflow=0`.
- **Catálogo e estoque:** editor em largura total (692px), grade interna `297px/364px`, `overflow=0`; sem barra horizontal.
- **Backup:** dois blocos de 330px cada, títulos “Banco comercial completo” e “Pacote de vendas e clientes”, `overflow=0`.
- **Atendimento Automático:** todas as 8 funções navegadas (Painel e respostas, Mensagens programadas, Fallbacks e atendimento, Categorias atendidas, Relacionamentos, Produtos exibidos, Testar conversa, Canais WhatsApp) mantêm o frame Fiori, sem títulos duplicados; Canais WhatsApp com 4 aparelhos, `scrollHeight == clientHeight (270)` e contagem “4 canais (WhatsApp 1 a 4)”.
- Erros de console apenas `/favicon.ico` 404 (global do painel); nenhum dado alterado.

## Reversibilidade / arquivos
- Novo: `coletor-windows-20261231/static/settings-organize.css` (link adicionado ao final do `index.html`).
- Backup: `/home/backups/atualpecas/configuracoes-organizacao-20270101/` (`index.html.before/after`, `settings-organize.css`).
- Para reverter: remover o `<link ... settings-organize.css ...>` do `index.html` e excluir o arquivo (ou apenas remover o link).
