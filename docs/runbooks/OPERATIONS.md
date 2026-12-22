# Operação: saúde, logs, métricas e painéis

Como saber se a plataforma está de pé, onde olhar quando algo atrasa e o que fazer com uma versão de modelo que piorou.
Os comandos são para o Compose da raiz; os nomes dos serviços são os de `docker-compose.yml`.

## Subir com monitoramento

```powershell
# plataforma, detector e monitor de modelo, Prometheus e Grafana
docker compose --profile detector --profile monitoring up -d --build --wait
```

| Endereço | O quê |
|---|---|
| http://127.0.0.1:8000/health/ready | Saúde: banco, Kafka e processos de fundo |
| http://127.0.0.1:8000/metrics | Métricas da API e do modelo, no formato Prometheus |
| http://127.0.0.1:9090 | Prometheus (`PROMETHEUS_PORT`) |
| http://127.0.0.1:3002 | Grafana (`GRAFANA_PORT`): painel "Network Intelligence — plataforma e modelo", aberto para leitura sem login. Para editar, `admin` com `GRAFANA_PASSWORD` (padrão `grafana-demo`) |

Tudo escuta só em 127.0.0.1. O perfil `monitoring` é opcional: sem ele, os processos continuam expondo `/metrics`, só
ninguém coleta.

## Saúde

`GET /health` responde se o processo está no ar. `GET /health/ready` diz se ele consegue atender:

```json
{"status": "UP", "database": "UP", "kafka": "UP",
 "workers": {"analyses-consumer": "UP", "detector": "UP", "metrics-consumer": "UP", "monitor": "UP"}}
```

| `status` | HTTP | Quando |
|---|---|---|
| `UP` | 200 | Banco e Kafka respondem, e todo processo de fundo deu sinal nos últimos `WORKER_STALE_SECONDS` (90) |
| `DEGRADED` | 200 | Kafka inacessível, ou algum processo `STALE`. As consultas funcionam; comandos e dados novos, não |
| `DOWN` | 503 | Banco inacessível: a API não atende nada |

Só o banco derruba a prontidão. Os consumidores esperam a API ficar pronta para subir; se um consumidor parado a
tornasse não pronta, nenhum dos dois subiria.

Os processos de fundo dão sinal a cada 15 s: os consumidores gravam direto na tabela `worker_heartbeats`, o detector e o
monitor por `PUT /api/v1/workers/{name}/heartbeat`. `GET /api/v1/workers` mostra o último sinal de cada um, com as
contagens dele (mensagens, atraso, simulações em andamento, análises avaliadas). Um processo que nunca deu sinal não
aparece; um que saiu de vez continua na lista como `STALE`.

O Kafka é consultado no máximo a cada 10 s, com 2 s de espera: a sonda não pesa no broker nem segura a resposta.

## Logs

Com `LOG_FORMAT=json` (o padrão no Compose), cada registro é uma linha JSON. Fora do Compose o padrão é texto, para
ler no terminal; os testes de integração leem esse formato.

```json
{"time": "2026-12-22T13:29:05.000+00:00", "level": "INFO", "logger": "app.access",
 "message": "GET /api/v1/analyses 200 61.3 ms", "request_id": "2b95963ae21b442d88952f2e97fca957",
 "method": "GET", "route": "/api/v1/analyses", "status": 200, "duration_ms": 61.3}
```

- **Id de requisição.** Toda resposta da API traz `X-Request-ID`: o que o cliente mandou, se for seguro (letras,
  números, `.`, `_` e `-`, até 128), ou um novo. Todo registro feito durante a requisição leva o mesmo `request_id`,
  inclusive o de um erro 500. Para achar o log de uma resposta com erro:

  ```powershell
  docker compose logs backend | Select-String 2b95963ae21b442d88952f2e97fca957
  ```

- **Acesso.** Uma linha por requisição (`app.access`), com método, rota, status e duração. `/health` e `/metrics`, que
  são consultados a cada poucos segundos, só aparecem com `LOG_LEVEL=DEBUG`.

## Métricas

| Origem | Onde | Principais |
|---|---|---|
| API | `backend:8000/metrics` | `http_requests_total` e `http_request_duration_seconds` por método, rota (o modelo do caminho, como `/api/v1/cells/{cell_id}`) e status |
| Banco, a cada coleta da API | `backend:8000/metrics` | `ni_model_active`, `ni_model_promotions_total`, `ni_model_f1`, `ni_model_precision`, `ni_model_recall`, `ni_model_false_alerts_per_cell_day` (por versão e escopo), `ni_data_drift_value`, `ni_data_drift_alerts`, `ni_inference_p95_seconds`, `ni_worker_alive`, `ni_worker_heartbeat_age_seconds`, `ni_database_up` |
| Consumidores | `:9101/metrics` (`WORKER_METRICS_PORT`; 0 desliga) | `kafka_messages_consumed_total` por resultado, `kafka_batch_duration_seconds`, `kafka_consumer_lag` por partição |
| Detector | `:9102/metrics` (`--metrics-port`; 0 desliga) | `detector_inference_seconds` e `detector_measurements_total` por versão, `detector_model` (a versão em uso), `detector_active_runs`, `detector_consumer_lag` por partição |

As métricas de modelo levam os rótulos `model`, `version` e `artifact` (os 12 primeiros caracteres do SHA-256): o par
nome e versão sozinho não é único.

O painel tem três faixas: **Plataforma** (requisições, latência p95, erros 5xx, atraso dos consumidores, mensagens
gravadas, processos de fundo), **Modelo** (latência de inferência por passo e por medição, medições por segundo,
versão ativa e promoções, F1, precision e recall, alertas falsos) e **Drift** (variáveis com alerta, PSI e KS por
variável com os limiares).

Os painéis do modelo e do drift mostram a **análise mais recente** de cada versão; o histórico fica na série do
Prometheus (retenção de 7 dias). Depois de editar o JSON do painel, reinicie o Grafana: no Docker Desktop do Windows a
pasta montada não avisa a mudança.

## Situações comuns

| Sintoma | Onde olhar | O que fazer |
|---|---|---|
| `/health/ready` com `kafka: DOWN` | `docker compose ps kafka`, `docker compose logs kafka` | Subir o Kafka. Os consumidores e o detector se reconectam sozinhos |
| Um processo `STALE` | `docker compose ps`, `docker compose logs <serviço>` | Reiniciar o serviço. Os consumidores retomam do último offset confirmado; o detector, do estado salvo |
| Atraso dos consumidores crescendo | Painel "Atraso dos consumidores"; "Mensagens gravadas" e `kafka_batch_duration_seconds` | Com o banco lento, cada lote demora mais: ver o PostgreSQL. Um atraso que cai depois de um pico é a fila de uma simulação em alta velocidade sendo gravada |
| Atraso só do detector | `detector_consumer_lag`; latência por passo e por medição | O detector processa as partições em um único processo: velocidades muito altas acumulam fila, que ele esvazia sem perder nada |
| Latência p95 da API alta em uma rota | Painel "Latência p95 da API"; logs da rota com `duration_ms` | Consultas pesadas usam paginação e limites; ver a rota e os parâmetros |
| Erros 5xx | Painel de erros; `request_id` da resposta nos logs | O log do erro traz o traceback com o mesmo id |
| Drift em variáveis de tráfego | Painel de drift; `GET /api/v1/drift-reports?alert=true` | Ver [o que fazer com drift](#versão-que-piorou) |
| `ni_database_up` 0 | Log da API | O banco não respondeu à coleta; as métricas do modelo ficam de fora até ele voltar |
| Monitor avisa "drift adiado" | Log do monitor | Falta `drift-reference.json` no artefato: [como gerar](../ml/MODEL_MONITORING.md#drift-73) |

## Versão que piorou

O drift aparece antes da queda de precision chegar a ser medida em várias análises. Quando o painel mostra drift nas
features de tráfego, ou o F1 `unseen` de uma versão cai:

1. **Confirmar** em `GET /api/v1/model-versions/{id}/performance`: escopos, latência e o drift da análise mais recente.
2. **Retreinar** com dados recentes (`train` e `train-classifier`). O artefato novo já sai com `drift-reference.json`.
3. **Registrar e promover**, com o motivo no histórico:

   ```powershell
   cd analytics
   $env:API_USER = "servico"; $env:API_PASSWORD = "servico-demo"
   python -m network_analytics register --artifact artifacts/operational-v2 --api-url http://127.0.0.1:8000/api/v1 --promote --note "drift de tráfego em dezembro"
   ```

   O artefato precisa estar em `analytics/artifacts` (ou `DETECTOR_ARTIFACTS`): o detector o acha pelo SHA-256 e passa a
   usá-lo nas simulações seguintes, sem reiniciar. No painel, `ni_model_active` muda de versão e
   `ni_model_promotions_total` sobe.

4. **Voltar atrás** é outra promoção: `POST /api/v1/model-versions/{id}/promote` da versão anterior.

Regras e limitações do versionamento: [`MODEL_MONITORING.md`](../ml/MODEL_MONITORING.md).
