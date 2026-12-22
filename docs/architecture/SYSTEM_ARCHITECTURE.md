# Arquitetura do sistema

Network Intelligence monitora redes 5G simuladas, detecta anomalias, avalia risco operacional e explica as
degradações encontradas.

Este documento separa o que **existe** do que está **planejado**. O progresso fica em
[`IMPLEMENTATION_ROADMAP.md`](IMPLEMENTATION_ROADMAP.md).

## Hoje

```
frontend (React, 3000) ──/api──► backend (FastAPI, 8000) ──► PostgreSQL (5432)
                                    ▲
configuração YAML ──► simulator ────┘ HTTP: células, simulação com gabarito, arquivos de métricas
                         │
                         └──► pasta do dataset ──► analytics (network_analytics) ──HTTP: analysis.json──► backend
                                                   detector ► classe ► risco ► explicação     incidentes
```

Por streaming, os mesmos dados passam pelo Kafka e chegam ao mesmo resultado ([`STREAMING.md`](STREAMING.md)):

```
simulator stream ──► network-metrics ──┬──► metrics-consumer ──► PostgreSQL
                                       └──► detector ──► analysis-results ──► analysis-consumer ──► PostgreSQL
```

- Cadastro de regiões e células.
- Ingestão batch de métricas em CSV e Parquet, validada pelo contrato canônico, com relatório de rejeições por lote.
- Consulta de métricas por célula e período, com filtro opcional por simulação.
- Registro de simulações com o gabarito das degradações injetadas.
- Simulador (pacote `network_simulator`, em `simulator/`): `generate` cria os arquivos e `publish` os envia pela API.
- Detecção de anomalias (pacote `network_analytics`, em `analytics/`): lê as pastas do simulador, sem banco e sem
  HTTP; `train`, `evaluate` e `detect` pela linha de comando. Ver [`ANOMALY_DETECTION.md`](../ml/ANOMALY_DETECTION.md).
- Inteligência operacional: `analytics` classifica os alertas, calcula o risco e explica; `publish` envia
  `analysis.json` à API, e o backend valida, grava e aplica as regras de incidente. Ver
  [`OPERATIONAL_INTELLIGENCE.md`](../ml/OPERATIONAL_INTELLIGENCE.md).
- Streaming: `simulator stream` transmite um dataset, com degradações injetadas; dois consumidores no backend gravam
  métricas e análises; `analytics stream` detecta continuamente.
- Dashboard: visão geral, monitoramento, anomalias, risco e incidentes, com login e dois papéis. Inicia, degrada e para
  uma simulação ao vivo por comandos no Kafka, e recebe alertas e incidentes por Server-Sent Events.
- Falta: desempenho do modelo por versão e drift (Etapa 7).

## Destino

```
simulator ──► Kafka ──┐
                      ├──► validação ► limpeza ► features ──► PostgreSQL
CSV / Parquet ────────┘                                          │
                                                                 ▼
                           analytics: detecção ► risco ► explicação
                                                                 │
                           backend: API, incidentes ◄────────────┘ ──► frontend
```

| Módulo | Responsabilidade | Não faz |
|---|---|---|
| `simulator/` | Gerar métricas e cenários, com gabarito do que foi injetado | Acessar o banco |
| `analytics/` | Features, treino, avaliação e inferência | Expor HTTP |
| `backend/` | API, regras de negócio, persistência | Conhecer o treino dos modelos |
| `frontend/` | Visualização | Calcular risco ou anomalia |

`analytics/` lê os arquivos do simulador ou o tópico `network-metrics`. Não importa código do backend nem do
simulador: só conhece o formato das pastas, o contrato de métricas e a API.

## Decisões

| # | Decisão | Motivo |
|---|---|---|
| 1 | Um backend modular em vez de microsserviços | Nenhum requisito atual pede escala ou implantação separada |
| 2 | Python no lugar de Java | Mesma linguagem da análise; o Java tinha pouca lógica |
| 3 | Banco alterado só por migrações Alembic | Evolução reproduzível; um teste detecta divergência |
| 4 | Região como entidade | Era texto livre, e o risco por abrangência geográfica depende dela |
| 5 | Enumerações como `VARCHAR` + `CHECK` | Adicionar um valor é mais simples do que em `ENUM` nativo |
| 6 | Unicidade garantida pelo banco | Consultar antes de gravar falha com requisições simultâneas |
| 7 | Testes em PostgreSQL real | SQLite não reproduz restrições e tipos usados |
| 8 | Contrato de métricas único, exportado em JSON Schema | Batch e streaming não podem divergir |
| 9 | Datas sempre em UTC | Séries temporais não podem depender do fuso do servidor |
| 10 | Redis e Evidently fora até haver necessidade medida | Cada serviço a mais tem custo de operação |
| 11 | Lote gravado em uma única transação, com `ON CONFLICT DO NOTHING` | Reimportar é seguro, e uma falha não deixa dados parciais |
| 12 | Simulador sem código em comum com o backend | Produz dados como uma fonte externa: só conhece o contrato e a API |
| 13 | IDs do simulador derivados da configuração e da versão | Gerar ou publicar de novo não duplica, e todo dataset pode ser recriado |
| 14 | Gabarito separado das métricas, em `simulation_events` | O rótulo não pode vazar para a entrada dos modelos |
| 15 | Risco por política explícita, duplicada em analytics e backend | Pesos são decisão de projeto; o backend confere o score sem importar código do analytics |
| 16 | Incidentes calculados no registro da análise e pertencentes a ela | Outro modelo não mistura incidentes; reenvio idêntico não desfaz o trabalho do operador |
| 17 | Análise contínua chega ao backend pelo tópico `analysis-results` | Sobrevive ao backend fora do ar, e usa a validação do `POST /analyses` |
| 18 | Marca d'água por partição, e não pelo relógio | Reler o tópico ou reiniciar leva às mesmas decisões |
| 19 | Estado do detector em arquivo, junto com os offsets | Reinício rápido sem transações do Kafka; sem o arquivo, o tópico é relido |
| 20 | Interface controla a simulação por comandos no Kafka; o andamento volta pela API | O simulador continua sem acesso ao banco, e a API não executa processos |
| 21 | Injeção altera a simulação em andamento, sem trocar o id | Só mudam medições não enviadas, e o gabarito é gravado antes delas |
| 22 | JWT com dois papéis, verificado em um ponto único pelo método HTTP | Rota nova nasce protegida; GET para todos, o resto só para operador |
| 23 | Eventos ao vivo por SSE, com consulta ao banco | Via de mão única; os consumidores gravam em outros processos, e um evento perdido se recupera consultando |
| 24 | Faixa esperada vem da referência do artefato, publicada pelo analytics | A tela mostra o mesmo esperado que o detector usou, sem recalcular |
| 25 | Tipos do frontend gerados do OpenAPI | Uma mudança na API quebra a compilação, e não a tela |

## Modelo de dados

Implementado:

| Tabela | Campos | Restrições |
|---|---|---|
| `regions` | id, name, state | `UNIQUE (name, state)` |
| `cells` | id, cell_code, region_id, technology, band, status, latitude, longitude, max_capacity | `UNIQUE (cell_code)`, FK para `regions`, `CHECK` de domínio |
| `simulation_runs` | id, scenario, parameters, started_at, finished_at | `started_at` e `finished_at` são o **período simulado**, e não a hora da execução (essa é `created_at`) |
| `simulation_events` | id, simulation_run_id, cell_id, event_type, severity, started_at, ended_at | Gabarito. FK para `simulation_runs` com `CASCADE` e para `cells` com `RESTRICT`, `CHECK` de severidade (0 a 1], de período e de tipo, índice em `(simulation_run_id, cell_id, started_at)` |
| `network_metrics` | id, event_id, cell_id, timestamp, source, schema_version, simulation_run_id, ingestion_batch_id e os 10 indicadores do contrato | `UNIQUE (event_id)`, `UNIQUE NULLS NOT DISTINCT (cell_id, timestamp, simulation_run_id)`, FKs com `RESTRICT`, `CHECK` com os limites do contrato |
| `ingestion_batches` | id, filename, file_sha256, total_rows, accepted, duplicated, rejected | `CHECK (total_rows = accepted + duplicated + rejected)` |
| `ingestion_rejections` | id, batch_id, row_number, code, field, message, raw_data | FK para `ingestion_batches` com `CASCADE`, índice em `(batch_id, row_number)` |
| `model_versions` | id, name, version, artifact_sha256, details | `UNIQUE (artifact_sha256)` |
| `analysis_runs` | id, model_version_id, simulation_run_id, risk_policy_version, started_at, ended_at, content_sha256, mode, status | Período **analisado**; FKs com `RESTRICT`; `content_sha256` distingue reenvio idêntico (200) de conflito (409) e é nulo em `mode = stream`; `status` é `running` até a transmissão acabar |
| `anomalies` | id, analysis_run_id, cell_id, rule, started_at, confirmed_at, ended_at, max_score | FK para `analysis_runs` com `CASCADE` e para `cells` com `RESTRICT`; `max_score` nulo só em outage; índice em `(analysis_run_id, cell_id, started_at)` |
| `risk_assessments` | id, anomaly_id, stage, assessed_at, classification, confidence, score, severity e os 5 componentes | `UNIQUE (anomaly_id, stage)`, `CHECK` de score 0 a 100 e componentes 0 a 1 (spread pode ser nulo) |
| `explanations` | id, anomaly_id, method, stage, factors, summary | `seasonal_deviation`, `shap` ou `rules` |
| `incidents` | id, analysis_run_id, cell_id, classification, status, severity, risk_score, opened_at, closed_at | `closed_at` só em RESOLVED e DISMISSED; índices para listar por análise, status e risco |
| `incident_anomalies` | incident_id, anomaly_id | Cada anomalia em no máximo um incidente |
| `incident_events` | id, incident_id, sequence, event_type, from_status, to_status, occurred_at, actor, note, details | Histórico; `UNIQUE (incident_id, sequence)` |
| `users` | id, username, password_hash, role | `UNIQUE (username)`, `CHECK` de papel |
| `simulation_sessions` | id, name, speed, hours, status, andamento e quem pediu | No máximo uma ativa, por índice único parcial |
| `seasonal_references` | versão do modelo, célula e a referência por hora e tipo de dia | Uma por modelo e célula |

Todas têm `created_at` e `updated_at` (exceto `incident_anomalies`). Uma célula com métricas, eventos de
simulação, anomalias ou incidentes não pode ser excluída (409). Um evento vale em `[started_at, ended_at)`.

### Ajustes ao modelo do plano (feitos na Etapa 4)

1. `risk_assessments` guarda os 5 componentes do score e pertence a uma anomalia, uma linha por momento.
2. `incidents` tem histórico em `incident_events`, com o tempo dos dados para o sistema e o tempo real para o
   operador.

### Limite conhecido da avaliação

Com dados simulados, o classificador aprende as regras do próprio simulador. Métricas altas mostram que o pipeline
funciona, não que o modelo serviria a uma rede real. Para reduzir o viés, os cenários de teste devem usar
intensidades, durações e combinações ausentes do treino, e essa limitação deve constar nos resultados.

Por isso existem dois datasets: `mixed`, para treino e ajuste, e `holdout`, com severidades e durações ausentes de
`mixed`, reservado ao teste final. Os dois têm oscilações normais que não são eventos, e um diagnóstico
(`simulator/tools/difficulty.py`) confere se um limiar único não basta para separá-los. Veja [`simulator/README.md`](../../simulator/README.md).

## Formato de erro

```json
{"error": {"code": "conflict", "message": "Célula com cell_code CELL-001 já existe", "details": []}}
```

Códigos: `unauthorized` (401), `forbidden` (403), `validation_error` e `invalid_file` (422), `not_found` (404), `conflict` (409), `payload_too_large` (413),
`http_error` e `internal_error` (500, sem detalhes internos na resposta).
