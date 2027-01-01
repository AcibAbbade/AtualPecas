# Impressão Validada no Windows — Bematech MP-4200 TH (31/12/2026)

## Ambiente
- Host: notebook Windows 10 Pro 19045 (x64), IP local `192.168.1.116`.
- Impressora: **Bematech MP-4200 TH** conectada via USB.
- Porta no Windows: **COM3** (USB serial virtual da Bematech — aparece em `Win32_PnPEntity` como dispositivo COM).
- Parâmetros seriais: **COM3, 115200 baud, 8N1, sem handshake/paridade**.
- `DtrEnable = True` e `RtsEnable = True` no `System.IO.Ports.SerialPort` (PowerShell 5.1 / .NET Framework).

## Testes realizados
1. Teste curto `TESTE BEMATECH` + corte → **imprimiu**.
2. Cupom oficial completo enviado pela COM3: bytes exatos de `cupom_issue.bin` (pedido 183, 2 vias), 1367 bytes:
   - modo ESC/POS (`GS F9 20 31` + `ESC @`),
   - título **ATUAL PECAS** 2x2 negrito centralizado,
   - corpo Font A normal 40+2 colunas, itens/valores na mesma linha,
   - **2 tiras** (VIA CLIENTE + VIA LOJA) com corte parcial entre vias e corte total no fim → **OK**.
- Observação: o cupom impresso é a cópia de validação aprovada; nenhuma alteração foi feita no banco/fila do servidor.

## Scripts locais (Ubuntu / referência)
- `/home/master/atual-pecas-print-agent-20261231/bema_test2.ps1`: diagnóstico/teste COM3 (DTR True/False).
- `/home/master/atual-pecas-print-agent-20261231/enviar_cupom.ps1`: envia o cupom oficial (gzip+base64) para COM3.
- Os comandos foram executados no notebook via `powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand ...`.

## Próximo passo (agente automático)
- O agente automático precisa autenticar no painel para consumir a fila. Estado atual: o proxy administrativo remove `x-printer-device`/`x-printer-lease`; os endpoints nativos (`/api/print-agent/native/*`) exigem `Authorization: Bearer` com o segredo `/run/secrets/native-printer-token`, que **não existe no container do painel**.
- Pendente de autorização expressa do proprietário (R-40): provisionar o token nativo no painel (procedimento reversível) ou autorizar repasse dos headers de lease pelo proxy; depois implantar o agente Windows (COM3) com layout oficial.


## Resultado final — agente nativo e seleção pelo painel (31/12/2026)
- Agente Windows atual: **v20261231.15** em `%LOCALAPPDATA%\AtualPecas\Agente` (instalado pelo botão **Baixar agente Windows**; auto-atualização validada de .2→.3→.4→.5→.6→.7→.8→.9→.10→.11→.12→.14→.15 sem ação no PC; notebook ficou offline antes de aplicar .15).
- Painel **Agente de impressão → Computador coletor**: lista o computador `DESKTOP-R7R6ECC` (station `57a140bc-4820-43fe-ac71-b8f34ca52ab9`) e reconhece:
  - `MP-4200 TH` — porta `Bematech_COM3:` — **Padrão do Windows** (driver Bematech 4.0.1.36025 / serviço `bematech-usbcom`);
  - `Bematech MP-4200 TH (COM3)` — USB / Serial (`USB\VID_0B1B&PID_0003`, COM3 115200 8N1).
- Botões: **Usar como coletor**, **Usar padrão do Windows**, **Atualizar computadores**, **Pausar impressão**, **Baixar agente Windows**.
- Testes fim-a-fim do pedido 183 (fila id=3) pelo fluxo nativo (`/native/next` → impressão → `/native/result`):
  1. via **COM3 serial** → `spooled`, 2 vias confirmadas fisicamente;
  2. via **impressora padrão do Windows** (`mode=default`) → `spooled`, 2 vias confirmadas fisicamente.
- Após cada teste o banco foi restaurado (metadata do pedido 183, fila id=3 sem snapshot/issued, eventos > 175 e audit events nativos removidos); a configuração do coletor foi mantida (seleção atual: `manual` em `Bematech MP-4200 TH (COM3)`).
- Observação operacional: após o Windows instalar o driver Bematech, foi necessário um ciclo de desligar/ligar a impressora + reconectar USB uma vez; depois disso tanto COM3 quanto a fila padrão funcionaram. O agente isola a impressão em processo filho (timeout 20 s), registra diagnóstico no painel e faz fallback COM ↔ fila do Windows.
- Token nativo habilitado em `/run/secrets/native-printer-token` (cópia no host em `/home/master/projetos/AtualPecas/stack/secrets/native-printer-token`); se o container do painel for recriado, recriar o arquivo conforme `coletor-windows-20261231/DEPLOY_ROLLBACK.md`.


## Correção de acentuação (v20261231.6)
- Sintoma: letras como `ã` em `Balcão` saíam estranhas porque a impressora permanecia em **CP850** enquanto o cupom era codificado em **CP860**.
- Correção: comando **`ESC t 04`** (seleciona CP860) incluído no início do corpo de cada via (antes de `ESC M 0` + `DC2`), mantendo o texto em CP860.
- Publicado como agente **v20261231.6**; auto-atualização aplicada no notebook sem ação manual; cupom do pedido 183 (`Consumidor Balcão WA4`) impresso em 2 vias pela COM3 para conferência.


## Correção definitiva de acentuação/UTF-8 (v20261231.7)
- Além do `ESC t 04` (CP860, v20261231.6), o agente passou a ler a resposta JSON da API como **UTF-8 explícito** (`HttpWebRequest` + `StreamReader` UTF-8), evitando mojibake do PowerShell 5.1 (`Balcão` → `BalcÃ£o`) antes da codificação.
- Requisições do agente também enviam JSON em UTF-8 (`application/json; charset=utf-8`).
- Teste do pedido 183 (`Consumidor Balcão WA4`) impresso em 2 vias pela COM3 na v20261231.7.
- Vetor de bytes com CP860: 1373 bytes, SHA-256 `687789ee1fbfa64732661947f703f000375657b0133a22e074b79c4321f564fd`; contém `1B 74 04` em cada via e `ã` = `0x84` (CP860).
- Consolidado em `coletor-windows-20261231/LICOES_E_PREVENCAO.md` (checklist anti-regressão).


## Cabeçalho centralizado (v20261231.14)
- Título, endereço, VIA, faixa de teste e PEDIDO passaram a usar centralização por hardware (`ESC a 1` / `1B 61 01`) e reset `ESC a 0` após cada linha; o corpo continua à esquerda com 2 espaços de margem.
- Vetor de teste do pedido 183 (v20261231.14): **1337 bytes**, SHA-256 `f0bb87bc892c2cab37e71a83669c1ab5e66996bc3b1e1a84a58674997ac8854a`; agente atualizado automaticamente e cupom impresso em 2 vias pela COM3.


## Título centralizado + linha em branco (v20261231.14)
- Título `ATUAL PECAS` em 2x2 com **5 espaços à esquerda** (11 caracteres + 10 espaços = 21 colunas 2x2 ⇒ centro exato) e **uma linha em branco** antes do endereço.
- Vetor do pedido 183: **1349 bytes**, SHA-256 `d9ce418e56b332863f8b1213706ae6119c9a178f391f21548e394dca6a772fa0`; impresso pela COM3 após auto-atualização.


## Sem ESC a / cabeçalho por espaços (v20261231.14)
- Os comandos `ESC a` (`1B 61`) causaram dois quadradinhos impressos abaixo do título neste firmware; foram **removidos totalmente**.
- Todo o cabeçalho agora é centralizado por espaços em 42 colunas; título 2x2 com 5 espaços + linha em branco (`\n`) antes do endereço.
- Vetor pedido 183: **1365 bytes**, SHA-256 `d5758dce4b37b560ec73d5064fbeba27cf8c04b35f40c90f790395ae7be52ae1`; impresso pela COM3 após auto-atualização.


## Velocidade (v20261231.14)
- Loop do WhatsApp 4 no painel: 0,5 s quando conectado.
- Agente Windows: polling rápido de `/native/next` (~0,4 s) enquanto é o coletor ativo; inventário a cada ~1,5–2 s; espera pós-escrita serial reduzida para 0,5 s.
- Repetição de pedido idêntico permitida apenas para o admin 666 (cada novo `message_id` gera novo pedido/estoque cancelável); proteção de lista repetida mantida para vendedoras normais.
- Testes reais: pedidos 193 e 194 (Eduardo Teodoro) impressos em 2 vias; parser flexível para cabeçalhos `... do CLIENTE recebido e organizado:` e disponibilidade case-insensitive/NULL.

## Melhorias preventivas (v20261231.15 — 01/01/2027)
- Botão **Testar impressão** por impressora (cupom TESTE 2 vias, sem pedido/estoque), alerta de coletor offline, polling adaptativo e diagnóstico de pré-requisitos no cartão do computador.
- Testes de servidor/UI/agente concluídos; layout oficial continua **1365 bytes / SHA-256 `d5758dce…`**.
- **Pendente de aceite físico no notebook:** ele está offline desde ~00:10 UTC de 01/01/2027; ao reconectar, auto-atualiza para `.15`, executa a varredura TCP 9100 enfileirada e permite testar a Bematech e a Elgin i9. Ver `MELHORIAS_PREVENTIVAS_20270101.md`.
