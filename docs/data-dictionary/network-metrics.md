# Dicionário de dados: métricas de rede (contrato v1.0)

Evento canônico que toda fonte (batch ou streaming) deve produzir.

- Definição executável: `backend/app/modules/metrics/contracts.py`
- JSON Schema para os demais módulos: [`network-metric-event.schema.json`](network-metric-event.schema.json),
  gerado por `python scripts/export_contracts.py`. Um teste falha se estiver desatualizado.

**Situação:** contrato definido e testado. A tabela `network_metrics` e a ingestão são da Etapa 1.

## Identificação

| Campo | Tipo | Regra |
|---|---|---|
| `schema_version` | texto | `"1.0"` |
| `event_id` | UUID | Gerado na origem. Reenviar o mesmo evento mantém o ID (idempotência) |
| `cell_code` | texto | 3 a 50 caracteres: `A-Z`, `0-9` e `-` |
| `timestamp` | data/hora | Fuso obrigatório; normalizado para UTC |
| `source` | texto | `simulator` ou `batch` |
| `simulation_run_id` | UUID | Obrigatório quando `source=simulator` |

## Indicadores

| Campo | Unidade | Intervalo válido | Direção da degradação |
|---|---|---|---|
| `rsrp` | dBm | -156 a -31 | cai |
| `sinr` | dB | -23 a 40 | cai |
| `throughput_dl` | Mbps | 0 a 20.000 | cai |
| `throughput_ul` | Mbps | 0 a 10.000 | cai |
| `latency_ms` | ms (ida e volta) | 0 a 10.000 | sobe |
| `packet_loss` | % | 0 a 100 | sobe |
| `prb_utilization` | % | 0 a 100 | sobe |
| `active_connections` | usuários | 0 a 2.147.483.647 | depende do contexto |
| `handover_success_rate` | % | 0 a 100 | cai |
| `availability` | % | 0 a 100 | cai |

Intervalo válido significa **fisicamente plausível**, não saudável: fora dele o evento é rejeitado. Limiares de
degradação pertencem à análise.

- RSRP e SINR: faixas de reporte de SS-RSRP e SS-SINR do 3GPP TS 38.133.
- Throughput: taxas de pico do IMT-2020 (20 Gbps DL, 10 Gbps UL).
- Conexões: o teto é o do tipo inteiro do banco, sem significado físico.
- Latência: teto adotado pelo projeto, equivalente a tempo esgotado.

Percentuais usam sempre 0 a 100, nunca 0 a 1 (o `currentLoad` do serviço Java usava 0 a 1).

## Valores nulos

- `availability = 0`: a célula está fora do ar, e os demais indicadores podem ser nulos. Não envie zero: RSRP 0 dBm
  seria um sinal impossível, e latência 0 pareceria excelente.
- `availability > 0`: todos são obrigatórios, exceto `handover_success_rate`, nulo quando não houve tentativa.

Essas duas regras, e a de `simulation_run_id`, são validadas em Python e não aparecem no JSON Schema.
