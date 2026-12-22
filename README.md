# Network Intelligence

**5G Network Monitoring, Anomaly Detection & Risk Intelligence**

Plataforma de monitoramento inteligente de redes 5G: processa indicadores simulados, detecta comportamentos anormais,
avalia o risco operacional e explica as degradações encontradas. Projeto de portfólio.

## Situação atual

Em desenvolvimento, por etapas ([roadmap](docs/architecture/IMPLEMENTATION_ROADMAP.md)).

| Funcionalidade | Situação |
|---|---|
| Cadastro de regiões e células (API) | Disponível |
| Ingestão de métricas em CSV e Parquet, com relatório de rejeições (API) | Disponível |
| Consulta de métricas por célula e período (API) | Disponível |
| Simulador de rede, com degradações injetadas e gabarito | Disponível |
| Detecção de anomalias em datasets do simulador, com avaliação e alertas explicados | Disponível (linha de comando) |
| Classificação dos alertas, risco operacional, explicações e incidentes (API) | Disponível |
| Streaming com Kafka: transmissão, gravação, detecção contínua e incidentes | Disponível |
| Dashboard: visão geral, monitoramento, anomalias, risco e incidentes, com simulação ao vivo e login | Disponível |
| Versões do modelo, avaliação contínua, drift e observabilidade (logs, métricas, painéis) | Disponível |

## Como executar

Requisitos: Docker. Para desenvolver, também Python 3.12 e Node 22.

```
docker compose up -d --build
```

- Dashboard: http://localhost:3000 (usuário `operador`, senha `operador-demo`; só para uso local)
- API e documentação interativa: http://localhost:8000/docs
- Situação do serviço: http://localhost:8000/health/ready
- Painéis da plataforma e do modelo (com `--profile monitoring`): http://localhost:3002

As migrações do banco são aplicadas na inicialização. A detecção ao vivo precisa também de um modelo treinado:
o **[guia da demonstração](docs/runbooks/DEMO.md)** vai do banco vazio ao incidente tratado.

Portas ocupadas? Copie `.env.example` para `.env` e mude `POSTGRES_PORT`, `BACKEND_PORT`, `KAFKA_PORT` e
`FRONTEND_PORT` (por exemplo, 5433, 8001, 29093 e 3001). Nesse caso, quem roda fora do Docker também precisa saber a porta: `backend/.env` e `frontend/.env`, como
explicado em [Portas diferentes](backend/README.md#portas-diferentes).

Desenvolvimento e testes: [`backend/README.md`](backend/README.md) e [`frontend/README.md`](frontend/README.md).

## Telas

| | |
|---|---|
| ![Visão geral, com incidentes ativos, risco médio, regiões e fila](docs/images/visao-geral.png) **Visão geral** | ![Monitoramento, com a simulação ao vivo e os indicadores de uma célula](docs/images/monitoramento.png) **Monitoramento** |
| ![Lista de anomalias com tipo, duração e risco](docs/images/anomalias.png) **Anomalias** | ![Detalhe da anomalia, com indicadores, composição do risco e explicação](docs/images/anomalia.png) **Detalhe da anomalia** |
| ![Distribuição, composição e maiores riscos](docs/images/risco.png) **Risco** | ![Incidente com histórico, nota do operador e ações](docs/images/incidente.png) **Incidente** |
| ![Fila de incidentes filtrada por status](docs/images/incidentes.png) **Fila de incidentes** | |

## Acesso à API

Toda rota, exceto login e `/health`, exige um token. O papel `reader` só consulta; `operator` também altera. Os
comandos do simulador e do analytics leem o usuário do ambiente. No PowerShell, para os exemplos abaixo:

```powershell
$env:API_USER = 'servico'; $env:API_PASSWORD = 'servico-demo'
```

## Importar métricas

O arquivo [`example-metrics.csv`](docs/data-dictionary/example-metrics.csv) tem 7 linhas: 4 válidas e 3 inválidas de
propósito. A célula `CELL-001` precisa ser cadastrada antes; `CELL-999` não deve ser cadastrada, pois demonstra uma
rejeição. No PowerShell, na raiz do projeto (ajuste a porta se necessário):

```powershell
$api = 'http://127.0.0.1:8000/api/v1'
$login = Invoke-RestMethod "$api/auth/login" -Method Post -Body @{ username = $env:API_USER; password = $env:API_PASSWORD }
$auth = @{ Authorization = "Bearer $($login.access_token)" }
$region = Invoke-RestMethod "$api/regions" -Headers $auth -Method Post -ContentType 'application/json' -Body (@{ name = 'Centro'; state = 'SP' } | ConvertTo-Json)
$cell = Invoke-RestMethod "$api/cells" -Headers $auth -Method Post -ContentType 'application/json' -Body (@{ cell_code = 'CELL-001'; region_id = $region.id; technology = '5G'; status = 'ONLINE'; latitude = -23.55; longitude = -46.63 } | ConvertTo-Json)

curl.exe -H "Authorization: $($auth.Authorization)" -F "file=@docs/data-dictionary/example-metrics.csv" "$api/ingestions"
Invoke-RestMethod "$api/metrics?cell_id=$($cell.id)" -Headers $auth
```

A primeira importação aceita 4 linhas e rejeita 3. Repetir o comando não duplica nada: 4 duplicadas e 3 rejeitadas.
Os motivos ficam em `GET /api/v1/ingestions/{id}/rejections`. Formato do arquivo:
[dicionário de dados](docs/data-dictionary/network-metrics.md#arquivos-csv-e-parquet).

## Gerar dados simulados

Com a API no ar e Python 3.12, dentro de `simulator`, em um ambiente virtual (ajuste a porta se necessário):

```powershell
pip install -r requirements.txt
python -m network_simulator generate --config configs/mixed.yaml --output output/mixed
python -m network_simulator publish output/mixed --api-url http://127.0.0.1:8000/api/v1 --create-cells
```

São 10 células por 30 dias, com 160 degradações. O gabarito fica em `GET /api/v1/simulations/{id}/events`, e
as métricas de uma simulação, em `GET /api/v1/metrics?cell_id=...&simulation_run_id=...`. Os dados
são sintéticos; modelo, cenários e limitações estão em [`simulator/README.md`](simulator/README.md).

## Detectar anomalias

Dentro de `analytics`, com Python 3.12 (o dataset `development` é gerado como acima, com
`configs/development.yaml`):

```powershell
pip install -r requirements.txt
python -m network_analytics train --dataset ../simulator/output/development --output artifacts/development
python -m network_analytics detect --artifact artifacts/development --dataset ../simulator/output/mixed --output output/mixed --new-network
```

Classificar, calcular o risco e publicar os incidentes na API (porta 8001 no exemplo):

```powershell
python -m network_analytics train-classifier --artifact artifacts/development --dataset ../simulator/output/development --output artifacts/operational
python -m network_analytics analyze --artifact artifacts/operational --dataset ../simulator/output/mixed --output output/mixed --new-network
python -m network_analytics publish output/mixed --api-url http://127.0.0.1:8001/api/v1
```

Os incidentes ficam em `GET /api/v1/incidents?analysis_run_id=...`. Uso completo em
[`analytics/README.md`](analytics/README.md). Resultado do experimento:
[`docs/ml/ANOMALY_DETECTION.md`](docs/ml/ANOMALY_DETECTION.md). A estatística sazonal supera com folga o limiar único;
o Isolation Forest não a superou.

## Transmitir ao vivo

Com um artefato em `analytics/artifacts/operational` (seção anterior), na raiz e depois em `simulator`:

```powershell
docker compose --profile detector up -d --build
cd simulator
python -m network_simulator stream output/development --api-url http://127.0.0.1:8000/api/v1 --create-cells --speed 60x --hours 12 --scenario scenarios/backhaul.yaml --output output/ao-vivo
```

A rede começa normal, e uma degradação de backhaul surge 8 minutos depois. Pela interface, a degradação é escolhida
com a simulação em andamento ([guia](docs/runbooks/DEMO.md)). Garantias, medidas e limitações:
[`STREAMING.md`](docs/architecture/STREAMING.md).

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `backend/` | API em FastAPI, SQLAlchemy e Alembic |
| `simulator/` | Gerador de datasets 5G sintéticos |
| `analytics/` | Detecção de anomalias: features, detectores, avaliação |
| `frontend/` | Dashboard em React, TypeScript e Vite |
| `integration/` | Testes do conjunto, com Kafka e PostgreSQL reais |
| `infra/` | Configuração dos serviços de apoio |
| `docs/` | Arquitetura, dicionário de dados e relatórios de ML |
| `scripts/` | Utilitários de desenvolvimento |
| `legacy/` | Serviços Java da primeira versão, fora de uso |

## Documentação

- [Guia da demonstração](docs/runbooks/DEMO.md)
- [Arquitetura e decisões técnicas](docs/architecture/SYSTEM_ARCHITECTURE.md)
- [Streaming: garantias, marca d'água e limitações](docs/architecture/STREAMING.md)
- [Operação: saúde, logs, métricas e painéis](docs/runbooks/OPERATIONS.md)
- [Monitoramento de modelos: versões, avaliação contínua e drift](docs/ml/MODEL_MONITORING.md)
- [Roadmap](docs/architecture/IMPLEMENTATION_ROADMAP.md)
- [Auditoria do legado](docs/architecture/REFACTORING_AUDIT.md)
- [Relatório da detecção de anomalias](docs/ml/ANOMALY_DETECTION.md)
- [Classificação, risco e incidentes](docs/ml/OPERATIONAL_INTELLIGENCE.md)
- [Dicionário de dados das métricas](docs/data-dictionary/network-metrics.md)

## Autor

Gustavo Henrique Barbosa da Silva — ADS, FATEC Mogi das Cruzes
