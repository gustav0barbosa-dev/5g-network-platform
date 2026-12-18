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
| Dashboard | Planejado; existe apenas a base do frontend |

## Como executar

Requisitos: Docker. Para desenvolver, também Python 3.12 e Node 22.

```
docker compose up -d --build
```

- API e documentação interativa: http://localhost:8000/docs
- Situação do serviço: http://localhost:8000/health/ready

As migrações do banco são aplicadas na inicialização. Para o frontend, em outro terminal:

```
cd frontend
npm install
npm run dev
```

Portas ocupadas? Copie `.env.example` para `.env` e mude `POSTGRES_PORT`, `BACKEND_PORT` e `KAFKA_PORT` (por
exemplo, 5433, 8001 e 29093). Nesse caso, quem roda fora do Docker também precisa saber a porta: `backend/.env` e `frontend/.env`, como
explicado em [Portas diferentes](backend/README.md#portas-diferentes).

Desenvolvimento e testes do backend: [`backend/README.md`](backend/README.md).

## Importar métricas

O arquivo [`example-metrics.csv`](docs/data-dictionary/example-metrics.csv) tem 7 linhas: 4 válidas e 3 inválidas de
propósito. A célula `CELL-001` precisa ser cadastrada antes; `CELL-999` não deve ser cadastrada, pois demonstra uma
rejeição. No PowerShell, na raiz do projeto (ajuste a porta se necessário):

```powershell
$api = 'http://127.0.0.1:8000/api/v1'
$region = Invoke-RestMethod "$api/regions" -Method Post -ContentType 'application/json' -Body (@{ name = 'Centro'; state = 'SP' } | ConvertTo-Json)
$cell = Invoke-RestMethod "$api/cells" -Method Post -ContentType 'application/json' -Body (@{ cell_code = 'CELL-001'; region_id = $region.id; technology = '5G'; status = 'ONLINE'; latitude = -23.55; longitude = -46.63 } | ConvertTo-Json)

curl.exe -F "file=@docs/data-dictionary/example-metrics.csv" "$api/ingestions"
Invoke-RestMethod "$api/metrics?cell_id=$($cell.id)"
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

A rede começa normal, e uma degradação de backhaul surge 8 minutos depois. Garantias, medidas e limitações:
[`STREAMING.md`](docs/architecture/STREAMING.md).

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `backend/` | API em FastAPI, SQLAlchemy e Alembic |
| `simulator/` | Gerador de datasets 5G sintéticos |
| `analytics/` | Detecção de anomalias: features, detectores, avaliação |
| `frontend/` | React, TypeScript e Vite |
| `integration/` | Testes do conjunto, com Kafka e PostgreSQL reais |
| `infra/` | Configuração dos serviços de apoio |
| `docs/` | Arquitetura, dicionário de dados e relatórios de ML |
| `scripts/` | Utilitários de desenvolvimento |
| `legacy/` | Serviços Java da primeira versão, fora de uso |

## Documentação

- [Arquitetura e decisões técnicas](docs/architecture/SYSTEM_ARCHITECTURE.md)
- [Streaming: garantias, marca d'água e limitações](docs/architecture/STREAMING.md)
- [Roadmap](docs/architecture/IMPLEMENTATION_ROADMAP.md)
- [Auditoria do legado](docs/architecture/REFACTORING_AUDIT.md)
- [Relatório da detecção de anomalias](docs/ml/ANOMALY_DETECTION.md)
- [Classificação, risco e incidentes](docs/ml/OPERATIONAL_INTELLIGENCE.md)
- [Dicionário de dados das métricas](docs/data-dictionary/network-metrics.md)

## Autor

Gustavo Henrique Barbosa da Silva — ADS, FATEC Mogi das Cruzes
