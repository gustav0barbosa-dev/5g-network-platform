# 5G Network Intelligence & Automation Platform

Plataforma distribuída para monitoramento, análise (ML) e automação de redes 5G — projeto de portfólio desenvolvido com arquitetura de microsserviços cloud-native.

> Documentação técnica completa: ver `/docs`.

## Arquitetura

```
                                ┌─────────────────┐
                                │     Frontend     │  React 18 + TS + Vite
                                └────────┬─────────┘
                                         │ REST / WebSocket
                                ┌────────▼─────────┐
                                │    API Gateway    │  Spring Cloud Gateway (porta 8080)
                                └────────┬─────────┘
                                         │
                 ┌───────────────────────┼───────────────────────┐
                 │                       │                       │
         ┌───────▼───────┐      ┌────────▼────────┐     ┌───────▼───────┐
         │ Network Service │      │  Alert Service  │     │  User Service │
         │  (Java/Spring)  │      │  (Java/Spring)  │     │ (Java/Spring) │
         └───────┬────────┘      └────────┬────────┘     └───────────────┘
                 │                        │
                 │        ┌───────────────▼───────────────┐
                 │        │       Analytics Service        │  Python/FastAPI + ML
                 │        └───────────────┬────────────────┘
                 │                        │
        ┌────────▼────────────────────────▼────────┐
        │              Kafka (eventos)              │
        └────────────────────┬───────────────────────┘
                              │
                    ┌─────────▼─────────┐
                    │      Simulator      │  Java/Spring — gera dados 5G simulados
                    └────────────────────┘

        Discovery Service (Eureka, 8761) · Config Service (Spring Cloud Config, 8888)
        — todos os serviços Java se registram no discovery e buscam config nele

        PostgreSQL (dados relacionais)  ·  Redis (cache)  ·  H2 (dev local do network-service)
```

## Módulos

| Módulo | Stack | Responsabilidade |
|---|---|---|
| `frontend/` | React 18, TypeScript, Vite | Dashboards, mapas de cobertura, gestão de alertas |
| `api-gateway/` | Spring Cloud Gateway | Ponto único de entrada, roteamento e segurança OAuth2 |
| `discovery-service/` | Netflix Eureka | Service discovery entre os microsserviços |
| `config-service/` | Spring Cloud Config | Configuração centralizada dos microsserviços |
| `network-service/` | Java 17+, Spring Boot 4 | Coleta e exposição de métricas de células 5G (RSRP, SINR, Throughput) — **já implementado** (model/dto/service/controller) |
| `analytics-service/` | Python 3.11, FastAPI | Detecção de anomalias e previsão de demanda com ML |
| `alert-service/` | Java 17+, Spring Boot 4 | Geração e gestão de alertas/incidentes (Kafka, Mail, PostgreSQL) |
| `user-service/` | Java 17+, Spring Boot 4 | Autenticação/autorização — OAuth2 Authorization Server |
| `simulator/` | Java 17, Spring Boot 3 | Simulação de dados de rede 5G em tempo real |
| `infra/` | Terraform, Kubernetes manifests | Infraestrutura como código (fase futura) |
| `docs/` | Markdown | Documentação técnica, ADRs, runbooks |

## Rodando localmente

Pré-requisitos: Docker, Docker Compose, Java 17+ (serviços Spring Boot 4 podem exigir Java 21 — confirme com `java -version`), Node 18+, Python 3.11.

```bash
# Sobe Postgres, Kafka, Zookeeper e Redis
docker compose up -d

# Ordem recomendada de subida dos serviços Java (cada um em um terminal):
cd discovery-service && ./mvnw spring-boot:run   # 1º — service discovery
cd config-service && ./mvnw spring-boot:run      # 2º — config centralizada
cd api-gateway && ./mvnw spring-boot:run         # 3º — gateway
cd network-service && ./mvnw spring-boot:run     # já implementado (H2 em memória)
cd alert-service && ./mvnw spring-boot:run
cd user-service && ./mvnw spring-boot:run
cd simulator && ./mvnw spring-boot:run

cd analytics-service && pip install -r requirements.txt && uvicorn app.main:app --reload --port 8000

cd frontend && npm install && npm run dev
```

Serviços expostos:
- Frontend: http://localhost:5173
- API Gateway: http://localhost:8080
- Discovery (Eureka): http://localhost:8761
- Config Service: http://localhost:8888
- Network Service: http://localhost:8081 (context-path `/api/v1/network`)
- Alert Service: http://localhost:8082
- User Service: http://localhost:8083
- Analytics Service: http://localhost:8000
- Kafka UI (opcional): http://localhost:8085

> `discovery-service`, `config-service` e `api-gateway` ainda são skeletons do Spring Initializr — faltam as anotações/config de habilitação (`@EnableEurekaServer` etc.) e o registro dos demais serviços como clientes Eureka/Config. Isso fica para quando chegarmos na fase de integração desses três.

## Status

🚧 `network-service` já tem lógica de negócio real (Cell, Metric, Coverage, Optimization). `alert-service`, `user-service`, `discovery-service`, `config-service` e `api-gateway` são skeletons do Spring Initializr, com dependências já escolhidas, aguardando implementação. Ver `docs/architecture/README.md` para o roadmap.

## Autor

Gustavo Henrique Barbosa da Silva — ADS, FATEC Mogi das Cruzes
