# Especificação do Layout do Cupom (aprovado em 31/12/2026)

## Impressora / modo
- Bematech MP-4200 TH, USB, `/dev/ttyACM0` (115200 8N1), impressão direta ESC/POS.
- Modo ESC/POS ativado no início: `GS F9 20 31` + `ESC @`.
- Papel 80 mm; 2 vias (VIA CLIENTE e VIA LOJA).
- Corte parcial (`GS V 1`) entre as vias e corte total (`GS V 0`) no final.
- 3 linhas em branco no final do rodapé antes de cada corte.

## Fontes
- Título **ATUAL PECAS**: Font A clássica, negrito (`ESC E 1`), 2x2 (`GS ! 0x11`), centralizado (`ESC a 1`).
- Corpo: Font A normal (fonte comercial clássica), 40 colunas + 2 espaços de margem esquerda = 42 no total.
- Valores alinhados à direita; item e valor sempre na mesma linha; para nomes longos, quebra o nome mantendo o valor na última linha.

## Estrutura do cupom
```
ATUAL PECAS
Rua Quinze de Novembro, 377 - Centro
Sao Jose dos Campos/SP CEP 12210-070
VIA CLIENTE
----------------------------------------
PEDIDO <numero>
Data: <dd/mm/aaaa hh:mm>
Cliente: <nome>
----------------------------------------
ITENS
<qtd>x <nome>                    R$ <valor>
...
----------------------------------------
TOTAL                            R$ <total>
----------------------------------------
Vendedora: <nome>
Pagamento: <forma>
Tipo pedido: Online/Balcao
(3 linhas em branco)
corte
```

## Observações
- Sem texto promocional no cupom (promoção apenas nas respostas do bot).
- Sem contadores nos itens.
- Cupom de treino mostra `*** TESTE - SEM VALOR COMERCIAL ***` quando `training=true`.
- Script local: `/home/master/atual-pecas-print-agent-20261231/agent_readonly.py` (somente leitura) e `agent_order_readonly.py` (GET pedido real).
- Nada no servidor/bot/painel/banco foi alterado por esses ajustes.
