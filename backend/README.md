# backend

API da plataforma: Python 3.12, FastAPI, SQLAlchemy 2 e Alembic sobre PostgreSQL 16.

## Organização

| Caminho | Papel |
|---|---|
| `app/core/` | Configuração, logging e formato único de erros |
| `app/api/` | Rotas HTTP, sem regra de negócio |
| `app/modules/<domínio>/` | Modelo, schemas e regras de cada domínio |
| `app/workers/` | Consumidores do Kafka, em processos separados da API |
| `app/infrastructure/` | Banco de dados |
| `alembic/` | Migrações; única forma de alterar o banco |
| `tests/` | Testes contra um PostgreSQL real |

## Rodar localmente

Com o PostgreSQL no ar (`docker compose up -d postgres`, na raiz), dentro de `backend`:

```
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload
```

Se o PostgreSQL não estiver na porta 5432, veja [Portas diferentes](#portas-diferentes) antes do `alembic`.

No Linux/macOS: `python3.12 -m venv .venv` e `source .venv/bin/activate`.
Documentação interativa: http://localhost:8000/docs

## Portas diferentes

As portas do Docker vêm do `.env` da raiz. Os processos fora do Docker não leem esse arquivo: cada um tem o seu.
Exemplo com PostgreSQL na 5433 e API na 8001:

| Arquivo | Conteúdo | Usado por |
|---|---|---|
| `.env` (raiz) | `POSTGRES_PORT=5433` e `BACKEND_PORT=8001` | `docker compose` |
| `backend/.env` | `DATABASE_URL=postgresql+psycopg://network_intelligence:network_intelligence@localhost:5433/network_intelligence` | API local, Alembic e testes |
| `frontend/.env` | `BACKEND_URL=http://127.0.0.1:8001` | proxy do Vite |

Cada pasta tem um `.env.example` para copiar (no PowerShell: `Copy-Item .env.example .env`). Para subir a API
local na 8001, use `uvicorn app.main:app --reload --port 8001` e pare antes o container: `docker compose stop backend`.

## Usuários e papéis

Toda rota de `/api/v1`, exceto `POST /auth/login`, exige `Authorization: Bearer <token>`. O papel `reader` faz só GET; `operator`
faz tudo. Não há cadastro pela API: os usuários são criados por comando, e a senha vem de `USER_PASSWORD` ou é
pedida no terminal.

```
python -m app.manage create-user ana --role operator
docker compose exec backend python -m app.manage create-user ana --role reader
```

| Variável | Uso |
|---|---|
| `JWT_SECRET` | Assina os tokens. Vazia: um segredo aleatório a cada início, e todos precisam entrar de novo |
| `JWT_EXPIRES_MINUTES` | Validade do token (padrão: 480) |
| `BOOTSTRAP_USERS` | `nome:papel:senha`, separados por vírgula; `ensure-users` cria os que faltam e não altera os existentes |

As senhas são guardadas com scrypt. Um token vale até vencer, mesmo que o usuário saia pela interface.

## Testes

```
python -m pytest
ruff check . ../scripts
```

Os testes usam o banco `network_intelligence_test`, criado na primeira subida do container, no mesmo servidor de
`DATABASE_URL`. Para usar outro, defina `TEST_DATABASE_URL`; o nome do banco precisa terminar em `_test`.

## Análises e incidentes

`POST /api/v1/analyses` recebe o `analysis.json` de `network_analytics analyze` e grava anomalias, avaliações de
risco, explicações e incidentes em uma transação. Como em `POST /simulations`: 201 se nova, 200 se idêntica, 409 se o
id existe com outro conteúdo, 404 para célula ou simulação inexistente, 422 para dado inconsistente (inclusive score
que não corresponde aos componentes, pela política de risco duplicada em `app/modules/analyses/risk_policy.py`).

| Rota | Uso |
|---|---|
| `GET /analyses`, `GET /analyses/{id}` | Análises, com totais por classe e por severidade |
| `GET /anomalies?analysis_run_id=...` | Filtros por célula, classe atual, período e score mínimo |
| `GET /anomalies/{id}` | Avaliações com componentes do risco e explicações |
| `GET /incidents?analysis_run_id=...` | Filtros por status, severidade, célula e região; maior risco primeiro |
| `GET /incidents/{id}` | Anomalias e histórico em ordem |
| `PATCH /incidents/{id}/status` | `{"status": "ACKNOWLEDGED", "note": "..."}`; transição inválida ou concorrente: 409 |

As regras de incidente estão em `app/modules/incidents/rules.py` e em
[`OPERATIONAL_INTELLIGENCE.md`](../docs/ml/OPERATIONAL_INTELLIGENCE.md#incidentes).

## Versões de modelo

`/model-versions` registra os artefatos (`network_analytics register`), promove uma versão a ativa, a que o detector
contínuo usa, e guarda o histórico de quem promoveu, quando e por quê. Uma única versão ativa, garantida pelo banco; só
uma versão registrada, com dataset de treino, validação e política de risco, pode ser promovida. O backend guarda o
registro, nunca o arquivo do artefato. Rotas e regras em [`MODEL_MONITORING.md`](../docs/ml/MODEL_MONITORING.md).

O desempenho de cada versão também fica aqui, calculado pelo `network_analytics monitor` e enviado pela API:
`/model-evaluations` (acertos contra o gabarito, por análise e escopo), `/inference-stats` (latência do detector),
`/drift-reports` (PSI e KS contra o período de treino) e `GET /model-versions/{id}/performance` (o resumo).

## Observabilidade

| O quê | Onde |
|---|---|
| Logs | Texto por padrão; `LOG_FORMAT=json` para uma linha JSON por registro. Toda resposta traz `X-Request-ID`, e todo log da requisição leva o mesmo id |
| Métricas | `GET /metrics` (formato Prometheus, sem autenticação, fora do OpenAPI): requisições por rota e, lidas do banco, versão ativa, F1, drift, latência de inferência e processos de fundo. Os consumidores servem as deles em `WORKER_METRICS_PORT` (0 desliga) |
| Processos de fundo | `GET /workers`; o detector e o monitor dão sinal em `PUT /workers/{name}/heartbeat`, os consumidores gravam direto |
| Prontidão | `GET /health/ready`: 503 só sem o banco; Kafka fora ou processo sem sinal há mais de `WORKER_STALE_SECONDS` dão `DEGRADED` |

Detalhes e o que fazer em cada caso: [`OPERATIONS.md`](../docs/runbooks/OPERATIONS.md).

## Dashboard

| Rota | Uso |
|---|---|
| `GET /overview` | Células por status, incidentes por severidade e status, risco por região |
| `GET /risk-summary?analysis_run_id=...` | Distribuição do score, composição média e maiores riscos |
| `GET /metrics/series?cell_id=...` | Indicadores agregados no banco (`bucket`: `5m`, `1h`, `1d`), com a faixa esperada; até 1.500 pontos |
| `/simulation-sessions` | Iniciar, injetar degradação, parar e acompanhar uma simulação ao vivo; uma por vez |
| `GET /events` | Alertas e incidentes por Server-Sent Events, até o token vencer |

A API não executa a simulação: publica comandos no tópico `simulation-commands`, e o serviço `simulator` devolve o
andamento em `PUT /simulation-sessions/{id}/progress`. `/events` consulta o banco, então funciona com mais de um
processo da API e com escritas dos consumidores.

## Consumidores do Kafka

```
python -m app.workers.metrics_consumer    # network-metrics → network_metrics
python -m app.workers.analysis_consumer   # analysis-results → anomalias e incidentes
```

No Compose são os serviços `metrics-consumer` e `analysis-consumer`. O endereço vem de `KAFKA_BOOTSTRAP_SERVERS`
(padrão: `127.0.0.1:29092`). O offset só é confirmado depois do commit no banco; mensagens recusadas vão para o DLQ
com o motivo. Garantias em [`STREAMING.md`](../docs/architecture/STREAMING.md).

## Alterar o modelo de dados

1. Edite o modelo em `app/modules/...` (um modelo novo deve ser importado em `infrastructure/database/models.py`).
2. `alembic revision --autogenerate -m "descricao"` e revise o arquivo gerado.
3. `alembic upgrade head`. Um teste falha se modelo e migração divergirem.
