# Streaming (Etapa 5)

A rede simulada transmite medições pelo Kafka. A plataforma grava, detecta e atualiza incidentes sem comandos manuais.

**Princípio:** não há segunda lógica. Os mesmos dados enviados em lote ou por streaming produzem as mesmas métricas,
anomalias, riscos, explicações e incidentes, inclusive no histórico. Um teste compara os dois caminhos.

```
                          ┌──► metrics-consumer ──► network_metrics (PostgreSQL)
simulator stream ──► network-metrics                      └──► network-metrics-dlq
      │                   └──► detector ──► analysis-results ──► analysis-consumer ──► anomalias, incidentes
      └─HTTP─► API: células, simulação, gabarito                        └──► analysis-results-dlq
                 ▲
                 └─HTTP─ detector: período, fuso e células da simulação
```

| Processo | Código | Estado |
|---|---|---|
| Produtor | `simulator/network_simulator/streaming.py` | Nenhum |
| Consumidor de métricas | `backend/app/workers/metrics_consumer.py` | Offsets no Kafka |
| Detector | `analytics/network_analytics/live.py` (Kafka) e `streaming.py` (cálculo) | Arquivo `state.npz`, com os offsets |
| Consumidor de análises | `backend/app/workers/analysis_consumer.py` | Offsets no Kafka |

Tópicos, chaves, partições e retenção: [`infra/kafka/README.md`](../../infra/kafka/README.md).

## Como rodar

Os comandos são para o PowerShell, a partir da raiz, com as portas padrão. O detector precisa de um artefato
treinado em `analytics/artifacts/operational` ([como treinar](../../analytics/README.md#inteligência-operacional)).

```powershell
docker compose --profile detector up -d --build

cd simulator
$env:API_USER = 'servico'; $env:API_PASSWORD = 'servico-demo'
python -m network_simulator stream output/development --api-url http://127.0.0.1:8000/api/v1 --create-cells `
  --speed 60x --hours 12 --scenario scenarios/backhaul.yaml --output output/ao-vivo
```

A rede começa normal, e a degradação surge 8 horas simuladas depois (8 minutos reais a 60x). Sem `--profile detector`,
as métricas são gravadas, mas não há detecção. Para acompanhar:

```powershell
docker compose logs -f detector analysis-consumer
Invoke-RestMethod http://127.0.0.1:8000/api/v1/analyses?limit=1 -Headers $auth   # mode = stream, status = running ou completed
```

(`$auth` é o cabeçalho com o token, como no [README](../../README.md#importar-métricas).)

## Controle pela interface

```
frontend ──HTTP──► API ──► simulation-commands ──► simulator serve ──► network-metrics
                    ▲                                    │
                    └────── HTTP: gabarito e andamento ──┘
```

O backend publica comandos, e o simulador os executa sem acesso ao banco. A API recusa uma segunda simulação enquanto
houver uma ativa, o que o banco garante por índice único parcial. Uma sessão sem notícia do simulador por 30 s é tratada
como sem resposta e pode ser encerrada pela interface. O resto do fluxo é o mesmo do `stream`.

A injeção com a transmissão em andamento mantém o id da simulação e muda só medições ainda não enviadas. Roteiro:
[`DEMO.md`](../runbooks/DEMO.md).

## Garantias de entrega

**Pelo menos uma vez, com efeito único.** Cada processo só confirma o que leu depois que o efeito está a salvo, e todo
efeito pode ser repetido sem duplicar.

| Passo | Confirma o offset depois de | Repetir não duplica porque |
|---|---|---|
| Produtor | — (`acks=all`, produtor idempotente) | O `event_id` é determinístico |
| Consumidor de métricas | Commit no banco e entrega dos recusados ao DLQ | `ON CONFLICT DO NOTHING`, o mesmo da ingestão em lote |
| Detector | Entrega dos resultados e gravação do estado | Os passos refeitos são idênticos, com os mesmos ids |
| Consumidor de análises | Commit no banco, um por mensagem | Avaliação única por anomalia e momento; o passo repetido não altera nada |

- **Banco fora do ar:** os consumidores tentam de novo até ele voltar. Nada é descartado.
- **Mensagem inválida:** vai para o DLQ com o motivo, o tópico, a partição e o offset de origem, e não segura as
  outras. Depois de uma queda, a mesma mensagem pode aparecer duas vezes no DLQ.
- **SIGTERM:** o lote em andamento termina de ser gravado antes de sair.

## Marca d'água

O risco de um alerta depende das outras células da região no mesmo instante. Por isso o detector só avalia um instante
quando **todas** as partições já passaram dele, com folga:

```
avaliado até = menor, entre as partições, do maior instante recebido − tolerância
```

A tolerância é de 10 minutos dos dados (`--tolerance-minutes`), dois intervalos de medição. Com medições a cada 5
minutos, um instante é avaliado quando chega a medição de 15 minutos depois: 15 segundos a 60x, 15 minutos em tempo
real.

**Evento atrasado.** Uma medição está atrasada quando chega mais de 10 minutos, no tempo dos dados, depois da mais
recente da própria partição. Ela é gravada no banco e contada (`late`), mas fica fora da detecção. O critério usa só a
ordem dentro da partição, que o Kafka preserva. Assim, reler o tópico ou reiniciar no meio leva às mesmas decisões.

**Partição ou célula muda.** Com o tópico lido até o fim e 30 segundos de espera, o detector segue sem ela: uma célula
sem dados não pode parar as outras. Esse é o único ponto em que o relógio real interfere no resultado.

**Fim da transmissão.** O produtor grava em cada partição uma mensagem sem valor, com os cabeçalhos
`type=end-of-stream` e `simulation_run_id`. Quando todas chegam, o detector avalia o que falta e conclui a análise. Se
o produtor for interrompido, a marca não é enviada e a análise continua `running`; rode o mesmo comando de novo para
completar.

## Mesma lógica, partes menores

- **Features e detector:** as funções do lote, chamadas sobre as medições recentes. As médias de 30 minutos retomam a
  soma acumulada de onde ela parou, e por isso são iguais até o último bit.
- **Histórico:** 60 minutos por célula, ou desde o início do alerta mais antigo ainda aberto.
- **Mensagens:** uma por avaliação. A de confirmation traz o alerta como era naquele momento; a de final, o alerta
  inteiro. Cada uma leva o cabeçalho da análise e passa pela validação do `POST /analyses`.
- **Incidentes:** `CellTimeline`, em `incidents/rules.py`, aplica uma avaliação por vez. O lote passa todas de uma
  vez; o streaming retoma o estado do banco.

Na análise contínua, o operador pode agir antes do fim. Um incidente reconhecido continua recebendo anomalias, mas o
sistema não o descarta mais. Um incidente encerrado não é reaberto: uma anomalia nova abre outro.

## Reinício do detector

A cada 10 segundos, e ao parar, o detector grava o estado junto com os offsets que ele já inclui, em um arquivo trocado
de uma vez. Ao voltar, relê só o que veio depois. Sem o arquivo, relê o tópico inteiro e chega ao mesmo resultado,
desde que os dados ainda estejam na retenção de 7 dias. O estado guarda o artefato de cada simulação em andamento, e
cada uma volta com o dela. Se algum desses artefatos não estiver mais nas pastas do detector, o estado é descartado, e
as simulações do tópico ganham análises novas, porque o id da análise depende do artefato.

A versão ativa do modelo é trocada sem reiniciar o detector, e vale para as simulações que começarem depois da troca:
[`MODEL_MONITORING.md`](../ml/MODEL_MONITORING.md#troca-sem-reiniciar-o-detector).

## Medidas

Em 18/12/2026, no Compose completo, em uma máquina com 12 CPUs e 8 GB para o Docker. Rede de 50 células a cada 5
minutos: `development` com `count: 50`, e um artefato treinado nela (LOF).

| Medida | Valor |
|---|---|
| **Aceite:** 5 horas simuladas a 60x (2.980 medições, 10 por segundo) | Nenhuma perdida |
| Da medição que abriu o incidente até ele existir no banco, a 60x | 15,4 s, 15,5 s e 16,0 s nos 3 incidentes |
| Produtor, velocidade máxima (429.820 medições) | 31.756 por segundo |
| Consumidor de métricas, um processo | 4.609 por segundo |
| Detector, 30 dias das 50 células | Análise concluída 108,5 s depois da primeira medição gravada |
| Pico de memória no teste de velocidade máxima | Detector 587 MB, Kafka 753 MB, consumidores 235 MB e 112 MB |
| PostgreSQL parado por 12 s no meio da transmissão | Nenhuma das 21.490 medições perdida, nenhum processo reiniciado |

Dos 15 a 16 segundos, 15 são a espera da marca d'água a 60x (15 minutos dos dados).

**Confirmar não é abrir incidente.** No aceite, o backhaul foi confirmado e classificado corretamente às 13:30, com
score 22,7. A regra exige 25, e o incidente só abriu na avaliação final, às 14:45, com 31,2. A análise em lote faz o
mesmo: é a política de risco, e não atraso do streaming.

Para repetir a medição: [`integration/measure.py`](../../integration/measure.py).

## Testes

| Onde | O que prova |
|---|---|
| `backend/tests/test_analysis_streaming.py` | Passo a passo igual à análise inteira, em 12 cenários aleatórios; repetição, conflito e ação do operador |
| `backend/tests/test_metric_streaming.py` | Contrato, duplicados e motivos de recusa |
| `analytics/tests/test_streaming.py` | Detector igual ao lote com qualquer fatiamento, reinício, atraso e ordem entre partições |
| `integration/` | Kafka e PostgreSQL reais, processos separados: equivalência completa, processos derrubados no meio, DLQ |

```powershell
docker compose up -d --wait postgres kafka
cd integration
pip install -r requirements.txt
python -m pytest
```

Os testes de integração criam e apagam bancos e tópicos próprios. Se o PostgreSQL não estiver na porta 5432, defina
`INTEGRATION_POSTGRES_URL`. No Windows, rode-os em um contêiner Linux ou no WSL: a parada limpa usa SIGTERM.

## Limitações

- **Um broker e uma réplica:** é um ambiente de demonstração. Perder o volume do Kafka perde os tópicos.
- **Um detector só:** ele precisa ver todas as células da região. Dois ao mesmo tempo produziriam resultados repetidos,
  que o backend reconhece, mas sem ganho.
- **Só células com referência no artefato:** em rede nova não há referência sazonal, e a simulação é ignorada com um
  aviso no log. Use a análise em lote, com `--new-network`.
- **Medições fora da grade** (instante que não é múltiplo do intervalo desde o início da simulação) são gravadas, mas
  ignoradas na detecção. O simulador não as produz.
- **Medições sem simulação** (`source=batch`) são gravadas, mas não avaliadas: não há período nem fuso conhecidos.
- **Uma transmissão por simulação:** depois de concluída, reenviar os mesmos dados não altera nada. Para repetir a
  demonstração, mude o nome em `scenario` no YAML, o que gera outra simulação.
- **A simulação ao vivo não é retomada:** se o serviço `simulator` cair, a sessão termina como falha. O que já foi
  transmitido continua gravado e analisado.
- **`stream` pela linha de comando lê as degradações no início.** Injetar com a transmissão em andamento é só pela API.
- **Dados sintéticos:** os tempos valem para esta máquina e este volume.
