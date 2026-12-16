# simulator

Gera dados simulados de rede 5G (métricas por célula) e publica no Kafka em intervalos configuráveis.

- Porta: `8084`
- Tópico: `network-metrics` (configurável em `application.yml`)

## Rodar localmente
```bash
./mvnw spring-boot:run
```
