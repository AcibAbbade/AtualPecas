# Compromisso — implantação da impressão USB no coletor sem risco ao restante do sistema

**Data:** 31/12/2026  
**Solicitante:** proprietário  
**Escopo:** evolução do coletor WhatsApp 4 para impressão automática USB (Bematech MP-4200 TH) e configuração de impressora.

## Promessa registrada

Ao dar sequência à solução de impressão USB no coletor, **nenhuma alteração será feita que ofereça risco ao restante do sistema**. O trabalho ficará isolado ao coletor/impressão, com backup, rollback e testes antes de qualquer aplicação.

## O que NÃO será alterado (proibido)

- `bot-api` e seus módulos: `waha.py`, `atendimento.py`, `atual_estilo.py`, `atual_saudacoes.py`, `audacao_p0.py`, `pending_human_runtime.py`, `main.py` e afins.
- Sessões WAHA (`atual`, `atual-02`, `atual-03`, `atual-04`), webhooks, pareamento QR e roteamento de canais.
- Regras de saudação, campanha promocional, rodapé permanente e human gate.
- Estrutura e dados de tabelas existentes (nenhum `DROP`, `ALTER` destrutivo ou migração que altere comportamento de pedidos/clientes).
- Painel global: autenticação, permissões, telas de pedidos, estoque, financeiro, catálogo.
- Outros projetos/clientes (ponto7, servmil, abbade) — isolamento absoluto.

## O que será alterado (somente coletor/impressão, isolado)

- `print_agent.py` (rotas e lógica do coletor/impressão).
- Configurações novas e **aditivas** em `app_settings` (ex.: tipo de impressora, host/IP, porta, nome, largura 80 mm) ou campos aditivos no `print_agent_settings` existente.
- Tela do coletor no painel (`print-agent.js` / seção de configuração do WhatsApp 4), somente o necessário.
- Novo agente local de impressão no Ubuntu (`master-A320`), em arquivo novo e serviço separado (systemd opcional), que apenas consulta a fila do coletor e imprime via CUPS `Bematech4200` / ESC-POS `/dev/ttyACM0`.
- Nada além disso.

## Salvaguardas obrigatórias em cada etapa

1. Backup dos arquivos alterados em `/home/backups/atualpecas/code/` (prefixo com data).
2. Backup do estado do banco quando houver qualquer objeto novo (dump antes).
3. Plano de rollback em 1 comando, testado.
4. Alterações versionadas no Git e enviadas ao GitHub (reconciliação obrigatória).
5. Testes apenas com mensagens/remetentes de teste; sem disparar mensagens a clientes reais.
6. Não reiniciar `bot-api`/WAHA se a mudança não exigir; se exigir, autorização explícita antes.
7. Após qualquer aplicação: health do painel + teste de resposta do bot (3 sessões) + logs limpos; qualquer sinal de falha → reverter imediatamente.
8. Em qualquer dúvida sobre risco: **parar e perguntar ao proprietário antes**.

## Observação de transparência

Nenhuma alteração em produção tem risco absoluto zero; o compromisso é usar somente mudanças isoladas, reversíveis, testadas e com rollback pronto — e não tocar em nada fora do coletor/impressão.
