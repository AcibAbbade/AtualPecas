# Melhorias preventivas do agente de impressão (v20261231.15)

**Data:** 01/01/2027  
**Versão do agente:** `20261231.15` (`AGENT_VERSION` no painel e `$script:AgentVersion` no agente)  
**Escopo:** teste de impressão pelo painel, alerta de coletor offline, polling adaptativo para vários computadores e diagnóstico de pré-requisitos do PC.  
**Backup pré-alteração:** `/home/backups/atualpecas/preventive-20270101/` (`print_agent.py.before`, `windows_collector.py.before`, `print-agent.js.before`, `print-agent-windows.ps1.before`, `app_settings-wa4-before.jsonl`).

## 1. Botão “Testar impressão”
- Cada impressora física listada no cartão do computador coletor (aba **Computador coletor**) ganhou o botão **Testar impressão**.
- O admin confirma e o painel chama `POST /api/print-agent/printer/windows/test-print` com `{station, name, port, kind}`.
- Validações no servidor:
  - somente administrador;
  - computador precisa estar **online** e com o agente na versão atual (`20261231.15`); agente desatualizado é atualizado automaticamente ao reconectar e o teste deve ser repetido;
  - impressora precisa existir no inventário atual, não estar offline e não ser virtual (PDF/XPS/OneNote/Fax etc.);
  - existe apenas **um teste em andamento** por vez (409 se já houver `pending`/`claimed`), com validade de 180 s;
  - o job de teste não cria pedido, não baixa estoque e não altera a fila comercial.
- O pedido de teste é gravado em `app_settings.wa4_windows_test_print_v1` e entregue ao agente da estação correspondente na resposta de `/native/windows` (`test_print`), uma única vez (muda para `claimed`).
- O agente monta o cupom com o mesmo renderizador ESC/POS oficial (2 vias, `ESC t 04`, sem `ESC a`, layout aprovado), em **processo filho isolado** (`Invoke-PrintIsolated`), usando **somente a impressora escolhida** (sem fallback para outra impressora).
- O resultado é devolvido no próximo inventário em `test_print_result` (`{id, station, ok, detail}`), e o painel atualiza o estado para `done` ou `failed`; o cartão mostra o resultado do teste, e o timeout vira `expired`.
- O payload de teste inclui `training=true`, cabeçalho `*** TESTE - SEM VALOR COMERCIAL ***`, pedido `TESTE`, item `TESTE DE IMPRESSAO` e valor `R$ 0,00`.
- O layout oficial do cupom **não foi alterado**: renderizador continua gerando **1365 bytes / SHA-256 `d5758dce4b37b560ec73d5064fbeba27cf8c04b35f40c90f790395ae7be52ae1`** para o vetor oficial (`job183.json`).

## 2. Alerta destacado de coletor offline
- Na aba **Computador coletor**, quando existe coletor ativo selecionado e a estação dele está sem comunicação (ou fora da lista), aparece um alerta vermelho imediatamente abaixo do status:
  - “Coletor sem comunicação — …: os cupons ficam aguardando a reconexão. Pedidos e baixas continuam sendo registrados.”
- O alerta some automaticamente quando a estação fica online; o status superior e o selo `sem comunicação` continuam existindo.
- Quando não há coletor ativo configurado, o alerta orienta escolher uma impressora.

## 3. Polling adaptativo para muitos computadores
- A resposta de `/native/windows` agora inclui `poll_seconds` calculado pelo servidor conforme a quantidade de estações online:
  - até 3 online: **2 s**;
  - 4 a 9 online: **4 s**;
  - 10 a 19 online: **8 s**;
  - 20 ou mais online: **15 s**;
  - estação **selecionada como coletora ativa** permanece em **2 s** (e o laço rápido de `/native/next` continua ~0,4 s).
- O agente v20261231.15 aplica o valor recebido (limitado a 2–30 s) no intervalo ocioso; se a resposta falhar, mantém o último valor.
- O relatório de ambiente técnico passou a ser atualizado por tempo (a cada 60 s), em vez de contar ciclos, evitando crescimento de carga com muitos computadores.
- Teste unitário no container confirmou as faixas: 1/3 → 2 s, 4/9 → 4 s, 10/19 → 8 s, 20 → 15 s, coletor selecionado → 2 s.

## 4. Diagnóstico de pré-requisitos do PC no painel
- O agente v20261231.15 passou a enviar no ambiente três linhas novas:
  - `SYS|ps=<PowerShell>|os=<Windows>|arch=<64bit/32bit>|user=...|machine=...`;
  - `SPOOLER|status=<Running/...>|start=<Automatic/...>`;
  - `TEMP|writable=<True/False>|path=...` (teste real de escrita/leitura/remoção na pasta temporária).
- O backend calcula `checks` para cada estação exibida em `/printer/windows`, com estados `ok`, `warn`, `fail` ou `info`:
  1. comunicação com o painel (online/offline e tempo desde o último contato);
  2. versão do agente (compatível ou atualização automática pendente);
  3. Windows e PowerShell (mínimo 5.1);
  4. serviço Spooler do Windows;
  5. pasta temporária gravável;
  6. impressoras físicas detectadas (USB/Serial, Windows, Rede/IP);
  7. porta USB/Serial (PnP OK, sem erro de dispositivo) e driver quando aplicável;
  8. fila Windows (offline ou trabalhos presos);
  9. impressoras de rede/IP cadastradas (orientação para usar **Testar impressão**);
  10. aviso quando o relatório de ambiente ainda não chegou (agente antigo).
- A UI mostra no cartão um bloco recolhível **Diagnóstico de pré-requisitos (x/y ok)** com a lista e, em outro recolhível, o **Ambiente técnico** bruto. Funciona também com agentes antigos, exibindo avisos até a atualização automática.

## 5. Testes realizados
- `py_compile` local/container OK; `node --check` OK; parser PowerShell OK.
- Saúde do painel após deploy/restart: **HTTP 200 `{"status":"ok","sessions":4}`**.
- Cupom oficial inalterado: 1365 bytes / `d5758dce…`.
- Teste de impressão (estação simulada via `/native/windows`, com token nativo, sem tocar na seleção real):
  - estação fake online com ambiente completo → `checks`: online/agent/PowerShell/Spooler/temp/printers/usb/jobs todos `ok`;
  - `POST /printer/windows/test-print` → `200 pending`;
  - novo `POST` enquanto pendente → `409` (proteção contra duplicidade);
  - `/native/windows` retirou o teste (`claimed`) com payload `training=true` e 2 vias;
  - relatório `ok=true` → `done`; novo teste com `ok=false` → `failed`;
  - após o teste, as chaves `wa4_windows_*` foram restauradas exatamente ao estado anterior (nenhuma estação fake, nenhum teste pendente, seleção `Bematech MP-4200 TH (COM3)` intacta).
- Estação real `DESKTOP-R7R6ECC` continua offline com agente `20261231.12`; o endpoint de teste recusa corretamente (`409`) até o notebook reconectar, auto-atualizar para `.15` e ficar online.
- **Pendente de aceite físico:** quando o notebook voltar, clicar **Testar impressão** nele e confirmar as 2 vias na Bematech (e, depois, na Elgin i9 por rede).

## 6. Rollback
- Código: restaurar os `.before` de `/home/backups/atualpecas/preventive-20270101/` no container do painel (`print_agent.py`, `windows_collector.py`, `static/print-agent.js`, `static/print-agent-windows.ps1`), ajustar `AGENT_VERSION` de volta se necessário, `chown 1000:1000` e reiniciar somente `atual-pecas-basic-panel-primary-1`; conferir `health` 200/4 sessões.
- Dados: remover `wa4_windows_test_print_v1` de `app_settings` se existir; não é necessário alterar a seleção nem as impressoras cadastradas.
- Agentes Windows: o auto-update baixa a versão do servidor; para reverter, manter o `.ps1` anterior no servidor e a versão correspondente em `AGENT_VERSION`.
