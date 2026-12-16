# Network Intelligence

**5G Network Monitoring, Anomaly Detection & Risk Intelligence**

Plataforma de monitoramento inteligente de redes 5G: processa indicadores simulados, detecta comportamentos anormais,
avalia o risco operacional e explica as degradações encontradas. Projeto de portfólio.

## Situação atual

Em desenvolvimento, por etapas ([roadmap](docs/architecture/IMPLEMENTATION_ROADMAP.md)).

| Funcionalidade | Situação |
|---|---|
| Cadastro de regiões e células (API) | Disponível |
| Contrato e validação de métricas de rede | Definido e testado; ingestão pendente |
| Simulador de rede e cenários de degradação | Planejado |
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

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `backend/` | API em FastAPI, SQLAlchemy e Alembic |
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
