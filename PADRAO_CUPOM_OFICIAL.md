# PADRÃO OFICIAL DO CUPOM — ATUAL PEÇAS (v1.0)

**Data de aprovação:** 31/12/2026  
**Status:** VIGENTE — layout oficial aprovado pelo proprietário.  
**Escopo:** cupom do coletor WhatsApp 4 (pedidos WA4 e pedidos do painel), 80 mm, 2 vias.

> **NUNCA alterar este padrão sem atualizar este documento e testar a impressão.**
> Este arquivo é a fonte de verdade do layout e das configurações do cupom.

---

## 1. Impressora e transporte

| Item | Configuração |
|---|---|
| Modelo | **Bematech MP-4200 TH** (USB) |
| Dispositivo Linux | `/dev/ttyACM0` (USB CDC ACM) |
| Serial | 115200 baud, 8 bits, sem paridade, sem fluxo (8N1) |
| Impressão | **Gravação direta ESC/POS** em `/dev/ttyACM0` (via `termios` em Python) |
| Observação CUPS | Fila CUPS `Bematech4200` existe, mas o backend é bloqueado pelo **AppArmor** (`profile=/usr/sbin/cupsd` nega `/dev/ttyACM0`). Não alterar CUPS/AppArmor — usar envio direto serial. |
| Papel | Bobina térmica **80 mm** |
| Vias | **2 vias**: VIA CLIENTE e VIA LOJA |

## 2. Modo de linguagem ESC/POS

A MP-4200 TH tem dupla linguagem. O cupom inicia forçando ESC/POS em modo temporário:

```
GS F9 20 31   (1D F9 20 31)  → seleciona modo ESC/POS
ESC @         (1B 40)        → inicializa impressora
```

Sem esse comando os comandos de tamanho de fonte (`GS !`) não funcionam.

## 3. Fontes e comandos ESC/POS usados

| Elemento | Fonte / comando | Detalhe |
|---|---|---|
| **Título ATUAL PECAS** | Font A clássica + **negrito** + **2x2** + centralizado por espaços | `ESC a 0`, `ESC M 0`, `ESC E 1`, `GS ! 0x11`, **5 espaços + `ATUAL PECAS`** (11 chars + 10 espaços = 21 colunas 2x2), depois `GS ! 0x00`, `ESC E 0`, `ESC a 0`, **uma linha em branco `\n`** antes do endereço |
| **Corpo do cupom** | **Font A normal (fonte comercial clássica) + CP860** | `ESC t 04` seleciona **CP860 (Portuguese)**, `ESC M 0`, `DC2` (`0x12`) cancela condensado; texto codificado em **CP860** (sem isso a impressora fica em CP850 e `ã`/`ç` saem trocados) |
| Largura do corpo | **40 colunas + 2 espaços de margem esquerda = 42 posições** | 42 colunas cabem com folga em 80 mm na Font A normal |
| Centralização | **Por espaços, sem `ESC a`** | Cabeçalho (endereço, `VIA`, faixa de teste e `PEDIDO`) centralizado por espaços em 42 colunas; título 2x2 com 5 espaços (21 colunas) + linha em branco; corpo à esquerda com margem fixa de 2 espaços. **Não usar `ESC a`**: no firmware desta MP-4200 TH ele gerou dois quadradinhos impressos abaixo do título |
| Valores | Alinhados à direita na coluna 40 (do conteúdo) | item e valor **sempre na mesma linha** |
| Corte entre vias | **Corte parcial** `GS V 1` (1D 56 01) | deixa pequeno ponto unido |
| Corte no final | **Corte total** `GS V 0` (1D 56 00) | separa da bobina |
| Espaço antes do corte | **3 linhas em branco** (`\n\n\n`) | no fim de cada via, antes de cada corte |

> **Histórico importante:** comandos testados que NÃO funcionam / travaram a MP-4200 TH neste firmware:
> - `GS V 0/1` no modo ESC/Bema (antes do switch ESC/POS) — travava/saía só uma via.
> - `ESC !` (modo ESC/Bema/ESC/POS testado) — travou/não imprimiu.
> - `ESC W`, `GS w`, `ESC i` (no lugar de corte ESC/POS) — não usar.
> - Corte correto no modo atual (ESC/POS ativo): **`GS V 1` (parcial) / `GS V 0` (total)**.
> - Tamanho de fonte correto: **`GS ! n`** com `n=0x11` (2x2) apenas com o modo ESC/POS ativado via `GS F9 20 31`.
> - Fonte condensada (Font B / `ESC M 1` ou `SI 0x0F`) foi testada mas o padrão aprovado é **Font A normal** com 40+2 colunas.
- **Acentuação (dois pontos obrigatórios):**
  1. A impressora inicia em CP850; o cupom precisa enviar `ESC t 04` (CP860) no início do corpo de **cada via** e codificar o texto em CP860. Sem isso, `Balcão`/`ã` saem trocados.
  2. O agente deve ler o JSON da API como **UTF-8 explícito** (no Windows PowerShell 5.1, `Invoke-WebRequest` pode decodificar JSON sem charset como Latin-1 e gerar mojibake antes de codificar). O agente v20261231.7 usa `HttpWebRequest` + `StreamReader` UTF-8.
  - **v20261231.10 (versão atual — sem `ESC a`; cabeçalho por espaços; título 5 espaços + linha em branco):** **1365 bytes**, SHA-256 `d5758dce4b37b560ec73d5064fbeba27cf8c04b35f40c90f790395ae7be52ae1`. O binário NÃO contém `1B 61` (`ESC a`).

## 4. Estrutura oficial do cupom (linha a linha)

```
[linha 1]       ATUAL PECAS                              ← título 2x2 negrito, 5 espaços (centralizado em 21 colunas)
[linha 2]                                                ← uma linha em branco
[linha 3]  Rua Quinze de Novembro, 377 - Centro          ← centralizado por espaços (42 colunas)
[linha 4]  Sao Jose dos Campos/SP CEP 12210-070          ← centralizado por espaços (42 colunas)
[linha 5]  VIA CLIENTE                                   ← centralizado por espaços (2ª via: VIA LOJA)
[linha 6]  ----------------------------------------      ← 40 traços
[linha 7]  PEDIDO <número do pedido>                     ← centralizado por espaços
[linha 7]  Data: <dd/mm/aaaa hh:mm>
[linha 8]  Cliente: <nome do cliente>
[linha 9]  ----------------------------------------
[linha 10] ITENS
[linha 11+] <qtd>x <nome do item>        R$ <valor do item>   ← SEM contador; valor à direita
...
[linha N]  ----------------------------------------
[linha N+1] TOTAL                            R$ <total>
[linha N+2] ----------------------------------------
[linha N+3] Vendedora: <nome ou "Nao informada">
[linha N+4] Pagamento: <forma>
[linha N+5] Tipo pedido: <Online / Balcao / Origem nao informada>
[3 linhas em branco]
✂ corte parcial (entre vias) / corte total (fim)
```

### Regras de conteúdo
- **NÃO imprimir** texto promocional/rodapé do bot no cupom (promoção é só nas respostas do bot).
- **NÃO numerar** os itens (sem `1.`, `2.`).
- Item e valor **nunca em linhas diferentes**: se o nome for longo, quebra o **nome** mantendo o valor na última linha; reduza a largura/layout se necessário.
- Quantidade formatada sem `.0` (ex.: `1x`, não `1.0x`).
- Para treino (`training=true`): inserir entre o endereço e PEDIDO:
  ```
  ----------------------------------------
  *** TESTE - SEM VALOR COMERCIAL ***
  ----------------------------------------
  ```
- **Pagamento** (mapeamento):
  - `pix` → `Pix`
  - `dinheiro` → `Dinheiro`
  - `credito` → `Credito`
  - `nao_informado` → `Pago - meio nao informado`
  - vazio/None → `A confirmar`
- **Tipo pedido** (origem):
  - `whatsapp` → `Online`
  - `presencial` → `Balcao`
  - outro → `Origem nao informada`
- Campos padrão: `PEDIDO` usa `order_number`; `Cliente` usa `customer_name_snapshot`; `Data` usa `requested_at` convertido para America/Sao_Paulo (format `dd/mm/yyyy hh:mm`).
- `Vendedora` usa `seller_name` (se ausente: `Nao informada`).

### Exemplo real aprovado (pedido 183 — layout v20261231.10)
```
          ATUAL PECAS              ← 2x2, 5 espaços (21 colunas), negrito
                                   ← 1 linha em branco
   Rua Quinze de Novembro, 377 - Centro       ← centralizado por espaços (42 col.)
   Sao Jose dos Campos/SP CEP 12210-070       ← centralizado por espaços
               VIA CLIENTE                    ← centralizado; 2ª via: VIA LOJA
  ----------------------------------------
                PEDIDO 183                    ← centralizado por espaços
  Data: 29/12/2026 18:38
  Cliente: Consumidor Balcão WA4
  ----------------------------------------
  ITENS
  1x Cabo Kaidi tipo C 3M         R$ 12,00
  1x Frontal A21s china com aro   R$ 65,00
  1x Frontal MT E13 china sem aro R$ 48,00
  ----------------------------------------
  TOTAL                          R$ 125,00
  ----------------------------------------
  Vendedora: Nao informada
  Pagamento: Pago - meio nao informado
  Tipo pedido: Online
  (3 linhas em branco)
  ✂ corte parcial (entre vias) / corte total (fim)
```
> Não usar `ESC a` (`1B 61`): gerou dois quadradinhos abaixo do título nesta MP-4200 TH.

## 5. Implementação (arquivos locais)

Diretório isolado: `/home/master/atual-pecas-print-agent-20261231/`

| Arquivo | Função |
|---|---|
| `agent_readonly.py` | Login no painel (GET somente leitura da fila) + renderização/impressão do cupom (funções `render_coupon`, `montar_bytes`, `enviar_direto`) |
| `agent_order_readonly.py` | Lê um pedido real via `GET /painel-operacional/api/orders/{uuid}` e imprime o cupom (não altera banco) |
| `test_print.py` | Cupom de teste fixo com 2 vias |
| `NOTES.md` | Histórico técnico dos testes (corte, fonte, etc.) |
| `ROLLBACK.md` | Como desfazer o teste local |

### Como imprimir um teste (sem alterar nada no servidor)
```bash
# Cupom de treino da fila (somente leitura)
PANEL_BASE_URL=http://192.168.0.152:8089 PANEL_USER=SILVANA PANEL_PASS=SILVANA \
  python3 /home/master/atual-pecas-print-agent-20261231/agent_readonly.py

# Cupom de um pedido real (somente leitura)
PANEL_USER=SILVANA PANEL_PASS=SILVANA \
  python3 /home/master/atual-pecas-print-agent-20261231/agent_order_readonly.py <order_uuid>

# Só gerar o arquivo, sem imprimir
... --dry-run
```

### Comandos ESC/POS exatos do layout (referência rápida)
```
Início:            GS F9 20 31  +  ESC @
Corpo:             ESC t 04 (CP860)  +  ESC M 0  +  DC2 (0x12)  + texto com \n (cp860)
Título:            ESC a 0 + ESC M 0 + ESC E 1 + GS ! 0x11 + "     ATUAL PECAS\n"
                   + GS ! 0x00 + ESC E 0 + ESC a 0 + "\n" (linha em branco)
Cabeçalho:         espaços (centralização em 42 colunas) + texto (endereço/VIA/PEDIDO) + "\n"
Corte parcial:     GS V 1 (1D 56 01)
Corte total:       GS V 0 (1D 56 00)
```

## 6. Regras de ouro / proibições

1. **Não alterar o layout sem atualizar este documento** e sem novo teste impresso.
2. **Não usar comandos não validados** (`ESC !`, `ESC W`, `GS w`, `GS V` no modo ESC/Bema, etc.) — podem travar a impressora.
3. **Não alterar CUPS/AppArmor/servidor/bot** para ajustar impressão — o agente é local e somente leitura.
4. **Cupom não leva propaganda** — promoção/rodapé somente nas respostas do bot.
5. **Valor sempre na mesma linha do item**; largura do corpo 40 colunas + 2 de margem.
6. Testes de impressão usam item de treino ou leitura de pedido (`GET`), **sem gravar** no banco/fila.
7. Qualquer dúvida ou risco: **parar e perguntar ao proprietário** (CONTRATO-AGENTES / R-40).

## 7. Pendências relacionadas (fora do layout aprovado)

- **Numeração do pedido** no formato **letra + 4 dígitos** em todo o sistema (aguardando definição da letra e regra para pedidos existentes).
- **Etapa 2** do fluxo da fila (`lease` → `/queue/{id}/issue` → `/printed`) — somente com autorização expressa, backup e restauração das tabelas `print_agent_printer_lease`, `print_agent_queue`, `print_agent_queue_events`.
- **Agente automático Ubuntu** (consumir fila periodicamente) e **app Windows** no PC Windows 10 da loja — devem reproduzir exatamente este layout/comandos.

---
*Documento oficial do padrão do cupom — gerado em 31/12/2026. Guardar junto à documentação do projeto no GitHub.*
