# Lições, prevenção e checklist anti-regressão — Coletor Windows / Cupom

**Data:** 31/12/2026  
**Versão final do agente:** `20261231.15`  
**Escopo:** agente Windows (PowerShell) + endpoints nativos do painel + layout/codificação do cupom.

> Este documento existe para que os problemas encontrados em 31/12/2026 **nunca mais aconteçam**.
> Qualquer alteração no agente, no painel ou no cupom deve passar pelo checklist da seção 8.

---

## 1. Regra de ouro de operação (sem script para lojista)
- Cada PC candidato recebe o agente **uma única vez** pelo botão **Baixar agente Windows** no painel (`Agente de impressão → Computador coletor`).
- Trocar de computador coletor = clicar em **Usar como coletor** ou **Usar padrão do Windows** no painel. O agente antigo continua reportando inventário, mas para de retirar cupons; o novo assume imediatamente (validação por `station` + `revision`).
- **Nunca exigir** que usuários da loja abram PowerShell, editem arquivo, executem script de correção ou reinstalem para cada ajuste. Correções futuras chegam por **auto-atualização** (seção 5).
- Botões do painel: **Baixar agente Windows**, **Atualizar computadores**, **Usar como coletor**, **Usar padrão do Windows**, **Pausar impressão**.

## 2. Codificação do cupom (acentuação) — DOIS pontos obrigatórios
A acentuação errada (`Balcão`/`ã`) pode ter **duas causas independentes**. As duas precisam estar corretas:

1. **Leitura da resposta da API no agente (UTF-8 real).**
   - No Windows PowerShell 5.1, `Invoke-WebRequest` pode decodificar JSON sem charset como Latin-1, transformando `Balcão` em mojibake (`BalcÃ£o`) antes de imprimir.
   - **Obrigatório:** o agente lê a resposta como bytes UTF-8 explicitamente (`HttpWebRequest` + `StreamReader(..., Encoding.UTF8)`); a requisição também envia JSON em UTF-8 (`application/json; charset=utf-8`).
   - O agente v20261231.7 usa esse caminho em `ApiCall`.

2. **Página de código da impressora + bytes do texto.**
   - A MP-4200 TH inicia em **CP850**; o cupom é montado em **CP860 (Portuguese)**.
   - **Obrigatório:** enviar `ESC t 04` (`1B 74 04`) no início do corpo de **cada via** (antes de `ESC M 0` + `DC2`) e codificar o texto em CP860.
   - Sem o comando, `ã` (CP860 `0x84`) é interpretada como CP850 (`ä`). O `ç` é `0x87` em ambas, mas a página correta é indispensável para todo o conjunto.
   - Sequência do corpo por via: `ESC t 04` + `ESC M 0` + `DC2` (`0x12`) + linhas em CP860.
   - No título, os comandos de fonte/negrito/tamanho são enviados e o texto é ASCII (`ATUAL PECAS`).

3. **Vetor de teste conhecido (pedido 183 / `cupom_issue_payload.json`):**
   - Antes do CP860/centralização: 1367 bytes, SHA-256 `9f83b64ecd3b5ae9f2deacf3c352d7344b1f6ded8f933c5e55f84139a877d11f`.
   - Depois do CP860 (v20261231.6/7): 1373 bytes, SHA-256 `687789ee1fbfa64732661947f703f000375657b0133a22e074b79c4321f564fd`.
   - Depois do cabeçalho centralizado por hardware (v20261231.14): 1337 bytes, SHA-256 `f0bb87bc892c2cab37e71a83669c1ab5e66996bc3b1e1a84a58674997ac8854a` (v20261231.8); **v20261231.14:** 1349 bytes, SHA-256 `d9ce418e56b332863f8b1213706ae6119c9a178f391f21548e394dca6a772fa0`.
   - **v20261231.14 (sem `ESC a`; cabeçalho centralizado por espaços):** **1365 bytes**, SHA-256 `d5758dce4b37b560ec73d5064fbeba27cf8c04b35f40c90f790395ae7be52ae1`.
   - **v20261231.15 (teste de impressão/diagnóstico/polling adaptativo):** layout inalterado; permanece **1365 bytes**, SHA-256 `d5758dce4b37b560ec73d5064fbeba27cf8c04b35f40c90f790395ae7be52ae1`.
   - O binário NÃO deve conter `1B 61` (`ESC a`); deve conter `1B 74 04` no início de cada via, título `"     ATUAL PECAS\n"` em 2x2 seguido de `\n` (linha em branco) e nome do cliente em CP860 (`Balcão` com `0x84`). Renderizador validado byte a byte contra o Python (`agent_readonly.py`).

## 3. Impressão robusta no Windows (o que já causou falha)
1. **Inventário JSON aninhado (HTTP 422):** funções PowerShell que retornam array com `return ,$out` + `@(...)` geraram `printers: [[...]]`. Corrigido retornando array normal e conferindo o JSON enviado.
2. **AccessViolation na fila do Windows:** `DOC_INFO_1` estava como `class` com `ref`; o correto é **`struct`** com `[StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]` e `ref DOC_INFO_1` em `StartDocPrinter`.
3. **Processo travado na impressão:** chamadas nativas (`OpenPrinter`/`WritePrinter`) podem bloquear; o agente **isola cada tentativa em processo filho** com `WaitForExit(20000)` e mata o filho se estourar o tempo, sem travar o loop/heartbeat.
4. **Fallback automático COM ↔ fila Windows:** candidatos = impressora selecionada + alternativa compatível:
   - seleção `Bematech MP-4200 TH (COM3)` (kind `serial`) → fallback fila `MP-4200 TH` (`Bematech_COM3:`);
   - seleção `MP-4200 TH` (kind `spooler`/padrão) → fallback serial `COM3`;
   - cada tentativa grava o resultado em arquivo temporário e captura `stderr`; o diagnóstico vai ao painel.
5. **Driver Bematech instalado pelo Windows:** o serviço `bematech-usbcom` / porta `Bematech_COM3:` pode assumir o USB; após a instalação foi necessário **um ciclo de desligar/ligar a impressora + reconectar o USB**. Depois disso COM3 e fila padrão funcionaram. O agente tem fallback e diagnóstico para detectar.
6. **Fila presa/cancelada:** sempre confirmar o papel físico; `WritePrinter` retornar OK significa apenas que o spooler aceitou o trabalho, **não** que o papel saiu. O diagnóstico do agente reporta porta, impressora, jobs e eventos; a confirmação real é o papel em 2 vias.

## 4. Layout oficial do cupom (não alterar sem atualizar `PADRAO_CUPOM_OFICIAL.md`)
- Bematech MP-4200 TH, 80 mm, 2 vias (VIA CLIENTE / VIA LOJA), corte parcial entre vias e corte total no fim.
- Início: `GS F9 20 31` + `ESC @` (modo ESC/POS).
- Título **ATUAL PECAS**: Font A, negrito, 2x2, centralizado por **5 espaços** (11 chars + 10 espaços = 21 colunas 2x2), seguido de **uma linha em branco** antes do endereço (v20261231.14).
- **Cabeçalho centralizado por espaços:** endereço (2 linhas), VIA, faixa de teste e PEDIDO em 42 colunas; corpo à esquerda com 2 espaços de margem.
- **NUNCA usar `ESC a` (1B 61) neste firmware/impressora:** gerou dois caracteres/quadradinhos impressos abaixo do título. Centralizar sempre por espaços.
- Corpo: Font A normal, 40 colunas + 2 de margem esquerda = 42; valores à direita na mesma linha do item; sem contadores; sem texto promocional; 3 linhas antes de cada corte.
- Acentos em CP860 com `ESC t 04` em cada via.

## 5. Auto-atualização do agente (não exigir script no PC)
- O servidor mantém `AGENT_VERSION` em `print_agent.py` e `$script:AgentVersion` em `print-agent-windows.ps1` — **sempre iguais**.
- Em `POST /native/windows`, se a versão enviada pelo agente for diferente, o servidor devolve `agent_update` (script novo em gzip+base64).
- O agente grava `agente.new.ps1`, agenda um updater (`Start-Sleep 2; Move-Item ...; inicia VBS/powershell`) e encerra; o updater troca o script e reinicia o agente. `config.json` e `station.txt` são preservados.
- **Fluxo correto de correção:** editar script e `AGENT_VERSION` -> copiar para o container do painel -> reiniciar apenas o painel (com backup/health) -> agentes se atualizam em ~4 s. Nada é feito nos PCs.
- Histórico validado sem ação no notebook: `.2 → .3 → .4 → .5 → .6 → .7`.

## 6. Token nativo e segurança
- Endpoints nativos exigem `Authorization: Bearer <token>`; o proxy administrativo encaminha Authorization **somente** para `api/print-agent/native/{windows,next,result}`.
- Token no container: `/run/secrets/native-printer-token` (dono 1000:1000, modo 600); cópia no host: `/home/master/projetos/AtualPecas/stack/secrets/native-printer-token`. **Nunca imprimir o valor em logs/documentos.**
- Se o container do painel for recriado, recriar o arquivo do token a partir da cópia do host (procedimento em `DEPLOY_ROLLBACK.md`).
- `x-printer-device`/`x-printer-lease` não passam pelo proxy; não voltar a depender deles para o agente externo.

## 7. Diagnóstico no painel
- `diagnostics`: último resultado (`OK: cupom ... impresso em serial/spooler ...` ou `ERRO impressao ...`).
- `environment`: `PORTNAMES`, `PNP` (Status/ConfigManagerErrorCode/serviço), `DRV` (provider/versão/inf), `PRN` (driver/porta/default/offline/status), `JOB` (fila), `EVT` (eventos de impressão quando acessíveis).
- `agent_version` e `online` por estação; estação selecionada/revisão; botão Atualizar computadores.

## 8. Checklist anti-regressão (obrigatório antes de considerar pronto)
- [ ] `parse` do `.ps1` OK em PowerShell (parser) e `py_compile`/`node --check` OK.
- [ ] Cabeçalho centralizado por espaços (sem `ESC a`): título 2x2 com 5 espaços + linha em branco; endereço/VIA/PEDIDO centralizados em 42 colunas; conferir que NÃO há quadradinhos abaixo do título.
- [ ] Renderizador do agente gerando o vetor de teste com SHA-256 e tamanho esperados (seção 2.3); contém `ESC t 04` em cada via e `Balcão` em CP860.
- [ ] `ApiCall` lê resposta UTF-8 explicitamente (nunca `Invoke-WebRequest.Content` sem charset no PS 5.1).
- [ ] Teste de fila com backup: pedido 183 (ou treino) sai em **2 vias físicas**, conferindo `Balcão`, valores, cortes e título; **não** aceitar apenas `spooled` sem papel.
- [ ] Restaurar banco após o teste (metadata do pedido, fila id=3, `print_agent_queue_events` > max, `audit_events` nativos > timestamp) e verificar igualdade com backup.
- [ ] Manter seleção/cadastro do coletor; testar botões Usar como coletor, Usar padrão do Windows e Pausar.
- [ ] Se trocar versão: subir `AGENT_VERSION` e `$script:AgentVersion` juntos; confirmar que o notebook atualizou sozinho (`version` no painel) e que estação/config foram preservadas.
- [ ] Testar troca de computador (quando houver segundo PC): agente antigo para de retirar cupons (409 silencioso), novo imprime.
- [ ] Health check do painel `200` e 4 sessões após restart; nenhuma outra stack tocada.
- [ ] Documentar no Git/GitHub e reconciliar remoto; copiar cópia para servidor/backups.

## 9. Rollback e backups
- Código original do painel: `/home/backups/atualpecas/coletor-windows-panel-20261231/*.before`.
- Fontes atuais versionados: `coletor-windows-20261231/` neste repositório e `/home/backups/atualpecas/coletor-windows-panel-20261231/final/` no servidor.
- Procedimento de rollback e restauração do token: `coletor-windows-20261231/DEPLOY_ROLLBACK.md`.
- Rollback nos PCs: apagar `%LOCALAPPDATA%\AtualPecas\Agente` e `AtualPecasAgente.vbs` da pasta Iniciar.

## 10. Pendências opcionais (não bloqueiam a operação)
- `.exe` autocontido com ícone na bandeja (ESPEC_WIN_APP.md) — opcional; o agente PowerShell com Startup já opera.
- Numeração global do pedido letra+4 dígitos — aguarda definição do proprietário.
- Revisão dos itens WA4 “Conferir lista”.
