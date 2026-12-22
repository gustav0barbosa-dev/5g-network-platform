# Kafka

Um broker em modo KRaft (sem ZooKeeper), só para desenvolvimento e demonstração: com uma réplica, perder o
volume é perder os tópicos. O serviço `kafka-init` do `docker-compose.yml` roda `create-topics.sh` a cada subida;
a criação automática de tópicos fica desligada, para um nome errado falhar em vez de virar um tópico novo.

## Tópicos

| Tópico | Chave | Partições | Retenção | Conteúdo |
|---|---|---|---|---|
| `network-metrics` | `cell_code` | 6 | 7 dias | `NetworkMetricEvent` v1.0 e marcas de fim de transmissão |
| `analysis-results` | id da análise | 3 | 7 dias | Anomalias e avaliações da detecção contínua |
| `simulation-commands` | id da sessão | 1 | 1 dia | Iniciar, injetar e parar, da API para o simulador |
| `network-metrics-dlq` | a da mensagem original | 1 | 30 dias | Métricas recusadas, com o motivo |
| `analysis-results-dlq` | a da mensagem original | 1 | 30 dias | Resultados recusados, com o motivo |

**Por que essas chaves.** O Kafka só garante ordem dentro de uma partição. Com `cell_code`, as medições de uma
célula chegam na ordem em que foram enviadas. Com o id da análise, todas as avaliações de uma análise chegam em
ordem cronológica, e é disso que as regras de incidente dependem.

**Por que 6 partições.** É o limite de consumidores de métricas em paralelo. Um só já dá conta da rede simulada;
6 deixa espaço para dividir o trabalho sem recriar o tópico. Não aumente as partições com uma transmissão em
andamento: as células mudariam de partição, e a ordem por célula se perderia.

**Por que 7 dias.** O detector sem estado salvo relê o tópico desde o início. A retenção conta o tempo real do
envio, e não o das medições.

As mensagens do DLQ não são reprocessadas sozinhas. Para ver os motivos:

```
docker compose exec kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server kafka:9092 \
  --topic network-metrics-dlq --from-beginning --timeout-ms 5000
```

## Endereços

| De onde | Endereço |
|---|---|
| Outros contêineres do Compose | `kafka:9092` |
| A própria máquina | `127.0.0.1:29092` (porta em `KAFKA_PORT`, no `.env`) |

## Configuração

Definida por variáveis no `docker-compose.yml`. O que difere do padrão: fatores de replicação 1 (há um só broker),
criação automática de tópicos desligada e heap limitado a 512 MB. Os dados ficam no volume `kafka_data`.

O banco e o Kafka guardam lados da mesma história. Para começar do zero, apague os dois juntos, com
`docker compose --profile detector down -v`.
