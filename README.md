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
| Detecção de anomalias, risco e explicabilidade | Planejado |
| Streaming com Kafka | Planejado |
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

Portas ocupadas? Copie `.env.example` para `.env` e mude `POSTGRES_PORT` e `BACKEND_PORT` (por exemplo, 5433 e
8001). Nesse caso, quem roda fora do Docker também precisa saber a porta: `backend/.env` e `frontend/.env`, como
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

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `backend/` | API em FastAPI, SQLAlchemy e Alembic |
| `simulator/` | Gerador de datasets 5G sintéticos |
| `frontend/` | React, TypeScript e Vite |
| `infra/` | Configuração dos serviços de apoio |
| `docs/` | Arquitetura e dicionário de dados |
| `scripts/` | Utilitários de desenvolvimento |
| `legacy/` | Serviços Java da primeira versão, fora de uso |

## Documentação

- [Arquitetura e decisões técnicas](docs/architecture/SYSTEM_ARCHITECTURE.md)
- [Roadmap](docs/architecture/IMPLEMENTATION_ROADMAP.md)
- [Auditoria do legado](docs/architecture/REFACTORING_AUDIT.md)
- [Dicionário de dados das métricas](docs/data-dictionary/network-metrics.md)

## Autor

Gustavo Henrique Barbosa da Silva — ADS, FATEC Mogi das Cruzes
