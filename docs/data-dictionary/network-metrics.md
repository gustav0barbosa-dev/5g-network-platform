# Dicionário de dados: métricas de rede (contrato v1.0)

Evento canônico que toda fonte (batch ou streaming) deve produzir.

- Definição executável: `backend/app/modules/metrics/contracts.py`
- JSON Schema para os demais módulos: [`network-metric-event.schema.json`](network-metric-event.schema.json),
  gerado por `python scripts/export_contracts.py`. Um teste falha se estiver desatualizado.

**Situação:** em uso pela ingestão batch (`POST /api/v1/ingestions`) e pelo tópico `network-metrics` do Kafka. Os dois
gravam em `network_metrics`, com a mesma inserção.

## Identificação

| Campo | Tipo | Regra |
|---|---|---|
| `schema_version` | texto | `"1.0"` |
| `event_id` | UUID | Gerado na origem. Reenviar o mesmo evento mantém o ID (idempotência) |
| `cell_code` | texto | 3 a 50 caracteres: `A-Z`, `0-9` e `-` |
| `timestamp` | data/hora | ISO 8601 com fuso obrigatório; normalizado para UTC. Números são rejeitados |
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

## Arquivos CSV e Parquet

Exemplo: [`example-metrics.csv`](example-metrics.csv). Cadastre a célula `CELL-001` antes de importar. As linhas 5
(RSRP impossível), 6 (timestamp sem fuso) e 7 (célula `CELL-999`, inexistente) são rejeitadas de propósito.

- As colunas têm os nomes dos campos acima. São opcionais: `event_id`, `source`, `schema_version`,
  `simulation_run_id` e `handover_success_rate`. Coluna desconhecida ou obrigatória ausente invalida o arquivo.
- CSV separado por vírgula, em UTF-8. Célula vazia significa nulo.
- Sem `source`, usa `batch`. Sem `event_id`, o ID é calculado a partir de `cell_code`, `timestamp` em UTC, `source` e
  `simulation_run_id`; reimportar o arquivo gera os mesmos IDs.
- Limites: 20 MB e 100.000 linhas (`INGESTION_MAX_FILE_MB` e `INGESTION_MAX_ROWS` em `backend/.env`;
  o `docker-compose.yml` não as repassa ao container).

| Resultado | Significado |
|---|---|
| `accepted` | Linha gravada |
| `duplicated` | Linha válida já existente, no banco ou no próprio arquivo: mesmo `event_id`, ou mesma célula, instante e simulação. Os valores gravados antes são mantidos |
| `rejected` | Linha com ao menos um erro: `validation_error`, `cell_not_found` ou `simulation_run_not_found` |

Uma medição corrigida, com a mesma célula e o mesmo instante, conta como duplicada e **não** substitui a anterior.
