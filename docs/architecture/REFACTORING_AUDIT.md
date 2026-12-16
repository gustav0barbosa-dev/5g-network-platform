# Auditoria do legado

Base auditada: commit `8abf798` (`main`), em 16/12/2026.

**Método.** Leitura de todo o código e execução do que foi possível. O frontend foi instalado e compilado; o
`docker-compose.yml` e o Maven Wrapper foram executados. Os serviços Java **não foram compilados** (o ambiente da
auditoria não acessa o Maven Central): o que se afirma sobre eles vem da leitura.

## Resumo

Só o `network-service` tinha lógica de negócio, e apenas para células. Os outros seis serviços Java e o
`analytics-service` eram esqueletos. Métricas, cobertura, otimização, Kafka, alertas, autenticação e ML não existiam
como funcionalidade, apesar de citados na documentação.

## Inventário e decisões

| Componente | O que existia | Decisão |
|---|---|---|
| `network-service` | CRUD de células completo; entidade e repositório de métricas sem uso | **Migrado** (células); original em `legacy/` |
| `alert-service` | Classe principal e configuração | `legacy/`; vira `incidents` na Etapa 4 |
| `user-service` | Classe principal e configuração | `legacy/`; autenticação a decidir na Etapa 6 |
| `api-gateway`, `discovery-service`, `config-service` | Esqueletos do Spring Initializr, sem habilitação | `legacy/`; sem função com um único backend |
| `simulator` | Classe principal e parâmetros (50 células, 5 s, tópico `network-metrics`) | `legacy/`; reconstruir em Python na Etapa 2, aproveitando os parâmetros |
| `analytics-service` | FastAPI com `/health` e CORS | **Preservado** como base do `backend/` |
| `frontend` | Base React, rotas, React Query, uma tela provisória | **Preservado** e corrigido |
| `infra/` | Somente `.gitkeep` | Mantido; recebeu `postgres/init` |

Nada foi apagado do código Java: foi movido com `git mv`, e o histórico continua acessível com
`git log --follow`. **Recomendação:** excluir `legacy/` quando a equivalência abaixo for aceita.

## Equivalência dos endpoints de células

| Java (`/api/v1/network/cells`) | Python (`/api/v1/cells`) | Diferença |
|---|---|---|
| `GET /` | `GET /` | Paginação (padrão 100, máximo 500) |
| `GET /{id}` | `GET /{cell_id}` | |
| `GET /cell-id/{cellId}` | `GET /by-code/{cell_code}` | |
| `GET /region/{region}` | `GET /?region_id=` | Região virou entidade; também há `?status=` |
| `GET /stats` | `GET /stats` | |
| `POST /` | `POST /` | Código duplicado: 409 em vez de 500 |
| `PUT /{id}` | `PUT /{cell_id}` | Substituição completa; duplicidade rejeitada |
| `PATCH /{id}/status?status=` | `PATCH /{cell_id}/status` | Status no corpo e validado |
| `DELETE /{id}` | `DELETE /{cell_id}` | |

Dados inválidos agora retornam 422, em vez de 400.

### Campos não migrados

| Campo | Motivo |
|---|---|
| `Cell.currentLoad` | Varia no tempo: corresponde a `prb_utilization` nas métricas |
| `Cell.energyConsumption`, `Metric.energyConsumption`, `cpuUtilization`, `memoryUtilization` | Fora dos indicadores definidos no plano. **Decisão em aberto:** incluir energia se houver caso de uso |
| `Metric.observations` | Texto livre sem uso |
| `CoverageDto`, `OptimizationRequestDto`, `CellMetricsDto` | Declarados, mas nenhum código os usava |

## Problemas encontrados

| # | Problema | Evidência | Situação |
|---|---|---|---|
| 1 | `docker-compose.yml` inválido, não subia nem o PostgreSQL | `networks must be a mapping` | Corrigido |
| 2 | `./mvnw` quebrado em clone limpo | `.mvn/` estava no `.gitignore` | Sem efeito: Java saiu da execução |
| 3 | Duas configurações de banco incompatíveis | `5g_platform`/`postgres` no Compose e `platform5g`/`platform5g` nos serviços | Corrigido |
| 4 | Porta divergente do `network-service` | 8087 na configuração; 8081 no README, no Dockerfile e no proxy do Vite | Corrigido (API única em 8000) |
| 5 | Células perdidas a cada reinício | H2 em memória com `create-drop` | Corrigido (PostgreSQL e Alembic) |
| 6 | Código duplicado gerava 500 | `RuntimeException`, embora `BusinessException` (409) existisse | Corrigido |
| 7 | `PUT` permitia códigos duplicados | Sem verificação nem restrição no banco | Corrigido (`UNIQUE`) |
| 8 | `PATCH` de status aceitava qualquer texto | Sem validação; os enums não eram usados | Corrigido (422 e `CHECK`) |
| 9 | Erro 500 expunha a mensagem interna | `ex.getMessage()` na resposta | Corrigido |
| 10 | CORS aberto para qualquer origem | `allowedOrigins("*")` | Corrigido (configurável) |
| 11 | Alias `@/` só no TypeScript | O build falharia no primeiro uso | Corrigido |
| 12 | `npm run lint` e `npm test` falhavam | Sem configuração do ESLint; sem testes | Lint corrigido; testes de tela na Etapa 6 |
| 13 | Build gerava `vite.config.js` ao lado do `.ts` | `tsc -b` emitindo arquivos; o `.js` teria precedência | Corrigido |
| 14 | Dependências do frontend sem trava | Sem `package-lock.json` | Corrigido |
| 15 | Documentação afirmava o que não existia | Kafka, Redis, métricas, cobertura, otimização | Reescrita |
| 16 | Código atribuído à Ericsson | Pacotes `com.ericsson.*`; licença "Ericsson Proprietary" e contato no Swagger | Não migrado; permanece em `legacy/` |

Sobre o item 16: em um repositório público e pessoal, isso sugere vínculo com a empresa ou código proprietário dela. É
mais um motivo para excluir `legacy/`; os arquivos continuariam visíveis no histórico do Git.
