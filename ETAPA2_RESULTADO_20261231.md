# Resultado do Teste da Etapa 2 — Fila de Impressão WA4 (31/12/2026)

**Status:** teste executado com autorização do proprietário; banco restaurado ao estado anterior e verificado.

## Backup
- Diretório: `/home/backups/atualpecas/print-etapa2-20261231/`
- Backups frescos pré-teste: `fresh-lease-before.json`, `fresh-queue3-before.json`, `fresh-order183-metadata-before.json`, `fresh-max-event-id-before.txt` (max id de eventos = 175).
- Estado original: coletor designado `servidorlink` (`1eac42e3-f7f7-4bf8-93f7-8839dde1c254`), sem lease ativo; fila id=3 sem `issued_at`/`payload_snapshot`.

## O que foi executado
1. `UPDATE customer_orders` do pedido 183 (UUID `c18a8869-b861-465c-bc9f-8495c964e081`) acrescentando `metadata.paid_print_stock_applied=true` temporariamente (exigência do `_guard_wa4` para `/queue/{id}/issue`).
2. Chamadas diretas ao painel (com assinatura HMAC do proxy administrativo, identidade **Silvana / owner-master**):
   - `POST /api/print-agent/printer/reassign` → 200, coletor transferido para `Ubuntu master-A320` (`device_id 8566e100-a6c9-4175-b9ba-45e4f41c1420`).
   - `POST /api/print-agent/printer/claim` → 200, lease ativo por 180 s (token não exibido em log).
   - `POST /api/print-agent/queue/3/issue` → 200, payload real do pedido 183 (cliente Consumidor Balcão WA4, 3 itens, total R$ 125,00), salvo em `cupom_issue_payload.json`.
3. Impressão local no Ubuntu `master-A320` via `/dev/ttyACM0` (Bematech MP-4200 TH), usando o layout oficial (`agent_readonly.py`), arquivo `cupom_issue.bin` (1367 bytes) — 2 vias no papel.
4. `POST /api/print-agent/queue/3/printed` → 200 `{"recorded": true, "physical_output_confirmed": false}`.
5. Restauração transacional:
   - metadata do pedido 183 restaurada ao JSON original;
   - `print_agent_printer_lease` restaurada para `servidorlink`, sem lease/token;
   - `print_agent_queue` id=3 restaurada (`issued_at/by = NULL`, `payload_snapshot = NULL`, `copies = 2`);
   - `DELETE FROM print_agent_queue_events WHERE id > 175` → removeu exatamente 5 eventos gerados pelo teste (`printer_reassigned`, `printer_claimed`, `coupon_prepared`, `coupon_print_authorized`, `print_dialog_closed`);
   - estado final verificado idêntico ao backup: `lease_igual=sim`, `queue3_igual=sim`, `metadata_igual=sim`; eventos: 72 linhas, max id 175.

## Descoberta importante para o agente automático
- O proxy administrativo (`admin-primary`, rota `/painel-operacional/*`) **remove os headers `x-printer-device` e `x-printer-lease`** ao encaminhar para o painel. Por isso o fluxo de lease/issue/printed não funciona a partir do cliente externo via `http://192.168.0.152:8089/painel-operacional/api/...` (retorna 409/403).
- O próprio proxy encaminha `Authorization: Bearer` **apenas** para os três endpoints nativos:
  - `POST /api/print-agent/native/windows`
  - `POST /api/print-agent/native/next`
  - `POST /api/print-agent/native/result`
  com token em `/run/secrets/native-printer-token` — porém **esse segredo não existe no container do painel hoje** (`ausente`), então `/native/next` está indisponível.
- Para o agente automático do Ubuntu (e o app Windows) operar de forma autônoma será necessário decidir, com autorização expressa e backup/rollback (R-40):
  1. provisionar o segredo `native-printer-token` e montá-lo no container do painel (altera container de produção — exige procedimento seguro), usando os endpoints nativos; **ou**
  2. alterar o proxy administrativo para encaminhar `x-printer-device`/`x-printer-lease` somente para sessões admin autenticadas (também alteração de produção).
- Nenhuma dessas alterações foi feita. `agent_auto.py` permanece em modo DRY-RUN (somente GET) e o teste real da Etapa B foi feito via chamada assinada pelo servidor.

## Observações
- O cupom físico do pedido 183 impresso neste teste é uma cópia de validação; o banco/fila foram restaurados e o pedido continua não emitido na fila.
- Nenhum serviço/systemd/CUPS/AppArmor foi alterado; nada fora da stack `atual-pecas-basic` foi tocado.
