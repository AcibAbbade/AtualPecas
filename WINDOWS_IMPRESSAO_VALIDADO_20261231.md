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
