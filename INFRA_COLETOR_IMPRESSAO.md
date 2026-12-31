# Infraestrutura do Coletor e Impressão — Anotação do Ambiente (31/12/2026)

## 1. Topologia atual (conforme informado pelo proprietário)

| Componente | Onde está | Observação |
|---|---|---|
| **Servidor Docker** | `192.168.0.152` (wyse1) | Hospeda o coletor: painel (`panel-primary`), `bot-api`, WAHA (`atual-waha-webjs-canais`), banco `atual-pecas-basic-bd-1` |
| **Computador da impressora (produção)** | PC da loja com **Windows 10** | É onde o aplicativo Windows do coletor será instalado e ficará na bandeja |
| **Computador atual do proprietário** | **Ubuntu** — host `master-A320`, IP `192.168.0.100` | Neste momento a impressora está fisicamente conectada neste PC Ubuntu |
| **Impressora** | **Bematech MP-4200 TH** (USB) | No Ubuntu aparece como CUPS: fila `Bematech4200` (padrão do sistema); no Windows usa driver/fila instalada |
| **Conexão da impressora** | USB (física) — no PC Ubuntu atual | Também deve ser suportado modo rede/IP (porta 9100) na configuração do painel |

## 2. Implicações para a solução de impressão automática

1. **Produção:** o app Windows (especificado em `ESPEC_WIN_APP.md`) roda no PC Windows 10 da loja, onde a térmica estará conectada. Impressão silenciosa em 80 mm, 2 vias, via fila do Windows (USB) ou TCP/IP:9100.
2. **Neste momento (teste/desenvolvimento):** a impressora está no Ubuntu (`master-A320`). Para testar impressão automática agora, é necessário um agente local no próprio Ubuntu (CUPS `lp`/ESC-POS em `/dev/usb/lp*`) ou instalar a impressora em rede/IP para acesso de outro PC.
3. **Servidor Docker não tem a impressora fisicamente** — ele apenas recebe e enfileira os cupons (`print_agent_queue`), como já ocorre.
4. **No painel**, a configuração de impressão deve aceitar:
   - **Tipo:** USB/Windows (fila instalada) ou Rede/IP (host, porta 9100, nome, largura 80 mm).
   - **Computador servidor de impressão:** designado pelo administrador (botão "Tornar este computador servidor de impressão").

## 3. Estado no momento da anotação

- Coletor WA4 (sessão `atual-04`, Isabela `5512991350730`): WORKING, rodando no servidor Docker.
- Fila `print_agent_queue`: 47 recebidas, 44 pendentes de vínculo, 0 cupons emitidos.
- Impressora no Ubuntu: CUPS `Bematech4200` — **inativa** (habilitada, sem fila de trabalho no momento).
- Nenhum inventário Windows/`wa4_windows_*` cadastrado ainda.

---
*Anotado em 31/12/2026 conforme informação do proprietário.*
