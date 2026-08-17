# Arquitetura

A documentação técnica completa do projeto (requisitos, arquitetura de microsserviços, modelos de dados, contratos de API, infraestrutura AWS/Kubernetes/Terraform, estratégia de deploy blue/green, segurança e observabilidade) está no documento original:

`DOCUMENTAÇÃO_TÉCNICA_-_5G_Network_Intelligence_&_Automation_Platform.docx`

## Roadmap de implementação sugerido

1. **Fase 1 — Fundação local** ✅
   - Estrutura do monorepo, incluindo `discovery-service`, `config-service` e `api-gateway` (Spring Cloud)
   - `docker-compose.yml` com Postgres, Kafka, Redis
   - `network-service` já com model/dto/service/controller implementados (Cell, Metric, Coverage, Optimization)

2. **Fase 2 — Service discovery e config centralizada**
   - Habilitar `@EnableEurekaServer` no `discovery-service`
   - Habilitar Config Server no `config-service` e apontar um repositório Git com os `application.yml` de cada serviço
   - Registrar `network-service`, `alert-service`, `user-service` e `api-gateway` como clientes Eureka/Config

3. **Fase 3 — API Gateway**
   - Rotas do gateway para cada serviço via Spring Cloud Gateway
   - OAuth2 resource server integrado ao `user-service`

4. **Fase 4 — Alert Service**
   - Regras de geração de alertas a partir das métricas do `network-service` (via Kafka)
   - Notificação por e-mail (dependência `spring-boot-starter-mail` já incluída)
   - CRUD de alertas e endpoint de listagem/consulta

5. **Fase 5 — User Service**
   - OAuth2 Authorization Server, cadastro/login, RBAC

6. **Fase 6 — Simulator + integração Kafka**
   - Simulator publicando métricas de células no Kafka
   - `network-service` consumindo o tópico (hoje persiste via H2 local, sem consumo de eventos ainda)

7. **Fase 7 — Analytics Service**
   - Modelo de detecção de anomalias (scikit-learn)
   - Endpoint de previsão de demanda

8. **Fase 8 — Frontend**
   - Dashboard com KPIs, mapa de cobertura, gráficos de métricas
   - Tela de alertas e páginas de configurações

9. **Fase 9 — Infraestrutura**
   - Manifests Kubernetes (`infra/kubernetes/`)
   - Terraform para provisionamento AWS (`infra/terraform/`)
   - Observabilidade (Prometheus/Grafana) e CI/CD
