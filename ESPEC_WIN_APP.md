# Especificação - Aplicativo Windows para Impressão Térmica WhatsApp 4

## 1. Visão Geral
Aplicativo nativo para Windows 10/11 (64 bits) que:
- Fica na bandeja do sistema (não abre janela principal exceto quando necessário)
- Conecta ao painel Atual Peças usando credenciais administrativas
- Recebe a fila de cupons do WhatsApp 4 e imprime na térmica conectada
- Envia batimento (heartbeat) e confirmação de impressão

## 2. Requisitos de Sistema
| Item | Especificação |
|------|---------------|
| **Sistema Operacional** | Windows 10 64 bits ou Windows 11 64 bits |
| **Arquitetura** | x64 |
| .NET Runtime | .NET 8.x (publicado como `.exe` autocontido) |
| .NET SDK | Opcional — só necessário para build; o `.exe` não precisa de SDK instalado |

## 3. Modos de Conexão com Impressora

### 3.1 Modo USB (impressora instalada no Windows)
- Usa a fila de impressão padrão do Windows
- O driver da térmica deve estar instalado (ECP, Fujitsu, Star, Epson, etc.)
- Seleção na UI: combobox com impressoras instaladas + botão "Atualizar"
- Impressão silenciosa via `System.Drawing.Printing.PrintDocument`

### 3.2 Modo Rede/IP (ESC/POS RAW)
- Conecta diretamente na porta 9100 do endereço IP
- Não precisa de driver Windows; envia comandos de impressão diretos
- Campos na UI:
  - **Host/IP**: ex.: `192.168.1.50`
  - **Porta**: padrão `9100`
  - **Largura**: `58 mm` ou `80 mm` (padrão do cupom)
  - **Vias**: `1` ou `2`

## 4. Fluxo de Login Administrativo

### 4.1 Primeira inicialização / após reiniciar
1. Aplicativo abre automaticamente minimizado na bandeja (ou mostra janela única de login).
2. O usuário digita:
   - **Usuário**: mesmo login do painel operacional Atual Peças
   - **Senha**: mesma senha do painel operacional
3. O app faz `POST /api/print-agent/pair` no painel com credenciais.
4. O painel valida se o usuário tem permissão `settings:manage` (perfil administrador).
5. Em sucesso:
   - Gera um **token de dispositivo** (`secrets.token_urlsafe(32)`) salvo no Windows Credential Manager (D DPAPI DPAPI DPAPI não; o app usa `DataProtectionProvider` do .NET).
   - Salva o `device_id` (UUID 16 chars) e `owner_label` (ex.: "Computador da Loja").
   - Minimiza para a bandeja; ícone muda para verde/conectado.
6. Em falha:
   - Mostra mensagem: "Credenciais inválidas ou sem permissão de administrador."
   - O app permanece rodando, mas funcionalidades de impressão ficam bloqueadas.
   - O usuário pode tentar novamente pelo menu de contexto da bandeja.

### 4.2 Renovação de Lease (heartbeat)
- A cada 180 segundos (PRINTER_LEASE_SECONDS), o app envia `POST /api/print-agent/heartbeat` com o `device_id`.
- O servidor renova `lease_until` por mais 180s.
- Se o app cair ou a rede cair, o lease expira em ~180s e o painel libera o computador.

### 4.3 Logout / Transferência
- No menu de contexto da bandeja: "Sair / Desvincular".
- Envia `POST /api/print-agent/release` com o `device_id`.
- Zera `device_id`, `owner_label`, `token_hash`, `acquired_at`, `lease_until` no banco.
- O próximo computador que fizer login fica com posse exclusiva.

## 5. Fluxo de Impressão de Cupons

### 5.1 ciclo normal
1. O painel (painel operacional) tem a fila `print_agent_queue` com cupons prontos (`issued_at IS NULL`, `payload_snapshot` preenchido).
2. O app Windows, a cada 30 segundos (loop background), consulta:
   - `GET /api/print-agent/printer/windows` → inventário de impressoras + seleção atual.
   - `GET /api/print-agent/native/next` → busca o próximo cupom elegível.
3. Se houver cupom elegível:
   - O app envia `POST /api/print-agent/native/result` com `accepted: true` (se impressão física ocorrer) ou `accepted: false` (se o usuário cancelar/needs review).
   - O painel marca `payload_snapshot.native_state = 'claimed'` ou `spooled`.
4. Se não houver cupom:
   - O app só faz heartbeat e inventário.

### 5.2 Diálogo de confirmação (quando necessário)
- Se a impressora exigir interação do usuário (ex.: corte manual, confirmação de mídia), o app pode abrir uma janela pequena:
  - Título: "Confirmar impressão"
  - Mensagem: "Confirma impressão do cupom {número} em via {CLIENTE/LOJA}?"
  - Botões: "Imprimir" / "Cancelar"
- Essa janela só aparece se a configuração no painel exigir; o padrão é impressão silenciosa.

## 6. Configurações Salvas Localmente (por dispositivo)
Armazenado no Windows Credential Manager / `appSettings.json` na mesma pasta do `.exe`:

| Chave | Tipo | Descrição |
|-------|------|-----------|
| `device_id` | string (UUID) | Identificador único deste computador (gerado no primeiro login). |
| `owner_label` | string | Nome exibido no painel (ex.: "PC Sala 1" ou "Computador da Loja"). |
| `token_hash` | string (sha256) | Hash do token de sessão (nunca a senha em texto puro). |
| `lease_until` | datetime UTC | Quando o lease expira no servidor. |
| `printer_name` | string | Nome da impressora térmica selecionada (última escolha). |
| `printer_port` | string | Porta/endereço: nome USB ou IP:porta. |
| `printer_width` | int | 58 ou 80 (mm). |
| `connection_type` | enum {USB, IP} | Como a impressora está conectada. |
| `last_heartbeat` | datetime | Quando foi o último heartbeat enviado. |

## 7. Inicialização Automática
- Durante a instalação (ou primeira execução), o app oferece "Iniciar com o Windows".
- Cria um atalho em `Shell:Startup` (`%appdata%\Microsoft\Windows\Start Menu\Programs\Startup`).
- Na primeira execução, após login bem-sucedido, o app já abre minimizado e começa o heartbeat imediatamente.

## 8. Tratamento de Erros e Edge Cases
| Situação | Comportamento |
|----------|---------------|
| **Impressora offline** (USB ou rede) | O app detecta via `PrintDocument.IsValid` ou tentativa de conexão IP; exibe ícone amarelo na bandeja + dica: "Impressora offline. Verifique conexão." |
| **Lease expirado** (app caiu, rede caiu) | Após ~180s sem heartbeat, o painel libera o dispositivo. O próximo login toma posse. O app tenta reconectar automaticamente. |
| **Dois apps abertos no mesmo PC** | O segundo login falha com: "Este computador já está com posse da impressora. Use a ação de transferência administrativa no painel." |
| **Senha alterada no painel** | O app detecta falha no heartbeat/login seguinte; solicita novo login com credenciais atuais. |
| **Impressora trocada** | No menu de contexto: "Trocar impressora". Abre a tela de seleção de impressora/novamente. O app envia novo `printer_name`/`port` no próximo heartbeat. |

## 9. Segurança
- **Senha nunca salva**: apenas o `device_id` e `token_hash` ficam no Windows Credential Manager, protegidos pelo DPAPI do Windows (Proteção de Dados do Windows, apenas acessível pelo usuário/serviço que gerou).
- **Login validado**: as credenciais são verificadas no momento do login; não são armazenadas no cliente além do token de dispositivo.
- **Token com tempo de vida**: o `lease_until` garante que, se o computador for roubado ou o usuário sair do cargo, o acesso expira em no máximo 180s após a última queda.
- **Apenas admin**: o login exige perfil de administrador no painel (`settings:manage`). Usuários comuns podem visualizar o status, mas não podem autorizar impressão.

## 10. Instalação e Desinstalação

### 10.1 Instalação (`.exe` portátil)
1. Baixar `AtualPecas_Impressora_Windows_v1.0.0.exe` (autocontido, ~5-8 MB).
2. Executar o arquivo.
3. Na primeira tela: "Iniciar com o Windows?" → Sim/Não.
4. tela de login: usuário/senha do painel operacional.
5. Após login: aparece ícone na bandeja; dupla-clique abre/minimiza para bandeja.
6. Opcional: abrir o painel e clicar em "Tornar este computador servidor de impressão" para vincular.

### 10.2 Desinstalação
- Via "Adicionar ou remover programas" do Windows.
- Ou excluir a pasta e remover o atalho de inicialização manualmente de `Shell:Startup`.
- Usar o menu de contexto da bandeja: "Desinstalar" → oferece remover também o atalho de inicialização.

## 11. Roadmap / Próximas Versões
- [ ] Suporte a múltiplas impressoras por computador (fila paralela).
- [ ] Template personalizável de cupom (via arquivo JSON/HTML).
- [ ] Modo "Modo Pesquisa" — escanear QR code do painel ao invés de login/senha.
- [ ] Relatório de impressões do dia (quantidade, erros, tempo de atividade).
- [ ] Integração com o painel de "manutenção de manutenção" do agente de impressão.

---
*Especificação versão 1.0 — 31/12/2026 — Atual Peças — isolada ao projeto atual-pecas.*

---

## 12. NOTA DE AMBIENTE (31/12/2026)
- O **servidor Docker** (`192.168.0.152`) hospeda o coletor (painel/bot-api/WAHA/BD) — **não tem a impressora fisicamente**.
- O PC de produção com a impressora é **Windows 10** (loja): alvo do aplicativo descrito neste documento.
- No momento da anotação, a impressora **Bematech MP-4200 TH (USB)** está conectada fisicamente ao **PC Ubuntu do proprietário** (host `master-A320`, IP `192.168.0.100`), reconhecida no CUPS como fila `Bematech4200`.
- Para testes imediatos no PC Ubuntu pode ser usado um agente local (CUPS/`lp` ou ESC/POS em `/dev/usb/lp*`); para produção, o app Windows no PC da loja.
- O painel deve suportar configuração dos dois modos de impressão: **USB (fila Windows/CUPS)** e **Rede/IP (host + porta 9100)**, sempre **80 mm**, 2 vias.
- Ver também: `INFRA_COLETOR_IMPRESSAO.md`.


---

## 13. NOTA ADICIONAL — AGENTE DE IA NO UBUNTU DA IMPRESSORA (31/12/2026)
- O agente de IA roda no **PC Ubuntu `master-A320` (192.168.0.100)**, mesma máquina onde a **Bematech MP-4200 TH** está fisicamente conectada:
  - Dispositivo: `/dev/ttyACM0` (serial, 115200 8N1)
  - CUPS: fila `Bematech4200` (Local Raw Printer, padrão do sistema), `lp`/`lpr` disponíveis, CUPS ativo
- Isso permite **testar a impressão automática agora**, antes do app Windows:
  - Opção A: agente local em Python no Ubuntu que consulta o painel (`/api/print-agent/native/next`), imprime via `lp -d Bematech4200` (ou ESC/POS direto no `/dev/ttyACM0`) e confirma via `/api/print-agent/native/result`.
  - Opção B: aguardar o app Windows 10 no PC da loja.
- O servidor Docker (`192.168.0.152`) continua apenas enfileirando cupons; o agente de impressão (Ubuntu ou Windows) é quem imprime fisicamente.


---

## 14. IMPLEMENTAÇÃO ATUAL (31/12/2026) — agente PowerShell com auto-atualização
- Implementado na prática o agente nativo para Windows (v20261231.5), instalado pelo botão **Baixar agente Windows** no painel (ZIP com `INSTALAR.cmd`), com:
  - descoberta automática de impressoras **USB/Serial (COM)** e filas do Windows (marcando a **padrão do Windows**);
  - seleção do computador coletor e da impressora por botão no painel (`Usar como coletor` / `Usar padrão do Windows` / `Pausar impressão`), permitindo trocar de PC sem reinstalar;
  - impressão no layout oficial (2 vias), em processo filho com timeout de 20 s e fallback COM ↔ fila Windows;
  - auto-atualização do script pelo servidor (sem ação manual nos PCs);
  - diagnóstico do dispositivo/fila enviado ao painel.
- O `.exe` autocontido com bandeja/ícone citado nas seções anteriores permanece como evolução opcional; o fluxo operacional atual já usa o agente PowerShell validado fisicamente. Ver `coletor-windows-20261231/DEPLOY_ROLLBACK.md`.
