# network-service

Coleta e exposição de métricas de células 5G (RSRP, SINR, Throughput).

- Porta: `8081`
- Consome do tópico Kafka `network-metrics` (produzido pelo `simulator`)
- Persiste em PostgreSQL

## Rodar localmente
```bash
./mvnw spring-boot:run
```
