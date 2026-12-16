# Roadmap de implementação

Uma etapa só é concluída com código, testes e documentação. Atualizado em 16/12/2026.

| Etapa | Branch | Situação |
|---|---|---|
| 0. Auditoria e refatoração | `refactor/network-intelligence-foundation` | Implementada; falta validar o Docker |
| 1. Fundação de dados | `feature/data-ingestion` | Parcial: regiões e células prontas |
| 2. Network Simulator | `feature/network-simulator` | Não iniciada |
| 3. Analytics Engine | `feature/anomaly-detection` | Não iniciada |
| 4. Inteligência operacional | `feature/risk-intelligence` | Não iniciada |
| 5. Streaming | `feature/kafka-streaming` | Não iniciada |
| 6. API e frontend | `feature/dashboard` | Não iniciada |
| 7. MLOps e observabilidade | a definir | Não iniciada |
| 8. Entrega | a definir | Não iniciada |

## Etapa 0

- [x] Inventário e auditoria ([`REFACTORING_AUDIT.md`](REFACTORING_AUDIT.md))
- [x] Reorganização do monorepo, com o legado preservado
- [x] Backend FastAPI, SQLAlchemy e Alembic
- [x] Migração do CRUD de células, com testes de equivalência
- [x] Contrato canônico de métricas e dicionário de dados
- [x] Testes, lint e CI configurados
- [ ] `docker compose up` validado (o ambiente de desenvolvimento não acessava o Docker Hub; a CI tem um job para isso)
- [ ] Decisão sobre excluir `legacy/`

## Etapa 1

- [x] PostgreSQL e Alembic
- [x] Cadastro de regiões e células
- [ ] Tabelas `simulation_runs` e `network_metrics`, com `event_id` único
- [ ] Ingestão batch de CSV e Parquet pelo contrato v1
- [ ] Relatório de qualidade por lote: aceitos, duplicados e rejeitados com motivo
- [ ] Consulta de métricas por célula e período

**Pronta quando** importar o mesmo arquivo duas vezes não duplicar dados e cada linha rejeitada tiver um motivo.

## Etapa 2

- [ ] Gerador com padrão diário e correlação entre indicadores
- [ ] Cenários de degradação: congestionamento, interferência, falha de célula, degradação de transporte
- [ ] Gabarito dos eventos injetados
- [ ] Semente fixa: a mesma configuração gera o mesmo dataset

## Etapa 3

- [ ] Features em janelas, sem usar dados futuros
- [ ] Baseline estatístico (z-score móvel)
- [ ] Isolation Forest e comparação com o baseline em teste temporal

## Etapas 4 a 8

Seguem o plano técnico. Serão detalhadas ao começar, com base nos resultados anteriores.
