# Roadmap de implementação

Uma etapa só é concluída com código, testes e documentação. Atualizado em 21/12/2026.

| Etapa | Branch | Situação |
|---|---|---|
| 0. Auditoria e refatoração | `refactor/network-intelligence-foundation` | Implementada; falta decidir sobre `legacy/` |
| 1. Fundação de dados | `feature/data-ingestion` | Concluída na branch; falta o merge |
| 2. Network Simulator | `feature/network-simulator` | Concluída na branch; falta o merge |
| 3. Analytics Engine | `feature/anomaly-detection` | Concluída na branch; falta o merge |
| 4. Inteligência operacional | `feature/risk-intelligence` | Concluída na branch; falta o merge |
| 5. Streaming | `feature/kafka-streaming` | Implementada na branch; falta a CI no GitHub |
| 6. API e frontend | `feature/dashboard` | Implementada na branch, exceto a tela de desempenho do modelo; falta a CI no GitHub |
| 7. MLOps e observabilidade | a definir | Não iniciada |
| 8. Entrega | a definir | Não iniciada |

## Etapa 0

- [x] Inventário e auditoria ([`REFACTORING_AUDIT.md`](REFACTORING_AUDIT.md))
- [x] Reorganização do monorepo, com o legado preservado
- [x] Backend FastAPI, SQLAlchemy e Alembic
- [x] Migração do CRUD de células, com testes de equivalência
- [x] Contrato canônico de métricas e dicionário de dados
- [x] Testes, lint e CI configurados
- [x] `docker compose up` validado: `/health/ready` respondeu UP nos containers em 16/12/2026
- [ ] Decisão sobre excluir `legacy/`

## Etapa 1

- [x] PostgreSQL e Alembic
- [x] Cadastro de regiões e células
- [x] Tabelas `simulation_runs`, `network_metrics`, `ingestion_batches` e `ingestion_rejections`, com `event_id` único
- [x] Ingestão batch de CSV e Parquet pelo contrato v1
- [x] Relatório de qualidade por lote: aceitos, duplicados e rejeitados com motivo
- [x] Consulta de métricas por célula e período

**Pronta quando** importar o mesmo arquivo duas vezes não duplicar dados e cada linha rejeitada tiver um motivo.

## Etapa 2

- [x] Gerador com padrão diário e correlação entre indicadores
- [x] Cenários de degradação: congestionamento, interferência, falha de célula, degradação de transporte
- [x] Gabarito dos eventos injetados, em `simulation_events` e na API
- [x] Semente fixa: a mesma configuração gera o mesmo dataset
- [x] Publicação pela API, repetível sem duplicar
- [x] Datasets de treino (`mixed`) e de teste final (`holdout`) sem faixas em comum

### Calibração (`feature/simulator-calibration`)

- [x] Degradações mais sutis e perturbações normais, para que um limiar único não resolva a detecção
- [x] Diagnóstico de dificuldade, com metas atingidas no `mixed`
- [x] Filtro por simulação na consulta de métricas

## Etapa 3

Critério: superar o limiar único e medir por tipo, por severidade e por evento, com outage separado.

- [x] Features em janelas, sem usar dados futuros (referência sazonal só do treino, testes de vazamento)
- [x] Baselines: limiar único, z-score móvel de 24 h e desvio sazonal
- [x] Isolation Forest e LOF, comparados em divisão temporal, com intervalos por reamostragem de células
- [x] Teste do `development` e `holdout` como rede nova, uma vez cada
- [x] Critério atingido: desvio sazonal +0,28 de F1 sobre o limiar único no teste e +0,23 no `holdout`; o Isolation
  Forest não superou o desvio sazonal ([relatório](../ml/ANOMALY_DETECTION.md))

## Etapa 4

- [x] Alertas como exemplos de classificação, em confirmation e final, sem dados futuros
- [x] Classificação: regra, XGBoost e regra filtrada pelo XGBoost, com corte que mantém 95% dos alertas reais
- [x] Teste do `development`, `replica` e `acceptance`, uma vez cada
- [x] Risco operacional por política explícita (`risk-v1`), duplicada no backend e testada pelos dois lados
- [x] Explicações em dois níveis (desvio sazonal; SHAP ou regra) e frase em português
- [x] `POST /analyses` idempotente, regras de incidente, consultas e mudança de status com bloqueio
- [x] Correção do relatório da Etapa 3: LOF detecta, desvio sazonal explica
  ([relatório](../ml/OPERATIONAL_INTELLIGENCE.md))

## Etapa 5

Streaming, descrito em [`STREAMING.md`](STREAMING.md).

## Etapa 6

- [x] API do dashboard, simulação ao vivo, eventos por SSE, login com dois papéis e tipos gerados do OpenAPI
- [x] Telas de visão geral, monitoramento, anomalias, risco e incidentes
- [x] Demonstração, passos 1 a 8, por teste ponta a ponta contra o Compose ([guia](../runbooks/DEMO.md))
- [ ] Tela de desempenho do modelo e passo 9: dependem da Etapa 7

## Etapas 7 e 8

Seguem o plano técnico. Serão detalhadas ao começar, com base nos resultados anteriores.
